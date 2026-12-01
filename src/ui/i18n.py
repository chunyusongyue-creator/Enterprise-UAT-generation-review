# -*- coding: utf-8 -*-
"""Single deterministic i18n entry for the BANK AI-UAT production UI.

Contract
--------
* Language is internally ``zh`` / ``en`` (never '中文' / 'English'):
  use :func:`normalize_lang` for the session-state value.
* All developer-controlled UI text resolves through :func:`lookup` /
  :func:`t` against the deterministic locale catalogs in ``locales/``.
* No network / Argos / machine translation is required for a real English UI.
  Missing English keys are recorded in :func:`missing` so tests can fail on
  them instead of silently shipping Chinese.
* Business data (uploaded requirements, model scenarios, stored audit logs)
  is never passed through here.
"""
from __future__ import annotations

import json
from pathlib import Path

LANG_ZH = "zh"
LANG_EN = "en"

_LOCALES_DIR = Path(__file__).resolve().parent / "locales"


def _load_catalog(code: str) -> dict:
    path = _LOCALES_DIR / f"{code}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}


_CATALOG: dict[str, dict[str, str]] = {
    LANG_ZH: _load_catalog(LANG_ZH),
    LANG_EN: _load_catalog(LANG_EN),
}
_MISSING: dict[str, set] = {LANG_ZH: set(), LANG_EN: set()}


def normalize_lang(value) -> str:
    """Map any stored/legacy language value to ``zh`` or ``en``."""
    text = str(value or "").strip().lower()
    if text in ("en", "eng", "english", "en-us", "en_us", "en-gb"):
        return LANG_EN
    return LANG_ZH


def language_from_session(session_state) -> str:
    try:
        return normalize_lang((session_state or {}).get("ui_language", "中文"))
    except Exception:
        return LANG_ZH


def install(zh: dict | None = None, en: dict | None = None) -> None:
    """Merge the runtime legacy dictionaries over the loaded JSON catalogs."""
    if isinstance(zh, dict):
        _CATALOG[LANG_ZH].update({str(k): str(v) for k, v in zh.items()})
    if isinstance(en, dict):
        _CATALOG[LANG_EN].update({str(k): str(v) for k, v in en.items()})


def catalog(code: str) -> dict:
    return dict(_CATALOG[normalize_lang(code)])


def lookup(key, lang) -> str | None:
    """Return the translated string, ``key`` itself for Chinese, or None."""
    if not isinstance(key, str):
        return str(key)
    code = normalize_lang(lang)
    value = _CATALOG[code].get(key)
    if value is not None:
        return value
    if code == LANG_ZH:
        # Chinese source text is already the Chinese display text.
        return key
    _MISSING[LANG_EN].add(key)
    return None


def t(key, lang=None, **kwargs) -> str:
    value = lookup(key, lang)
    if value is None:
        value = str(key)
    if kwargs:
        try:
            value = value.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            pass
    return value


def missing(lang=None) -> set | dict:
    if lang is not None:
        return set(_MISSING[normalize_lang(lang)])
    return {code: set(values) for code, values in _MISSING.items()}


def reset_missing() -> None:
    for values in _MISSING.values():
        values.clear()


# Stable progress codes. The worker/job keeps its existing stage strings; the
# UI maps them to codes and renders the localized label. Adding a stage only
# needs an entry here plus a zh/en locale pair.
PROGRESS_CODES: dict[str, str] = {
    "准备检查需求…": "PRECHECK_STARTED",
    "正在启动需求检查…": "PRECHECK_STARTED",
    "读取文档并解析需求": "REQUIREMENT_EXTRACTION",
    "本地规则：检查每条需求能否写出确定的预期结果": "GAP_ANALYSIS",
    "模型语义复核：判断还有哪些隐性缺口（只提问）": "AI_ENHANCEMENT",
    "合并两层结果并整理澄清问题": "GAP_ANALYSIS",
    "完成": "COMPLETED",
    "失败": "FAILED",
    "Document Parsing": "REQUIREMENT_EXTRACTION",
    "Excel Output": "EXCEL_EXPORT",
    "Background job starting": "PRECHECK_STARTED",
}


def progress_code(stage) -> str | None:
    return PROGRESS_CODES.get(str(stage))


def progress_label(stage, lang=None) -> str:
    return t(str(stage), lang)
