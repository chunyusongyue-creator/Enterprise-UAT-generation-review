"""Deterministic post-generation checks for AI Chat drafts.

These checks are deliberately separate from the primary generation pipeline and
from the independent Reviewer.  They protect the current editable workspace:
test-type coverage, duplicate cases, and unsupported business limits.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

CONTENT_KEYS = ("scenario", "preconditions", "test_data", "test_steps",
                "expected_result", "test_type", "priority")
BOUNDARY_TYPES = {"boundary", "edge", "boundary value", "边界", "边界值"}
LIMIT_CLAIM = re.compile(
    r"(?:maximum|minimum|max(?:imum)?\s+(?:transfer|amount|limit)|"
    r"limit|must\s+not\s+exceed|no\s+more\s+than|at\s+least|"
    r"上限|下限|最高|最低|最多|最少|不得超过|不超过|至少|至多)", re.I)
AMOUNT_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?\s*(?:hkd|usd|cny|rmb|元|港币|美元|万|million|k)?", re.I)


def _text(value) -> str:
    if isinstance(value, (list, tuple)):
        return " ".join(str(item) for item in value)
    if isinstance(value, dict):
        return " ".join(f"{key} {value[key]}" for key in sorted(value, key=str))
    return str(value or "")


_ALIASES = {
    "requirement_id": ("requirement_id", "Requirement ID"),
    "scenario": ("scenario", "Scenario"),
    "preconditions": ("preconditions", "Preconditions"),
    "test_data": ("test_data", "Test Data"),
    "test_steps": ("test_steps", "steps", "Test Steps"),
    "expected_result": ("expected_result", "expected", "Expected Result"),
    "test_type": ("test_type", "Test Type"),
    "priority": ("priority", "Priority"),
}


def _canonical_case(value) -> dict:
    value = value if isinstance(value, dict) else {}
    result = {}
    for field, keys in _ALIASES.items():
        result[field] = ""
        for key in keys:
            if key in value:
                result[field] = value.get(key)
                break
    return result


def _norm(value) -> str:
    return re.sub(r"[\s\W_]+", "", _text(value).casefold())


def _tokens(value) -> set[str]:
    text = _text(value).casefold()
    return set(re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", text))


def _similarity(left: dict, right: dict) -> float:
    ltext = " ".join(_text(left.get(key)) for key in
                     ("scenario", "test_steps", "expected_result", "test_data"))
    rtext = " ".join(_text(right.get(key)) for key in
                     ("scenario", "test_steps", "expected_result", "test_data"))
    if not ltext.strip() or not rtext.strip():
        return 0.0
    return SequenceMatcher(None, ltext.casefold(), rtext.casefold()).ratio()


def _duplicate(left: dict, right: dict) -> tuple[bool, float, list[str]]:
    shared = [key for key in CONTENT_KEYS
              if _norm(left.get(key)) and _norm(left.get(key)) == _norm(right.get(key))]
    same_target = all(_norm(left.get(key)) == _norm(right.get(key))
                      for key in ("scenario", "expected_result", "test_steps"))
    exact = bool(_norm(left.get("scenario")) and _norm(left.get("expected_result"))
                 and same_target and _norm(left.get("test_data")) == _norm(right.get("test_data")))
    return exact, _similarity(left, right), shared


def _authority_text(context: dict) -> str:
    formal = context.get("formal_business") or {}
    base = formal.get("requirement_base") or {}
    pieces = [str(base.get("description") or "")]
    pieces.extend(str(item.get("source_text") or "")
                  for item in formal.get("formal_acs") or [])
    pieces.extend(str(item.get("answer") or "")
                  for item in context.get("approved_clarifications") or [])
    pieces.extend(str(item.get("text") or "")
                  for item in context.get("workspace_supplements") or [])
    return " ".join(pieces)


def assess_draft(*, case: dict, context: dict, case_id: str,
                 action: str = "edit") -> dict:
    case = _canonical_case(case)
    context = context if isinstance(context, dict) else {}
    is_add = str(action or "").strip().lower() == "add"
    blockers: list[dict] = []
    warnings: list[dict] = []
    target = _canonical_case(context.get("current_saved_case") or {})
    related = [_canonical_case(item) | {"case_id": item.get("case_id")}
               for item in context.get("related_cases_full") or []
               if isinstance(item, dict)
               and str(item.get("case_id") or "").upper() != str(case_id or "").upper()]

    # 1. Duplicate prevention, excluding the edited Case itself.
    duplicates = []
    for other in related:
        exact, score, shared = _duplicate(case, other)
        if exact:
            duplicates.append({
                "case_id": other.get("case_id"), "exact": True,
                "similarity": round(score, 4), "shared_fields": shared,
                "reason_code": "DUPLICATE_CASE",
            })
            blockers.append({
                "code": "DUPLICATE_CASE",
                "case_id": other.get("case_id"),
                "message": "The draft duplicates an existing Case in the current Workspace.",
                "message_zh": "草稿与当前工作区中的已有 Case 实质重复。",
                "evidence": {"duplicate_case_id": other.get("case_id"),
                             "shared_fields": shared},
            })
        elif score >= 0.92:
            warnings.append({
                "code": "SIMILAR_CASE_REVIEW",
                "case_id": other.get("case_id"),
                "similarity": round(score, 4),
                "message_zh": "草稿与已有 Case 高度相似，需人工确认是否重复。",
                "message": "The draft is highly similar to an existing Case; human review is required.",
            })

    # 2. Test type and necessary-objective protection.
    draft_type = str(case.get("test_type") or "").strip()
    boundary = any(token in _norm(draft_type) for token in
                   {"boundary", "edge", "边界", "边界值"})
    if boundary:
        body = " ".join(_text(case.get(key)) for key in
                        ("scenario", "test_data", "test_steps", "expected_result"))
        if not re.search(
                r"(?:boundary|edge|阈值|临界|最大|最小|超过|低于|at\s+least|at\s+most|"
                r"above|below|exceed|limit)", body, re.I):
            blockers.append({
                "code": "TEST_TYPE_CONTENT_MISMATCH",
                "message": "The draft only changes the type label and does not contain boundary content.",
                "message_zh": "草稿只改了类型标签，Scenario/Test Data/Steps/Expected Result 没有边界内容。",
                "evidence": {"test_type": draft_type},
            })
    if not is_add:
        original_type = str(target.get("test_type") or "").strip()
        if original_type and draft_type and _norm(original_type) != _norm(draft_type):
            covered = [other for other in related
                       if _norm(other.get("test_type")) == _norm(original_type)
                       and _norm(other.get("scenario")) and _norm(other.get("expected_result"))]
            if not covered:
                blockers.append({
                    "code": "TEST_TYPE_COVERAGE_LOSS",
                    "message": "Changing this Case would leave the Requirement without its original test type.",
                    "message_zh": "修改会移除该 Requirement 原有的测试类型覆盖。",
                    "evidence": {"original_test_type": original_type,
                                 "new_test_type": draft_type},
                })

    # 3. Business-limit claims require formal or workspace-confirmed authority.
    body = " ".join(_text(case.get(key)) for key in
                    ("scenario", "test_data", "test_steps", "expected_result"))
    authority = _authority_text(context)
    if LIMIT_CLAIM.search(body):
        draft_amounts = {match.group(0).strip() for match in AMOUNT_TOKEN.finditer(body)}
        authority_amounts = {match.group(0).strip() for match in AMOUNT_TOKEN.finditer(authority)}
        if not authority_amounts:
            blockers.append({
                "code": "BUSINESS_LIMIT_UNSUPPORTED",
                "message": "The draft asserts a business limit that is not defined in the Requirement, approved clarification or Workspace supplement.",
                "message_zh": "草稿声称的业务上限在 Requirement、批准澄清或 Workspace 补充事实中没有依据。",
                "evidence": {"draft_amounts": sorted(draft_amounts)},
            })
        elif draft_amounts and not (draft_amounts & authority_amounts):
            blockers.append({
                "code": "BUSINESS_LIMIT_CONFLICT",
                "message": "The draft amount conflicts with an existing authoritative business limit.",
                "message_zh": "草稿中的业务上限与现有权威业务边界冲突。",
                "evidence": {"draft_amounts": sorted(draft_amounts),
                             "authority_amounts": sorted(authority_amounts)},
            })
    return {
        "schema_version": "BANK_UAT_DRAFT_GOVERNANCE_V1",
        "status": "BLOCKED" if blockers else "WARN" if warnings else "PASS",
        "blocking": blockers,
        "warnings": warnings,
        "duplicates": duplicates,
        "checked_case_id": str(case_id or "").upper(),
        "checked_action": str(action or ""),
    }
