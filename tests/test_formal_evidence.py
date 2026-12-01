# -*- coding: utf-8 -*-
"""Formal evidence registry and Gate 2 evidence tests; no API calls."""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from bank_uat.formal_evidence import (
    build_formal_evidence_registry,
    refs_from_tool_trace,
    verify_formal_evidence_refs,
)
from bank_uat.issue_controller import evaluate_second_repair_eligibility
from bank_uat.repair_history import (
    build_case_repair_history,
    case_fingerprint,
)
from src.models.test_case import TestCase


def _case(case_id="TC-1", scenario="old"):
    return TestCase(
        test_case_id=case_id, requirement_id="R", scenario=scenario,
        preconditions=[], test_data={}, test_steps=["old"],
        expected_result="expected", test_type="Positive", priority="High",
        ac_ref="原文第1条", ac_reason="base")


class FormalEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__formal_evidence_test")
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        (self.root / "Requirements_Base.json").write_text(json.dumps({
            "run_id": "RUN-1",
            "requirements": [{
                "requirement_id": "R",
                "description": "Base business fact",
                "acceptance_criteria": ["Base AC one"],
            }],
        }), encoding="utf-8")
        (self.root / "Requirements_With_Clarifications.json").write_text(
            json.dumps({"run_id": "RUN-1", "requirements": [{
                "requirement_id": "R",
                "description": "Base business fact",
                "acceptance_criteria": ["Base AC one"],
            }]}), encoding="utf-8")
        (self.root / "bank_v1").mkdir()
        (self.root / "bank_v1" / "approved_clarifications.json").write_text(
            json.dumps({
                "run_id": "RUN-1",
                "items": [
                    {"question_id": "Q1", "requirement_id": "R",
                     "answer": "Approved clarification fact",
                     "confirmed": True, "status": "ANSWERED"},
                    {"question_id": "Q2", "requirement_id": "R",
                     "answer": "Unapproved fact",
                     "confirmed": False, "status": "ASKED"},
                ],
            }), encoding="utf-8")
        self.registry = build_formal_evidence_registry(
            self.root, "RUN-1")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _verify(self, refs, **kwargs):
        kwargs.pop("requirement_id", None)
        return verify_formal_evidence_refs(
            refs, registry=self.registry, run_id="RUN-1",
            requirement_id="R", **kwargs)

    def test_base_ref_is_verified(self):
        result = self._verify([{"ref": "BASE|R|DESCRIPTION"}])
        self.assertTrue(result["valid"])
        self.assertEqual(result["verified_refs"][0]["source_type"], "BASE")

    def test_fake_base_label_is_rejected(self):
        result = self._verify([{
            "ref": "BASE|R|FAKE", "source": "BASE"}])
        self.assertFalse(result["valid"])
        self.assertEqual(result["rejected_refs"][0]["reason"],
                         "REF_NOT_FOUND")

    def test_other_requirement_is_rejected(self):
        result = verify_formal_evidence_refs(
            [{"ref": "BASE|R|DESCRIPTION"}],
            registry=self.registry, run_id="RUN-1",
            requirement_id="OTHER")
        self.assertFalse(result["valid"])

    def test_unapproved_clarification_is_rejected(self):
        result = self._verify([{"ref": "CLAR|R|Q2"}])
        self.assertFalse(result["valid"])

    def test_approved_clarification_is_verified(self):
        result = self._verify([{"ref": "CLAR|R|Q1"}])
        self.assertTrue(result["valid"])
        self.assertEqual(result["verified_refs"][0]["source_type"],
                         "APPROVED_CLARIFICATION")

    def test_bank_hint_is_not_in_registry(self):
        result = self._verify([{"ref": "BANK_UAT|RISK-1"}])
        self.assertFalse(result["valid"])

    def test_other_run_is_rejected(self):
        result = verify_formal_evidence_refs(
            [{"ref": "BASE|R|DESCRIPTION"}],
            registry=self.registry, run_id="OTHER",
            requirement_id="R")
        self.assertFalse(result["valid"])

    def test_content_hash_mismatch_is_rejected(self):
        result = self._verify([{
            "ref": "BASE|R|DESCRIPTION", "content_sha256": "bad"}])
        self.assertFalse(result["valid"])

    def test_tool_trace_requires_exact_base_text(self):
        refs = refs_from_tool_trace(
            [{"tool": "read_requirement", "observation": {
                "requirement_id": "R", "source_text": "Base business fact",
                "authority": "UPLOADED_REQUIREMENT"}}],
            registry=self.registry, run_id="RUN-1",
            requirement_id="R", issue_id="ISS-1")
        self.assertEqual(len(refs), 1)
        self.assertTrue(self._verify(refs, issue_id="ISS-1")["valid"])

    def test_tool_trace_does_not_accept_summary_only(self):
        refs = refs_from_tool_trace(
            [{"tool": "read_requirement", "observation": {
                "requirement_id": "R", "source_text": "invented"}}],
            registry=self.registry, run_id="RUN-1",
            requirement_id="R")
        self.assertEqual(refs, [])

    def test_tool_trace_locates_exact_base_fragment(self):
        refs = refs_from_tool_trace(
            [{"tool": "read_requirement", "observation": {
                "requirement_id": "R",
                "source_text": "prefix Base business fact suffix"}}],
            registry=self.registry, run_id="RUN-1",
            requirement_id="R", issue_id="ISS-1")
        self.assertEqual(len(refs), 1)
        self.assertEqual(refs[0]["ref"], "BASE|R|DESCRIPTION")
        self.assertTrue(self._verify(refs, issue_id="ISS-1")["valid"])

    def test_gate2_rejects_invalid_evidence_verification(self):
        case = _case("TC-1", "repaired")
        case.ac_reference_status = "MAPPED"
        gate = evaluate_second_repair_eligibility(
            {"issue_id": "ISS-1", "test_case_id": "TC-1",
             "requirement_id": "R"},
            gate1={"eligible": True, "run_id": "RUN-1",
                    "case_version": case_fingerprint(case)},
            investigation={
                "new_evidence_refs": [{"source": "BASE",
                                       "ref": "BASE|R|DESCRIPTION"}],
                "related_issue_ids": ["ISS-1"],
                "proposed_action": "rewrite",
                "proposed_change_fields": ["test_steps"]},
            current_case=case,
            previous_repair={
                "reviewer_result": "FAIL",
                "previous_repair_evidence_available": True,
                "changed_fields": ["expected_result"],
                "evidence_refs": [],
            },
            remaining_budget=3,
            evidence_verification={"valid": False},
        )
        self.assertFalse(gate["eligible"])

    def test_gate2_rejects_unknown_case_field(self):
        case = _case("TC-1", "repaired")
        case.ac_reference_status = "MAPPED"
        gate = evaluate_second_repair_eligibility(
            {"issue_id": "ISS-1", "test_case_id": "TC-1",
             "requirement_id": "R"},
            gate1={"eligible": True, "run_id": "RUN-1",
                    "case_version": case_fingerprint(case)},
            investigation={
                "new_evidence_refs": [{
                    "source": "BASE", "ref": "BASE|R|DESCRIPTION"}],
                "related_issue_ids": ["ISS-1"],
                "proposed_action": "rewrite",
                "proposed_change_fields": ["not_a_case_field"]},
            current_case=case,
            previous_repair={
                "reviewer_result": "FAIL",
                "previous_repair_evidence_available": True,
                "changed_fields": ["expected_result"],
                "evidence_refs": [],
            },
            remaining_budget=3,
        )
        self.assertFalse(gate["eligible"])
        self.assertIn("PROPOSED_FIELDS_NOT_IN_CASE_SCHEMA",
                      gate["stop_reason"])

    def test_gate2_positive_with_verified_formal_evidence(self):
        case = _case("TC-1", "repaired")
        case.ac_reference_status = "MAPPED"
        verified = self._verify(
            [{"ref": "BASE|R|DESCRIPTION"}])
        self.assertTrue(verified["valid"])
        gate = evaluate_second_repair_eligibility(
            {"issue_id": "ISS-1", "test_case_id": "TC-1",
             "requirement_id": "R"},
            gate1={"eligible": True, "run_id": "RUN-1",
                    "case_version": case_fingerprint(case)},
            investigation={
                "new_evidence_refs": [{
                    "source": "BASE", "ref": "BASE|R|DESCRIPTION"}],
                "related_issue_ids": ["ISS-1"],
                "proposed_action": "rewrite",
                "proposed_change_fields": ["test_steps"]},
            current_case=case,
            previous_repair={
                "reviewer_result": "FAIL",
                "previous_repair_evidence_available": False,
                "change_record_verified": True,
                "changed_fields": ["expected_result"],
                "evidence_refs": [],
            },
            remaining_budget=3,
            evidence_verification=verified,
        )
        self.assertTrue(gate["eligible"])
        self.assertEqual(gate["stop_reason"], "ALL_CONDITIONS_MET")


class ChangedFieldsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__changed_fields_test")
        shutil.rmtree(self.root, ignore_errors=True)
        (self.root / "repair_batches").mkdir(parents=True)
        (self.root / "repair_batches" / "round_1_x_success.json").write_text(
            json.dumps({"round": 1, "batch_ids": ["TC-1"],
                        "repaired_test_cases": [{
                            "test_case_id": "TC-1",
                            "requirement_id": "R",
                            "repair_status": "repaired"}]}),
            encoding="utf-8")
        self.before = _case("TC-1", "before")
        self.after = _case("TC-1", "after")
        (self.root / "repair_batches"
         / "repair_review_observations.json").write_text(json.dumps({
             "events": [{
                 "case_id": "TC-1", "repair_round": 1,
                 "repair_checkpoint_file": "round_1_x_success.json",
                 "reviewer_input_case_fingerprint": case_fingerprint(
                     self.after),
                 "reviewer_executed": True,
                 "reviewer_execution_status": "COMPLETED",
                 "remaining_issue_ids": ["ISS-1"],
             }]}))
        (self.root / "repair_batches"
         / "repair_round_diffs.json").write_text(json.dumps({
             "events": [{
                 "case_id": "TC-1", "repair_round": 1,
                 "before_fingerprint": case_fingerprint(self.before),
                 "after_fingerprint": case_fingerprint(self.after),
                 "changed_fields": ["scenario"],
                 "targeted_case_fields": ["scenario"],
                 "formal_evidence_refs_targeted": [],
             }]}))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_changed_fields_come_from_real_before_after(self):
        history = build_case_repair_history(
            self.root, run_id="RUN-1",
            initial_cases=[self.before], final_cases=[self.after],
            review_result={})
        self.assertEqual(history["events"][0]["changed_fields"],
                         ["scenario"])
        self.assertTrue(history["events"][0]["change_record_verified"])
        self.assertFalse(history["events"][0][
            "previous_repair_evidence_available"])

    def test_missing_before_case_does_not_invent_diff(self):
        history = build_case_repair_history(
            self.root, run_id="RUN-1",
            initial_cases=[], final_cases=[self.after],
            review_result={})
        self.assertEqual(history["events"][0]["changed_fields"], [])
        self.assertFalse(history["events"][0]["change_record_verified"])

    def test_two_rounds_keep_their_own_changed_fields(self):
        mid = _case("TC-1", "after")
        mid.test_steps = ["mid"]
        final = _case("TC-1", "after")
        final.test_steps = ["final"]
        (self.root / "repair_batches" / "round_2_x_success.json").write_text(
            json.dumps({"round": 2, "batch_ids": ["TC-1"],
                        "repaired_test_cases": [{
                            "test_case_id": "TC-1",
                            "requirement_id": "R",
                            "repair_status": "repaired"}]}))
        (self.root / "repair_batches"
         / "repair_round_diffs.json").write_text(json.dumps({
             "events": [
                 {"case_id": "TC-1", "repair_round": 1,
                  "before_fingerprint": case_fingerprint(self.before),
                  "after_fingerprint": case_fingerprint(mid),
                  "changed_fields": ["scenario"]},
                 {"case_id": "TC-1", "repair_round": 2,
                  "before_fingerprint": case_fingerprint(mid),
                  "after_fingerprint": case_fingerprint(final),
                  "changed_fields": ["test_steps"]},
             ]}))
        history = build_case_repair_history(
            self.root, run_id="RUN-1",
            initial_cases=[self.before], final_cases=[final],
            review_result={})
        by_round = {
            event["repair_round"]: event["changed_fields"]
            for event in history["events"]}
        self.assertEqual(by_round[1], ["scenario"])
        self.assertEqual(by_round[2], ["test_steps"])


if __name__ == "__main__":
    unittest.main()
