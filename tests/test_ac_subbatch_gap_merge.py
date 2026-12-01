# -*- coding: utf-8 -*-
"""Offline tests: merge Requirement Gaps from multiple AC sub-batches."""
from __future__ import annotations

import copy
import unittest

from bank_uat.integration import BankV1GeneratorClient
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    _dispatch_requirement_ac_sub_batches,
    _merge_ac_subbatch_requirement_gaps,
    _prompt_json_after_marker,
)
from test_ac_subbatch_merge import _case, _long_data


LONG_ID = "REQ-LONG"


def _gap(reason="缺少限额规则", missing=None, gap_scope="Partial", **extra):
    data = {
        "requirement_id": LONG_ID,
        "gap_scope": gap_scope,
        "reason": reason,
        "missing_information": missing or ["限额规则"],
    }
    data.update(extra)
    return data


class GapLLM:
    timeout = 1

    def __init__(self, gaps_by_call, fail_call=None, include_cases=True):
        self.gaps_by_call = gaps_by_call
        self.fail_call = fail_call
        self.include_cases = include_cases
        self.calls = 0

    def generate_structured(self, prompt, schema):
        self.calls += 1
        if self.fail_call is not None and self.calls == self.fail_call:
            raise RuntimeError("fake gap sub-batch failure")
        targets = _prompt_json_after_marker(
            prompt, "TARGET_REQUIREMENTS") or []
        cases = []
        gaps = []
        for item in targets:
            requirement_id = str(item.get("requirement_id") or "")
            if self.include_cases:
                for local in range(
                        1, len(item.get("acceptance_criteria") or []) + 1):
                    case = _case(f"AC{local}")
                    case["requirement_id"] = requirement_id
                    cases.append(case)
            index = min(self.calls - 1, len(self.gaps_by_call) - 1)
            for gap in self.gaps_by_call[index]:
                value = copy.deepcopy(gap)
                value["requirement_id"] = requirement_id
                gaps.append(value)
        return {"test_cases": cases, "requirement_gaps": gaps}


def _dispatch(plan, requirement, llm, parent="GAP-DISPATCH"):
    gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
    return _dispatch_requirement_ac_sub_batches(
        gen, requirement, parent_batch_id=parent,
        all_document_requirements=[requirement])


class AcSubBatchGapMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.requirement, cls.acs = _long_data()

    def test_01_different_gaps_from_three_batches_all_survive(self):
        gaps = [
            [_gap("缺少限额规则", ["限额规则"])],
            [_gap("缺少币种规则", ["币种规则"])],
            [_gap("缺少冲正规则", ["冲正规则"])],
        ]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "SUCCESS")
        self.assertEqual(merged["formal_gap_count"], 3)
        self.assertEqual(merged["source_gap_count"], 3)
        self.assertEqual(
            [gap["reason"] for gap in merged["merged_requirement_gaps"]],
            ["缺少限额规则", "缺少币种规则", "缺少冲正规则"])
        self.assertTrue(all(
            gap["requirement_id"] == LONG_ID
            for gap in merged["merged_requirement_gaps"]))
        self.assertTrue(all(
            gap["ac_coverage_eligible"] is False
            for gap in merged["merged_requirement_gaps"]))
        self.assertFalse(merged["final_generation_pass"])
        self.assertFalse(merged["ac_coverage_claimed"])

    def test_02_failed_batch_does_not_lose_other_gaps(self):
        gaps = [
            [_gap("缺少限额规则", ["限额规则"])],
            [_gap("失败批 Gap", ["失败批规则"])],
            [_gap("缺少冲正规则", ["冲正规则"])],
        ]
        dispatch = _dispatch(
            self.plan, self.requirement, GapLLM(gaps, fail_call=2))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["formal_gap_count"], 2)
        self.assertEqual(len(merged["failed_batches"]), 1)
        self.assertEqual(merged["failed_batches"][0]["batch_id"],
                         "REQ-LONG::AC_BATCH_002")
        self.assertNotIn("失败批 Gap",
                         [gap["reason"]
                          for gap in merged["merged_requirement_gaps"]])
        self.assertEqual(
            [gap["reason"] for gap in merged["merged_requirement_gaps"]],
            ["缺少限额规则", "缺少冲正规则"])

    def test_03_exact_duplicate_gaps_keep_all_sources(self):
        same = _gap("缺少限额规则", ["限额规则"])
        dispatch = _dispatch(
            self.plan, self.requirement,
            GapLLM([[same], [same], [same]]))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        # Unspecified Gaps from different AC sub-batches are NOT merged into
        # one confirmed business gap.  They remain independent and are linked
        # only as POTENTIAL_DUPLICATE candidates.
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["formal_gap_count"], 3)
        self.assertEqual(merged["source_gap_count"], 3)
        self.assertEqual(len(merged["potential_duplicate_groups"]), 1)
        self.assertEqual(merged["duplicate_gap_groups"], [])
        self.assertEqual(
            [gap["duplicate_source_count"]
             for gap in merged["merged_requirement_gaps"]], [1, 1, 1])
        self.assertEqual(
            {gap["potential_duplicate_group_id"]
             for gap in merged["merged_requirement_gaps"]},
            {"POTENTIAL_DUPLICATE_001"})
        self.assertEqual(
            {source["source_batch_id"]
             for gap in merged["merged_requirement_gaps"]
             for source in gap["sources"]},
            {"REQ-LONG::AC_BATCH_001", "REQ-LONG::AC_BATCH_002",
             "REQ-LONG::AC_BATCH_003"})
        self.assertEqual(
            {source["source_gap_index"]
             for gap in merged["merged_requirement_gaps"]
             for source in gap["sources"]}, {0})

    def test_04_similar_but_different_gaps_are_not_merged(self):
        gaps = [
            [_gap("缺少限额规则", ["限额规则"])],
            [_gap("缺少限额规则", ["限额校验"])],
            [_gap("缺少限额规则", ["限额规则", "上限"])],
        ]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["formal_gap_count"], 3)
        self.assertEqual(merged["duplicate_gap_groups"], [])
        self.assertEqual(
            [gap["missing_information"]
             for gap in merged["merged_requirement_gaps"]],
            [["限额规则"], ["限额校验"], ["限额规则", "上限"]])

    def test_05_gap_ac_ref_is_normalized_only_when_verified(self):
        gaps = [
            [_gap("缺少限额规则", ["限额规则"])],
            [_gap("缺少限额规则", ["限额规则"])],
            [_gap("缺少限额规则", ["限额规则"])],
        ]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        # Add an optional AC reference to a real normalized Gap copy in the
        # SECOND sub-batch: local AC1 must become that scope's first original AC.
        dispatch = copy.deepcopy(dispatch)
        second_scope = dispatch["sub_batches"][1]["original_ac_indices"]
        dispatch["sub_batches"][1]["requirement_gaps"][0]["ac_ref"] = "AC1"
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        mapped = [gap for gap in merged["merged_requirement_gaps"]
                  if gap["ac_reference_status"] == "MAPPED"]
        self.assertEqual(len(mapped), 1)
        self.assertEqual(mapped[0]["normalized_ac_ref"],
                         f"原文第{second_scope[0]}条")
        self.assertEqual(mapped[0]["ac_coverage_eligible"], False)

    def test_06_ambiguous_or_invalid_gap_ac_ref_is_not_guessed(self):
        ambiguous_gap = _gap("歧义 Gap", ["歧义规则"], ac_ref="AC3")
        dispatch = {
            "sub_batches": [{
                "batch_id": "AMB-1",
                "state": "SUCCESS",
                "original_ac_indices": [3, 4, 5],
                "requirement_gaps": [ambiguous_gap],
            }]
        }
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        gap = merged["merged_requirement_gaps"][0]
        self.assertEqual(gap["ac_reference_status"],
                         "AC_REFERENCE_AMBIGUOUS")
        self.assertEqual(gap["normalized_ac_ref"], "")
        self.assertFalse(gap["ac_coverage_eligible"])
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["unverified_ac_reference_gap_count"], 1)

        invalid_dispatch = copy.deepcopy(dispatch)
        invalid_dispatch["sub_batches"][0]["batch_id"] = "INVALID-1"
        invalid_dispatch["sub_batches"][0]["requirement_gaps"] = [
            _gap("非法 Gap", ["非法规则"], ac_ref="AC99")]
        invalid = _merge_ac_subbatch_requirement_gaps(
            self.requirement, invalid_dispatch)
        invalid_gap = invalid["merged_requirement_gaps"][0]
        self.assertEqual(invalid_gap["ac_reference_status"],
                         "AC_REFERENCE_INVALID")
        self.assertEqual(invalid_gap["normalized_ac_ref"], "")

    def test_07_empty_gap_batch_does_not_affect_others(self):
        gaps = [
            [_gap("缺少限额规则", ["限额规则"])],
            [],
            [_gap("缺少冲正规则", ["冲正规则"])],
        ]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "SUCCESS")
        self.assertEqual(merged["formal_gap_count"], 2)
        self.assertIn("REQ-LONG::AC_BATCH_002",
                      merged["empty_gap_batch_ids"])
        self.assertEqual(merged["source_gap_count"], 2)

    def test_08_duplicate_batch_id_does_not_double_count_gaps(self):
        gaps = [[
            _gap("缺少限额规则", ["限额规则"])]]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        dispatch = copy.deepcopy(dispatch)
        dispatch["sub_batches"] = [dispatch["sub_batches"][0]]
        duplicated = copy.deepcopy(dispatch)
        duplicated["sub_batches"].append(
            copy.deepcopy(duplicated["sub_batches"][0]))
        before = copy.deepcopy(duplicated)
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, duplicated)
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["formal_gap_count"], 1)
        self.assertEqual(merged["duplicate_batch_ids"],
                         ["REQ-LONG::AC_BATCH_001"])
        self.assertEqual(len(merged["duplicate_batches"]), 1)
        self.assertEqual(merged["duplicate_batches"][0]["requirement_gaps"],
                         duplicated["sub_batches"][-1]["requirement_gaps"])
        self.assertEqual(duplicated, before)

    def test_09_invalid_gap_structure_is_audited_not_formal(self):
        gaps = [[_gap("缺少限额规则", ["限额规则"])]]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        dispatch = copy.deepcopy(dispatch)
        dispatch["sub_batches"] = [dispatch["sub_batches"][0]]
        bad = dispatch["sub_batches"][0]["requirement_gaps"][0]
        bad.pop("missing_information")
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "PARTIAL")
        self.assertEqual(merged["formal_gap_count"], 0)
        self.assertEqual(len(merged["invalid_gaps"]), 1)
        self.assertEqual(merged["invalid_gaps"][0]["status"],
                         "INVALID_GAP_STRUCTURE")

    def test_11_full_gap_is_scoped_to_its_ac_subbatch(self):
        gaps = [
            [_gap("子批全量缺口 A", ["规则A"], gap_scope="Full")],
            [_gap("子批全量缺口 B", ["规则B"], gap_scope="Full")],
            [_gap("子批全量缺口 C", ["规则C"], gap_scope="Full")],
        ]
        dispatch = _dispatch(
            self.plan, self.requirement,
            GapLLM(gaps, include_cases=False))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["formal_gap_count"], 3)
        self.assertEqual(merged["full_gap_count"], 3)
        self.assertEqual(merged["parent_confirmed_full_gap_count"], 0)
        for gap in merged["merged_requirement_gaps"]:
            self.assertEqual(gap["gap_scope"], "Full")
            self.assertEqual(gap["scope_basis"], "AC_SUBBATCH")
            self.assertFalse(gap["parent_scope_verified"])
            self.assertFalse(gap["confirmed_parent_full_gap"])
            self.assertEqual(gap["scope_warning"],
                             "FULL_GAP_LIMITED_TO_AC_SUBBATCH_NOT_PARENT_REQUIREMENT")
        scopes = [gap["original_ac_indices"]
                  for gap in merged["merged_requirement_gaps"]]
        self.assertEqual(scopes[0][0], 1)
        self.assertEqual(scopes[1][0], 28)
        self.assertEqual(scopes[2][0], 55)

    def test_12_same_batch_duplicate_gap_is_deduplicated(self):
        same = _gap("同批重复规则", ["同批规则"])
        gaps = [[same, same], [], []]
        dispatch = _dispatch(self.plan, self.requirement, GapLLM(gaps))
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(merged["merge_status"], "SUCCESS")
        self.assertEqual(merged["formal_gap_count"], 1)
        self.assertEqual(merged["source_gap_count"], 2)
        self.assertEqual(len(merged["duplicate_gap_groups"]), 1)
        gap = merged["merged_requirement_gaps"][0]
        self.assertEqual(gap["duplicate_source_count"], 2)
        self.assertEqual({source["source_gap_index"]
                          for source in gap["sources"]}, {0, 1})
        self.assertEqual(merged["potential_duplicate_groups"], [])

    def test_10_inputs_and_unassigned_state_are_immutable(self):
        dispatch = _dispatch(
            self.plan, self.requirement,
            GapLLM([[_gap("缺少限额规则", ["限额规则"])]]),
            parent="GAP-IMMUTABLE")
        dispatch = copy.deepcopy(dispatch)
        dispatch["unassigned_scenarios"] = {
            "status": "REQUIREMENT_LEVEL_UNASSIGNED",
            "count": 402, "scenario_ids": ["U1"], "consumed": False,
            "included_in_ac_batches": False}
        before = copy.deepcopy(dispatch)
        acs_before = list(self.requirement.acceptance_criteria)
        merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, dispatch)
        self.assertEqual(dispatch, before)
        self.assertEqual(self.requirement.acceptance_criteria, acs_before)
        self.assertEqual(merged["unassigned_scenarios"]["count"], 402)
        self.assertFalse(merged["unassigned_scenarios"]["consumed"])
        self.assertFalse(merged["unassigned_scenarios"]["included_in_ac_batches"])
        self.assertFalse(merged["final_generation_pass"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
