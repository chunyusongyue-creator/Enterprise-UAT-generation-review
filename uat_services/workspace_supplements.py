"""Run-scoped, user-confirmed requirement supplements for post-generation edits.

Supplements are not written into Requirements_Base.json, Enhanced, Verified or
the original generation evidence.  They are stored beside the editable
workspace and only become edit context after an explicit user confirmation.
"""
from __future__ import annotations

import threading
import uuid
from datetime import datetime

from . import paths

FILE_NAME = "requirement_supplements.json"
SCHEMA = "BANK_UAT_WORKSPACE_SUPPLEMENTS_V1"
_LOCK = threading.RLock()


def _stamp() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _path(run_id: str):
    folder = paths.run_folder(run_id)
    if folder is None:
        raise ValueError("Run 不存在：%s" % run_id)
    return folder / "uat_chat" / FILE_NAME


def _load(run_id: str) -> dict:
    data = paths.read_json(_path(run_id), {})
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA:
        return {"schema_version": SCHEMA, "run_id": run_id, "items": []}
    data.setdefault("items", [])
    return data


def _write(run_id: str, data: dict) -> None:
    data["updated_at"] = _stamp()
    paths.atomic_write_json(_path(run_id), data)


def add(run_id: str, *, requirement_id: str, case_id: str, text: str,
        source: str = "USER_CONFIRMED") -> dict:
    text = str(text or "").strip()
    if not text:
        raise ValueError("补充业务事实不能为空。")
    with _LOCK:
        data = _load(run_id)
        item = {
            "supplement_id": "sup_" + uuid.uuid4().hex,
            "run_id": run_id,
            "requirement_id": str(requirement_id or "").strip().upper(),
            "case_id": str(case_id or "").strip().upper(),
            "text": text[:4000],
            "source": source,
            "status": "CONFIRMED",
            "created_at": _stamp(),
        }
        data["items"].append(item)
        _write(run_id, data)
    return item


def list_for_requirement(run_id: str, requirement_id: str) -> list[dict]:
    rid = str(requirement_id or "").strip().upper()
    with _LOCK:
        data = _load(run_id)
    return [dict(item) for item in data.get("items") or []
            if str(item.get("requirement_id") or "").upper() == rid
            and str(item.get("status") or "") == "CONFIRMED"]


def list_all(run_id: str) -> list[dict]:
    with _LOCK:
        data = _load(run_id)
    return [dict(item) for item in data.get("items") or []]
