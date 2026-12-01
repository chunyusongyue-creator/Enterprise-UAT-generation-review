# -*- coding: utf-8 -*-
"""Repair AC attribution and final post-Repair AC coverage tests."""
from __future__ import annotations

import copy
import unittest

from src.graph.uat_workflow import (
    _resolve_repaired_ac_attribution,
    build_final_ac_coverage,
)
from src.models.requirement import Requirement
from src.models.test_case import TestCase


def _req(rid, acs):
    return Requirement(
        requirement_id=rid,
        title=rid,
        description=f"{rid} business context",
        acceptance_criteria=list(acs),
    )


def _case(rid, case_id, ac_ref, *, scenario="scenario",
          expected="expected", preconditions=None):
    return TestCase(
        test_case_id=case_id,
        requirement_id=rid,
        scenario=scenario,
        preconditions=list(preconditions or []),
        expected_result=expected,
        test_type="Positive",
        priority="High",
        ac_ref=ac_ref,
        ac_reason="original reason",
    )


def _item(case, ac_ref=None, intent=False, **overrides):
    value = {
        "test_case_id": case.test_case_id,
        "requirement_id": case.requirement_id,
        "scenario": case.scenario,
        "preconditions": list(case.preconditions),
        "test_data": dict(case.test_data),
        "test_steps": list(case.test_steps),
        "expected_result": case.expected_result,
        "test_type": case.test_type,
        "priority": case.priority,
        "ac_ref": case.ac_ref if ac_ref is None else ac_ref,
        "ac_reason": case.ac_reason,
        "ac_intent_changed": intent,
    }
    value.update(overrides)
    return value


class RepairAcAttributionTests(unittest.TestCase):
    def test_01_single_ac_repair_keeps_valid_attribution(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        result = _resolve_repaired_ac_attribution(
            case, _item(case), req)
        self.assertEqual(result["ac_reference_status"], "MAPPED")
        self.assertEqual(result["ac_ref"], "原文第1条")
        self.assertTrue(result["coverage_eligible"])

    def test_02_changed_objective_without_new_ac_does_not_copy_old(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        item = _item(case, ac_ref="", intent=None,
                     scenario="A different test objective",
                     expected="A different expected result")
        result = _resolve_repaired_ac_attribution(case, item, req)
        self.assertEqual(result["ac_reference_status"], "NEEDS_EVIDENCE")
        self.assertEqual(result["ac_ref"], "")
        self.assertFalse(result["coverage_eligible"])

    def test_03_changed_objective_with_new_valid_ac_is_remapped(self):
        req = _req("REQ-001", ["AC one.", "AC two.", "AC three."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        item = _item(case, ac_ref="原文第3条", intent=True,
                     scenario="Changed objective")
        result = _resolve_repaired_ac_attribution(case, item, req)
        self.assertEqual(result["ac_reference_status"], "MAPPED")
        self.assertEqual(result["ac_ref"], "原文第3条")
        self.assertEqual(result["resolved_original_indices"], [3])

    def test_04_invalid_repair_reference_is_cleared(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        result = _resolve_repaired_ac_attribution(
            case, _item(case, ac_ref="AC99", intent=True), req)
        self.assertEqual(result["ac_reference_status"],
                         "AC_REFERENCE_INVALID")
        self.assertEqual(result["ac_ref"], "")
        self.assertFalse(result["coverage_eligible"])

    def test_05_empty_reference_with_unchanged_intent_reverifies_old(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        result = _resolve_repaired_ac_attribution(
            case, _item(case, ac_ref="", intent=False), req)
        self.assertEqual(result["ac_reference_status"], "MAPPED")
        self.assertEqual(result["ac_ref"], "原文第1条")

    def test_06_empty_reference_with_changed_intent_is_needs_evidence(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        result = _resolve_repaired_ac_attribution(
            case, _item(case, ac_ref="", intent=True), req)
        self.assertEqual(result["ac_reference_status"], "NEEDS_EVIDENCE")
        self.assertEqual(result["ac_ref"], "")

    def test_06b_observable_objective_change_cannot_keep_old_by_flag(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        item = _item(case, ac_ref="", intent=False,
                     scenario="Objective changed")
        result = _resolve_repaired_ac_attribution(case, item, req)
        self.assertEqual(result["ac_reference_status"], "NEEDS_EVIDENCE")
        self.assertEqual(result["ac_ref"], "")

    def test_06c_echoed_old_reference_after_objective_change_is_blocked(self):
        req = _req("REQ-001", ["Original AC."])
        case = _case("REQ-001", "TC-1", "原文第1条")
        item = _item(case, ac_ref="原文第1条", intent=False,
                     expected_result="Objective changed")
        result = _resolve_repaired_ac_attribution(case, item, req)
        self.assertEqual(result["ac_reference_status"], "NEEDS_EVIDENCE")
        self.assertEqual(result["ac_ref"], "")

    def test_07_multiple_ac_reference_is_preserved(self):
        req = _req("REQ-001", ["A1", "A2", "A3"])
        case = _case("REQ-001", "TC-1", "原文第1条、原文第3条")
        result = _resolve_repaired_ac_attribution(case, _item(case), req)
        self.assertEqual(result["ac_reference_status"], "MAPPED")
        self.assertEqual(result["resolved_original_indices"], [1, 3])

    def test_08_zero_ac_has_no_formal_ac(self):
        req = _req("REQ-ZERO", [])
        case = _case("REQ-ZERO", "TC-1", "")
        result = _resolve_repaired_ac_attribution(case, _item(case), req)
        self.assertEqual(result["ac_reference_status"], "NO_FORMAL_AC")
        self.assertFalse(result["coverage_eligible"])


class FinalAcCoverageTests(unittest.TestCase):
    def test_01_sixty_ac_repair_preserves_all_candidates(self):
        acs = [f"AC {i}" for i in range(1, 61)]
        req = _req("REQ-60", acs)
        cases = [_case("REQ-60", f"TC-{i}", f"原文第{i}条")
                 for i in range(1, 61)]
        report = build_final_ac_coverage([req], cases)
        self.assertEqual(report["total_formal_acs"], 60)
        self.assertEqual(report["candidate_covered_ac_count"], 60)
        self.assertEqual(report["candidate_coverage_status"],
                         "CANDIDATE_COVERAGE_COMPLETE")
        self.assertFalse(report["final_uat_pass"])
        self.assertTrue(report["candidate_coverage_is_not_quality_pass"])

    def test_02_delete_five_unique_cases_leaves_fifty_five(self):
        acs = [f"AC {i}" for i in range(1, 61)]
        req = _req("REQ-60", acs)
        cases = [_case("REQ-60", f"TC-{i}", f"原文第{i}条")
                 for i in range(1, 56)]  # 55 final cases
        report = build_final_ac_coverage([req], cases)
        self.assertEqual(report["candidate_covered_ac_count"], 55)
        self.assertEqual(report["candidate_uncovered_ac_count"], 5)
        uncovered = [
            item["original_ac_index"]
            for item in report["requirements"][0]["acs"]
            if not item["candidate_case_present"]]
        self.assertEqual(uncovered, list(range(56, 61)))

    def test_03_one_case_can_link_multiple_acs(self):
        req = _req("REQ-1", ["A1", "A2", "A3"])
        case = _case("REQ-1", "TC-1", "原文第1条、原文第3条")
        report = build_final_ac_coverage([req], [case])
        rows = report["requirements"][0]["acs"]
        self.assertEqual(rows[0]["candidate_case_count"], 1)
        self.assertEqual(rows[2]["candidate_case_count"], 1)
        self.assertEqual(rows[1]["candidate_case_count"], 0)

    def test_04_invalid_reference_is_not_counted(self):
        req = _req("REQ-1", ["A1"])
        case = _case("REQ-1", "TC-1", "AC99")
        report = build_final_ac_coverage([req], [case])
        self.assertEqual(report["candidate_covered_ac_count"], 0)
        self.assertEqual(report["invalid_case_reference_count"], 1)
        self.assertEqual(report["candidate_coverage_status"],
                         "NO_CANDIDATE_COVERAGE")

    def test_05_full_gap_without_case_is_distinct(self):
        req = _req("REQ-1", ["A1", "A2"])
        cases = [_case("REQ-1", "TC-1", "原文第1条")]
        gaps = [{
            "requirement_id": "REQ-1",
            "gap_scope": "Full",
            "reason": "blocked",
            "ac_reference_audit": {
                "mappings": [{"resolved_original_index": 2}],
            },
        }]
        report = build_final_ac_coverage(
            [req], cases, requirement_gaps=gaps)
        row = report["requirements"][0]["acs"][1]
        self.assertEqual(row["coverage_status"], "GAP_FULL")
        self.assertFalse(row["candidate_case_present"])
        self.assertFalse(report["final_uat_pass"])

    def test_06_technical_failure_is_not_coverage(self):
        req = _req("REQ-1", ["A1", "A2"])
        plan = {
            "ac_subbatch_coverage_audits": [{
                "parent_requirement_id": "REQ-1",
                "failed_batch_ac_indices": [2],
                "ac_records": [],
            }],
        }
        report = build_final_ac_coverage(
            [req], [], generation_plan=plan)
        row = report["requirements"][0]["acs"][1]
        self.assertEqual(row["coverage_status"], "TECHNICAL_FAILURE")
        self.assertTrue(row["technical_failure"])
        self.assertFalse(report["final_uat_pass"])

    def test_07_zero_ac_requirement_is_not_auto_pass(self):
        req = _req("REQ-ZERO", [])
        report = build_final_ac_coverage([req], [])
        row = report["requirements"][0]
        self.assertTrue(row["zero_formal_ac"])
        self.assertEqual(row["candidate_coverage_status"], "NO_FORMAL_AC")
        self.assertFalse(report["final_uat_pass"])

    def test_08_multi_requirement_ac1_does_not_cross_link(self):
        reqs = [_req("REQ-A", ["A1"]), _req("REQ-B", ["B1"])]
        cases = [
            _case("REQ-A", "TC-A", "原文第1条"),
            _case("REQ-B", "TC-B", "原文第1条"),
        ]
        report = build_final_ac_coverage(reqs, cases)
        rows = {item["requirement_id"]: item
                for item in report["requirements"]}
        self.assertEqual(rows["REQ-A"]["acs"][0]["candidate_case_ids"],
                         ["TC-A"])
        self.assertEqual(rows["REQ-B"]["acs"][0]["candidate_case_ids"],
                         ["TC-B"])

    def test_09_long_ac_sequence_keeps_original_indices(self):
        req = _req("REQ-LONG",
                   [f"AC {i}" for i in range(1, 49)])
        cases = [
            _case("REQ-LONG", f"TC-{i}", f"原文第{i}条")
            for i in range(25, 49)
        ]
        report = build_final_ac_coverage([req], cases)
        rows = report["requirements"][0]["acs"]
        self.assertEqual([row["original_ac_index"] for row in rows],
                         list(range(1, 49)))
        self.assertEqual([row["original_ac_text"] for row in rows],
                         [f"AC {i}" for i in range(1, 49)])
        self.assertEqual(
            [row["original_ac_index"] for row in rows[24:]],
            list(range(25, 49)))
        self.assertTrue(all(row["candidate_case_present"]
                            for row in rows[24:]))
        self.assertFalse(any(row["candidate_case_present"]
                             for row in rows[:24]))

    def test_10_ten_short_and_one_long_requirement(self):
        reqs = [_req(f"REQ-{i:02d}", [f"Short {i}"])
                for i in range(1, 11)]
        reqs.append(_req("REQ-LONG",
                         [f"Long {i}" for i in range(1, 49)]))
        cases = [
            _case(f"REQ-{i:02d}", f"TC-S{i}", "原文第1条")
            for i in range(1, 11)]
        cases.extend(
            _case("REQ-LONG", f"TC-L{i}", f"原文第{i}条")
            for i in range(1, 49))
        report = build_final_ac_coverage(reqs, cases)
        self.assertEqual(report["candidate_covered_ac_count"], 58)
        self.assertEqual(report["candidate_uncovered_ac_count"], 0)

    def test_11_reviewer_builder_keeps_ac_source_fields(self):
        from src.review.ai_test_case_reviewer import AITestCaseReviewer
        case = _case("REQ-1", "TC-1", "原文第4条")
        case.ac_reference_status = "MAPPED"
        case.coverage_eligible = True
        case.ac_reference_audit = {"status": "MAPPED"}
        data = AITestCaseReviewer._build_test_cases_data([case])[0]
        self.assertEqual(data["ac_ref"], "原文第4条")
        self.assertEqual(data["ac_reason"], "original reason")
        self.assertEqual(data["ac_reference_status"], "MAPPED")
        self.assertTrue(data["coverage_eligible"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
