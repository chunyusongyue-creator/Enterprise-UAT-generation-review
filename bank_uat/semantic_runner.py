"""Shared runner: load a Run's cases/requirements and write semantic_judge.json.

Both entry points use this module so a Run produced by the Streamlit/CLI
pipeline and a Run judged later by hand get byte-identical sidecars:

* ``ai_main.py`` (automatic, end of generation)
* ``run_bank_semantic_judge.py`` (manual, for an existing Run)

Nothing here mutates the UAT Excel, the Requirement JSON, the 100-point score
or the deterministic audit verdicts.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

from .semantic_judge import ac_catalogue, judge_cases, merge_with_deterministic

# Header aliases: the project supports both English and Chinese UAT workbooks,
# and older Runs may use any of these spellings.
_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "test_case_id": ("test case id", "test_case_id", "case id", "案例编号", "测试案例编号"),
    "requirement_id": ("requirement id", "requirement_id", "关联需求", "需求编号"),
    "scenario": ("scenario", "测试场景", "场景"),
    "preconditions": ("preconditions", "前置条件"),
    "test_data": ("test data", "测试数据"),
    "test_steps": ("test steps", "测试步骤"),
    "expected_result": ("expected result", "预期结果"),
}

_CASE_ID_HEADERS = ("test case id", "test_case_id", "测试案例编号", "案例编号")
_REQ_ID_HEADERS = ("requirement id", "requirement_id", "关联需求")

_REQUIREMENT_FILES = ("Requirements_Base.json", "Requirements_Enhanced.json")
_CASE_FILES = ("UAT_Final.xlsx", "UAT_Initial.xlsx")
_AUDIT_FILES = ("final_evidence_audit.json", "final_validation.json")


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def _atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + ".tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------
def load_cases_from_xlsx(path: str | Path) -> list[dict]:
    """Header-driven extraction so both English and Chinese books work."""
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            iterator = sheet.iter_rows(values_only=True)
            header = next(iterator, None)
            if not header:
                continue
            titles = [_norm(value) for value in header]
            if (not any(t in titles for t in _CASE_ID_HEADERS)
                    or not any(t in titles for t in _REQ_ID_HEADERS)):
                continue
            index: dict[str, int] = {}
            for key, aliases in _COLUMN_ALIASES.items():
                for position, title in enumerate(titles):
                    if title in aliases:
                        index[key] = position
                        break
            cases: list[dict] = []
            for values in iterator:
                if not values:
                    continue
                record = {}
                for key, position in index.items():
                    value = values[position] if position < len(values) else None
                    record[key] = "" if value is None else str(value)
                for key in _COLUMN_ALIASES:
                    record.setdefault(key, "")
                if record["test_case_id"].strip():
                    cases.append(record)
            return cases
    finally:
        workbook.close()
    raise ValueError(
        "UAT Excel 未找到 Test Case ID / Requirement ID 表头（英文或中文），"
        "已停止语义判断；不会猜测列位置。")


def load_requirements(run_dir: str | Path) -> dict:
    folder = Path(run_dir)
    for name in _REQUIREMENT_FILES:
        path = folder / name
        if path.is_file() and not path.is_symlink():
            return json.loads(path.read_text(encoding="utf-8-sig"))
    raise FileNotFoundError(
        f"{folder} 下没有 {' / '.join(_REQUIREMENT_FILES)}，无法判断验收条件。")


def load_deterministic_audit(run_dir: str | Path) -> dict | None:
    folder = Path(run_dir) / "bank_v1"
    for name in _AUDIT_FILES:
        path = folder / name
        if path.is_file() and not path.is_symlink():
            try:
                return json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
    return None


def default_model_for_run(run_dir: str | Path) -> str:
    """The model that actually generated this Run; fall back to the UI default."""
    path = Path(run_dir) / "experiment_config.json"
    if path.is_file() and not path.is_symlink():
        try:
            value = str(json.loads(path.read_text(encoding="utf-8-sig")).get("model") or "").strip()
            if value:
                return value
        except (OSError, ValueError, UnicodeError):
            pass
    return "deepseek-v4.1-flash"


def case_file_for_run(run_dir: str | Path) -> Path | None:
    folder = Path(run_dir)
    for name in _CASE_FILES:
        path = folder / name
        if path.is_file() and not path.is_symlink():
            return path
    return None


# --------------------------------------------------------------------------
# Judging
# --------------------------------------------------------------------------
def judge_and_write(run_dir: str | Path, requirements: Any, cases: list[dict], *,
                    model: str, client: Any,
                    deterministic: dict | None = None,
                    case_file: str = "",
                    force: bool = False) -> dict:
    """Judge ``cases`` and persist ``bank_v1/semantic_judge.json``.

    Returns a small status dict; never raises for "nothing to judge" cases.
    """
    folder = Path(run_dir)
    destination = folder / "bank_v1" / "semantic_judge.json"
    if destination.is_file() and not force:
        return {"status": "SKIPPED_EXISTS", "reason": "semantic_judge.json 已存在",
                "path": str(destination)}

    catalogue = ac_catalogue(requirements)
    if not any(catalogue.values()):
        return {"status": "SKIPPED_NO_AC",
                "reason": "原始需求里没有可解析的验收条件（acceptance_criteria 为空）"}
    if not cases:
        return {"status": "SKIPPED_NO_CASES", "reason": "该 Run 没有测试案例"}

    report = judge_cases(requirements, cases, client, model=model)
    merged = merge_with_deterministic(report, deterministic or {})

    payload = {key: value for key, value in merged.items() if not key.startswith("_")}
    payload["run_id"] = folder.name
    payload["case_file"] = case_file or "UAT_Final.xlsx"
    payload["ac_total"] = sum(len(value) for value in catalogue.values())
    payload["requirement_count"] = len(catalogue)
    _atomic_write(destination, payload)

    return {"status": "WRITTEN", "counts": payload.get("counts"),
            "cases": len(payload.get("case_results") or []),
            "overrides": payload.get("deterministic_override_applied", 0),
            "path": str(destination)}


def judge_run_folder(run_dir: str | Path, *, model: str | None = None,
                     client: Any = None, force: bool = False) -> dict:
    """Convenience wrapper that reads a finished Run's files from disk."""
    folder = Path(run_dir)
    if not folder.is_dir():
        return {"status": "SKIPPED_NO_RUN", "reason": f"目录不存在：{folder}"}
    case_path = case_file_for_run(folder)
    if case_path is None:
        return {"status": "SKIPPED_NO_CASES", "reason": "缺少 UAT_Final/Initial.xlsx"}
    try:
        requirements = load_requirements(folder)
        cases = load_cases_from_xlsx(case_path)
    except (OSError, ValueError, UnicodeError) as exc:
        return {"status": "FAILED_LOAD", "reason": f"{type(exc).__name__}: {exc}"}

    chosen = str(model or "").strip() or default_model_for_run(folder)
    if client is None:
        from src.llm.client_factory import create_llm_client

        client = create_llm_client(backend="direct_api", model=chosen, timeout=300)
    return judge_and_write(
        folder, requirements, cases, model=chosen, client=client,
        deterministic=load_deterministic_audit(folder),
        case_file=case_path.name, force=force)
