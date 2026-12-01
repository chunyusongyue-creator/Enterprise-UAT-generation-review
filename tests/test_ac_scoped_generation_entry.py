# -*- coding: utf-8 -*-
"""Offline tests: real Generator Prompt path for one AC sub-batch."""
from __future__ import annotations

import dataclasses
import json
import unittest

from audit_batch_capacity import make_requirements, to_objects
from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    AcScopeError, AcScopePromptMismatch, _generate_requirement_ac_batch,
    _prompt_json_after_marker,
)
from src.models.requirement import Requirement


def _long_data():
    description = " ".join(
        f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志，"
        f"同时通知客户和合规人员，不得自动放行。"
        for i in range(400))
    acs = [f"{i}. Given 条件 {i}，when 客户提交，"
           f"then 系统必须记录状态 {i} 并返回结果。"
           for i in range(1, 61)]
    raw = [{"requirement_id": "REQ-LONG", "title": "超长",
            "description": description, "acceptance_criteria": acs,
            "business_rules": [description[:500]]}]
    return plan_requirements({"requirements": raw}), acs, description


class FakeLLM:
    timeout = 1

    def __init__(self, fail=False):
        self.calls = 0
        self.prompts = []
        self.fail = fail

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompts.append(prompt)
        if self.fail:
            raise RuntimeError("fake generator failure")
        return {
            "test_cases": [{
                "requirement_id": "REQ-LONG",
                "scenario": "scenario",
                "preconditions": ["precondition"],
                "test_data": {"amount": "100"},
                "test_steps": ["submit"],
                "expected_result": "accepted",
                "test_type": "Positive",
                "priority": "P1",
                "ac_ref": "原文第1条",
                "ac_reason": "covers AC",
            }],
            "requirement_gaps": [],
        }


def _generator(plan, llm):
    return AITestCaseGenerator(BankV1GeneratorClient(llm, plan))


class AcScopedGenerationEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.acs, description = _long_data()
        cls.requirement = Requirement(
            requirement_id="REQ-LONG", title="超长",
            description=description,
            acceptance_criteria=cls.acs,
            business_rules=[description[:500]])

    def test_01_three_scopes_build_real_ac_subset_prompts(self):
        results = []
        for start, end in ((1, 24), (25, 48), (49, 60)):
            llm = FakeLLM()
            gen = _generator(self.plan, llm)
            result = _generate_requirement_ac_batch(
                gen, self.requirement, list(range(start, end + 1)),
                batch_id=f"B{start}")
            results.append((start, end, llm, gen, result))
        for start, end, llm, gen, result in results:
            self.assertEqual(len(llm.prompts), 1)
            self.assertIsNone(gen.client.batch_scope)
            self.assertEqual(result["original_ac_indices"],
                             list(range(start, end + 1)))
            self.assertEqual(result["parent_requirement_id"], "REQ-LONG")
            self.assertEqual(result["local_to_original"][1], start)
            base = llm.prompts[0].split("### BANK_V1")[0]
            target_requirements = _prompt_json_after_marker(
                base, "TARGET_REQUIREMENTS")
            self.assertEqual(len(target_requirements), 1)
            item = target_requirements[0]
            self.assertEqual(item["requirement_id"], "REQ-LONG")
            self.assertEqual(item["acceptance_criteria"],
                             self.acs[start - 1:end])
            self.assertEqual(
                result["bank_context"]["selected"], end - start + 1)
            self.assertEqual(
                result["bank_context"]["execution_scope_status"],
                "FULL_AC_SUBBATCH")
            self.assertEqual(
                result["bank_context"]["estimated_output_chars"],
                (end - start + 1) * 1800)
            self.assertLessEqual(
                result["bank_context"]["final_total_chars"], 90000)

    def test_02_bank_context_labels_use_original_indices(self):
        for start, end in ((1, 24), (25, 48), (49, 60)):
            llm = FakeLLM()
            gen = _generator(self.plan, llm)
            result = _generate_requirement_ac_batch(
                gen, self.requirement, list(range(start, end + 1)),
                batch_id=f"B{start}")
            payload = json.loads(
                llm.prompts[0].split("SCENARIO_PLAN_JSON=", 1)[1]
                .split("\n", 1)[0])
            labels = [item["label"] for item in
                      payload["risk_plan"][0]["source_acceptance_criteria"]]
            self.assertEqual(labels,
                             [f"原文第{i}条" for i in range(start, end + 1)])
            self.assertGreater(result["bank_context"]["chars"], 0)
            self.assertEqual(result["bank_context"]["dropped"], 0)

    def test_03_scope_is_not_leaked_after_each_call(self):
        llm = FakeLLM()
        gen = _generator(self.plan, llm)
        wrapper = gen.client
        _generate_requirement_ac_batch(
            gen, self.requirement, list(range(1, 25)), "B1")
        self.assertIs(gen.client, wrapper)
        self.assertIsNone(wrapper.batch_scope)
        _generate_requirement_ac_batch(
            gen, self.requirement, list(range(25, 49)), "B2")
        self.assertIs(gen.client, wrapper)
        self.assertIsNone(wrapper.batch_scope)
        first_base = llm.prompts[0].split("### BANK_V1")[0]
        second_base = llm.prompts[1].split("### BANK_V1")[0]
        self.assertNotEqual(first_base, second_base)
        self.assertNotIn("25. Given 条件 25", first_base)
        self.assertNotIn("1. Given 条件 1", second_base)

    def test_04_wrong_base_prompt_is_rejected_before_fake_api(self):
        other_acs = self.acs[24:48]

        class WrongPromptGenerator(AITestCaseGenerator):
            def generate(self, requirements, review_feedback=None,
                         document_requirements=None):
                wrong = dataclasses.replace(
                    requirements[0], acceptance_criteria=other_acs)
                return super().generate(
                    [wrong], review_feedback=review_feedback,
                    document_requirements=document_requirements)

        llm = FakeLLM()
        gen = WrongPromptGenerator(BankV1GeneratorClient(llm, self.plan))
        with self.assertRaises(AcScopePromptMismatch) as raised:
            _generate_requirement_ac_batch(
                gen, self.requirement, list(range(1, 25)), "B1")
        self.assertIn(raised.exception.reason,
                      ("AC_COUNT_MISMATCH", "AC_TEXT_MISMATCH"))
        self.assertEqual(llm.calls, 0)
        self.assertIsNone(gen.client.batch_scope)

    def test_05_invalid_scope_is_rejected_without_prompt(self):
        llm = FakeLLM()
        gen = _generator(self.plan, llm)
        for indices in ([0], [61], [1, 1], [1, "2"]):
            with self.assertRaises(AcScopeError):
                _generate_requirement_ac_batch(
                    gen, self.requirement, indices, "B1")
        self.assertEqual(llm.calls, 0)
        self.assertIsNone(gen.client.batch_scope)

    def test_06_exception_still_restores_client_and_clears_scope(self):
        llm = FakeLLM(fail=True)
        gen = _generator(self.plan, llm)
        wrapper = gen.client
        with self.assertRaises(RuntimeError):
            _generate_requirement_ac_batch(
                gen, self.requirement, list(range(1, 25)), "B1")
        self.assertIs(gen.client, wrapper)
        self.assertIsNone(wrapper.batch_scope)
        self.assertEqual(llm.calls, 1)

    def test_07_ordinary_two_requirement_path_has_no_ac_scope(self):
        raw = make_requirements(2)
        plan = plan_requirements({"requirements": raw})
        requirements = to_objects(raw)
        llm = FakeLLM()
        def fake_generate(prompt, schema):
            llm.calls += 1
            llm.prompts.append(prompt)
            return {"test_cases": [
                {"requirement_id": "REQ-001", "scenario": "s",
                 "preconditions": [], "test_data": {}, "test_steps": [],
                 "expected_result": "ok", "test_type": "Positive",
                 "priority": "P1"},
                {"requirement_id": "REQ-002", "scenario": "s",
                 "preconditions": [], "test_data": {}, "test_steps": [],
                 "expected_result": "ok", "test_type": "Positive",
                 "priority": "P1"},
            ], "requirement_gaps": []}
        llm.generate_structured = fake_generate
        gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
        gen.generate(requirements, document_requirements=requirements)
        self.assertEqual(llm.calls, 1)
        self.assertIsNone(gen.client.batch_scope)
        self.assertNotIn("AC_SCOPE", llm.prompts[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
