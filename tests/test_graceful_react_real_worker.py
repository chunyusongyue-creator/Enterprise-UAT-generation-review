# -*- coding: utf-8 -*-
"""Real Worker ReAct bounded-investigation stop and actual Resume reuse."""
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


class ReactStopResumeTests(unittest.TestCase):
    def test_react_trace_validation_rejects_incomplete_or_foreign_trace(self):
        from bank_uat.react import is_resumable_react_trace
        valid = {"status": "COMPLETED", "run_id": "runA",
                 "requested_model": "deepseek-v4.1-flash",
                 "tool_trace": [{"tool": "read_requirement"}],
                 "model_turns_used": 2}
        self.assertTrue(is_resumable_react_trace(valid, "runA", "deepseek-v4.1-flash"))
        self.assertFalse(is_resumable_react_trace({**valid, "status": "INCOMPLETE"},
                                                  "runA", "deepseek-v4.1-flash"))
        self.assertFalse(is_resumable_react_trace({**valid, "run_id": "runB"},
                                                  "runA", "deepseek-v4.1-flash"))
        self.assertFalse(is_resumable_react_trace({**valid, "tool_trace": None},
                                                  "runA", "deepseek-v4.1-flash"))
        self.assertFalse(is_resumable_react_trace({**valid, "model_turns_used": "2"},
                                                  "runA", "deepseek-v4.1-flash"))

    def test_react_investigation_saved_then_resume_skips_tools(self):
        marker = (ROOT / "test_artifacts/offline" /
                  f"react_stop_{uuid.uuid4().hex[:8]}.marker")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api", "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "1", "UAT_BANK_V1_REACT_ENABLED": "1",
            "UAT_ISSUE_REACT_ENABLED": "0", "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE), "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        env = dict(base_env)
        env.update({"UAT_TASK_GRACEFUL_STOP_FILE": str(marker),
                    "UAT_TEST_GRACEFUL_ON_STAGE": "react"})
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT), env=env,
            text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        print("REACT_WORKER_PID", proc.pid)
        out, err = proc.communicate(timeout=300)
        output = (out or "") + "\n" + (err or "")
        self.assertEqual(proc.returncode, 0, output[-5000:])
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        try:
            trace = run_dir / "bank_v1" / "react_tool_trace.json"
            self.assertTrue(trace.is_file())
            trace_data = json.loads(trace.read_text(encoding="utf-8"))
            self.assertEqual(trace_data.get("status"), "COMPLETED")
            self.assertGreaterEqual(len(trace_data.get("tool_trace") or []), 1)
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
            print("REACT_RESUME_PID", resume.pid)
            r_out, r_err = resume.communicate(timeout=360)
            r_text = (r_out or "") + "\n" + (r_err or "")
            self.assertEqual(resume.returncode, 0, r_text[-5000:])
            self.assertIn("[BANK_V1][ReAct] RESUME SUCCESS -> SKIP AI", r_text)
            self.assertNotIn("[BANK_V1][ReAct] API_REQUEST", r_text)
            self.assertTrue(trace.is_file())
        finally:
            marker.unlink(missing_ok=True)
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
