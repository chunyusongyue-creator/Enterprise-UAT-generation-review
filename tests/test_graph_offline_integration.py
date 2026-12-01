# -*- coding: utf-8 -*-
"""Offline production Graph smoke: real workflow, fake model/Reviewer.

This is deliberately NOT a fake Graph.  It exercises the actual
build_uat_workflow(), Generator, Python Quality, Reviewer routing and final
state.  No paid model request is made and no formal Excel is written.
"""
from __future__ import annotations

import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import build_uat_workflow
from src.models.requirement import Requirement

RUN_ID = "__dsh_graph_offline_integration"
RUN_DIR = Path("data/output/runs") / RUN_ID


class _FakeGeneratorClient:
    timeout = 1

    def generate_structured(self, prompt, schema):
        return {
            "test_cases": [{
                "requirement_id": "R1",
                "scenario": "successful submission with valid request",
                "preconditions": [
                    "customer account is active",
                    "request payload contains required fields"],
                "test_data": {
                    "request_id": "REQ-001",
                    "customer_id": "CUST-001",
                    "value": "100.00"},
                "test_steps": [
                    "open the request entry page",
                    "enter the valid request identifier",
                    "submit the request with all required fields",
                    "confirm the success message",
                    "verify the request status is accepted"],
                "expected_result": (
                    "The system accepts the valid request and records "
                    "the accepted status for the submitted request."),
                "test_type": "Positive",
                "priority": "High",
                "ac_ref": "1. Given a request, when submitted, then accepted.",
                "ac_reason": "covers AC1",
            }],
            "requirement_gaps": [],
        }


class _EmptyClient:
    timeout = 1


class GraphOfflineIntegrationTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(RUN_DIR, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(RUN_DIR, ignore_errors=True)

    def test_real_graph_generates_reviews_and_passes(self):
        requirement = Requirement(
            requirement_id="R1", title="R1",
            description="The system accepts a valid request.",
            acceptance_criteria=[
                "1. Given a request, when submitted, then accepted."],
            business_rules=[])
        reviewer = SimpleNamespace(
            client=_EmptyClient(),
            review=lambda **kwargs: {
                "passed": True,
                "uncovered_requirement_ids": [],
                "issues": [],
                "summary": "fake reviewer",
            },
        )
        graph = build_uat_workflow(
            AITestCaseGenerator(_FakeGeneratorClient()), reviewer,
            run_id=RUN_ID, formal_run=False)
        result = graph.invoke({"requirements": [requirement]})
        self.assertEqual(result.get("final_status"), "PASS")
        self.assertTrue(result.get("passed"))
        self.assertEqual(len(result.get("test_cases") or []), 1)
        self.assertEqual(
            result["test_cases"][0].requirement_id, "R1")
        self.assertEqual(
            result["test_cases"][0].ac_ref,
            "1. Given a request, when submitted, then accepted.")
        self.assertTrue(result["quality_reports"][0]["passed"])
        self.assertTrue(result["review_result"]["passed"])


if __name__ == "__main__":
    unittest.main()
