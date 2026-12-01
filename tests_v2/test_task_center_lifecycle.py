# -*- coding: utf-8 -*-
"""Task Centre lifecycle filtering and Preflight Stop routing."""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from api.routers import tasks as tasks_router
from uat_services import run_index, task_context

ROOT = Path(__file__).resolve().parents[1]


class TaskCentreLifecycleTests(unittest.TestCase):
    def test_only_formal_generation_or_active_preflight_is_listed(self):
        contexts = [
            {"run_id": "waiting", "stage": "WAITING_FOR_HUMAN",
             "input_name": "old", "preflight_payload": {"all_questions": []}},
            {"run_id": "uploaded", "stage": "PREFLIGHT", "input_name": "draft"},
            {"run_id": "formal", "stage": "COMPLETED", "job_id": "job-1",
             "input_name": "formal"},
            {"run_id": "preflight", "stage": "PREFLIGHT",
             "preflight_job_id": "pre-1", "input_name": "running preflight"},
        ]

        def active(context):
            return context.get("run_id") == "preflight"

        with mock.patch.object(tasks_router, "_run_map", return_value={}), \
                mock.patch.object(tasks_router, "_job_map",
                                  return_value=({}, {})), \
                mock.patch.object(tasks_router, "_queue_index", return_value={}), \
                mock.patch.object(tasks_router, "_preflight_active", side_effect=active), \
                mock.patch.object(tasks_router.task_context,
                                  "list_task_contexts", return_value=contexts), \
                mock.patch.object(tasks_router.case_scoring, "list_jobs",
                                  return_value=[]):
            result = tasks_router.list_tasks(include_runs=False, page_size=50)
        ids = {item["run_id"] for item in result["items"]}
        self.assertEqual(ids, {"formal", "preflight"})
        preflight = next(item for item in result["items"]
                         if item["run_id"] == "preflight")
        self.assertEqual(preflight["status"], "running")
        self.assertEqual(preflight["stage_label"], "Preflight")

    def test_preflight_stop_uses_existing_preflight_stop_contract(self):
        context = {"run_id": "pref", "stage": "PREFLIGHT",
                   "preflight_job_id": "pre-1"}
        with mock.patch.object(task_context, "load_task_context",
                               return_value=context), \
                mock.patch.object(tasks_router.clarification,
                                  "preflight_status",
                                  return_value={"status": "running"}), \
                mock.patch.object(tasks_router.clarification,
                                  "stop_preflight",
                                  return_value={"stopped": True, "pid": 9}) as stop, \
                mock.patch.object(tasks_router.task_manager, "job_for_run",
                                  return_value=None):
            result = tasks_router.stop_task("pref")
        stop.assert_called_once_with("pre-1")
        self.assertEqual(result["status"], "stopped")
        self.assertEqual(result["kind"], "preflight")

    def test_history_requires_real_generation_evidence(self):
        folder = (ROOT / "test_artifacts" / "offline" /
                  ("__lifecycle_" + uuid.uuid4().hex[:8]))
        folder.mkdir(parents=True)
        try:
            run = SimpleNamespace(has_final_excel=False)
            self.assertFalse(run_index._has_generation_evidence(folder, run))
            (folder / "generation_plan.json").write_text(
                json.dumps({"requirements": 1}), encoding="utf-8")
            self.assertTrue(run_index._has_generation_evidence(folder, run))
            (folder / "generation_plan.json").unlink()
            (folder / "UAT_Initial.xlsx").write_bytes(b"x")
            self.assertTrue(run_index._has_generation_evidence(folder, run))
        finally:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
