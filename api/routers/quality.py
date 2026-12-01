"""Quality page data: existing artifacts only, read on demand, no model calls."""
from __future__ import annotations

from fastapi import APIRouter

from uat_services import case_store, human_review, paths, quality_read, run_index

from .. import deps, errors
from ..schemas import AcReviewIn, HumanDecisionIn

router = APIRouter(prefix="/api/runs/{run_id}/quality", tags=["quality"])


@router.get("")
def get_quality(run_id: str) -> dict:
    deps.require_run(run_id)
    try:
        payload = quality_read.run_quality(run_id)
    except KeyError:
        raise errors.not_found("Run ID 不存在：%s" % run_id, "RUN_NOT_FOUND")
    return payload


@router.get("/workspace")
def workspace_quality(run_id: str) -> dict:
    """Current workspace stats; original generation metrics remain separate."""
    deps.require_run(run_id)
    from uat_services import workspace_quality
    return workspace_quality.build(run_id)


@router.get("/metrics")
def get_metrics(run_id: str) -> dict:
    deps.require_run(run_id)
    return {"run_id": run_id, **quality_read.run_summary_metrics(run_id)}


@router.get("/artifact/{key}")
def get_artifact(run_id: str, key: str) -> dict:
    deps.require_run(run_id)
    if key not in quality_read.ARTIFACTS:
        raise errors.bad_request("未知的质量产物：%s" % key, "UNKNOWN_ARTIFACT")
    folder = deps.require_run(run_id)
    item = quality_read._load(folder, quality_read.ARTIFACTS[key])
    return {"run_id": run_id, "key": key, **item}


@router.get("/human-review")
def get_human_review(run_id: str) -> dict:
    deps.require_run(run_id)
    try:
        record = human_review.read_human_review(run_id)
    except human_review.HumanReviewError as exc:
        raise errors.conflict(str(exc), exc.code)
    decisions = [item for item in record.get("decisions", []) if isinstance(item, dict)]
    counts = {"CONFIRMED": 0, "REJECTED": 0, "PENDING": 0}
    for item in decisions:
        decision = str(item.get("decision") or "")
        if decision in counts:
            counts[decision] += 1
    return {"run_id": run_id, "available": bool(decisions),
            "data": record, "decisions": decisions, "counts": counts,
            "file": "bank_v1/human_evidence_review.json",
            "schema_version": record.get("schema_version")}


@router.get("/human-review/candidates")
def get_human_candidates(run_id: str, case_id: str = "") -> dict:
    deps.require_run(run_id)
    try:
        return human_review.candidates(run_id, case_id=case_id)
    except human_review.HumanReviewError as exc:
        raise errors.conflict(str(exc), exc.code)


@router.post("/human-review/decisions")
def write_human_decision(run_id: str, payload: HumanDecisionIn,
                         session: deps.SessionDep) -> dict:
    folder = deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    if case_store.final_excel(run_id) is None:
        raise errors.conflict("该 Run 没有可信的 Final Excel。", "NO_FINAL_EXCEL")
    try:
        item = human_review.write_human_decision(
            run_id=run_id, case_id=payload.case_id,
            requirement_id=payload.requirement_id, candidate=payload.candidate,
            decision=payload.decision, note=payload.note)
    except human_review.HumanReviewError as exc:
        raise errors.conflict(str(exc), exc.code)
    return {"ok": True, "run_id": run_id, "decision": item,
            "folder": paths.relative_to_project(folder)}


@router.get("/ac-attribution")
def get_ac_attribution(run_id: str) -> dict:
    deps.require_run(run_id)
    try:
        return human_review.read_ac_attribution(run_id)
    except human_review.HumanReviewError as exc:
        raise errors.conflict(str(exc), exc.code)


@router.post("/ac-attribution/review")
def write_ac_attribution(run_id: str, payload: AcReviewIn,
                         session: deps.SessionDep) -> dict:
    deps.require_editing(session, run_id)
    deps.ensure_not_running(run_id)
    try:
        item = human_review.write_ac_review(
            run_id=run_id, case_id=payload.case_id,
            decision=payload.decision, note=payload.note)
    except human_review.HumanReviewError as exc:
        raise errors.conflict(str(exc), exc.code)
    return {"ok": True, "run_id": run_id, "decision": item}


@router.get("/review-analysis")
def review_analysis(run_id: str) -> dict:
    deps.require_run(run_id)
    from .cases import _workspace_rows
    rows, source = _workspace_rows(run_id)
    columns = case_store.review_columns(rows)
    try:
        result = human_review.review_analysis(run_id, rows, columns)
    except human_review.HumanReviewError as exc:
        raise errors.conflict(str(exc), exc.code)
    result["workspace_source"] = source
    result["rows"] = len(rows)
    return result


@router.get("/artifact/{key}/download")
def download_artifact(run_id: str, key: str):
    deps.require_run(run_id)
    if key not in quality_read.ARTIFACTS:
        raise errors.bad_request("未知的质量产物：%s" % key, "UNKNOWN_ARTIFACT")
    folder = deps.require_run(run_id)
    item = quality_read._load(folder, quality_read.ARTIFACTS[key])
    if not item.get("available"):
        raise errors.not_found("产物不存在：%s" % key, "ARTIFACT_NOT_FOUND")
    file = folder / str(item.get("file") or "")
    if not paths.is_within(file, folder) or not file.is_file():
        raise errors.not_found("产物不存在或路径不安全。", "ARTIFACT_NOT_FOUND")
    from fastapi.responses import FileResponse
    return FileResponse(str(file), filename=file.name,
                        media_type="application/octet-stream")


@router.get("/summary")
def get_quality_summary(run_id: str) -> dict:
    """Compact counters for the overview cards (no case-level rows)."""
    deps.require_run(run_id)
    quality = quality_read.run_quality(run_id)
    summary = run_index.run_detail(run_id).get("summary") or {}
    return {
        "run_id": run_id,
        "pipeline_status": quality["pipeline_status"],
        "gate_status": quality["gate_status"],
        "pipeline_completed": quality["pipeline_completed"],
        "counts_v2": quality["counts_v2"],
        "counts_v1": quality.get("counts_v1") or {},
        "counts_evidence_v1": quality.get("counts_evidence_v1") or {},
        "counts_v2_source": quality["counts_v2_source"],
        "coverage": quality["coverage"],
        "reviewer_counts": quality["reviewer"]["counts"],
        "repair_count": len(quality["repair"]["records"]),
        "repair_batch_count": summary.get("repair_batch_count"),
        "repair_round_count": len(quality["repair"].get("rounds") or []),
        "repair_max_rounds": 3,
        "case_classification_counts": (
            (quality["repair"].get("classification") or {}).get("counts") or {}),
        "evidence_counts": quality["evidence"]["counts"],
        "human_review_available": quality["human_review"]["available"],
        "human_review": quality["human_review"],
        "summary_source": "generation_artifact",
        "summary_status": str(summary.get("final_pipeline_status") or
                              summary.get("graph_status") or ""),
        "final_case_count": summary.get("final_test_case_count"),
        "requirement_count": summary.get("requirement_count"),
        "reviewer_status": summary.get("reviewer_status"),
    }
