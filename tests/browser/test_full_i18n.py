# -*- coding: utf-8 -*-
"""Real-browser: full-site English / Chinese system labels.

Requires the production Streamlit app running at UAT_BROWSER_URL (see
README.md). Business data (uploaded requirements, stored audit logs) may
legitimately stay in its source language.
"""
from __future__ import annotations

import re

from conftest import goto_app, set_language

CJK = re.compile(r"[\u3400-\u9fff]")
SYSTEM_MARKERS_EN = [
    "Upload Business Requirements Document",
    "Analyze and Generate UAT",
    "History",
    "Review Status",
    "Confirmed",
    "Pending Review",
]
SYSTEM_MARKERS_ZH = ["上传业务需求文档", "开始分析并生成 UAT", "历史", "审核状态"]


def test_english_then_chinese_then_english(page, shot):
    goto_app(page)
    set_language(page, "English")
    page.wait_for_timeout(2000)
    shot("i18n_01_english.png")
    body = page.locator('[data-testid="stAppViewContainer"]').inner_text()
    for marker in SYSTEM_MARKERS_EN:
        assert marker in body, f"English marker missing: {marker}"

    set_language(page, "中文")
    page.wait_for_timeout(2000)
    shot("i18n_02_chinese.png")
    body = page.locator('[data-testid="stAppViewContainer"]').inner_text()
    for marker in SYSTEM_MARKERS_ZH:
        assert marker in body, f"Chinese marker missing: {marker}"

    set_language(page, "English")
    page.wait_for_timeout(2000)
    shot("i18n_03_english_again.png")
    body = page.locator('[data-testid="stAppViewContainer"]').inner_text()
    assert "上传业务需求文档" not in body, "stale Chinese label after re-switch"
    for marker in SYSTEM_MARKERS_EN[:3]:
        assert marker in body, f"English marker missing after re-switch: {marker}"


def test_no_system_chinese_progress_in_english(page, shot):
    goto_app(page)
    set_language(page, "English")
    page.wait_for_timeout(2500)
    shot("i18n_04_progress.png")
    body = page.locator('[data-testid="stAppViewContainer"]').inner_text()
    for forbidden in ("正在进行：", "当前已观察阶段", "本次任务配置模型",
                      "准备检查需求"):
        assert forbidden not in body, f"Chinese progress text in English UI: {forbidden}"
