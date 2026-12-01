"""Field-level Case operation audit and single-operation undo support.

Append-only sidecar beside the editable Case workspace.  It never rewrites
UAT_Final.xlsx and never deletes legacy audit rows.
"""
from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime

from . import case_store, paths

FILE_NAME = "case_operations.json"
SCHEMA = "BANK_UAT_CASE_OPERATIONS_V1"
CONTENT_FIELDS = (
    "scenario", "preconditions", "test_data", "steps", "expected",
    "test_type", "priority",
)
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
        return {"schema_version": SCHEMA, "run_id": run_id,
                "next_seq": 1, "operations": []}
    data.setdefault("operations", [])
    data.setdefault("next_seq", 1)
    return data


def _write(run_id: str, data: dict) -> None:
    data["updated_at"] = _stamp()
    paths.atomic_write_json(_path(run_id), data)


def canonical_row(row: dict | None) -> dict:
    row = row or {}
    columns = case_store.review_columns([row])
    out = {}
    for field in CONTENT_FIELDS:
        column = columns.get(field)
        out[field] = str(row.get(column, "") if column else
                         row.get(field, "")) or ""
    return out


def changed_fields(before: dict | None, after: dict | None) -> list[str]:
    a, b = canonical_row(before), canonical_row(after)
    return [field for field in CONTENT_FIELDS if a[field] != b[field]]


def record_operation(run_id: str, *, case_id: str, requirement_id: str = "",
                     source: str, action: str, before: dict | None,
                     after: dict | None, before_version: int = 0,
                     after_version: int = 0, revision_id: int | None = None,
                     undo_of: str = "", case_origin: str = "",
                     fields: list[str] | None = None,
                     proposal_id: str = "", detail: str = "",
                     user_input: str = "", result_status: str = "") -> dict | None:
    field_names = list(fields) if fields is not None else changed_fields(before, after)
    field_names = [field for field in field_names if field in CONTENT_FIELDS]
    if not field_names and action not in ("add", "ai_draft_request",
                                          "ai_draft_result", "workspace_supplement"):
        return None
    before_c, after_c = canonical_row(before), canonical_row(after)
    key = str(case_id or "").upper()
    with _LOCK:
        data = _load(run_id)
        seq = int(data.get("next_seq") or 1)
        operation = {
            "operation_id": "op_" + uuid.uuid4().hex,
            "seq": seq,
            "run_id": run_id,
            "case_id": key,
            "requirement_id": str(requirement_id or ""),
            "source": str(source or ""),
            "action": str(action or ""),
            "before_version": int(before_version or 0),
            "after_version": int(after_version or 0),
            "changed_fields": field_names,
            "before": {field: before_c.get(field, "") for field in field_names},
            "after": {field: after_c.get(field, "") for field in field_names},
            "at": _stamp(),
            "undone": False,
            "undone_at": "",
            "undo_operation_id": "",
            "undo_of": str(undo_of or ""),
            "revision_id": revision_id,
            "case_origin": str(case_origin or ""),
            "proposal_id": str(proposal_id or ""),
            "detail": str(detail or ""),
            "user_input": str(user_input or ""),
            "result_status": str(result_status or ""),
        }
        data["next_seq"] = seq + 1
        data["operations"].append(operation)
        _write(run_id, data)
    return operation


def list_operations(run_id: str, case_id: str = "", limit: int = 1000) -> list[dict]:
    with _LOCK:
        data = _load(run_id)
    operations = list(data.get("operations") or [])
    if case_id:
        key = str(case_id).upper()
        operations = [op for op in operations if str(op.get("case_id") or "") == key]
    operations.sort(key=lambda op: int(op.get("seq") or 0), reverse=True)
    return operations[:int(limit)]


def get_operation(run_id: str, operation_id: str) -> dict | None:
    with _LOCK:
        data = _load(run_id)
    return next((op for op in data.get("operations") or []
                 if str(op.get("operation_id")) == str(operation_id)), None)


def mark_undone(run_id: str, operation_id: str,
                undo_operation_id: str) -> dict:
    with _LOCK:
        data = _load(run_id)
        target = next((op for op in data.get("operations") or []
                       if str(op.get("operation_id")) == str(operation_id)), None)
        if target is None:
            raise ValueError("操作记录不存在。")
        if target.get("undone"):
            raise RuntimeError("OPERATION_ALREADY_UNDONE")
        target["undone"] = True
        target["undone_at"] = _stamp()
        target["undo_operation_id"] = str(undo_operation_id)
        _write(run_id, data)
    return target


def mark_proposal_undone(run_id: str, proposal_id: str,
                         undo_operation_id: str = "") -> int:
    """Mark the AI content operation that came from a saved proposal."""
    if not proposal_id:
        return 0
    changed = 0
    with _LOCK:
        data = _load(run_id)
        for operation in data.get("operations") or []:
            if (str(operation.get("proposal_id") or "") == str(proposal_id)
                    and not operation.get("undone")):
                operation["undone"] = True
                operation["undone_at"] = _stamp()
                operation["undo_operation_id"] = str(undo_operation_id or "")
                changed += 1
        if changed:
            _write(run_id, data)
    return changed


def record_undo_atomic(run_id: str, *, operation_id: str, case_id: str,                       requirement_id: str, before: dict, after: dict,
                       before_version: int, after_version: int,
                       revision_id: int | None, case_origin: str = "") -> dict:
    """Append the Undo row and mark its target in one atomic sidecar write."""
    fields = changed_fields(before, after)
    key = str(case_id or "").upper()
    with _LOCK:
        data = _load(run_id)
        target = next((op for op in data.get("operations") or []
                       if str(op.get("operation_id")) == str(operation_id)), None)
        if target is None:
            raise ValueError("操作记录不存在。")
        if target.get("undone"):
            raise RuntimeError("OPERATION_ALREADY_UNDONE")
        seq = int(data.get("next_seq") or 1)
        undo_id = "op_" + uuid.uuid4().hex
        before_c, after_c = canonical_row(before), canonical_row(after)
        operation = {
            "operation_id": undo_id, "seq": seq, "run_id": run_id,
            "case_id": key, "requirement_id": str(requirement_id or ""),
            "source": "Human", "action": "manual_undo",
            "before_version": int(before_version or 0),
            "after_version": int(after_version or 0),
            "changed_fields": fields,
            "before": {field: before_c.get(field, "") for field in fields},
            "after": {field: after_c.get(field, "") for field in fields},
            "at": _stamp(), "undone": False, "undone_at": "",
            "undo_operation_id": "", "undo_of": str(operation_id),
            "revision_id": revision_id, "case_origin": str(case_origin or ""),
        }
        target["undone"] = True
        target["undone_at"] = operation["at"]
        target["undo_operation_id"] = undo_id
        data["operations"].append(operation)
        data["next_seq"] = seq + 1
        _write(run_id, data)
    return operation


def effective_sources(run_id: str, case_id: str, original: dict,
                      current: dict, operations: list[dict] | None = None) -> list[str]:
    """Current field-level provenance, never historical edit counts."""
    key = str(case_id or "").upper()
    original_c, current_c = canonical_row(original), canonical_row(current)
    changed = [field for field in CONTENT_FIELDS
               if original_c.get(field, "") != current_c.get(field, "")]
    if not changed:
        return []
    if operations is None:
        operations = list_operations(run_id, case_id=key)
    operations = [op for op in operations
                  if str(op.get("case_id") or "").upper() == key]
    latest = {}
    for op in operations:
        if op.get("undone") or op.get("action") == "manual_undo":
            continue
        for field in op.get("changed_fields") or []:
            if field in latest:
                continue
            if str((op.get("after") or {}).get(field, "")) == current_c.get(field, ""):
                latest[field] = op
    sources = set()
    for field in changed:
        op = latest.get(field)
        if op:
            source = str(op.get("source") or "")
            if source in ("Human", "AI"):
                sources.add("Human Modified" if source == "Human" else "AI Modified")
    return [tag for tag in ("Human Modified", "AI Modified") if tag in sources]


def infer_legacy_sources(entry: dict, current: dict, original: dict) -> list[str]:
    current_c, original_c = canonical_row(current), canonical_row(original)
    if all(current_c.get(field, "") == original_c.get(field, "")
           for field in CONTENT_FIELDS):
        return []
    tag = str(entry.get("last_content_operation") or "")
    if tag in ("Human Modified", "AI Modified"):
        return [tag]
    counts = entry.get("provenance_counts") or {}
    found = [name for name in ("Human Modified", "AI Modified")
             if int(counts.get(name) or 0) > 0]
    if not found:
        found = [name for name in ("Human Modified", "AI Modified")
                 if name in (entry.get("provenance") or [])]
    return found


def legacy_audit(run_id: str, limit: int = 500) -> list[dict]:
    """Expose old revisions/events as read-only rows; never fabricate diffs."""
    folder = paths.run_folder(run_id)
    if folder is None:
        return []
    from src.uat_chat import memory
    op_revisions = {op.get("revision_id") for op in list_operations(run_id, limit=10000)
                    if op.get("revision_id") is not None}
    records = []
    if not (folder / "uat_chat" / "chat_history.db").is_file():
        return records
    try:
        revisions = memory.list_revisions(folder, limit=limit)
    except Exception:  # noqa: BLE001
        revisions = []
    for revision in revisions:
        if revision.get("id") in op_revisions:
            continue
        before = revision.get("before") or {}
        after = revision.get("after") or {}
        fields = changed_fields(before, after)
        action = str(revision.get("action") or "")
        if action == "human_review":
            cols = case_store.review_columns([before or after])
            col = cols.get("review_status")
            if col and str(before.get(col, "")) != str(after.get(col, "")):
                fields = ["review_status"]
        records.append({
            "operation_id": "rev-%s" % revision.get("id"),
            "seq": 0,
            "run_id": run_id,
            "case_id": str(revision.get("case_id") or ""),
            "requirement_id": "",
            "source": "Human" if action in ("human_review", "rollback") else "Legacy",
            "action": action,
            "before_version": 0,
            "after_version": 0,
            "changed_fields": fields,
            "before": ({field: (str(before.get(case_store.review_columns([before]).get("review_status") or "", ""))
                                if field == "review_status" else canonical_row(before).get(field, ""))
                        for field in fields}),
            "after": ({field: (str(after.get(case_store.review_columns([after]).get("review_status") or "", ""))
                               if field == "review_status" else canonical_row(after).get(field, ""))
                       for field in fields}),
            "at": str(revision.get("created_at") or ""),
            "undone": False,
            "undone_at": "",
            "undo_operation_id": "",
            "undo_of": "",
            "revision_id": revision.get("id"),
            "case_origin": "",
            "legacy": True,
            "undoable": False,
        })
    try:
        events = memory.list_events(folder, limit=limit)
    except Exception:  # noqa: BLE001
        events = []
    visible = {"draft_created", "discarded", "reverted", "restored",
               "human_review_risk_accepted", "review_version_saved"}
    for index, event in enumerate(events):
        event_type = str(event.get("event_type") or "")
        if event_type not in visible:
            continue
        records.append({
            "operation_id": "evt-%s-%s" % (event.get("created_at") or "", index),
            "seq": 0,
            "run_id": run_id,
            "case_id": str(event.get("case_id") or ""),
            "requirement_id": "",
            "source": "Human" if event_type == "human_review_risk_accepted" else "AI",
            "action": event_type,
            "before_version": 0,
            "after_version": 0,
            "changed_fields": [],
            "before": {},
            "after": {},
            "at": str(event.get("created_at") or ""),
            "undone": False,
            "undone_at": "",
            "undo_operation_id": "",
            "undo_of": "",
            "revision_id": None,
            "case_origin": "",
            "legacy": True,
            "undoable": False,
            "detail": str(event.get("detail") or ""),
        })
    return records


def _epoch(value: str) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def audit(run_id: str, case_id: str = "", limit: int = 500) -> list[dict]:
    operations = list_operations(run_id, case_id=case_id, limit=limit)
    for op in operations:
        op["legacy"] = False
        op["undoable"] = bool(op.get("source") in ("Human", "AI")
                              and not op.get("undone")
                              and op.get("action") in ("manual_edit", "ai_edit"))
    records = operations + [
        row for row in legacy_audit(run_id, limit=limit)
        if not case_id or str(row.get("case_id") or "").upper() == str(case_id).upper()
    ]
    records.sort(key=lambda item: (_epoch(item.get("at") or ""),
                                   int(item.get("seq") or 0)), reverse=True)
    return records[:int(limit)]
