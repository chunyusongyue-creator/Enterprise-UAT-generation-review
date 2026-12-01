# -*- coding: utf-8 -*-
"""Real Repair Bridge + real Reviewer + real DirectAPIClient, fake HTTP."""
from __future__ import annotations

import os
import unittest
import uuid
from unittest import mock

from bank_uat.issue_budget import IssueRequestBudget
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import build_uat_workflow
from src.llm.direct_api_client import DirectAPIClient
from src.models.requirement import Requirement
from src.models.test_case import TestCase
from src.review.ai_test_case_reviewer import AITestCaseReviewer
from offline_ai_main_runner import _FakeOpenAI


class ReviewerBudgetIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("DEEPSEEK_API_KEY", "offline-test-key")
        _FakeOpenAI.calls = []
        import openai
        self.patch = mock.patch.object(openai, "OpenAI", _FakeOpenAI)
        self.patch.start()
        self.root = "data/output/runs/__reviewer_budget_integration"
        self.run_id = f"RB-{uuid.uuid4().hex[:10]}"
        self.budget = IssueRequestBudget(self.root, 2)

    def tearDown(self):
        self.patch.stop()
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_bridge_repair_and_reviewer_consume_protected_budget(self):
        requirement = Requirement(
            requirement_id="R1", title="R1",
            description="The system accepts a valid request.",
            acceptance_criteria=[
                "1. Given a valid request, when submitted, then accepted."],
            business_rules=[])
        case = TestCase(
            test_case_id="TC-1", requirement_id="R1",
            scenario="valid scenario",
            preconditions=["active account"],
            test_data={"id": "1"},
            test_steps=["submit invalid request"],
            expected_result=(
                "1. Given a valid request, when submitted, then accepted."),
            test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="AC1")
        client = DirectAPIClient(
            model="deepseek-v4.1-flash",
            request_budget_guard=lambda stage, rid="": (
                self.budget.guard("repair", rid)))
        reviewer = AITestCaseReviewer(
            client=DirectAPIClient(
                model="deepseek-v4.1-flash",
                request_budget_guard=lambda stage, rid="": (
                    self.budget.guard("reviewer", rid))),
            batch_size=10, max_batch_retries=0, run_id=self.run_id)
        graph = build_uat_workflow(
            AITestCaseGenerator(client), reviewer,
            run_id=self.run_id, formal_run=False)
        issue = {
            "issue_id": "ISS-1", "test_case_id": "TC-1",
            "requirement_id": "R1", "recommended_action": "rewrite",
            "issue_type": "Vague Test Design",
            "detail": {"target_fields": ["test_steps"]},
        }
        self.assertTrue(self.budget.protect_reviewer(1)["allowed"])
        result = graph.repair_issue_for_controller(
            issue, {"summary": "fix"}, [requirement], [case])
        self.assertEqual(result.get("action_status"), "OBSERVED_PASS",
                         result)
        self.assertEqual(result.get("ac_ref"), "原文第1条", result)
        self.assertEqual(result.get("ac_ref_status"), "MAPPED", result)
        self.assertEqual(len(_FakeOpenAI.calls), 2)
        self.assertEqual(self.budget.used(), 2)
        self.assertEqual(self.budget.reserved(), 0)

    def test_budget_one_cannot_start_repair(self):
        budget = IssueRequestBudget(self.root, 1)
        self.assertFalse(budget.protect_reviewer(
            1, reserve_repair=1)["allowed"])
        self.assertEqual(budget.remaining(), 1)
        self.assertEqual(budget.reserved(), 0)


if __name__ == "__main__":
    unittest.main()
