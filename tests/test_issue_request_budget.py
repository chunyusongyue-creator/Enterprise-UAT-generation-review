# -*- coding: utf-8 -*-
"""Run-level Issue request budget tests; no model calls."""
from __future__ import annotations

import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bank_uat.issue_budget import IssueRequestBudget


class IssueRequestBudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__issue_budget_test")
        shutil.rmtree(self.root, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_each_reserve_consumes_one_attempt(self):
        budget = IssueRequestBudget(self.root, 2)
        self.assertTrue(budget.reserve("investigation", "r1")["allowed"])
        self.assertTrue(budget.reserve("investigation", "r2")["allowed"])
        denied = budget.reserve("repair", "r3")
        self.assertFalse(denied["allowed"])
        self.assertEqual(budget.used(), 2)

    def test_persisted_budget_is_not_reset(self):
        budget = IssueRequestBudget(self.root, 2)
        budget.reserve("investigation", "r1")
        reloaded = IssueRequestBudget(self.root, 2)
        self.assertEqual(reloaded.used(), 1)
        self.assertTrue(reloaded.reserve("repair", "r2")["allowed"])
        self.assertFalse(reloaded.reserve("reviewer", "r3")["allowed"])

    def test_guard_blocks_before_request(self):
        budget = IssueRequestBudget(self.root, 1)
        budget.reserve("investigation", "r1")
        with self.assertRaises(RuntimeError):
            budget.guard("reviewer", "r2")
        self.assertEqual(budget.used(), 1)

    def test_reviewer_protection_is_not_consumed_by_repair(self):
        budget = IssueRequestBudget(self.root, 2)
        self.assertTrue(budget.protect_reviewer(1)["allowed"])
        self.assertEqual(budget.remaining(), 1)
        self.assertTrue(budget.reserve("repair", "repair-1")["allowed"])
        self.assertFalse(budget.reserve("repair", "repair-2")["allowed"])
        self.assertTrue(budget.reserve("reviewer", "review-1")["allowed"])
        self.assertEqual(budget.used(), 2)
        self.assertEqual(budget.reserved(), 0)

    def test_reviewer_protection_denied_when_insufficient(self):
        budget = IssueRequestBudget(self.root, 2)
        self.assertTrue(budget.protect_reviewer(1)["allowed"])
        self.assertFalse(budget.protect_reviewer(2)["allowed"])
        self.assertEqual(budget.reserved(), 1)

    def test_concurrent_reservations_do_not_exceed_limit(self):
        budget = IssueRequestBudget(self.root, 3)

        def reserve(index):
            return budget.reserve("investigation", f"r{index}")["allowed"]

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(reserve, range(8)))
        self.assertEqual(results.count(True), 3)
        self.assertEqual(budget.used(), 3)


if __name__ == "__main__":
    unittest.main()
