"""Bank risk benchmark for the independent evaluation page, NOT the generator.

Only a human-authored, dataset-bound Gold Standard supplies risk IDs and
matching rules. No LLM calls; no inference of risk IDs from mock BOC knowledge.
All outputs are sidecars; never change existing 100-point scores or UAT Excel.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from pathlib import Path
from typing import Any

VERSION = "BANK_RISK_GOLD_V1"
CASE_FIELDS = ("scenario", "test_steps", "expected_result")
EVIDENCE_FIELDS = ("title", "description", "requirement_type", "preconditions",
                   "business_process", "business_rules", "inputs", "outputs",
                   "normal_scenarios", "exception_scenarios", "acceptance_criteria",
                   "source_section")


def _text(value: Any) -> str:
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)
    return "" if value is None else str(value)


def _norm(value: Any) -> str:
    return re.sub(r"\s+", "", _text(value).casefold())


def _source_requirements(requirements: Any) -> dict[str, dict]:
    if isinstance(requirements, dict) and "requirements" in requirements:
        requirements = requirements["requirements"]
    if isinstance(requirements, list):
        requirements = {str(item.get("requirement_id", "")).upper(): item
                        for item in requirements if isinstance(item, dict)}
    if not isinstance(requirements, dict):
        return {}
    return {str(k).strip().upper(): v for k, v in requirements.items()
            if isinstance(v, dict) and str(k).strip()}


def requirement_fingerprint(requirements: Any) -> str:
    """Stable across source file names, Run IDs, and Prompt/model versions.

    Input must be the authoritative Base requirement mapping/snapshot whenever
    available; don't hash an AI-enhanced copy instead of a supplied Base.
    """
    rows = _source_requirements(requirements)
    normalized = [{"requirement_id": rid, **{
        key: _text(row.get(key, "")) for key in EVIDENCE_FIELDS}}
        for rid, row in sorted(rows.items())]
    if not normalized:
        raise ValueError("无法生成 Gold 指纹：缺少有效 Requirement。")
    raw = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def blank_gold_template(requirements: Any) -> dict:
    rows = _source_requirements(requirements)
    return {
        "schema": VERSION,
        "requirement_fingerprint": requirement_fingerprint(rows),
        "dataset_note": "人工标注模板；非中国银行真实规范。仅在同一套原始需求上使用。",
        "requirement_ids": sorted(rows),
        "risks": [],
        "instructions": {
            "required_risk_fields": ["requirement_id", "risk_id", "gold_expected", "critical", "evidence_quote", "match_rules"],
            "match_rules_example": [{"all": ["重复提交"], "any": ["拦截", "拒绝"], "none": ["允许重复"]}],
            "note": "人工为每项风险定义唯一 Risk ID、正例/负例、引自本次 Base Requirement 的证据原句和匹配短语。不要直接把示例当作标准答案。",
        },
    }


def _matches(text: str, rule: dict) -> bool:
    all_terms = rule.get("all", [])
    any_terms = rule.get("any", [])
    not_terms = rule.get("none", [])
    if any(not isinstance(v, list) for v in (all_terms, any_terms, not_terms)):
        return False
    if not all_terms and not any_terms:
        return False
    terms = all_terms + any_terms + not_terms
    if any(not isinstance(v, str) or len(_norm(v)) < 2 for v in terms):
        return False
    return (all(_norm(x) in text for x in all_terms)
            and (not any_terms or any(_norm(x) in text for x in any_terms))
            and all(_norm(x) not in text for x in not_terms))


def _metric(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def unavailable(status: str, *, note: str, fp: str | None = None) -> dict:
    return {"version": VERSION, "status": status,
            "risk_recall": None, "risk_precision": None,
            "critical_risk_recall": None, "evidence_rate": None,
            "mapped_cases": 0, "unmapped_cases": None,
            "requirement_fingerprint": fp,
            "warnings": [note], "case_risk_mappings": []}


def evaluate_bank_risks(cases: Any, requirements: Any, gold: dict | None) -> dict:
    """No model, no random semantic ID assignment, no implicit Gold matching.

    Precision measures matches to human-approved positive *and negative* risk
    catalogue entries. Without negative controls it may be optimistic; report it.
    Evidence rate counts verified human evidence anchors for matched risk pairs;
    it is NOT a model assessment of expected-result business correctness.
    """
    sources = _source_requirements(requirements)
    fingerprint = requirement_fingerprint(sources)
    if gold is None:
        return unavailable("N/A_NO_GOLD", note="N/A（缺少人工标准答案）。原有 100 分评分不受影响。", fp=fingerprint)
    if not isinstance(gold, dict) or gold.get("schema") != VERSION:
        return unavailable("N/A_INVALID_GOLD", note="Gold Standard 格式错误，必须使用 BANK_RISK_GOLD_V1 模板。", fp=fingerprint)
    if gold.get("requirement_fingerprint") != fingerprint:
        return unavailable("N/A_GOLD_MISMATCH", note="Gold 与本次 Base Requirement 指纹不一致，禁止跨需求评分。", fp=fingerprint)
    risks = gold.get("risks", [])
    if not isinstance(risks, list) or not risks:
        return unavailable("N/A_EMPTY_GOLD", note="Gold 尚无人工标注风险；请补充 Risk ID、证据和匹配规则。", fp=fingerprint)
    catalogue = {}
    warnings = []
    missing_rules = []
    for i, risk in enumerate(risks, 1):
        if not isinstance(risk, dict):
            return unavailable("N/A_INVALID_GOLD", note=f"第 {i} 项风险必须为 JSON object。", fp=fingerprint)
        rid = str(risk.get("requirement_id", "")).strip().upper()
        risk_id = str(risk.get("risk_id", "")).strip()
        key = (rid, risk_id)
        if not rid or not risk_id or rid not in sources or key in catalogue:
            return unavailable("N/A_INVALID_GOLD", note=f"第 {i} 项 Risk ID 重复、空白或不属于本次 Requirement。", fp=fingerprint)
        if not isinstance(risk.get("gold_expected"), bool) or not isinstance(risk.get("critical"), bool):
            return unavailable("N/A_INVALID_GOLD", note=f"第 {i} 项 gold_expected 和 critical 必须显式设为 true/false。", fp=fingerprint)
        rules = risk.get("match_rules")
        if (not isinstance(rules, list) or not rules
                or not all(isinstance(r, dict) and (r.get("all") or r.get("any"))
                           and all(isinstance(v, list) for v in (r.get("all", []), r.get("any", []), r.get("none", [])))
                           and all(isinstance(term, str) and len(_norm(term)) >= 2
                                   for terms in (r.get("all", []), r.get("any", []), r.get("none", []))
                                   for term in terms)
                           for r in rules)):
            missing_rules.append(f"{rid}/{risk_id}")
        quote = str(risk.get("evidence_quote") or "").strip()
        source_text = "\n".join(_text(sources[rid].get(k, "")) for k in EVIDENCE_FIELDS)
        quote_verified = bool(quote and _norm(quote) in _norm(source_text))
        catalogue[key] = {"risk": risk, "rules": rules if isinstance(rules, list) else [],
                          "quote_verified": quote_verified, "quote": quote}
        if not quote_verified:
            warnings.append(f"Gold {rid}/{risk_id} 的 evidence_quote 未能在原始 Requirement 中核验。")

    if missing_rules:
        return unavailable("N/A_RISK_RULES_MISSING", note="人工 Risk ID 缺少可验证匹配规则：" + ", ".join(missing_rules), fp=fingerprint)
    gold_keys = {k for k, item in catalogue.items() if item["risk"]["gold_expected"]}
    if not gold_keys:
        return unavailable("N/A_EMPTY_POSITIVE_GOLD", note="Gold 没有 gold_expected=true 的风险。", fp=fingerprint)
    critical_keys = {k for k in gold_keys if catalogue[k]["risk"]["critical"]}

    candidates = cases.get("test_cases", []) if isinstance(cases, dict) else cases
    if not isinstance(candidates, list):
        candidates = []
    predicted = set()
    mappings = []
    unmapped = []
    for i, row in enumerate(candidates, 1):
        if not isinstance(row, dict):
            continue
        case_id = str(row.get("test_case_id") or row.get("case_id") or f"CASE-{i}")
        id_text = str(row.get("requirement_id") or "")
        req_ids = set(re.findall(r"REQ-\d+", id_text.upper()))
        if not req_ids:
            unmapped.append(case_id)
            continue
        body = _norm("\n".join(_text(row.get(field, "")) for field in CASE_FIELDS))
        case_matches = []
        for key, item in catalogue.items():
            if key[0] not in req_ids:
                continue
            if any(_matches(body, rule) for rule in item["rules"]):
                predicted.add(key)
                case_matches.append({"requirement_id": key[0], "risk_id": key[1],
                                     "human_rule_matched": True,
                                     "source_evidence_verified": item["quote_verified"]})
        if case_matches:
            mappings.append({"case_id": case_id, "risk_mappings": case_matches})
        else:
            unmapped.append(case_id)
    correct = predicted & gold_keys
    false_positive = predicted - gold_keys
    evidence_verified = sum(1 for k in predicted if catalogue[k]["quote_verified"])
    if unmapped:
        warnings.append(f"风险映射不足：{len(unmapped)} 条案例未匹配人工规则。未映射不代表案例质量差。")
    if not predicted:
        warnings.append("未得到任何有效 Risk ID 映射；风险召回/精确/证据指标为 N/A，不视为模型错误。")
    if not any(not item["risk"]["gold_expected"] for item in catalogue.values()):
        warnings.append("Gold 未设置负例风险（gold_expected=false）；Precision 可能偏乐观。")
    if any(not item["quote_verified"] for item in catalogue.values()):
        warnings.append("部分 Gold 证据缺失或无法核验；Evidence Rate 仅表示人工证据锚定，不能代表业务正确率。")
    status = "COMPLETE" if predicted and not unmapped and all(item["quote_verified"] for item in catalogue.values()) else "PARTIAL_MAPPING" if predicted else "N/A_UNMAPPED"
    return {
        "version": VERSION, "status": status,
        "risk_recall": _metric(len(correct), len(gold_keys)) if predicted else None,
        "risk_precision": _metric(len(correct), len(predicted)) if predicted else None,
        "critical_risk_recall": _metric(len(critical_keys & predicted), len(critical_keys)) if predicted else None,
        "evidence_rate": _metric(evidence_verified, len(predicted)) if predicted else None,
        "requirement_fingerprint": fingerprint,
        "total_cases": len(candidates), "mapped_cases": len(mappings),
        "unmapped_cases": len(unmapped), "unmapped_case_ids": unmapped,
        "gold_positive_risks": len(gold_keys), "gold_critical_risks": len(critical_keys),
        "predicted_risks": len(predicted), "true_positive_risks": len(correct),
        "false_positive_risks": len(false_positive),
        "warnings": warnings, "case_risk_mappings": mappings,
        "metric_note": "风险映射仅来自人工 Gold 的 match_rules；Evidence Rate 为人工原文证据锚定率，不是案例业务正确率。",
    }


def write_bank_benchmark(report: dict, run_dir: str | Path) -> tuple[Path, Path]:
    """Only separate scoring-run files. Never modifies evaluation_results.json."""
    root = Path(run_dir)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / "bank_benchmark_results.json"
    csv_path = root / "bank_benchmark_results.csv"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    fields = ("status", "generation_model", "generator_prompt_version", "risk_recall",
              "risk_precision", "critical_risk_recall", "evidence_rate",
              "total_cases", "mapped_cases", "unmapped_cases", "gold_positive_risks")
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        writer.writerow({field: report.get(field) for field in fields})
    return json_path, csv_path


def read_gold(raw: bytes) -> dict:
    result = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError("Gold Standard 须为 JSON object。")
    return result
