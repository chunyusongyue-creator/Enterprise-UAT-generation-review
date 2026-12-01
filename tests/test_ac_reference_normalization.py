# -*- coding: utf-8 -*-
"""Offline tests: AC sub-batch reference normalization back to originals."""
from __future__ import annotations

import unittest

from src.graph.uat_workflow import (
    AcScopeError, _normalize_ac_batch_references,
)
from src.models.requirement import Requirement


def _requirement(ac_count=60):
    return Requirement(
        requirement_id="REQ-LONG", title="超长",
        description="银行需求背景",
        acceptance_criteria=[
            f"{index}. Given 条件 {index}，when 提交，then 系统必须返回状态 {index}。"
            for index in range(1, ac_count + 1)],
        business_rules=["必须保留完整业务背景。"])


def _scope(start, end):
    indices = list(range(start, end + 1))
    mapping = {local: original
               for local, original in enumerate(indices, start=1)}
    return indices, mapping


def _case(ac_ref, requirement_id="REQ-LONG", **extra):
    data = {"requirement_id": requirement_id, "ac_ref": ac_ref}
    data.update(extra)
    return data


class AcReferenceNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.requirement = _requirement(60)

    def _normalize(self, ac_ref, start, end, **extra):
        indices, mapping = _scope(start, end)
        return _normalize_ac_batch_references(
            _case(ac_ref, **extra), self.requirement, indices, mapping)

    def test_01_identity_scope_keeps_same_original_number(self):
        for ac_ref, expected in (("AC1", 1), ("AC-1", 1),
                                  ("原文第1条", 1), ("AC24", 24)):
            result = self._normalize(ac_ref, 1, 24)
            self.assertEqual(result["status"], "MAPPED")
            self.assertEqual(result["original_indices"], [expected])
            self.assertEqual(result["normalized_ac_ref"],
                             f"原文第{expected}条")
            self.assertTrue(result["coverage_eligible"])

    def test_02_local_ac1_in_25_48_maps_to_original_25(self):
        result = self._normalize("AC1", 25, 48)
        self.assertEqual(result["status"], "MAPPED")
        self.assertEqual(result["original_indices"], [25])
        self.assertEqual(result["mappings"][0]["basis"], "LOCAL_INDEX_MAPPED")
        self.assertEqual(result["original_ac_ref"], "AC1")

    def test_03_explicit_original_25_in_25_48_stays_25(self):
        result = self._normalize("AC25", 25, 48)
        self.assertEqual(result["status"], "MAPPED")
        self.assertEqual(result["original_indices"], [25])
        self.assertEqual(result["mappings"][0]["basis"], "ORIGINAL_SCOPE_MATCH")

    def test_04_local_ac12_in_49_60_maps_to_original_60(self):
        result = self._normalize("AC12", 49, 60)
        self.assertEqual(result["status"], "MAPPED")
        self.assertEqual(result["original_indices"], [60])
        self.assertEqual(result["normalized_ac_ref"], "原文第60条")

    def test_05_multi_ac_references_are_all_mapped(self):
        result = self._normalize("AC1、AC12", 49, 60)
        self.assertEqual(result["status"], "MAPPED")
        self.assertEqual(result["original_indices"], [49, 60])
        self.assertEqual(result["normalized_ac_ref"], "原文第49条、原文第60条")
        again = self._normalize("AC1,AC2", 25, 48)
        self.assertEqual(again["original_indices"], [25, 26])

    def test_06_overlapping_ranges_require_evidence_or_are_ambiguous(self):
        indices, mapping = _scope(3, 5)  # local 3 => original 5
        result = _normalize_ac_batch_references(
            _case("AC3"), self.requirement, indices, mapping)
        self.assertEqual(result["status"], "AC_REFERENCE_AMBIGUOUS")
        self.assertEqual(result["normalized_ac_ref"], "")
        self.assertFalse(result["coverage_eligible"])
        self.assertEqual(result["ambiguous_references"][0]["local_candidate"], 5)
        self.assertEqual(result["ambiguous_references"][0]["original_candidate"], 3)

        local_basis = _normalize_ac_batch_references(
            _case("AC3"), self.requirement, indices, mapping,
            reference_basis="LOCAL")
        self.assertEqual(local_basis["original_indices"], [5])
        original_basis = _normalize_ac_batch_references(
            _case("AC3"), self.requirement, indices, mapping,
            reference_basis="ORIGINAL")
        self.assertEqual(original_basis["original_indices"], [3])

    def test_07_original_ac_text_evidence_resolves_ambiguity(self):
        indices, mapping = _scope(3, 5)
        result = _normalize_ac_batch_references(
            _case("AC3", ac_reason=self.requirement.acceptance_criteria[2]),
            self.requirement, indices, mapping)
        self.assertEqual(result["status"], "MAPPED")
        self.assertEqual(result["original_indices"], [3])
        self.assertEqual(result["mappings"][0]["basis"],
                         "ORIGINAL_AC_TEXT_EVIDENCE")

    def test_08_invalid_and_out_of_scope_references_fail_closed(self):
        cases = (
            ("AC60", 25, 48, "ORIGINAL_AC_OUTSIDE_SCOPE"),
            ("AC99", 25, 48, "AC_OUT_OF_RANGE"),
            ("not-an-ac", 25, 48, "UNRECOGNIZED_AC_REFERENCE"),
        )
        for ac_ref, start, end, reason in cases:
            result = self._normalize(ac_ref, start, end)
            self.assertEqual(result["status"], "AC_REFERENCE_INVALID")
            self.assertEqual(result["normalized_ac_ref"], "")
            self.assertFalse(result["coverage_eligible"])
            self.assertEqual(result["invalid_references"][0]["reason"], reason)

    def test_09_one_bad_reference_fails_whole_case(self):
        result = self._normalize("AC1、AC99", 25, 48)
        self.assertEqual(result["status"], "AC_REFERENCE_INVALID")
        self.assertEqual(result["normalized_ac_ref"], "")
        self.assertFalse(result["coverage_eligible"])

    def test_10_no_reference_and_requirement_mismatch(self):
        no_ref = self._normalize("", 25, 48)
        self.assertEqual(no_ref["status"], "NO_AC_REFERENCE")
        self.assertFalse(no_ref["coverage_eligible"])
        mismatch = self._normalize("AC1", 25, 48, requirement_id="OTHER")
        self.assertEqual(mismatch["status"], "REQUIREMENT_MISMATCH")
        self.assertFalse(mismatch["coverage_eligible"])

    def test_11_invalid_local_mapping_is_rejected(self):
        indices, mapping = _scope(25, 48)
        bad = dict(mapping)
        bad[1] = 26  # duplicate original index; mapping no longer 1:1
        with self.assertRaises(AcScopeError):
            _normalize_ac_batch_references(
                _case("AC1"), self.requirement, indices, bad)
        incomplete = dict(mapping)
        incomplete.pop(1)
        with self.assertRaises(AcScopeError):
            _normalize_ac_batch_references(
                _case("AC1"), self.requirement, indices, incomplete)

    def test_12_original_requirement_is_not_mutated(self):
        before = list(self.requirement.acceptance_criteria)
        self._normalize("AC1、AC12", 49, 60)
        self.assertEqual(self.requirement.acceptance_criteria, before)

    def test_13_normalized_ref_is_accepted_by_existing_validator_resolver(self):
        from bank_uat.validation import _resolve_attribution
        result = self._normalize("AC1", 25, 48)
        raw_requirement = {
            "acceptance_criteria":
                self.requirement.acceptance_criteria,
        }
        resolved = _resolve_attribution(
            result["normalized_ac_ref"], raw_requirement)
        self.assertEqual([item["marker"] for item in resolved], ["25"])
        self.assertIn("条件 25", resolved[0]["text"])

    def test_14_explicit_basis_is_authoritative(self):
        indices, mapping = _scope(25, 48)
        local_result = _normalize_ac_batch_references(
            _case("AC25"), self.requirement, indices, mapping,
            reference_basis="LOCAL")
        self.assertEqual(local_result["status"], "AC_REFERENCE_INVALID")
        original_result = _normalize_ac_batch_references(
            _case("AC1"), self.requirement, indices, mapping,
            reference_basis="ORIGINAL")
        self.assertEqual(original_result["status"], "AC_REFERENCE_INVALID")


if __name__ == "__main__":
    unittest.main(verbosity=2)
