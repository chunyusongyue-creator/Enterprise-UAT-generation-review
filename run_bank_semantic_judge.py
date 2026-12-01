"""Run the semantic case->AC judge against an existing Run (read-only on data).

Usage (from the project root, same virtualenv as the app):

    python run_bank_semantic_judge.py data/output/runs/20261107_011101
    python run_bank_semantic_judge.py <run_dir> --model glm-5.3
    python run_bank_semantic_judge.py <run_dir> --dry-run       # 只打印 Prompt，不调用模型
    python run_bank_semantic_judge.py <run_dir> --force         # 覆盖已有判断

The Run itself is never modified apart from the ``bank_v1/semantic_judge.json``
sidecar. The judge model defaults to the model recorded in the Run's own
``experiment_config.json``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Same key source as the Streamlit app; never hard-code a credential here.
try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover - dotenv is in requirements.txt
    pass

from bank_uat.semantic_judge import (  # noqa: E402
    STATUS_FAIL, STATUS_PARTIAL, STATUS_PASS, STATUS_PENDING,
    ac_catalogue, build_judge_prompt,
)
from bank_uat.semantic_runner import (  # noqa: E402
    case_file_for_run, default_model_for_run, judge_and_write,
    load_cases_from_xlsx, load_deterministic_audit, load_requirements,
)


def _short(text: str, limit: int = 60) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def print_table(payload: dict, old: dict | None) -> None:
    old_status = {}
    if isinstance(old, dict):
        for row in old.get("case_results", []) or []:
            old_status[str(row.get("case_id"))] = row.get("status")
    print()
    print(f"{'案例':<12}{'需求':<9}{'旧判定':<15}{'语义判定':<10}{'对应AC':<18}{'声明AC':<10}{'一致':<8}依据")
    print("-" * 130)
    for row in payload.get("case_results", []):
        previous = old_status.get(str(row["case_id"]), "-")
        print(
            f"{_short(row['case_id'], 11):<12}"
            f"{_short(row['requirement_id'], 8):<9}"
            f"{_short(previous, 14):<15}"
            f"{row['status']:<10}"
            f"{_short(','.join(row['matched_acs']) or '—', 17):<18}"
            f"{_short(','.join(row['declared_acs']) or '—', 9):<10}"
            f"{row['declared_vs_judged']:<8}"
            f"{_short(row['case_basis'], 42)}"
        )
    print("-" * 130)
    counts = payload.get("counts") or {}
    print(f"合计：符合 {counts.get(STATUS_PASS, 0)} · 基本符合 {counts.get(STATUS_PARTIAL, 0)} · "
          f"不符合 {counts.get(STATUS_FAIL, 0)} · 待人工 {counts.get(STATUS_PENDING, 0)}")
    if payload.get("deterministic_override_applied"):
        print(f"其中 {payload['deterministic_override_applied']} 条被确定性规则强制判不符合（金额越界等硬错）")


def main() -> int:
    parser = argparse.ArgumentParser(description="BANK_V1 语义判断：案例是否真的验证了对应 AC")
    parser.add_argument("run_dir", help="历史 Run 目录，例如 data/output/runs/20261107_011101")
    parser.add_argument("--model", default="",
                        help="判断用模型；默认沿用该 Run 的 experiment_config.json")
    parser.add_argument("--dry-run", action="store_true", help="只打印 Prompt 与统计，不调用模型")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的 semantic_judge.json")
    parser.add_argument("--no-merge", action="store_true", help="不与确定性规则合并（仅看模型判断）")
    args = parser.parse_args()

    run_dir = Path(args.run_dir).resolve()
    if not run_dir.is_dir():
        print(f"找不到 Run 目录：{run_dir}", file=sys.stderr)
        return 2

    case_path = case_file_for_run(run_dir)
    if case_path is None:
        print(f"{run_dir} 下没有 UAT_Final.xlsx / UAT_Initial.xlsx", file=sys.stderr)
        return 2

    try:
        requirements = load_requirements(run_dir)
        cases = load_cases_from_xlsx(case_path)
    except (OSError, ValueError, UnicodeError) as exc:
        print(f"读取失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    if not cases:
        print(f"{case_path.name} 中没有读到任何案例", file=sys.stderr)
        return 2

    model = args.model.strip() or default_model_for_run(run_dir)
    catalogue = ac_catalogue(requirements)
    print(f"Run        : {run_dir.name}")
    print(f"案例文件   : {case_path.name}（{len(cases)} 条）")
    print(f"需求       : {len(catalogue)} 条，AC 共 {sum(len(v) for v in catalogue.values())} 条")
    print(f"判断模型   : {model}（与本 Run 生成模型一致）")

    if args.dry_run:
        prompt = build_judge_prompt(requirements, cases, catalogue)
        print(f"Prompt 字符数：{len(prompt)}")
        print("\n----- Prompt -----\n")
        print(prompt)
        return 0

    if not any(catalogue.values()):
        print("\n该 Run 的原始需求里没有验收条件（acceptance_criteria 为空），"
              "无法做 AC 语义判断；未写入任何文件。", file=sys.stderr)
        return 3

    from src.llm.client_factory import create_llm_client

    client = create_llm_client(backend="direct_api", model=model, timeout=300)
    status = judge_and_write(
        run_dir, requirements, cases, model=model, client=client,
        deterministic=None if args.no_merge else load_deterministic_audit(run_dir),
        case_file=case_path.name, force=args.force)

    if status.get("status") != "WRITTEN":
        print(f"\n未写入：{status.get('status')} — {status.get('reason')}", file=sys.stderr)
        return 4 if status.get("status") == "SKIPPED_EXISTS" else 3

    payload = json.loads(Path(status["path"]).read_text(encoding="utf-8"))
    print(f"\n报告已写入：{status['path']}")
    print_table(payload, load_deterministic_audit(run_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
