# -*- coding: utf-8 -*-
"""i18n contract: single entry, zh/en parity, no silently missing English."""
from __future__ import annotations

import unittest
from pathlib import Path

from src.ui import i18n
from tools.check_ui_i18n import (
    check, cjk_english_values, collect, locale_drift, localized_ui_literals,
)

ROOT = Path(__file__).resolve().parents[1]


class UiI18nContractTests(unittest.TestCase):
    def test_static_contract_passes(self):
        ok, report = check(verbose=False)
        self.assertTrue(ok, report)

    def test_every_cjk_ui_t_literal_has_english(self):
        tree, _, en = collect()
        literals = localized_ui_literals(tree)
        self.assertGreater(len(literals), 200)
        self.assertEqual([t for t in literals if t not in en], [])

    def test_locale_json_has_no_drift(self):
        _, zh, en = collect()
        self.assertEqual(locale_drift(zh, en), [])

    def test_no_cjk_in_english_values(self):
        _, _, en = collect()
        self.assertEqual(cjk_english_values(en), [])

    def test_module_is_the_single_deterministic_entry(self):
        self.assertEqual(i18n.t("准备检查需求…", "en"),
                         "Preparing to check requirements…")
        self.assertEqual(i18n.t("准备检查需求…", "zh"), "准备检查需求…")
        self.assertEqual(i18n.t("Positive", "zh"), "正向测试")
        self.assertEqual(i18n.t("Positive", "en"), "Positive")
        self.assertEqual(i18n.t("待审核", "en"), "Pending Review")

    def test_language_normalization(self):
        for value, expected in (("English", "en"), ("en", "en"),
                                ("中文", "zh"), ("zh", "zh"), ("", "zh"),
                                (None, "zh"), ("EN-US", "en")):
            self.assertEqual(i18n.normalize_lang(value), expected)

    def test_missing_english_key_is_recorded_not_silent(self):
        i18n.reset_missing()
        self.assertIsNone(i18n.lookup("不存在的系统文案 XYZ", "en"))
        self.assertIn("不存在的系统文案 XYZ", i18n.missing("en"))
        i18n.reset_missing()
        self.assertEqual(i18n.missing("en"), set())

    def test_progress_codes_are_stable(self):
        self.assertEqual(i18n.progress_code("准备检查需求…"), "PRECHECK_STARTED")
        self.assertEqual(i18n.progress_code("读取文档并解析需求"),
                         "REQUIREMENT_EXTRACTION")
        self.assertEqual(i18n.progress_label("准备检查需求…", "en"),
                         "Preparing to check requirements…")


if __name__ == "__main__":
    unittest.main(verbosity=2)
