"""Independent model scoring (existing engine, no LLM, not tied to the pipeline)."""
from __future__ import annotations

import io
import json
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, File, Form, UploadFile

from uat_services import case_scoring, control, paths, run_index, scoring_uploads

from .. import deps, errors
from ..schemas import (CaseScoringStartIn, ScoringCompareIn,
                       ScoringCompareUploadsIn, ScoringUploadOut)

router = APIRouter(prefix="/api/scoring", tags=["scoring"])

EVALUATION_DIR = paths.DATA_DIR / "evaluation"
_NAME = re.compile(r"^[A-Za-z0-9_.\-\u4e00-\u9fff]{1,180}$")


def _evaluation_files() -> list[dict]:
    items = []
    if EVALUATION_DIR.is_dir():
        for file in sorted(EVALUATION_DIR.rglob("*.json")):
            if file.is_symlink() or not file.is_file():
                continue
            if file.parent != EVALUATION_DIR and "runs" not in file.parts:
                continue
            try:
                stat = file.stat()
            except OSError:
                continue
            items.append({"name": str(file.relative_to(EVALUATION_DIR)).replace("\\", "/"),
                          "size": stat.st_size,
                          "modified": datetime.fromtimestamp(stat.st_mtime).isoformat(
                              timespec="seconds")})
    return items


def _resolve_evaluation(name: str) -> Path:
    candidate = (EVALUATION_DIR / name).resolve()
    if not paths.is_within(candidate, EVALUATION_DIR) or not candidate.is_file() \
            or candidate.suffix.lower() != ".json":
        raise errors.not_found("评分结果文件不存在：%s" % name, "EVALUATION_FILE_NOT_FOUND")
    return candidate


def _read(path: Path) -> io.BytesIO:
    if path.stat().st_size > 30 * 1024 * 1024:
        raise errors.bad_request("评分文件过大。", "FILE_TOO_LARGE")
    return io.BytesIO(path.read_bytes())


@router.get("/options")
def options() -> dict:
    return {
        "independent": True,
        "model_calls_performed": 0,
        "engine": "src/model_evaluation/model_evaluation_engine.py",
        "dimensions": ["semantic_quality", "coverage", "traceability", "completeness",
                       "scenario_diversity", "gap_handling", "efficiency", "reliability"],
        "note_zh": "独立评分只读取已生成的 evaluation_results.json 与 UAT 文件，"
                   "使用独立权重与评分架构，不调用主 Pipeline 的 Backend。",
        "note_en": "Independent scoring reads existing evaluation results and UAT files "
                   "with its own weights and architecture; it does not use the pipeline backend.",
        "requirements": {"evaluation_results": True, "uat_file": True,
                         "usage_log": False, "timing_log": False, "generation_plan": False},
    }


@router.get("/artifacts")
def artifacts() -> dict:
    return {"items": _evaluation_files(), "directory": "data/evaluation"}


@router.get("/artifacts/{name:path}")
def artifact_detail(name: str) -> dict:
    path = _resolve_evaluation(name)
    payload = paths.read_json(path, None)
    return {"name": name, "size": path.stat().st_size,
            "available": payload is not None,
            "data": payload if path.stat().st_size <= 2_000_000 else None,
            "truncated": path.stat().st_size > 2_000_000}


@router.get("/runs")
def scored_runs() -> dict:
    items = []
    for run in run_index.list_runs():
        folder = paths.run_folder(run["run_id"])
        if folder is None:
            continue
        evaluation = folder / "evaluation_results.json"
        final = folder / "UAT_Final.xlsx"
        if evaluation.is_file() and final.is_file():
            items.append({"run_id": run["run_id"], "model": run["model"],
                          "evaluation_file": "evaluation_results.json"})
    return {"items": items, "total": len(items)}


@router.post("/compare")
def compare(payload: ScoringCompareIn) -> dict:
    """Run the existing independent engine on selected Run artifacts (pure Python)."""
    try:
        from src.model_evaluation.model_evaluation_engine import ModelEvaluationEngine
    except Exception as exc:  # noqa: BLE001
        raise errors.unavailable("独立评分引擎不可用：%s" % exc, "SCORING_ENGINE_UNAVAILABLE")
    outcomes = []
    engine = ModelEvaluationEngine(requirement_count=payload.requirement_count)
    for run_id in payload.runs:
        folder = deps.require_run(run_id)
        evaluation = folder / "evaluation_results.json"
        final = folder / "UAT_Final.xlsx"
        if not evaluation.is_file() or not final.is_file():
            raise errors.conflict(
                "Run %s 缺少 evaluation_results.json 或 UAT_Final.xlsx；请先用独立评分流程生成。" % run_id,
                "SCORING_INPUT_MISSING")
        manifest = paths.read_json(folder / "experiment_config.json", {}) or {}
        files = {
            "run": len(outcomes) + 1,
            "model": run_id,
            "model_label": "%s · %s" % (run_id, str(manifest.get("model") or "")),
            "evaluation_results": _read(evaluation),
            "uat_file": io.BytesIO(final.read_bytes()),
        }
        for key, name in (("usage_log", "codebuddy_usage_run.jsonl"),
                          ("timing_log", "agent_timing_run.jsonl"),
                          ("generation_plan", "generation_plan.json")):
            candidate = folder / name
            if candidate.is_file():
                files[key] = _read(candidate)
        try:
            score = engine.evaluate_run(files)
        except Exception as exc:  # noqa: BLE001 - an engine rejection is not a score
            raise errors.conflict("Run %s 评分失败：%s" % (run_id, exc), "SCORING_FAILED")
        outcomes.append({"run_id": run_id, "score": score})
    return {"ok": True, "engine": "independent", "model_calls_performed": 0,
            "requirement_count": payload.requirement_count, "outcomes": outcomes}


@router.post("/uploads", response_model=ScoringUploadOut, status_code=201)
async def upload_scoring_file(kind: str = Form(...), file: UploadFile = File(...)) -> ScoringUploadOut:
    content = await file.read()
    try:
        record = scoring_uploads.save_upload(file.filename or "upload", content, kind=kind)
    except scoring_uploads.ScoringUploadError as exc:
        raise errors.bad_request(str(exc), exc.code)
    return ScoringUploadOut(**{key: record[key] for key in
                               ("upload_id", "kind", "name", "size", "sha256", "created_at")})


@router.post("/compare-uploads")
def compare_uploads(payload: ScoringCompareUploadsIn) -> dict:
    """Original independent engine, two uploaded model groups side by side.

    Pure Python: no model call and therefore not blocked by model controls.
    """
    try:
        from src.model_evaluation.model_evaluation_engine import ModelEvaluationEngine
    except Exception as exc:  # noqa: BLE001
        raise errors.unavailable("独立评分引擎不可用：%s" % exc, "SCORING_ENGINE_UNAVAILABLE")
    engine = ModelEvaluationEngine(requirement_count=payload.requirement_count)
    outcomes = []
    evaluators = []
    for group in payload.groups:
        files = {
            "run": len(outcomes) + 1,
            "model": group.label,
            "model_label": group.label,
            "evaluation_results": scoring_uploads.handle(
                group.evaluation_upload, "evaluation_results"),
            "uat_file": scoring_uploads.handle(group.uat_upload, "uat"),
        }
        for key, upload_id in (("usage_log", group.usage_upload),
                               ("timing_log", group.timing_upload),
                               ("generation_plan", group.plan_upload)):
            if upload_id:
                kind = {"usage_log": "usage", "timing_log": "timing",
                        "generation_plan": "plan"}[key]
                files[key] = scoring_uploads.handle(upload_id, kind)
        try:
            score = engine.evaluate_run(files)
        except scoring_uploads.ScoringUploadError as exc:
            raise errors.bad_request(str(exc), exc.code)
        except Exception as exc:  # noqa: BLE001 - an engine rejection is not a score
            raise errors.conflict("评分失败（%s）：%s" % (group.label, exc), "SCORING_FAILED")
        outcomes.append({"label": group.label, "score": score})
        evaluator = {}
        if group.metadata_upload:
            try:
                metadata = json.loads(
                    scoring_uploads.handle(group.metadata_upload,
                                           "evaluation_metadata").getvalue().decode("utf-8-sig"))
                if isinstance(metadata, dict):
                    evaluator = {
                        "evaluator_model_id": metadata.get("evaluator_model_id")
                        or metadata.get("evaluation_model") or "",
                        "evaluator_backend": metadata.get("evaluator_backend")
                        or metadata.get("evaluation_backend") or "",
                        "rubric_version": metadata.get("rubric_version") or "",
                        "prompt_sha256": metadata.get("evaluation_prompt_sha256") or "",
                    }
            except Exception:  # noqa: BLE001 - missing metadata is not a scoring failure
                evaluator = {}
        evaluators.append({"label": group.label, **evaluator})
    known = [item for item in evaluators if item.get("evaluator_model_id")]
    comparable = bool(len(known) == len(evaluators) and len(known) >= 2
                     and len({(item.get("evaluator_model_id"), item.get("rubric_version"))
                              for item in known}) == 1)
    fairness = {
        "comparable": comparable,
        "unknown_metadata": len(known) != len(evaluators),
        "evaluators": evaluators,
        "warning_zh": "" if comparable else
        "这些结果集的评分模型或评分规则不同/未提供；语义分数不可直接视为完全可比。"
        "确定性 Coverage、Traceability、AC 统计仍按实际数据展示。",
        "warning_en": "" if comparable else
        "These result sets use different or unknown evaluator models/rules; "
        "semantic scores are not strictly comparable. Deterministic coverage/"
        "traceability/AC statistics remain valid.",
    }
    return {"ok": True, "engine": "independent", "model_calls_performed": 0,
            "requirement_count": payload.requirement_count, "outcomes": outcomes,
            "fairness": fairness}


@router.get("/case-models")
def case_models() -> dict:
    return {"items": case_scoring.models(),
            "default": case_scoring.default_model(),
            "note": "Kimi K3 (CodeBuddy CLI) is preferred; DeepSeek V4.1 Flash "
                    "(Direct API) is only used when the operator explicitly selects it "
                    "and it is configured."}


@router.post("/cases/start", status_code=202)
def start_case_scoring(payload: CaseScoringStartIn) -> dict:
    try:
        return case_scoring.start_job(
            run_id=payload.run_id.strip(),
            uat_upload=payload.uat_upload.strip(),
            requirements_upload=payload.requirements_upload.strip(),
            model=payload.model, timeout=payload.timeout,
            batch_size=payload.batch_size)
    except control.ModelBlockedError as exc:
        raise errors.conflict(str(exc), exc.code)
    except case_scoring.ScoringError as exc:
        raise errors.conflict(str(exc), "SCORING_START_FAILED")


@router.get("/cases")
def list_case_scoring(limit: int = 50) -> dict:
    return {"items": case_scoring.list_jobs(limit=max(1, min(200, limit)))}


@router.get("/cases/{job_id}")
def get_case_scoring(job_id: str) -> dict:
    try:
        return case_scoring.status(job_id)
    except case_scoring.ScoringError as exc:
        raise errors.not_found(str(exc), "SCORING_JOB_NOT_FOUND")


@router.get("/cases/{job_id}/log")
def case_scoring_log(job_id: str, after_bytes: int = 0) -> dict:
    try:
        case_scoring.status(job_id)
    except case_scoring.ScoringError as exc:
        raise errors.not_found(str(exc), "SCORING_JOB_NOT_FOUND")
    return case_scoring.read_log(job_id, after_bytes=after_bytes)


@router.post("/cases/{job_id}/stop")
def stop_case_scoring(job_id: str) -> dict:
    try:
        return case_scoring.stop_job(job_id)
    except case_scoring.ScoringError as exc:
        raise errors.not_found(str(exc), "SCORING_JOB_NOT_FOUND")


@router.get("/cases/{job_id}/result")
def case_scoring_result(job_id: str) -> dict:
    try:
        return case_scoring.result(job_id)
    except case_scoring.ScoringError as exc:
        raise errors.conflict(str(exc), "SCORING_RESULT_NOT_READY")


@router.get("/cases/{job_id}/metadata/download")
def download_case_scoring_metadata(job_id: str):
    try:
        payload = case_scoring.result(job_id)
    except case_scoring.ScoringError as exc:
        raise errors.conflict(str(exc), "SCORING_RESULT_NOT_READY")
    from fastapi.responses import Response
    return Response(
        content=json.dumps(payload["metadata"], ensure_ascii=False,
                           indent=2).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition":
                 "attachment; filename=\"%s_evaluation_run_metadata.json\"" % job_id})


@router.get("/cases/{job_id}/download")
def download_case_scoring(job_id: str):
    try:
        payload = case_scoring.result(job_id)
    except case_scoring.ScoringError as exc:
        raise errors.conflict(str(exc), "SCORING_RESULT_NOT_READY")
    from fastapi.responses import Response
    import json
    return Response(
        content=json.dumps(payload["results"], ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json",
        headers={"Content-Disposition":
                 "attachment; filename=\"%s_evaluation_results.json\"" % job_id})


@router.get("/ac-context/{run_id}")
def ac_context(run_id: str) -> dict:
    """New AC facts shown beside comparison; never folded into score weights."""
    from uat_services import human_review
    folder = deps.require_run(run_id)
    coverage = paths.read_json(folder / "bank_v1" / "final_ac_coverage.json", {}) or {}
    validation = paths.read_json(folder / "bank_v1" / "final_validation.json", {}) or {}
    gate = paths.read_json(folder / "final_pipeline_status.json", {}) or {}
    claims = paths.read_json(folder / "bank_v1" / "ac_ref.json", {}) or {}
    counts = {"CONFIRMED": 0, "REJECTED": 0, "PENDING": 0}
    human_available = True
    try:
        human = human_review.read_human_review(run_id)
        for item in human.get("decisions", []):
            decision = str(item.get("decision") or "")
            if decision in counts:
                counts[decision] += 1
    except Exception:  # noqa: BLE001
        human_available = False
    validator_counts = validation.get("counts_v2") or {}
    return {
        "run_id": run_id,
        "available": bool(coverage) or bool(validator_counts),
        "formal_ac": {
            "total": coverage.get("total_formal_acs"),
            "candidate_covered": coverage.get("candidate_covered_ac_count"),
            "candidate_uncovered": coverage.get("candidate_uncovered_ac_count"),
            "candidate_status": coverage.get("candidate_coverage_status"),
        },
        "actual_case_ac_refs": len((claims.get("cases") or {})),
        "human_ac": {**counts, "available": human_available},
        "missing_evidence": validator_counts.get("NEEDS_EVIDENCE"),
        "validator_counts_v2": validator_counts,
        "final_gate": {
            "pipeline_status": gate.get("pipeline_status"),
            "gate_status": gate.get("gate_status"),
            "pipeline_completed": gate.get("pipeline_completed"),
        },
        "score_weight": "NOT_APPLIED",
        "note": "Candidate coverage is NOT human-confirmed coverage; no AC statistic "
                "changes the original comparison weights.",
    }


@router.get("/evaluation-rules")
def evaluation_rules() -> dict:
    base = paths.PROJECT_ROOT / "src" / "evaluation"
    result = {}
    for name in ("evaluation_rules.json", "scoring_models.py", "uat_scoring.py"):
        file = base / name
        result[name] = {"present": file.is_file(),
                        "size": file.stat().st_size if file.is_file() else 0}
    model_standards = Path("src/model_evaluation/evaluation_standards.json")
    file = paths.PROJECT_ROOT / model_standards
    result["evaluation_standards.json"] = {
        "present": file.is_file(), "size": file.stat().st_size if file.is_file() else 0}
    return {"independent_configuration": result,
            "note_zh": "独立评分权重与主 Pipeline 分离，不在本轮修改。",
            "note_en": "Independent scoring weights stay separate from the pipeline."}
