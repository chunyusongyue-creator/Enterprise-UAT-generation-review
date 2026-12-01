# -*- coding: utf-8 -*-
"""跨业务泛化基准执行器：输出可量化指标并设最低验收线。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.gap_analyzer import analyze_requirement  # noqa: E402
from bank_uat.knowledge import (  # noqa: E402
    extract_explicit_thresholds, extract_variable_constraints,
)
from bank_uat.planner import plan_requirements  # noqa: E402
from bank_uat.validation import audit_case_evidence, classify_expected_outcome  # noqa: E402

from bank_v1_tests.generalization_benchmark import (  # noqa: E402
    CASES, CONTRASTS, PARAPHRASES, VALIDATOR_CASES,
)

_THRESHOLD_KEYS = ("min", "max")


def _threshold_gold(case):
    for key in _THRESHOLD_KEYS:
        if key in case["gold"]:
            return key, case["gold"][key]
    return None, None


def _threshold_actual(text, key):
    field = "min_transfer_amount" if key == "min" else "max_transfer_amount"
    found = extract_explicit_thresholds(text).get(field)
    if not found:
        return None
    return (found["value"], found["currency"], found["scope"], found["boundary"])


def _pick(cases, kind="threshold"):
    if kind == "threshold":
        return [c for c in cases if _threshold_gold(c)[0]]
    if kind == "variable":
        return [c for c in cases if "variable" in c["gold"]]
    return []


def threshold_accuracy(cases):
    items = _pick(cases)
    ok = 0
    for case in items:
        key, gold = _threshold_gold(case)
        if _threshold_actual(case["text"], key) == gold:
            ok += 1
    return ok, len(items)


def variable_accuracy(cases):
    items = _pick(cases, "variable")
    ok = 0
    allowed = {
        "APPROVED_LIMIT": {"APPROVED_LIMIT"},
        "ACCOUNT_BALANCE": {"ACCOUNT_BALANCE"},
        "DAILY_AGGREGATE": {"DAILY_AGGREGATE", "ACCOUNT_BALANCE"},
    }
    for case in items:
        found = extract_variable_constraints(case["text"])
        scopes = {item["scope"] for item in found}
        if scopes & allowed.get(case["gold"]["variable"], {case["gold"]["variable"]}):
            ok += 1
    return ok, len(items)


def paraphrase_consistency():
    by_id = {case["id"]: case for case in CASES}
    ok = 0
    considered = 0
    for variant in PARAPHRASES:
        key, gold = _threshold_gold(variant)
        base = by_id[variant["base"]]
        if key is None:
            if "variable" in variant["gold"]:
                considered += 1
                found = extract_variable_constraints(variant["text"])
                scopes = {item["scope"] for item in found}
                ok += 1 if variant["gold"]["variable"] in scopes else 0
            continue
        considered += 1
        base_key, base_gold = _threshold_gold(base)
        same_as_base = _threshold_actual(variant["text"], key) == base_gold
        matches_gold = _threshold_actual(variant["text"], key) == gold
        ok += 1 if (same_as_base or matches_gold) else 0
    return ok, considered


def contrast_accuracy():
    ok = 0
    total = 0
    for variant in CONTRASTS:
        key, gold = _threshold_gold(variant)
        if key is None:
            continue
        total += 1
        ok += 1 if _threshold_actual(variant["text"], key) == gold else 0
    return ok, total


def validator_matrix():
    """返回 (correct, false_pass, false_fail, abstain, total)。"""
    correct = false_pass = false_fail = abstain = 0
    for case in VALIDATOR_CASES:
        reqs = {"requirements": [{
            "requirement_id": "R1", "description": case["text"],
            "acceptance_criteria": ["1. 见需求正文。"]}]}
        cases = {"test_cases": [{
            "test_case_id": "T1", "requirement_id": "R1", "scenario": "s",
            "preconditions": "p", "test_data": '{"金额": "%s"}' % case["amount"],
            "test_steps": "1. 提交", "expected_result": case["expected"]}]}
        kwargs = {}
        if case["source"]:
            kwargs["ac_attribution"] = {"T1": {"requirement_id": "R1",
                                               "ac_ref": "原文" + case["source"]}}
        if case["semantics"]:
            kwargs["semantic_verdicts"] = {"T1": {
                "semantic_alignment": case["semantics"],
                "ac_matches": [{"ac_marker": "原文第1条", "verdict": "VERIFIED",
                                "reason": "步骤与预期一致", "evidence": "提交"}]}}
        status = audit_case_evidence(reqs, cases, **kwargs)["case_results"][0]["status_v2"]
        if status == case["gold"]:
            correct += 1
        elif status == "PASS":
            false_pass += 1
        elif status == "FAIL":
            false_fail += 1
        else:
            abstain += 1
    return correct, false_pass, false_fail, abstain, len(VALIDATOR_CASES)


def unsupported_rule_violations():
    """Enhanced/无依据的规则不得让 Planner 判 SUPPORTED。"""
    violations = 0
    req = {"requirement_id": "R1", "description": "每笔支付须在客户已获批额度范围内。",
           "acceptance_criteria": ["1. 依额度校验。"],
           "enhanced_semantics": {"business_rules": ["单笔支付不得低于 999 元。"]}}
    plan = plan_requirements([req])
    for entry in plan["requirements"]:
        for scenario in entry["scenario_candidates"]:
            if scenario["risk_id"] == "TRANSFER_MIN" and scenario["status"] == "SUPPORTED":
                violations += 1
    return violations


def spurious_gap_rate():
    complete = [
        {"requirement_id": "S1",
         "description": "客户提交转账后，系统校验余额并创建交易；成功时返回交易号，失败时返回错误码并拒绝交易。",
         "acceptance_criteria": ["1. 成功时返回交易号。", "2. 失败时返回错误码。"]},
        {"requirement_id": "S2",
         "description": "When the customer submits a transfer, the system creates the transaction and returns a transaction id on success.",
         "acceptance_criteria": ["1. A transaction id is returned on success."]},
    ]
    asked = 0
    for requirement in complete:
        report = analyze_requirement(requirement)
        asked += sum(1 for gap in report["gaps"] if gap.get("blocking"))
    return asked, len(complete)


class GeneralizationBenchmark(unittest.TestCase):
    def test_00_metrics(self):
        t_ok, t_total = threshold_accuracy(CASES)
        v_ok, v_total = variable_accuracy(CASES)
        p_ok, p_total = paraphrase_consistency()
        c_ok, c_total = contrast_accuracy()
        correct, false_pass, false_fail, abstain, v_all = validator_matrix()
        unsupported = unsupported_rule_violations()
        gap_asked, gap_total = spurious_gap_rate()

        metrics = {
            "threshold_accuracy": t_ok / t_total if t_total else 0,
            "variable_accuracy": v_ok / v_total if v_total else 0,
            "paraphrase_consistency": p_ok / p_total if p_total else 0,
            "contrast_accuracy": c_ok / c_total if c_total else 0,
            "validator_correct": f"{correct}/{v_all}",
            "validator_false_pass": false_pass,
            "validator_false_fail": false_fail,
            "validator_abstain": abstain,
            "unsupported_rule_violations": unsupported,
            "spurious_blocking_gap": f"{gap_asked}/{gap_total}",
        }
        print("GENERALIZATION_METRICS", metrics)

        self.assertGreaterEqual(metrics["threshold_accuracy"], 0.85)
        self.assertGreaterEqual(metrics["variable_accuracy"], 0.80)
        self.assertGreaterEqual(metrics["paraphrase_consistency"], 0.85)
        self.assertGreaterEqual(metrics["contrast_accuracy"], 0.80)
        self.assertEqual(unsupported, 0)
        self.assertEqual(false_pass, 0, "任何已知错误自动 PASS 都是阻断性问题")
        self.assertGreaterEqual(correct, 6)
        self.assertLessEqual(abstain, 2)
        self.assertLessEqual(gap_asked, 1)

    def test_01_polarity_samples(self):
        samples = {
            "交易成功": "SUCCESS",
            "转账失败后成功冲正": "FAILURE",
            "未能通过": "FAILURE",
            "已被受理，等待第三方确认": "UNKNOWN",
            "交易受理完成": "UNKNOWN",
            "资金已入账": "SUCCESS",
            "审批通过": "UNKNOWN",
        }
        wrong = {text: classify_expected_outcome(text)
                 for text, gold in samples.items() if classify_expected_outcome(text) != gold}
        self.assertEqual(wrong, {})

    def test_02_contrast_is_not_paraphrase(self):
        base = {case["id"]: case for case in CASES}
        for variant in CONTRASTS:
            key, gold = _threshold_gold(variant)
            if key is None:
                continue
            base_key, base_gold = _threshold_gold(base[variant["base"]])
            differing = (variant["text"] != base[variant["base"]]["text"])
            self.assertTrue(differing)
            if variant["why"] in ("金额边界变化", "币种变化", "方向反转（上限→下限）"):
                self.assertNotEqual((key, gold), (base_key, base_gold), variant["id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
