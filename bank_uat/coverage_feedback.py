# -*- coding: utf-8 -*-
"""Bounded Coverage Feedback Loop.

This is deterministic orchestration around existing Generator/Reviewer/Validator
callbacks, not an autonomous Agent and not a second Reviewer/Validator.  It
starts disabled and returns no new cases unless the caller enables it.
"""
from __future__ import annotations

import hashlib
import re

SCHEMA_VERSION = "BANK_V1_COVERAGE_FEEDBACK_V1"
DEFAULT_MAX_ROUNDS = 1
MAX_ALLOWED_ROUNDS = 2


def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def select_coverage_targets(
    coverage: dict,
    *,
    guard_status: str,
    evidence_by_requirement: dict | None = None,
    max_targets: int = 20,
    require_evidence: bool = True,
) -> list[dict]:
    """Select only explicit NO_CASE formal ACs with source evidence.

    Full/Partial gaps, technical failures, unexecuted audits, invalid
    references, identity mismatch, and zero-AC requirements are never selected.
    """
    if str(guard_status or "") != "PASS":
        return []
    if not isinstance(coverage, dict):
        return []
    evidence_by_requirement = evidence_by_requirement or {}
    selected = []
    for requirement in coverage.get("requirements") or []:
        if not isinstance(requirement, dict):
            continue
        rid = str(requirement.get("requirement_id") or "").strip()
        if not rid:
            continue
        if requirement.get("zero_formal_ac"):
            continue
        if not requirement.get("formal_identity_valid", False):
            continue
        if requirement.get("invalid_case_references"):
            continue
        evidence = {
            _norm(item) for item in
            (evidence_by_requirement.get(rid) or [])}
        if require_evidence and not evidence:
            continue
        for ac in requirement.get("acs") or []:
            if not isinstance(ac, dict):
                continue
            if ac.get("candidate_case_present"):
                continue
            if str(ac.get("coverage_status") or "") != "NO_CASE":
                continue
            if ac.get("technical_failure"):
                continue
            if ac.get("linked_gaps"):
                continue
            formal_source = str(ac.get("formal_source") or "")
            if formal_source != "BASE":
                continue
            text = str(ac.get("original_ac_text") or "").strip()
            if not text:
                continue
            if evidence and _norm(text) not in evidence:
                continue
            selected.append({
                "requirement_id": rid,
                "original_ac_index": int(ac.get("original_ac_index") or 0),
                "original_ac_text": text,
                "status_before": "NO_CASE",
                "reason": "FORMAL_AC_WITHOUT_CASE_AND_WITH_BASE_EVIDENCE",
                "evidence": text,
            })
            if len(selected) >= max_targets:
                return selected
    return selected


def _covered(coverage: dict) -> int:
    return int(coverage.get("candidate_covered_ac_count") or 0)


def run_coverage_feedback(
    *,
    enabled: bool,
    initial_cases: list,
    coverage: dict,
    requirements: list,
    evidence_by_requirement: dict | None,
    guard_status: str,
    generate_cases,
    review_cases,
    validate_cases,
    quality_cases,
    rebuild_coverage,
    max_rounds: int = DEFAULT_MAX_ROUNDS,
    max_model_calls: int = 2,
    max_targets: int = 20,
    require_evidence: bool = True,
    run_id: str = "",
) -> dict:
    """Run at most ``max_rounds`` coverage-directed repair rounds.

    Callback contract:
      generate_cases(targets) -> list[TestCase/dict]
      review_cases(cases, targets) -> {passed, issues}
      validate_cases(cases) -> {counts: {FAIL, NEEDS_EVIDENCE}}
      quality_cases(cases) -> list[{passed}]
      rebuild_coverage(candidate_cases) -> coverage report
    """
    report = {
        "schema_version": SCHEMA_VERSION,
        "run_id": str(run_id or ""),
        "enabled": bool(enabled),
        "status": "DISABLED",
        "rounds": [],
        "targets": [],
        "accepted_case_ids": [],
        "accepted_cases": [],
        "accepted_quality": [],
        "accepted_review": {},
        "model_calls": 0,
        "before": {
            "candidate_covered": _covered(coverage),
            "candidate_coverage_status": coverage.get(
                "candidate_coverage_status") if isinstance(coverage, dict) else None,
        },
        "after": {},
        "stop_reason": "DISABLED",
    }
    if not enabled:
        return report
    if str(guard_status or "") != "PASS":
        report.update(status="BLOCKED", stop_reason="GUARD_NOT_PASS")
        return report
    rounds = max(1, min(int(max_rounds or 1), MAX_ALLOWED_ROUNDS))
    model_budget = max(0, int(max_model_calls or 0))
    current_cases = list(initial_cases or [])
    current_coverage = coverage if isinstance(coverage, dict) else {}
    report["status"] = "NO_TARGET"
    for round_index in range(1, rounds + 1):
        targets = select_coverage_targets(
            current_coverage,
            guard_status=guard_status,
            evidence_by_requirement=evidence_by_requirement,
            max_targets=max_targets,
            require_evidence=require_evidence)
        if not targets:
            report["stop_reason"] = "NO_ELIGIBLE_TARGET"
            break
        report["targets"] = targets
        report["status"] = "IN_PROGRESS"
        if report["model_calls"] >= model_budget:
            report["stop_reason"] = "MODEL_BUDGET_EXHAUSTED"
            break
        remaining_calls = max(0, model_budget - report["model_calls"] - 1)
        if remaining_calls <= 0:
            report["stop_reason"] = "MODEL_BUDGET_EXHAUSTED"
            break
        target_requirement_ids = []
        for item in targets:
            rid = item["requirement_id"]
            if rid not in target_requirement_ids:
                target_requirement_ids.append(rid)
        if len(target_requirement_ids) > remaining_calls:
            allowed = set(target_requirement_ids[:remaining_calls])
            targets = [
                item for item in targets
                if item["requirement_id"] in allowed]
            report["targets"] = targets
        round_record = {
            "round": round_index,
            "targets": targets,
            "status": "STARTED",
            "generated_case_ids": [],
            "review": {},
            "validator": {},
            "quality_failed": 0,
            "before_covered": _covered(current_coverage),
        }
        try:
            generated_raw = generate_cases(targets) or []
            if isinstance(generated_raw, dict):
                generated = list(generated_raw.get("cases") or [])
                generated_model_calls = max(
                    1, int(generated_raw.get("model_calls") or 1))
            else:
                generated = list(generated_raw)
                generated_model_calls = 1
            report["model_calls"] += generated_model_calls
        except Exception as exc:  # noqa: BLE001
            round_record.update(status="GENERATOR_ERROR",
                                error=f"{type(exc).__name__}: {exc}")
            report["rounds"].append(round_record)
            report["stop_reason"] = "GENERATOR_ERROR"
            break
        if not generated:
            round_record.update(status="NO_CASES")
            report["rounds"].append(round_record)
            report["stop_reason"] = "NO_NEW_CASES"
            break
        if report["model_calls"] >= model_budget:
            round_record.update(status="MODEL_BUDGET_EXHAUSTED")
            report["rounds"].append(round_record)
            report["stop_reason"] = "MODEL_BUDGET_EXHAUSTED"
            break
        generated_ids = [
            str(getattr(item, "test_case_id", "") or
                (item.get("test_case_id") if isinstance(item, dict) else ""))
            for item in generated]
        round_record["generated_case_ids"] = generated_ids
        try:
            review = review_cases(generated, targets)
            report["model_calls"] += 1
        except Exception as exc:  # noqa: BLE001
            review = {"passed": False, "issues": [{
                "error": f"{type(exc).__name__}: {exc}"}]}
        round_record["review"] = review
        if not isinstance(review, dict) or not review.get("passed"):
            round_record["status"] = "REVIEW_FAILED"
            report["rounds"].append(round_record)
            report["stop_reason"] = "REVIEW_NOT_PASSED"
            break
        try:
            validation = validate_cases(generated)
        except Exception as exc:  # noqa: BLE001
            validation = {"counts": {
                "FAIL": 1, "NEEDS_EVIDENCE": 0},
                "error": f"{type(exc).__name__}: {exc}"}
        round_record["validator"] = validation
        counts = validation.get("counts") if isinstance(validation, dict) else {}
        counts = counts if isinstance(counts, dict) else {}
        if int(counts.get("FAIL") or 0) or int(counts.get("NEEDS_EVIDENCE") or 0):
            round_record["status"] = "VALIDATOR_FAILED"
            report["rounds"].append(round_record)
            report["stop_reason"] = "VALIDATOR_NOT_PASSED"
            break
        try:
            quality = list(quality_cases(generated) or [])
        except Exception as exc:  # noqa: BLE001
            quality = [{"passed": False, "error": f"{type(exc).__name__}: {exc}"}]
        quality_failed = sum(
            1 for item in quality
            if isinstance(item, dict) and not item.get("passed"))
        round_record["quality_failed"] = quality_failed
        if quality_failed:
            round_record["status"] = "QUALITY_FAILED"
            report["rounds"].append(round_record)
            report["stop_reason"] = "PYTHON_QUALITY_NOT_PASSED"
            break
        candidate_cases = current_cases + generated
        try:
            candidate_coverage = rebuild_coverage(candidate_cases)
        except Exception as exc:  # noqa: BLE001
            round_record.update(status="COVERAGE_REBUILD_ERROR",
                                error=f"{type(exc).__name__}: {exc}")
            report["rounds"].append(round_record)
            report["stop_reason"] = "COVERAGE_REBUILD_ERROR"
            break
        before = _covered(current_coverage)
        after = _covered(candidate_coverage)
        round_record["after_covered"] = after
        if after <= before:
            round_record["status"] = "NO_COVERAGE_IMPROVEMENT"
            report["rounds"].append(round_record)
            report["stop_reason"] = "NO_COVERAGE_IMPROVEMENT"
            break
        current_cases = candidate_cases
        current_coverage = candidate_coverage
        report["accepted_case_ids"].extend(generated_ids)
        report["accepted_cases"].extend(generated)
        report["accepted_quality"].extend(quality)
        report["accepted_review"] = review
        round_record["status"] = "ACCEPTED"
        report["rounds"].append(round_record)
        report["status"] = "COMPLETED_WITH_IMPROVEMENT"
    report["after"] = {
        "candidate_covered": _covered(current_coverage),
        "candidate_coverage_status": current_coverage.get(
            "candidate_coverage_status"),
    }
    if report["status"] == "IN_PROGRESS":
        report["status"] = "STOPPED"
    if report["stop_reason"] == "DISABLED":
        report["stop_reason"] = "COMPLETED"
    return report
