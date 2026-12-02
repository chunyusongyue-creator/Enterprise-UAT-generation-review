"""Task centre: non-blocking launch, progress, logs, stop, resume, clarification."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import time
from uuid import uuid4

from fastapi import APIRouter
from fastapi.responses import FileResponse, JSONResponse, Response

from uat_services import (active_timing, case_scoring, clarification, control, paths,
                          pipeline_launch, run_index, runtime_estimate, scheduler,
                          task_context, task_manager)

from .. import deps, errors, session as session_store
from ..schemas import ClarificationAnswersIn, TaskCreateIn

router = APIRouter(prefix="/api/tasks", tags=["tasks"])

STAGE_LABELS = {
    "PREFLIGHT": "Requirement Preflight",
    "WAITING_FOR_HUMAN": "Waiting for clarification",
    "CLARIFICATION_REVIEW_PENDING": "Clarification validation pending",
    "CLARIFICATION_APPROVED": "Clarification approved",
    "PREFLIGHT_CONFIRMED": "Preflight confirmed",
    "RUNNING": "Generating",
    "FAILED": "Failed",
    "COMPLETED": "Completed",
}


def _preflight_drafts(run_id: str) -> dict[str, str]:
    """Last human-entered answers from the Run's own clarification audit."""
    data = paths.read_json(clarification._record_path(run_id), {})
    result = {}
    for row in (data.get("questions") or []) if isinstance(data, dict) else []:
        if not isinstance(row, dict):
            continue
        qid = str(row.get("gap_id") or row.get("question_id") or "")
        answer = str(row.get("answer") or "")
        if qid and answer.strip():
            result[qid] = answer
    return result


def _route_versions(model: str) -> list[str]:
    from src.uat_chat.assistant import ROUTES
    return sorted(ROUTES.get(model, {}).keys())


def _validate_route(backend: str, model: str, prompt_version: str) -> None:
    versions = _route_versions(model)
    if not versions:
        raise errors.bad_request("未知模型：%s" % model, "UNKNOWN_MODEL")
    if prompt_version not in versions:
        raise errors.bad_request(
            "模型 %s 不支持 Generator Prompt %s；可用版本：%s"
            % (model, prompt_version, ", ".join(versions)), "UNSUPPORTED_PROMPT_VERSION")
    if backend not in ("codebuddy_cli", "direct_api"):
        raise errors.bad_request("未知 Backend：%s" % backend, "UNKNOWN_BACKEND")


def _run_map() -> dict:
    return {item["run_id"]: item for item in run_index.list_runs()}


_QUEUE_CACHE: dict = {"at": 0.0, "value": {}}
_JOB_MAP_CACHE: dict = {"at": 0.0, "by_run": {}, "by_id": {}}


def _job_map() -> tuple[dict[str, dict], dict[str, dict]]:
    """One bounded job scan per short poll instead of one scan per Run."""
    now = time.monotonic()
    if _JOB_MAP_CACHE["by_run"] and now - _JOB_MAP_CACHE["at"] < 1.0:
        return _JOB_MAP_CACHE["by_run"], _JOB_MAP_CACHE["by_id"]
    jobs = task_manager.list_jobs(limit=1000)
    by_run: dict[str, dict] = {}
    by_id: dict[str, dict] = {}
    for job in jobs:
        job_id = str(job.get("job_id") or "")
        run_id = str(job.get("run_id") or "")
        if job_id:
            by_id[job_id] = job
        if not run_id:
            continue
        current = by_run.get(run_id)
        if current is None or str(job.get("started_at") or "") >= str(
                current.get("started_at") or ""):
            by_run[run_id] = job
    _JOB_MAP_CACHE.update({"at": now, "by_run": by_run, "by_id": by_id})
    return by_run, by_id


def _queue_index() -> dict:
    import time
    now = time.time()
    if _QUEUE_CACHE["at"] and now - _QUEUE_CACHE["at"] < 2.0:
        return _QUEUE_CACHE["value"]
    try:
        snapshot = scheduler.snapshot()
    except Exception:  # noqa: BLE001
        return {}
    result = {}
    for item in snapshot.get("running", []):
        result[str(item.get("run_id"))] = ("running", 0)
    for item in snapshot.get("queued", []):
        result[str(item.get("run_id"))] = ("queued", int(item.get("position") or 0))
    _QUEUE_CACHE["at"] = now
    _QUEUE_CACHE["value"] = result
    return result


def _preflight_active(context: dict) -> bool:
    job_id = str(context.get("preflight_job_id") or "").strip()
    if not job_id:
        return False
    try:
        detail = clarification.preflight_status(job_id)
    except Exception:  # noqa: BLE001 - missing/stale preflight is not active
        return False
    return str(detail.get("status") or "") in ("starting", "running")


def _has_formal_generation(context: dict, run: dict | None,
                           queued: tuple | None) -> bool:
    if context.get("job_id") or queued:
        return True
    if run and (run.get("has_final_excel")
                or run.get("status") in ("completed", "failed")):
        return True
    return False


def _task_status(context: dict, run: dict | None, job: dict | None) -> str:
    stage = str(context.get("stage") or "").upper()
    run_id = str(context.get("run_id") or "")
    queued = _queue_index().get(run_id)
    if context.get("_preflight_active"):
        return "running"
    if queued and queued[0] == "queued":
        return "queued"
    if context.get("stop_requested_at") and queued and queued[0] == "running":
        return "stopping"
    if context.get("stop_requested_at") and job and job.get("status") in task_manager.RUNNING_STATUSES:
        return "stopping"
    if queued and queued[0] == "running":
        return "running"
    if context.get("paused") and not context.get("resume_started_at"):
        return "paused"
    if run and run.get("status") == "completed":
        return "completed"
    if run and run.get("status") == "failed":
        return "failed"
    if job and job.get("status") == "failed":
        return "failed"
    if stage == task_context.STAGE_FAILED:
        return "failed"
    if stage in (task_context.STAGE_PREFLIGHT, task_context.STAGE_WAITING,
                 task_context.STAGE_CLARIFICATION_REVIEW):
        return "waiting"
    return "incomplete"


def _task_item(context: dict, run: dict | None, job: dict | None,
               projection: dict | None = None) -> dict:
    run_id = str(context.get("run_id") or "")
    status = _task_status(context, run, job)
    config = context.get("run_config") or {}
    percent, stage_label = 0, STAGE_LABELS.get(str(context.get("stage") or ""), "")
    if status == "running" and context.get("_preflight_active"):
        percent, stage_label = 10, "Preflight"
    elif status == "running" and job:
        result = task_manager.read_log(job.get("log_file"), after_line=0, max_lines=200)
        progress = task_manager.stage_progress(result["lines"])
        percent, stage_label = progress["percent"], progress["stage"]
    elif status == "completed":
        percent, stage_label = 100, "Completed"
    elif status == "failed":
        percent, stage_label = 0, "Failed"
    elif status == "queued":
        percent, stage_label = 0, "Queued (FIFO)"
    checkpoint_status = "none"
    if status in ("running", "stopping", "paused", "incomplete"):
        folder = paths.run_folder(run_id)
        if folder is not None and (folder / "generation_batches").is_dir():
            checkpoint_status = "available"
    return {
        "run_id": run_id,
        "display_name": str((run or {}).get("display_name") or ""),
        "task_kind": "generation",
        "status": status,
        "active_elapsed_seconds": active_timing.active_elapsed(context),
        "wall_clock_seconds": active_timing.wall_clock(context),
        "estimate": dict(context.get("estimate_snapshot") or {}),
        "stop_requested_at": str(context.get("stop_requested_at") or ""),
        "stop_reason": str(context.get("last_stop_reason") or context.get("pipeline_status") or ""),
        "paused": bool(context.get("paused")),
        "execution_attempt": int(context.get("execution_attempt") or 0),
        "checkpoint_status": checkpoint_status,
        "stage": str(context.get("stage") or ""),
        "stage_label": stage_label,
        "percent": percent,
        "model": str(config.get("model") or (run or {}).get("model") or ""),
        "backend": str(config.get("backend") or (run or {}).get("backend") or ""),
        "prompt_version": str(config.get("prompt_version")
                              or (run or {}).get("prompt_version") or ""),
        "bank_v1": bool(config.get("bank_v1")),
        "react": bool(config.get("react")),
        "input_name": str(context.get("input_name") or (run or {}).get("input_file_name") or ""),
        "updated_at": str(context.get("saved_at") or (run or {}).get("generated_at") or ""),
        "job": job,
        "run": projection or run,
        "clarification_pending": bool(context.get("questions"))
        and str(context.get("stage")) in (task_context.STAGE_WAITING,
                                          task_context.STAGE_CLARIFICATION_REVIEW),
        "queue_position": (_queue_index().get(run_id) or ("", 0))[1],
        "resumable": bool(context) and status in ("failed", "paused", "stopping", "incomplete"),
        "has_final_excel": bool((run or {}).get("has_final_excel")),
        "failure": (run or {}).get("status_reason", ""),
    }


@router.get("")
def list_tasks(status: str = "", search: str = "", page: int = 1, page_size: int = 50,
               include_runs: bool = True) -> dict:
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    runs = _run_map()
    jobs_by_run, jobs_by_id = _job_map()
    queue = _queue_index()
    contexts = {str(item.get("run_id") or ""): item
                for item in task_context.list_task_contexts()}
    items = []
    seen = set()
    for run_id, context in contexts.items():
        context = dict(context)
        preflight_active = _preflight_active(context)
        context["_preflight_active"] = preflight_active
        projection = runs.get(run_id)
        if not preflight_active and not _has_formal_generation(
                context, projection, queue.get(run_id)):
            # Upload-only / Preflight-only / waiting-for-clarification records
            # are not formal Generation tasks and never enter Task Centre.
            continue
        job = jobs_by_id.get(str(context.get("job_id") or "")) \
            or jobs_by_run.get(run_id)
        items.append(_task_item(context, projection, job))
        seen.add(run_id)
    if include_runs:
        for run_id, run in runs.items():
            if run_id in seen:
                continue
            context = {"run_id": run_id, "stage": task_context.STAGE_COMPLETED
                       if run["status"] == "completed" else task_context.STAGE_FAILED
                       if run["status"] == "failed" else "",
                       "input_name": run.get("input_file_name"),
                       "run_config": {"model": run.get("model"),
                                      "backend": run.get("backend"),
                                      "prompt_version": run.get("prompt_version")}}
            job = jobs_by_run.get(run_id)
            items.append(_task_item(context, run, job, projection=run))
    # Independent scoring jobs are managed by the same task centre and the
    # same global stop, but keep a distinct task_kind so their stop endpoint
    # and detail page are never confused with a UAT Run.
    for job in case_scoring.list_jobs(limit=100):
        job_status = str(job.get("status") or "")
        mapped = ("running" if job_status in ("starting", "running")
                  else "completed" if job_status == "completed"
                  else "failed" if job_status in ("failed", "stopped") else job_status)
        items.append({
            "run_id": str(job.get("job_id") or ""),
            "task_kind": "scoring",
            "status": mapped,
            "stage": "Independent scoring",
            "stage_label": str(job.get("stage") or "Independent scoring"),
            "percent": int(job.get("percent") or 0),
            "model": str(job.get("model") or "kimi-k3"),
            "backend": str(job.get("backend") or "codebuddy_cli"),
            "prompt_version": "",
            "bank_v1": False, "react": False,
            "input_name": str(job.get("source_label") or ""),
            "updated_at": str(job.get("finished_at") or job.get("started_at") or ""),
            "job": None,
            "run": None,
            "clarification_pending": False,
            "queue_position": 0,
            "resumable": False,
            "has_final_excel": False,
            "failure": str(job.get("error") or ""),
            "scoring_job_id": str(job.get("job_id") or ""),
        })
    if status:
        items = [item for item in items if item["status"] == status]
    if search:
        needle = search.strip().casefold()
        items = [item for item in items
                 if needle in item["run_id"].casefold()
                 or needle in item["input_name"].casefold()
                 or needle in item["model"].casefold()]
    items.sort(key=lambda item: (item["status"] == "running", item["updated_at"]), reverse=True)
    total = len(items)
    start = (page - 1) * page_size
    return {"items": items[start:start + page_size], "total": total, "page": page,
            "page_size": page_size}


@router.post("", status_code=201)
def create_task(payload: TaskCreateIn, session: deps.SessionDep):
    deps.require_models_allowed()
    _validate_route(payload.backend, payload.model, payload.prompt_version)
    upload = deps.resolve_upload(payload.upload_id)
    input_path = Path(upload["path"])
    backend = payload.backend
    bank_v1 = bool(payload.bank_v1) if backend == "direct_api" else False
    react = bool(payload.react) if backend == "direct_api" else False
    warnings = []
    if payload.backend != "direct_api" and (payload.bank_v1 or payload.react):
        warnings.append("CodeBuddy 不使用 BANK_V1 / ReAct；已按 CodeBuddy 原有能力执行。")
    # Reuse the same unfinished Run ID for the SAME document (no duplicate tasks).
    run_id = ""
    for context in task_context.list_task_contexts():
        if (str(context.get("input_sha256") or "") == upload["sha256"]
                and str(context.get("stage") or "").upper() != task_context.STAGE_COMPLETED
                and paths.run_folder(str(context.get("run_id") or "")) is None):
            run_id = str(context.get("run_id") or "")
            break
    run_id = run_id or uuid4().hex
    config = {"backend": backend, "model": payload.model,
              "prompt_version": payload.prompt_version, "bank_v1": bank_v1,
              "react": react, "issue_agent": bool(payload.issue_agent),
              "language": payload.language, "upload_id": payload.upload_id}
    estimate_seconds, estimate_basis, estimate_mode = runtime_estimate._estimate_total_runtime(
        payload.estimated_requirement_count)
    low_factor, high_factor = runtime_estimate.RUNTIME_RANGE_FACTORS.get(
        estimate_mode, (0.8, 1.7))
    if estimate_seconds is None:
        estimate_snapshot = {
            "requirement_count": payload.estimated_requirement_count,
            "estimate_seconds": None,
            "estimate_mode": estimate_mode,
            "estimate_basis": "",
            "lower_seconds": None,
            "upper_seconds": None,
            "range_low": "",
            "range_high": "",
            "profile": runtime_estimate.RUNTIME_ESTIMATION_PROFILE_VERSION,
            "estimated_at": datetime.now().astimezone().isoformat(),
            "source": "original app.py estimator / Timing History",
            "initial": True,
        }
    else:
        estimate_snapshot = {
            "requirement_count": payload.estimated_requirement_count,
            "estimate_seconds": round(estimate_seconds, 1),
            "estimate_mode": estimate_mode,
            "estimate_basis": estimate_basis,
            "lower_seconds": round(estimate_seconds * low_factor, 1),
            "upper_seconds": round(estimate_seconds * high_factor, 1),
            "range_low": runtime_estimate._format_duration(estimate_seconds * low_factor),
            "range_high": runtime_estimate._format_duration(estimate_seconds * high_factor),
            "profile": runtime_estimate.RUNTIME_ESTIMATION_PROFILE_VERSION,
            "estimated_at": datetime.now().astimezone().isoformat(),
            "source": "original app.py estimator / Timing History",
            "initial": True,
        }
    task_context.save_task_context(
        run_id, input_path=str(input_path), input_name=upload["name"],
        input_sha256=upload["sha256"], stage=task_context.STAGE_PREFLIGHT,
        run_config=config, upload_id=payload.upload_id,
        estimate_snapshot=estimate_snapshot)
    session.upload_id = payload.upload_id
    session.backend, session.model = backend, payload.model
    session.prompt_version, session.bank_v1, session.react = (
        payload.prompt_version, bank_v1, react)
    session.language = payload.language
    session.viewing_run_id = run_id
    from .. import session as session_store
    session_store.save(session)
    if payload.preflight_confirmed:
        try:
            started = scheduler.enqueue(run_id)
        except scheduler.SchedulerError as exc:
            raise errors.conflict(str(exc), "TASK_ENQUEUE_FAILED")
        return {**started, "warnings": warnings}
    deps.require_models_allowed()
    job = clarification.start_preflight(input_path, backend=backend, model=payload.model)
    task_context.update_stage(run_id, task_context.STAGE_PREFLIGHT,
                              preflight_job_id=job["job_id"])
    return JSONResponse(status_code=202, content={
        "run_id": run_id, "state": "preflight_running",
        "preflight_job_id": job["job_id"], "warnings": warnings,
        "input_name": upload["name"],
    })


@router.get("/{run_id}")
def get_task(run_id: str, log_lines: int = 120) -> dict:
    context = task_context.load_task_context(run_id)
    if not context:
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    context = dict(context)
    context["_preflight_active"] = _preflight_active(context)
    run = next((item for item in run_index.list_runs() if item["run_id"] == run_id), None)
    job = task_manager.job_for_run(run_id)
    item = _task_item(context, run, job)
    log = {}
    if job:
        log = task_manager.read_log(job.get("log_file"), after_line=0,
                                    max_lines=max(1, min(2000, log_lines)))
    preflight = context.get("preflight_payload") or {}
    return {
        **item,
        "queue": next((entry for entry in scheduler.snapshot()["queued"]
                       if entry["run_id"] == run_id), None),
        "task_context": context,
        "questions": context.get("questions") or [],
        "optional_suggestions": context.get("optional_suggestions") or [],
        "preflight": preflight,
        "preflight_job_id": str(context.get("preflight_job_id") or ""),
        "clarification_approved": bool(context.get("clarification_path")),
        "log": log,
    }


@router.get("/{run_id}/logs")
def get_logs(run_id: str, after: int = 0, limit: int = 400, source: str = "job",
             after_bytes: int = 0, tail_bytes: int = 0) -> dict:
    context = task_context.load_task_context(run_id)
    if source == "run":
        try:
            return run_index.run_log(run_id, max_lines=max(1, min(4000, limit)))
        except KeyError:
            raise errors.not_found("Run 不存在：%s" % run_id, "RUN_NOT_FOUND")
    job = task_manager.job_for_run(run_id)
    if not job:
        if context:
            raise errors.conflict("该任务没有运行中的后台进程日志。", "NO_ACTIVE_LOG")
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    if after_bytes or tail_bytes:
        result = task_manager.read_log_bytes(
            job.get("log_file"), after_bytes=after_bytes,
            tail_bytes=tail_bytes or 65536, max_bytes=512000)
        progress = task_manager.stage_progress(result["lines"])
        return {**result, "line_mode": False, "job_id": job.get("job_id"),
                "status": job.get("status"), "percent": progress["percent"],
                "stage": progress["stage"]}
    result = task_manager.read_log(job.get("log_file"), after_line=after,
                                   max_lines=max(1, min(2000, limit)))
    progress = task_manager.stage_progress(result["lines"])
    return {**result, "line_mode": True, "job_id": job.get("job_id"),
            "status": job.get("status"), "percent": progress["percent"],
            "stage": progress["stage"]}


@router.get("/{run_id}/logs/download")
def download_logs(run_id: str) -> Response:
    job = task_manager.job_for_run(run_id)
    if job and job.get("status") in task_manager.RUNNING_STATUSES:
        path = Path(str(job.get("log_file") or ""))
        if path.is_file() and paths.is_within(path, paths.PIPELINE_JOBS_DIR):
            return FileResponse(str(path), media_type="text/plain",
                                filename="%s_execution.log" % run_id)
    try:
        data = run_index.run_log(run_id, max_lines=1000000)
    except KeyError:
        raise errors.not_found("Run 不存在：%s" % run_id, "RUN_NOT_FOUND")
    return Response(content="\n".join(data.get("lines") or []).encode("utf-8"),
                    media_type="text/plain; charset=utf-8",
                    headers={"Content-Disposition":
                             "attachment; filename=\"%s_execution.log\"" % run_id})


@router.post("/{run_id}/start")
def start_task(run_id: str, session: deps.SessionDep) -> dict:
    context = task_context.load_task_context(run_id)
    if not context:
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    stage = str(context.get("stage") or "").upper()
    if stage in (task_context.STAGE_WAITING, task_context.STAGE_CLARIFICATION_REVIEW) \
            and clarification.has_required_unresolved(
                {"questions": context.get("questions") or []}) \
            and not context.get("clarification_path") \
            and not context.get("preflight_confirmed"):
        raise errors.conflict("该任务仍在等待澄清确认；请提交澄清或选择先按原文生成。",
                              "CLARIFICATION_PENDING")
    if (clarification.has_required_unresolved(context.get("preflight_payload") or {})
            or clarification.has_required_unresolved({"questions": context.get("questions") or []})):
        if not context.get("preflight_confirmed"):
            raise errors.conflict("仍有必须补充的澄清未解决，不能启动正式生成。",
                                  "BLOCKING_CLARIFICATION")
    if stage == task_context.STAGE_PREFLIGHT and not context.get("clarification_path") \
            and not context.get("preflight_confirmed"):
        raise errors.conflict("尚未完成 Requirement Preflight。", "PREFLIGHT_PENDING")
    deps.require_models_allowed()
    job = task_manager.job_for_run(run_id)
    if job and job.get("status") in task_manager.RUNNING_STATUSES \
            and not task_manager.job_is_stale(job):
        raise errors.conflict("该任务已在运行。", "TASK_ALREADY_RUNNING")
    scheduler.clear_graceful_marker(run_id)
    try:
        started = scheduler.enqueue(run_id)
    except scheduler.SchedulerError as exc:
        raise errors.conflict(str(exc), "TASK_ENQUEUE_FAILED")
    run_index.invalidate_run_cache()
    return {**started, "run_id": run_id, "concurrency_limit": control.load()["concurrency_limit"]}


@router.post("/{run_id}/stop")
def stop_task(run_id: str) -> dict:
    """Ordinary Stop: cooperative and Run-scoped; never a forced process kill.

    The legacy hard-kill (process scan + taskkill) path is reserved for the
    separate global Emergency Stop; using it here made a normal Stop fail with
    STOP_REFUSED whenever the OS process list could not be read.
    """
    context = task_context.load_task_context(run_id)
    job = task_manager.job_for_run(run_id)
    if not context and not job:
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    if context and not context.get("job_id") and _preflight_active(context):
        try:
            result = clarification.stop_preflight(
                str(context.get("preflight_job_id") or ""))
        except clarification.ClarificationError as exc:
            raise errors.conflict(str(exc), "PREFLIGHT_STOP_REFUSED")
        return {**result, "run_id": run_id, "status": "stopped",
                "kind": "preflight"}
    try:
        result = scheduler.request_graceful_stop(run_id)
    except scheduler.SchedulerError as exc:
        raise errors.conflict(str(exc), "STOP_REFUSED")
    return {**result, "run_id": run_id}


@router.post("/{run_id}/resume")
def resume_task(run_id: str, session: deps.SessionDep) -> dict:
    deps.require_models_allowed()
    try:
        plan = pipeline_launch.resolve_resume_plan(run_id)
    except pipeline_launch.LaunchError as exc:
        raise errors.conflict(str(exc), "RESUME_REFUSED")
    job = task_manager.job_for_run(run_id)
    if job and job.get("status") in task_manager.RUNNING_STATUSES \
            and not task_manager.job_is_stale(job):
        raise errors.conflict("该任务已在运行，不能重复 Resume。", "TASK_ALREADY_RUNNING")
    previous = task_context.load_task_context(run_id)
    if (clarification.has_required_unresolved(previous.get("preflight_payload") or {})
            or clarification.has_required_unresolved({"questions": previous.get("questions") or []})):
        if not previous.get("preflight_confirmed"):
            raise errors.conflict("仍有必须补充的澄清未解决，Resume 不能绕过。",
                                  "BLOCKING_CLARIFICATION")
    config = {**(previous.get("run_config") or {}),
              "backend": plan["backend"], "model": plan["model"],
              "prompt_version": plan["prompt_version"], "bank_v1": plan["bank_v1"],
              "react": plan["react"], "issue_agent": bool(session.issue_agent),
              "language": str((previous.get("run_config") or {}).get("language")
                              or session.language)}
    task_context.save_task_context(
        run_id, input_path=plan["input_path"], input_name=plan["input_name"],
        input_sha256=plan["input_sha256"], stage=task_context.STAGE_RUNNING,
        clarification_path=plan["clarifications_path"], preflight_confirmed=True,
        run_config=config)
    task_context.update_stage(run_id, task_context.STAGE_CLARIFICATION_APPROVED,
                              resume_run_id=run_id)
    scheduler.clear_graceful_marker(run_id)
    try:
        result = scheduler.enqueue(run_id)
    except scheduler.SchedulerError as exc:
        raise errors.conflict(str(exc), "RESUME_ENQUEUE_FAILED")
    run_index.invalidate_run_cache()
    return {**result, "run_id": run_id, "inherited": True,
            "backend": plan["backend"], "model": plan["model"],
            "prompt_version": plan["prompt_version"], "bank_v1": plan["bank_v1"]}


@router.get("/{run_id}/preflight")
def get_preflight(run_id: str) -> dict:
    context = task_context.load_task_context(run_id)
    if not context:
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    job_id = str(context.get("preflight_job_id") or "")
    if not job_id:
        stored = context.get("preflight_payload") or {}
        if stored:
            return {"status": "done", "stage": "完成", "payload": stored,
                    "drafts": _preflight_drafts(run_id),
                    "questions": clarification.required_questions(stored)}
        return {"status": "none", "stage": "", "payload": None,
                "drafts": _preflight_drafts(run_id), "questions": []}
    try:
        status = clarification.preflight_status(job_id)
    except KeyError:
        raise errors.not_found("需求检测任务不存在。", "PREFLIGHT_JOB_NOT_FOUND")
    if status["status"] == "done":
        payload = status.get("payload")
        if isinstance(payload, dict):
            required = clarification.required_questions(payload)
            blocking = bool(required)
            already_confirmed = bool(context.get("preflight_confirmed")) \
                or bool(context.get("clarification_path")) \
                or str(context.get("stage") or "").upper() == (
                    task_context.STAGE_CLARIFICATION_APPROVED) \
                or (str(context.get("stage") or "").upper() == (
                    task_context.STAGE_PREFLIGHT_CONFIRMED) and not blocking)
            if already_confirmed:
                stage = (str(context.get("stage") or "").upper()
                         if str(context.get("stage") or "").upper() in (
                             task_context.STAGE_CLARIFICATION_APPROVED,
                             task_context.STAGE_PREFLIGHT_CONFIRMED)
                         else task_context.STAGE_CLARIFICATION_APPROVED)
            else:
                stage = (task_context.STAGE_WAITING if blocking
                         else task_context.STAGE_PREFLIGHT_CONFIRMED)
            language_map = {}
            try:
                from src.uat_chat.prompts import requirement_languages
                language_map = requirement_languages(payload.get("requirements") or [])
            except Exception:  # noqa: BLE001 - never block preflight persistence
                language_map = {}
            task_context.save_task_context(
                run_id, input_path=str(context.get("input_path") or ""),
                input_name=str(context.get("input_name") or ""),
                input_sha256=str(context.get("input_sha256") or ""),
                stage=stage, payload=payload, preflight_payload=payload,
                drafts=context.get("drafts") or {},
                clarification_path=str(context.get("clarification_path") or ""),
                preflight_confirmed=already_confirmed or not blocking,
                run_config={**(context.get("run_config") or {}),
                            **({"requirement_languages": language_map} if language_map else {})},
                upload_id=str(context.get("upload_id") or ""))
            if not blocking:
                clarification.write_preflight_record(
                    run_id, "not_needed", [], {})
        return {"status": "done", "stage": status.get("stage", ""),
                "payload": payload, "error": status.get("error", ""),
                "drafts": _preflight_drafts(run_id),
                "questions": (
                    clarification.required_questions(payload)
                    if isinstance(payload, dict) else [])}
    return {"status": status["status"], "stage": status.get("stage", ""),
            "payload": None, "error": status.get("error", ""),
            "drafts": _preflight_drafts(run_id),
            "questions": context.get("questions") or []}


@router.post("/{run_id}/preflight/stop")
def stop_preflight(run_id: str) -> dict:
    context = task_context.load_task_context(run_id)
    job_id = str(context.get("preflight_job_id") or "")
    if not job_id:
        raise errors.conflict("该任务没有进行中的需求检测。", "NO_PREFLIGHT_JOB")
    try:
        return clarification.stop_preflight(job_id)
    except clarification.ClarificationError as exc:
        raise errors.conflict(str(exc), "PREFLIGHT_STOP_REFUSED")


@router.post("/{run_id}/clarification/answers")
def submit_answers(run_id: str, payload: ClarificationAnswersIn,
                   session: deps.SessionDep) -> dict:
    context = task_context.load_task_context(run_id)
    if not context:
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    if payload.answers:
        deps.require_models_allowed()
    questions = dict(context.get("preflight_payload") or {})
    if not questions.get("questions") and context.get("questions"):
        questions["questions"] = list(context.get("questions") or [])
    if not questions and not context.get("questions"):
        raise errors.conflict("该任务没有待澄清的问题。", "NO_QUESTIONS")
    config = context.get("run_config") or {}
    result = clarification.apply_answers(
        run_id=run_id, payload=questions, answers=payload.answers,
        backend=str(config.get("backend") or "codebuddy_cli"),
        model=str(config.get("model") or ""),
        input_sha256=str(context.get("input_sha256") or ""),
        input_name=str(context.get("input_name") or ""),
        input_path=str(context.get("input_path") or ""),
        ui_language=session.language)
    result.pop("validation", None)
    # Keep the last human-entered answers for the retry form.  A failed
    # validation must not erase the input area or the user's text.
    if result.get("ok") is False and payload.answers:
        current = task_context.load_task_context(run_id)
        task_context.update_stage(
            run_id,
            str(current.get("stage") or task_context.STAGE_WAITING),
            drafts={str(key): str(value) for key, value in payload.answers.items()
                    if str(value).strip()})
    return result


@router.post("/{run_id}/clarification/skip")
def skip_clarification(run_id: str, session: deps.SessionDep) -> dict:
    context = task_context.load_task_context(run_id)
    if not context:
        raise errors.not_found("任务不存在：%s" % run_id, "TASK_NOT_FOUND")
    payload = dict(context.get("preflight_payload") or {})
    if not payload.get("questions") and context.get("questions"):
        payload["questions"] = list(context.get("questions") or [])
    return clarification.skip_clarification(
        run_id=run_id, payload=payload,
        input_sha256=str(context.get("input_sha256") or ""),
        input_name=str(context.get("input_name") or ""),
        input_path=str(context.get("input_path") or ""),
        ui_language=session.language)


@router.post("/{run_id}/cancel-queue")
def cancel_queued(run_id: str) -> dict:
    try:
        return scheduler.cancel_queued(run_id)
    except scheduler.SchedulerError as exc:
        raise errors.conflict(str(exc), "CANCEL_QUEUE_FAILED")


@router.delete("/{run_id}")
def delete_task(run_id: str) -> dict:
    """Remove only the unfinished TASK record (Run data, if any, is untouched)."""
    folder = paths.run_folder(run_id)
    if folder is not None:
        raise errors.conflict("该任务已有 Run 数据；请使用历史记录的删除（隔离）功能。",
                              "TASK_HAS_RUN_DATA")
    job = task_manager.job_for_run(run_id)
    if job and job.get("status") in task_manager.RUNNING_STATUSES \
            and not task_manager.job_is_stale(job):
        raise errors.conflict("任务正在运行，不能删除。", "TASK_RUNNING")
    try:
        scheduler.cancel_queued(run_id)
    except scheduler.SchedulerError:
        pass
    target = task_context.task_context_path(run_id)
    if target.is_file():
        target.unlink()
    return {"ok": True, "run_id": run_id}
