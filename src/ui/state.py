# -*- coding: utf-8 -*-
"""UI-state contract for the BANK AI-UAT Streamlit app.

Separates UI state (language, history open, selected history Run, compact view)
from business state (Run/Job/Requirement/Case/Proposal/Review). UI state must
never be used as business authorization; the backend Run Guard and read-only
checks remain the source of truth.
"""
from __future__ import annotations

from datetime import datetime

# --- UI state keys -------------------------------------------------------
LANGUAGE = "ui_language"
COMPACT_DEMO = "ui_compact_demo"

HISTORY_OPEN = "_uat_history_panel_open"
HISTORY_USER_COLLAPSED = "_uat_history_user_collapsed"
HISTORY_SELECTED_CHANGED = "_uat_history_selected_changed"
HISTORY_LAST_SELECTION = "_uat_history_last_selection"
HISTORY_PICKER = "uat_chat_history_run_picker"
HISTORY_SENTINEL = "不查看历史 Run"

CHAT_PREFIX = "uat_chat"

# --- Widget keys ---------------------------------------------------------
# One logical control == one stable key. Mutually exclusive buttons must never
# share a key, and a label/state change must not change the stored value.
WIDGET_HISTORY_EXPAND = "uat_history_panel_expand"
WIDGET_HISTORY_COLLAPSE = "uat_history_panel_collapse"
WIDGET_HISTORY_COLLAPSE_SELECTED = "uat_history_collapse_button"
WIDGET_HISTORY_PICKER = HISTORY_PICKER

WIDGET_KEYS = {
    WIDGET_HISTORY_EXPAND,
    WIDGET_HISTORY_COLLAPSE,
    WIDGET_HISTORY_COLLAPSE_SELECTED,
    WIDGET_HISTORY_PICKER,
}

UI_DEFAULTS = {
    LANGUAGE: "中文",
    COMPACT_DEMO: True,
    HISTORY_OPEN: False,
    HISTORY_USER_COLLAPSED: False,
    HISTORY_PICKER: HISTORY_SENTINEL,
}


def ensure_defaults(session_state) -> None:
    """Initialise UI state once; never overwrite a user's choice."""
    for key, value in UI_DEFAULTS.items():
        session_state.setdefault(key, value)


def is_history_open(session_state) -> bool:
    return bool((session_state or {}).get(HISTORY_OPEN, False))


def open_history(session_state) -> None:
    session_state[HISTORY_OPEN] = True
    session_state[HISTORY_USER_COLLAPSED] = False


def close_history(session_state) -> None:
    session_state[HISTORY_OPEN] = False
    session_state[HISTORY_USER_COLLAPSED] = True


def selected_history_run(session_state) -> str:
    value = str((session_state or {}).get(HISTORY_PICKER) or HISTORY_SENTINEL)
    return "" if value == HISTORY_SENTINEL else value


def assert_unique_widget_keys() -> None:
    if len(WIDGET_KEYS) != len(set(WIDGET_KEYS)):
        raise AssertionError("duplicate widget keys")


def generation_elapsed_seconds(session_started, job_started, now=None):
    """Elapsed generation seconds from the persisted Job timestamp.

    ``session_started`` is only a fast path: a page refresh / new session must
    not reset the clock, so the Job's ``started_at`` is the fallback. Returns
    ``None`` when no valid timestamp exists.
    """
    started = session_started or str(job_started or "")
    if not started:
        return None
    try:
        current = now or datetime.now().astimezone()
        return max(0.0, (current - datetime.fromisoformat(started)).total_seconds())
    except (TypeError, ValueError):
        return None
