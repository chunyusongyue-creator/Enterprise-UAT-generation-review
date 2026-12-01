# -*- coding: utf-8 -*-
"""AC evidence data-flow tests (offline; real Run snapshot is read-only).

Covers the required 8 situations and the real Run 20261109_071628 recompute.
No file under data/output is written.
"""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from openpyxl import load_workbook

from bank_uat.semantic_cache import active_verdicts
from bank_uat.validation import audit_case_evidence, semantic_verdicts_current

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / "data" / "output" / "runs" / "20261109_071628"

REQS = {"requirements": [{
    "requirement_id": "REQ-001",
    "description": "Given a transfer, the system must create it.",
    "acceptance_criteria": ["1. Given balance is enough, the transfer is created."]}]}


def _case(expected="转账创建成功"):
    return {"test_case_id": "T1", "requirement_id": "REQ-001",
            "scenario": "transfer", "preconditions": "ok",
            "test_data": '{"金额":"100"}', "test_steps": "1. submit",
            "expected_result": expected}


def _sem(verdict="VERIFIED", marker="AC-1", evidence="转账创建成功", overall="CONFORMS"):
    return {"semantic_alignment": overall,
            "ac_matches": [{"ac_marker": marker, "verdict": verdict,
                            "reason": "reviewer reason", "evidence": evidence}]}


class AcEvidenceGateTests(unittest.TestCase):
    def _audit(self, semantics, ac_ref="原文第1条", case=None):
        return audit_case_evidence(
            REQS, {"test_cases": [case or _case()]},
            ac_attribution={"T1": {"requirement_id": "REQ-001", "ac_ref": ac_ref}},
            semantic_verdicts={"T1": semantics})["case_results"][0]

    def test_01_valid_ac_and_per_ac_conforms_pass_design(self):
        row = self._audit(_sem())
        self.assertEqual(row["ac_verification"]["status"], "VERIFIED")
        self.assertEqual(row["verdict"]["business_semantics"], "REVIEWER_CONFORMS")
        self.assertEqual(row["status_v2"], "PASS")
        self.assertEqual(row["status_reason_v2"], "SEMANTICS_AND_SOURCE_VERIFIED")
        self.assertEqual(row["status"], "NEEDS_EVIDENCE")  # no embedded quote

    def test_02_overall_conforms_without_per_ac_is_not_verified(self):
        row = self._audit({"semantic_alignment": "CONFORMS"})
        self.assertEqual(row["ac_verification"]["status"], "NOT_EVALUATED")
        self.assertEqual(row["ac_verification"]["missing"], ["1"])
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "AC_SEMANTICS_NOT_EVALUATED")

    def test_03_invalid_ac_cannot_pass(self):
        row = self._audit(_sem(), ac_ref="原文第9条")
        self.assertEqual(row["ac_verification"]["status"], "NOT_APPLICABLE")
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "AC_SOURCE_UNVERIFIED")

    def test_04_ac_ref_alone_cannot_pass(self):
        row = self._audit({})
        self.assertEqual(row["ac_verification"]["status"], "NOT_EVALUATED")
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "REVIEWER_SEMANTICS_MISSING")

    def test_05_partial_claim_blocks_verification(self):
        row = self._audit(_sem(verdict="PARTIAL"))
        self.assertEqual(row["ac_verification"]["status"], "BLOCKED")
        self.assertEqual(row["ac_verification"]["blocking"][0]["verdict"], "PARTIAL")
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "AC_VERIFICATION_INCOMPLETE")

    def test_06_contradicts_claim_blocks_verification(self):
        row = self._audit(_sem(verdict="CONTRADICTS"))
        self.assertEqual(row["ac_verification"]["status"], "BLOCKED")
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "AC_VERIFICATION_INCOMPLETE")

    def test_07_changed_case_invalidates_old_semantics(self):
        entry = {"case_content_sha256": "0" * 64,
                 "semantic_alignment": "CONFORMS",
                 "ac_matches": _sem()["ac_matches"]}
        # The Reviewer evidence excerpt no longer exists in the modified case.
        changed = dict(_case(), expected_result="客户收到通知")
        self.assertEqual(semantic_verdicts_current(entry, changed, "原文第1条"),
                         "MISMATCH")
        # Unchanged case with matching evidence excerpt is accepted for legacy.
        self.assertEqual(semantic_verdicts_current(entry, _case(), "原文第1条"),
                         "EVIDENCE_MATCH")

    def test_08_real_ac_but_unrelated_evidence_cannot_verify(self):
        row = self._audit(_sem(evidence="与当前案例无关的另一段业务原文"))
        self.assertEqual(row["ac_verification"]["status"], "BLOCKED")
        self.assertFalse(row["ac_verification"]["claims"][0]["evidence_in_case"])
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")

    def test_09_marker_adapter_accepts_ac_dash_and_chinese_forms(self):
        for marker in ("AC-1", "AC1", "AC 1", "原文第1条"):
            row = self._audit(_sem(marker=marker))
            self.assertEqual(row["ac_verification"]["status"], "VERIFIED",
                             f"marker {marker!r} not matched")


@unittest.skipUnless(RUN.is_dir(), "Historical Run 20261109_071628 is not distributed")
class RealRunSnapshotTests(unittest.TestCase):
    """Recompute the real Run without writing anything."""

    @classmethod
    def setUpClass(cls):
        if not (RUN / "UAT_Final.xlsx").is_file():
            raise unittest.SkipTest("real Run snapshot not present")
        cls.requirements = json.loads(
            (RUN / "Requirements_Base.json").read_text(encoding="utf-8"))
        cls.ac_ref = json.loads(
            (RUN / "bank_v1" / "ac_ref.json").read_text(encoding="utf-8"))["cases"]
        cls.store = json.loads(
            (RUN / "bank_v1" / "reviewer_semantics.json").read_text(encoding="utf-8"))
        workbook = load_workbook(RUN / "UAT_Final.xlsx", read_only=True, data_only=True)
        sheet = workbook[workbook.sheetnames[0]]
        iterator = sheet.iter_rows(values_only=True)
        header = next(iterator)
        cls.rows = []
        for values in iterator:
            if not any(value is not None and str(value).strip() for value in values):
                continue
            cls.rows.append({header[i]: value for i, value in enumerate(values)
                             if i < len(header) and header[i]})
        workbook.close()

    def test_10_real_run_all_claimed_acs_are_read_and_verified(self):
        validated = {}
        for case_id, entry in active_verdicts(self.store).items():
            row = next((item for item in self.rows
                        if str(item.get("Test Case ID")) == case_id), None)
            self.assertIsNotNone(row, case_id)
            match = semantic_verdicts_current(
                entry, row, str((self.ac_ref.get(case_id) or {}).get("ac_ref") or ""))
            self.assertEqual(match, "EVIDENCE_MATCH", case_id)
            entry = dict(entry)
            entry["fingerprint_check"] = match
            validated[case_id] = entry
        report = audit_case_evidence(
            self.requirements, {"test_cases": self.rows},
            ac_attribution=self.ac_ref, semantic_verdicts=validated)
        self.assertEqual(report["dimension_counts"]["ac_verification"]["VERIFIED"], 8)
        self.assertEqual(report["dimension_counts"]["ac_verification"]["NOT_APPLICABLE"], 0)
        self.assertEqual(report["dimension_counts"]["business_semantics"]["REVIEWER_CONFORMS"], 8)
        self.assertEqual(report["counts_v2"]["PASS"], 8)
        # v1 stays strict: no case carries its own verbatim quote.
        self.assertEqual(report["counts"]["NEEDS_EVIDENCE"], 8)
        self.assertEqual(report["schema_version"], "BANK_V1_EVIDENCE_AUDIT_V8")
        for row in report["case_results"]:
            self.assertEqual(row["ac_verification"]["status"], "VERIFIED")
            self.assertEqual(row["status_v2"], "PASS")
            self.assertTrue(row["ac_verification"]["claims"])
            self.assertTrue(all(item["evidence_in_case"]
                                for item in row["ac_verification"]["claims"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
