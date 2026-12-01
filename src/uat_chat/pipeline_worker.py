"""Detached supervisor entry point. It must not import Streamlit."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def write(path, data):
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _offline_test_guard(config: dict) -> None:
    """Fail closed for test-only Runs; normal production has no marker."""
    root = Path(str(config.get("root") or "")).resolve()
    run_id = str(config.get("run_id") or "").strip()
    if not run_id:
        return
    marker = root / "test_artifacts" / "offline" / "fail_closed" / f"{run_id}.json"
    if not marker.is_file():
        return
    try:
        payload = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError) as exc:
        raise RuntimeError("OFFLINE_TEST_CONFIG_INVALID") from exc
    harness = Path(str(payload.get("harness_dir") or "")).resolve()
    fixture = Path(str(payload.get("fixture") or "")).resolve()
    if not (harness / "sitecustomize.py").is_file():
        raise RuntimeError("OFFLINE_TEST_HARNESS_MISSING")
    if not fixture.is_file():
        raise RuntimeError("OFFLINE_TEST_FIXTURE_MISSING")
    # The marker is authoritative for this Run/Attempt, including delayed
    # promotion and Resume after the parent test environment was restored.
    os.environ["UAT_TEST_HARNESS"] = "1"
    os.environ["UAT_TEST_HARNESS_DIR"] = str(harness)
    os.environ["UAT_TEST_PROJECT_ROOT"] = str(root)
    os.environ["UAT_OFFLINE_BASE_FIXTURE"] = str(fixture)
    for key, env_name in (("barrier_dir", "UAT_TEST_BARRIER_DIR"),
                          ("request_log", "UAT_TEST_REQUEST_LOG")):
        value = str(payload.get(key) or "").strip()
        if value:
            os.environ[env_name] = value
    os.environ["PYTHONPATH"] = (
        str(harness) + os.pathsep + os.environ.get("PYTHONPATH", ""))


def main():
    if len(sys.argv) != 2:
        return 2
    config = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    _offline_test_guard(config)
    # Durable per-Job process identity; each Job is one Execution Attempt.
    from uat_services.process_identity import record_process, registry_path
    _registry = registry_path(Path(sys.argv[1]).parent)
    os.environ["UAT_PROCESS_REGISTRY"] = str(_registry)
    record_process(_registry, "supervisor", os.getpid(),
                   attempt=str(config.get("job_id") or ""),
                   run_id=str(config.get("run_id") or ""))
    status = Path(config["status_path"])
    log = Path(config["log_path"])
    # Ensure the log directory exists even if the worker is started separately.
    log.parent.mkdir(parents=True, exist_ok=True)
    record = {"job_id": config["job_id"], "status": "running", "started_at": config["started_at"]}
    return_code = 1
    try:
        with log.open("a", encoding="utf-8", buffering=1) as output:
            # The supervisor itself has no console on Windows. Without this
            # flag its console-based ai_main.py child can create a visible
            # cmd/terminal window, and closing that window can kill the Run.
            # CREATE_NO_WINDOW keeps stdout/stderr in the existing log file.
            child_kwargs = {}
            if os.name == "nt":
                child_kwargs["creationflags"] = (
                    getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
                # Secondary safeguard: hide child console windows explicitly.
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                startupinfo.wShowWindow = subprocess.SW_HIDE
                child_kwargs["startupinfo"] = startupinfo
            child = subprocess.Popen(config["command"], cwd=config["root"], env=os.environ.copy(),
                                     stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                                     close_fds=True, **child_kwargs)
            record["pid"] = child.pid
            record_process(_registry, "ai_main", child.pid,
                           attempt=str(config.get("job_id") or ""),
                           run_id=str(config.get("run_id") or ""))
            write(status, record)
            return_code = child.wait()
    except BaseException:
        with log.open("a", encoding="utf-8") as output:
            output.write("\n[Detached Worker Error]\n" + traceback.format_exc() + "\n")
    record.update(status="completed" if return_code == 0 else "failed", return_code=return_code, finished_at=stamp())
    write(status, record)
    return return_code


if __name__ == "__main__":
    sys.exit(main())
