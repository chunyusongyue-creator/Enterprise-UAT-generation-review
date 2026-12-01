"""Excel / JSON / log exports. Files are streamed; no path from the browser."""
from __future__ import annotations

import json
import re
from urllib.parse import quote

from fastapi import APIRouter
from fastapi.responses import Response

from uat_services import case_store, paths, run_index

from .. import deps, errors

router = APIRouter(prefix="/api/runs/{run_id}/export", tags=["export"])

VERSION_FILE = re.compile(r"^UAT_Reviewed_v\d{3}(?:_generated)?\.xlsx$")


def _xlsx(content: bytes, filename: str) -> Response:
    ascii_name = re.sub(r"[^A-Za-z0-9_.-]", "_", filename) or "export.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition":
                 "attachment; filename=\"%s\"; filename*=UTF-8''%s"
                 % (ascii_name, quote(filename))})


@router.get("")
def export_cases(run_id: str, source: str = "workspace") -> Response:
    deps.require_run(run_id)
    try:
        content, filename = case_store.export_bytes(run_id, source=source)
    except case_store.CaseStoreError as exc:
        raise errors.conflict(str(exc), "EXPORT_FAILED")
    return _xlsx(content, filename)


@router.get("/review/{file_name}")
def export_review_version(run_id: str, file_name: str) -> Response:
    deps.require_run(run_id)
    if not VERSION_FILE.match(file_name):
        raise errors.bad_request("审核版本文件名不合规。", "INVALID_VERSION_FILE")
    review = case_store.review_directory(run_id)
    if review is None:
        raise errors.not_found("该 Run 没有审核目录。", "NO_REVIEW_DIRECTORY")
    target = review / file_name
    if not paths.is_within(target, review) or not target.is_file() or target.is_symlink():
        raise errors.not_found("审核版本不存在：%s" % file_name, "VERSION_NOT_FOUND")
    return _xlsx(target.read_bytes(), "%s_%s" % (run_id, file_name))


@router.get("/chat")
def export_chat(run_id: str) -> Response:
    folder = deps.require_run(run_id)
    from src.uat_chat.chat_read import read_chat
    data = read_chat(folder, message_limit=100000, proposal_limit=100000,
                     event_limit=100000)
    payload = {"run_id": run_id, "messages": data["messages"],
               "proposals": data["proposals"], "events": data["events"],
               "intent_confirmation": data["intent_confirmation"]}
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition":
                 "attachment; filename=\"%s_uat_chat_history.json\"" % run_id})


@router.get("/log")
def export_log(run_id: str) -> Response:
    deps.require_run(run_id)
    try:
        data = run_index.run_log(run_id, max_lines=100000)
    except KeyError:
        raise errors.not_found("Run 不存在：%s" % run_id, "RUN_NOT_FOUND")
    text = "\n".join(data["lines"])
    return Response(
        content=text.encode("utf-8"), media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition":
                 "attachment; filename=\"%s_pipeline.log\"" % run_id})


@router.get("/requirements")
def export_requirements(run_id: str) -> Response:
    deps.require_run(run_id)
    payload = {"run_id": run_id, "requirements": run_index.requirements(run_id)}
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition":
                 "attachment; filename=\"%s_requirements.json\"" % run_id})
