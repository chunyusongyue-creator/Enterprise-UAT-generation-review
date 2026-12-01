# -*- coding: utf-8 -*-
"""Duplicate-delete protection must route through Gate1, never bypass it."""
from __future__ import annotations

import unittest

from bank_uat.governed_repair import gate1_decision, normalize_issue
from src.graph.uat_workflow import (
    _build_protected_delete_rewrite_issue, _protect_delete_ac_coverage,
)
from src.models.requirement import Requirement
from src.models.test_case import TestCase


def _case(case_id: str, ac_ref: str) -> TestCase:
    case = TestCase(
        case_id, "REQ-001", f"Scenario {case_id}",
        expected_result=f"Expected {case_id}", ac_ref=ac_ref)
    case.ac_reference_status = "MAPPED"
    case.coverage_eligible = True
    return case


class DuplicateDeleteProtectionRoutingTests(unittest.TestCase):
    def setUp(self):
        self.requirement = Requirement(
            "REQ-001", "Transfer", "As a customer transfer money.",
            acceptance_criteria=[
                "AC1 transfer created", "AC2 success status",
                "AC3 pending status", "AC4 debit reversed",
            ])
        self.cases = [
            _case("A", "原文第1条"),
            _case("B", "原文第1条"),
            _case("C", "原文第2条"),
            _case("D", "原文第4条"),
        ]
        self.case_map = {case.test_case_id: case for case in self.cases}

    def _delete_issue(self, *, rewrite_hint=False):
        return {
            "test_case_id": "D", "requirement_id": "REQ-001",
            "issue_type": "Duplicate Scenario",
            "description": "D duplicates another case.",
            "suggestion": (
                "Rewrite D to a distinct objective."
                if rewrite_hint else "Delete D as a duplicate."),
            "recommended_action": "delete",
            "target_fields": (
                ["scenario", "expected_result"] if rewrite_hint else []),
            "repair_basis": "same business outcome",
            "case_version": "",
        }

    def test_safe_delete_and_protected_delete_keep_denominator(self):
        guard = _protect_delete_ac_coverage(
            ["A"], self.case_map, self.cases, [self.requirement])
        self.assertEqual(guard["safe"], ["A"])
        self.assertEqual(guard["protected"], [])
        guard = _protect_delete_ac_coverage(
            ["D"], self.case_map, self.cases, [self.requirement])
        self.assertEqual(guard["protected"], ["D"])
        self.assertEqual(
            guard["reasons"]["D"], "AC_COVERAGE_LOSS:REQ-001::AC:4")
        self.assertEqual(len(guard["before"]), 4)
        self.assertEqual(
            len(self.requirement.acceptance_criteria), 4)

    def test_protected_pure_delete_requires_gate1_human(self):
        issue, has_hint = _build_protected_delete_rewrite_issue(
            self._delete_issue(), "D", "AC_COVERAGE_LOSS:REQ-001::AC:4",
            case=self.case_map["D"])
        self.assertFalse(has_hint)
        self.assertTrue(issue["requires_human_confirmation"])
        normalized = normalize_issue(
            issue, self.case_map["D"], round_number=1, run_id="r",
            requirement=self.requirement)
        decision = gate1_decision(
            normalized, self.case_map["D"], round_number=1, run_id="r",
            repair_history={}, formal_registry={"entries": {}},
            bank_mode=True, requirement=self.requirement,
            budget_used=0, budget_max=8)
        self.assertEqual(decision["decision"], "NEED_HUMAN")
        self.assertEqual(decision["reason"], "BUSINESS_CONFIRMATION_REQUIRED")
        self.assertNotEqual(decision["decision"], "SKIP_INVESTIGATION")

    def test_protected_delete_with_legal_rewrite_scope_enters_gate1_repair(self):
        issue, has_hint = _build_protected_delete_rewrite_issue(
            self._delete_issue(rewrite_hint=True), "D",
            "AC_COVERAGE_LOSS:REQ-001::AC:4", case=self.case_map["D"])
        self.assertTrue(has_hint)
        self.assertFalse(issue["requires_human_confirmation"])
        normalized = normalize_issue(
            issue, self.case_map["D"], round_number=1, run_id="r",
            requirement=self.requirement)
        decision = gate1_decision(
            normalized, self.case_map["D"], round_number=1, run_id="r",
            repair_history={}, formal_registry={"entries": {}},
            bank_mode=True, requirement=self.requirement,
            budget_used=0, budget_max=8)
        self.assertEqual(decision["decision"], "SKIP_INVESTIGATION")
        self.assertTrue(decision["eligible"])
        self.assertEqual(decision["reason"],
                         "DETERMINISTIC_EVIDENCE_SUFFICIENT")

    def test_no_rewrite_hint_is_not_a_fake_repair(self):
        issue, _ = _build_protected_delete_rewrite_issue(
            self._delete_issue(), "D", "AC_COVERAGE_LOSS:REQ-001::AC:4",
            case=self.case_map["D"])
        self.assertIn("AC_COVERAGE_DELETE_BLOCKED", issue["repair_basis"])
        self.assertEqual(issue["delete_blocked_reason"],
                         "AC_COVERAGE_LOSS:REQ-001::AC:4")
        self.assertEqual(issue["target_fields"], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
