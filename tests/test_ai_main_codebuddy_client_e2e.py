# -*- coding: utf-8 -*-
"""Real CodeBuddyClient + Fake CLI through actual ai_main.py."""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
FIXTURE_DOCX = (ROOT / "data/output/runs/20261102_101332/"
                "input_document/AI_UAT_2_Complex_Requirements.docx")
FIXTURE_BASE = (ROOT / "data/output/runs/20261102_101332/"
                "Requirements_Base.json")


class CodeBuddyClientE2ETests(unittest.TestCase):
    def test_real_codebuddy_client_full_pipeline(self):
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "codebuddy_cli",
            "UAT_CODEBUDDY_MODEL": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(FIXTURE_BASE),
            "UAT_OFFLINE_REAL_CODEBUDDY": "1",
            "UAT_OFFLINE_REAL_DIRECT": "0",
        })
        before = {
            p.name for p in (ROOT / "data/output/runs").iterdir()
            if p.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(FIXTURE_DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=240)
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-4000:])
        run_dir = Path(ast.literal_eval(match.group(1))[-1])
        try:
            calls = re.search(
                r"REAL_CODEBUDDY_CLI_CALLS (\d+)", output)
            self.assertIsNotNone(calls, output[-3000:])
            self.assertGreater(int(calls.group(1)), 0)
            self.assertEqual(
                int(re.search(r"REAL_DIRECT_HTTP_REQUESTS (\d+)",
                              output).group(1)), 0)
            gate = json.loads(
                (run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            self.assertEqual(gate.get("gate_status"), "PASS")
            self.assertEqual(gate.get("pipeline_status"), "PASS")
            coverage = json.loads(
                (run_dir / "enhancement_integrity/final_ac_coverage.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(
                coverage.get("candidate_coverage_status"),
                "CANDIDATE_COVERAGE_COMPLETE")
            workbook = load_workbook(run_dir / "UAT_Final.xlsx")
            sheet = workbook["UAT Test Cases"]
            self.assertEqual(sheet.max_column, 10)
            self.assertEqual(sheet.max_row - 1, 12)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
