from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path


def test_request_barrier(stage: str = "") -> None:
    """Block only the first test request for this Run until its release file exists."""
    barrier_dir = os.environ.get("UAT_TEST_BARRIER_DIR", "").strip()
    run_id = os.environ.get("UAT_APP_RUN_ID", "").strip() or "unknown"
    if not barrier_dir:
        return
    folder = Path(barrier_dir)
    folder.mkdir(parents=True, exist_ok=True)
    started = folder / f"{run_id}.started.json"
    release = folder / f"{run_id}.release"
    if release.exists():
        return
    if not started.exists():
        started.write_text(json.dumps({
            "run_id": run_id, "pid": os.getpid(),
            "backend": os.environ.get("UAT_LLM_BACKEND", ""),
            "stage": stage,
            "started_at": datetime.now().astimezone().isoformat(),
        }), encoding="utf-8")
    deadline = time.time() + float(os.environ.get("UAT_TEST_BARRIER_TIMEOUT", "30"))
    while time.time() < deadline:
        if release.exists():
            return
        time.sleep(0.05)
    (folder / f"{run_id}.timeout.json").write_text(json.dumps({
        "run_id": run_id, "pid": os.getpid(), "stage": stage,
        "reason": "TEST_REQUEST_BARRIER_TIMEOUT",
    }), encoding="utf-8")
    raise TimeoutError(f"TEST_REQUEST_BARRIER_TIMEOUT:{run_id}")


def record_test_request(**fields) -> None:
    path = os.environ.get("UAT_TEST_REQUEST_LOG", "").strip()
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                **fields,
                "pid": os.getpid(),
                "run_id": os.environ.get("UAT_APP_RUN_ID", ""),
                "backend": os.environ.get("UAT_LLM_BACKEND", ""),
                "at": datetime.now().astimezone().isoformat(),
            }, ensure_ascii=False) + "\n")
    except OSError:
        pass
