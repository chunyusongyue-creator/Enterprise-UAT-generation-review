# -*- coding: utf-8 -*-
"""Offline tests for the backend Final Gate and Repair Checkpoint restoration."""
from __future__ import annotations

import copy
import json
import shutil
import unittest
from pathlib import Path

from bank_uat.final_gate import (
    COMPLETED_WITH_GAPS,
    COMPLETED_WITH_REVIEW,
    EXECUTION_FAILED,
    INCOMPLETE,
    NEEDS_REVIEW,
    PASS,
    TECHNICAL_FAILURE,
    evaluate_final_gate,
)
from src.graph.uat_workflow import (
    _resolve_repaired_ac_attribution,
    build_final_ac_coverage,
    build_uat_workflow,
)
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.review.ai_test_case_reviewer import AITestCaseReviewer
from src.models.requirement import Requirement
from src.models.test_case import TestCase


def _req(rid, acs):
    return Requirement(
        requirement_id=rid,
        title=rid,
        description=f"{rid} source",
        acceptance_criteria=list(acs),
    )


def _case(rid, cid, ac_ref):
    return TestCase(
        test_case_id=cid,
        requirement_id=rid,
        scenario="Scenario",
        expected_result="Expected",
        test_type="Positive",
        priority="High",
        ac_ref=ac_ref,
        ac_reason="because",
    )


def _guard():
    return {
        "overall_status": "PASS",
        "ac_identity": {"overall_status": "AC_SOURCE_ALIGNED"},
    }


def _identity():
    return {"overall_status": "AC_SOURCE_ALIGNED"}


def _review():
    return {"passed": True, "issues": []}


def _quality(count):
    return [{"test_case_id": f"TC-{i}", "passed": True}
            for i in range(1, count + 1)]


def _validator(count):
    return {"counts": {"PASS": count, "FAIL": 0, "NEEDS_EVIDENCE": 0}}


def _context(cases, coverage, *, reqs, plan=None, gaps=None, failures=None,
             graph_passed=True, gfs="PASS", review=True, quality=True,
             validator=True, coverage_override=None):
    if coverage is None:
        coverage = build_final_ac_coverage(
            reqs, cases, generation_plan=plan or {},
            requirement_gaps=gaps or [], generation_failures=failures or [])
    return {
        "run_id": "TEST",
        "integrity_report": _guard(),
        "ac_identity_report": _identity(),
        "final_ac_coverage": (
            coverage_override if coverage_override is not None else coverage),
        "generation_plan": plan or {},
        "generation_failures": failures or [],
        "requirement_gaps": gaps or [],
        "graph_passed": graph_passed,
        "graph_final_status": gfs,
        "review_result": _review() if review is True else review,
        "quality_reports": _quality(len(cases)) if quality is True else quality,
        "validator_final_report": (
            _validator(len(cases)) if validator is True else validator),
        "final_test_cases": cases,
        "pending_rewrite_ids": [],
        "pending_delete_ids": [],
        "pending_manual_review_ids": [],
        "pending_requirement_manual_review_ids": [],
        "manual_review_case_ids": [],
        "deleted_case_ids": [],
    }


class FinalGateTests(unittest.TestCase):
    def test_01_sixty_ac_complete_passes(self):
        reqs = [_req("R", [f"AC {i}" for i in range(1, 61)])]
        cases = [_case("R", f"TC-{i}", f"原文第{i}条")
                 for i in range(1, 61)]
        gate = evaluate_final_gate(**_context(cases, None, reqs=reqs))
        self.assertEqual(gate["pipeline_status"], PASS)
        self.assertTrue(gate["not_real_bank_uat"])
        self.assertFalse(gate["coverage"]["technical_failure_ac_count"])

    def test_02_fifty_five_of_sixty_cannot_pass(self):
        reqs = [_req("R", [f"AC {i}" for i in range(1, 61)])]
        cases = [_case("R", f"TC-{i}", f"原文第{i}条")
                 for i in range(1, 56)]
        gate = evaluate_final_gate(**_context(cases, None, reqs=reqs))
        self.assertEqual(gate["pipeline_status"], INCOMPLETE)
        self.assertEqual(gate["coverage"]["candidate_covered"], 55)

    def test_03_missing_reviewer_cannot_pass(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs, review=None))
        self.assertEqual(gate["pipeline_status"], NEEDS_REVIEW)

    def test_04_validator_failure_cannot_pass(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs,
                       validator={"counts": {
                           "PASS": 0, "FAIL": 1, "NEEDS_EVIDENCE": 0}}))
        self.assertEqual(gate["pipeline_status"], NEEDS_REVIEW)

    def test_04b_v2_pass_cannot_hide_v1_evidence_needs(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs,
                       validator={"counts": {"PASS": 1, "FAIL": 0, "NEEDS_EVIDENCE": 0},
                                  "counts_v2": {"PASS": 1, "FAIL": 0, "NEEDS_EVIDENCE": 0},
                                  "evidence_counts": {"PASS": 0, "FAIL": 0,
                                                      "NEEDS_EVIDENCE": 1}}))
        self.assertEqual(gate["pipeline_status"], COMPLETED_WITH_REVIEW)
        self.assertFalse(gate["official_pass"])

    def test_05_graph_failure_cannot_pass(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs,
                       graph_passed=False, gfs="NEEDS_REPAIR"))
        self.assertEqual(gate["pipeline_status"], NEEDS_REVIEW)

    def test_06_python_quality_failure_cannot_pass(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs,
                       quality=[{"test_case_id": "TC-1", "passed": False}]))
        self.assertEqual(gate["pipeline_status"], NEEDS_REVIEW)

    def test_07_sub_batch_technical_failure_is_technical(self):
        reqs = [_req("R", ["A1", "A2"])]
        plan = {
            "ac_subbatch_coverage_audits": [{
                "parent_requirement_id": "R",
                "failed_batch_ac_indices": [2],
                "ac_records": [],
            }],
        }
        gate = evaluate_final_gate(
            **_context([], None, reqs=reqs, plan=plan))
        self.assertEqual(gate["pipeline_status"], TECHNICAL_FAILURE)
        self.assertEqual(gate["coverage"]["technical_failure_ac_count"], 1)

    def test_08_invalid_repair_reference_blocks(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "AC99")]
        gate = evaluate_final_gate(**_context(cases, None, reqs=reqs))
        self.assertEqual(gate["pipeline_status"], NEEDS_REVIEW)
        self.assertGreater(gate["coverage"]["invalid_reference_count"], 0)

    def test_09_delete_last_case_makes_coverage_incomplete(self):
        reqs = [_req("R", ["A1", "A2"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(**_context(cases, None, reqs=reqs))
        self.assertEqual(gate["pipeline_status"], INCOMPLETE)
        self.assertGreater(gate["coverage"]["uncovered"], 0)

    def test_10_no_case_no_gap_is_incomplete(self):
        reqs = [_req("R", ["A1"])]
        gate = evaluate_final_gate(
            **_context([], None, reqs=reqs,
                       review=None, quality=[], validator=None))
        self.assertEqual(gate["pipeline_status"], INCOMPLETE)

    def test_11_all_full_gaps_are_completed_with_gaps(self):
        reqs = [_req("R", ["A1", "A2"])]
        gaps = [{
            "requirement_id": "R",
            "gap_scope": "Full",
            "reason": "Missing rule",
            "ac_reference_audit": {
                "mappings": [{"resolved_original_index": 1},
                             {"resolved_original_index": 2}],
            },
        }]
        coverage = build_final_ac_coverage(
            reqs, [], requirement_gaps=gaps)
        gate = evaluate_final_gate(**_context(
            [], coverage, reqs=reqs, gaps=gaps,
            graph_passed=False, gfs="COMPLETED_WITH_GAPS",
            review=None, quality=[], validator=None))
        self.assertEqual(gate["pipeline_status"], COMPLETED_WITH_GAPS)
        self.assertNotEqual(gate["pipeline_status"], PASS)

    def test_12_short_requirement_without_ac_audit_can_pass(self):
        reqs = [_req("SHORT", ["One AC"])]
        cases = [_case("SHORT", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs, plan={}))
        self.assertEqual(gate["pipeline_status"], PASS)

    def test_13_zero_ac_with_valid_case_is_not_auto_failure(self):
        reqs = [_req("ZERO", [])]
        cases = [_case("ZERO", "TC-1", "")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs))
        self.assertEqual(gate["pipeline_status"], PASS)

    def test_14_zero_ac_without_case_is_not_auto_pass(self):
        reqs = [_req("ZERO", [])]
        gate = evaluate_final_gate(
            **_context([], None, reqs=reqs, review=None,
                       quality=[], validator=None))
        self.assertNotEqual(gate["pipeline_status"], PASS)

    def test_15_multi_requirement_does_not_cross_link(self):
        reqs = [_req("A", ["A1"]), _req("B", ["B1"])]
        cases = [
            _case("A", "TC-A", "原文第1条"),
            _case("B", "TC-B", "原文第1条"),
        ]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs))
        self.assertEqual(gate["pipeline_status"], PASS)

    def test_16_missing_coverage_audit_blocks_default_success(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs,
                       coverage_override=None))
        # The helper constructs coverage; explicit missing is tested below.
        self.assertIn(gate["pipeline_status"],
                      {PASS, NEEDS_REVIEW, INCOMPLETE})
        context = _context(cases, None, reqs=reqs)
        context["final_ac_coverage"] = None
        missing = evaluate_final_gate(**context)
        self.assertEqual(missing["pipeline_status"], INCOMPLETE)

    def test_17_guard_not_pass_blocks(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        context = _context(cases, None, reqs=reqs)
        context["integrity_report"] = {
            "overall_status": "NEEDS_REVIEW",
            "ac_identity": {"overall_status": "AC_SOURCE_ALIGNED"},
        }
        gate = evaluate_final_gate(**context)
        self.assertEqual(gate["pipeline_status"], NEEDS_REVIEW)

    def test_18_execution_failure_is_distinct(self):
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs,
                       graph_passed=False, gfs="EXECUTION_FAILED"))
        self.assertEqual(gate["pipeline_status"], EXECUTION_FAILED)

    def test_18b_non_bank_common_gate_does_not_require_bank_sidecars(self):
        # Non-BANK mode has no bank_v1/ac_subbatch audit.  The common Guard,
        # Reviewer, Validator, Quality, graph and final coverage are sufficient.
        reqs = [_req("R", ["A1"])]
        cases = [_case("R", "TC-1", "原文第1条")]
        gate = evaluate_final_gate(
            **_context(cases, None, reqs=reqs, plan={}))
        self.assertEqual(gate["pipeline_status"], PASS)
        self.assertNotIn("BANK_V1", str(gate.get("blocking_reasons")))

    def test_19_repair_checkpoint_attribution_roundtrip(self):
        req = [_req("R", ["A1", "A2"])][0]
        original = _case("R", "TC-1", "原文第2条")
        item = {
            "test_case_id": "TC-1",
            "requirement_id": "R",
            "scenario": original.scenario,
            "preconditions": list(original.preconditions),
            "test_data": {},
            "test_steps": [],
            "expected_result": original.expected_result,
            "test_type": original.test_type,
            "priority": original.priority,
            "ac_ref": "原文第2条",
            "ac_reason": "same target",
            "ac_intent_changed": False,
        }
        resolved = _resolve_repaired_ac_attribution(original, item, req)
        self.assertEqual(resolved["ac_reference_status"], "MAPPED")
        self.assertEqual(resolved["ac_ref"], "原文第2条")
        self.assertTrue(resolved["coverage_eligible"])
        self.assertEqual(resolved["ac_reason"], "same target")


class RepairCheckpointV3Tests(unittest.TestCase):
    class _Client:
        timeout = 1

        def __init__(self, fail=False):
            self.calls = 0
            self.fail = fail

        def generate_structured(self, prompt, schema):
            self.calls += 1
            if self.fail:
                raise RuntimeError("checkpoint should prevent this call")
            return {"repaired_test_cases": [{
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "repair_status": "repaired",
                "scenario": "Scenario",
                "preconditions": [],
                "test_data": {},
                "test_steps": ["fixed step"],
                "expected_result": "Expected",
                "test_type": "Positive",
                "priority": "High",
                "ac_ref": "原文第2条",
                "ac_reason": "same target",
                "ac_intent_changed": False,
            }]}

    class _ReviewerClient:
        timeout = 1

    def _state(self):
        requirement = Requirement(
            requirement_id="R", title="R", description="source",
            acceptance_criteria=["A1", "A2"])
        case = TestCase(
            test_case_id="TC-1", requirement_id="R", scenario="Scenario",
            test_steps=["old"], expected_result="Expected",
            test_type="Positive", priority="High",
            ac_ref="原文第2条", ac_reason="old")
        return {
            "requirements": [requirement],
            "test_cases": [case],
            "review_result": {"issues": [{
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
            }]},
            "selective_retry_count": 0,
            "deleted_test_case_ids": [],
            "manual_review_case_ids": [],
        }

    def test_20_checkpoint_v3_file_save_and_restore(self):
        run_id = "__dsh_repair_v3_test"
        run_dir = Path("data") / "output" / "runs" / run_id
        shutil.rmtree(run_dir, ignore_errors=True)
        try:
            first_client = self._Client()
            first = build_uat_workflow(
                AITestCaseGenerator(first_client),
                AITestCaseReviewer(self._ReviewerClient()),
                run_id=run_id, formal_run=False)
            first_out = first.nodes["selective_repair"].bound.func(
                self._state())
            self.assertFalse(first_out.get("error"))
            first_case = first_out["test_cases"][0]
            self.assertEqual(first_case.ac_ref, "原文第2条")
            self.assertEqual(first_case.ac_reference_status, "MAPPED")
            self.assertTrue(first_case.coverage_eligible)
            self.assertEqual(first_client.calls, 1)

            checkpoint_files = list(
                (run_dir / "repair_batches").glob("*_success.json"))
            self.assertEqual(len(checkpoint_files), 1)
            checkpoint = json.loads(
                checkpoint_files[0].read_text(encoding="utf-8"))
            saved = checkpoint["repaired_test_cases"][0]
            self.assertEqual(saved["ac_ref"], "原文第2条")
            self.assertEqual(saved["ac_reference_status"], "MAPPED")
            self.assertTrue(saved["coverage_eligible"])
            self.assertTrue(saved["ac_reference_audit"])

            second_client = self._Client(fail=True)
            second = build_uat_workflow(
                AITestCaseGenerator(second_client),
                AITestCaseReviewer(self._ReviewerClient()),
                run_id=run_id, formal_run=False)
            second_out = second.nodes["selective_repair"].bound.func(
                self._state())
            self.assertFalse(second_out.get("error"))
            self.assertEqual(second_client.calls, 0)
            second_case = second_out["test_cases"][0]
            self.assertEqual(second_case.ac_ref, "原文第2条")
            self.assertEqual(second_case.ac_reference_status, "MAPPED")
            self.assertTrue(second_case.coverage_eligible)
            self.assertEqual(second_case.ac_reason, "same target")
            self.assertEqual(
                build_final_ac_coverage(
                    self._state()["requirements"],
                    [first_case])["candidate_covered_ac_count"],
                build_final_ac_coverage(
                    self._state()["requirements"],
                    [second_case])["candidate_covered_ac_count"])
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)

    def test_21_checkpoint_with_mismatched_requirement_is_not_reused(self):
        run_id = "__dsh_repair_v3_mismatch"
        run_dir = Path("data") / "output" / "runs" / run_id
        shutil.rmtree(run_dir, ignore_errors=True)
        try:
            first = build_uat_workflow(
                AITestCaseGenerator(self._Client()),
                AITestCaseReviewer(self._ReviewerClient()),
                run_id=run_id, formal_run=False)
            first.nodes["selective_repair"].bound.func(self._state())
            checkpoint_files = list(
                (run_dir / "repair_batches").glob("*_success.json"))
            self.assertEqual(len(checkpoint_files), 1)
            checkpoint = json.loads(
                checkpoint_files[0].read_text(encoding="utf-8"))
            checkpoint["repaired_test_cases"][0]["requirement_id"] = "OTHER"
            checkpoint_files[0].write_text(
                json.dumps(checkpoint), encoding="utf-8")

            second_client = self._Client(fail=True)
            second = build_uat_workflow(
                AITestCaseGenerator(second_client),
                AITestCaseReviewer(self._ReviewerClient()),
                run_id=run_id, formal_run=False)
            out = second.nodes["selective_repair"].bound.func(self._state())
            self.assertGreaterEqual(second_client.calls, 1)
            self.assertIn("TC-1", out.get("manual_review_case_ids", []))
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)
