"""Case provenance, content versions and independent audit states.

Stored beside the existing workspace, never in the original UAT_Final.xlsx.
The original generation quality is immutable; this sidecar records changes to
the editable workspace only.
"""
from __future__ import annotations

import json
from datetime import datetime

from . import paths

FILE_NAME = "case_metadata.json"
SCHEMA = "BANK_UAT_CASE_METADATA_V1"
_FINAL_ROWS_CACHE: dict[str, dict] = {}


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
        return {"schema_version": SCHEMA, "run_id": run_id, "cases": {}, "deleted": {}}
    data.setdefault("cases", {})
    data.setdefault("deleted", {})
    return data


def _write(run_id: str, data: dict) -> None:
    data["updated_at"] = _stamp()
    paths.atomic_write_json(_path(run_id), data)


def _case_id(row: dict) -> str:
    for key in ("Test Case ID", "Case ID", "case_id", "AI Test Case ID"):
        value = str(row.get(key) or "").strip()
        if value:
            return value.upper()
    return ""


def _human_status(row: dict) -> str:
    for key in ("Review Status", "审核状态", "review_status"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    return "待审核"


def _origin_for(case_id: str) -> str:
    return "Human Added" if case_id.upper().startswith("MANUAL-TC-") else "AI Generated"


def _new_entry(case_id: str, row: dict) -> dict:
    origin = _origin_for(case_id)
    from . import case_operations
    return {
        "case_id": case_id,
        "original_origin": origin,
        "original_content": case_operations.canonical_row(row),
        "provenance": [origin],
        "provenance_counts": {origin: 1},
        "content_version": 1,
        "last_content_operation": origin,
        # Never infer PASS from the mere existence of a case.  An original
        # per-case audit artifact must prove it; otherwise it is Unreviewed.
        "ai_review_status": "Unreviewed",
        "ai_review_result": "",
        "ai_review_source": "",
        "ai_review_sha256": "",
        "ai_review_version": 0,
        "human_review_status": _human_status(row),
        "human_review_version": 1,
        "human_review_history": [{"status": _human_status(row), "content_version": 1,
                                  "at": _stamp(), "source": "initial"}],
        "updated_at": _stamp(),
    }


def _original_review(run_id: str, case_id: str) -> tuple[str, str]:
    """Read the original per-case audit; prefer strict evidence V1.

    A V2 semantic/AC-attribution PASS must never be treated as strict evidence
    proof.  When both layers exist, FAIL wins, then NEEDS_EVIDENCE, then PASS.
    """
    folder = paths.run_folder(run_id)
    if folder is None:
        return "", ""
    evidence = paths.read_json(folder / "bank_v1" / "case_evidence.json", {}) or {}
    final = evidence.get("final") if isinstance(evidence, dict) else None
    if isinstance(final, dict):
        for item in final.get("case_results") or []:
            if str(item.get("case_id") or "").upper() == case_id.upper():
                v1 = str(item.get("status") or "").upper()
                v2 = str(item.get("status_v2") or "").upper()
                if "FAIL" in (v1, v2):
                    return "Verified", "ORIGINAL_PIPELINE_FAIL"
                if "NEEDS_EVIDENCE" in (v1, v2):
                    return "Verified", "ORIGINAL_PIPELINE_NEEDS_EVIDENCE"
                if v1 == "PASS" and v2 == "PASS":
                    return "Verified", "ORIGINAL_PIPELINE_PASS"
                return "Verified", "ORIGINAL_PIPELINE_%s" % (v1 or v2 or "UNREVIEWED")
    validation = paths.read_json(folder / "bank_v1" / "final_validation.json", {}) or {}
    for item in validation.get("case_results") or []:
        if str(item.get("case_id") or "").upper() == case_id.upper():
            status = str(item.get("status") or "").upper()
            if status == "PASS":
                return "Verified", "ORIGINAL_PIPELINE_PASS"
            if status in ("FAIL", "NEEDS_EVIDENCE"):
                return "Verified", "ORIGINAL_PIPELINE_%s" % status
            return "Verified", "ORIGINAL_PIPELINE_%s" % status
    return "", ""


def _original_row_from_final(run_id: str, case_id: str) -> dict:
    cache = _FINAL_ROWS_CACHE.get(run_id)
    if cache is None:
        cache = {}
        try:
            from . import case_store
            final = case_store.final_excel(run_id)
            if final is not None:
                _, rows = case_store.read_workbook(final)
                columns = case_store.review_columns(rows)
                column = columns.get("case_id")
                for row in rows:
                    key = str(row.get(column) or "").strip().upper() if column else ""
                    if key:
                        cache[key] = row
        except Exception:  # noqa: BLE001
            cache = {}
        _FINAL_ROWS_CACHE[run_id] = cache
    return cache.get(str(case_id).upper()) or {}


def original_row(run_id: str, case_id: str, row: dict | None = None) -> dict:
    entry = get(run_id, case_id)
    cached = entry.get("original_content") if isinstance(entry, dict) else None
    if isinstance(cached, dict) and cached:
        return cached
    from_final = _original_row_from_final(run_id, case_id)
    if from_final:
        return from_final
    from . import case_operations
    return case_operations.canonical_row(row or {})


def current_provenance(run_id: str, case_id: str, row: dict,
                       entry: dict | None = None,
                       operations: list[dict] | None = None) -> list[str]:
    """Provenance of the CURRENT content, not the edit history."""
    entry = entry if isinstance(entry, dict) and entry else get(run_id, case_id)
    origin = str(entry.get("original_origin") or
                 ("Human Added" if str(case_id).upper().startswith("MANUAL-TC-")
                  else "AI Generated"))
    if origin == "Human Added":
        return ["Human Added"]
    original = original_row(run_id, case_id, row)
    from . import case_operations
    sources = case_operations.effective_sources(
        run_id, case_id, original, row, operations=operations)
    if not sources:
        sources = case_operations.infer_legacy_sources(entry, row, original)
    if sources:
        return sources
    current = case_operations.canonical_row(row)
    original_c = case_operations.canonical_row(original)
    if any(current.get(field, "") != original_c.get(field, "")
           for field in case_operations.CONTENT_FIELDS):
        return [origin]
    return [origin]


def restore_original_review_if_exact(run_id: str, case_id: str,
                                     row: dict) -> dict:
    """Reuse original AI evidence only when current content equals original."""
    original = original_row(run_id, case_id, row)
    from . import case_operations
    if case_operations.canonical_row(original) != case_operations.canonical_row(row):
        return {}
    status, result = _original_review(run_id, case_id)
    if not status:
        return {}
    data = _load(run_id)
    entry = data["cases"].get(str(case_id).upper())
    if not entry:
        return {}
    entry["ai_review_status"] = status
    entry["ai_review_result"] = result
    entry["ai_review_source"] = "ORIGINAL_CONTENT_REUSED"
    entry["ai_review_version"] = int(entry.get("content_version") or 0)
    entry["ai_valid"] = bool(status == "Verified" and "FAIL" not in result.upper()
                             and "NEEDS" not in result.upper())
    entry["updated_at"] = _stamp()
    _write(run_id, data)
    return entry


def ensure(run_id: str, rows: list[dict], *, persist: bool = True) -> dict:
    data = _load(run_id)
    changed = False
    for row in rows or []:
        case_id = _case_id(row)
        if case_id and case_id not in data["cases"]:
            entry = _new_entry(case_id, row)
            status, result = _original_review(run_id, case_id)
            if status:
                entry["ai_review_status"] = status
                entry["ai_review_result"] = result
            data["cases"][case_id] = entry
            changed = True
        elif case_id:
            entry = data["cases"][case_id]
            if not entry.get("original_content"):
                from . import case_operations
                entry["original_content"] = case_operations.canonical_row(
                    _original_row_from_final(run_id, case_id) or row)
                changed = True
    if changed and persist:
        _write(run_id, data)
    return data


def get(run_id: str, case_id: str) -> dict:
    data = _load(run_id)
    return data["cases"].get(str(case_id).upper()) or {}


def is_human_added(run_id: str, case_id: str, rows: list[dict] | None = None) -> bool:
    entry = get(run_id, case_id)
    if entry:
        return str(entry.get("original_origin") or "") == "Human Added"
    if rows:
        for row in rows:
            if _case_id(row) == str(case_id).upper():
                return _origin_for(str(case_id)) == "Human Added"
    return str(case_id).upper().startswith("MANUAL-TC-")


def _append(entry: dict, operation: str) -> None:
    counts = entry.setdefault("provenance_counts", {})
    counts[operation] = int(counts.get(operation) or 0) + 1
    if operation not in (entry.get("provenance") or []):
        entry.setdefault("provenance", []).append(operation)


def human_content_changed(run_id: str, case_id: str, before: dict, after: dict) -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    if key not in data["cases"]:
        entry = _new_entry(key, before)
        status, result = _original_review(run_id, key)
        if status:
            entry["ai_review_status"] = status
            entry["ai_review_result"] = result
        data["cases"][key] = entry
    entry = data["cases"][key]
    _append(entry, "Human Modified")
    entry["content_version"] = int(entry.get("content_version") or 1) + 1
    entry["last_content_operation"] = "Human Modified"
    if entry.get("ai_review_status") not in ("Unreviewed",):
        entry["ai_review_status"] = "Not Re-reviewed"
    entry["ai_valid"] = False
    entry["human_review_status"] = "待审核"
    entry.setdefault("human_review_history", []).append({
        "status": "待审核", "content_version": entry["content_version"],
        "at": _stamp(), "source": "content_changed",
        "previous_status": _human_status(before)})
    entry["updated_at"] = _stamp()
    _write(run_id, data)
    return entry


def human_review_changed(run_id: str, case_id: str, status: str) -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    if key not in data["cases"]:
        entry = _new_entry(key, {})
        ai_status, ai_result = _original_review(run_id, key)
        if ai_status:
            entry["ai_review_status"] = ai_status
            entry["ai_review_result"] = ai_result
        data["cases"][key] = entry
    entry = data["cases"][key]
    entry["human_review_status"] = str(status)
    entry["human_review_version"] = int(entry.get("content_version") or 1)
    entry.setdefault("human_review_history", []).append({
        "status": str(status), "content_version": entry["human_review_version"],
        "at": _stamp(), "source": "human_review"})
    entry["updated_at"] = _stamp()
    _write(run_id, data)
    return entry


def set_proposal_operation(run_id: str, proposal_id: str, operation: str) -> None:
    data = _load(run_id)
    data.setdefault("proposal_operations", {})[str(proposal_id)] = str(operation)
    _write(run_id, data)


def mark_ai_saved(run_id: str, *, case_id: str, proposal: dict, row: dict,
                 human_review_accepted: bool = False) -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    before = proposal.get("before") if isinstance(proposal.get("before"), dict) else {}
    was_new = key not in data["cases"]
    action = str(proposal.get("action") or "edit")
    entry = data["cases"].setdefault(key, _new_entry(key, before or row))
    if action == "add" and was_new:
        # AI-created cases must not inherit the Human Added guard from the
        # local MANUAL-TC naming convention.
        entry["original_origin"] = "AI Added"
        entry["provenance"] = ["AI Added"]
        entry["provenance_counts"] = {"AI Added": 1}
    operation = str((data.get("proposal_operations") or {}).get(str(proposal.get("id") or ""))
                    or ("AI Added" if action == "add" else "AI Modified"))
    if not (action == "add" and was_new and operation == "AI Added"):
        _append(entry, operation)
    entry["content_version"] = int(entry.get("content_version") or 1) + 1
    entry["last_content_operation"] = operation
    review = proposal.get("_local_review") if isinstance(proposal.get("_local_review"), dict) else {}
    # Local Review is not the independent semantic Reviewer.  A saved draft is
    # a candidate workspace version awaiting human review, not a new AI PASS.
    entry["ai_review_status"] = "Not Re-reviewed"
    entry["ai_review_result"] = str(review.get("decision") or "")
    entry["ai_review_source"] = "LOCAL_REVIEW_ONLY"
    entry["ai_review_sha256"] = str(review.get("draft_sha256") or "")
    entry["ai_review_version"] = entry["content_version"]
    entry["ai_valid"] = False
    entry["human_review_status"] = "待审核"
    entry["human_review_version"] = entry["content_version"]
    if human_review_accepted:
        entry["risk_acceptance"] = {
            "mode": "NEED_HUMAN_ACCEPTED",
            "candidate_class": str(review.get("candidate_class") or ""),
            "decision": str(review.get("decision") or ""),
            "accepted_at": _stamp(),
            "not_human_confirmed": True,
        }
    entry.setdefault("human_review_history", []).append({
        "status": "待审核", "content_version": entry["content_version"],
        "at": _stamp(), "source": "ai_content_saved"})
    entry["updated_at"] = _stamp()
    _write(run_id, data)
    return entry


def mark_ai_undo(run_id: str, case_id: str, before: dict, after: dict) -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    entry = data["cases"].get(key) or _new_entry(key, before)
    data["cases"][key] = entry
    entry["content_version"] = int(entry.get("content_version") or 1) + 1
    entry["last_content_operation"] = "AI Undo"
    entry["ai_review_status"] = "Not Re-reviewed"
    entry["ai_review_result"] = ""
    entry["ai_valid"] = False
    entry["human_review_status"] = "待审核"
    entry.setdefault("human_review_history", []).append({
        "status": "待审核", "content_version": entry["content_version"],
        "at": _stamp(), "source": "ai_undo"})
    entry["updated_at"] = _stamp()
    _write(run_id, data)
    return entry


def mark_rollback(run_id: str, case_id: str, operation: str = "Rollback") -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    entry = data["cases"].setdefault(key, _new_entry(key, {}))
    entry["content_version"] = int(entry.get("content_version") or 1) + 1
    entry["last_content_operation"] = operation
    entry["ai_review_status"] = "Not Re-reviewed"
    entry["ai_review_result"] = ""
    entry["ai_valid"] = False
    entry["human_review_status"] = "待审核"
    entry.setdefault("human_review_history", []).append({
        "status": "待审核", "content_version": entry["content_version"],
        "at": _stamp(), "source": "rollback"})
    entry["updated_at"] = _stamp()
    _write(run_id, data)
    return entry


def list_deleted(run_id: str) -> list[dict]:
    data = _load(run_id)
    rows = []
    for key, item in (data.get("deleted") or {}).items():
        if not isinstance(item, dict):
            continue
        rows.append({"case_id": key, "deleted_at": item.get("deleted_at") or "",
                     "reason": item.get("reason") or "",
                     "row": item.get("row") or {},
                     "original_origin": (item.get("metadata") or {}).get("original_origin") or "",
                     "provenance": (item.get("metadata") or {}).get("provenance") or []})
    rows.sort(key=lambda item: str(item.get("deleted_at") or ""), reverse=True)
    return rows


def delete_case(run_id: str, case_id: str, row: dict, reason: str = "manual") -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    entry = data["cases"].get(key) or _new_entry(key, row)
    data["cases"][key] = entry
    data["deleted"][key] = {"case_id": key, "row": row, "metadata": entry,
                            "deleted_at": _stamp(), "reason": reason}
    _write(run_id, data)
    return data["deleted"][key]


def restore_case(run_id: str, case_id: str) -> dict:
    data = _load(run_id)
    key = str(case_id).upper()
    tomb = data["deleted"].pop(key, None)
    if not tomb:
        raise ValueError("没有可恢复的已删除案例。")
    data["cases"][key] = tomb.get("metadata") or _new_entry(key, tomb.get("row") or {})
    _write(run_id, data)
    return {"row": tomb.get("row") or {}, "metadata": data["cases"][key],
            "case_id": key, "deleted_at": tomb.get("deleted_at")}


def summary(run_id: str) -> dict:
    data = _load(run_id)
    cases = data.get("cases") or {}
    counts = {"Verified": 0, "Not Re-reviewed": 0, "Unreviewed": 0, "Stale": 0}
    pass_count = 0
    for entry in cases.values():
        status = str(entry.get("ai_review_status") or "Unreviewed")
        if status not in counts:
            counts[status] = 0
        counts[status] += 1
        if status == "Verified" and entry.get("ai_review_result") == "LOCAL_REVIEW_PASSED":
            pass_count += 1
    return {"cases": len(cases), "ai_status_counts": counts,
            "ai_valid_samples": counts.get("Verified", 0),
            "ai_pass_samples": pass_count,
            "deleted": len(data.get("deleted") or {})}
