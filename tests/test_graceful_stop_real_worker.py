# -*- coding: utf-8 -*-
"""Real production ai_main Worker with Fake OpenAI: Reviewer group stop.

This is a subprocess-level test, not a Fake Worker status test.  The launcher
runs the real ai_main.py, installs the Fake OpenAI transport, and creates a
Run-scoped graceful marker after the first Reviewer request.  The real Reviewer
batch loop must finish that batch, write its checkpoint, then exit before the
second Reviewer batch or any later Pipeline stage.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
DOCX = (ROOT / "data/output/runs/20261102_101332/input_document/"
        "AI_UAT_2_Complex_Requirements.docx")
BASE = ROOT / "data/output/runs/20261102_101332/Requirements_Base.json"


class GracefulStopRealWorkerTests(unittest.TestCase):
    def test_reviewer_group_completes_checkpoint_then_worker_exits(self):
        marker = (ROOT / "test_artifacts/offline" /
                  f"graceful_worker_{uuid.uuid4().hex[:8]}.marker")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
            "UAT_TASK_GRACEFUL_STOP_FILE": str(marker),
            "UAT_TEST_GRACEFUL_AFTER_CALLS": "3",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print("WORKER_PID", proc.pid)
        stdout, stderr = proc.communicate(timeout=240)
        self.assertIsNotNone(proc.returncode)
        self.assertIsNotNone(proc.poll())
        output = (stdout or "") + "\n" + (stderr or "")
        self.assertEqual(proc.returncode, 0, output[-5000:])
        self.assertIn("AI_MAIN_SYSTEM_EXIT 0", output)
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-5000:])
        new_dirs = ast.literal_eval(match.group(1))
        self.assertEqual(len(new_dirs), 1, new_dirs)
        run_dir = Path(new_dirs[0])
        try:
            requests = re.search(r"REAL_DIRECT_HTTP_REQUESTS (\d+)", output)
            self.assertIsNotNone(requests, output[-3000:])
            # Enhancement + Generator + first Reviewer batch only.
            self.assertEqual(int(requests.group(1)), 3, output[-3000:])
            self.assertFalse((run_dir / "UAT_Initial.xlsx").exists())
            self.assertFalse((run_dir / "UAT_Final.xlsx").exists())
            self.assertTrue((run_dir / "generation_batches" /
                             "batch_001_success.json").is_file())
            reviewer_checkpoints = list(
                (run_dir / "reviewer_batches").glob("*_success.json"))
            self.assertTrue(reviewer_checkpoints, list(run_dir.iterdir()))
            from uat_services import pipeline_launch
            plan = pipeline_launch.resolve_resume_plan(run_dir.name)
            self.assertEqual(plan["run_id"], run_dir.name)
            self.assertEqual(plan["backend"], "direct_api")
            self.assertEqual(plan["model"], "deepseek-v4.1-flash")
            self.assertEqual(plan["prompt_version"], "H0")
            # The second Reviewer batch and all later stages were not started.
            paused = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertEqual(paused.get("pipeline_status"), "PAUSED_RESUMABLE")
            self.assertFalse(paused.get("official_pass"))
            self.assertTrue(marker.exists())
            self.assertEqual(
                sum(1 for p in (ROOT / "data/output/runs").iterdir()
                    if p.is_dir() and p.name not in before), 1)
            marker.unlink(missing_ok=True)
            self.assertTrue(marker.exists() is False)

            # Actual Resume of the SAME Run: first Reviewer batch must come from
            # its checkpoint; only the second batch may call the model.
            resume_env = dict(env)
            resume_env.pop("UAT_TEST_GRACEFUL_AFTER_CALLS", None)
            resume_env.pop("UAT_TASK_GRACEFUL_STOP_FILE", None)
            resume = subprocess.Popen(
                [sys.executable, str(LAUNCHER), str(DOCX),
                 "--resume-run", run_dir.name],
                cwd=str(ROOT), env=resume_env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            print("RESUME_WORKER_PID", resume.pid)
            resume_out, resume_err = resume.communicate(timeout=300)
            resume_output = (resume_out or "") + "\n" + (resume_err or "")
            self.assertEqual(resume.returncode, 0, resume_output[-5000:])
            self.assertEqual(resume.poll(), 0)
            self.assertIn("Pipeline Resume", resume_output)
            self.assertIn("RESUME SUCCESS -> SKIP AI", resume_output)
            self.assertIn("AI-TC-008", resume_output)
            self.assertEqual(
                resume_output.count("[Reviewer Batch] SUCCESS"), 1,
                resume_output[-3000:])
            resumed_requests = re.search(
                r"REAL_DIRECT_HTTP_REQUESTS (\d+)", resume_output)
            self.assertIsNotNone(resumed_requests, resume_output[-3000:])
            self.assertEqual(int(resumed_requests.group(1)), 1, resume_output[-3000:])
            final_gate = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertEqual(final_gate.get("pipeline_status"), "PASS")
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            self.assertIn("Generation Batch Attempt Count: 1", resume_output)
            self.assertIn("Final Gate] PASS", resume_output)
            self.assertEqual(
                [p.name for p in (ROOT / "data/output/runs").iterdir()
                 if p.is_dir() and p.name not in before], [run_dir.name])
        finally:
            marker.unlink(missing_ok=True)
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
