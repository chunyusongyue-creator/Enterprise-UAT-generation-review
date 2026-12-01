# -*- coding: utf-8 -*-
"""按 Case 累积的 Reviewer 语义结果（带内容指纹，FULL/DELTA 安全）。

设计边界：
* Reviewer 仍然是唯一语义来源；本模块不调用任何模型。
* FULL 建立基线；DELTA 只覆盖被重新审核的 Case。
* 内容指纹用于防止旧结论被复用到修改后的 Case。
* 删除的 Case 从活动集合移除，但保留历史轨迹。
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

SCHEMA_VERSION = "BANK_V1_SEMANTIC_CACHE_V1"

# 只把业务内容纳入指纹：勾选、审核状态等界面字段不参与，避免无谓失效。
_CASE_FIELDS = (
    "test_case_id", "requirement_id", "scenario", "preconditions",
    "test_data", "test_steps", "expected_result", "test_type", "priority",
    "ac_ref", "ac_reason", "acceptance_criterion_id",
)
_REQUIREMENT_FIELDS = (
    "requirement_id", "description", "acceptance_criteria", "business_rules",
    "exception_scenarios", "normal_scenarios",
)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _field(record: dict, names: tuple[str, ...]) -> str:
    for name in names:
        value = record.get(name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def case_content_sha256(case: dict) -> str:
    """固定字段顺序与序列化方式，内容相同则指纹相同。"""
    payload = {name: _field(case, (name,)) for name in _CASE_FIELDS}
    if not payload["test_case_id"]:
        payload["test_case_id"] = _field(case, ("case_id", "Test Case ID"))
    if not payload["requirement_id"]:
        payload["requirement_id"] = _field(case, ("Requirement ID",))
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _normalized_case_value(value: Any) -> Any:
    """Formatting-only normalization; never drops business words or numbers."""
    if isinstance(value, dict):
        return {str(key).strip(): _normalized_case_value(item)
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)):
        return [_normalized_case_value(item) for item in value]
    if isinstance(value, str):
        text = value.replace("\r\n", "\n").replace("\r", "\n")
        text = text.replace("\u200b", "").replace("\ufeff", "")
        text = re.sub(r"[ \t\f\v]+", " ", text)
        text = re.sub(r" *\n *", "\n", text)
        text = re.sub(r"\n{3,}", "\n\n", text)
        return text.strip()
    return value


def normalized_case_sha256(case: dict) -> str:
    """Current-case identity: whitespace/line-ending normalization only.

    Punctuation, numbers, negation, amounts, statuses and all business fields
    remain part of the hash.  This hash is safe for deciding whether a Reviewer
    verdict still belongs to the exact current case.
    """
    payload = {}
    aliases = {
        "test_case_id": ("Test Case ID", "case_id"),
        "requirement_id": ("Requirement ID",),
        "scenario": ("Scenario",),
        "preconditions": ("Preconditions",),
        "test_data": ("Test Data",),
        "test_steps": ("Test Steps",),
        "expected_result": ("Expected Result",),
        "test_type": ("Test Type",),
        "priority": ("Priority",),
        "ac_ref": ("ac_ref",),
        "ac_reason": ("ac_reason",),
        "acceptance_criterion_id": ("acceptance_criterion_id",),
    }
    for name in _CASE_FIELDS:
        raw = case.get(name)
        if raw is None:
            for alias in aliases.get(name, ()):
                raw = case.get(alias)
                if raw is not None:
                    break
        if name in ("preconditions", "test_steps"):
            if isinstance(raw, (list, tuple)):
                value = [str(item) for item in raw]
            else:
                value = str(raw or "").splitlines()
            # Excel renders list steps with "1. " prefixes; this is display
            # formatting, not a business change.
            value = [re.sub(r"^\s*\d+[.)]\s*", "", str(item))
                     for item in value]
        elif name == "test_data":
            if isinstance(raw, dict):
                value = raw
            else:
                try:
                    value = json.loads(str(raw)) if raw else {}
                except (TypeError, ValueError):
                    value = str(raw or "")
        else:
            value = "" if raw is None else str(raw)
        payload[name] = _normalized_case_value(value)
    if not payload["test_case_id"]:
        payload["test_case_id"] = _field(case, ("case_id", "Test Case ID"))
    if not payload["requirement_id"]:
        payload["requirement_id"] = _field(case, ("Requirement ID",))
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def requirement_source_sha256(requirement: dict) -> str:
    payload = {}
    for name in _REQUIREMENT_FIELDS:
        value = requirement.get(name)
        if isinstance(value, list):
            payload[name] = [_canonical(item) if isinstance(item, dict) else str(item)
                             for item in value]
        else:
            payload[name] = _field(requirement, (name,))
    return hashlib.sha256(_canonical(payload).encode("utf-8")).hexdigest()


def _new_store(run_id: str) -> dict:
    return {"schema_version": SCHEMA_VERSION, "run_id": str(run_id),
            "cases": {}, "history": []}


def _normalise_incoming(incoming: dict | None) -> dict:
    result = {}
    for case_id, entry in (incoming or {}).items():
        if not isinstance(entry, dict):
            continue
        cid = str(entry.get("test_case_id") or case_id or "").strip()
        if not cid:
            continue
        result[cid] = entry
    return result


def apply_review(store: dict | None, *, run_id: str, cases: list[dict],
                 requirements: dict[str, dict], incoming: dict | None,
                 review_round: int, review_mode: str) -> dict:
    """FULL 重建基线；DELTA 只更新被重审的 Case，其余保留（指纹一致时）。"""
    store = store if isinstance(store, dict) and store.get("schema_version") == SCHEMA_VERSION \
        else _new_store(run_id)
    if str(store.get("run_id") or "") != str(run_id):
        store = _new_store(run_id)
    mode = "delta" if str(review_mode).lower() == "delta" else "full"
    source_by_requirement = {rid: requirement_source_sha256(requirement)
                             for rid, requirement in (requirements or {}).items()}
    incoming_map = _normalise_incoming(incoming)
    active = store.setdefault("cases", {})
    history = store.setdefault("history", [])
    seen = set()
    updated = 0
    for case in cases or []:
        if not isinstance(case, dict):
            continue
        case_id = _field(case, ("test_case_id", "case_id", "Test Case ID"))
        requirement_id = _field(case, ("requirement_id", "Requirement ID"))
        if not case_id:
            continue
        seen.add(case_id)
        content_hash = case_content_sha256(case)
        normalized_content_hash = normalized_case_sha256(case)
        source_hash = source_by_requirement.get(requirement_id, "")
        entry = incoming_map.get(case_id)
        previous = active.get(case_id)
        if entry is not None:
            verdict = str(entry.get("semantic_alignment") or "UNCERTAIN").upper()
            record = {
                "run_id": str(run_id),
                "case_id": case_id,
                "requirement_id": requirement_id,
                "case_content_sha256": content_hash,
                "normalized_case_sha256": normalized_content_hash,
                "requirement_source_sha256": source_hash,
                "review_round": int(review_round),
                "review_mode": mode,
                "semantic_verdict": verdict,
                "per_ac_reasons": entry.get("ac_matches") or [],
                "evidence_references": entry.get("notes") or "",
                "status": "EVALUATED" if verdict in ("CONFORMS", "DEVIATES") else "UNCERTAIN",
            }
            active[case_id] = record
            history.append({"case_id": case_id, "round": int(review_round),
                            "mode": mode, "action": "UPDATED",
                            "from": (previous or {}).get("semantic_verdict", ""),
                            "to": verdict})
            updated += 1
            continue
        if previous is None:
            active[case_id] = {
                "run_id": str(run_id), "case_id": case_id,
                "requirement_id": requirement_id,
                "case_content_sha256": content_hash,
                "normalized_case_sha256": normalized_content_hash,
                "requirement_source_sha256": source_hash,
                "review_round": int(review_round), "review_mode": mode,
                "semantic_verdict": "NOT_EVALUATED", "per_ac_reasons": [],
                "evidence_references": "", "status": "NOT_EVALUATED",
            }
            history.append({"case_id": case_id, "round": int(review_round),
                            "mode": mode, "action": "NOT_EVALUATED_NEW_CASE"})
            continue
        # 未收到新语义：指纹一致才保留；否则判定旧结果失效。
        same_content = (
            previous.get("normalized_case_sha256") == normalized_content_hash
            if previous.get("normalized_case_sha256")
            else previous.get("case_content_sha256") == content_hash)
        same_source = previous.get("requirement_source_sha256") == source_hash
        if same_content and same_source:
            continue
        active[case_id] = {
            **previous,
            "case_content_sha256": content_hash,
            "normalized_case_sha256": normalized_content_hash,
            "requirement_source_sha256": source_hash,
            "review_round": int(review_round),
            "semantic_verdict": "NOT_EVALUATED",
            "per_ac_reasons": [],
            "status": "NOT_EVALUATED",
            "invalidated_reason": ("CASE_CONTENT_CHANGED" if not same_content
                                   else "REQUIREMENT_SOURCE_CHANGED"),
        }
        history.append({"case_id": case_id, "round": int(review_round),
                        "mode": mode, "action": "INVALIDATED",
                        "reason": active[case_id]["invalidated_reason"]})
    # 被删除的 Case：移出活动集合，历史轨迹保留。
    for case_id in list(active):
        if case_id not in seen:
            history.append({"case_id": case_id, "round": int(review_round),
                            "mode": mode, "action": "REMOVED"})
            active.pop(case_id, None)
    store["updated_at_round"] = int(review_round)
    store["updated_count"] = updated
    return store


def active_verdicts(store: dict | None) -> dict[str, dict]:
    """只返回当前有效（指纹已核对）的语义记录，供 Validator 使用。"""
    if not isinstance(store, dict) or store.get("schema_version") != SCHEMA_VERSION:
        return {}
    result = {}
    for case_id, record in (store.get("cases") or {}).items():
        if not isinstance(record, dict):
            continue
        if record.get("status") == "NOT_EVALUATED":
            continue
        result[case_id] = {
            "semantic_alignment": record.get("semantic_verdict"),
            "ac_matches": record.get("per_ac_reasons") or [],
            "notes": record.get("evidence_references") or "",
            "case_content_sha256": record.get("case_content_sha256"),
            "requirement_source_sha256": record.get("requirement_source_sha256"),
        }
    return result
