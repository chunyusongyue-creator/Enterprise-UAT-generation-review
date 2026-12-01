# -*- coding: utf-8 -*-
"""P2: every trusted Formal AC gets exactly one Preflight review record."""
from __future__ import annotations

import unittest

from bank_uat.gap_analyzer import analyze_with_model

REQS = [{"requirement_id": "REQ-001", "description": "d",
         "acceptance_criteria": ["AC1 text", "AC2 text", "AC3 text"]}]


class _Fake:
    def __init__(self, reviews, questions=None):
        self.reviews = reviews
        self.questions = questions or []
        self.prompt = ""

    def generate_structured(self, prompt, schema):
        self.prompt = prompt
        return {"requirements": [{"requirement_id": "REQ-001",
                                  "testable": True,
                                  "questions": self.questions,
                                  "ac_reviews": self.reviews}]}


def _run(reviews, questions=None):
    report = analyze_with_model(REQS, client=_Fake(reviews, questions))
    return report["requirements"][0]


class PreflightAcReviewTests(unittest.TestCase):
    def test_complete_set_is_evaluated(self):
        item = _run([
            {"formal_ac_id": "REQ-001::AC:1", "review_status": "EVALUATED",
             "gap_classification": "NO_GAP", "reasoning": "ok"},
            {"formal_ac_id": "REQ-001::AC:2", "review_status": "EVALUATED",
             "gap_classification": "MANDATORY_GAP", "reasoning": "gap"},
            {"formal_ac_id": "REQ-001::AC:3", "review_status": "UNCERTAIN",
             "gap_classification": "", "reasoning": "unsure"}])
        reviews = {r["formal_ac_id"]: r for r in item["ac_reviews"]}
        self.assertEqual(len(reviews), 3)
        self.assertEqual(reviews["REQ-001::AC:1"]["review_status"], "EVALUATED")
        self.assertEqual(reviews["REQ-001::AC:2"]["gap_classification"],
                         "MANDATORY_GAP")
        self.assertEqual(reviews["REQ-001::AC:3"]["review_status"], "UNCERTAIN")

    def test_missing_ac_is_not_evaluated(self):
        item = _run([
            {"formal_ac_id": "REQ-001::AC:1", "review_status": "EVALUATED",
             "gap_classification": "NO_GAP", "reasoning": "ok"},
            {"formal_ac_id": "REQ-001::AC:2", "review_status": "EVALUATED",
             "gap_classification": "NO_GAP", "reasoning": "ok"}])
        reviews = {r["formal_ac_id"]: r for r in item["ac_reviews"]}
        self.assertEqual(reviews["REQ-001::AC:3"]["review_status"],
                         "NOT_EVALUATED")
        self.assertEqual(reviews["REQ-001::AC:3"]["gap_classification"], "")

    def test_invalid_ac_id_is_ignored(self):
        item = _run([
            {"formal_ac_id": "REQ-001::AC:9", "review_status": "EVALUATED",
             "gap_classification": "NO_GAP", "reasoning": "x"}])
        self.assertEqual(
            {r["review_status"] for r in item["ac_reviews"]},
            {"NOT_EVALUATED"})

    def test_duplicate_ac_id_keeps_first_only(self):
        item = _run([
            {"formal_ac_id": "REQ-001::AC:1", "review_status": "EVALUATED",
             "gap_classification": "NO_GAP", "reasoning": "a"},
            {"formal_ac_id": "REQ-001::AC:1", "review_status": "EVALUATED",
             "gap_classification": "MANDATORY_GAP", "reasoning": "b"}])
        ids = [r["formal_ac_id"] for r in item["ac_reviews"]]
        self.assertEqual(ids.count("REQ-001::AC:1"), 1)
        reviews = {r["formal_ac_id"]: r for r in item["ac_reviews"]}
        self.assertEqual(reviews["REQ-001::AC:1"]["gap_classification"],
                         "NO_GAP")

    def test_llm_question_without_keyword_is_accepted(self):
        fake = _Fake([], questions=[{
            "gap_type": "DUPLICATE_REQUEST_IDENTIFICATION_UNDEFINED",
            "question": "Which formal rule identifies a duplicate request?",
            "source_quote": "AC3 text",
            "classification": "BLOCKING_GAP",
            "unanswered_facts": "no identification rule",
            "reason": "AC3 cannot be executed reliably"}])
        item = analyze_with_model(REQS, client=fake)["requirements"][0]
        self.assertTrue(any(g.get("blocking") for g in item.get("gaps") or []))
        self.assertIn("formal_acs", fake.prompt)
        self.assertIn("ac_reviews", fake.prompt)


if __name__ == "__main__":
    unittest.main(verbosity=2)
