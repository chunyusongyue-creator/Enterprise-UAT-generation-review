# -*- coding: utf-8 -*-
"""中英文界面切换一致性（UI label 随语言变化；业务枚举内容不被错误翻译）。

采用两层验证：
1. 函数级：从 app.py 提取 ``_uat_field_label``（枚举标签）与 ``ui_t``（固定文案翻译）。
2. 真实渲染：用 Streamlit AppTest 启动 app.py，切换 ui_language，检查无异常且
   侧边栏/主区 label 确实切换语言。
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


class _FakeSessionState(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


class _FakeST:
    def __init__(self, language="中文"):
        self.session_state = _FakeSessionState({"ui_language": language})


def _exec_names(names, st):
    """Exec the given top-level FunctionDefs (plus _UAT_VALUE_LABELS) from app.py."""
    ns = {"st": st, "Path": Path, "re": __import__("re"),
          "json": __import__("json"), "datetime": __import__("datetime"),
          "hashlib": __import__("hashlib")}
    for node in TREE.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "_UAT_VALUE_LABELS":
                    exec(compile(ast.Module(body=[node], type_ignores=[]),
                                 str(APP), "exec"), ns)
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.fix_missing_locations(
                ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
    return {name: ns[name] for name in names if name in ns}


class EnumFieldLabelParityTests(unittest.TestCase):
    """Enum value labels (Positive/High/...) follow the UI language."""

    def test_english_keeps_original_enum_values(self):
        funcs = _exec_names({"_uat_field_label"}, _FakeST("English"))
        label = funcs["_uat_field_label"]
        self.assertEqual(label("Positive"), "Positive")
        self.assertEqual(label("High"), "High")
        self.assertEqual(label("Medium"), "Medium")

    def test_chinese_maps_enum_values(self):
        funcs = _exec_names({"_uat_field_label"}, _FakeST("中文"))
        label = funcs["_uat_field_label"]
        self.assertEqual(label("Positive"), "正向")
        self.assertEqual(label("High"), "高")
        self.assertEqual(label("Medium"), "中")

    def test_unknown_values_pass_through_untouched(self):
        funcs = _exec_names({"_uat_field_label"}, _FakeST("English"))
        label = funcs["_uat_field_label"]
        self.assertEqual(label("某个原始业务值"), "某个原始业务值")


class AppRenderLanguageParityTests(unittest.TestCase):
    """Real app renders cleanly in both languages; labels switch, no exception."""

    def setUp(self):
        # Start from a clean page: a restored active Run would render the
        # history selectbox, and Streamlit's AppTest ``Selectbox.index`` has a
        # known bug comparing a formatted label against raw options.
        self._ws = ROOT / "data" / "output" / "active_workspace.json"
        self._backup = self._ws.read_bytes() if self._ws.is_file() else None
        if self._ws.is_file():
            self._ws.unlink()
        self.addCleanup(self._restore_workspace)

    def _restore_workspace(self):
        if self._backup is not None:
            self._ws.write_bytes(self._backup)

    def _sidebar_language_label(self, at):
        for w in list(getattr(at.sidebar, "selectbox", [])):
            if w.key == "ui_language":
                return w.label
        for w in list(getattr(at.sidebar, "radio", [])):
            if w.key == "ui_language":
                return w.label
        return None

    def test_render_chinese_then_english_no_exception(self):
        at = AppTest.from_file(str(APP), default_timeout=180)
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        at.session_state["ui_language"] = "English"
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        # The language radio label switches to English in English mode.
        label = self._sidebar_language_label(at)
        self.assertIsNotNone(label)
        self.assertIn("Language", label)

    def test_render_english_then_chinese_no_exception(self):
        at = AppTest.from_file(str(APP), default_timeout=180)
        at.session_state["ui_language"] = "English"
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        at.session_state["ui_language"] = "中文"
        at.run()
        self.assertEqual(at.exception, [], at.exception)
        label = self._sidebar_language_label(at)
        self.assertIsNotNone(label)
        self.assertIn("语言", label)


if __name__ == "__main__":
    unittest.main(verbosity=2)
