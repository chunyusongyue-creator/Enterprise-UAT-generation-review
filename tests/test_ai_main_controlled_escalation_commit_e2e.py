# -*- coding: utf-8 -*-
"""Natural ai_main controlled escalation -> real Bridge -> Commit.

Only the external LLM boundary is deterministic.  The intent is to capture
the real bridge return, not to replace it.
"""
from __future__ import annotations

import json
import os
import runpy
import shutil
import sys
import unittest
from pathlib import Path
from unittest import mock

from openpyxl import load_workbook

from bank_uat.candidate_validation import validate_candidate_with_evidence

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
DOCX = (ROOT / "data/output/runs/20261102_101332/"
        "input_document/AI_UAT_2_Complex_Requirements.docx")
BASE = (ROOT / "data/output/runs/20261102_101332/"
        "Requirements_Base.json")


@unittest.skip(
    "LEGACY_EXTRA_REPAIR_RETIRED: the post-batch escalation/Extra Repair "
    "entry point was removed; the unified Governed Repair Agent is covered by "
    "tests/test_governed_repair_real_worker.py.")
class NaturalCommitTests(unittest.TestCase):
    def test_natural_bridge_and_commit(self):
        os.environ.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "1",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "1",
            "UAT_ISSUE_MODEL_BUDGET": "8",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "6",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        import offline_ai_main_runner as runner
        import src.graph.uat_workflow as workflow

        original_generate = runner.FakeLLM.generate_structured
        captured = {}
        stage = {"extra_repair": False}

        def reviewed(self, prompt, schema):
            # Only the Reviewer call reached through the real Repair Bridge
            # is the Extra Repair Reviewer.  The Graph Reviewer Recheck runs
            # outside this test-owned call context and keeps its FAIL path.
            if (stage["extra_repair"]
                    and "repaired request entry page" in str(prompt)
                    and "passed" in (schema or {}).get("properties", {})):
                return {
                    "passed": True,
                    "issues": [],
                    "uncovered_requirement_ids": [],
                    "summary": "offline extra repair recheck pass",
                    "case_semantics": [],
                }
            return original_generate(self, prompt, schema)

        original_build = workflow.build_uat_workflow

        def build_with_capture(*args, **kwargs):
            graph = original_build(*args, **kwargs)
            original_bridge = graph.repair_issue_for_controller

            def bridge(*a, **k):
                stage["extra_repair"] = True
                try:
                    result = original_bridge(*a, **k)
                finally:
                    stage["extra_repair"] = False
                captured["bridge"] = result
                return result

            graph.repair_issue_for_controller = bridge
            return graph

        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        sys.argv = ["ai_main.py", str(DOCX)]
        try:
            with mock.patch.object(
                    runner.FakeLLM, "generate_structured", reviewed), \
                    mock.patch.object(
                        workflow, "build_uat_workflow",
                        build_with_capture):
                try:
                    runpy.run_path(
                        str(ROOT / "ai_main.py"), run_name="__main__")
                except SystemExit:
                    pass
        finally:
            pass
        self.assertIn("bridge", captured)
        result = captured["bridge"]
        self.assertEqual(result.get("action_status"), "OBSERVED_PASS",
                         result)
        self.assertTrue(result.get("reviewer", {}).get("passed"))
        after = sorted(
            (ROOT / "data/output/runs").iterdir(),
            key=lambda p: p.stat().st_mtime)
        new_dirs = [p for p in after if p.is_dir()
                    and p.name not in before]
        self.assertTrue(new_dirs, "no isolated Run produced")
        run_dir = new_dirs[-1]
        try:
            actions = json.loads(
                (run_dir / "issue_repair_actions.json").read_text(
                    encoding="utf-8"))
            statuses = [v.get("status") for v in actions["actions"].values()]
            self.assertIn("COMMITTED", statuses, actions)

            issue = json.loads(
                (run_dir / "bank_v1/issue_controller.json").read_text(
                    encoding="utf-8"))["issues"][0]
            self.assertEqual(issue["status"], "COMMITTED", issue)

            validator = json.loads(
                (run_dir / "enhancement_integrity/final_validation.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(validator["counts"]["FAIL"], 0, validator)
            self.assertEqual(
                validator["counts"]["NEEDS_EVIDENCE"], 0, validator)

            coverage = json.loads(
                (run_dir / "enhancement_integrity/final_ac_coverage.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(
                coverage.get("candidate_coverage_status"),
                "CANDIDATE_COVERAGE_COMPLETE", coverage)

            gate = json.loads(
                (run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            self.assertIn(gate.get("gate_status"),
                          {"PASS", "NEEDS_REVIEW", "COMPLETED_WITH_GAPS"},
                          gate)
            self.assertIn("blocking_reasons", gate, gate)

            workbook = load_workbook(run_dir / "UAT_Final.xlsx")
            sheet = workbook["UAT Test Cases"]
            headers = [sheet.cell(1, c).value
                       for c in range(1, sheet.max_column + 1)]
            self.assertEqual(len(headers), 10)
            row = next(
                r for r in range(2, sheet.max_row + 1)
                if sheet.cell(r, 1).value == "AI-TC-001")
            steps = str(sheet.cell(row, 6).value or "")
            self.assertIn("repaired request entry page", steps)
            self.assertEqual(sheet.cell(row, 2).value, "REQ-001")

            # Independent post-commit validation uses the same production
            # helper but is explicitly separate from the pipeline audit.
            base = json.loads(BASE.read_text(encoding="utf-8"))
            independent = validate_candidate_with_evidence(
                result.get("case"), base["requirements"])
            self.assertTrue(independent.get("passed"), independent)
            self.assertEqual(independent["counts"]["PASS"], 1)
            self.assertEqual(independent["counts"]["FAIL"], 0)
            self.assertEqual(
                independent["counts"]["NEEDS_EVIDENCE"], 0)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
