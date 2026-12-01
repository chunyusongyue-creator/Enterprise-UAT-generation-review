"""Durable, browser-independent runner for one UAT generation process.

A small supervisor child owns ai_main.py and its output file. The Streamlit
request may disappear without closing ai_main's stdout pipe or killing it.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path


def _time():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write(path: Path, payload: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _base(root):
    root = Path(root).resolve()
    return root / "data" / "output" / "pipeline_jobs", root / "data" / "output" / "active_pipeline.json"


def launch_job(root: Path, pipeline_command: list[str], env: dict, *, input_name: str):
    """Start a detached supervisor. Never store secrets from env on disk."""
    root = Path(root).resolve()
    jobs, pointer = _base(root)
    job_id = uuid.uuid4().hex
    job_dir = jobs / job_id
    job_dir.mkdir(parents=True, exist_ok=False)
    status_file = job_dir / "status.json"
    log_file = job_dir / "pipeline.log"
    # Create the log before launching the detached worker; Streamlit may read it immediately.
    log_file.touch(exist_ok=False)
    config_file = job_dir / "config.json"
    # Record the production Run ID (UAT_APP_RUN_ID) so result management can
    # associate this job with exactly the Run ai_main.py writes.  No secret and
    # no full environment is persisted.
    _write(config_file, {
        "job_id": job_id, "command": pipeline_command,
        "root": str(root), "input_name": input_name,
        "run_id": str((env or {}).get("UAT_APP_RUN_ID") or ""),
        "log_path": str(log_file), "status_path": str(status_file),
        "started_at": _time(),
    })
    _write(status_file, {"job_id": job_id, "status": "starting", "started_at": _time()})
    _write(pointer, {"job_id": job_id, "schema": 1})
    flags = 0
    kwargs = {}
    if os.name == "nt":
        # CREATE_NO_WINDOW prevents a visible console for the background supervisor.
        # Do not combine it with DETACHED_PROCESS (Windows treats them as incompatible).
        # Keep the independent process group for existing task-management behavior.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        kwargs["creationflags"] = flags
        # Hide the Python supervisor window as a secondary safeguard on Windows.
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = startupinfo
    else:
        kwargs["start_new_session"] = True
    supervisor = subprocess.Popen(
        [sys.executable, "-u", str(Path(__file__).with_name("pipeline_worker.py")), str(config_file)],
        cwd=str(root), env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        close_fds=True, **kwargs,
    )
    supervisor._uat_job_log_path = log_file
    supervisor._uat_job_status_path = status_file
    # The launch handle is the authoritative identity of THIS job.  The global
    # active_pipeline.json pointer stays for legacy Streamlit callers, but
    # concurrent launches (A/B/C) may overwrite it, so callers must not use it
    # to attribute a job to a Run.
    supervisor._uat_job_id = job_id
    return supervisor


def read_active_job(root: Path) -> dict | None:
    jobs, pointer = _base(root)
    try:
        info = json.loads(pointer.read_text(encoding="utf-8"))
        job_id = info.get("job_id", "")
        if not isinstance(job_id, str) or len(job_id) != 32 or any(c not in "0123456789abcdef" for c in job_id):
            return None
        job_dir = jobs / job_id
        config = json.loads((job_dir / "config.json").read_text(encoding="utf-8"))
        status = json.loads((job_dir / "status.json").read_text(encoding="utf-8"))
        if config.get("job_id") != job_id or status.get("job_id") != job_id:
            return None
        return {"id": job_id, "log_file": job_dir / "pipeline.log",
                "input_name": config.get("input_name", ""),
                "run_id": config.get("run_id", ""), **status}
    except (OSError, ValueError, TypeError):
        return None


def clear_active_job(root: Path):
    _, pointer = _base(root)
    pointer.unlink(missing_ok=True)


def read_job_lines(job: dict) -> list[str]:
    try:
        return Path(job["log_file"]).read_text(encoding="utf-8", errors="replace").splitlines()
    except (OSError, ValueError):
        return []
