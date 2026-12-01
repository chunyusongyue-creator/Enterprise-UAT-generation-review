# -*- coding: utf-8 -*-
"""Offline tests for Preflight question classification (no paid pipeline)."""
from __future__ import annotations

import unittest

from bank_uat.clarifications import (
    QUESTION_ANSWERED, QUESTION_ANSWERED_BY_AC, QUESTION_DEFERRED,
    QUESTION_OPTIONAL, QUESTION_PARTIAL, QUESTION_PENDING, QUESTION_SKIPPED,
    ANSWERED_VALID, classify_questions, classify_question,
)
from bank_uat.gap_analyzer import (
    analyze_with_model, merge_reports, validate_model_report,
)

REQS = [{
    "requirement_id": "REQ-001",
    "description": ("As a customer I want an external transfer. "
                    "The system must create the transfer and notify the customer."),
    "acceptance_criteria": [
        "1. Given provider confirmation is delayed, then the transaction should remain PENDING.",
        "2. Given reversal fails, then the case should be available for operations review.",
        "3. Given transfer succeeds, then the customer should receive transaction notification.",
    ],
}]
QUOTE = "the transaction should remain PENDING"


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0
        self.prompts = []

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompts.append(str(prompt))
        return self.payload


def _question(**overrides):
    question = {
        "gap_type": "MODEL_TEST",
        "question": "问题?",
        "source_quote": QUOTE,
        "classification": "BLOCKING_GAP",
        "answered_facts": "",
        "unanswered_facts": "",
        "ac_ref": "",
        "reason": "",
        "fact_key": "F1",
    }
    question.update(overrides)
    return question


def _payload(question):
    return {"requirements": [{"requirement_id": "REQ-001", "testable": False,
                              "questions": [question]}]}


def _gap(question):
    report = validate_model_report(_payload(question), REQS)
    return report["requirements"][0]["gaps"][0], report


class ClassificationRulesTests(unittest.TestCase):
    def test_01_ac_fully_answers_question(self):
        gap, report = _gap(_question(
            classification="ANSWERED_BY_AC",
            answered_facts="AC5 规定延迟确认时保持 PENDING。",
            ac_ref="原文第1条"))
        self.assertEqual(gap["classification"], "ANSWERED_BY_AC")
        self.assertFalse(gap["blocking"])
        self.assertIn("PENDING", gap["ac_text"])
        self.assertEqual(report["counts"]["blocking"], 0)

    def test_02_compound_question_partially_answered(self):
        gap, report = _gap(_question(
            classification="PARTIALLY_ANSWERED",
            question="冲正失败后进入哪个运营队列、显示什么状态、多久必须处理？",
            answered_facts="AC4 规定冲正失败后提供运营复核。",
            unanswered_facts="具体队列、状态和时限未规定。",
            ac_ref="原文第2条",
            blocking=False,
            reason="队列/状态/时限属于实现细节，AC4 已支持客观测试。"))
        self.assertEqual(gap["classification"], "PARTIALLY_ANSWERED")
        self.assertFalse(gap["blocking"])
        self.assertIn("运营复核", gap["answered_facts"])
        self.assertEqual(report["counts"]["blocking"], 0)

    def test_03_semantically_same_but_different_language(self):
        reqs = [{
            "requirement_id": "REQ-CN",
            "description": "冲正失败后，案件应可进入运营复核。",
            "acceptance_criteria": ["1. 冲正失败时，案件应提供给运营人员复核。"],
        }]
        payload = {"requirements": [{"requirement_id": "REQ-CN", "testable": True,
                                     "questions": [{
                                         "gap_type": "MODEL_OPS",
                                         "question": "After a failed reversal, is a human review required?",
                                         "source_quote": "冲正失败时，案件应提供给运营人员复核",
                                         "classification": "ANSWERED_BY_AC",
                                         "answered_facts": "AC 说明失败冲正进入运营复核。",
                                         "ac_ref": "原文第1条",
                                         "reason": "语义等价，允许中英文措辞不同。",
                                         "fact_key": "OPS",
                                     }]}]}
        report = validate_model_report(payload, reqs)
        gap = report["requirements"][0]["gaps"][0]
        self.assertEqual(gap["classification"], "ANSWERED_BY_AC")
        self.assertFalse(gap["blocking"])

    def test_04_only_nonessential_implementation_detail_is_optional(self):
        gap, report = _gap(_question(
            classification="OPTIONAL_RISK_SUGGESTION",
            question="通知应该用 SMS、App Push 还是邮件？",
            answered_facts="AC7 已要求发送通知。",
            unanswered_facts="具体渠道未规定。",
            ac_ref="原文第3条",
            reason="AC 已能测试是否发送通知，渠道属于可选实现细节。"))
        self.assertEqual(gap["classification"], "OPTIONAL_RISK_SUGGESTION")
        self.assertFalse(gap["blocking"])
        self.assertEqual(report["counts"]["blocking"], 0)

    def test_05_truly_missing_objective_basis_is_blocking(self):
        gap, report = _gap(_question(
            classification="BLOCKING_GAP",
            unanswered_facts="延迟多久后必须转为失败，原文完全没有规定。",
            reason="没有时限就无法写出确定 PASS/FAIL 预期结果。"))
        self.assertEqual(gap["classification"], "BLOCKING_GAP")
        self.assertTrue(gap["blocking"])
        self.assertEqual(report["counts"]["blocking"], 1)

    def test_06_bank_knowledge_risk_is_not_blocking(self):
        gap, report = _gap(_question(
            classification="OPTIONAL_RISK_SUGGESTION",
            question="是否需要对通知失败做重试？",
            reason="模拟银行知识提示的可靠性风险；原文 AC 已能测试通知是否发送。",
            fact_key="NOTIFY_RETRY"))
        self.assertFalse(gap["blocking"])
        self.assertEqual(report["counts"]["blocking"], 0)

    def test_07_approved_valid_answer_is_answered(self):
        question = {
            "requirement_id": "REQ-001", "gap_id": "GAP-1",
            "classification": "BLOCKING_GAP",
            "question": "钱包正确金额如何计算？", "source_quote": "correct amount",
            "unanswered_facts": "计算口径", "blocking": True,
        }
        approved = {"by_requirement": {"REQ-001": [{
            "question_id": "GAP-1", "question": question["question"],
            "answer": "不包含手续费和冻结金额", "approved": True,
            "validation": {"status": ANSWERED_VALID, "reason": "具体事实"}}]}}
        result = classify_questions([question], requirements=REQS,
                                    approved_answers=approved,
                                    decision="answered")
        self.assertEqual(result["questions"][0]["status"], QUESTION_ANSWERED)

    def test_08_user_skip_stays_skipped(self):
        question = {"requirement_id": "REQ-001", "gap_id": "GAP-2",
                    "classification": "BLOCKING_GAP", "question": "q",
                    "source_quote": "x", "blocking": True}
        result = classify_questions([question], requirements=REQS,
                                    approved_answers={}, decision="skipped")
        self.assertEqual(result["questions"][0]["status"], QUESTION_SKIPPED)

    def test_09_model_unavailable_or_invalid_structure_is_unverified(self):
        missing = {"requirements": [{"requirement_id": "REQ-001", "testable": True,
                                     "questions": [{"gap_type": "X", "question": "q",
                                                    "source_quote": QUOTE}]}]}
        report = validate_model_report(missing, REQS)
        gap = report["requirements"][0]["gaps"][0]
        self.assertEqual(gap["classification"], "DEFERRED")
        self.assertFalse(gap["blocking"])
        invalid = _gap(_question(classification="ANSWERED_BY_AC",
                                 ac_ref="原文第99条",
                                 answered_facts="x"))
        self.assertEqual(invalid[0]["classification"], "DEFERRED")
        self.assertFalse(invalid[0]["blocking"])
        client = FakeClient({"not": "a report"})
        self.assertEqual(analyze_with_model(REQS, client=client)["counts"]["questions"], 0)

    def test_10_same_fact_different_wording_is_not_duplicated(self):
        first = analyze_with_model(REQS, client=FakeClient(_payload(_question(
            question="延迟确认多久必须保持 PENDING？",
            classification="BLOCKING_GAP",
            unanswered_facts="时限", reason="缺时限", fact_key="TIMEOUT_WINDOW"))))
        second = analyze_with_model(REQS, client=FakeClient(_payload(_question(
            question="确认延迟的时间阈值是多少？",
            classification="BLOCKING_GAP",
            unanswered_facts="阈值", reason="缺阈值", fact_key="TIMEOUT_WINDOW"))))
        merged = merge_reports(first, second)
        self.assertEqual(merged["counts"]["questions"], 1)


class AppDisplayTests(unittest.TestCase):
    def test_11_app_status_and_partial_facts(self):
        question = {
            "requirement_id": "REQ-001", "gap_id": "G3",
            "classification": "PARTIALLY_ANSWERED",
            "answered_facts": "AC4 要求运营复核",
            "unanswered_facts": "队列和时限未规定",
            "ac_ref": "原文第2条",
            "ac_text": "Given reversal fails, then the case should be available for operations review.",
            "classification_reason": "缺失部分仅为呈现细节",
            "blocking": False, "question": "q", "source_quote": "reversal fails",
        }
        result = classify_questions([question], requirements=REQS,
                                    approved_answers={}, decision="answered")
        row = result["questions"][0]
        self.assertEqual(row["status"], QUESTION_PARTIAL)
        self.assertIn("AC4", row["reason"])
        self.assertIn("队列", row["reason"])

    def test_12_optional_and_ac_answered_statuses(self):
        questions = [
            {"requirement_id": "REQ-001", "gap_id": "G4",
             "classification": "OPTIONAL_RISK_SUGGESTION", "question": "渠道?",
             "source_quote": "notification", "reason": "仅实现细节", "blocking": False},
            {"requirement_id": "REQ-001", "gap_id": "G5",
             "classification": "ANSWERED_BY_AC", "question": "需要复核吗?",
             "source_quote": "reversal fails", "ac_ref": "原文第2条",
             "ac_text": "Given reversal fails, then the case should be available for operations review.",
             "answered_facts": "AC 要求运营复核", "blocking": False},
        ]
        result = classify_questions(questions, requirements=REQS,
                                    approved_answers={}, decision="answered")
        statuses = [item["status"] for item in result["questions"]]
        self.assertEqual(statuses, [QUESTION_OPTIONAL, QUESTION_ANSWERED_BY_AC])


if __name__ == "__main__":
    unittest.main(verbosity=2)
