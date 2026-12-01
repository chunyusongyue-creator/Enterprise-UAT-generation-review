# -*- coding: utf-8 -*-
"""Deterministic Base/Enhanced AC identity checks.

BANK_V1 Planner/Validator use Base Requirements, while the Generator uses
Enhanced Requirements.  Enhanced ACs may be appended by AI, but they must never
silently inherit Base AC numbering/authority.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

ALIGNED = "AC_SOURCE_ALIGNED"
MISMATCH = "AC_SOURCE_MISMATCH"
UNVERIFIABLE = "AC_SOURCE_UNVERIFIABLE"


def _value(item: Any, key: str, default=None):
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _ac_texts(value: Any) -> list[str]:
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
        normalized = str(text or "").strip()
        if normalized:
            result.append(normalized)
    return result


def _requirement_id(item: Any) -> str:
    return str(_value(item, "requirement_id", "") or "").strip()


def _requirements_by_id(items: Any) -> tuple[dict[str, Any], list[str]]:
    if isinstance(items, dict):
        items = items.get("requirements") or []
    if not isinstance(items, (list, tuple)):
        return {}, ["REQUIREMENTS_NOT_LIST"]
    result = {}
    problems = []
    for index, item in enumerate(items):
        requirement_id = _requirement_id(item)
        if not requirement_id:
            problems.append(f"REQUIREMENT_ID_MISSING_AT_{index}")
            continue
        if requirement_id in result:
            problems.append(f"DUPLICATE_REQUIREMENT_ID:{requirement_id}")
            continue
        result[requirement_id] = item
    return result, problems


def _clarification_list(clarification_sources, requirement_id: str) -> list[dict]:
    if not isinstance(clarification_sources, dict):
        return []
    values = clarification_sources.get(requirement_id) or []
    if not isinstance(values, (list, tuple)):
        return []
    result = []
    for item in values:
        if not isinstance(item, dict):
            continue
        result.append({
            "question_id": str(item.get("question_id")
                               or item.get("id") or ""),
            "question": str(item.get("question") or ""),
            "answer": str(item.get("answer") or ""),
            "source": "APPROVED_CLARIFICATION",
            "approval_verified": True,
        })
    return result


_DISTINCTIVE = re.compile(r"\b[A-Z][A-Z0-9_]{3,}\b")


def _distinctive_tokens(text: str) -> set[str]:
    return set(_DISTINCTIVE.findall(str(text or "")))


def _clarification_grounded(extra_text, clarifications, base_text="") -> bool:
    """True when an appended AC reuses a distinctive business token that the
    approved clarification (or the Base requirement itself) already states."""
    tokens = _distinctive_tokens(extra_text)
    if not tokens:
        return False
    evidence = " ".join(
        str(item.get("answer") or "") for item in (clarifications or [])
        if isinstance(item, dict))
    evidence += " " + str(base_text or "")
    return any(token in evidence for token in tokens)


def check_requirement_ac_identity(
    base_requirements: Any,
    enhanced_requirements: Any,
    *,
    clarification_sources: dict | None = None,
) -> dict:
    """Compare AC count/order/text per Requirement without mutating inputs.

    Clarification answers are reported as approved source context only.  They do
    not make an Enhanced-only AC a Base AC.
    """
    base_by_id, base_problems = _requirements_by_id(base_requirements)
    enhanced_by_id, enhanced_problems = _requirements_by_id(
        enhanced_requirements)
    records = []
    for requirement_id in sorted(set(base_by_id) | set(enhanced_by_id)):
        base = base_by_id.get(requirement_id)
        enhanced = enhanced_by_id.get(requirement_id)
        base_texts = (_ac_texts(_value(base, "acceptance_criteria", []))
                      if base is not None else [])
        enhanced_texts = (_ac_texts(
            _value(enhanced, "acceptance_criteria", []))
            if enhanced is not None else [])
        clarifications = _clarification_list(
            clarification_sources, requirement_id)
        differences = []
        max_length = max(len(base_texts), len(enhanced_texts))
        for index in range(max_length):
            base_text = base_texts[index] if index < len(base_texts) else ""
            enhanced_text = (enhanced_texts[index]
                             if index < len(enhanced_texts) else "")
            if base_text and not enhanced_text:
                kind = "MISSING_IN_ENHANCED"
            elif enhanced_text and not base_text:
                kind = "EXTRA_IN_ENHANCED"
            elif base_text != enhanced_text:
                kind = "TEXT_MISMATCH"
            else:
                continue
            # Provenance is NOT inferred from business keywords. An appended AC
            # carries no explicit clarification-record identity here, so it
            # stays ENHANCED_AI_OUTPUT until a verifiable record link exists.
            grounded = False
            differences.append({
                "position_1_based": index + 1,
                "base_text": base_text,
                "enhanced_text": enhanced_text,
                "kind": kind,
                "new_ac_source": (
                    ("APPROVED_CLARIFICATION_EVIDENCED" if grounded
                     else "ENHANCED_AI_OUTPUT")
                    if kind == "EXTRA_IN_ENHANCED" else None),
                "clarification_evidenced": grounded,
            })
        reordered = bool(
            base and enhanced
            and len(base_texts) == len(enhanced_texts)
            and base_texts != enhanced_texts
            and Counter(base_texts) == Counter(enhanced_texts))
        if reordered:
            for difference in differences:
                difference["kind"] = "ORDER_MISMATCH"
        extra_indices = [
            difference["position_1_based"]
            for difference in differences
            if difference["kind"] == "EXTRA_IN_ENHANCED"]

        append_only = bool(differences) and all(
            difference["kind"] == "EXTRA_IN_ENHANCED"
            for difference in differences)
        append_evidenced = append_only and all(
            difference.get("clarification_evidenced")
            for difference in differences)

        reason = ""
        if base is None:
            status = UNVERIFIABLE
            reason = "BASE_REQUIREMENT_MISSING"
        elif not base_texts and not enhanced_texts:
            status = ALIGNED
        elif not base_texts:
            status = UNVERIFIABLE
            reason = "BASE_HAS_NO_AC_ENHANCED_HAS_AC"
        elif not enhanced_texts:
            status = MISMATCH
            reason = "ENHANCED_HAS_NO_AC_BASE_HAS_AC"
        elif base_texts == enhanced_texts:
            status = ALIGNED
        else:
            status = MISMATCH
            reason = ("AC_ORDER_MISMATCH" if reordered
                      else "AC_TEXT_OR_COUNT_MISMATCH")
        record = {
            "requirement_id": requirement_id,
            "status": status,
            "reason": reason,
            "base_ac_count": len(base_texts),
            "enhanced_ac_count": len(enhanced_texts),
            "base_ac_texts": base_texts,
            "enhanced_ac_texts": enhanced_texts,
            "base_prefix_preserved": (
                enhanced_texts[:len(base_texts)] == base_texts
                if base_texts else False),
            "reordered": reordered,
            "extra_enhanced_ac_indices": extra_indices,
            "differences": differences,
            "append_only": append_only,
            "append_evidence": (
                "APPROVED_CLARIFICATION_EVIDENCED" if append_evidenced
                else ("AI_ONLY" if append_only else "")),
            "blocking": bool(status != ALIGNED),
            "approved_clarification_count": len(clarifications),
            "approved_clarifications": clarifications,
            "enhanced_ac_authority": (
                "BASE_AC_ONLY" if status == ALIGNED
                else "NOT_BASE_AUTHORITATIVE"),
            "base_source": "Requirements_Base.json",
            "enhanced_source": "Requirements_Enhanced.json",
        }
        records.append(record)

    statuses = [item["status"] for item in records]
    if any(status == MISMATCH for status in statuses):
        overall = MISMATCH
    elif any(status == UNVERIFIABLE for status in statuses):
        overall = UNVERIFIABLE
    elif base_problems or enhanced_problems:
        overall = UNVERIFIABLE
    elif statuses:
        overall = ALIGNED
    else:
        overall = UNVERIFIABLE
    blocking_ids = [
        item["requirement_id"] for item in records
        if item["status"] != ALIGNED and item.get("blocking", True)]
    return {
        "schema_version": "BANK_V1_AC_SOURCE_IDENTITY_V1",
        "overall_status": overall,
        "blocking": bool(
            blocking_ids or base_problems or enhanced_problems),
        "blocking_requirement_ids": blocking_ids,
        "requirements": records,
        "base_problems": base_problems,
        "enhanced_problems": enhanced_problems,
        "notes": (
            "Enhanced-only ACs are reported as ENHANCED_AI_OUTPUT and never "
            "inherit Base AC authority. Approved clarifications are recorded "
            "as source context, not as automatic Base AC identity."),
    }


def build_formal_ac_identity(report_item: dict) -> list[dict]:
    """Return the original 1-based Base AC identity for a work view."""
    if not isinstance(report_item, dict):
        return []
    texts = report_item.get("base_ac_texts") or []
    return [
        {
            "index": position,
            "text": str(text),
            "source": "BASE",
            "evidence": str(text),
        }
        for position, text in enumerate(texts, start=1)
    ]


def assert_requirement_ac_identity(report: dict) -> None:
    if not isinstance(report, dict):
        raise RuntimeError("AC_SOURCE_UNVERIFIABLE: invalid report")
    if report.get("blocking") or report.get("overall_status") != ALIGNED:
        details = ", ".join(
            f"{item.get('requirement_id')}:{item.get('status')}"
            for item in report.get("requirements") or []
            if item.get("status") != ALIGNED)
        raise RuntimeError(
            "AC 来源身份不一致，已在 Generator/Validator 前阻断："
            + (details or str(report.get("overall_status"))))
