"""Run-scoped graceful stop controls (offline; no real Worker/model)."""
from __future__ import annotations

import os
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from src.graph import uat_workflow
from uat_services import scheduler


class GracefulMarkerTests(unittest.TestCase):
    def test_batch_boundary_check_raises_only_for_this_run_marker(self):
        marker = Path("test_artifacts/offline/graceful_runA.graceful")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        old = os.environ.get("UAT_TASK_GRACEFUL_STOP_FILE")
        try:
            os.environ["UAT_TASK_GRACEFUL_STOP_FILE"] = str(marker)
            uat_workflow._check_graceful_stop()  # no marker -> continue
            marker.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeError, "UAT_GRACEFUL_STOP_REQUESTED"):
                uat_workflow._check_graceful_stop()
        finally:
            marker.unlink(missing_ok=True)
            if old is None:
                os.environ.pop("UAT_TASK_GRACEFUL_STOP_FILE", None)
            else:
                os.environ["UAT_TASK_GRACEFUL_STOP_FILE"] = old


class SchedulerGracefulTests(unittest.TestCase):
    def test_clear_graceful_marker_is_run_scoped(self):
        suffix = uuid.uuid4().hex[:8]
        run_a, run_b = f"clearA{suffix}", f"clearB{suffix}"
        try:
            scheduler.request_graceful_marker(run_a)
            scheduler.request_graceful_marker(run_b)
            scheduler.clear_graceful_marker(run_a)
            self.assertFalse(scheduler._task_graceful_path(run_a).exists())
            self.assertTrue(scheduler._task_graceful_path(run_b).exists())
        finally:
            scheduler.clear_graceful_marker(run_a)
            scheduler.clear_graceful_marker(run_b)

    def test_resume_api_clears_only_target_marker_before_enqueue(self):
        from types import SimpleNamespace
        from api.routers import tasks as tasks_router

        plan = {"run_id": "runA", "input_path": "x.docx",
                "input_name": "x.docx", "input_sha256": "",
                "backend": "direct_api", "model": "deepseek-v4.1-flash",
                "prompt_version": "H0", "bank_v1": False, "react": False,
                "clarifications_path": ""}
        with patch.object(tasks_router.pipeline_launch, "resolve_resume_plan",
                          return_value=plan), \
             patch.object(tasks_router.task_manager, "job_for_run", return_value=None), \
             patch.object(tasks_router.task_context, "load_task_context",
                          return_value={"run_id": "runA"}), \
             patch.object(tasks_router.task_context, "save_task_context"), \
             patch.object(tasks_router.task_context, "update_stage"), \
             patch.object(tasks_router.clarification, "has_required_unresolved",
                          return_value=False), \
             patch.object(tasks_router.deps, "require_models_allowed"), \
             patch.object(tasks_router.scheduler, "clear_graceful_marker") as clear, \
             patch.object(tasks_router.scheduler, "enqueue",
                          return_value={"state": "queued"}), \
             patch.object(tasks_router.run_index, "invalidate_run_cache"):
            result = tasks_router.resume_task(
                "runA", SimpleNamespace(issue_agent=False, language="zh"))
        clear.assert_called_once_with("runA")
        self.assertEqual(result["run_id"], "runA")
    def test_single_stop_marks_stopping_without_killing(self):
        state = {"schema": scheduler.STATE_SCHEMA, "entries": [
            {"run_id": "runA", "status": "launched", "job_id": ""}]}
        with patch.object(scheduler, "_load", return_value=state), \
             patch.object(scheduler, "_save") as save, \
             patch.object(scheduler, "request_graceful_marker") as marker, \
             patch.object(scheduler, "STOPPER") as stopper, \
             patch.object(scheduler, "task_context") as context:
            result = scheduler.request_graceful_stop("runA")
        self.assertEqual(result["status"], "stopping")
        marker.assert_called_once_with("runA")
        stopper.assert_not_called()
        self.assertTrue(save.called)
        self.assertTrue(state["entries"][0]["stop_requested_at"])
        context.update_stage.assert_called_once()

    def test_stop_all_pauses_queue_and_never_kills(self):
        state = {"schema": scheduler.STATE_SCHEMA, "entries": [
            {"run_id": "runA", "status": "launched"},
            {"run_id": "runB", "status": "queued"},
            {"run_id": "runC", "status": "queued"},
        ]}
        with patch.object(scheduler, "_load", return_value=state), \
             patch.object(scheduler, "_save"), \
             patch.object(scheduler, "request_graceful_marker") as marker, \
             patch.object(scheduler, "STOPPER") as stopper, \
             patch.object(scheduler, "request_stop_marker") as hard_marker, \
             patch.object(scheduler.task_context, "list_task_contexts", return_value=[]), \
             patch.object(scheduler.task_context, "update_stage"):
            result = scheduler.request_stop_all_graceful()
        self.assertTrue(result["graceful"])
        marker.assert_called_once_with("runA")
        stopper.assert_not_called()
        hard_marker.assert_not_called()
        statuses = {item["run_id"]: item["status"] for item in state["entries"]}
        self.assertEqual(statuses, {"runA": "launched", "runB": "paused", "runC": "paused"})
        self.assertIn("runB", result["paused"])
        self.assertIn("runC", result["paused"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
