# -*- coding: utf-8 -*-
"""AC 覆盖率：被案例覆盖的验收条件比例（只读本 Run 的两份文件）。"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"


def _parse_markers(ac_ref):
    """与 app._uat_parse_ac_markers 行为一致。"""
    import re as _re
    markers = []
    for label in _re.split(r"[、,，;；]", str(ac_ref or "")):
        match = _re.search(r"(\d{1,4})", label)
        if match and match.group(1) not in markers:
            markers.append(match.group(1))
    return markers

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load(*names):
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    fns = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    ns = {"Path": Path, "json": json, "re": __import__("re"),
          "_uat_parse_ac_markers": _parse_markers}
    for name in names:
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fns[name]],
                                                          type_ignores=[])),
                     str(APP), "exec"), ns)
    return ns


class AcCoverageTests(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / ".tmp_ac_cov"
        shutil.rmtree(self.folder, ignore_errors=True)
        (self.folder / "bank_v1").mkdir(parents=True)
        (self.folder / "Requirements_Base.json").write_text(json.dumps({
            "requirements": [{
                "requirement_id": "REQ-001",
                "description": "transfer",
                "acceptance_criteria": ["1. A creates", "2. B pending", "3. C fails"],
            }],
        }, ensure_ascii=False), encoding="utf-8")
        self.ns = _load("_uat_bank_load_requirement_index", "_uat_bank_ac_coverage")
        self.addCleanup(shutil.rmtree, str(self.folder), True)

    def _write_refs(self, cases):
        (self.folder / "bank_v1" / "ac_ref.json").write_text(json.dumps(
            {"schema_version": "x", "cases": cases}, ensure_ascii=False),
            encoding="utf-8")

    def test_01_counts_distinct_acs(self):
        self._write_refs({
            "AI-TC-001": {"requirement_id": "REQ-001", "ac_ref": "原文第1条、原文第2条"},
            "AI-TC-002": {"requirement_id": "REQ-001", "ac_ref": "原文第2条"},
        })
        coverage = self.ns["_uat_bank_ac_coverage"](self.folder, self.folder.name)
        self.assertEqual(coverage["total"], 3)
        self.assertEqual(coverage["covered"], 2, "重复引用同一条 AC 只算一次")
        self.assertAlmostEqual(coverage["ratio"], 2 / 3)

    def test_02_unknown_marker_is_ignored(self):
        self._write_refs({
            "AI-TC-001": {"requirement_id": "REQ-001", "ac_ref": "原文第9条"},
        })
        coverage = self.ns["_uat_bank_ac_coverage"](self.folder, self.folder.name)
        self.assertEqual(coverage["covered"], 0)
        self.assertEqual(coverage["uncited_cases"], 1)

    def test_03_no_ac_ref_means_zero_not_crash(self):
        coverage = self.ns["_uat_bank_ac_coverage"](self.folder, self.folder.name)
        self.assertEqual((coverage["covered"], coverage["total"]), (0, 3))

    def test_04_metric_is_rendered_in_summary(self):
        source = APP.read_text(encoding="utf-8")
        self.assertIn("_uat_bank_ac_coverage", source)
        self.assertIn("AC 覆盖率", source)


    def test_05_merged_requirement_wins_when_user_supplied_content(self):
        # 用户补充过需求时，AC 统计必须按合并版计算。
        (self.folder / "Requirements_With_Clarifications.json").write_text(json.dumps({
            "requirements": [{
                "requirement_id": "REQ-001",
                "description": "transfer\n\n【业务澄清（人工确认，来自本 Run 的补充问答）】\n- 必须拒绝",
                "acceptance_criteria": ["1. A creates", "2. B pending", "3. C fails",
                                        "4. D notified"],
            }],
        }, ensure_ascii=False), encoding="utf-8")
        self._write_refs({
            "AI-TC-001": {"requirement_id": "REQ-001", "ac_ref": "原文第1条"},
        })
        coverage = self.ns["_uat_bank_ac_coverage"](self.folder, self.folder.name)
        self.assertEqual(coverage["total"], 4, "分母必须来自合并版需求")

    def test_06_auto_metrics_are_computed_without_human_input(self):
        source = APP.read_text(encoding="utf-8")
        for label in ("_uat_bank_auto_metrics", "字段完整率",
                      "（非可执行性验证）", "AC 归属有效", "未覆盖 AC"):
            self.assertIn(label, source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
