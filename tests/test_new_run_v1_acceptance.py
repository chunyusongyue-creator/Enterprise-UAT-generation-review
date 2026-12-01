# -*- coding: utf-8 -*-
"""New-Run V1 acceptance: fresh bank requirement -> clarification -> pipeline -> Excel.

Two real checks:
1. Clarification flow on a NEW 4-requirement payload (REQ-001 notification is
   optional; REQ-002 reversal status is mandatory) through the real
   ``_uat_apply_preflight_answers``.
2. Full offline pipeline (real ``ai_main.py`` via the launcher) on a NEW
   User-Story + Acceptance-Criteria document, then inspect the persisted Excel
   and the applied clarifications.

Fake LLM only: this is ENGINEERING_VERIFIED, not real-model semantic quality.
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"

US_DOC = (
    "US-REQ-001: 交易通知\n"
    "转账完成后应通知客户。\n"
    "Acceptance Criteria:\n"
    "1. 转账成功后客户收到通知。\n\n"
    "US-REQ-002: 交易撤销状态\n"
    "撤销成功后应显示交易状态。\n"
    "Acceptance Criteria:\n"
    "1. 撤销成功后显示交易状态。\n\n"
    "US-REQ-003: 异常转账\n"
    "账户余额不足时拒绝转账，余额保持不变。\n"
    "Acceptance Criteria:\n"
    "1. 余额不足时拒绝转账。\n"
    "2. 拒绝后余额保持不变。\n\n"
    "US-REQ-004: 重复交易\n"
    "相同幂等标识的重复请求不得重复扣款。\n"
    "Acceptance Criteria:\n"
    "1. 相同幂等标识的重复请求只扣款一次。\n"
)

BASE_REQUIREMENTS = [
    {"requirement_id": "REQ-001", "title": "交易通知",
     "description": "转账完成后应通知客户。",
     "acceptance_criteria": ["1. 转账成功后客户收到通知。"]},
    {"requirement_id": "REQ-002", "title": "交易撤销状态",
     "description": "撤销成功后应显示交易状态。",
     "acceptance_criteria": ["1. 撤销成功后显示交易状态。"]},
    {"requirement_id": "REQ-003", "title": "异常转账",
     "description": "账户余额不足时拒绝转账，余额保持不变。",
     "acceptance_criteria": ["1. 余额不足时拒绝转账。", "2. 拒绝后余额保持不变。"]},
    {"requirement_id": "REQ-004", "title": "重复交易",
     "description": "相同幂等标识的重复请求不得重复扣款。",
     "acceptance_criteria": ["1. 相同幂等标识的重复请求只扣款一次。"]},
]


def _base_fixture():
    requirements = []
    for item in BASE_REQUIREMENTS:
        requirements.append({
            **item, "requirement_type": "", "user_roles": [],
            "preconditions": [], "business_process": [], "business_rules": [],
            "inputs": [], "outputs": [], "normal_scenarios": [],
            "exception_scenarios": [], "source_section": "",
        })
    return {"run_id": "new_run_test", "stage": "python_base",
            "count": len(requirements), "requirements": requirements}


def _extract(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


class _FakeST:
    def __init__(self, state):
        self.session_state = state
        self.notices = []

    def error(self, text):
        self.notices.append(("error", str(text)))

    def info(self, text):
        self.notices.append(("info", str(text)))

    def warning(self, text):
        self.notices.append(("warning", str(text)))

    def success(self, text):
        self.notices.append(("success", str(text)))


class _VerdictClient:
    def __init__(self, verdicts=None):
        self.verdicts = verdicts or {}

    def generate_structured(self, prompt, schema):
        ids = re.findall(r'"question_id": "([^"]+)"', prompt)
        return {"results": [
            {"question_id": qid,
             "status": self.verdicts.get(qid, "ANSWERED_VALID"),
             "reason": "test", "business_fact": "fact"} for qid in ids]}


class NewRunClarificationFlowTests(unittest.TestCase):
    """REQ-001 notification (optional) vs REQ-002 reversal status (mandatory)."""

    def setUp(self):
        self.tmp = (ROOT / f"__new_run_clar_{uuid.uuid4().hex[:8]}").resolve()
        self.tmp.mkdir()
        self.records = []
        self.addCleanup(shutil.rmtree, self.tmp, True)
        import src.llm.client_factory as cf
        self._original = cf.create_llm_client

    def tearDown(self):
        import src.llm.client_factory as cf
        cf.create_llm_client = self._original

    def _payload(self):
        mandatory = {
            "gap_id": "GAP-REQ002-STATUS", "requirement_id": "REQ-002",
            "gap_type": "MODEL_MISSING_TRANSACTION_STATUS",
            "question": "What exact transaction status should the customer see?",
            "source_quote": "", "blocking": True,
        }
        optional = [{
            "gap_id": "OPT-REQ001-CHANNEL", "requirement_id": "REQ-001",
            "gap_type": "NOTIFICATION_CHANNEL_UNDEFINED",
            "question": "Which notification channel is used?",
            "source_quote": "", "blocking": False,
        }, {
            "gap_id": "OPT-REQ001-TIMING", "requirement_id": "REQ-001",
            "gap_type": "NOTIFICATION_TIMING_UNDEFINED",
            "question": "Within what time is the notification sent?",
            "source_quote": "", "blocking": False,
        }]
        return {
            "requirements": [
                {"requirement_id": "REQ-001", "description": "d",
                 "acceptance_criteria": ["1. 转账成功后客户收到通知。"]},
                {"requirement_id": "REQ-002", "description": "d",
                 "acceptance_criteria": ["1. 撤销成功后显示交易状态。"]},
            ],
            "questions": [mandatory],
            "optional_suggestions": optional,
            "all_questions": [mandatory] + optional,
            "blocking": True,
        }

    def _run(self, answers, verdicts=None):
        import src.llm.client_factory as cf
        cf.create_llm_client = lambda **kw: _VerdictClient(verdicts)
        st = _FakeST({"ui_language": "中文", "uat_preflight_questions": self._payload(),
                      "uat_llm_backend": "direct_api",
                      "uat_generation_model": "deepseek-v4.1-flash",
                      "_uat_clarifications_doc_sha": "sha",
                      "_uat_clarifications_doc_name": "bank_req.md"})
        node = _extract("_uat_apply_preflight_answers")
        ns = {"st": st, "Path": Path, "json": json, "re": re,
              "PROJECT_ROOT": self.tmp, "ui_t": lambda v: v,
              "_uat_clarification_text": lambda zh, en: zh,
              "_uat_write_preflight_record": lambda d, q, a: self.records.append(
                  (d, q, a))}
        exec(compile(ast.fix_missing_locations(
            ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
        return ns["_uat_apply_preflight_answers"](answers), st

    def _pending(self):
        path = self.tmp / "data" / "output" / "_uat_clarifications_pending.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}

    def test_mandatory_reversal_status_blocks_when_insufficient(self):
        result, _ = self._run({"GAP-REQ002-STATUS": "REVERSED or REFUNDED"},
                              {"GAP-REQ002-STATUS": "ANSWER_INSUFFICIENT"})
        self.assertFalse(result)

    def test_mandatory_reversal_status_accepts_explicit_value(self):
        result, _ = self._run({"GAP-REQ002-STATUS": "REVERSED"})
        self.assertTrue(result)
        pending = self._pending()
        item = pending["by_requirement"]["REQ-002"][0]
        self.assertEqual(item["origin"], "MANDATORY_GAP")
        self.assertEqual(item["answer"], "REVERSED")

    def test_optional_notification_selected_and_approved(self):
        result, _ = self._run({
            "GAP-REQ002-STATUS": "REVERSED",
            "OPT-REQ001-CHANNEL": "SMS",
            "OPT-REQ001-TIMING": "within 60 seconds after successful transfer",
        })
        self.assertTrue(result)
        pending = self._pending()
        req1 = pending["by_requirement"]["REQ-001"]
        self.assertEqual({a["question_id"] for a in req1},
                         {"OPT-REQ001-CHANNEL", "OPT-REQ001-TIMING"})
        self.assertTrue(all(a["origin"] == "OPTIONAL_SUGGESTION" for a in req1))
        # REQ-002 keeps the mandatory origin; no cross-requirement mixing.
        self.assertEqual(pending["by_requirement"]["REQ-002"][0]["origin"],
                         "MANDATORY_GAP")

    def test_unselected_optional_not_promoted(self):
        result, _ = self._run({"GAP-REQ002-STATUS": "REVERSED"})
        self.assertTrue(result)
        pending = self._pending()
        self.assertNotIn("REQ-001", pending.get("by_requirement") or {})


class NewRunPipelineE2ETests(unittest.TestCase):
    def test_new_run_pipeline_and_excel(self):
        tmp = (ROOT / f"__new_run_e2e_{uuid.uuid4().hex[:8]}").resolve()
        tmp.mkdir()
        self.addCleanup(shutil.rmtree, tmp, True)
        doc = tmp / "bank_req.md"
        doc.write_text(US_DOC, encoding="utf-8")
        base = tmp / "Requirements_Base.json"
        base.write_text(json.dumps(_base_fixture(), ensure_ascii=False, indent=2),
                        encoding="utf-8")

        from bank_uat.clarifications import (
            validate_answers, build_validated_clarification_payload)
        import hashlib
        answered = [{"gap_id": "OPT-REQ001-CHANNEL", "requirement_id": "REQ-001",
                     "question": "Which notification channel is used?",
                     "source_quote": "", "answer": "SMS",
                     "origin": "OPTIONAL_SUGGESTION"}]
        validation = validate_answers(
            answered, [{"requirement_id": "REQ-001", "description": "d",
                        "acceptance_criteria": []}], client=_VerdictClient())
        payload = build_validated_clarification_payload(
            validation, input_sha256=hashlib.sha256(doc.read_bytes()).hexdigest(),
            input_file_name=doc.name, backend="direct_api",
            model="deepseek-v4.1-flash")
        clar = tmp / "clarifications.json"
        clar.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")

        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "1",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(base),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_CLARIFICATIONS_PATH": str(clar),
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir() if p.is_dir()}
        result = subprocess.run([sys.executable, str(LAUNCHER), str(doc)],
                                cwd=str(ROOT), env=env, text=True,
                                encoding="utf-8", errors="replace",
                                capture_output=True, timeout=300)
        out = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", out)
        self.assertIsNotNone(match, out[-3000:])
        new_dirs = [d for d in ast.literal_eval(match.group(1))
                    if Path(d).name not in before]
        self.assertEqual(len(new_dirs), 1, new_dirs)
        run_dir = Path(new_dirs[0])
        self.addCleanup(shutil.rmtree, run_dir, True)

        status = json.loads(
            (run_dir / "final_pipeline_status.json").read_text(encoding="utf-8"))
        self.assertNotEqual(status.get("pipeline_status"), "EXECUTION_FAILED",
                            status.get("blocking_reasons"))
        self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())

        clar_applied = json.loads(
            (run_dir / "bank_v1" / "clarifications_applied.json")
            .read_text(encoding="utf-8"))
        by_req = clar_applied.get("by_requirement") or {}
        self.assertIn("REQ-001", by_req)
        self.assertEqual(by_req["REQ-001"][0]["origin"], "OPTIONAL_SUGGESTION")
        self.assertEqual(by_req["REQ-001"][0]["answer"], "SMS")

        workbook = load_workbook(run_dir / "UAT_Final.xlsx")
        sheet = workbook["UAT Test Cases"]
        headers = [sheet.cell(1, c).value for c in range(1, sheet.max_column + 1)]
        self.assertEqual(len(headers), 10)
        requirement_ids = {sheet.cell(r, 2).value
                           for r in range(2, sheet.max_row + 1)}
        self.assertTrue(requirement_ids)
        self.assertTrue(requirement_ids.issubset(
            {"REQ-001", "REQ-002", "REQ-003", "REQ-004"}), requirement_ids)


if __name__ == "__main__":
    unittest.main(verbosity=2)
