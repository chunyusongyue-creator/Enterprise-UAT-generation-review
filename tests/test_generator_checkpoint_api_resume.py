# -*- coding: utf-8 -*-
"""Generator checkpoint failure -> formal API Resume (real Worker, Fake model).

Covers: failed batch not success, batch 3 not started, API resume keeps the Run
id/config, batch 1 not re-executed, timing accumulates while running and stops
after completion, old worker process is gone before the new attempt.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from uat_services import paths, scheduler, task_context, task_manager  # noqa: E402

LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
HARNESS = ROOT / "tests" / "concurrency_harness"
DOCX = (ROOT / "data/output/runs/20261116_212021/input_document/"
        "银行AI_UAT_两条复杂长业务需求_模拟版.docx")
BASE = ROOT / "data/output/runs/20261116_212021/Requirements_Base.json"


class GeneratorCheckpointApiResumeTests(unittest.TestCase):
    def test_checkpoint_failure_then_formal_api_resume(self):
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0", "UAT_BANK_V1_REACT_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
            "UAT_TEST_HARNESS": "1",
            "UAT_TEST_HARNESS_DIR": str(HARNESS),
            "UAT_TEST_BARRIER_TIMEOUT": "60",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        env = dict(base_env)
        env["UAT_TEST_FAIL_CHECKPOINT_BATCH"] = "batch_002"
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT),
            env=env, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=420)
        output = (out or "") + "\n" + (err or "")
        self.assertIn("AI_MAIN_SYSTEM_EXIT 1", output, output[-3000:])
        self.assertIn("CHECKPOINT_WRITE_FAILED", output)
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        run_id = run_dir.name
        self.assertNotIn(run_id, before)
        manifest = json.loads((run_dir / "experiment_config.json").read_text(
            encoding="utf-8"))
        batch1 = run_dir / "generation_batches" / "batch_001_success.json"
        self.assertTrue(batch1.is_file())
        batch1_hash = hashlib.sha256(batch1.read_bytes()).hexdigest()
        self.assertFalse((run_dir / "generation_batches" /
                          "batch_002_success.json").exists())
        failed_status = json.loads((run_dir / "final_pipeline_status.json")
                                   .read_text(encoding="utf-8"))
        self.assertEqual(failed_status.get("pipeline_status"), "EXECUTION_FAILED")
        self.assertNotEqual(failed_status.get("pipeline_status"), "PAUSED_RESUMABLE")
        self.assertFalse(proc.poll() is None)  # first attempt process exited

        marker = (ROOT / "test_artifacts/offline/fail_closed" /
                  f"{run_id}.json")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(json.dumps({
            "harness_dir": str(HARNESS.resolve()),
            "fixture": str(BASE.resolve()),
        }), encoding="utf-8")
        state = ROOT / "test_artifacts/offline" / (
            "scheduler_resume_" + uuid.uuid4().hex[:8] + ".json")
        state.unlink(missing_ok=True)
        task_context.save_task_context(
            run_id, input_path=str(DOCX), input_name=DOCX.name,
            input_sha256=str(manifest.get("input_sha256") or ""),
            stage=task_context.STAGE_RUNNING,
            run_config={"backend": str(manifest.get("llm_backend") or "direct_api"),
                        "model": str(manifest.get("model") or ""),
                        "prompt_version": str(
                            manifest.get("generator_prompt_version") or "H0"),
                        "bank_v1": False, "react": False,
                        "language": "zh"},
            preflight_confirmed=True)
        from api import main as api_main
        with patch.object(scheduler, "_state_path", lambda: state), \
                patch.dict(os.environ, base_env, clear=False):
            client = TestClient(api_main.create_app())
            with client:
                response = client.post(f"/api/tasks/{run_id}/resume",
                                       headers={"X-UAT-Client": "resume-test"})
                self.assertEqual(response.status_code, 200, response.text)
                deadline = time.time() + 300
                elapsed_1 = elapsed_2 = None
                status = ""
                while time.time() < deadline:
                    detail = client.get(
                        f"/api/tasks/{run_id}",
                        headers={"X-UAT-Client": "resume-test"}).json()
                    status = str(detail.get("status") or "")
                    elapsed = (detail.get("task_context") or {}).get(
                        "active_elapsed_seconds")
                    if elapsed is not None:
                        if elapsed_1 is None:
                            elapsed_1 = float(elapsed)
                        elif status in ("completed", "failed"):
                            elapsed_2 = float(elapsed)
                    if status in ("completed", "failed"):
                        break
                    time.sleep(1)
                self.assertEqual(status, "completed")
                context_after = client.get(
                    f"/api/tasks/{run_id}",
                    headers={"X-UAT-Client": "resume-test"}).json().get(
                        "task_context") or {}
                time.sleep(2)
                detail_later = client.get(
                    f"/api/tasks/{run_id}",
                    headers={"X-UAT-Client": "resume-test"}).json()
                elapsed_later = (detail_later.get("task_context") or {}).get(
                    "active_elapsed_seconds")
            state.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)
        try:
            self.assertEqual(hashlib.sha256(batch1.read_bytes()).hexdigest(),
                             batch1_hash, "batch_001 re-executed on Resume")
            self.assertTrue((run_dir / "generation_batches" /
                             "batch_002_success.json").is_file())
            self.assertTrue(any((run_dir / "generation_batches").glob(
                "batch_00[3-9]_success.json")))
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            final = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertNotEqual(final.get("pipeline_status"), "EXECUTION_FAILED")
            self.assertNotEqual(final.get("pipeline_status"), "PAUSED_RESUMABLE")
            self.assertGreater(float(context_after.get(
                "active_elapsed_seconds") or 0), 0)
            self.assertIsNotNone(elapsed_later)
            self.assertEqual(round(float(elapsed_later), 3),
                             round(float(context_after.get(
                                 "active_elapsed_seconds") or 0), 3),
                             "active time kept growing after completion")
            if elapsed_1 is not None and elapsed_2 is not None:
                self.assertLessEqual(elapsed_1, elapsed_2)
            job = task_manager.job_for_run(run_id)
            self.assertEqual(str(job.get("run_id")), run_id)
            self.assertIn(job.get("status"), ("completed", "running"))
            job_config = json.loads((paths.PIPELINE_JOBS_DIR /
                                      str(job.get("job_id")) /
                                      "config.json").read_text(encoding="utf-8"))
            self.assertEqual(job_config.get("run_id"), run_id)
            self.assertIn("H0", job_config.get("command") or [])
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
            task_context.task_context_path(run_id).unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

