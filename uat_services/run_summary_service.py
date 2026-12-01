"""Build the ORIGINAL generation summary for a Run and persist it once.

The summary text logic is the exact app.py implementation extracted into
``uat_services/run_summary.py``.  No model is called, no historical Run is
rewritten: capture only happens for a Run this V2 service launched, and only
when the immutable archive does not exist yet.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

from . import paths, task_context, task_manager
from .run_summary import build_run_summary

_CACHE: dict[str, tuple[tuple, dict]] = {}
_CACHE_LOCK = threading.RLock()


def _log_lines(run_id: str, job: dict | None) -> list[str]:
    if job:
        result = task_manager.read_log(job.get("log_file"), after_line=0, max_lines=100000)
        if result.get("lines"):
            return list(result["lines"])
    folder = paths.run_folder(run_id)
    if folder is None:
        return []
    candidates = [
        folder / "generation_history" / "pipeline.log",
        folder / "logs" / "execution.log",
        folder / "pipeline_stdout.log",
        folder / "pipeline.log",
    ]
    for file in candidates:
        if file.is_file() and not file.is_symlink():
            try:
                return file.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
    return []


def _signature(folder: Path, job: dict | None) -> tuple:
    parts = []
    for file in (folder / "UAT_Final.xlsx", folder / "generation_history" / "pipeline.log",
                 folder / "logs" / "execution.log",
                 folder / "pipeline_stdout.log", folder / "experiment_config.json",
                 folder / "generation_metrics.json", folder / "final_pipeline_status.json",
                 folder / "bank_v1" / "final_validation.json",
                 folder / "bank_v1" / "final_ac_coverage.json",
                 folder / "repair_loop" / "final_classification.json",
                 folder / "repair_loop" / "summary.json"):
        try:
            stat = file.stat()
            parts.extend([stat.st_mtime_ns, stat.st_size])
        except OSError:
            parts.extend([0, 0])
    parts.append(str((job or {}).get("job_id") or ""))
    if job and job.get("log_file"):
        try:
            stat = Path(str(job["log_file"])).stat()
            parts.extend([stat.st_mtime_ns, stat.st_size])
        except OSError:
            parts.extend([0, 0])
    return tuple(parts)


def build_summary_for_run(run_id: str, *, job: dict | None = None) -> dict:
    folder = paths.run_folder(run_id)
    if folder is None:
        return {}
    if job is None:
        job = task_manager.job_for_run(run_id)
    signature = _signature(folder, job)
    with _CACHE_LOCK:
        cached = _CACHE.get(run_id)
        if cached and cached[0] == signature:
            return json.loads(json.dumps(cached[1]))
    context = task_context.load_task_context(run_id)
    if job is None:
        job = task_manager.job_for_run(run_id)
    lines = _log_lines(run_id, job)
    input_name = str(context.get("input_name") or "")
    manifest = paths.read_json(folder / "experiment_config.json", {}) or {}
    if not input_name:
        input_name = str(manifest.get("input_file_name") or "")
    return_code = 0
    if job and job.get("return_code") is not None:
        try:
            return_code = int(job.get("return_code") or 0)
        except (TypeError, ValueError):
            return_code = 0
    elif not (folder / "UAT_Final.xlsx").is_file():
        return_code = 1
    summary = build_run_summary(lines, input_name, return_code)
    if not isinstance(summary, dict):
        return {}
    summary["run_id"] = str(run_id)
    summary["run_output_dir"] = paths.relative_to_project(folder)
    final = folder / "UAT_Final.xlsx"
    initial = folder / "UAT_Initial.xlsx"
    if final.is_file():
        summary["final_excel_file"] = paths.relative_to_project(final)
        summary.setdefault("pipeline_completed", True)
    if initial.is_file():
        summary["initial_excel_file"] = paths.relative_to_project(initial)
    gate_for_status = paths.read_json(
        folder / "final_pipeline_status.json", {}) or {}
    if not summary.get("final_pipeline_status") \
            or str(summary.get("final_pipeline_status")) == "LEGACY_UNVERIFIED":
        summary["final_pipeline_status"] = str(
            gate_for_status.get("pipeline_status") or "")
        if not summary.get("graph_status"):
            summary["graph_status"] = str(
                gate_for_status.get("gate_status") or "")

    # The log-based values are authoritative when present.  For a Run whose log
    # was not archived, fill only the factual presence/count fields from the
    # Run's own immutable artifacts (never a model call, never a guess).
    try:
        from . import case_store
        if not summary.get("final_test_case_count") and final.is_file():
            _, rows = case_store.read_workbook(final)
            summary["final_test_case_count"] = len(rows)
        if not summary.get("initial_test_case_count") and initial.is_file():
            _, rows = case_store.read_workbook(initial)
            summary["initial_test_case_count"] = len(rows)
    except Exception:  # noqa: BLE001
        pass
    if not summary.get("requirement_count"):
        for name in ("Requirements_Verified_Enhanced.json", "Requirements_Enhanced.json",
                     "Requirements_Base.json"):
            payload = paths.read_json(folder / name, None)
            items = payload.get("requirements") if isinstance(payload, dict) else payload
            if isinstance(items, list) and items:
                summary["requirement_count"] = len(items)
                summary["requirement_ids"] = [str(item.get("requirement_id") or "")
                                              for item in items if isinstance(item, dict)]
                break
    if summary.get("final_coverage_rate") is None:
        coverage = paths.read_json(folder / "bank_v1" / "final_ac_coverage.json", {}) or {}
        rate = coverage.get("requirement_coverage_rate")
        if rate is None:
            rate = coverage.get("final_coverage_rate")
        if rate is not None:
            summary["final_coverage_rate"] = rate
    # Structured artifact enrichment.  These are factual Run-local files; no
    # value is invented and missing token usage remains UNKNOWN, not zero.
    manifest = paths.read_json(folder / "experiment_config.json", {}) or {}
    metrics = paths.read_json(folder / "generation_metrics.json", {}) or {}
    gate = paths.read_json(folder / "final_pipeline_status.json", {}) or {}
    validation = paths.read_json(folder / "bank_v1" / "final_validation.json", {}) or {}
    classification = paths.read_json(
        folder / "repair_loop" / "final_classification.json", {}) or {}
    repair_summary = paths.read_json(folder / "repair_loop" / "summary.json", {}) or {}
    coverage = paths.read_json(
        folder / "bank_v1" / "final_ac_coverage.json", {}) or {}
    react_trace = paths.read_json(
        folder / "bank_v1" / "react_tool_trace.json", {}) or {}

    def _fill(key, value):
        if value is None:
            return
        if key not in summary or summary.get(key) in (None, ""):
            summary[key] = value

    _fill("model", manifest.get("model") or metrics.get("model"))
    _fill("backend", manifest.get("llm_backend"))
    _fill("generator_prompt_version", manifest.get("generator_prompt_version"))
    _fill("source_requirement_mode", manifest.get("source_requirement_mode"))
    _fill("final_gate_status", gate.get("gate_status"))
    _fill("graph_status", (gate.get("checks") or {}).get("graph"))
    _fill("python_quality_status", (gate.get("checks") or {}).get("python_quality"))
    _fill("validator_status", (gate.get("checks") or {}).get("validator"))
    _fill("reviewer_status", (gate.get("checks") or {}).get("reviewer"))
    _fill("repair_status", (gate.get("checks") or {}).get("repair"))
    _fill("formal_ac_count", coverage.get("total_formal_acs"))
    _fill("initial_test_case_count", metrics.get("initial_case_count"))
    _fill("final_test_case_count", metrics.get("final_case_count"))
    _fill("initial_coverage_rate", metrics.get("initial_coverage_pct"))
    _fill("final_coverage_rate", metrics.get("final_coverage_pct"))
    _fill("requirement_count", metrics.get("requirement_count"))
    _fill("repair_rounds", metrics.get("repair_rounds"))
    _fill("repair_batch_count", metrics.get("repair_batch_count"))
    _fill("react_model_calls", react_trace.get("model_turns_used"))
    _fill("react_tool_calls", react_trace.get("tool_actions_executed"))
    _fill("validator_counts_v1", validation.get("counts"))
    _fill("validator_counts_v2", validation.get("counts_v2"))
    _fill("validator_counts_evidence_v1", validation.get("evidence_counts"))
    if isinstance(classification, dict):
        counts = dict(classification.get("counts") or {})
        if not counts:
            for row in (classification.get("cases") or {}).values():
                key = str((row or {}).get("classification") or "")
                if key:
                    counts[key] = counts.get(key, 0) + 1
        for name in ("PASS", "FALSE", "NEED_HUMAN", "NOT_RUN"):
            counts.setdefault(name, 0)
        _fill("case_classification_counts", counts)
        _fill("pass_count", counts.get("PASS"))
        _fill("false_count", counts.get("FALSE"))
        _fill("need_human_count", counts.get("NEED_HUMAN"))
        _fill("not_run_count", counts.get("NOT_RUN"))
    if isinstance(repair_summary, dict):
        rounds = repair_summary.get("rounds") or []
        if not summary.get("repair_rounds") and isinstance(rounds, list):
            summary["repair_rounds"] = len(rounds)
        if not summary.get("repair_batch_count"):
            summary["repair_batch_count"] = sum(
                int((row or {}).get("batch_count") or 0) for row in rounds
                if isinstance(row, dict))
    if "repair_rounds" not in summary or summary.get("repair_rounds") is None:
        summary["repair_rounds"] = 0
    if "repair_batch_count" not in summary or summary.get("repair_batch_count") is None:
        summary["repair_batch_count"] = 0
    usage = metrics.get("usage") or {}
    input_tokens = usage.get("input_tokens")
    output_tokens = usage.get("output_tokens")
    reasoning_tokens = usage.get("reasoning_tokens")
    _fill("ai_call_total", usage.get("recorded_successful_calls"))
    _fill("model_stage_attempts", sum(
        int((value or {}).get("attempts") or 0)
        for value in ((metrics.get("stage_timings") or {}).get("by_stage") or {}).values()
        if isinstance(value, dict)))
    _fill("input_tokens", input_tokens)
    _fill("output_tokens", output_tokens)
    _fill("reasoning_tokens", reasoning_tokens)
    if input_tokens is not None and output_tokens is not None:
        # Reasoning is already included in provider output tokens; do not add it.
        summary["total_tokens"] = int(input_tokens) + int(output_tokens)
        summary["token_usage_status"] = "RECORDED"
    else:
        summary["token_usage_status"] = "UNKNOWN"
    _fill("wall_elapsed_seconds", metrics.get("wall_elapsed_seconds"))
    _fill("traceability_status", coverage.get("candidate_coverage_status")
          or (gate.get("coverage") or {}).get("status"))
    _fill("quality_score", summary.get("quality_score"))
    if summary.get("quality_score") is None:
        try:
            from . import case_scoring
            for _job in case_scoring.list_jobs(limit=100):
                if str(_job.get("source_label") or "") != str(run_id):
                    continue
                _scored = case_scoring.result(str(_job.get("job_id") or ""))
                _rows = [row for row in (_scored.get("results") or [])
                         if isinstance(row, dict)]
                _max = sum(float(row.get("max_score") or 0) for row in _rows)
                _total = sum(float(row.get("total_score") or 0) for row in _rows)
                if _max:
                    summary["quality_score"] = round(_total / _max * 100, 2)
                    summary["quality_score_source"] = (
                        "scoring_jobs/%s" % _job.get("job_id"))
                    summary["quality_scored_cases"] = len(_rows)
                    break
        except Exception:  # noqa: BLE001 - scoring is optional
            pass
    summary.setdefault("stats_source", "generation_metrics + final_gate + bank artifacts")

    summary["artifact_filled_fields"] = [
        key for key in ("final_test_case_count", "initial_test_case_count",
                        "requirement_count", "final_coverage_rate",
                        "formal_ac_count", "repair_rounds",
                        "repair_batch_count", "input_tokens", "output_tokens")
        if summary.get(key) not in (None, "", 0, [])
    ]
    summary["summary_source"] = "v2_original_log"
    with _CACHE_LOCK:
        if len(_CACHE) > 200:
            _CACHE.clear()
        _CACHE[run_id] = (signature, summary)
    return json.loads(json.dumps(summary))


def capture_if_needed(run_id: str, *, job: dict | None = None) -> dict:
    """Write the original summary archive ONCE for a successfully finished Run."""
    from src.uat_chat.generation_archive import capture_original_generation
    folder = paths.run_folder(run_id)
    if folder is None:
        return {"captured": False, "reason": "RUN_NOT_FOUND"}
    archive = folder / "generation_history" / "completion_summary.json"
    if archive.is_file():
        return {"captured": False, "reason": "ALREADY_ARCHIVED"}
    if folder.name != str(run_id):
        return {"captured": False, "reason": "RENAMED_FOLDER_IDENTITY"}
    final = folder / "UAT_Final.xlsx"
    if not final.is_file() or final.is_symlink():
        return {"captured": False, "reason": "NO_FINAL_EXCEL"}
    if not (folder / "generation_metrics.json").is_file():
        return {"captured": False, "reason": "METRICS_NOT_READY"}
    summary = build_summary_for_run(run_id, job=job)
    if not summary or summary.get("pipeline_completed") is not True:
        return {"captured": False, "reason": "NOT_COMPLETED"}
    lines = _log_lines(run_id, job)
    try:
        captured = capture_original_generation(paths.PROJECT_ROOT, summary, lines)
    except (OSError, ValueError, TypeError) as exc:
        return {"captured": False, "reason": "CAPTURE_FAILED: %s" % exc}
    if captured:
        try:
            task_context.update_stage(run_id, task_context.STAGE_COMPLETED,
                                      pipeline_status=str(summary.get("final_pipeline_status") or "COMPLETED"))
        except OSError:
            pass
    return {"captured": bool(captured), "reason": "OK" if captured else "REFUSED"}


def summarize_failure(run_id: str, *, job: dict | None = None) -> dict:
    from .run_summary import _uat_classify_failure
    summary = build_summary_for_run(run_id, job=job)
    reason = _uat_classify_failure(str(summary.get("final_pipeline_status") or "") or "")
    return {"summary": summary, "failure_class": reason}
