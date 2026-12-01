"""Invoke the user's existing CodeBuddyClient with the selected model/Generator prompt.

The chat does not run the LangGraph pipeline and never writes Test Cases itself.
"""
from __future__ import annotations

from importlib import import_module
from hashlib import sha256
import json
import re
from pathlib import Path

from .prompts import ASSISTANT_SCHEMA, CHAT_RULES, make_prompt
from .memory import assert_requested_scope

# This matches the existing app.py's H0-H4 routing; unsupported combinations fail.
ROUTES = {
    'hy4-preview': {
        'H0': ('ai_test_case_generator','AITestCaseGenerator'),
        'H1': ('ai_test_case_generator_h1_Hy4','AITestCaseGeneratorH1'),
        'H2': ('ai_test_case_generator_h2_Hy4','AITestCaseGeneratorH2'),
        'H3': ('ai_test_case_generator_h3_Hy4','AITestCaseGeneratorH3'),
        'H4': ('ai_test_case_generator_h4_Hy4','AITestCaseGeneratorH4'),
    },
    'glm-5.3': {
        'H0': ('ai_test_case_generator','AITestCaseGenerator'),
        'H1': ('ai_test_case_generator_h1_GLM53','AITestCaseGeneratorH1GLM53'),
        'H2': ('ai_test_case_generator_h2_GLM53','AITestCaseGeneratorH2GLM53'),
        'H3': ('ai_test_case_generator_h3_GLM53','AITestCaseGeneratorH3GLM53'),
    },
    'deepseek-v4.1-flash': {
        'H0': ('ai_test_case_generator','AITestCaseGenerator'),
        'H1': ('ai_test_case_generator_h1_DeepSeek','AITestCaseGeneratorH1DeepSeek'),
        'H2': ('ai_test_case_generator_h2_DeepSeek','AITestCaseGeneratorH2DeepSeek'),
    },
}


def _candidate_class(review: dict) -> str:
    """PASS / NEED_HUMAN / WRONG / TECHNICAL from a real review record."""
    review = review if isinstance(review, dict) else {}
    decision = str(review.get('decision') or '')
    counts = ((review.get('validator') or {}).get('counts') or {})
    hard_fail = bool(int(counts.get('FAIL') or 0)) or str(
        review.get('python_status') or '') in ('PYTHON_HARD_BLOCK',)
    if hard_fail or decision in ('LOCAL_REVIEW_REJECTED',
                                 'LOCAL_VALIDATION_FAILED_AFTER_RETRY'):
        return 'WRONG'
    if decision == 'LOCAL_REVIEW_TECHNICAL_FAILURE' or str(
            review.get('python_status') or '').startswith('PYTHON_TECHNICAL'):
        return 'TECHNICAL'
    if decision == 'LOCAL_REVIEW_PASSED' and not review.get('human_review_required'):
        return 'PASS'
    if decision == 'LOCAL_REVIEW_NEEDS_EVIDENCE':
        return 'NEED_HUMAN'
    return 'WRONG' if decision else 'TECHNICAL'


def _choose_candidate(candidates: list[dict]) -> dict | None:
    """First PASS wins; otherwise the latest eligible NEED_HUMAN wins."""
    for candidate in candidates:
        if candidate.get('candidate_class') == 'PASS':
            return candidate
    needs = [candidate for candidate in candidates
             if candidate.get('candidate_class') == 'NEED_HUMAN']
    return needs[-1] if needs else None


def _round_diagnostics(candidates: list[dict]) -> list[dict]:
    return [{'round': item.get('round'),
             'candidate_class': item.get('candidate_class'),
             'decision': (item.get('review') or {}).get('decision'),
             'draft_sha256': (item.get('review') or {}).get('draft_sha256'),
             'reasons': list((item.get('review') or {}).get('reasons') or [])[:6]}
            for item in candidates]


def run_manifest(run_dir: Path) -> dict:
    run_dir = Path(run_dir).resolve()
    manifest = run_dir / 'experiment_config.json'
    if not manifest.is_file():
        raise RuntimeError(f'缺少本次生成记录：{manifest}')
    info = json.loads(manifest.read_text(encoding='utf-8-sig'))
    from .run_identity import verified_folder_id
    fixed_id = str(info.get('run_id') or '').strip() if isinstance(info, dict) else ''
    if not fixed_id or verified_folder_id(run_dir.parent, run_dir) != fixed_id:
        raise RuntimeError('当前文件夹不是此 Run ID 的有效保留目录，禁止加载其他 Run 的上下文。')
    return info


def run_requirements(run_dir: Path) -> list[dict]:
    # Never execute an extra Requirement Enhancement agent just to chat.
    root = Path(run_dir)
    for basename in ('Requirements_Enhanced.json', 'Requirements_Base.json'):
        file = root / basename
        if not file.is_file():
            continue
        payload = json.loads(file.read_text(encoding='utf-8-sig'))
        values = payload.get('requirements') if isinstance(payload, dict) else payload
        if isinstance(values, list) and values:
            return [x for x in values if isinstance(x, dict)]
    raise RuntimeError('当前 Run 没有保存 Requirements_Enhanced.json / Requirements_Base.json，无法安全执行对话修改。')


def selected_prompt(model: str, version: str, manifest: dict):
    model = str(model).strip().lower()
    version = str(version).strip().upper()
    route = ROUTES.get(model,{}).get(version)
    if not route:
        raise RuntimeError(f'当前模型 {model} 不支持 Generator {version}。请先在网页选择有效的模型与版本。')
    module, classname = route
    cls = getattr(import_module('src.generation.'+module), classname)
    prompt = getattr(cls, 'SYSTEM_PROMPT', '')
    if not isinstance(prompt, str) or not prompt.strip():
        raise RuntimeError(f'{classname} 缺少 SYSTEM_PROMPT。')
    if (str(manifest.get('model','')).strip().lower()!=model
        or str(manifest.get('generator_prompt_version','')).strip().upper()!=version):
        raise RuntimeError('模型或 Prompt 版本与当前 Run 的原始生成配置不符，禁止交互。')
    expected = str(manifest.get('generator_prompt_sha256','')).strip().lower()
    if expected and sha256(prompt.encode('utf-8')).hexdigest()!=expected:
        raise RuntimeError('Generator Prompt 指纹已改变；已停止对话生成。')
    return prompt


def generate_reply(*, run_dir, model, version, user_text, rows, history, pending,
                   task=None, ui_language="zh"):
    from src.llm.client_factory import create_llm_client
    from .case_context import build_case_context

    run_dir = Path(run_dir)
    en = str(ui_language or "").lower().startswith(("en", "english"))
    manifest = run_manifest(run_dir)
    assert_requested_scope(run_dir, model, version)
    generator_prompt = selected_prompt(model, version, manifest)
    requirements = run_requirements(run_dir)
    target_case_id = str((task or {}).get('target_case_id') or '').strip().upper()
    target_requirement_id = str((task or {}).get('requirement_id') or '').strip().upper()
    if not target_case_id and isinstance(pending, dict):
        target_case_id = str(pending.get('target_case_id') or '').strip().upper()
    if not target_requirement_id and isinstance(pending, dict):
        target_requirement_id = str(pending.get('requirement_id') or '').strip().upper()
    try:
        case_context = build_case_context(
            run_dir=run_dir, manifest=manifest, case_id=target_case_id,
            requirement_id=target_requirement_id, workspace_rows=rows,
            user_text=user_text, history=history, model=model, version=version)
    except Exception as exc:
        # A missing/conflicting Case context is visible to the model and to the
        # human; it is never silently promoted to formal evidence.
        case_context = {'schema_version': 'BANK_UAT_CASE_CONTEXT_V1',
                        'context_error': str(exc), 'target': {'case_id': target_case_id,
                        'requirement_id': target_requirement_id}}
    # Avoid leaking extraneous private run contents; send the selected run's cases/requirements only.
    try:
        from .prompts import requirement_languages as _requirement_languages
        language_map = _requirement_languages(requirements)
    except Exception:  # noqa: BLE001 - missing language map must not block chat
        language_map = {}
    prompt = make_prompt(run_id=str(manifest['run_id']), user_text=user_text,
                         rows=rows, requirements=requirements,
                         history=case_context.get('recent_chat_history', history),
                         pending=pending, model=model, version=version, task=task,
                         case_context=case_context, ui_language=ui_language)
    client = create_llm_client(backend=manifest.get('llm_backend', 'codebuddy_cli'),
                               model=model,
                               setting_sources=str(manifest.get('generator_setting_sources') or 'local'),
                               system_prompt=generator_prompt + CHAT_RULES,
                               language_map=language_map)
    result = client.generate_structured(prompt, ASSISTANT_SCHEMA)
    if not isinstance(result,dict) or result.get('action') not in ('reply','edit','add'):
        raise RuntimeError(
            'The assistant did not return a valid interactive operation.'
            if en else 'CodeBuddy 没有返回有效的交互式助手操作。')
    if result.get('action') == 'edit':
        from .local_review import review_chat_draft
        from . import memory as _chat_memory
        from .repair_controller import repair_chat_draft
        target_id = str((task or {}).get('target_case_id') or result.get('target_case_id') or '')
        reported_target_id = str(result.get('target_case_id') or '')
        candidates = []
        review = review_chat_draft(
            case=result.get('case') or {}, case_id=reported_target_id,
            context=case_context, manifest=manifest)
        candidates.append({'round': 1, 'result': result, 'review': review,
                           'candidate_class': _candidate_class(review)})
        for attempt in (1, 2):
            if _candidate_class(review) == 'PASS':
                break
            if not review.get('repairable'):
                break
            try:
                repaired = repair_chat_draft(
                    client=client, generator_prompt=generator_prompt,
                    manifest=manifest, context=case_context,
                    case=result.get('case') or {}, case_id=target_id,
                    review=review, user_text=user_text, history=history)
                repaired_review = review_chat_draft(
                    case=repaired.get('case') or {}, case_id=target_id,
                    context=case_context, manifest=manifest)
                result = repaired
                result['action'] = 'edit'
                result['_local_review'] = repaired_review
                review = repaired_review
                candidates.append({'round': attempt + 1, 'result': result,
                                   'review': review,
                                   'candidate_class': _candidate_class(review)})
            except Exception as exc:  # noqa: BLE001 - technical stop is not PASS
                review = dict(review)
                review.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                              python_status='PYTHON_TECHNICAL_FAILURE',
                              repair_failure=str(exc),
                              reasons=list(review.get('reasons') or [])
                              + ['Repair 技术失败：%s' % exc])
                candidates.append({'round': attempt + 1, 'result': result,
                                   'review': review,
                                   'candidate_class': _candidate_class(review)})
                break
        chosen = _choose_candidate(candidates)
        if chosen is None:
            raise RuntimeError(
                ('AI Chat produced no PASS or human-reviewable NEED HUMAN edit candidate in three rounds: '
                 if en else
                 'AI Chat 三轮均未产生 PASS 或可人工处理的 NEED HUMAN 候选：')
                + json.dumps(_round_diagnostics(candidates), ensure_ascii=False))
        result = chosen['result']
        review = dict(chosen['review'])
        review['candidate_class'] = chosen['candidate_class']
        review['repair_attempts'] = max(0, len(candidates) - 1)
        review['rounds'] = [
            {'round': item['round'], 'case': item['result'].get('case') or {},
             'review': item['review'], 'candidate_class': item['candidate_class']}
            for item in candidates]
        repair_history = [
            {'attempt': index, 'round': item['round'],
             'candidate_class': item['candidate_class'],
             'v1_sha256': (candidates[index - 1]['review'] or {}).get('draft_sha256'),
             'v2_sha256': item['review'].get('draft_sha256'),
             'v1_decision': (candidates[index - 1]['review'] or {}).get('decision'),
             'v2_decision': item['review'].get('decision'),
             'reason': '；'.join(item['review'].get('reasons') or [])}
            for index, item in enumerate(candidates[1:], start=1)]
        if repair_history:
            result['_repair'] = (repair_history[0] if len(repair_history) == 1
                                 else repair_history)
            result['_repair_history'] = repair_history
        review['context'] = {'workspace_base_version': str(
            (case_context.get('target') or {}).get('workspace_case_sha256') or '')}
        review['review_execution_id'] = _chat_memory.record_review_execution(
            run_dir, review=review, action='edit', target_case_id=target_id,
            requirement_id=str((result.get('case') or {}).get('requirement_id') or ''))
        result['_local_review'] = review
        result['_rounds'] = review['rounds']
        result['action'] = 'edit'
        # The intent layer already bound the selected Case.  Some models omit
        # target_case_id in an otherwise valid edit result; that must not be
        # reported as an empty draft.  A genuinely different reported target is
        # left untouched so the strict validator still rejects it.
        if target_id and not str(result.get('target_case_id') or '').strip():
            result['target_case_id'] = str(target_id).strip().upper()
    if result.get('action') == 'add':
        from .local_review import review_chat_draft
        from . import memory as _chat_memory
        from .repair_controller import repair_chat_draft
        existing_ids = []
        for row in rows:
            value = str(row.get('Test Case ID') or row.get('case_id') or '').strip()
            if value:
                existing_ids.append(value.upper())
        numbers = [int(m.group(1)) for value in existing_ids
                   for m in [re.match(r'^(?:MANUAL|AI)-TC-(\d+)$', value, re.I)] if m]
        new_case_id = f'MANUAL-TC-{(max(numbers) + 1) if numbers else 1:03d}'
        while new_case_id.upper() in existing_ids:
            numbers = [(max(numbers) if numbers else 0) + 1]
            new_case_id = f'MANUAL-TC-{numbers[0]:03d}'
        result['new_case_id'] = new_case_id
        candidates = []
        review = review_chat_draft(
            case=result.get('case') or {}, case_id=new_case_id, context=case_context,
            manifest=manifest, action='add')
        result['_local_review'] = review
        candidates.append({'round': 1, 'result': result, 'review': review,
                           'candidate_class': _candidate_class(review)})
        for attempt in (1, 2):
            if _candidate_class(review) == 'PASS':
                break
            if not review.get('repairable'):
                break
            try:
                repaired = repair_chat_draft(
                    client=client, generator_prompt=generator_prompt,
                    manifest=manifest, context=case_context,
                    case=result.get('case') or {}, case_id=new_case_id,
                    review=review, user_text=user_text, history=history)
                repaired_review = review_chat_draft(
                    case=repaired.get('case') or {}, case_id=new_case_id,
                    context=case_context, manifest=manifest, action='add')
                repaired['action'] = 'add'
                repaired['new_case_id'] = new_case_id
                repaired['_local_review'] = repaired_review
                result = repaired
                review = repaired_review
                candidates.append({'round': attempt + 1, 'result': result,
                                   'review': review,
                                   'candidate_class': _candidate_class(review)})
            except Exception as exc:  # noqa: BLE001 - keep failed candidate visible
                review = dict(review)
                review.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                              python_status='PYTHON_TECHNICAL_FAILURE',
                              repair_failure=str(exc),
                              reasons=list(review.get('reasons') or [])
                              + ['Repair 技术失败：%s' % exc])
                candidates.append({'round': attempt + 1, 'result': result,
                                   'review': review,
                                   'candidate_class': _candidate_class(review)})
                break
        chosen = _choose_candidate(candidates)
        if chosen is None:
            raise RuntimeError(
                ('AI Chat produced no PASS or human-reviewable NEED HUMAN add candidate in three rounds: '
                 if en else
                 'AI Chat 三轮均未产生 PASS 或可人工处理的 NEED HUMAN 新增候选：')
                + json.dumps(_round_diagnostics(candidates), ensure_ascii=False))
        result = chosen['result']
        result['action'] = 'add'
        result['new_case_id'] = new_case_id
        review = dict(chosen['review'])
        review['candidate_class'] = chosen['candidate_class']
        review['repair_attempts'] = max(0, len(candidates) - 1)
        review['rounds'] = [
            {'round': item['round'], 'case': item['result'].get('case') or {},
             'review': item['review'], 'candidate_class': item['candidate_class']}
            for item in candidates]
        review['context'] = {'workspace_base_version': ''}
        review['review_execution_id'] = _chat_memory.record_review_execution(
            run_dir, review=review, action='add', target_case_id=new_case_id,
            requirement_id=str((result.get('case') or {}).get('requirement_id') or ''))
        result['_local_review'] = review
        result['_rounds'] = review['rounds']
    return result, requirements
