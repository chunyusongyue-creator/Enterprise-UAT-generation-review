# -*- coding: utf-8 -*-
"""Deterministic backend Final Gate for the BANK UAT pipeline.

This module consumes already-computed artifacts only.  It does not call a model,
does not modify Test Cases, and does not treat structural AC candidate coverage
as a quality or real-bank UAT pass.
"""
from __future__ import annotations

import json
from pathlib import Path

GATE_SCHEMA_VERSION = "BANK_V1_FINAL_PIPELINE_GATE_V1"

PASS = "PASS"
COMPLETED_WITH_GAPS = "COMPLETED_WITH_GAPS"
COMPLETED_WITH_REVIEW = "COMPLETED_WITH_REVIEW"
INCOMPLETE = "INCOMPLETE"
NEEDS_REVIEW = "NEEDS_REVIEW"
TECHNICAL_FAILURE = "TECHNICAL_FAILURE"
EXECUTION_FAILED = "EXECUTION_FAILED"

STATUS_PRIORITY = {
    PASS: 0,
    COMPLETED_WITH_GAPS: 1,
    COMPLETED_WITH_REVIEW: 2,
    INCOMPLETE: 3,
    NEEDS_REVIEW: 4,
    TECHNICAL_FAILURE: 5,
    EXECUTION_FAILED: 6,
}


def _status_of(report, *paths, default=None):
    value = report
    for key in paths:
        if not isinstance(value, dict):
            return default
        value = value.get(key)
    return default if value is None else value


def _add(reasons, checks, code, check, source, message, severity="BLOCKING",
         evidence=None, status="FAIL"):
    checks[check] = status
    reasons.append({
        "code": code,
        "check": check,
        "source": source,
        "severity": severity,
        "message": message,
        "evidence": evidence or {},
    })


def _coverage_uncovered_without_gap(coverage: dict) -> list[dict]:
    rows = []
    for req in coverage.get("requirements") or []:
        for ac in req.get("acs") or []:
            if ac.get("candidate_case_present"):
                continue
            status = str(ac.get("coverage_status") or "")
            if status not in {"GAP_FULL", "GAP_PARTIAL"}:
                rows.append({
                    "requirement_id": req.get("requirement_id"),
                    "ac_index": ac.get("original_ac_index"),
                    "coverage_status": status,
                })
    return rows


def _coverage_gap_only(coverage: dict) -> bool:
    rows = [ac for req in (coverage.get("requirements") or [])
            for ac in (req.get("acs") or [])]
    if not rows:
        return False
    return all(
        ac.get("candidate_case_present")
        or str(ac.get("coverage_status") or "") in {"GAP_FULL", "GAP_PARTIAL"}
        for ac in rows)


def evaluate_final_gate(
    *,
    run_id: str = "",
    integrity_report: dict | None = None,
    ac_identity_report: dict | None = None,
    final_ac_coverage: dict | None = None,
    generation_plan: dict | None = None,
    generation_failures: list | None = None,
    requirement_gaps: list | None = None,
    graph_passed=None,
    graph_error: str = "",
    graph_final_status: str = "",
    review_result: dict | None = None,
    quality_reports: list | None = None,
    validator_final_report: dict | None = None,
    validator_initial_report: dict | None = None,
    final_test_cases: list | None = None,
    pending_rewrite_ids: list | None = None,
    pending_delete_ids: list | None = None,
    pending_manual_review_ids: list | None = None,
    pending_requirement_manual_review_ids: list | None = None,
    manual_review_case_ids: list | None = None,
    deleted_case_ids: list | None = None,
) -> dict:
    """Return a machine-readable Final Gate decision and evidence."""
    reasons = []
    checks = {}
    plan = generation_plan if isinstance(generation_plan, dict) else {}
    coverage = final_ac_coverage if isinstance(final_ac_coverage, dict) else {}
    cases = list(final_test_cases or [])
    failures = list(generation_failures or [])
    gaps = list(requirement_gaps or plan.get("requirement_gaps") or [])
    quality = list(quality_reports or [])
    review = review_result if isinstance(review_result, dict) else {}
    validator = (validator_final_report
                 if isinstance(validator_final_report, dict) else {})
    pending = [
        *list(pending_rewrite_ids or []),
        *list(pending_delete_ids or []),
        *list(pending_manual_review_ids or []),
        *list(pending_requirement_manual_review_ids or []),
    ]
    manual_cases = list(manual_review_case_ids or [])

    # A. Mandatory Enhancement Guard.  NEEDS_REVIEW and the explicit safe
    # fallback are valid inputs when every record is PASS or a verified
    # fallback to the already-validated Clarified requirement.
    fallback_ok = False
    if not isinstance(integrity_report, dict):
        _add(reasons, checks, "GUARD_REPORT_MISSING", "enhancement_guard",
             "enhancement_integrity_report", "缺少独立 Enhancement Integrity Guard 报告。")
    else:
        guard_status = str(integrity_report.get("overall_status") or "")
        fallback_ids = {
            str(item) for item in (
                integrity_report.get("fallback_requirement_ids") or [])
            if str(item)}
        guard_records = [
            item for item in integrity_report.get("records") or []
            if isinstance(item, dict)]
        fallback_ok = (
            guard_status in (NEEDS_REVIEW,
                             "ENHANCEMENT_FALLBACK_CLARIFIED")
            and bool(fallback_ids)
            and all(item.get("status") == PASS
                    or item.get("fallback_to_clarified") is True
                    or item.get("fallback_to_base") is True
                    for item in guard_records))
        if guard_status == PASS:
            checks["enhancement_guard"] = "PASS"
        elif fallback_ok:
            checks["enhancement_guard"] = "PASS_WITH_BASE_FALLBACK"
        else:
            _add(reasons, checks, "ENHANCEMENT_GUARD_NOT_PASS",
                 "enhancement_guard", "enhancement_integrity_report",
                 "Enhancement Integrity Guard 不是 PASS，且没有完整的 Base Fallback 证明。",
                 evidence={"status": guard_status,
                           "fallback_requirement_ids": sorted(fallback_ids),
                           "reasons": integrity_report.get("global_reasons")})

    # B. Formal AC identity.
    ac_report = (ac_identity_report if isinstance(ac_identity_report, dict)
                 else (integrity_report or {}).get("ac_identity")
                 if isinstance(integrity_report, dict) else None)
    if not isinstance(ac_report, dict):
        _add(reasons, checks, "AC_IDENTITY_REPORT_MISSING", "ac_identity",
             "ac_identity_check", "缺少正式 AC 身份审计。")
    elif str(ac_report.get("overall_status") or "") != "AC_SOURCE_ALIGNED":
        if fallback_ok:
            # The Generator received the Clarified (Base) ACs. The non-compliant
            # Enhanced ACs were quarantined, so the formal AC identity of the
            # actual Generator input is the Base identity.
            checks["ac_identity"] = "PASS_AFTER_SAFE_FALLBACK"
        else:
            _add(reasons, checks, "AC_IDENTITY_NOT_ALIGNED", "ac_identity",
                 "ac_identity_check", "正式 AC 身份未对齐。",
                 evidence={"status": ac_report.get("overall_status"),
                           "blocking_ids": ac_report.get("blocking_requirement_ids")})
    else:
        checks["ac_identity"] = "PASS"

    # C-F. Final structural coverage and generation failures.
    if not isinstance(final_ac_coverage, dict):
        _add(reasons, checks, "FINAL_AC_COVERAGE_MISSING",
             "final_coverage", "final_ac_coverage.json",
             "缺少 Repair/Delete 后的最终 AC Coverage。")
    else:
        identity_invalid = list(
            coverage.get("identity_invalid_requirement_ids") or [])
        if identity_invalid:
            _add(reasons, checks, "FINAL_AC_IDENTITY_MISMATCH",
                 "final_coverage", "final_ac_coverage.json",
                 "最终 Coverage 的正式 AC 身份不一致。",
                 evidence={"requirement_ids": identity_invalid})
        technical_count = int(
            coverage.get("technical_failure_ac_count") or 0)
        if technical_count:
            _add(reasons, checks, "FINAL_AC_TECHNICAL_FAILURE",
                 "final_coverage", "final_ac_coverage.json",
                 "最终 Coverage 存在 AC 子批技术失败。",
                 severity="TECHNICAL",
                 evidence={"technical_failure_ac_count": technical_count})
        invalid_refs = int(
            coverage.get("invalid_case_reference_count") or 0)
        if invalid_refs:
            _add(reasons, checks, "INVALID_FINAL_AC_REFERENCE",
                 "final_coverage", "final_ac_coverage.json",
                 "最终 Case 存在无效或无法核验的 AC 引用。",
                 evidence={"invalid_case_reference_count": invalid_refs})
        uncovered_without_gap = _coverage_uncovered_without_gap(coverage)
        if uncovered_without_gap:
            _add(reasons, checks, "UNCOVERED_FORMAL_AC_WITHOUT_GAP",
                 "final_coverage", "final_ac_coverage.json",
                 "存在未被最终 Case 覆盖且没有明确 Gap 的正式 AC。",
                 evidence={"uncovered": uncovered_without_gap[:100],
                           "count": len(uncovered_without_gap)})
        elif not _coverage_gap_only(coverage) and int(
                coverage.get("total_formal_acs") or 0) > 0:
            _add(reasons, checks, "FINAL_AC_COVERAGE_INCOMPLETE",
                 "final_coverage", "final_ac_coverage.json",
                 "最终 AC Coverage 未完整覆盖，且不能由业务 Gap 解释。")
        if not reasons or not any(
                item["check"] == "final_coverage" for item in reasons):
            checks["final_coverage"] = "PASS"

    # E. Generation technical failure.  Full business gaps are not technical.
    if failures:
        _add(reasons, checks, "GENERATION_TECHNICAL_FAILURES",
             "generation", "generation_failures",
             "存在 Generator/子批技术失败。",
             severity="TECHNICAL",
             evidence={"count": len(failures),
                       "sample": failures[:5]})
    else:
        checks["generation"] = "PASS"

    # F. Graph execution/quality completion.
    gfs = str(graph_final_status or "").upper()
    if graph_error:
        _add(reasons, checks, "GRAPH_EXECUTION_ERROR", "graph",
             "graph_error", "Graph 执行返回错误。",
             severity="TECHNICAL", evidence={"error": str(graph_error)[:1000]})
    elif gfs == "EXECUTION_FAILED":
        _add(reasons, checks, "GRAPH_EXECUTION_FAILED", "graph",
             "graph_final_status", "Graph 最终状态为 EXECUTION_FAILED。",
             severity="TECHNICAL")
    elif gfs == "NEEDS_REPAIR":
        _add(reasons, checks, "GRAPH_NEEDS_REPAIR", "graph",
             "graph_final_status", "Graph 仍有未完成的 Repair。")
    elif gfs == "COMPLETED_WITH_GAPS":
        checks["graph"] = "COMPLETED_WITH_GAPS"
    elif gfs == "PASS" or graph_passed is True:
        checks["graph"] = "PASS"
    else:
        _add(reasons, checks, "GRAPH_COMPLETION_UNKNOWN", "graph",
             "graph_final_status/graph_passed",
             "Graph 未提供可判定的完成/质量状态。",
             evidence={"graph_passed": graph_passed,
                       "graph_final_status": graph_final_status})

    # G. Reviewer completion and unresolved review work.
    if cases:
        if not review:
            _add(reasons, checks, "REVIEW_RESULT_MISSING", "reviewer",
                 "review_result", "有最终 Case，但缺少 Reviewer 结果。")
        elif str(review.get("passed", "")).lower() in {"false", "0"} and gfs not in {
                "COMPLETED_WITH_GAPS"}:
            _add(reasons, checks, "REVIEW_NOT_PASSED", "reviewer",
                 "review_result", "Reviewer 未通过。",
                 evidence={"issues": review.get("issues") or []})
        else:
            checks["reviewer"] = "PASS"
        if review.get("issues") and gfs == "PASS":
            _add(reasons, checks, "UNRESOLVED_REVIEW_ISSUES", "reviewer",
                 "review_result.issues", "Reviewer 仍报告未解决 Issue。",
                 evidence={"issues": review.get("issues")[:20]})
    else:
        checks["reviewer"] = "NOT_APPLICABLE_NO_CASES"

    # H. Validator deterministic completion.
    if cases:
        if not validator:
            _add(reasons, checks, "VALIDATOR_REPORT_MISSING", "validator",
                 "final_validation.json", "有最终 Case，但缺少 Validator 报告。")
        else:
            counts = validator.get("counts_v2") or validator.get("counts")
            evidence_counts = validator.get("evidence_counts")
            if not isinstance(counts, dict) or not counts:
                _add(reasons, checks, "VALIDATOR_COUNTS_MISSING",
                     "validator", "final_validation.json",
                     "Validator 报告缺少可判定的 counts。")
            else:
                validator_fail = int(counts.get("FAIL") or 0) + int(
                    (evidence_counts or {}).get("FAIL") or 0)
                validator_needs = int(counts.get("NEEDS_EVIDENCE") or 0) + int(
                    (evidence_counts or {}).get("NEEDS_EVIDENCE") or 0)
                if validator_fail:
                    _add(reasons, checks, "VALIDATOR_NOT_PASS", "validator",
                         "final_validation.json",
                         "Validator 存在 FAIL Case。",
                         evidence={
                             "counts": counts,
                             "evidence_layer":
                                 "CASE_LEVEL_INDEPENDENT_VALIDATOR",
                             "count_unit": "CASE",
                             "source_file": "final_validation.json"})
                elif validator_needs:
                    # Evidence gap is reviewable/provisional, not a design
                    # failure and not an official PASS.
                    _add(reasons, checks, "VALIDATOR_NEEDS_EVIDENCE",
                         "validator", "final_validation.json",
                         "Validator 存在 NEEDS_EVIDENCE Case；只能作为候选结果交付。",
                         severity="REVIEW",
                         evidence={
                             "counts": counts,
                             "counts_v1": validator.get("counts"),
                             "counts_v2": validator.get("counts_v2"),
                             "evidence_counts_v1": evidence_counts,
                             "counts_source": (
                                 "counts_v2" if validator.get("counts_v2")
                                 else "counts"),
                             "counts_v1_meaning": (
                                 "STRICT_SOURCE_QUOTE_CASE_COUNTS"),
                             "counts_v2_meaning": (
                                 "SEMANTIC_AC_ATTRIBUTION_CASE_COUNTS"),
                             "evidence_layer":
                                 "CASE_LEVEL_INDEPENDENT_VALIDATOR",
                             "count_unit": "CASE",
                             "source_file": "final_validation.json"},
                         status="NEEDS_EVIDENCE")
                else:
                    checks["validator"] = "PASS"
    else:
        checks["validator"] = "NOT_APPLICABLE_NO_CASES"

    # I. Python quality.
    if cases:
        if not quality:
            _add(reasons, checks, "PYTHON_QUALITY_REPORT_MISSING",
                 "python_quality", "quality_reports",
                 "有最终 Case，但缺少 Python Quality 结果。")
        else:
            failed = [item for item in quality
                      if isinstance(item, dict) and not item.get("passed")]
            if failed:
                _add(reasons, checks, "PYTHON_QUALITY_FAIL", "python_quality",
                     "quality_reports", "存在 Python Quality 未通过 Case。",
                     evidence={"failed_count": len(failed)})
            else:
                checks["python_quality"] = "PASS"
    else:
        checks["python_quality"] = "NOT_APPLICABLE_NO_CASES"

    # J/K. Pending/manual/repair state.
    if pending:
        _add(reasons, checks, "PENDING_REPAIR_OR_MANUAL_REVIEW",
             "repair", "final_pending_ids",
             "仍有未完成的 Rewrite/Delete/Manual Review。",
             evidence={"pending": pending[:50]})
    else:
        checks["repair"] = "PASS"
    if manual_cases:
        _add(reasons, checks, "MANUAL_REVIEW_CASES_REMAIN", "reviewer",
             "manual_review_case_ids",
             "仍有需要人工审核的 Case。",
             evidence={"case_ids": manual_cases[:50]})
    if deleted_case_ids is not None:
        checks["delete"] = "OBSERVED"

    # L. Empty final cases and explicit business gaps.
    if not cases:
        if gaps and _coverage_gap_only(coverage):
            checks["final_cases"] = "EMPTY_WITH_EXPLICIT_GAPS"
        else:
            _add(reasons, checks, "NO_FINAL_CASES_OR_GAPS", "final_cases",
                 "final_test_cases/requirement_gaps",
                 "最终没有 Case，也没有可解释的正式 Gap。")

    # Gap-only completion is allowed only when there is no hard failure.
    hard = any(item.get("severity") in {"BLOCKING", "TECHNICAL"}
               for item in reasons
               if item.get("check") not in {"final_coverage", "graph"})
    has_coverage_gap = bool(gaps) and _coverage_gap_only(coverage)
    has_hard = any(item["check"] in {
        "enhancement_guard", "ac_identity", "generation", "graph",
        "reviewer", "validator", "python_quality", "repair", "final_cases"}
        and item.get("severity") in {"BLOCKING", "TECHNICAL"}
        for item in reasons)

    # A graph execution exception is a distinct terminal state, not a quality
    # review result and not a business Gap.
    execution_failed = bool(graph_error) or gfs == "EXECUTION_FAILED"

    if execution_failed:
        status = EXECUTION_FAILED
    elif any(item.get("severity") == "TECHNICAL" for item in reasons):
        status = TECHNICAL_FAILURE
    elif any(item["check"] in {
            "enhancement_guard", "ac_identity", "reviewer", "validator",
            "python_quality", "repair"}
            and item.get("severity") in {"BLOCKING", "TECHNICAL"}
            for item in reasons):
        status = NEEDS_REVIEW
    elif any(item["code"] in {
            "INVALID_FINAL_AC_REFERENCE", "FINAL_AC_IDENTITY_MISMATCH"}
             for item in reasons):
        status = NEEDS_REVIEW
    elif any(item["code"] in {
            "NO_FINAL_CASES_OR_GAPS", "UNCOVERED_FORMAL_AC_WITHOUT_GAP",
            "FINAL_AC_COVERAGE_INCOMPLETE", "FINAL_AC_COVERAGE_MISSING",
            "GRAPH_COMPLETION_UNKNOWN"} for item in reasons):
        status = INCOMPLETE
    elif any(item.get("severity") == "REVIEW" for item in reasons):
        status = COMPLETED_WITH_REVIEW
    elif gfs == "COMPLETED_WITH_GAPS" or (gaps and _coverage_gap_only(coverage)):
        status = COMPLETED_WITH_GAPS
    elif reasons:
        status = NEEDS_REVIEW
    else:
        status = PASS

    # Empty/gap-only without hard failure is completed-with-gaps, not PASS.
    if status == INCOMPLETE and not cases:
        if gaps and _coverage_gap_only(coverage):
            status = COMPLETED_WITH_GAPS
        else:
            status = INCOMPLETE

    # A zero-AC Requirement with valid cases can pass other gates; zero AC is
    # not itself a failure and no denominator is fabricated.
    if status == COMPLETED_WITH_GAPS and not cases and not gaps:
        status = INCOMPLETE

    # A structural coverage report has no authority to turn a missing quality
    # result into PASS.
    if status == PASS and cases and (
            not review or not validator or not quality):
        status = NEEDS_REVIEW

    checks["final_status"] = status
    return {
        "schema_version": GATE_SCHEMA_VERSION,
        "run_id": str(run_id or ""),
        "pipeline_status": status,
        "gate_status": status,
        "pipeline_completed": status != EXECUTION_FAILED,
        "official_pass": status == PASS,
        "provisional": status == COMPLETED_WITH_REVIEW,
        "not_real_bank_uat": True,
        "disclaimer": (
            "PASS means the local pipeline's required deterministic gates "
            "passed. It does not mean real bank UAT execution."),
        "checks": checks,
        "blocking_reasons": reasons,
        "evidence": {
            "final_ac_coverage": "bank_v1/final_ac_coverage.json",
            "ac_identity": "bank_v1/ac_identity_check.json",
            "enhancement_integrity": "bank_v1/enhancement_integrity_report.json",
            "generation_plan": "generation_plan.json",
            "reviewer": "review_result (graph state)",
            "validator": "bank_v1/final_validation.json",
            "generation_failure_count": len(failures),
            "final_case_count": len(cases),
            "gap_count": len(gaps),
        },
        "coverage": {
            "status": coverage.get("candidate_coverage_status"),
            "total_formal_acs": coverage.get("total_formal_acs"),
            "candidate_covered": coverage.get("candidate_covered_ac_count"),
            "uncovered": coverage.get("candidate_uncovered_ac_count"),
            "invalid_reference_count": coverage.get(
                "invalid_case_reference_count"),
            "technical_failure_ac_count": coverage.get(
                "technical_failure_ac_count"),
        },
        "reviewer": {
            "available": bool(review),
            "passed": review.get("passed"),
            "issue_count": len(review.get("issues") or []),
        },
        "validator": {
            "available": bool(validator),
            "counts": validator.get("counts") or {},
        },
        "python_quality": {
            "case_count": len(quality),
            "failed_count": sum(
                1 for item in quality
                if isinstance(item, dict) and not item.get("passed")),
        },
        "generation": {
            "failure_count": len(failures),
            "output_status": plan.get("generation_output_status"),
            "unclaimed_ac_indices": plan.get("ac_unclaimed_ac_indices") or [],
            "failed_ac_indices": plan.get("ac_failed_ac_indices") or [],
        },
    }


def write_final_gate(path, report: dict) -> Path:
    """Persist the gate result atomically; never modify historical runs."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name("." + path.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path
