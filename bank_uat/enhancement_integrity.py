# -*- coding: utf-8 -*-
"""Independent Enhancement Integrity Guard.

The Guard never promotes an AI-only fact to Base authority.  It builds a
verified working Requirement from Base/Clarified facts, plus AI candidates only
when a caller-provided semantic reviewer supplies verifiable source evidence.
"""
from __future__ import annotations

import copy
import hashlib
import re
from typing import Any

from .ac_identity import (
    ALIGNED as AC_ALIGNED,
    MISMATCH as AC_MISMATCH,
    UNVERIFIABLE as AC_UNVERIFIABLE,
    check_requirement_ac_identity,
)

GUARD_VERSION = "BANK_V1_ENHANCEMENT_INTEGRITY_V1"
PASS = "PASS"
NEEDS_REVIEW = "NEEDS_REVIEW"
BLOCKED = "BLOCKED"

_LIST_FIELDS = (
    "user_roles", "preconditions", "business_process", "business_rules",
    "inputs", "outputs", "normal_scenarios", "exception_scenarios",
    "acceptance_criteria",
)
_TEXT_FIELDS = ("description", "requirement_type")
_ALL_FIELDS = _TEXT_FIELDS + _LIST_FIELDS
_NEGATION = re.compile(
    r"\b(?:not|no|never|must\s+not|cannot|can't|prohibited|forbidden|"
    r"禁止|不得|不允许|不可|不能|禁止性|无须|无需)\b", re.I)
_NUMBER = re.compile(r"(?<![A-Za-z])\d+(?:\.\d+)?")
_HARD_CUE = re.compile(
    r"\b(?:error|code|status|limit|minimum|maximum|rate|currency|term|"
    r"amount|percentage|days?|months?|years?|allowed|prohibited|"
    r"错误码|状态|限额|最低|最高|利率|币种|期限|金额|天数|允许|禁止)\b",
    re.I)


def _value(item: Any, key: str, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value.strip()] if value.strip() else []
    if isinstance(value, dict):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return [str(value).strip()] if str(value).strip() else []
    result = []
    for item in value:
        if isinstance(item, dict):
            text = (item.get("text") or item.get("description")
                    or item.get("criterion") or item.get("content")
                    or item.get("requirement_text") or "")
        else:
            text = item
        text = str(text or "").strip()
        if text:
            result.append(text)
    return result


def _by_id(items: Any) -> dict[str, Any]:
    if isinstance(items, dict):
        items = items.get("requirements") or []
    result = {}
    for item in items or []:
        requirement_id = str(_value(item, "requirement_id", "") or "").strip()
        if requirement_id:
            result[requirement_id] = item
    return result


def requirement_set_digest(requirements: Any) -> str:
    """Stable digest of Requirement facts used by Guard attestation."""
    fields = (
        "requirement_id", "title", "description", "requirement_type",
        "user_roles", "preconditions", "business_process", "business_rules",
        "inputs", "outputs", "normal_scenarios", "exception_scenarios",
        "acceptance_criteria", "source_section",
    )
    payload = []
    for requirement in sorted(
            requirements or [],
            key=lambda item: str(_value(item, "requirement_id", "") or "")):
        payload.append({
            field: _value(requirement, field, None)
            for field in fields})
    import json
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True,
                   separators=(",", ":"), default=str)
        .encode("utf-8")).hexdigest()


def _clarifications_for(source, requirement_id):
    if not isinstance(source, dict):
        return []
    values = source.get(requirement_id) or []
    if not isinstance(values, (list, tuple)):
        return []
    result = []
    for item in values:
        if not isinstance(item, dict):
            continue
        text = str(item.get("answer") or "").strip()
        if text:
            result.append({
                "question_id": str(item.get("question_id")
                                   or item.get("id") or ""),
                "question": str(item.get("question") or ""),
                "answer": text,
                "source": "APPROVED_CLARIFICATION",
            })
    return result


def _contains_fact(document_text: str, fact: str) -> bool:
    document = _norm(document_text)
    fact = _norm(fact)
    return bool(document and fact and fact in document)


def _base_evidence_text(text: str) -> str:
    """Clarification block is approved context, not a document quote."""
    value = str(text or "")
    marker = "【业务澄清"
    if marker in value:
        value = value[:value.index(marker)]
    return value.strip()


def _hard_flags(text: str) -> list[str]:
    flags = []
    if _NUMBER.search(text):
        flags.append("NUMBER")
    if _NEGATION.search(text):
        flags.append("NEGATION")
    if _HARD_CUE.search(text):
        flags.append("HARD_BUSINESS_CUE")
    return flags


def _make_verified_requirement(base, field_values: dict):
    if isinstance(base, dict):
        result = copy.deepcopy(base)
        result.update(field_values)
        return result
    result = copy.copy(base)
    for key, value in field_values.items():
        try:
            setattr(result, key, value)
        except (AttributeError, TypeError):
            pass
    return result


def _judge_items(semantic_judge, items, requirement_id, base, clarifications):
    if not items:
        return {}
    if semantic_judge is None:
        return {}
    try:
        result = semantic_judge(
            requirement_id=requirement_id,
            items=items,
            base_requirement=base,
            approved_clarifications=clarifications,
        )
    except Exception as exc:
        return {"__error__": f"{type(exc).__name__}: {exc}"}
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        return {
            str(item.get("item_id") or ""): item
            for item in result if isinstance(item, dict)
        }
    return {}


def build_llm_semantic_judge(client):
    """Build a risk-triggered semantic verifier around an existing LLM client.

    Guard calls this only when AI-only facts exist.  A failed or uncertain
    model response becomes NEEDS_REVIEW in the Guard; it never becomes PASS.
    """
    def _judge(*, requirement_id, items, base_requirement,
               approved_clarifications):
        base_payload = {
            "description": _value(base_requirement, "description", ""),
            "business_rules": _as_list(_value(
                base_requirement, "business_rules", [])),
            "preconditions": _as_list(_value(
                base_requirement, "preconditions", [])),
            "business_process": _as_list(_value(
                base_requirement, "business_process", [])),
            "acceptance_criteria": _as_list(_value(
                base_requirement, "acceptance_criteria", [])),
        }
        prompt = (
            "You are an independent UAT enhancement integrity verifier. "
            "For each AI-only Enhanced fact, decide whether it is directly "
            "supported by the supplied Base Requirement or an approved "
            "human clarification.\n"
            "Do not use outside banking knowledge. Do not rewrite or invent "
            "facts. If support is not explicit, return UNSUPPORTED. If it "
            "contradicts a Base fact, return CONTRADICTION.\n"
            "For EQUIVALENT, quote the shortest exact supporting Base or "
            "clarification text in evidence_quote; never quote the AI fact "
            "itself as its own evidence.\n"
            "Requirement ID: " + dependency_json(requirement_id) + "\n"
            "BASE_REQUIREMENT=" + dependency_json(base_payload) + "\n"
            "APPROVED_CLARIFICATIONS="
            + dependency_json(approved_clarifications or []) + "\n"
            "AI_ONLY_ITEMS=" + dependency_json([
                {"item_id": item["item_id"], "field": item["field"],
                 "fact": item["fact"]} for item in items]) + "\n"
            "Return JSON only."
        )
        schema = {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "item_id": {"type": "string"},
                            "verdict": {
                                "type": "string",
                                "enum": ["EQUIVALENT", "UNSUPPORTED",
                                         "CONTRADICTION"],
                            },
                            "evidence_quote": {"type": "string"},
                        },
                        "required": ["item_id", "verdict", "evidence_quote"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["items"],
            "additionalProperties": False,
        }
        response = client.generate_structured(
            prompt=prompt, schema=schema)
        values = response.get("items") if isinstance(response, dict) else None
        if not isinstance(values, list):
            return {}
        return {
            str(item.get("item_id") or ""): item
            for item in values if isinstance(item, dict)
        }

    return _judge


def dependency_json(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


FALLBACK = "ENHANCEMENT_FALLBACK_CLARIFIED"

# Reasons that are caused ONLY by the AI Enhancement candidate. The Clarified
# Requirement is still the formal source of truth, so these are quarantined and
# the pipeline may safely continue with the Clarified requirement.
_FALLBACK_PREFIXES = (
    "AI_ONLY_FACT_NEEDS_REVIEW:",
    "SEMANTIC_JUDGE_ERROR:",
    "SEMANTIC_CONTRADICTION:",
    "AC_APPEND_CLARIFICATION_EVIDENCED:",
    "AC_IDENTITY_",
    "BASE_FACT_REMOVED:",
    "BASE_OR_ENHANCED_REQUIREMENT_MISSING",
)

# Base-evidence problems are NOT enhancement-caused: never fall back over them.
_BASE_BLOCKING_PREFIXES = ("BASE_FACT_DOCUMENT_EVIDENCE_MISSING:",)


def _fallback_eligible(record: dict, base, enhanced) -> bool:
    reasons = [str(reason) for reason in (record.get("reasons") or [])]
    if not reasons:
        return False
    if any(reason.startswith(_BASE_BLOCKING_PREFIXES) for reason in reasons):
        return False
    if not all(reason.startswith(_FALLBACK_PREFIXES) for reason in reasons):
        return False
    if base is None:
        return False
    # A Base with no AC while the Enhanced invents ACs is not safely testable.
    base_acs = _as_list(_value(base, "acceptance_criteria", []))
    enhanced_acs = _as_list(_value(enhanced, "acceptance_criteria", []))
    return bool(base_acs) or not enhanced_acs


def _clarification_backed(document_text: str, fact: str,
                           clarifications) -> bool:
    """True only for a precise approved-clarification match.

    Allowed: the fact EQUALS an approved answer (a human-added AC), or the fact
    is ``<base AC> [<approved answer>]`` where the base AC is a real document
    fact. A shared word or an answer embedded inside a longer AI sentence is NOT
    evidence.
    """
    answers = {
        _norm(item.get("answer") or "")
        for item in (clarifications or [])
        if isinstance(item, dict) and _norm(item.get("answer") or "")}
    if not answers:
        return False
    if fact in answers:
        return True
    match = re.match(r"^(.*?)\s*\[(.*)\]$", fact, re.S)
    if match:
        base_part = _norm(match.group(1))
        supplement = _norm(match.group(2))
        if supplement in answers and _contains_fact(document_text, base_part):
            return True
    return False


def evaluate_enhancement_integrity(
    base_requirements: Any,
    enhanced_requirements: Any,
    *,
    document_text: str = "",
    approved_clarifications: dict | None = None,
    clarification_sources: dict | None = None,
    semantic_judge=None,
    source_versions: dict | None = None,
    allow_base_fallback: bool = False,
) -> dict:
    """Run the independent integrity Guard.

    PASS means the verified working Requirement contains only Base/approved
    facts plus AI facts explicitly verified by source evidence.  AI-only
    unverified facts produce NEEDS_REVIEW and are not returned for downstream
    use.  Structural AC mismatch/removal produces BLOCKED.
    """
    base_by_id = _by_id(base_requirements)
    enhanced_by_id = _by_id(enhanced_requirements)
    if approved_clarifications is None:
        approved_clarifications = clarification_sources
    ac_report = check_requirement_ac_identity(
        base_requirements,
        enhanced_requirements,
        clarification_sources=approved_clarifications)
    ac_by_id = {
        item["requirement_id"]: item
        for item in ac_report.get("requirements") or []}
    records = []
    verified_requirements = []
    overall_blocked = bool(ac_report.get("blocking"))
    overall_review = False

    for requirement_id in sorted(set(base_by_id) | set(enhanced_by_id)):
        base = base_by_id.get(requirement_id)
        enhanced = enhanced_by_id.get(requirement_id)
        clarifications = _clarifications_for(
            approved_clarifications, requirement_id)
        record = {
            "requirement_id": requirement_id,
            "status": PASS,
            "reasons": [],
            "ac_identity_status": (
                ac_by_id.get(requirement_id, {}).get("status")),
            "base_evidence": {},
            "fact_sources": {},
            "ai_only_candidates": [],
            "verified_fields": {},
        }
        if base is None or enhanced is None:
            record["status"] = BLOCKED
            record["reasons"].append("BASE_OR_ENHANCED_REQUIREMENT_MISSING")
            overall_blocked = True
            records.append(record)
            continue
        ac_item = ac_by_id.get(requirement_id) or {}
        if ac_item.get("status") != AC_ALIGNED:
            if ac_item.get("blocking") is False:
                # An appended AC that is grounded in an approved clarification
                # or the Base requirement is quarantined for review, not a hard
                # block. The Base/Clarified working copy stays authoritative.
                if record["status"] != BLOCKED:
                    record["status"] = NEEDS_REVIEW
                record["reasons"].append(
                    "AC_APPEND_CLARIFICATION_EVIDENCED:"
                    + str(ac_item.get("status") or AC_UNVERIFIABLE))
                overall_review = True
            else:
                record["status"] = BLOCKED
                record["reasons"].append(
                    "AC_IDENTITY_" + str(ac_item.get("status")
                                         or AC_UNVERIFIABLE))
                overall_blocked = True

        base_evidence = {}
        base_missing = []
        for field in ("description",) + _LIST_FIELDS:
            base_values = ([_norm(_value(base, field, ""))]
                           if field in _TEXT_FIELDS
                           else [_norm(value)
                                 for value in _as_list(_value(base, field, []))])
            if field == "description":
                base_values = [_norm(_base_evidence_text(
                    _value(base, field, "")))]
            for fact in base_values:
                if not fact:
                    continue
                found = _contains_fact(document_text, fact)
                if not found:
                    # Strict, record-based evidence: exact approved answer, or a
                    # document base AC plus an approved supplement. Never a
                    # keyword/partial match.
                    found = _clarification_backed(
                        document_text, fact, clarifications)
                base_evidence.setdefault(field, []).append({
                    "fact": fact,
                    "source": "BASE",
                    "document_evidence_found": found,
                })
                if not found:
                    base_missing.append(field)
        record["base_evidence"] = base_evidence
        record["base_source_section"] = str(
            _value(base, "source_section", "") or "")
        if base_missing:
            if record["status"] != BLOCKED:
                record["status"] = NEEDS_REVIEW
            record["reasons"].append(
                "BASE_FACT_DOCUMENT_EVIDENCE_MISSING:" +
                ",".join(sorted(set(base_missing))))
            overall_review = True

        base_facts = {
            _norm(value) for field in _LIST_FIELDS
            for value in _as_list(_value(base, field, []))}
        base_description = _norm(_value(base, "description", ""))
        if base_description:
            base_facts.add(base_description)
        clarification_facts = {
            _norm(item["answer"]) for item in clarifications}
        candidate_items = []
        verified_field_values = {}
        for field in _ALL_FIELDS:
            if field in _TEXT_FIELDS:
                base_value = _norm(_value(base, field, ""))
                enhanced_value = _norm(_value(enhanced, field, ""))
                if field == "requirement_type" and not base_value and enhanced_value:
                    verified_field_values[field] = _value(enhanced, field, "")
                    record["fact_sources"][field] = [{
                        "fact": enhanced_value,
                        "source": "AI_ENHANCED_METADATA",
                    }]
                    continue
                if field == "description" and enhanced_value == base_value:
                    verified_field_values[field] = _value(
                        enhanced, field, "")
                    record["fact_sources"][field] = [{
                        "fact": enhanced_value, "source": "BASE"}]
                elif enhanced_value == base_value:
                    verified_field_values[field] = _value(
                        enhanced, field, "")
                    record["fact_sources"][field] = [{
                        "fact": enhanced_value, "source": "BASE"}]
                elif enhanced_value in clarification_facts:
                    verified_field_values[field] = _value(
                        enhanced, field, "")
                    record["fact_sources"][field] = [{
                        "fact": enhanced_value,
                        "source": "APPROVED_CLARIFICATION"}]
                elif enhanced_value:
                    item_id = f"{requirement_id}::{field}::AI_ONLY"
                    candidate = {
                        "item_id": item_id,
                        "field": field,
                        "fact": enhanced_value,
                        "source": "AI_ENHANCED_ONLY",
                        "risk_flags": _hard_flags(enhanced_value),
                    }
                    candidate_items.append(candidate)
                    record["ai_only_candidates"].append(candidate)
                else:
                    if base_value:
                        record["status"] = BLOCKED
                        record["reasons"].append(
                            f"BASE_FACT_REMOVED:{field}")
                        overall_blocked = True
                    verified_field_values[field] = base_value
                continue

            base_values = [_norm(value)
                           for value in _as_list(_value(base, field, []))]
            enhanced_values = [_norm(value)
                               for value in _as_list(_value(
                                   enhanced, field, []))]
            source_entries = []
            verified_values = []
            for fact in enhanced_values:
                if fact in base_values:
                    source_entries.append({
                        "fact": fact, "source": "BASE"})
                    verified_values.append(fact)
                elif fact in clarification_facts:
                    source_entries.append({
                        "fact": fact,
                        "source": "APPROVED_CLARIFICATION"})
                    verified_values.append(fact)
                else:
                    item_id = (
                        f"{requirement_id}::{field}::"
                        + hashlib.sha1(fact.encode("utf-8")).hexdigest()[:10])
                    candidate = {
                        "item_id": item_id,
                        "field": field,
                        "fact": fact,
                        "source": "AI_ENHANCED_ONLY",
                        "risk_flags": _hard_flags(fact),
                    }
                    candidate_items.append(candidate)
                    record["ai_only_candidates"].append(candidate)
            for base_fact in base_values:
                if base_fact not in enhanced_values:
                    record["status"] = BLOCKED
                    record["reasons"].append(
                        f"BASE_FACT_REMOVED:{field}")
                    overall_blocked = True
            record["fact_sources"][field] = source_entries
            verified_field_values[field] = verified_values

        judge_results = _judge_items(
            semantic_judge, candidate_items, requirement_id,
            base, clarifications)
        if "__error__" in judge_results:
            if record["status"] != BLOCKED:
                record["status"] = NEEDS_REVIEW
            record["semantic_judge_status"] = "UNAVAILABLE"
            record["semantic_judge_error"] = str(
                judge_results["__error__"])[:500]
            record["reasons"].append(
                "SEMANTIC_JUDGE_ERROR:" + str(judge_results["__error__"]))
            overall_review = True
        judge_by_id = judge_results
        verified_candidates = []
        for candidate in candidate_items:
            judged = judge_by_id.get(candidate["item_id"]) or {}
            verdict = str(judged.get("verdict") or "").upper()
            evidence = _norm(judged.get("evidence_quote") or "")
            if verdict in {"EQUIVALENT", "VERIFIED"} and evidence and (
                    any(evidence in fact for fact in base_facts)
                    or any(evidence in _norm(item["answer"])
                           for item in clarifications)):
                candidate["source"] = "AI_VERIFIED"
                candidate["evidence_quote"] = evidence
                verified_candidates.append(candidate)
            elif verdict in {"CONTRADICTION", "CONFLICT"}:
                record["status"] = BLOCKED
                record["reasons"].append(
                    "SEMANTIC_CONTRADICTION:" + candidate["item_id"])
                overall_blocked = True
            else:
                if record["status"] != BLOCKED:
                    record["status"] = NEEDS_REVIEW
                record["reasons"].append(
                    "AI_ONLY_FACT_NEEDS_REVIEW:" + candidate["item_id"])
                overall_review = True

        if record["status"] == PASS:
            for candidate in verified_candidates:
                field = candidate["field"]
                current = verified_field_values.get(field)
                if field in _TEXT_FIELDS:
                    verified_field_values[field] = candidate["fact"]
                else:
                    current = list(current or [])
                    if candidate["fact"] not in current:
                        current.append(candidate["fact"])
                    verified_field_values[field] = current
                record.setdefault("verified_ai_candidates", []).append(
                    candidate)
            verified_requirements.append(
                _make_verified_requirement(base, verified_field_values))
        elif (allow_base_fallback
              and record["status"] != PASS
              and _fallback_eligible(record, base, enhanced)):
            # The Clarified requirement (Base + validated human supplements) is
            # still the formal source of truth. Discard the whole non-compliant
            # Enhanced candidate for this requirement and return the Clarified
            # working copy for the Generator. Never mix fields from the two.
            base_values = {}
            for field in _ALL_FIELDS:
                if field in _TEXT_FIELDS:
                    base_values[field] = _value(base, field, "")
                else:
                    base_values[field] = list(
                        _as_list(_value(base, field, [])))
            fallback = _make_verified_requirement(base, base_values)
            record["fallback_to_base"] = True
            record["fallback_to_clarified"] = True
            record["fallback_reason"] = "ENHANCEMENT_QUARANTINED"
            record["fallback_fields"] = sorted({
                str(item.get("field")) for item in record["ai_only_candidates"]
                if item.get("field")})
            record["verified_fields"] = base_values
            verified_requirements.append(fallback)
        record["verified_fields"] = verified_field_values
        records.append(record)

    _hard_blocked = any(
        item.get("status") == BLOCKED
        and not item.get("fallback_to_clarified")
        for item in records)
    _any_fallback = any(
        item.get("fallback_to_clarified") for item in records)
    _any_unreviewed = any(
        item.get("status") == NEEDS_REVIEW
        and not item.get("fallback_to_clarified")
        for item in records)
    if _hard_blocked or not records:
        overall = BLOCKED
    elif _any_unreviewed:
        overall = NEEDS_REVIEW
    elif _any_fallback:
        overall = FALLBACK
    else:
        overall = PASS
    report = {
        "schema_version": GUARD_VERSION,
        "overall_status": overall,
        "blocking": overall == BLOCKED,
        "fallback_to_clarified": overall == FALLBACK,
        "requires_review": overall == NEEDS_REVIEW,
        "records": records,
        "verified_requirement_ids": [
            str(_value(item, "requirement_id", "") or "")
            for item in verified_requirements],
        "ac_identity": ac_report,
        "source_versions": dict(source_versions or {}),
        "document_sha256": (
            hashlib.sha256(str(document_text or "").encode("utf-8")).hexdigest()
            if document_text else ""),
        "base_requirements_sha256": requirement_set_digest(base_requirements),
        "enhanced_requirements_sha256": requirement_set_digest(
            enhanced_requirements),
        "approved_clarification_count": sum(
            len(_clarifications_for(approved_clarifications, rid))
            for rid in set(base_by_id) | set(enhanced_by_id)),
        "global_reasons": ([] if ac_report.get("overall_status") == AC_ALIGNED
                           else ["AC_IDENTITY_" + str(
                               ac_report.get("overall_status"))]),
        "rules": (
            "AI-only facts are quarantined; only Base/approved facts and "
            "source-evidenced AI facts are returned in verified_requirements."),
    }
    report["verified_requirements"] = (
        verified_requirements
        if overall == PASS or (allow_base_fallback
                               and overall in (NEEDS_REVIEW, FALLBACK))
        else [])
    report["verified_requirements_sha256"] = (
        requirement_set_digest(verified_requirements)
        if overall == PASS or (allow_base_fallback
                               and overall in (NEEDS_REVIEW, FALLBACK))
        else "")
    report["fallback_requirement_ids"] = [
        str(item.get("requirement_id") or "")
        for item in records
        if item.get("fallback_to_clarified") or item.get("fallback_to_base")]
    return report


def assert_enhancement_integrity(
        report: dict, *, allow_review_fallback: bool = False) -> None:
    if not isinstance(report, dict):
        raise RuntimeError("ENHANCEMENT_INTEGRITY_BLOCKED: invalid report")
    if (report.get("overall_status") in (NEEDS_REVIEW, FALLBACK)
            and allow_review_fallback):
        records = [
            item for item in report.get("records") or []
            if isinstance(item, dict)]
        covered = {
            str(_value(item, "requirement_id", "") or "")
            for item in report.get("verified_requirements") or []}
        if (records
                and all(item.get("fallback_to_clarified") is True
                        or item.get("fallback_to_base") is True
                        or item.get("status") == PASS for item in records)
                and all(str(item.get("requirement_id") or "") in covered
                        for item in records)):
            return
    if report.get("overall_status") != PASS:
        details = "; ".join(
            f"{item.get('requirement_id')}:"
            f"{item.get('status')}:{','.join(item.get('reasons') or [])}"
            for item in report.get("records") or []
            if item.get("status") != PASS)
        raise RuntimeError(
            "Enhancement Integrity Guard 未通过（"
            + str(report.get("overall_status")) + "）："
            + (details or "no verified requirement"))
