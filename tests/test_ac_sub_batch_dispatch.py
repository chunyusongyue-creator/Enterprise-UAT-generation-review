# -*- coding: utf-8 -*-
"""Offline tests: AC sub-batch dispatch (no final merge/checkpoint)."""
from __future__ import annotations

import copy
import json
import unittest

from audit_batch_capacity import make_requirements, to_objects
from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    _dispatch_requirement_ac_sub_batches,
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
    return description, acs


def _case(requirement_id, ac_ref, **extra):
    data = {
        "requirement_id": requirement_id,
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
    data.update(extra)
    return data


def _target_payload(prompt):
    value = _prompt_json_after_marker(prompt, "TARGET_REQUIREMENTS")
    return value if isinstance(value, list) else []


class FakeLLM:
    timeout = 1

    def __init__(self, fail_call=None):
        self.calls = 0
        self.fail_call = fail_call
        self.prompts = []

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompts.append(prompt)
        if self.fail_call is not None and self.calls == self.fail_call:
            raise RuntimeError("fake sub-batch failure")
        cases = []
        for item in _target_payload(prompt):
            requirement_id = str(item.get("requirement_id") or "")
            acs = item.get("acceptance_criteria") or []
            if len(acs) == 60 or requirement_id == LONG_ID:
                cases.extend(
                    _case(requirement_id, f"AC{local}")
                    for local in range(1, len(acs) + 1))
            else:
                cases.append(_case(requirement_id, ""))
        return {"test_cases": cases, "requirement_gaps": []}


class AcSubBatchDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        description, acs = _long_data()
        cls.description = description
        short_raw = make_requirements(10)
        all_raw = short_raw + [{
            "requirement_id": LONG_ID, "title": "超长",
            "description": description, "acceptance_criteria": acs,
            "business_rules": [description[:500]],
        }]
        cls.plan = plan_requirements({"requirements": all_raw})
        cls.short_requirements = to_objects(short_raw)
        cls.long_requirement = Requirement(
            requirement_id=LONG_ID, title="超长", description=description,
            acceptance_criteria=acs, business_rules=[description[:500]])

    def _generator(self, llm):
        return AITestCaseGenerator(BankV1GeneratorClient(llm, self.plan))

    def test_01_ordinary_requirement_does_not_use_ac_dispatch(self):
        llm = FakeLLM()
        gen = self._generator(llm)
        gen.generate(
            self.short_requirements[:1],
            document_requirements=self.short_requirements)
        self.assertEqual(llm.calls, 1)
        self.assertIsNone(gen.client.batch_scope)

    def test_02_long_requirement_runs_all_planned_batches(self):
        llm = FakeLLM()
        gen = self._generator(llm)
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-LONG",
            all_document_requirements=self.short_requirements + [
                self.long_requirement])
        self.assertEqual(result["status"],
                         "AC_SUBBATCH_DISPATCH_COMPLETED")
        self.assertFalse(result["final_case_merge"])
        self.assertFalse(result["global_coverage_verified"])
        self.assertEqual(result["total_api_calls"], 3)
        self.assertEqual(len(result["sub_batches"]), 3)
        self.assertEqual(llm.calls, 3)
        self.assertEqual(
            [batch["state"] for batch in result["sub_batches"]],
            ["SUCCESS", "SUCCESS", "SUCCESS"])
        self.assertEqual(len(result["executed_ac_indices"]), 60)
        self.assertEqual(result["missing_executed_ac_indices"], [])
        self.assertEqual(len(result["covered_ac_indices"]), 60)
        self.assertEqual(result["coverage_status"], "COMPLETE")
        self.assertEqual(
            sum(len(batch["raw_cases"]) for batch in result["sub_batches"]),
            60)
        for batch in result["sub_batches"]:
            self.assertEqual(batch["api_call_count"], 1)
            self.assertIn("original_ac_indices", batch)
            self.assertIn("budget", batch)
            self.assertEqual(batch["ac_reference_summary"]["mapped"],
                             len(batch["original_ac_indices"]))

    def test_03_mixed_short_and_long_paths(self):
        llm = FakeLLM()
        gen = self._generator(llm)
        for short in self.short_requirements:
            gen.generate(
                [short],
                document_requirements=self.short_requirements + [
                    self.long_requirement])
        short_calls = llm.calls
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-MIXED",
            all_document_requirements=self.short_requirements + [
                self.long_requirement])
        self.assertEqual(short_calls, 10)
        self.assertEqual(result["status"],
                         "AC_SUBBATCH_DISPATCH_COMPLETED")
        self.assertEqual(llm.calls, 13)
        self.assertEqual(result["total_api_calls"], 3)
        self.assertEqual(len(result["executed_ac_indices"]), 60)
        self.assertIsNone(gen.client.batch_scope)

    def test_04_second_batch_failure_is_partial_not_success(self):
        llm = FakeLLM(fail_call=2)
        gen = self._generator(llm)
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-FAIL",
            all_document_requirements=self.short_requirements + [
                self.long_requirement])
        self.assertEqual(result["status"],
                         "AC_SUBBATCH_DISPATCH_PARTIAL_FAILED")
        self.assertEqual(len(result["successful_batch_ids"]), 2)
        self.assertEqual(len(result["failed_batch_ids"]), 1)
        self.assertEqual(result["failed_batch_ids"][0],
                         "REQ-LONG::AC_BATCH_002")
        failed = [item for item in result["sub_batches"]
                  if item["state"] == "FAILED"]
        self.assertEqual(len(failed), 1)
        self.assertIn("fake sub-batch failure", failed[0]["error"])
        self.assertGreaterEqual(failed[0]["api_call_count"], 1)
        self.assertNotEqual(result["status"],
                            "AC_SUBBATCH_DISPATCH_COMPLETED")
        self.assertTrue(result["missing_executed_ac_indices"])
        self.assertFalse(result["final_case_merge"])
        self.assertFalse(result["global_coverage_verified"])
        self.assertEqual(llm.calls, 3)

    def test_05_unsplittable_component_never_calls_api(self):
        llm = FakeLLM()
        gen = self._generator(llm)

        def too_large(view, docs):
            return {"prompt_chars": 100000,
                    "estimated_output_chars": 5000}

        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-UNSPLITTABLE",
            all_document_requirements=[self.long_requirement],
            planner_kwargs={"estimate_workload": too_large})
        self.assertEqual(result["status"],
                         "AC_SUBBATCH_DISPATCH_FAILED")
        self.assertIn("UNSPLITTABLE_ACS", result["reason"])
        self.assertEqual(result["sub_batches"], [])
        self.assertEqual(result["total_api_calls"], 0)
        self.assertEqual(llm.calls, 0)
        self.assertTrue(result["unsplittable_acs"])

    def test_06_invalid_case_reference_is_audited_not_covered(self):
        class BadRefLLM(FakeLLM):
            def generate_structured(self, prompt, schema):
                result = super().generate_structured(prompt, schema)
                if self.calls == 1:
                    result["test_cases"].append(
                        _case(LONG_ID, "AC99"))
                return result

        llm = BadRefLLM()
        gen = self._generator(llm)
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-INVALID",
            all_document_requirements=[self.long_requirement])
        self.assertEqual(result["status"],
                         "AC_SUBBATCH_DISPATCH_COMPLETED")
        self.assertEqual(result["coverage_status"], "INCOMPLETE")
        self.assertEqual(result["reference_issue_count"], 1)
        first = result["sub_batches"][0]
        bad = [case for case in first["raw_cases"]
               if case.get("original_ac_ref") == "AC99"]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["ac_ref"], "")
        self.assertEqual(bad[0]["ac_reference_status"],
                         "AC_REFERENCE_INVALID")
        self.assertFalse(bad[0]["coverage_eligible"])
        self.assertTrue(first["ac_reference_summary"]["invalid"])
        # Valid cases still cover all 60 original ACs; the bad Case is audited
        # but not attributed to AC99 or any other AC.
        self.assertEqual(len(result["covered_ac_indices"]), 60)
        self.assertFalse(result["global_coverage_verified"])

    def test_07_no_duplicate_or_missing_executed_acs(self):
        llm = FakeLLM()
        gen = self._generator(llm)
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-UNION",
            all_document_requirements=[self.long_requirement])
        executed = []
        for batch in result["sub_batches"]:
            executed.extend(batch["original_ac_indices"])
        self.assertEqual(len(executed), 60)
        self.assertEqual(len(set(executed)), 60)
        self.assertEqual(sorted(executed), list(range(1, 61)))
        self.assertEqual(result["executed_ac_indices"], sorted(executed))

    def test_08_each_batch_has_traceable_budget_id_and_api_count(self):
        llm = FakeLLM()
        gen = self._generator(llm)
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-TRACE",
            all_document_requirements=[self.long_requirement])
        ids = [batch["batch_id"] for batch in result["sub_batches"]]
        self.assertEqual(len(ids), len(set(ids)))
        for batch in result["sub_batches"]:
            self.assertTrue(batch["batch_id"].startswith(LONG_ID))
            self.assertEqual(batch["api_call_count"], 1)
            self.assertIn("base_prompt_chars", batch["budget"])
            self.assertIn("estimated_output_chars", batch["budget"])
            self.assertIn("final_total_chars", batch["budget"])
            self.assertEqual(batch["state"], "SUCCESS")

    def test_09_unassigned_scenarios_remain_unconsumed(self):
        llm = FakeLLM()
        gen = self._generator(llm)
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.long_requirement,
            parent_batch_id="DISPATCH-UNASSIGNED",
            all_document_requirements=[self.long_requirement],
            planner_kwargs={
                "unassigned_scenario_ids": ["UNASSIGNED-1"],
                "unassigned_scenario_count": 1,
            })
        unassigned = result["unassigned_scenarios"]
        self.assertEqual(unassigned["count"], 1)
        self.assertFalse(unassigned["consumed"])
        self.assertFalse(unassigned["included_in_ac_batches"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
