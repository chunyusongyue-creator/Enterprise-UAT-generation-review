# -*- coding: utf-8 -*-
"""V2 workbench, language switch, navigation and history browser checks."""
from __future__ import annotations

from conftest import goto_app, set_language


def test_workbench_loads_and_upload_control_is_visible(page, shot):
    goto_app(page)
    set_language(page, "English")
    shot("v2_workbench_en.png")
    body = page.locator("body").inner_text()
    assert "Workbench" in body
    assert "Requirement document" in body
    assert "Upload" in body
    assert "Task Centre" in body


def test_english_chinese_english_language_switch(page, shot):
    goto_app(page)
    set_language(page, "English")
    shot("v2_english.png")
    assert "Upload requirements" in page.locator("body").inner_text()

    set_language(page, "中文")
    shot("v2_chinese.png")
    body = page.locator("body").inner_text()
    assert "上传业务需求" in body
    assert "任务中心" in body

    set_language(page, "English")
    shot("v2_english_again.png")
    body = page.locator("body").inner_text()
    assert "Upload requirements" in body
    assert "上传业务需求" not in body


def test_primary_v2_navigation(page, shot):
    goto_app(page)
    set_language(page, "English")
    checks = [
        ("Task Centre", "/tasks", "Task Centre"),
        ("History", "/history", "History"),
        ("Case Management", "/cases", "Case Management"),
        ("AI Assistant", "/assistant", "AI Assistant"),
        ("Quality", "/quality", "Quality"),
        ("Settings", "/settings", "Settings"),
        ("Model Comparison", "/comparison", "Model Comparison"),
    ]
    for label, path, marker in checks:
        page.get_by_text(label, exact=True).first.click()
        page.wait_for_url(f"**{path}")
        page.wait_for_timeout(600)
        body = page.locator("body").inner_text()
        assert marker in body, (label, body[:800])
        shot(f"v2_nav_{path.strip('/') or 'workbench'}.png")


def test_history_page_renders_without_console_errors(page, shot):
    goto_app(page)
    set_language(page, "English")
    page.get_by_text("History", exact=True).first.click()
    page.wait_for_url("**/history")
    page.wait_for_timeout(1000)
    body = page.locator("body").inner_text()
    assert "History" in body
    assert "Create Demo Run" in body or "Run" in body
    hard = [error for error in getattr(page, "_uat_console_errors", [])
            if "favicon" not in error.lower()]
    assert not hard, "browser console errors: " + " | ".join(hard[:5])
