"""Read-only Run discovery, metadata and on-demand detail.

The history list is built from lightweight metadata only: folder identity,
manifest, final-gate status and file presence.  Workbooks, chats, evidence and
scores are read only when one specific Run is requested.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from . import paths, task_context

_LOCK = threading.RLock()
_MANIFEST_CACHE: dict[str, tuple[tuple[int, int], dict]] = {}
_DETAIL_CACHE: dict[str, tuple[tuple, dict]] = {}
CACHE_TTL_SECONDS = 30.0


def _display_name(folder: Path, run_id: str) -> str:
    """Read the optional UI label; it is never used as a business key."""
    file = folder / "uat_chat" / "run_display_name.json"
    if not file.is_file() or file.is_symlink():
        return ""
    data = paths.read_json(file, {})
    if not isinstance(data, dict) or str(data.get("run_id")) != str(run_id):
        return ""
    return str(data.get("display_name") or "")[:120]


def _manifest(folder: Path) -> dict:
    file = folder / "experiment_config.json"
    try:
        stat = file.stat()
    except OSError:
        return {}
    key = str(file)
    signature = (stat.st_mtime_ns, stat.st_size)
    with _LOCK:
        cached = _MANIFEST_CACHE.get(key)
        if cached and cached[0] == signature:
            return cached[1]
    data = paths.read_json(file, {})
    data = data if isinstance(data, dict) else {}
    with _LOCK:
        if len(_MANIFEST_CACHE) > 600:
            _MANIFEST_CACHE.clear()
        _MANIFEST_CACHE[key] = (signature, data)
    return data


def _final_status(folder: Path) -> dict:
    data = paths.read_json(folder / "final_pipeline_status.json", {})
    return data if isinstance(data, dict) else {}


def _status_of(folder: Path, has_final: bool, context: dict) -> tuple[str, str]:
    """completed | failed | incomplete, plus the reason code."""
    if has_final:
        return "completed", ""
    final = _final_status(folder)
    pipeline_status = str(final.get("pipeline_status") or "").upper()
    if pipeline_status:
        if pipeline_status in ("TECHNICAL_FAILURE", "EXECUTION_FAILED", "FAILED"):
            reasons = final.get("blocking_reasons") or []
            code = ""
            if isinstance(reasons, list) and reasons and isinstance(reasons[0], dict):
                code = str(reasons[0].get("code") or "")
            return "failed", code or pipeline_status
        return "incomplete", pipeline_status
    stage = str(context.get("stage") or "").upper()
    if stage == task_context.STAGE_FAILED:
        return "failed", "TASK_FAILED"
    if stage in (task_context.STAGE_PREFLIGHT, task_context.STAGE_WAITING,
                 task_context.STAGE_CLARIFICATION_REVIEW,
                 task_context.STAGE_CLARIFICATION_APPROVED,
                 task_context.STAGE_PREFLIGHT_CONFIRMED,
                 task_context.STAGE_RUNNING):
        return "incomplete", stage
    return "incomplete", "NO_FINAL_EXCEL"


def _has_generation_evidence(folder: Path, run) -> bool:
    """A formal History entry needs a real generation lifecycle, not Preflight only."""
    if getattr(run, "has_final_excel", False):
        return True
    for name in ("UAT_Initial.xlsx", "final_pipeline_status.json",
                 "generation_plan.json"):
        if (folder / name).is_file():
            return True
    batches = folder / "generation_batches"
    try:
        if batches.is_dir() and any(batches.iterdir()):
            return True
    except OSError:
        pass
    log = folder / "logs" / "execution.log"
    try:
        return log.is_file() and log.stat().st_size > 0
    except OSError:
        return False


def _scan() -> list[dict]:
    from src.uat_chat.archive import list_all_runs
    runs = list_all_runs(paths.RUNS_DIR, limit=100000)
    contexts = {str(item.get("run_id") or ""): item
                for item in task_context.list_task_contexts()}
    items = []
    for run in runs:
        folder = Path(run.run_dir)
        if not _has_generation_evidence(folder, run):
            continue
        manifest = _manifest(folder)
        context = contexts.get(run.run_id, {})
        status, reason = _status_of(folder, run.has_final_excel, context)
        items.append({
            "run_id": run.run_id,
            # Existing manually renamed folders keep their manifest-verified
            # Run ID; the differing folder name is only a display fallback.
            "display_name": (_display_name(folder, run.run_id)
                              or (folder.name if folder.name != run.run_id else "")),
            "folder_name": folder.name,
            "generated_at": run.generated_at.isoformat(timespec="seconds"),
            "status": status,
            "status_reason": reason,
            "has_final_excel": bool(run.has_final_excel),
            "has_manifest": bool(run.has_manifest),
            "has_chat": bool(run.has_chat_history),
            "demo": bool(manifest.get("demo_mode")) or folder.name.lower().startswith("demo_"),
            "model": str(manifest.get("model") or ""),
            "backend": str(manifest.get("llm_backend") or ""),
            "prompt_version": str(manifest.get("generator_prompt_version") or ""),
            "input_file_name": str(manifest.get("input_file_name")
                                   or context.get("input_name") or ""),
            "started_at": str(manifest.get("started_at") or ""),
            "resumable": status == "failed" and bool(context),
            "task_stage": str(context.get("stage") or ""),
            "final_size": run.final_excel.stat().st_size if run.final_excel else 0,
        })
    return items


_CACHE: dict = {"at": 0.0, "items": []}


def list_runs() -> list[dict]:
    import time
    with _LOCK:
        if _CACHE["items"] and (time.time() - _CACHE["at"]) < CACHE_TTL_SECONDS:
            return list(_CACHE["items"])
    items = _scan()
    with _LOCK:
        _CACHE["items"] = items
        _CACHE["at"] = time.time()
    return list(items)


def invalidate_run_cache() -> None:
    with _LOCK:
        _CACHE["items"] = []
        _CACHE["at"] = 0.0


def summarize_failure(run_id: str) -> dict:
    folder = paths.run_folder(run_id)
    if folder is None:
        return {}
    data = _final_status(folder)
    reasons = []
    for item in data.get("blocking_reasons") or []:
        if isinstance(item, dict):
            reasons.append({"code": str(item.get("code") or ""),
                            "severity": str(item.get("severity") or ""),
                            "source": str(item.get("source") or ""),
                            "message": str(item.get("message") or "")[:2000]})
    return {"pipeline_status": str(data.get("pipeline_status") or ""),
            "gate_status": str(data.get("gate_status") or ""),
            "blocking_reasons": reasons}


def requirements(run_id: str) -> list[dict]:
    folder = paths.run_folder(run_id)
    if folder is None:
        return []
    for name in ("Requirements_Enhanced.json", "Requirements_Base.json"):
        data = paths.read_json(folder / name, None)
        if isinstance(data, dict):
            values = data.get("requirements")
        else:
            values = data
        if isinstance(values, list) and values:
            result = []
            for raw in values:
                if not isinstance(raw, dict):
                    continue
                result.append({
                    "requirement_id": str(raw.get("requirement_id") or ""),
                    "title": str(raw.get("title") or ""),
                    "description": str(raw.get("description") or ""),
                    "acceptance_criteria": [str(x) for x in (raw.get("acceptance_criteria") or [])
                                            if str(x).strip()],
                    "priority": str(raw.get("priority") or ""),
                    "source": name,
                })
            return result
    return []


def files(run_id: str) -> list[dict]:
    folder = paths.run_folder(run_id)
    if folder is None:
        return []
    allowed = (".xlsx", ".json", ".log", ".md", ".jsonl", ".csv", ".db")
    result = []
    try:
        for file in sorted(folder.iterdir()):
            if file.is_file() and not file.is_symlink() and file.suffix.lower() in allowed:
                result.append({"name": file.name,
                               "size": file.stat().st_size,
                               "modified": datetime.fromtimestamp(
                                   file.stat().st_mtime).isoformat(timespec="seconds")})
        review = folder / "review"
        if review.is_dir() and not review.is_symlink():
            for file in sorted(review.iterdir()):
                if file.is_file() and not file.is_symlink() and file.suffix.lower() in (".xlsx", ".json"):
                    result.append({"name": "review/" + file.name,
                                   "size": file.stat().st_size,
                                   "modified": datetime.fromtimestamp(
                                       file.stat().st_mtime).isoformat(timespec="seconds")})
    except OSError:
        return result
    return result


def _governed_repair_summary(folder: Path) -> dict:
    """Read-only per-Case PASS/FALSE/NEED_HUMAN summary for one Run."""
    payload = paths.read_json(
        folder / "repair_loop" / "final_classification.json", {}) or {}
    rounds = paths.read_json(
        folder / "repair_loop" / "governed_rounds.json", {}) or {}
    cases = payload.get("cases") if isinstance(payload, dict) else {}
    cases = cases if isinstance(cases, dict) else {}
    counts: dict[str, int] = {}
    for row in cases.values():
        if not isinstance(row, dict):
            continue
        key = str(row.get("classification") or "")
        if key:
            counts[key] = counts.get(key, 0) + 1
    round_rows = []
    for round_key, round_value in sorted(
            ((rounds.get("rounds") or {}).items()
             if isinstance(rounds, dict) else []),
            key=lambda item: int(item[0])):
        if not isinstance(round_value, dict):
            continue
        round_rows.append({
            "round": int(round_key),
            "status": str(round_value.get("status") or ""),
            "batch_count": int(round_value.get("batch_count") or 0),
            "batch_size_config": int(
                round_value.get("batch_size_config") or 0),
            "authorized_case_ids": list(
                (round_value.get("authorizations") or {}).keys()),
            "repair_statuses": [
                {"case_id": str(item.get("case_id") or ""),
                 "status": str(item.get("status") or "")}
                for item in (round_value.get("repairs") or [])
                if isinstance(item, dict)],
        })
    return {
        "available": bool(cases),
        "max_rounds": int(
            ((payload or {}).get("max_rounds")
             if isinstance(payload, dict) else 3) or 3),
        "counts": counts,
        "case_count": len(cases),
        "excluded_cases": (
            payload.get("excluded_cases") if isinstance(payload, dict) else []) or [],
        "rollbacks": (
            payload.get("rollbacks") if isinstance(payload, dict) else []) or [],
        "rounds": round_rows,
    }


def run_detail(run_id: str) -> dict:
    from src.uat_chat.generation_archive import read_original_generation, read_legacy_generation_log
    from src.uat_chat.workspace import read_run_workspace

    folder = paths.run_folder(run_id)
    if folder is None:
        raise KeyError(run_id)
    manifest = _manifest(folder)
    summary = {}
    summary_source = ""
    archive = read_original_generation(paths.PROJECT_ROOT, folder)
    if archive and isinstance(archive.get("summary"), dict):
        summary = archive["summary"]
        summary_source = "generation_archive"
    if not summary:
        workspace = read_run_workspace(paths.PROJECT_ROOT, run_id) or {}
        if isinstance(workspace.get("last_run_summary"), dict):
            summary = workspace["last_run_summary"]
            summary_source = "workspace_snapshot"
    if not summary:
        # Same summary implementation as the Streamlit page (extracted from
        # app.py), built in memory only: no historical file is rewritten.
        try:
            from .run_summary_service import build_summary_for_run
            summary = build_summary_for_run(run_id)
            if summary:
                summary_source = "live_original_log"
        except Exception:  # noqa: BLE001 - detail must still render artifacts
            summary = {}
    log_source = ""
    if archive:
        log_source = "generation_archive"
    elif read_legacy_generation_log(paths.PROJECT_ROOT, folder):
        log_source = "legacy_local_log"
    context = task_context.load_task_context(run_id)
    job = None
    if context.get("job_id"):
        from .task_manager import job_status
        job = job_status(str(context.get("job_id")))
    return {
        "run_id": run_id,
        "display_name": (_display_name(folder, run_id)
                          or (folder.name if folder.name != run_id else "")),
        "folder_name": folder.name,
        "manifest": manifest,
        "summary": summary,
        "summary_source": summary_source,
        "failure": summarize_failure(run_id),
        "requirements": requirements(run_id),
        "files": files(run_id),
        "log_source": log_source,
        "task_context": context,
        "job": job,
        "governed_repair": _governed_repair_summary(folder),
        "final_excel": str((folder / "UAT_Final.xlsx").relative_to(paths.PROJECT_ROOT))
        if (folder / "UAT_Final.xlsx").is_file() else "",
        "initial_excel": str((folder / "UAT_Initial.xlsx").relative_to(paths.PROJECT_ROOT))
        if (folder / "UAT_Initial.xlsx").is_file() else "",
    }


def _tail_text_lines(path: Path, max_lines: int) -> tuple[list[str], int]:
    """Read only a bounded tail; never load a whole large log for display."""
    try:
        size = path.stat().st_size
        start = max(0, size - max(262144, max_lines * 300))
        with path.open("rb") as handle:
            handle.seek(start)
            raw = handle.read()
    except OSError:
        return [], 0
    if start > 0:
        newline = raw.find(b"\n")
        raw = raw[newline + 1:] if newline >= 0 else b""
    lines = raw.decode("utf-8", errors="replace").splitlines()
    return lines[-max_lines:], len(lines)


def run_log(run_id: str, *, max_lines: int = 3000) -> dict:
    from src.uat_chat.generation_archive import read_original_generation, read_legacy_generation_log
    folder = paths.run_folder(run_id)
    if folder is None:
        raise KeyError(run_id)
    execution = folder / "logs" / "execution.log"
    if execution.is_file() and not execution.is_symlink():
        lines, visible = _tail_text_lines(execution, max_lines)
        return {"source": "run_execution_log", "lines": lines,
                "total_lines": visible, "total_bytes": execution.stat().st_size,
                "file": "logs/execution.log"}
    archive = read_original_generation(paths.PROJECT_ROOT, folder)
    if archive:
        log_file = archive.get("log_file")
        if log_file and Path(log_file).is_file():
            lines, visible = _tail_text_lines(Path(log_file), max_lines)
            return {"source": "generation_archive", "lines": lines,
                    "total_lines": visible,
                    "total_bytes": Path(log_file).stat().st_size,
                    "file": paths.relative_to_project(Path(log_file))}
        lines = list(archive.get("log_lines") or [])
        return {"source": "generation_archive", "lines": lines[-max_lines:],
                "total_lines": len(lines)}
    legacy = read_legacy_generation_log(paths.PROJECT_ROOT, folder)
    if legacy:
        log_file = legacy.get("log_file")
        if log_file and Path(log_file).is_file():
            lines, visible = _tail_text_lines(Path(log_file), max_lines)
            return {"source": "legacy_local_log", "lines": lines,
                    "total_lines": visible,
                    "total_bytes": Path(log_file).stat().st_size,
                    "file": paths.relative_to_project(Path(log_file))}
        lines = list(legacy.get("log_lines") or [])
        return {"source": "legacy_local_log", "lines": lines[-max_lines:],
                "total_lines": len(lines)}
    context = task_context.load_task_context(run_id)
    job_id = str(context.get("job_id") or "")
    if job_id:
        from .task_manager import job_status, read_log
        job = job_status(job_id)
        if job:
            result = read_log(job.get("log_file"), after_line=0, max_lines=max_lines)
            log_file = Path(str(job.get("log_file") or ""))
            size = log_file.stat().st_size if log_file.is_file() else None
            return {"source": "pipeline_job", "lines": result["lines"],
                    "total_lines": result["total_lines"],
                    "total_bytes": size, "job_id": job_id}
    return {"source": "none", "lines": [], "total_lines": 0, "total_bytes": None}
