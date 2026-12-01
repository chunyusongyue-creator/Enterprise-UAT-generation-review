# -*- coding: utf-8 -*-
"""Human supplement: AI suggests, user submits, Python+LLM validate, auto-apply.

* Only ``ANSWERED_VALID`` rows become ``VALIDATED_HUMAN_SUPPLEMENT`` and enter
  ``by_requirement``; every other row is ``SUGGESTION_ONLY`` and never applied.
* ``filter_clarifications`` refuses ``SUGGESTION_ONLY`` even if a caller marks
  it approved (defense in depth).
* The single "confirm and generate" click is the only approval; success sets
  the pending pipeline flag, so there is no second approval button.
* Progress pollers default to 5 seconds.
"""
from __future__ import annotations

import unittest
from pathlib import Path

from bank_uat.clarifications import (
    ANSWERED_VALID, build_validated_clarification_payload, filter_clarifications,
)

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8-sig")
SRC = (ROOT / "bank_uat" / "clarifications.py").read_text(encoding="utf-8")


def _validation():
    return {
        "status": "COMPLETED",
        "items": [
            {"requirement_id": "REQ-002", "question_id": "GAP-1",
             "question": "主业务状态应更新为什么？",
             "answer": "更新为 REVERSED，最终状态，资金已退回。",
             "origin": "MANDATORY_GAP", "status": ANSWERED_VALID,
             "reason": "明确给出 REVERSED", "business_fact": "REVERSED"},
            {"requirement_id": "REQ-002", "question_id": "GAP-2",
             "question": "通知渠道？", "answer": "短信或邮件",
             "origin": "OPTIONAL_SUGGESTION", "status": "ANSWER_INSUFFICIENT",
             "reason": "未明确最终渠道"},
        ],
    }


class HumanSupplementPayloadTests(unittest.TestCase):
    def setUp(self):
        self.payload = build_validated_clarification_payload(
            _validation(), input_sha256="ABC", input_file_name="x.docx",
            backend="direct_api", model="deepseek")

    def test_only_validated_answer_is_authoritative(self):
        applied = self.payload["by_requirement"]["REQ-002"]
        self.assertEqual(len(applied), 1)
        self.assertEqual(applied[0]["question_id"], "GAP-1")
        self.assertEqual(applied[0]["authority"],
                         "VALIDATED_HUMAN_SUPPLEMENT")
        self.assertTrue(applied[0]["approved"])

    def test_rejected_or_optional_answer_is_suggestion_only(self):
        audit = {item["question_id"]: item
                 for item in self.payload["answers_audit"]}
        self.assertEqual(audit["GAP-1"]["authority"],
                         "VALIDATED_HUMAN_SUPPLEMENT")
        self.assertTrue(audit["GAP-1"]["applied"])
        self.assertEqual(audit["GAP-2"]["authority"], "SUGGESTION_ONLY")
        self.assertFalse(audit["GAP-2"]["applied"])
        self.assertFalse(audit["GAP-2"]["approved"])

    def test_file_approval_is_not_evidence_of_each_answer(self):
        self.assertTrue(self.payload["approved"])
        self.assertEqual(
            self.payload["authority"], "HUMAN_APPROVED_CLARIFICATION")
        self.assertFalse(self.payload["source_requirement_modified"])

    def test_original_formal_ac_is_not_rewritten(self):
        # The payload only carries clarification answers; no AC array.
        self.assertNotIn("acceptance_criteria",
                         str(self.payload.get("by_requirement")))


class ClarificationFilterTests(unittest.TestCase):
    def test_suggestion_only_is_never_accepted(self):
        payload = {
            "input_sha256": "abc",
            "by_requirement": {"REQ-002": [{
                "question_id": "GAP-2", "question": "q", "answer": "a",
                "approved": True, "authority": "SUGGESTION_ONLY",
                "validation": {"status": ANSWERED_VALID},
            }]},
        }
        accepted, report = filter_clarifications(
            payload, input_sha256="abc", requirement_ids=["REQ-002"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected"], 1)

    def test_validated_supplement_is_accepted(self):
        payload = {
            "input_sha256": "abc",
            "by_requirement": {"REQ-002": [{
                "question_id": "GAP-1", "question": "q", "answer": "a",
                "approved": True,
                "authority": "VALIDATED_HUMAN_SUPPLEMENT",
                "validation": {"status": ANSWERED_VALID},
            }]},
        }
        accepted, report = filter_clarifications(
            payload, input_sha256="abc", requirement_ids=["REQ-002"])
        self.assertEqual(len(accepted["REQ-002"]), 1)
        self.assertEqual(report["accepted"], 1)


class SingleApprovalFlowTests(unittest.TestCase):
    def test_confirm_click_is_the_only_approval_and_auto_starts(self):
        anchor = "if _uat_apply_preflight_answers(answered):"
        index = APP.index(anchor)
        window = APP[index:index + 400]
        # Success sets the pending pipeline flag: no second confirmation.
        self.assertIn("_uat_pending_pipeline_execute", window)
        # There must be no second "approve" button after validation.
        self.assertNotIn("再确认", APP)
        self.assertNotIn("再次批准", APP)

    def test_apply_writes_validated_payload_and_path(self):
        self.assertIn("build_validated_clarification_payload", APP)
        self.assertIn("_uat_clarifications_pending.json", APP)
        self.assertIn("_uat_clarifications_path", APP)

    def test_apply_failure_keeps_panel_and_does_not_start(self):
        anchor = "if rejected_mandatory:"
        index = APP.index(anchor)
        window = APP[index:index + 1500]
        self.assertIn("return False", window)


class PollIntervalTests(unittest.TestCase):
    def test_progress_pollers_are_five_seconds(self):
        self.assertIn("@st.fragment(run_every=5)", APP)
        self.assertIn('@st.fragment(run_every="5s")', APP)
        self.assertNotIn("@st.fragment(run_every=1)", APP)

    def test_generation_monitor_uses_five_seconds(self):
        index = APP.index("def _uat_monitor_background_generation():")
        prefix = APP[index - 80:index]
        self.assertIn('run_every="5s"', prefix)

    def test_authority_markers_exist(self):
        self.assertIn("VALIDATED_HUMAN_SUPPLEMENT", SRC)
        self.assertIn("SUGGESTION_ONLY", SRC)


if __name__ == "__main__":
    unittest.main(verbosity=2)
