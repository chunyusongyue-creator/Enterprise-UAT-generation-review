"""Global model-request admission and stop control (V2-managed scope).

The control file is read at every model request boundary by
``src/llm/request_gate.py`` (only for V2-launched processes) and by every
in-process AI endpoint.  Streamlit's standalone launch is not gated unless the
shared environment builder is explicitly asked to enable the gate.
"""
from __future__ import annotations

import threading
from datetime import datetime
from typing import Mapping

from . import paths

_LOCK = threading.RLock()
DEFAULTS = {
    "schema": 1,
    "models_blocked": False,
    "block_reason": "",
    "stopped_at": "",
    "updated_at": "",
    "concurrency_limit": 2,
    "codebuddy_limit": 1,
    "task_time_limit_minutes": 0,
}


class ModelBlockedError(RuntimeError):
    """Raised before a model request when the operator stopped model traffic."""

    code = "MODEL_REQUESTS_BLOCKED"


def control_path():
    return paths.OUTPUT_DIR / "_web_control.json"


def load() -> dict:
    with _LOCK:
        data = paths.read_json(control_path(), {})
        result = dict(DEFAULTS)
        if isinstance(data, dict):
            for key, default in DEFAULTS.items():
                value = data.get(key, default)
                if isinstance(default, bool):
                    result[key] = bool(value)
                elif isinstance(default, int):
                    try:
                        result[key] = int(value)
                    except (TypeError, ValueError):
                        result[key] = default
                else:
                    result[key] = str(value or "")
        result["concurrency_limit"] = min(2, max(1, int(result["concurrency_limit"])))
        result["codebuddy_limit"] = min(1, max(0, int(result["codebuddy_limit"])))
        result["task_time_limit_minutes"] = max(0, int(result["task_time_limit_minutes"]))
        return result


def save(patch: Mapping) -> dict:
    with _LOCK:
        data = load()
        for key, value in dict(patch).items():
            if key in DEFAULTS:
                data[key] = value
        data["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
        paths.atomic_write_json(control_path(), data)
        return data


def block(reason: str = "", *, stop_scope: str = "all") -> dict:
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    return save({"models_blocked": True, "block_reason": str(reason or "")[:500],
                 "stopped_at": now, "stop_scope": stop_scope})


def allow() -> dict:
    return save({"models_blocked": False, "block_reason": "", "stopped_at": ""})


def set_limits(*, concurrency_limit: int | None = None,
               codebuddy_limit: int | None = None,
               task_time_limit_minutes: int | None = None) -> dict:
    patch = {}
    if concurrency_limit is not None:
        patch["concurrency_limit"] = min(2, max(1, int(concurrency_limit)))
    if codebuddy_limit is not None:
        patch["codebuddy_limit"] = min(1, max(0, int(codebuddy_limit)))
    if task_time_limit_minutes is not None:
        patch["task_time_limit_minutes"] = max(0, int(task_time_limit_minutes))
    return save(patch)


def require_models_allowed() -> None:
    state = load()
    if state["models_blocked"]:
        raise ModelBlockedError(
            "模型请求已被全局停止：" + (state.get("block_reason") or "operator stop"))


def admission_env() -> dict:
    """Environment for V2-spawned pipelines: gate every model call by file."""
    return {"UAT_REQUEST_GATE": "1",
            "UAT_MODEL_ADMISSION_FILE": str(control_path())}


def snapshot() -> dict:
    state = load()
    return {
        "models_blocked": state["models_blocked"],
        "block_reason": state["block_reason"],
        "stopped_at": state["stopped_at"],
        "updated_at": state["updated_at"],
        "concurrency_limit": state["concurrency_limit"],
        "codebuddy_limit": state["codebuddy_limit"],
        "task_time_limit_minutes": state["task_time_limit_minutes"],
    }
