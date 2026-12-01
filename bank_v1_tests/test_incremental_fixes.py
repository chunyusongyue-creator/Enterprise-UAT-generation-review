# -*- coding: utf-8 -*-
"""增量修复的离线验证：质量摘要、生成后缺口、澄清指纹、Issue Controller 接线。"""
from __future__ import annotations

import ast
import json
import shutil
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
MAIN = ROOT / "ai_main.py"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.clarifications import filter_clarifications  # noqa: E402


def _load(*names):
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    fns = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    ns = {"Path": Path, "json": json, "re": __import__("re")}
    for name in names:
        exec(compile(ast.fix_missing_locations(ast.Module(body=[fns[name]],
                                                          type_ignores=[])),
                     str(APP), "exec"), ns)
    return ns


class ClarificationFingerprintTests(unittest.TestCase):
    PAYLOAD = {"input_sha256": "abc123", "approved": True,
               "by_requirement": {"REQ-001": [
                   {"question": "q", "answer": "a", "approved": True,
                    "validation": {"status": "ANSWERED_VALID",
                                   "reason": "test fixture"}}]}}

    def test_01_same_document_is_accepted(self):
        by_requirement, report = filter_clarifications(
            self.PAYLOAD, input_sha256="abc123", requirement_ids=["REQ-001"])
        self.assertEqual(list(by_requirement), ["REQ-001"])
        self.assertEqual(report["accepted"], 1)

    def test_02_other_document_is_rejected(self):
        by_requirement, report = filter_clarifications(
            self.PAYLOAD, input_sha256="different", requirement_ids=["REQ-001"])
        self.assertEqual(by_requirement, {})
        self.assertIn("指纹不一致", " ".join(report["reasons"]))

    def test_03_missing_fingerprint_is_rejected(self):
        payload = {"by_requirement": self.PAYLOAD["by_requirement"]}
        by_requirement, report = filter_clarifications(
            payload, input_sha256="abc123", requirement_ids=["REQ-001"])
        self.assertEqual(by_requirement, {})
        self.assertTrue(report["reasons"])

    def test_04_unknown_requirement_is_rejected(self):
        payload = {"input_sha256": "abc123",
                   "by_requirement": {"REQ-999": [{"answer": "a", "approved": True}]}}
        by_requirement, report = filter_clarifications(
            payload, input_sha256="abc123", requirement_ids=["REQ-001"])
        self.assertEqual(by_requirement, {})
        self.assertIn("未知 Requirement", " ".join(report["reasons"]))


class PostGenerationGapTests(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / ".tmp_post_gap"
        shutil.rmtree(self.folder, ignore_errors=True)
        (self.folder / "bank_v1").mkdir(parents=True)
        self.addCleanup(shutil.rmtree, str(self.folder), True)
        self.ns = _load("_uat_run_post_generation_gaps")

    def test_10_missing_file_returns_none_not_zero(self):
        self.assertIsNone(self.ns["_uat_run_post_generation_gaps"](self.folder))

    def test_11_reads_required_fields(self):
        (self.folder / "bank_v1" / "requirement_gaps_v2.json").write_text(json.dumps({
            "gap_report": {"requirements": [{
                "requirement_id": "REQ-002",
                "gaps": [{"gap_id": "G1", "gap_type": "NO_EXCEPTION_HANDLING",
                          "question": "异常怎么处理？", "source_quote": "失败时",
                          "blocking": True}]}]},
        }, ensure_ascii=False), encoding="utf-8")
        rows = self.ns["_uat_run_post_generation_gaps"](self.folder)
        self.assertEqual(rows[0]["requirement_id"], "REQ-002")
        self.assertEqual(rows[0]["gap_type"], "NO_EXCEPTION_HANDLING")
        self.assertTrue(rows[0]["blocking"])

    def test_12_panel_is_display_only(self):
        source = APP.read_text(encoding="utf-8")
        start = source.index("def _uat_render_post_generation_gaps(")
        end = source.index("def ", start + 10)
        body = source[start:end]
        self.assertNotIn("create_llm_client", body)
        self.assertNotIn("st.rerun", body)


class QualitySummaryTests(unittest.TestCase):
    def test_20_new_rows_present_and_not_faked(self):
        ns = _load("_uat_quality_summary_rows", "_uat_run_saved_summary",
                   "_uat_run_post_generation_gaps", "_uat_bank_ac_coverage",
                   "_uat_bank_auto_metrics", "_uat_parse_ac_markers",
                   "_uat_bank_load_requirement_index",
                   "_uat_history_saved_review_rows", "_get_review_column_names",
                   "_find_column")
        rows = ns["_uat_quality_summary_rows"]({"pipeline_completed": False}, None, "")
        names = [row["name"] for row in rows]
        self.assertIn("Reviewer 未解决 Issue", names)
        self.assertIn("AC 覆盖缺口", names)
        self.assertIn("需求缺口（生成后复检）", names)
        by_name = {row["name"]: row["result"] for row in rows}
        # 缺少本 Run 数据时必须显示“未计算”，不能伪造为 0
        self.assertEqual(by_name["Reviewer 未解决 Issue"], "未计算")
        self.assertEqual(by_name["AC 覆盖缺口"], "未计算")
        self.assertEqual(by_name["需求缺口（生成后复检）"], "未计算")


class IssueControllerWiringTests(unittest.TestCase):
    def test_30_controller_and_shared_react_are_wired(self):
        source = MAIN.read_text(encoding="utf-8")
        self.assertIn("GlobalIssueController", source)
        self.assertIn("investigate_issue", source)
        self.assertIn("UAT_ISSUE_REACT_ENABLED", source)
        # 未启用时不得触发 ReAct（避免额外模型费用）
        self.assertIn('os.environ.get("UAT_ISSUE_REACT_ENABLED", "0") == "1"', source)

    def test_31_no_second_react_loop(self):
        source = MAIN.read_text(encoding="utf-8")
        self.assertEqual(source.count("BoundedBankReAct("), 1,
                         "共享 ReAct 必须复用同一入口，不得新建第二套循环")


if __name__ == "__main__":
    unittest.main(verbosity=2)
