# -*- coding: utf-8 -*-
"""Run the real ai_main.py with a formal-AC fixture (offline).

This verifies provenance and coverage, and records the real Final Gate result:
the production Validator requires an exact case-supplied source quotation, which
the frozen 10-column Generator contract does not emit in this fixture.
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
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
FIXTURE_DOCX = (ROOT / "data/output/runs/20261102_101332/"
                "input_document/AI_UAT_2_Complex_Requirements.docx")
FIXTURE_BASE = (ROOT / "data/output/runs/20261102_101332/"
                "Requirements_Base.json")


class FormalAcE2ETests(unittest.TestCase):
    def test_wrong_case_content_cannot_pass_on_evidence_alone(self):
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(FIXTURE_BASE),
            "UAT_OFFLINE_WRONG_CONTENT": "1",
        })
        before = {
            path.name for path in (ROOT / "data/output/runs").iterdir()
            if path.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(FIXTURE_DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=240)
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-4000:])
        run_dir = Path(ast.literal_eval(match.group(1))[-1])
        try:
            gate = json.loads(
                (run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            validation = json.loads(
                (run_dir / "enhancement_integrity/final_validation.json")
                .read_text(encoding="utf-8"))
            self.assertNotEqual(gate.get("gate_status"), "PASS")
            self.assertGreater(
                int(validation["counts"]["NEEDS_EVIDENCE"])
                + int(validation["counts"]["FAIL"]), 0)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

    def test_wrong_ac_mapping_is_rejected(self):
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(FIXTURE_BASE),
            "UAT_OFFLINE_BAD_MAPPING": "1",
        })
        before = {
            path.name for path in (ROOT / "data/output/runs").iterdir()
            if path.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(FIXTURE_DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=240)
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-4000:])
        run_dir = Path(ast.literal_eval(match.group(1))[-1])
        try:
            gate = json.loads(
                (run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            coverage = json.loads(
                (run_dir / "enhancement_integrity/final_ac_coverage.json")
                .read_text(encoding="utf-8"))
            self.assertNotEqual(gate.get("gate_status"), "PASS")
            self.assertTrue(
                coverage.get("candidate_coverage_status")
                != "CANDIDATE_COVERAGE_COMPLETE"
                or int(coverage.get("invalid_case_reference_count") or 0) > 0)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

    def test_formal_ac_provenance_coverage_and_gate(self):
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(FIXTURE_BASE),
        })
        before = {
            path.name for path in (ROOT / "data/output/runs").iterdir()
            if path.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(FIXTURE_DOCX)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=240)
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-4000:])
        new_dirs = ast.literal_eval(match.group(1))
        self.assertTrue(new_dirs, output[-4000:])
        run_dir = Path(new_dirs[-1])
        try:
            base = json.loads(
                (run_dir / "Requirements_Base.json").read_text(
                    encoding="utf-8"))
            enhanced = json.loads(
                (run_dir / "Requirements_Verified_Enhanced.json").read_text(
                    encoding="utf-8"))
            base_ac = [(r["requirement_id"], len(r.get(
                "acceptance_criteria") or []))
                for r in base.get("requirements") or []]
            enhanced_ac = [(r["requirement_id"], len(r.get(
                "acceptance_criteria") or []))
                for r in enhanced.get("requirements") or []]
            self.assertEqual(base_ac, enhanced_ac)
            self.assertTrue(any(count for _, count in base_ac))

            coverage = json.loads(
                (run_dir / "enhancement_integrity/final_ac_coverage.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(
                coverage.get("candidate_coverage_status"),
                "CANDIDATE_COVERAGE_COMPLETE")

            validation = json.loads(
                (run_dir / "enhancement_integrity/final_validation.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(int(validation["counts"]["PASS"]), 12)
            self.assertEqual(int(validation["counts"]["NEEDS_EVIDENCE"]), 0)

            gate = json.loads(
                (run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            self.assertEqual(gate.get("gate_status"), "PASS")
            self.assertEqual(gate.get("pipeline_status"), "PASS")

            workbook = load_workbook(run_dir / "UAT_Final.xlsx")
            sheet = workbook["UAT Test Cases"]
            headers = [sheet.cell(1, c).value
                       for c in range(1, sheet.max_column + 1)]
            self.assertEqual(len(headers), 10)
            rows = sheet.max_row - 1
            self.assertGreater(rows, 0)
            self.assertEqual(rows, int(coverage.get("total_formal_acs", rows)))
            self.assertEqual(
                [sheet.cell(r, 1).value for r in range(2, sheet.max_row + 1)],
                [f"AI-TC-{i:03d}" for i in range(1, rows + 1)])
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
