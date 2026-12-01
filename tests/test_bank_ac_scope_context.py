# -*- coding: utf-8 -*-
"""Offline tests: AC-scoped BANK_V1 context selection (no model/API)."""
from __future__ import annotations

import copy
import json
import unittest

from bank_uat.planner import plan_requirements, select_generator_context


def _long_plan():
    description = " ".join(
        f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志，"
        f"同时通知客户和合规人员，不得自动放行。"
        for i in range(400)
    )
    requirements = [{
        "requirement_id": "REQ-LONG",
        "title": "超长综合银行规则",
        "description": description,
        "acceptance_criteria": [
            f"{i}. Given 条件 {i}，when 客户提交，then 系统必须记录状态 {i} 并返回结果。"
            for i in range(1, 61)],
        "business_rules": [description[:500]],
    }]
    return plan_requirements({"requirements": requirements})


class AcScopeContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = _long_plan()
        cls.before = copy.deepcopy(cls.plan)
        cls.scopes = ((1, 24), (25, 48), (49, 60))
        cls.selections = [
            select_generator_context(
                cls.plan, target_requirement_ids=["REQ-LONG"],
                target_ac_indices=list(range(start, end + 1)))
            for start, end in cls.scopes
        ]

    def test_01_only_scoped_original_acs_are_serialized(self):
        for (start, end), selection in zip(self.scopes, self.selections):
            self.assertFalse(selection["too_large"])
            self.assertEqual(selection["target_ac_scope"]["REQ-LONG"],
                             list(range(start, end + 1)))
            payload = json.loads(
                selection["text"].split("SCENARIO_PLAN_JSON=", 1)[1]
                .split("\n", 1)[0])
            acs = payload["risk_plan"][0]["source_acceptance_criteria"]
            self.assertEqual(len(acs), end - start + 1)
            self.assertEqual([item["original_index"] for item in acs],
                             list(range(start, end + 1)))
            self.assertEqual([item["label"] for item in acs],
                             [f"原文第{i}条" for i in range(start, end + 1)])
            originals = self.plan["requirements"][0]["acceptance_criteria"]
            for item in acs:
                original = originals[item["original_index"] - 1]
                self.assertIn(item["text"], original)

    def test_02_ac_specific_scenarios_are_partitioned_exactly_once(self):
        selected = []
        out_of_scope_ac = []
        for selection in self.selections:
            self.assertEqual(selection["dropped"], 0)
            self.assertFalse(selection["too_large"])
            selected.extend(item["scenario_id"]
                            for item in selection["selected_ids"])
            out_of_scope_ac.extend(item["scenario_id"]
                                   for item in selection["out_of_scope_ac_ids"])
        self.assertEqual(len(selected), 60)
        self.assertEqual(len(selected), len(set(selected)))
        self.assertEqual(len(out_of_scope_ac), 120)
        # Across all three scopes, every AC-specific scenario is selected once;
        # the same scenario may be out-of-scope in the other two batches.
        self.assertEqual(set(selected), set(out_of_scope_ac))

    def test_03_requirement_level_scenarios_remain_unassigned(self):
        expected_unassigned = {
            candidate["scenario_id"]
            for candidate in self.plan["requirements"][0]["scenario_candidates"]
            if not str(candidate.get("acceptance_criterion_id") or "").strip()
            and not str(candidate.get("source_criterion_label") or "").strip()
        }
        self.assertEqual(len(expected_unassigned), 402)
        for selection in self.selections:
            self.assertEqual(selection["requirement_level_unassigned"], 402)
            self.assertEqual(
                len(selection["requirement_level_unassigned_ids"]), 402)
            self.assertEqual(
                {item["scenario_id"]
                 for item in selection["requirement_level_unassigned_ids"]},
                expected_unassigned)
            self.assertFalse(any(
                item["scenario_id"].startswith("AC-SCEN-")
                for item in selection["requirement_level_unassigned_ids"]))
            consumed = {item["scenario_id"]
                        for item in selection["selected_ids"]}
            self.assertFalse(any(
                item["scenario_id"] in consumed
                for item in selection["requirement_level_unassigned_ids"]))

    def test_04_context_sizes_and_budget(self):
        expected = (12255, 12345, 6813)
        self.assertEqual(tuple(item["chars"] for item in self.selections),
                         expected)
        for selection in self.selections:
            self.assertLessEqual(selection["chars"], selection["max_chars"])
            self.assertEqual(selection["selected"] + selection["dropped"]
                             + selection["out_of_scope"]
                             + selection["out_of_scope_ac"]
                             + selection["requirement_level_unassigned"],
                             selection["plan_candidates"])
            self.assertEqual(selection["accounted"], selection["plan_candidates"])

    def test_05_invalid_and_empty_scope_are_explicit(self):
        invalid = select_generator_context(
            self.plan, target_requirement_ids=["REQ-LONG"],
            target_ac_indices=[999])
        self.assertTrue(invalid["too_large"])
        self.assertEqual(invalid["too_large_reason"], "INVALID_AC_SCOPE")
        self.assertEqual(invalid["text"], "")
        empty = select_generator_context(
            self.plan, target_requirement_ids=["REQ-LONG"],
            target_ac_indices=[])
        self.assertTrue(empty["too_large"])
        self.assertEqual(empty["too_large_reason"], "EMPTY_AC_SCOPE")

    def test_06_no_scope_keeps_existing_target_behavior(self):
        selection = select_generator_context(
            self.plan, target_requirement_ids=["REQ-LONG"])
        self.assertEqual(selection["selected"], 57)
        self.assertEqual(selection["dropped"], 405)
        self.assertNotIn("ac_scope_applied", selection)
        payload = json.loads(
            selection["text"].split("SCENARIO_PLAN_JSON=", 1)[1]
            .split("\n", 1)[0])
        self.assertEqual(
            len(payload["risk_plan"][0]["source_acceptance_criteria"]), 60)

    def test_07_global_plan_is_not_mutated(self):
        self.assertEqual(self.plan, self.before)
        self.assertEqual(len(self.plan["requirements"][0]["acceptance_criteria"]),
                         60)
        self.assertEqual(
            len(self.plan["requirements"][0]["scenario_candidates"]), 462)

    def test_08_ambiguous_attribution_is_not_assigned(self):
        plan = copy.deepcopy(self.plan)
        plan["requirements"][0]["scenario_candidates"].append({
            "scenario_id": "REQ-LONG::AMBIGUOUS",
            "requirement_id": "REQ-LONG",
            "risk_id": "AMBIGUOUS",
            "risk_question": "ambiguous",
            "status": "SUPPORTED",
            "evidence_quote": "ambiguous",
            "acceptance_criterion_id": "AC1",
            "source_criterion_label": "原文第2条",
        })
        selection = select_generator_context(
            plan, target_requirement_ids=["REQ-LONG"],
            target_ac_indices=[1])
        self.assertEqual(selection["ambiguous_ac_attribution"], 1)
        self.assertEqual(
            selection["ambiguous_ac_attribution_ids"][0]["reason"],
            "AMBIGUOUS_AC_ATTRIBUTION")
        selected = {item["scenario_id"]
                    for item in selection["selected_ids"]}
        self.assertNotIn("REQ-LONG::AMBIGUOUS", selected)


    def test_09_scoped_acs_over_budget_report_dropped_ids(self):
        selection = select_generator_context(
            self.plan, max_chars=1000,
            target_requirement_ids=["REQ-LONG"],
            target_ac_indices=list(range(1, 25)))
        self.assertTrue(selection["too_large"])
        self.assertEqual(selection["too_large_reason"],
                         "TARGET_ACS_EXCEED_BUDGET")
        self.assertEqual(selection["text"], "")
        self.assertEqual(selection["selected"], 0)
        self.assertGreater(selection["dropped"], 0)
        self.assertTrue(selection["dropped_ids"])
        self.assertTrue(all(item.get("scenario_id")
                            for item in selection["dropped_ids"]))
        self.assertTrue(all(item.get("reason") ==
                            "TARGET_ACS_EXCEED_BUDGET"
                            for item in selection["dropped_ids"]))
        self.assertEqual(selection["requirement_level_unassigned"], 402)


if __name__ == "__main__":
    unittest.main(verbosity=2)
