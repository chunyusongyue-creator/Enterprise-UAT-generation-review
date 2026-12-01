# -*- coding: utf-8 -*-
"""Early Issue ReAct orchestration tests; no API calls."""
from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from bank_uat.issue_controller import GlobalIssueController
from bank_uat.issue_escalation import run_early_issue_escalation
from bank_uat.issue_budget import IssueRequestBudget
from bank_uat.repair_history import case_fingerprint
from src.models.test_case import TestCase


class EarlyEscalationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__early_escalation_test")
        shutil.rmtree(self.root, ignore_errors=True)
        self.controller = GlobalIssueController(
            self.root, "RUN-1", max_model_calls=2)
        self.calls = []

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run(self, *, enabled=True, issues=None):
        return run_early_issue_escalation(
            issue_controller=self.controller,
            final_cases=[],
            review_result={"issues": issues or []},
            repair_history={"events": []},
            formal_registry={
                "run_id": "RUN-1", "entries": {}},
            run_id="RUN-1",
            enabled=enabled,
            investigate=lambda issue: self.calls.append(issue) or {
                "summary": "mock"},
        )

    def test_initial_reviewer_failure_without_history_does_not_investigate(self):
        result = self._run(issues=[{
            "issue_id": "ISS-1",
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "recommended_action": "rewrite",
            "target_fields": ["test_steps"],
        }])
        self.assertEqual(result["submitted"], 1)
        self.assertEqual(result["investigated"], 0)
        self.assertEqual(self.calls, [])
        issue = self.controller.load()["issues"][0]
        self.assertEqual(issue["status"], "NOT_ELIGIBLE")

    def test_disabled_does_not_investigate(self):
        result = self._run(enabled=False, issues=[{
            "issue_id": "ISS-1",
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "recommended_action": "rewrite",
        }])
        self.assertEqual(result["investigated"], 0)
        self.assertEqual(self.calls, [])

    def test_manual_review_is_left_to_late_audit(self):
        result = self._run(issues=[{
            "issue_id": "ISS-1",
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "recommended_action": "manual_review",
        }])
        self.assertEqual(result["submitted"], 0)
        self.assertEqual(result["investigated"], 0)

    def test_structured_uncertainty_and_reviewed_history_can_investigate(self):
        case = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="s",
            preconditions=[], test_data={}, test_steps=["s"],
            expected_result="e", test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="base")
        case.ac_reference_status = "MAPPED"
        version = case_fingerprint(case)
        issue = {
            "issue_id": "ISS-1",
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "recommended_action": "rewrite",
            "target_fields": ["test_steps"],
            "uncertainty_kind": "FORMAL_CONSTRAINT_INTERPRETATION",
            "unresolved_constraint_hint": "verify execution order",
        }
        result = run_early_issue_escalation(
            issue_controller=self.controller,
            final_cases=[case],
            review_result={"issues": [issue]},
            repair_history={"events": [{
                "case_id": "TC-1",
                "requirement_id": "R",
                "repair_executed": True,
                "reviewer_rechecked": True,
                "reviewer_result": "FAIL",
                "after_fingerprint": version,
            }]},
            formal_registry={"run_id": "RUN-1", "entries": {}},
            run_id="RUN-1",
            enabled=True,
            investigate=lambda item: self.calls.append(item) or {
                "summary": "mock"},
        )
        self.assertEqual(result["investigated"], 1)
        self.assertEqual(len(self.calls), 1)
        record = self.controller.load()["issues"][0]
        self.assertTrue(record["escalation_gate"][
            "investigable_uncertainty_confirmed"])
        self.assertEqual(record["status"], "ELIGIBLE")

    def test_early_gate2_positive_uses_formal_registry_and_proposal(self):
        from bank_uat.issue_controller import GlobalIssueController
        controller = GlobalIssueController(
            self.root, "RUN-EARLY-2", max_model_calls=3)
        case = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="s",
            preconditions=[], test_data={}, test_steps=["s"],
            expected_result="e", test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="base")
        case.ac_reference_status = "MAPPED"
        version = case_fingerprint(case)
        registry = {
            "run_id": "RUN-EARLY-2",
            "entries": {
                "BASE|R|DESCRIPTION": {
                    "ref": "BASE|R|DESCRIPTION",
                    "run_id": "RUN-EARLY-2",
                    "requirement_id": "R",
                    "source_type": "BASE",
                    "field": "description",
                    "text": "Base business fact",
                    "content_sha256": "sha",
                    "approved": True,
                },
            },
        }
        issue = {
            "issue_id": "ISS-1",
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "recommended_action": "rewrite",
            "target_fields": ["test_steps"],
            "uncertainty_kind": "FORMAL_CONSTRAINT_INTERPRETATION",
        }
        result = run_early_issue_escalation(
            issue_controller=controller,
            final_cases=[case],
            review_result={"issues": [issue]},
            repair_history={"events": [{
                "case_id": "TC-1",
                "requirement_id": "R",
                "repair_executed": True,
                "reviewer_rechecked": True,
                "reviewer_result": "FAIL",
                "after_fingerprint": version,
                "changed_fields": ["expected_result"],
                "change_record_verified": True,
                "previous_repair_evidence_available": False,
            }]},
            formal_registry=registry,
            run_id="RUN-EARLY-2",
            enabled=True,
            investigate=lambda item: {
                "status": "COMPLETED",
                "summary": "formal evidence",
                "tool_trace": [{
                    "tool": "read_requirement",
                    "observation": {
                        "requirement_id": "R",
                        "source_text": "Base business fact",
                    },
                }],
                "verified_tool_observations": 1,
                "target_issue_id": "ISS-1",
                "proposed_change_fields": ["test_steps"],
                "proposal_status": "CANDIDATE",
            },
        )
        record = controller.load()["issues"][0]
        self.assertEqual(result["investigated"], 1)
        self.assertTrue(record["second_repair_eligible"],
                        record.get("second_repair_gate"))
        self.assertTrue(record["second_repair_gate"]["eligible"])

    def test_controlled_execution_records_candidate_without_final_commit(self):
        from bank_uat.issue_controller import GlobalIssueController
        controller = GlobalIssueController(
            self.root, "RUN-EARLY-3", max_model_calls=3)
        before = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="before",
            preconditions=[], test_data={}, test_steps=["before"],
            expected_result="before", test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="base")
        before.ac_reference_status = "MAPPED"
        after = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="before",
            preconditions=[], test_data={}, test_steps=["after"],
            expected_result="before", test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="base")
        after.ac_reference_status = "MAPPED"
        registry = {
            "run_id": "RUN-EARLY-3",
            "entries": {"BASE|R|DESCRIPTION": {
                "ref": "BASE|R|DESCRIPTION", "run_id": "RUN-EARLY-3",
                "requirement_id": "R", "source_type": "BASE",
                "field": "description", "text": "Base business fact",
                "content_sha256": "sha", "approved": True}},
        }
        issue = {
            "issue_id": "ISS-1", "test_case_id": "TC-1",
            "requirement_id": "R", "recommended_action": "rewrite",
            "target_fields": ["test_steps"],
            "uncertainty_kind": "FORMAL_CONSTRAINT_INTERPRETATION",
        }
        calls = []
        request_budget = IssueRequestBudget(self.root, 3)
        result = run_early_issue_escalation(
            issue_controller=controller,
            final_cases=[before],
            review_result={"issues": [issue]},
            repair_history={"events": [{
                "case_id": "TC-1", "requirement_id": "R",
                "repair_executed": True, "reviewer_rechecked": True,
                "reviewer_result": "FAIL",
                "after_fingerprint": case_fingerprint(before),
                "changed_fields": ["expected_result"],
                "change_record_verified": True,
                "previous_repair_evidence_available": False,
            }]},
            formal_registry=registry,
            run_id="RUN-EARLY-3",
            enabled=True,
            investigate=lambda item: {
                "status": "COMPLETED", "summary": "formal evidence",
                "tool_trace": [{
                    "tool": "read_requirement",
                    "observation": {"requirement_id": "R",
                                    "source_text": "Base business fact"}}],
                "verified_tool_observations": 1,
                "target_issue_id": "ISS-1",
                "proposed_change_fields": ["test_steps"],
                "proposal_status": "CANDIDATE",
            },
            repairer=lambda item, evidence: calls.append(
                item["issue_id"]) or {
                    "action_status": "OBSERVED_PASS",
                    "case": after,
                    "reviewer": {"passed": True, "issues": []},
                    "before_version": case_fingerprint(before),
                    "after_version": case_fingerprint(after),
                },
            validator=lambda candidate: {"passed": True},
            quality=lambda candidate: {"passed": True},
            run_dir=self.root,
            repair_execution_enabled=True,
            request_budget=request_budget,
            repair_budget_guard=request_budget.guard,
            reviewer_budget_guard=(
                lambda stage, rid="": request_budget.guard(
                    "reviewer", rid)),
            request_budget_enforceable=True,
        )
        record = controller.load()["issues"][0]
        self.assertEqual(result["investigated"], 1)
        self.assertEqual(calls, [record["issue_id"]])
        self.assertEqual(record["status"], "COMMITTED")
        self.assertNotEqual(record["status"], "RESOLVED")
        self.assertEqual(result["final_cases"][0].test_steps, ["after"])
        action_file = self.root / "issue_repair_actions.json"
        self.assertTrue(action_file.is_file())


class EarlyOrderingSourceTests(unittest.TestCase):
    def test_legacy_early_escalation_is_retired_before_coverage_feedback(self):
        source = Path("ai_main.py").read_text(encoding="utf-8")
        retired = source.index(
            "# Legacy post-batch escalation is retired")
        coverage_feedback = source.index("# Coverage Feedback Loop")
        coverage_analysis = source.index("# 17. Coverage Analysis")
        traceability = source.index("# 18. Traceability Matrix")
        self.assertNotIn("_early_issue_result = run_early_issue_escalation(",
                         source)
        self.assertLess(retired, coverage_feedback)
        self.assertLess(retired, coverage_analysis)
        self.assertLess(retired, traceability)

    def test_late_controller_reuses_early_controller(self):
        source = Path("ai_main.py").read_text(encoding="utf-8")
        self.assertIn("_early_issue_controller", source)
        self.assertIn("not _record.get(\"escalation_gate\")", source)
        self.assertIn("not _record.get(\"last_investigation\")", source)


if __name__ == "__main__":
    unittest.main()
