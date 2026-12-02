# -*- coding: utf-8 -*-
"""Behavioural (not source-string) tests for the history panel collapse rules.

The real ``_render_historical_uat_cases_and_chats`` body is executed with a
fake Streamlit object and an empty history index.  This verifies state
transitions without starting Streamlit or touching any Run.
"""
from __future__ import annotations

import ast
import contextlib
import datetime
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)

SELECTED = "20261109_060859"


class FakeST:
    def __init__(self, state, clicks=()):
        self.session_state = state
        self.clicks = set(clicks)
        self.rendered = []
        self.rerun_calls = 0

    def button(self, label, **kwargs):
        self.rendered.append(("button", str(label), kwargs.get("key")))
        return kwargs.get("key") in self.clicks

    def markdown(self, text, **kwargs):
        self.rendered.append(("markdown", str(text)))

    def caption(self, text, **kwargs):
        self.rendered.append(("caption", str(text)))

    def info(self, text, **kwargs):
        self.rendered.append(("info", str(text)))

    def container(self, *args, **kwargs):
        return contextlib.nullcontext()

    def rerun(self, *args, **kwargs):
        self.rerun_calls += 1
        raise AssertionError("collapse/expand must not call st.rerun()")


def _load_renderer(st):
    node = next(item for item in TREE.body
                if isinstance(item, ast.FunctionDef)
                and item.name == "_render_historical_uat_cases_and_chats")
    ns = {
        "st": st, "Path": Path, "re": re, "json": json, "datetime": datetime,
        "PROJECT_ROOT": ROOT, "RUNS_DIR": ROOT / "data" / "output" / "runs",
        # The renderer translates UI labels via ui_t. Collapse rules are
        # language-independent, so an identity stub is sufficient here.
        "ui_t": lambda value: value,
        "_uat_cached_history_index": lambda: ([], []),
        "_uat_read_active_job": lambda root: None,
        "_uat_running_run_id": lambda job: "",
        "_uat_exit_history_view": lambda: None,
        "_uat_readonly": lambda *a, **k: None,
    }
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                 str(APP), "exec"), ns)
    return ns["_render_historical_uat_cases_and_chats"]


class HistoryPanelStateTests(unittest.TestCase):
    def _state(self, **overrides):
        state = {
            "ui_language": "中文",
            "_uat_history_panel_open": True,
            "uat_chat_history_run_picker": SELECTED,
            "_uat_history_last_selection": SELECTED,
        }
        state.update(overrides)
        return state

    def test_01_explicit_collapse_keeps_selection_and_does_not_refresh(self):
        state = self._state()
        st = FakeST(state, clicks={"uat_history_collapse_button"})
        _load_renderer(st)()
        self.assertFalse(state["_uat_history_panel_open"])
        self.assertTrue(state["_uat_history_user_collapsed"])
        self.assertEqual(state["uat_chat_history_run_picker"], SELECTED)  # selection intact
        self.assertEqual(st.rerun_calls, 0)
        self.assertTrue(any(item[0] == "button" and item[1] == "▾ 收起历史记录"
                            for item in st.rendered))

    def test_02_collapsed_panel_stays_collapsed_on_next_rerun(self):
        state = self._state(_uat_history_panel_open=False,
                            _uat_history_user_collapsed=True)
        st = FakeST(state)
        _load_renderer(st)()
        self.assertFalse(state["_uat_history_panel_open"])
        self.assertEqual(state["uat_chat_history_run_picker"], SELECTED)
        self.assertEqual(st.rerun_calls, 0)
        # Only the collapsed expand control is offered.
        self.assertTrue(any(item[0] == "button" and item[1].startswith("▸ ")
                            for item in st.rendered))

    def test_03_choosing_no_history_collapses_without_refresh(self):
        state = self._state(_uat_history_panel_open=True,
                            uat_chat_history_run_picker="不查看历史 Run",
                            _uat_history_selected_changed=True)
        st = FakeST(state)
        _load_renderer(st)()
        self.assertFalse(state["_uat_history_panel_open"])
        self.assertTrue(state["_uat_history_user_collapsed"])
        self.assertNotIn("_uat_history_last_selection", state)
        self.assertEqual(st.rerun_calls, 0)

    def test_04_selecting_a_run_reopens_the_panel(self):
        state = self._state(_uat_history_panel_open=False,
                            _uat_history_user_collapsed=True,
                            uat_chat_history_run_picker=SELECTED,
                            _uat_history_selected_changed=True)
        st = FakeST(state)
        _load_renderer(st)()
        self.assertTrue(state["_uat_history_panel_open"])
        self.assertFalse(state["_uat_history_user_collapsed"])
        self.assertEqual(st.rerun_calls, 0)

    def test_05_no_history_rollup_control_when_editable_workbench(self):
        state = self._state(last_run_summary={"_uat_history_selection": True,
                                              "run_id": SELECTED})
        st = FakeST(state)
        _load_renderer(st)()
        self.assertTrue(state["_uat_history_panel_open"])
        self.assertFalse(any(item[0] == "button" and "收起历史记录" in item[1]
                             for item in st.rendered))
        self.assertEqual(st.rerun_calls, 0)

    def test_06_expand_button_opens_panel_and_survives_next_rerun(self):
        # Clicking the collapsed expand control must flip the stable boolean and
        # keep it True on the next (progress) rerun, where no click occurs.
        state = self._state(_uat_history_panel_open=False,
                            _uat_history_user_collapsed=True,
                            uat_chat_history_run_picker="不查看历史 Run")
        state.pop("_uat_history_last_selection", None)
        st = FakeST(state, clicks={"uat_history_panel_expand"})
        _load_renderer(st)()
        self.assertTrue(state["_uat_history_panel_open"])
        self.assertFalse(state["_uat_history_user_collapsed"])
        self.assertTrue(any(item[0] == "button"
                            and item[2] == "uat_history_panel_expand"
                            for item in st.rendered))
        self.assertEqual(st.rerun_calls, 0)

        # Simulated rerun (progress refresh): no click, panel must stay open.
        st2 = FakeST(state)
        _load_renderer(st2)()
        self.assertTrue(state["_uat_history_panel_open"])
        self.assertFalse(any(item[0] == "button"
                             and item[2] == "uat_history_panel_expand"
                             for item in st2.rendered))
        self.assertTrue(any(item[0] == "button"
                            and item[2] == "uat_history_panel_collapse"
                            for item in st2.rendered))

    def test_07_collapse_then_expand_uses_distinct_widget_keys(self):
        # The expand and collapse controls must never share a Streamlit key.
        state = self._state(_uat_history_panel_open=True,
                            uat_chat_history_run_picker="不查看历史 Run")
        st = FakeST(state)
        _load_renderer(st)()
        keys = {item[2] for item in st.rendered if item[0] == "button"}
        self.assertIn("uat_history_panel_collapse", keys)
        self.assertNotIn("uat_history_panel_toggle", keys)


if __name__ == "__main__":
    unittest.main(verbosity=2)
