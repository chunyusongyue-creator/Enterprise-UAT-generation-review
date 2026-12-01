# -*- coding: utf-8 -*-
"""Offline tests: BankV1GeneratorClient AC-scope handoff to planner selector."""
from __future__ import annotations

import json
import unittest

from bank_uat.integration import (
    BankV1GeneratorClient, BankV1AcScopeError, BankV1RequiresSplit,
)
from bank_uat.planner import plan_requirements
from audit_batch_capacity import make_requirements


def _long_plan():
    description = " ".join(
        f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志，"
        f"同时通知客户和合规人员，不得自动放行。"
        for i in range(400))
    acs = [f"{i}. Given 条件 {i}，when 客户提交，"
           f"then 系统必须记录状态 {i} 并返回结果。"
           for i in range(1, 61)]
    plan = plan_requirements({"requirements": [{
        "requirement_id": "REQ-LONG", "title": "超长",
        "description": description, "acceptance_criteria": acs,
        "business_rules": [description[:500]],
    }]})
    return plan, acs


class FakeClient:
    timeout = 1

    def __init__(self):
        self.calls = 0
        self.prompts = []
        self.prompt = ""

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompt = prompt
        self.prompts.append(prompt)
        return {"test_cases": []}


def _prompt_for(parent, acs, base_chars, target_ids=None):
    target_ids = target_ids or [parent]
    payload = [{"requirement_id": parent, "acceptance_criteria": acs}]
    head = ("TARGET_REQUIREMENT_IDS=" + json.dumps(target_ids)
            + "\nTARGET_REQUIREMENTS="
            + json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            + "\n")
    return head + ("x" * max(0, int(base_chars) - len(head)))


def _scope(start, end, batch_id):
    return {
        "parent_requirement_id": "REQ-LONG",
        "batch_id": batch_id,
        "original_ac_indices": list(range(start, end + 1)),
    }


class GeneratorAcScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.acs = _long_plan()

    def _run_scope(self, start, end, base_chars):
        inner = FakeClient()
        wrapper = BankV1GeneratorClient(inner, self.plan)
        wrapper.set_batch_scope(_scope(start, end, f"B{start}"))
        prompt = _prompt_for("REQ-LONG", self.acs[start - 1:end], base_chars)
        wrapper.generate_structured(prompt, {})
        return inner, wrapper, prompt

    def test_01_three_ac_scopes_attach_different_contexts(self):
        first_inner, first, first_prompt = self._run_scope(1, 24, 34022)
        second_inner, second, second_prompt = self._run_scope(25, 48, 34049)
        third_inner, third, third_prompt = self._run_scope(49, 60, 33425)
        for inner in (first_inner, second_inner, third_inner):
            self.assertEqual(inner.calls, 1)
        suffixes = [prompt[len(base):] for prompt, base in (
            (first_inner.prompt, first_prompt),
            (second_inner.prompt, second_prompt),
            (third_inner.prompt, third_prompt))]
        self.assertEqual(len(set(suffixes)), 3)
        stats = [first.last_context_stats, second.last_context_stats,
                 third.last_context_stats]
        self.assertEqual([item["selected"] for item in stats], [24, 24, 12])
        self.assertEqual([item["out_of_scope_ac"] for item in stats],
                         [36, 36, 48])
        self.assertEqual([item["chars"] for item in stats],
                         [12255, 12345, 6813])
        self.assertTrue(all(item["execution_scope_status"] ==
                            "FULL_AC_SUBBATCH" for item in stats))
        self.assertTrue(all(item["base_prompt_ac_scope_applied"]
                            for item in stats))

    def test_02_all_60_ac_scenarios_partitioned_once(self):
        selected = []
        for start, end in ((1, 24), (25, 48), (49, 60)):
            _, wrapper, _ = self._run_scope(start, end, 34000)
            selected.extend(item["scenario_id"]
                            for item in wrapper.last_context_stats["selected_ids"])
        self.assertEqual(len(selected), 60)
        self.assertEqual(len(set(selected)), 60)

    def test_03_unassigned_402_never_consumed(self):
        _, wrapper, _ = self._run_scope(1, 24, 34022)
        stats = wrapper.last_context_stats
        self.assertEqual(stats["requirement_level_unassigned"], 402)
        self.assertEqual(len(stats["requirement_level_unassigned_ids"]), 402)
        selected = {item["scenario_id"] for item in stats["selected_ids"]}
        self.assertFalse(selected & {
            item["scenario_id"]
            for item in stats["requirement_level_unassigned_ids"]})

    def test_04_output_estimate_uses_current_ac_subset(self):
        _, first, _ = self._run_scope(1, 24, 34022)
        _, third, _ = self._run_scope(49, 60, 33425)
        self.assertEqual(first.last_context_stats["estimated_output_chars"],
                         24 * 1800)
        self.assertEqual(third.last_context_stats["estimated_output_chars"],
                         12 * 1800)
        self.assertLessEqual(first.last_context_stats["final_total_chars"], 90000)
        self.assertLessEqual(third.last_context_stats["final_total_chars"], 90000)

    def test_05_full_base_prompt_is_rejected_before_api(self):
        inner = FakeClient()
        wrapper = BankV1GeneratorClient(inner, self.plan)
        wrapper.set_batch_scope(_scope(1, 24, "B1"))
        prompt = _prompt_for("REQ-LONG", self.acs, 34022)  # full 60 ACs
        with self.assertRaises(BankV1AcScopeError) as raised:
            wrapper.generate_structured(prompt, {})
        self.assertEqual(raised.exception.reason,
                         "BASE_PROMPT_AC_COUNT_DOES_NOT_MATCH_AC_SCOPE")
        self.assertEqual(inner.calls, 0)

    def test_06_invalid_index_and_target_mismatch_do_not_call_api(self):
        inner = FakeClient()
        wrapper = BankV1GeneratorClient(inner, self.plan)
        wrapper.set_batch_scope(_scope(1, 24, "B1"))
        prompt = _prompt_for("REQ-LONG", self.acs[:24], 34022,
                             target_ids=["REQ-OTHER"])
        with self.assertRaises(BankV1AcScopeError):
            wrapper.generate_structured(prompt, {})
        self.assertEqual(inner.calls, 0)

        wrapper.set_batch_scope({
            "parent_requirement_id": "REQ-LONG", "batch_id": "bad",
            "original_ac_indices": [61]})
        prompt = _prompt_for("REQ-LONG", self.acs[:24], 34022)
        with self.assertRaises(BankV1AcScopeError):
            wrapper.generate_structured(prompt, {})
        self.assertEqual(inner.calls, 0)

    def test_07_over_budget_ac_scope_does_not_call_fake_api(self):
        inner = FakeClient()
        wrapper = BankV1GeneratorClient(inner, self.plan)
        wrapper.set_batch_scope(_scope(1, 24, "B1"))
        prompt = _prompt_for("REQ-LONG", self.acs[:24], 52001)
        with self.assertRaises(BankV1RequiresSplit):
            wrapper.generate_structured(prompt, {})
        self.assertEqual(inner.calls, 0)

    def test_08_plain_two_requirement_path_still_works(self):
        plan = plan_requirements({"requirements": make_requirements(2)})
        inner = FakeClient()
        wrapper = BankV1GeneratorClient(inner, plan)
        wrapper.clear_batch_scope()
        prompt = ("TARGET_REQUIREMENT_IDS="
                  + json.dumps(["REQ-001", "REQ-002"]) + "\nBASE")
        prompt += "x" * max(0, 8000 - len(prompt))
        wrapper.generate_structured(prompt, {})
        self.assertEqual(inner.calls, 1)
        stats = wrapper.last_context_stats
        self.assertEqual(stats["selected"], 15)
        self.assertNotIn("ac_scope", stats)


if __name__ == "__main__":
    unittest.main(verbosity=2)
