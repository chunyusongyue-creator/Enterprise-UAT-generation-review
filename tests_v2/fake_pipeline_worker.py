"""Fake pipeline worker used only by V2 isolation tests.

It writes a unique log and checkpoint inside its own Run directory, then exits.
No bank rule, model or real Run is touched.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--job-dir", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--seconds", type=float, default=6.0)
    args = parser.parse_args()
    job_dir = Path(args.job_dir)
    run_dir = Path(args.run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = job_dir / "pipeline.log"
    status_path = job_dir / "status.json"
    log_path.write_text("fake worker %s started\n" % args.run_id, encoding="utf-8")
    (run_dir / "fake_checkpoint.json").write_text(json.dumps({
        "run_id": args.run_id, "pid": os.getpid(), "started_at": stamp(),
    }), encoding="utf-8")
    status_path.write_text(json.dumps({
        "job_id": job_dir.name, "status": "running", "pid": os.getpid(),
        "started_at": stamp(),
    }), encoding="utf-8")
    deadline = time.time() + max(0.5, args.seconds)
    step = 0
    while time.time() < deadline:
        step += 1
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write("[fake] stage %d for %s\n" % (step, args.run_id))
        time.sleep(0.4)
    (run_dir / "fake_output.txt").write_text("output of " + args.run_id, encoding="utf-8")
    status_path.write_text(json.dumps({
        "job_id": job_dir.name, "status": "completed", "pid": os.getpid(),
        "started_at": stamp(), "finished_at": stamp(), "return_code": 0,
    }), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
