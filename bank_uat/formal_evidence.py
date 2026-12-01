# -*- coding: utf-8 -*-
"""Read-only formal evidence registry for Gate 2.

Only Base requirements and explicitly approved Clarifications are authoritative.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

SCHEMA_VERSION = "BANK_V1_FORMAL_EVIDENCE_REGISTRY_V1"


def _norm(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        return None


def build_formal_evidence_registry(run_dir, run_id: str) -> dict:
    run_dir = Path(run_dir)
    base = _load_json(run_dir / "Requirements_Base.json") or {}
    clarified = _load_json(
        run_dir / "Requirements_With_Clarifications.json") or {}
    approved = (
        _load_json(run_dir / "bank_v1" / "approved_clarifications.json")
        or _load_json(
            run_dir / "enhancement_integrity"
            / "approved_clarifications.json")
        or {})
    applied = _load_json(
        run_dir / "bank_v1" / "clarifications_applied.json") or {}
    base_by_id = {
        str(item.get("requirement_id") or ""): item
        for item in (base.get("requirements") or [])
        if isinstance(item, dict)}
    clar_by_id = {
        str(item.get("requirement_id") or ""): item
        for item in (clarified.get("requirements") or [])
        if isinstance(item, dict)}
    entries = {}
    for rid, item in base_by_id.items():
        description = _norm(item.get("description"))
        if description:
            ref = f"BASE|{rid}|DESCRIPTION"
            entries[ref] = {
                "ref": ref,
                "run_id": str(run_id),
                "requirement_id": rid,
                "source_type": "BASE",
                "field": "description",
                "text": description,
                "content_sha256": _hash(description),
                "approved": True,
                "source_artifact": "Requirements_Base.json",
                "ac_identity": "",
            }
        for index, text in enumerate(
                item.get("acceptance_criteria") or [], start=1):
            normalized = _norm(text)
            if not normalized:
                continue
            ref = f"BASE|{rid}|AC|{index}"
            entries[ref] = {
                "ref": ref,
                "run_id": str(run_id),
                "requirement_id": rid,
                "source_type": "BASE",
                "field": "acceptance_criteria",
                "original_ac_index": index,
                "text": normalized,
                "content_sha256": _hash(normalized),
                "approved": True,
                "source_artifact": "Requirements_Base.json",
                "ac_identity": {"index": index, "source": "BASE"},
            }
    # Real V2 approval record first; the legacy pending gap list is never
    # evidence unless the user actually confirmed it.
    clarification_rows = []
    for rid, rows in (applied.get("by_requirement") or {}).items():
        for row in rows or []:
            if not isinstance(row, dict) or row.get("approved") is not True:
                continue
            validation = row.get("validation") or {}
            if str(validation.get("status") or "").upper() != "ANSWERED_VALID":
                continue
            clarification_rows.append({
                "requirement_id": str(rid),
                "question_id": str(row.get("question_id") or ""),
                "answer": row.get("answer"),
                "formal_ac_id": str(row.get("formal_ac_id")
                                    or row.get("target_formal_ac_id") or ""),
                "source_artifact": "clarifications_applied.json",
            })
    if not clarification_rows:
        for item in (approved.get("items") or []):
            if not isinstance(item, dict):
                continue
            if item.get("confirmed") is not True:
                continue
            if str(item.get("status") or "").upper() not in {
                    "ANSWERED", "CONFIRMED", "APPROVED"}:
                continue
            clarification_rows.append({
                "requirement_id": str(item.get("requirement_id") or ""),
                "question_id": str(item.get("question_id") or ""),
                "answer": item.get("answer"),
                "formal_ac_id": str(item.get("formal_ac_id") or ""),
                "source_artifact": "approved_clarifications.json",
            })
    for row in clarification_rows:
        answer = _norm(row.get("answer"))
        rid = str(row.get("requirement_id") or "")
        qid = str(row.get("question_id") or "")
        if not answer or not rid or not qid:
            continue
        ref = f"CLAR|{rid}|{qid}"
        entries[ref] = {
            "ref": ref,
            "run_id": str(run_id),
            "requirement_id": rid,
            "source_type": "APPROVED_CLARIFICATION",
            "field": "clarification",
            "question_id": qid,
            "formal_ac_id": str(row.get("formal_ac_id") or ""),
            "text": answer,
            "content_sha256": _hash(answer),
            "approved": True,
            "source_artifact": str(row.get("source_artifact")
                                   or "clarifications_applied.json"),
            "ac_identity": (
                {"formal_ac_id": str(row.get("formal_ac_id")),
                 "source": "APPROVED_CLARIFICATION"}
                if row.get("formal_ac_id") else ""),
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": str(run_id),
        "entries": entries,
        "base_requirement_ids": sorted(base_by_id),
        "clarified_requirement_ids": sorted(clar_by_id),
    }


def verify_formal_evidence_refs(
    refs,
    *,
    registry: dict,
    run_id: str,
    requirement_id: str,
    issue_id: str = "",
    proposed_fields=None,
) -> dict:
    """Verify exact canonical refs; no fuzzy/LLM assertion is accepted."""
    entries = (registry or {}).get("entries") or {}
    proposed_fields = set(proposed_fields or [])
    verified = []
    rejected = []
    for ref in refs or []:
        if not isinstance(ref, dict):
            rejected.append({"ref": ref, "reason": "REF_NOT_STRUCTURED"})
            continue
        ref_id = str(ref.get("ref") or ref.get("evidence_id") or "")
        entry = entries.get(ref_id)
        if entry is None:
            rejected.append({"ref": ref_id, "reason": "REF_NOT_FOUND"})
            continue
        if str(registry.get("run_id") or "") != str(run_id):
            rejected.append({"ref": ref_id, "reason": "RUN_MISMATCH"})
            continue
        if str(entry.get("requirement_id") or "") != str(requirement_id):
            rejected.append({"ref": ref_id,
                             "reason": "REQUIREMENT_MISMATCH"})
            continue
        if entry.get("approved") is not True:
            rejected.append({"ref": ref_id, "reason": "NOT_APPROVED"})
            continue
        if str(ref.get("content_sha256") or "") and (
                str(ref["content_sha256"])
                != str(entry.get("content_sha256") or "")):
            rejected.append({"ref": ref_id, "reason": "CONTENT_MISMATCH"})
            continue
        if str(ref.get("text") or "") and _norm(ref["text"]) != (
                entry.get("text") or ""):
            rejected.append({"ref": ref_id, "reason": "CONTENT_MISMATCH"})
            continue
        field = str(entry.get("field") or "")
        if proposed_fields and field not in proposed_fields:
            rejected.append({"ref": ref_id,
                             "reason": "FIELD_NOT_RELATED"})
            continue
        if ref.get("issue_id") and str(ref["issue_id"]) != str(issue_id):
            rejected.append({"ref": ref_id,
                             "reason": "ISSUE_MISMATCH"})
            continue
        verified.append(dict(entry, source=entry.get("source_type")))
    return {
        "valid": bool(verified) and not rejected,
        "verified_refs": verified,
        "rejected_refs": rejected,
        "status": (
            "VERIFIED_FORMAL_EVIDENCE" if verified and not rejected
            else "INSUFFICIENT_VERIFIABLE_EVIDENCE"),
    }


def refs_from_tool_trace(tool_trace, *, registry: dict, run_id: str,
                         requirement_id: str, issue_id: str = ""):
    """Extract exact Base/Clarification ranges from read_requirement.

    Full source_text is not required; an exact normalized entry text contained
    in the observation is a deterministic locator.  No fuzzy similarity and no
    model-authored source label is accepted.
    """
    entries = (registry or {}).get("entries") or {}
    refs = []
    for item in tool_trace or []:
        if not isinstance(item, dict) or item.get("tool") != "read_requirement":
            continue
        observation = item.get("observation") or {}
        if not isinstance(observation, dict) or observation.get("error"):
            continue
        rid = str(observation.get("requirement_id") or "")
        if rid != requirement_id:
            continue
        source = _norm(observation.get("source_text"))
        if not source:
            continue
        candidates = []
        for entry in entries.values():
            if str(entry.get("requirement_id") or "") != rid:
                continue
            text = _norm(entry.get("text"))
            if not text:
                continue
            if text in source or source in text:
                candidates.append(entry)
        if not candidates:
            continue
        entry = max(candidates, key=lambda item: len(
            _norm(item.get("text"))))
        refs.append({
            "ref": entry.get("ref"),
            "run_id": run_id,
            "requirement_id": rid,
            "issue_id": issue_id,
            "source_type": entry.get("source_type"),
            "content_sha256": entry.get("content_sha256"),
        })
    return refs

GENERATOR_AC_CLAIMS_SCHEMA = "BANK_V1_GENERATOR_AC_CLAIMS_V1"


def _ac_text(value) -> str:
    if isinstance(value, dict):
        return str(value.get("text") or value.get("description")
                   or value.get("criterion") or "").strip()
    return str(value or "").strip()


def _ac_indices(ac_ref: str) -> list[int]:
    ref = str(ac_ref or "").strip()
    if not ref:
        return []
    values = [int(item) for item in re.findall(r"\d{1,4}", ref)]
    result = []
    for value in values:
        if value not in result:
            result.append(value)
    return result


def build_generator_ac_claims(run_id: str, requirements, test_cases) -> dict:
    """Build GENERATOR_DECLARED AC claims from the same Generator output.

    This function only establishes source identity.  It never marks an AC as
    semantically verified and never changes a Validator verdict.
    """
    from .semantic_cache import case_content_sha256, normalized_case_sha256
    req_map = {}
    for index, requirement in enumerate(requirements or []):
        rid = str(
            requirement.get("requirement_id")
            if isinstance(requirement, dict)
            else getattr(requirement, "requirement_id", "")
        ) or ""
        if not rid:
            continue
        criteria = getattr(requirement, "acceptance_criteria", None)
        if criteria is None and isinstance(requirement, dict):
            criteria = requirement.get("acceptance_criteria")
        criteria = list(criteria or [])
        req_map[rid] = (index, criteria)
    records = []
    for case in test_cases or []:
        def _cv(name):
            if isinstance(case, dict):
                return case.get(name)
            return getattr(case, name, "")
        cid = str(_cv("test_case_id") or "")
        rid = str(_cv("requirement_id") or "")
        ref = str(_cv("ac_ref") or "").strip()
        reason = str(_cv("ac_reason") or "").strip()
        req_index, criteria = req_map.get(rid, (None, []))
        indices = _ac_indices(ref)
        claims = []
        for ac_index in indices:
            valid = 1 <= ac_index <= len(criteria)
            text = _ac_text(criteria[ac_index - 1]) if valid else ""
            claims.append({
                "ac_id": f"{rid}::AC:{ac_index}",
                "requirement_id": rid,
                "run_id": run_id,
                "source_order": ac_index,
                "source_path": (
                    f"requirements[{req_index}]."
                    f"acceptance_criteria[{ac_index - 1}]"),
                "source_text": text,
                "source_digest": _hash(rid + "|" + str(ac_index) + "|" + text),
                "explicit_ac_id": None,
                "declared_target": reason,
                "declared_stage": "GENERATOR_SAME_CALL_BEFORE_REVIEWER",
                "provenance": "GENERATOR_DECLARED",
                "validation_status": (
                    "SOURCE_IDENTITY_VERIFIED" if valid
                    else "INVALID_AC_REFERENCE"),
                "semantic_status": "PENDING_INDEPENDENT_REVIEW",
                "invalid_claim_reason": (
                    "" if valid else "AC_REFERENCE_NOT_FOUND_IN_REQUIREMENT"),
            })
        if not indices:
            claims.append({
                "ac_id": "",
                "requirement_id": rid,
                "run_id": run_id,
                "source_order": None,
                "source_path": "",
                "source_text": "",
                "source_digest": "",
                "declared_target": reason,
                "declared_stage": "GENERATOR_SAME_CALL_BEFORE_REVIEWER",
                "provenance": "GENERATOR_DECLARED",
                "validation_status": "GENERATOR_AC_MISSING",
                "semantic_status": "PENDING_INDEPENDENT_REVIEW",
                "invalid_claim_reason": "GENERATOR_AC_MISSING",
            })
        records.append({
            "case_id": cid,
            "requirement_id": rid,
            "case_content_sha256": case_content_sha256(
                case if isinstance(case, dict) else case.__dict__),
            "normalized_case_sha256": normalized_case_sha256(
                case if isinstance(case, dict) else case.__dict__),
            "declared_ac_ref": ref,
            "declared_ac_reason": reason,
            "claims": claims,
        })
    return {
        "schema_version": GENERATOR_AC_CLAIMS_SCHEMA,
        "run_id": str(run_id or ""),
        "declared_stage": "GENERATOR_SAME_CALL_BEFORE_REVIEWER",
        "provenance": "GENERATOR_DECLARED",
        "claims_are_not_semantic_verification": True,
        "source_policy": "FORMAL_REQUIREMENT_AC_ONLY",
        "records": records,
    }

_GENERATOR_AC_STATUS_PRIORITY = (
    "MALFORMED", "CROSS_RUN", "CROSS_REQUIREMENT", "INVALID_PROVENANCE",
    "INVALID_REFERENCE", "STALE_SOURCE", "STALE_CASE", "MISSING", "VALID",
)


def _generator_ac_status(*values) -> str:
    values = [str(item) for item in values if item and str(item) != "VALID"]
    if not values:
        return "VALID"
    for status in _GENERATOR_AC_STATUS_PRIORITY:
        if status in values:
            return status
    return values[0]


def verify_generator_ac_claims(run_id, requirements, test_cases,
                               claims_payload) -> dict:
    """Independently verify Generator AC claims against current trusted inputs.

    This is source/case identity verification only.  It never grants semantic
    verification or Final Gate PASS.
    """
    from .semantic_cache import case_content_sha256, normalized_case_sha256
    if not isinstance(claims_payload, dict):
        return {"status": "MISSING", "run_id": str(run_id or ""),
                "records": [], "message": "LEGACY_NOT_RECORDED"}
    if str(claims_payload.get("schema_version") or "") !=             GENERATOR_AC_CLAIMS_SCHEMA:
        return {"status": "MALFORMED", "run_id": str(run_id or ""),
                "records": [], "message": "UNSUPPORTED_CLAIMS_SCHEMA"}
    if str(claims_payload.get("run_id") or "") != str(run_id or ""):
        return {"status": "CROSS_RUN", "run_id": str(run_id or ""),
                "records": [],
                "message": "CLAIMS_RUN_ID_MISMATCH",
                "claimed_run_id": str(claims_payload.get("run_id") or "")}
    if str(claims_payload.get("provenance") or "") != "GENERATOR_DECLARED":
        return {"status": "INVALID_PROVENANCE", "run_id": str(run_id or ""),
                "records": [], "message": "SIDECAR_PROVENANCE_NOT_GENERATOR"}

    req_map = {}
    for index, requirement in enumerate(requirements or []):
        rid = str(
            requirement.get("requirement_id")
            if isinstance(requirement, dict)
            else getattr(requirement, "requirement_id", "")
        ) or ""
        if not rid:
            continue
        criteria = (requirement.get("acceptance_criteria")
                    if isinstance(requirement, dict)
                    else getattr(requirement, "acceptance_criteria", None))
        req_map[rid] = (index, list(criteria or []))

    case_map = {}
    for case in test_cases or []:
        if isinstance(case, dict):
            cid = str(case.get("test_case_id") or case.get("case_id") or "")
        else:
            cid = str(getattr(case, "test_case_id", "") or "")
        if cid:
            case_map[cid] = case

    records_out = []
    seen_case_ids = set()
    overall = "VALID"
    raw_records = claims_payload.get("records")
    if not isinstance(raw_records, list):
        return {"status": "MALFORMED", "run_id": str(run_id or ""),
                "records": [], "message": "RECORDS_NOT_A_LIST"}
    if not raw_records:
        return {"status": "MISSING", "run_id": str(run_id or ""),
                "records": [], "message": "NO_GENERATOR_AC_RECORDS"}
    for record in raw_records:
        if not isinstance(record, dict):
            records_out.append({"case_id": "", "status": "MALFORMED"})
            overall = _generator_ac_status(overall, "MALFORMED")
            continue
        case_id = str(record.get("case_id") or "")
        if not case_id or case_id in seen_case_ids:
            records_out.append({"case_id": case_id, "status": "MALFORMED",
                                "reason": "DUPLICATE_OR_MISSING_CASE_ID"})
            overall = _generator_ac_status(overall, "MALFORMED")
            continue
        seen_case_ids.add(case_id)
        rid = str(record.get("requirement_id") or "")
        case = case_map.get(case_id)
        if case is None:
            records_out.append({"case_id": case_id, "status": "STALE_CASE",
                                "reason": "CASE_NOT_FOUND"})
            overall = _generator_ac_status(overall, "STALE_CASE")
            continue
        case_dict = case if isinstance(case, dict) else case.__dict__
        case_rid = str(case_dict.get("requirement_id") or "")
        current_ac_ref = str(case_dict.get("ac_ref") or "").strip()
        declared_ac_ref = str(record.get("declared_ac_ref") or "").strip()
        current_raw = case_content_sha256(case_dict)
        current_norm = normalized_case_sha256(case_dict)
        stored_norm = str(record.get("normalized_case_sha256") or "")
        stored_raw = str(record.get("case_content_sha256") or "")
        case_status = "VALID"
        if case_rid != rid:
            case_status = "CROSS_REQUIREMENT"
        elif current_ac_ref != declared_ac_ref:
            case_status = "STALE_CASE"
        elif stored_norm:
            # acceptance_criterion_id can be attached by the later evidence
            # audit after the Generator sidecar was written.  It is not a
            # Generator field; compare a copy without it as a compatibility
            # path.  Any genuine business change still fails both hashes.
            _without_posthoc = dict(case_dict)
            _without_posthoc.pop("acceptance_criterion_id", None)
            _alternate_norm = normalized_case_sha256(_without_posthoc)
            if current_norm != stored_norm and _alternate_norm != stored_norm:
                case_status = "STALE_CASE"
        elif current_raw != stored_raw:
            case_status = "STALE_CASE"
        claims = record.get("claims")
        _seen_claim_ids = set()
        if isinstance(claims, list):
            for _claim in claims:
                _cid = (str(_claim.get("ac_id") or "")
                        if isinstance(_claim, dict) else "")
                if _cid and _cid in _seen_claim_ids:
                    case_status = _generator_ac_status(case_status, "MALFORMED")
                elif _cid:
                    _seen_claim_ids.add(_cid)
        if not isinstance(claims, list) or not claims:
            case_status = _generator_ac_status(case_status, "MISSING")
            claims = []
        claim_outputs = []
        for claim in claims:
            if not isinstance(claim, dict):
                claim_outputs.append({"status": "MALFORMED"})
                case_status = _generator_ac_status(case_status, "MALFORMED")
                continue
            _required = {
                "ac_id", "requirement_id", "source_order", "source_path",
                "source_text", "source_digest", "provenance",
                "declared_stage",
            }
            if not _required <= set(claim):
                claim_outputs.append({
                    "ac_id": str(claim.get("ac_id") or ""),
                    "status": "MALFORMED",
                    "semantic_status": "PENDING_INDEPENDENT_REVIEW",
                    "missing_fields": sorted(_required - set(claim)),
                })
                case_status = _generator_ac_status(case_status, "MALFORMED")
                continue
            claim_status = "VALID"
            if str(claim.get("provenance") or "") != "GENERATOR_DECLARED" or                     str(claim.get("declared_stage") or "") !=                     "GENERATOR_SAME_CALL_BEFORE_REVIEWER":
                claim_status = "INVALID_PROVENANCE"
            claim_rid = str(claim.get("requirement_id") or "")
            if claim_rid != rid:
                claim_status = _generator_ac_status(
                    claim_status, "CROSS_REQUIREMENT")
            order = claim.get("source_order")
            if not isinstance(order, int) or isinstance(order, bool):
                claim_status = _generator_ac_status(
                    claim_status, "INVALID_REFERENCE")
                order = None
            req_index, criteria = req_map.get(rid, (None, []))
            if order is None or not (1 <= order <= len(criteria)):
                claim_status = _generator_ac_status(
                    claim_status, "INVALID_REFERENCE")
                expected_text = ""
            else:
                expected_text = _ac_text(criteria[order - 1])
            expected_ac_id = f"{rid}::AC:{order}" if order else ""
            expected_path = (
                f"requirements[{req_index}].acceptance_criteria[{order - 1}]"
                if order else "")
            expected_digest = _hash(rid + "|" + str(order) + "|" + expected_text)
            if str(claim.get("ac_id") or "") != expected_ac_id:
                claim_status = _generator_ac_status(
                    claim_status, "INVALID_REFERENCE")
            if str(claim.get("source_path") or "") != expected_path:
                claim_status = _generator_ac_status(
                    claim_status, "INVALID_REFERENCE")
            if expected_text and str(claim.get("source_text") or "") != expected_text:
                claim_status = _generator_ac_status(
                    claim_status, "STALE_SOURCE")
            if expected_text and str(claim.get("source_digest") or "") != expected_digest:
                claim_status = _generator_ac_status(
                    claim_status, "STALE_SOURCE")
            if str(claim.get("validation_status") or "") == "GENERATOR_AC_MISSING":
                claim_status = _generator_ac_status(claim_status, "MISSING")
            claim_outputs.append({
                "ac_id": str(claim.get("ac_id") or ""),
                "status": claim_status,
                "requirement_id": claim_rid,
                "source_order": order,
                "semantic_status": "PENDING_INDEPENDENT_REVIEW",
            })
            case_status = _generator_ac_status(case_status, claim_status)
        records_out.append({
            "case_id": case_id,
            "requirement_id": rid,
            "status": case_status,
            "claimed_case_sha256": stored_norm or stored_raw,
            "current_case_sha256": current_norm,
            "current_ac_ref": current_ac_ref,
            "claims": claim_outputs,
        })
        overall = _generator_ac_status(overall, case_status)
    return {
        "status": overall,
        "run_id": str(run_id or ""),
        "records": records_out,
        "claims_are_not_semantic_verification": True,
    }

