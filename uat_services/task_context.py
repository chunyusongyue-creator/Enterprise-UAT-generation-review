"""Durable per-Run task context, shared by the Streamlit UI and FastAPI.

The on-disk schema is the one already used by ``app.py``
(``data/output/_uat_task_context/<run_id>.json``) so an unfinished task started
in one UI can be inspected and continued in the other.  This module contains no
Streamlit code and no global mutable state.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from . import active_timing, paths

STAGE_PREFLIGHT = "PREFLIGHT"
STAGE_WAITING = "WAITING_FOR_HUMAN"
STAGE_CLARIFICATION_REVIEW = "CLARIFICATION_REVIEW_PENDING"
STAGE_CLARIFICATION_APPROVED = "CLARIFICATION_APPROVED"
STAGE_PREFLIGHT_CONFIRMED = "PREFLIGHT_CONFIRMED"
STAGE_RUNNING = "RUNNING"
STAGE_STOPPING = "STOPPING"
STAGE_PAUSED = "PAUSED"
STAGE_FAILED = "FAILED"
STAGE_COMPLETED = "COMPLETED"

UNFINISHED_STAGES = (
    STAGE_PREFLIGHT, STAGE_WAITING, STAGE_CLARIFICATION_REVIEW,
    STAGE_CLARIFICATION_APPROVED, STAGE_PREFLIGHT_CONFIRMED,
    STAGE_RUNNING, STAGE_STOPPING, STAGE_PAUSED, STAGE_FAILED,
)


def task_context_path(run_id: str) -> Path:
    return paths.TASK_CONTEXT_DIR / (str(run_id or "").strip() + ".json")


def save_task_context(run_id: str, *, input_sha256: str = "", input_name: str = "",
                      stage: str = STAGE_PREFLIGHT, payload: Mapping | None = None,
                      drafts: Mapping | None = None, clarification_path: str = "",
                      preflight_confirmed: bool = False, input_path: str = "",
                      pipeline_status: str = "", preflight_payload: Mapping | None = None,
                      run_config: Mapping | None = None, job_id: str = "",
                      upload_id: str = "", estimate_snapshot: Mapping | None = None) -> dict:
    """Persist one unfinished task (questions + drafts + run configuration)."""
    base_payload = dict(payload) if isinstance(payload, Mapping) else {}
    full_payload = dict(preflight_payload) if isinstance(preflight_payload, Mapping) else {}
    previous = load_task_context(run_id)
    record = {
        "run_id": str(run_id or "").strip(),
        "input_sha256": str(input_sha256 or previous.get("input_sha256") or "").strip(),
        "input_name": str(input_name or previous.get("input_name") or ""),
        "input_path": str(input_path or previous.get("input_path") or ""),
        "stage": str(stage or STAGE_PREFLIGHT),
        "pipeline_status": str(pipeline_status or "").upper(),
        "saved_at": datetime.now().astimezone().isoformat(),
        "questions": list(
            base_payload.get("questions")
            or full_payload.get("questions")
            or full_payload.get("all_questions")
            or []),
        "optional_suggestions": list(
            base_payload.get("optional_suggestions")
            or full_payload.get("optional_suggestions")
            or []),
        "preflight_payload": {
            key: full_payload.get(key)
            for key in ("requirements", "questions", "optional_suggestions",
                        "all_questions", "blocking", "model_used",
                        "model_error", "classification_status", "counts")
            if key in full_payload
        },
        "drafts": {str(k): str(v) for k, v in (drafts or {}).items()
                   if str(v).strip()},
        "clarification_path": str(clarification_path or ""),
        "preflight_confirmed": bool(preflight_confirmed),
        "run_config": dict(run_config) if isinstance(run_config, Mapping) and run_config
        else dict(previous.get("run_config") or {}),
        "job_id": str(job_id or previous.get("job_id") or ""),
        "upload_id": str(upload_id or previous.get("upload_id") or ""),
        "created_at": str(previous.get("created_at")
                          or datetime.now().astimezone().isoformat()),
        "estimate_snapshot": dict(estimate_snapshot
                                  or previous.get("estimate_snapshot") or {}),
    }
    if not record["run_id"]:
        return {}
    paths.atomic_write_json(task_context_path(record["run_id"]), record)
    # Legacy single-file mirror kept for compatibility with the original app.
    paths.atomic_write_json(paths.OUTPUT_DIR / "_uat_run_context.json", record)
    return record


def update_stage(run_id: str, stage: str, **fields: Any) -> dict:
    current = load_task_context(run_id) or {"run_id": run_id}
    merged = dict(current)
    merged.update({key: value for key, value in fields.items() if value is not None})
    next_stage = str(stage or "").upper()
    if next_stage in (STAGE_WAITING, STAGE_CLARIFICATION_REVIEW):
        active_timing.mark_clarification_wait(merged)
    elif next_stage == STAGE_PAUSED:
        active_timing.mark_paused(merged, reason="STOPPED_BY_USER")
    elif next_stage == STAGE_RUNNING:
        active_timing.mark_running(merged)
    elif next_stage in (STAGE_COMPLETED, STAGE_FAILED):
        active_timing.mark_finished(merged)
    merged["stage"] = stage
    merged["saved_at"] = datetime.now().astimezone().isoformat()
    merged["last_state_transition_at"] = merged["saved_at"]
    if not merged.get("run_id"):
        merged["run_id"] = str(run_id)
    paths.atomic_write_json(task_context_path(run_id), merged)
    return merged


def load_task_context(run_id: str) -> dict:
    if not str(run_id or "").strip():
        return {}
    data = paths.read_json(task_context_path(run_id), {})
    return data if isinstance(data, dict) else {}


def list_task_contexts() -> list[dict]:
    items: list[dict] = []
    try:
        files = sorted(paths.TASK_CONTEXT_DIR.glob("*.json"))
    except OSError:
        return items
    for file in files:
        data = paths.read_json(file, None)
        if isinstance(data, dict) and str(data.get("run_id") or "").strip():
            items.append(data)
    items.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    return items


def list_resumable_tasks() -> list[dict]:
    """Unfinished task contexts, newest first; COMPLETED is never resumable."""
    return [item for item in list_task_contexts()
            if str(item.get("stage") or "").upper() != STAGE_COMPLETED]
