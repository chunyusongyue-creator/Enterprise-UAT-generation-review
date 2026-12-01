"""Request dependencies and shared guards (paths, identity, write safety)."""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Annotated

from contextlib import contextmanager

from fastapi import Depends, Header

from uat_services import control, paths, run_index, run_lock, task_manager

from . import errors, session as session_store

MAX_UPLOAD_BYTES = 30 * 1024 * 1024
ALLOWED_UPLOAD_SUFFIXES = (".docx", ".doc", ".pdf", ".txt", ".md", ".json")


def client_id(x_uat_client: Annotated[str | None, Header(alias="X-UAT-Client")] = None) -> str:
    return session_store.valid_client_id(x_uat_client)


def current_session(client: Annotated[str, Depends(client_id)]) -> session_store.ClientSession:
    return session_store.load(client)


SessionDep = Annotated[session_store.ClientSession, Depends(current_session)]


def _safe_name(name: str) -> str:
    base = os.path.basename(str(name or "").replace("\\", "/"))
    base = re.sub(r"[\x00-\x1f<>:\"/\\|?*]", "_", base).strip().strip(".")
    if not base or len(base) > 180:
        raise errors.bad_request("文件名无效。", "INVALID_FILE_NAME")
    return base


def save_upload(filename: str, content: bytes) -> dict:
    if not content:
        raise errors.bad_request("上传文件为空。", "EMPTY_FILE")
    if len(content) > MAX_UPLOAD_BYTES:
        raise errors.bad_request("上传文件超过 30MB 限制。", "FILE_TOO_LARGE")
    safe = _safe_name(filename)
    if not safe.lower().endswith(ALLOWED_UPLOAD_SUFFIXES):
        raise errors.bad_request("不支持的文件类型；请上传需求文档（docx/pdf/txt/md/json）。",
                                 "UNSUPPORTED_FILE_TYPE")
    digest = hashlib.sha256(content).hexdigest()
    upload_id = digest[:16]
    target_dir = paths.ensure_dir(paths.UPLOAD_DIR / "web" / upload_id)
    target = target_dir / safe
    if not target.is_file() or hashlib.sha256(target.read_bytes()).hexdigest() != digest:
        paths.atomic_write_bytes(target, content)
    record = {
        "upload_id": upload_id, "name": safe, "path": str(target),
        "size": len(content), "sha256": digest,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    paths.atomic_write_json(paths.UPLOAD_REGISTRY_DIR / (upload_id + ".json"), record)
    return record


def resolve_upload(upload_id: str) -> dict:
    upload_id = str(upload_id or "").strip()
    if not re.fullmatch(r"[0-9a-f]{16}", upload_id):
        raise errors.bad_request("upload_id 无效。", "INVALID_UPLOAD_ID")
    record = paths.read_json(paths.UPLOAD_REGISTRY_DIR / (upload_id + ".json"), {})
    if not isinstance(record, dict) or record.get("upload_id") != upload_id:
        raise errors.not_found("上传记录不存在，请重新上传需求文件。", "UPLOAD_NOT_FOUND")
    file = Path(str(record.get("path") or ""))
    if not paths.is_within(file, paths.UPLOAD_DIR) or not file.is_file():
        raise errors.bad_request("上传文件已不可用，请重新上传。", "UPLOAD_UNAVAILABLE")
    return record


def require_run(run_id: str) -> Path:
    folder = paths.run_folder(run_id)
    if folder is None or not folder.is_dir():
        raise errors.not_found("Run ID 不存在或身份校验未通过：%s" % run_id, "RUN_NOT_FOUND")
    return folder


def require_editing(session: session_store.ClientSession, run_id: str) -> Path:
    """A write to a Run requires that Run to be the explicit edit target."""
    folder = require_run(run_id)
    if session.editing_run_id and session.editing_run_id != run_id:
        raise errors.conflict(
            "当前编辑工作区是 %s；请先显式切换到 %s 再操作。"
            % (session.editing_run_id, run_id), "EDIT_SCOPE_MISMATCH")
    if not session.editing_run_id:
        raise errors.conflict("请先显式进入该 Run 的编辑工作区。", "EDIT_SCOPE_REQUIRED")
    return folder


def manifest_for(run_id: str) -> dict:
    folder = require_run(run_id)
    data = paths.read_json(folder / "experiment_config.json", {})
    if not isinstance(data, dict) or str(data.get("run_id") or "") != run_id:
        raise errors.conflict("该 Run 缺少可验证的 experiment_config.json，禁止 AI 操作。",
                              "MANIFEST_REQUIRED")
    return data


def model_scope(run_id: str) -> dict:
    from src.uat_chat import memory
    folder = require_run(run_id)
    try:
        return memory.run_scope(folder)
    except Exception as exc:  # noqa: BLE001
        raise errors.conflict("Run 身份校验失败：%s" % exc, "RUN_SCOPE_INVALID")


def ensure_not_running(run_id: str) -> None:
    job = task_manager.job_for_run(run_id)
    if job and job.get("status") in task_manager.RUNNING_STATUSES:
        if not task_manager.job_is_stale(job):
            raise errors.conflict("该任务正在生成，写操作已拒绝。", "TASK_RUNNING")


@contextmanager
def run_write_lock(run_id: str, *, purpose: str = "api_write"):
    try:
        with run_lock.run_lock(run_id, purpose=purpose):
            yield
    except run_lock.RunBusyError as exc:
        raise errors.conflict(str(exc), "RUN_WRITE_BUSY")


def require_models_allowed() -> None:
    try:
        control.require_models_allowed()
    except control.ModelBlockedError as exc:
        raise errors.conflict(str(exc), exc.code)


def run_or_404(run_id: str) -> dict:
    try:
        return run_index.run_detail(run_id)
    except KeyError:
        raise errors.not_found("Run ID 不存在或身份校验未通过：%s" % run_id, "RUN_NOT_FOUND")
