# -*- coding: utf-8 -*-
"""End-to-end tests: zero-Case AC sub-batch Full Gap routing/finalize."""
from __future__ import annotations

import json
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


def _reviewer(passed=True):
    return SimpleNamespace(
        client=_EmptyClient(),
        review=lambda **kwargs: {
            "passed": bool(passed),
            "uncovered_requirement_ids": [],
            "issues": [],
            "summary": "fake reviewer",
        },
    )


def _graph(generator, run_id="", reviewer=None):
    return build_uat_workflow(
        generator, reviewer or _reviewer(), run_id=run_id,
        formal_run=False)


class AcZeroCaseRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_root = Path("data") / "output" / "runs"

    def _run_id(self, suffix):
        run_id = f"__dsh_zero_case_{suffix}"
        shutil.rmtree(self.run_root / run_id, ignore_errors=True)
        return run_id

    def _cleanup(self, run_id):
        if run_id:
            shutil.rmtree(self.run_root / run_id, ignore_errors=True)

    def test_01_all_full_gaps_route_to_finalize(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("all_full")
        try:
            gen = AITestCaseGenerator(
                BankV1GeneratorClient(
                    CoverageLLM(no_cases_full_gaps=True), plan))
            result = _graph(gen, run_id).invoke(
                {"requirements": [req]})
            self.assertEqual(result.get("test_cases"), [])
            self.assertEqual(len(result.get("requirement_gaps", [])), 3)
            self.assertEqual(result.get("final_status"),
                             "COMPLETED_WITH_GAPS")
            self.assertFalse(result.get("passed"))
            self.assertEqual(result["generation_plan"][
                "generation_output_status"],
                "ALL_AC_SUBBATCHES_BLOCKED")
            self.assertEqual(result["generation_plan"][
                "ac_subbatch_blocked_requirement_ids"], ["REQ-LONG"])
            self.assertEqual(result["generation_plan"][
                "ac_subbatch_coverage_audits"][0]["parent_confirmed_full_gap_count"],
                0)
            issues = result["review_result"]["issues"]
            self.assertEqual(len(issues), 3)
            for issue in issues:
                self.assertEqual(issue["scope_basis"], "AC_SUBBATCH")
                self.assertFalse(issue["parent_scope_verified"])
                self.assertTrue(issue["original_ac_indices"])
                self.assertEqual(issue["gap_scope"], "Full")
            gaps = result["requirement_gaps"]
            self.assertEqual(
                sorted(tuple(gap["original_ac_indices"]) for gap in gaps),
                [(1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
                  16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27),
                 (28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40,
                  41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53,
                  54),
                 (55, 56, 57, 58, 59, 60)])
        finally:
            self._cleanup(run_id)

    def test_02_technical_failure_and_full_gaps_are_distinguished(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("technical")
        try:
            gen = AITestCaseGenerator(
                BankV1GeneratorClient(
                    CoverageLLM(
                        no_cases_full_gaps=True, fail_call=2), plan))
            result = _graph(gen, run_id).invoke(
                {"requirements": [req]})
            self.assertEqual(len(result.get("generation_failures", [])), 1)
            self.assertEqual(len(result.get("requirement_gaps", [])), 2)
            self.assertEqual(result["generation_plan"][
                "generation_output_status"],
                "TECHNICAL_FAILURES_WITH_AC_SUBBATCH_GAPS")
            self.assertEqual(result.get("final_status"),
                             "COMPLETED_WITH_GAPS")
            self.assertFalse(result.get("passed"))
            issues = result["review_result"]["issues"]
            self.assertTrue(any(issue.get("issue_type") == "Other"
                                for issue in issues))
            self.assertTrue(any(issue.get("scope_basis") == "AC_SUBBATCH"
                                for issue in issues))
            self.assertEqual(
                sum(issue.get("scope_basis") == "AC_SUBBATCH"
                    for issue in issues), 2)
        finally:
            self._cleanup(run_id)

    def test_03_zero_case_zero_gap_is_not_inferred_as_full(self):
        plan, req, _ = _long_data()

        class EmptyGenerator(AITestCaseGenerator):
            def generate(self, requirements, document_requirements=None,
                         review_feedback=None):
                self.last_requirement_gaps = []
                return []

        gen = EmptyGenerator(
            BankV1GeneratorClient(CoverageLLM(), plan))
        result = _graph(gen).invoke({"requirements": [req]})
        self.assertFalse(result.get("passed"))
        self.assertEqual(result.get("test_cases"), [])
        self.assertEqual(result.get("requirement_gaps"), [])
        self.assertEqual(result["generation_plan"][
            "generation_output_status"],
            "NO_CASE_NO_VALID_GAP_REQUIRES_MANUAL_REVIEW")
        self.assertNotEqual(result.get("final_status"), "COMPLETED_WITH_GAPS")

    def test_04_checkpoint_resumed_full_gaps_still_finalize(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("checkpoint")
        try:
            first = _graph(
                AITestCaseGenerator(
                    BankV1GeneratorClient(
                        CoverageLLM(no_cases_full_gaps=True), plan)),
                run_id).invoke({"requirements": [req]})
            self.assertEqual(len(first.get("requirement_gaps", [])), 3)
            second = _graph(
                AITestCaseGenerator(
                    BankV1GeneratorClient(
                        CoverageLLM(no_cases_full_gaps=True), plan)),
                run_id).invoke({"requirements": [req]})
            self.assertEqual(len(second.get("requirement_gaps", [])), 3)
            self.assertEqual(second.get("final_status"),
                             "COMPLETED_WITH_GAPS")
            self.assertFalse(second.get("passed"))
            summary = second["generation_plan"]["ac_subbatch_summaries"][0]
            self.assertEqual(summary["cached_batch_count"], 3)
            self.assertEqual(summary["actual_api_calls"], 0)
            self.assertEqual(len(second["review_result"]["issues"]), 3)
        finally:
            self._cleanup(run_id)

    def test_05_partial_cases_plus_full_gaps_keep_cases(self):
        plan, req, acs = _long_data()

        class PartialFullLLM(CoverageLLM):
            def generate_structured(self, prompt, schema):
                self.calls += 1
                targets = self._targets(prompt)
                cases = []
                gaps = []
                for item in targets:
                    requirement_id = str(
                        item.get("requirement_id") or "")
                    acs_local = list(
                        item.get("acceptance_criteria") or [])
                    if self.calls == 1:
                        from test_ac_subbatch_merge import _case
                        for local in range(1, len(acs_local) + 1):
                            case = _case(f"AC{local}")
                            case["requirement_id"] = requirement_id
                            cases.append(case)
                    else:
                        gaps.append({
                            "requirement_id": requirement_id,
                            "gap_scope": "Full",
                            "reason": "子批阻断",
                            "missing_information": ["规则"],
                        })
                return {"test_cases": cases, "requirement_gaps": gaps}

            def _targets(self, prompt):
                from src.graph.uat_workflow import _prompt_json_after_marker
                return _prompt_json_after_marker(
                    prompt, "TARGET_REQUIREMENTS") or []

        gen = AITestCaseGenerator(
            BankV1GeneratorClient(PartialFullLLM(), plan))
        result = _graph(gen).invoke({"requirements": [req]})
        self.assertFalse(result.get("error"))
        self.assertTrue(result.get("test_cases"))
        self.assertEqual(len(result.get("requirement_gaps", [])), 2)
        self.assertEqual(result["generation_plan"][
            "generation_output_status"],
            "PARTIAL_CASES_WITH_AC_SUBBATCH_BLOCKED_GAPS")
        self.assertTrue(all(
            gap.get("scope_basis") == "AC_SUBBATCH"
            for gap in result["requirement_gaps"]))

    def test_06_ten_short_plus_blocked_long_keeps_short_cases(self):
        from audit_batch_capacity import make_requirements, to_objects

        plan, long_req, acs = _long_data()
        shorts = to_objects(make_requirements(10))
        raw = make_requirements(10) + [{
            "requirement_id": "REQ-LONG", "title": "超长",
            "description": long_req.description,
            "acceptance_criteria": acs,
            "business_rules": list(long_req.business_rules)}]
        plan = plan_requirements({"requirements": raw})

        class MixedLLM(CoverageLLM):
            def generate_structured(self, prompt, schema):
                self.calls += 1
                from src.graph.uat_workflow import _prompt_json_after_marker
                targets = _prompt_json_after_marker(
                    prompt, "TARGET_REQUIREMENTS") or []
                cases = []
                gaps = []
                for item in targets:
                    requirement_id = str(
                        item.get("requirement_id") or "")
                    local_acs = list(
                        item.get("acceptance_criteria") or [])
                    if requirement_id == "REQ-LONG":
                        gaps.append({
                            "requirement_id": requirement_id,
                            "gap_scope": "Full",
                            "reason": "子批阻断",
                            "missing_information": ["规则"],
                        })
                    else:
                        from test_ac_subbatch_merge import _case
                        for local in range(1, len(local_acs) + 1):
                            case = _case(f"AC{local}")
                            case["requirement_id"] = requirement_id
                            cases.append(case)
                return {"test_cases": cases, "requirement_gaps": gaps}

        gen = AITestCaseGenerator(
            BankV1GeneratorClient(MixedLLM(), plan))
        result = _graph(gen).invoke({"requirements": shorts + [long_req]})
        self.assertFalse(result.get("error"))
        self.assertTrue(result.get("test_cases"))
        self.assertEqual(len(result.get("requirement_gaps", [])), 3)
        self.assertEqual(len({case.requirement_id
                              for case in result["test_cases"]}), 10)
        self.assertEqual(result["generation_plan"][
            "generation_output_status"],
            "PARTIAL_CASES_WITH_AC_SUBBATCH_BLOCKED_GAPS")

    def test_07_normal_requirement_full_gap_route_unchanged(self):
        raw = make_requirements(1)
        plan = plan_requirements({"requirements": raw})
        req = to_objects(raw)[0]

        class NormalFullLLM:
            timeout = 1

            def __init__(self):
                self.calls = 0

            def generate_structured(self, prompt, schema):
                self.calls += 1
                return {
                    "test_cases": [],
                    "requirement_gaps": [{
                        "requirement_id": req.requirement_id,
                        "gap_scope": "Full",
                        "reason": "父级业务阻断",
                        "missing_information": ["父级规则"],
                    }],
                }

        gen = AITestCaseGenerator(
            BankV1GeneratorClient(NormalFullLLM(), plan))
        result = _graph(gen).invoke({"requirements": [req]})
        self.assertEqual(result.get("final_status"),
                         "COMPLETED_WITH_GAPS")
        self.assertFalse(result.get("passed"))
        self.assertEqual(len(result.get("requirement_gaps", [])), 1)
        issue = result["review_result"]["issues"][0]
        self.assertNotEqual(issue.get("scope_basis"), "AC_SUBBATCH")
        self.assertIn("Full Requirement Gap", issue["description"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
