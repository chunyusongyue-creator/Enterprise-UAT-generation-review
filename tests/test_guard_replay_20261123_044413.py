# -*- coding: utf-8 -*-
"""Offline replay of the real Run 20261123_044413 through the Guard.

The Run was blocked by ``AC_IDENTITY_AC_SOURCE_MISMATCH`` because REQ-002's
Enhanced set appends AC #6. That AC is a faithful codification of the
human-approved clarification (``GAP-ce40ff35d22d`` -> REVERSED). The Guard must
quarantine the appended AC and let the Base/Clarified requirement fall back
instead of failing the whole pipeline.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from bank_uat.ac_identity import check_requirement_ac_identity
from bank_uat.enhancement_integrity import (
    assert_enhancement_integrity, evaluate_enhancement_integrity,
)

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "data" / "output" / "runs" / "20261123_044413"


def _load(name):
    return json.loads((RUN / name).read_text(encoding="utf-8"))


@unittest.skipUnless((RUN / "Requirements_Enhanced.json").is_file(),
                     "real Run 20261123_044413 is not present")
class GuardReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = _load("Requirements_With_Clarifications.json")
        cls.enhanced = _load("Requirements_Enhanced.json")
        cls.applied = _load("bank_v1/clarifications_applied.json")
        cls.clar = cls.applied.get("by_requirement") or {}
        try:
            from docx import Document
            doc = Document(str(RUN / "input_document"
                               / "AI_UAT_2_Complex_Requirements.docx"))
            cls.text = "\n".join(p.text for p in doc.paragraphs)
        except Exception:
            cls.text = ""
        cls.report = evaluate_enhancement_integrity(
            cls.base, cls.enhanced, document_text=cls.text,
            approved_clarifications=cls.clar, allow_base_fallback=True)
        cls.ac_by_id = {
            item["requirement_id"]: item
            for item in cls.report["ac_identity"]["requirements"]}

    def test_req002_append_is_not_guessed_as_clarification(self):
        # Provenance is no longer inferred from business keywords. An appended
        # AC with no explicit clarification-record link stays AI-only and blocks
        # the Enhanced candidate; the safe fallback still continues the run.
        item = self.ac_by_id["REQ-002"]
        self.assertEqual(item["status"], "AC_SOURCE_MISMATCH")
        self.assertTrue(item["append_only"])
        self.assertEqual(item["append_evidence"], "AI_ONLY")
        self.assertTrue(item["blocking"])
        self.assertEqual(item["extra_enhanced_ac_indices"], [6])
        diff = item["differences"][0]
        self.assertEqual(diff["kind"], "EXTRA_IN_ENHANCED")
        self.assertEqual(diff["new_ac_source"], "ENHANCED_AI_OUTPUT")
        self.assertFalse(diff["clarification_evidenced"])
        self.assertEqual(self.report["overall_status"],
                         "ENHANCEMENT_FALLBACK_CLARIFIED")

    def test_req001_stays_aligned(self):
        item = self.ac_by_id["REQ-001"]
        self.assertEqual(item["status"], "AC_SOURCE_ALIGNED")
        self.assertFalse(item["append_only"])
        self.assertFalse(item["blocking"])

    def test_guard_no_longer_fails_the_whole_run(self):
        self.assertEqual(self.report["overall_status"],
                         "ENHANCEMENT_FALLBACK_CLARIFIED")
        self.assertFalse(self.report["blocking"])
        self.assertTrue(self.report.get("fallback_to_clarified"))
        self.assertIn("REQ-002", self.report["fallback_requirement_ids"])
        self.assertIn("REQ-001", self.report["fallback_requirement_ids"])
        # Must not raise when the controlled review fallback is enabled.
        assert_enhancement_integrity(self.report, allow_review_fallback=True)

    def test_appended_ac_is_quarantined_from_verified_requirements(self):
        verified = {r.get("requirement_id"): r
                    for r in self.report.get("verified_requirements") or []}
        self.assertEqual(verified["REQ-002"]["acceptance_criteria"],
                         self.ac_by_id["REQ-002"]["base_ac_texts"])
        self.assertFalse(any("REVERSED" in str(ac)
                             for ac in verified["REQ-002"]
                             ["acceptance_criteria"]))

    def test_real_ai_only_facts_are_preserved_verbatim(self):
        req1 = next(r for r in self.report["records"]
                    if r["requirement_id"] == "REQ-001")
        facts = {c["item_id"]: c["fact"]
                 for c in req1["ai_only_candidates"]}
        self.assertEqual(
            facts["REQ-001::business_process::7b589e68b3"],
            "The external provider confirms the transfer result as success, "
            "failure before debit, failure after debit, or delayed "
            "confirmation.")
        req2 = next(r for r in self.report["records"]
                    if r["requirement_id"] == "REQ-002")
        facts2 = {c["item_id"]: c["fact"]
                  for c in req2["ai_only_candidates"]}
        self.assertIn(
            "6. Given reversal is completed, then the original transaction "
            "main business status must be updated to `REVERSED`",
            facts2["REQ-002::acceptance_criteria::07b60d4e82"])

    def test_approved_clarification_identity_is_attributed(self):
        item = self.ac_by_id["REQ-002"]
        self.assertEqual(item["approved_clarification_count"], 1)
        clar = item["approved_clarifications"][0]
        self.assertEqual(clar["question_id"], "GAP-ce40ff35d22d")
        self.assertEqual(clar["source"], "APPROVED_CLARIFICATION")
        self.assertTrue(clar["approval_verified"])
        self.assertIn("REVERSED", clar["answer"])

    def test_unrelated_extra_ac_still_blocks(self):
        # A second, unrelated extra AC must remain a hard block.
        base = [{"requirement_id": "R", "description": "d",
                 "acceptance_criteria": ["A1", "A2"]}]
        enhanced = [{"requirement_id": "R", "description": "d",
                     "acceptance_criteria": ["A1", "A2",
                                             "NEW: unlimited refunds"]}]
        report = check_requirement_ac_identity(base, enhanced)
        self.assertTrue(report["blocking"])
        self.assertEqual(
            report["requirements"][0]["differences"][0]["new_ac_source"],
            "ENHANCED_AI_OUTPUT")


if __name__ == "__main__":
    unittest.main(verbosity=2)
