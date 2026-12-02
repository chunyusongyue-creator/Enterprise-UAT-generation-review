# -*- coding: utf-8 -*-
"""Real-browser: history state and compact-mode visibility survive reruns.

Requires the production Streamlit app running at UAT_BROWSER_URL (see
README.md). A generation job is optional; when it runs, the 1s progress
fragment must not close History.
"""
from __future__ import annotations

import re

from conftest import goto_app, set_language

HISTORY_BUTTON = re.compile(r"(History|历史)")
PICKER_LABEL = re.compile(r"(Select a historical run|选择一次历史生成)")


def _history_picker(page):
    return page.locator('[data-testid="stSelectbox"]').filter(
        has_text=PICKER_LABEL).first


def _open_history(page, shot, tag):
    button = page.locator('[data-testid="stButton"] button',
                          has_text=HISTORY_BUTTON).first
    button.wait_for(state="visible", timeout=30_000)
    shot(f"{tag}_01_before.png")
    if "▸" in button.inner_text() or "Expand" in button.inner_text():
        button.click()
        page.wait_for_timeout(1200)
    picker = _history_picker(page)
    shot(f"{tag}_02_open.png")
    return picker


def test_history_survives_language_switch(page, shot):
    goto_app(page)
    set_language(page, "English")
    picker = _open_history(page, shot, "state_en")
    picker.wait_for(state="visible", timeout=30_000)

    set_language(page, "中文")
    page.wait_for_timeout(1500)
    shot("state_03_after_zh.png")
    assert _history_picker(page).is_visible(), \
        "history closed after switching to Chinese"

    set_language(page, "English")
    page.wait_for_timeout(1500)
    shot("state_04_after_en.png")
    assert _history_picker(page).is_visible(), \
        "history closed after switching back to English"


def test_compact_demo_toggle_keeps_history_picker(page, shot):
    goto_app(page)
    set_language(page, "English")
    picker = _open_history(page, shot, "compact_on")
    picker.wait_for(state="visible", timeout=30_000)
    shot("compact_01_on.png")

    # Toggle the sidebar Compact Demo checkbox, then confirm History is still
    # visible in both states.
    checkbox = page.locator('[data-testid="stSidebar"] input[type="checkbox"]').first
    if checkbox.count() > 0:
        checkbox.click()
        page.wait_for_timeout(1800)
        shot("compact_02_off.png")
        assert _history_picker(page).is_visible(), \
            "history hidden after toggling compact mode"
        checkbox.click()
        page.wait_for_timeout(1800)
        shot("compact_03_on_again.png")
        assert _history_picker(page).is_visible(), \
            "history hidden after re-enabling compact mode"
