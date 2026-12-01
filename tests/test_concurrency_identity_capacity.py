# -*- coding: utf-8 -*-
"""Concurrency identity + capacity (offline; no Worker, model or real queue write).

Covers the pointer/identity layer for ANY configured concurrency limit:

- every launch records its OWN job id even when the legacy global
  ``active_pipeline.json`` pointer is overwritten by another launch (A/B/C/D);
- ``job_for_run`` prefers the Run's live/newest job and never another Run's job;
- ``promote`` follows ``control.concurrency_limit`` (parameterized 1..4, nothing
  hard-coded) and counts a Run whose queue entry was queued/poisoned/lost but
  whose Worker is provably alive, so the next queued Run never starts as an
  extra (limit + 1) task.
"""
from __future__ import annotations

import json
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.uat_chat import pipeline_job  # noqa: E402
from uat_services import pipeline_launch, scheduler, task_context, task_manager  # noqa: E402


def _job_id(index: int) -> str:
    return ("%032x" % (index + 1))


def _job(run_id: str, job_id: str, status: str = "running",
         started_at: str = "2026-11-27T05:00:00+00:00") -> dict:
    return {"job_id": job_id, "run_id": run_id, "status": status,
            "pid": 1234, "started_at": started_at,
            "input_name": "req.docx", "config_file": ""}


class _LaunchHandle:
    def __init__(self, job_id: str):
        self._uat_job_id = job_id
        self._uat_job_log_path = "C:/tmp/%s.log" % job_id


class LaunchIdentityTests(unittest.TestCase):
    def setUp(self):
        folder = ROOT / "test_artifacts" / "offline" / (
            "concurrency_identity_" + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        self.folder = folder

    def test_launch_job_returns_its_own_job_id(self):
        root = self.folder / "project"
        root.mkdir()
        with patch.object(pipeline_job.subprocess, "Popen",
                          lambda *args, **kwargs: MagicMock()):
            process = pipeline_job.launch_job(
                root, [sys.executable, "-c", "pass"],
                {"UAT_APP_RUN_ID": "run_1"}, input_name="req.docx")
        job_id = process._uat_job_id
        self.assertRegex(job_id, r"^[0-9a-f]{32}$")
        config = json.loads((root / "data" / "output" / "pipeline_jobs" /
                             job_id / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(config["job_id"], job_id)
        self.assertEqual(config["run_id"], "run_1")
        pointer = json.loads((root / "data" / "output" / "active_pipeline.json")
                             .read_text(encoding="utf-8"))
        self.assertEqual(pointer["job_id"], job_id)

    def test_launch_pipeline_records_its_handle_while_pointer_moves(self):
        input_path = self.folder / "req.docx"
        input_path.write_bytes(b"offline")
        runs = ["run_a", "run_b", "run_c", "run_d"]
        saved: dict[str, str] = {}
        for index, run_id in enumerate(runs):
            foreign = {"id": _job_id(99), "log_file": "foreign.log",
                       "run_id": "other_run"}
            with patch.object(pipeline_job, "launch_job",
                              return_value=_LaunchHandle(_job_id(index))), \
                 patch.object(pipeline_job, "read_active_job", return_value=foreign), \
                 patch.object(pipeline_launch.task_context, "load_task_context",
                              return_value={}), \
                 patch.object(pipeline_launch.task_context, "save_task_context") as save:
                result = pipeline_launch.launch_pipeline(
                    run_id=run_id, input_path=str(input_path),
                    input_name="req.docx", backend="direct_api",
                    model="deepseek-v4.1-flash", prompt_version="H0",
                    bank_v1=False, react=False, issue_agent=False)
            saved[run_id] = save.call_args.kwargs["job_id"]
            self.assertEqual(result["job_id"], _job_id(index))
        self.assertEqual(saved, {run: _job_id(index)
                                 for index, run in enumerate(runs)})

    def test_job_for_run_prefers_live_and_newest_within_the_run(self):
        old = _job("run_a", _job_id(1), status="completed",
                   started_at="2026-11-27T04:00:00+00:00")
        new = _job("run_a", _job_id(2), status="running")
        other = _job("run_b", _job_id(3), status="running")
        with patch.object(task_context, "load_task_context", return_value={}), \
             patch.object(task_manager, "list_jobs", return_value=[old, new, other]), \
             patch.object(task_manager, "job_is_stale", return_value=False):
            job = task_manager.job_for_run("run_a")
        self.assertEqual(job["job_id"], _job_id(2))

    def test_job_for_run_never_returns_another_runs_job(self):
        context = {"job_id": _job_id(3)}  # poisoned pointer to run_b's job
        run_a_job = _job("run_a", _job_id(2))
        run_b_job = _job("run_b", _job_id(3))
        with patch.object(task_context, "load_task_context", return_value=context), \
             patch.object(task_manager, "list_jobs",
                          return_value=[run_b_job, run_a_job]), \
             patch.object(task_manager, "job_is_stale", return_value=False):
            job = task_manager.job_for_run("run_a")
        self.assertEqual(job["job_id"], _job_id(2))


class CapacityTests(unittest.TestCase):
    """promote() capacity is driven by the configured limit, never a constant."""

    def test_live_job_prefilter_skips_dead_and_old_records(self):
        recent = "2026-11-27T05:00:00+00:00"
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).isoformat()
        old = "2020-01-01T00:00:00+00:00"
        dead = _job("run_dead", _job_id(1), started_at=recent)
        dead["pid"] = 2000
        jobs = [
            _job("run_live", _job_id(0), started_at=recent),
            dead,
            {"job_id": _job_id(2), "run_id": "run_starting",
             "status": "starting", "pid": None, "started_at": now},
            {"job_id": _job_id(3), "run_id": "run_old_nopid",
             "status": "running", "pid": None, "started_at": old},
            _job("run_done", _job_id(4), status="completed", started_at=recent),
        ]
        with patch.object(task_manager, "list_jobs", return_value=jobs), \
             patch.object(scheduler.process_identity, "process_alive",
                          side_effect=lambda pid: int(pid) == 1234):
            live = scheduler._running_jobs_by_run()
        self.assertEqual(set(live), {"run_live", "run_starting"})
        self.assertEqual(live["run_live"]["job_id"], _job_id(0))

    def _run_promote(self, limit: int, *, poison_index: int | None = None,
                     orphan: bool = False):
        live_ids = [_job_id(index) for index in range(limit)]
        # An orphan live Worker has no entry, so it must occupy a slot that
        # would otherwise be free: seed one fewer known running entry.
        run_count = max(0, limit - 1) if orphan else limit
        entries = []
        for index in range(run_count):
            status = "failed" if index == poison_index else "launched"
            entry = {"run_id": "run_%d" % index, "status": status,
                     "job_id": live_ids[index], "reason": ""}
            if status == "failed":
                entry["reason"] = "LAUNCH_FAILED: duplicate launch"
            entries.append(entry)
        entries.append({"run_id": "run_queued", "status": "queued",
                        "job_id": "", "reason": ""})
        state = {"schema": scheduler.STATE_SCHEMA, "entries": entries}
        jobs = {"run_%d" % index: _job("run_%d" % index, live_ids[index])
                for index in range(run_count)}
        if orphan:
            jobs["run_orphan"] = _job("run_orphan", _job_id(50))
        launcher = MagicMock()
        with patch.object(scheduler, "sync", return_value=state), \
             patch.object(scheduler, "_save"), \
             patch.object(scheduler, "LAUNCHER", launcher), \
             patch.object(scheduler, "_running_jobs_by_run", return_value=jobs), \
             patch.object(task_context, "load_task_context", return_value={}), \
             patch.object(task_manager, "job_status", side_effect=lambda job_id: {
                 "job_id": job_id, "status": "running", "run_id": "run_x",
                 "started_at": "2026-11-27T05:00:00+00:00", "pid": 1}), \
             patch.object(task_manager, "job_is_stale", return_value=False), \
             patch.object(scheduler.control, "require_models_allowed"), \
             patch.object(scheduler.control, "load",
                          return_value={"concurrency_limit": limit,
                                        "codebuddy_limit": 1}):
            scheduler.promote()
        return state, launcher

    def test_queued_run_waits_at_every_configured_limit(self):
        for limit in (1, 2, 3, 4):
            with self.subTest(limit=limit):
                state, launcher = self._run_promote(limit)
                queued = [entry for entry in state["entries"]
                          if entry["run_id"] == "run_queued"]
                self.assertEqual(queued[0]["status"], "queued")
                launcher.assert_not_called()

    def test_poisoned_live_entry_still_occupies_a_slot(self):
        for limit in (1, 2, 3, 4):
            with self.subTest(limit=limit):
                state, launcher = self._run_promote(limit, poison_index=0)
                poisoned = [entry for entry in state["entries"]
                            if entry["run_id"] == "run_0"][0]
                self.assertEqual(poisoned["status"], "launched")
                self.assertEqual(poisoned["job_id"], _job_id(0))
                queued = [entry for entry in state["entries"]
                          if entry["run_id"] == "run_queued"][0]
                self.assertEqual(queued["status"], "queued")
                launcher.assert_not_called()

    def test_orphan_live_job_without_entry_occupies_a_slot(self):
        for limit in (1, 2):
            with self.subTest(limit=limit):
                state, launcher = self._run_promote(limit, orphan=True)
                self.assertTrue(any(entry["run_id"] == "run_orphan"
                                    and entry["status"] == "launched"
                                    for entry in state["entries"]))
                queued = [entry for entry in state["entries"]
                          if entry["run_id"] == "run_queued"][0]
                self.assertEqual(queued["status"], "queued")
                launcher.assert_not_called()

    def test_queued_entry_with_live_worker_is_adopted_not_relaunched(self):
        state = {"schema": scheduler.STATE_SCHEMA, "entries": [
            {"run_id": "run_a", "status": "queued", "job_id": "", "reason": ""},
            {"run_id": "run_queued", "status": "queued", "job_id": "", "reason": ""},
        ]}
        jobs = {"run_a": _job("run_a", _job_id(0))}
        launcher = MagicMock()
        with patch.object(scheduler, "sync", return_value=state), \
             patch.object(scheduler, "_save"), \
             patch.object(scheduler, "LAUNCHER", launcher), \
             patch.object(scheduler, "_running_jobs_by_run", return_value=jobs), \
             patch.object(task_context, "load_task_context", return_value={}), \
             patch.object(task_manager, "job_status", side_effect=lambda job_id: {
                 "job_id": job_id, "status": "running", "run_id": "run_a",
                 "started_at": "2026-11-27T05:00:00+00:00", "pid": 1}), \
             patch.object(task_manager, "job_is_stale", return_value=False), \
             patch.object(scheduler.control, "require_models_allowed"), \
             patch.object(scheduler.control, "load",
                          return_value={"concurrency_limit": 1,
                                        "codebuddy_limit": 1}):
            scheduler.promote()
        adopted = [entry for entry in state["entries"]
                   if entry["run_id"] == "run_a"][0]
        self.assertEqual(adopted["status"], "launched")
        self.assertEqual(adopted["job_id"], _job_id(0))
        queued = [entry for entry in state["entries"]
                  if entry["run_id"] == "run_queued"][0]
        self.assertEqual(queued["status"], "queued")
        launcher.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
