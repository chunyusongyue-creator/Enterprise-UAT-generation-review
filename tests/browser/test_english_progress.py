# -*- coding: utf-8 -*-
"""Real-browser: English generation progress must not show developer CJK.

Preconditions (see README.md):
* the production Streamlit app is running at UAT_BROWSER_URL;
* start an offline generation (safe Fake LLM) before running this test so a
  running job/progress bar exists.

Markers: ENGLISH_PROGRESS_VISIBLE.
"""
from __future__ import annotations

import re

import pytest
from playwright.sync_api import expect

from conftest import goto_app, set_language

CJK = re.compile(r"[\u3400-\u9fff]")
SYSTEM_PROGRESS = re.compile(
    r"(In progress|Observed stage|Processing progress|Waiting for|"
    r"Preparing|Starting requirement|Reading and parsing|"
    r"Model semantic review|Document Parsing|Excel Output)")


def _progress_text(page):
    parts = []
    for sel in ('[data-testid="stProgress"]',
                '[data-testid="stMarkdown"]',
                '[data-testid="stSubheader"]'):
        loc = page.locator(sel)
        for i in range(loc.count()):
            try:
                parts.append(loc.nth(i).inner_text())
            except Exception:
                pass
    return "\n".join(parts)


def test_english_progress_has_no_system_cjk(page, shot, request):
    goto_app(page)
    set_language(page, "English")
    page.wait_for_timeout(2500)
    shot("progress_01_english.png")
    text = _progress_text(page)

    # Focus on the developer-controlled progress prefix/labels only.
    for label in ("In progress:", "Observed stage:", "Processing progress",
                  "Configured model", "Task Prompt"):
        if label in text:
            assert not CJK.search(text.split(label, 1)[0].splitlines()[-1]), \
                f"CJK next to progress label {label!r}"

    # The progress area must not contain the old Chinese prefix.
    assert "正在进行" not in text, "English page still shows 正在进行"
    assert "当前已观察阶段" not in text, "English page still shows 当前已观察阶段"
    assert "本次任务配置模型" not in text, "English page still shows 本次任务配置模型"


def test_english_progress_during_running_job(page, shot):
    goto_app(page)
    set_language(page, "English")
    page.wait_for_timeout(2000)
    progress = page.locator('[data-testid="stProgress"]')
    if progress.count() == 0:
        pytest.skip("no running generation job; start one first")
    shot("progress_02_running.png")
    text = _progress_text(page)
    assert "正在进行" not in text
    assert "当前已观察阶段" not in text
    assert ("Observed stage" in text or "In progress" in text
            or "Processing progress" in text), \
        "English progress labels missing"
