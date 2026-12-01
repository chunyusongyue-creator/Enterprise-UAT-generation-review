# -*- coding: utf-8 -*-
"""Production candidate validation helper used by ai_main's early escalation."""
from __future__ import annotations

from bank_uat.integration import bank_v1_case_records
from bank_uat.validation import validate_cases


def bind_formal_case_evidence(records, requirements):
    """Bind a formal Base AC quote only when the case content contains it."""
    reqs = requirements.get("requirements") if isinstance(
        requirements, dict) else requirements
    by_id = {}
    for requirement in reqs or []:
        if isinstance(requirement, dict):
            rid = str(requirement.get("requirement_id") or "")
            acs = requirement.get("acceptance_criteria") or []
        else:
            rid = str(getattr(requirement, "requirement_id", "") or "")
            acs = getattr(requirement, "acceptance_criteria", []) or []
        by_id[rid] = acs
    for record in records or []:
        if not isinstance(record, dict):
            continue
        rid = str(record.get("requirement_id") or "")
        acs = by_id.get(rid) or []
        ref = str(record.get("ac_ref") or "").strip()
        import re
        match = re.search(r"第\s*(\d+)\s*条", ref)
        if not match:
            continue
        index = int(match.group(1)) - 1
        if not (0 <= index < len(acs)):
            continue
        ac = acs[index]
        ac_text = str(ac.get("text") or ac.get("description") or ""
                      if isinstance(ac, dict) else ac or "")
        if ac_text.strip() and ac_text.strip() in str(
                record.get("expected_result") or ""):
            record["evidence_quote"] = ac_text.strip()
            record["evidence_stage"] = "DETERMINISTIC_CASE_CONTENT_MATCH"
            record["acceptance_criterion_id"] = f"{rid}|AC|{index + 1}"
    return records


def validate_candidate_with_evidence(candidate, requirements):
    """Production callback: bind current-version evidence, then validate."""
    records = bank_v1_case_records([candidate])
    bind_formal_case_evidence(records, requirements)
    snapshots = []
    for requirement in requirements or []:
        if isinstance(requirement, dict):
            snap = dict(requirement)
            snap["source_text"] = "\n".join([
                str(snap.get("description") or ""),
                *[str(ac) for ac in (
                    snap.get("acceptance_criteria") or [])],
            ]).strip()
        else:
            snap = {
                "requirement_id": str(getattr(
                    requirement, "requirement_id", "") or ""),
                "description": str(getattr(
                    requirement, "description", "") or ""),
                "acceptance_criteria": list(getattr(
                    requirement, "acceptance_criteria", []) or []),
            }
            snap["source_text"] = "\n".join([
                snap["description"], *map(str, snap["acceptance_criteria"])
            ]).strip()
        snapshots.append(snap)
    report = validate_cases(snapshots, records)
    counts = report.get("counts") or {}
    return {
        "passed": (
            int(counts.get("FAIL") or 0) == 0
            and int(counts.get("NEEDS_EVIDENCE") or 0) == 0
            and int(counts.get("PASS") or 0) > 0),
        "counts": counts,
        "source": "validate_cases",
        "case_results": report.get("case_results") or [],
    }
