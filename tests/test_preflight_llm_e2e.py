# -*- coding: utf-8 -*-
"""Real Preflight production path with a Fake LLM at the client boundary.

Covers: Python candidates -> Preflight LLM -> validate_model_report ->
classified gaps -> Mandatory/Optional payload -> human answers -> dual
validation -> applied payload.
"""
from __future__ import annotations

import ast
import json
import os
import shutil
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOC = (
    "US-REQ-001: External Transfer\n"
    "As a customer, I want to transfer money to an external bank account.\n"
    "Acceptance Criteria:\n"
    "1. Given the sender has sufficient balance, when they initiate an external "
    "transfer, then the system should create a transfer transaction.\n"
    "2. Given the external provider confirms success, then the transaction should "
    "be marked `SUCCESSFUL`.\n"
    "3. Given the external provider fails the transfer before debit, then wallet "
    "balance should not reduce.\n"
    "4. Given the user is debited and provider later confirms failure, then the "
    "system should reverse the debit.\n"
    "5. Given provider confirmation is delayed, then the transaction should remain "
    "`PENDING`.\n"
    "6. Given a duplicate request is submitted, then the sender should not be "
    "debited twice.\n"
)
DOC_WITH_RULE = DOC.replace(
    "As a customer, I want to transfer money to an external bank account.",
    "As a customer, I want to transfer money to an external bank account. "
    "Duplicate submissions are identified by the Idempotency Key.")


def _question(classification="BLOCKING_GAP", quote="Given a duplicate request is submitted"):
    return {
        "gap_type": "DUPLICATE_REQUEST_IDENTIFICATION_UNDEFINED",
        "question": "系统使用什么正式规则识别重复转账请求？",
        "source_quote": quote,
        "classification": classification,
        "unanswered_facts": "原文未定义重复请求识别机制",
        "reason": "缺少识别机制时该 AC 无法可靠执行与判定。",
    }


class _FakeLLM:
    def __init__(self, response):
        self.response = response
        self.prompt = ""

    def generate_structured(self, prompt, schema):
        self.prompt = prompt
        return self.response


def _preflight(doc_text, response):
    import src.llm.client_factory as factory
    from src.uat_chat import preflight_worker
    tmp = (ROOT / f"__preflight_llm_{uuid.uuid4().hex[:8]}").resolve()
    tmp.mkdir()
    try:
        doc = tmp / "req.md"
        doc.write_text(doc_text, encoding="utf-8")
        fake = _FakeLLM(response)
        original = factory.create_llm_client
        factory.create_llm_client = lambda **kwargs: fake
        try:
            payload = preflight_worker._uat_preflight_gaps(
                doc, backend="direct_api", model="fake-model")
        finally:
            factory.create_llm_client = original
        return payload, fake
    finally:
        shutil.rmtree(tmp, True)


def _model_response(*questions_by_req):
    return {"requirements": [
        {"requirement_id": rid, "questions": list(questions)}
        for rid, questions in questions_by_req]}


class PreflightLlmClassificationTests(unittest.TestCase):
    def test_mandatory_gap_enters_ui_and_blocks(self):
        payload, fake = _preflight(
            DOC, _model_response(("REQ-001", [_question()])))
        self.assertIn("risk_candidates", fake.prompt)
        self.assertIsNotNone(payload)
        self.assertTrue(payload["blocking"])
        qids = [q.get("gap_id") for q in payload["questions"]]
        self.assertTrue(qids)
        self.assertTrue(any(
            "DUPLICATE" in str(q.get("gap_type") or "").upper()
            for q in payload["questions"]))

    def test_existing_rule_produces_no_gap(self):
        payload, _ = _preflight(
            DOC_WITH_RULE, _model_response(("REQ-001", [])))
        self.assertTrue(payload is None or not payload.get("blocking"))

    def test_optional_suggestion_is_non_blocking(self):
        payload, _ = _preflight(
            DOC, _model_response(("REQ-001", [_question(
                classification="OPTIONAL_RISK_SUGGESTION")])))
        self.assertIsNotNone(payload)
        self.assertFalse(payload["blocking"])
        self.assertTrue(payload.get("optional_suggestions"))

    def test_unverifiable_quote_is_dropped(self):
        payload, _ = _preflight(
            DOC, _model_response(("REQ-001", [_question(
                quote="this text is not in the requirement")])))
        self.assertTrue(payload is None or not payload.get("blocking"))

    def test_other_requirement_rule_does_not_mask_current_gap(self):
        # REQ-002 defines an idempotency key; REQ-001 still lacks one.
        doc = DOC + (
            "US-REQ-002: Duplicate Safe Transfer\n"
            "Idempotency Key identifies duplicate submissions.\n"
            "Acceptance Criteria:\n"
            "1. Given a duplicate request is submitted, then the sender should not "
            "be debited twice.\n")
        payload, fake = _preflight(
            DOC + doc, _model_response(("REQ-001", [_question()])))
        self.assertIn("risk_candidates", fake.prompt)
        self.assertIsNotNone(payload)
        self.assertTrue(payload["blocking"])


class _FakeApplyST:
    def __init__(self, state):
        self.session_state = state
        self.notices = []

    def __getattr__(self, name):
        def _record(text):
            self.notices.append((name, str(text)))
        return _record


def _load_apply():
    source = (ROOT / "app.py").read_text(encoding="utf-8-sig")
    tree = ast.parse(source)
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef)
                and n.name == "_uat_apply_preflight_answers")
    return source, tree, node


class HumanAnswerValidationTests(unittest.TestCase):
    def _apply(self, verdict, answer):
        import src.llm.client_factory as factory
        import bank_uat.clarifications as clarifications
        source, tree, node = _load_apply()
        ns = {"PROJECT_ROOT": ROOT, "json": json, "Path": Path,
              "st": _FakeApplyST({
                  "ui_language": "中文",
                  "uat_preflight_questions": {
                      "questions": [{"gap_id": "GAP-DUP",
                                     "requirement_id": "REQ-001",
                                     "question": "识别重复请求的正式规则？",
                                     "source_quote": "",
                                     "origin": "MANDATORY_GAP"}],
                      "optional_suggestions": [],
                      "requirements": [{"requirement_id": "REQ-001",
                                        "description": "d",
                                        "acceptance_criteria": []}],
                  },
                  "_uat_clarifications_doc_sha": "sha",
                  "_uat_clarifications_doc_name": "req.md",
              })}
        ns.update({name: getattr(clarifications, name)
                   for name in ("ANSWERED_VALID", "validate_answers",
                                "build_validated_clarification_payload")
                   if hasattr(clarifications, name)})
        ns["_uat_write_preflight_record"] = lambda *a, **k: None
        ns["_uat_clarification_text"] = lambda zh, en: zh
        fake = _FakeLLM({"results": [{"question_id": "GAP-DUP",
                                      "status": verdict,
                                      "reason": "test",
                                      "business_fact": "fact"}]})
        original = factory.create_llm_client
        factory.create_llm_client = lambda **kwargs: fake
        try:
            exec(compile(ast.fix_missing_locations(
                ast.Module(body=[node], type_ignores=[])), str(ROOT / "app.py"),
                "exec"), ns)
            return ns["_uat_apply_preflight_answers"]({"GAP-DUP": answer})
        finally:
            factory.create_llm_client = original

    def test_invalid_mandatory_answer_is_rejected(self):
        self.assertFalse(self._apply("ANSWER_INSUFFICIENT", "maybe"))

    def test_valid_mandatory_answer_is_applied(self):
        self.assertTrue(self._apply(
            "ANSWERED_VALID", "Duplicate requests are identified by Request ID."))


if __name__ == "__main__":
    unittest.main(verbosity=2)
