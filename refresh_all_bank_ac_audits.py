"""Bulk rebuild eligible BANK_V1 independent AC audits to V5.

DEFAULT: read-only preview. --apply explicitly enables sidecar JSON writes.

Put this file AND refresh_bank_ac_audit_cache.py in the project's root.
No API calls, no model/Prompt changes, no mutation to original UAT Excel.

Usage:
    python refresh_all_bank_ac_audits.py
    python refresh_all_bank_ac_audits.py --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from refresh_bank_ac_audit_cache import _audit_signature, _refresh_one


def _json_or_none(path: Path):
    if not path.is_file() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None


def _is_up_to_date(folder: Path, stage: str) -> bool:
    source = folder / "Requirements_Base.json"
    excel = folder / ("UAT_" + stage + ".xlsx")
    output = folder / "bank_v1" / (stage.lower() + "_evidence_audit.json")
    current = _json_or_none(output)
    if not current:
        return False
    try:
        return (current.get("schema_version") == "BANK_V1_EVIDENCE_AUDIT_V5"
                and current.get("input_signature") == _audit_signature(source, excel)
                and isinstance(current.get("case_results"), list)
                and bool(current["case_results"])
                and all("candidate_acceptance_criteria" in row for row in current["case_results"]
                        if isinstance(row, dict)))
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _eligible(folder: Path) -> tuple[bool, str]:
    if folder.is_symlink() or (folder / "bank_v1").is_symlink():
        return False, "包含符号链接"
    required = [folder / "Requirements_Base.json",
                folder / "UAT_Final.xlsx",
                folder / "bank_v1" / "scenario_plan.json"]
    if any(not p.is_file() or p.is_symlink() for p in required):
        return False, "缺少 Base / Final Excel / BANK_V1 Planner 文件（非适用 Run 或历史文件不完整）"
    return True, ""


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="所有符合条件的 BANK_V1 历史 Run，V4/V3→V5；默认只读预览")
    parser.add_argument("--apply", action="store_true", help="实际更新独立审计 JSON；会自动备份旧报告")
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parent,
                        help="项目根目录，默认为本脚本所在目录")
    args = parser.parse_args(argv)

    root = args.project_root.resolve()
    if not (root / "app.py").is_file() or not (root / "bank_uat" / "validation.py").is_file():
        print("ERROR: 项目根目录未找到 app.py 或 bank_uat/validation.py；不会修改任何文件。")
        return 2
    sys.path.insert(0, str(root))
    try:
        from src.uat_chat.run_identity import scan_run_locations, verified_folder_id
        from bank_uat.validation import audit_case_evidence
    except (OSError, ImportError) as exc:
        print("ERROR: 无法导入项目 Run 身份校验或 Validator：", type(exc).__name__, exc)
        return 2
    if not callable(audit_case_evidence):
        print("ERROR: 当前 Validator 不支持 V5 AC 追溯。")
        return 2
    runs = root / "data" / "output" / "runs"
    if not runs.is_dir() or runs.is_symlink():
        print("ERROR: 没有安全的历史 Run 目录：", runs)
        return 2

    locations, duplicates = scan_run_locations(runs)
    duplicate_ids = {x.run_id for x in duplicates}
    stats = Counter()
    print("=" * 75)
    print("BANK_V1 历史 AC 审计批量升级至 V5")
    print("项目：", root)
    print("模式：", "实际更新（旧报告自动备份）" if args.apply else "只读预览（不会写任何文件）")
    print("识别到 Run：", len(locations), "| 存在重复 Run ID：", len(duplicate_ids))
    print("=" * 75)

    for loc in sorted(locations, key=lambda x: (x.run_id, x.folder.name)):
        run_id, folder = loc.run_id, loc.folder
        if run_id in duplicate_ids:
            print(f"[SKIP_DUPLICATE] {run_id} | 发现重复 Run 身份，全部跳过")
            stats["skipped_duplicate"] += 1
            continue
        if verified_folder_id(runs, folder) != run_id or folder.parent.resolve() != runs.resolve():
            print(f"[SKIP_IDENTITY] {run_id} | 身份核验失败")
            stats["skipped_identity"] += 1
            continue
        ok, reason = _eligible(folder)
        if not ok:
            print(f"[SKIP_NOT_APPLICABLE] {run_id} | {reason}")
            stats["skipped_ineligible"] += 1
            continue

        pending = []
        for stage in ("Final", "Initial"):
            excel = folder / ("UAT_" + stage + ".xlsx")
            if not excel.is_file() or excel.is_symlink():
                continue
            if not _is_up_to_date(folder, stage):
                pending.append(stage)
        if not pending:
            print(f"[ALREADY_V5] {run_id} | Final/可用 Initial 报告及输入签名均有效")
            stats["already_v5"] += 1
            continue

        print(f"\n[RUN] {run_id} | 文件夹={folder.name} | 待处理={','.join(pending)}")
        stats["eligible_runs"] += 1
        for stage in pending:
            try:
                result = _refresh_one(folder, run_id, stage, apply=args.apply)
                if result.get("updated"):
                    stats["updated_reports"] += 1
                else:
                    stats["preview_reports" if not args.apply else "unchanged_reports"] += 1
                stats["mapped_cases"] += result.get("mapped", 0)
                stats["ac_candidates"] += result.get("candidates", 0)
            except (OSError, RuntimeError, TypeError, ValueError, KeyError, ImportError) as exc:
                print(f"[FAIL] {run_id} / {stage}: {type(exc).__name__}: {exc}")
                stats["failed_reports"] += 1
                # An invalid report must not stop processing OTHER valid Runs.

    print("\n" + "=" * 75)
    for label in ("eligible_runs", "already_v5", "updated_reports", "preview_reports",
                  "unchanged_reports", "mapped_cases", "ac_candidates", "skipped_ineligible",
                  "skipped_duplicate", "skipped_identity", "failed_reports"):
        print(f"{label}: {stats[label]}")
    if not args.apply:
        print("只读预览完成。需要真正升级时运行：python refresh_all_bank_ac_audits.py --apply")
    else:
        print("仅更改符合条件的 bank_v1/*_evidence_audit.json；原始 Excel/聊天/评分不变。")
        print("完全关闭旧 Streamlit 进程并重启后，重新打开历史 Run 查看。")
    return 1 if stats["failed_reports"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
