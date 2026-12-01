"""BANK_V1 offline-first CLI. Run `python bank_v1.py demo` to test without API."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from bank_uat.planner import load_requirements
from bank_uat.integration import prepare_bank_v1
from bank_uat.validation import validate_cases
from bank_uat.benchmark import compare_groups, write_comparison

ROOT = Path(__file__).resolve().parent


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def _save(path: Path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _run_plan(requirements, output: Path, *, react=False, model="deepseek-v4.1-flash"):
    observations = []
    if react:
        from bank_uat.react import BoundedBankReAct
        result = BoundedBankReAct(requirements, max_tool_rounds=3).run(model=model)
        _save(output / "bank_v1" / "react_tool_trace.json", result)
        observations = result.get("tool_trace", [])
    plan = prepare_bank_v1(requirements, run_dir=output, react_observations=observations)
    print(f"已保存: {output/'bank_v1'/'scenario_plan.json'}")
    print(f"Requirement: {plan['stats']['requirements']}; "
          f"Supported: {plan['stats']['supported_scenarios']}; "
          f"待确认: {plan['stats']['pending_scenarios']}; "
          f"模拟规则冲突: {plan['stats']['mock_conflicts']}")
    return plan


def main():
    parser = argparse.ArgumentParser(description="BANK_V1 模拟中行场景 UAT 研究增强模块")
    sub = parser.add_subparsers(dest="command", required=True)
    demo = sub.add_parser("demo", help="离线演示五项能力中的知识、规划、规则校验、基准测试")
    demo.add_argument("--output", default="bank_v1_demo_output")
    plan = sub.add_parser("plan", help="由 Requirements JSON 生成 Banking Scenario Plan")
    plan.add_argument("--requirements", required=True)
    plan.add_argument("--output", required=True)
    plan.add_argument("--react", action="store_true", help="使用 DeepSeek max Thinking + 最多3轮真实工具调用；产生 API 费用")
    plan.add_argument("--model", default="deepseek-v4.1-flash")
    validate = sub.add_parser("validate", help="对已有 UAT JSON 执行证据/金额检查")
    validate.add_argument("--requirements", required=True)
    validate.add_argument("--cases", required=True)
    validate.add_argument("--output", required=True)
    bench = sub.add_parser("benchmark", help="按人工标注 risk_id 进行消融实验")
    bench.add_argument("--dataset", required=True)
    bench.add_argument("--candidate", nargs="+", required=True, help="至少两个：A=path.json B=path.json")
    bench.add_argument("--output", required=True)
    args = parser.parse_args()
    if args.command == "demo":
        path = Path(args.output)
        requirements = load_requirements(ROOT / "examples" / "requirements_demo.json")
        _run_plan(requirements, path)
        _save(path / "validator_good.json", validate_cases(requirements, _load(ROOT / "examples" / "cases_good.json")))
        _save(path / "validator_bad.json", validate_cases(requirements, _load(ROOT / "examples" / "cases_bad.json")))
        report = compare_groups(_load(ROOT / "examples" / "gold_benchmark.json"), {
            "A_demo_baseline": _load(ROOT / "examples" / "cases_bad.json"),
            "C_BANK_V1_example": _load(ROOT / "examples" / "cases_good.json"),
        })
        write_comparison(report, path)
        print("离线演示完成（未调用真实 API；ReAct 请运行 plan --react）。")
    elif args.command == "plan":
        _run_plan(load_requirements(args.requirements), Path(args.output),
                  react=args.react, model=args.model)
    elif args.command == "validate":
        report = validate_cases(load_requirements(args.requirements), _load(args.cases))
        dest = Path(args.output)
        _save(dest / "bank_v1" / "validation_results.json", report)
        print("检查结果:", report["counts"])
    elif args.command == "benchmark":
        groups = {}
        for item in args.candidate:
            if "=" not in item:
                parser.error("--candidate 必须为 组名=文件路径")
            name, path = item.split("=", 1)
            if not name.strip() or name.strip() in groups:
                parser.error("实验组名称不能为空或重复。")
            groups[name.strip()] = _load(path)
        result = compare_groups(_load(args.dataset), groups)
        paths = write_comparison(result, args.output)
        print("已保存:", *paths)


if __name__ == "__main__":
    main()
