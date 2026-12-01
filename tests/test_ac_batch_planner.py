# -*- coding: utf-8 -*-
"""Offline tests for the first-stage AC batch planner (no model/API)."""
from __future__ import annotations

import unittest

from src.graph.uat_workflow import _split_requirement_acs
from src.models.requirement import Requirement


def _requirement(ac_count: int = 10, description: str = "普通银行需求。") -> Requirement:
    return Requirement(
        requirement_id="REQ-AC",
        title="AC 规划测试",
        description=description,
        acceptance_criteria=[
            f"{index}. Given 条件 {index}，when 提交，then 系统必须返回状态 {index}。"
            for index in range(1, ac_count + 1)],
        business_rules=["必须保留完整业务背景。"],
    )


def _small_estimator(view, docs):
    count = len(view.acceptance_criteria)
    base = 1000 + count * 100
    output = count * 2000
    return {"prompt_chars": base, "estimated_output_chars": output,
            "estimated_total_chars": base + output}


class AcBatchPlannerTests(unittest.TestCase):
    def test_01_single_ac_is_planned(self):
        req = _requirement(1)
        result = _split_requirement_acs(req, estimate_workload=_small_estimator)
        self.assertEqual(result["budget_status"], "WITHIN_BUDGET")
        self.assertEqual(len(result["batches"]), 1)
        batch = result["batches"][0]
        self.assertEqual(batch["parent_requirement_id"], "REQ-AC")
        self.assertEqual(batch["original_ac_indices"], [1])
        self.assertEqual(batch["local_to_original"], {1: 1})
        self.assertEqual(batch["dependency_status"], "DEPENDENCY_UNVERIFIED")
        self.assertEqual(result["unaccounted_ac_indices"], [])

    def test_02_ten_acs_no_fixed_group_size(self):
        req = _requirement(10)
        result = _split_requirement_acs(req, estimate_workload=_small_estimator)
        self.assertEqual(result["budget_status"], "WITHIN_BUDGET")
        assigned = [i for batch in result["batches"]
                    for i in batch["original_ac_indices"]]
        self.assertEqual(sorted(assigned), list(range(1, 11)))
        self.assertEqual(len(assigned), len(set(assigned)))
        self.assertTrue(all(batch["parent_requirement_id"] == "REQ-AC"
                            for batch in result["batches"]))
        # The planner must derive the cut from the estimator, not a hardcoded size.
        self.assertEqual(len({tuple(batch["original_ac_indices"])
                              for batch in result["batches"]}),
                         len(result["batches"]))

    def test_03_sixty_acs_and_402_unassigned_scenarios(self):
        req = _requirement(
            60,
            description=" ".join(
                f"第{i}项规则：金额超过 {1000 + i} 元时必须拒绝。" for i in range(400)),
        )
        before = list(req.acceptance_criteria)
        scenarios = {index: [f"AC-SCEN-{index}"] for index in range(1, 61)}
        unassigned = [f"REQ-LEVEL-SCEN-{index}" for index in range(402)]
        result = _split_requirement_acs(
            req, estimate_workload=_small_estimator,
            ac_scenarios_by_index=scenarios,
            unassigned_scenario_ids=unassigned)
        self.assertEqual(req.acceptance_criteria, before)
        self.assertEqual(result["budget_status"], "WITHIN_BUDGET")
        assigned = [i for batch in result["batches"]
                    for i in batch["original_ac_indices"]]
        self.assertEqual(sorted(assigned), list(range(1, 61)))
        self.assertEqual(len(assigned), len(set(assigned)))
        self.assertEqual(result["ac_specific_scenario_total"], 60)
        self.assertTrue(all(batch["estimated_base_prompt_chars"] <= 52000
                            for batch in result["batches"]))
        self.assertTrue(all(batch["estimated_total_chars"] <= 90000
                            for batch in result["batches"]))
        self.assertEqual(result["unassigned_scenarios"]["count"], 402)
        self.assertEqual(result["unassigned_scenarios"]["status"],
                         "REQUIREMENT_LEVEL_UNASSIGNED")
        self.assertFalse(result["unassigned_scenarios"]["consumed"])
        self.assertFalse(result["unassigned_scenarios"]["included_in_ac_batches"])
        batch_scenarios = {
            scenario_id for batch in result["batches"]
            for scenario_id in batch["ac_specific_scenario_ids"]}
        self.assertFalse(batch_scenarios & set(unassigned))
        self.assertFalse(result["bank_scenario_budget_verified"])

    def test_04_bank_budget_can_change_cut_points(self):
        req = _requirement(
            60,
            description=" ".join(
                f"第{i}项规则：金额超过 {1000 + i} 元时必须拒绝并记录审计日志，同时通知客户和合规人员，不得自动放行。"
                for i in range(400)),
        )
        # A caller-provided BANK allowance (not an AC-scoped selector result)
        # must shrink the groups but remain explicitly unverified.
        result = _split_requirement_acs(
            req,
            ac_scenarios_by_index={index: [f"AC-SCEN-{index}"]
                                   for index in range(1, 61)},
            estimate_bank_context_chars=lambda indices: 15000,
        )
        self.assertEqual(result["budget_status"], "WITHIN_BUDGET")
        self.assertEqual(
            [len(batch["original_ac_indices"]) for batch in result["batches"]],
            [24, 24, 12])
        self.assertFalse(result["bank_scenario_budget_verified"])
        self.assertTrue(all(batch["estimated_total_with_bank_chars"] <= 90000
                            for batch in result["batches"]))

    def test_05_explicit_dependency_is_not_split(self):
        req = _requirement(10)
        # AC8 explicitly references AC5; the planner must keep them together.
        req.acceptance_criteria[7] = (
            "8. Given 条件8，when 提交，then 必须依据 AC5 的结果返回状态8。")
        result = _split_requirement_acs(
            req, estimate_workload=_small_estimator,
            max_prompt_chars=10000, target_total_chars=10000)
        self.assertIn({"ac": 8, "depends_on": 5}, result["dependency_edges"])
        group_for = {}
        for batch in result["batches"]:
            for index in batch["original_ac_indices"]:
                group_for[index] = batch["batch_id"]
        self.assertEqual(group_for[5], group_for[8])

    def test_06_dependency_component_too_large_is_not_split(self):
        req = _requirement(10)
        req.acceptance_criteria[7] = "8. Given 条件8，then 必须依据 AC5。"

        def estimator(view, docs):
            indices = getattr(view, "_test_indices", None)
            # The helper passes only the subset text; detect the explicit pair.
            acs = list(view.acceptance_criteria)
            if len(acs) > 1 and any("AC5" in text for text in acs):
                return {"prompt_chars": 100000, "estimated_output_chars": 20000}
            count = len(acs)
            return {"prompt_chars": 1000 + count * 100,
                    "estimated_output_chars": count * 2000}

        result = _split_requirement_acs(req, estimate_workload=estimator)
        self.assertEqual(result["budget_status"], "REQUIRES_SPLIT")
        self.assertEqual(result["reason"], "DEPENDENCY_COMPONENT_EXCEEDS_BUDGET")
        self.assertEqual(
            sorted(index for item in result["unsplittable_acs"]
                   for index in item["original_ac_indices"]), [5, 8])
        self.assertTrue(result["all_acs_accounted"])
        self.assertFalse(any(
            set(batch["original_ac_indices"]) & {5, 8}
            for batch in result["batches"]))

    def test_07_single_ac_too_large_returns_requires_split(self):
        req = _requirement(1)

        def too_large(view, docs):
            return {"prompt_chars": 100000, "estimated_output_chars": 5000}

        result = _split_requirement_acs(
            req, estimate_workload=too_large,
            ac_scenarios_by_index={1: ["AC-SCEN-1"]})
        self.assertEqual(result["budget_status"], "REQUIRES_SPLIT")
        self.assertEqual(result["reason"], "SINGLE_AC_EXCEEDS_BUDGET")
        self.assertEqual(len(result["batches"]), 0)
        self.assertEqual(len(result["unsplittable_acs"]), 1)
        self.assertEqual(result["unsplittable_acs"][0]["original_ac_indices"], [1])
        self.assertEqual(result["unsplittable_ac_scenario_ids"], ["AC-SCEN-1"])
        self.assertEqual(result["ac_specific_scenario_total"], 0)
        self.assertTrue(result["all_ac_scenarios_accounted"])
        self.assertTrue(result["all_acs_accounted"])

    def test_08_explicit_dependency_and_unverified_status_both_visible(self):
        req = _requirement(10)
        req.acceptance_criteria[7] = "8. Given 条件8，then 必须依据第5条。"
        result = _split_requirement_acs(
            req, estimate_workload=_small_estimator,
            max_prompt_chars=10000, target_total_chars=10000)
        self.assertEqual(result["dependency_status"], "EXPLICIT_LINKS_APPLIED")
        self.assertTrue(result["dependency_unverified"])
        self.assertTrue(any(batch["dependency_status"] ==
                            "EXPLICIT_DEPENDENCY_GROUP"
                            for batch in result["batches"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
