# -*- coding: utf-8 -*-
"""Offline tests for human-answer relevance/sufficiency validation.

No model/API call: a scripted fake client plays the model.  Six different
business domains are used so the gate cannot rely on transfer-specific words.
"""
from __future__ import annotations

import json
import unittest

from bank_uat.clarifications import (
    ANSWERED_VALID, ANSWER_INSUFFICIENT, ANSWER_IRRELEVANT, DEFERRED, SKIPPED,
    build_validated_clarification_payload, classify_questions,
    filter_clarifications, validate_answers,
)


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0
        self.prompts = []

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompts.append(str(prompt))
        if isinstance(self.payload, Exception):
            raise self.payload
        return self.payload


def _requirements():
    return [
        {"requirement_id": "INS-001",
         "description": "保险理赔报案：客户发生保险事故后通过 App 报案并上传材料。",
         "acceptance_criteria": ["1. 报案成功后生成理赔案件号。"]},
        {"requirement_id": "CARD-002",
         "description": "信用卡消费限额：按日累计控制客户消费金额。",
         "acceptance_criteria": ["1. 超限交易应被拒绝。"]},
        {"requirement_id": "KYC-003",
         "description": "开户地址证明：客户需提交可核验的住址证明文件。",
         "acceptance_criteria": ["1. 证明文件需在有效期内。"]},
        {"requirement_id": "FX-004",
         "description": "外汇锁汇：客户可锁定汇率并在有效期内完成交易。",
         "acceptance_criteria": ["1. 锁汇过期后需重新询价。"]},
        {"requirement_id": "LOAN-005",
         "description": "贷款提前还款：客户提前还款需支付违约金。",
         "acceptance_criteria": ["1. 违约金按剩余本金比例计算。"]},
        {"requirement_id": "CLAIM-006",
         "description": "争议交易拒付：持卡人可对争议交易发起拒付。",
         "acceptance_criteria": ["1. 拒付需在交易后 120 天内发起。"]},
    ]


def _question(qid, rid, question, quote, answer):
    return {"gap_id": qid, "requirement_id": rid, "question": question,
            "source_quote": quote, "answer": answer}


def _report(*rows):
    return {"results": [dict(question_id=qid, status=status, reason=reason,
                             business_fact=fact)
                        for qid, status, reason, fact in rows]}


VALID_INSURANCE = _question(
    "Q-INS", "INS-001", "理赔报案的时限、渠道和必须材料是什么？",
    "客户发生保险事故后通过 App 报案",
    "事故发生后 48 小时内通过 App 报案，需上传身份证、事故证明和医疗发票；"
    "材料不全时 5 个工作日内补交。")
INSUFFICIENT_CARD = _question(
    "Q-CARD", "CARD-002", "每日累计限额是多少，按消费还是取现累计？",
    "按日累计控制客户消费金额",
    "有限额的，具体可以问运营同事。")
IRRELEVANT_KYC = _question(
    "Q-KYC", "KYC-003", "地址证明接受哪些文件，有效期多久？",
    "客户需提交可核验的住址证明文件",
    "你是小猪")
MIXED_FX = _question(
    "Q-FX", "FX-004", "锁汇有效期多久，过期后如何处理？",
    "客户可锁定汇率并在有效期内完成交易",
    "Rate lock is valid for 30 minutes. 过期后需重新询价，并由主管复核后方可再次锁汇。")
SKIP_LOAN = _question(
    "Q-LOAN", "LOAN-005", "提前还款违约金如何计算？",
    "客户提前还款需支付违约金",
    "按剩余本金的 2% 收取")     # user later clicks "skip"
INVALID_CLAIM = _question(
    "Q-CLAIM", "CLAIM-006", "拒付发起期限和所需证据是什么？",
    "持卡人可对争议交易发起拒付",
    "交易后 120 天内可发起，需提供交易凭证和书面说明。")


class AnswerValidationTests(unittest.TestCase):
    def test_01_valid_answer_insurance(self):
        client = FakeClient(_report(("Q-INS", ANSWERED_VALID,
                                     "给出 48 小时时限、渠道和材料", "48 小时内 App 报案")))
        result = validate_answers([VALID_INSURANCE], _requirements(), client=client)
        self.assertEqual(result["status"], "COMPLETED")
        row = result["items"][0]
        self.assertEqual(row["status"], ANSWERED_VALID)
        payload = build_validated_clarification_payload(
            result, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        self.assertIn("INS-001", payload["by_requirement"])
        accepted, report = filter_clarifications(payload, input_sha256="sha",
                                                 requirement_ids=["INS-001"])
        self.assertEqual(report["accepted"], 1)
        self.assertIn("48 小时", accepted["INS-001"][0]["answer"])

    def test_02_insufficient_answer_card(self):
        client = FakeClient(_report(("Q-CARD", ANSWER_INSUFFICIENT,
                                     "只说有限额，未给具体额度与累计口径", "")))
        result = validate_answers([INSUFFICIENT_CARD], _requirements(), client=client)
        payload = build_validated_clarification_payload(
            result, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        self.assertEqual(payload["by_requirement"], {})
        self.assertEqual(payload["answers_audit"][0]["status"], ANSWER_INSUFFICIENT)
        accepted, report = filter_clarifications(payload, input_sha256="sha",
                                                 requirement_ids=["CARD-002"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["accepted"], 0)
        self.assertEqual(payload["answers_audit"][0]["status"], ANSWER_INSUFFICIENT)

    def test_03_irrelevant_answer_kyc(self):
        client = FakeClient(_report(("Q-KYC", ANSWER_IRRELEVANT,
                                     "与地址证明问题无关", "")))
        result = validate_answers([IRRELEVANT_KYC], _requirements(), client=client)
        payload = build_validated_clarification_payload(
            result, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        self.assertEqual(payload["by_requirement"], {})
        self.assertFalse(payload["approved"])
        self.assertTrue(payload["user_confirmed"])       # click ≠ business approval
        accepted, report = filter_clarifications(payload, input_sha256="sha",
                                                 requirement_ids=["KYC-003"])
        self.assertEqual(accepted, {})
        # The irrelevant answer is preserved in the audit record.
        self.assertEqual(payload["answers_audit"][0]["answer"], "你是小猪")
        self.assertNotIn("你是小猪", json.dumps(accepted, ensure_ascii=False))

    def test_04_mixed_chinese_english_answer_fx(self):
        client = FakeClient(_report(("Q-FX", ANSWERED_VALID,
                                     "中英文混合但给出 30 分钟和过期重询", "30 minutes")))
        result = validate_answers([MIXED_FX], _requirements(), client=client)
        payload = build_validated_clarification_payload(
            result, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        accepted, _ = filter_clarifications(payload, input_sha256="sha",
                                            requirement_ids=["FX-004"])
        self.assertIn("Rate lock is valid for 30 minutes", accepted["FX-004"][0]["answer"])

    def test_05_user_skip_never_reaches_requirement(self):
        # Skip path: no model call and no accepted answers.
        client = FakeClient(_report(("Q-LOAN", ANSWERED_VALID, "unused", "")))
        empty = validate_answers([], _requirements(), client=client)
        self.assertEqual(empty["items"], [])
        self.assertEqual(client.calls, 0)
        payload = build_validated_clarification_payload(
            empty, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        accepted, _ = filter_clarifications(payload, input_sha256="sha",
                                            requirement_ids=["LOAN-005"])
        self.assertEqual(accepted, {})
        # A payload that explicitly marks the answer SKIPPED is rejected too.
        skipped = dict(payload)
        skipped["by_requirement"] = {"LOAN-005": [{
            "question": SKIP_LOAN["question"], "answer": SKIP_LOAN["answer"],
            "approved": False,
            "validation": {"status": SKIPPED, "reason": "用户主动跳过"}}]}
        accepted, report = filter_clarifications(skipped, input_sha256="sha",
                                                 requirement_ids=["LOAN-005"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected"], 1)

    def test_06_model_unavailable_or_invalid_structure(self):
        unavailable = validate_answers([INVALID_CLAIM], _requirements(), client=None)
        self.assertEqual(unavailable["status"], "UNAVAILABLE")
        self.assertEqual(unavailable["items"][0]["status"], DEFERRED)
        payload = build_validated_clarification_payload(
            unavailable, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        self.assertEqual(payload["by_requirement"], {})
        accepted, _ = filter_clarifications(payload, input_sha256="sha",
                                            requirement_ids=["CLAIM-006"])
        self.assertEqual(accepted, {})

        broken = validate_answers([INVALID_CLAIM], _requirements(),
                                  client=FakeClient({"results": "not-a-list"}))
        self.assertEqual(broken["status"], "INVALID_STRUCTURE")
        self.assertEqual(broken["items"][0]["status"], DEFERRED)
        raised = validate_answers([INVALID_CLAIM], _requirements(),
                                  client=FakeClient(RuntimeError("timeout")))
        self.assertEqual(raised["status"], "UNAVAILABLE")
        self.assertIn("timeout", raised["model_error"])

    def test_07_one_batch_call_and_prompt_contains_requirement_context(self):
        client = FakeClient(_report(
            ("Q-INS", ANSWERED_VALID, "ok", "fact"),
            ("Q-CARD", ANSWER_INSUFFICIENT, "not enough", ""),
            ("Q-KYC", ANSWER_IRRELEVANT, "irrelevant", ""),
            ("Q-FX", ANSWERED_VALID, "ok", "fact")))
        result = validate_answers(
            [VALID_INSURANCE, INSUFFICIENT_CARD, IRRELEVANT_KYC, MIXED_FX],
            _requirements(), client=client)
        self.assertEqual(client.calls, 1)       # one batch, not per answer
        self.assertEqual(len(result["items"]), 4)
        prompt = client.prompts[0]
        self.assertIn("保险理赔报案", prompt)
        self.assertIn("你是小猪", prompt)
        self.assertIn("ANSWER_IRRELEVANT", prompt)

    def test_08_only_valid_answers_reach_generation_context(self):
        client = FakeClient(_report(
            ("Q-INS", ANSWERED_VALID, "ok", "fact"),
            ("Q-CARD", ANSWER_INSUFFICIENT, "not enough", ""),
            ("Q-KYC", ANSWER_IRRELEVANT, "irrelevant", ""),
            ("Q-FX", ANSWERED_VALID, "ok", "fact")))
        result = validate_answers(
            [VALID_INSURANCE, INSUFFICIENT_CARD, IRRELEVANT_KYC, MIXED_FX],
            _requirements(), client=client)
        payload = build_validated_clarification_payload(
            result, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        accepted, report = filter_clarifications(
            payload, input_sha256="sha",
            requirement_ids=["INS-001", "CARD-002", "KYC-003", "FX-004"])
        self.assertEqual(report["accepted"], 2)
        self.assertEqual(set(accepted), {"INS-001", "FX-004"})
        # Same merge shape as ai_main: only accepted answers become text.
        merged = "\n".join("- " + answer["answer"]
                           for answers in accepted.values() for answer in answers)
        self.assertIn("48 小时", merged)
        self.assertIn("Rate lock is valid", merged)
        self.assertNotIn("你是小猪", merged)
        self.assertNotIn("问运营", merged)
        self.assertEqual(payload["validation"]["counts"][ANSWER_INSUFFICIENT], 1)
        self.assertEqual(payload["validation"]["counts"][ANSWER_IRRELEVANT], 1)

    def test_09_legacy_unvalidated_payload_is_rejected_and_marked(self):
        legacy = {"input_sha256": "sha", "approved": True,
                  "by_requirement": {"KYC-003": [
                      {"question": "地址证明接受哪些文件？", "answer": "你是小猪",
                       "source_quote": "住址证明文件", "approved": True}]}}
        accepted, report = filter_clarifications(
            legacy, input_sha256="sha", requirement_ids=["KYC-003"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected_by_status"]["NOT_VALIDATED_LEGACY"], 1)

    def test_10_invalid_answer_display_is_pending_not_answered(self):
        client = FakeClient(_report(("Q-KYC", ANSWER_IRRELEVANT, "无关", "")))
        result = validate_answers([IRRELEVANT_KYC], _requirements(), client=client)
        payload = build_validated_clarification_payload(
            result, input_sha256="sha", input_file_name="doc",
            backend="direct_api", model="fake")
        # The archived preflight record carries the status next to the question.
        questions = [{"requirement_id": "KYC-003",
                      "gap_type": "GAP", "question": IRRELEVANT_KYC["question"],
                      "source_quote": IRRELEVANT_KYC["source_quote"],
                      "answer": "你是小猪",
                      "validation_status": ANSWER_IRRELEVANT,
                      "validation_reason": "与地址证明问题无关"}]
        classified = classify_questions(questions, requirements=_requirements(),
                                        approved_answers=payload,
                                        decision="answered")
        self.assertEqual(classified["questions"][0]["status"], "PENDING")
        self.assertIn("未通过业务相关性校验", classified["questions"][0]["reason"])
        self.assertEqual(classified["questions"][0]["answer"], "你是小猪")

    def test_11_app_wires_validation_before_any_write(self):
        from pathlib import Path
        app = Path(__file__).resolve().parents[1] / "app.py"
        source = app.read_text(encoding="utf-8-sig")
        start = source.index("def _uat_apply_preflight_answers(")
        end = source.index("\ndef _uat_write_preflight_record(", start)
        block = source[start:end]
        self.assertLess(block.index("validate_answers("),
                        block.index("build_validated_clarification_payload("))
        self.assertLess(block.index("build_validated_clarification_payload("),
                        block.index("target.write_text("))
        self.assertIn("if validation.get('status') != 'COMPLETED':", block)
        self.assertIn("ANSWERED_VALID", block)
        # The panel may only schedule generation when the gate returned True.
        panel = source[source.index("def _uat_render_preflight_panel("):]
        panel = panel[:panel.index("\ndef _uat_launch_nonblocking_generation(")]
        self.assertIn("if _uat_apply_preflight_answers(answered):", panel)

    def test_12_real_run_071628_legacy_answer_is_not_applied(self):
        from pathlib import Path
        run = (Path(__file__).resolve().parents[1] / "data" / "output" / "runs"
               / "20261109_071628" / "bank_v1" / "clarifications_applied.json")
        if not run.is_file():
            self.skipTest("historical Run fixture not present")
        payload = json.loads(run.read_text(encoding="utf-8"))
        accepted, report = filter_clarifications(
            payload, input_sha256=payload.get("input_sha256", ""),
            requirement_ids=["REQ-001", "REQ-002"])
        self.assertEqual(accepted, {})
        self.assertEqual(report["rejected_by_status"]["NOT_VALIDATED_LEGACY"], 1)



if __name__ == "__main__":
    unittest.main(verbosity=2)
