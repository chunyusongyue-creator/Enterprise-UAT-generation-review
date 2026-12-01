# -*- coding: utf-8 -*-
"""Case-level Repair History derived from existing Repair Checkpoint V3."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

SCHEMA_VERSION = "BANK_V1_CASE_REPAIR_HISTORY_V1"


def case_fingerprint(case) -> str:
    payload = {
        "test_case_id": str(getattr(case, "test_case_id", "") or ""),
        "requirement_id": str(getattr(case, "requirement_id", "") or ""),
        "scenario": str(getattr(case, "scenario", "") or ""),
        "preconditions": list(getattr(case, "preconditions", []) or []),
        "test_data": getattr(case, "test_data", {}) or {},
        "test_steps": list(getattr(case, "test_steps", []) or []),
        "expected_result": str(getattr(case, "expected_result", "") or ""),
        "ac_ref": str(getattr(case, "ac_ref", "") or ""),
    }
    return hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True,
        default=str).encode("utf-8")).hexdigest()


def _case_map(cases) -> dict:
    return {
        str(getattr(case, "test_case_id", "") or ""): case
        for case in (cases or [])}


def _issue_ids_for_case(review_result: dict, case_id: str) -> list[str]:
    result = []
    for issue in ((review_result or {}).get("issues") or []):
        if not isinstance(issue, dict):
            continue
        if str(issue.get("test_case_id") or "") != case_id:
            continue
        issue_id = str(issue.get("issue_id") or "")
        if not issue_id:
            issue_id = "REVIEWER-" + hashlib.sha256(json.dumps(
                issue, ensure_ascii=False, sort_keys=True,
                default=str).encode("utf-8")).hexdigest()[:12]
        result.append(issue_id)
    return result


def _load_review_observations(run_dir: Path) -> dict:
    path = run_dir / "repair_batches" / "repair_review_observations.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    return {
        (str(event.get("case_id") or ""),
         str(event.get("repair_round") or ""),
         str(event.get("reviewer_input_case_fingerprint") or "")): event
        for event in (payload.get("events") or [])
        if isinstance(event, dict)
    }


def _changed_fields(before, after) -> list[str]:
    if before is None or after is None:
        return []
    result = []
    for field in (
            "scenario", "preconditions", "test_data", "test_steps",
            "expected_result", "test_type", "priority", "ac_ref"):
        left = getattr(before, field, None)
        right = getattr(after, field, None)
        if json.dumps(left, ensure_ascii=False, sort_keys=True,
                      default=str) != json.dumps(
                          right, ensure_ascii=False, sort_keys=True,
                          default=str):
            result.append(field)
    return result


def _load_round_diffs(run_dir: Path) -> dict:
    path = run_dir / "repair_batches" / "repair_round_diffs.json"
    if not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {}
    if not isinstance(payload, dict):
        return {}
    result = {}
    for event in payload.get("events") or []:
        if not isinstance(event, dict):
            continue
        key = (
            str(event.get("case_id") or ""),
            str(event.get("repair_round") or ""),
            str(event.get("after_fingerprint") or ""))
        result[key] = event
    return result


def build_case_repair_history(
    run_dir,
    *,
    run_id: str,
    initial_cases,
    final_cases,
    review_result: dict,
) -> dict:
    """Read real Repair Checkpoint V3 success files; never infer from counts."""
    run_dir = Path(run_dir)
    initial = _case_map(initial_cases)
    final = _case_map(final_cases)
    observations = _load_review_observations(run_dir)
    round_diffs = _load_round_diffs(run_dir)
    history = []
    checkpoint_dir = run_dir / "repair_batches"
    files = sorted(checkpoint_dir.glob("*_success.json")) \
        if checkpoint_dir.is_dir() else []
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            continue
        batch_ids = [
            str(item or "").strip()
            for item in (payload.get("batch_ids") or [])]
        round_no = payload.get("round")
        for item in (payload.get("repaired_test_cases") or []):
            if not isinstance(item, dict):
                continue
            case_id = str(item.get("test_case_id") or "").strip()
            if not case_id or case_id not in batch_ids:
                continue
            original = initial.get(case_id)
            repaired = final.get(case_id)
            requirement_id = str(
                item.get("requirement_id")
                or getattr(original, "requirement_id", "")
                or getattr(repaired, "requirement_id", "")
                or "").strip()
            status = str(item.get("repair_status") or "").strip()
            repair_executed = bool(repaired is not None and status == "repaired")
            after_fp = (
                case_fingerprint(repaired) if repaired is not None else "")
            diff = round_diffs.get(
                (case_id, str(round_no or ""), after_fp))
            if diff is None:
                for _key, _value in round_diffs.items():
                    if (_key[0] == case_id
                            and _key[1] == str(round_no or "")):
                        diff = _value
                        break
            if diff is not None and original is not None and repaired is not None:
                before_fp = str(diff.get("before_fingerprint") or "")
                after_fp = str(diff.get("after_fingerprint") or after_fp)
                changed_fields = list(diff.get("changed_fields") or [])
                diff_verified = True
            else:
                before_fp = (
                    case_fingerprint(original)
                    if original is not None else "")
                changed_fields = []
                diff_verified = False
            observation_key = (case_id, str(round_no or ""), after_fp)
            observation = observations.get(observation_key)
            if observation is None:
                # Resolve the checkpoint round if the writer used a later round.
                for _key, _value in observations.items():
                    if (_key[0] == case_id
                            and _key[2] == after_fp
                            and str(_value.get("repair_checkpoint_file")
                                    or "") == path.name):
                        observation = _value
                        break
            reviewer_rechecked = bool(
                repair_executed and isinstance(observation, dict)
                and observation.get("reviewer_executed") is True
                and observation.get("reviewer_execution_status")
                == "COMPLETED"
                and str(observation.get(
                    "reviewer_input_case_fingerprint") or "") == after_fp)
            remaining = (
                list(observation.get("remaining_issue_ids") or [])
                if reviewer_rechecked else [])
            history.append({
                "schema_version": SCHEMA_VERSION,
                "run_id": str(run_id),
                "requirement_id": requirement_id,
                "case_id": case_id,
                "issue_id": "",
                "original_fingerprint": before_fp,
                "after_fingerprint": after_fp,
                "recommended_action": "rewrite",
                "action": (
                    "REWRITE" if status == "repaired" else "UNREPAIRABLE"),
                "repair_attempted": True,
                "repair_executed": repair_executed,
                "repair_result": (
                    "EXECUTED" if repair_executed
                    else "UNREPAIRABLE" if status == "unrepairable"
                    else "NOT_EXECUTED"),
                "reviewer_rechecked": reviewer_rechecked,
                "reviewer_result": (
                    "FAIL" if remaining else "PASS"
                    if reviewer_rechecked else "NOT_RECHECKED"),
                "remaining_issue_ids": remaining,
                "changed_fields": changed_fields,
                "change_record_verified": diff_verified,
                "targeted_case_fields": list(
                    (diff or {}).get("targeted_case_fields") or []),
                "previous_evidence_refs": list(
                    (diff or {}).get("formal_evidence_refs_targeted")
                    or []),
                "previous_repair_evidence_available": bool(
                    (diff or {}).get("formal_evidence_refs_targeted")),
                "ac_ref_status": str(
                    getattr(repaired or original, "ac_reference_status", "")
                    or ""),
                "repair_round": round_no,
                "stop_reason": (
                    "REVIEW_REMAINS_UNRESOLVED" if remaining
                    else "NO_REMAINING_CASE_ISSUE" if reviewer_rechecked
                    else "REVIEWER_NOT_RECHECKED"),
                "checkpoint_file": path.name,
            })
    return {
        "schema_version": SCHEMA_VERSION,
        "run_id": str(run_id),
        "source": "REPAIR_CHECKPOINT_V3 + PER_ROUND_DIFFS + REVIEW_OBSERVATIONS",
        "history_available": bool(files),
        "events": history,
    }
