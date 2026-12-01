# -*- coding: utf-8 -*-
"""Clarification evidence scope: no cross-requirement, no partial/keyword, no
AI extra facts, no unapproved or cross-run evidence."""
from __future__ import annotations

import unittest

from bank_uat.clarifications import filter_clarifications
from bank_uat.enhancement_integrity import evaluate_enhancement_integrity

ANSWER = "The status must be REVERSED"


def _report(base_ac2, enh_ac2, clarifications):
    base = [
        {"requirement_id": "REQ-001", "description": "d1",
         "acceptance_criteria": ["A1"]},
        {"requirement_id": "REQ-002", "description": "d2",
         "acceptance_criteria": [base_ac2]},
    ]
    enhanced = [
        {"requirement_id": "REQ-001", "description": "d1",
         "acceptance_criteria": ["A1"]},
        {"requirement_id": "REQ-002", "description": "d2",
         "acceptance_criteria": [enh_ac2]},
    ]
    return evaluate_enhancement_integrity(
        base, enhanced, document_text="d1 d2 A1 A2",
        approved_clarifications=clarifications, allow_base_fallback=True)


def _req2(report):
    return next(r for r in report["records"] if r["requirement_id"] == "REQ-002")


class ClarificationEvidenceScopeTests(unittest.TestCase):
    def test_cross_requirement_answer_does_not_authorize_other_requirement(self):
        report = _report(ANSWER, ANSWER,
                         {"REQ-001": [{"question_id": "Q1", "answer": ANSWER}]})
        self.assertTrue(any("BASE_FACT_DOCUMENT_EVIDENCE_MISSING" in str(r)
                            for r in _req2(report)["reasons"]),
                        _req2(report)["reasons"])

    def test_ai_extra_fact_is_not_accepted(self):
        report = _report(ANSWER, ANSWER + " and grant a 100% bonus",
                         {"REQ-002": [{"question_id": "Q2", "answer": ANSWER}]})
        self.assertNotEqual(report["overall_status"], "PASS")

    def test_partial_keyword_rewrite_is_not_accepted(self):
        report = _report(ANSWER, "REVERSED",
                         {"REQ-002": [{"question_id": "Q3", "answer": ANSWER}]})
        self.assertNotEqual(report["overall_status"], "PASS")

    def test_exact_answer_is_evidence(self):
        report = _report(ANSWER, ANSWER,
                         {"REQ-002": [{"question_id": "Q4", "answer": ANSWER}]})
        self.assertFalse(any("BASE_FACT_DOCUMENT_EVIDENCE_MISSING" in str(r)
                             for r in _req2(report)["reasons"]),
                         _req2(report)["reasons"])


class ClarificationFilterSafetyTests(unittest.TestCase):
    def _payload(self, approved=True, status="ANSWERED_VALID", sha="abc",
                 answer=ANSWER, authority="VALIDATED_HUMAN_SUPPLEMENT"):
        return {
            "input_sha256": sha,
            "by_requirement": {"REQ-002": [{
                "question_id": "Q1", "question": "q", "answer": answer,
                "approved": approved, "authority": authority,
                "validation": {"status": status},
            }]},
        }

    def test_unapproved_answer_is_rejected(self):
        accepted, report = filter_clarifications(
            self._payload(approved=False), input_sha256="abc",
            requirement_ids=["REQ-002"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected"], 1)

    def test_non_answered_valid_is_rejected(self):
        accepted, report = filter_clarifications(
            self._payload(status="ANSWER_INSUFFICIENT"), input_sha256="abc",
            requirement_ids=["REQ-002"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected"], 1)

    def test_suggestion_only_is_rejected(self):
        accepted, report = filter_clarifications(
            self._payload(authority="SUGGESTION_ONLY"), input_sha256="abc",
            requirement_ids=["REQ-002"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected"], 1)

    def test_stale_digest_is_rejected(self):
        accepted, report = filter_clarifications(
            self._payload(sha="old-digest"), input_sha256="new-digest",
            requirement_ids=["REQ-002"])
        self.assertEqual(accepted, {})
        self.assertTrue(report["reasons"])

    def test_unknown_requirement_is_rejected(self):
        accepted, report = filter_clarifications(
            self._payload(), input_sha256="abc", requirement_ids=["REQ-001"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected"], 1)

    def test_valid_supplement_is_accepted(self):
        accepted, report = filter_clarifications(
            self._payload(), input_sha256="abc", requirement_ids=["REQ-002"])
        self.assertEqual(len(accepted["REQ-002"]), 1)
        self.assertEqual(report["accepted"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)