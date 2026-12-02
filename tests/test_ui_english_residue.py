# -*- coding: utf-8 -*-
"""English UI must contain no program-generated Chinese residue.

The language MUST be switched through the real ``ui_language`` widget: writing
``session_state["ui_language"]`` directly is rejected by Streamlit's widget
policy and silently leaves the UI in Chinese (a false positive).
"""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
CJK = re.compile(r"[\u4e00-\u9fff]")
GROUPS = ("title", "header", "subheader", "markdown", "caption", "button",
          "checkbox", "selectbox", "radio", "info", "warning", "error",
          "success", "text_input", "text_area", "expander", "metric",
          "download_button")
# The language selector intentionally lists each language in its own script.
WHITELIST_KEYS = {"ui_language"}


def _elements(at):
    for kind in GROUPS:
        try:
            elements = list(getattr(at, kind) or [])
        except Exception:
            continue
        for element in elements:
            yield kind, element


class EnglishUiResidueTests(unittest.TestCase):
    def test_english_ui_has_no_chinese_residue(self):
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(str(APP), default_timeout=300)
        at.run()
        switched = False
        for box in at.selectbox:
            if (getattr(box, "key", "") or "") == "ui_language":
                box.set_value("English")
                switched = True
                break
        self.assertTrue(switched, "ui_language selectbox not found")
        at.run()
        self.assertEqual(list(at.exception), [])

        hits = []
        for kind, element in _elements(at):
            key = getattr(element, "key", "") or ""
            if key in WHITELIST_KEYS:
                continue
            try:
                text = str(element)
            except Exception:
                continue
            for fragment in re.findall(r"[\u4e00-\u9fff][^\n]{0,40}", text):
                hits.append((kind, fragment.strip()))
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
