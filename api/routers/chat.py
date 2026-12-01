"""AI Chat: production assistant, proposals, Local Reviewer, confirm/discard/undo."""
from __future__ import annotations

from fastapi import APIRouter

from uat_services import case_store, paths, run_index, task_manager as task_mgr

from .. import deps, errors
from ..schemas import ChatConfirmIn, ChatIn

router = APIRouter(prefix="/api/runs/{run_id}/chat", tags=["chat"])


def _folder(run_id: str):
    return deps.require_run(run_id)


def _manifest(run_id: str) -> dict:
    return deps.manifest_for(run_id)


def _language(session) -> str:
    return "en" if str(session.language).startswith("en") else "中文"


def _scope(run_id: str) -> dict:
    return deps.model_scope(run_id)


def _rows(run_id: str) -> tuple[list[dict], str]:
    from .cases import _workspace_rows
    return _workspace_rows(run_id)


@router.get("")
def get_chat(run_id: str, message_limit: int = 300, proposal_limit: int = 100,
             event_limit: int = 100) -> dict:
    folder = _folder(run_id)
    from src.uat_chat.chat_read import read_chat
    data = read_chat(folder, message_limit=message_limit,
                     proposal_limit=proposal_limit, event_limit=event_limit)
    rows, source = _rows(run_id)
    manifest = paths.read_json(folder / "experiment_config.json", {})
    manifest = manifest if isinstance(manifest, dict) else {}
    manifest_error = ""
    if not manifest:
        if task_mgr.job_for_run(run_id):
            manifest_error = "GENERATION_IN_PROGRESS"
        else:
            manifest_error = "MANIFEST_MISSING"
    return {
        "run_id": run_id,
        "available": data["available"],
        "messages": data["messages"],
        "proposals": data["proposals"],
        "events": data["events"],
        "intent_confirmation": data["intent_confirmation"],
        "scope": data["scope"] or {},
        "manifest": {"model": str(manifest.get("model") or ""),
                     "generator_prompt_version": str(manifest.get("generator_prompt_version") or ""),
                     "llm_backend": str(manifest.get("llm_backend") or ""),
                     "demo_mode": bool(manifest.get("demo_mode")),
                     "available": bool(manifest)},
        "workspace": {"source": source, "rows": len(rows),
                      "rows_hash": case_store.rows_hash(rows) if rows else ""},
        "manifest_error": manifest_error,
        "read_only": not bool(manifest),
    }


@router.get("/scope")
def get_scope(run_id: str) -> dict:
    _folder(run_id)
    try:
        return {"run_id": run_id, "scope": _scope(run_id)}
    except errors.ApiError as exc:
        return {"run_id": run_id, "scope": None, "error": exc.message}


@router.post("")
def send_message(run_id: str, payload: ChatIn, session: deps.SessionDep) -> dict:
    deps.require_models_allowed()
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    manifest = _manifest(run_id)
    scope = _scope(run_id)
    model = str(payload.model or scope["model"])
    version = str(payload.prompt_version or scope["version"])
    if (model != scope["model"]) or (version != scope["version"]):
        raise errors.conflict(
            "该 Run 锁定 %s / %s；AI Chat 不能改用其他模型或 Prompt。" % (scope["model"], scope["version"]),
            "MODEL_SCOPE_MISMATCH")
    rows, source = _rows(run_id)
    if not rows:
        raise errors.conflict("该 Run 没有可用的案例工作台。", "NO_CASE_WORKSPACE")
    selected_case = None
    if str(payload.case_id or "").strip():
        from uat_services import case_meta
        columns = case_store.review_columns(rows)
        case_id = str(payload.case_id).strip().upper()
        target = next((row for row in rows
                       if str(row.get(columns.get("case_id") or "") or "").strip().upper()
                       == case_id), None)
        if target is None:
            raise errors.not_found("选中的 Case 不在当前 Workspace：%s" % case_id,
                                   "CASE_NOT_FOUND")
        classification = ""
        try:
            final = paths.read_json(folder / "repair_loop" / "final_classification.json", {}) or {}
            classification = str((((final.get("cases") or {}).get(case_id) or {})
                                  .get("classification") or "")).upper()
        except Exception:  # noqa: BLE001
            pass
        if classification == "FALSE":
            raise errors.conflict("最近流水线判定为 FALSE 的 Case 不能作为 AI 编辑目标。",
                                  "CASE_FALSE_NOT_EDITABLE")
        entry = (case_meta.ensure(run_id, rows, persist=False)
                 .get("cases", {}).get(case_id) or {})
        current_version = int(entry.get("content_version") or 0)
        if payload.case_version is not None and int(payload.case_version) != current_version:
            raise errors.conflict(
                "选中的 Case 版本已变化，请刷新后重试。",
                "CASE_VERSION_STALE")
        selected_case = {"case_id": case_id, "version": current_version,
                         "requirement_id": str(target.get(columns.get("requirement_id") or "", ""))}
    from src.uat_chat import chat_service
    valid_ids = [item["requirement_id"] for item in run_index.requirements(run_id)]
    columns = case_store.review_columns(rows)
    try:
        outcome = chat_service.send_message(
            run_dir=folder, user_text=payload.message, current_rows=rows,
            columns=columns, valid_ids=valid_ids, model=model, version=version,
            demo_mode=bool(manifest.get("demo_mode")),
            demo_reference_rows=rows, ui_language=_language(session),
            selected_case=selected_case)
    except Exception as exc:  # noqa: BLE001 - a technical failure is not a draft
        prefix = "AI Chat call failed: " if str(payload.language).startswith("en") else "AI Chat 调用失败："
        raise errors.conflict(prefix + str(exc), "CHAT_FAILED")
    history = _safe_history(folder)
    return {"ok": True, "run_id": run_id, "model": model, "version": version,
            "demo_mode": bool(manifest.get("demo_mode")),
            "outcome": outcome, "messages": history.get("messages", [])[-6:],
            "requires_human_confirmation": bool(outcome.get("drafts"))}


def _safe_history(folder) -> dict:
    from src.uat_chat.chat_read import read_chat
    try:
        return read_chat(folder, message_limit=12, proposal_limit=20, event_limit=20)
    except Exception:  # noqa: BLE001
        return {"messages": []}


@router.post("/confirm-intent")
def confirm_intent(run_id: str, payload: ChatConfirmIn, session: deps.SessionDep) -> dict:
    deps.require_models_allowed()
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    manifest = _manifest(run_id)
    scope = _scope(run_id)
    model = str(payload.model or scope["model"])
    version = str(payload.prompt_version or scope["version"])
    rows, _ = _rows(run_id)
    from src.uat_chat import chat_service
    valid_ids = [item["requirement_id"] for item in run_index.requirements(run_id)]
    columns = case_store.review_columns(rows)
    try:
        outcome = chat_service.confirm_intent(
            run_dir=folder, current_rows=rows, columns=columns, valid_ids=valid_ids,
            model=model, version=version, demo_mode=bool(manifest.get("demo_mode")),
            demo_reference_rows=rows, ui_language=_language(session))
    except Exception as exc:  # noqa: BLE001
        prefix = "Confirmation failed: " if str(payload.language).startswith("en") else "确认失败："
        raise errors.conflict(prefix + str(exc), "INTENT_CONFIRM_FAILED")
    return {"ok": True, **outcome}


@router.post("/cancel-intent")
def cancel_intent(run_id: str, session: deps.SessionDep) -> dict:
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    from src.uat_chat import chat_service
    try:
        return {"ok": True, **chat_service.cancel_intent(folder, _language(session))}
    except Exception as exc:  # noqa: BLE001
        raise errors.conflict("取消失败：%s" % exc, "INTENT_CANCEL_FAILED")


def _proposals(run_id: str) -> dict:
    folder = _folder(run_id)
    from src.uat_chat import memory
    try:
        items = memory.list_proposals(folder, limit=200)
    except Exception as exc:  # noqa: BLE001 - legacy Run without chat memory
        raise errors.conflict("该 Run 没有可读的 AI Chat 记录：%s" % exc, "NO_CHAT_MEMORY")
    return {item["id"]: item for item in items}


@router.get("/proposals")
def list_proposals(run_id: str, status: str = "") -> dict:
    items = list(_proposals(run_id).values())
    if status:
        items = [item for item in items if item.get("status") == status]
    return {"run_id": run_id, "items": items, "total": len(items)}


@router.post("/proposals/{proposal_id}/save")
def save_proposal(run_id: str, proposal_id: str, session: deps.SessionDep,
                  human_review: bool = False) -> dict:
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    _manifest(run_id)
    proposals = _proposals(run_id)
    if proposal_id not in proposals:
        raise errors.not_found("草稿不存在。", "PROPOSAL_NOT_FOUND")
    rows, _ = _rows(run_id)
    from src.uat_chat import chat_service
    columns = case_store.review_columns(rows)
    try:
        result = chat_service.save_proposal(
            run_dir=folder, proposal_id=proposal_id, current_rows=rows,
            columns=columns, ui_language=_language(session),
            allow_human_review=bool(human_review))
    except Exception as exc:  # noqa: BLE001
        prefix = "Save failed: " if str(session.language).startswith("en") else "保存失败："
        raise errors.conflict(prefix + str(exc), "PROPOSAL_SAVE_FAILED")
    run_index.invalidate_run_cache()
    return {"ok": True, **result}


@router.post("/proposals/{proposal_id}/discard")
def discard_proposal(run_id: str, proposal_id: str, session: deps.SessionDep) -> dict:
    _folder(run_id)
    deps.require_editing(session, run_id)
    if proposal_id not in _proposals(run_id):
        raise errors.not_found("草稿不存在。", "PROPOSAL_NOT_FOUND")
    from src.uat_chat import chat_service, memory
    try:
        result = chat_service.discard_proposal(_folder(run_id), proposal_id)
    except Exception as exc:  # noqa: BLE001
        prefix = "Discard failed: " if str(session.language).startswith("en") else "放弃草稿失败："
        raise errors.conflict(prefix + str(exc), "PROPOSAL_DISCARD_FAILED")
    return {"ok": True, **result}


@router.post("/proposals/{proposal_id}/restore")
def restore_proposal(run_id: str, proposal_id: str, session: deps.SessionDep) -> dict:
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    _manifest(run_id)
    if proposal_id not in _proposals(run_id):
        raise errors.not_found("草稿不存在。", "PROPOSAL_NOT_FOUND")
    from src.uat_chat import chat_service
    try:
        result = chat_service.restore_proposal(
            run_dir=folder, proposal_id=proposal_id,
            ui_language=_language(session))
    except KeyError as exc:
        raise errors.not_found(str(exc), "PROPOSAL_NOT_FOUND")
    except Exception as exc:  # noqa: BLE001
        prefix = "Restore failed: " if str(session.language).startswith("en") else "恢复草稿失败："
        raise errors.conflict(prefix + str(exc), "PROPOSAL_RESTORE_FAILED")
    return {"ok": True, **result}


@router.post("/proposals/{proposal_id}/undo")
def undo_proposal(run_id: str, proposal_id: str, session: deps.SessionDep) -> dict:
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    _manifest(run_id)
    if proposal_id not in _proposals(run_id):
        raise errors.not_found("草稿不存在。", "PROPOSAL_NOT_FOUND")
    rows, _ = _rows(run_id)
    from src.uat_chat import chat_service
    columns = case_store.review_columns(rows)
    try:
        result = chat_service.undo_proposal(
            run_dir=folder, proposal_id=proposal_id, current_rows=rows,
            columns=columns, ui_language=_language(session))
    except Exception as exc:  # noqa: BLE001
        prefix = "Undo failed: " if str(session.language).startswith("en") else "撤回失败："
        raise errors.conflict(prefix + str(exc), "PROPOSAL_UNDO_FAILED")
    return {"ok": True, **result}


@router.post("/proposals/{proposal_id}/reuse")
def reuse_proposal(run_id: str, proposal_id: str, session: deps.SessionDep) -> dict:
    folder = _folder(run_id)
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    _manifest(run_id)
    if proposal_id not in _proposals(run_id):
        raise errors.not_found("草稿不存在。", "PROPOSAL_NOT_FOUND")
    rows, _ = _rows(run_id)
    from src.uat_chat import chat_service
    columns = case_store.review_columns(rows)
    valid_ids = [item["requirement_id"] for item in run_index.requirements(run_id)]
    try:
        result = chat_service.reuse_proposal(
            run_dir=folder, proposal_id=proposal_id, current_rows=rows,
            columns=columns, valid_ids=valid_ids, ui_language=_language(session))
    except Exception as exc:  # noqa: BLE001
        prefix = "Reuse failed: " if str(session.language).startswith("en") else "复用历史版本失败："
        raise errors.conflict(prefix + str(exc), "PROPOSAL_REUSE_FAILED")
    return {"ok": True, **result}


@router.get("/events")
def get_events(run_id: str, limit: int = 200) -> dict:
    folder = _folder(run_id)
    from src.uat_chat.chat_read import read_chat
    data = read_chat(folder, message_limit=1, proposal_limit=1, event_limit=limit)
    return {"run_id": run_id, "items": data["events"], "available": data["available"]}
