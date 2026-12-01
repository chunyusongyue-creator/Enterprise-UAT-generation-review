# -*- coding: utf-8 -*-
"""Real Worker: AC-protected duplicate delete goes through Gate1, not END."""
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

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
DOCX = (ROOT / "data/output/runs/20261102_101332/input_document/"
        "AI_UAT_2_Complex_Requirements.docx")
BASE = ROOT / "data/output/runs/20261102_101332/Requirements_Base.json"


class DuplicateDeleteRealWorkerTests(unittest.TestCase):
    def test_protected_duplicate_delete_reaches_gate1_need_human(self):
        env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("UAT_OFFLINE_", "UAT_TEST_", "UAT_TASK_"))}
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "1",
            "UAT_BANK_V1_REACT_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "999",
            "UAT_OFFLINE_REVIEW_DELETE_DUPLICATE": "1",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT),
            env=env, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=600)
        output = (out or "") + "\n" + (err or "")
        self.assertEqual(proc.returncode, 0, output[-5000:])
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-5000:])
        run_dir = Path(ast.literal_eval(match.group(1))[-1])
        self.assertNotIn(run_dir.name, before)
        try:
            self.assertIn(
                "AC Coverage Delete Protection: AI-TC-001 | "
                "AC_COVERAGE_LOSS:REQ-001::AC:1", output)
            self.assertIn(
                "AC Coverage Delete Protection: AI-TC-008 | "
                "AC_COVERAGE_LOSS:REQ-002::AC:1", output)
            self.assertIn(
                "AC Coverage Delete Protection route: AI-TC-001", output)
            self.assertIn("rewrite_candidate= False", output)
            self.assertIn("'gate1': 'NEED_HUMAN'", output)
            self.assertNotIn("Selective Repair (Round 2)", output)
            self.assertIn("Repair Batch Count: 0", output)
            self.assertIn(
                "Coverage Protected Delete Targets: ['AI-TC-001', 'AI-TC-008']",
                output)
            classification = json.loads((
                run_dir / "repair_loop" / "final_classification.json"
            ).read_text(encoding="utf-8"))
            self.assertEqual(len(classification.get("cases") or {}), 12)
            counts = {}
            for row in (classification.get("cases") or {}).values():
                key = str(row.get("classification") or "")
                counts[key] = counts.get(key, 0) + 1
            self.assertEqual(counts.get("PASS"), 10)
            self.assertEqual(counts.get("NEED_HUMAN"), 2)
            self.assertEqual(counts.get("FALSE", 0), 0)
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


    def test_explicit_rewrite_scope_routes_through_batch_repair(self):
        env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("UAT_OFFLINE_", "UAT_TEST_", "UAT_TASK_"))}
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "1",
            "UAT_BANK_V1_REACT_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "999",
            "UAT_OFFLINE_REVIEW_DELETE_REWRITE": "1",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT),
            env=env, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=600)
        output = (out or "") + "\n" + (err or "")
        self.assertEqual(proc.returncode, 0, output[-5000:])
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-5000:])
        run_dir = Path(ast.literal_eval(match.group(1))[-1])
        self.assertNotIn(run_dir.name, before)
        try:
            self.assertIn("rewrite_candidate= True", output)
            self.assertIn("'gate1': 'SKIP_INVESTIGATION'", output)
            self.assertIn("'gate2': 'ELIGIBLE'", output)
            self.assertRegex(output, r"Repair Batch Count: [1-9]")
            self.assertIn("Selective Repair (Round 1)", output)
            self.assertNotIn("Selective Repair (Round 4)", output)
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
