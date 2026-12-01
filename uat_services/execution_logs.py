"""Persist the real execution log of a Run inside its own directory once.

The source is the existing pipeline_job stdout log.  Copying it (never moving)
keeps the task-centre view working and gives History a stable, Run-scoped log
for completed, failed, stopped and interrupted tasks.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path

from . import paths, task_context, task_manager


def _job_for(run_id: str) -> dict | None:
    job = task_manager.job_for_run(run_id)
    if job:
        return job
    context = task_context.load_task_context(run_id)
    job_id = str(context.get("job_id") or "")
    return task_manager.job_status(job_id) if job_id else None


def persist_run_log(run_id: str, *, job: dict | None = None) -> dict:
    folder = paths.run_folder(run_id)
    if folder is None:
        return {"persisted": False, "reason": "RUN_NOT_FOUND"}
    target_dir = folder / "logs"
    target = target_dir / "execution.log"
    if target.is_file() and not target.is_symlink():
        return {"persisted": True, "reason": "ALREADY_PRESENT", "path": str(target)}
    job = job or _job_for(run_id)
    source = Path(str((job or {}).get("log_file") or ""))
    if not source.is_file():
        return {"persisted": False, "reason": "NO_JOB_LOG"}
    target_dir.mkdir(parents=True, exist_ok=True)
    try:
        content = source.read_bytes()
    except OSError:
        return {"persisted": False, "reason": "LOG_READ_FAILED"}
    temp = target.with_name(target.name + ".tmp")
    try:
        temp.write_bytes(content)
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    meta = {
        "schema_version": "UAT_EXECUTION_LOG_V1",
        "run_id": run_id,
        "source": "pipeline_job",
        "job_id": str((job or {}).get("job_id") or ""),
        "persisted_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        "note": "Original stdout/stderr of ai_main.py; append-only copy.",
    }
    paths.atomic_write_json(target_dir / "execution_log.json", meta)
    return {"persisted": True, "reason": "COPIED", "path": str(target), "bytes": len(content)}
