"""Case management: paginated read, manual edits, review versions, AI drafts."""
from __future__ import annotations

import threading
from pathlib import Path

from fastapi import APIRouter

from uat_services import case_meta, case_operations, case_store, paths, run_index

from .. import deps, errors
from ..schemas import (CasePatchIn, CasePayloadIn, CaseSaveIn, DraftReviewIn,
                       RegenerateIn, WorkspaceSupplementIn)

router = APIRouter(prefix="/api/runs/{run_id}/cases", tags=["cases"])

_LOCK = threading.RLock()
_UNDO_LOCK = threading.RLock()
_ROWS_CACHE: dict[str, tuple[tuple, list[dict], list[str]]] = {}


def _workspace_rows(run_id: str) -> tuple[list[dict], str]:
    """Current workbench rows for this Run (workspace draft first, then Final)."""
    from src.uat_chat import memory
    folder = deps.require_run(run_id)
    workspace_file = folder / "uat_chat" / "case_workspace.json"
    try:
        rows = memory.load_case_workspace(folder)
        # An existing workspace file with [] means the user deleted every case;
        # it must NOT silently fall back to the original Final workbook.
        if workspace_file.is_file() and isinstance(rows, list):
            return case_store.ensure_review_fields(rows), "workspace"
        if isinstance(rows, list) and rows:
            return case_store.ensure_review_fields(rows), "workspace"
    except Exception:  # noqa: BLE001 - a legacy/invalid workspace falls back to Final
        pass
    final = case_store.final_excel(run_id)
    if final is None:
        return [], "none"
    key = str(final)
    try:
        stat = final.stat()
        signature = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        signature = (0, 0)
    with _LOCK:
        cached = _ROWS_CACHE.get(key)
        if cached and cached[0] == signature:
            return [dict(row) for row in cached[1]], "final"
    headers, rows = case_store.read_workbook(final)
    rows = case_store.ensure_review_fields(rows)
    with _LOCK:
        _ROWS_CACHE[key] = (signature, rows, headers)
    return [dict(row) for row in rows], "final"


def _persist(run_id: str, rows: list[dict], event_type: str, case_id: str,
             detail: str = "") -> str:
    from src.uat_chat import memory
    folder = deps.require_run(run_id)
    memory.save_case_workspace(folder, rows)
    memory.record_event(folder, event_type, detail=detail, case_id=case_id)
    _ROWS_CACHE.pop(str(case_store.final_excel(run_id) or ""), None)
    return case_store.rows_hash(rows)


def _require_editable(run_id: str, session) -> Path:
    # Manual (non-AI) edits stay available for legacy Runs without a
    # manifest; AI operations separately require the locked Run scope.
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    if case_store.review_directory(run_id) is None:
        raise errors.conflict("该 Run 没有可验证的 Final Excel，不能修改案例。", "NO_FINAL_EXCEL")
    return deps.require_run(run_id)


def _case_id_column(rows: list[dict]) -> str:
    columns = case_store.review_columns(rows)
    if not columns.get("case_id"):
        raise errors.conflict("案例表缺少 Case ID 列，无法定位案例。", "NO_CASE_ID_COLUMN")
    return columns["case_id"]


def _requirement_index(run_id: str) -> dict:
    return {item["requirement_id"]: item for item in run_index.requirements(run_id)}


def _ac_claims(run_id: str) -> dict:
    folder = deps.require_run(run_id)
    payload = paths.read_json(folder / "bank_v1" / "ac_ref.json", {}) or {}
    claims = payload.get("cases") if isinstance(payload, dict) else {}
    return claims if isinstance(claims, dict) else {}


def _governed_classification(run_id: str) -> dict:
    folder = deps.require_run(run_id)
    payload = paths.read_json(
        folder / "repair_loop" / "final_classification.json", {}) or {}
    cases = payload.get("cases") if isinstance(payload, dict) else {}
    return cases if isinstance(cases, dict) else {}


def _enrich(rows: list[dict], run_id: str) -> list[dict]:
    columns = case_store.review_columns(rows)
    requirements = _requirement_index(run_id)
    claims = _ac_claims(run_id)
    governed = _governed_classification(run_id)
    try:
        metadata = case_meta.ensure(run_id, rows, persist=False)["cases"]
    except Exception:  # noqa: BLE001 - metadata must not break reading cases
        metadata = {}
    try:
        operations = case_operations.list_operations(run_id, limit=10000)
    except Exception:  # noqa: BLE001
        operations = []
    enriched = []
    for index, row in enumerate(rows, 1):
        case_id_column = columns.get("case_id")
        requirement_column = columns.get("requirement_id")
        case_id = str(row.get(case_id_column) or "").strip() if case_id_column else ""
        requirement_id = str(row.get(requirement_column) or "").strip() if requirement_column else ""
        requirement = requirements.get(requirement_id) or {}
        claim = claims.get(case_id) if case_id else None
        item = {
            "index": index,
            "case_id": case_id,
            "requirement_id": requirement_id,
            "requirement_title": requirement.get("title", ""),
            "requirement_acs": requirement.get("acceptance_criteria", []),
            "ac_ref": str((claim or {}).get("ac_ref") or ""),
            "ac_reason": str((claim or {}).get("ac_reason") or ""),
            "fields": row,
        }
        meta = metadata.get(case_id) or {}
        try:
            current_provenance = case_meta.current_provenance(
                run_id, case_id, row, entry=meta, operations=operations)
        except Exception:  # noqa: BLE001
            current_provenance = list(meta.get("provenance") or [])
        item.update({
            "original_origin": str(meta.get("original_origin") or
                                   ("Human Added" if case_id.upper().startswith("MANUAL-TC-")
                                    else "AI Generated")),
            "provenance": current_provenance,
            "provenance_counts": {tag: 1 for tag in current_provenance},
            "last_content_operation": str(meta.get("last_content_operation") or ""),
            "content_version": meta.get("content_version"),
            "ai_review_status": str(meta.get("ai_review_status") or "Unreviewed"),
            "ai_review_result": str(meta.get("ai_review_result") or ""),
            "human_review_status": str(meta.get("human_review_status")
                                       or row.get(columns.get("review_status") or "", "")),
            "ai_review_version": meta.get("ai_review_version"),
            "human_review_version": meta.get("human_review_version"),
            "ai_edit_allowed": str(meta.get("original_origin") or "") != "Human Added",
        })
        governed_row = governed.get(case_id) or {}
        item.update({
            "governed_classification": str(
                governed_row.get("classification") or ""),
            "governed_classification_reason": str(
                governed_row.get("classification_reason") or ""),
            "governed_rounds": governed_row.get("rounds") or [],
            "governed_not_run_rounds": governed_row.get("not_run_rounds") or [],
            "final_case_version": str(
                governed_row.get("final_case_version") or ""),
            "legal_version": str(governed_row.get("legal_version") or ""),
            "locked_pass_version": str(
                governed_row.get("locked_version") or ""),
            "governed_manual_review": bool(
                governed_row.get("manual_review")),
        })
        for canonical in ("scenario", "preconditions", "test_data", "steps", "expected",
                          "test_type", "priority", "review_status"):
            column = columns.get(canonical)
            item[canonical] = row.get(column, "") if column else ""
        enriched.append(item)
    return enriched


@router.get("")
def list_cases(run_id: str, page: int = 1, page_size: int = 20, search: str = "",
               requirement_id: str = "", review_status: str = "",
               source: str = "") -> dict:
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    rows, used_source = _workspace_rows(run_id)
    items = _enrich(rows, run_id)
    if search:
        needle = search.strip().casefold()
        items = [item for item in items
                 if any(needle in str(value).casefold()
                        for value in (item["case_id"], item["requirement_id"],
                                      item["scenario"], item["expected"]))]
    if requirement_id:
        items = [item for item in items if item["requirement_id"] == requirement_id]
    if review_status:
        items = [item for item in items if str(item["review_status"]) == review_status]
    total = len(items)
    start = (page - 1) * page_size
    final = case_store.final_excel(run_id)
    signature = paths.file_signature(final) if final else {"size": 0, "mtime_ns": 0}
    rows_digest = case_store.rows_hash(rows) if rows else ""
    return {
        "run_id": run_id, "items": items[start:start + page_size], "total": total,
        "page": page, "page_size": page_size, "source": used_source,
        "columns": list(rows[0].keys()) if rows else [],
        "rows_hash": rows_digest,
        "data_version": paths.version_token(total, signature["size"],
                                            signature["mtime_ns"], rows_digest),
        "review": {
            "latest_version": (case_store.latest_review_file(run_id).name
                               if case_store.latest_review_file(run_id) else ""),
            "versions": len(case_store.list_review_versions(run_id)),
            "editable": case_store.review_directory(run_id) is not None,
        },
    }


@router.post("/save")
def save_review(run_id: str, payload: CaseSaveIn, session: deps.SessionDep) -> dict:
    """Explicitly write the next review version (never UAT_Final.xlsx)."""
    _require_editable(run_id, session)
    rows, _ = _workspace_rows(run_id)
    current_hash = case_store.rows_hash(rows)
    if payload.expected_rows_hash and payload.expected_rows_hash != current_hash:
        raise errors.conflict("案例已更新，请刷新后重新确认保存。", "ROWS_CHANGED")
    try:
        result = case_store.commit_review_version(run_id, rows,
                                                  baseline_rows=case_store.baseline_rows(run_id))
    except case_store.CaseStoreError as exc:
        raise errors.conflict(str(exc), "SAVE_REFUSED")
    from src.uat_chat import memory
    memory.record_event(deps.require_run(run_id), "review_version_saved", detail=result["file"])
    return {"ok": True, **result}


@router.get("/versions")
def list_versions(run_id: str) -> dict:
    deps.require_run(run_id)
    return {"run_id": run_id, "items": case_store.list_review_versions(run_id)}


@router.get("/deleted")
def list_deleted_cases(run_id: str) -> dict:
    deps.require_run(run_id)
    return {"run_id": run_id, "items": case_meta.list_deleted(run_id)}


@router.get("/operations")
def case_operations_audit(run_id: str, case_id: str = "",
                          limit: int = 500) -> dict:
    deps.require_run(run_id)
    from uat_services import case_operations
    return {"run_id": run_id,
            "items": case_operations.audit(run_id, case_id=case_id,
                                            limit=max(1, min(1000, limit)))}


@router.post("/{case_id}/operations/{operation_id}/undo")
def undo_case_operation(run_id: str, case_id: str, operation_id: str,
                        session: deps.SessionDep) -> dict:
    _require_editable(run_id, session)
    from uat_services import case_operations
    from src.uat_chat import memory as chat_memory
    with _UNDO_LOCK:
        operation = case_operations.get_operation(run_id, operation_id)
        if operation is None:
            raise errors.not_found("操作记录不存在。", "OPERATION_NOT_FOUND")
        if str(operation.get("case_id") or "").upper() != str(case_id).upper():
            raise errors.conflict("操作不属于该 Case。", "OPERATION_CASE_MISMATCH")
        if operation.get("undone"):
            raise errors.conflict("该操作已经撤销，不能重复撤销。",
                                  "OPERATION_ALREADY_UNDONE")
        if operation.get("action") not in ("manual_edit", "ai_edit"):
            raise errors.conflict(
                "该操作类型不支持单次撤销；请使用版本恢复或其他原有操作。",
                "UNDO_UNSUPPORTED")
        rows, _ = _workspace_rows(run_id)
        columns = case_store.review_columns(rows)
        column = columns.get("case_id")
        current = next((row for row in rows
                        if str(row.get(column) or "").strip().upper()
                        == str(case_id).upper()), None)
        if current is None:
            raise errors.conflict("Case 当前不存在，不能撤销。", "CASE_NOT_PRESENT")
        before_values = operation.get("before") or {}
        after_values = operation.get("after") or {}
        later_operations = [
            item for item in case_operations.list_operations(run_id, case_id=case_id)
            if int(item.get("seq") or 0) > int(operation.get("seq") or 0)
            and not item.get("undone")
            and item.get("action") != "manual_undo"]
        later_fields = {
            field for item in later_operations
            for field in (item.get("changed_fields") or [])}
        conflicts = [field for field in operation.get("changed_fields") or []
                     if field in later_fields
                     or case_operations.canonical_row(current).get(field, "")
                     != str(after_values.get(field, ""))]
        if conflicts:
            raise errors.conflict(
                "后续操作已修改以下字段，无法安全撤销：%s"
                % ", ".join(conflicts), "UNDO_CONFLICT")
        restored = dict(current)
        mapping = {"scenario": "scenario", "preconditions": "preconditions",
                   "test_data": "test_data", "steps": "steps",
                   "expected": "expected", "test_type": "test_type",
                   "priority": "priority"}
        for field in operation.get("changed_fields") or []:
            target_column = columns.get(mapping.get(field, field))
            if target_column:
                restored[target_column] = str(before_values.get(field, ""))
        status_column = columns.get("review_status")
        if status_column:
            restored[status_column] = "待审核"
        current_meta = case_meta.get(run_id, case_id)
        after_meta = case_meta.human_content_changed(
            run_id, case_id, current, restored)
        case_meta.restore_original_review_if_exact(run_id, case_id, restored)
        after_meta = case_meta.get(run_id, case_id) or after_meta
        rows = [restored if row is current else row for row in rows]
        rows_hash = _persist(run_id, rows, "manual_case_undone", case_id,
                             detail=operation_id)
        revision_id = chat_memory.record_revision(
            deps.require_run(run_id), case_id, "undo", current, restored,
            deps.require_run(run_id) / "uat_chat" / "case_workspace.json")
        undo_operation = case_operations.record_undo_atomic(
            run_id, operation_id=operation_id, case_id=case_id,
            requirement_id=str(current.get(columns.get("requirement_id") or "", "")),
            before=current, after=restored,
            before_version=int(current_meta.get("content_version") or 0),
            after_version=int(after_meta.get("content_version") or 0),
            revision_id=revision_id,
            case_origin=str(after_meta.get("original_origin") or ""))
    return {"ok": True, "case_id": case_id,
            "operation_id": undo_operation["operation_id"],
            "undone_operation_id": operation_id,
            "row": restored, "rows_hash": rows_hash}


@router.get("/{case_id}/revisions")
def case_revisions(run_id: str, case_id: str) -> dict:
    deps.require_run(run_id)
    from src.uat_chat import memory
    return {"run_id": run_id, "case_id": case_id,
            "items": memory.list_revisions(deps.require_run(run_id), case_id=case_id)}


@router.post("/{case_id}/rollback")
def rollback_case(run_id: str, case_id: str, revision_id: int,
                  session: deps.SessionDep) -> dict:
    _require_editable(run_id, session)
    from src.uat_chat import memory
    folder = deps.require_run(run_id)
    revisions = memory.list_revisions(folder, case_id=case_id, limit=1000)
    revision = next((item for item in revisions if int(item.get("id") or 0) == int(revision_id)), None)
    if revision is None:
        raise errors.not_found("案例版本不存在：%s" % revision_id, "REVISION_NOT_FOUND")
    rows, _ = _workspace_rows(run_id)
    column = _case_id_column(rows)
    target = revision.get("before")
    current = next((row for row in rows if str(row.get(column) or "").strip() == case_id), None)
    if target is None:
        # Rolling back an Add means removing the added row; it is never a new Case ID.
        if current is None:
            raise errors.conflict("该版本没有可恢复的内容。", "REVISION_EMPTY")
        rows = [row for row in rows if str(row.get(column) or "").strip() != case_id]
    else:
        target = dict(target)
        if str(target.get(column) or target.get("Test Case ID") or "".strip()) and \
                str(target.get(column) or target.get("Test Case ID")) != case_id:
            raise errors.conflict("版本 Case ID 与目标不一致，拒绝恢复。", "CASE_ID_CONFLICT")
        if current is None:
            rows.append(target)
        else:
            rows = [target if row is current else row for row in rows]
    case_meta.mark_rollback(run_id, case_id)
    before_meta = case_meta.get(run_id, case_id)
    rows_hash = _persist(run_id, rows, "manual_case_rollback", case_id,
                         detail="revision=%s" % revision_id)
    revision_pk = memory.record_revision(folder, case_id, "rollback", current,
                           target or {}, folder / "uat_chat" / "case_workspace.json")
    from uat_services import case_operations
    case_operations.record_operation(
        run_id, case_id=case_id,
        requirement_id=str((current or {}).get(column or "", "")),
        source="Human", action="manual_rollback",
        before=current or {}, after=target or {},
        before_version=max(0, int(before_meta.get("content_version") or 1) - 1),
        after_version=int(before_meta.get("content_version") or 1),
        revision_id=revision_pk,
        case_origin=str(before_meta.get("original_origin") or ""))
    return {"ok": True, "case_id": case_id, "revision_id": revision_id,
            "restored": target is not None, "row": target, "rows_hash": rows_hash}


@router.post("/{case_id}/supplements", status_code=201)
def add_workspace_supplement(run_id: str, case_id: str,
                             payload: WorkspaceSupplementIn,
                             session: deps.SessionDep) -> dict:
    """Persist a user-confirmed business fact for this Run/Requirement only."""
    _require_editable(run_id, session)
    rows, _ = _workspace_rows(run_id)
    _require_case(rows, run_id, case_id)
    columns = case_store.review_columns(rows)
    row = next((item for item in rows
                if str(item.get(columns.get("case_id") or "") or "").strip() == case_id),
               {})
    requirement_id = str(payload.requirement_id or
                         row.get(columns.get("requirement_id") or "") or "").strip().upper()
    if not requirement_id:
        raise errors.bad_request("补充事实必须绑定 Requirement。", "SUPPLEMENT_REQUIREMENT_REQUIRED")
    base_requirements = {str(item.get("requirement_id") or "").upper(): item
                         for item in run_index.requirements(run_id)}
    if requirement_id not in base_requirements:
        raise errors.bad_request("Requirement 不属于当前 Run。", "UNKNOWN_REQUIREMENT")
    try:
        from uat_services import workspace_supplements
        from src.uat_chat.local_review import _amounts
        requirement = base_requirements[requirement_id] or {}
        authority = " ".join([
            str(requirement.get("description") or ""),
            *[str(item) for item in (requirement.get("acceptance_criteria") or [])],
            *[str(item.get("text") or "") for item in
              workspace_supplements.list_for_requirement(run_id, requirement_id)],
        ])
        supplement_text = payload.text.strip()
        authority_amounts = _amounts(authority)
        draft_amounts = _amounts(supplement_text)
        if (draft_amounts and authority_amounts
                and not any(value == auth_value for value, _unit in draft_amounts
                            for auth_value, _auth_unit in authority_amounts)):
            raise errors.conflict(
                "补充事实中的金额边界与现有权威业务边界冲突，不能成为正式补充。",
                "SUPPLEMENT_CONFLICT")
        relevant_tokens = {
            token.casefold() for token in
            __import__("re").findall(r"[A-Za-z]{3,}|[\u4e00-\u9fff]{2,}", supplement_text)}
        context_tokens = {
            token.casefold() for token in
            __import__("re").findall(
                r"[A-Za-z]{3,}|[\u4e00-\u9fff]{2,}",
                " ".join([authority, " ".join(str(value) for value in row.values())]))}
        if relevant_tokens and context_tokens and not (relevant_tokens & context_tokens):
            raise errors.bad_request(
                "补充事实与当前 Requirement/Case 没有可识别的业务关联。",
                "SUPPLEMENT_IRRELEVANT")
        item = workspace_supplements.add(
            run_id, requirement_id=requirement_id, case_id=case_id,
            text=supplement_text, source="USER_CONFIRMED")
    except errors.ApiError:
        raise
    except ValueError as exc:
        raise errors.bad_request(str(exc), "SUPPLEMENT_INVALID")
    from uat_services import case_operations
    entry = case_meta.get(run_id, case_id)
    case_operations.record_operation(
        run_id, case_id=case_id, requirement_id=requirement_id,
        source="Human", action="workspace_supplement",
        before={}, after={},
        before_version=int(entry.get("content_version") or 0),
        after_version=int(entry.get("content_version") or 0),
        case_origin=str(entry.get("original_origin") or ""),
        user_input=payload.text.strip(), detail="USER_CONFIRMED_WORKSPACE_SUPPLEMENT")
    return {"ok": True, "run_id": run_id, "case_id": case_id,
            "requirement_id": requirement_id, "supplement": item}


@router.get("/{case_id}")
def get_case(run_id: str, case_id: str) -> dict:
    rows, _ = _workspace_rows(run_id)
    column = _case_id_column(rows)
    for item in _enrich(rows, run_id):
        if item["case_id"] == case_id:
            return item
    raise errors.not_found("案例不存在：%s" % case_id, "CASE_NOT_FOUND")


@router.post("", status_code=201)
def add_case(run_id: str, payload: CasePayloadIn, session: deps.SessionDep) -> dict:
    _require_editable(run_id, session)
    rows, _ = _workspace_rows(run_id)
    if not rows:
        raise errors.conflict("该 Run 没有可编辑的案例表。", "NO_ROWS")
    requirements = {item["requirement_id"] for item in run_index.requirements(run_id)}
    if requirements and payload.requirement_id not in requirements:
        raise errors.bad_request("Requirement ID 不属于当前 Run：%s" % payload.requirement_id,
                                 "UNKNOWN_REQUIREMENT")
    columns = case_store.review_columns(rows)
    case_id = case_store.next_manual_case_id(rows, columns.get("case_id"))
    row = {key: "" for key in rows[0].keys()}
    values = {
        "case_id": case_id,
        "requirement_id": payload.requirement_id,
        "scenario": payload.scenario,
        "preconditions": _list_text(payload.preconditions),
        "test_data": _test_data_text(payload.test_data),
        "steps": _list_text(payload.test_steps),
        "expected": payload.expected_result,
        "test_type": payload.test_type,
        "priority": payload.priority,
        "review_status": payload.review_status or "待审核",
    }
    for field, value in values.items():
        if columns.get(field):
            row[columns[field]] = value
    rows.append(row)
    rows = case_store.ensure_review_fields(rows)
    rows_hash = _persist(run_id, rows, "manual_case_added", case_id, detail=payload.scenario[:500])
    case_meta.ensure(run_id, rows)
    from src.uat_chat import memory as chat_memory
    revision_id = chat_memory.record_revision(deps.require_run(run_id), case_id, "add", None, row,
                                deps.require_run(run_id) / "uat_chat" / "case_workspace.json")
    from uat_services import case_operations
    entry = case_meta.get(run_id, case_id)
    case_operations.record_operation(
        run_id, case_id=case_id, requirement_id=payload.requirement_id,
        source="Human", action="manual_add", before={}, after=row,
        before_version=0, after_version=int(entry.get("content_version") or 1),
        revision_id=revision_id, case_origin="Human Added",
        fields=list(case_operations.CONTENT_FIELDS))
    return {"ok": True, "case_id": case_id, "row": row, "rows_hash": rows_hash}


@router.patch("/{case_id}")
def update_case(run_id: str, case_id: str, payload: CasePatchIn,
                session: deps.SessionDep) -> dict:
    _require_editable(run_id, session)
    rows, _ = _workspace_rows(run_id)
    column = _case_id_column(rows)
    columns = case_store.review_columns(rows)
    target = None
    for row in rows:
        if str(row.get(column) or "").strip() == case_id:
            target = row
            break
    if target is None:
        raise errors.not_found("案例不存在：%s" % case_id, "CASE_NOT_FOUND")
    before = dict(target)
    data = payload.model_dump(exclude_none=True)
    content_fields = {key for key in data if key != "review_status"}
    mapping = {"scenario": "scenario", "preconditions": "preconditions",
               "test_data": "test_data", "test_steps": "steps",
               "expected_result": "expected", "test_type": "test_type",
               "priority": "priority", "review_status": "review_status"}
    for field, value in data.items():
        column_name = columns.get(mapping.get(field, field))
        if column_name:
            if field in ("preconditions", "test_steps"):
                target[column_name] = _list_text(value)
            elif field == "test_data":
                target[column_name] = _test_data_text(value)
            else:
                target[column_name] = value
    if not data:
        raise errors.bad_request("没有提交任何可修改字段。", "EMPTY_PATCH")
    if before == target:
        return {"ok": True, "case_id": case_id, "changed": False,
                "content_changed": False,
                "rows_hash": case_store.rows_hash(rows)}
    content_changed = any(before.get(columns.get(mapping.get(key, key)) or "", "")
                          != target.get(columns.get(mapping.get(key, key)) or "", "")
                          for key in content_fields)
    if content_changed:
        # A content edit is not a human confirmation. Preserve the old human
        # review as history and require a fresh human check for the new version.
        if "review_status" not in data:
            status_col = columns.get("review_status")
            if status_col:
                target[status_col] = "待审核"
        before_meta = case_meta.get(run_id, case_id)
        after_meta = case_meta.human_content_changed(run_id, case_id, before, target)
        event = "manual_case_edited"
    else:
        case_meta.human_review_changed(run_id, case_id,
                                        str(data.get("review_status") or ""))
        event = "human_review_updated"
        before_meta = after_meta = {}
    rows_hash = _persist(run_id, rows, event, case_id,
                         detail=";".join(sorted(data.keys())))
    from src.uat_chat import memory as chat_memory
    revision_id = chat_memory.record_revision(deps.require_run(run_id), case_id,
                                "human_review" if event == "human_review_updated"
                                else "edit", before, target,
                                deps.require_run(run_id) / "uat_chat" / "case_workspace.json")
    if content_changed:
        from uat_services import case_operations
        case_operations.record_operation(
            run_id, case_id=case_id,
            requirement_id=str(target.get(columns.get("requirement_id") or "", "")),
            source="Human", action="manual_edit",
            before=before, after=target,
            before_version=max(0, int(before_meta.get("content_version") or 1) - 1),
            after_version=int(after_meta.get("content_version") or 0),
            revision_id=revision_id,
            case_origin=str(after_meta.get("original_origin") or ""))
    return {"ok": True, "case_id": case_id, "changed": True,
            "content_changed": content_changed, "row": target,
            "rows_hash": rows_hash}


@router.delete("/{case_id}")
def delete_case(run_id: str, case_id: str, session: deps.SessionDep) -> dict:
    _require_editable(run_id, session)
    rows, _ = _workspace_rows(run_id)
    column = _case_id_column(rows)
    columns = case_store.review_columns(rows)
    deleted_row = next((row for row in rows
                        if str(row.get(column) or "").strip() == case_id), None)
    kept = [row for row in rows if str(row.get(column) or "").strip() != case_id]
    if len(kept) == len(rows):
        raise errors.not_found("案例不存在：%s" % case_id, "CASE_NOT_FOUND")
    case_meta.ensure(run_id, rows)
    case_meta.delete_case(run_id, case_id, deleted_row or {}, reason="manual_delete")
    from src.uat_chat import memory as chat_memory
    revision_id = chat_memory.record_revision(deps.require_run(run_id), case_id, "delete",
                                deleted_row, {},
                                deps.require_run(run_id) / "uat_chat" / "case_workspace.json")
    rows_hash = _persist(run_id, kept, "manual_case_deleted", case_id)
    from uat_services import case_operations
    entry = case_meta.get(run_id, case_id)
    try:
        case_operations.record_operation(
            run_id, case_id=case_id,
            requirement_id=str((deleted_row or {}).get(columns.get("requirement_id") or "", "")),
            source="Human", action="manual_delete", before=deleted_row, after={},
            before_version=int(entry.get("content_version") or 0),
            after_version=int(entry.get("content_version") or 0),
            revision_id=revision_id, case_origin=str(entry.get("original_origin") or ""),
            fields=list(case_operations.CONTENT_FIELDS))
    except Exception:
        # Never leave the workspace deleted while the API reports failure and
        # the audit row is missing.  Restore the exact pre-delete workspace.
        try:
            _persist(run_id, rows, "manual_case_delete_rollback", case_id,
                     detail="operation_audit_failed")
            case_meta.restore_case(run_id, case_id)
        except Exception:  # noqa: BLE001 - preserve the original failure
            pass
        raise
    return {"ok": True, "case_id": case_id, "remaining": len(kept),
            "can_restore": True, "rows_hash": rows_hash}


@router.post("/{case_id}/restore")
def restore_case(run_id: str, case_id: str, session: deps.SessionDep) -> dict:
    _require_editable(run_id, session)
    rows, _ = _workspace_rows(run_id)
    column = _case_id_column(rows) if rows else None
    if column and any(str(row.get(column) or "").strip() == case_id for row in rows):
        raise errors.conflict("Case ID 已存在，不能恢复同一 ID。", "CASE_ID_CONFLICT")
    try:
        restored = case_meta.restore_case(run_id, case_id)
    except ValueError as exc:
        raise errors.not_found(str(exc), "CASE_NOT_DELETED")
    row = restored.get("row") or {}
    if not row:
        raise errors.conflict("删除快照缺少原始内容，不能恢复。", "CASE_SNAPSHOT_INCOMPLETE")
    rows.append(row)
    rows_hash = _persist(run_id, rows, "manual_case_restored", case_id)
    from src.uat_chat import memory as chat_memory
    revision_id = chat_memory.record_revision(deps.require_run(run_id), case_id, "restore", None, row,
                                deps.require_run(run_id) / "uat_chat" / "case_workspace.json")
    from uat_services import case_operations
    entry = case_meta.get(run_id, case_id)
    case_operations.record_operation(
        run_id, case_id=case_id,
        requirement_id=str(row.get(case_store.review_columns([row]).get("requirement_id") or "", "")),
        source="Human", action="manual_restore", before={}, after=row,
        before_version=0, after_version=int(entry.get("content_version") or 0),
        revision_id=revision_id,
        case_origin=str(entry.get("original_origin") or ""),
        fields=list(case_operations.CONTENT_FIELDS))
    return {"ok": True, "case_id": case_id, "row": row, "rows_hash": rows_hash}


def _list_text(value) -> str:
    """Use the original app.py list-cell parser and editor formatter."""
    from uat_services.case_text import _format_list_for_editor, _parse_list_cell
    values = value if isinstance(value, list) else _parse_list_cell(value)
    return _format_list_for_editor(values)


def _test_data_text(value) -> str:
    """Use the original app.py Test-Data parser/formatter."""
    from uat_services.case_text import _format_test_data_for_editor, _parse_test_data_cell
    text = str(value or "")
    parsed = _parse_test_data_cell(text)
    if parsed:
        return _format_test_data_for_editor(parsed)
    return text


@router.post("/{case_id}/regenerate")
def regenerate_case(run_id: str, case_id: str, payload: RegenerateIn,
                    session: deps.SessionDep) -> dict:
    """AI regeneration through the existing Generator + Local Reviewer channel."""
    deps.require_models_allowed()
    folder = _require_editable(run_id, session)
    scope = deps.model_scope(run_id)
    model = str(payload.model or scope["model"])
    version = str(payload.prompt_version or scope["version"])
    if (model != scope["model"]) or (version != scope["version"]):
        raise errors.conflict("该 Run 锁定 %s / %s；AI 操作不能改用其他模型或 Prompt。"
                              % (scope["model"], scope["version"]), "MODEL_SCOPE_MISMATCH")
    rows, _ = _workspace_rows(run_id)
    _require_case(rows, run_id, case_id)
    _require_ai_edit_allowed(run_id, rows, case_id, session.language)
    instruction = payload.instruction.strip() or _default_instruction(session.language, "regenerate")
    return _run_ai_draft(folder, run_id, rows, case_id, instruction, model, version,
                         session, operation="AI Regenerated")


@router.post("/{case_id}/ai-edit")
def ai_edit_case(run_id: str, case_id: str, payload: RegenerateIn,
                 session: deps.SessionDep) -> dict:
    deps.require_models_allowed()
    folder = _require_editable(run_id, session)
    scope = deps.model_scope(run_id)
    model = str(payload.model or scope["model"])
    version = str(payload.prompt_version or scope["version"])
    if (model != scope["model"]) or (version != scope["version"]):
        raise errors.conflict("该 Run 锁定 %s / %s；AI 操作不能改用其他模型或 Prompt。"
                              % (scope["model"], scope["version"]), "MODEL_SCOPE_MISMATCH")
    if not payload.instruction.strip():
        raise errors.bad_request("请填写 AI 修改要求。", "INSTRUCTION_REQUIRED")
    rows, _ = _workspace_rows(run_id)
    _require_case(rows, run_id, case_id)
    _require_ai_edit_allowed(run_id, rows, case_id, session.language)
    return _run_ai_draft(folder, run_id, rows, case_id, payload.instruction.strip(),
                         model, version, session, operation="AI Modified")


def _require_ai_edit_allowed(run_id: str, rows: list[dict], case_id: str,
                             language: str = "中文") -> None:
    if case_meta.is_human_added(run_id, case_id, rows):
        message = ("This case is Human Added; AI edits, regeneration and replacement "
                   "are prohibited. Use manual editing instead."
                   if str(language).lower().startswith("en") else
                   "该案例为人工新增（Human Added），禁止 AI 修改、重新生成或替换；请使用人工编辑。")
        raise errors.conflict(message, "HUMAN_ADDED_AI_PROHIBITED")


def _require_case(rows: list[dict], run_id: str, case_id: str) -> None:
    column = _case_id_column(rows)
    if not any(str(row.get(column) or "").strip() == case_id for row in rows):
        raise errors.not_found("案例不存在：%s" % case_id, "CASE_NOT_FOUND")


def _default_instruction(language: str, action: str) -> str:
    en = str(language).lower().startswith("en")
    if en:
        return ("Regenerate this test case. Keep the same Case ID and Requirement ID; "
                "do not modify other cases.")
    return "请重新生成这一条测试案例；保持 Case ID 与 Requirement ID 不变，不修改其他案例。"


def _run_ai_draft(folder: Path, run_id: str, rows: list[dict], case_id: str,
                  instruction: str, model: str, version: str, session,
                  operation: str = "AI Modified") -> dict:
    _require_ai_edit_allowed(run_id, rows, case_id, session.language)
    from src.uat_chat import chat_service
    valid_ids = [item["requirement_id"] for item in run_index.requirements(run_id)]
    columns = case_store.review_columns(rows)
    en = str(getattr(session, "language", "") or "").lower().startswith("en")
    requirement_id = str(next((item for item in rows
                              if str(item.get(columns.get("case_id") or "") or "").strip()
                              == case_id), {}).get(columns.get("requirement_id") or "", "") or "")
    from uat_services import case_operations
    request_op = case_operations.record_operation(
        run_id, case_id=case_id, requirement_id=requirement_id,
        source="Human", action="ai_draft_request", before={}, after={},
        user_input=instruction, detail=operation, result_status="REQUESTED")
    try:
        outcome = chat_service.execute_task_list(
            run_dir=folder, user_text=instruction,
            tasks=[{"action": "edit", "target_case_id": case_id, "text": instruction}],
            current_rows=rows, columns=columns, valid_ids=valid_ids,
            model=model, version=version, demo_mode=False,
            ui_language="en" if en else "中文")
    except Exception as exc:  # noqa: BLE001 - surface a technical stop, never a fake draft
        case_operations.record_operation(
            run_id, case_id=case_id, requirement_id=requirement_id,
            source="AI", action="ai_draft_result", before={}, after={},
            user_input=instruction, detail=str(exc)[:500],
            result_status="FAILED", proposal_id=str((request_op or {}).get("operation_id") or ""))
        raise errors.conflict(
            ("AI draft generation failed: %s" % exc) if en
            else ("AI 草稿生成失败：%s" % exc), "AI_DRAFT_FAILED")
    if not outcome.get("drafts"):
        case_operations.record_operation(
            run_id, case_id=case_id, requirement_id=requirement_id,
            source="AI", action="ai_draft_result", before={}, after={},
            user_input=instruction,
            detail="NO_CHANGE" if outcome.get("no_change") else "EMPTY_DRAFT",
            result_status="NO_CHANGE" if outcome.get("no_change") else "BLOCKED",
            proposal_id=str((request_op or {}).get("operation_id") or ""))
        if outcome.get("no_change"):
            return {"ok": True, "run_id": run_id, "case_id": case_id,
                    "drafts": [], "no_change": True,
                    "messages": outcome.get("messages") or [],
                    "requires_human_confirmation": False}
        detail = "; ".join(outcome.get("failed") or []) or (
            "The model returned no edit draft." if en else "模型未返回修改")
        raise errors.conflict(
            ("No saveable draft was generated: %s" % detail) if en
            else ("未生成可保存的草稿：%s" % detail), "AI_DRAFT_EMPTY")
    first_proposal = str((outcome.get("drafts") or [{}])[0].get("proposal_id") or "")
    case_operations.record_operation(
        run_id, case_id=case_id, requirement_id=requirement_id,
        source="AI", action="ai_draft_result", before={}, after={},
        user_input=instruction, detail="DRAFT_CREATED",
        result_status="DRAFT_CREATED", proposal_id=first_proposal)
    for draft in outcome.get("drafts") or []:
        proposal_id = str(draft.get("proposal_id") or "")
        if proposal_id:
            case_meta.set_proposal_operation(run_id, proposal_id, operation)
    return {"ok": True, "run_id": run_id, "case_id": case_id,
            "drafts": outcome["drafts"], "messages": outcome.get("messages") or [],
            "requires_human_confirmation": True}


@router.post("/drafts/review")
def review_draft(run_id: str, payload: DraftReviewIn, session: deps.SessionDep) -> dict:
    """Run the deterministic Local Reviewer on a draft (no model call)."""
    folder = deps.require_run(run_id)
    manifest = deps.manifest_for(run_id)
    scope = deps.model_scope(run_id)
    rows, _ = _workspace_rows(run_id)
    from src.uat_chat.case_context import build_case_context
    from src.uat_chat.local_review import review_chat_draft
    try:
        context = build_case_context(
            run_dir=folder, manifest=manifest,
            case_id=payload.case_id or str(payload.case.get("case_id") or ""),
            requirement_id=payload.requirement_id or str(payload.case.get("requirement_id") or ""),
            workspace_rows=rows, user_text="", history=[],
            model=scope["model"], version=scope["version"])
    except Exception as exc:  # noqa: BLE001
        context = {"context_error": str(exc), "target": {"case_id": payload.case_id,
                                                         "requirement_id": payload.requirement_id}}
    review = review_chat_draft(case=payload.case, case_id=payload.case_id,
                              context=context, manifest=manifest, action=payload.action)
    return {"ok": True, "run_id": run_id, "case_id": payload.case_id,
            "review": review, "model_calls_performed": 0}
