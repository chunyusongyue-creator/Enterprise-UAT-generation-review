# -*- coding: utf-8 -*-
"""Production-function tests for the governed three-round Repair Agent.

No model calls.  These tests exercise the same functions used by the graph:
issue normalization, Gate 1/2, scope verification, per-Case classification,
legal-version rollback and the read-only Formal AC tool.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bank_uat.governed_repair import (
    FALSE,
    NEED_HUMAN,
    PASS,
    SKIP_INVESTIGATION,
    INVESTIGATE,
    apply_case_classification,
    case_fingerprint,
    case_from_payload,
    classify_cases,
    gate1_decision,
    gate2_authorization,
    merge_case_issues,
    record_review_attempt,
    resolve_repair_basis,
    verify_authorized_repair,
)
from src.models.requirement import Requirement
from src.models.test_case import TestCase


def _requirement():
    return Requirement(
        requirement_id="REQ-001", title="Limit",
        description="单笔转账金额不得超过 50000 元。",
        acceptance_criteria=["单笔转账金额不得超过 50000 元。"],
        business_rules=["超过 50000 元必须拒绝。"])


def _case(case_id="AI-TC-001", steps=None, ac_ref="原文第1条"):
    return TestCase(
        test_case_id=case_id, requirement_id="REQ-001",
        scenario="transfer", preconditions=["account active"],
        test_data={"amount": "60000"}, test_steps=steps or [
            "enter amount", "submit", "verify rejection"],
        expected_result="The transfer is rejected.", test_type="Negative",
        priority="High", ac_ref=ac_ref)


def _issue(case, **overrides):
    data = {
        "requirement_id": "REQ-001",
        "test_case_id": case.test_case_id,
        "issue_type": "Vague Test Design",
        "description": "steps do not verify the limit",
        "suggestion": "assert the rejection message",
        "recommended_action": "rewrite",
        "target_fields": ["test_steps"],
        "uncertainty_kind": "NONE",
    }
    data.update(overrides)
    return data


class GovernedRepairCoreTests(unittest.TestCase):
    def test_merge_case_issues_uses_real_case_version_and_union_scope(self):
        case = _case()
        first = _issue(case, target_fields=["test_steps"])
        second = _issue(case, target_fields=["expected_result"],
                        uncertainty_kind="FORMAL_SOURCE_LOOKUP_NEEDED")
        merged = merge_case_issues(
            [first, second], case, round_number=1, run_id="run-1",
            requirement=_requirement())
        self.assertEqual(merged["case_version"], case_fingerprint(case))
        self.assertEqual(merged["target_fields"],
                         ["test_steps", "expected_result"])
        self.assertTrue(merged["requires_investigation"])
        self.assertEqual(merged["scope_source"], "REVIEWER_TARGET_FIELDS")

    def test_gate1_skips_when_formal_basis_is_sufficient(self):
        case, req = _case(), _requirement()
        issue = merge_case_issues(
            [_issue(case, uncertainty_kind="NONE")], case,
            round_number=1, run_id="run-1", requirement=req)
        gate1 = gate1_decision(
            issue, case, round_number=1, run_id="run-1",
            repair_history=None, formal_registry={"entries": {}},
            bank_mode=False, requirement=req, budget_used=0, budget_max=8,
            attempt_count=0, max_attempts=3, review_result={"passed": False})
        self.assertEqual(gate1["decision"], SKIP_INVESTIGATION)
        self.assertTrue(gate1["eligible"])
        self.assertTrue(gate1["basis"]["available"])

    def test_gate1_investigates_when_structured_uncertainty_exists(self):
        case, req = _case(), _requirement()
        issue = merge_case_issues(
            [_issue(case, uncertainty_kind=(
                "FORMAL_SOURCE_LOOKUP_NEEDED"))], case,
            round_number=1, run_id="run-1", requirement=req)
        gate1 = gate1_decision(
            issue, case, round_number=1, run_id="run-1",
            repair_history=None, formal_registry={"entries": {}},
            bank_mode=False, requirement=req, budget_used=0, budget_max=8,
            attempt_count=0, max_attempts=3, review_result={"passed": False})
        self.assertEqual(gate1["decision"], INVESTIGATE)
        self.assertTrue(gate1["eligible"])

    def test_gate1_requires_human_and_bank_formal_ac(self):
        case, req = _case(), _requirement()
        issue = merge_case_issues(
            [_issue(case, requires_human_confirmation=True)], case,
            round_number=1, run_id="run-1", requirement=req)
        gate1 = gate1_decision(
            issue, case, round_number=1, run_id="run-1",
            repair_history=None, formal_registry={"entries": {}},
            bank_mode=False, requirement=req, budget_used=0, budget_max=8,
            attempt_count=0, max_attempts=3)
        self.assertEqual(gate1["decision"], NEED_HUMAN)
        self.assertFalse(gate1["eligible"])

        case_no_ac = _case(ac_ref="")
        issue_no_ac = merge_case_issues(
            [_issue(case_no_ac)], case_no_ac, round_number=1,
            run_id="run-1", requirement=req)
        gate1_bank = gate1_decision(
            issue_no_ac, case_no_ac, round_number=1, run_id="run-1",
            repair_history=None, formal_registry={"entries": {}},
            bank_mode=True, requirement=req, budget_used=0, budget_max=8,
            attempt_count=0, max_attempts=3)
        self.assertEqual(gate1_bank["decision"], NEED_HUMAN)
        self.assertEqual(gate1_bank["reason"], "FORMAL_AC_NOT_MAPPED")

    def test_gate2_binds_run_case_version_round_scope_and_evidence(self):
        case, req = _case(), _requirement()
        issue = merge_case_issues(
            [_issue(case)], case, round_number=1, run_id="run-1",
            requirement=req)
        gate1 = gate1_decision(
            issue, case, round_number=1, run_id="run-1",
            repair_history=None, formal_registry={"entries": {}},
            bank_mode=False, requirement=req, budget_used=0, budget_max=8,
            attempt_count=0, max_attempts=3)
        gate2 = gate2_authorization(
            issue, case, gate1=gate1, round_number=1, run_id="run-1",
            investigation={"executed": False, "tool_trace": []},
            evidence_verification=None, previous_repair=None,
            remaining_budget=6, executed_action_fingerprints=[],
            bank_mode=False, requirement=req,
            formal_registry={"entries": {}})
        self.assertTrue(gate2["eligible"], gate2)
        auth = gate2["authorization"]
        self.assertEqual(auth["run_id"], "run-1")
        self.assertEqual(auth["case_id"], "AI-TC-001")
        self.assertEqual(auth["case_version"], case_fingerprint(case))
        self.assertEqual(auth["round"], 1)
        self.assertEqual(auth["allowed_fields"], ["test_steps"])
        self.assertTrue(auth["authorization_id"].startswith("AUTH-"))
        self.assertTrue(auth["action_fingerprint"])

        stale = dict(issue)
        stale["case_version"] = "stale-version"
        denied = gate2_authorization(
            stale, case, gate1=gate1, round_number=1, run_id="run-1",
            investigation={}, evidence_verification=None,
            previous_repair=None, remaining_budget=6,
            executed_action_fingerprints=[], bank_mode=False,
            requirement=req, formal_registry={"entries": {}})
        self.assertFalse(denied["eligible"])
        self.assertEqual(denied["eligibility_status"], "CASE_OR_VERSION_INVALID")

    def test_python_scope_rejection_blocks_unauthorized_change(self):
        before = _case()
        after = _case(steps=["enter amount", "submit", "verify rejection"])
        after.scenario = "unauthorized scenario rewrite"
        auth = {"allowed_fields": ["test_steps"]}
        check = verify_authorized_repair(before, after, auth)
        self.assertFalse(check["valid"])
        self.assertIn("scenario", check["unauthorized_fields"])

        allowed = _case(steps=[
            "enter amount", "submit limit check", "verify rejection"])
        good = verify_authorized_repair(before, allowed, auth)
        self.assertTrue(good["valid"], good)
        self.assertEqual(good["changed_fields"], ["test_steps"])

    def test_classification_pass_false_need_human_and_not_run(self):
        run_id = "run-classify"
        attempt_cases = {}
        for case_id in ("AI-TC-PASS", "AI-TC-FALSE", "AI-TC-LEGAL"):
            case = _case(case_id=case_id)
            attempt_cases[case_id] = case
        agent = {}
        # Attempt 0: PASS case is dual-pass; legal case validator passes;
        # FALSE case validator fails.
        review = {"passed": False, "issues": [{
            "test_case_id": "AI-TC-FALSE", "requirement_id": "REQ-001",
            "issue_type": "Vague Test Design", "description": "bad",
            "suggestion": "fix", "recommended_action": "rewrite",
            "target_fields": ["test_steps"]}, {
            "test_case_id": "AI-TC-LEGAL", "requirement_id": "REQ-001",
            "issue_type": "Vague Test Design", "description": "still vague",
            "suggestion": "fix", "recommended_action": "rewrite",
            "target_fields": ["test_steps"]}]}
        quality = [
            {"test_case_id": "AI-TC-PASS", "passed": True},
            {"test_case_id": "AI-TC-LEGAL", "passed": True},
            {"test_case_id": "AI-TC-FALSE", "passed": False},
        ]
        agent = record_review_attempt(
            agent, attempt=0, test_cases=list(attempt_cases.values()),
            review_result=review, quality_reports=quality,
            attempt_passed=False, python_passed=False, semantic_passed=False)
        # Three Repair rounds: FALSE validator always fails; LEGAL has one
        # failing round then a legal version exists (validator pass).
        for round_number in (1, 2, 3):
            cases = [_case(case_id="AI-TC-PASS"),
                     _case(case_id="AI-TC-FALSE",
                           steps=[f"bad {round_number}"]),
                     _case(case_id="AI-TC-LEGAL")]
            rounds = {str(round_number): {"repairs": [
                {"case_id": "AI-TC-FALSE", "status": "REPAIRED"},
                {"case_id": "AI-TC-LEGAL", "status": "REPAIRED"}]}}
            review = {"passed": False, "issues": [{
                "test_case_id": "AI-TC-FALSE", "requirement_id": "REQ-001",
                "issue_type": "Vague Test Design", "description": "bad",
                "suggestion": "fix", "recommended_action": "rewrite",
                "target_fields": ["test_steps"]}, {
                "test_case_id": "AI-TC-LEGAL", "requirement_id": "REQ-001",
                "issue_type": "Vague Test Design", "description": "still vague",
                "suggestion": "fix", "recommended_action": "rewrite",
                "target_fields": ["test_steps"]}]}
            quality = [
                {"test_case_id": "AI-TC-PASS", "passed": True},
                {"test_case_id": "AI-TC-LEGAL", "passed": round_number < 3},
                {"test_case_id": "AI-TC-FALSE", "passed": False},
            ]
            agent = record_review_attempt(
                agent, attempt=round_number, test_cases=cases,
                review_result=review, quality_reports=quality,
                attempt_passed=False, python_passed=False,
                semantic_passed=False, repair_agent_rounds=rounds)
        rows = classify_cases(
            agent, case_ids=list(attempt_cases),
            manual_review_ids=[])
        self.assertEqual(rows["AI-TC-PASS"]["classification"], PASS)
        self.assertEqual(rows["AI-TC-FALSE"]["classification"], FALSE)
        self.assertEqual(
            rows["AI-TC-FALSE"]["classification_reason"],
            "THREE_REPAIR_ROUNDS_VALIDATOR_FAILED_NO_LEGAL_VERSION")
        self.assertEqual(rows["AI-TC-LEGAL"]["classification"], NEED_HUMAN)
        self.assertTrue(rows["AI-TC-LEGAL"]["legal_version"])
        self.assertEqual(rows["AI-TC-FALSE"]["not_run_rounds"], [])

    def test_rollback_restores_the_legal_version_and_excludes_false(self):
        legal = _case(steps=["good a", "good b", "good c"])
        failing = _case(steps=[f"bad {i}" for i in range(6)])
        agent = {"cases": {
            "AI-TC-001": {
                "locked_version": "", "legal_version": case_fingerprint(legal),
                "legal_round": 2, "legal_snapshot": {
                    **{
                        "test_case_id": legal.test_case_id,
                        "requirement_id": legal.requirement_id,
                        "scenario": legal.scenario,
                        "preconditions": legal.preconditions,
                        "test_data": legal.test_data,
                        "test_steps": legal.test_steps,
                        "expected_result": legal.expected_result,
                        "test_type": legal.test_type,
                        "priority": legal.priority,
                        "ac_ref": legal.ac_ref,
                        "ac_reason": legal.ac_reason,
                    }}}},
        }
        rows = {
            "AI-TC-001": {
                "case_id": "AI-TC-001", "classification": NEED_HUMAN,
                "classification_reason": "BUSINESS_UNRESOLVED_WITH_LEGAL_VERSION",
                "legal_version": case_fingerprint(legal),
                "locked_version": "", "final_version": case_fingerprint(legal),
                "requirement_id": "REQ-001", "rounds": [],
            },
            "AI-TC-002": {
                "case_id": "AI-TC-002", "classification": FALSE,
                "classification_reason": "THREE_REPAIR_ROUNDS_VALIDATOR_FAILED",
                "legal_version": "", "locked_version": "",
                "final_version": case_fingerprint(failing),
                "requirement_id": "REQ-001", "rounds": [],
            },
        }
        applied = apply_case_classification(
            [failing, _case(case_id="AI-TC-002")], rows, agent)
        self.assertEqual([c.test_case_id for c in applied["final_cases"]],
                         ["AI-TC-001"])
        self.assertEqual(applied["final_cases"][0].test_steps,
                         legal.test_steps)
        self.assertEqual(applied["excluded_cases"][0]["case_id"],
                         "AI-TC-002")
        self.assertEqual(len(applied["rollbacks"]), 1)

    def test_need_human_without_legal_version_is_not_exported(self):
        row = {
            "case_id": "AI-TC-009", "requirement_id": "REQ-002",
            "classification": NEED_HUMAN,
            "classification_reason": "GATE_REFUSED_OR_MANUAL_REVIEW",
            "legal_version": "", "locked_version": "", "final_version": "",
            "rounds": [], "manual_review": True,
        }
        applied = apply_case_classification(
            [_case(case_id="AI-TC-009")],
            {"AI-TC-009": row}, {"cases": {}})
        self.assertEqual(applied["final_cases"], [])
        self.assertEqual(applied["excluded_cases"][0]["case_id"],
                         "AI-TC-009")
        self.assertEqual(
            applied["excluded_cases"][0]["classification"], NEED_HUMAN)

    def test_formal_ac_tool_is_read_only_and_requires_known_requirement(self):
        from bank_uat.react import BoundedBankReAct

        react = BoundedBankReAct(
            [{"requirement_id": "REQ-001",
              "description": "limit 50000"}],
            max_tool_rounds=2,
            formal_ac={"REQ-001": [
                {"index": 1, "text": "limit 50000",
                 "authority": "UPLOADED_REQUIREMENT_FORMAL_AC"}]})
        result = react.execute_tool(
            "read_formal_ac", {"requirement_id": "REQ-001", "ac_index": 1})
        self.assertEqual(result["authority"], "UPLOADED_REQUIREMENT_FORMAL_AC")
        self.assertEqual(result["count"], 1)
        self.assertEqual(react.execute_tool(
            "read_formal_ac", {"requirement_id": "REQ-404"}),
            {"error": "UNKNOWN_REQUIREMENT_ID"})
        self.assertEqual(react.execute_tool(
            "read_formal_ac", {"requirement_id": "REQ-001", "path": "/etc"}),
            {"error": "INVALID_TOOL_ARGUMENTS"})

    def test_gate_basis_rejects_unverified_formal_refs(self):
        case, req = _case(), _requirement()
        issue = merge_case_issues(
            [_issue(case, formal_evidence_refs=[{"ref": "FAKE|REQ-001"}])],
            case, round_number=1, run_id="run-1", requirement=req)
        basis = resolve_repair_basis(
            issue, case, req, formal_registry={"run_id": "run-1",
                                              "entries": {}},
            run_id="run-1", bank_mode=False)
        self.assertIn("ISSUE_EVIDENCE_REFS_REJECTED", basis["reason"])


if __name__ == "__main__":
    unittest.main()
