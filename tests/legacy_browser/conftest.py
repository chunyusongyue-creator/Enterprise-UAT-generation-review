# -*- coding: utf-8 -*-
"""Shared Playwright fixtures for the real-browser checks.

Run from the project root, with the production Streamlit app already running:

    $env:UAT_BROWSER_URL = 'http://127.0.0.1:8501'
    $env:UAT_BROWSER_OUT = 'tests/browser/artifacts'
    .\\.venv\\Scripts\\python.exe -m pip install playwright
    .\\.venv\\Scripts\\python.exe -m playwright install msedge   # or rely on system Edge
    .\\.venv\\Scripts\\python.exe -m pytest tests/browser -v -s

These checks drive the REAL browser. They are intentionally NOT part of the
offline unit suite: AppTest cannot apply CSS or prove a real click.
"""
from __future__ import annotations

import os
import re

import pytest

BASE_URL = os.environ.get("UAT_BROWSER_URL", "http://127.0.0.1:8501")
OUT_DIR = os.environ.get("UAT_BROWSER_OUT", "tests/browser/artifacts")
BROWSER_CHANNEL = os.environ.get("UAT_BROWSER_CHANNEL", "msedge")
HEADLESS = os.environ.get("UAT_BROWSER_HEADLESS", "0") == "1"

CJK = re.compile(r"[\u3400-\u9fff]")


def _ensure_out():
    os.makedirs(OUT_DIR, exist_ok=True)
    return OUT_DIR


@pytest.fixture(scope="session")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel=BROWSER_CHANNEL, headless=HEADLESS)
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 1500, "height": 1000},
                                  locale="en-US")
    page = context.new_page()
    errors = []
    page.on("console", lambda msg: errors.append(msg.text)
            if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page._uat_console_errors = errors
    yield page
    context.close()


@pytest.fixture()
def shot(page):
    out = _ensure_out()

    def _shot(name):
        path = os.path.join(out, name)
        page.screenshot(path=path, full_page=True)
        return path

    return _shot


def goto_app(page):
    page.goto(BASE_URL, wait_until="networkidle")
    # Streamlit renders after the websocket connects.
    page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=60_000)
    page.wait_for_timeout(2500)


def set_language(page, label):
    """Pick 中文 / English in the sidebar language selectbox."""
    sidebar = page.locator('[data-testid="stSidebar"]')
    combo = sidebar.locator('[data-testid="stSelectbox"]').first
    combo.click()
    page.wait_for_timeout(400)
    option = page.get_by_role("option", name=label)
    option.click()
    page.wait_for_timeout(2500)


def assert_no_cjk_system_text(page, context_name):
    """Fail when the visible page contains developer-controlled CJK labels.

    Business data (user requirements, stored audit logs) may legitimately stay
    in the source language, so callers pass a `context_name` for the message.
    """
    body = page.locator('[data-testid="stAppViewContainer"]').inner_text()
    if CJK.search(body):
        raise AssertionError(
            f"CJK found in {context_name}; inspect the screenshot")
    return body
