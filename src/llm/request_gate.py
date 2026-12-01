"""Model-request admission gate used by V2-launched pipelines.

A gate check runs immediately before every ``generate_structured`` call, so the
global Stop also covers retries and later calls, not only a front-end flag.
When ``UAT_REQUEST_GATE`` is absent (e.g. a plain Streamlit launch) every call
is allowed, preserving the original behaviour.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


class ModelRequestsBlocked(RuntimeError):
    """A technical stop; never a business PASS/FAIL."""

    code = "MODEL_REQUESTS_BLOCKED"


def _read(path: str) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, UnicodeError):
        return {}
    return data if isinstance(data, dict) else {}


def ensure_request_allowed() -> None:
    if str(os.getenv("UAT_REQUEST_GATE", "")).strip() not in ("1", "true", "TRUE"):
        return
    stop_file = str(os.getenv("UAT_TASK_STOP_FILE", "")).strip()
    if stop_file and Path(stop_file).exists():
        raise ModelRequestsBlocked(
            "任务已被操作员停止；本次模型请求未发送。")
    admission = str(os.getenv("UAT_MODEL_ADMISSION_FILE", "")).strip()
    if not admission:
        return
    state = _read(admission)
    if state.get("models_blocked"):
        reason = str(state.get("block_reason") or "operator stop")
        raise ModelRequestsBlocked("全局模型请求已停止：" + reason)


class GatedClient:
    """Transparent wrapper: gate first, then delegate to the real client."""

    def __init__(self, inner) -> None:
        self._inner = inner

    def generate_structured(self, prompt, schema):
        ensure_request_allowed()
        return self._inner.generate_structured(prompt, schema)

    def __getattr__(self, name):
        return getattr(self._inner, name)
