# -*- coding: utf-8 -*-
"""Controlled Graph escalation reaches the existing Issue Controller.

This test uses the real offline ai_main entry and deterministic external
transport.  It asserts the Graph candidate is consumed by Early Escalation
and passes the real Gate 1 / Gate 2; commit is asserted separately only when
all production conditions pass.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
DOCX = (ROOT / "data/output/runs/20261102_101332/"
        "input_document/AI_UAT_2_Complex_Requirements.docx")
BASE = (ROOT / "data/output/runs/20261102_101332/"
        "Requirements_Base.json")


@unittest.skip(
    "LEGACY_EXTRA_REPAIR_RETIRED: the post-batch controlled escalation "
    "production entry point was removed.  The unified Governed Repair Agent is "
    "covered by tests/test_governed_repair_real_worker.py.")
class ControlledEscalationTests(unittest.TestCase):
    def test_controlled_candidate_reaches_real_gates(self):
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "1",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "1",
            "UAT_ISSUE_MODEL_BUDGET": "8",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=240)
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        self.assertIn("submitted= 1", output, output[-3000:])
        self.assertIn("investigated= 1", output, output[-3000:])
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-3000:])
        run_dir = Path(__import__("ast").literal_eval(match.group(1))[-1])
        try:
            # A controlled candidate is present only when the Graph preserved
            # it without changing the default manual_review result.
            import json
            issue = json.loads(
                (run_dir / "bank_v1/issue_controller.json").read_text(
                    encoding="utf-8"))["issues"][0]
            self.assertTrue(issue["escalation_gate"]["eligible"])
            self.assertTrue(issue["second_repair_gate"]["eligible"])
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
