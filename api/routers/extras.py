"""Workbench estimate and the original Demo fixture Run."""
from __future__ import annotations

import json
from datetime import datetime
from uuid import uuid4

from fastapi import APIRouter, Query

from uat_services import case_store, demo_fixture, paths, run_index, runtime_estimate, task_context

from .. import errors
from ..schemas import EstimateOut

router = APIRouter(prefix="/api/tools", tags=["tools"])

DEMO_FIELDS = ("Test Case ID", "Requirement ID", "Scenario", "Preconditions",
               "Test Data", "Steps", "Expected Result", "Test Type", "Priority",
               "Review Status")


@router.get("/estimate", response_model=EstimateOut)
def estimate(requirement_count: int = Query(default=5, ge=1, le=10000),
             test_case_count: int | None = Query(default=None, ge=0, le=100000)) -> EstimateOut:
    """The original app.py estimator, shown before a new Run is started."""
    seconds, basis, mode = runtime_estimate._estimate_total_runtime(
        requirement_count, test_case_count=test_case_count)
    low, high = runtime_estimate.RUNTIME_RANGE_FACTORS.get(mode, (0.8, 1.7))
    if seconds is None:
        low_seconds = None
        high_seconds = None
        range_low = ""
        range_high = ""
    else:
        low_seconds = round(seconds * low, 1)
        high_seconds = round(seconds * high, 1)
        range_low = runtime_estimate._format_duration(low_seconds)
        range_high = runtime_estimate._format_duration(high_seconds)
    return EstimateOut(
        requirement_count=requirement_count,
        test_case_count=test_case_count,
        estimate_seconds=None if seconds is None else round(seconds, 1),
        estimate_mode=mode,
        estimate_basis=basis,
        lower_seconds=low_seconds,
        upper_seconds=high_seconds,
        range_low=range_low,
        range_high=range_high,
    )


@router.post("/demo/run", status_code=201)
def create_demo_run(language: str = "zh") -> dict:
    """Create the original synthetic Demo Run (no model, clearly demo_mode)."""
    rows = demo_fixture.build_demo_rows(language)
    cleaned = case_store.clean_rows(rows)
    rendered = case_store.ensure_review_fields(cleaned)
    run_id = "demo_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
    folder = paths.RUNS_DIR / run_id
    if folder.exists():
        raise errors.conflict("Demo Run ID 冲突，请重试。", "DEMO_ID_CONFLICT")
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {
        "run_id": run_id,
        "demo_mode": True,
        "model": "demo-local",
        "generator_prompt_version": "DEMO",
        "llm_backend": "demo",
        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "input_file_name": "Demo fixture (synthetic)",
        "source_requirement_mode": "DEMO_FIXTURE",
        "note": "Synthetic demo data. No model was called; not a real UAT result.",
    }
    paths.atomic_write_json(folder / "experiment_config.json", manifest)
    (folder / "UAT_Final.xlsx").write_bytes(
        case_store.workbook_bytes(rendered, sheet_title="Demo Final"))
    (folder / "UAT_Initial.xlsx").write_bytes(
        case_store.workbook_bytes(rendered, sheet_title="Demo Initial"))
    (folder / "demo_fixture.json").write_text(
        json.dumps({"rows": rendered, "language": language, "synthetic": True},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    task_context.save_task_context(
        run_id, input_name="Demo fixture (synthetic)", stage=task_context.STAGE_COMPLETED,
        run_config={"backend": "demo", "model": "demo-local",
                    "prompt_version": "DEMO", "bank_v1": False, "react": False,
                    "issue_agent": False, "language": language})
    from src.uat_chat import memory
    try:
        memory.save_case_workspace(folder, rendered)
        memory.run_scope(folder)
    except Exception:  # noqa: BLE001 - workspace is optional for a demo
        pass
    run_index.invalidate_run_cache()
    return {"ok": True, "run_id": run_id, "demo": True, "rows": len(rendered),
            "folder": paths.relative_to_project(folder)}
