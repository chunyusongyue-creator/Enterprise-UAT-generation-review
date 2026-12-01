# -*- coding: utf-8 -*-
"""Generic safe fallback replay of both real failed Runs + the hard-block cases.

20261123_044413: REQ-001 AI-only facts, REQ-002 clarification-evidenced append.
20261123_054218: REQ-001 un-evidenced AI append, REQ-002 clarification append.

Both must quarantine the AI candidate, keep the Clarified requirement, and let
the pipeline continue.  Genuine Base/authority problems must still block.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from bank_uat.enhancement_integrity import (
    assert_enhancement_integrity, evaluate_enhancement_integrity,
)

ROOT = Path(__file__).resolve().parents[1]
RUNS = {
    "20261123_044413": ROOT / "data/output/runs/20261123_044413",
    "20261123_054218": ROOT / "data/output/runs/20261123_054218",
}


def _load(run, name):
    return json.loads((run / name).read_text(encoding="utf-8"))


def _text(run):
    try:
        from docx import Document
        docx = next((run / "input_document").glob("*.docx"))
        return "\n".join(p.text for p in Document(str(docx)).paragraphs)
    except Exception:
        return ""


def _get(item, key, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(
        item, key, default)


def _replay(run, *, allow_fallback=True):
    base = _load(run, "Requirements_With_Clarifications.json")
    enhanced = _load(run, "Requirements_Enhanced.json")
    clar_path = run / "bank_v1" / "clarifications_applied.json"
    clar = (_load(run, "bank_v1/clarifications_applied.json")
            if clar_path.is_file() else {})
    return evaluate_enhancement_integrity(
        base, enhanced, document_text=_text(run),
        approved_clarifications=clar.get("by_requirement") or {},
        allow_base_fallback=allow_fallback)


class BothRunsFallbackTests(unittest.TestCase):
    def test_each_real_run_falls_back_instead_of_failing(self):
        for run_id, run in RUNS.items():
            if not (run / "Requirements_Enhanced.json").is_file():
                self.skipTest(f"{run_id} is not present")
            with self.subTest(run_id=run_id):
                report = _replay(run)
                self.assertEqual(report["overall_status"],
                                 "ENHANCEMENT_FALLBACK_CLARIFIED")
                self.assertFalse(report["blocking"])
                self.assertTrue(report["fallback_to_clarified"])
                self.assertEqual(sorted(report["fallback_requirement_ids"]),
                                 ["REQ-001", "REQ-002"])
                # The controlled fallback must be accepted by the Guard.
                assert_enhancement_integrity(report,
                                             allow_review_fallback=True)

    def test_verified_input_is_the_clarified_requirement(self):
        for run_id, run in RUNS.items():
            if not (run / "Requirements_Enhanced.json").is_file():
                self.skipTest(f"{run_id} is not present")
            with self.subTest(run_id=run_id):
                report = _replay(run)
                verified = {_get(item, "requirement_id"): item
                            for item in report["verified_requirements"]}
                self.assertEqual(sorted(verified), ["REQ-001", "REQ-002"])
                for req in verified.values():
                    acs = [str(ac) for ac in
                           list(_get(req, "acceptance_criteria", []) or [])]
                    # No AI-only AC may leak into the verified input.
                    self.assertFalse(
                        any("notification must be sent" in ac for ac in acs))
                    self.assertFalse(any("REVERSED" in ac for ac in acs))

    def test_human_supplement_is_preserved(self):
        run = RUNS["20261123_054218"]
        if not (run / "Requirements_Enhanced.json").is_file():
            self.skipTest("run not present")
        report = _replay(run)
        verified = {_get(item, "requirement_id"): item
                    for item in report["verified_requirements"]}
        description = str(_get(verified["REQ-002"], "description", ""))
        self.assertIn("REVERSED", description)

    def test_without_fallback_flag_the_same_run_still_blocks(self):
        run = RUNS["20261123_054218"]
        if not (run / "Requirements_Enhanced.json").is_file():
            self.skipTest("run not present")
        report = _replay(run, allow_fallback=False)
        self.assertEqual(report["overall_status"], "BLOCKED")
        self.assertTrue(report["blocking"])
        self.assertEqual(report["verified_requirements"], [])

    def test_missing_clarified_requirement_still_blocks(self):
        base = [{"requirement_id": "REQ-001",
                 "description": "d", "acceptance_criteria": ["A1"]}]
        enhanced = [{"requirement_id": "REQ-002",
                     "description": "d", "acceptance_criteria": ["A1"]}]
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text="", allow_base_fallback=True)
        self.assertEqual(report["overall_status"], "BLOCKED")
        self.assertTrue(report["blocking"])

    def test_base_with_no_ac_is_not_safely_fallbackable(self):
        base = [{"requirement_id": "REQ-001", "description": "d",
                 "acceptance_criteria": []}]
        enhanced = [{"requirement_id": "REQ-001", "description": "d",
                     "acceptance_criteria": ["AI AC 1", "AI AC 2"]}]
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text="", allow_base_fallback=True)
        self.assertEqual(report["overall_status"], "BLOCKED")
        self.assertTrue(report["blocking"])

    def test_rewritten_formal_ac_is_quarantined_and_falls_back(self):
        base = [{"requirement_id": "REQ-001", "description": "d",
                 "acceptance_criteria": ["A1", "A2"]}]
        enhanced = [{"requirement_id": "REQ-001", "description": "d",
                     "acceptance_criteria": ["A1", "A2 changed"]}]
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text="d A1 A2", allow_base_fallback=True)
        self.assertEqual(report["overall_status"],
                         "ENHANCEMENT_FALLBACK_CLARIFIED")
        verified = report["verified_requirements"][0]
        self.assertEqual(_get(verified, "acceptance_criteria"), ["A1", "A2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
