# -*- coding: utf-8 -*-
"""History panel must never render as a blank area.

Covers the three visible states of the real ``_render_historical_uat_cases_and_chats``:
* no records  -> visible ``st.info`` empty state (not a hidden caption);
* records but no selection -> visible "select a run" hint;
* records exist -> a non-empty selectbox with stable Run-ID options.
Plus one real-app AppTest check in Chinese and English.
"""
from __future__ import annotations

import ast
import contextlib
import datetime
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


class _FakeST:
    def __init__(self, state):
        self.session_state = state
        self.infos = []
        self.captions = []
        self.selectboxes = []
        self.buttons = []

    def button(self, label, **kw):
        self.buttons.append((str(label), kw.get("key")))
        return False

    def selectbox(self, label, options, index=0, format_func=None, key=None, **kw):
        labels = [format_func(o) if format_func else str(o) for o in options]
        stored = self.session_state.get(key) if key else None
        value = stored if stored in options else (options[index] if options else None)
        self.selectboxes.append({"label": str(label), "options": list(options),
                                 "labels": labels, "value": value, "key": key})
        return value

    def markdown(self, text, **kw):
        pass

    def caption(self, text, **kw):
        self.captions.append(str(text))

    def info(self, text, **kw):
        self.infos.append(str(text))

    def warning(self, text, **kw):
        pass

    def success(self, text, **kw):
        pass

    def error(self, text, **kw):
        pass

    def container(self, *a, **k):
        return contextlib.nullcontext()

    def expander(self, *a, **k):
        return contextlib.nullcontext()

    def text_input(self, label, **kw):
        return ""

    def download_button(self, *a, **k):
        return False

    def rerun(self, *a, **k):
        raise AssertionError("unexpected rerun")


def _records():
    r1 = SimpleNamespace(run_id="20261120_120000",
                         run_dir=ROOT / "data/output/runs/20261120_120000",
                         final_excel=ROOT / "data/output/runs/20261120_120000/UAT_Final.xlsx",
                         generated_at=datetime.datetime(2026, 11, 20, 12, 0),
                         has_manifest=True, has_chat_history=True, has_final_excel=True)
    r2 = SimpleNamespace(run_id="20261121_130000",
                         run_dir=ROOT / "data/output/runs/20261121_130000",
                         final_excel=ROOT / "data/output/runs/20261121_130000/UAT_Final.xlsx",
                         generated_at=datetime.datetime(2026, 11, 21, 13, 0),
                         has_manifest=True, has_chat_history=False, has_final_excel=True)
    return [r1, r2]


def _load_renderer(st, index_records):
    node = next(n for n in TREE.body
                if isinstance(n, ast.FunctionDef)
                and n.name == "_render_historical_uat_cases_and_chats")
    calls = {"n": 0}

    def fake_index():
        calls["n"] += 1
        return list(index_records), []

    ns = {
        "st": st, "Path": Path, "re": re, "json": __import__("json"),
        "datetime": datetime.datetime, "time": __import__("time"),
        "hashlib": __import__("hashlib"),
        "PROJECT_ROOT": ROOT, "RUNS_DIR": ROOT / "data" / "output" / "runs",
        "ui_t": lambda value: value,
        "_uat_cached_history_index": fake_index,
        "_uat_read_active_job": lambda root: None,
        "_uat_running_run_id": lambda job: "",
        "_uat_render_readonly_history_details": lambda record: None,
        "_uat_exit_history_view": lambda: None,
        "_uat_rename_history_run_folder": lambda *a, **k: None,
        "_uat_refresh_workbench_paths": lambda *a, **k: None,
        "_uat_verified_folder_id": lambda *a, **k: "",
        "_uat_cancel_for_explicit_history_edit": lambda: None,
        "_restore_selected_history_run": lambda record: None,
        "_uat_history_return_id": lambda run_id: "",
        "_uat_history_record_return_id": lambda *a, **k: None,
    }
    exec(compile(ast.fix_missing_locations(
        ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
    return ns["_render_historical_uat_cases_and_chats"], calls


class HistoryVisibilityStateTests(unittest.TestCase):
    def _render(self, language, records, selected=None):
        state = {"ui_language": language, "_uat_history_panel_open": True,
                 "last_run_summary": {}}
        if selected is not None:
            state["uat_chat_history_run_picker"] = selected
        st = _FakeST(state)
        renderer, calls = _load_renderer(st, records)
        renderer()
        return st, calls

    def test_empty_history_shows_visible_notice_zh(self):
        st, calls = self._render("中文", [])
        self.assertTrue(st.infos, "empty state must use a visible st.info")
        self.assertEqual(calls["n"], 2, "empty cache should trigger one re-scan")
        self.assertIn("暂未找到", " ".join(st.infos))

    def test_empty_history_shows_visible_notice_en(self):
        st, _ = self._render("English", [])
        self.assertTrue(st.infos)
        self.assertIn("No history records available", " ".join(st.infos))

    def test_no_selection_shows_visible_hint_zh(self):
        st, _ = self._render("中文", _records(), selected="不查看历史 Run")
        self.assertTrue(st.selectboxes, "history picker must render")
        self.assertGreater(len(st.selectboxes[0]["options"]), 1)
        self.assertIn("请选择一个历史 Run", " ".join(st.infos))

    def test_no_selection_shows_visible_hint_en(self):
        st, _ = self._render("English", _records(), selected="不查看历史 Run")
        self.assertTrue(st.selectboxes)
        self.assertIn("Select a historical run to view its details",
                      " ".join(st.infos))

    def test_picker_options_are_run_ids_not_translated_labels(self):
        st, _ = self._render("English", _records(), selected="不查看历史 Run")
        options = st.selectboxes[0]["options"]
        self.assertEqual(options[0], "不查看历史 Run")
        self.assertIn("20261120_120000", options)
        self.assertIn("20261121_130000", options)
        # The displayed labels may be English, but never empty.
        self.assertTrue(all(st.selectboxes[0]["labels"]))


class HistoryVisibilityAppTest(unittest.TestCase):
    def setUp(self):
        import runpy
        runpy.run_path(
            str(ROOT / "tests" / "prepare_offline_fixtures.py"),
            run_name="__main__"
        )
        # A restored active Run renders a pre-selected history picker; Streamlit
        # AppTest's Selectbox.index has a format_func bug that then raises.
        self._ws = ROOT / "data" / "output" / "active_workspace.json"
        self._backup = self._ws.read_bytes() if self._ws.is_file() else None
        if self._ws.is_file():
            self._ws.unlink()
        self.addCleanup(self._restore_workspace)

    def _restore_workspace(self):
        if self._backup is not None:
            self._ws.write_bytes(self._backup)

    def test_real_app_history_picker_and_hint_zh_en(self):
        at = AppTest.from_file(str(APP), default_timeout=240)
        at.session_state["ui_language"] = "中文"
        at.session_state["_uat_history_panel_open"] = True
        at.session_state["_uat_history_user_collapsed"] = False
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        zh = [s for s in at.selectbox
              if getattr(s, "key", None) == "uat_chat_history_run_picker"]
        self.assertTrue(zh, "history picker missing in ZH")
        self.assertGreater(len(zh[0].options), 1)

        at.session_state["ui_language"] = "English"
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        en = [s for s in at.selectbox
              if getattr(s, "key", None) == "uat_chat_history_run_picker"]
        self.assertTrue(en, "history picker missing in EN")
        self.assertGreater(len(en[0].options), 1)
        self.assertTrue(all(str(label) for label in en[0].options),
                        "English labels must never be empty")


if __name__ == "__main__":
    unittest.main(verbosity=2)
