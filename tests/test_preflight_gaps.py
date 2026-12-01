# -*- coding: utf-8 -*-
"""生成前“先问后生成”：缺口检测必须只做本地解析，且能识别阻塞性缺口。"""
from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"


def _load_functions(*names):
    tree = ast.parse(APP.read_text(encoding="utf-8"))
    fns = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    ns = {"Path": Path, "st": object(), "PROJECT_ROOT": ROOT}
    for name in names:
        module = ast.Module(body=[fns[name]], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), str(APP), "exec"), ns)
    return ns


class PreflightTests(unittest.TestCase):
    def setUp(self):
        self.ns = _load_functions("_uat_requirement_to_dict", "_uat_preflight_gaps")
        self.doc = ROOT / ".tmp_preflight_case.md"

    def tearDown(self):
        self.doc.unlink(missing_ok=True)

    def test_01_vague_requirement_blocks_generation(self):
        self.doc.write_text(
            "# 转账需求\n\n"
            "## REQ-001 外部转账\n系统要合理处理转账，保证客户体验良好。\n\n"
            "## REQ-002 限额\n单笔转账有最低金额限制，请按银行规定执行。\n",
            encoding="utf-8")
        result = self.ns["_uat_preflight_gaps"](self.doc)
        self.assertIsNotNone(result, "模糊需求必须触发生成前提问")
        self.assertTrue(result["blocking"])
        self.assertTrue(result["questions"])
        self.assertIn("NO_OBSERVABLE_OUTCOME",
                      [q["gap_type"] for q in result["questions"]])

    def test_02_complete_requirement_does_not_block(self):
        self.doc.write_text(
            "# 转账需求\n\n"
            "## REQ-001 外部转账\n"
            "Given the customer submits a transfer, the system must create a transaction "
            "and mark it PENDING; when the provider fails, the system must reject the "
            "transfer within 3 秒 and the status must remain FAILED.\n",
            encoding="utf-8")
        self.assertIsNone(self.ns["_uat_preflight_gaps"](self.doc))

    def test_03_requirement_dict_is_read_only_mapping(self):
        class Req:
            requirement_id = "REQ-9"
            title = "T"
            description = "D"
            acceptance_criteria = ["a", "b"]

        mapped = self.ns["_uat_requirement_to_dict"](Req())
        self.assertEqual(mapped, {"requirement_id": "REQ-9", "title": "T",
                                  "description": "D", "acceptance_criteria": ["a", "b"]})

    def test_04_pipeline_merges_clarifications_without_touching_base_snapshot(self):
        source = (ROOT / "ai_main.py").read_text(encoding="utf-8")
        self.assertIn("UAT_CLARIFICATIONS_PATH", source)
        self.assertIn("【业务澄清（人工确认，来自本 Run 的补充问答）】", source)
        # 合并发生在原始快照保存之后，保证 Requirements_Base.json 不被改写
        self.assertLess(source.index('stage="python_base"'),
                        source.index("UAT_CLARIFICATIONS_PATH"))
        # 合并后的需求存为 Run 里的新文件，且发生在 AI 语义增强之前
        self.assertIn("Requirements_With_Clarifications.json", source)
        self.assertIn("clarifications_applied.json", source)
        self.assertLess(source.index("Requirements_With_Clarifications.json"),
                        source.index("===== AI Requirement Extraction ====="),
                        "合并后的需求必须先落盘，再进入 AI 语义增强")
        # 原始 Requirements_Base.json 只写一次（python_base 阶段）
        self.assertEqual(source.count('"Requirements_Base.json"'), 1)


    def test_05_merged_text_reaches_enhancement_payload(self):
        # 增强批次的快照必须带上 description，否则合并内容会丢失。
        workflow = (ROOT / "src" / "graph" / "uat_workflow.py").read_text(encoding="utf-8")
        snapshot = workflow[workflow.index("def _snapshot_requirement"):
                             workflow.index("def ", workflow.index("def _snapshot_requirement") + 10)]
        self.assertIn('"description"', snapshot)
        # 跳过时不应产生合并文件：合并在 _clar_merged 为真时才会落盘。
        source = (ROOT / "ai_main.py").read_text(encoding="utf-8")
        self.assertIn("if _clar_merged:", source)


    def test_06_section02_shows_question_answer_and_choice(self):
        import contextlib
        import json as _json
        import shutil

        tree = ast.parse(APP.read_text(encoding="utf-8"))
        names = ("_uat_preflight_snapshot", "_uat_preflight_title",
                 "_uat_render_preflight_record")
        fns = {node.name: node for node in tree.body
               if isinstance(node, ast.FunctionDef)}

        class FakeST:
            def __init__(self):
                self.out = []

            def caption(self, text, **kwargs):
                self.out.append(str(text))

            def expander(self, label, expanded=False):
                self.out.append("EXP:" + str(label))
                return contextlib.nullcontext()

            def markdown(self, text, **kwargs):
                self.out.append(str(text))

            def write(self, text, **kwargs):
                self.out.append(str(text))

            def info(self, text, **kwargs):
                self.out.append(str(text))

            def success(self, text, **kwargs):
                self.out.append(str(text))

        st = FakeST()
        st.session_state = {"ui_language": "中文"}
        ns = {"Path": Path, "json": _json, "st": st,
              # The renderer translates labels through ui_t; Chinese mode is
              # an identity mapping, so a stub keeps the fixture faithful.
              "ui_t": lambda value: value,
              "_PREFLIGHT_PRIMARY_STATUSES": (
                  "ANSWERED", "ANSWERED_BY_AC", "PARTIALLY_ANSWERED",
                  "OPTIONAL_RISK_SUGGESTION", "DEFERRED", "PENDING", "SKIPPED")}
        module = ast.Module(body=[fns[name] for name in names], type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), str(APP), "exec"), ns)
        render = ns["_uat_render_preflight_record"]

        folder = ROOT / ".tmp_record_run"
        (folder / "bank_v1").mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, str(folder), True)
        record_path = folder / "bank_v1" / "preflight_clarifications.json"
        base = {"questions": [{"gap_id": "G1", "requirement_id": "REQ-001",
                               "gap_type": "NO_OBSERVABLE_OUTCOME",
                               "question": "预期结果应写什么？",
                               "source_quote": "合理处理"}],
                "answers": {"G1": "必须拒绝"}}

        record_path.write_text(_json.dumps({**base, "decision": "not_needed"},
                                           ensure_ascii=False), encoding="utf-8")
        st.out = []
        render(folder)
        self.assertTrue(any("没有向用户索取补充信息" in item for item in st.out))

        record_path.write_text(_json.dumps({**base, "decision": "skipped",
                                            "answers": {}, "applied_to_requirement": False},
                                           ensure_ascii=False), encoding="utf-8")
        st.out = []
        render(folder)
        joined = " | ".join(st.out)
        self.assertIn("已跳过", joined)
        self.assertIn("预期结果应写什么？", joined)

        record_path.write_text(_json.dumps({**base, "decision": "answered",
                                            "applied_to_requirement": True},
                                           ensure_ascii=False), encoding="utf-8")
        st.out = []
        render(folder)
        joined = " | ".join(st.out)
        self.assertIn("已补充", joined)
        self.assertIn("必须拒绝", joined)
        self.assertIn("合并版需求已进入增强", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
