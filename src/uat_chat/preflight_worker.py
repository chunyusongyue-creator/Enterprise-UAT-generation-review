"""Isolated UAT preflight process. Only this separate process performs preflight LLM I/O.

The functions below are copied verbatim from app.py so preflight's domain
logic, prompt selection and answer classification remain unchanged.
"""
from __future__ import annotations
import json
import os
import sys
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

def _status(path, obj):
    path = Path(path)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def _uat_requirement_to_dict(requirement):
    """把 Requirement 对象转成 gap_analyzer 需要的字典（只读）。"""
    def read(name, fallback=None):
        value = getattr(requirement, name, fallback)
        return fallback if value is None else value

    return {
        'requirement_id': str(read('requirement_id', '') or ''),
        'title': str(read('title', '') or ''),
        'description': str(read('description', '') or ''),
        'acceptance_criteria': list(read('acceptance_criteria', []) or []),
    }


def _uat_matching_approved_clarifications(path):
    """Return the previously approved answers ONLY for this exact document.

    Reusing them prevents asking the same business question twice; a different
    file (sha256 mismatch) is rejected and never merged into this Run.
    """
    try:
        import hashlib as _hashlib
        import json as _json
        target = PROJECT_ROOT / 'data' / 'output' / '_uat_clarifications_pending.json'
        if not target.is_file() or target.is_symlink():
            return None
        payload = _json.loads(target.read_text(encoding='utf-8'))
        if not isinstance(payload, dict) or payload.get('approved') is False:
            return None
        current_sha = _hashlib.sha256(Path(path).read_bytes()).hexdigest()
        if str(payload.get('input_sha256') or '').strip().lower() != current_sha:
            return None
        by_requirement = payload.get('by_requirement')
        if not isinstance(by_requirement, dict):
            return None
        # Only answers that passed the semantic gate may be reused. Legacy
        # payloads (no validation) must not be treated as answered.
        from bank_uat.clarifications import ANSWERED_VALID
        valid = any(
            str((answer.get('validation') or {}).get('status') or '').upper()
            == ANSWERED_VALID
            for answers in by_requirement.values() if isinstance(answers, list)
            for answer in answers if isinstance(answer, dict))
        if not valid:
            return None
        return payload
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _uat_preflight_gaps(path, *, backend=None, model=None, progress=None):
    """生成前判断“能否写出确定的 Expected Result”。

    两层：Python 确定性规则 + 一次轻量模型语义复核（强制）。模型失败时降级为
    规则版并如实标记，绝不编造答案；两条路径都不会修改上传原文。

    ``progress(text)`` 用于把当前步骤回传给页面（进度条上方的说明）。
    """
    def report_stage(text):
        if callable(progress):
            try:
                progress(text)
            except Exception:
                pass

    report_stage('读取文档并解析需求')
    try:
        from src.document.document_parser import DocumentParser
        from src.requirements.requirement_extractor import RequirementExtractor
        from bank_uat.gap_analyzer import (
            analyze_requirements, analyze_with_model, merge_reports,
        )
    except ImportError:
        return None
    try:
        text = DocumentParser().parse(Path(path))
        # 预检提取只用本地规则，绝不触发 AI Requirement Discovery Fallback。
        requirements = RequirementExtractor.extract(text, allow_ai_fallback=False)
    except (OSError, ValueError, RuntimeError, TypeError):
        return None
    if not requirements:
        return None
    report_stage('本地规则：检查每条需求能否写出确定的预期结果')
    payload = [_uat_requirement_to_dict(item) for item in requirements]
    python_report = analyze_requirements({'requirements': payload})

    model_report, model_error = None, ''
    if backend and model:
        report_stage('模型语义复核：判断还有哪些隐性缺口（只提问）')
        try:
            from src.llm.client_factory import create_llm_client
            client = create_llm_client(
        backend=backend, model=model,
        skill_names=["requirement-extraction",
                     "banking-requirement-guard"],
                                       setting_sources='user')
            model_report = analyze_with_model(payload, client=client)
        except Exception as exc:  # 网络/额度/格式问题不阻断生成
            model_error = f'{type(exc).__name__}: {exc}'[:300]

    report_stage('合并两层结果并整理澄清问题')

    report = merge_reports(python_report, model_report) if model_report else python_report
    all_questions = [
        {'requirement_id': req['requirement_id'], **gap}
        for req in report.get('requirements', [])
        for gap in req.get('gaps', [])
    ]
    if not all_questions:
        return None
    # 模型已在同一次 Preflight 调用中给出语义分类（ANSWERED_BY_AC /
    # PARTIALLY_ANSWERED / OPTIONAL_RISK_SUGGESTION / BLOCKING_GAP / DEFERRED）。
    # Python 只负责校验、合并已批准回答并组装展示结构，不再用关键词重新猜测。
    try:
        from bank_uat.clarifications import classify_questions
        try:
            approved = _uat_matching_approved_clarifications(path)
        except NameError:       # 单独抽取函数做离线测试时该辅助函数可能未被加载
            approved = None
        classified = classify_questions(all_questions, requirements=payload,
                                        approved_answers=approved or {},
                                        decision='answered')
        classified_questions = classified['questions']
        blocking = [item for item in classified_questions
                    if item.get('blocking')
                    and item.get('status') in ('PENDING', 'PARTIALLY_ANSWERED')]
        optional = [item for item in classified_questions
                    if not item.get('blocking')
                    and item.get('status') in ('OPTIONAL_RISK_SUGGESTION',
                                               'PARTIALLY_ANSWERED', 'DEFERRED')]
        common = {'report': report, 'counts': classified['counts'],
                  'supplements': classified['supplements'],
                  'requirements': payload,
                  'all_questions': classified_questions,
                  'optional_suggestions': optional,
                  'classification_status': ('UNVERIFIED' if model_error else 'COMPLETED'),
                  'model_used': bool(model_report), 'model_error': model_error}
        if not blocking:
            # Python-only advisory hints must not create a clarification payload;
            # model classifications (optional/AC-answered) still get archived.
            # A failed semantic call is recorded as UNVERIFIED instead of being
            # silently presented as a completed classification.
            if not model_report and not model_error:
                return None
            return {**common, 'questions': classified_questions, 'blocking': False}
        return {**common, 'questions': blocking[:10], 'blocking': True}
    except (ImportError, TypeError, ValueError, KeyError, AttributeError):
        blocking = [item for item in all_questions if item.get('blocking')]
        if not blocking:
            return {'report': report, 'questions': all_questions,
                    'blocking': False, 'requirements': payload,
                    'model_used': bool(model_report), 'model_error': model_error}
        return {'report': report, 'questions': blocking[:10], 'blocking': True,
                'requirements': payload,
                'model_used': bool(model_report), 'model_error': model_error}


def main():
    if len(sys.argv) != 2:
        return 2
    config = json.loads(Path(sys.argv[1]).read_text(encoding='utf-8'))
    status_path = Path(config['status_path'])
    jid = str(config['job_id'])
    def progress(stage):
        _status(status_path, {'job_id':jid, 'status':'running', 'stage':str(stage), 'pid':os.getpid()})
    try:
        progress('准备检查需求…')
        data = _uat_preflight_gaps(Path(config['input_path']),
                backend=config.get('backend'), model=config.get('model'), progress=progress)
        _status(status_path, {'job_id':jid, 'status':'done', 'payload':data, 'error':'', 'stage':'完成'})
        return 0
    except BaseException as exc:
        _status(status_path, {'job_id':jid, 'status':'done', 'payload':None,
           'error':f'{type(exc).__name__}: {str(exc)[:300]}', 'stage':'失败'})
        traceback.print_exc()
        return 1

if __name__ == '__main__':
    sys.exit(main())
