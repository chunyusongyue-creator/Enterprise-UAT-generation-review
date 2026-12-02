# -*- coding: utf-8 -*-
"""Chinese UI must not contain program-generated pure-English UI text.

Only user-visible fields are read (label/value/body/help/placeholder); HTML,
CSS and Streamlit proto internals are excluded. A field counts as an A-class
residue when it is pure ASCII (no CJK) and is not a technical term, model id,
run/case id, or selector option.
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
CJK = re.compile(r"[\u4e00-\u9fff]")
ASCII_TEXT = re.compile(r"[A-Za-z][A-Za-z0-9 _\-./:%()]{2,}")
# Only widget-level fields are asserted: markdown/caption bodies also
# carry business data (AC text, case content) that must stay untranslated.
FIELDS = ("label", "help", "placeholder")
GROUPS = ("title", "header", "subheader", "markdown", "caption", "button",
          "checkbox", "selectbox", "radio", "info", "warning", "error",
          "success", "text_input", "text_area", "expander", "metric",
          "download_button")
# Technical terms, product names, model ids, ids and selector options.
WHITELIST = {
    "api", "deepseek", "kimi", "json", "excel", "bank_v1", "requirement",
    "test", "case", "data", "steps", "expected", "result", "generator",
    "validator", "reviewer", "final", "gate", "python", "streamlit",
    "direct", "codebuddy", "cli", "llm", "ac", "uat", "run", "prompt",
    "react", "english", "中文", "direct api", "codebuddy cli", "h0", "h1",
    "h2", "h3", "h4", "needs_evidence", "completed_with_review", "pass",
    "fail", "true", "false", "none", "ok",
    # Pipeline / reviewer / validator status enums (technical identifiers).
    "completed", "completed_with_review", "running", "blocked",
    "interrupted", "failed", "needs_review", "needs_evidence", "pass",
    "pass_with_base_fallback", "candidate_coverage_complete",
    "ac_source_mismatch", "enhancement_fallback_clarified", "verified",
    "source_matched", "needs_human_confirmation", "open", "closed",
}


def _is_code(text):
    return any(ch in text for ch in "<{};")


def _is_data_like(text):
    lowered = text.strip().lower()
    if lowered in WHITELIST:
        return True
    if re.fullmatch(r"[\w.\-]+", text) and (
            re.match(r"^(deepseek|glm|hy4|gpt|claude)", lowered)
            or re.search(r"(req|tc|ai-tc)-?\d", lowered)
            or "_" in text and " " not in text):
        return True
    if "/" in text or "|" in text:
        return True
    return False


class ChineseUiResidueTests(unittest.TestCase):
    def test_no_pure_english_ui_text(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(str(APP), default_timeout=300)
        at.run()
        switched = False
        for box in at.selectbox:
            if (getattr(box, "key", "") or "") == "ui_language":
                box.set_value("中文")
                switched = True
                break
        self.assertTrue(switched, "ui_language selectbox not found")
        at.run()
        self.assertEqual(list(at.exception), [])

        hits = []
        for kind in GROUPS:
            try:
                elements = list(getattr(at, kind) or [])
            except Exception:
                continue
            for element in elements:
                for field in FIELDS:
                    value = getattr(element, field, None)
                    if not isinstance(value, str) or not value.strip():
                        continue
                    if _is_code(value) or CJK.search(value):
                        continue
                    if _is_data_like(value):
                        continue
                    if ASCII_TEXT.search(value):
                        hits.append((kind, field, value[:60]))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
