# -*- coding: utf-8 -*-
"""全链路修复的离线验证：PASS 闸门 / 语义累积 / Planner 语义 / ReAct / 变量约束。"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.knowledge import (  # noqa: E402
    extract_explicit_thresholds, extract_variable_constraints,
)
from bank_uat.planner import plan_requirements  # noqa: E402
from bank_uat.semantic_cache import (  # noqa: E402
    active_verdicts, apply_review, case_content_sha256,
)
from bank_uat.validation import (  # noqa: E402
    audit_case_evidence, classify_expected_outcome, validate_cases,
)

REQS = {"requirements": [{
    "requirement_id": "REQ-001",
    "description": "Given a transfer, the system must create it.",
    "acceptance_criteria": ["1. Given balance is enough, the transfer is created."]}]}


def _case(case_id="T1", expected="转账创建成功", data='{"金额":"100"}'):
    return {"test_case_id": case_id, "requirement_id": "REQ-001",
            "scenario": "transfer", "preconditions": "ok",
            "test_data": data, "test_steps": "1. submit", "expected_result": expected}


class PassGateTests(unittest.TestCase):
    def test_01_ac_ref_alone_not_pass(self):
        row = audit_case_evidence(
            REQS, {"test_cases": [_case()]},
            ac_attribution={"T1": {"requirement_id": "REQ-001", "ac_ref": "原文第1条"}}
        )["case_results"][0]
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "REVIEWER_SEMANTICS_MISSING")

    def test_02_conforms_without_source_not_pass(self):
        row = audit_case_evidence(
            REQS, {"test_cases": [_case()]},
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS"}}
        )["case_results"][0]
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "AC_SOURCE_UNVERIFIED")

    def test_03_conforms_with_source_pass(self):
        row = audit_case_evidence(
            REQS, {"test_cases": [_case()]},
            ac_attribution={"T1": {"requirement_id": "REQ-001", "ac_ref": "原文第1条"}},
            semantic_verdicts={"T1": {
                "semantic_alignment": "CONFORMS",
                "ac_matches": [{"ac_marker": "AC-1", "verdict": "VERIFIED",
                                "reason": "case expected result matches",
                                "evidence": "转账创建成功"}]}}
        )["case_results"][0]
        self.assertEqual(row["ac_verification"]["status"], "VERIFIED")
        self.assertEqual(row["status_v2"], "PASS")

    def test_04_fabricated_quote_still_fails(self):
        case = _case()
        case["evidence_quote"] = "not in the source"
        row = audit_case_evidence(
            REQS, {"test_cases": [case]},
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS"}}
        )["case_results"][0]
        self.assertEqual(row["status_v2"], "FAIL")
        self.assertEqual(row["violations"][0]["code"], "EVIDENCE_QUOTE_MISMATCH")

    def test_05_hard_rule_overrides_conforms(self):
        reqs = {"requirements": [{"requirement_id": "REQ-001",
                                  "description": "最低 50 元。",
                                  "acceptance_criteria": ["1. 低于 50 元必须拒绝。"]}]}
        row = audit_case_evidence(
            reqs, {"test_cases": [_case(data='{"金额":"30"}', expected="交易成功")]},
            ac_attribution={"T1": {"requirement_id": "REQ-001", "ac_ref": "原文第1条"}},
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS"}}
        )["case_results"][0]
        self.assertEqual(row["status_v2"], "FAIL")

    def test_06_unknown_outcome_not_success(self):
        for text in ("交易受理完成", "审核通过"):
            self.assertEqual(classify_expected_outcome(text), "UNKNOWN")
        self.assertEqual(classify_expected_outcome("转账失败后成功冲正"), "FAILURE")


class SemanticCacheTests(unittest.TestCase):
    def _cases(self, count=8):
        return [_case(case_id=f"T{i}") for i in range(1, count + 1)]

    def test_10_full_then_delta_keeps_unchanged(self):
        cases = self._cases()
        reqs = {"REQ-001": {"requirement_id": "REQ-001", "description": "d"}}
        full = apply_review(None, run_id="R1", cases=cases, requirements=reqs,
                            incoming={c["test_case_id"]: {"semantic_alignment": "CONFORMS"}
                                      for c in cases},
                            review_round=0, review_mode="full")
        changed = [dict(cases[0], expected_result="转账被拒绝")]
        delta = apply_review(full, run_id="R1", cases=changed + cases[1:],
                             requirements=reqs,
                             incoming={"T1": {"semantic_alignment": "DEVIATES"}},
                             review_round=1, review_mode="delta")
        active = active_verdicts(delta)
        self.assertEqual(len(active), 8)
        self.assertEqual(active["T1"]["semantic_alignment"], "DEVIATES")
        for case_id in ("T2", "T5", "T8"):
            self.assertEqual(active[case_id]["semantic_alignment"], "CONFORMS")

    def test_11_delta_missing_semantics_does_not_keep_conforms(self):
        cases = self._cases(2)
        reqs = {"REQ-001": {"requirement_id": "REQ-001", "description": "d"}}
        full = apply_review(None, run_id="R1", cases=cases, requirements=reqs,
                            incoming={"T1": {"semantic_alignment": "CONFORMS"},
                                      "T2": {"semantic_alignment": "CONFORMS"}},
                            review_round=0, review_mode="full")
        changed = [dict(cases[0], expected_result="changed content")]
        delta = apply_review(full, run_id="R1", cases=changed + cases[1:],
                             requirements=reqs, incoming={},
                             review_round=1, review_mode="delta")
        self.assertNotIn("T1", active_verdicts(delta))
        self.assertIn("T2", active_verdicts(delta))

    def test_12_content_fingerprint_invalidates(self):
        case = _case()
        self.assertNotEqual(case_content_sha256(case),
                            case_content_sha256(dict(case, expected_result="changed")))

    def test_13_different_run_cannot_reuse(self):
        cases = self._cases(1)
        store = apply_review(None, run_id="R1", cases=cases,
                             requirements={"REQ-001": {"requirement_id": "REQ-001"}},
                             incoming={"T1": {"semantic_alignment": "CONFORMS"}},
                             review_round=0, review_mode="full")
        other = apply_review(store, run_id="R2", cases=cases,
                             requirements={"REQ-001": {"requirement_id": "REQ-001"}},
                             incoming={}, review_round=0, review_mode="full")
        self.assertEqual(other["run_id"], "R2")
        self.assertNotIn("T1", active_verdicts(other))


class PlannerSemanticsTests(unittest.TestCase):
    BASE = [{"requirement_id": "REQ-001",
             "description": "Given the customer submits a transfer, the system must create it.",
             "acceptance_criteria": ["1. Given reversal fails, then operations must review."]}]

    def test_20_enhanced_alone_never_supported(self):
        fake = dict(self.BASE[0])
        fake["enhanced_semantics"] = {"business_rules": ["单笔转账不得低于 999 元。"]}
        plan = plan_requirements([fake])
        row = next(s for e in plan["requirements"] for s in e["scenario_candidates"]
                   if s["risk_id"] == "TRANSFER_MIN")
        self.assertEqual(row["status"], "NEEDS_CONFIRMATION")
        self.assertNotEqual(row["threshold"].get("value"), "999")

    def test_21_base_amount_wins_over_enhanced(self):
        base = dict(self.BASE[0], description="单笔转账不得低于 50 元。")
        base["enhanced_semantics"] = {"business_rules": ["单笔转账不得低于 999 元。"]}
        plan = plan_requirements([base])
        row = next(s for e in plan["requirements"] for s in e["scenario_candidates"]
                   if s["risk_id"] == "TRANSFER_MIN")
        self.assertEqual(row["status"], "SUPPORTED")
        self.assertEqual(row["threshold"]["value"], "50")

    def test_22_enhanced_layer_is_read_into_plan(self):
        case = dict(self.BASE[0])
        case["enhanced_semantics"] = {"exception_scenarios": ["Given reversal fails, review."]}
        plan = plan_requirements([case])
        self.assertTrue(plan["requirements"][0]["enhanced_semantics"])

    def test_23_react_verified_amount_can_support(self):
        req = [{"requirement_id": "REQ-001",
                "description": "最低转账金额以客户已获批额度为准。",
                "acceptance_criteria": ["1. 低于该额度必须拒绝。"]}]
        observations = [{"tool": "check_explicit_amount_limits",
                         "args": {"requirement_id": "REQ-001"},
                         "observation": {"requirement_id": "REQ-001",
                                         "authority": "UPLOADED_REQUIREMENT",
                                         "limits": {"min_transfer_amount": {
                                             "value": "50",
                                             "quote": "最低转账金额以客户已获批额度为准"}}}}]
        plan = plan_requirements(req, react_observations=observations)
        row = next(s for e in plan["requirements"] for s in e["scenario_candidates"]
                   if s["risk_id"] == "TRANSFER_MIN")
        self.assertEqual(row["status"], "SUPPORTED")
        self.assertEqual(row["evidence_source"], "REACT_TOOL_VERIFIED")
        self.assertTrue(row["tool_observation_id"])

    def test_24_react_hint_adds_candidate_without_support(self):
        req = [{"requirement_id": "REQ-001",
                "description": "Given the customer submits a transfer, the system must create it."}]
        observations = [{"tool": "lookup_risk_questions",
                         "args": {"requirement_id": "REQ-001"},
                         "observation": {"requirement_id": "REQ-001",
                                         "authority": "SYNTHETIC_RISK_HINT_ONLY",
                                         "risk_questions": [{"risk_id": "TRANSFER_CHARGEBACK",
                                                             "question": "是否支持拒付？"}]}}]
        plan = plan_requirements(req, react_observations=observations)
        row = next(s for e in plan["requirements"] for s in e["scenario_candidates"]
                   if s["risk_id"] == "TRANSFER_CHARGEBACK")
        self.assertEqual(row["status"], "NEEDS_CONFIRMATION")
        self.assertEqual(row["evidence_source"], "NONE")

    def test_25_no_enhanced_layer_still_runs(self):
        plan = plan_requirements(self.BASE)
        self.assertTrue(plan["requirements"][0]["scenario_candidates"])


class VariableConstraintTests(unittest.TestCase):
    def test_30_detects_four_scopes(self):
        scopes = {
            "Transfers exceeding the available daily balance are prohibited.": "ACCOUNT_BALANCE",
            "The aggregate outgoing amount cannot surpass the approved daily ceiling.": "DAILY_AGGREGATE",
            "每笔转账须在客户已获批额度范围内。": "APPROVED_LIMIT",
            "每笔转账不得超过 50 元。": None,
        }
        for text, expected in scopes.items():
            found = extract_variable_constraints(text)
            if expected is None:
                self.assertEqual(found, [], text)
            else:
                self.assertEqual(found[0]["scope"], expected, text)

    def test_31_missing_variable_marks_needs_evidence(self):
        reqs = [{"requirement_id": "REQ-001",
                 "source_text": "每笔转账须在客户已获批额度范围内。"}]
        result = validate_cases(reqs, {"test_cases": [_case(data='{"金额":"100"}')]})
        notes = " ".join(result["case_results"][0]["notes"])
        self.assertIn("VARIABLE_CONSTRAINT_UNVERIFIED", notes)

    def test_32_provided_variable_resolves(self):
        reqs = [{"requirement_id": "REQ-001",
                 "source_text": "每笔转账须在客户已获批额度范围内。"}]
        result = validate_cases(reqs, {"test_cases": [
            _case(data='{"金额":"100","客户获批额度":"500"}')]})
        self.assertNotIn("VARIABLE_CONSTRAINT_UNVERIFIED",
                         " ".join(result["case_results"][0]["notes"]))


class WiringTests(unittest.TestCase):
    def test_40_enhanced_semantics_reaches_planner(self):
        main = (ROOT / "ai_main.py").read_text(encoding="utf-8")
        self.assertIn('"enhanced_semantics"', main)
        self.assertIn("_enhanced_by_id", main)

    def test_41_graph_accumulates_semantic_store(self):
        graph = (ROOT / "src" / "graph" / "uat_workflow.py").read_text(encoding="utf-8")
        self.assertIn("semantic_cache", graph)
        self.assertIn('"semantic_store"', graph)

    def test_42_app_reads_fingerprinted_semantics(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("semantic_cache", app)
        self.assertIn("semantic_verdicts_current", app)
        self.assertIn("fingerprint_check", app)


if __name__ == "__main__":
    unittest.main(verbosity=2)
