"""History Runs: metadata list, on-demand detail, log, delete (quarantine)."""
from __future__ import annotations

import os
import shutil
from datetime import datetime

from fastapi import APIRouter

from uat_services import case_store, paths, run_index, task_manager

from .. import deps, errors
from ..schemas import RunDeleteIn, RunRenameIn

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("")
def list_runs(page: int = 1, page_size: int = 25, search: str = "",
              status: str = "", demo: str = "", model: str = "") -> dict:
    page = max(1, page)
    page_size = max(1, min(200, page_size))
    items = run_index.list_runs()
    if search:
        needle = search.strip().casefold()
        items = [item for item in items
                 if needle in item["run_id"].casefold()
                 or needle in str(item.get("display_name") or "").casefold()
                 or needle in item["folder_name"].casefold()
                 or needle in item["input_file_name"].casefold()
                 or needle in item["model"].casefold()]
    if status:
        items = [item for item in items if item["status"] == status]
    if demo in ("true", "false"):
        flag = demo == "true"
        items = [item for item in items if bool(item["demo"]) == flag]
    if model:
        items = [item for item in items if item["model"] == model]
    total = len(items)
    start = (page - 1) * page_size
    return {
        "items": items[start:start + page_size],
        "total": total,
        "page": page,
        "page_size": page_size,
        "data_version": paths.version_token(total, len(items), page, search, status),
    }


@router.get("/{run_id}")
def get_run(run_id: str) -> dict:
    try:
        detail = run_index.run_detail(run_id)
    except KeyError:
        raise errors.not_found("Run ID 不存在或身份校验未通过：%s" % run_id, "RUN_NOT_FOUND")
    detail["review_versions"] = case_store.list_review_versions(run_id)
    detail["task"] = task_manager.job_for_run(run_id)
    return detail


@router.post("/{run_id}/rename")
def rename_run(run_id: str, payload: RunRenameIn, session: deps.SessionDep) -> dict:
    """Change ONLY the display label; never move or rename the Run directory.

    The immutable Run ID remains the business key for every case, chat, log,
    checkpoint, score and export operation.
    """
    folder = deps.require_run(run_id)
    from uat_services import run_display
    try:
        label = run_display.save(run_id, payload.new_name)
    except (OSError, ValueError) as exc:
        raise errors.conflict(str(exc), "RENAME_REFUSED")
    run_index.invalidate_run_cache()
    return {"ok": True, "run_id": run_id, "display_name": label,
            "folder_name": folder.name,
            "physical_move": False}


@router.get("/{run_id}/summary")
def live_summary(run_id: str) -> dict:
    """Same summary implementation as Streamlit, built without writing history."""
    deps.require_run(run_id)
    from uat_services import run_summary_service
    summary = run_summary_service.build_summary_for_run(run_id)
    return {"run_id": run_id, "available": bool(summary), "summary": summary}


@router.get("/{run_id}/estimate")
def run_estimate(run_id: str) -> dict:
    from uat_services import run_summary_service, runtime_estimate
    deps.require_run(run_id)
    detail = run_index.run_detail(run_id)
    requirement_count = len(detail.get("requirements") or [])
    if not requirement_count:
        requirement_count = 1
    seconds, basis, mode = runtime_estimate._estimate_total_runtime(
        requirement_count, test_case_count=None)
    low, high = runtime_estimate.RUNTIME_RANGE_FACTORS.get(mode, (0.8, 1.7))
    if seconds is None:
        lower_seconds = None
        upper_seconds = None
    else:
        lower_seconds = round(seconds * low, 1)
        upper_seconds = round(seconds * high, 1)
    return {
        "run_id": run_id,
        "requirement_count": requirement_count,
        "estimate_seconds": seconds,
        "estimate_basis": basis,
        "estimate_mode": mode,
        "lower_seconds": lower_seconds,
        "upper_seconds": upper_seconds,
        "source": "app.py _estimate_total_runtime (extracted verbatim)",
    }


@router.get("/{run_id}/requirements")
def get_requirements(run_id: str) -> dict:
    deps.require_run(run_id)
    items = run_index.requirements(run_id)
    return {"run_id": run_id, "items": items, "total": len(items)}


@router.get("/{run_id}/files")
def get_files(run_id: str) -> dict:
    deps.require_run(run_id)
    return {"run_id": run_id, "items": run_index.files(run_id)}


@router.get("/{run_id}/log")
def get_log(run_id: str, limit: int = 800) -> dict:
    deps.require_run(run_id)
    try:
        return run_index.run_log(run_id, max_lines=max(1, min(4000, limit)))
    except KeyError:
        raise errors.not_found("Run ID 不存在或身份校验未通过：%s" % run_id, "RUN_NOT_FOUND")


@router.get("/{run_id}/failure")
def get_failure(run_id: str) -> dict:
    deps.require_run(run_id)
    return {"run_id": run_id, **run_index.summarize_failure(run_id)}


@router.delete("/{run_id}")
def delete_run(run_id: str, payload: RunDeleteIn, session: deps.SessionDep) -> dict:
    """Remove a Run from history by moving it to a recoverable quarantine.

    The Run ID must be typed back by the caller; a running task is never
    deleted and no file outside ``data/output/runs`` is touched.
    """
    if str(payload.confirm).strip() != run_id:
        raise errors.bad_request("确认值必须与 Run ID 完全一致。", "CONFIRM_MISMATCH")
    folder = deps.require_run(run_id)
    if session.editing_run_id == run_id:
        raise errors.conflict("该 Run 正在编辑工作区中，请先退出编辑工作区再删除。",
                              "RUN_IN_USE")
    job = task_manager.job_for_run(run_id)
    if job and job.get("status") in task_manager.RUNNING_STATUSES \
            and not task_manager.job_is_stale(job):
        raise errors.conflict("该 Run 仍有后台任务在运行，不能删除。", "RUN_RUNNING")
    if not paths.is_within(folder, paths.RUNS_DIR) or folder.parent.resolve() != paths.RUNS_DIR.resolve():
        raise errors.bad_request("Run 路径校验失败。", "RUN_PATH_INVALID")
    quarantine_root = paths.ensure_dir(paths.OUTPUT_DIR / "_deleted_runs")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = quarantine_root / ("%s_%s" % (run_id, stamp))
    if target.exists():
        raise errors.conflict("隔离目录已存在，请稍后重试。", "QUARANTINE_EXISTS")
    try:
        shutil.move(str(folder), str(target))
    except OSError as exc:
        raise errors.conflict("无法移动该 Run 目录：%s" % exc, "RUN_DELETE_FAILED")
    context_file = paths.TASK_CONTEXT_DIR / (run_id + ".json")
    if context_file.is_file():
        try:
            shutil.move(str(context_file), str(target / "task_context.json"))
        except OSError:
            pass
    run_index.invalidate_run_cache()
    return {"ok": True, "run_id": run_id, "quarantined_to": paths.relative_to_project(target),
            "recoverable": True}


@router.get("/{run_id}/availability")
def availability(run_id: str) -> dict:
    deps.require_run(run_id)
    return {"run_id": run_id,
            "final_excel": case_store.final_excel(run_id) is not None,
            "review_versions": len(case_store.list_review_versions(run_id)),
            "editable": case_store.review_directory(run_id) is not None}
