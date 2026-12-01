"""Explicit workspace switching for the current browser session."""
from __future__ import annotations

from fastapi import APIRouter

from uat_services import control, paths, run_index, scheduler, task_manager

from .. import deps, errors, session as session_store
from ..schemas import PreferencesIn, WorkspaceSwitchIn

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


def _brief(run_id: str) -> dict | None:
    if not run_id:
        return None
    for item in run_index.list_runs():
        if item["run_id"] == run_id:
            return item
    return None


@router.get("")
def get_workspaces(session: deps.SessionDep) -> dict:
    snap = scheduler.snapshot()
    running = list(snap.get("running") or [])
    job = running[0] if running else None
    running_run_id = str((job or {}).get("run_id") or "")
    control_state = control.snapshot()
    return {
        "client_id": session.client_id,
        "language": session.language,
        "preferences": {
            "backend": session.backend, "model": session.model,
            "prompt_version": session.prompt_version, "bank_v1": session.bank_v1,
            "react": session.react, "issue_agent": session.issue_agent,
        },
        "viewing": _brief(session.viewing_run_id),
        "editing": _brief(session.editing_run_id),
        "active_job": {"run_id": running_run_id,
                       "status": (job or {}).get("status", ""),
                       "job_id": (job or {}).get("job_id", "")} if job else None,
        "scheduler": snap,
        "running_count": snap["running_count"],
        "queued_count": snap["queued_count"],
        "concurrency_limit": snap["concurrency_limit"],
        "models_blocked": control_state["models_blocked"],
        "block_reason": control_state["block_reason"],
        "updated_at": session.updated_at,
    }


@router.post("/switch")
def switch_workspace(payload: WorkspaceSwitchIn, session: deps.SessionDep) -> dict:
    folder = deps.require_run(payload.run_id)
    run = _brief(payload.run_id)
    if payload.mode == "preview":
        # Preview NEVER changes the AI Chat / edit target.
        session.viewing_run_id = payload.run_id
    else:
        session.editing_run_id = payload.run_id
        session.viewing_run_id = payload.run_id
    session_store.save(session)
    return {"ok": True, "mode": payload.mode, "run_id": payload.run_id,
            "folder": paths.relative_to_project(folder), "run": run,
            "editing_run_id": session.editing_run_id}


@router.delete("")
def clear_workspace(session: deps.SessionDep) -> dict:
    session_store.clear(session.client_id)
    return {"ok": True, "editing_run_id": "", "viewing_run_id": ""}


@router.patch("/preferences")
def update_preferences(payload: PreferencesIn, session: deps.SessionDep) -> dict:
    data = payload.model_dump(exclude_none=True)
    if "model" in data and "prompt_version" not in data:
        try:
            from src.llm.model_registry import get_generator_prompt_versions
            allowed = get_generator_prompt_versions(data["model"])
        except Exception:  # noqa: BLE001
            allowed = ("H0",)
        if session.prompt_version not in allowed:
            session.prompt_version = allowed[0]
    for key, value in data.items():
        setattr(session, key, value)
    if payload.backend == "codebuddy_cli":
        # CodeBuddy does not use BANK_V1 (explicit capability boundary).
        session.bank_v1 = False
        session.react = False
    session_store.save(session)
    return {"ok": True, "preferences": {
        "language": session.language, "backend": session.backend,
        "model": session.model, "prompt_version": session.prompt_version,
        "bank_v1": session.bank_v1, "react": session.react,
        "issue_agent": session.issue_agent}}


@router.get("/{run_id}/context")
def run_context(run_id: str, session: deps.SessionDep) -> dict:
    folder = deps.require_run(run_id)
    job = task_manager.job_for_run(run_id)
    task = paths.read_json(paths.TASK_CONTEXT_DIR / (run_id + ".json"), {}) or {}
    return {
        "run_id": run_id,
        "folder": paths.relative_to_project(folder),
        "is_viewing": session.viewing_run_id == run_id,
        "is_editing": session.editing_run_id == run_id,
        "job": job,
        "task_stage": str(task.get("stage") or ""),
    }
