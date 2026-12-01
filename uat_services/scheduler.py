"""Durable V2 task queue and dual-task concurrency control.

- At most ``concurrency_limit`` UAT generation tasks run at once; the limit is
  read from the control setting, never hard-coded (1, 2, 3, 4 ...).
- Additional tasks wait in FIFO order; cancelling a queued task never touches
  its Run data.
- CodeBuddy tasks are additionally limited to 1 concurrent process because the
  CLI may share user-level session/auth state that cannot be proven isolated;
  Direct API tasks can run two at a time and may be combined with one CodeBuddy.
- The queue is persisted, so an API restart re-reads real job status instead of
  re-sending any model request.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from . import (active_timing, control, execution_logs, paths, pipeline_launch,
               process_identity, task_context, task_manager)

_LOCK = threading.RLock()
_WORKER: threading.Thread | None = None
_WORKER_STOP = threading.Event()
STATE_SCHEMA = 1
LAUNCHER = pipeline_launch.launch_pipeline
STOPPER = task_manager.stop_task


class SchedulerError(RuntimeError):
    code = "SCHEDULER_ERROR"


def _state_path():
    return paths.OUTPUT_DIR / "_web_scheduler.json"


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _load() -> dict:
    data = paths.read_json(_state_path(), {})
    if not isinstance(data, dict) or data.get("schema") != STATE_SCHEMA:
        data = {"schema": STATE_SCHEMA, "entries": [], "updated_at": ""}
    if not isinstance(data.get("entries"), list):
        data["entries"] = []
    return data


def _save(data: dict) -> None:
    data["schema"] = STATE_SCHEMA
    data["updated_at"] = _stamp()
    paths.atomic_write_json(_state_path(), data)


def _task_stop_path(run_id: str):
    return paths.ensure_dir(paths.OUTPUT_DIR / "_task_stops") / (str(run_id) + ".stop")


def _task_graceful_path(run_id: str):
    return paths.ensure_dir(paths.OUTPUT_DIR / "_task_stops") / (
        str(run_id) + ".graceful")


def _entry(data: dict, run_id: str) -> dict | None:
    for item in data["entries"]:
        if str(item.get("run_id")) == str(run_id):
            return item
    return None


def _remove_stop_file(run_id: str) -> None:
    for path in (_task_stop_path(run_id), _task_graceful_path(run_id)):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


def clear_graceful_marker(run_id: str) -> None:
    """Clear only this Run's graceful marker (never another Run's marker)."""
    try:
        _task_graceful_path(run_id).unlink(missing_ok=True)
    except OSError:
        pass


def request_graceful_marker(run_id: str) -> None:
    paths.atomic_write_json(_task_graceful_path(run_id), {
        "run_id": run_id, "requested_at": _stamp(), "mode": "graceful"})


def request_stop_marker(run_id: str) -> None:
    paths.atomic_write_json(_task_stop_path(run_id), {
        "run_id": run_id, "requested_at": _stamp()})


def _job(entry: dict) -> dict | None:
    job_id = str(entry.get("job_id") or "")
    if not job_id:
        return None
    return task_manager.job_status(job_id)


def _job_running(job: dict | None) -> bool:
    if not job or job.get("status") not in task_manager.RUNNING_STATUSES:
        return False
    return not task_manager.job_is_stale(job)


def _backend_of(entry: dict) -> str:
    return str(entry.get("backend") or "codebuddy_cli")


def _finish_entry(data: dict, entry: dict, status: str, reason: str = "",
                  *, stage: str = "") -> None:
    entry["status"] = status
    entry["finished_at"] = _stamp()
    entry["reason"] = reason
    run_id = str(entry.get("run_id") or "")
    try:
        execution_logs.persist_run_log(run_id)
    except Exception:  # noqa: BLE001 - log persistence must not break status
        pass
    if stage:
        try:
            task_context.update_stage(run_id, stage, pipeline_status=reason)
        except OSError:
            pass
    try:
        if entry.get("job_id"):
            _write_stop_marker_and_cleanup(run_id)
    except OSError:
        pass


def _write_stop_marker_and_cleanup(run_id: str) -> None:
    # A finished job no longer needs a stop marker.
    _remove_stop_file(run_id)


def _capture_summary(run_id: str) -> None:
    try:
        from . import run_summary_service
        run_summary_service.capture_if_needed(run_id)
    except Exception:  # noqa: BLE001 - summary capture must never kill the queue
        pass


def sync() -> dict:
    """Reconcile persisted queue entries against real job status."""
    with _LOCK:
        data = _load()
        changed = False
        state = control.load()
        limit_minutes = int(state.get("task_time_limit_minutes") or 0)
        for entry in data["entries"]:
            if entry.get("status") != "launched":
                continue
            job = _job(entry)
            if _job_running(job):
                if limit_minutes > 0:
                    try:
                        launched = datetime.fromisoformat(
                            str(entry.get("launched_at") or "").replace("Z", "+00:00"))
                        elapsed = (datetime.now(launched.tzinfo)
                                   - launched).total_seconds()
                    except (TypeError, ValueError):
                        elapsed = 0
                    if elapsed > limit_minutes * 60:
                        run_id = str(entry.get("run_id") or "")
                        request_stop_marker(run_id)
                        try:
                            STOPPER(run_id)
                        except Exception:  # noqa: BLE001
                            pass
                        _finish_entry(data, entry, "stopped",
                                      "TASK_TIME_LIMIT_EXCEEDED",
                                      stage=task_context.STAGE_FAILED)
                        changed = True
                continue
            run_id = str(entry.get("run_id") or "")
            folder = paths.run_folder(run_id)
            if folder is not None and (folder / "UAT_Final.xlsx").is_file():
                _finish_entry(data, entry, "finished", "COMPLETED",
                              stage=task_context.STAGE_COMPLETED)
                _capture_summary(run_id)
            elif folder is not None and (paths.read_json(
                    folder / "final_pipeline_status.json", {}) or {}
            ).get("pipeline_status") == "PAUSED_RESUMABLE":
                task_context.update_stage(
                    run_id, task_context.STAGE_PAUSED,
                    pipeline_status="STOPPED_BY_USER", paused=True,
                    last_stop_reason="STOPPED_BY_USER")
                entry["status"] = "paused"
                entry["reason"] = "STOPPED_BY_USER"
                entry["finished_at"] = _stamp()
                _remove_stop_file(run_id)
            else:
                stale_reason = task_manager.job_stale_reason(job)
                _finish_entry(
                    data, entry, "finished",
                    stale_reason or (
                        "FAILED" if job and job.get("status") == "failed"
                        else "FINISHED"),
                    stage=task_context.STAGE_FAILED)
            changed = True
        if changed:
            _save(data)
            try:
                from . import run_index
                run_index.invalidate_run_cache()
            except Exception:  # noqa: BLE001
                pass
        return data


def _running(data: dict) -> list[dict]:
    result = []
    for entry in data["entries"]:
        if entry.get("status") != "launched":
            continue
        if _job_running(_job(entry)):
            result.append(entry)
    return result


def _queued(data: dict) -> list[dict]:
    return [item for item in data["entries"] if item.get("status") == "queued"]


def _plausibly_live(job: dict) -> bool:
    """Cheap liveness pre-filter (ctypes; no tasklist subprocess per job)."""
    try:
        pid = int(job.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid > 0:
        try:
            return bool(process_identity.process_alive(pid))
        except Exception:  # noqa: BLE001 - unknown is not proof of life
            return False
    # No PID yet: keep the same bounded startup grace as job_stale_reason,
    # but compute it from the timestamp instead of spawning tasklist.
    raw = str(job.get("started_at") or "")
    try:
        started = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    if started.tzinfo is None:
        started = started.astimezone()
    grace = (task_manager.STARTING_GRACE_SECONDS
             if job.get("status") == "starting"
             else task_manager.RUNNING_NO_PID_GRACE_SECONDS)
    return (datetime.now(started.tzinfo) - started).total_seconds() <= grace


def _running_jobs_by_run() -> dict[str, dict]:
    """Newest plausibly live job per Run (full staleness is checked on use)."""
    try:
        jobs = task_manager.list_jobs(limit=500)
    except Exception:  # noqa: BLE001 - a probe failure must not block the queue
        return {}
    result: dict[str, dict] = {}
    for job in jobs:
        run_id = str(job.get("run_id") or "")
        if not run_id or job.get("status") not in task_manager.RUNNING_STATUSES:
            continue
        if not _plausibly_live(job):
            continue
        current = result.get(run_id)
        if current is None or (str(job.get("started_at") or "")
                               > str(current.get("started_at") or "")):
            result[run_id] = job
    return result


def _reconcile_live_entries(data: dict, jobs: dict[str, dict]) -> bool:
    """Repair queued/terminal/missing entries for Runs with a live Worker.

    A queue entry can be queued or poisoned by a concurrent scheduler pass
    while its Worker is already running.  Such a Run must still occupy one of
    the configured concurrency slots, otherwise the next queued Run starts as
    an (limit + 1) task.  Only a provably running job for the same Run is
    adopted; explicit operator states (paused/stopped/cancelled) are left alone.
    """
    changed = False
    known = {str(entry.get("run_id") or "") for entry in data["entries"]}
    for entry in data["entries"]:
        if entry.get("status") not in ("queued", "failed", "finished"):
            continue
        run_id = str(entry.get("run_id") or "")
        job = jobs.get(run_id)
        if job is None or not _job_running(job):
            continue
        _adopt_live_job(data, run_id, job)
        changed = True
    for run_id, job in jobs.items():
        if run_id in known or not _job_running(job):
            continue
        _adopt_live_job(data, run_id, job)
        changed = True
    return changed


def _launch(entry: dict) -> None:
    run_id = str(entry["run_id"])
    context = task_context.load_task_context(run_id)
    if not context:
        raise SchedulerError("任务上下文不存在：" + run_id)
    folder = paths.run_folder(run_id)
    if folder is not None and ((folder / "UAT_Final.xlsx").is_file()
                               or (folder / "UAT_Initial.xlsx").is_file()):
        raise SchedulerError("该 Run 已有 Final/Initial Excel，不能重复启动。")
    job = task_manager.job_for_run(run_id)
    if job and _job_running(job):
        # A concurrent scheduler pass already launched this exact Run.  Adopt
        # that live job instead of turning the entry into LAUNCH_FAILED: a
        # failed entry would hide a live Worker from Stop and free its
        # concurrency slot, letting a queued Run (C) start as an extra task.
        entry["status"] = "launched"
        entry["job_id"] = str(job.get("job_id") or entry.get("job_id") or "")
        entry["launched_at"] = str(entry.get("launched_at")
                                   or job.get("started_at") or _stamp())
        entry["reason"] = "RECONCILED_LIVE_JOB"
        task_context.update_stage(run_id, task_context.STAGE_RUNNING,
                                  job_id=entry["job_id"], pipeline_status="")
        return
    _remove_stop_file(run_id)
    config = context.get("run_config") or {}
    record = paths.PREFLIGHT_RECORD_DIR / (run_id + ".json")
    result = LAUNCHER(
        run_id=run_id, input_path=str(context.get("input_path") or ""),
        input_name=str(context.get("input_name") or ""),
        backend=str(config.get("backend") or "codebuddy_cli"),
        model=str(config.get("model") or ""),
        prompt_version=str(config.get("prompt_version") or "H0"),
        bank_v1=bool(config.get("bank_v1")), react=bool(config.get("react")),
        issue_agent=bool(config.get("issue_agent")),
        ui_language=str(config.get("language") or "zh"),
        clarifications_path=str(context.get("clarification_path") or ""),
        preflight_record_path=str(record) if record.is_file() else "",
        run_config=config, upload_id=str(context.get("upload_id") or ""),
        request_gate=True,
        resume_run_id=str(context.get("resume_run_id") or ""),
        extra_env={"UAT_TASK_STOP_FILE": str(_task_stop_path(run_id)),
                   "UAT_TASK_GRACEFUL_STOP_FILE": str(_task_graceful_path(run_id)),
                   "UAT_V2_TASK": "1"},
    )
    entry["job_id"] = str(result.get("job_id") or "")
    entry["launched_at"] = _stamp()
    entry["status"] = "launched"
    task_context.update_stage(run_id, task_context.STAGE_RUNNING,
                              job_id=entry["job_id"], pipeline_status="")


def promote() -> dict:
    """Start queued tasks while slots are free; never launches a duplicate Run."""
    control.require_models_allowed()
    with _LOCK:
        data = sync()
        limit = int(control.load()["concurrency_limit"])
        codebuddy_limit = int(control.load()["codebuddy_limit"])
        running = _running(data)
        if _queued(data) and len(running) < limit:
            # A free slot is only real if no live Worker lost its queue entry;
            # repair first so the configured limit is never exceeded.
            _reconcile_live_entries(data, _running_jobs_by_run())
        started = []
        for entry in _queued(data):
            if len(_running(data)) >= limit:
                break
            run_id = str(entry.get("run_id") or "")
            if any(item.get("run_id") == run_id for item in _running(data)):
                entry["status"] = "cancelled"
                entry["reason"] = "DUPLICATE_RUN"
                continue
            backend = _backend_of(entry)
            if backend == "codebuddy_cli":
                running_codebuddy = sum(1 for item in _running(data)
                                        if _backend_of(item) == "codebuddy_cli")
                try:
                    from . import case_scoring
                    if case_scoring.active_job():
                        running_codebuddy += 1
                except Exception:  # noqa: BLE001
                    pass
                if running_codebuddy >= max(1, codebuddy_limit):
                    continue
            try:
                _launch(entry)
                started.append(run_id)
            except Exception as exc:  # noqa: BLE001 - one bad task must not block queue
                entry["status"] = "failed"
                entry["reason"] = "LAUNCH_FAILED: %s" % str(exc)[:300]
                entry["finished_at"] = _stamp()
                try:
                    task_context.update_stage(run_id, task_context.STAGE_FAILED,
                                              pipeline_status="LAUNCH_FAILED")
                except OSError:
                    pass
        if started or data["entries"]:
            _save(data)
        return {"started": started, "running": len(_running(data)),
                "queued": len(_queued(data))}


def enqueue(run_id: str) -> dict:
    control.require_models_allowed()
    with _LOCK:
        data = sync()
        existing = _entry(data, run_id)
        if existing and existing.get("status") in ("queued", "launched"):
            raise SchedulerError("该 Run 已在队列或运行中，不能重复启动。")
        context = task_context.load_task_context(run_id)
        if not context:
            raise SchedulerError("任务上下文不存在：" + run_id)
        config = context.get("run_config") or {}
        entry = {
            "run_id": run_id, "status": "queued", "queued_at": _stamp(),
            "launched_at": "", "finished_at": "", "job_id": "",
            "backend": str(config.get("backend") or "codebuddy_cli"),
            "model": str(config.get("model") or ""),
            "prompt_version": str(config.get("prompt_version") or ""),
            "input_name": str(context.get("input_name") or ""),
            "reason": "",
        }
        data["entries"] = [item for item in data["entries"]
                           if not (str(item.get("run_id")) == run_id
                                   and item.get("status") in ("finished", "cancelled", "failed", "paused"))]
        data["entries"].append(entry)
        _save(data)
    result = promote()
    entry = _entry(_load(), run_id) or entry
    return {"run_id": run_id, "state": entry.get("status", "queued"),
            "queue_position": _queue_position(run_id), **result}


def _queue_position(run_id: str) -> int:
    data = _load()
    for index, item in enumerate(_queued(data), 1):
        if item.get("run_id") == run_id:
            return index
    return 0


def cancel_queued(run_id: str) -> dict:
    with _LOCK:
        data = _load()
        entry = _entry(data, run_id)
        if not entry or entry.get("status") != "queued":
            raise SchedulerError("该 Run 不在等待队列中。")
        entry["status"] = "cancelled"
        entry["reason"] = "CANCELLED_BY_USER"
        entry["finished_at"] = _stamp()
        _save(data)
        task_context.update_stage(run_id, task_context.STAGE_FAILED,
                                  pipeline_status="CANCELLED")
    try:
        promote()
    except control.ModelBlockedError:
        pass
    return {"run_id": run_id, "status": "cancelled"}


def _live_worker_job(run_id: str) -> dict | None:
    """The genuinely running Worker job for this exact Run, if provable.

    Ordinary Stop must stay on the cooperative path even when the queue entry
    was lost or marked terminal by a concurrent scheduler pass.  Ownership comes
    from the Run's own job record (``run_id`` + job id) plus the existing
    liveness/staleness rules; a PID alone is never accepted as proof.
    """
    try:
        job = task_manager.job_for_run(run_id)
    except Exception:  # noqa: BLE001 - a probe failure must not fake a stop
        return None
    if not isinstance(job, dict):
        return None
    if str(job.get("run_id") or "") != str(run_id):
        return None
    if job.get("status") not in task_manager.RUNNING_STATUSES:
        return None
    try:
        if task_manager.job_is_stale(job):
            return None
    except Exception:  # noqa: BLE001 - unknown liveness is not proof of life
        return None
    return job


def _adopt_live_job(data: dict, run_id: str, job: dict) -> dict:
    """Repair a lost/terminal queue entry from the Run's live Worker job."""
    context = task_context.load_task_context(run_id) or {}
    config = context.get("run_config") or {}
    entry = _entry(data, run_id)
    if entry is None:
        entry = {"run_id": run_id, "queued_at": "", "finished_at": "",
                 "backend": str(config.get("backend") or "codebuddy_cli"),
                 "model": str(config.get("model") or ""),
                 "prompt_version": str(config.get("prompt_version") or ""),
                 "input_name": str(context.get("input_name")
                                   or job.get("input_name") or "")}
        data["entries"].append(entry)
    entry["status"] = "launched"
    entry["job_id"] = str(job.get("job_id") or entry.get("job_id") or "")
    entry["launched_at"] = str(job.get("started_at")
                               or entry.get("launched_at") or _stamp())
    entry["reason"] = "RECONCILED_LIVE_JOB"
    entry["finished_at"] = ""
    return entry


def request_graceful_stop(run_id: str) -> dict:
    """Request a cooperative stop; never kill an in-flight request immediately.

    The Worker is allowed to finish the request already admitted.  The shared
    request gate rejects the next new model request; the Worker then exits and
    the queue marks the task paused/resumable if no Final Excel exists.
    """
    with _LOCK:
        data = _load()
        entry = _entry(data, run_id)
        status = str((entry or {}).get("status") or "")
        if status == "queued":
            live = _live_worker_job(run_id)
            if live is None:
                entry["status"] = "paused"
                entry["reason"] = "STOPPED_BY_USER"
                entry["finished_at"] = _stamp()
                _save(data)
                task_context.update_stage(
                    run_id, task_context.STAGE_PAUSED,
                    pipeline_status="STOPPED_BY_USER", paused=True,
                    stop_requested_at=_stamp(), last_stop_reason="STOPPED_BY_USER")
                return {"run_id": run_id, "status": "paused", "kind": "queued"}
            # A queued entry with a live Worker is a stale queue view; the
            # running Worker must win so Stop never reports a fake pause.
            entry = _adopt_live_job(data, run_id, live)
        elif status != "launched":
            live = _live_worker_job(run_id)
            if live is None:
                raise SchedulerError("该 Run 没有排队或运行中的任务。" if entry is None
                                     else "该任务已结束，无需停止。")
            entry = _adopt_live_job(data, run_id, live)
        now = _stamp()
        request_graceful_marker(run_id)
        entry["stop_requested_at"] = now
        _save(data)
        task_context.update_stage(
            run_id, task_context.STAGE_STOPPING, pipeline_status="STOPPING",
            stop_requested_at=now, last_stop_reason="STOPPED_BY_USER", paused=False)
    return {"run_id": run_id, "status": "stopping", "kind": "running"}


def stop(run_id: str) -> dict:
    """Stop ONE task (queued or running) without affecting any other Run."""
    with _LOCK:
        data = _load()
        entry = _entry(data, run_id)
        if not entry:
            raise SchedulerError("该 Run 没有排队或运行中的任务。")
        status = entry.get("status")
        if status == "queued":
            entry["status"] = "cancelled"
            entry["reason"] = "CANCELLED_BY_USER"
            entry["finished_at"] = _stamp()
            _save(data)
            task_context.update_stage(run_id, task_context.STAGE_FAILED,
                                      pipeline_status="CANCELLED")
            return {"run_id": run_id, "status": "cancelled", "kind": "queued"}
        if status != "launched":
            raise SchedulerError("该任务已结束，无需停止。")
        request_stop_marker(run_id)
        job = _job(entry)
        stopped = STOPPER(run_id)
        try:
            execution_logs.persist_run_log(run_id)
        except Exception:  # noqa: BLE001
            pass
        _finish_entry(data, entry, "stopped", "STOPPED_BY_USER",
                      stage=task_context.STAGE_FAILED)
        _save(data)
        result = {"run_id": run_id, "status": "stopped", "kind": "running",
                  "job": job, "process": stopped}
    try:
        promote()
    except control.ModelBlockedError:
        pass
    return result


def request_stop_all_graceful(reason: str = "operator graceful stop") -> dict:
    """Pause every generation Run after its current execution group.

    No process is killed here.  Queued runs are paused (not deleted), and each
    launched Run receives its own durable graceful marker.  The existing hard
    stop remains available separately as the emergency path.
    """
    stopped, paused, errors = [], [], []
    with _LOCK:
        data = _load()
        for entry in data["entries"]:
            run_id = str(entry.get("run_id") or "")
            if entry.get("status") == "queued":
                entry["status"] = "paused"
                entry["reason"] = "GLOBAL_GRACEFUL_STOP"
                entry["finished_at"] = _stamp()
                paused.append(run_id)
                try:
                    task_context.update_stage(
                        run_id, task_context.STAGE_PAUSED,
                        pipeline_status="GLOBAL_GRACEFUL_STOP", paused=True,
                        stop_requested_at=_stamp(),
                        last_stop_reason="GLOBAL_GRACEFUL_STOP")
                except OSError:
                    pass
            elif entry.get("status") == "launched":
                now = _stamp()
                request_graceful_marker(run_id)
                entry["stop_requested_at"] = now
                stopped.append(run_id)
                try:
                    task_context.update_stage(
                        run_id, task_context.STAGE_STOPPING,
                        pipeline_status="STOPPING", stop_requested_at=now,
                        last_stop_reason="GLOBAL_GRACEFUL_STOP", paused=False)
                except OSError:
                    pass
        _save(data)
    # Waiting-for-clarification tasks have no scheduler worker; preserve input
    # and mark them paused so a later explicit Resume is required.
    for context in task_context.list_task_contexts():
        stage = str(context.get("stage") or "").upper()
        if stage in (task_context.STAGE_WAITING, task_context.STAGE_CLARIFICATION_REVIEW):
            run_id = str(context.get("run_id") or "")
            try:
                task_context.update_stage(
                    run_id, task_context.STAGE_PAUSED,
                    pipeline_status="GLOBAL_GRACEFUL_STOP", paused=True,
                    stop_requested_at=_stamp(),
                    last_stop_reason="GLOBAL_GRACEFUL_STOP")
                paused.append(run_id)
            except OSError as exc:
                errors.append({"run_id": run_id, "error": str(exc)[:300]})
    return {"blocked": False, "graceful": True, "stopping": stopped,
            "paused": paused, "errors": errors,
            "note": "Current execution groups finish, then each Run stops; "
                    "no queued task is auto-started."}


def stop_all(reason: str = "operator stop") -> dict:
    """Block model traffic first, then terminate V2-managed processes/queue."""
    control.block(reason or "operator stop", stop_scope="all")
    stopped, cancelled, errors = [], [], []
    with _LOCK:
        data = _load()
        for entry in data["entries"]:
            run_id = str(entry.get("run_id") or "")
            if entry.get("status") == "queued":
                entry["status"] = "cancelled"
                entry["reason"] = "GLOBAL_STOP"
                entry["finished_at"] = _stamp()
                cancelled.append(run_id)
                try:
                    task_context.update_stage(run_id, task_context.STAGE_FAILED,
                                              pipeline_status="GLOBAL_STOP")
                except OSError:
                    pass
            elif entry.get("status") == "launched":
                request_stop_marker(run_id)
                try:
                    STOPPER(run_id)
                    stopped.append(run_id)
                except Exception as exc:  # noqa: BLE001
                    errors.append({"run_id": run_id, "error": str(exc)[:300]})
                try:
                    execution_logs.persist_run_log(run_id)
                except Exception:  # noqa: BLE001
                    pass
                entry["status"] = "stopped"
                entry["reason"] = "GLOBAL_STOP"
                entry["finished_at"] = _stamp()
                try:
                    task_context.update_stage(run_id, task_context.STAGE_FAILED,
                                              pipeline_status="GLOBAL_STOP")
                except OSError:
                    pass
        known = {str(item.get("run_id")) for item in data["entries"]}
        # A task launched before a service upgrade may only exist in its task
        # context.  Include it in the same global stop, still Run-scoped.
        for context in task_context.list_task_contexts():
            run_id = str(context.get("run_id") or "")
            if not run_id or run_id in known:
                continue
            if str(context.get("stage") or "") != task_context.STAGE_RUNNING:
                continue
            job = task_manager.job_for_run(run_id)
            if not job or not _job_running(job):
                continue
            request_stop_marker(run_id)
            try:
                STOPPER(run_id)
                stopped.append(run_id)
            except Exception as exc:  # noqa: BLE001
                errors.append({"run_id": run_id, "error": str(exc)[:300]})
            try:
                task_context.update_stage(run_id, task_context.STAGE_FAILED,
                                          pipeline_status="GLOBAL_STOP")
            except OSError:
                pass
        _save(data)
    stopped_preflight = _stop_preflight_jobs()
    stopped_scoring = []
    try:
        from . import case_scoring
        stopped_scoring = case_scoring.stop_all()
    except Exception:  # noqa: BLE001
        stopped_scoring = []
    return {"blocked": True, "stopped": stopped, "cancelled": cancelled,
            "preflight_stopped": stopped_preflight,
            "scoring_stopped": stopped_scoring, "errors": errors,
            "note": "在途外部请求可能无法撤回；本系统不再发起新的模型请求。"}


def _stop_preflight_jobs() -> list[str]:
    from . import clarification
    stopped = []
    for context in task_context.list_task_contexts():
        job_id = str(context.get("preflight_job_id") or "")
        if not job_id:
            continue
        try:
            clarification.stop_preflight(job_id)
            stopped.append(job_id)
            task_context.update_stage(str(context.get("run_id") or ""),
                                      task_context.STAGE_FAILED,
                                      pipeline_status="GLOBAL_STOP")
        except Exception:  # noqa: BLE001
            continue
    return stopped


def allow_models() -> dict:
    state = control.allow()
    return {"blocked": state["models_blocked"], "note": "模型请求准入已重新允许。"}


def snapshot() -> dict:
    data = sync()
    running = _running(data)
    queued = _queued(data)
    state = control.load()
    return {
        "running": [{
            "run_id": item["run_id"], "status": item.get("status"),
            "backend": item.get("backend"), "model": item.get("model"),
            "prompt_version": item.get("prompt_version"),
            "job_id": item.get("job_id"), "launched_at": item.get("launched_at"),
            "input_name": item.get("input_name"),
        } for item in running],
        "queued": [{
            "run_id": item["run_id"], "status": "queued",
            "backend": item.get("backend"), "model": item.get("model"),
            "prompt_version": item.get("prompt_version"),
            "queued_at": item.get("queued_at"), "position": index,
            "input_name": item.get("input_name"),
        } for index, item in enumerate(queued, 1)],
        "running_count": len(running), "queued_count": len(queued),
        "concurrency_limit": state["concurrency_limit"],
        "codebuddy_limit": state["codebuddy_limit"],
        "models_blocked": state["models_blocked"],
        "task_time_limit_minutes": state["task_time_limit_minutes"],
    }


def _worker_loop() -> None:
    while not _WORKER_STOP.is_set():
        try:
            promote()
        except Exception:  # noqa: BLE001 - keep the supervisor alive
            pass
        _WORKER_STOP.wait(3.0)


def start_worker() -> None:
    global _WORKER
    with _LOCK:
        if _WORKER is not None and _WORKER.is_alive():
            return
        _WORKER_STOP.clear()
        _WORKER = threading.Thread(target=_worker_loop, name="uat-v2-scheduler",
                                   daemon=True)
        _WORKER.start()


def stop_worker() -> None:
    _WORKER_STOP.set()
