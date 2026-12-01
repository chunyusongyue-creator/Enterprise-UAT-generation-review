# -*- coding: utf-8 -*-
"""BANK validator -> governed-repair wiring, without any model call."""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path

from bank_uat.formal_evidence import build_formal_evidence_registry
from bank_uat.governed_repair import (
    build_bank_validation_requirements, gate1_decision, normalize_issue,
    run_bank_evidence_audit,
)
from src.models.requirement import Requirement
from src.models.test_case import TestCase


class BankValidatorRepairWiringTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(__file__).resolve().parents[1] / (
            "__bank_validator_wire_" + uuid.uuid4().hex[:8])
        shutil.rmtree(self.root, ignore_errors=True)
        (self.root / "bank_v1").mkdir(parents=True)
        (self.root / "Requirements_Base.json").write_text(json.dumps({
            "requirements": [
                {"requirement_id": "REQ-001", "title": "Transfer",
                 "description": "As a customer transfer money.",
                 "acceptance_criteria": [
                     "1. Given the sender has sufficient balance, when they initiate an external transfer, then the system should create a transfer transaction.",
                     "2. Given the external provider confirms success, then the transaction should be marked `SUCCESSFUL`.",
                 ]},
                {"requirement_id": "REQ-002", "title": "Reversal",
                 "description": "As a customer failed debits are reversed.",
                 "acceptance_criteria": [
                     "5. Given reversal is completed, then the customer should see the updated transaction status.",
                 ]},
            ]}, ensure_ascii=False), encoding="utf-8")
        (self.root / "bank_v1" / "clarifications_applied.json").write_text(
            json.dumps({"by_requirement": {"REQ-002": [{
                "question_id": "GAP-1", "requirement_id": "REQ-002",
                "answer": "The transaction status must be REVERSED, and the UI label should display \"Reversed\".",
                "formal_ac_id": "REQ-002::AC:5",
                "approved": True,
                "validation": {"status": "ANSWERED_VALID"},
            }]}}, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_bank_needs_evidence_enters_gate1_and_clarification_binds(self):
        bad = TestCase(
            "AI-TC-001", "REQ-001", "Create transfer",
            expected_result="Transfer is created",
            ac_ref="REQ-001::AC:1")
        bad.ac_reference_status = "MAPPED"
        bad.coverage_eligible = True
        good = TestCase(
            "AI-TC-002", "REQ-002", "Reversal status",
            expected_result="Customer sees REVERSED",
            ac_ref="REQ-002::AC:5")
        good.ac_reference_status = "MAPPED"
        good.coverage_eligible = True
        requirements = build_bank_validation_requirements(str(self.root))
        report, issues = run_bank_evidence_audit(
            str(self.root), requirements, [bad, good], "wire-run", 1)
        self.assertEqual(report["counts"]["FAIL"], 0)
        self.assertEqual([item["test_case_id"] for item in issues],
                         ["AI-TC-001"])
        self.assertEqual(
            issues[0]["validator_status"], "NEEDS_EVIDENCE")
        self.assertNotIn("FALSE", issues[0].get("classification", ""))
        good_row = next(row for row in report["case_results"]
                        if row["case_id"] == "AI-TC-002")
        self.assertEqual(good_row["status"], "PASS")
        self.assertIn("approved clarifications",
                      good_row["evidence"]["source_authority"])
        self.assertTrue(good_row["evidence"].get("clarification_consumed"))

        requirement = Requirement(
            "REQ-001", "Transfer", "As a customer transfer money.",
            acceptance_criteria=[
                "1. Given the sender has sufficient balance, when they initiate an external transfer, then the system should create a transfer transaction."])
        issue = normalize_issue(
            issues[0], bad, round_number=1, run_id="wire-run",
            requirement=requirement)
        decision = gate1_decision(
            issue, bad, round_number=1, run_id="wire-run",
            repair_history={},
            formal_registry=build_formal_evidence_registry(
                self.root, "wire-run"),
            bank_mode=True, requirement=requirement,
            budget_used=0, budget_max=8)
        self.assertEqual(decision["decision"], "INVESTIGATE")
        self.assertEqual(decision["reason"], "REVIEWER_REQUESTED_VERIFICATION")

        registry = build_formal_evidence_registry(self.root, "wire-run")
        self.assertIn("CLAR|REQ-002|GAP-1", registry["entries"])
        self.assertEqual(
            registry["entries"]["CLAR|REQ-002|GAP-1"]["formal_ac_id"],
            "REQ-002::AC:5")
        self.assertEqual(
            registry["entries"]["CLAR|REQ-002|GAP-1"]["source_artifact"],
            "clarifications_applied.json")

    def test_bank_needs_evidence_is_not_false(self):
        bad = TestCase(
            "AI-TC-001", "REQ-001", "Create transfer",
            expected_result="Transfer is created",
            ac_ref="REQ-001::AC:1")
        bad.ac_reference_status = "MAPPED"
        requirements = build_bank_validation_requirements(str(self.root))
        report, issues = run_bank_evidence_audit(
            str(self.root), requirements, [bad], "wire-run", 1)
        self.assertEqual(report["counts"]["NEEDS_EVIDENCE"], 1)
        self.assertEqual(report["counts"]["FAIL"], 0)
        self.assertEqual(issues[0]["validator_status"], "NEEDS_EVIDENCE")
        # Repair classification is decided later by the governed agent; the
        # validator itself must never emit FALSE for missing evidence.
        self.assertNotEqual(issues[0].get("validator_status"), "FALSE")


if __name__ == "__main__":
    unittest.main(verbosity=2)
