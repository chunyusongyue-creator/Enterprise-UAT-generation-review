"""Human AC review, generator-attribution review and post-review analysis.

File formats are the ORIGINAL Streamlit ones:

* ``bank_v1/human_evidence_review.json``  (BANK_V1_HUMAN_EVIDENCE_REVIEW_V1)
* ``bank_v1/ac_review.json``              (BANK_V1_AC_REVIEW_V1)
* ``bank_v1/ac_effective.json``           (BANK_V1_AC_EFFECTIVE_V1)

Candidate ACs come from the existing ``bank_uat.validation.audit_case_evidence``
(the same audit the Streamlit page builds).  No new review rule is introduced.
"""
from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime
from pathlib import Path

from . import case_store, paths

_LOCK = threading.RLock()
_AUDIT_CACHE: dict[str, tuple[tuple, dict]] = {}


class HumanReviewError(RuntimeError):
    code = "HUMAN_REVIEW_ERROR"


def _folder(run_id: str) -> Path:
    folder = paths.run_folder(run_id)
    if folder is None:
        raise HumanReviewError("Run ID 校验失败，拒绝读写人工审核记录。")
    return folder


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _bank_folder(folder: Path) -> Path:
    bank = folder / "bank_v1"
    if not bank.is_dir() or bank.is_symlink():
        raise HumanReviewError("本 Run 没有可信的 bank_v1 目录。")
    return bank


def _signatures(folder: Path) -> dict:
    base = folder / "Requirements_Base.json"
    final = folder / "UAT_Final.xlsx"
    if not base.is_file() or not final.is_file() or base.is_symlink() or final.is_symlink():
        raise HumanReviewError("缺少可信的原始 Requirement 或 Final UAT。")
    return {"requirements_base_sha256": _sha256(base),
            "uat_final_sha256": _sha256(final)}


def _human_path(folder: Path) -> tuple[Path, dict]:
    bank = _bank_folder(folder)
    dest = bank / "human_evidence_review.json"
    if dest.is_symlink():
        raise HumanReviewError("人工 AC 审核文件是符号链接，拒绝跨目录读取。")
    return dest, _signatures(folder)


def read_human_review(run_id: str) -> dict:
    folder = _folder(run_id)
    dest, signatures = _human_path(folder)
    if not dest.is_file():
        return {"schema_version": "BANK_V1_HUMAN_EVIDENCE_REVIEW_V1",
                "run_id": run_id, **signatures, "decisions": [], "events": []}
    record = paths.read_json(dest, None)
    if (not isinstance(record, dict)
            or record.get("schema_version") != "BANK_V1_HUMAN_EVIDENCE_REVIEW_V1"
            or str(record.get("run_id")) != str(run_id)
            or any(record.get(key) != value for key, value in signatures.items())
            or not isinstance(record.get("decisions"), list)
            or not isinstance(record.get("events"), list)):
        raise HumanReviewError("人工核验记录版本、Run ID 或源文件指纹不一致；已拒绝复用旧结论。")
    return record


def _excel_cases(folder: Path) -> list[dict]:
    final = folder / "UAT_Final.xlsx"
    _, rows = case_store.read_workbook(final)
    return rows


def _semantic_verdicts(folder: Path, cases: list[dict], attribution: dict) -> dict:
    semantics_path = folder / "bank_v1" / "reviewer_semantics.json"
    if not semantics_path.is_file() or semantics_path.is_symlink():
        return {}
    try:
        payload = paths.read_json(semantics_path, {})
        from bank_uat.semantic_cache import active_verdicts
        from bank_uat.validation import semantic_verdicts_current
        stored = active_verdicts(payload)
        rows_by_id = {}
        for row in cases or []:
            if isinstance(row, dict):
                rid = str(row.get("Test Case ID") or row.get("test_case_id") or "")
                if rid:
                    rows_by_id[rid] = row
        verdicts = {}
        for case_id, entry in stored.items():
            row = rows_by_id.get(case_id)
            if row is None:
                continue
            ac_ref = str((attribution.get(case_id) or {}).get("ac_ref") or "")
            match = semantic_verdicts_current(entry, row, ac_ref)
            if match == "MISMATCH":
                continue
            item = dict(entry)
            item["fingerprint_check"] = match
            verdicts[case_id] = item
        return verdicts
    except Exception:  # noqa: BLE001 - stale/missing semantics fall back to none
        return {}


def build_audit(run_id: str) -> dict | None:
    folder = _folder(run_id)
    source = folder / "Requirements_Base.json"
    final = folder / "UAT_Final.xlsx"
    plan = folder / "bank_v1" / "scenario_plan.json"
    if not (source.is_file() and final.is_file() and plan.is_file()):
        return None
    ac_ref = folder / "bank_v1" / "ac_ref.json"
    signature_parts = [
        source.stat().st_size, source.stat().st_mtime_ns,
        final.stat().st_size, final.stat().st_mtime_ns,
        plan.stat().st_size, plan.stat().st_mtime_ns,
    ]
    ac_stat = ([ac_ref.stat().st_size, ac_ref.stat().st_mtime_ns]
               if ac_ref.is_file() else [0, 0])
    signature = tuple(signature_parts + ac_stat)
    with _LOCK:
        cached = _AUDIT_CACHE.get(run_id)
        if cached and cached[0] == signature:
            return cached[1]
    requirements = paths.read_json(source, {})
    cases = _excel_cases(folder)
    attribution = {}
    payload = paths.read_json(ac_ref, {})
    if isinstance(payload, dict):
        attribution = payload.get("cases") or {}
    verdicts = _semantic_verdicts(folder, cases, attribution)
    from bank_uat.validation import audit_case_evidence
    report = audit_case_evidence(requirements, {"test_cases": cases},
                                 ac_attribution=attribution,
                                 semantic_verdicts=verdicts)
    report["run_id"] = run_id
    report["audit_mode"] = "POST_HOC_INDEPENDENT_REVIEW"
    with _LOCK:
        if len(_AUDIT_CACHE) > 200:
            _AUDIT_CACHE.clear()
        _AUDIT_CACHE[run_id] = (signature, report)
    return report


def candidate_key(case_id: str, requirement_id: str, candidate: dict) -> str:
    source_path = str(candidate.get("source_path") or "").strip()
    ac_text = str(candidate.get("text") or "").strip()
    if not case_id or not requirement_id or not source_path or not ac_text:
        raise HumanReviewError("没有可信的案例身份或 AC 原文位置，不能人工确认。")
    return hashlib.sha256(json.dumps(
        [str(case_id), str(requirement_id), source_path, ac_text],
        ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _audit_case(audit: dict | None, case_id: str, requirement_id: str) -> dict | None:
    for item in (audit or {}).get("case_results", []) or []:
        if (str(item.get("case_id")) == str(case_id)
                and str(item.get("requirement_id")) == str(requirement_id)):
            return item
    return None


def _attribution_candidate(folder: Path, requirement_id: str,
                           candidate: dict) -> bool:
    merged = folder / "Requirements_With_Clarifications.json"
    source = merged if merged.is_file() and not merged.is_symlink() else (
        folder / "Requirements_Base.json")
    payload = paths.read_json(source, {})
    items = payload.get("requirements") if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return False
    marker = str(candidate.get("original_list_marker") or "").strip()
    expected = ""
    for item in items:
        if isinstance(item, dict) and str(item.get("requirement_id") or "") == str(requirement_id):
            acs = item.get("acceptance_criteria") or []
            if isinstance(acs, list):
                for index, text in enumerate(acs, 1):
                    label = "原文第%d条" % index
                    if marker and (marker == label or marker == str(index)):
                        expected = str(text or "").strip()
                        break
            break
    return bool(marker and expected
                and str(candidate.get("text") or "").strip() == expected)


def candidates(run_id: str, *, case_id: str = "") -> dict:
    folder = _folder(run_id)
    audit = build_audit(run_id)
    human = read_human_review(run_id)
    decisions = {str(item.get("candidate_key")): item
                 for item in human.get("decisions", []) if isinstance(item, dict)}
    cases = []
    for item in (audit or {}).get("case_results", []) or []:
        if case_id and str(item.get("case_id")) != str(case_id):
            continue
        candidate_rows = []
        for candidate in item.get("candidate_acceptance_criteria", []) or []:
            if not isinstance(candidate, dict):
                continue
            try:
                key = candidate_key(str(item.get("case_id")), str(item.get("requirement_id")),
                                    candidate)
            except HumanReviewError:
                continue
            decision = decisions.get(key) or {}
            candidate_rows.append({
                "candidate_key": key,
                "source_path": str(candidate.get("source_path") or ""),
                "label": str(candidate.get("label") or ""),
                "text": str(candidate.get("text") or ""),
                "original_list_marker": str(candidate.get("original_list_marker") or ""),
                "decision": str(decision.get("decision") or ""),
                "review_note": str(decision.get("review_note") or ""),
                "reviewed_at": str(decision.get("reviewed_at") or ""),
            })
        cases.append({
            "case_id": str(item.get("case_id") or ""),
            "requirement_id": str(item.get("requirement_id") or ""),
            "candidates": candidate_rows,
        })
    return {"run_id": run_id, "available": bool(audit), "cases": cases,
            "decisions": list(human.get("decisions", [])),
            "source": "bank_uat.validation.audit_case_evidence"}


def write_human_decision(*, run_id: str, case_id: str, requirement_id: str,
                         candidate: dict, decision: str, note: str = "") -> dict:
    if decision not in ("CONFIRMED", "REJECTED", "PENDING"):
        raise HumanReviewError("不支持的人工审核决定。")
    folder = _folder(run_id)
    audit = build_audit(run_id)
    evidence_case = _audit_case(audit, case_id, requirement_id)
    key = candidate_key(case_id, requirement_id, candidate)
    in_audit = evidence_case is not None and any(
        candidate_key(case_id, requirement_id, ac) == key
        for ac in (evidence_case.get("candidate_acceptance_criteria") or [])
        if isinstance(ac, dict))
    known_attribution = _attribution_candidate(folder, requirement_id, candidate)
    if not (in_audit or known_attribution):
        raise HumanReviewError("这条 Case/AC 已不在当前需求或审计候选中，拒绝保存过期选择。")
    record = read_human_review(run_id)
    note = str(note or "").strip()[:3000]
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    item = {
        "candidate_key": key,
        "case_id": str(case_id), "requirement_id": str(requirement_id),
        "ac_source_path": str(candidate.get("source_path")),
        "ac_source_label": str(candidate.get("label") or ""),
        "ac_text_sha256": hashlib.sha256(
            str(candidate.get("text")).strip().encode("utf-8")).hexdigest(),
        "decision": decision, "review_note": note, "reviewed_at": now,
    }
    record["decisions"] = [entry for entry in record["decisions"]
                           if isinstance(entry, dict)
                           and entry.get("candidate_key") != key]
    record["decisions"].append(item)
    record["events"].append({**item, "event": "HUMAN_AC_DECISION"})
    record["updated_at"] = now
    dest, _ = _human_path(folder)
    paths.atomic_write_json(dest, record)
    return item


def _verified_ac_paths(folder: Path) -> tuple[Path, Path]:
    bank = _bank_folder(folder)
    ref = bank / "ac_ref.json"
    review = bank / "ac_review.json"
    if ref.is_symlink() or review.is_symlink():
        raise HumanReviewError("AC 归属文件是符号链接，拒绝跨目录读写。")
    return ref, review


def read_ac_attribution(run_id: str) -> dict:
    folder = _folder(run_id)
    ref_path, review_path = _verified_ac_paths(folder)
    claims = paths.read_json(ref_path, {}) if ref_path.is_file() else {}
    review = paths.read_json(review_path, {}) if review_path.is_file() else {}
    cases = (claims.get("cases") if isinstance(claims, dict) else {}) or {}
    decisions = (review.get("cases") if isinstance(review, dict) else {}) or {}
    items = []
    for case_id, entry in cases.items():
        if not isinstance(entry, dict):
            continue
        decision = (decisions.get(case_id) or {}) if isinstance(decisions, dict) else {}
        items.append({
            "case_id": str(case_id),
            "requirement_id": str(entry.get("requirement_id") or ""),
            "ac_ref": str(entry.get("ac_ref") or ""),
            "ac_reason": str(entry.get("ac_reason") or ""),
            "decision": str(decision.get("decision") or ""),
            "review_note": str(decision.get("review_note") or ""),
            "reviewed_at": str(decision.get("reviewed_at") or ""),
        })
    return {"run_id": run_id, "items": items,
            "effective_available": (folder / "bank_v1" / "ac_effective.json").is_file()}


def write_ac_review(*, run_id: str, case_id: str, decision: str, note: str = "") -> dict:
    if decision not in ("AGREE", "DISAGREE", "PENDING"):
        raise HumanReviewError("不支持的 AC 归属决定。")
    folder = _folder(run_id)
    ref_path, dest = _verified_ac_paths(folder)
    if not ref_path.is_file():
        raise HumanReviewError("本 Run 没有生成器留下的 AC 归属记录，无法确认。")
    record = {"schema_version": "BANK_V1_AC_REVIEW_V1", "run_id": run_id,
              "cases": {}, "events": []}
    loaded = paths.read_json(dest, {})
    if isinstance(loaded, dict) and str(loaded.get("run_id")) == run_id:
        record = loaded
        record.setdefault("cases", {})
        record.setdefault("events", [])
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    item = {"case_id": str(case_id), "decision": decision,
            "review_note": str(note or "").strip()[:1000], "reviewed_at": now}
    record["cases"][str(case_id)] = item
    record["events"].append({**item, "event": "AC_ATTRIBUTION_DECISION"})
    record["updated_at"] = now
    paths.atomic_write_json(dest, record)
    _write_ac_effective(folder, run_id, ref_path, record)
    return item


def _write_ac_effective(folder: Path, run_id: str, ref_path: Path,
                        review_record: dict) -> None:
    claims = paths.read_json(ref_path, {})
    if not isinstance(claims, dict):
        return
    rejected = {str(cid) for cid, entry in (review_record.get("cases") or {}).items()
                if isinstance(entry, dict) and entry.get("decision") == "DISAGREE"}
    accepted = {str(cid) for cid, entry in (review_record.get("cases") or {}).items()
                if isinstance(entry, dict) and entry.get("decision") == "AGREE"}
    effective = {}
    for case_id, entry in (claims.get("cases") or {}).items():
        if str(case_id) in rejected or not isinstance(entry, dict):
            continue
        if not str(entry.get("ac_ref") or "").strip():
            continue
        effective[str(case_id)] = {
            "requirement_id": str(entry.get("requirement_id") or ""),
            "ac_ref": str(entry.get("ac_ref") or "").strip(),
            "ac_reason": str(entry.get("ac_reason") or "").strip(),
            "confirmed": str(case_id) in accepted,
        }
    payload = {
        "schema_version": "BANK_V1_AC_EFFECTIVE_V1",
        "run_id": str(run_id),
        "source": "ac_ref.json MINUS human DISAGREE",
        "original_uat_modified": False,
        "counts": {
            "generated": sum(1 for item in (claims.get("cases") or {}).values()
                             if isinstance(item, dict) and str(item.get("ac_ref") or "").strip()),
            "rejected": len(rejected),
            "confirmed": len(accepted),
            "effective": len(effective),
        },
        "cases": effective,
    }
    paths.atomic_write_json(folder / "bank_v1" / "ac_effective.json", payload)


def review_analysis(run_id: str, rows: list[dict], columns: dict) -> dict:
    """Candidate coverage + traceability of the CURRENT workbench (no model)."""
    folder = _folder(run_id)
    coverage = case_store.manual_candidate_coverage(
        folder, rows, columns, prefer_effective=True)
    requirements = []
    source = folder / "Requirements_Base.json"
    payload = paths.read_json(source, {})
    items = payload.get("requirements") if isinstance(payload, dict) else payload
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            requirements.append({
                "requirement_id": str(item.get("requirement_id") or ""),
                "title": str(item.get("title") or ""),
                "acceptance_criteria": [str(x) for x in item.get("acceptance_criteria") or []],
            })
    case_col = columns.get("case_id")
    req_col = columns.get("requirement_id")
    status_col = columns.get("review_status")
    trace = []
    for requirement in requirements:
        case_ids, confirmed = [], []
        for row in rows:
            if req_col and str(row.get(req_col) or "").strip() != requirement["requirement_id"]:
                continue
            case_id = str(row.get(case_col) or "").strip() if case_col else ""
            if not case_id:
                continue
            case_ids.append(case_id)
            if status_col and str(row.get(status_col) or "").strip() == "已确认":
                confirmed.append(case_id)
        trace.append({
            **requirement,
            "case_ids": case_ids,
            "confirmed_case_ids": confirmed,
            "covered": bool(case_ids),
            "confirmed_covered": bool(confirmed),
        })
    effective = paths.read_json(folder / "bank_v1" / "ac_effective.json", {})
    human_counts = {"CONFIRMED": 0, "REJECTED": 0, "PENDING": 0}
    per_requirement = {}
    try:
        human = read_human_review(run_id)
        for item in human.get("decisions", []):
            if not isinstance(item, dict):
                continue
            decision = str(item.get("decision") or "")
            if decision in human_counts:
                human_counts[decision] += 1
                requirement_id = str(item.get("requirement_id") or "")
                bucket = per_requirement.setdefault(requirement_id,
                                                    {"CONFIRMED": 0, "REJECTED": 0,
                                                     "PENDING": 0})
                bucket[decision] += 1
    except HumanReviewError:
        human = {"decisions": []}
    for item in trace:
        item["human_ac_decisions"] = per_requirement.get(
            item["requirement_id"], {"CONFIRMED": 0, "REJECTED": 0, "PENDING": 0})
    return {
        "run_id": run_id,
        "candidate_coverage": coverage,
        "traceability": trace,
        "requirement_count": len(trace),
        "covered_requirements": sum(1 for item in trace if item["covered"]),
        "confirmed_requirements": sum(1 for item in trace if item["confirmed_covered"]),
        "ac_effective_counts": (effective or {}).get("counts") or {},
        "human_decisions": human_counts,
        "review_status": "NOT_RERUN",
        "validation_status": "NOT_RERUN",
        "manual_revision_not_pipeline_pass": True,
    }
