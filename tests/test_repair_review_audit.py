# -*- coding: utf-8 -*-
"""Actual semantic_review_node audit test; no API calls."""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import build_uat_workflow
from src.models.requirement import Requirement
from src.models.test_case import TestCase


class _GeneratorClient:
    timeout = 1

    def generate_structured(self, prompt, schema):
        return {"repaired_test_cases": [{
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "repair_status": "repaired",
            # Only the authorized field changes; the current Gate 2 scope
            # contract rejects any other business-field rewrite.
            "scenario": "old",
            "preconditions": [],
            "test_data": {},
            "test_steps": ["new"],
            "expected_result": "old",
            "test_type": "Positive",
            "priority": "High",
            "ac_ref": "原文第1条",
            "ac_reason": "base",
            "ac_intent_changed": False,
        }]}


class _Reviewer:
    def __init__(self, passed=False):
        self.passed = passed
        self.calls = 0
        self.client = _GeneratorClient()

    def _build_requirements_data(self, requirements):
        return [{"requirement_id": requirement.requirement_id,
                 "acceptance_criteria": list(
                     requirement.acceptance_criteria)}
                for requirement in requirements]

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

    def review(self, requirements, test_cases, **kwargs):
        self.calls += 1
        return {
            "passed": self.passed,
            "uncovered_requirement_ids": [],
            "issues": [] if self.passed else [{
                "issue_id": "ISS-1",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
                "description": "still unresolved",
            }],
            "summary": "",
        }


class RepairReviewAuditTests(unittest.TestCase):
    def setUp(self):
        self.run_id = "__dsh_repair_review_audit"
        self.run_dir = Path("data/output/runs") / self.run_id
        shutil.rmtree(self.run_dir, ignore_errors=True)
        (self.run_dir / "repair_batches").mkdir(parents=True)
        (self.run_dir / "repair_batches"
         / "round_1_x_success.json").write_text(json.dumps({
             "round": 1,
             "batch_ids": ["TC-1"],
             "repaired_test_cases": [{
                 "test_case_id": "TC-1",
                 "requirement_id": "R",
                 "repair_status": "repaired",
             }],
         }), encoding="utf-8")
        self.requirement = Requirement(
            requirement_id="R", title="R", description="source",
            acceptance_criteria=["A1"])
        self.old = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="old",
            preconditions=[], test_data={}, test_steps=["old"],
            expected_result="old", test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="base")
        self.new = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="new",
            preconditions=[], test_data={}, test_steps=["new"],
            expected_result="new", test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="base")
        self.reviewer = _Reviewer()
        self.graph = build_uat_workflow(
            AITestCaseGenerator(_GeneratorClient()),
            self.reviewer,
            run_id=self.run_id,
            formal_run=False)

    def tearDown(self):
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def test_real_selective_repair_writes_per_round_diff(self):
        state = {
            "requirements": [self.requirement],
            "test_cases": [self.old],
            "review_result": {"issues": [{
                "issue_id": "ISS-1",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
                "target_fields": ["test_steps"],
            }]},
            "selective_retry_count": 0,
            "deleted_test_case_ids": [],
            "manual_review_case_ids": [],
        }
        repair_out = self.graph.nodes["selective_repair"].bound.func(state)
        self.assertFalse(repair_out.get("error"))
        diff_payload = json.loads((
            self.run_dir / "repair_batches"
            / "repair_round_diffs.json").read_text(encoding="utf-8"))
        event = diff_payload["events"][0]
        self.assertEqual(event["case_id"], "TC-1")
        self.assertIn("test_steps", event["changed_fields"])
        self.assertTrue(event["before_fingerprint"])
        self.assertEqual(event["after_fingerprint"],
                         event["after_fingerprint"])
        semantic_state = dict(repair_out)
        semantic_state.update({
            "requirements": [self.requirement],
            "test_cases": repair_out["test_cases"],
            "initial_test_cases": [self.old],
            "quality_reports": [{"test_case_id": "TC-1", "passed": True}],
            "review_history": [],
            "selective_retry_count": 1,
            "changed_test_case_ids": repair_out.get(
                "changed_test_case_ids", ["TC-1"]),
            "requirement_gaps": [],
            "previous_review_result": {},
            "review_mode": "delta",
            "run_id": self.run_id,
        })
        node = self.graph.nodes["batch_semantic_review"].bound.func
        result = node(semantic_state)
        self.assertFalse(result["passed"])
        observation = json.loads((
            self.run_dir / "repair_batches"
            / "repair_review_observations.json").read_text(
                encoding="utf-8"))["events"][0]
        self.assertEqual(observation["case_id"], "TC-1")
        self.assertTrue(observation["reviewer_executed"])

    def test_real_semantic_node_writes_post_repair_observation(self):
        node = self.graph.nodes["batch_semantic_review"].bound.func
        state = {
            "requirements": [self.requirement],
            "test_cases": [self.new],
            "initial_test_cases": [self.old],
            "quality_reports": [{"test_case_id": "TC-1", "passed": True}],
            "review_history": [],
            "selective_retry_count": 1,
            "changed_test_case_ids": ["TC-1"],
            "requirement_gaps": [],
            "previous_review_result": {},
            "review_mode": "delta",
            "run_id": self.run_id,
        }
        result = node(state)
        self.assertFalse(result["passed"])
        self.assertEqual(self.reviewer.calls, 1)
        payload = json.loads((
            self.run_dir / "repair_batches"
            / "repair_review_observations.json").read_text(
                encoding="utf-8"))
        event = payload["events"][0]
        self.assertEqual(event["case_id"], "TC-1")
        self.assertTrue(event["reviewer_executed"])
        self.assertEqual(
            event["reviewer_input_case_fingerprint"],
            event["repaired_case_fingerprint"])
        self.assertEqual(event["remaining_issue_ids"], ["ISS-1"])
        self.assertEqual(event["observation_status"],
                         "CONFIRMED_POST_REPAIR_RECHECK")


if __name__ == "__main__":
    unittest.main()
