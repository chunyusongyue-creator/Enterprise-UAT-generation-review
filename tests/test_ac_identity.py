# -*- coding: utf-8 -*-
"""Tests: Base/Enhanced AC identity and safe source attribution."""
from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from bank_uat.ac_identity import (
    ALIGNED, MISMATCH, UNVERIFIABLE,
    assert_requirement_ac_identity, build_formal_ac_identity,
    check_requirement_ac_identity,
)
from src.models.requirement import Requirement


def _req(requirement_id, acs):
    return Requirement(
        requirement_id=requirement_id,
        title=requirement_id,
        description="business context",
        acceptance_criteria=list(acs),
    )


class AcIdentityTests(unittest.TestCase):
    def test_01_aligned_acs_pass(self):
        base = [_req("REQ-001", [f"AC {i}" for i in range(1, 8)])]
        enhanced = [_req("REQ-001", [f"AC {i}" for i in range(1, 8)])]
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        self.assertFalse(report["blocking"])
        self.assertEqual(report["requirements"][0]["base_ac_count"], 7)
        self.assertEqual(report["requirements"][0]["enhanced_ac_count"], 7)
        assert_requirement_ac_identity(report)

    def test_02_extra_enhanced_ac_is_not_base_aligned(self):
        base = [_req("REQ-001", [f"AC {i}" for i in range(1, 8)])]
        enhanced = [_req("REQ-001", [f"AC {i}" for i in range(1, 9)])]
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], MISMATCH)
        self.assertTrue(report["blocking"])
        item = report["requirements"][0]
        self.assertEqual(item["base_ac_count"], 7)
        self.assertEqual(item["enhanced_ac_count"], 8)
        self.assertEqual(item["extra_enhanced_ac_indices"], [8])
        self.assertEqual(item["differences"][0]["kind"],
                         "EXTRA_IN_ENHANCED")
        self.assertEqual(item["differences"][0]["new_ac_source"],
                         "ENHANCED_AI_OUTPUT")
        with self.assertRaises(RuntimeError):
            assert_requirement_ac_identity(report)

    def test_03_swapped_acs_are_order_mismatch(self):
        base_ac = [f"AC {i}" for i in range(1, 8)]
        enhanced_ac = list(base_ac)
        enhanced_ac[1], enhanced_ac[2] = enhanced_ac[2], enhanced_ac[1]
        report = check_requirement_ac_identity(
            [_req("REQ-001", base_ac)],
            [_req("REQ-001", enhanced_ac)])
        self.assertEqual(report["overall_status"], MISMATCH)
        item = report["requirements"][0]
        self.assertTrue(item["reordered"])
        self.assertTrue(all(
            difference["kind"] == "ORDER_MISMATCH"
            for difference in item["differences"]))
        self.assertFalse(item["base_prefix_preserved"])

    def test_04_rewritten_ac_is_text_mismatch(self):
        base_ac = [f"AC {i}" for i in range(1, 8)]
        enhanced_ac = list(base_ac)
        enhanced_ac[3] = "AC 4 has been substantively rewritten"
        report = check_requirement_ac_identity(
            [_req("REQ-001", base_ac)],
            [_req("REQ-001", enhanced_ac)])
        self.assertEqual(report["overall_status"], MISMATCH)
        item = report["requirements"][0]
        self.assertFalse(item["reordered"])
        self.assertEqual(item["differences"][0]["position_1_based"], 4)
        self.assertEqual(item["differences"][0]["kind"], "TEXT_MISMATCH")

    def test_05_base_zero_enhanced_five_is_unverifiable(self):
        report = check_requirement_ac_identity(
            [_req("REQ-001", [])],
            [_req("REQ-001", [f"AI AC {i}" for i in range(1, 6)])])
        self.assertEqual(report["overall_status"], UNVERIFIABLE)
        item = report["requirements"][0]
        self.assertEqual(item["base_ac_count"], 0)
        self.assertEqual(item["enhanced_ac_count"], 5)
        self.assertEqual(item["enhanced_ac_authority"],
                         "NOT_BASE_AUTHORITATIVE")
        self.assertTrue(report["blocking"])

    def test_06_approved_clarification_extra_keeps_source_but_not_base(self):
        base = [_req("REQ-001", [f"AC {i}" for i in range(1, 8)])]
        enhanced = [_req("REQ-001", [f"AC {i}" for i in range(1, 9)])]
        clarifications = {
            "REQ-001": [{
                "question_id": "Q-001",
                "question": "必须增加什么规则？",
                "answer": "增加 AC 8：必须记录新的审计字段。",
            }]
        }
        report = check_requirement_ac_identity(
            base, enhanced, clarification_sources=clarifications)
        item = report["requirements"][0]
        self.assertEqual(item["status"], MISMATCH)
        self.assertEqual(item["approved_clarification_count"], 1)
        self.assertEqual(item["approved_clarifications"][0]["question_id"],
                         "Q-001")
        self.assertEqual(item["approved_clarifications"][0]["source"],
                         "APPROVED_CLARIFICATION")
        self.assertEqual(item["differences"][0]["new_ac_source"],
                         "ENHANCED_AI_OUTPUT")
        self.assertNotEqual(item["enhanced_ac_authority"], "BASE_AC_ONLY")
        self.assertTrue(report["blocking"])

    def test_07_two_requirements_do_not_cross_share_ac1(self):
        base = [
            _req("REQ-A", ["A only AC1", "A AC2"]),
            _req("REQ-B", ["B only AC1", "B AC2"]),
        ]
        enhanced = copy.deepcopy(base)
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        self.assertEqual(len(report["requirements"]), 2)

        changed = copy.deepcopy(enhanced)
        changed[1].acceptance_criteria[0] = "B AC1 rewritten"
        changed_report = check_requirement_ac_identity(base, changed)
        self.assertEqual(changed_report["overall_status"], MISMATCH)
        by_id = {item["requirement_id"]: item
                 for item in changed_report["requirements"]}
        self.assertEqual(by_id["REQ-A"]["status"], ALIGNED)
        self.assertEqual(by_id["REQ-B"]["status"], MISMATCH)
        self.assertEqual(changed_report["blocking_requirement_ids"],
                         ["REQ-B"])

    def test_08_inputs_are_not_mutated(self):
        base = [_req("REQ-001", ["AC1", "AC2"])]
        enhanced = [_req("REQ-001", ["AC1", "AC2 changed"])]
        base_before = copy.deepcopy(base)
        enhanced_before = copy.deepcopy(enhanced)
        check_requirement_ac_identity(base, enhanced)
        self.assertEqual(base[0].acceptance_criteria,
                         base_before[0].acceptance_criteria)
        self.assertEqual(enhanced[0].acceptance_criteria,
                         enhanced_before[0].acceptance_criteria)

    def test_09_historical_latest_run_is_aligned(self):
        run = Path("data/output/runs/20261109_132514")
        if not run.is_dir():
            self.skipTest("Historical Run 20261109_132514 is not distributed")
        base_path = run / "Requirements_Base.json"
        enhanced_path = run / "Requirements_Enhanced.json"
        if not (base_path.is_file() and enhanced_path.is_file()):
            self.skipTest("historical run sample unavailable")
        base = json.loads(base_path.read_text(encoding="utf-8"))
        enhanced = json.loads(enhanced_path.read_text(encoding="utf-8"))
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        self.assertFalse(report["blocking"])

    def test_10_two_normal_requirements_remain_aligned(self):
        base = [
            _req("REQ-001", [f"AC {i}" for i in range(1, 8)]),
            _req("REQ-002", [f"AC {i}" for i in range(1, 6)]),
        ]
        enhanced = copy.deepcopy(base)
        # Only description-level enhancement is allowed; AC identity remains.
        enhanced[0].description += " enhanced description"
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        self.assertEqual(report["blocking_requirement_ids"], [])
        assert_requirement_ac_identity(report)


    def test_11_long_ac_sequence_keeps_original_1_based_indices(self):
        acs = [f"AC {i}" for i in range(1, 49)]
        base = [_req("REQ-LONG", acs)]
        enhanced = [_req("REQ-LONG", list(acs))]
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        formal = build_formal_ac_identity(report["requirements"][0])
        self.assertEqual(len(formal), 48)
        self.assertEqual([item["index"] for item in formal],
                         list(range(1, 49)))
        self.assertEqual([item["text"] for item in formal], acs)

    def test_12_zero_ac_has_no_formal_ac_entries(self):
        base = [_req("REQ-ZERO", [])]
        enhanced = [_req("REQ-ZERO", [])]
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        self.assertEqual(
            build_formal_ac_identity(report["requirements"][0]), [])

    def test_13_multiple_requirements_keep_independent_ac1_identity(self):
        base = [
            _req("REQ-A", ["A AC1"]),
            _req("REQ-B", ["B AC1"]),
        ]
        enhanced = copy.deepcopy(base)
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        by_id = {item["requirement_id"]: item
                 for item in report["requirements"]}
        self.assertEqual(
            build_formal_ac_identity(by_id["REQ-A"])[0]["text"], "A AC1")
        self.assertEqual(
            build_formal_ac_identity(by_id["REQ-B"])[0]["text"], "B AC1")

    def test_14_ten_short_and_one_long_requirement(self):
        base = [
            _req(f"REQ-{index:02d}", [f"Short AC {index}"])
            for index in range(1, 11)
        ]
        long_acs = [f"Long AC {index}" for index in range(1, 49)]
        base.append(_req("REQ-LONG", long_acs))
        enhanced = copy.deepcopy(base)
        report = check_requirement_ac_identity(base, enhanced)
        self.assertEqual(report["overall_status"], ALIGNED)
        by_id = {item["requirement_id"]: item
                 for item in report["requirements"]}
        self.assertEqual(len(build_formal_ac_identity(by_id["REQ-LONG"])),
                         48)
        self.assertEqual(
            build_formal_ac_identity(by_id["REQ-01"])[0]["index"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
