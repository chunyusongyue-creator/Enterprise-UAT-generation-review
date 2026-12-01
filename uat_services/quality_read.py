"""Read already-produced quality artifacts. Never re-runs a model or a gate.

Everything exposed here comes from files the existing pipeline wrote for that
Run.  A missing artifact is reported as unavailable — no PASS/FAIL is invented.
"""
from __future__ import annotations

from pathlib import Path

from . import paths

RAW_LIMIT = 900_000

ARTIFACTS = {
    "final_gate": ("final_pipeline_status.json",),
    "validator_initial": ("bank_v1/initial_validation.json",
                          "enhancement_integrity/initial_validation.json",
                          "initial_validation.json"),
    "validator_final": ("bank_v1/final_validation.json",
                        "enhancement_integrity/final_validation.json",
                        "final_validation.json"),
    "validation_error": ("bank_v1/validation_error.json",
                         "enhancement_integrity/validation_error.json",
                         "validation_error.json"),
    "coverage": ("bank_v1/final_ac_coverage.json",
                 "enhancement_integrity/final_ac_coverage.json",
                 "final_ac_coverage.json"),
    "coverage_feedback": ("bank_v1/coverage_feedback.json",
                          "enhancement_integrity/coverage_feedback.json",
                          "coverage_feedback.json"),
    "reviewer": ("bank_v1/reviewer_semantics.json", "reviewer_semantics.json"),
    "repair": ("bank_v1/repair_history.json",
               "enhancement_integrity/repair_history.json",
               "repair_history.json"),
    "gaps_v2": ("bank_v1/requirement_gaps_v2.json",),
    "gaps_preflight": ("bank_v1/requirement_gaps_preflight.json",),
    "ac_ref": ("bank_v1/ac_ref.json",),
    "ac_identity": ("bank_v1/ac_identity_check.json",),
    "evidence_registry": ("bank_v1/formal_evidence_registry.json",
                          "enhancement_integrity/formal_evidence_registry.json",
                          "formal_evidence_registry.json"),
    "case_evidence": ("bank_v1/case_evidence.json",
                      "enhancement_integrity/case_evidence.json"),
    "clarifications_applied": ("bank_v1/clarifications_applied.json",),
    "clarifications_preflight": ("bank_v1/preflight_clarifications.json",),
    "human_review": ("bank_v1/human_evidence_review.json",
                     "enhancement_integrity/human_evidence_review.json",),
    "integrity": ("bank_v1/enhancement_integrity_report.json",
                  "enhancement_integrity/enhancement_integrity_report.json",),
    "react_status": ("bank_v1/react_status.json", "react_status.json"),
    "react_trace": ("bank_v1/react_tool_trace.json",),
    "governed_repair_rounds": ("repair_loop/governed_rounds.json",),
    "repair_classification": ("repair_loop/final_classification.json",),
    "repair_summary": ("repair_loop/summary.json",),
    "repair_loop_state": ("repair_loop/state.json",),
    "metrics": ("generation_metrics.json",),
    "plan": ("generation_plan.json",),
    "evaluation": ("evaluation_results.json",),
    "bank_approved_clarifications": ("bank_v1/approved_clarifications.json",),
    "issue_controller": ("bank_v1/issue_controller.json",),
    "execution_readiness": ("bank_v1/execution_readiness.json",),
    "scenario_plan": ("bank_v1/scenario_plan.json",),
    "generator_claims": ("bank_v1/generator_ac_claims.json",),
    "manifest": ("experiment_config.json",),
    "requirements_base": ("Requirements_Base.json",),
    "requirements_enhanced": ("Requirements_Enhanced.json",),
    "requirements_verified": ("Requirements_Verified_Enhanced.json",),
    "enhancement_plan": ("requirement_enhancement_plan.json",),
    "generator_context": ("bank_v1/generator_context.json",),
    "generator_check": ("bank_v1/latest_generator_check.json",),
    "skill_usage": ("skill_usage_run.jsonl",),
    "model_usage": ("codebuddy_usage_run.jsonl",),
    "agent_timing": ("agent_timing_run.jsonl",),
    "excel_initial": ("UAT_Initial.xlsx",),
    "excel_final": ("UAT_Final.xlsx",),
    "execution_log": ("logs/execution.log",),
}


def _load(folder: Path, candidates) -> dict:
    relatives = (candidates,) if isinstance(candidates, str) else tuple(candidates)
    file = None
    relative = relatives[0] if relatives else ""
    for name in relatives:
        candidate = folder / name
        if candidate.is_file() and not candidate.is_symlink():
            file, relative = candidate, name
            break
    if file is None:
        return {"available": False, "file": relative, "data": None, "truncated": False}
    try:
        size = file.stat().st_size
    except OSError:
        return {"available": False, "file": relative, "data": None, "truncated": False}
    if size > RAW_LIMIT:
        return {"available": True, "file": relative, "size": size, "data": None,
                "truncated": True,
                "note": "Artifact is large; inspect it directly in the Run folder."}
    suffix = file.suffix.lower()
    if suffix in (".xlsx", ".xls"):
        return {"available": True, "file": relative, "size": size,
                "data": None, "binary": True, "truncated": False,
                "note": "Binary workbook; download/inspect rather than parse as JSON."}
    if suffix == ".log" or suffix == ".jsonl":
        try:
            text = file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        return {"available": True, "file": relative, "size": size,
                "data": None, "text": text[:RAW_LIMIT], "truncated": size > RAW_LIMIT}
    data = paths.read_json(file, None)
    return {"available": data is not None, "file": relative, "size": size,
            "data": data, "truncated": False}


def _counts(validation: dict | None) -> dict:
    if not isinstance(validation, dict):
        return {}
    counts = validation.get("counts_v2") or validation.get("counts") or {}
    return {str(key): counts[key] for key in counts} if isinstance(counts, dict) else {}


def _cases(validation: dict | None) -> list[dict]:
    if not isinstance(validation, dict):
        return []
    rows = validation.get("case_results") or validation.get("cases") or []
    result = []
    for item in rows if isinstance(rows, list) else []:
        if not isinstance(item, dict):
            continue
        result.append({
            "case_id": str(item.get("test_case_id") or item.get("case_id") or ""),
            "requirement_id": str(item.get("requirement_id") or ""),
            "status": str(item.get("status") or ""),
            "status_v2": str(item.get("status_v2") or ""),
            "score": item.get("score"),
            "issues": item.get("issues") if isinstance(item.get("issues"), list) else [],
        })
    return result


def run_quality(run_id: str) -> dict:
    folder = paths.run_folder(run_id)
    if folder is None:
        raise KeyError(run_id)
    raw = {key: _load(folder, candidates) for key, candidates in ARTIFACTS.items()}
    final_gate = raw["final_gate"]["data"] or {}
    validation = raw["validator_final"]["data"] or {}
    initial = raw["validator_initial"]["data"] or {}
    coverage = raw["coverage"]["data"] or {}
    reviewer = raw["reviewer"]["data"] or {}
    evidence = raw["evidence_registry"]["data"] or {}
    repair = raw["repair"]["data"] or {}
    gaps = raw["gaps_v2"]["data"] or {}
    human = raw["human_review"]["data"] or {}

    counts_v2 = _counts(validation)
    counts_v1 = (validation.get("counts") or {}) if isinstance(validation, dict) else {}
    counts_evidence_v1 = (validation.get("evidence_counts") or {}) if isinstance(validation, dict) else {}
    counts_initial = _counts(initial)
    reviewer_counts = {}
    if isinstance(reviewer, dict):
        reviewer_counts = reviewer.get("counts") or reviewer.get("summary_counts") or {}
    repair_records = []
    if isinstance(repair, dict):
        repair_records = (
            repair.get("events")
            or repair.get("records")
            or repair.get("attempts")
            or [])
    elif isinstance(repair, list):
        repair_records = repair
    governed_summary = (
        repair.get("governed_repair") if isinstance(repair, dict) else {}) or {}
    classification_raw = raw["repair_classification"]["data"] or {}
    governed_rounds = raw["governed_repair_rounds"]["data"] or {}
    if not isinstance(governed_summary, dict):
        governed_summary = {}
    if not isinstance(classification_raw, dict):
        classification_raw = {}
    if not governed_summary.get("cases") and isinstance(
            classification_raw.get("cases"), dict):
        governed_summary = {
            "schema_version": classification_raw.get("schema_version"),
            "counts": {},
            "cases": classification_raw.get("cases") or {},
            "excluded_cases": classification_raw.get("excluded_cases") or [],
            "rollbacks": classification_raw.get("rollbacks") or [],
        }
    classification_cases = governed_summary.get("cases") or {}
    classification_counts = governed_summary.get("counts") or {}
    if not classification_counts:
        for row in classification_cases.values() if isinstance(
                classification_cases, dict) else []:
            key = str((row or {}).get("classification") or "")
            if key:
                classification_counts[key] = classification_counts.get(
                    key, 0) + 1
    repair_rounds = []
    for round_key, round_value in sorted(
            ((governed_rounds.get("rounds") or {}).items()
             if isinstance(governed_rounds, dict) else []),
            key=lambda item: int(item[0])):
        if not isinstance(round_value, dict):
            continue
        repairs = list(round_value.get("repairs") or [])
        repair_rounds.append({
            "round": int(round_key),
            "status": str(round_value.get("status") or ""),
            "batch_count": int(round_value.get("batch_count") or 0),
            "batch_size_config": int(
                round_value.get("batch_size_config") or 0),
            "batches": round_value.get("batches") or [],
            "authorized_case_ids": list(
                (round_value.get("authorizations") or {}).keys()),
            "gates": round_value.get("gates") or {},
            "repairs": repairs[:200],
        })
    evidence_counts = {}
    if isinstance(evidence, dict):
        evidence_counts = evidence.get("counts") or evidence.get("status_counts") or {}
    gap_counts = {}
    if isinstance(gaps, dict):
        gap_counts = gaps.get("counts") or gaps.get("gap_counts") or {}

    return {
        "run_id": run_id,
        "pipeline_status": str(final_gate.get("pipeline_status") or ""),
        "gate_status": str(final_gate.get("gate_status") or ""),
        "pipeline_completed": bool(final_gate.get("pipeline_completed")),
        "disclaimer": str(final_gate.get("disclaimer") or ""),
        "blocking_reasons": final_gate.get("blocking_reasons") or [],
        "counts_v2": counts_v2,
        "counts_v1": counts_v1,
        "counts_evidence_v1": counts_evidence_v1,
        "counts_v1_source": "bank_v1/final_validation.json::counts (strict source quote)",
        "counts_evidence_v1_source": "bank_v1/case_evidence.json::ac_audit.v1",
        "counts_v2_source": str(validation.get("counts_v2_source") or ""),
        "counts_v2_count_unit": str(validation.get("counts_v2_count_unit") or ""),
        "counts_v2_evidence_layer": str(validation.get("counts_v2_evidence_layer") or ""),
        "counts_initial": counts_initial,
        "validator_cases": _cases(validation),
        "validator_cases_initial": _cases(initial),
        "coverage": {
            "total_formal_acs": coverage.get("total_formal_acs"),
            "candidate_covered": coverage.get("candidate_covered_ac_count"),
            "candidate_uncovered": coverage.get("candidate_uncovered_ac_count"),
            "candidate_coverage_status": coverage.get("candidate_coverage_status"),
            "invalid_case_reference_count": coverage.get("invalid_case_reference_count"),
            "technical_failure_ac_count": coverage.get("technical_failure_ac_count"),
            "requirements": coverage.get("requirements") or [],
            "raw_available": raw["coverage"]["available"],
        },
        "reviewer": {
            "available": raw["reviewer"]["available"],
            "counts": reviewer_counts,
            "summary": str(reviewer.get("summary") or "") if isinstance(reviewer, dict) else "",
            "issues": (reviewer.get("issues") or [])[:200] if isinstance(reviewer, dict) else [],
            "case_semantics": (reviewer.get("case_semantics") or [])[:200]
            if isinstance(reviewer, dict) else [],
        },
        "evidence": {
            "available": raw["evidence_registry"]["available"],
            "counts": evidence_counts,
            "items": (evidence.get("items") or evidence.get("evidence") or [])[:200]
            if isinstance(evidence, dict) else [],
        },
        "repair": {
            "available": raw["repair"]["available"],
            "records": repair_records[:200] if isinstance(repair_records, list) else [],
            "events": repair_records[:200] if isinstance(repair_records, list) else [],
            "governed_repair_available": bool(
                classification_counts or classification_cases),
            "classification": {
                "schema_version": governed_summary.get("schema_version"),
                "counts": classification_counts,
                "cases": (
                    list(classification_cases.values())[:200]
                    if isinstance(classification_cases, dict)
                    else list(classification_cases)[:200]),
                "excluded_cases": governed_summary.get("excluded_cases") or [],
                "rollbacks": governed_summary.get("rollbacks") or [],
                "max_rounds": 3,
            },
            "rounds": repair_rounds,
            "max_rounds": 3,
        },
        "gaps": {
            "available": raw["gaps_v2"]["available"],
            "counts": gap_counts,
            "items": (gaps.get("gaps") or gaps.get("requirements") or [])[:200]
            if isinstance(gaps, dict) else [],
        },
        "human_review": {
            "available": raw["human_review"]["available"],
            "data": human if isinstance(human, dict) else {},
        },
        "integrity": {
            "available": raw["integrity"]["available"],
            "status": str((raw["integrity"]["data"] or {}).get("status") or "")
            if isinstance(raw["integrity"]["data"], dict) else "",
        },
        "artifacts": {key: {"available": value["available"],
                            "file": value["file"],
                            "truncated": bool(value.get("truncated")),
                            "size": value.get("size", 0)}
                      for key, value in raw.items()},
        "raw": {key: value["data"] for key, value in raw.items()
                if value["available"] and not value["truncated"]},
        "sources_read_only": True,
        "model_calls_performed": 0,
    }


def run_summary_metrics(run_id: str) -> dict:
    """Small metric subset for list/detail views (no heavy artifacts)."""
    folder = paths.run_folder(run_id)
    if folder is None:
        raise KeyError(run_id)
    metrics = paths.read_json(folder / "generation_metrics.json", {}) or {}
    status = paths.read_json(folder / "final_pipeline_status.json", {}) or {}
    keys = ("total_requirements", "total_cases", "requirement_count", "test_case_count",
            "elapsed_seconds", "total_elapsed_seconds", "ai_call_total", "total_tokens")
    subset = {key: metrics[key] for key in keys if key in metrics}
    return {"metrics": subset,
            "pipeline_status": str(status.get("pipeline_status") or ""),
            "gate_status": str(status.get("gate_status") or "")}
