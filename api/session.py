"""Per-client workspace session (never a single global mutable workspace).

The Streamlit version keeps its state in ``st.session_state`` and a global
active-workspace pointer.  For a multi-tab/browser web service each browser gets
its own small session record on disk:

* ``viewing_run_id``  — the Run currently being inspected (read-only preview).
* ``editing_run_id``  — the Run an explicit edit action may modify.
* UI preferences (language/backend/model/prompt) used as *defaults* only.

Only identifiers and preferences are stored — never cases, requirements,
chat content or secrets.  Previewing history never changes the edit target.
"""
from __future__ import annotations

import re
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime

from uat_services import paths

_CLIENT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOCK = threading.RLock()
_SESSIONS: dict[str, "ClientSession"] = {}
_DIR = paths.OUTPUT_DIR / "_web_sessions"


def valid_client_id(value: str | None) -> str:
    text = str(value or "").strip()
    return text if _CLIENT_RE.match(text) else "default"


@dataclass
class ClientSession:
    client_id: str = "default"
    viewing_run_id: str = ""
    editing_run_id: str = ""
    language: str = "zh"
    backend: str = "codebuddy_cli"
    model: str = "hy4-preview"
    prompt_version: str = "H2"
    bank_v1: bool = True
    react: bool = False
    issue_agent: bool = False
    upload_id: str = ""
    preflight_job_id: str = ""
    updated_at: str = ""

    def touch(self) -> None:
        self.updated_at = datetime.now().astimezone().isoformat(timespec="seconds")

    def as_dict(self) -> dict:
        return asdict(self)


def _path(client_id: str):
    return _DIR / (client_id + ".json")


def load(client_id: str | None) -> ClientSession:
    client_id = valid_client_id(client_id)
    with _LOCK:
        cached = _SESSIONS.get(client_id)
        if cached is not None:
            return cached
    raw = paths.read_json(_path(client_id), {})
    session = ClientSession(client_id=client_id)
    if isinstance(raw, dict):
        for key in ("viewing_run_id", "editing_run_id", "language", "backend",
                    "model", "prompt_version", "upload_id", "preflight_job_id"):
            value = raw.get(key)
            if isinstance(value, str):
                setattr(session, key, value)
        for key in ("bank_v1", "react", "issue_agent"):
            if isinstance(raw.get(key), bool):
                setattr(session, key, raw[key])
        if isinstance(raw.get("updated_at"), str):
            session.updated_at = raw["updated_at"]
    with _LOCK:
        _SESSIONS[client_id] = session
    return session


def save(session: ClientSession) -> ClientSession:
    session.touch()
    with _LOCK:
        _SESSIONS[session.client_id] = session
    paths.atomic_write_json(_path(session.client_id), session.as_dict())
    return session


def clear(client_id: str, *, keep_preferences: bool = True) -> ClientSession:
    session = load(client_id)
    session.viewing_run_id = ""
    session.editing_run_id = ""
    if not keep_preferences:
        session = ClientSession(client_id=session.client_id)
    return save(session)
