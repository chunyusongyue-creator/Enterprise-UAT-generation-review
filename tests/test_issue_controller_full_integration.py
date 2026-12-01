# -*- coding: utf-8 -*-
"""Real Controller -> real Bridge -> candidate commit, offline HTTP."""
from __future__ import annotations

import hashlib
import os
import unittest
import uuid
from pathlib import Path
from unittest import mock

from bank_uat.candidate_validation import validate_candidate_with_evidence
from bank_uat.issue_budget import IssueRequestBudget
from bank_uat.issue_controller import GlobalIssueController
from bank_uat.issue_escalation import run_early_issue_escalation
from bank_uat.planner import normalize_requirements
from bank_uat.repair_history import case_fingerprint
from bank_uat.validation import validate_cases
from src.analysis.test_case_quality_analyzer import TestCaseQualityAnalyzer
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import build_uat_workflow
from src.llm.direct_api_client import DirectAPIClient
from src.models.requirement import Requirement
from src.models.test_case import TestCase
from src.review.ai_test_case_reviewer import AITestCaseReviewer
from offline_ai_main_runner import _FakeOpenAI


class ControllerCommitIntegrationTests(unittest.TestCase):
    def setUp(self):
        os.environ.setdefault("DEEPSEEK_API_KEY", "offline-test-key")
        _FakeOpenAI.calls = []
        import openai
        self.patch = mock.patch.object(openai, "OpenAI", _FakeOpenAI)
        self.patch.start()
        self.run_id = f"CTRL-{uuid.uuid4().hex[:10]}"
        self.root = Path("data/output/runs") / f"__{self.run_id}"

    def tearDown(self):
        self.patch.stop()
        import shutil
        shutil.rmtree(self.root, ignore_errors=True)

    def test_real_controller_commits_candidate(self):
        ac_text = "1. Given a valid request, when submitted, then accepted."
        requirement = Requirement(
            requirement_id="R1", title="R1",
            description="The system accepts a valid request.",
            acceptance_criteria=[ac_text], business_rules=[])
        case = TestCase(
            test_case_id="TC-1", requirement_id="R1",
            scenario="valid scenario", preconditions=["active account"],
            test_data={"id": "1"}, test_steps=["submit invalid request"],
            expected_result=ac_text, test_type="Positive", priority="High",
            ac_ref="原文第1条", ac_reason="AC1")
        case.ac_reference_status = "MAPPED"
        before = case_fingerprint(case)

        client = DirectAPIClient(model="deepseek-v4.1-flash")
        budget = IssueRequestBudget(self.root, 6)
        client.request_budget_guard = lambda stage, rid="": budget.guard(
            "repair", rid)
        reviewer = AITestCaseReviewer(
            client=DirectAPIClient(model="deepseek-v4.1-flash"),
            batch_size=10, max_batch_retries=0, run_id=self.run_id)
        reviewer.client.request_budget_guard = (
            lambda stage, rid="": budget.guard("reviewer", rid))
        graph = build_uat_workflow(
            AITestCaseGenerator(client), reviewer,
            run_id=self.run_id, formal_run=False)
        controller = GlobalIssueController(self.root, self.run_id)
        registry = {
            "run_id": self.run_id,
            "entries": {
                "BASE|R1|AC|1": {
                    "ref": "BASE|R1|AC|1", "run_id": self.run_id,
                    "requirement_id": "R1", "source_type": "BASE",
                    "field": "acceptance_criteria", "text": ac_text,
                    "content_sha256": hashlib.sha256(
                        ac_text.encode("utf-8")).hexdigest(), "approved": True,
                },
            },
        }
        issue = {
            "issue_id": "ISS-1", "test_case_id": "TC-1",
            "requirement_id": "R1", "recommended_action": "rewrite",
            "target_fields": ["test_steps"],
            "uncertainty_kind": "FORMAL_CONSTRAINT_INTERPRETATION",
        }

        def validator(candidate):
            return validate_candidate_with_evidence(
                candidate, [requirement])

        def repairer(item, evidence):
            return graph.repair_issue_for_controller(
                item, evidence, [requirement], [case])

        result = run_early_issue_escalation(
            issue_controller=controller,
            final_cases=[case],
            review_result={"issues": [issue]},
            repair_history={"events": [{
                "case_id": "TC-1", "requirement_id": "R1",
                "repair_executed": True, "reviewer_rechecked": True,
                "reviewer_result": "FAIL", "after_fingerprint": before,
                "changed_fields": ["expected_result"],
                "change_record_verified": True,
                "previous_repair_evidence_available": False,
            }]},
            formal_registry=registry,
            run_id=self.run_id,
            enabled=True,
            investigate=lambda item: {
                "status": "COMPLETED", "summary": "formal evidence",
                "tool_trace": [{
                    "tool": "read_requirement",
                    "observation": {
                        "requirement_id": "R1",
                        "source_text": ac_text,
                    },
                }],
                "verified_tool_observations": 1,
                "target_issue_id": "ISS-1",
                "proposed_change_fields": ["test_steps"],
                "proposal_status": "CANDIDATE",
            },
            repairer=repairer,
            validator=validator,
            quality=lambda candidate: TestCaseQualityAnalyzer.analyze(
                candidate),
            run_dir=self.root,
            repair_execution_enabled=True,
            request_budget=budget,
            repair_budget_guard=lambda stage, rid="": budget.guard(
                "repair", rid),
            reviewer_budget_guard=lambda stage, rid="": budget.guard(
                "reviewer", rid),
            request_budget_enforceable=True,
        )
        record = controller.load()["issues"][0]
        self.assertEqual(record["status"], "COMMITTED", record)
        self.assertEqual(record["before_case_version"], before)
        self.assertNotEqual(record["after_case_version"], before)
        self.assertEqual(result["final_cases"][0].test_case_id, "TC-1")
        self.assertEqual(result["final_cases"][0].requirement_id, "R1")
        self.assertEqual(result["final_cases"][0].test_steps, [
            "open the request entry page",
            "enter the valid request identifier",
            "submit the request with all required fields",
            "confirm the success message",
            "verify the request status is accepted",
        ])
        self.assertEqual(budget.used(), 2)
        self.assertEqual(budget.reserved(), 0)
        self.assertEqual(len(_FakeOpenAI.calls), 2)
        post_commit = validate_candidate_with_evidence(
            result["final_cases"][0], [requirement])
        self.assertTrue(post_commit["passed"], post_commit)

        from openpyxl import load_workbook
        from src.analysis.coverage_analyzer import CoverageAnalyzer
        from src.analysis.traceability_builder import TraceabilityBuilder
        from src.export.excel_exporter import ExcelExporter
        from src.graph.uat_workflow import build_final_ac_coverage
        from bank_uat.final_gate import evaluate_final_gate
        from bank_uat.enhancement_integrity import (
            evaluate_enhancement_integrity,
        )
        committed = result["final_cases"][0]
        formal_coverage = build_final_ac_coverage(
            [requirement], [committed], run_id=self.run_id)
        self.assertEqual(
            formal_coverage.get("candidate_coverage_status"),
            "CANDIDATE_COVERAGE_COMPLETE")
        integrity = evaluate_enhancement_integrity(
            [requirement], [requirement],
            document_text=requirement.description,
            source_versions={"run_id": self.run_id})
        self.assertIn(integrity.get("overall_status"),
                      {"PASS", "NEEDS_REVIEW"},
                      integrity.get("global_reasons"))
        expected_gate = ("PASS" if integrity.get("overall_status") == "PASS"
                         else "NEEDS_REVIEW")
        traceability = TraceabilityBuilder.build(
            [requirement], [committed])
        gate = evaluate_final_gate(
            run_id=self.run_id,
            integrity_report=integrity,
            ac_identity_report=integrity.get("ac_identity"),
            final_ac_coverage=formal_coverage,
            graph_passed=True,
            graph_final_status="PASS",
            review_result={"passed": True},
            quality_reports=[{"passed": True}],
            validator_final_report=post_commit,
            final_test_cases=[committed],
        )
        self.assertEqual(gate.get("gate_status"), expected_gate,
                         gate.get("blocking_reasons"))
        xlsx = self.root / "UAT_Final.xlsx"
        coverage = CoverageAnalyzer.calculate([requirement], [committed])
        ExcelExporter.export([committed], coverage, traceability, xlsx)
        workbook = load_workbook(xlsx)
        sheet = workbook["UAT Test Cases"]
        self.assertEqual(sheet.max_column, 10)
        self.assertEqual(sheet.cell(2, 1).value, "TC-1")
        self.assertEqual(sheet.cell(2, 2).value, "R1")
        self.assertIn("submit the request", sheet.cell(2, 6).value)


if __name__ == "__main__":
    unittest.main()
