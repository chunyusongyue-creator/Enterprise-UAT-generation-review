"""Case workbooks: read, edit, manual-review versions and audit sidecars.

This module reproduces the existing production file semantics exactly:

* ``UAT_Final.xlsx`` / ``UAT_Initial.xlsx`` are never modified.
* A human-edited copy is written as ``review/UAT_Reviewed_vNNN_generated.xlsx``
  with exclusive create (no version is ever overwritten).
* A JSON sidecar records changed case IDs, the parent version, the formal AC
  identity hash and a candidate-only coverage recomputation.  Review and
  validation are explicitly NOT re-run by a manual save.
* No model call happens here.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font

from . import paths

SELECTION_COLUMN = "_选择"
REVIEW_STATUS_OPTIONS = ["待审核", "已确认", "需修改"]
VERSION_PATTERN = re.compile(r"^UAT_Reviewed_v(\d{3})(?:_generated)?\.xlsx$", re.IGNORECASE)

COLUMN_ALIASES = {
    "case_id": ["案例编号", "Case ID", "Test Case ID", "test_case_id", "case_id"],
    "requirement_id": ["关联需求", "Requirement ID", "requirement_id", "Related Requirement"],
    "scenario": ["测试场景", "Scenario", "scenario"],
    "preconditions": ["前置条件", "Preconditions", "Precondition", "preconditions"],
    "test_data": ["测试数据", "Test Data", "test_data"],
    "steps": ["操作步骤", "测试步骤", "Steps", "Test Steps", "steps"],
    "expected": ["预期结果", "Expected Result", "Expected Results", "expected_result"],
    "test_type": ["案例类型", "Test Type", "test_type"],
    "priority": ["优先级", "Priority", "priority"],
    "review_status": ["审核状态", "Review Status", "review_status"],
}


class CaseStoreError(RuntimeError):
    """A refused case operation; message is safe to show to the user."""


def _norm(value: Any) -> str:
    return str(value or "").strip().casefold()


def find_column(headers: Iterable[str], aliases: Iterable[str]) -> str | None:
    names = [str(header) for header in headers]
    normalized = {_norm(header): header for header in names}
    for alias in aliases:
        if _norm(alias) in normalized:
            return normalized[_norm(alias)]
    for alias in aliases:
        needle = _norm(alias)
        for header in names:
            if needle and needle in _norm(header):
                return header
    return None


def review_columns(rows: list[dict]) -> dict:
    if not rows:
        return {key: None for key in COLUMN_ALIASES}
    headers = list(rows[0].keys())
    return {key: find_column(headers, aliases)
            for key, aliases in COLUMN_ALIASES.items()}


def ensure_review_fields(rows: list[dict]) -> list[dict]:
    """Add the UI-only selection column and a valid review status value."""
    if not rows:
        return []
    copied = [dict(row) for row in rows]
    columns = review_columns(copied)
    status_column = columns["review_status"] or "审核状态"
    for row in copied:
        row.setdefault(SELECTION_COLUMN, False)
        if str(row.get(status_column, "")).strip() not in REVIEW_STATUS_OPTIONS:
            row[status_column] = "待审核"
    return copied


def clean_rows(rows: list[dict]) -> list[dict]:
    return [{key: value for key, value in dict(row).items() if key != SELECTION_COLUMN}
            for row in rows]


def rows_hash(rows: list[dict]) -> str:
    payload = json.dumps(clean_rows(rows), ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _case_header_columns(headers: list[str]) -> dict:
    return {key: find_column(headers, aliases)
            for key, aliases in COLUMN_ALIASES.items()}


def _is_case_header(headers: list[str]) -> bool:
    columns = _case_header_columns(headers)
    # Require a case ID plus at least two real case-content columns.  A
    # Traceability worksheet has "Test Case IDs" + Requirement ID only and must
    # not be mistaken for the case table.
    content_fields = sum(bool(columns[key]) for key in (
        "requirement_id", "scenario", "preconditions", "test_data",
        "steps", "expected", "test_type", "priority"))
    return bool(columns["case_id"] and content_fields >= 2)


def _read_case_sheet(worksheet) -> tuple[list[str], list[dict]] | None:
    """Read a case sheet without trusting OOXML dimension metadata.

    read_only worksheets written by third-party tools may have no ``<dimension>``
    element; openpyxl then exposes ``max_row/max_column = None`` but can still
    stream every real row.  We scan a bounded header window and choose the sheet
    by its actual case headers instead of treating unknown size as zero.
    """
    try:
        # Third-party workbooks may omit or carry a stale <dimension>; always
        # let read_only iterate the real stored rows instead of trusting it.
        worksheet.reset_dimensions()
    except (AttributeError, ValueError, TypeError):
        pass
    iterator = worksheet.iter_rows(values_only=True)
    headers: list[str] = []
    for _ in range(20):
        try:
            raw_header = next(iterator)
        except StopIteration:
            return None
        values = list(raw_header or [])
        if not any(value is not None and str(value).strip() for value in values):
            continue
        candidates = []
        for index, value in enumerate(values, start=1):
            header = str(value).strip() if value is not None else ""
            candidates.append(header or "Column_%d" % index)
        if not _is_case_header(candidates):
            continue
        headers = candidates
        break
    if not headers:
        return None
    rows = []
    for raw in iterator:
        values = list(raw or [])
        if not any(value is not None and str(value).strip() != "" for value in values):
            continue
        rows.append({
            header: ("" if (index >= len(values) or values[index] is None)
                     else values[index])
            for index, header in enumerate(headers)})
    return headers, rows


def read_workbook(source: str | Path | bytes) -> tuple[list[str], list[dict]]:
    """Read the first real case worksheet from an internal or external Excel."""
    if isinstance(source, (bytes, bytearray)):
        workbook = load_workbook(io.BytesIO(source), read_only=True, data_only=True)
    else:
        path = Path(source)
        if not path.is_file():
            return [], []
        workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for worksheet in workbook.worksheets:
            parsed = _read_case_sheet(worksheet)
            if parsed is not None:
                return parsed
        return [], []
    finally:
        workbook.close()


def workbook_bytes(rows: list[dict], sheet_title: str = "UAT") -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = (sheet_title or "UAT")[:31] or "UAT"
    if not rows:
        buffer = io.BytesIO()
        workbook.save(buffer)
        return buffer.getvalue()
    headers = list(rows[0].keys())
    sheet.append(headers)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in rows:
        sheet.append([_excel_safe_value(row.get(header, "")) for header in headers])
    for index, header in enumerate(headers, start=1):
        width = max(12, min(60, len(str(header)) * 2))
        sheet.column_dimensions[sheet.cell(row=1, column=index).column_letter].width = width
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _excel_safe_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return "\n".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def write_workbook(rows: list[dict], target: Path, sheet_title: str = "UAT") -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(workbook_bytes(rows, sheet_title))
    return target


# ------------------------------------------------------------ review versions
def final_excel(run_id: str) -> Path | None:
    from src.uat_chat.archive import _final_excel
    folder = paths.run_folder(run_id)
    if folder is None:
        return None
    final = _final_excel(folder)
    if final is None or final.is_symlink() or not final.is_file():
        return None
    return final


def review_directory(run_id: str) -> Path | None:
    folder = paths.run_folder(run_id)
    if folder is None or final_excel(run_id) is None:
        return None
    review = folder / "review"
    if review.is_symlink():
        return None
    return review


def list_review_versions(run_id: str) -> list[dict]:
    review = review_directory(run_id)
    if review is None or not review.is_dir():
        return []
    items = []
    for file in sorted(review.glob("UAT_Reviewed_v*.xlsx")):
        match = VERSION_PATTERN.match(file.name)
        if not match or file.is_symlink() or not file.is_file():
            continue
        sidecar = file.with_suffix(".json")
        audit = paths.read_json(sidecar, {}) or {}
        items.append({
            "version": int(match.group(1)),
            "file": file.name,
            "size": file.stat().st_size,
            "saved_at": str(audit.get("saved_at") or datetime.fromtimestamp(
                file.stat().st_mtime).isoformat(timespec="seconds")),
            "changed_case_ids": list(audit.get("changed_case_ids") or []),
            "change_types": list(audit.get("change_types") or []),
            "parent_version": str(audit.get("parent_version") or ""),
            "has_audit": bool(audit),
        })
    return items


def latest_review_file(run_id: str) -> Path | None:
    review = review_directory(run_id)
    if review is None or not review.is_dir():
        return None
    best, best_number = None, 0
    for file in review.glob("UAT_Reviewed_v*.xlsx"):
        match = VERSION_PATTERN.match(file.name)
        if match and file.is_file() and not file.is_symlink():
            if int(match.group(1)) > best_number:
                best, best_number = file, int(match.group(1))
    return best


def next_version_path(run_id: str) -> Path | None:
    review = review_directory(run_id)
    if review is None:
        return None
    number = 0
    for file in review.glob("UAT_Reviewed_v*.xlsx") if review.is_dir() else []:
        match = VERSION_PATTERN.match(file.name)
        if match:
            number = max(number, int(match.group(1)))
    while True:
        number += 1
        candidate = review / ("UAT_Reviewed_v%03d_generated.xlsx" % number)
        if not candidate.exists():
            return candidate


def next_manual_case_id(rows: list[dict], case_id_column: str | None) -> str:
    from src.uat_chat.actions import next_manual_case_id as production_rule
    return production_rule(rows, case_id_column)


def changed_case_ids(baseline_rows: list[dict], current_rows: list[dict],
                     case_id_column: str | None) -> tuple[list[str], list[str]]:
    if not case_id_column:
        return [], []
    def index(rows):
        return {str(row.get(case_id_column) or "").strip(): row
                for row in rows or [] if str(row.get(case_id_column) or "").strip()}
    baseline, current = index(baseline_rows), index(current_rows)
    changed, change_types = [], set()
    for case_id in sorted(set(baseline) | set(current)):
        if case_id not in baseline:
            changed.append(case_id)
            change_types.add("ADDED")
        elif case_id not in current:
            changed.append(case_id)
            change_types.add("DELETED")
        elif baseline[case_id] != current[case_id]:
            changed.append(case_id)
            change_types.add("MODIFIED")
    return changed, sorted(change_types)


def manual_candidate_coverage(folder: Path, rows: list[dict], columns: dict,
                              *, prefer_effective: bool = False) -> dict:
    """Recompute candidate-only AC coverage; never a quality PASS/FAIL."""
    try:
        from bank_uat.ac_identity import build_formal_ac_identity
        from src.graph.uat_workflow import build_final_ac_coverage
        from src.models.requirement import Requirement
    except ImportError:
        return {"source": "UNAVAILABLE", "manual_coverage_recomputed": False}
    verified_path = Path(folder) / "Requirements_Verified_Enhanced.json"
    ac_ref_path = Path(folder) / "bank_v1" / "ac_ref.json"
    identity_path = Path(folder) / "bank_v1" / "ac_identity_check.json"
    if not verified_path.is_file() or not ac_ref_path.is_file():
        return {"source": "UNAVAILABLE", "manual_coverage_recomputed": False}
    try:
        snapshot = paths.read_json(verified_path, {})
        ac_ref_payload = paths.read_json(ac_ref_path, {})
        identity_payload = paths.read_json(identity_path, {})
    except (OSError, ValueError, TypeError, UnicodeError):
        return {"source": "UNAVAILABLE", "manual_coverage_recomputed": False}
    raw_requirements = (snapshot.get("requirements")
                        if isinstance(snapshot, dict) else None) or []
    ac_identity_by_id = {str(item.get("requirement_id") or ""): item
                         for item in (identity_payload.get("requirements") or [])
                         if isinstance(item, dict)}
    requirements = []
    for raw in raw_requirements:
        if not isinstance(raw, dict):
            continue
        requirement = Requirement(
            requirement_id=str(raw.get("requirement_id") or ""),
            title=str(raw.get("title") or ""),
            description=str(raw.get("description") or ""),
            acceptance_criteria=list(raw.get("acceptance_criteria") or []))
        formal = build_formal_ac_identity(ac_identity_by_id.get(requirement.requirement_id) or {})
        if formal:
            setattr(requirement, "formal_ac_identity", formal)
        requirements.append(requirement)
    claims = (ac_ref_payload.get("cases") if isinstance(ac_ref_payload, dict) else {}) or {}
    if prefer_effective:
        effective_path = Path(folder) / "bank_v1" / "ac_effective.json"
        effective = paths.read_json(effective_path, {})
        if isinstance(effective, dict) and isinstance(effective.get("cases"), dict):
            claims = effective["cases"]
    case_id_column = columns.get("case_id")
    cases = []
    for row in rows or []:
        case_id = str(row.get(case_id_column) or "").strip()
        claim = claims.get(case_id) if case_id else None
        if not isinstance(claim, dict):
            continue
        cases.append({"test_case_id": case_id,
                      "requirement_id": str(claim.get("requirement_id") or ""),
                      "ac_ref": str(claim.get("ac_ref") or ""),
                      "ac_reason": str(claim.get("ac_reason") or "")})
    report = build_final_ac_coverage(requirements, cases, require_formal_identity=True)
    return {
        "source": "RECOMPUTED_FROM_MANUAL_ROWS_AND_ORIGINAL_AC_REF",
        "manual_coverage_recomputed": True,
        "total_formal_acs": report.get("total_formal_acs"),
        "candidate_covered": report.get("candidate_covered_ac_count"),
        "candidate_uncovered": report.get("candidate_uncovered_ac_count"),
        "candidate_coverage_status": report.get("candidate_coverage_status"),
        "invalid_reference_count": report.get("invalid_case_reference_count"),
        "technical_failure_ac_count": report.get("technical_failure_ac_count"),
        "candidate_coverage_is_not_quality_pass": True,
        "review_status": "NOT_RERUN",
        "validation_status": "NOT_RERUN",
    }


def _write_audit(target: Path, folder: Path, run_id: str, rows: list[dict],
                 baseline_rows: list[dict], parent_stem: str) -> dict:
    columns = review_columns(rows)
    changed, change_types = changed_case_ids(baseline_rows, rows, columns["case_id"])
    formal_ac_version = ""
    ac_path = folder / "bank_v1" / "ac_identity_check.json"
    if ac_path.is_file():
        try:
            formal_ac_version = hashlib.sha256(ac_path.read_bytes()).hexdigest()
        except OSError:
            formal_ac_version = ""
    payload = {
        "schema_version": "UAT_MANUAL_REVIEW_VERSION_V1",
        "run_id": run_id,
        "manual_version": target.stem,
        "parent_version": parent_stem,
        "baseline_file": "UAT_Final.xlsx",
        "saved_file": "review/" + target.name,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "changed_case_ids": changed,
        "change_types": change_types,
        "formal_ac_identity_version": formal_ac_version,
        "candidate_coverage_summary": manual_candidate_coverage(folder, rows, columns),
        "review_status": "NOT_RERUN",
        "validation_status": "NOT_RERUN",
        "manual_revision_not_pipeline_pass": True,
        "source_pipeline_final_gate_unchanged": True,
        "edit_channel": "react_v2_workbench",
    }
    paths.atomic_write_json(target.with_suffix(".json"), payload)
    return payload


def commit_review_version(run_id: str, rows: list[dict], *,
                          baseline_rows: list[dict] | None = None) -> dict:
    """Write the next exclusive review version + audit sidecar (no model call)."""
    folder = paths.run_folder(run_id)
    if folder is None:
        raise CaseStoreError("Run ID 校验失败，未写入任何文件。")
    review = review_directory(run_id)
    if review is None:
        raise CaseStoreError("该 Run 没有可验证的 Final Excel，不能保存人工修订版本。")
    cleaned = clean_rows(rows)
    if not cleaned:
        raise CaseStoreError("案例表为空，拒绝保存空版本。")
    review.mkdir(parents=True, exist_ok=True)
    previous = latest_review_file(run_id)
    parent_stem = previous.stem if previous else ""
    current_hash = rows_hash(cleaned)
    while True:
        target = next_version_path(run_id)
        if target is None:
            raise CaseStoreError("无法分配人工修订版本号。")
        try:
            with target.open("xb") as handle:
                handle.write(workbook_bytes(cleaned))
        except FileExistsError:
            continue
        break
    baseline = baseline_rows if isinstance(baseline_rows, list) and baseline_rows else (
        _baseline_rows(run_id))
    try:
        audit = _write_audit(target, folder, run_id, cleaned, baseline, parent_stem)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return {"file": target.name, "path": str(target), "relative": paths.relative_to_project(target),
            "rows_hash": current_hash, "changed_case_ids": audit.get("changed_case_ids") or [],
            "change_types": audit.get("change_types") or [],
            "parent_version": parent_stem, "saved_at": audit.get("saved_at")}


def _baseline_rows(run_id: str) -> list[dict]:
    final = final_excel(run_id)
    if final is None:
        return []
    try:
        _, rows = read_workbook(final)
        return rows
    except (OSError, ValueError):
        return []


def baseline_rows(run_id: str) -> list[dict]:
    """Original Final rows, used as the comparison baseline for audits."""
    return _baseline_rows(run_id)


def export_bytes(run_id: str, *, source: str = "workspace") -> tuple[bytes, str]:
    """Export the current workbench rows (or the latest saved version)."""
    from src.uat_chat import memory
    folder = paths.run_folder(run_id)
    if folder is None:
        raise CaseStoreError("Run ID 校验失败。")
    if source == "latest_version":
        latest = latest_review_file(run_id)
        if latest is not None:
            return latest.read_bytes(), latest.name
    workspace = None
    try:
        workspace = memory.load_case_workspace(folder)
    except Exception:  # noqa: BLE001 - an invalid workspace falls back to Final
        workspace = None
    rows = workspace if isinstance(workspace, list) else []
    if not rows and not (folder / "uat_chat" / "case_workspace.json").is_file():
        final = final_excel(run_id)
        if final is None:
            raise CaseStoreError("该 Run 没有可导出的案例文件。")
        _, rows = read_workbook(final)
    cleaned = clean_rows(ensure_review_fields(rows))
    # Workspace export carries the current-source/audit columns; the original
    # UAT_Final.xlsx and saved Review versions remain unchanged.
    try:
        from . import case_meta
        meta = case_meta.ensure(run_id, cleaned, persist=False).get("cases") or {}
        id_col = review_columns(cleaned).get("case_id")
        for row in cleaned:
            case_id = str(row.get(id_col) or "").strip().upper() if id_col else ""
            entry = meta.get(case_id) or {}
            row["Original Origin"] = entry.get("original_origin") or ""
            counts = entry.get("provenance_counts") or {}
            row["Provenance"] = "+".join(
                "%s x%d" % (tag, count) for tag, count in counts.items())
            row["Content Version"] = entry.get("content_version") or ""
            row["AI Review Status"] = entry.get("ai_review_status") or ""
            row["AI Review Result"] = entry.get("ai_review_result") or ""
            row["Human Review Status"] = entry.get("human_review_status") or ""
    except Exception:  # noqa: BLE001 - export must not fail if metadata is unavailable
        pass
    return workbook_bytes(cleaned), "%s_UAT_cases.xlsx" % run_id
