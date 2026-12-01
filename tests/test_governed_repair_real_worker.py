# -*- coding: utf-8 -*-
"""Real-Worker acceptance for the unified three-round Governed Repair Agent.

Only the external model response is faked (existing offline launcher).  The
production graph, Gates, ReAct tool executor, Batch Repair, Validator,
Reviewer parser, classification, Final Gate and Excel are real.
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


def _env(**overrides):
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith(("UAT_OFFLINE_", "UAT_TEST_", "UAT_TASK_"))}
    env.update({
        "UAT_LLM_BACKEND": "direct_api",
        "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
        "UAT_BANK_V1_ENABLED": "0",
        "UAT_ISSUE_REACT_ENABLED": "0",
        "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
        "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
        "UAT_OFFLINE_REAL_DIRECT": "1",
        "DEEPSEEK_API_KEY": "offline-test-key",
    })
    env.update({key: str(value) for key, value in overrides.items()})
    return env


class GovernedRepairRealWorkerTests(unittest.TestCase):
    def setUp(self):
        self.extra_cleanup = []
        self.run_dirs = []

    def tearDown(self):
        for path in self.extra_cleanup:
            try:
                Path(path).unlink(missing_ok=True)
            except OSError:
                pass
        for run_dir in self.run_dirs:
            shutil.rmtree(run_dir, ignore_errors=True)

    def _launch(self, env, args=None):
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX), *(args or [])],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", stdout=subprocess.PIPE,
            stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=600)
        output = (out or "") + "\n" + (err or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        run_dir = None
        if match:
            dirs = ast.literal_eval(match.group(1))
            if dirs:
                run_dir = Path(dirs[-1])
                self.run_dirs.append(run_dir)
        return output, run_dir

    def _json(self, run_dir: Path, relative: str) -> dict:
        path = run_dir / relative
        self.assertTrue(path.is_file(), f"missing artifact: {relative}")
        return json.loads(path.read_text(encoding="utf-8"))

    def _classification(self, run_dir: Path) -> dict:
        return self._json(run_dir, "repair_loop/final_classification.json")

    def _governed_rounds(self, run_dir: Path) -> dict:
        return self._json(run_dir, "repair_loop/governed_rounds.json")

    # ------------------------------------------------------------------ A
    def test_three_real_rounds_round3_pass_and_no_round4(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="4"))
        self.assertIsNotNone(run_dir, output[-4000:])
        for round_number in (1, 2, 3):
            self.assertIn(
                f"Selective Repair (Round {round_number})", output)
        self.assertNotIn("Selective Repair (Round 4)", output)
        governed = self._governed_rounds(run_dir)
        self.assertEqual(sorted(governed["rounds"]), ["1", "2", "3"])
        self.assertEqual(
            governed["rounds"]["1"]["run_context"]["initial_round"], True)
        for round_key in ("2", "3"):
            self.assertEqual(
                governed["rounds"][round_key]["run_context"]["initial_round"],
                False)
        for round_row in governed["rounds"].values():
            self.assertLessEqual(
                int(round_row.get("batch_size_config") or 0), 5)
            self.assertTrue(round_row.get("authorizations")
                            or round_row.get("status") == "NO_AUTHORIZED_BATCH")
            for auth in (round_row.get("authorizations") or {}).values():
                self.assertTrue(auth["authorization_id"])
                self.assertTrue(auth["run_id"])
                self.assertTrue(auth["case_version"])
                self.assertTrue(auth["allowed_fields"])
                self.assertIn("evidence_kind", auth)
        classification = self._classification(run_dir)
        self.assertEqual(set(classification["cases"]), {
            f"AI-TC-{index:03d}" for index in range(1, 13)})
        for row in classification["cases"].values():
            self.assertEqual(row["classification"], "PASS", row)
            self.assertTrue(row["locked_version"])
        final_gate = self._json(run_dir, "final_pipeline_status.json")
        self.assertEqual(final_gate["pipeline_status"], "PASS")
        self.assertIs(final_gate["official_pass"], True)
        self.assertEqual(
            len(classification["cases"]), 12,
            "batch split / rounds must not duplicate or drop Cases")

    # ------------------------------------------------------------------ B
    def test_false_is_isolated_and_other_cases_still_pass(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="999",
            UAT_OFFLINE_GENERATOR_INVALID_CASE="1",
            UAT_OFFLINE_REPAIR_INVALID_CASE="AI-TC-001"))
        self.assertIsNotNone(run_dir, output[-4000:])
        classification = self._classification(run_dir)
        rows = classification["cases"]
        self.assertEqual(rows["AI-TC-001"]["classification"], "FALSE")
        self.assertEqual(
            rows["AI-TC-001"]["classification_reason"],
            "THREE_REPAIR_ROUNDS_VALIDATOR_FAILED_NO_LEGAL_VERSION")
        self.assertEqual(rows["AI-TC-001"]["not_run_rounds"], [])
        self.assertEqual(len(rows["AI-TC-001"]["rounds"]), 3)
        for case_id, row in rows.items():
            if case_id == "AI-TC-001":
                continue
            self.assertEqual(row["classification"], "PASS", row)
        excluded = classification["excluded_cases"]
        self.assertEqual([item["case_id"] for item in excluded],
                         ["AI-TC-001"])
        coverage_path = run_dir / "bank_v1/final_ac_coverage.json"
        if not coverage_path.is_file():
            coverage_path = (
                run_dir / "enhancement_integrity/final_ac_coverage.json")
        self.assertTrue(coverage_path.is_file())
        sources = json.loads(coverage_path.read_text(encoding="utf-8"))
        self.assertGreater(int(sources.get("total_formal_acs") or 0), 0)
        requirements = self._json(run_dir, "Requirements_Base.json")
        self.assertEqual(len(requirements.get("requirements") or []), 2)
        final_gate = self._json(run_dir, "final_pipeline_status.json")
        self.assertIsNot(final_gate.get("official_pass"), True)
        from openpyxl import load_workbook
        workbook = load_workbook(
            run_dir / "UAT_Final.xlsx", read_only=True, data_only=True)
        try:
            sheet = workbook["UAT Test Cases"]
            rows = list(sheet.iter_rows(values_only=True))
            headers = [str(value or "") for value in rows[0]]
            case_index = headers.index("Test Case ID")
            delivered_ids = {
                str(row_values[case_index] or "") for row_values in rows[1:]
                if str(row_values[case_index] or "").strip()}
            self.assertNotIn("AI-TC-001", delivered_ids)
            self.assertEqual(len(delivered_ids), 11)
        finally:
            workbook.close()

    # ------------------------------------------------------------------ C
    def test_gate1_skip_and_real_react_tool_execution(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="4"))
        self.assertIsNotNone(run_dir, output[-4000:])
        governed = self._governed_rounds(run_dir)
        gate = governed["rounds"]["1"]["gates"]["AI-TC-001"]
        self.assertEqual(gate["gate1"]["decision"], "INVESTIGATE")
        self.assertTrue(gate["react"]["executed"])
        self.assertEqual(gate["react"]["status"], "COMPLETED")
        self.assertGreaterEqual(
            int(gate["react"].get("verified_tool_observations") or 0), 1)
        trace = gate["react"].get("tool_trace") or []
        self.assertTrue(trace)
        self.assertEqual(trace[0]["tool"], "read_requirement")
        self.assertIn("observation", trace[0])
        self.assertNotIn("error", trace[0]["observation"])
        auth = governed["rounds"]["1"]["authorizations"]["AI-TC-001"]
        self.assertTrue(auth["evidence_kind"])
        self.assertTrue(auth["allowed_fields"])

    def test_gate1_skip_when_deterministic_evidence_is_sufficient(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="4",
            UAT_OFFLINE_REVIEW_NO_UNCERTAINTY="1"))
        self.assertIsNotNone(run_dir, output[-4000:])
        governed = self._governed_rounds(run_dir)
        gate = governed["rounds"]["1"]["gates"]["AI-TC-001"]
        self.assertEqual(gate["gate1"]["decision"], "SKIP_INVESTIGATION")
        self.assertFalse(gate["react"]["executed"])
        self.assertEqual(
            governed["rounds"]["1"]["authorizations"]["AI-TC-001"][
                "evidence_kind"], "REQUIREMENT_TEXT")

    def test_gate_refusal_keeps_case_out_of_repair_and_need_human(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="999",
            UAT_OFFLINE_REVIEW_HUMAN_REWRITE="1"))
        self.assertIsNotNone(run_dir, output[-4000:])
        self.assertNotIn("Repair Batch 1/", output)
        governed = self._governed_rounds(run_dir)
        gate = governed["rounds"]["1"]["gates"]["AI-TC-001"]
        self.assertEqual(gate["gate1"]["decision"], "NEED_HUMAN")
        self.assertFalse(gate["authorized"])
        classification = self._classification(run_dir)
        self.assertEqual(
            classification["cases"]["AI-TC-001"]["classification"],
            "NEED_HUMAN")
        self.assertEqual(
            classification["cases"]["AI-TC-001"]["repair_rounds_executed"], 0)

    # ------------------------------------------------------------------ D
    def test_python_rejects_unauthorized_repair_candidate(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="2",
            UAT_OFFLINE_REPAIR_OVERSCOPE="1"))
        self.assertIsNotNone(run_dir, output[-4000:])
        self.assertIn("Repair Scope Rejected", output)
        self.assertIn("UNAUTHORIZED_FIELDS:scenario", output)
        governed = self._governed_rounds(run_dir)
        repairs = governed["rounds"]["1"].get("repairs") or []
        rejected = [item for item in repairs
                    if item.get("status") == "SCOPE_REJECTED"]
        self.assertEqual({item["case_id"] for item in rejected},
                         {"AI-TC-001", "AI-TC-008"})
        self.assertTrue(all(item.get("unauthorized_fields")
                            for item in rejected))
        classification = self._classification(run_dir)
        self.assertEqual(
            classification["cases"]["AI-TC-001"]["classification"],
            "NEED_HUMAN")
        # The rejected candidate is not the final version: the originally
        # legal scenario must remain untouched in the final workbook.
        from openpyxl import load_workbook
        workbook = load_workbook(
            run_dir / "UAT_Final.xlsx", read_only=True, data_only=True)
        try:
            sheet = workbook["UAT Test Cases"]
            rows = list(sheet.iter_rows(values_only=True))
            headers = [str(value or "") for value in rows[0]]
            case_index = headers.index("Test Case ID")
            scenario_index = headers.index("Scenario")
            delivered = next(
                row_values for row_values in rows[1:]
                if str(row_values[case_index] or "") == "AI-TC-001")
            self.assertNotIn(
                "unauthorized overscope", str(delivered[scenario_index]))
        finally:
            workbook.close()

    def test_legal_version_rollback_restores_real_case_version(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="3",
            UAT_OFFLINE_REPAIR_INVALID_VARIANT="2"))
        self.assertIsNotNone(run_dir, output[-4000:])
        classification = self._classification(run_dir)
        row = classification["cases"]["AI-TC-001"]
        self.assertEqual(row["classification"], "NEED_HUMAN")
        self.assertTrue(row["legal_version"])
        self.assertEqual(len(classification["rollbacks"]), 1)
        rollback = classification["rollbacks"][0]
        self.assertEqual(rollback["case_id"], "AI-TC-001")
        self.assertEqual(rollback["to_version"], row["legal_version"])
        # The final delivered Excel must contain the restored legal steps,
        # never the later failing candidate.
        from openpyxl import load_workbook
        workbook = load_workbook(
            run_dir / "UAT_Final.xlsx", read_only=True, data_only=True)
        try:
            sheet = workbook["UAT Test Cases"]
            rows = list(sheet.iter_rows(values_only=True))
            headers = [str(value or "") for value in rows[0]]
            case_index = headers.index("Test Case ID")
            steps_index = headers.index("Test Steps")
            delivered = next(
                row_values for row_values in rows[1:]
                if str(row_values[case_index] or "") == "AI-TC-001")
            steps_text = " ".join(
                str(item) for item in (
                    delivered[steps_index] if isinstance(
                        delivered[steps_index], (list, tuple))
                    else [delivered[steps_index]]))
            self.assertNotIn("invalid offline repair", steps_text)
            self.assertIn("repaired request entry page", steps_text)
        finally:
            workbook.close()

    def test_enabled_repair_env_does_not_add_repair_outside_agent(self):
        output, run_dir = self._launch(_env(
            UAT_ISSUE_REPAIR_EXECUTION_ENABLED="1",
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="4"))
        self.assertIsNotNone(run_dir, output[-4000:])
        governed = self._governed_rounds(run_dir)
        self.assertEqual(sorted(governed["rounds"]), ["1", "2", "3"])
        self.assertNotIn("Selective Repair (Round 4)", output)
        self.assertNotIn("Issue Escalation][EARLY] submitted", output)
        state = self._json(run_dir, "repair_loop/state.json")
        self.assertEqual(state["rounds_authorized"], [1, 2, 3])
        self.assertFalse(
            (run_dir / "issue_repair_actions.json").exists(),
            "retired post-batch escalation must not write repair actions")

    # ------------------------------------------------------------------ E
    def test_stop_and_resume_round2_does_not_repeat_completed_batches(self):
        marker = (ROOT / "test_artifacts" / "offline"
                  / "governed_stop_round2_test.json")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        self.extra_cleanup.append(marker)
        env = _env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="999",
            UAT_TEST_GRACEFUL_ON_STAGE="repair",
            UAT_TEST_GRACEFUL_REPAIR_VARIANT="2",
            UAT_TASK_GRACEFUL_STOP_FILE=str(marker))
        output, run_dir = self._launch(env)
        self.assertIsNotNone(run_dir, output[-4000:])
        final = self._json(run_dir, "final_pipeline_status.json")
        self.assertEqual(final["pipeline_status"], "PAUSED_RESUMABLE")
        state = self._json(run_dir, "repair_loop/state.json")
        self.assertEqual(state["rounds_authorized"], [1, 2])
        executed_rounds = {
            int(item["round"]) for item in state.get("batch_executions") or []}
        self.assertEqual(executed_rounds, {1, 2})
        controller_before = self._json(
            run_dir, "bank_v1/issue_controller.json")
        used_before = int(
            (controller_before.get("budget") or {}).get(
                "used_model_calls", 0))
        self.assertGreater(used_before, 0)
        before_calls = int(re.search(
            r"REAL_DIRECT_HTTP_REQUESTS (\d+)", output).group(1))
        marker.unlink(missing_ok=True)
        resume_env = _env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="999")
        resumed, _same_dir = self._launch(
            resume_env, args=["--resume-run", run_dir.name])
        self.assertIn("Selective Repair RESUME SUCCESS -> SKIP AI", resumed)
        self.assertIn("Selective Repair (Round 2)", resumed)
        self.assertNotIn("Selective Repair (Round 4)", resumed)
        final = self._json(run_dir, "final_pipeline_status.json")
        self.assertNotEqual(final["pipeline_status"], "PAUSED_RESUMABLE")
        state = self._json(run_dir, "repair_loop/state.json")
        self.assertEqual(state["rounds_authorized"][:2], [1, 2])
        self.assertLessEqual(max(state["rounds_authorized"]), 3)
        self.assertLessEqual(
            len({int(item["round"]) for item in
                 state.get("batch_executions") or []}), 3)
        after_calls = int(re.search(
            r"REAL_DIRECT_HTTP_REQUESTS (\d+)", resumed).group(1))
        self.assertLess(after_calls, before_calls + 20,
                        "resume must not replay restored repair/Reviewer groups")
        controller_after = self._json(
            run_dir, "bank_v1/issue_controller.json")
        used_after = int(
            (controller_after.get("budget") or {}).get(
                "used_model_calls", 0))
        self.assertGreaterEqual(
            used_after, used_before,
            "Resume must not reset the consumed model budget")
        self.assertLessEqual(
            used_after,
            int((controller_after.get("budget") or {}).get(
                "max_model_calls", 8)),
            "Resume must still respect the original model-call budget")
        classification = self._classification(run_dir)
        self.assertTrue(classification.get("cases"))
        for row in classification["cases"].values():
            if row.get("classification") == "PASS":
                self.assertEqual(
                    row.get("locked_version"), row.get("final_version"), row)
            elif row.get("classification") == "NEED_HUMAN":
                self.assertTrue(
                    row.get("legal_version")
                    or any(item.get("case_id") == row.get("case_id")
                           for item in classification.get(
                               "excluded_cases") or []),
                    row)

    def test_react_stage_stop_resume_uses_current_round_and_budget(self):
        marker = (ROOT / "test_artifacts" / "offline"
                  / "governed_stop_react_test.json")
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.unlink(missing_ok=True)
        self.extra_cleanup.append(marker)
        env = _env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_OFFLINE_REVIEW_FAIL_UNTIL="999",
            UAT_TEST_GRACEFUL_ON_STAGE="react",
            UAT_TEST_GRACEFUL_REACT_ROUND="1",
            UAT_TASK_GRACEFUL_STOP_FILE=str(marker))
        output, run_dir = self._launch(env)
        self.assertIsNotNone(run_dir, output[-4000:])
        final = self._json(run_dir, "final_pipeline_status.json")
        self.assertEqual(final["pipeline_status"], "PAUSED_RESUMABLE")
        state_path = run_dir / "repair_loop" / "state.json"
        if state_path.is_file():
            state_before = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(state_before["rounds_authorized"], [1])
        controller_before = self._json(
            run_dir, "bank_v1/issue_controller.json")
        used_before = int(
            (controller_before.get("budget") or {}).get(
                "used_model_calls", 0))
        max_calls = int(
            (controller_before.get("budget") or {}).get(
                "max_model_calls", 8))
        self.assertGreater(used_before, 0)
        self.assertLessEqual(used_before, max_calls)
        marker.unlink(missing_ok=True)
        resumed, _same_dir = self._launch(
            _env(UAT_OFFLINE_REVIEW_FAIL="1",
                 UAT_OFFLINE_REVIEW_FAIL_UNTIL="999"),
            args=["--resume-run", run_dir.name])
        self.assertIn("Governed Repair Gate", resumed)
        self.assertNotIn("Selective Repair (Round 4)", resumed)
        final = self._json(run_dir, "final_pipeline_status.json")
        self.assertNotEqual(final["pipeline_status"], "PAUSED_RESUMABLE")
        state_after = self._json(run_dir, "repair_loop/state.json")
        self.assertEqual(state_after["rounds_authorized"][:1], [1])
        self.assertLessEqual(max(state_after["rounds_authorized"]), 3)
        controller_after = self._json(
            run_dir, "bank_v1/issue_controller.json")
        used_after = int(
            (controller_after.get("budget") or {}).get(
                "used_model_calls", 0))
        self.assertGreaterEqual(used_after, used_before)
        self.assertLessEqual(used_after, max_calls)
        governed_after = self._governed_rounds(run_dir)
        for round_row in (governed_after.get("rounds") or {}).values():
            for auth in (round_row.get("authorizations") or {}).values():
                self.assertEqual(str(auth.get("run_id") or ""),
                                 run_dir.name)
        classification = self._classification(run_dir)
        self.assertTrue(classification.get("cases"))
        self.assertEqual(
            classification.get("max_rounds"), 3)
        for row in classification["cases"].values():
            if row.get("classification") == "PASS":
                self.assertEqual(
                    row.get("locked_version"), row.get("final_version"), row)
            elif row.get("classification") == "NEED_HUMAN":
                self.assertTrue(
                    row.get("legal_version")
                    or any(item.get("case_id") == row.get("case_id")
                           for item in classification.get(
                               "excluded_cases") or []),
                    row)

    def test_codebuddy_backend_uses_same_three_round_contract(self):
        env = {
            key: value for key, value in os.environ.items()
            if not key.startswith(("UAT_OFFLINE_", "UAT_TEST_", "UAT_TASK_"))}
        env.update({
            "UAT_LLM_BACKEND": "codebuddy_cli",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_REAL_CODEBUDDY": "1",
            "UAT_OFFLINE_CODEBUDDY_FAKE_REACT": "1",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "4",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        output, run_dir = self._launch(env)
        self.assertIsNotNone(run_dir, output[-4000:])
        self.assertGreater(
            int(re.search(r"REAL_CODEBUDDY_CLI_CALLS (\d+)", output).group(1)),
            0, "CodeBuddy CLI contract was not exercised")
        for round_number in (1, 2, 3):
            self.assertIn(
                f"Selective Repair (Round {round_number})", output)
        self.assertNotIn("Selective Repair (Round 4)", output)
        governed = self._governed_rounds(run_dir)
        self.assertEqual(sorted(governed.get("rounds") or {}),
                         ["1", "2", "3"])
        for round_row in governed["rounds"].values():
            self.assertLessEqual(
                int(round_row.get("batch_size_config") or 0), 5)
            for auth in (round_row.get("authorizations") or {}).values():
                self.assertTrue(auth.get("authorization_id"))
                self.assertTrue(auth.get("allowed_fields"))
                self.assertNotEqual(auth.get("evidence_kind"),
                                    "NO_FORMAL_AC")
        classification = self._classification(run_dir)
        self.assertEqual(len(classification.get("cases") or {}), 12)
        for row in classification["cases"].values():
            self.assertEqual(row.get("classification"), "PASS", row)
        final_gate = self._json(run_dir, "final_pipeline_status.json")
        self.assertEqual(final_gate.get("pipeline_status"), "PASS")
        self.assertIs(final_gate.get("official_pass"), True)
        self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())

    def test_governed_round_checkpoint_failure_stops_without_fake_pass(self):
        output, run_dir = self._launch(_env(
            UAT_OFFLINE_REVIEW_FAIL="1",
            UAT_TEST_FAIL_GOVERNED_ROUND="1"))
        self.assertIsNotNone(run_dir, output[-4000:])
        final = self._json(run_dir, "final_pipeline_status.json")
        self.assertEqual(final["pipeline_status"], "EXECUTION_FAILED")
        self.assertIsNot(final.get("official_pass"), True)
        self.assertFalse(
            (run_dir / "repair_loop" / "governed_rounds.json").exists())
        repair_dir = run_dir / "repair_batches"
        self.assertFalse(
            repair_dir.exists() and any(repair_dir.glob("*_success.json")))


if __name__ == "__main__":
    unittest.main(verbosity=2)
