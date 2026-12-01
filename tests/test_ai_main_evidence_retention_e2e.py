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
from src.export.excel_exporter import ExcelExporter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
DOCX = (ROOT / "data/output/runs/20261102_101332/"
        "input_document/AI_UAT_2_Complex_Requirements.docx")
BASE = (ROOT / "data/output/runs/20261102_101332/"
        "Requirements_Base.json")


@unittest.skip(
    "LEGACY_EXTRA_REPAIR_RETIRED: the post-batch escalation/Extra Repair "
    "entry point was removed; evidence retention inside the unified agent is "
    "covered by tests/test_governed_repair_real_worker.py and "
    "tests/test_formal_evidence.py.")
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
        original_export = ExcelExporter.export

        def export_capture(test_cases, *a, **k):
            captured["final_cases"] = list(test_cases)
            return original_export(test_cases, *a, **k)

        sys.argv = ["ai_main.py", str(DOCX)]
        try:
            with mock.patch.object(
                    runner.FakeLLM, "generate_structured", reviewed), \
                    mock.patch.object(
                        workflow, "build_uat_workflow",
                        build_with_capture), \
                    mock.patch.object(
                        ExcelExporter, "export", export_capture):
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
            self.assertEqual(sheet.cell(row, 2).value, "REQ-001")

            from bank_uat.repair_history import case_fingerprint
            self.assertEqual(
                case_fingerprint(result["case"]),
                issue.get("after_case_version"), issue)
            action = actions["actions"][next(iter(actions["actions"]))]
            self.assertEqual(action.get("status"), "COMMITTED", action)

            final_cases = captured.get("final_cases") or []
            final_ai = [c for c in final_cases
                        if c.test_case_id == "AI-TC-001"]
            self.assertEqual(len(final_ai), 1, final_ai)
            final_fingerprint = case_fingerprint(final_ai[0])
            self.assertEqual(
                final_fingerprint, issue.get("after_case_version"))
            self.assertEqual(
                final_fingerprint, action.get("after_version"))

            # The formal ExcelExporter projection, all 10 columns.
            expected_rows = {
                c.test_case_id: [
                    c.test_case_id,
                    c.requirement_id,
                    c.scenario,
                    "\n".join(c.preconditions),
                    json.dumps(c.test_data, ensure_ascii=False),
                    "\n".join(
                        f"{i}. {step}"
                        for i, step in enumerate(c.test_steps, start=1)),
                    c.expected_result,
                    c.test_type,
                    c.priority,
                    c.review_status,
                ] for c in final_cases
            }
            actual_rows = {}
            for r in range(2, sheet.max_row + 1):
                values = [sheet.cell(r, c).value
                          for c in range(1, 11)]
                actual_rows[str(values[0])] = values
            self.assertEqual(
                len(actual_rows), len(expected_rows), actual_rows)
            for case_id, expected_values in expected_rows.items():
                self.assertIn(case_id, actual_rows)
                self.assertEqual(
                    actual_rows[case_id], expected_values,
                    f"Excel mismatch {case_id}")

            artifact_root = (ROOT / "test_artifacts" /
                             f"evidence_{run_dir.name}")
            artifact_root.mkdir(parents=True, exist_ok=False)
            for relative in (
                "Requirements_Base.json",
                "final_pipeline_status.json",
                "issue_repair_actions.json",
                "bank_v1/issue_controller.json",
                "enhancement_integrity/final_validation.json",
                "enhancement_integrity/final_ac_coverage.json",
                "UAT_Final.xlsx",
                "repair_batches/repair_round_diffs.json",
            ):
                source = run_dir / relative
                if source.exists():
                    target = artifact_root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            manifest = {
                "TEST_ONLY_EVIDENCE_MANIFEST": True,
                "run_id": run_dir.name,
                "case_id": "AI-TC-001",
                "committed_version": issue.get("after_case_version"),
                "committed_candidate_fingerprint": case_fingerprint(
                    result["case"]),
                "final_case_fingerprint": final_fingerprint,
                "gate_status": gate.get("gate_status"),
            }
            (artifact_root / "TEST_ONLY_FINAL_CASE_SNAPSHOT.json").write_text(
                json.dumps({
                    "TEST_ONLY_FINAL_CASE_SNAPSHOT": True,
                    "run_id": run_dir.name,
                    "case_id": final_ai[0].test_case_id,
                    "requirement_id": final_ai[0].requirement_id,
                    "final_case_fingerprint": final_fingerprint,
                    "source": "ExcelExporter.export observed test_cases",
                }, ensure_ascii=False, indent=2), encoding="utf-8")
            (artifact_root / "TEST_ONLY_MANIFEST.json").write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2),
                encoding="utf-8")
            self.assertTrue(artifact_root.is_dir())
        finally:
            pass


if __name__ == "__main__":
    unittest.main()
