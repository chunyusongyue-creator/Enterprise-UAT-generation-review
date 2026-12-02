# -*- coding: utf-8 -*-
"""UI-state contract: stable widget keys and history open/close semantics."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

from src.ui import state

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8-sig")


class WidgetKeyContractTests(unittest.TestCase):
    def test_widget_keys_are_unique(self):
        state.assert_unique_widget_keys()

    def test_history_expand_and_collapse_use_distinct_keys(self):
        self.assertNotEqual(state.WIDGET_HISTORY_EXPAND,
                            state.WIDGET_HISTORY_COLLAPSE)
        self.assertIn("key='uat_history_panel_expand'", APP)
        self.assertIn("key='uat_history_panel_collapse'", APP)

    def test_no_shared_toggle_key_remains(self):
        # The old single key used by both the expand and collapse controls made
        # the toggle unreliable across reruns; it must stay gone.
        self.assertNotIn("key='uat_history_panel_toggle'", APP)

    def test_history_widget_keys_are_used_by_the_renderer(self):
        for key in (state.WIDGET_HISTORY_EXPAND, state.WIDGET_HISTORY_COLLAPSE):
            self.assertIn(key, APP)


class HistoryStateTests(unittest.TestCase):
    def test_ensure_defaults_sets_and_does_not_overwrite(self):
        st = {state.HISTORY_OPEN: True, state.LANGUAGE: "English"}
        state.ensure_defaults(st)
        self.assertTrue(st[state.HISTORY_OPEN])
        self.assertEqual(st[state.LANGUAGE], "English")
        self.assertFalse(st[state.HISTORY_USER_COLLAPSED])
        self.assertEqual(st[state.HISTORY_PICKER], state.HISTORY_SENTINEL)

    def test_open_and_close(self):
        st = {}
        state.ensure_defaults(st)
        self.assertFalse(state.is_history_open(st))
        state.open_history(st)
        self.assertTrue(state.is_history_open(st))
        self.assertFalse(st[state.HISTORY_USER_COLLAPSED])
        state.close_history(st)
        self.assertFalse(state.is_history_open(st))
        self.assertTrue(st[state.HISTORY_USER_COLLAPSED])

    def test_selected_run_ignores_sentinel(self):
        st = {state.HISTORY_PICKER: state.HISTORY_SENTINEL}
        self.assertEqual(state.selected_history_run(st), "")
        st[state.HISTORY_PICKER] = "20261121_091831"
        self.assertEqual(state.selected_history_run(st), "20261121_091831")

    def test_language_values_are_normalized_by_i18n(self):
        from src.ui import i18n
        self.assertEqual(i18n.normalize_lang(state.UI_DEFAULTS[state.LANGUAGE]),
                         "zh")


class CompactCssContractTests(unittest.TestCase):
    def test_compact_demo_does_not_hide_captions_globally(self):
        # The old global rule hid warnings, status and history hints. It must
        # not come back without a scoped exception.
        self.assertNotIn(
            'div[data-testid="stCaptionContainer"] { display:none; }', APP)


if __name__ == "__main__":
    unittest.main(verbosity=2)
