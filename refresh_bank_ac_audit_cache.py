"""Rebuild BANK_V1 V5 AC sidecar reports for exactly one verified Run.

Dry-run by default. Never changes UAT_Initial/Final.xlsx, Base requirements,
Generator, review workbench, models, prompts, or other Run folders.

Usage:
    python refresh_bank_ac_audit_cache.py --run-id 20261107_001438
    python refresh_bank_ac_audit_cache.py --run-id 20261107_001438 --apply
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from uuid import uuid4


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _sha_file(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            sha.update(chunk)
    return sha.hexdigest()


def _audit_signature(source: Path, excel: Path) -> str:
    # Must match app.py::_uat_bank_load_or_build_audit exactly, to prevent the
    # Streamlit cache from reusing an older V4 report.
    payload = {
        "version": "BANK_V1_EVIDENCE_AUDIT_V5",
        "source": [source.stat().st_size, source.stat().st_mtime_ns],
        "excel": [excel.stat().st_size, excel.stat().st_mtime_ns],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _read_cases(excel_path: Path) -> list[dict]:
    from openpyxl import load_workbook
    book = load_workbook(excel_path, read_only=True, data_only=True)
    try:
        for sheet in book.worksheets:
            it = sheet.iter_rows(values_only=True)
            header = next(it, None)
            if not header:
                continue
            names = [str(c).strip() if c is not None else "" for c in header]
            low = {x.lower() for x in names}
            if not (low & {"test case id", "test_case_id", "测试案例编号"} and
                    low & {"requirement id", "requirement_id", "关联需求"}):
                continue
            return [
                {name: (row[i] if row[i] is not None else "")
                 for i, name in enumerate(names) if name and i < len(row)}
                for row in it if any(x is not None and str(x).strip() for x in row)
            ]
    finally:
        book.close()
    raise RuntimeError(f"Excel 表头没有 Case ID / Requirement ID：{excel_path.name}")


def _resolve_verified_run(root: Path, run_id: str) -> Path:
    from src.uat_chat.run_identity import (
        resolve_run_folder, verified_folder_id, scan_run_locations,
    )
    runs = root / "data" / "output" / "runs"
    locations, duplicates = scan_run_locations(runs)
    if any(x.run_id == run_id for x in duplicates):
        raise RuntimeError(f"Run ID={run_id} 存在重复身份，拒绝修改任何报告")
    folder = resolve_run_folder(runs, run_id)
    if folder is None:
        raise RuntimeError(f"找不到已核验 Run ID：{run_id}")
    folder = Path(folder)
    if folder.is_symlink() or folder.resolve().parent != runs.resolve() or (
            verified_folder_id(runs, folder) != run_id):
        raise RuntimeError("Run 身份或路径验证失败")
    return folder


def _refresh_one(folder: Path, run_id: str, stage: str, *, apply: bool) -> dict:
    source = folder / "Requirements_Base.json"
    excel = folder / f"UAT_{stage}.xlsx"
    plan = folder / "bank_v1" / "scenario_plan.json"
    output = folder / "bank_v1" / f"{stage.lower()}_evidence_audit.json"
    for path in (source, excel, plan):
        if not path.is_file() or path.is_symlink():
            raise RuntimeError(f"缺少或不安全的 Run 输入文件：{path}")
    if output.is_symlink() or (folder / "bank_v1").is_symlink():
        raise RuntimeError("bank_v1 报告目录包含链接，拒绝写入")

    from bank_uat.validation import audit_case_evidence
    base = _read_json(source)
    cases = _read_cases(excel)
    if not cases:
        raise RuntimeError(f"{stage} UAT 案例为空，拒绝生成替代报告")
    snapshots = {str(p): (p.stat().st_size, p.stat().st_mtime_ns, _sha_file(p))
                 for p in (source, excel, plan)}
    report = audit_case_evidence(base, {"test_cases": cases})
    if report.get("schema_version") != "BANK_V1_EVIDENCE_AUDIT_V5":
        raise RuntimeError("当前 Validator 不是 V5；拒绝覆盖原审计报告")
    rows = report.get("case_results")
    if not isinstance(rows, list) or len(rows) != len(cases):
        raise RuntimeError("案例数不一致，拒绝写入审计报告")
    source_ids = [str(x.get("Test Case ID") or x.get("test_case_id") or "") for x in cases]
    mapped_ids = [str(x.get("case_id") or "") for x in rows]
    if source_ids != mapped_ids:
        raise RuntimeError("审计案例 ID 与原 Excel 的顺序或编号不一致，拒绝写入")
    report.update({
        "audit_stage": stage.upper(),
        "input_signature": _audit_signature(source, excel),
        "audit_mode": "POST_HOC_INDEPENDENT_REVIEW",
        "input_files": ["Requirements_Base.json", f"UAT_{stage}.xlsx"],
        "run_id": run_id,
    })
    current = _read_json(output) if output.is_file() else {}
    old_version = current.get("schema_version", "[not found]")
    mapped = sum(bool(x.get("candidate_acceptance_criteria")) for x in rows)
    total = sum(len(x.get("candidate_acceptance_criteria") or []) for x in rows)
    counts = dict(Counter(str(x.get("status")) for x in rows))

    print(f"{stage}: {old_version} -> V5 | 案例 {len(cases)} | 找到 AC 候选 {mapped}/{len(cases)} | 候选总数 {total}")
    print(f"{stage}: 状态={counts}")
    if not apply:
        return {"stage": stage, "count": len(cases), "mapped": mapped,
                "candidates": total, "updated": False}
    if (current.get("schema_version") == "BANK_V1_EVIDENCE_AUDIT_V5"
            and current.get("input_signature") == report["input_signature"]
            and current.get("case_results") == rows):
        print(f"{stage}: 已是同一输入的完整 V5 报告，无须重复备份或写入")
        return {"stage": stage, "count": len(cases), "mapped": mapped,
                "candidates": total, "updated": False}

    # Recheck that no concurrent generator changed ANY of the input files.
    for path in (source, excel, plan):
        if snapshots[str(path)] != (path.stat().st_size, path.stat().st_mtime_ns, _sha_file(path)):
            raise RuntimeError(f"{path.name} 在检查期间改变，拒绝更新报告")
    backup = None
    if output.is_file():
        now = datetime.now().strftime("%Y%m%d_%H%M%S")
        backup = output.with_name(output.name + f".before_V5_{now}_{uuid4().hex[:6]}.bak")
        # Exclusive create: never overwrite another backup.
        with backup.open("xb") as b:
            b.write(output.read_bytes())
    temp = output.with_name("." + output.name + "." + uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    persisted = _read_json(output)
    if (persisted.get("schema_version") != "BANK_V1_EVIDENCE_AUDIT_V5"
            or persisted.get("input_signature") != _audit_signature(source, excel)
            or sum(bool(x.get("candidate_acceptance_criteria"))
                   for x in persisted.get("case_results", [])) != mapped):
        raise RuntimeError(f"写入后验证失败：{stage}")
    for path in (source, excel, plan):
        if snapshots[str(path)][2] != _sha_file(path):
            raise RuntimeError(f"输入文件发生意外变化：{path.name}")
    print(f"{stage}: 已保存 {output.name}；旧报告备份：{backup.name if backup else '无'}")
    return {"stage": stage, "count": len(cases), "mapped": mapped,
            "candidates": total, "updated": True}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="只重建单个 Run 的独立 AC 审计缓存；默认只读")
    ap.add_argument("--run-id", required=True, help="真实 Run ID，不使用文件夹昵称")
    ap.add_argument("--apply", action="store_true", help="明确确认重建并备份旧 JSON")
    ap.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parent)
    args = ap.parse_args(argv)
    try:
        root = args.project_root.resolve(strict=True)
        sys.path.insert(0, str(root))
        folder = _resolve_verified_run(root, args.run_id)
        print("Run:", args.run_id, "| folder:", folder.name)
        print("模式：", "生成 V5 sidecar（自动备份旧报告）" if args.apply else "只读预演")
        results = [_refresh_one(folder, args.run_id, "Final", apply=args.apply)]
        if (folder / "UAT_Initial.xlsx").is_file():
            results.append(_refresh_one(folder, args.run_id, "Initial", apply=args.apply))
        print("PASS: 仅当前 Run 的独立审计报告可能更新；Initial/Final Excel、Base 和其他 Run 均未改动。")
        if args.apply:
            print("网页重新打开此 Run，若仍旧显示请完全结束旧 Streamlit 进程并重启。")
        return 0
    except (OSError, RuntimeError, TypeError, ValueError, KeyError, ImportError) as exc:
        print("FAILED:", type(exc).__name__, str(exc))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
