"""Original app.py generation summary implementation (no Streamlit).

Extracted verbatim by tools-style AST copy from app.py so the FastAPI service
can produce the SAME history summary as the Streamlit page.  Do not edit the
function bodies here; update app.py and re-extract if the original changes.
"""
from __future__ import annotations

import json
import math
import os
import re
from datetime import datetime
from pathlib import Path

from . import paths

PROJECT_ROOT = paths.PROJECT_ROOT
RUNS_DIR = paths.RUNS_DIR
UPLOAD_DIR = paths.UPLOAD_DIR


def _last_log_value(
    lines,
    marker
):
    """
    从日志末尾向前寻找 marker，
    返回 marker 后面的文本。
    """

    for log_line in reversed(lines):

        if marker in log_line:

            return (
                log_line
                .split(
                    marker,
                    1
                )[-1]
                .strip()
            )

    return ""


def _parse_int_value(
    value,
    default=0
):
    match = re.search(
        r"-?\d+",
        str(value)
    )

    if not match:
        return default

    return int(
        match.group(0)
    )


def _parse_float_value(
    value,
    default=0.0
):
    match = re.search(
        r"-?\d+(?:\.\d+)?",
        str(value)
    )

    if not match:
        return default

    return float(
        match.group(0)
    )


def _parse_list_value(
    value
):
    if not value:
        return []

    try:

        parsed = ast.literal_eval(
            value
        )

        if isinstance(
            parsed,
            list
        ):
            return [
                str(item)
                for item in parsed
            ]

    except Exception:
        pass

    return []


def _parse_requirement_gaps_from_logs(
    lines
):
    """
    解析 Generator 输出的 Requirement Gap。

    日志格式：
    [Generator] Requirement Gap:
    REQ-xxx | Full/Partial | reason | Missing: ...
    """

    gaps = []
    seen = set()

    marker = "[Generator] Requirement Gap:"

    for line in lines:

        if marker not in line:
            continue

        body = (
            line.split(
                marker,
                1
            )[-1]
            .strip()
        )

        parts = [
            part.strip()
            for part in body.split("|")
        ]

        if len(parts) < 3:
            continue

        requirement_id = parts[0]
        gap_scope = parts[1]
        reason = parts[2]

        missing_information = ""

        for part in parts[3:]:

            if part.startswith(
                "Missing:"
            ):
                missing_information = (
                    part.split(
                        "Missing:",
                        1
                    )[-1]
                    .strip()
                )

        key = (
            requirement_id,
            gap_scope,
            reason,
            missing_information
        )

        if key in seen:
            continue

        seen.add(
            key
        )

        gaps.append({
            "requirement_id": requirement_id,
            "gap_scope": gap_scope,
            "reason": reason,
            "missing_information": missing_information,
        })

    return gaps


def _parse_duplicate_findings_from_logs(
    lines
):
    """
    从 Reviewer / Review History 日志中提取
    Duplicate / Similar 类问题。

    这里只用于网页展示，不改变 Reviewer 的判定结果。
    """

    findings = []
    seen = set()
    last_finding = None

    for line in lines:
        stripped = str(line).strip()
        if stripped.startswith(("Description:", "Suggestion:")) and last_finding is not None:
            extra = stripped.split(':', 1)[1].strip()
            if extra and extra not in last_finding['detail']:
                last_finding['detail'] = (last_finding['detail'] + ' | ' + stripped).strip(' |')
            continue
        last_finding = None

        lowered = line.lower()

        if (
            "duplicate" not in lowered
            and
            "similar" not in lowered
        ):
            continue

        if "issue:" not in lowered:
            continue

        body = (
            line.split(
                "Issue:",
                1
            )[-1]
            .strip()
        )

        parts = [
            part.strip()
            for part in body.split("|")
        ]

        requirement_id = (
            parts[0]
            if len(parts) >= 1
            else ""
        )

        test_case_id = (
            parts[1]
            if len(parts) >= 2
            else ""
        )

        issue_type = (
            parts[2]
            if len(parts) >= 3
            else "Duplicate / Similar"
        )

        detail_parts = (
            parts[3:]
            if len(parts) >= 4
            else []
        )

        detail = " | ".join(
            detail_parts
        )

        key = (
            requirement_id,
            test_case_id,
            issue_type
        )

        if key in seen:
            continue

        seen.add(
            key
        )

        finding = {
            "requirement_id": requirement_id,
            "test_case_id": test_case_id,
            "issue_type": issue_type,
            "detail": detail,
        }
        findings.append(finding)
        last_finding = finding

    return findings


def _resolve_project_file(
    path_value
):
    """
    把 ai_main.py 日志中的文件路径转换为本机绝对路径。

    允许：
    - 相对项目根目录路径
    - 已经是绝对路径的路径

    同时限制最终文件必须位于当前项目目录内，
    避免下载按钮误读项目外文件。
    """

    if not path_value:
        return None

    candidate = Path(
        str(path_value).strip()
    )

    if not candidate.is_absolute():

        candidate = (
            PROJECT_ROOT
            / candidate
        )

    try:

        resolved = candidate.resolve()

        resolved.relative_to(
            PROJECT_ROOT.resolve()
        )

    except Exception:
        return None

    return resolved


def build_run_summary(
    lines,
    input_file_name,
    return_code
):
    """
    根据 ai_main.py 最终日志，
    生成可以长期显示在网页上的任务摘要。
    """

    requirement_count = _parse_int_value(
        _last_log_value(
            lines,
            "处理 Requirement 数量："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "本次处理 Requirement 数量："
            )
        )
    )

    requirement_ids = _parse_list_value(
        _last_log_value(
            lines,
            "本次 Requirement："
        )
    )

    requirement_source_mode = (
        _last_log_value(
            lines,
            "Requirement Source Mode："
        )
        or "AUTO_ENHANCED"
    )

    initial_test_case_count = _parse_int_value(
        _last_log_value(
            lines,
            "Initial UAT 数量："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "Generator Agent Initial Test Case 数量："
            ),
            default=_parse_int_value(
                _last_log_value(
                    lines,
                    "[LangGraph] Generated Test Case Count:"
                )
            )
        )
    )

    final_test_case_count = _parse_int_value(
        _last_log_value(
            lines,
            "Final UAT 数量："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "Selective Repair 后 Final Test Case 数量："
            ),
            default=_parse_int_value(
                _last_log_value(
                    lines,
                    "当前保留 AI Test Case 数量："
                )
            )
        )
    )

    graph_execution_status = (
        _last_log_value(
            lines,
            "Graph Execution Status："
        )
        or
        (
            "COMPLETED"
            if return_code == 0
            else "FAILED"
        )
    )

    # graph_status 保留为“语义质量门状态”，用于兼容旧历史。
    # 不再把 FAIL 解读为程序执行失败。
    graph_status = (
        _last_log_value(
            lines,
            "Graph Semantic Quality Gate："
        )
        or
        _last_log_value(
            lines,
            "Graph 最终状态："
        )
        or
        _last_log_value(
            lines,
            "Batch Graph 最终状态："
        )
        or
        "UNKNOWN"
    )

    initial_coverage_rate = _parse_float_value(
        _last_log_value(
            lines,
            "Initial Requirement Coverage："
        )
    )

    final_coverage_rate = _parse_float_value(
        _last_log_value(
            lines,
            "Final Requirement Coverage："
        ),
        default=_parse_float_value(
            _last_log_value(
                lines,
                "Requirement Coverage："
            )
        )
    )

    python_quality_pass = _parse_int_value(
        _last_log_value(
            lines,
            "Python Quality PASS："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "质量检查通过："
            )
        )
    )

    python_quality_fail = _parse_int_value(
        _last_log_value(
            lines,
            "Python Quality FAIL："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "质量检查失败："
            )
        )
    )

    reviewer_status = (
        _last_log_value(
            lines,
            "Final Reviewer Agent Semantic Review："
        )
        or
        _last_log_value(
            lines,
            "Final Batch Semantic Review："
        )
        or
        "UNKNOWN"
    )

    review_attempts = _parse_int_value(
        _last_log_value(
            lines,
            "总 Review Attempt："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "总 Review Attempt 数量："
            )
        )
    )

    repair_count = _parse_int_value(
        _last_log_value(
            lines,
            "Selective Repair 次数："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "Selective Repair Count:"
            )
        )
    )

    deleted_count = _parse_int_value(
        _last_log_value(
            lines,
            "自动删除 Test Case 数量："
        )
    )

    deleted_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Deleted Test Case IDs:"
        )
    )

    manual_review_ids = _parse_list_value(
        _last_log_value(
            lines,
            "需要 Manual Review 的 Test Case："
        )
        or
        _last_log_value(
            lines,
            "Manual Review Test Case IDs:"
        )
    )

    semantic_issue_count = _parse_int_value(
        _last_log_value(
            lines,
            "Semantic Review Issue 数量："
        )
    )

    # 实际执行的 Rewrite Case 数量。
    # 新版 Batch Repair 每 5 条最多只调用 1 次大模型，
    # 因此 Rewrite Case 数与 AI 调用次数必须分开统计。
    rewritten_count_values = [
        _parse_int_value(
            log_line.split(
                "[LangGraph] Rewritten Count:",
                1
            )[-1]
        )
        for log_line in lines
        if "[LangGraph] Rewritten Count:" in log_line
    ]

    if rewritten_count_values:
        executed_rewrite_count = sum(
            rewritten_count_values
        )
    else:
        # 兼容旧日志。
        executed_rewrite_count = sum(
            1
            for log_line in lines
            if "[LangGraph] Rewriting:" in log_line
        )

    repair_batch_count = sum(
        1
        for log_line in lines
        if (
            "[LangGraph] Repair Batch "
            in log_line
            and "| Targets:" in log_line
        )
    )

    ai_call_source_counts = {}

    # 新版 CodeBuddyClient 会在真正启动 CLI 前记录 Call Attempt，
    # 因此 Timeout Retry / 失败尝试也能计入真实调用次数。
    for log_line in lines:
        if (
            "[CodeBuddy] Call Attempt #"
            not in log_line
            or "| Source:" not in log_line
        ):
            continue

        source = (
            log_line.split(
                "| Source:",
                1
            )[-1]
            .strip()
        )

        if not source:
            continue

        ai_call_source_counts[source] = (
            ai_call_source_counts.get(
                source,
                0
            )
            + 1
        )

    # 兼容旧日志：没有 Call Attempt 时退回 Usage 成功调用记录。
    if not ai_call_source_counts:
        for log_line in lines:
            marker = "[CodeBuddy Usage] Source:"

            if marker not in log_line:
                continue

            source = (
                log_line.split(
                    marker,
                    1
                )[-1]
                .strip()
            )

            if not source:
                continue

            ai_call_source_counts[source] = (
                ai_call_source_counts.get(
                    source,
                    0
                )
                + 1
            )

    ai_call_total = sum(
        ai_call_source_counts.values()
    )

    requirement_gaps = (
        _parse_requirement_gaps_from_logs(
            lines
        )
    )

    full_gap_requirement_ids = list(
        dict.fromkeys(
            str(
                gap.get(
                    "requirement_id",
                    ""
                )
                or ""
            ).strip()
            for gap in requirement_gaps
            if (
                isinstance(gap, dict)
                and str(
                    gap.get(
                        "gap_scope",
                        ""
                    )
                    or ""
                ).strip()
                == "Full"
                and str(
                    gap.get(
                        "requirement_id",
                        ""
                    )
                    or ""
                ).strip()
            )
        )
    )

    full_gap_count = len(
        full_gap_requirement_ids
    )

    executable_requirement_count = max(
        0,
        int(
            requirement_count
            or 0
        )
        - full_gap_count
    )

    raw_covered_requirement_count = max(
        0,
        min(
            int(
                requirement_count
                or 0
            ),
            int(
                round(
                    float(
                        final_coverage_rate
                        or 0.0
                    )
                    * int(
                        requirement_count
                        or 0
                    )
                    / 100.0
                )
            )
        )
    )

    executable_covered_requirement_count = min(
        executable_requirement_count,
        raw_covered_requirement_count
    )

    executable_coverage_rate = (
        round(
            executable_covered_requirement_count
            / executable_requirement_count
            * 100.0,
            2
        )
        if executable_requirement_count > 0
        else None
    )

    duplicate_findings = (
        _parse_duplicate_findings_from_logs(
            lines
        )
    )

    # 最终 Reviewer 仍待处理的建议。
    # 这和前面已经实际执行过的 Selective Repair 分开统计。
    final_pending_rewrite_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Rewrite IDs:"
        )
    )

    final_pending_delete_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Delete IDs:"
        )
    )

    final_pending_manual_review_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Manual Review IDs:"
        )
    )

    final_pending_requirement_manual_review_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Requirement Manual Review IDs:"
        )
        or
        _last_log_value(
            lines,
            "需要 Requirement-level Manual Review："
        )
    )

    rewrite_targets = _parse_list_value(
        _last_log_value(
            lines,
            "[LangGraph] Rewrite Targets:"
        )
    )

    delete_targets = _parse_list_value(
        _last_log_value(
            lines,
            "[LangGraph] Delete Targets:"
        )
    )

    manual_targets = _parse_list_value(
        _last_log_value(
            lines,
            "[LangGraph] Manual Review Targets:"
        )
    )

    run_output_dir = (
        _last_log_value(
            lines,
            "运行结果目录："
        )
        or
        _last_log_value(
            lines,
            "本次结果目录："
        )
    )

    initial_excel_file = (
        _last_log_value(
            lines,
            "Initial Excel 文件："
        )
        or
        _last_log_value(
            lines,
            "✅ Initial Excel 导出成功："
        )
    )

    final_excel_file = (
        _last_log_value(
            lines,
            "Final Excel 文件："
        )
        or
        _last_log_value(
            lines,
            "✅ Final Excel 导出成功："
        )
    )

    _backend_gate_dir = _resolve_project_file(run_output_dir)
    backend_final_gate = _load_backend_final_gate(_backend_gate_dir)
    final_status_source = (
        "BACKEND_FINAL_GATE" if backend_final_gate
        else "LEGACY_LOG_INFERENCE")

    has_pending_auto_fix = bool(
        final_pending_rewrite_ids
        or final_pending_delete_ids
    )

    has_manual_or_gap = bool(
        final_pending_manual_review_ids
        or final_pending_requirement_manual_review_ids
        or requirement_gaps
    )

    if backend_final_gate:
        final_pipeline_status = str(
            backend_final_gate.get("pipeline_status") or "NEEDS_REVIEW")
    elif (
        return_code != 0
        or str(
            graph_execution_status
        ).upper() == "FAILED"
    ):
        final_pipeline_status = "EXECUTION_FAILED"
    elif has_pending_auto_fix:
        final_pipeline_status = "NEEDS_REPAIR"
    elif (
        has_manual_or_gap
        or semantic_issue_count > 0
    ):
        final_pipeline_status = "COMPLETED_WITH_GAPS"
    else:
        # A legacy Run has no backend Final Gate.  Excel existence or old log
        # inference must not be presented as a newly verified PASS.
        final_pipeline_status = "LEGACY_UNVERIFIED"

    return {
        "pipeline_completed": (
            return_code == 0
        ),
        "input_file": (
            input_file_name
        ),
        "requirement_count": (
            requirement_count
        ),
        "requirement_ids": (
            requirement_ids
        ),
        "requirement_source_mode": (
            requirement_source_mode
        ),
        "initial_test_case_count": (
            initial_test_case_count
        ),
        "final_test_case_count": (
            final_test_case_count
        ),
        "graph_execution_status": (
            graph_execution_status
        ),
        "graph_status": (
            graph_status
        ),
        "final_pipeline_status": (
            final_pipeline_status
        ),
        "backend_final_gate": backend_final_gate,
        "final_status_source": final_status_source,
        "initial_coverage_rate": (
            initial_coverage_rate
        ),
        "final_coverage_rate": (
            final_coverage_rate
        ),
        "python_quality_pass": (
            python_quality_pass
        ),
        "python_quality_fail": (
            python_quality_fail
        ),
        "reviewer_status": (
            reviewer_status
        ),
        "review_attempts": (
            review_attempts
        ),
        "repair_count": (
            repair_count
        ),
        "repair_batch_count": (
            repair_batch_count
        ),
        "deleted_count": (
            deleted_count
        ),
        "deleted_ids": (
            deleted_ids
        ),
        "manual_review_ids": (
            manual_review_ids
        ),
        "semantic_issue_count": (
            semantic_issue_count
        ),
        "executed_rewrite_count": (
            executed_rewrite_count
        ),
        "ai_call_total": (
            ai_call_total
        ),
        "ai_call_source_counts": (
            ai_call_source_counts
        ),
        "requirement_gaps": (
            requirement_gaps
        ),
        "full_gap_requirement_ids": (
            full_gap_requirement_ids
        ),
        "full_gap_count": (
            full_gap_count
        ),
        "executable_requirement_count": (
            executable_requirement_count
        ),
        "executable_coverage_rate": (
            executable_coverage_rate
        ),
        "duplicate_findings": (
            duplicate_findings
        ),
        "final_pending_rewrite_ids": (
            final_pending_rewrite_ids
        ),
        "final_pending_delete_ids": (
            final_pending_delete_ids
        ),
        "final_pending_manual_review_ids": (
            final_pending_manual_review_ids
        ),
        "final_pending_requirement_manual_review_ids": (
            final_pending_requirement_manual_review_ids
        ),
        "rewrite_targets": (
            rewrite_targets
        ),
        "delete_targets": (
            delete_targets
        ),
        "manual_targets": (
            manual_targets
        ),
        "run_output_dir": (
            run_output_dir
        ),
        "initial_excel_file": (
            initial_excel_file
        ),
        "final_excel_file": (
            final_excel_file
        ),
        "document_parsed": any(
            "文档解析成功"
            in log_line
            for log_line in lines
        ),
        "python_requirement_extraction_completed": any(
            (
                "Python 初步提取 Requirement 数量"
                in log_line
            )
            or
            (
                "提取 Requirement 数量"
                in log_line
                and
                "AI 语义增强后"
                not in log_line
            )
            for log_line in lines
        ),
        "ai_requirement_extraction_completed": any(
            "AI Requirement Extraction 完成"
            in log_line
            for log_line in lines
        ),
        "requirement_validation_completed": any(
            "有效 Requirement 数量"
            in log_line
            for log_line in lines
        ),
        "generator_completed": any(
            "[LangGraph] Generated Test Case Count:"
            in log_line
            for log_line in lines
        ),
        "python_quality_completed": any(
            "[LangGraph] Python Quality PASS:"
            in log_line
            for log_line in lines
        ),
        "reviewer_completed": any(
            "[LangGraph] Semantic Review Passed:"
            in log_line
            for log_line in lines
        ),
        "coverage_completed": any(
            "AI Coverage Analysis"
            in log_line
            for log_line in lines
        ),
        "traceability_completed": any(
            "AI Traceability Matrix"
            in log_line
            for log_line in lines
        ),
        "initial_excel_completed": any(
            "Initial Excel 导出成功"
            in log_line
            for log_line in lines
        ),
        "final_excel_completed": any(
            "Final Excel 导出成功"
            in log_line
            for log_line in lines
        )
    }


def _uat_classify_failure(message):
    """把原始错误归类成「哪个环节 + 什么类型」，只做归类，不编造原因。"""
    text = str(message or '')
    low = text.lower()
    if '403' in low or 'insufficient' in low or 'quota' in low or '余额' in text:
        return ('模型调用失败 · 账户额度不足（HTTP 403）',
                '这是 API 账户余额/额度问题，与已生成的 Run 文件无关；充值或更换 Key 后重试。')
    if '401' in low or 'unauthorized' in low or 'invalid api key' in low or 'api key' in low:
        return ('模型调用失败 · API Key 无效或缺失',
                '检查环境变量/配置中的 API Key 是否有效。')
    if '429' in low or 'rate limit' in low:
        return ('模型调用失败 · 触发限流（HTTP 429）',
                '稍后重试，或降低并发/批次大小。')
    if 'timeout' in low or 'timed out' in low:
        return ('模型调用超时', '稍后重试；必要时减小单批需求数量。')
    if 'connect' in low or 'network' in low or 'ssl' in low or 'proxy' in low:
        return ('网络连接失败', '检查网络、代理或防火墙设置。')
    if ('json' in low and ('parse' in low or 'decode' in low)) or 'schema' in low:
        return ('模型输出格式错误', '重试；持续出现时更换模型或检查 Prompt 版本。')
    return ('生成阶段报错', '查看下面的原始错误文本定位具体原因。')


_BACKEND_FINAL_GATE_STATUSES = {
    "PASS", "COMPLETED_WITH_GAPS", "COMPLETED_WITH_REVIEW", "INCOMPLETE",
    "NEEDS_REVIEW", "TECHNICAL_FAILURE", "EXECUTION_FAILED",
}


def _load_backend_final_gate(folder):
    """Read the backend Final Gate only from the verified Run folder."""
    if folder is None:
        return None
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        return None
    path = folder / "final_pipeline_status.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, UnicodeError):
        return None
    if not isinstance(payload, dict):
        return None
    status = str(payload.get("pipeline_status") or "").upper()
    if status not in _BACKEND_FINAL_GATE_STATUSES:
        return None
    return payload


__all__ = ['build_run_summary', '_uat_classify_failure']
__extracted_helpers__ = ['_last_log_value', '_parse_int_value', '_parse_float_value', '_parse_list_value', '_parse_requirement_gaps_from_logs', '_parse_duplicate_findings_from_logs', '_resolve_project_file', 'build_run_summary', '_uat_classify_failure', '_load_backend_final_gate']
