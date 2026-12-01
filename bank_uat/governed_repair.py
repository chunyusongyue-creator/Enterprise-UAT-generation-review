# -*- coding: utf-8 -*-
"""Governed Repair Agent core: real three-round Gate / evidence / classification.

This module is the deterministic Python authority behind the unified repair
agent used by ``src/graph/uat_workflow.py``:

    Reviewer Issue
      -> per-Case normalized Issue (real Case version)
      -> Gate 1 (SKIP_INVESTIGATION / INVESTIGATE / NEED_HUMAN)
      -> optional real ReAct investigation (read-only tools)
      -> Gate 2 (run/Case/version/Issue/Round bound authorization)
      -> Batch Repair with an explicit allowed-field scope
      -> Python pre/post scope verification
      -> Reviewer + Python Validator
      -> per-Case PASS / FALSE / NEED HUMAN classification

No LLM boolean is trusted for authorization.  Only uploaded Requirements,
approved Clarifications, mapped Formal ACs and verified tool observations can
support a repair.  Nothing here writes business facts or modifies Cases; the
caller owns commit/rollback through snapshots returned by
``apply_case_classification``.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

MAX_BUSINESS_ROUNDS = 3

PASS = "PASS"
FALSE = "FALSE"
NEED_HUMAN = "NEED_HUMAN"
NOT_RUN = "NOT_RUN"

SKIP_INVESTIGATION = "SKIP_INVESTIGATION"
INVESTIGATE = "INVESTIGATE"
NEED_HUMAN_DECISION = "NEED_HUMAN"

REPAIR_ROUNDS_SCHEMA = "BANK_V1_GOVERNED_REPAIR_ROUNDS_V1"
CASE_CLASSIFICATION_SCHEMA = "BANK_V1_REPAIR_CASE_CLASSIFICATION_V2"

VALID_CASE_FIELDS = (
    "scenario", "preconditions", "test_data", "test_steps",
    "expected_result", "test_type", "priority", "ac_ref", "ac_reason",
)
PROTECTED_FIELDS = ("test_case_id", "requirement_id")
VALID_AC_STATUS = {"MAPPED", "NO_FORMAL_AC"}
SEMANTIC_ISSUE_TYPES = {
    "Coverage Gap", "Traceability Error", "Requirement Drift",
    "Unsupported Assumption", "Business Rule Hallucination",
    "Cross Requirement", "Vague Test Design", "Duplicate Scenario", "Other",
}

# Deterministic fallback scope when a Reviewer Issue omits target_fields.
# It is a policy default, explicitly recorded as such; it is not evidence.
DEFAULT_SCOPE_BY_ISSUE_TYPE = {
    "Vague Test Design": ["test_steps", "expected_result"],
    "Traceability Error": ["ac_ref"],
    "Requirement Drift": ["scenario", "expected_result"],
    "Unsupported Assumption": ["expected_result", "test_steps"],
    "Business Rule Hallucination": ["expected_result", "test_steps"],
    "Cross Requirement": ["scenario", "expected_result"],
    "Other": ["test_steps", "expected_result"],
}

INVESTIGATION_UNCERTAINTY_KINDS = {
    "SOURCE_INTERPRETATION_CONFLICT",
    "FORMAL_CONSTRAINT_INTERPRETATION",
    "APPLICABILITY_UNCERTAIN",
    "FORMAL_SOURCE_LOOKUP_NEEDED",
}


# ------------------------------------------------------------------ helpers
def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [item for item in value]
    return [value]


def case_fingerprint(case) -> str:
    from bank_uat.repair_history import case_fingerprint as _fp
    return _fp(case) if case is not None else ""


def _case_id(case) -> str:
    return str(getattr(case, "test_case_id", "") or "")


def _requirement_id(case) -> str:
    return str(getattr(case, "requirement_id", "") or "")


def case_payload(case) -> dict:
    """JSON-safe authoritative snapshot of one Case version."""
    if case is None:
        return {}
    payload = {
        "test_case_id": _case_id(case),
        "requirement_id": _requirement_id(case),
        "scenario": str(getattr(case, "scenario", "") or ""),
        "preconditions": list(getattr(case, "preconditions", []) or []),
        "test_data": dict(getattr(case, "test_data", {}) or {}),
        "test_steps": list(getattr(case, "test_steps", []) or []),
        "expected_result": str(getattr(case, "expected_result", "") or ""),
        "test_type": str(getattr(case, "test_type", "") or ""),
        "priority": str(getattr(case, "priority", "") or ""),
        "ac_ref": str(getattr(case, "ac_ref", "") or ""),
        "ac_reason": str(getattr(case, "ac_reason", "") or ""),
        "review_status": str(getattr(case, "review_status", "") or ""),
    }
    for field in (
            "ac_reference_status", "coverage_eligible",
            "ac_reference_audit", "original_ac_ref", "new_ac_ref",
            "ac_intent_changed", "objective_changed",
            "resolved_original_indices"):
        if hasattr(case, field):
            value = getattr(case, field)
            if isinstance(value, (str, int, float, bool, list, dict)) or value is None:
                payload[field] = value
    return payload


def case_from_payload(payload: dict):
    """Rebuild a real TestCase from a snapshot produced by case_payload."""
    if not isinstance(payload, dict) or not payload.get("test_case_id"):
        return None
    from src.models.test_case import TestCase
    kwargs = {
        "test_case_id": str(payload.get("test_case_id") or ""),
        "requirement_id": str(payload.get("requirement_id") or ""),
        "scenario": str(payload.get("scenario") or ""),
        "preconditions": list(payload.get("preconditions") or []),
        "test_data": dict(payload.get("test_data") or {}),
        "test_steps": list(payload.get("test_steps") or []),
        "expected_result": str(payload.get("expected_result") or ""),
        "test_type": str(payload.get("test_type") or ""),
        "priority": str(payload.get("priority") or ""),
        "ac_ref": str(payload.get("ac_ref") or ""),
        "ac_reason": str(payload.get("ac_reason") or ""),
    }
    try:
        case = TestCase(**kwargs)
    except TypeError:
        kwargs.pop("ac_ref", None)
        kwargs.pop("ac_reason", None)
        case = TestCase(**kwargs)
        case.ac_ref = str(payload.get("ac_ref") or "")
        case.ac_reason = str(payload.get("ac_reason") or "")
    if "review_status" in payload:
        try:
            case.review_status = str(payload.get("review_status") or "待审核")
        except (AttributeError, TypeError):
            pass
    for field in (
            "ac_reference_status", "coverage_eligible",
            "ac_reference_audit", "original_ac_ref", "new_ac_ref",
            "ac_intent_changed", "objective_changed",
            "resolved_original_indices"):
        if field in payload:
            try:
                setattr(case, field, payload[field])
            except (AttributeError, TypeError):
                pass
    return case


def detect_bank_mode(run_dir) -> bool:
    if run_dir is None:
        return False
    folder = Path(run_dir)
    manifest = folder / "experiment_config.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("bank_v1_enabled") is not None:
                return bool(data.get("bank_v1_enabled"))
        except (OSError, ValueError, UnicodeError):
            pass
    return (folder / "bank_v1" / "ac_ref.json").is_file() \
        or (folder / "bank_v1" / "generator_ac_claims.json").is_file()


def _approved_clarifications(run_dir: Path) -> dict[str, list[dict]]:
    """Read the real validated human answers, never the pending gap list."""
    by_requirement: dict[str, list[dict]] = {}
    applied = run_dir / "bank_v1" / "clarifications_applied.json"
    if applied.is_file():
        try:
            data = json.loads(applied.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            data = {}
        if isinstance(data, dict):
            for rid, rows in (data.get("by_requirement") or {}).items():
                for row in rows or []:
                    if not isinstance(row, dict):
                        continue
                    if row.get("approved") is not True:
                        continue
                    validation = row.get("validation") or {}
                    if str(validation.get("status") or "").upper() != "ANSWERED_VALID":
                        continue
                    by_requirement.setdefault(str(rid), []).append(dict(row))
    legacy = run_dir / "bank_v1" / "approved_clarifications.json"
    if not by_requirement and legacy.is_file():
        try:
            data = json.loads(legacy.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            data = {}
        for row in (data.get("items") or []) if isinstance(data, dict) else []:
            if not isinstance(row, dict) or row.get("confirmed") is not True:
                continue
            if str(row.get("status") or "").upper() not in {
                    "ANSWERED", "CONFIRMED", "APPROVED"}:
                continue
            rid = str(row.get("requirement_id") or "")
            if rid:
                by_requirement.setdefault(rid, []).append(dict(row))
    return by_requirement


def build_bank_validation_requirements(run_dir, requirements=None) -> list[dict]:
    """Base Requirement + real approved clarifications, as validated evidence."""
    folder = Path(run_dir)
    payload = None
    base_file = folder / "Requirements_Base.json"
    if base_file.is_file():
        try:
            payload = json.loads(base_file.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            payload = None
    if isinstance(payload, dict):
        payload = payload.get("requirements") or []
    if not isinstance(payload, list):
        payload = []
        for item in requirements or []:
            if isinstance(item, dict):
                payload.append(dict(item))
            elif hasattr(item, "__dict__"):
                payload.append(dict(vars(item)))
    clarifications = _approved_clarifications(folder)
    result = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("requirement_id") or "")
        parts = []
        for field in ("description", "title"):
            if item.get(field):
                parts.append(str(item[field]))
        for value in item.get("acceptance_criteria") or []:
            if str(value).strip():
                parts.append(str(value))
        for row in clarifications.get(rid, []):
            answer = str(row.get("answer") or "").strip()
            if answer:
                parts.append(answer)
        entry = dict(item)
        entry["source_text"] = "\n".join(dict.fromkeys(parts))
        entry["approved_clarifications"] = clarifications.get(rid, [])
        entry["clarification_source"] = (
            "bank_v1/clarifications_applied.json"
            if clarifications else "")
        result.append(entry)
    return result


def run_bank_evidence_audit(run_dir, requirements, test_cases, run_id: str,
                            attempt: int = 0) -> tuple[dict, list[dict]]:
    """Run the production BANK validator on the CURRENT Case versions and
    return per-Case repair issues.  It never mutates Cases or writes a PASS."""
    from bank_uat.integration import bank_v1_case_records
    from bank_uat.validation import validate_cases

    folder = Path(run_dir)
    reqs = build_bank_validation_requirements(folder, requirements)
    records = bank_v1_case_records(test_cases)
    claims = None
    claims_path = folder / "bank_v1" / "generator_ac_claims.json"
    if claims_path.is_file():
        try:
            claims = json.loads(claims_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, UnicodeError):
            claims = None
    report = validate_cases(reqs, records, native_claims=claims,
                            run_id=str(run_id or ""))
    report["run_id"] = str(run_id or "")
    report["attempt"] = int(attempt or 0)
    report["case_version_source"] = "CURRENT_GRAPH_CASES"
    report["source_requirements"] = "Requirements_Base + approved clarifications"
    issues = []
    cases_by_id = {_case_id(case): case for case in test_cases}
    for row in report.get("case_results") or []:
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "").upper()
        if status == PASS:
            continue
        case_id = str(row.get("case_id") or "")
        case = cases_by_id.get(case_id)
        if case is None:
            continue
        reason = str(
            row.get("validation_reason") or row.get("reason")
            or (row.get("evidence") or {}).get("reason")
            or "BANK_V1 evidence requires review.").strip()
        ac_refs = []
        for candidate in (row.get("acceptance_criterion_id"),
                          row.get("native_claim_ac_id")):
            if candidate and str(candidate) not in ac_refs:
                ac_refs.append(str(candidate))
        issue_type = ("BANK_EVIDENCE_CONFLICT" if status == "FAIL"
                      else "BANK_EVIDENCE_MISSING")
        issue_id = "BANK-" + hashlib.sha256(
            (case_id + "|" + status + "|" + case_fingerprint(case)).encode(
                "utf-8")).hexdigest()[:16]
        issues.append({
            "issue_id": issue_id,
            "test_case_id": case_id,
            "requirement_id": _requirement_id(case),
            "issue_type": issue_type,
            "category": "bank_evidence",
            "severity": "blocking" if status == "FAIL" else "review",
            "description": reason,
            "concrete_error": reason,
            "recommended_action": "rewrite",
            "case_version": case_fingerprint(case),
            "ac_refs": ac_refs,
            "evidence_refs": [],
            "evidence_sources": [],
            "repair_basis": "BANK_EVIDENCE_VALIDATOR",
            "requires_investigation": True,
            "requires_human_confirmation": False,
            "missing_business_information": reason,
            "source": "BANK_V1_EVIDENCE_VALIDATOR",
            "validator_status": status,
            "validator_reason": reason,
        })
    return report, issues


def detect_bank_mode(run_dir) -> bool:
    if run_dir is None:
        return False
    folder = Path(run_dir)
    manifest = folder / "experiment_config.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8-sig"))
            if isinstance(data, dict) and data.get("bank_v1_enabled") is not None:
                return bool(data.get("bank_v1_enabled"))
        except (OSError, ValueError, UnicodeError):
            pass
    return (folder / "bank_v1" / "ac_ref.json").is_file() \
        or (folder / "bank_v1" / "generator_ac_claims.json").is_file()


def build_formal_registry(run_dir, run_id: str) -> dict:
    if run_dir is None:
        return {"schema_version": "", "run_id": str(run_id or ""), "entries": {}}
    try:
        from bank_uat.formal_evidence import build_formal_evidence_registry
        return build_formal_evidence_registry(run_dir, str(run_id or ""))
    except Exception:  # noqa: BLE001 - Gate must default-deny, not crash
        return {"schema_version": "", "run_id": str(run_id or ""), "entries": {}}


def _ac_index(ac_ref) -> int:
    numbers = re.findall(r"\d{1,4}", str(ac_ref or ""))
    if not numbers:
        return 0
    try:
        return int(numbers[-1])
    except ValueError:
        return 0


def _ac_text(requirement, index: int) -> str:
    if requirement is None or index <= 0:
        return ""
    criteria = list(getattr(requirement, "acceptance_criteria", []) or [])
    if index <= len(criteria):
        return _norm(criteria[index - 1])
    return ""


def effective_ac_status(case, *, bank_mode: bool) -> str:
    status = str(getattr(case, "ac_reference_status", "") or "").strip()
    if status:
        return status
    # Non-BANK runs have no Formal AC artifact at all; an absent status is the
    # real applicable state, not a fabricated formal mapping.  BANK runs must
    # never be upgraded here.
    return "" if bank_mode else "NO_FORMAL_AC"


def _requirement_case(case, requirements) -> object:
    target = _requirement_id(case)
    for requirement in requirements or []:
        if str(getattr(requirement, "requirement_id", "") or "") == target:
            return requirement
    return None


def _reviewer_issues_for_case(review_result: dict, case_id: str) -> list[dict]:
    return [
        dict(issue) for issue in ((review_result or {}).get("issues") or [])
        if isinstance(issue, dict)
        and str(issue.get("test_case_id") or "").strip() == case_id]


def _validator_passed_for_case(
    quality_reports, case_id: str, *, python_passed: bool | None
):
    """Return True/False when the real Validator produced an explicit result."""
    found = None
    for report in quality_reports or []:
        if not isinstance(report, dict):
            continue
        if str(report.get("test_case_id") or "").strip() != case_id:
            continue
        found = bool(report.get("passed") is True)
    if found is not None:
        return found
    # A missing per-Case report is NOT evidence of PASS.  Never fall back to a
    # Run-level boolean for a business-version verdict.
    return None


# --------------------------------------------------------------- issue build
def normalize_issue(
    issue: dict,
    case,
    *,
    round_number: int,
    run_id: str,
    requirement=None,
    validator_feedback: dict | None = None,
) -> dict:
    """Bind a Reviewer Issue to the authoritative Case identity and version."""
    issue = dict(issue or {})
    case_id = _case_id(case)
    requirement_id = _requirement_id(case)
    if not case_id:
        raise ValueError("normalize_issue requires a real TestCase")
    raw_fields = list(
        issue.get("target_fields")
        or issue.get("change_fields")
        or issue.get("fields")
        or [])
    allowed = []
    for field in raw_fields:
        value = str(field or "").strip()
        if value and value not in allowed:
            allowed.append(value)
    scope_source = "REVIEWER_TARGET_FIELDS"
    if not allowed:
        allowed = list(DEFAULT_SCOPE_BY_ISSUE_TYPE.get(
            str(issue.get("issue_type") or ""), ["test_steps", "expected_result"]))
        scope_source = "DEFAULT_CASE_SCOPE_POLICY"
    allowed = [field for field in allowed if field in VALID_CASE_FIELDS]
    invalid_fields = [
        str(field) for field in raw_fields
        if str(field or "").strip() not in VALID_CASE_FIELDS]

    evidence_refs = []
    for key in ("formal_evidence_refs", "evidence_refs", "source_refs"):
        for value in _list(issue.get(key)):
            if isinstance(value, dict):
                evidence_refs.append(dict(value))
            elif str(value or "").strip():
                evidence_refs.append({"ref": str(value).strip()})
    evidence_sources = [
        str(item).strip() for item in _list(issue.get("evidence_sources"))
        if str(item).strip()]

    uncertainty = issue.get("uncertainty")
    uncertainty = dict(uncertainty) if isinstance(uncertainty, dict) else {}
    kind = str(
        uncertainty.get("kind")
        or issue.get("uncertainty_kind") or "NONE").strip().upper() or "NONE"
    hint = str(
        uncertainty.get("hint")
        or issue.get("unresolved_constraint_hint") or "").strip()
    if kind != "NONE":
        uncertainty["kind"] = kind
        uncertainty["hint"] = hint
    else:
        uncertainty = {}

    missing_info = [
        str(item).strip() for item in _list(
            issue.get("missing_business_information")
            or issue.get("missing_information"))
        if str(item).strip()]

    requires_investigation = bool(
        issue.get("requires_investigation") is True
        or kind in INVESTIGATION_UNCERTAINTY_KINDS
        or issue.get("evidence_lookup_needed") is True)
    requires_human = bool(
        issue.get("requires_human_confirmation") is True
        or str(issue.get("recommended_action") or "").strip().lower()
        == "manual_review")

    ac_ref = str(issue.get("ac_ref") or getattr(case, "ac_ref", "") or "").strip()
    ac_text = _ac_text(requirement, _ac_index(ac_ref))
    return {
        "schema_version": "BANK_V1_GOVERNED_REPAIR_ISSUE_V1",
        "run_id": str(run_id or ""),
        "issue_id": str(issue.get("issue_id") or ""),
        "issue_ids": [str(issue.get("issue_id") or "")] if issue.get("issue_id") else [],
        "round": int(round_number or 0),
        "case_id": case_id,
        "requirement_id": requirement_id,
        "case_version": case_fingerprint(case),
        "action": "rewrite",
        "issue_type": str(issue.get("issue_type") or "Other"),
        "description": str(issue.get("description") or ""),
        "concrete_error": str(
            issue.get("concrete_error") or issue.get("description") or ""),
        "suggestion": str(issue.get("suggestion") or ""),
        "repair_basis": str(issue.get("repair_basis") or ""),
        "repair_direction": str(
            issue.get("repair_direction") or issue.get("suggestion") or ""),
        "target_fields": allowed,
        "scope_source": scope_source,
        "invalid_target_fields": invalid_fields,
        "ac_ref": ac_ref,
        "ac_index": _ac_index(ac_ref),
        "ac_text": ac_text,
        "evidence_refs": evidence_refs,
        "evidence_sources": evidence_sources,
        "uncertainty": uncertainty,
        "missing_business_information": missing_info,
        "requires_investigation": requires_investigation,
        "requires_human_confirmation": requires_human,
        "validator_feedback": dict(validator_feedback or {}),
        "reviewer_feedback": {
            "issue_type": str(issue.get("issue_type") or ""),
            "description": str(issue.get("description") or "")[:1200],
            "suggestion": str(issue.get("suggestion") or "")[:1200],
        },
        "raw_issue": issue,
    }


def merge_case_issues(issues: list[dict], case, *, round_number: int,
                      run_id: str, requirement=None,
                      validator_feedback: dict | None = None) -> dict:
    """One Case can carry several Reviewer Issues; authorization is per Case."""
    normalized = [
        normalize_issue(
            issue, case, round_number=round_number, run_id=run_id,
            requirement=requirement, validator_feedback=validator_feedback)
        for issue in (issues or []) if isinstance(issue, dict)]
    if not normalized:
        raise ValueError("merge_case_issues requires at least one issue")
    first = normalized[0]
    fields = []
    refs = []
    issue_ids = []
    missing = []
    directions = []
    uncertainty = {}
    kinds = []
    for item in normalized:
        for field in item["target_fields"]:
            if field not in fields:
                fields.append(field)
        for ref in item["evidence_refs"]:
            if ref not in refs:
                refs.append(ref)
        issue_ids.extend(item["issue_ids"])
        missing.extend(item["missing_business_information"])
        if item["repair_direction"]:
            directions.append(item["repair_direction"])
        if item["uncertainty"]:
            uncertainty = uncertainty or item["uncertainty"]
            kinds.append(str(item["uncertainty"].get("kind") or ""))
    merged = dict(first)
    merged["issue_ids"] = list(dict.fromkeys(issue_ids))
    merged["issue_id"] = merged["issue_ids"][0] if merged["issue_ids"] else ""
    merged["target_fields"] = fields
    merged["evidence_refs"] = refs
    merged["missing_business_information"] = list(dict.fromkeys(missing))
    merged["repair_direction"] = "；".join(dict.fromkeys(directions))
    merged["uncertainty"] = uncertainty
    merged["requires_investigation"] = any(
        item["requires_investigation"] for item in normalized)
    merged["requires_human_confirmation"] = any(
        item["requires_human_confirmation"] for item in normalized)
    merged["issue_types"] = list(dict.fromkeys(
        item["issue_type"] for item in normalized))
    return merged


def resolve_formal_ac_identity(case, requirement, *, bank_mode: bool) -> dict:
    """Deterministically resolve a Case's claimed ac_ref against formal AC.

    This validates the generator's AC reference (a claim) against the uploaded
    Requirement's Acceptance Criteria.  It never invents an AC and never runs in
    non-BANK mode.  Only a MAPPED, coverage-eligible result is returned for
    hydration; invalid/missing ACs stay unresolved and will fail Gate 1.
    """
    if not bank_mode or case is None or requirement is None:
        return {}
    status = str(getattr(case, "ac_reference_status", "") or "").strip()
    if status:
        return {}
    ac_ref = str(getattr(case, "ac_ref", "") or "").strip()
    if not ac_ref:
        return {}
    criteria = list(getattr(requirement, "acceptance_criteria", []) or [])
    if not criteria:
        return {}
    try:
        from src.graph.uat_workflow import _normalize_ac_batch_references
        indices = list(range(1, len(criteria) + 1))
        normalized = _normalize_ac_batch_references(
            {
                "requirement_id": str(
                    getattr(case, "requirement_id", "") or ""),
                "ac_ref": ac_ref,
                "ac_reason": str(getattr(case, "ac_reason", "") or ""),
            },
            requirement,
            indices,
            {index: index for index in indices},
            reference_basis="ORIGINAL",
        )
    except Exception:  # noqa: BLE001 - unresolved AC is not permission
        return {}
    if (str(normalized.get("status") or "") != "MAPPED"
            or not normalized.get("coverage_eligible")):
        return {}
    resolved_ref = str(normalized.get("normalized_ac_ref") or "").strip()
    if not resolved_ref:
        return {}
    return {
        "ac_ref": resolved_ref,
        "ac_reference_status": "MAPPED",
        "coverage_eligible": True,
        "original_ac_ref": ac_ref,
        "new_ac_ref": resolved_ref,
        "ac_intent_changed": False,
        "objective_changed": False,
        "resolved_original_indices": list(
            normalized.get("original_indices") or []),
        "ac_reference_audit": {
            "original_ac_ref": ac_ref,
            "new_ac_ref": resolved_ref,
            "ac_intent_changed": False,
            "objective_changed": False,
            "status": "MAPPED",
            "source": "FORMAL_AC_IDENTITY_CHECK",
            "mappings": normalized.get("mappings") or [],
            "ambiguous_references": normalized.get(
                "ambiguous_references") or [],
            "invalid_references": normalized.get(
                "invalid_references") or [],
        },
    }


# --------------------------------------------------------------- Gate 1
def resolve_repair_basis(
    issue: dict,
    case,
    requirement,
    *,
    formal_registry: dict | None,
    run_id: str,
    bank_mode: bool,
) -> dict:
    """Deterministic, traceable basis for a repair (never a model boolean)."""
    status = effective_ac_status(case, bank_mode=bank_mode)
    refs = []
    sources = []
    reasons = []
    ac_index = int(issue.get("ac_index") or 0)
    ac_text = str(issue.get("ac_text") or "")
    if bank_mode:
        if status != "MAPPED":
            reasons.append("FORMAL_AC_NOT_MAPPED")
        elif not ac_text:
            reasons.append("FORMAL_AC_REFERENCE_UNRESOLVED")
        else:
            refs.append({
                "source_type": "FORMAL_AC",
                "ref": f"BASE|{issue.get('requirement_id')}|AC|{ac_index}",
                "requirement_id": str(issue.get("requirement_id") or ""),
                "text": ac_text,
                "approved": True,
            })
            sources.append("FORMAL_AC")
    else:
        if status not in {"MAPPED", "NO_FORMAL_AC"}:
            reasons.append("CASE_AC_STATUS_INVALID")
        description = _norm(getattr(requirement, "description", ""))
        rules = [_norm(item) for item in (
            getattr(requirement, "business_rules", []) or []) if _norm(item)]
        if description:
            refs.append({
                "source_type": "REQUIREMENT_TEXT",
                "ref": f"BASE|{issue.get('requirement_id')}|DESCRIPTION",
                "requirement_id": str(issue.get("requirement_id") or ""),
                "text": description[:1200],
                "approved": True,
            })
            sources.append("REQUIREMENT_TEXT")
        for index, rule in enumerate(rules, start=1):
            refs.append({
                "source_type": "REQUIREMENT_RULE",
                "ref": f"BASE|{issue.get('requirement_id')}|RULE|{index}",
                "requirement_id": str(issue.get("requirement_id") or ""),
                "text": rule[:800],
                "approved": True,
            })
            sources.append("REQUIREMENT_RULE")
        if not refs and ac_text:
            refs.append({
                "source_type": "FORMAL_AC",
                "ref": f"BASE|{issue.get('requirement_id')}|AC|{ac_index}",
                "requirement_id": str(issue.get("requirement_id") or ""),
                "text": ac_text,
                "approved": True,
            })
            sources.append("FORMAL_AC")
        if not refs:
            reasons.append("NO_REQUIREMENT_BASIS")

    # Structured issue refs are verified against the run registry.
    if issue.get("evidence_refs") and formal_registry is not None:
        try:
            from bank_uat.formal_evidence import verify_formal_evidence_refs
            verification = verify_formal_evidence_refs(
                issue["evidence_refs"], registry=formal_registry,
                run_id=run_id,
                requirement_id=str(issue.get("requirement_id") or ""),
                issue_id=str(issue.get("issue_ids")[0] if issue.get(
                    "issue_ids") else ""))
            refs.extend(verification.get("verified_refs") or [])
            if verification.get("verified_refs"):
                sources.append("VERIFIED_ISSUE_EVIDENCE_REFS")
            if verification.get("rejected_refs"):
                reasons.append("ISSUE_EVIDENCE_REFS_REJECTED")
        except Exception:  # noqa: BLE001 - unverifiable evidence is not evidence
            reasons.append("ISSUE_EVIDENCE_VERIFICATION_FAILED")

    return {
        "available": bool(refs) and not any(
            reason.startswith("ISSUE_EVIDENCE_REFS_REJECTED")
            for reason in reasons),
        "refs": refs,
        "sources": list(dict.fromkeys(sources)),
        "reason": ";".join(dict.fromkeys(reasons)) or "DETERMINISTIC_BASIS_PRESENT",
        "ac_status": status,
    }


def _history_event_for_case(repair_history: dict | None, case_id: str,
                            version: str) -> dict | None:
    for event in ((repair_history or {}).get("events") or []):
        if not isinstance(event, dict):
            continue
        if str(event.get("case_id") or "") != case_id:
            continue
        if str(event.get("after_fingerprint") or "") != version:
            continue
        if event.get("repair_executed") is True:
            return event
    return None


def gate1_decision(
    issue: dict,
    case,
    *,
    round_number: int,
    run_id: str,
    repair_history: dict | None,
    formal_registry: dict | None,
    bank_mode: bool,
    requirement=None,
    budget_used: int = 0,
    budget_max: int = 0,
    attempt_count: int = 0,
    max_attempts: int = 2,
    already_investigated_versions: list[str] | None = None,
    review_result: dict | None = None,
    enabled: bool = True,
) -> dict:
    """Gate 1: identity/evidence/budget first, then SKIP/INVESTIGATE/HUMAN."""
    if case is None:
        return _gate1_result(
            NEED_HUMAN_DECISION, "CURRENT_CASE_NOT_FOUND", issue, round_number)
    version = case_fingerprint(case)
    if not issue.get("case_version") or issue["case_version"] != version:
        return _gate1_result(
            NEED_HUMAN_DECISION, "STALE_CASE_VERSION", issue, round_number,
            case_version=version)
    if int(round_number or 0) < 1 or int(round_number) > MAX_BUSINESS_ROUNDS:
        return _gate1_result(
            NEED_HUMAN_DECISION, "REPAIR_ROUND_OUT_OF_RANGE", issue,
            round_number, case_version=version)
    if not issue.get("target_fields"):
        return _gate1_result(
            NEED_HUMAN_DECISION, "NO_AUTHORIZED_REPAIR_SCOPE", issue,
            round_number, case_version=version)
    if issue.get("invalid_target_fields"):
        return _gate1_result(
            NEED_HUMAN_DECISION, "TARGET_FIELD_NOT_IN_CASE_SCHEMA", issue,
            round_number, case_version=version)
    if int(budget_max or 0) <= int(budget_used or 0):
        return _gate1_result(
            NEED_HUMAN_DECISION, "MODEL_BUDGET_EXHAUSTED", issue,
            round_number, case_version=version)
    status = effective_ac_status(case, bank_mode=bank_mode)
    if bank_mode and status != "MAPPED":
        return _gate1_result(
            NEED_HUMAN_DECISION, "FORMAL_AC_NOT_MAPPED", issue, round_number,
            case_version=version)
    if not bank_mode and status not in VALID_AC_STATUS:
        return _gate1_result(
            NEED_HUMAN_DECISION, "CASE_AC_STATUS_INVALID", issue,
            round_number, case_version=version)

    history_event = _history_event_for_case(
        repair_history, str(issue.get("case_id") or ""), version)
    if int(round_number) > 1 and history_event is None:
        return _gate1_result(
            NEED_HUMAN_DECISION, "PREVIOUS_ROUND_HISTORY_NOT_CONFIRMED",
            issue, round_number, case_version=version)

    # Reuse the existing deterministic escalation gate for its identity,
    # budget, duplicate-version and history checks.  It is audit input, not a
    # permission to treat Reviewer prose as evidence.
    try:
        from bank_uat.issue_controller import evaluate_escalation_eligibility
        gate_issue = dict(issue.get("raw_issue") or {})
        gate_issue.update({
            "test_case_id": str(issue.get("case_id") or ""),
            "requirement_id": str(issue.get("requirement_id") or ""),
            "case_version": version,
        })
        if issue.get("uncertainty"):
            gate_issue["uncertainty"] = issue["uncertainty"]
        base_gate = evaluate_escalation_eligibility(
            gate_issue, repair_history=repair_history,
            current_cases={str(issue.get("case_id") or ""): case},
            review_result=review_result, enabled=bool(enabled),
            budget_used=int(budget_used or 0),
            budget_max=int(budget_max or 0),
            attempt_count=int(attempt_count or 0),
            max_attempts=int(max_attempts or 0),
            already_investigated_versions=list(
                already_investigated_versions or []),
            initial_round=(int(round_number) == 1))
    except Exception as exc:  # noqa: BLE001
        base_gate = {
            "eligible": False, "eligibility_status": "GATE_UNAVAILABLE",
            "reason": f"{type(exc).__name__}: {exc}"[:300],
        }

    basis = resolve_repair_basis(
        issue, case, requirement, formal_registry=formal_registry,
        run_id=run_id, bank_mode=bank_mode)

    if issue.get("requires_human_confirmation"):
        return _gate1_result(
            NEED_HUMAN_DECISION, "BUSINESS_CONFIRMATION_REQUIRED", issue,
            round_number, case_version=version, basis=basis,
            base_gate=base_gate)
    if issue.get("missing_business_information") and not basis.get("available"):
        return _gate1_result(
            NEED_HUMAN_DECISION, "MISSING_BUSINESS_INFORMATION", issue,
            round_number, case_version=version, basis=basis,
            base_gate=base_gate)
    if base_gate.get("eligibility_status") in {
            "ISSUE_REACT_DISABLED", "BUDGET_OR_ATTEMPT_EXHAUSTED",
            "DUPLICATE_INVESTIGATION_FOR_CASE_VERSION"}:
        return _gate1_result(
            NEED_HUMAN_DECISION, str(base_gate.get("eligibility_status")),
            issue, round_number, case_version=version, basis=basis,
            base_gate=base_gate)

    if issue.get("requires_investigation"):
        if not enabled:
            return _gate1_result(
                NEED_HUMAN_DECISION, "ISSUE_REACT_DISABLED", issue,
                round_number, case_version=version, basis=basis,
                base_gate=base_gate)
        if not basis.get("available"):
            # No deterministic source basis: the only safe action is read-only
            # investigation using the real Requirement/Formal AC tools.
            return _gate1_result(
                INVESTIGATE, "STRUCTURED_EVIDENCE_GAP", issue,
                round_number, case_version=version, basis=basis,
                base_gate=base_gate)
        if basis.get("sources") and not issue.get("evidence_refs"):
            # Mapped Formal AC without an explicit lookup request is sufficient.
            if str(issue.get("uncertainty", {}).get("kind") or "") in {
                    "FORMAL_SOURCE_LOOKUP_NEEDED"}:
                return _gate1_result(
                    INVESTIGATE, "FORMAL_SOURCE_LOOKUP_REQUESTED", issue,
                    round_number, case_version=version, basis=basis,
                    base_gate=base_gate)
        return _gate1_result(
            INVESTIGATE, "REVIEWER_REQUESTED_VERIFICATION", issue,
            round_number, case_version=version, basis=basis,
            base_gate=base_gate)

    if basis.get("available"):
        return _gate1_result(
            SKIP_INVESTIGATION, "DETERMINISTIC_EVIDENCE_SUFFICIENT", issue,
            round_number, case_version=version, basis=basis,
            base_gate=base_gate)
    return _gate1_result(
        NEED_HUMAN_DECISION, "NO_AUTHORITATIVE_REPAIR_BASIS", issue,
        round_number, case_version=version, basis=basis,
        base_gate=base_gate)


def _gate1_result(decision: str, reason: str, issue: dict, round_number: int,
                  *, case_version: str = "", basis: dict | None = None,
                  base_gate: dict | None = None) -> dict:
    return {
        "schema_version": "BANK_V1_GOVERNED_REPAIR_GATE1_V1",
        "eligible": decision != NEED_HUMAN_DECISION,
        "decision": decision,
        "gate1_status": decision,
        "reason": reason,
        "round": int(round_number or 0),
        "case_id": str(issue.get("case_id") or ""),
        "requirement_id": str(issue.get("requirement_id") or ""),
        "issue_id": str(issue.get("issue_id") or ""),
        "case_version": str(case_version or issue.get("case_version") or ""),
        "target_fields": list(issue.get("target_fields") or []),
        "scope_source": str(issue.get("scope_source") or ""),
        "basis": basis or {},
        "base_gate": base_gate or {},
    }


# --------------------------------------------------------------- Gate 2
def _authorization_fingerprint(payload: dict) -> str:
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, default=str
    ).encode("utf-8")).hexdigest()


def gate2_authorization(
    issue: dict,
    case,
    *,
    gate1: dict,
    round_number: int,
    run_id: str,
    investigation: dict | None,
    evidence_verification: dict | None,
    previous_repair: dict | None,
    remaining_budget: int,
    executed_action_fingerprints: list[str] | None,
    bank_mode: bool,
    requirement=None,
    formal_registry: dict | None = None,
    repair_history: dict | None = None,
) -> dict:
    """Gate 2: bind Run/Case/version/Issue/Round to a real modification scope."""
    issue = issue if isinstance(issue, dict) else {}
    case_id = str(issue.get("case_id") or "")
    version = case_fingerprint(case)
    if case is None or version != str(issue.get("case_version") or ""):
        return _gate2_deny("CASE_OR_VERSION_INVALID", issue, round_number,
                           version)
    if gate1.get("decision") not in {SKIP_INVESTIGATION, INVESTIGATE}:
        return _gate2_deny("GATE1_NOT_ELIGIBLE", issue, round_number, version)
    fields = list(issue.get("target_fields") or [])
    if not fields or any(field not in VALID_CASE_FIELDS for field in fields):
        return _gate2_deny("PROPOSED_FIELDS_NOT_IN_CASE_SCHEMA", issue,
                           round_number, version)
    status = effective_ac_status(case, bank_mode=bank_mode)
    if status not in VALID_AC_STATUS or (bank_mode and status != "MAPPED"):
        return _gate2_deny("AC_IDENTITY_INVALID", issue, round_number, version)

    basis = resolve_repair_basis(
        issue, case, requirement,
        formal_registry=formal_registry, run_id=run_id, bank_mode=bank_mode)
    verified_refs = []
    if isinstance(evidence_verification, dict) and evidence_verification.get(
            "valid") is True:
        verified_refs = list(evidence_verification.get("verified_refs") or [])
    investigation = investigation if isinstance(investigation, dict) else {}
    tool_trace = list(investigation.get("tool_trace") or [])
    verified_tool_observation = bool(
        investigation.get("verified_tool_observations")
        or any(isinstance(entry.get("observation"), dict)
               and "error" not in entry["observation"]
               for entry in tool_trace if isinstance(entry, dict)))
    if investigation.get("executed"):
        if not verified_tool_observation:
            # A ReAct turn that never executed a read-only Tool (or whose only
            # observations were errors) is not evidence.  Do not authorize a
            # change merely because the model returned a prose summary.
            return _gate2_deny(
                "NO_REAL_TOOL_OBSERVATION", issue, round_number, version,
                extra={"investigation_status": investigation.get("status")})
        if not verified_refs and not basis.get("available"):
            return _gate2_deny(
                "INVESTIGATION_RETURNED_NO_VERIFIED_EVIDENCE",
                issue, round_number, version,
                extra={"investigation_status": investigation.get("status")})
    if not verified_refs and not basis.get("available"):
        return _gate2_deny("NO_AUTHORITATIVE_EVIDENCE", issue, round_number,
                           version)

    if int(remaining_budget or 0) < 2:
        return _gate2_deny("INSUFFICIENT_REPAIR_AND_REVIEW_BUDGET", issue,
                           round_number, version)
    if int(round_number or 0) > MAX_BUSINESS_ROUNDS:
        return _gate2_deny("MAX_REPAIR_ROUNDS_REACHED", issue, round_number,
                           version)

    # No-progress exit is owned by the graph (an unchanged repair never marks a
    # successful rewrite and ends the loop).  Gate 2 only rejects an exact
    # repeated action fingerprint, which is checked below.
    prior = previous_repair if isinstance(previous_repair, dict) else {}

    evidence_kind = (
        "VERIFIED_FORMAL_REFS" if verified_refs
        else "FORMAL_AC" if status == "MAPPED"
        else "REQUIREMENT_TEXT")
    action_fingerprint = _authorization_fingerprint({
        "run_id": str(run_id or ""),
        "case_id": case_id,
        "case_version": version,
        "round": int(round_number or 0),
        "issue_ids": list(issue.get("issue_ids") or []),
        "action": "rewrite",
        "fields": sorted(fields),
        "evidence": sorted(
            [str(ref.get("ref") or ref) for ref in verified_refs]
            + [str(ref.get("ref") or "") for ref in basis.get("refs") or []]),
    })
    already = set(executed_action_fingerprints or [])
    if action_fingerprint in already:
        return _gate2_deny("DUPLICATE_ACTION_FINGERPRINT", issue,
                           round_number, version)

    # Reuse the existing Gate 2 for its deterministic identity/scope/budget
    # checks.  Current-round reviewer/validator feedback is explicit evidence
    # in this unified agent, so the legacy "new evidence + different scope"
    # exclusivity is not applied; our own checks above remain authoritative.
    gate2_legacy = {}
    try:
        from bank_uat.issue_controller import evaluate_second_repair_eligibility
        legacy_case = case
        if not bank_mode and not str(
                getattr(case, "ac_reference_status", "") or ""):
            import copy as _copy
            legacy_case = _copy.copy(case)
            legacy_case.ac_reference_status = "NO_FORMAL_AC"
        gate2_legacy = evaluate_second_repair_eligibility(
            dict(issue.get("raw_issue") or {}),
            gate1=gate1,
            investigation={
                "proposed_action": "rewrite",
                "proposed_change_fields": fields,
                "related_issue_ids": list(issue.get("issue_ids") or []),
                "new_evidence_refs": verified_refs or list(
                    basis.get("refs") or []),
            },
            current_case=legacy_case,
            previous_repair=prior or None,
            remaining_budget=int(remaining_budget or 0),
            extra_repair_count=max(0, int(round_number) - 1),
            executed_action_fingerprints=list(already),
            max_extra_repairs=MAX_BUSINESS_ROUNDS,
            # Invalid ReAct refs are never treated as verified evidence.  Gate 2
            # below falls back to the deterministic Requirement/Formal-AC basis
            # in that case; passing the invalid object would incorrectly deny a
            # legitimate non-formal (non-BANK) repair.
            evidence_verification=(
                evidence_verification
                if isinstance(evidence_verification, dict)
                and evidence_verification.get("valid") is True else None),
            allow_current_review_evidence=True,
        )
        if not gate2_legacy.get("eligible"):
            return _gate2_deny(
                "GATE2_" + str(gate2_legacy.get("eligibility_status") or
                               "NOT_ELIGIBLE"),
                issue, round_number, version,
                extra={"legacy_gate2": gate2_legacy})
    except Exception as exc:  # noqa: BLE001
        return _gate2_deny(
            "GATE2_UNAVAILABLE:" + type(exc).__name__, issue, round_number,
            version)

    authorization = {
        "schema_version": "BANK_V1_GOVERNED_REPAIR_AUTHORIZATION_V1",
        "authorization_id": "AUTH-" + action_fingerprint[:16],
        "run_id": str(run_id or ""),
        "case_id": case_id,
        "requirement_id": str(issue.get("requirement_id") or ""),
        "case_version": version,
        "round": int(round_number or 0),
        "issue_id": str(issue.get("issue_id") or ""),
        "issue_ids": list(issue.get("issue_ids") or []),
        "action": "rewrite",
        "decision": "AUTHORIZED",
        "allowed_fields": sorted(fields),
        "scope_source": str(issue.get("scope_source") or ""),
        "evidence_kind": evidence_kind,
        "evidence_refs": _merge_evidence_refs(
            verified_refs, list(basis.get("refs") or [])),
        "evidence_sources": list(dict.fromkeys(
            list(basis.get("sources") or [])
            + (["VERIFIED_TOOL_REFS"] if verified_refs else []))),
        "gate1_decision": gate1.get("decision"),
        "gate1_reason": gate1.get("reason"),
        "action_fingerprint": action_fingerprint,
        "remaining_budget": int(remaining_budget or 0),
        "reason": "RUN_CASE_VERSION_ISSUE_ROUND_SCOPE_EVIDENCE_BOUND",
        "legacy_gate2_status": gate2_legacy.get("eligibility_status"),
        "authorized_at": _now(),
    }
    return {
        "eligible": True,
        "eligibility_status": "ELIGIBLE",
        "authorization": authorization,
        "authorization_id": authorization["authorization_id"],
        "action_fingerprint": action_fingerprint,
        "reason": authorization["reason"],
        "legacy_gate2": gate2_legacy,
    }


def _gate2_deny(reason: str, issue: dict, round_number: int, version: str,
                *, extra: dict | None = None) -> dict:
    result = {
        "schema_version": "BANK_V1_GOVERNED_REPAIR_GATE2_V1",
        "eligible": False,
        "eligibility_status": reason,
        "reason": reason,
        "round": int(round_number or 0),
        "case_id": str(issue.get("case_id") or ""),
        "case_version": str(version or ""),
        "issue_id": str(issue.get("issue_id") or ""),
        "allowed_fields": [],
        "authorization": {},
    }
    if extra:
        result.update(extra)
    return result


def _merge_evidence_refs(primary: list, secondary: list) -> list:
    """Keep every supporting ref; de-duplicate by canonical ref string."""
    merged = []
    seen = set()
    for ref in list(primary or []) + list(secondary or []):
        if not isinstance(ref, dict):
            continue
        key = str(ref.get("ref") or ref.get("evidence_id") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        merged.append(ref)
    return merged


def verify_authorized_repair(before, after, authorization: dict) -> dict:
    """Python check after the model repair, before any candidate is committed."""
    from src.graph.uat_workflow import field_scope_check
    authorization = authorization if isinstance(authorization, dict) else {}
    allowed = list(authorization.get("allowed_fields") or [])
    if before is None or after is None:
        return {"valid": False, "reason": "CASE_MISSING",
                "changed_fields": [], "unauthorized_fields": allowed}
    before_id = _case_id(before)
    after_id = _case_id(after)
    before_req = _requirement_id(before)
    after_req = _requirement_id(after)
    protected_changed = []
    if before_id != after_id:
        protected_changed.append("test_case_id")
    if before_req != after_req:
        protected_changed.append("requirement_id")
    scope = field_scope_check(before, after, {"target_fields": allowed})
    changed = list(scope.get("changed_fields") or [])
    unauthorized = [field for field in changed if field not in allowed]
    if protected_changed:
        unauthorized = list(dict.fromkeys(unauthorized + protected_changed))
    version_before = case_fingerprint(before)
    version_after = case_fingerprint(after)
    valid = bool(
        not scope.get("scope_error")
        and not unauthorized
        and version_after
        and version_after != version_before)
    if scope.get("scope_error") and not unauthorized:
        return {
            "valid": False,
            "reason": str(scope.get("scope_error")),
            "changed_fields": changed,
            "unauthorized_fields": [],
            "allowed_fields": allowed,
            "before_version": version_before,
            "after_version": version_after,
            "scope": scope,
        }
    if version_after == version_before:
        reason = "NO_ACTUAL_CHANGE"
    elif unauthorized:
        reason = "UNAUTHORIZED_FIELDS:" + ",".join(unauthorized)
    else:
        reason = "SCOPE_VALID"
    return {
        "valid": valid,
        "reason": reason,
        "changed_fields": changed,
        "unauthorized_fields": unauthorized,
        "allowed_fields": allowed,
        "before_version": version_before,
        "after_version": version_after,
        "scope": scope,
    }


# ------------------------------------------------------- review/classification
def record_review_attempt(
    agent: dict,
    *,
    attempt: int,
    test_cases,
    review_result: dict,
    quality_reports,
    attempt_passed: bool,
    python_passed: bool,
    semantic_passed: bool,
    repair_agent_rounds: dict | None = None,
) -> dict:
    """Persist the real per-Case outcome of one completed Reviewer attempt."""
    agent = dict(agent or {})
    agent.setdefault("schema_version", REPAIR_ROUNDS_SCHEMA)
    agent.setdefault("max_rounds", MAX_BUSINESS_ROUNDS)
    agent.setdefault("attempts", {})
    agent.setdefault("cases", {})
    rounds = repair_agent_rounds if isinstance(
        repair_agent_rounds, dict) else (agent.get("rounds") or {})
    round_record = rounds.get(str(int(attempt))) or {}
    repaired_cases = {
        str(item.get("case_id") or "")
        for item in (round_record.get("repairs") or [])
        if isinstance(item, dict)
        and item.get("status") in {"REPAIRED", "SCOPE_REJECTED"}}
    if int(attempt) > 0:
        print(
            "[GovernedRepair] record attempt",
            int(attempt),
            "| rounds:", sorted(rounds.keys()),
            "| repaired:", sorted(repaired_cases),
            flush=True)
    case_results = {}
    for case in test_cases or []:
        case_id = _case_id(case)
        if not case_id:
            continue
        version = case_fingerprint(case)
        issues = _reviewer_issues_for_case(review_result, case_id)
        validator = _validator_passed_for_case(
            quality_reports, case_id, python_passed=python_passed)
        report = next(
            (item for item in (quality_reports or [])
             if isinstance(item, dict)
             and str(item.get("test_case_id") or "") == case_id),
            {})
        reviewer_case_passed = not issues
        dual = bool(validator is True and reviewer_case_passed)
        case_results[case_id] = {
            "case_id": case_id,
            "requirement_id": _requirement_id(case),
            "version": version,
            "validator_passed": validator,
            "validator_score": report.get("score"),
            "validator_problems": list(report.get("problems") or []),
            "reviewer_case_passed": reviewer_case_passed,
            "reviewer_global_passed": bool(
                (review_result or {}).get("passed") is True),
            "reviewer_issue_count": len(issues),
            "reviewer_issues": issues,
            "reviewer_feedback": {
                "passed": bool((review_result or {}).get("passed") is True),
                "summary": str((review_result or {}).get("summary") or "")[:1000],
            },
            "repair_round_executed": case_id in repaired_cases,
            "dual_pass": dual,
            "origin": "POST_REPAIR" if int(attempt) > 0 else "INITIAL",
            "snapshot": case_payload(case),
        }
        case_state = agent["cases"].setdefault(case_id, {
            "case_id": case_id,
            "requirement_id": _requirement_id(case),
            "locked_version": "",
            "legal_version": "",
            "rounds": {},
        })
        case_state["requirement_id"] = _requirement_id(case)
        if validator is True:
            case_state["legal_version"] = version
            case_state["legal_round"] = int(attempt)
            case_state["legal_snapshot"] = case_payload(case)
        if dual:
            case_state["locked_version"] = version
            case_state["locked_round"] = int(attempt)
            case_state["locked_snapshot"] = case_payload(case)
        case_state["rounds"][str(int(attempt))] = {
            "attempt": int(attempt),
            "round": int(attempt),
            "version": version,
            "validator_passed": validator,
            "reviewer_case_passed": reviewer_case_passed,
            "reviewer_global_passed": bool(
                (review_result or {}).get("passed") is True),
            "reviewer_issue_count": len(issues),
            "repair_round_executed": case_id in repaired_cases,
            "dual_pass": dual,
            "reviewer_issues": issues,
            "validator_score": report.get("score"),
            "validator_problems": list(report.get("problems") or []),
        }
    agent["attempts"][str(int(attempt))] = {
        "attempt": int(attempt),
        "round": int(attempt),
        "python_passed": bool(python_passed),
        "semantic_passed": bool(semantic_passed),
        "final_passed": bool(attempt_passed),
        "case_count": len(case_results),
        "case_results": case_results,
        "recorded_at": _now(),
    }
    agent["updated_at"] = _now()
    return agent


def classify_cases(
    agent: dict,
    *,
    case_ids: list[str],
    manual_review_ids: list[str] | None = None,
    deleted_ids: list[str] | None = None,
    prevalidated: dict | None = None,
    max_rounds: int = MAX_BUSINESS_ROUNDS,
) -> dict:
    """Apply the product rules to every real Case version history."""
    agent = agent if isinstance(agent, dict) else {}
    attempts = agent.get("attempts") or {}
    cases = dict(agent.get("cases") or {})
    manual = {str(item) for item in (manual_review_ids or [])}
    deleted = {str(item) for item in (deleted_ids or [])}
    prevalidated = prevalidated if isinstance(prevalidated, dict) else {}
    rows = {}
    for case_id in list(dict.fromkeys([str(item) for item in case_ids])):
        if not case_id or case_id in deleted:
            continue
        attempt_rows = _attempt_rows_for_case(attempts, case_id)
        state = cases.get(case_id) or {}
        locked_version = str(state.get("locked_version") or "")
        legal_version = str(state.get("legal_version") or "")
        _pre = prevalidated.get(case_id)
        if isinstance(_pre, dict) and str(_pre.get("version") or ""):
            locked_version = str(_pre.get("version") or "")
            legal_version = legal_version or locked_version
        round_rows = []
        repair_rounds_executed = 0
        for round_number in range(1, int(max_rounds) + 1):
            match = next(
                (row for row in attempt_rows
                 if int(row.get("attempt", -1)) == round_number
                 and row.get("origin") == "POST_REPAIR"
                 and row.get("repair_round_executed") is True),
                None)
            if match is None:
                round_rows.append({
                    "round": round_number, "status": NOT_RUN,
                    "validator_passed": None, "reviewer_case_passed": None,
                    "version": "",
                })
                continue
            repair_rounds_executed += 1
            round_rows.append({
                "round": round_number,
                "status": "REVIEWED",
                "validator_passed": match.get("validator_passed"),
                "validator_score": match.get("validator_score"),
                "reviewer_case_passed": match.get("reviewer_case_passed"),
                "version": match.get("version"),
                "reviewer_issue_count": match.get("reviewer_issue_count"),
            })
        failure_statuses = {
            row.get("validator_passed") for row in round_rows
            if row.get("status") == "REVIEWED"}
        deterministic_false = bool(
            repair_rounds_executed >= int(max_rounds)
            and failure_statuses == {False}
            and not legal_version
            and not locked_version)
        if locked_version:
            classification = PASS
            reason = "SAME_VERSION_VALIDATOR_AND_REVIEWER_PASS"
        elif deterministic_false:
            classification = FALSE
            reason = "THREE_REPAIR_ROUNDS_VALIDATOR_FAILED_NO_LEGAL_VERSION"
        elif case_id in manual:
            classification = NEED_HUMAN
            reason = "GATE_REFUSED_OR_MANUAL_REVIEW"
        elif legal_version:
            classification = NEED_HUMAN
            reason = "BUSINESS_UNRESOLVED_WITH_LEGAL_VERSION"
        elif repair_rounds_executed < int(max_rounds):
            classification = NEED_HUMAN
            reason = "ROUND_NOT_EXECUTED_OR_NOT_AUTHORIZED"
        else:
            classification = NEED_HUMAN
            reason = "BUSINESS_UNRESOLVED_AFTER_MAX_ROUNDS"
        final_version = (
            locked_version or legal_version
            or next((row.get("version") for row in reversed(attempt_rows)
                     if row.get("version")), ""))
        rows[case_id] = {
            "case_id": case_id,
            "requirement_id": str(
                (cases.get(case_id) or {}).get("requirement_id")
                or (attempt_rows[-1].get("requirement_id") if attempt_rows else "")
                or ""),
            "classification": classification,
            "classification_reason": reason,
            "rounds": round_rows,
            "repair_rounds_executed": repair_rounds_executed,
            "max_rounds": int(max_rounds),
            "locked_version": locked_version,
            "legal_version": legal_version,
            "final_version": str(final_version or ""),
            "final_case_version": str(final_version or ""),
            "manual_review": case_id in manual,
            "not_run_rounds": [
                row["round"] for row in round_rows
                if row.get("status") == NOT_RUN],
            "attempts": _attempt_rows_for_case(attempts, case_id),
        }
    return rows


def _attempt_rows_for_case(attempts: dict, case_id: str) -> list[dict]:
    rows = []
    for attempt_key in sorted(attempts, key=lambda item: int(item)):
        attempt = attempts.get(attempt_key) or {}
        result = (attempt.get("case_results") or {}).get(case_id)
        if not isinstance(result, dict):
            continue
        rows.append({
            "attempt": int(attempt.get("attempt", 0)),
            "version": result.get("version"),
            "validator_passed": result.get("validator_passed"),
            "reviewer_case_passed": result.get("reviewer_case_passed"),
            "reviewer_global_passed": result.get(
                "reviewer_global_passed"),
            "dual_pass": result.get("dual_pass"),
            "origin": result.get("origin"),
            "repair_round_executed": result.get(
                "repair_round_executed"),
            "reviewer_issues": list(result.get("reviewer_issues") or []),
        })
    return rows


def apply_case_classification(
    final_cases,
    rows: dict,
    agent: dict,
    *,
    requirement_gaps: list | None = None,
) -> dict:
    """Restore legal versions / exclude FALSE and no-legal NEED HUMAN Cases."""
    final_cases = list(final_cases or [])
    agent = agent if isinstance(agent, dict) else {}
    cases = agent.get("cases") or {}
    adopted = []
    excluded = []
    rollbacks = []
    for case in final_cases:
        case_id = _case_id(case)
        row = rows.get(case_id)
        if row is None:
            adopted.append(case)
            continue
        classification = row.get("classification")
        current_version = case_fingerprint(case)
        if classification == PASS:
            locked = str(row.get("locked_version") or "")
            if locked and locked != current_version:
                state = cases.get(case_id) or {}
                restored = case_from_payload(state.get("locked_snapshot") or {})
                if restored is not None:
                    adopted.append(restored)
                    rollbacks.append({
                        "case_id": case_id,
                        "reason": "RESTORE_LOCKED_PASS_VERSION",
                        "from_version": current_version,
                        "to_version": locked,
                    })
                    continue
            adopted.append(case)
            continue
        if classification == NEED_HUMAN:
            legal = str(row.get("legal_version") or "")
            state = cases.get(case_id) or {}
            if legal:
                restored = case_from_payload(state.get("legal_snapshot") or {})
                if restored is not None:
                    adopted.append(restored)
                    if legal != current_version:
                        rollbacks.append({
                            "case_id": case_id,
                            "reason": "RESTORE_LAST_LEGAL_VERSION",
                            "from_version": current_version,
                            "to_version": legal,
                        })
                    continue
            excluded.append({
                "case_id": case_id,
                "classification": classification,
                "reason": row.get("classification_reason"),
                "requirement_id": row.get("requirement_id"),
            })
            continue
        # FALSE: exclude only this Case, keep Requirement / Formal AC records.
        excluded.append({
            "case_id": case_id,
            "classification": classification,
            "reason": row.get("classification_reason"),
            "requirement_id": row.get("requirement_id"),
            "final_version": current_version,
        })
    return {
        "final_cases": adopted,
        "excluded_cases": excluded,
        "rollbacks": rollbacks,
        "rows": rows,
    }


# ------------------------------------------------------------- persistence
def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + "." + str(os.getpid()) + ".tmp")
    try:
        temp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8")
        temp.replace(path)
    except OSError as exc:
        raise RuntimeError(
            "CHECKPOINT_WRITE_FAILED: %s: %s" % (path, exc)) from exc
    finally:
        temp.unlink(missing_ok=True)


def write_round_record(run_dir, run_id: str, round_number: int,
                       record: dict) -> dict:
    """Critical checkpoint: persisted before the round can be reviewed."""
    if run_dir is None:
        return {}
    path = Path(run_dir) / "repair_loop" / "governed_rounds.json"
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                payload = {}
        except (OSError, ValueError, UnicodeError):
            payload = {}
    else:
        payload = {}
    if str(payload.get("run_id") or "") not in {"", str(run_id or "")}:
        raise RuntimeError("CHECKPOINT_WRITE_FAILED: repair round Run mismatch")
    payload.update({
        "schema_version": REPAIR_ROUNDS_SCHEMA,
        "run_id": str(run_id or ""),
        "max_rounds": MAX_BUSINESS_ROUNDS,
        "updated_at": _now(),
    })
    rounds = payload.setdefault("rounds", {})
    rounds[str(int(round_number))] = dict(record or {})
    _atomic_write(path, payload)
    return payload


def finalize_classification(
    run_dir,
    run_id: str,
    *,
    rows: dict,
    excluded: list,
    rollbacks: list,
    agent: dict,
) -> dict:
    payload = {
        "schema_version": CASE_CLASSIFICATION_SCHEMA,
        "run_id": str(run_id or ""),
        "max_rounds": MAX_BUSINESS_ROUNDS,
        "updated_at": _now(),
        "source": "GOVERNED_REPAIR_AGENT",
        "cases": rows,
        "excluded_cases": excluded,
        "rollbacks": rollbacks,
        "attempts": {
            key: {
                "attempt": value.get("attempt"),
                "python_passed": value.get("python_passed"),
                "semantic_passed": value.get("semantic_passed"),
                "final_passed": value.get("final_passed"),
                "case_count": value.get("case_count"),
            }
            for key, value in (agent.get("attempts") or {}).items()
        },
    }
    if run_dir is not None:
        _atomic_write(
            Path(run_dir) / "repair_loop" / "final_classification.json",
            payload)
    return payload


def classification_summary(rows: dict) -> dict:
    counts = {PASS: 0, FALSE: 0, NEED_HUMAN: 0, NOT_RUN: 0}
    for row in (rows or {}).values():
        classification = str(row.get("classification") or NEED_HUMAN)
        counts[classification] = counts.get(classification, 0) + 1
    return counts
