# -*- coding: utf-8 -*-
"""Real ai_main Worker: Generator multi-batch stop and actual Resume.

The 83-requirement fixture creates eight Generator batches.  A stop marker is
injected during the first Generator request; batch_001 must persist, batch_002
must not start, and Resume must skip batch_001 and continue with batch_002.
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
DOCX = (ROOT / "data/output/runs/20261116_212021/input_document/"
        "银行AI_UAT_两条复杂长业务需求_模拟版.docx")
BASE = ROOT / "data/output/runs/20261116_212021/Requirements_Base.json"


class GeneratorMultiBatchStopResumeTests(unittest.TestCase):
    def test_generator_batch_1_saved_then_resume_batch_2(self):
        marker = (ROOT / "test_artifacts/offline" /
                  f"gen_multi_{uuid.uuid4().hex[:8]}.marker")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        env = dict(base_env)
        env.update({
            "UAT_TASK_GRACEFUL_STOP_FILE": str(marker),
            "UAT_TEST_GRACEFUL_ON_STAGE": "generator",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print("GENERATOR_WORKER_PID", proc.pid)
        out, err = proc.communicate(timeout=360)
        output = (out or "") + "\n" + (err or "")
        self.assertEqual(proc.returncode, 0, output[-5000:])
        self.assertIn("AI_MAIN_SYSTEM_EXIT 0", output)
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        try:
            self.assertTrue((run_dir / "generation_batches" /
                             "batch_001_success.json").is_file())
            self.assertFalse((run_dir / "generation_batches" /
                              "batch_002_success.json").exists())
            paused = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertEqual(paused.get("pipeline_status"), "PAUSED_RESUMABLE")
            self.assertFalse(paused.get("official_pass"))
            marker.unlink(missing_ok=True)

            resume_env = dict(base_env)
            resume = subprocess.Popen(
                [sys.executable, str(LAUNCHER), str(DOCX),
                 "--resume-run", run_dir.name],
                cwd=str(ROOT), env=resume_env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            print("GENERATOR_RESUME_PID", resume.pid)
            r_out, r_err = resume.communicate(timeout=360)
            r_text = (r_out or "") + "\n" + (r_err or "")
            self.assertEqual(resume.returncode, 0, r_text[-5000:])
            self.assertIn("RESUME SUCCESS -> SKIP AI", r_text)
            self.assertIn("batch_002", r_text)
            self.assertIn("Adaptive Generation Summary", r_text)
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            final_gate = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertNotEqual(final_gate.get("pipeline_status"), "PAUSED_RESUMABLE")
            self.assertTrue(final_gate.get("official_pass") is False
                            or final_gate.get("pipeline_status") == "PASS")
            self.assertEqual(
                [p.name for p in (ROOT / "data/output/runs").iterdir()
                 if p.is_dir() and p.name not in before], [run_dir.name])
        finally:
            marker.unlink(missing_ok=True)
            shutil.rmtree(run_dir, ignore_errors=True)


    def test_generation_checkpoint_write_failure_is_not_success_and_resume_recovers(self):
        """Batch 2 model success + checkpoint OSError must fail the group."""
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        env = dict(base_env)
        env["UAT_TEST_FAIL_CHECKPOINT_BATCH"] = "batch_002"
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=420)
        output = (out or "") + "\n" + (err or "")
        self.assertIn("AI_MAIN_SYSTEM_EXIT 1", output, output[-5000:])
        self.assertIn("CHECKPOINT_WRITE_FAILED", output)
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        self.assertNotIn(run_dir.name, before)
        try:
            batches = run_dir / "generation_batches"
            batch1 = batches / "batch_001_success.json"
            self.assertTrue(batch1.is_file())
            batch1_digest = batch1.read_bytes()
            self.assertFalse((batches / "batch_002_success.json").exists(),
                             "fake success checkpoint for failed batch")
            self.assertFalse(any(batches.glob("batch_00[3-9]_success.json")),
                             "later batch started after checkpoint failure")
            status = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertNotIn(status.get("pipeline_status"), ("PASS", "PAUSED_RESUMABLE"))
            self.assertIsNot(status.get("official_pass"), True)
            self.assertNotEqual(status.get("gate_status"), "PASS")
            self.assertIn("CHECKPOINT_WRITE_FAILED",
                          json.dumps(status, ensure_ascii=False))

            resume_env = dict(base_env)
            resume = subprocess.Popen(
                [sys.executable, str(LAUNCHER), str(DOCX),
                 "--resume-run", run_dir.name],
                cwd=str(ROOT), env=resume_env, text=True, encoding="utf-8",
                errors="replace", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            r_out, r_err = resume.communicate(timeout=420)
            r_text = (r_out or "") + "\n" + (r_err or "")
            self.assertEqual(resume.returncode, 0, r_text[-5000:])
            self.assertIn("RESUME SUCCESS -> SKIP AI", r_text)
            self.assertIn("batch_002", r_text)
            self.assertEqual(batch1.read_bytes(), batch1_digest,
                             "saved batch_001 changed on Resume")
            self.assertTrue((batches / "batch_002_success.json").is_file())
            self.assertTrue(any(batches.glob("batch_00[3-9]_success.json")))
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            final = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertNotEqual(final.get("pipeline_status"), "PAUSED_RESUMABLE")
            self.assertNotEqual(final.get("gate_status"), "FAILED")
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

