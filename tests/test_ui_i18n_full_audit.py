# -*- coding: utf-8 -*-
"""Static + dynamic audit of the app.py UI i18n dictionary.

1. Every ``ui_t(<CJK>)`` literal in app.py must have an ``_UI_EN`` entry, so
   English never falls back to the offline machine translator (which returns
   the raw Chinese when the Argos pack is absent).
2. Representative entries (from the user-reported Coverage / Case Table /
   History areas) must map to real English, not the original Chinese.
3. System enums must keep language-aware display without touching stored data.
"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)
CJK = re.compile(r"[\u3400-\u9fff]")


def _merge(node, target):
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and isinstance(value, ast.Constant):
                if isinstance(key.value, str) and isinstance(value.value, str):
                    target[key.value] = value.value


def _extract_ui_en():
    en = {}
    for node in ast.walk(TREE):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "_UI_EN":
                    _merge(node.value, en)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and isinstance(node.func.value, ast.Name)
              and node.func.value.id == "_UI_EN" and node.func.attr == "update"
              and node.args):
            _merge(node.args[0], en)
    return en


def _ui_t_literals():
    out = []
    for node in ast.walk(TREE):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == "ui_t" and node.args):
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append(arg.value)
    return out


UI_EN = _extract_ui_en()

# Representative keys added by the CJK_I18N_SUPPLEMENT_V1 block.
SUPPLEMENT_SAMPLES = [
    "审核备注（可选）",
    "业务回答（按原文保存）",
    "##### 生成批次",
    "暂无明细。",
    "**阻断原因**",
    "这次 Run 还没有历史问答。",
    "**业务回答：** 没回答 · 待确认",
    "❌ Pipeline 存在技术失败；当前状态不是 PASS。",
]


PROGRESS_SAMPLES = [
    "准备检查需求…",
    "正在启动需求检查…",
    "读取文档并解析需求",
    "本地规则：检查每条需求能否写出确定的预期结果",
    "模型语义复核：判断还有哪些隐性缺口（只提问）",
    "合并两层结果并整理澄清问题",
]


class UiEnCoverageTests(unittest.TestCase):
    def test_progress_stage_strings_are_english(self):
        for text in PROGRESS_SAMPLES:
            self.assertIn(text, UI_EN, f"missing progress UI_EN entry: {text}")
            self.assertFalse(CJK.search(UI_EN[text]),
                             f"UI_EN[{text!r}] still contains CJK")
    def test_every_cjk_ui_t_literal_has_english_entry(self):
        cjk = [text for text in _ui_t_literals() if CJK.search(text)]
        self.assertGreater(len(cjk), 200)
        missing = [text for text in cjk if text not in UI_EN]
        self.assertEqual(missing, [], f"{len(missing)} UI strings missing English")

    def test_supplement_entries_are_real_english(self):
        for text in SUPPLEMENT_SAMPLES:
            self.assertIn(text, UI_EN, f"missing UI_EN entry: {text}")
            self.assertFalse(CJK.search(UI_EN[text]),
                             f"UI_EN[{text!r}] still contains CJK")

    def test_enum_values_are_language_aware(self):
        self.assertIn('"待审核": "Pending Review"', SOURCE)
        self.assertIn('"已确认": "Confirmed"', SOURCE)
        self.assertIn('"需修改": "Needs Revision"', SOURCE)
        # Test type / priority enum labels exist for the Chinese UI.
        for english, chinese in {
            "Positive": "正向测试",
            "Negative": "负向测试",
            "Boundary": "边界测试",
            "High": "高",
            "Medium": "中",
            "Low": "低",
        }.items():
            self.assertIn(chinese, SOURCE)
            self.assertIn(english, SOURCE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
