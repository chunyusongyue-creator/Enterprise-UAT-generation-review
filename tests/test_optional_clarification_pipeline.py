# -*- coding: utf-8 -*-
"""Optional risk suggestion -> validated clarification -> Generator context.

Uses the real production functions in ``bank_uat.clarifications`` (semantic
validation with a fake client, payload builder, and the same
``filter_clarifications`` gate that ai_main.py applies before generation).
"""
from __future__ import annotations

import re
import unittest

from bank_uat.clarifications import (
    ANSWERED_VALID,
    build_validated_clarification_payload,
    filter_clarifications,
    validate_answers,
)

REQUIREMENTS = [{
    "requirement_id": "REQ-001",
    "description": "Notification is sent after a transfer.",
    "acceptance_criteria": ["1. Notify the customer after submission."],
}]


class _FakeClient:
    def __init__(self, verdicts=None):
        self.verdicts = verdicts or {}

    def generate_structured(self, prompt, schema):
        ids = re.findall(r'"question_id": "([^"]+)"', prompt)
        return {"results": [
            {"question_id": qid,
             "status": self.verdicts.get(qid, ANSWERED_VALID),
             "reason": "test reason",
             "business_fact": "test fact"}
            for qid in ids]}


def _optional(gap_id, answer, requirement_id="REQ-001"):
    return {"gap_id": gap_id, "requirement_id": requirement_id,
            "question": "Which notification channel is used?",
            "source_quote": "", "answer": answer,
            "origin": "OPTIONAL_SUGGESTION"}


def _mandatory(gap_id, answer, requirement_id="REQ-001"):
    return {"gap_id": gap_id, "requirement_id": requirement_id,
            "question": "What exact transaction status should the customer see?",
            "source_quote": "", "answer": answer,
            "origin": "MANDATORY_GAP"}


class OptionalClarificationPipelineTests(unittest.TestCase):
    def _flow(self, answered, verdicts=None):
        validation = validate_answers(answered, REQUIREMENTS,
                                      client=_FakeClient(verdicts))
        payload = build_validated_clarification_payload(
            validation, input_sha256="sha-input", input_file_name="f.docx",
            backend="direct_api", model="deepseek-v4.1-flash")
        accepted, report = filter_clarifications(
            payload, input_sha256="sha-input", requirement_ids=["REQ-001"])
        return validation, payload, accepted, report

    def test_valid_optional_reaches_generator_with_origin(self):
        v, p, acc, rep = self._flow([_optional("OPT-1", "SMS")])
        self.assertEqual(v["status"], "COMPLETED")
        self.assertTrue(acc.get("REQ-001"))
        item = acc["REQ-001"][0]
        self.assertEqual(item["origin"], "OPTIONAL_SUGGESTION")
        self.assertEqual(item["answer"], "SMS")
        self.assertTrue(item["approved"])
        self.assertEqual(rep["accepted"], 1)

    def test_unselected_optional_is_never_promoted(self):
        v, p, acc, rep = self._flow([])
        self.assertEqual(v["status"], "COMPLETED")
        self.assertEqual(p["by_requirement"], {})
        self.assertFalse(p["approved"])
        self.assertFalse(acc)
        self.assertEqual(rep["accepted"], 0)

    def test_insufficient_optional_not_promoted_but_audited(self):
        v, p, acc, rep = self._flow(
            [_optional("OPT-1", "maybe")],
            {"OPT-1": "ANSWER_INSUFFICIENT"})
        self.assertEqual(p["by_requirement"], {})
        self.assertFalse(acc)
        self.assertEqual(len(p["answers_audit"]), 1)
        self.assertFalse(p["answers_audit"][0]["approved"])
        self.assertEqual(p["answers_audit"][0]["status"], "ANSWER_INSUFFICIENT")

    def test_mandatory_and_optional_keep_distinct_origins(self):
        v, p, acc, rep = self._flow([
            _mandatory("GAP-1", "REVERSED"),
            _optional("OPT-1", "SMS"),
        ])
        origins = {a["question_id"]: a["origin"]
                   for a in p["by_requirement"]["REQ-001"]}
        self.assertEqual(origins["GAP-1"], "MANDATORY_GAP")
        self.assertEqual(origins["OPT-1"], "OPTIONAL_SUGGESTION")
        self.assertEqual(rep["accepted"], 2)

    def test_cross_requirement_suggestion_is_rejected(self):
        v, p, acc, rep = self._flow([
            _optional("OPT-1", "SMS", requirement_id="REQ-001"),
        ])
        accepted, report = filter_clarifications(
            p, input_sha256="sha-input", requirement_ids=["REQ-002"])
        self.assertFalse(accepted)
        self.assertGreater(report["rejected"], 0)

    def test_sha_mismatch_rejected(self):
        v, p, acc, rep = self._flow([_optional("OPT-1", "SMS")])
        accepted, report = filter_clarifications(
            p, input_sha256="other-document", requirement_ids=["REQ-001"])
        self.assertFalse(accepted)


if __name__ == "__main__":
    unittest.main(verbosity=2)
