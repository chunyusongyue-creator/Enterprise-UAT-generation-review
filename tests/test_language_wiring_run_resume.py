# -*- coding: utf-8 -*-
"""Language wiring #4: new Run with Clarification -> interrupt -> Resume.

The Run is created in an isolated temporary working directory.  The first
process is genuinely interrupted (KeyboardInterrupt) after the Requirement
language map is persisted; the second process resumes the same Run ID with a
different ``UAT_UI_LANG``.  The business language must stay Chinese.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

HELPER = ROOT / "tests" / "offline_resume_launcher.py"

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
    return {"run_id": "language_resume_test", "stage": "python_base",
            "count": len(BASE_REQUIREMENTS),
            "requirements": [
                {**item, "requirement_type": "", "user_roles": [],
                 "preconditions": [], "business_process": [],
                 "business_rules": [], "inputs": [], "outputs": [],
                 "normal_scenarios": [], "exception_scenarios": [],
                 "source_section": ""}
                for item in BASE_REQUIREMENTS]}


class _VerdictClient:
    def generate_structured(self, prompt, schema):
        ids = re.findall(r'"question_id": "([^"]+)"', prompt)
        return {"results": [{
            "question_id": qid, "status": "ANSWERED_VALID",
            "reason": "offline semantic validation", "business_fact": "SMS",
        } for qid in ids]}


class RunResumeLanguageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = (ROOT / ".pw_tmp" /
                     ("lang_resume_" + uuid.uuid4().hex[:8]))
        self._tmp.mkdir(parents=True)
        self._run_id = "offline_lang_resume_" + uuid.uuid4().hex[:8]
        self._doc = self._tmp / "bank_req.md"
        self._doc.write_text(US_DOC, encoding="utf-8")
        self._base = self._tmp / "Requirements_Base.json"
        self._base.write_text(
            json.dumps(_base_fixture(), ensure_ascii=False, indent=2),
            encoding="utf-8")
        from bank_uat.clarifications import (
            build_validated_clarification_payload, validate_answers)
        answered = [{
            "gap_id": "OPT-REQ001-CHANNEL", "requirement_id": "REQ-001",
            "question": "Which notification channel is used?",
            "source_quote": "", "answer": "SMS",
            "origin": "OPTIONAL_SUGGESTION"}]
        validation = validate_answers(
            answered,
            [{"requirement_id": "REQ-001", "description": "d",
              "acceptance_criteria": []}],
            client=_VerdictClient())
        payload = build_validated_clarification_payload(
            validation,
            input_sha256=hashlib.sha256(self._doc.read_bytes()).hexdigest(),
            input_file_name=self._doc.name, backend="direct_api",
            model="deepseek-v4.1-flash", requirements=BASE_REQUIREMENTS,
            run_id=self._run_id)
        self._clar = self._tmp / "clarifications.json"
        self._clar.write_text(json.dumps(payload, ensure_ascii=False,
                                         indent=2), encoding="utf-8")
        self._run_dir = self._tmp / "data" / "output" / "runs" / self._run_id
        self._env = dict(os.environ)
        self._env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(self._base),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_OFFLINE_REAL_FACTORY": "1",
            "UAT_CLARIFICATIONS_PATH": str(self._clar),
            "UAT_APP_RUN_ID": self._run_id,
            "DEEPSEEK_API_KEY": "offline-test-key",
        })

    def tearDown(self):
        shutil.rmtree(self._tmp, ignore_errors=True)

    def _run(self, *, ui_language, log_name, interrupt_after=0,
             resume=False):
        env = dict(self._env)
        env["UAT_UI_LANG"] = ui_language
        env["UAT_OFFLINE_PROMPT_LOG"] = str(self._tmp / log_name)
        if resume:
            env["UAT_TEST_RESUME_RUN"] = self._run_id
        else:
            env.pop("UAT_TEST_RESUME_RUN", None)
        if interrupt_after:
            env["UAT_TEST_INTERRUPT_AFTER"] = str(interrupt_after)
        else:
            env.pop("UAT_TEST_INTERRUPT_AFTER", None)
        return subprocess.run(
            [sys.executable, str(HELPER), str(self._doc)],
            cwd=str(self._tmp), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=300)

    @staticmethod
    def _manifest(run_dir):
        return json.loads(
            (run_dir / "experiment_config.json").read_text(encoding="utf-8"))

    def test_clarification_run_interrupted_then_resumed_keeps_language(self):
        expected = {rid: "Chinese" for rid in
                    ("REQ-001", "REQ-002", "REQ-003", "REQ-004")}

        # ---- 1. New Run with Clarification, genuinely interrupted ----
        first = self._run(ui_language="中文", log_name="interrupted.log",
                          interrupt_after=1)
        output = (first.stdout or "") + "\n" + (first.stderr or "")
        self.assertNotEqual(first.returncode, 0, output[-2000:])
        self.assertTrue((self._run_dir / "experiment_config.json").is_file())
        manifest = self._manifest(self._run_dir)
        self.assertEqual(manifest.get("requirement_languages"), expected,
                         manifest)
        clar_applied = json.loads(
            (self._run_dir / "bank_v1" / "clarifications_applied.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(
            clar_applied["by_requirement"]["REQ-001"][0]["answer"], "SMS")
        self.assertFalse((self._run_dir / "UAT_Final.xlsx").exists())
        self.assertFalse(
            (self._run_dir / "final_pipeline_status.json").exists())

        # ---- 2. Resume the same new Run with a different UI language ----
        second = self._run(ui_language="English", log_name="resumed.log",
                           resume=True)
        output = (second.stdout or "") + "\n" + (second.stderr or "")
        self.assertEqual(second.returncode, 0, output[-3000:])
        self.assertIn("[Pipeline Resume]", output)
        self.assertTrue((self._run_dir / "UAT_Final.xlsx").is_file())
        resumed_manifest = self._manifest(self._run_dir)
        self.assertEqual(resumed_manifest.get("requirement_languages"), expected,
                         resumed_manifest)
        self.assertEqual(resumed_manifest.get("requirement_languages"),
                         manifest.get("requirement_languages"))
        # The saved map is inherited, not re-derived/overwritten on resume.
        self.assertIn(
            "[Language] requirement_languages = {'REQ-001': 'Chinese'",
            output)
        self.assertNotIn("[Language] requirement_languages saved", output)
        self.assertNotIn("[Language] read saved map failed", output)

        log_text = (self._tmp / "resumed.log").read_text(encoding="utf-8")
        blocks = [b for b in log_text.split("<<<END_PROMPT>>>\n") if b.strip()]
        self.assertGreaterEqual(len(blocks), 3, len(blocks))
        self.assertIn("REQ-001: Chinese", log_text)
        self.assertNotIn("REQ-001: English", log_text)
        self.assertIn("Do not use the web interface language", log_text)
        clar_after = json.loads(
            (self._run_dir / "bank_v1" / "clarifications_applied.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(
            clar_after["by_requirement"]["REQ-001"][0]["answer"], "SMS")
        print("RESUME_LANGUAGE_OK", {
            "run_id": self._run_id,
            "requirement_languages": resumed_manifest.get(
                "requirement_languages"),
            "ui_language_first": "中文",
            "ui_language_resume": "English",
            "prompts": len(blocks),
            "clause": "REQ-001: Chinese",
        })


if __name__ == "__main__":
    unittest.main(verbosity=2)
