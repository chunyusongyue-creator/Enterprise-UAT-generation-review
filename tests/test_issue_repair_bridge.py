# -*- coding: utf-8 -*-
"""Mock bridge test: Issue input to existing Selective Repair core."""
from __future__ import annotations

import shutil
import unittest
from pathlib import Path

from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import build_uat_workflow
from src.models.requirement import Requirement
from src.models.test_case import TestCase
from bank_uat.issue_controller import GlobalIssueController


class _FakeClient:
    timeout = 1

    def __init__(self):
        self.calls = 0

    def generate_structured(self, prompt, schema):
        self.calls += 1
        return {"repaired_test_cases": [{
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "repair_status": "repaired",
            "scenario": "旧场景",
            "preconditions": [],
            "test_data": {},
            "test_steps": ["修复后的步骤"],
            "expected_result": "旧预期",
            "test_type": "Positive",
            "priority": "High",
            "ac_ref": "原文第2条",
            "ac_reason": "same target",
            "ac_intent_changed": False,
        }]}


class _FakeReviewer:
    def _build_requirements_data(self, requirements):
        return [{
            "requirement_id": requirement.requirement_id,
            "acceptance_criteria": list(
                requirement.acceptance_criteria),
        } for requirement in requirements]

    def _build_test_cases_data(self, test_cases):
        return [{
            "test_case_id": case.test_case_id,
            "requirement_id": case.requirement_id,
            "scenario": case.scenario,
            "preconditions": list(case.preconditions or []),
            "test_data": dict(case.test_data or {}),
            "test_steps": list(case.test_steps or []),
            "expected_result": case.expected_result,
            "test_type": case.test_type,
            "priority": case.priority,
            "ac_ref": str(getattr(case, "ac_ref", "") or ""),
            "ac_reason": str(getattr(case, "ac_reason", "") or ""),
        } for case in test_cases]

    def review(self, requirements, test_cases,
               changed_test_case_ids=None):
        return {"passed": True, "issues": []}


class IssueRepairBridgeTests(unittest.TestCase):
    def setUp(self):
        self.run_id = "__dsh_issue_repair_bridge"
        self.run_dir = Path("data/output/runs") / self.run_id
        shutil.rmtree(self.run_dir, ignore_errors=True)
        self.addCleanup(shutil.rmtree, self.run_dir, True)
        self.requirement = Requirement(
            requirement_id="R",
            title="R",
            description="source",
            acceptance_criteria=["A1", "A2"],
        )
        self.case = TestCase(
            test_case_id="TC-1",
            requirement_id="R",
            scenario="旧场景",
            preconditions=[],
            test_data={},
            test_steps=["旧步骤"],
            expected_result="旧预期",
            test_type="Positive",
            priority="High",
            ac_ref="原文第2条",
            ac_reason="same target",
        )
        self.client = _FakeClient()
        self.graph = build_uat_workflow(
            AITestCaseGenerator(self.client),
            _FakeReviewer(),
            run_id=self.run_id,
            formal_run=False,
        )

    def test_adapter_calls_existing_repair_and_observes_reviewer(self):
        result = self.graph.repair_issue_for_controller(
            {
                "issue_id": "ISS-1",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
                "detail": {"target_fields": ["test_steps"]},
            },
            {"summary": "target mismatch"},
            [self.requirement],
            [self.case],
        )
        self.assertEqual(result["action_status"], "OBSERVED_PASS",
                         result.get("stop_reason"))
        self.assertEqual(self.client.calls, 1)
        self.assertNotEqual(result["before_version"],
                            result["after_version"])
        self.assertEqual(result["ac_ref"], "原文第2条")
        self.assertEqual(
            result["reviewer"].get("passed"), True)

    def test_unsupported_delete_has_no_repair_call(self):
        result = self.graph.repair_issue_for_controller(
            {
                "issue_id": "ISS-2",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "delete",
            },
            {"summary": "remove"},
            [self.requirement],
            [self.case],
        )
        self.assertEqual(result["action_status"], "NO_SAFE_ACTION")
        self.assertEqual(self.client.calls, 0)

    def test_missing_case_has_no_repair_call(self):
        result = self.graph.repair_issue_for_controller(
            {
                "issue_id": "ISS-3",
                "test_case_id": "MISSING",
                "requirement_id": "R",
                "recommended_action": "rewrite",
            },
            {"summary": "missing"},
            [self.requirement],
            [self.case],
        )
        self.assertEqual(result["stop_reason"], "CASE_NOT_FOUND")
        self.assertEqual(self.client.calls, 0)

    def test_missing_target_fields_is_default_denied(self):
        result = self.graph.repair_issue_for_controller(
            {
                "issue_id": "ISS-MISS",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
            },
            {"summary": "target mismatch"},
            [self.requirement],
            [self.case],
        )
        self.assertEqual(result["action_status"], "NO_SAFE_ACTION")
        self.assertEqual(result["stop_reason"], "FIELD_SCOPE_VIOLATION")
        self.assertEqual(result["allowed_fields"], [])
        self.assertEqual(result["unauthorized_fields"], ["test_steps"])

    def test_unauthorized_field_change_is_rejected(self):
        result = self.graph.repair_issue_for_controller(
            {
                "issue_id": "ISS-UNAUTH",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
                "detail": {"target_fields": ["scenario"]},
            },
            {"summary": "target mismatch"},
            [self.requirement],
            [self.case],
        )
        self.assertEqual(result["action_status"], "NO_SAFE_ACTION")
        self.assertEqual(result["stop_reason"], "FIELD_SCOPE_VIOLATION")
        self.assertEqual(result["unauthorized_fields"], ["test_steps"])
        self.assertEqual(result["allowed_fields"], ["scenario"])

    def test_controller_full_mock_closure_resolves_only_after_review(self):
        controller = GlobalIssueController(
            self.run_dir, self.run_id, max_model_calls=2)
        issue = controller.submit(
            stage="reviewer",
            issue_type="STEP_EXPECT_CONTRADICTION",
            target_id="TC-1",
            requirement_id="R",
            evidence="expected mismatch",
            detail={"target_fields": ["test_steps"]},
        )
        observed = {}

        def repairer(controller_issue, evidence):
            bridge_issue = dict(controller_issue)
            bridge_issue["test_case_id"] = "TC-1"
            bridge_issue["recommended_action"] = "rewrite"
            return self.graph.repair_issue_for_controller(
                bridge_issue, evidence,
                [self.requirement], [self.case])

        def observer(controller_issue, evidence, repaired):
            observed["repair"] = repaired
            repaired["validator"] = {"passed": True, "counts": {
                "PASS": 1, "FAIL": 0, "NEEDS_EVIDENCE": 0}}
            repaired["resolved"] = (
                repaired.get("action_status") == "OBSERVED_PASS"
                and repaired["reviewer"].get("passed") is True)
            return repaired

        done = controller.handle(
            issue,
            investigator=lambda item: {"summary": "target mismatch"},
            repairer=repairer,
            observer=observer,
        )
        self.assertEqual(done["status"], "RESOLVED")
        self.assertTrue(done["action_executed"])
        self.assertEqual(done["review_result"], {"passed": True, "issues": []})
        self.assertEqual(done["validation_result"]["passed"], True)
        self.assertEqual(observed["repair"]["ac_ref"], "原文第2条")
        self.assertEqual(self.client.calls, 1)


if __name__ == "__main__":
    unittest.main()
