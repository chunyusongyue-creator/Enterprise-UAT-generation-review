"""Reproducible risk-id benchmark; never auto-claims bank-expert correctness."""
from __future__ import annotations
import csv
import json
from pathlib import Path
from typing import Any
from .planner import normalize_requirements
from .validation import extract_case_records


def _get(row: dict, *names: str) -> str:
    for name in names:
        if name in row and row[name] is not None:
            return str(row[name]).strip()
    return ""


def evaluate_candidate(dataset: dict, candidate: Any) -> dict:
    reqs = {x["requirement_id"]: x["source_text"]
            for x in normalize_requirements(dataset.get("requirements", []))}
    gold = dataset.get("gold_scenarios", [])
    if not gold or not isinstance(gold, list):
        raise ValueError("Benchmark 需要非空 gold_scenarios（来自人工标注的风险场景）。")
    gold_keys = {(str(x["requirement_id"]), str(x["risk_id"])) for x in gold}
    critical_keys = {(str(x["requirement_id"]), str(x["risk_id"]))
                     for x in gold if bool(x.get("critical", False))}
    rows = extract_case_records(candidate)
    predicted: set[tuple[str, str]] = set()
    evidence_count = 0
    weak_evidence = 0
    unmapped_count = 0
    for row in rows:
        rid = _get(row, "requirement_id", "Requirement ID", "关联需求")
        risk = _get(row, "risk_id", "bank_risk_id", "risk_category_id")
        if not rid or not risk:
            unmapped_count += 1
        else:
            predicted.add((rid, risk))
        quote = _get(row, "evidence_quote", "source_quote", "requirement_evidence")
        if isinstance(row.get("evidence"), dict):
            quote = str(row["evidence"].get("source_quote") or "")
        if quote and rid in reqs and quote in reqs[rid]:
            evidence_count += 1
        else:
            weak_evidence += 1
    hits = gold_keys & predicted
    critical_hits = critical_keys & predicted
    def ratio(n, d):
        return round(n / d, 4) if d else None
    return {
        "total_cases": len(rows),
        "gold_scenarios": len(gold_keys),
        "risk_id_recall": ratio(len(hits), len(gold_keys)),
        "risk_id_precision": ratio(len(hits), len(predicted)),
        "critical_risk_recall": ratio(len(critical_hits), len(critical_keys)),
        "verbatim_evidence_rate": ratio(evidence_count, len(rows)),
        "missing_or_invalid_evidence": weak_evidence,
        "cases_without_risk_id": unmapped_count,
        "warning": "这是确定性的 risk_id/证据匹配指标；业务事实正确率和可执行性必须再由银行 UAT 专家盲评。",
    }


def compare_groups(dataset: dict, groups: dict[str, Any]) -> dict:
    if len(groups) < 2:
        raise ValueError("消融实验至少需要两个组。")
    return {
        "benchmark_version": "BANK_V1_1.0",
        "groups": {name: evaluate_candidate(dataset, payload) for name, payload in groups.items()},
        "fairness_note": "应统一需求、模型、温度、生成预算和人工 gold；若底层模型不同，须单独说明。",
    }


def write_comparison(report: dict, output_dir: str | Path) -> tuple[Path, Path]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / "benchmark_results.json"
    csv_path = target / "benchmark_results.csv"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    labels = ("group", "total_cases", "gold_scenarios", "risk_id_recall", "risk_id_precision",
              "critical_risk_recall", "verbatim_evidence_rate", "missing_or_invalid_evidence",
              "cases_without_risk_id")
    with csv_path.open("w", newline="", encoding="utf-8-sig") as out:
        writer = csv.DictWriter(out, fieldnames=labels)
        writer.writeheader()
        for label, result in report["groups"].items():
            writer.writerow({"group": label, **{key: result.get(key) for key in labels[1:]}})
    return json_path, csv_path
