# -*- coding: utf-8 -*-
"""Real ai_main Worker: Enhancement group stop and actual group Resume."""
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
DOCX = (ROOT / "data/output/runs/20261116_212021/input_document/"
        "银行AI_UAT_两条复杂长业务需求_模拟版.docx")
BASE = ROOT / "data/output/runs/20261116_212021/Requirements_Base.json"


class EnhancementGroupStopResumeTests(unittest.TestCase):
    def test_enhancement_batch_1_saved_then_resume_batch_2(self):
        marker = (ROOT / "test_artifacts/offline" /
                  f"enh_multi_{uuid.uuid4().hex[:8]}.marker")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api", "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0", "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1", "DEEPSEEK_API_KEY": "offline-test-key",
        })
        env = dict(base_env)
        env.update({"UAT_TASK_GRACEFUL_STOP_FILE": str(marker),
                    "UAT_TEST_GRACEFUL_ON_STAGE": "enhancement"})
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT), env=env,
            text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print("ENHANCEMENT_WORKER_PID", proc.pid)
        out, err = proc.communicate(timeout=360)
        output = (out or "") + "\n" + (err or "")
        self.assertEqual(proc.returncode, 0, output[-5000:])
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        try:
            checkpoints = list((run_dir / "requirement_enhancement_batches").glob(
                "*_success.json"))
            self.assertEqual(len(checkpoints), 1, checkpoints)
            self.assertFalse(list((run_dir / "generation_batches").glob("*")),
                             "generation started")
            paused = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertEqual(paused.get("pipeline_status"), "PAUSED_RESUMABLE")
            marker.unlink(missing_ok=True)

            resume_env = dict(base_env)
            resume = subprocess.Popen(
                [sys.executable, str(LAUNCHER), str(DOCX),
                 "--resume-run", run_dir.name],
                cwd=str(ROOT), env=resume_env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            print("ENHANCEMENT_RESUME_PID", resume.pid)
            r_out, r_err = resume.communicate(timeout=420)
            r_text = (r_out or "") + "\n" + (r_err or "")
            self.assertEqual(resume.returncode, 0, r_text[-5000:])
            self.assertIn("Requirement Enhancement", r_text)
            self.assertIn("RESUME SUCCESS -> SKIP AI", r_text)
            self.assertIn("Initial Batch 2/9", r_text)
            self.assertGreater(len(list(
                (run_dir / "requirement_enhancement_batches").glob("*_success.json"))), 1)
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            self.assertEqual(
                [p.name for p in (ROOT / "data/output/runs").iterdir()
                 if p.is_dir() and p.name not in before], [run_dir.name])
        finally:
            marker.unlink(missing_ok=True)
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
