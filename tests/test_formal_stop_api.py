# -*- coding: utf-8 -*-
"""Formal Stop API contract (offline, no real Worker / model / history).

Covers the production failure where POST /api/tasks/{run_id}/stop returned
409 STOP_REFUSED because the ordinary Stop fell through to the legacy
process-scan + taskkill path:

- a legal running Run must be accepted for a cooperative stop;
- the graceful marker must really be written for that Run only;
- the forced-kill path must never be called by the ordinary Stop;
- an unprovable/inactive target must still be refused safely (409).
"""
from __future__ import annotations

import json
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from api import main as api_main  # noqa: E402
from uat_services import scheduler, task_context, task_manager  # noqa: E402

JOB_ID = "0123456789abcdef0123456789abcdef"


class FormalStopApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = api_main.create_app()

    def setUp(self):
        folder = (ROOT / "test_artifacts" / "offline" /
                  ("stop_api_" + uuid.uuid4().hex[:10]))
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: __import__("shutil").rmtree(folder, ignore_errors=True))
        self.state = folder / "scheduler.json"
        self.stops = folder / "_task_stops"
        self.stops.mkdir()
        self.run_id = uuid.uuid4().hex
        self.other_run = uuid.uuid4().hex
        self.stage_calls = []

        patches = [
            patch.object(scheduler, "_state_path", lambda: self.state),
            patch.object(scheduler, "_task_stop_path",
                         lambda run_id: self.stops / (str(run_id) + ".stop")),
            patch.object(scheduler, "_task_graceful_path",
                         lambda run_id: self.stops / (str(run_id) + ".graceful")),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    # ---------------------------------------------------------------- helpers
    def _live_job(self, run_id: str, **overrides) -> dict:
        job = {"job_id": JOB_ID, "status": "running", "pid": 4321,
               "run_id": run_id, "started_at": "2026-11-27T05:00:00+00:00",
               "input_name": "req.docx", "config_file": ""}
        job.update(overrides)
        return job

    def _seed(self, entries: list[dict]) -> None:
        scheduler._save({"schema": scheduler.STATE_SCHEMA, "entries": entries})

    def _entry(self, run_id: str) -> dict | None:
        data = json.loads(self.state.read_text(encoding="utf-8"))
        for item in data.get("entries") or []:
            if item.get("run_id") == run_id:
                return item
        return None

    def _marker(self, run_id: str) -> Path:
        return self.stops / (run_id + ".graceful")

    def _post_stop(self, run_id: str):
        return TestClient(self.app).post(
            "/api/tasks/%s/stop" % run_id,
            headers={"X-UAT-Client": "formal-stop-api-test"})

    def _stop_patches(self, run_id: str, job: dict | None):
        """Patch identity probes and forbid the legacy forced-kill path."""
        recorder = {"job_for_run": [], "stale": [], "stop_task": [], "stopper": []}

        def _job_for_run(candidate):
            recorder["job_for_run"].append(candidate)
            return job if candidate == run_id else None

        def _is_stale(candidate):
            recorder["stale"].append(candidate)
            return False

        def _stop_task(candidate):
            recorder["stop_task"].append(candidate)
            raise AssertionError("ordinary Stop must not call task_manager.stop_task")

        def _stopper(candidate):
            recorder["stopper"].append(candidate)
            raise AssertionError("ordinary Stop must not call the hard STOPPER")

        return recorder, [
            patch.object(task_manager, "job_for_run", side_effect=_job_for_run),
            patch.object(task_manager, "job_is_stale", side_effect=_is_stale),
            patch.object(task_manager, "stop_task", side_effect=_stop_task),
            patch.object(scheduler, "STOPPER", side_effect=_stopper),
            patch.object(task_context, "load_task_context",
                         return_value={"run_id": run_id,
                                       "run_config": {"backend": "direct_api"}}),
            patch.object(task_context, "update_stage",
                         side_effect=lambda *a, **k: self.stage_calls.append((a, k))),
        ]

    # ------------------------------------------------------------------ tests
    def test_stop_accepts_live_run_whose_queue_entry_was_marked_failed(self):
        self._seed([{"run_id": self.run_id, "status": "failed",
                     "job_id": "", "launched_at": "",
                     "reason": "LAUNCH_FAILED: duplicate launch"}])
        recorder, patchers = self._stop_patches(self.run_id, self._live_job(self.run_id))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        response = self._post_stop(self.run_id)

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["run_id"], self.run_id)
        self.assertEqual(body["status"], "stopping")
        marker = self._marker(self.run_id)
        self.assertTrue(marker.is_file())
        self.assertEqual(json.loads(marker.read_text(encoding="utf-8"))["run_id"],
                         self.run_id)
        entry = self._entry(self.run_id)
        self.assertEqual(entry["status"], "launched")
        self.assertEqual(entry["job_id"], JOB_ID)
        self.assertTrue(entry.get("stop_requested_at"))
        self.assertTrue(recorder["job_for_run"])
        self.assertEqual(set(recorder["job_for_run"]), {self.run_id})
        self.assertEqual(recorder["stop_task"], [])
        self.assertEqual(recorder["stopper"], [])
        self.assertTrue(any(call[1].get("pipeline_status") == "STOPPING"
                            for call in self.stage_calls))

    def test_stop_recovers_pre_upgrade_run_without_scheduler_entry(self):
        self._seed([])
        recorder, patchers = self._stop_patches(self.run_id, self._live_job(self.run_id))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        response = self._post_stop(self.run_id)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "stopping")
        self.assertTrue(self._marker(self.run_id).is_file())
        entry = self._entry(self.run_id)
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "launched")
        self.assertEqual(entry["job_id"], JOB_ID)
        self.assertEqual(recorder["stop_task"], [])

    def test_stop_refuses_safely_when_worker_identity_is_unconfirmed(self):
        self._seed([])
        recorder, patchers = self._stop_patches(self.run_id, None)
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        response = self._post_stop(self.run_id)

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "STOP_REFUSED")
        self.assertFalse(self._marker(self.run_id).exists())
        data = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(data.get("entries"), [])
        self.assertEqual(recorder["stop_task"], [])

    def test_stop_refuses_safely_when_only_a_stale_job_record_exists(self):
        self._seed([])
        job = self._live_job(self.run_id, status="running")
        with patch.object(task_manager, "job_for_run", return_value=job), \
             patch.object(task_manager, "job_is_stale", return_value=True), \
             patch.object(task_manager, "stop_task",
                          side_effect=AssertionError("must not force-stop")), \
             patch.object(task_context, "load_task_context",
                          return_value={"run_id": self.run_id}), \
             patch.object(task_context, "update_stage"):
            response = self._post_stop(self.run_id)

        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "STOP_REFUSED")
        self.assertFalse(self._marker(self.run_id).exists())

    def test_stop_never_touches_another_run(self):
        self._seed([
            {"run_id": self.run_id, "status": "failed", "job_id": ""},
            {"run_id": self.other_run, "status": "launched",
             "job_id": "f" * 32, "launched_at": "2026-11-27T05:00:00+00:00"},
        ])
        recorder, patchers = self._stop_patches(self.run_id, self._live_job(self.run_id))
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

        response = self._post_stop(self.run_id)

        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(self._marker(self.run_id).is_file())
        self.assertFalse(self._marker(self.other_run).exists())
        other = self._entry(self.other_run)
        self.assertEqual(other["status"], "launched")
        self.assertFalse(other.get("stop_requested_at"))
        self.assertTrue(recorder["job_for_run"])
        self.assertEqual(set(recorder["job_for_run"]), {self.run_id})
        self.assertNotIn(self.other_run, recorder["job_for_run"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
