# -*- coding: utf-8 -*-
"""历史记录的数据身份与 UI 语言无关：ZH / EN 显示同一 Run ID 集合。

方法：从 app.py 提取并真实执行 ``_render_historical_uat_cases_and_chats``，
用 FakeST 捕获历史选择器 options（Run ID）与 label，分别在中文 / English 下渲染，
断言 Run ID 集合完全一致、选中值一致、只有显示文案随语言变化。
"""
from __future__ import annotations

import ast
import contextlib
import re
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


class _FakeST:
    def __init__(self, state):
        self.session_state = state
        self.rendered = []
        self.selectboxes = []
        self.rerun_calls = 0

    def button(self, label, **kw):
        self.rendered.append(("button", str(label), kw.get("key")))
        return False

    def selectbox(self, label, options, index=0, format_func=None, key=None, **kw):
        labels = [format_func(o) if format_func else str(o) for o in options]
        # A key-backed selectbox returns its session value in real Streamlit;
        # the fake mirrors that when the stored value is still a valid option.
        stored = self.session_state.get(key) if key else None
        value = stored if stored in options else (options[index] if options else None)
        self.selectboxes.append({"label": str(label), "options": list(options),
                                 "labels": labels, "value": value, "key": key})
        self.rendered.append(("selectbox", str(label), key))
        return value

    def markdown(self, text, **kw):
        self.rendered.append(("markdown", str(text)))

    def caption(self, text, **kw):
        self.rendered.append(("caption", str(text)))

    def container(self, *a, **k):
        return contextlib.nullcontext()

    def expander(self, *a, **k):
        return contextlib.nullcontext()

    def text_input(self, label, **kw):
        return str(self.session_state.get(kw.get("key"), ""))

    def warning(self, text, **kw):
        self.rendered.append(("warning", str(text)))

    def info(self, text, **kw):
        self.rendered.append(("info", str(text)))

    def success(self, text, **kw):
        self.rendered.append(("success", str(text)))

    def error(self, text, **kw):
        self.rendered.append(("error", str(text)))

    def download_button(self, *a, **k):
        return False

    def rerun(self, *a, **k):
        self.rerun_calls += 1
        raise AssertionError("unexpected rerun")


def _records():
    r1 = SimpleNamespace(run_id="20261120_120000",
                         run_dir=ROOT / "data/output/runs/20261120_120000",
                         final_excel=ROOT / "data/output/runs/20261120_120000/UAT_Final.xlsx",
                         generated_at=datetime(2026, 11, 20, 12, 0),
                         has_manifest=True, has_chat_history=True, has_final_excel=True)
    r2 = SimpleNamespace(run_id="20261121_130000",
                         run_dir=ROOT / "data/output/runs/20261121_130000",
                         final_excel=ROOT / "data/output/runs/20261121_130000/UAT_Final.xlsx",
                         generated_at=datetime(2026, 11, 21, 13, 0),
                         has_manifest=True, has_chat_history=False, has_final_excel=True)
    return [r1, r2]


def _load_renderer(st):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_render_historical_uat_cases_and_chats":
            func = node
            break
    else:
        raise AssertionError("renderer not found")
    ns = {
        "st": st, "Path": Path, "re": re, "json": __import__("json"),
        "datetime": datetime, "time": __import__("time"), "hashlib": __import__("hashlib"),
        "PROJECT_ROOT": ROOT, "RUNS_DIR": ROOT / "data" / "output" / "runs",
        "ui_t": lambda value: value,
        "_uat_cached_history_index": lambda: (_records(), []),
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
    exec(compile(ast.fix_missing_locations(ast.Module(body=[func], type_ignores=[])),
                 str(APP), "exec"), ns)
    return ns["_render_historical_uat_cases_and_chats"]


def _render(language):
    state = {
        "ui_language": language,
        "_uat_history_panel_open": True,
        "uat_chat_history_run_picker": "20261121_130000",
        "_uat_history_last_selection": "20261121_130000",
        "last_run_summary": {},
    }
    st = _FakeST(state)
    _load_renderer(st)()
    return st, state


class HistoryLanguageConsistencyTests(unittest.TestCase):
    def test_zh_and_en_show_same_run_id_set(self):
        zh, _ = _render("中文")
        en, _ = _render("English")
        self.assertTrue(zh.selectboxes, "history picker not rendered in ZH")
        self.assertTrue(en.selectboxes, "history picker not rendered in EN")
        zh_opts = [o for o in zh.selectboxes[0]["options"] if o != "不查看历史 Run"]
        en_opts = [o for o in en.selectboxes[0]["options"] if o != "不查看历史 Run"]
        self.assertEqual(zh_opts, ["20261120_120000", "20261121_130000"])
        self.assertEqual(zh_opts, en_opts)

    def test_selection_identity_preserved_across_language(self):
        zh, _ = _render("中文")
        en, _ = _render("English")
        self.assertEqual(zh.selectboxes[0]["value"], "20261121_130000")
        self.assertEqual(en.selectboxes[0]["value"], "20261121_130000")

    def test_only_display_labels_change_with_language(self):
        zh, _ = _render("中文")
        en, _ = _render("English")
        zh_labels = zh.selectboxes[0]["labels"]
        en_labels = en.selectboxes[0]["labels"]
        # Same number of options/labels; first label translated.
        self.assertEqual(len(zh_labels), len(en_labels))
        self.assertEqual(en_labels[0], "Not viewing history")
        self.assertIn("Has AI history", en_labels[1])
        # Run IDs remain byte-identical inside the labels.
        self.assertIn("20261120_120000", en_labels[1])
        self.assertIn("20261121_130000", en_labels[2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
