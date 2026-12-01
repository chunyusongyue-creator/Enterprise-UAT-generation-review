# -*- coding: utf-8 -*-
import hashlib
import unittest

from bank_uat.clarifications import filter_clarifications
from bank_uat.validation import validate_cases

SHA = "sha-1"
ANSWER = "The status must be REVERSED"


def _payload(run_id, answer_run=None, rid="REQ-001", sha=SHA):
    item = {
        "question_id": "Q1", "question": "q", "answer": ANSWER,
        "approved": True, "authority": "VALIDATED_HUMAN_SUPPLEMENT",
        "validation": {"status": "ANSWERED_VALID"},
    }
    if answer_run is not None:
        item["run_id"] = answer_run
    return {"input_sha256": sha, "run_id": run_id,
            "by_requirement": {rid: [item]}}


class CrossRunIsolationTests(unittest.TestCase):
    def _accept(self, payload, run_id="RUN-B"):
        return filter_clarifications(payload, input_sha256=SHA,
                                     requirement_ids=["REQ-001"], run_id=run_id)

    def test_same_input_different_run_rejected(self):
        accepted, report = self._accept(_payload("RUN-A"))
        self.assertEqual(accepted, {})
        self.assertTrue(report["reasons"])

    def test_same_run_accepted(self):
        accepted, report = self._accept(_payload("RUN-B"))
        self.assertEqual(len(accepted["REQ-001"]), 1)

    def test_modified_run_id_rejected(self):
        accepted, report = self._accept(_payload("RUN-A"), run_id="RUN-B")
        self.assertEqual(accepted, {})

    def test_missing_run_id_rejected(self):
        accepted, report = self._accept(_payload(""))
        self.assertEqual(accepted, {})

    def test_mixed_payload_only_current_run_accepted(self):
        accepted, report = self._accept(_payload("RUN-B", answer_run="RUN-A"))
        self.assertEqual(accepted, {})

    def test_resume_same_run_accepted(self):
        accepted, _ = self._accept(_payload("RUN-B"))
        accepted2, _ = self._accept(_payload("RUN-B"))
        self.assertEqual(len(accepted["REQ-001"]), 1)
        self.assertEqual(len(accepted2["REQ-001"]), 1)

    def test_cross_run_and_requirement_rejected(self):
        accepted, report = filter_clarifications(
            _payload("RUN-A", rid="REQ-999"), input_sha256=SHA,
            requirement_ids=["REQ-001"], run_id="RUN-B")
        self.assertEqual(accepted, {})


def _claims(ac_id, source_text, order, rid="REQ-001"):
    digest = hashlib.sha256(
        ("REQ-001" + "|" + str(order) + "|" + source_text).encode()).hexdigest()
    return {"records": [{
        "case_id": "AI-TC-001", "requirement_id": "REQ-001",
        "claims": [{"ac_id": ac_id, "requirement_id": rid,
                    "source_order": order, "source_text": source_text,
                    "source_digest": digest, "run_id": "RUN-A",
                    "provenance": "GENERATOR_DECLARED"}]}]}


class NativeClaimTraceTests(unittest.TestCase):
    def _reqs(self):
        return [{"requirement_id": "REQ-001", "description": "d",
                 "acceptance_criteria": ["1. a", "The system must notify."]}]

    def _case(self):
        return [{"test_case_id": "AI-TC-001", "requirement_id": "REQ-001",
                 "scenario": "The system must notify.",
                 "expected_result": "The system must notify. ok",
                 "test_steps": ["s"], "test_data": {},
                 "ac_ref": "原文第2条"}]

    def _row(self, claims, run_id=""):
        report = validate_cases(self._reqs(), self._case(),
                                native_claims=claims, run_id=run_id)
        return report["case_results"][0]

    def test_valid_claim_trace(self):
        row = self._row(_claims("REQ-001::AC:2", "The system must notify.", 2))
        self.assertEqual(row.get("native_claim_ac_id"), "REQ-001::AC:2")
        status = (row.get("evidence") or {}).get("mapping_status")
        if status == "SOURCE_MATCHED":
            self.assertEqual(row.get("acceptance_criterion_id"),
                             "REQ-001::AC:2")
        else:
            self.assertEqual(row.get("acceptance_criterion_id"), "")

    def test_invalid_ac_id_rejected(self):
        row = self._row(_claims("REQ-001::AC:9", "The system must notify.", 2))
        self.assertFalse(row.get("native_claim_ac_id"))

    def test_bad_digest_rejected(self):
        claims = _claims("REQ-001::AC:2", "The system must notify.", 2)
        claims["records"][0]["claims"][0]["source_digest"] = "bad"
        self.assertFalse(self._row(claims).get("native_claim_ac_id"))

    def test_cross_requirement_claim_rejected(self):
        claims = _claims("REQ-001::AC:2", "The system must notify.", 2,
                         rid="REQ-002")
        self.assertFalse(self._row(claims).get("native_claim_ac_id"))


    def test_cross_run_claim_rejected(self):
        row = self._row(_claims("REQ-001::AC:2", "The system must notify.", 2),
                        run_id="RUN-B")
        self.assertFalse(row.get("native_claim_ac_id"))

    def test_same_run_claim_accepted(self):
        row = self._row(_claims("REQ-001::AC:2", "The system must notify.", 2),
                        run_id="RUN-A")
        self.assertEqual(row.get("native_claim_ac_id"), "REQ-001::AC:2")



if __name__ == "__main__":
    unittest.main(verbosity=2)
