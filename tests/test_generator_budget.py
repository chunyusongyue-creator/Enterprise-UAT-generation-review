# -*- coding: utf-8 -*-
"""Offline tests: total Generator request budget including BANK context."""
from __future__ import annotations

import json
import unittest

from audit_batch_capacity import make_requirements
from bank_uat.integration import (BankV1GeneratorClient, BankV1RequiresSplit,
                                  BankV1BatchShouldSplit)
from bank_uat.planner import plan_requirements


class CaptureClient:
    timeout = 1

    def __init__(self):
        self.calls = 0
        self.prompt = ""

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompt = prompt
        return {}


def _prompt(ids, length):
    head = "TARGET_REQUIREMENT_IDS=" + json.dumps(ids) + "\n"
    return head + ("x" * max(0, int(length) - len(head)))


class TotalBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan2 = plan_requirements({"requirements": make_requirements(2)})
        cls.plan10 = plan_requirements({"requirements": make_requirements(10)})
        cls.plan30 = plan_requirements({"requirements": make_requirements(30)})
        cls.plan100 = plan_requirements({"requirements": make_requirements(100)})

    def _ids(self, plan, count):
        return [item["requirement_id"] for item in plan["requirements"][:count]]

    def _call(self, plan, ids, base_chars):
        inner = CaptureClient()
        wrapper = BankV1GeneratorClient(inner, plan)
        prompt = _prompt(ids, base_chars)
        error = None
        kind = ''
        try:
            wrapper.generate_structured(prompt, {})
        except BankV1RequiresSplit as exc:
            error = exc
            kind = 'requires_split'
        except BankV1BatchShouldSplit as exc:
            error = exc
            kind = 'batch_should_split'
        return inner, wrapper, prompt, error, kind

    def test_01_two_requirements_fit_and_call_model(self):
        ids = self._ids(self.plan2, 2)
        inner, wrapper, prompt, error, kind = self._call(self.plan2, ids, 8000)
        self.assertIsNone(error)
        self.assertEqual(inner.calls, 1)
        self.assertTrue(inner.prompt.startswith(prompt))
        stats = wrapper.last_context_stats
        self.assertEqual(stats["budget_status"], "OK")
        self.assertLessEqual(stats["final_input_chars"], 52000)
        self.assertLessEqual(stats["final_total_chars"], 90000)
        self.assertGreater(stats["selected"], 0)

    def test_02_10_requirements_requests_batch_split(self):
        ids = self._ids(self.plan10, 10)
        inner, wrapper, _, error, kind = self._call(self.plan10, ids, 15700)
        self.assertIsNotNone(error)
        self.assertEqual(kind, "batch_should_split")
        self.assertEqual(inner.calls, 0)
        stats = wrapper.last_context_stats
        self.assertEqual(stats["budget_status"], "BATCH_SHOULD_SPLIT")
        self.assertEqual(stats["selected"], 0)
        self.assertGreater(stats["dropped_supported"], 0)
        self.assertLessEqual(stats["final_total_chars"], 90000)
        self.assertTrue(stats.get("dropped_ids"))
        self.assertTrue(all(item.get("scenario_id") for item in stats["dropped_ids"]))
        self.assertTrue(all(item.get("reason") for item in stats["dropped_ids"]))

    def test_03_30_requirements_requests_batch_split(self):
        ids = self._ids(self.plan30, 10)
        inner, wrapper, prompt, error, kind = self._call(self.plan30, ids, 23951)
        self.assertIsNotNone(error)
        self.assertEqual(kind, "batch_should_split")
        self.assertEqual(inner.calls, 0)
        stats = wrapper.last_context_stats
        self.assertEqual(stats["budget_status"], "BATCH_SHOULD_SPLIT")
        self.assertEqual(stats["dropped_supported"], 33)
        self.assertLessEqual(stats["final_total_chars"], 90000)

    def test_04_100_requirements_requests_batch_split(self):
        ids = self._ids(self.plan100, 7)
        inner, wrapper, prompt, error, kind = self._call(self.plan100, ids, 42204)
        self.assertIsNotNone(error)
        self.assertEqual(kind, "batch_should_split")
        self.assertEqual(inner.calls, 0)
        stats = wrapper.last_context_stats
        self.assertEqual(stats["budget_status"], "BATCH_SHOULD_SPLIT")
        self.assertEqual(stats["dropped_supported"], 24)
        self.assertLessEqual(stats["final_total_chars"], 90000)

    def test_05_single_requirement_near_budget_stays_under_limit(self):
        ids = self._ids(self.plan2, 1)
        inner, wrapper, _, error, kind = self._call(self.plan2, ids, 49000)
        self.assertIsNone(error)
        self.assertEqual(inner.calls, 1)
        stats = wrapper.last_context_stats
        self.assertLessEqual(stats["final_input_chars"], 52000)
        self.assertLessEqual(stats["final_total_chars"], 90000)
        self.assertIn(stats["budget_status"],
                      ("OK", "CONTEXT_SKIPPED_TOO_LARGE"))

    def test_06_base_prompt_over_target_requires_split_before_api(self):
        ids = self._ids(self.plan2, 2)
        inner, wrapper, prompt, error, kind = self._call(self.plan2, ids, 53000)
        self.assertIsNotNone(error)
        self.assertIn("BASE_PROMPT_EXCEEDS_TARGET_PROMPT", error.reason)
        self.assertEqual(inner.calls, 0)

    def test_07_single_long_requirement_requires_split(self):
        long_text = " ".join(
            f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志。"
            for i in range(400))
        acs = [f"{i}. Given 条件 {i}, then 系统必须记录状态 {i}。"
               for i in range(1, 61)]
        plan = plan_requirements({"requirements": [{
            "requirement_id": "REQ-LONG", "title": "超长",
            "description": long_text, "acceptance_criteria": acs,
        }]})
        inner, wrapper, _, error, kind = self._call(plan, ["REQ-LONG"], 35900)
        self.assertIsNotNone(error)
        self.assertIn("BASE_PLUS_OUTPUT_EXCEEDS_TOTAL_WORKLOAD", error.reason)
        self.assertEqual(inner.calls, 0)
        self.assertEqual(error.budget["dropped"], 462)


if __name__ == "__main__":
    unittest.main(verbosity=2)
