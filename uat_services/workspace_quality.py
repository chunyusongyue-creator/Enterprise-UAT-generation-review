"""Current-workspace quality overlay.

The original pipeline artifacts remain untouched.  This module uses the current
workspace rows plus the case metadata sidecar and existing AC claims to report
effective audit samples and coverage without re-running any model or scoring.
"""
from __future__ import annotations

import re

from . import case_meta, case_store, paths


def _rows(run_id: str) -> list[dict]:
    from src.uat_chat import memory
    folder = paths.run_folder(run_id)
    if folder is None:
        return []
    try:
        rows = memory.load_case_workspace(folder)
        if (folder / "uat_chat" / "case_workspace.json").is_file() and isinstance(rows, list):
            return case_store.ensure_review_fields(rows)
        if isinstance(rows, list) and rows:
            return case_store.ensure_review_fields(rows)
    except Exception:  # noqa: BLE001
        pass
    final = case_store.final_excel(run_id)
    if final is None:
        return []
    _, rows = case_store.read_workbook(final)
    return case_store.ensure_review_fields(rows)


def _ac_claims(run_id: str) -> dict:
    folder = paths.run_folder(run_id)
    if folder is None:
        return {}
    payload = paths.read_json(folder / "bank_v1" / "ac_ref.json", {}) or {}
    return payload.get("cases") if isinstance(payload.get("cases"), dict) else {}


def _expand_refs(value: str) -> set[str]:
    """Expand a combined ac_ref cell into unique atomic AC references."""
    text = str(value or "")
    parts = re.split(r"[、,，;；/|]+", text)
    refs: set[str] = set()
    for part in parts:
        token = part.strip()
        if not token:
            continue
        number = re.search(r"(?:原文第|第|source\s+item\s*)?\s*(\d+)\s*条?$",
                           token, re.I)
        if number:
            refs.add("AC-%s" % number.group(1))
            continue
        for match in re.findall(r"(?:AC[-_ ]?\d+|[A-Z]{2,}[-_]\d+)", token, re.I):
            refs.add(match.upper().replace(" ", "-"))
    return refs


def _normalise_status(value: str) -> str:
    text = str(value or "").strip().lower()
    if "confirmed" in text or "已确认" in text or "通过" in text and "未" not in text:
        return "confirmed"
    if "rejected" in text or "已否决" in text or "否决" in text:
        return "rejected"
    return "pending"


def build(run_id: str) -> dict:
    rows = _rows(run_id)
    columns = case_store.review_columns(rows)
    meta = case_meta.ensure(run_id, rows, persist=False)
    entries = meta.get("cases") or {}
    claims = _ac_claims(run_id)
    status_counts = {"Verified": 0, "Not Re-reviewed": 0, "Unreviewed": 0, "Stale": 0}
    human = {"confirmed": 0, "rejected": 0, "pending": 0}
    sources = {"AI Generated": 0, "AI Added": 0, "Human Added": 0,
               "AI Modified": 0, "AI Regenerated": 0, "Human Modified": 0}
    valid = passed = 0
    actual_refs = set()
    verified_refs = set()
    for row in rows:
        case_id = str(row.get(columns.get("case_id") or "") or "").strip().upper()
        if not case_id:
            continue
        entry = entries.get(case_id) or {}
        status = str(entry.get("ai_review_status") or "Unreviewed")
        status_counts[status] = status_counts.get(status, 0) + 1
        result = str(entry.get("ai_review_result") or "")
        is_valid = status == "Verified"
        if is_valid:
            valid += 1
            if result in ("LOCAL_REVIEW_PASSED", "ORIGINAL_PIPELINE_PASS", "PASS"):
                passed += 1
        human_status = _normalise_status(entry.get("human_review_status")
                                          or row.get(columns.get("review_status") or "", ""))
        human[human_status] += 1
        origin = str(entry.get("original_origin")
                     or ("Human Added" if case_id.startswith("MANUAL-TC-") else "AI Generated"))
        sources[origin] = sources.get(origin, 0) + 1
        for tag, count in (entry.get("provenance_counts") or {}).items():
            if tag in sources:
                sources[tag] = max(sources.get(tag, 0), int(count or 0))
        claim = claims.get(case_id) or {}
        refs = _expand_refs(str((claim or {}).get("ac_ref") or ""))
        if refs:
            actual_refs.update(refs)
            if is_valid and result in ("LOCAL_REVIEW_PASSED", "ORIGINAL_PIPELINE_PASS", "PASS"):
                verified_refs.update(refs)
    total = len([row for row in rows if str(row.get(columns.get("case_id") or "") or "").strip()])
    total_ac = None
    folder = paths.run_folder(run_id)
    coverage = paths.read_json(folder / "bank_v1" / "final_ac_coverage.json", {}) if folder else {}
    if isinstance(coverage, dict):
        total_ac = coverage.get("total_formal_acs")
    return {
        "run_id": run_id,
        "scope": "CURRENT_WORKSPACE",
        "source": "case_workspace",
        "case_count": total,
        "deleted_cases": len(meta.get("deleted") or {}),
        "ai_review": {
            "valid_samples": valid,
            "pass_samples": passed,
            "pass_rate": (round(100.0 * passed / valid, 1) if valid else None),
            "coverage": (round(100.0 * valid / total, 1) if total else None),
            "status_counts": status_counts,
        },
        "human_review": human,
        "sources": sources,
        "ac": {
            "original_total": total_ac,
            "actual_reference_count": len(actual_refs),
            "verified_count": len(verified_refs),
            "actual_references": sorted(actual_refs)[:200],
            "verified_references": sorted(verified_refs)[:200],
        },
        "original_quality_unchanged": True,
        "final_gate_scope": "ORIGINAL_GENERATION_ONLY",
        "note": ("Current workspace counts only current rows and effective audit records. "
                 "They do not rewrite original generation quality or the original Final Gate."),
    }
