# -*- coding: utf-8 -*-
"""四项专项修复的离线验证。"""
from __future__ import annotations

import sys
import unittest
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.gap_analyzer import analyze_requirements  # noqa: E402
from bank_uat.knowledge import (  # noqa: E402
    evaluate_variable_constraints, extract_variable_constraints,
)
from bank_uat.planner import (  # noqa: E402
    plan_requirements, render_generator_context,
)
from bank_uat.validation import audit_case_evidence  # noqa: E402


class OpenEndedDiscoveryTests(unittest.TestCase):
    def test_10_unseen_theme_gets_candidates(self):
        req = [{
            "requirement_id": "TRADE-01",
            "description": "银行收到信用证项下单据后，须在五个工作日内完成审核；单据不符时须发出拒付通知。",
            "acceptance_criteria": ["1. 单据不符时须在五个工作日内发出拒付通知。"],
            "enhanced_semantics": {
                "business_rules": ["单据不符时须在五个工作日内发出拒付通知。"],
                "exception_scenarios": ["若单据存在不符点，银行应在五个工作日内发出拒付通知。"],
            },
        }]
        plan = plan_requirements(req)
        ids = {s["scenario_id"] for s in plan["requirements"][0]["scenario_candidates"]}
        self.assertTrue(any("::SEM::" in item for item in ids))
        supported = [s for s in plan["requirements"][0]["scenario_candidates"]
                     if s["scenario_id"].startswith("TRADE-01::SEM")
                     and s["status"] == "SUPPORTED"]
        self.assertTrue(supported)
        self.assertTrue(supported[0]["evidence_quote"])
        self.assertEqual(supported[0]["evidence_source"], "SEMANTIC_DERIVED_SUPPORTED")

    def test_11_enhanced_only_candidate_not_supported(self):
        req = [{
            "requirement_id": "FX-01",
            "description": "外汇兑换须登记客户信息。",
            "enhanced_semantics": {"business_rules": ["远期结汇须收取 500 元保证金。"]},
        }]
        plan = plan_requirements(req)
        rows = [s for s in plan["requirements"][0]["scenario_candidates"]
                if s["scenario_id"].startswith("FX-01::SEM")]
        self.assertTrue(rows)
        for row in rows:
            self.assertNotEqual(row["status"], "SUPPORTED")
            self.assertEqual(row["pending_reason"], "NO_VERBATIM_SOURCE_IN_BASE")

    def test_12_candidates_reach_generator_context(self):
        req = [{"requirement_id": "R1", "description": "单笔支付不得超过 5,000 元。"}]
        plan = plan_requirements(req)
        context = render_generator_context(plan)
        self.assertIn("scenario_origin", context)
        self.assertTrue(plan["requirements"][0]["scenario_candidates"])

    def test_13_same_semantics_same_id(self):
        text = "单据不符时须发出拒付通知。"
        first = plan_requirements([{"requirement_id": "R1", "description": text,
                                    "enhanced_semantics": {"business_rules": [text]}}])
        second = plan_requirements([{"requirement_id": "R1", "description": text,
                                     "enhanced_semantics": {"business_rules": [text]}}])
        ids_a = [s["scenario_id"] for s in first["requirements"][0]["scenario_candidates"]]
        ids_b = [s["scenario_id"] for s in second["requirements"][0]["scenario_candidates"]]
        self.assertEqual(ids_a, ids_b)


class ConflictTests(unittest.TestCase):
    BASE = [{"requirement_id": "R1", "description": "单笔转账不得低于 50 元。",
             "acceptance_criteria": ["1. 低于 50 元必须拒绝。"],
             "enhanced_semantics": {"business_rules": ["单笔转账不得低于 999 元。"]}}]

    def _obs(self, value, currency="CNY"):
        return [{"tool": "check_explicit_amount_limits",
                 "args": {"requirement_id": "R1"},
                 "observation": {"requirement_id": "R1",
                                 "authority": "UPLOADED_REQUIREMENT",
                                 "limits": {"min_transfer_amount": {
                                     "value": value, "currency": currency,
                                     "quote": "单笔转账不得低于 50 元"}}}}]

    def test_20_react_value_conflict(self):
        plan = plan_requirements(self.BASE, react_observations=self._obs("100"))
        kinds = {c["type"] for c in plan["conflicts"]}
        self.assertIn("REACT_VS_BASE", kinds)
        self.assertIn("ENHANCED_VS_BASE", kinds)
        for conflict in plan["conflicts"]:
            self.assertEqual(conflict["authority"], "BASE_REQUIREMENT")
            self.assertEqual(conflict["resolution"], "BASE_WINS")

    def test_21_currency_conflict(self):
        plan = plan_requirements(self.BASE, react_observations=self._obs("50", "HKD"))
        self.assertIn("REACT_VS_BASE", {c["type"] for c in plan["conflicts"]})

    def test_22_same_value_no_conflict(self):
        plan = plan_requirements([self.BASE[0]], react_observations=self._obs("50"))
        self.assertEqual([c for c in plan["conflicts"] if c["type"] == "REACT_VS_BASE"], [])

    def test_23_base_wins_in_plan(self):
        plan = plan_requirements(self.BASE, react_observations=self._obs("100"))
        row = next(s for e in plan["requirements"] for s in e["scenario_candidates"]
                   if s["risk_id"] == "TRANSFER_MIN")
        self.assertEqual(row["threshold"]["value"], "50")


class DynamicConstraintTests(unittest.TestCase):
    def _constraints(self):
        return extract_variable_constraints(
            "The withdrawal amount must not exceed the remaining approved credit limit.")

    def test_30_satisfied(self):
        result = evaluate_variable_constraints(self._constraints(), Decimal("10000"),
                                               {"approved_limit": Decimal("12000")})
        self.assertEqual(result[0]["evaluation"], "SATISFIED")

    def test_31_violated(self):
        result = evaluate_variable_constraints(self._constraints(), Decimal("12000"),
                                               {"approved_limit": Decimal("10000")})
        self.assertEqual(result[0]["evaluation"], "VIOLATED")

    def test_32_missing_variable(self):
        result = evaluate_variable_constraints(self._constraints(), Decimal("100"), {})
        self.assertEqual(result[0]["evaluation"], "UNKNOWN")
        self.assertTrue(result[0]["missing"])

    def test_33_not_applicable(self):
        result = evaluate_variable_constraints(self._constraints(), None, {})
        self.assertEqual(result[0]["evaluation"], "NOT_APPLICABLE")

    def test_34_audit_negative_case_not_failed(self):
        reqs = {"requirements": [{"requirement_id": "R1",
                 "description": "The withdrawal must not exceed the approved limit.",
                 "acceptance_criteria": ["1. Above the limit must be rejected."]}]}
        cases = {"test_cases": [{"test_case_id": "T1", "requirement_id": "R1",
                 "scenario": "s", "preconditions": "p",
                 "test_data": '{"金额":"12000","获批额度":"10000"}',
                 "test_steps": "1. submit", "expected_result": "提款被拒绝"}]}
        row = audit_case_evidence(
            reqs, cases,
            ac_attribution={"T1": {"requirement_id": "R1", "ac_ref": "原文第1条"}},
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS",
                                      "ac_matches": [{"ac_marker": "原文第1条",
                                                      "verdict": "VERIFIED",
                                                      "reason": "r",
                                                      "evidence": "提款被拒绝"}]}}
        )["case_results"][0]
        self.assertEqual(row["status_v2"], "PASS")

    def test_35_audit_success_case_fails(self):
        reqs = {"requirements": [{"requirement_id": "R1",
                 "description": "The withdrawal must not exceed the approved limit.",
                 "acceptance_criteria": ["1. Above the limit must be rejected."]}]}
        cases = {"test_cases": [{"test_case_id": "T1", "requirement_id": "R1",
                 "scenario": "s", "preconditions": "p",
                 "test_data": '{"金额":"12000","获批额度":"10000"}',
                 "test_steps": "1. submit", "expected_result": "提款成功"}]}
        row = audit_case_evidence(
            reqs, cases,
            ac_attribution={"T1": {"requirement_id": "R1", "ac_ref": "原文第1条"}},
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS"}}
        )["case_results"][0]
        self.assertEqual(row["status_v2"], "FAIL")
        self.assertIn("VARIABLE_CONSTRAINT_VIOLATION",
                      [v["code"] for v in row["violations"]])


class GapIdentityTests(unittest.TestCase):
    def test_40_same_quote_same_identity(self):
        report = analyze_requirements({"requirements": [
            {"requirement_id": "R1", "description": "Given a transfer, the system must create it.",
             "acceptance_criteria": ["1. The transfer is created."]}]})
        gaps = [g for r in report["requirements"] for g in r["gaps"]]
        self.assertTrue(gaps)
        self.assertTrue(all("gap_identity" in g for g in gaps))
        first = gaps[0]["gap_identity"]["identity"]
        again = analyze_requirements({"requirements": [
            {"requirement_id": "R1", "description": "Given a transfer, the system must create it.",
             "acceptance_criteria": ["1. The transfer is created."]}]})
        second_gap = [g for r in again["requirements"] for g in r["gaps"]][0]
        self.assertEqual(first, second_gap["gap_identity"]["identity"])

    def test_41_different_fact_different_identity(self):
        report = analyze_requirements({"requirements": [
            {"requirement_id": "R1", "description": "Given a transfer, the system must create it.",
             "acceptance_criteria": ["1. The transfer is created."]}]})
        ids = [g["gap_id"] for r in report["requirements"] for g in r["gaps"]]
        self.assertEqual(len(ids), len(set(ids)))


class WiringTests(unittest.TestCase):
    def test_50_ai_main_uses_gap_identity(self):
        source = (ROOT / "ai_main.py").read_text(encoding="utf-8")
        self.assertIn("PREFLIGHT_ANSWERED_BY_IDENTITY", source)
        self.assertIn("gap_identity", (ROOT / "bank_uat" / "gap_analyzer.py").read_text(
            encoding="utf-8"))

    def test_51_planner_derives_without_catalogue(self):
        source = (ROOT / "bank_uat" / "planner.py").read_text(encoding="utf-8")
        self.assertIn("derive_generic_scenarios", source)
        self.assertIn("derive_semantic_scenarios", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
