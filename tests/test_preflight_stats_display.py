# -*- coding: utf-8 -*-
"""Preflight statistics and 02 display acceptance (new fixture + real old Run)."""
from __future__ import annotations

import ast
import contextlib
import json
import shutil
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
OLD_RUN = ROOT / "data" / "output" / "runs" / "20261109_132514"


def _load(names):
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    fns = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    ns = {"Path": Path, "json": json, "st": FakeST(),
          "_PREFLIGHT_PRIMARY_STATUSES": (
              "ANSWERED", "ANSWERED_BY_AC", "PARTIALLY_ANSWERED",
              "OPTIONAL_RISK_SUGGESTION", "DEFERRED", "PENDING", "SKIPPED")}
    module = ast.Module(body=[fns[name] for name in names], type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(APP), "exec"), ns)
    return ns


class FakeST:
    def __init__(self):
        self.out = []
        self.session_state = {"ui_language": "中文"}

    def caption(self, text, **kwargs):
        self.out.append("CAP:" + str(text))

    def expander(self, label, expanded=False):
        self.out.append("EXP:" + str(label))
        return contextlib.nullcontext()

    def markdown(self, text, **kwargs):
        self.out.append("MD:" + str(text))

    def write(self, text, **kwargs):
        self.out.append("W:" + str(text))

    def info(self, text, **kwargs):
        self.out.append("INFO:" + str(text))

    def success(self, text, **kwargs):
        self.out.append("OK:" + str(text))


def _new_record():
    ac5 = "Given provider confirmation is delayed, then the transaction should remain PENDING."
    common = {
        "requirement_id": "REQ-001", "gap_type": "MODEL_TEST",
        "question": "问题", "source_quote": "provider confirmation is delayed",
        "blocking": False,
    }
    questions = [
        {**common, "gap_id": "G1", "question": "确认延迟的时限？",
         "classification": "ANSWERED_BY_AC",
         "answered_facts": "AC5 规定延迟时保持 PENDING。",
         "unanswered_facts": "", "ac_ref": "AC 5", "ac_marker": "5",
         "ac_text": ac5, "classification_reason": "AC5 已给出条件与状态。"},
        {**common, "gap_id": "G2", "question": "幂等标识和时间窗口？",
         "classification": "OPTIONAL_RISK_SUGGESTION",
         "answered_facts": "AC6 规定不得重复扣款。",
         "unanswered_facts": "幂等标识、时间窗口。",
         "ac_ref": "AC 6", "ac_marker": "6", "ac_text": "duplicate request",
         "classification_reason": "核心结果可测，其余为接口细节。"},
        {**common, "gap_id": "G3", "question": "通知渠道、时限、内容？",
         "classification": "OPTIONAL_RISK_SUGGESTION",
         "answered_facts": "AC7 规定客户应收到通知。",
         "unanswered_facts": "渠道、时限、内容。",
         "ac_ref": "AC 7", "ac_marker": "7", "ac_text": "transaction notification",
         "classification_reason": "通知是否发送可测。"},
        {**common, "gap_id": "G4", "question": "钱包正确余额口径？",
         "answer": "不包含手续费、冻结金额或其他未完成交易的影响",
         "validation_status": "ANSWERED_VALID",
         "validation_reason": "用户回答明确。", "classification": "OPTIONAL_RISK_SUGGESTION"},
        {**common, "gap_id": "G5", "question": "冲正关联字段和状态？",
         "classification": "OPTIONAL_RISK_SUGGESTION",
         "answered_facts": "AC3 规定冲正记录关联原交易。",
         "unanswered_facts": "字段名、状态取值。",
         "ac_ref": "AC 3", "ac_marker": "3", "ac_text": "linked to the original transaction",
         "classification_reason": "关联是否存在可测。"},
        {**common, "gap_id": "G6", "question": "运营复核载体、状态、时限？",
         "classification": "OPTIONAL_RISK_SUGGESTION",
         "answered_facts": "AC4 规定案件可供运营复核。",
         "unanswered_facts": "载体、状态、时限。",
         "ac_ref": "AC 4", "ac_marker": "4", "ac_text": "available for operations review",
         "classification_reason": "是否可复核可测。"},
    ]
    return {"decision": "answered", "applied_to_requirement": True, "questions": questions}


class PreflightStatsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = _load(("_uat_preflight_snapshot", "_uat_preflight_title",
                        "_uat_preflight_quality_rows", "_uat_render_preflight_record"))

    def setUp(self):
        self.folder = ROOT / ".tmp_preflight_stats_run"
        self.addCleanup(shutil.rmtree, str(self.folder), True)
        (self.folder / "bank_v1").mkdir(parents=True, exist_ok=True)
        base = {"requirements": [{
            "requirement_id": "REQ-001", "description": "external transfer",
            "acceptance_criteria": [
                "1. transaction may stay pending", "2. balance returns",
                "3. reversal record linked", "4. operations review",
                "5. delayed confirmation stays pending", "6. no double debit",
                "7. customer gets notification"]}]}
        (self.folder / "Requirements_Base.json").write_text(
            json.dumps(base, ensure_ascii=False), encoding="utf-8")
        (self.folder / "bank_v1" / "preflight_clarifications.json").write_text(
            json.dumps(_new_record(), ensure_ascii=False), encoding="utf-8")

    def test_01_new_record_total_equals_mutually_exclusive_status_sum(self):
        snapshot = self.ns["_uat_preflight_snapshot"](self.folder)
        self.assertEqual(snapshot["total"], 6)
        self.assertEqual(snapshot["status_sum"], 6)
        self.assertTrue(snapshot["consistent"])
        self.assertEqual(snapshot["counts"]["ANSWERED"], 1)
        self.assertEqual(snapshot["counts"]["ANSWERED_BY_AC"], 1)
        self.assertEqual(snapshot["counts"]["OPTIONAL_RISK_SUGGESTION"], 4)
        self.assertEqual(snapshot["counts"]["PENDING"], 0)
        self.assertEqual(snapshot["blocking_count"], 0)
        self.assertEqual(1 + 1 + 4, 6)

    def test_02_title_list_and_quality_use_same_snapshot(self):
        snapshot = self.ns["_uat_preflight_snapshot"](self.folder)
        title = self.ns["_uat_preflight_title"](snapshot)
        self.assertIn("共 6 个问题", title)
        self.assertIn("状态合计 6", title)
        self.assertIn("已回答 1", title)
        self.assertIn("已由 AC 回答 1", title)
        self.assertIn("可选建议 4", title)

        st = FakeST()
        previous_st = self.ns.get("st")
        self.ns["st"] = st
        try:
            self.ns["_uat_render_preflight_record"](self.folder)
        finally:
            if previous_st is None:
                self.ns.pop("st", None)
            else:
                self.ns["st"] = previous_st
        joined = "\n".join(st.out)
        self.assertIn("共 6 个问题", joined)
        self.assertIn("状态合计 6", joined)
        for text in ("确认延迟的时限？", "幂等标识和时间窗口？", "通知渠道、时限、内容？",
                     "钱包正确余额口径？", "冲正关联字段和状态？",
                     "运营复核载体、状态、时限？"):
            self.assertIn(text, joined)
        numbered = [line for line in st.out
                    if line.startswith("MD:**") and line[5:6].isdigit()]
        self.assertEqual(len(numbered), 6)
        self.assertIn("阻断性 Gap：0 条", joined)
        self.assertIn("不等于待确认问题数", joined)

        rows = self.ns["_uat_preflight_quality_rows"](self.folder)
        by_name = {row["name"]: row for row in rows}
        quality = by_name["Preflight 澄清问题"]["result"]
        self.assertIn("共 6 条", quality)
        self.assertIn("状态合计 6", quality)
        self.assertIn("已回答 1", quality)
        self.assertIn("已由 AC 回答 1", quality)
        self.assertIn("可选建议 4", quality)
        self.assertEqual(by_name["Preflight 阻断性 Gap"]["result"], "0 条")
        self.assertIn("不等于待确认问题数",
                      by_name["Preflight 阻断性 Gap"]["meaning"])

    def test_03_historical_run_stays_unclassified_and_unmodified(self):
        if not OLD_RUN.is_dir():
            self.skipTest("Historical Run 20261109_132514 is not distributed")
        before = (OLD_RUN / "bank_v1" / "preflight_clarifications.json").stat().st_mtime_ns
        snapshot = self.ns["_uat_preflight_snapshot"](OLD_RUN)
        after = (OLD_RUN / "bank_v1" / "preflight_clarifications.json").stat().st_mtime_ns
        self.assertEqual(before, after, "历史 Run 不得被读取过程修改")
        self.assertTrue(snapshot["historical_unclassified"])
        self.assertEqual(snapshot["classification_status"], "NOT_COMPUTED_LEGACY")
        self.assertEqual(snapshot["total"], 6)
        self.assertEqual(snapshot["status_sum"], 6)
        self.assertEqual(snapshot["counts"]["ANSWERED"], 1)
        self.assertEqual(snapshot["counts"]["PENDING"], 5)
        self.assertIsNone(snapshot["blocking_count"])
        title = self.ns["_uat_preflight_title"](snapshot)
        self.assertIn("历史分类未计算", title)
        self.assertIn("原始记录", title)
        rows = {row["name"]: row for row in
                self.ns["_uat_preflight_quality_rows"](OLD_RUN)}
        self.assertIn("历史分类未计算", rows["Preflight 澄清问题"]["result"])
        self.assertIn("未计算", rows["Preflight 阻断性 Gap"]["result"])
        self.assertEqual(before, (OLD_RUN / "bank_v1" /
                                  "preflight_clarifications.json").stat().st_mtime_ns)


    def test_04_quality_summary_includes_same_preflight_snapshot(self):
        names = ("_uat_preflight_snapshot", "_uat_preflight_quality_rows",
                 "_uat_quality_summary_rows")
        ns = _load(names)
        ns.update({
            "_uat_bank_load_or_build_audit": lambda folder, stage: None,
            "_uat_bank_ac_coverage": lambda folder, run_id: None,
            "_uat_run_post_generation_gaps": lambda folder: None,
            "_uat_bank_auto_metrics": lambda folder, run_id: None,
            "_load_backend_final_gate": lambda folder: None,
        })
        rows = ns["_uat_quality_summary_rows"]({}, self.folder, "fixture")
        by_name = {row["name"]: row for row in rows}
        self.assertIn("Preflight 澄清问题", by_name)
        quality = by_name["Preflight 澄清问题"]["result"]
        self.assertIn("共 6 条", quality)
        self.assertIn("状态合计 6", quality)
        self.assertIn("已回答 1", quality)
        self.assertIn("已由 AC 回答 1", quality)
        self.assertIn("可选建议 4", quality)
        self.assertIn("不等于待确认问题数",
                      by_name["Preflight 阻断性 Gap"]["meaning"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
