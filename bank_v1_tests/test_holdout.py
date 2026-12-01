# -*- coding: utf-8 -*-
"""隔离验收候选集执行器（Holdout candidate）：只报告，不为通过而改生产代码。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.knowledge import (  # noqa: E402
    extract_explicit_thresholds, extract_variable_constraints,
)
from bank_uat.planner import plan_requirements  # noqa: E402
from bank_uat.validation import audit_case_evidence  # noqa: E402

from bank_v1_tests.holdout_benchmark import ITEMS  # noqa: E402


def _threshold(text, key):
    field = "min_transfer_amount" if key == "min" else "max_transfer_amount"
    found = extract_explicit_thresholds(text).get(field)
    if not found:
        return None
    return (found["value"], found["currency"], found["scope"], found["boundary"])


def _check(text, gold):
    if gold is None:
        return None
    if gold[0] == "variable":
        scopes = {item["scope"] for item in extract_variable_constraints(text)}
        return gold[1] in scopes
    return _threshold(text, gold[0]) == gold[1:]


def run_holdout():
    base_ok = base_total = 0
    para_ok = para_total = 0
    contrast_ok = contrast_total = 0
    candidate_ok = candidate_total = 0
    items = []
    for item_id, domain, base, p1, p2, contrast, gold_base, gold_contrast in ITEMS:
        base_result = _check(base, gold_base)
        if base_result is not None:
            base_total += 1
            base_ok += int(base_result)
        for variant in (p1, p2):
            result = _check(variant, gold_base)
            if result is None:
                continue
            para_total += 1
            para_ok += int(result)
        contrast_result = _check(contrast, gold_contrast)
        if contrast_result is not None:
            contrast_total += 1
            contrast_ok += int(contrast_result)
        plan = plan_requirements([{"requirement_id": item_id, "description": base,
                                   "acceptance_criteria": []}])
        candidate_total += 1
        candidate_ok += int(bool(plan["requirements"][0]["scenario_candidates"]))
        items.append({"id": item_id, "domain": domain, "base": base_result,
                      "contrast": contrast_result, "candidates":
                          len(plan["requirements"][0]["scenario_candidates"])})
    return {
        "items": items,
        "base_accuracy": (base_ok, base_total),
        "paraphrase_consistency": (para_ok, para_total),
        "contrast_accuracy": (contrast_ok, contrast_total),
        "planner_candidate_coverage": (candidate_ok, candidate_total),
    }


class HoldoutCandidate(unittest.TestCase):
    def test_00_report(self):
        report = run_holdout()
        metrics = {key: (f"{value[0]}/{value[1]}" if isinstance(value, tuple) else value)
                   for key, value in report.items() if key != "items"}
        print("HOLDOUT_METRICS", metrics)
        self.assertEqual(report["planner_candidate_coverage"][0],
                         report["planner_candidate_coverage"][1],
                         "Planner 应为每条需求至少产生候选")
        # 只在隔离集上检查“没有明显错误”，不按失败样本回头改生产代码。
        ok, total = report["contrast_accuracy"]
        self.assertGreaterEqual(ok / total if total else 0, 0.80)


if __name__ == "__main__":
    unittest.main(verbosity=2)
