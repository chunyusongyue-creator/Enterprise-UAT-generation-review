# -*- coding: utf-8 -*-
"""End-to-end tests: AC sub-batch branch through the real generation node."""
from __future__ import annotations

import copy
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace

from audit_batch_capacity import make_requirements, to_objects
from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import build_uat_workflow
from src.models.requirement import Requirement
from test_ac_coverage_audit import CoverageLLM
from test_ac_subbatch_merge import _long_data


class _EmptyClient:
    timeout = 1


def _requirement_from_raw(raw: dict) -> Requirement:
    return Requirement(
        requirement_id=raw["requirement_id"],
        title=raw.get("title", ""),
        description=raw.get("description", ""),
        acceptance_criteria=list(raw.get("acceptance_criteria") or []),
        business_rules=list(raw.get("business_rules") or []),
    )


def _node(generator, run_id=""):
    graph = build_uat_workflow(
        generator, SimpleNamespace(client=_EmptyClient()), run_id=run_id,
        formal_run=False)
    return graph.nodes["batch_generate_test_cases"].bound.func


def _mixed_requirements():
    plan, long_req, acs = _long_data()
    short_raw = make_requirements(10)
    all_raw = short_raw + [{
        "requirement_id": "REQ-LONG", "title": "超长",
        "description": long_req.description,
        "acceptance_criteria": acs,
        "business_rules": list(long_req.business_rules),
    }]
    plan = plan_requirements({"requirements": all_raw})
    short_reqs = to_objects(short_raw)
    return plan, short_reqs, long_req


class AcMainPipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_root = Path("data") / "output" / "runs"

    def _run_id(self, suffix):
        run_id = f"__dsh_ac_main_test_{suffix}"
        shutil.rmtree(self.run_root / run_id, ignore_errors=True)
        return run_id

    def _cleanup(self, run_id):
        if run_id:
            shutil.rmtree(self.run_root / run_id, ignore_errors=True)

    def test_01_ten_short_plus_long_reaches_ac_branch(self):
        plan, shorts, long_req = _mixed_requirements()
        llm = CoverageLLM()
        gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
        result = _node(gen)({"requirements": shorts + [long_req]})
        self.assertFalse(result.get("error"))
        requirement_ids = {case.requirement_id
                           for case in result.get("test_cases", [])}
        self.assertEqual(len(requirement_ids), 11)
        self.assertEqual(len(result.get("test_cases", [])), 92)
        audits = result["generation_plan"]["ac_subbatch_coverage_audits"]
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["case_claimed_ac_count"], 60)
        self.assertEqual(audits[0]["structural_coverage_status"],
                         "READY_FOR_DOWNSTREAM_REVIEW")
        self.assertFalse(audits[0]["final_uat_pass"])
        ac_batches = [
            item for item in result.get("generation_batches", [])
            if str(item.get("status", "")).startswith("AC_SUBBATCH")]
        self.assertEqual(len(ac_batches), 1)
        self.assertEqual(ac_batches[0]["status"],
                         "AC_SUBBATCH_STRUCTURAL_READY")
        self.assertEqual(
            ac_batches[0]["ac_subbatch_coverage_status"],
            "READY_FOR_DOWNSTREAM_REVIEW")

    def test_02_long_requirement_auto_dispatches_three_batches(self):
        plan, req, _ = _long_data()
        llm = CoverageLLM()
        gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
        result = _node(gen)({"requirements": [req]})
        self.assertFalse(result.get("error"))
        self.assertEqual(len(result.get("test_cases", [])), 60)
        audit = result["generation_plan"]["ac_subbatch_coverage_audits"][0]
        self.assertEqual(audit["executed_ac_count"], 60)
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["unclaimed_ac_indices"], [])
        self.assertEqual(llm.calls, 3)
        self.assertFalse(audit["final_uat_pass"])

    def test_02b_missing_ac_cases_do_not_report_complete_generation(self):
        plan, req, _ = _long_data()
        llm = CoverageLLM(skip_original=set(range(56, 61)))
        gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
        result = _node(gen)({"requirements": [req]})
        self.assertFalse(result.get("error"))
        self.assertEqual(len(result.get("test_cases", [])), 55)
        generation_plan = result["generation_plan"]
        self.assertEqual(generation_plan["ac_unclaimed_ac_indices"],
                         [56, 57, 58, 59, 60])
        self.assertEqual(generation_plan["generation_output_status"],
                         "PARTIAL_CASES_WITH_AC_AUDIT_ISSUES")

    def test_03_second_subbatch_failure_then_checkpoint_resume(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("resume")
        try:
            first_llm = CoverageLLM(fail_call=2)
            first_gen = AITestCaseGenerator(
                BankV1GeneratorClient(first_llm, plan))
            first = _node(first_gen, run_id)({"requirements": [req]})
            self.assertFalse(first.get("error"))
            self.assertEqual(len(first.get("test_cases", [])), 33)
            self.assertEqual(len(first.get("generation_failures", [])), 1)
            first_audit = (
                first["generation_plan"]["ac_subbatch_coverage_audits"][0])
            self.assertTrue(first_audit["failed_batch_ac_indices"])
            self.assertEqual(
                first["generation_batches"][0]["status"],
                "AC_SUBBATCH_PARTIAL_FAILED")
            sidecar = (
                self.run_root / run_id / "bank_v1" / "ac_subbatches"
                / "batch_001_coverage.json")
            self.assertTrue(sidecar.exists())
            sidecar_data = __import__("json").loads(
                sidecar.read_text(encoding="utf-8"))
            self.assertEqual(sidecar_data["parent_requirement_id"],
                             "REQ-LONG")
            self.assertFalse(sidecar_data["final_uat_pass"])
            self.assertFalse(sidecar_data["reviewer_validator_verified"])
            self.assertTrue(sidecar_data["coverage_audit"][
                "failed_batch_ac_indices"])
            parent_checkpoint = (
                self.run_root / run_id / "generation_batches"
                / "batch_001_success.json")
            self.assertFalse(parent_checkpoint.exists())

            second_llm = CoverageLLM()
            second_gen = AITestCaseGenerator(
                BankV1GeneratorClient(second_llm, plan))
            second = _node(second_gen, run_id)({"requirements": [req]})
            self.assertFalse(second.get("error"))
            self.assertEqual(second_llm.calls, 1)
            self.assertEqual(len(second.get("test_cases", [])), 60)
            summary = second["generation_plan"]["ac_subbatch_summaries"][0]
            self.assertEqual(summary["actual_api_calls"], 1)
            self.assertEqual(summary["cached_batch_count"], 2)
            second_audit = (
                second["generation_plan"]["ac_subbatch_coverage_audits"][0])
            self.assertEqual(second_audit["case_claimed_ac_count"], 60)
            self.assertEqual(second_audit["structural_coverage_status"],
                             "READY_FOR_DOWNSTREAM_REVIEW")
            self.assertFalse(second_audit["final_uat_pass"])
        finally:
            self._cleanup(run_id)

    def test_04_invalid_ac_reference_stays_safe_after_conversion(self):
        from bank_uat.validation import _resolve_attribution
        plan, req, _ = _long_data()
        gen = AITestCaseGenerator(
            BankV1GeneratorClient(CoverageLLM(invalid_extra=True), plan))
        result = _node(gen)({"requirements": [req]})
        audit = result["generation_plan"]["ac_subbatch_coverage_audits"][0]
        self.assertEqual(audit["unresolved_reference_case_count"], 1)
        self.assertFalse(audit["final_uat_pass"])
        bad_cases = [case for case in result.get("test_cases", [])
                     if not str(case.ac_ref or "").strip()]
        self.assertTrue(bad_cases)
        self.assertEqual(
            _resolve_attribution(
                bad_cases[0].ac_ref,
                {"acceptance_criteria": req.acceptance_criteria}), [])

    def test_05_two_ordinary_requirements_keep_existing_checkpoint(self):
        raw = make_requirements(2)
        plan = plan_requirements({"requirements": raw})
        reqs = to_objects(raw)
        run_id = self._run_id("normal")
        try:
            first_llm = CoverageLLM()
            first_gen = AITestCaseGenerator(
                BankV1GeneratorClient(first_llm, plan))
            first = _node(first_gen, run_id)({"requirements": reqs})
            self.assertFalse(first.get("error"))
            self.assertEqual(first_llm.calls, 1)
            self.assertEqual(
                first["generation_plan"]["ac_subbatch_coverage_audits"], [])

            second_llm = CoverageLLM()
            second_gen = AITestCaseGenerator(
                BankV1GeneratorClient(second_llm, plan))
            second = _node(second_gen, run_id)({"requirements": reqs})
            self.assertFalse(second.get("error"))
            self.assertEqual(second_llm.calls, 0)
            self.assertEqual(
                second["generation_plan"]["ac_subbatch_coverage_audits"], [])
            self.assertTrue(
                second["generation_batches"][0]["status"]
                in {"SUCCESS", "RESUMED_SUCCESS"})
        finally:
            self._cleanup(run_id)

    def test_06_unassigned_402_are_preserved_not_counted_as_acs(self):
        plan, req, _ = _long_data()
        gen = AITestCaseGenerator(
            BankV1GeneratorClient(CoverageLLM(), plan))
        result = _node(gen)({"requirements": [req]})
        audit = result["generation_plan"]["ac_subbatch_coverage_audits"][0]
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["planner_unassigned_scenario_count"], 402)
        self.assertFalse(audit["planner_unassigned_scenarios_consumed"])
        self.assertFalse(audit["unassigned_scenarios"]["consumed"])
        self.assertFalse(audit["unassigned_scenarios"]["included_in_ac_batches"])

    def test_07_ac_full_gap_does_not_become_parent_full_gap(self):
        plan, req, _ = _long_data()
        gen = AITestCaseGenerator(
            BankV1GeneratorClient(CoverageLLM(no_cases_full_gaps=True), plan))
        result = _node(gen)({"requirements": [req]})
        audit = result["generation_plan"]["ac_subbatch_coverage_audits"][0]
        self.assertEqual(audit["full_gap_count"], 3)
        self.assertEqual(audit["parent_confirmed_full_gap_count"], 0)
        self.assertEqual(audit["case_claimed_ac_count"], 0)
        self.assertEqual(audit["structural_coverage_status"],
                         "NO_CASE_CLAIMS")
        self.assertFalse(audit["final_uat_pass"])
        gaps = result["generation_plan"]["requirement_gaps"]
        self.assertEqual(len(gaps), 3)
        self.assertTrue(all(g.get("scope_basis") == "AC_SUBBATCH"
                            for g in gaps))
        self.assertTrue(all(g.get("parent_scope_verified") is False
                            for g in gaps))

    def test_08_generic_generation_error_does_not_trigger_ac_branch(self):
        raw = make_requirements(1)
        plan = plan_requirements({"requirements": raw})
        req = to_objects(raw)[0]

        class GenericFailLLM:
            timeout = 1

            def generate_structured(self, prompt, schema):
                raise RuntimeError("SCHEMA_OUTPUT: invalid data shape")

        gen = AITestCaseGenerator(
            BankV1GeneratorClient(GenericFailLLM(), plan))
        result = _node(gen)({"requirements": [req]})
        self.assertTrue(result.get("generation_failures"))
        self.assertEqual(
            result["generation_plan"]["ac_subbatch_coverage_audits"], [])
        self.assertFalse(any(
            str(item.get("status", "")).startswith("AC_SUBBATCH")
            for item in result.get("generation_batches", [])))

    def test_09_partial_ac_coverage_keeps_cases_but_warns(self):
        plan, req, _ = _long_data()
        missing = {5, 30, 45, 55, 60}
        gen = AITestCaseGenerator(
            BankV1GeneratorClient(
                CoverageLLM(skip_original=missing), plan))
        result = _node(gen)({"requirements": [req]})
        self.assertFalse(result.get("generation_failures"))
        audit = result["generation_plan"]["ac_subbatch_coverage_audits"][0]
        self.assertEqual(audit["unclaimed_ac_indices"], sorted(missing))
        self.assertEqual(audit["case_claimed_ac_count"], 55)
        self.assertEqual(audit["structural_coverage_status"],
                         "PARTIAL_CASE_CLAIMS")
        self.assertEqual(len(result.get("test_cases", [])), 55)
        ac_batch = next(
            item for item in result.get("generation_batches", [])
            if str(item.get("status", "")).startswith("AC_SUBBATCH"))
        self.assertEqual(ac_batch["status"],
                         "AC_SUBBATCH_COMPLETED_WITH_WARNINGS")
        self.assertIn("AC_CASE_COVERAGE_INCOMPLETE",
                      result["generation_plan"]
                      ["ac_subbatch_coverage_warnings"][0]["code"])
        self.assertFalse(audit["final_uat_pass"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
