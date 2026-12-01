# -*- coding: utf-8 -*-
"""Offline tests for the new Gap Analyzer / Clarifications / Issue Controller.

Covers the Prompt's E1–E6 (business authority) and F1–F9 (issue routing) paths.
No network, no real model: investigators/repairers are injected fakes.
"""
from __future__ import annotations

import json
import shutil
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.clarifications import ClarificationStore  # noqa: E402
from bank_uat.gap_analyzer import (  # noqa: E402
    analyze_requirement, analyze_requirements, analyze_with_model, merge_reports,
)
from bank_uat.issue_controller import (  # noqa: E402
    ACTION_HUMAN, ACTION_PYTHON, ACTION_REACT, ACTION_TECH, GlobalIssueController,
)
from bank_uat.validation import validate_cases  # noqa: E402


def _tmpdir() -> Path:
    folder = ROOT / (".uat_gap_" + uuid.uuid4().hex[:8])
    folder.mkdir(parents=True, exist_ok=True)
    return folder


class GapAnalyzerTests(unittest.TestCase):
    def test_01_complete_requirement_asks_nothing_blocking(self):
        report = analyze_requirement({
            "requirement_id": "REQ-001",
            "description": ("Given the customer submits a transfer, the system must reject it "
                            "when the amount is below 50 元, and the status must remain FAILED "
                            "if the provider errors or times out."),
            "acceptance_criteria": ["1. Below 50 元 the transfer is rejected."],
        })
        self.assertTrue(report["testable"])
        self.assertFalse([g for g in report["gaps"] if g["blocking"]])

    def test_02_no_observable_outcome_is_blocking(self):
        report = analyze_requirement({
            "requirement_id": "REQ-002",
            "description": "系统要合理处理转账。",
        })
        types = [g["gap_type"] for g in report["gaps"]]
        self.assertIn("NO_OBSERVABLE_OUTCOME", types)
        self.assertFalse(report["testable"])
        self.assertEqual(report["status"], "NEEDS_CLARIFICATION")

    def test_03_question_carries_verbatim_source_quote(self):
        text = "系统要合理处理转账。客户发起后，必须给出提示。"
        report = analyze_requirement({"requirement_id": "REQ-003", "description": text})
        for gap in report["gaps"]:
            if gap["source_quote"]:
                self.assertIn(gap["source_quote"], text)

    def test_04_limit_without_value_is_blocking(self):
        report = analyze_requirement({
            "requirement_id": "REQ-004",
            "description": "Given the customer transfers, the system must reject an amount "
                           "below the minimum and show an error.",
        })
        self.assertIn("NO_BOUNDARY_VALUE", [g["gap_type"] for g in report["gaps"]])

    def test_05_conflicting_clauses_need_resolution(self):
        report = analyze_requirement({
            "requirement_id": "REQ-005",
            "description": ("Given a transfer request, the system must not allow duplicate "
                            "submissions. Given a transfer request, duplicate submissions "
                            "are allowed within 10 分钟."),
        })
        self.assertIn("CONFLICT_NEEDS_RESOLUTION",
                      [g["gap_type"] for g in report["gaps"]])

    def test_06_questions_never_contain_invented_answers(self):
        report = analyze_requirement({"requirement_id": "REQ-006",
                                      "description": "系统要合理处理转账。"})
        for gap in report["gaps"]:
            self.assertNotIn("24 小时", gap["question"])
            self.assertNotIn("默认值", gap["question"])

    def test_07_max_three_questions_per_requirement(self):
        report = analyze_requirement({"requirement_id": "REQ-007", "description": "转账。"})
        self.assertLessEqual(len(report["gaps"]), 3)

    def test_08_one_unclear_requirement_does_not_block_others(self):
        report = analyze_requirements({"requirements": [
            {"requirement_id": "REQ-008", "description": "要合理处理。"},
            {"requirement_id": "REQ-009",
             "description": ("Given the customer submits, the system must return SUCCESS "
                             "within 3 秒, and must reject invalid input with an error.")},
        ]})
        verdicts = {r["requirement_id"]: r["testable"] for r in report["requirements"]}
        self.assertFalse(verdicts["REQ-008"])
        self.assertTrue(verdicts["REQ-009"])
        self.assertEqual(report["counts"]["requirements"], 2)


class ClarificationTests(unittest.TestCase):
    def setUp(self):
        self.folder = _tmpdir()
        self.addCleanup(shutil.rmtree, str(self.folder), True)
        self.store = ClarificationStore(self.folder, "RUN-1")
        self.report = analyze_requirements({"requirements": [
            {"requirement_id": "REQ-001", "description": "系统要合理处理转账。"},
        ]})

    def test_10_answers_are_stored_verbatim(self):
        self.store.register_questions(self.report)
        qid = self.store.pending()[0]["question_id"]
        answer = "  失败时保持 PENDING，\n且不扣款。  "
        self.store.answer(qid, answer)
        stored = [i for i in self.store.load()["items"] if i["question_id"] == qid][0]
        self.assertEqual(stored["answer"], answer)   # exact, not trimmed

    def test_11_only_confirmed_answers_reach_generation(self):
        self.store.register_questions(self.report)
        qid = self.store.pending()[0]["question_id"]
        self.store.answer(qid, "必须拒绝", confirmed=False)
        self.assertEqual(self.store.approved_for_generation(), {})
        self.store.answer(qid, "必须拒绝", confirmed=True)
        context = self.store.generation_context()
        self.assertIn("REQ-001", context["by_requirement"])
        self.assertFalse(context["source_requirement_modified"])

    def test_12_unanswered_expires_after_five_minutes(self):
        self.store.register_questions(self.report)
        qid = self.store.pending()[0]["question_id"]
        data = self.store.load()
        for item in data["items"]:
            if item["question_id"] == qid:
                item["asked_at"] = (datetime.now(timezone.utc)
                                    - timedelta(seconds=301)).isoformat()
        self.store.save(data)
        self.store.expire_unanswered()
        stored = [i for i in self.store.load()["items"] if i["question_id"] == qid][0]
        self.assertEqual(stored["status"], "NEEDS_CLARIFICATION")
        self.assertEqual(stored["answer"], "")

    def test_13_answer_conflicting_with_source_is_flagged(self):
        self.store.register_questions(self.report)
        qid = self.store.pending()[0]["question_id"]
        self.store.answer(qid, "允许重复提交")
        self.store.mark_conflicts({"REQ-001": "重复提交不得允许。"})
        stored = [i for i in self.store.load()["items"] if i["question_id"] == qid][0]
        self.assertEqual(stored["status"], "CONFLICT_NEEDS_RESOLUTION")
        self.assertEqual(self.store.load()["conflicts"][0]["resolution"],
                         "NEEDS_HUMAN_DECISION")

    def test_14_numeric_contradiction_is_a_conflict(self):
        self.store.register_questions({"requirements": [{
            "requirement_id": "REQ-001", "gaps": [{
                "gap_id": "GAP-X", "requirement_id": "REQ-001",
                "gap_type": "NO_BOUNDARY_VALUE", "question": "数值?", "severity": "blocking",
                "blocking": True, "source_quote": ""}]}]})
        self.store.answer("GAP-X", "最低 500 元")
        self.store.mark_conflicts({"REQ-001": "最低转账金额 600 元。"})
        self.assertEqual(self.store.load()["items"][0]["status"], "CONFLICT_NEEDS_RESOLUTION")

    def test_15_original_requirement_file_is_never_written(self):
        path = self.folder / "Requirements_Base.json"
        path.write_text('{"requirements": []}', encoding="utf-8")
        before = path.read_text(encoding="utf-8")
        self.store.register_questions(self.report)
        self.store.answer(self.store.pending()[0]["question_id"], "x")
        self.assertEqual(path.read_text(encoding="utf-8"), before)


class IssueControllerTests(unittest.TestCase):
    def setUp(self):
        self.folder = _tmpdir()
        self.addCleanup(shutil.rmtree, str(self.folder), True)
        self.controller = GlobalIssueController(self.folder, "RUN-1", max_model_calls=4)

    def test_20_routing_table(self):
        self.assertEqual(self.controller.route("JSON_FORMAT"), ACTION_PYTHON)
        self.assertEqual(self.controller.route("DUPLICATE_ID"), ACTION_PYTHON)
        self.assertEqual(self.controller.route("TIMEOUT"), ACTION_TECH)
        self.assertEqual(self.controller.route("MISSING_BUSINESS_FACT"), ACTION_HUMAN)
        self.assertEqual(self.controller.route("AC_MISMATCH"), ACTION_REACT)
        self.assertEqual(self.controller.route("SOMETHING_NEW"), ACTION_HUMAN)

    def test_21_format_issue_never_calls_a_model(self):
        issue = self.controller.submit(stage="generator", issue_type="JSON_FORMAT",
                                       target_id="batch-1")
        done = self.controller.handle(issue)
        self.assertEqual(done["status"], "FIXED_BY_PYTHON")
        self.assertEqual(self.controller.load()["budget"]["used_model_calls"], 0)

    def test_22_timeout_is_technical_retry_not_react(self):
        issue = self.controller.submit(stage="generator", issue_type="TIMEOUT",
                                       target_id="deepseek")
        done = self.controller.handle(issue)
        self.assertEqual(done["status"], "TECH_RETRY_DELEGATED")
        self.assertEqual(self.controller.load()["budget"]["used_model_calls"], 0)

    def test_23_missing_fact_goes_to_human(self):
        issue = self.controller.submit(stage="validator", issue_type="MISSING_BUSINESS_FACT",
                                       requirement_id="REQ-001")
        done = self.controller.handle(issue)
        self.assertEqual(done["status"], "NEEDS_HUMAN")
        self.assertEqual(self.controller.load()["budget"]["used_model_calls"], 0)

    def test_24_semantic_issue_uses_shared_investigator_once(self):
        calls = []

        def investigator(issue):
            calls.append(issue["issue_id"])
            return {"summary": "AC5 tested, AC3 not tested"}

        issue = self.controller.submit(stage="validator", issue_type="AC_MISMATCH",
                                       target_id="AI-TC-001", requirement_id="REQ-001")
        done = self.controller.handle(issue, investigator=investigator)
        self.assertEqual(len(calls), 1)
        self.assertEqual(done["attempt_count"], 1)
        self.assertEqual(done["status"], "OPEN")   # no repairer supplied
        self.assertEqual(self.controller.load()["budget"]["used_model_calls"], 1)

    def test_25_two_round_cap_then_exhausted(self):
        issue = self.controller.submit(stage="validator", issue_type="AC_MISMATCH",
                                       target_id="AI-TC-001")
        for _ in range(2):
            issue = self.controller.handle(
                issue, investigator=lambda i: {"summary": "no conclusion"})
        self.assertEqual(issue["attempt_count"], 2)
        issue = self.controller.handle(issue, investigator=lambda i: {"summary": "again"})
        self.assertEqual(issue["status"], "EXHAUSTED")
        self.assertEqual(self.controller.load()["budget"]["used_model_calls"], 2)

    def test_26_budget_exhaustion_stops_model_calls(self):
        controller = GlobalIssueController(self.folder, "RUN-2", max_model_calls=1)
        first = controller.submit(stage="v", issue_type="AC_MISMATCH", target_id="A")
        controller.handle(first, investigator=lambda i: {"summary": "x"})
        second = controller.submit(stage="v", issue_type="AC_COVERAGE_GAP", target_id="B")
        done = controller.handle(second, investigator=lambda i: {"summary": "y"})
        self.assertEqual(done["status"], "EXHAUSTED_BUDGET")
        self.assertEqual(controller.load()["budget"]["used_model_calls"], 1)

    def test_27_same_root_cause_is_merged_not_duplicated(self):
        a = self.controller.submit(stage="validator", issue_type="AC_MISMATCH",
                                   target_id="AI-TC-001")
        b = self.controller.submit(stage="validator", issue_type="AC_MISMATCH",
                                   target_id="AI-TC-001", evidence="second report")
        self.assertEqual(a["issue_id"], b["issue_id"])
        self.assertEqual(len(self.controller.load()["issues"]), 1)
        self.assertGreaterEqual(b["merged_reports"], 2)

    def test_28_attempts_survive_restart(self):
        issue = self.controller.submit(stage="v", issue_type="AC_MISMATCH", target_id="A")
        self.controller.handle(issue, investigator=lambda i: {"summary": "x"})
        reloaded = GlobalIssueController(self.folder, "RUN-1", max_model_calls=4)
        self.assertEqual(reloaded.get(issue["issue_id"])["attempt_count"], 1)
        self.assertEqual(reloaded.load()["budget"]["used_model_calls"], 1)

    def test_29_local_repair_does_not_touch_original_files(self):
        (self.folder / "UAT_Final.xlsx").write_bytes(b"PK\x03\x04original")
        issue = self.controller.submit(stage="v", issue_type="AC_MISMATCH", target_id="A")
        done = self.controller.handle(
            issue,
            investigator=lambda i: {"summary": "AC3 unrelated"},
            repairer=lambda i, e: "removed candidate AC3 from the Run sidecar")
        self.assertEqual(done["status"], "REPAIRED_PENDING_REVIEW")
        self.assertEqual((self.folder / "UAT_Final.xlsx").read_bytes(), b"PK\x03\x04original")

    def test_30_status_report_is_honest_about_token_limits(self):
        report = self.controller.status()
        self.assertIn("Token 硬停止无法由本模块保证", report["note"])
        self.assertEqual(report["budget"]["used_model_calls"], 0)


class BusinessAuthorityTests(unittest.TestCase):
    """E1–E3: the uploaded requirement decides; BANK mock data never fails a case."""

    def _requirements(self, text):
        return [{"requirement_id": "REQ-001", "source_text": text}]

    def _case(self, amount, expected):
        return {"test_cases": [{
            "test_case_id": "AI-TC-001", "requirement_id": "REQ-001",
            "scenario": "transfer", "preconditions": "ok",
            "test_data": json.dumps({"金额": amount}, ensure_ascii=False),
            "test_steps": "1. submit", "expected_result": expected,
        }]}

    def test_E1_requirement_value_wins_over_mock_catalogue(self):
        report = validate_cases(self._requirements("最低转账金额为 600 元。"),
                                self._case("600", "交易成功"))
        self.assertEqual(report["counts"]["FAIL"], 0)

    def test_E2_explicit_hard_rule_violated_is_fail(self):
        report = validate_cases(self._requirements("单笔转账不得低于 50 元。"),
                                self._case("30", "交易成功"))
        self.assertEqual(report["counts"]["FAIL"], 1)
        self.assertEqual(report["case_results"][0]["violations"][0]["code"],
                         "BELOW_EXPLICIT_MIN_MARKED_SUCCESS")

    def test_E3_negative_case_is_not_failed_for_out_of_range_input(self):
        report = validate_cases(self._requirements("单笔转账不得低于 50 元，低于 50 元时必须拒绝。"),
                                self._case("30", "系统拒绝该笔转账，并显示失败状态"))
        self.assertEqual(report["counts"]["FAIL"], 0)


class ModelGapTests(unittest.TestCase):
    """轻量模型复核：只提问、必须引原文、可降级。"""

    REQS = [{"requirement_id": "REQ-001",
             "description": "Given the customer transfers, the system must mark it SUCCESSFUL.",
             "acceptance_criteria": []}]

    class FakeClient:
        def __init__(self, payload):
            self.payload = payload
            self.calls = 0

        def generate_structured(self, prompt, schema):
            self.calls += 1
            return self.payload

    def test_40_one_call_and_kept_question(self):
        client = self.FakeClient({"requirements": [{
            "requirement_id": "REQ-001", "testable": False,
            "questions": [{"gap_type": "MISSING_TIMEOUT",
                           "question": "超时后状态如何处理？",
                           "source_quote": "the system must mark it SUCCESSFUL",
                           "classification": "BLOCKING_GAP",
                           "unanswered_facts": "超时后的最终状态",
                           "reason": "AC 没有规定超时后状态，无法写客观预期结果。",
                           "blocking": True}]}]})
        report = analyze_with_model(self.REQS, client=client)
        self.assertEqual(client.calls, 1, "语义复核只允许一次模型调用")
        self.assertEqual(report["counts"]["questions"], 1)
        self.assertEqual(report["counts"]["blocking"], 1)

    def test_41_fabricated_quote_is_dropped(self):
        client = self.FakeClient({"requirements": [{
            "requirement_id": "REQ-001", "testable": True,
            "questions": [{"gap_type": "X", "question": "编造的问题",
                           "source_quote": "24 小时内退款", "blocking": True}]}]})
        report = analyze_with_model(self.REQS, client=client)
        self.assertEqual(report["counts"]["questions"], 0)

    def test_42_merge_keeps_both_layers_without_duplicates(self):
        python_report = analyze_requirements({"requirements": self.REQS})
        model_report = analyze_with_model(self.REQS, client=self.FakeClient({
            "requirements": [{"requirement_id": "REQ-001", "testable": False,
                              "questions": [{"gap_type": "MISSING_TIMEOUT",
                                             "question": "超时后状态如何处理？",
                                             "source_quote": "the system must mark it SUCCESSFUL",
                                             "classification": "BLOCKING_GAP",
                                             "unanswered_facts": "超时后的最终状态",
                                             "reason": "AC 没有规定超时后状态，无法写客观预期结果。",
                                             "blocking": True}]}]}))
        merged = merge_reports(python_report, model_report)
        again = merge_reports(python_report, model_report)
        self.assertEqual(merged["counts"]["questions"], again["counts"]["questions"],
                         "同样输入重复合并不应增加问题")
        self.assertGreaterEqual(merged["counts"]["questions"], 2)

    def test_43_preflight_degrades_when_model_unavailable(self):
        source = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn("analyze_with_model", source)
        self.assertIn("model_error", source)
        self.assertIn("backend=selected_backend, model=selected_generation_model", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
