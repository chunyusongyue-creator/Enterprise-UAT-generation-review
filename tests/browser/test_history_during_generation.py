# -*- coding: utf-8 -*-
"""Real-browser: expand History during generation and keep it open.

Preconditions (see README.md):
* the production Streamlit app is running at UAT_BROWSER_URL;
* optionally a generation job is running (offline Fake LLM) so the test also
  proves the 1s progress fragment does not close History.

Markers: HISTORY_CLICK_VERIFIED, HISTORY_STAYS_OPEN_DURING_RERUN,
HISTORY_READABLE_DURING_GENERATION.
"""
from __future__ import annotations

import re

import pytest

from conftest import assert_no_cjk_system_text, goto_app, set_language

HISTORY_BUTTON = re.compile(r"(History|历史)")
PICKER_LABEL = re.compile(r"(Select a historical run|选择一次历史生成)")


def _history_button(page):
    return page.locator('[data-testid="stButton"] button',
                        has_text=HISTORY_BUTTON).first


def _history_picker(page):
    return page.locator('[data-testid="stSelectbox"]').filter(
        has_text=PICKER_LABEL).first


def _open_history(page, shot, tag):
    button = _history_button(page)
    button.wait_for(state="visible", timeout=30_000)
    shot(f"{tag}_01_before_click.png")
    button.click()
    page.wait_for_timeout(1200)
    picker = _history_picker(page)
    picker.wait_for(state="visible", timeout=30_000)
    shot(f"{tag}_02_after_click.png")
    return picker


def test_history_opens_and_stays_open_in_english(page, shot):
    goto_app(page)
    set_language(page, "English")
    picker = _open_history(page, shot, "en")

    # Two progress refreshes (run_every=1s) must not collapse the panel.
    for _ in range(3):
        page.wait_for_timeout(1200)
        assert picker.is_visible(), "History collapsed during rerun"
    shot("en_03_after_reruns.png")
    assert_no_cjk_system_text(page, "English history panel")


def test_history_opens_in_chinese(page, shot):
    goto_app(page)
    set_language(page, "中文")
    picker = _open_history(page, shot, "zh")
    assert picker.is_visible()
    page.wait_for_timeout(1500)
    assert picker.is_visible(), "History collapsed during rerun"


def test_select_history_run_and_details_visible(page, shot):
    goto_app(page)
    set_language(page, "English")
    picker = _open_history(page, shot, "select")
    picker.click()
    page.wait_for_timeout(500)
    options = page.get_by_role("option")
    count = options.count()
    if count <= 1:
        pytest.skip("no historical Run available in this profile")
    options.nth(1).click()
    page.wait_for_timeout(2500)
    shot("select_04_details.png")
    body = page.locator('[data-testid="stAppViewContainer"]').inner_text()
    assert ("Requirement" in body or "Test Case" in body
            or "Original" in body or "历史" in body), \
        "history details did not render after selection"


def test_console_has_no_uncaught_errors(page):
    goto_app(page)
    set_language(page, "English")
    _open_history(page, lambda name: None, "console")
    errors = getattr(page, "_uat_console_errors", [])
    hard = [e for e in errors if "favicon" not in e.lower()]
    assert not hard, "browser console errors: " + " | ".join(hard[:5])
