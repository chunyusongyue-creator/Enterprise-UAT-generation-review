# -*- coding: utf-8 -*-
"""Minimal real-Worker BANK_V1 three-round Governed Repair acceptance.

BANK_V1 -> Formal AC identity -> FormalEvidenceRegistry -> Gate1 -> ReAct ->
Gate2 -> Batch Repair x3 -> per-Case classification -> Final Gate -> Excel.

Only the external model response is faked.  The real graph, Gates, ReAct tool
executor, Validator, Reviewer parser, Final Gate and Excel run.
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

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
DOCX = (ROOT / "data/output/runs/20261102_101332/input_document/"
        "AI_UAT_2_Complex_Requirements.docx")
BASE = ROOT / "data/output/runs/20261102_101332/Requirements_Base.json"


class BankV1GovernedRepairWorkerTests(unittest.TestCase):
    def test_bank_formal_ac_three_rounds_no_no_formal_ac_fallback(self):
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
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "4",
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
            for round_number in (1, 2, 3):
                self.assertIn(
                    f"Selective Repair (Round {round_number})", output)
            self.assertNotIn("Selective Repair (Round 4)", output)
            self.assertIn("BANK Formal AC hydrated", output)
            self.assertIn("'gate1': 'INVESTIGATE'", output)
            self.assertIn("'gate2': 'ELIGIBLE'", output)

            governed = json.loads((
                run_dir / "repair_loop" / "governed_rounds.json").read_text(
                    encoding="utf-8"))
            self.assertEqual(sorted(governed.get("rounds") or {}),
                             ["1", "2", "3"])
            self.assertEqual(
                governed["rounds"]["1"]["run_context"]["initial_round"], True)
            self.assertEqual(
                governed["rounds"]["2"]["run_context"]["initial_round"], False)
            self.assertEqual(
                governed["rounds"]["3"]["run_context"]["initial_round"], False)
            for round_key, round_row in governed["rounds"].items():
                self.assertLessEqual(
                    int(round_row.get("batch_size_config") or 0), 5)
                gates = round_row.get("gates") or {}
                self.assertTrue(gates)
                for case_id, gate_row in gates.items():
                    self.assertEqual(
                        (gate_row.get("gate1") or {}).get("decision"),
                        "INVESTIGATE", (round_key, case_id))
                    self.assertEqual(
                        (gate_row.get("gate2") or {}).get(
                            "eligibility_status"), "ELIGIBLE",
                        (round_key, case_id))
                    react = gate_row.get("react") or {}
                    self.assertTrue(react.get("executed"))
                    tools = [item.get("tool") for item in (
                        react.get("tool_trace") or [])]
                    self.assertIn("read_requirement", tools,
                                  (round_key, case_id))
                for case_id, auth in (
                        round_row.get("authorizations") or {}).items():
                    self.assertNotEqual(
                        auth.get("evidence_kind"), "NO_FORMAL_AC")
                    self.assertIn(
                        auth.get("evidence_kind"),
                        {"VERIFIED_FORMAL_REFS", "FORMAL_AC"})
                    refs = list(auth.get("evidence_refs") or [])
                    self.assertTrue(refs, (round_key, case_id))
                    self.assertTrue(any(
                        str(ref.get("ref") or "").startswith(
                            "BASE|REQ-001|AC|")
                        or str(ref.get("ref") or "").startswith(
                            "BASE|REQ-002|AC|")
                        for ref in refs if isinstance(ref, dict)))
                    self.assertTrue(all(
                        ref.get("approved") is True
                        and str(ref.get("source_type") or "") in {
                            "BASE", "FORMAL_AC"}
                        for ref in refs if isinstance(ref, dict)))

            classification = json.loads((
                run_dir / "repair_loop" / "final_classification.json"
            ).read_text(encoding="utf-8"))
            self.assertEqual(
                len(classification.get("cases") or {}), 12)
            for row in (classification.get("cases") or {}).values():
                self.assertEqual(row.get("classification"), "PASS", row)
            self.assertEqual(classification.get("excluded_cases") or [], [])

            ac_ref = json.loads((run_dir / "bank_v1" / "ac_ref.json").read_text(
                encoding="utf-8"))
            self.assertTrue((ac_ref.get("cases") or {}))
            base_payload = json.loads((
                run_dir / "Requirements_Base.json").read_text(encoding="utf-8"))
            enhanced_payload = json.loads((
                run_dir / "Requirements_Enhanced.json").read_text(
                    encoding="utf-8"))
            base_ids = {str(row.get("requirement_id"))
                        for row in base_payload.get("requirements") or []}
            enhanced_ids = {str(row.get("requirement_id"))
                            for row in enhanced_payload.get("requirements") or []}
            self.assertEqual(base_ids, enhanced_ids)
            self.assertEqual(len(base_ids), 2)
            for requirement in base_payload.get("requirements") or []:
                self.assertTrue(requirement.get("acceptance_criteria"))
            for case_id, row in (ac_ref.get("cases") or {}).items():
                self.assertIn(row.get("requirement_id"), base_ids, case_id)
                self.assertTrue(str(row.get("ac_ref") or "").strip(), case_id)

            status = json.loads((
                run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            self.assertIn(str(status.get("pipeline_status") or ""), {
                "PASS", "COMPLETED_WITH_REVIEW", "COMPLETED_WITH_GAPS"})
            if status.get("pipeline_status") != "PASS":
                self.assertIsNot(status.get("official_pass"), True)
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            from openpyxl import load_workbook
            sheet = load_workbook(
                run_dir / "UAT_Final.xlsx", read_only=True,
                data_only=True)["UAT Test Cases"]
            rows = list(sheet.iter_rows(values_only=True))
            headers = [str(value or "") for value in rows[0]]
            case_index = headers.index("Test Case ID")
            excel_ids = {
                str(row[case_index] or "").strip()
                for row in rows[1:] if str(row[case_index] or "").strip()}
            self.assertEqual(len(excel_ids), 12)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
