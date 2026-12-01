# -*- coding: utf-8 -*-
"""Stale Job reclamation and dynamic slot release (lightweight)."""
from __future__ import annotations

import json
import subprocess
import sys
import uuid
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from uat_services import process_identity, scheduler, task_context, task_manager


class StaleJobTests(unittest.TestCase):
    def _job(self, status: str, age: int, pid=None) -> dict:
        return {"status": status, "pid": pid,
                "started_at": (datetime.now().astimezone()
                               - timedelta(seconds=age)).isoformat()}

    def test_normal_starting_is_kept(self):
        self.assertFalse(task_manager.job_is_stale(self._job("starting", 5)))

    def test_starting_without_pid_after_grace_is_stale(self):
        self.assertTrue(task_manager.job_is_stale(self._job("starting", 200)))

    def test_running_without_pid_after_grace_is_stale(self):
        self.assertTrue(task_manager.job_is_stale(self._job("running", 200)))

    def test_recent_running_without_pid_is_kept(self):
        self.assertFalse(task_manager.job_is_stale(self._job("running", 5)))

    def test_dead_worker_without_live_child_is_stale(self):
        with patch.object(task_manager, "process_alive", return_value=False), \
             patch.object(task_manager, "list_owned_processes", return_value={}):
            self.assertEqual(
                task_manager.job_stale_reason(self._job("running", 5, pid=1234)),
                "STALE_WORKER_EXITED")

    def test_live_worker_is_not_cleaned(self):
        with patch.object(task_manager, "process_alive", return_value=True):
            self.assertFalse(task_manager.job_is_stale(self._job("running", 9999, pid=1234)))

    def test_dead_supervisor_with_live_ai_main_child_keeps_slot(self):
        config = Path("test_artifacts/offline") / (
            "stale_config_" + uuid.uuid4().hex + ".json")
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({
            "command": ["python", "ai_main.py", "C:/fixtures/run_a.docx"],
            "run_id": "run-a",
        }), encoding="utf-8")
        job = self._job("running", 5, pid=1234)
        job["config_file"] = str(config)
        try:
            with patch.object(task_manager, "process_alive", return_value=False), \
                 patch.object(task_manager, "list_owned_processes", return_value={
                     4321: "python ai_main.py C:/fixtures/run_a.docx"}):
                self.assertEqual(task_manager.job_stale_reason(job), "")
                self.assertFalse(task_manager.job_is_stale(job))
        finally:
            config.unlink(missing_ok=True)

    def test_unrelated_ai_main_child_does_not_keep_slot(self):
        config = Path("test_artifacts/offline") / (
            "stale_config_" + uuid.uuid4().hex + ".json")
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(json.dumps({
            "command": ["python", "ai_main.py", "C:/fixtures/run_a.docx"],
        }), encoding="utf-8")
        job = self._job("running", 5, pid=1234)
        job["config_file"] = str(config)
        try:
            with patch.object(task_manager, "process_alive", return_value=False), \
                 patch.object(task_manager, "list_owned_processes", return_value={
                     4321: "python ai_main.py C:/fixtures/run_b.docx"}):
                self.assertEqual(task_manager.job_stale_reason(job),
                                 "STALE_WORKER_EXITED")
        finally:
            config.unlink(missing_ok=True)

    def test_real_orphan_cli_keeps_slot_until_it_exits(self):
        base = Path("test_artifacts/offline") / ("orphan_" + uuid.uuid4().hex)
        base.mkdir(parents=True, exist_ok=True)
        config = base / "config.json"
        config.write_text(json.dumps({"command": ["python", "ai_main.py", "x.docx"]}),
                          encoding="utf-8")
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        registry = process_identity.registry_path(base)
        process_identity.record_process(registry, "codebuddy_cli", child.pid,
                                        attempt="old-attempt", run_id="run-a")
        job = self._job("running", 5, pid=-1)
        job["config_file"] = str(config)
        try:
            with patch.object(task_manager, "process_alive", return_value=False):
                self.assertEqual(task_manager.job_stale_reason(job), "")
                self.assertFalse(task_manager.job_is_stale(job))
                child.terminate()
                child.wait(timeout=10)
                self.assertEqual(task_manager.job_stale_reason(job), "STALE_WORKER_EXITED")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)

    def test_pid_reuse_create_time_mismatch_is_not_trusted(self):
        base = Path("test_artifacts/offline") / ("reuse_" + uuid.uuid4().hex)
        base.mkdir(parents=True, exist_ok=True)
        config = base / "config.json"
        config.write_text(json.dumps({"command": ["python", "ai_main.py", "x.docx"]}),
                          encoding="utf-8")
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        registry = process_identity.registry_path(base)
        process_identity.record_process(registry, "ai_main", child.pid,
                                        create_time=0.0, attempt="old", run_id="run-a")
        job = self._job("running", 5, pid=-1)
        job["config_file"] = str(config)
        try:
            # The PID exists, but its creation time does not match the record.
            self.assertEqual(process_identity.live_owned_pids(registry), [])
            with patch.object(task_manager, "process_alive", return_value=False):
                self.assertEqual(task_manager.job_stale_reason(job), "STALE_WORKER_EXITED")
        finally:
            child.terminate()
            child.wait(timeout=10)

    def test_execution_attempt_registries_are_isolated(self):
        base_a = Path("test_artifacts/offline") / ("attempt_a_" + uuid.uuid4().hex)
        base_b = Path("test_artifacts/offline") / ("attempt_b_" + uuid.uuid4().hex)
        base_a.mkdir(parents=True, exist_ok=True)
        base_b.mkdir(parents=True, exist_ok=True)
        config_a = base_a / "config.json"
        config_b = base_b / "config.json"
        config_a.write_text(json.dumps({"command": ["python", "ai_main.py", "same.docx"]}),
                            encoding="utf-8")
        config_b.write_text(json.dumps({"command": ["python", "ai_main.py", "same.docx"]}),
                            encoding="utf-8")
        child_a = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        child_b = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        process_identity.record_process(process_identity.registry_path(base_a),
                                        "codebuddy_cli", child_a.pid,
                                        attempt="attempt-a", run_id="same-run")
        process_identity.record_process(process_identity.registry_path(base_b),
                                        "codebuddy_cli", child_b.pid,
                                        attempt="attempt-b", run_id="same-run")
        job_a = self._job("running", 5, pid=-1)
        job_a["config_file"] = str(config_a)
        try:
            live_a = task_manager.job_live_processes(job_a)
            self.assertIn(child_a.pid, live_a)
            self.assertNotIn(child_b.pid, live_a)
        finally:
            for child in (child_a, child_b):
                child.terminate()
                child.wait(timeout=10)

    def test_unverifiable_child_scan_keeps_slot(self):
        job = self._job("running", 5, pid=1234)
        with patch.object(task_manager, "process_alive", return_value=False), \
             patch.object(task_manager, "list_owned_processes", return_value=None):
            self.assertEqual(task_manager.job_stale_reason(job), "")

    def test_sync_releases_stale_slot_without_deleting_run(self):
        state = {"schema": scheduler.STATE_SCHEMA, "entries": [{
            "run_id": "stale-run", "status": "launched",
            "job_id": "a" * 32, "stop_requested_at": "",
        }]}
        stale_job = self._job("starting", 999)
        with patch.object(scheduler, "_load", return_value=state), \
             patch.object(scheduler, "_save"), \
             patch.object(scheduler, "_job", return_value=stale_job), \
             patch.object(scheduler, "paths") as paths, \
             patch.object(scheduler, "execution_logs") as logs, \
             patch.object(scheduler.task_context, "update_stage") as stage, \
             patch.object(scheduler, "_capture_summary"):
            paths.run_folder.return_value = None
            scheduler.sync()
        self.assertEqual(state["entries"][0]["status"], "finished")
        self.assertEqual(state["entries"][0]["reason"], "STALE_STARTING_NO_PID")
        stage.assert_called_once()
        self.assertEqual(stage.call_args.args[1], task_context.STAGE_FAILED)


    def test_stale_release_starts_next_queued_task(self):
        state = {"schema": scheduler.STATE_SCHEMA, "entries": [
            {"run_id": "stale-run", "status": "launched",
             "job_id": "a" * 32, "stop_requested_at": "",
             "backend": "direct_api", "model": "deepseek-v4.1-flash"},
            {"run_id": "next-run", "status": "queued", "job_id": "",
             "backend": "direct_api", "model": "deepseek-v4.1-flash"},
        ]}
        stale_job = self._job("starting", 999)
        launched = []
        with patch.object(scheduler, "_load", return_value=state), \
             patch.object(scheduler, "_save"), \
             patch.object(scheduler, "_job", return_value=stale_job), \
             patch.object(scheduler, "paths") as paths, \
             patch.object(scheduler, "execution_logs") as logs, \
             patch.object(scheduler.task_context, "update_stage"), \
             patch.object(scheduler, "_capture_summary"), \
             patch.object(scheduler.control, "load", return_value={
                 "concurrency_limit": 2, "codebuddy_limit": 1,
                 "models_blocked": False}), \
             patch.object(scheduler, "_launch", side_effect=lambda entry: launched.append(entry["run_id"])):
            paths.run_folder.return_value = None
            scheduler.promote()
        self.assertEqual(launched, ["next-run"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
