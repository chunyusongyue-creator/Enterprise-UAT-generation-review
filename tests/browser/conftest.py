# -*- coding: utf-8 -*-
"""Real-browser checks for the current FastAPI + React V2 application."""
from __future__ import annotations

import os

import pytest

BASE_URL = os.environ.get("UAT_V2_URL", "http://127.0.0.1:8765")
HEADLESS = os.environ.get("UAT_BROWSER_HEADLESS", "1") == "1"
CHANNEL = os.environ.get("UAT_BROWSER_CHANNEL", "chromium")
OUT_DIR = os.environ.get("UAT_BROWSER_OUT", "tests/browser/artifacts")


@pytest.fixture(scope="session")
def browser():
    playwright = pytest.importorskip("playwright.sync_api")
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel=CHANNEL or None, headless=HEADLESS)
        yield browser
        browser.close()


@pytest.fixture()
def page(browser):
    context = browser.new_context(viewport={"width": 1440, "height": 1000},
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
    os.makedirs(OUT_DIR, exist_ok=True)

    def _shot(name):
        path = os.path.join(OUT_DIR, name)
        page.screenshot(path=path, full_page=True)
        return path

    return _shot


def goto_app(page):
    page.goto(BASE_URL, wait_until="networkidle", timeout=90_000)
    page.wait_for_function(
        "document.body && (document.body.innerText.includes('Workbench') "
        "|| document.body.innerText.includes('工作台'))", timeout=60_000)
    page.wait_for_timeout(800)


def set_language(page, label):
    page.get_by_text(label, exact=True).first.click()
    page.wait_for_timeout(1200)
