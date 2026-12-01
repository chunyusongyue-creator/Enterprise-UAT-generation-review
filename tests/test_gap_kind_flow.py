# -*- coding: utf-8 -*-
"""gap_kind -> clarification_action wiring through the real production functions."""
from __future__ import annotations

import re
import unittest

from bank_uat.clarifications import (
    build_validated_clarification_payload, validate_answers,
)

REQS = [{"requirement_id": "REQ-002", "description": "d",
         "acceptance_criteria": [
             "1. a", "2. b", "3. c", "4. d",
             "5. Given reversal is completed, then the customer should see "
             "the updated transaction status."]}]
AC5 = "Given reversal is completed, then the customer should see the updated transaction status."


class _FakeVerdict:
    def __init__(self, status="ANSWERED_VALID"):
        self.status = status

    def generate_structured(self, prompt, schema):
        ids = re.findall(r'"question_id": "([^"]+)"', prompt)
        return {"results": [{"question_id": q, "status": self.status,
                             "reason": "t", "business_fact": "f"}
                            for q in ids]}


def _payload(question, status="ANSWERED_VALID"):
    validation = validate_answers([question], REQS,
                                  client=_FakeVerdict(status))
    return build_validated_clarification_payload(
        validation, input_sha256="x", input_file_name="d.docx",
        backend="b", model="m", requirements=REQS)


class GapKindFlowTests(unittest.TestCase):
    def test_missing_ac_becomes_add_new_ac(self):
        payload = _payload({
            "gap_id": "G1", "requirement_id": "REQ-002",
            "question": "missing AC?", "answer": "The system must log every transfer.",
            "origin": "MANDATORY_GAP", "gap_kind": "MISSING_AC",
            "source_quote": ""})
        item = payload["by_requirement"]["REQ-002"][0]
        self.assertEqual(item["clarification_action"], "ADD_NEW_AC")
        self.assertEqual(item["target_formal_ac_id"], "")

    def test_incomplete_existing_ac_becomes_supplement_with_target(self):
        payload = _payload({
            "gap_id": "G2", "requirement_id": "REQ-002",
            "question": "status?", "answer": "REVERSED",
            "origin": "MANDATORY_GAP", "gap_kind": "INCOMPLETE_EXISTING_AC",
            "source_quote": AC5})
        item = payload["by_requirement"]["REQ-002"][0]
        self.assertEqual(item["clarification_action"], "SUPPLEMENT_EXISTING_AC")
        self.assertEqual(item["target_formal_ac_id"], "REQ-002::AC:5")

    def test_no_gap_creates_no_clarification(self):
        # NO_GAP questions are dropped by the analyzer; validate/payload must
        # not invent a clarification action for them.
        validation = validate_answers([{
            "gap_id": "G3", "requirement_id": "REQ-002",
            "question": "q", "answer": "a", "origin": "MANDATORY_GAP",
            "gap_kind": "NO_GAP", "source_quote": ""}], REQS,
            client=_FakeVerdict())
        payload = build_validated_clarification_payload(
            validation, input_sha256="x", input_file_name="d",
            backend="b", model="m", requirements=REQS)
        self.assertNotIn("REQ-002", payload.get("by_requirement") or {})

    def test_unresolved_target_is_not_applied(self):
        payload = _payload({
            "gap_id": "G4", "requirement_id": "REQ-002",
            "question": "q", "answer": "a", "origin": "MANDATORY_GAP",
            "gap_kind": "INCOMPLETE_EXISTING_AC",
            "source_quote": "not a real AC text"})
        self.assertNotIn("REQ-002", payload.get("by_requirement") or {})

    def test_unknown_gap_kind_is_rejected(self):
        payload = _payload({
            "gap_id": "G5", "requirement_id": "REQ-002",
            "question": "q", "answer": "a", "origin": "MANDATORY_GAP",
            "gap_kind": "SOMETHING_ELSE", "source_quote": AC5})
        self.assertNotIn("REQ-002", payload.get("by_requirement") or {})

    def test_user_cannot_inject_action(self):
        payload = _payload({
            "gap_id": "G6", "requirement_id": "REQ-002",
            "question": "q", "answer": "a", "origin": "MANDATORY_GAP",
            "gap_kind": "INCOMPLETE_EXISTING_AC", "source_quote": AC5,
            # user-supplied action must be ignored
            "clarification_action": "ADD_NEW_AC",
            "target_formal_ac_id": "REQ-002::AC:1"})
        item = payload["by_requirement"]["REQ-002"][0]
        self.assertEqual(item["clarification_action"],
                         "SUPPLEMENT_EXISTING_AC")
        self.assertEqual(item["target_formal_ac_id"], "REQ-002::AC:5")


class AnalyzerGapKindTests(unittest.TestCase):
    def test_analyzer_parses_gap_kind_and_drops_no_gap(self):
        from bank_uat.gap_analyzer import analyze_with_model

        class Fake:
            def generate_structured(self, prompt, schema):
                self.prompt = prompt
                return {"requirements": [{
                    "requirement_id": "REQ-002", "testable": True,
                    "questions": [
                        {"gap_type": "MISSING_AC", "question": "missing AC?",
                         "source_quote": AC5, "classification": "BLOCKING_GAP",
                         "unanswered_facts": "no AC for audit",
                         "reason": "needs a new AC",
                         "gap_kind": "MISSING_AC"},
                        {"gap_type": "NO_GAP_WORDING", "question": "ignore me",
                         "source_quote": AC5, "classification": "BLOCKING_GAP",
                         "unanswered_facts": "x", "reason": "y",
                         "gap_kind": "NO_GAP"}]}]}

        report = analyze_with_model(REQS, client=Fake())
        gaps = [g for req in report["requirements"] for g in req.get("gaps") or []]
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]["gap_kind"], "MISSING_AC")


if __name__ == "__main__":
    unittest.main(verbosity=2)
