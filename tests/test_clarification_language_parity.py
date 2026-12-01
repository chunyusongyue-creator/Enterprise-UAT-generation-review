# -*- coding: utf-8 -*-
"""Requirement Clarification UI: Chinese / English system text consistency.

Real Streamlit (AppTest) renders the real ``_uat_render_preflight_panel`` with a
fixed clarification payload. Section headers and the optional-item checkbox follow
``ui_language``; business IDs/questions (payload data) stay byte-identical.
"""
from __future__ import annotations

import ast
import unittest
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)

PAYLOAD = {
    "requirements": [{"requirement_id": "REQ-001", "description": "d",
                      "acceptance_criteria": []}],
    "questions": [{
        "gap_id": "GAP-1", "requirement_id": "REQ-001",
        "gap_type": "MODEL_MISSING_TRANSACTION_STATUS",
        "question": "What exact transaction status should the customer see?",
        "source_quote": "", "blocking": True,
    }],
    "optional_suggestions": [{
        "gap_id": "OPT-1", "requirement_id": "REQ-001",
        "gap_type": "NOTIFICATION_CHANNEL_UNDEFINED",
        "question": "Which notification channel is used?",
        "source_quote": "", "blocking": False,
        "classification_reason": "optional banking risk hint",
        "unanswered_facts": "notification channel",
    }],
    "all_questions": [],
    "blocking": True,
}
PAYLOAD["all_questions"] = PAYLOAD["questions"] + PAYLOAD["optional_suggestions"]


def _extract(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


def _load_clarification_text(language):
    node = _extract("_uat_clarification_text")
    ns = {"st": _FakeState(language)}
    exec(compile(ast.fix_missing_locations(
        ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
    return ns["_uat_clarification_text"]


class _FakeState:
    def __init__(self, language):
        self.session_state = {"ui_language": language}


class ClarificationTextTests(unittest.TestCase):
    def test_chinese_text(self):
        fn = _load_clarification_text("中文")
        self.assertEqual(fn("中文文案", "English text"), "中文文案")

    def test_english_text(self):
        fn = _load_clarification_text("English")
        self.assertEqual(fn("中文文案", "English text"), "English text")


class ClarificationRenderLanguageTests(unittest.TestCase):
    def setUp(self):
        # Isolate from any restored active Run: it could override ui_language.
        self._ws = ROOT / "data" / "output" / "active_workspace.json"
        self._backup = self._ws.read_bytes() if self._ws.is_file() else None
        if self._ws.is_file():
            self._ws.unlink()
        self.addCleanup(self._restore_workspace)

    def _restore_workspace(self):
        if self._backup is not None:
            self._ws.write_bytes(self._backup)

    def _render(self, language):
        at = AppTest.from_file(str(APP), default_timeout=180)
        at.session_state["ui_language"] = language
        at.session_state["last_run_status"] = "needs_clarification"
        at.session_state["uat_preflight_questions"] = PAYLOAD
        at.run()
        return at

    def _all_text(self, at):
        parts = []
        for attr in ("markdown", "caption", "warning", "info", "error"):
            for element in list(getattr(at, attr, []) or []):
                parts.append(str(getattr(element, "value", "")
                                 or getattr(element, "body", "")))
        return " ".join(parts)

    def test_chinese_render_has_chinese_section_and_ids(self):
        at = self._render("中文")
        self.assertEqual(at.exception, [], at.exception)
        text = self._all_text(at)
        self.assertIn("必须补充的需求缺口", text)
        self.assertIn("REQ-001", text)
        # optional checkbox exists, unchecked by default, with Chinese label
        boxes = [c for c in at.checkbox if getattr(c, "key", "") == "uat_opt_sel_OPT-1"]
        self.assertEqual(len(boxes), 1)
        self.assertFalse(bool(boxes[0].value))
        self.assertEqual(boxes[0].label, "补充此项")

    def test_english_render_has_english_section_and_ids(self):
        at = self._render("English")
        self.assertEqual(at.exception, [], at.exception)
        text = self._all_text(at)
        self.assertIn("Required Clarifications", text)
        self.assertIn("REQ-001", text)
        boxes = [c for c in at.checkbox if getattr(c, "key", "") == "uat_opt_sel_OPT-1"]
        self.assertEqual(len(boxes), 1)
        self.assertFalse(bool(boxes[0].value))
        self.assertEqual(boxes[0].label, "Add Clarification")

    def test_business_ids_identical_across_language(self):
        zh = self._render("中文")
        en = self._render("English")
        zh_text = self._all_text(zh)
        en_text = self._all_text(en)
        for token in ("REQ-001", "MODEL_MISSING_TRANSACTION_STATUS",
                      "NOTIFICATION_CHANNEL_UNDEFINED"):
            self.assertIn(token, zh_text)
            self.assertIn(token, en_text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
