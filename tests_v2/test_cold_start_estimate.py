# -*- coding: utf-8 -*-
"""Cold-start: no timing history must produce an explicit unavailable estimate."""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from api.routers import extras as extras_router
from api.routers import tasks as tasks_router
from api.schemas import TaskCreateIn


class ColdStartEstimateTests(unittest.TestCase):
    def test_create_task_without_timing_history_stores_no_fake_estimate(self):
        tmp = Path("test_artifacts/offline") / (
            "__cold_start_" + uuid.uuid4().hex[:8])
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        try:
            source = tmp / "requirement.docx"
            source.write_bytes(b"synthetic")
            session = SimpleNamespace()
            captured = {}

            def save_context(run_id, **values):
                captured.update(values)

            payload = TaskCreateIn(
                upload_id="0123456789abcdef", backend="direct_api",
                model="deepseek-v4.1-flash", prompt_version="H0",
                estimated_requirement_count=2)
            with mock.patch.object(tasks_router.deps, "require_models_allowed"), \
                    mock.patch.object(tasks_router.deps, "resolve_upload",
                                      return_value={"path": str(source),
                                                    "name": source.name,
                                                    "sha256": "abc"}), \
                    mock.patch.object(tasks_router, "_validate_route"), \
                    mock.patch.object(tasks_router.task_context,
                                      "list_task_contexts", return_value=[]), \
                    mock.patch.object(tasks_router.task_context,
                                      "save_task_context",
                                      side_effect=save_context), \
                    mock.patch.object(tasks_router.paths, "run_folder",
                                      return_value=None), \
                    mock.patch.object(tasks_router.clarification,
                                      "start_preflight",
                                      return_value={"job_id": "preflight-1"}), \
                    mock.patch.object(tasks_router.task_context,
                                      "update_stage"), \
                    mock.patch("api.session.save"), \
                    mock.patch.object(
                        tasks_router.runtime_estimate, "_load_timing_history",
                        return_value=[]):
                result = tasks_router.create_task(payload, session)
            snapshot = captured["estimate_snapshot"]
            self.assertIsNone(snapshot["estimate_seconds"])
            self.assertIsNone(snapshot["lower_seconds"])
            self.assertIsNone(snapshot["upper_seconds"])
            self.assertEqual(snapshot["range_low"], "")
            self.assertEqual(snapshot["range_high"], "")
            self.assertEqual(result.status_code, 202)
            self.assertEqual(session.viewing_run_id,
                             json.loads(result.body)["run_id"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_estimate_route_returns_nulls_without_history(self):
        with mock.patch.object(
                extras_router.runtime_estimate, "_load_timing_history",
                return_value=[]):
            result = extras_router.estimate(requirement_count=2,
                                            test_case_count=None)
        self.assertIsNone(result.estimate_seconds)
        self.assertIsNone(result.lower_seconds)
        self.assertIsNone(result.upper_seconds)
        self.assertEqual(result.range_low, "")
        self.assertEqual(result.range_high, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
