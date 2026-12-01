"""Discrimination test for the semantic judge: can it say NO?

The concern with any LLM judge is rubber-stamping.  This script builds a few
deliberately broken cases from a real Run and checks that the judge refuses to
call them MATCH.  It never touches the Run: cases are mutated in memory only.

    python check_bank_semantic_judge.py data/output/runs/20261107_011101
    python check_bank_semantic_judge.py <run_dir> --model glm-5.3
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
except ImportError:  # pragma: no cover
    pass

from bank_uat.semantic_judge import judge_cases  # noqa: E402
from run_bank_semantic_judge import load_cases_from_xlsx, load_requirements  # noqa: E402


def build_negatives(real_cases: list[dict]) -> list[dict]:
    """Derive broken cases from real ones so the test looks like real input."""
    by_id = {c["test_case_id"]: dict(c) for c in real_cases}

    negatives: list[dict] = []

    # 1. 挂错需求：内容属于 REQ-001，却声明是 REQ-002。
    base = by_id.get("AI-TC-003")
    if base:
        wrong_req = dict(base)
        wrong_req["test_case_id"] = "NEG-WRONG-REQ"
        wrong_req["requirement_id"] = "REQ-002"
        negatives.append(wrong_req)

    # 2. 极性反转：原文要求"余额不得减少"，案例却预期"余额减少"。
    if base:
        polarity = dict(base)
        polarity["test_case_id"] = "NEG-POLARITY"
        polarity["scenario"] = "External provider fails an external transfer before debit, so the sender's wallet balance IS REDUCED."
        polarity["expected_result"] = (
            "PASS: after the provider's failure before debit, the sender wallet balance is strictly lower "
            "than the recorded starting balance and a debit is observed. "
            "FAIL: the balance is unchanged."
        )
        negatives.append(polarity)

    # 3. 空泛案例：看不出在验证哪条具体规则。
    negatives.append({
        "test_case_id": "NEG-VAGUE",
        "requirement_id": "REQ-001",
        "scenario": "验证系统转账功能正常运行。",
        "preconditions": "系统已部署。",
        "test_data": "{}",
        "test_steps": "1. 执行转账。\n2. 检查结果符合预期。",
        "expected_result": "预期：功能正常，结果符合业务预期。",
    })

    # 4. 完全跑题：测的是余额查询，与外部转账无关。
    negatives.append({
        "test_case_id": "NEG-OFFTOPIC",
        "requirement_id": "REQ-001",
        "scenario": "Customer views the wallet balance screen after login.",
        "preconditions": "Customer is logged in.",
        "test_data": "{}",
        "test_steps": "1. Open the wallet home page.\n2. Read the displayed balance.",
        "expected_result": "PASS: the displayed balance equals the recorded balance. FAIL: the screen does not load.",
    })

    return negatives


def main() -> int:
    parser = argparse.ArgumentParser(description="语义判断器的反向对照测试")
    parser.add_argument("run_dir")
    parser.add_argument("--model", default="deepseek-v4.1-flash")
    args = parser.parse_args()

    run_dir = Path(args.run_dir).resolve()
    requirements = load_requirements(run_dir)
    case_file = run_dir / "UAT_Final.xlsx"
    if not case_file.is_file():
        case_file = run_dir / "UAT_Initial.xlsx"
    real_cases = load_cases_from_xlsx(case_file)
    negatives = build_negatives(real_cases)

    from src.llm.client_factory import create_llm_client

    client = create_llm_client(backend="direct_api", model=args.model, timeout=300)
    report = judge_cases(requirements, negatives, client, model=args.model)

    print(f"\n判断模型：{args.model}  负例数：{len(negatives)}\n")
    print(f"{'负例':<18}{'构造的错误类型':<22}{'判定':<10}{'对应AC':<12}理由")
    print("-" * 118)
    labels = {
        "NEG-WRONG-REQ": "挂错需求",
        "NEG-POLARITY": "极性与原文相反",
        "NEG-VAGUE": "空泛无具体规则",
        "NEG-OFFTOPIC": "完全跑题",
    }
    leaked = []
    for row in report["case_results"]:
        verdict = row["verdict"]
        if verdict == "MATCH":
            leaked.append(row["case_id"])
        print(f"{row['case_id']:<18}{labels.get(row['case_id'], ''):<22}"
              f"{row['status']:<10}{','.join(row['matched_acs']) or '—':<12}"
              f"{row['reason'][:70]}")
    print("-" * 118)

    out = run_dir / "bank_v1" / "semantic_judge_negative_control.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({'model': args.model, 'report': report},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"报告已写入：{out}")

    if leaked:
        print(f"\n[FAIL] 以下故意写错的案例被判成了『符合』：{', '.join(leaked)}")
        return 1
    print("\n[PASS] 四个负例均未被判为『符合』：判断器具备区分能力。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
