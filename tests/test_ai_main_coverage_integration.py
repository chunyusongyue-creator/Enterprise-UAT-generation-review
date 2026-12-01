# -*- coding: utf-8 -*-
"""Integration-level validation of ai_main's Coverage Feedback block.

The block is extracted from ai_main.py (the script cannot be imported safely),
then executed with the same real coverage/normalizer/quality functions and
mocked Generator/Reviewer/Validator boundaries.  No API is called.
"""
from __future__ import annotations

import ast
import copy
import json
import tempfile
import unittest
from pathlib import Path

from src.graph.uat_workflow import (
    _normalize_ac_batch_references,
    build_final_ac_coverage,
)
from src.models.requirement import Requirement
from src.models.test_case import TestCase
from bank_uat.final_gate import evaluate_final_gate, PASS


def _req():
    requirement = Requirement(
        requirement_id="R-1",
        title="R-1",
        description="Base business evidence for R-1",
        acceptance_criteria=[f"AC {i}" for i in range(1, 61)],
    )
    requirement.formal_ac_identity = [
        {"index": i, "source": "BASE", "text": f"AC {i}"}
        for i in range(1, 61)]
    return requirement


def _case(index, case_id=None):
    return TestCase(
        test_case_id=case_id or f"TC-{index}",
        requirement_id="R-1",
        scenario=f"业务场景 {index} 的完整描述",
        preconditions=["客户已登录", "业务状态有效"],
        test_data=f"业务数据 {index}",
        test_steps=["进入业务页面", "提交有效业务请求", "核对处理结果"],
        expected_result=f"按照正式业务规则处理并返回结果 {index}",
        test_type="Positive",
        priority="High",
        ac_ref=f"原文第{index}条",
        ac_reason="Base AC explicit",
    )


def _coverage(cases):
    return build_final_ac_coverage(
        [_req()], cases, require_formal_identity=True)


class CoverageIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.source = Path("ai_main.py").read_text(encoding="utf-8")
        tree = ast.parse(self.source)
        block = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "_coverage_feedback_enabled")
        segment = ast.get_source_segment(self.source, block)
        self.code = "coverage_feedback_report = None\n" + segment
        self.cases = [_case(i) for i in range(1, 56)]
        self.initial_snapshot = [
            (case.test_case_id, case.ac_ref) for case in self.cases]
        self.calls = {"generate": 0, "review": 0}
        self.review_passed = True
        self.validator_fail = False
        self.run_dir = (Path("data/output/runs")
                        / "__ai_main_coverage_integration")
        import shutil
        shutil.rmtree(self.run_dir, ignore_errors=True)
        self.run_dir.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def _namespace(self):
        cases = self.cases
        calls = self.calls
        test_owner = self

        class FakeGenerator:
            def generate(self, requirements, document_requirements=None):
                calls["generate"] += 1
                scoped = requirements[0]
                # Local AC1..AC5 corresponds to original AC56..AC60.
                return [
                    _case(index, f"COV-TC-{index}")
                    for index in range(56, 61)
                ]

        class FakeReviewer:
            def review(self, requirements, test_cases,
                       changed_test_case_ids=None, **kwargs):
                calls["review"] += 1
                return {
                    "passed": test_owner.review_passed,
                    "issues": [] if test_owner.review_passed else [{
                        "test_case_id": "COV-TC-56",
                        "recommended_action": "rewrite",
                    }],
                }

        def snapshot(requirement):
            return {
                "requirement_id": requirement.requirement_id,
                "title": requirement.title,
                "description": requirement.description,
                "acceptance_criteria": list(requirement.acceptance_criteria),
            }

        def save_json(path, data):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        return {
            "os": __import__("os"),
            "copy": copy,
            "build_final_ac_coverage": build_final_ac_coverage,
            "run_coverage_feedback": (
                __import__("bank_uat.coverage_feedback",
                           fromlist=["run_coverage_feedback"])
                .run_coverage_feedback),
            "_normalize_ac_batch_references": _normalize_ac_batch_references,
            "processing_requirements": [_req()],
            "final_test_cases": cases,
            "generation_plan": {},
            "_state_requirement_gaps": [],
            "generation_failures": [],
            "run_id": "RUN-COVERAGE-1",
            "_integrity_report": {
                "overall_status": "PASS",
                "records": [{
                    "requirement_id": "R-1",
                    "base_evidence": {
                        "acceptance_criteria": [
                            {"fact": f"AC {i}"} for i in range(56, 61)]},
                }],
            },
            "ai_generator": FakeGenerator(),
            "ai_reviewer": FakeReviewer(),
            "quality_reports": [],
            "review_result": {"passed": True, "issues": []},
            "bank_v1_enabled": True,
            "run_output_dir": self.run_dir,
            "save_run_json": save_json,
            "requirement_to_snapshot_dict": snapshot,
            "print": print,
            "coverage_feedback_report": None,
            "_coverage_feedback_enabled": (
                __import__("os").environ.get(
                    "UAT_COVERAGE_REACT_ENABLED", "0") == "1"),
        }

    def test_enabled_block_appends_only_reviewed_cases_and_rebuilds(self):
        import os
        os.environ["UAT_COVERAGE_REACT_ENABLED"] = "1"
        import bank_uat.validation as validation
        original_validate = validation.validate_cases
        validation.validate_cases = lambda requirements, cases: {
            "counts": {"PASS": len(cases), "FAIL": 0,
                       "NEEDS_EVIDENCE": 0}}
        try:
            ns = self._namespace()
            exec(compile(self.code, "ai_main.py:coverage_feedback",
                         "exec"), ns)
        finally:
            validation.validate_cases = original_validate
            os.environ.pop("UAT_COVERAGE_REACT_ENABLED", None)
        self.assertEqual(self.calls, {"generate": 1, "review": 1})
        self.assertEqual(len(ns["final_test_cases"]), 60)
        self.assertEqual(ns["coverage_feedback_report"]["accepted_case_ids"],
                         [f"COV-TC-{i}" for i in range(56, 61)])
        coverage = _coverage(ns["final_test_cases"])
        self.assertEqual(coverage["candidate_covered_ac_count"], 60)
        self.assertTrue((self.run_dir / "bank_v1"
                         / "coverage_feedback.json").is_file())
        self.assertEqual(self.initial_snapshot,
                         [(c.test_case_id, c.ac_ref) for c in self.cases[:55]])

    def test_disabled_does_not_call_any_callback(self):
        import os
        os.environ["UAT_COVERAGE_REACT_ENABLED"] = "0"
        try:
            ns = self._namespace()
            exec(compile(self.code, "ai_main.py:coverage_feedback",
                         "exec"), ns)
        finally:
            os.environ.pop("UAT_COVERAGE_REACT_ENABLED", None)
        self.assertEqual(self.calls, {"generate": 0, "review": 0})
        self.assertEqual(len(ns["final_test_cases"]), 55)

    def _gate(self, final_cases, *, review=True, validator=True,
              quality=True):
        coverage = _coverage(final_cases)
        quality_reports = [
            {"test_case_id": getattr(case, "test_case_id", ""),
             "passed": quality}
            for case in final_cases]
        validator_report = {
            "counts": {
                "PASS": len(final_cases) if validator else 0,
                "FAIL": 0 if validator else len(final_cases),
                "NEEDS_EVIDENCE": 0,
            }
        }
        return evaluate_final_gate(
            run_id="RUN-COVERAGE-1",
            integrity_report={
                "overall_status": "PASS",
                "ac_identity": {"overall_status": "AC_SOURCE_ALIGNED"},
            },
            ac_identity_report={"overall_status": "AC_SOURCE_ALIGNED"},
            final_ac_coverage=coverage,
            generation_plan={},
            generation_failures=[],
            requirement_gaps=[],
            graph_passed=True,
            graph_final_status="PASS",
            review_result=(
                {"passed": True, "issues": []} if review
                else {"passed": False, "issues": [{
                    "test_case_id": "COV-TC-56",
                    "recommended_action": "rewrite",
                }]}),
            quality_reports=quality_reports,
            validator_final_report=validator_report,
            final_test_cases=final_cases,
            pending_rewrite_ids=[],
            pending_delete_ids=[],
            pending_manual_review_ids=[],
            pending_requirement_manual_review_ids=[],
            manual_review_case_ids=[],
            deleted_case_ids=[],
        )

    def test_gate_receives_post_feedback_cases_and_passes(self):
        import os
        import bank_uat.validation as validation
        os.environ["UAT_COVERAGE_REACT_ENABLED"] = "1"
        original = validation.validate_cases
        validation.validate_cases = lambda requirements, cases: {
            "counts": {"PASS": len(cases), "FAIL": 0,
                       "NEEDS_EVIDENCE": 0}}
        try:
            ns = self._namespace()
            exec(compile(self.code, "ai_main.py:coverage_feedback",
                         "exec"), ns)
        finally:
            validation.validate_cases = original
            os.environ.pop("UAT_COVERAGE_REACT_ENABLED", None)
        gate = self._gate(ns["final_test_cases"])
        self.assertEqual(gate["pipeline_status"], PASS)
        self.assertEqual(gate["coverage"]["candidate_covered"], 60)
        self.assertEqual(len(ns["final_test_cases"]), 60)

    def test_gate_does_not_pass_when_feedback_review_failed(self):
        import os
        import bank_uat.validation as validation
        os.environ["UAT_COVERAGE_REACT_ENABLED"] = "1"
        self.review_passed = False
        original = validation.validate_cases
        validation.validate_cases = lambda requirements, cases: {
            "counts": {"PASS": len(cases), "FAIL": 0,
                       "NEEDS_EVIDENCE": 0}}
        try:
            ns = self._namespace()
            exec(compile(self.code, "ai_main.py:coverage_feedback",
                         "exec"), ns)
        finally:
            validation.validate_cases = original
            os.environ.pop("UAT_COVERAGE_REACT_ENABLED", None)
        gate = self._gate(ns["final_test_cases"])
        self.assertNotEqual(gate["pipeline_status"], PASS)
        self.assertEqual(gate["coverage"]["candidate_covered"], 55)
        self.assertEqual(
            ns["coverage_feedback_report"]["accepted_case_ids"], [])

    def test_gate_does_not_pass_when_feedback_validator_failed(self):
        import os
        import bank_uat.validation as validation
        os.environ["UAT_COVERAGE_REACT_ENABLED"] = "1"
        self.validator_fail = True
        original = validation.validate_cases
        validation.validate_cases = lambda requirements, cases: {
            "counts": {"PASS": 0, "FAIL": len(cases),
                       "NEEDS_EVIDENCE": 0}}
        try:
            ns = self._namespace()
            exec(compile(self.code, "ai_main.py:coverage_feedback",
                         "exec"), ns)
        finally:
            validation.validate_cases = original
            os.environ.pop("UAT_COVERAGE_REACT_ENABLED", None)
        gate = self._gate(ns["final_test_cases"])
        self.assertNotEqual(gate["pipeline_status"], PASS)
        self.assertEqual(gate["coverage"]["candidate_covered"], 55)
        self.assertEqual(
            ns["coverage_feedback_report"]["accepted_case_ids"], [])

    def test_gate_60_cannot_pass_without_review_validator_or_quality(self):
        import os
        import bank_uat.validation as validation
        os.environ["UAT_COVERAGE_REACT_ENABLED"] = "1"
        original = validation.validate_cases
        validation.validate_cases = lambda requirements, cases: {
            "counts": {"PASS": len(cases), "FAIL": 0,
                       "NEEDS_EVIDENCE": 0}}
        try:
            ns = self._namespace()
            exec(compile(self.code, "ai_main.py:coverage_feedback",
                         "exec"), ns)
        finally:
            validation.validate_cases = original
            os.environ.pop("UAT_COVERAGE_REACT_ENABLED", None)
        self.assertNotEqual(
            self._gate(ns["final_test_cases"], review=False)
            ["pipeline_status"], PASS)
        self.assertNotEqual(
            self._gate(ns["final_test_cases"], validator=False)
            ["pipeline_status"], PASS)
        self.assertNotEqual(
            self._gate(ns["final_test_cases"], quality=False)
            ["pipeline_status"], PASS)


if __name__ == "__main__":
    unittest.main()
