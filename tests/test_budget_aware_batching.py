# -*- coding: utf-8 -*-
"""Offline acceptance: budget-aware recursive batch splitting."""
from __future__ import annotations

import unittest

from audit_batch_capacity import (
    budget_split_plan, make_requirements,
)


class BudgetAwareBatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.results = {
            2: budget_split_plan(make_requirements(2)),
            10: budget_split_plan(make_requirements(10)),
            30: budget_split_plan(make_requirements(30)),
            100: budget_split_plan(make_requirements(100)),
        }

    def test_01_batch_counts_and_split_attempts(self):
        expected = {2: (1, 1, 0), 10: (1, 2, 1),
                    30: (3, 6, 3), 100: (15, 29, 14)}
        for count, (before, after, splits) in expected.items():
            result = self.results[count]
            self.assertEqual(result["before_batches"], before, count)
            self.assertEqual(result["after_batches"], after, count)
            self.assertEqual(result["split_attempts"], splits, count)
            self.assertEqual(result["fake_api_calls"], after, count)
            self.assertLess(after, 100, "no unbounded split recursion")

    def test_02_all_requirements_exactly_once(self):
        for count, result in self.results.items():
            expected = [f"REQ-{index:03d}" for index in range(1, count + 1)]
            self.assertEqual(sorted(result["leaf_requirement_ids"]),
                             expected, count)
            self.assertEqual(result["missing_from_leaves"], [], count)
            self.assertEqual(result["duplicated_in_leaves"], [], count)
            self.assertEqual(result["missing_cases"], [], count)

    def test_03_all_supported_scenarios_delivered_after_split(self):
        for count, result in self.results.items():
            self.assertEqual(result["supported_uncovered"], [], count)
            self.assertEqual(result["supported_uncovered_count"], 0, count)
            self.assertGreater(result["selected_unique"], 0, count)

    def test_04_every_delivered_batch_stays_inside_budget(self):
        for count, result in self.results.items():
            for batch in result["per_batch"]:
                self.assertLessEqual(batch["final_input_chars"], 52000, count)
                self.assertLessEqual(batch["final_total_chars"], 90000, count)
                self.assertEqual(batch["selected"], len(batch["selected_ids"]))
                self.assertEqual(batch["dropped"], 0, count)
                self.assertGreater(batch["selected_supported"], 0, count)

    def test_05_split_really_increases_supported_context(self):
        result = self.results[30]
        self.assertGreater(result["selected_unique"], 0)
        # Every batch must carry its own target IDs, never the old 10-requirement batch.
        for batch in result["per_batch"]:
            self.assertLessEqual(len(batch["target_requirement_ids"]), 5)
            self.assertTrue(batch["target_requirement_ids"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
