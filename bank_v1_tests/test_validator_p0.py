# -*- coding: utf-8 -*-
"""Validator P0 修复与 Reviewer 语义融合的离线验证。"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.knowledge import extract_explicit_thresholds  # noqa: E402
from bank_uat.validation import (  # noqa: E402
    audit_case_evidence, classify_expected_outcome, validate_cases,
)


def _case(amount, expected):
    return {"test_cases": [{
        "test_case_id": "T1", "requirement_id": "REQ-001",
        "scenario": "transfer", "preconditions": "ok",
        "test_data": '{"金额": "%s"}' % amount,
        "test_steps": "1. submit", "expected_result": expected}]}


def _req(text):
    return [{"requirement_id": "REQ-001", "source_text": text}]


class OutcomeClassificationTests(unittest.TestCase):
    def test_01_negation_wins(self):
        self.assertEqual(classify_expected_outcome("未能通过"), "FAILURE")
        self.assertEqual(classify_expected_outcome("30 元转账被拒绝"), "FAILURE")
        self.assertEqual(classify_expected_outcome("被驳回"), "FAILURE")

    def test_02_success_forms(self):
        for text in ("交易成功", "交易完成", "已入账", "downstream accepted"):
            self.assertEqual(classify_expected_outcome(text), "SUCCESS", text)

    def test_03_ambiguous_is_unknown_not_success(self):
        for text in ("交易受理完成", "审核通过", "处理中被接受"):
            self.assertEqual(classify_expected_outcome(text), "UNKNOWN", text)

    def test_04_sequencing_keeps_original_failure(self):
        self.assertEqual(classify_expected_outcome("转账失败后成功冲正"), "FAILURE")


class ThresholdParserTests(unittest.TestCase):
    def test_10_chinese_and_english(self):
        cases = {
            "单笔转账不得低于 50 元": ("50", "CNY", "per_transaction", "inclusive"),
            "shall not be less than RMB 50": ("50", "CNY", "per_transaction", "inclusive"),
            "minimum transfer amount is CNY 50": ("50", "CNY", "per_transaction", "inclusive"),
            "amount must be ≥ 50": ("50", "UNKNOWN", "per_transaction", "inclusive"),
        }
        for text, expected in cases.items():
            got = extract_explicit_thresholds(text)["min_transfer_amount"]
            self.assertEqual((got["value"], got["currency"], got["scope"], got["boundary"]),
                             expected, text)

    def test_11_upper_bound_and_currency(self):
        got = extract_explicit_thresholds("must not exceed HKD 5,000")["max_transfer_amount"]
        self.assertEqual((got["value"], got["currency"]), ("5000", "HKD"))

    def test_12_fee_and_daily_are_not_principal(self):
        self.assertEqual(extract_explicit_thresholds("手续费不得低于 5 元")
                         ["min_transfer_amount"]["scope"], "fee")
        self.assertEqual(extract_explicit_thresholds("每日累计限额 20,000 元")
                         ["max_transfer_amount"]["scope"], "daily")

    def test_13_no_default_cny(self):
        self.assertEqual(extract_explicit_thresholds("amount must be ≥ 50")
                         ["min_transfer_amount"]["currency"], "UNKNOWN")


class HardRuleTests(unittest.TestCase):
    def test_20_violation_detected(self):
        result = validate_cases(_req("单笔转账不得低于 50 元。"), _case("30", "交易成功"))
        self.assertEqual(result["case_results"][0]["status"], "FAIL")

    def test_21_negative_case_not_failed(self):
        result = validate_cases(_req("单笔转账不得低于 50 元。"), _case("30", "30 元转账被拒绝"))
        self.assertEqual(result["case_results"][0]["violations"], [])

    def test_22_boundary_value_ok(self):
        result = validate_cases(_req("单笔转账不得低于 50 元。"), _case("50", "交易成功"))
        self.assertEqual(result["case_results"][0]["violations"], [])

    def test_23_fee_and_daily_do_not_trigger(self):
        for text in ("手续费不得低于 5 元。", "每日累计限额 20,000 元。"):
            result = validate_cases(_req(text), _case("30", "交易成功"))
            self.assertEqual(result["case_results"][0]["violations"], [], text)


class ReviewerSemanticsTests(unittest.TestCase):
    REQS = {"requirements": [{
        "requirement_id": "REQ-001",
        "description": "Given a transfer, the system must create it.",
        "acceptance_criteria": ["1. Given balance is enough, the transfer is created."]}]}
    CASES = {"test_cases": [{
        "test_case_id": "T1", "requirement_id": "REQ-001", "scenario": "transfer",
        "preconditions": "ok", "test_data": '{"金额": "100"}',
        "test_steps": "1. submit", "expected_result": "转账创建成功"}]}

    def test_30_conforms_with_verified_source_allows_pass(self):
        report = audit_case_evidence(
            self.REQS, self.CASES,
            ac_attribution={"T1": {"requirement_id": "REQ-001",
                                   "ac_ref": "原文第1条"}},
            semantic_verdicts={"T1": {
                "semantic_alignment": "CONFORMS",
                "ac_matches": [{"ac_marker": "AC-1", "verdict": "VERIFIED",
                                "reason": "expected result matches the AC",
                                "evidence": "转账创建成功"}]}})
        row = report["case_results"][0]
        self.assertEqual(row["verdict"]["business_semantics"], "REVIEWER_CONFORMS")
        self.assertEqual(row["ac_verification"]["status"], "VERIFIED")
        self.assertEqual(row["status_v2"], "PASS")
        self.assertEqual(row["status_reason_v2"], "SEMANTICS_AND_SOURCE_VERIFIED")

    def test_30b_conforms_without_source_is_not_pass(self):
        report = audit_case_evidence(
            self.REQS, self.CASES,
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS"}})
        row = report["case_results"][0]
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "AC_SOURCE_UNVERIFIED")

    def test_31_uncertain_never_becomes_pass(self):
        report = audit_case_evidence(
            self.REQS, self.CASES,
            semantic_verdicts={"T1": {"semantic_alignment": "UNCERTAIN"}})
        row = report["case_results"][0]
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertNotEqual(row["verdict"]["business_semantics"], "REVIEWER_CONFORMS")

    def test_32b_ac_ref_alone_is_not_pass(self):
        report = audit_case_evidence(
            self.REQS, self.CASES,
            ac_attribution={"T1": {"requirement_id": "REQ-001",
                                   "ac_ref": "原文第1条"}})
        row = report["case_results"][0]
        self.assertEqual(row["status_v2"], "NEEDS_EVIDENCE")
        self.assertEqual(row["status_reason_v2"], "REVIEWER_SEMANTICS_MISSING")

    def test_32_python_hard_rule_overrides_semantics(self):
        reqs = {"requirements": [{
            "requirement_id": "REQ-001", "description": "最低 50 元。",
            "acceptance_criteria": ["1. 低于 50 元必须拒绝。"]}]}
        cases = {"test_cases": [dict(self.CASES["test_cases"][0],
                                     test_data='{"金额": "30"}',
                                     expected_result="交易成功")]}
        report = audit_case_evidence(
            reqs, cases,
            ac_attribution={"T1": {"requirement_id": "REQ-001",
                                   "ac_ref": "原文第1条"}},
            semantic_verdicts={"T1": {"semantic_alignment": "CONFORMS"}})
        row = report["case_results"][0]
        self.assertEqual(row["status_v2"], "FAIL")
        self.assertEqual(row["verdict"]["business_semantics"], "VIOLATES_EXPLICIT_RULE")


class MergeIntoSingleBatchCallTests(unittest.TestCase):
    """reviewer 同一次调用内完成语义核验，不新增独立 Agent。"""

    def test_40_schema_carries_case_semantics(self):
        source = (ROOT / "src" / "review" / "ai_test_case_reviewer.py").read_text(encoding="utf-8")
        self.assertIn('"case_semantics"', source)
        self.assertIn("SAME_REVIEWER_BATCH_CALL",
                      (ROOT / "ai_main.py").read_text(encoding="utf-8"))
        # 语义字段必须是可选，避免模型漏填破坏结构
        schema_block = source[source.index('"case_semantics"'):]
        schema_block = schema_block[:schema_block.index('"summary"')]
        self.assertNotIn('"case_semantics",', schema_block.split("required")[-1]
                         if "required" in schema_block else "")

    def test_41_no_per_case_semantic_judge_call(self):
        source = (ROOT / "ai_main.py").read_text(encoding="utf-8")
        # 只允许一次（且默认关闭的）独立 Semantic Judge 调用，不是逐条案例调用
        self.assertLessEqual(source.count("judge_and_write("), 1)
        self.assertLessEqual(source.count("judge_cases("), 1)

    def test_42_validator_reads_reviewer_sidecar(self):
        source = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("reviewer_semantics.json", source)
        self.assertIn("semantic_verdicts", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
