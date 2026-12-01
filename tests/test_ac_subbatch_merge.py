# -*- coding: utf-8 -*-
"""Offline tests: deterministic merge of AC sub-batch Raw Cases."""
from __future__ import annotations

import copy
import unittest

from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    _dispatch_requirement_ac_sub_batches,
    _merge_ac_subbatch_raw_cases,
    _prompt_json_after_marker,
)
from src.models.requirement import Requirement


LONG_ID = "REQ-LONG"


def _long_data():
    description = " ".join(
        f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志。"
        for i in range(400))
    acs = [f"{i}. Given 条件 {i}，when 提交，then 系统必须返回状态 {i}。"
           for i in range(1, 61)]
    plan = plan_requirements({"requirements": [{
        "requirement_id": LONG_ID, "title": "超长",
        "description": description, "acceptance_criteria": acs,
        "business_rules": [description[:500]],
    }]})
    requirement = Requirement(
        requirement_id=LONG_ID, title="超长", description=description,
        acceptance_criteria=acs, business_rules=[description[:500]])
    return plan, requirement, acs


def _case(ac_ref, test_case_id="", **extra):
    data = {
        "requirement_id": LONG_ID,
        "scenario": "场景",
        "preconditions": ["前置"],
        "test_data": {"amount": "100"},
        "test_steps": ["1. submit"],
        "expected_result": "accepted",
        "test_type": "Positive",
        "priority": "P1",
        "ac_ref": ac_ref,
        "ac_reason": "reason",
    }
    if test_case_id:
        data["test_case_id"] = test_case_id
    data.update(extra)
    return data


class FakeLLM:
    timeout = 1

    def __init__(self, fail_call=None, test_case_id=""):
        self.calls = 0
        self.fail_call = fail_call
        self.test_case_id = test_case_id

    def generate_structured(self, prompt, schema):
        self.calls += 1
        if self.fail_call is not None and self.calls == self.fail_call:
            raise RuntimeError("fake merge sub-batch failure")
        target = _prompt_json_after_marker(
            prompt, "TARGET_REQUIREMENTS") or []
        cases = []
        for item in target:
            requirement_id = str(item.get("requirement_id") or "")
            for local in range(1, len(item.get("acceptance_criteria") or []) + 1):
                case = _case(f"AC{local}", self.test_case_id)
                case["requirement_id"] = requirement_id
                cases.append(case)
        return {"test_cases": cases, "requirement_gaps": []}


def _dispatch(plan, requirement, llm, parent="DISPATCH"):
    gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
    return _dispatch_requirement_ac_sub_batches(
        gen, requirement, parent_batch_id=parent,
        all_document_requirements=[requirement])


class AcSubBatchMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.requirement, cls.acs = _long_data()

    def test_01_all_three_batches_merge_without_loss(self):
        dispatch = _dispatch(self.plan, self.requirement, FakeLLM())
        before_dispatch = copy.deepcopy(dispatch)
        before_acs = list(self.requirement.acceptance_criteria)
        merged = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "SUCCESS")
        self.assertEqual(len(merged["merged_raw_cases"]), 60)
        self.assertEqual(len(merged["case_sources"]), 60)
        self.assertEqual(merged["missing_ac_indices"], [])
        self.assertEqual(merged["final_generation_pass"], False)
        self.assertEqual(merged["ac_coverage_claimed"], False)
        self.assertEqual(merged["intermediate_data"], True)
        self.assertEqual(merged["batch_sources"][0]["state"], "SUCCESS")
        self.assertEqual(
            sum(item["merged_case_count"]
                for item in merged["batch_sources"]), 60)
        self.assertTrue(all(
            case["requirement_id"] == LONG_ID
            for case in merged["merged_raw_cases"]))
        self.assertEqual(
            len({source["source_batch_id"]
                 for source in merged["case_sources"]}), 3)
        self.assertEqual(
            [case["merge_sequence"]
             for case in merged["merged_raw_cases"]], list(range(60)))
        self.assertEqual(dispatch, before_dispatch)
        self.assertEqual(self.requirement.acceptance_criteria, before_acs)

    def test_02_failed_second_batch_merges_only_successes(self):
        dispatch = _dispatch(self.plan, self.requirement,
                             FakeLLM(fail_call=2))
        merged = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(len(merged["failed_batches"]), 1)
        self.assertEqual(merged["failed_batches"][0]["batch_id"],
                         "REQ-LONG::AC_BATCH_002")
        self.assertEqual(len(merged["successful_batch_ids"]), 2)
        self.assertTrue(merged["missing_ac_indices"])
        self.assertFalse(merged["final_generation_pass"])
        self.assertFalse(merged["ac_coverage_claimed"])
        merged_batch_ids = {source["source_batch_id"]
                            for source in merged["case_sources"]}
        self.assertIn("REQ-LONG::AC_BATCH_001", merged_batch_ids)
        self.assertIn("REQ-LONG::AC_BATCH_003", merged_batch_ids)
        self.assertNotIn("REQ-LONG::AC_BATCH_002", merged_batch_ids)

    def test_03_invalid_ac_reference_is_retained_and_safe(self):
        class BadRefLLM(FakeLLM):
            def generate_structured(self, prompt, schema):
                result = super().generate_structured(prompt, schema)
                if self.calls == 1:
                    result["test_cases"].append(_case("AC99"))
                return result

        dispatch = _dispatch(self.plan, self.requirement, BadRefLLM())
        merged = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["ineligible_case_count"], 1)
        bad = [case for case in merged["merged_raw_cases"]
               if case.get("original_ac_ref") == "AC99"]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["ac_ref"], "")
        self.assertFalse(bad[0]["coverage_eligible"])
        self.assertFalse(bad[0]["safe_for_ac_attribution"])
        self.assertTrue(bad[0]["ac_reference_audit"]["invalid_references"])
        self.assertNotIn(99, merged["case_ac_reference_indices"])

    def test_04_same_temporary_case_id_does_not_overwrite(self):
        dispatch = _dispatch(self.plan, self.requirement,
                             FakeLLM(test_case_id="TMP-1"))
        merged = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "SUCCESS")
        self.assertEqual(len(merged["merged_raw_cases"]), 60)
        self.assertEqual(
            {case["test_case_id"] for case in merged["merged_raw_cases"]},
            {"TMP-1"})
        self.assertEqual(len({source["source_batch_id"]
                              for source in merged["case_sources"]}), 3)
        self.assertEqual(len({(source["source_batch_id"],
                               source["source_case_index"])
                              for source in merged["case_sources"]}), 60)
        self.assertEqual(len({case["merge_sequence"]
                              for case in merged["merged_raw_cases"]}), 60)

    def test_05_duplicate_batch_identity_is_detected_not_merged_twice(self):
        dispatch = _dispatch(self.plan, self.requirement, FakeLLM())
        duplicated = copy.deepcopy(dispatch)
        duplicated["sub_batches"].append(
            copy.deepcopy(duplicated["sub_batches"][0]))
        before = copy.deepcopy(duplicated)
        merged = _merge_ac_subbatch_raw_cases(
            self.requirement, duplicated)
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["duplicate_batch_ids"],
                         ["REQ-LONG::AC_BATCH_001"])
        self.assertEqual(len(merged["merged_raw_cases"]), 60)
        self.assertEqual(len(merged["duplicate_batches"]), 1)
        self.assertEqual(len(merged["duplicate_batches"][0]["raw_cases"]), 27)
        self.assertEqual(duplicated, before)

    def test_06_inputs_are_immutable(self):
        dispatch = _dispatch(self.plan, self.requirement, FakeLLM())
        dispatch_before = copy.deepcopy(dispatch)
        acs_before = list(self.requirement.acceptance_criteria)
        plan_before = copy.deepcopy(dispatch["plan"])
        merged = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        merged["merged_raw_cases"][0]["scenario"] = "changed"
        self.assertEqual(dispatch, dispatch_before)
        self.assertEqual(self.requirement.acceptance_criteria, acs_before)
        self.assertEqual(dispatch["plan"], plan_before)

    def test_07_unassigned_scenarios_remain_unconsumed(self):
        llm = FakeLLM()
        gen = AITestCaseGenerator(BankV1GeneratorClient(llm, self.plan))
        dispatch = _dispatch_requirement_ac_sub_batches(
            gen, self.requirement, parent_batch_id="DISPATCH-UNASSIGNED",
            all_document_requirements=[self.requirement],
            planner_kwargs={
                "unassigned_scenario_ids": ["UNASSIGNED-X"],
                "unassigned_scenario_count": 1,
            })
        merged = _merge_ac_subbatch_raw_cases(self.requirement, dispatch)
        unassigned = merged["unassigned_scenarios"]
        self.assertEqual(unassigned["count"], 1)
        self.assertFalse(unassigned["consumed"])
        self.assertFalse(unassigned["included_in_ac_batches"])
        self.assertEqual(len(merged["merged_raw_cases"]), 60)


if __name__ == "__main__":
    unittest.main(verbosity=2)
