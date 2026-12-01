# -*- coding: utf-8 -*-
"""Offline tests: structural global AC coverage audit for one Requirement."""
from __future__ import annotations

import copy
import re
import shutil
import unittest
from pathlib import Path

from bank_uat.integration import BankV1GeneratorClient
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    _audit_parent_requirement_ac_coverage,
    _dispatch_requirement_ac_sub_batches,
    _merge_ac_subbatch_raw_cases,
    _merge_ac_subbatch_requirement_gaps,
    _prompt_json_after_marker,
)
from test_ac_subbatch_merge import _case, _long_data


LONG_ID = "REQ-LONG"


def _original_index(text: str) -> int:
    match = re.match(r"\s*(\d+)\.", str(text))
    return int(match.group(1)) if match else 0


def _gap(reason="缺少规则", missing=None, scope="Partial", **extra):
    data = {
        "requirement_id": LONG_ID,
        "gap_scope": scope,
        "reason": reason,
        "missing_information": missing or ["规则"],
    }
    data.update(extra)
    return data


class CoverageLLM:
    timeout = 1

    def __init__(
        self,
        *,
        skip_original=(),
        multi_case=False,
        invalid_extra=False,
        no_cases_full_gaps=False,
        gaps_by_call=None,
        fail_call=None,
        test_case_id="",
        model=None,
    ):
        self.calls = 0
        self.skip_original = set(skip_original)
        self.multi_case = multi_case
        self.invalid_extra = invalid_extra
        self.no_cases_full_gaps = no_cases_full_gaps
        self.gaps_by_call = gaps_by_call
        self.fail_call = fail_call
        self.test_case_id = test_case_id
        if model is not None:
            self.model = model

    def generate_structured(self, prompt, schema):
        self.calls += 1
        if self.fail_call is not None and self.calls == self.fail_call:
            raise RuntimeError("fake coverage sub-batch failure")
        cases = []
        gaps = []
        for item in _prompt_json_after_marker(
                prompt, "TARGET_REQUIREMENTS") or []:
            requirement_id = str(item.get("requirement_id") or "")
            acs = list(item.get("acceptance_criteria") or [])
            originals = [_original_index(text) for text in acs]
            if self.no_cases_full_gaps:
                gaps.append(_gap(
                    "子批全量缺口", ["子批规则"], scope="Full",
                    requirement_id=requirement_id))
                continue
            if self.multi_case and acs:
                case = _case(
                    "、".join(f"AC{local}"
                              for local in range(1, len(acs) + 1)),
                    self.test_case_id)
                case["requirement_id"] = requirement_id
                cases.append(case)
            else:
                for local, original in enumerate(originals, start=1):
                    if original in self.skip_original:
                        continue
                    case = _case(f"AC{local}", self.test_case_id)
                    case["requirement_id"] = requirement_id
                    cases.append(case)
            if self.gaps_by_call is not None:
                index = min(self.calls - 1, len(self.gaps_by_call) - 1)
                for gap in self.gaps_by_call[index]:
                    value = copy.deepcopy(gap)
                    value["requirement_id"] = requirement_id
                    gaps.append(value)
        if self.invalid_extra and self.calls == 1:
            cases.append(_case("AC99"))
        return {"test_cases": cases, "requirement_gaps": gaps}


def _gen(plan, llm):
    return AITestCaseGenerator(BankV1GeneratorClient(llm, plan))


def _dispatch_and_merge(plan, requirement, llm, **dispatch_kwargs):
    dispatch = _dispatch_requirement_ac_sub_batches(
        _gen(plan, llm), requirement,
        parent_batch_id="COVERAGE-DISPATCH",
        all_document_requirements=[requirement],
        **dispatch_kwargs)
    raw = _merge_ac_subbatch_raw_cases(requirement, dispatch)
    gaps = _merge_ac_subbatch_requirement_gaps(requirement, dispatch)
    return dispatch, raw, gaps


class AcCoverageAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(__file__).parent / ".ac_coverage_test"
        shutil.rmtree(cls.tmp, ignore_errors=True)
        cls.plan, cls.requirement, cls.acs = _long_data()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_all_60_ac_claims_are_ready_but_not_final_pass(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM())
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["total_original_acs"], 60)
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["unclaimed_ac_indices"], [])
        self.assertEqual(audit["candidate_case_coverage_rate"], 1.0)
        self.assertEqual(audit["valid_candidate_case_count"], 60)
        self.assertEqual(audit["structural_coverage_status"],
                         "READY_FOR_DOWNSTREAM_REVIEW")
        self.assertIsNone(audit["reviewer_verified_coverage_rate"])
        self.assertFalse(audit["reviewer_validator_verified"])
        self.assertFalse(audit["final_uat_pass"])
        self.assertFalse(any(
            item["ac_verified_pass"] for item in audit["ac_records"]))

    def test_02_missing_five_acs_are_listed_exactly(self):
        missing = {5, 30, 45, 55, 60}
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement,
            CoverageLLM(skip_original=missing))
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["unclaimed_ac_indices"], sorted(missing))
        self.assertEqual(audit["case_claimed_ac_count"], 55)
        self.assertEqual(audit["candidate_case_coverage_rate"], 0.9167)
        self.assertEqual(audit["structural_coverage_status"],
                         "PARTIAL_CASE_CLAIMS")
        for index in missing:
            record = audit["ac_records"][index - 1]
            self.assertEqual(record["coverage_status"], "UNCOVERED")
            self.assertEqual(record["valid_candidate_case_count"], 0)

    def test_03_failed_second_sub_batch_marks_its_acs_incomplete(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM(fail_call=2))
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        failed_scope = next(
            batch["original_ac_indices"]
            for batch in dispatch["sub_batches"]
            if batch["state"] == "FAILED")
        self.assertEqual(audit["failed_batch_ac_indices"], failed_scope)
        self.assertEqual(audit["structural_coverage_status"],
                         "INCOMPLETE_SUBBATCH_EXECUTION")
        for index in failed_scope:
            self.assertEqual(audit["ac_records"][index - 1]["coverage_status"],
                             "SUBBATCH_FAILED")
        self.assertFalse(audit["final_uat_pass"])

    def test_04_invalid_ac_reference_never_counts_as_coverage(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement,
            CoverageLLM(invalid_extra=True))
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["unresolved_reference_case_count"], 1)
        unresolved = audit["unresolved_reference_cases"][0]
        self.assertIn("COVERAGE_NOT_ELIGIBLE",
                      unresolved["reasons"])
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["valid_candidate_case_count"], 60)
        self.assertFalse(audit["final_uat_pass"])

    def test_05_multi_ac_case_is_verified_ac_by_ac(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM(multi_case=True))
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["valid_candidate_case_count"], 3)
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["candidate_case_coverage_rate"], 1.0)
        for record in audit["ac_records"]:
            self.assertEqual(record["valid_candidate_case_count"], 1)
            self.assertTrue(record["case_claim_present"])
        self.assertEqual(audit["structural_coverage_status"],
                         "READY_FOR_DOWNSTREAM_REVIEW")

    def test_06_full_gap_is_subbatch_scoped_not_parent_coverage(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement,
            CoverageLLM(no_cases_full_gaps=True))
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["case_claimed_ac_count"], 0)
        self.assertEqual(audit["gap_linked_ac_count"], 0)
        self.assertEqual(audit["unattributed_gap_count"], 3)
        self.assertEqual(audit["full_gap_count"], 3)
        self.assertEqual(audit["parent_confirmed_full_gap_count"], 0)
        self.assertEqual(audit["structural_coverage_status"],
                         "NO_CASE_CLAIMS")
        self.assertFalse(audit["final_uat_pass"])

    def test_07_gap_without_ac_reference_is_not_guessed(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement,
            CoverageLLM(gaps_by_call=[[_gap("未归属规则", ["规则A"])]]))
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["gap_linked_ac_count"], 0)
        self.assertEqual(audit["unattributed_gap_count"], 3)
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["structural_coverage_status"],
                         "READY_FOR_DOWNSTREAM_REVIEW")
        self.assertFalse(audit["final_uat_pass"])

    def test_08_checkpoint_hits_do_not_double_count_cases(self):
        first_dispatch, first_raw, first_gaps = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM(),
            checkpoint_dir=self.tmp)
        first_audit = _audit_parent_requirement_ac_coverage(
            self.requirement, first_dispatch, first_raw, first_gaps)
        second_dispatch, second_raw, second_gaps = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM(),
            checkpoint_dir=self.tmp)
        second_audit = _audit_parent_requirement_ac_coverage(
            self.requirement, second_dispatch, second_raw, second_gaps)
        self.assertEqual(second_dispatch["cached_batch_count"], 3)
        self.assertEqual(second_dispatch["total_api_calls"], 0)
        self.assertEqual(first_audit["case_claimed_ac_count"], 60)
        self.assertEqual(second_audit["case_claimed_ac_count"], 60)
        self.assertEqual(second_audit["valid_candidate_case_count"],
                         first_audit["valid_candidate_case_count"])
        self.assertFalse(second_audit["final_uat_pass"])

    def test_09_duplicate_batch_id_does_not_create_duplicate_coverage(self):
        dispatch, _, _ = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM())
        duplicated = copy.deepcopy(dispatch)
        duplicated["sub_batches"].append(
            copy.deepcopy(duplicated["sub_batches"][0]))
        raw = _merge_ac_subbatch_raw_cases(self.requirement, duplicated)
        gaps = _merge_ac_subbatch_requirement_gaps(self.requirement, duplicated)
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, duplicated, raw, gaps)
        self.assertIn("REQ-LONG::AC_BATCH_001",
                      audit["duplicate_batch_ids"])
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["valid_candidate_case_count"], 60)
        self.assertEqual(audit["candidate_case_coverage_rate"], 1.0)
        self.assertFalse(audit["final_uat_pass"])

    def test_10_unassigned_402_does_not_change_ac_counts(self):
        gen = _gen(self.plan, CoverageLLM())
        dispatch = _dispatch_requirement_ac_sub_batches(
            gen, self.requirement, parent_batch_id="COVERAGE-UNASSIGNED",
            all_document_requirements=[self.requirement],
            planner_kwargs={
                "unassigned_scenario_ids": ["U1"],
                "unassigned_scenario_count": 402,
            })
        raw = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        gaps = _merge_ac_subbatch_requirement_gaps(self.requirement, dispatch)
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        self.assertEqual(audit["case_claimed_ac_count"], 60)
        self.assertEqual(audit["planner_unassigned_scenario_count"], 402)
        self.assertFalse(audit["planner_unassigned_scenarios_consumed"])
        self.assertFalse(audit["unassigned_scenarios"]["consumed"])
        self.assertFalse(audit["unassigned_scenarios"]["included_in_ac_batches"])

    def test_11_inputs_are_immutable(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement, CoverageLLM())
        dispatch_before = copy.deepcopy(dispatch)
        raw_before = copy.deepcopy(raw)
        gaps_before = copy.deepcopy(gaps)
        acs_before = list(self.requirement.acceptance_criteria)
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        audit["ac_records"][0]["original_ac_text"] = "changed"
        self.assertEqual(dispatch, dispatch_before)
        self.assertEqual(raw, raw_before)
        self.assertEqual(gaps, gaps_before)
        self.assertEqual(self.requirement.acceptance_criteria, acs_before)

    def test_12_gap_link_is_recorded_but_is_not_case_coverage(self):
        dispatch, raw, gaps = _dispatch_and_merge(
            self.plan, self.requirement,
            CoverageLLM(
                skip_original={1},
                gaps_by_call=[[_gap("限额缺失", ["限额规则"])]]))
        dispatch = copy.deepcopy(dispatch)
        dispatch["sub_batches"][0]["requirement_gaps"][0]["ac_ref"] = "AC1"
        gaps = _merge_ac_subbatch_requirement_gaps(self.requirement, dispatch)
        audit = _audit_parent_requirement_ac_coverage(
            self.requirement, dispatch, raw, gaps)
        ac1 = audit["ac_records"][0]
        self.assertTrue(ac1["gap_recorded"])
        self.assertFalse(ac1["case_claim_present"])
        self.assertEqual(ac1["coverage_status"], "GAP_RECORDED_UNVERIFIED")
        self.assertEqual(audit["case_claimed_ac_count"], 59)
        self.assertFalse(audit["final_uat_pass"])

    def test_13_only_invalid_case_is_attribution_unresolved(self):
        from src.models.requirement import Requirement
        from bank_uat.planner import plan_requirements

        acs = ["1. Given 条件，then 返回状态。"]
        raw_req = {"requirements": [{
            "requirement_id": "REQ-UNRESOLVED", "title": "短需求",
            "description": "短背景", "acceptance_criteria": acs,
        }]}
        plan = plan_requirements(raw_req)
        req = Requirement(
            requirement_id="REQ-UNRESOLVED", title="短需求",
            description="短背景", acceptance_criteria=acs)

        class InvalidOnlyLLM:
            timeout = 1

            def __init__(self):
                self.calls = 0

            def generate_structured(self, prompt, schema):
                self.calls += 1
                return {"test_cases": [{
                    "requirement_id": "REQ-UNRESOLVED",
                    "scenario": "场景", "preconditions": [],
                    "test_data": {}, "test_steps": [],
                    "expected_result": "ok", "test_type": "Positive",
                    "priority": "P1", "ac_ref": "AC99",
                    "ac_reason": "bad",
                }], "requirement_gaps": []}

        llm = InvalidOnlyLLM()
        gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
        dispatch = _dispatch_requirement_ac_sub_batches(
            gen, req, parent_batch_id="COVERAGE-UNRESOLVED",
            all_document_requirements=[req])
        raw = _merge_ac_subbatch_raw_cases(req, dispatch)
        gaps = _merge_ac_subbatch_requirement_gaps(req, dispatch)
        audit = _audit_parent_requirement_ac_coverage(req, dispatch, raw, gaps)
        self.assertEqual(audit["unresolved_reference_case_count"], 1)
        self.assertEqual(audit["attribution_unresolved_ac_indices"], [1])
        self.assertEqual(audit["ac_records"][0]["coverage_status"],
                         "ATTRIBUTION_UNRESOLVED")
        self.assertEqual(audit["case_claimed_ac_count"], 0)
        self.assertFalse(audit["final_uat_pass"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
