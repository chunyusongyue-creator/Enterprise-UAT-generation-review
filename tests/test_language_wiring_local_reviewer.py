# -*- coding: utf-8 -*-
"""Language wiring #1: the real Chat Local Reviewer entry.

This test goes through the real ``review_chat_draft`` -> real
``create_llm_client`` -> real ``_LanguageConstrainedClient`` ->
real ``DirectAPIClient`` -> fake OpenAI SDK (``_FakeOpenAI._create``).

It proves that the Local Reviewer actually issues a model request and that the
request carries the *Requirement* language clause, never ``UAT_UI_LANG``.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from src.generation.ai_test_case_generator_h2_DeepSeek import (  # noqa: E402
    AITestCaseGeneratorH2DeepSeek)
from src.llm import client_factory as client_factory_module  # noqa: E402
from src.uat_chat import memory  # noqa: E402
from src.uat_chat.case_context import build_case_context  # noqa: E402
from src.uat_chat.local_review import review_chat_draft  # noqa: E402
from src.uat_chat.prompts import language_constraint  # noqa: E402

AC = "The transfer should succeed."


def _real_factory():
    factory = client_factory_module.create_llm_client
    if getattr(factory, "__module__", "") != "src.llm.client_factory":
        importlib.reload(client_factory_module)
        factory = client_factory_module.create_llm_client
    return factory


class LocalReviewerLanguageTests(unittest.TestCase):
    def setUp(self):
        self._env_backup = dict(os.environ)
        self._openai_backup = None
        self._factory_backup = client_factory_module.create_llm_client
        self._captures = []
        self._sdk_calls = []
        self._tmp = (ROOT / ".pw_tmp" /
                     ("lang_local_review_" + uuid.uuid4().hex[:8]))
        self._tmp.mkdir(parents=True)
        self._log = self._tmp / "prompts.log"
        self._log.write_text("", encoding="utf-8")
        os.environ.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_OFFLINE_REAL_FACTORY": "1",
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_OFFLINE_PROMPT_LOG": str(self._log),
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        import openai
        import offline_ai_main_runner as runner
        self._runner = runner
        self._openai_backup = getattr(openai, "OpenAI", None)
        openai.OpenAI = runner._FakeOpenAI
        client_factory_module.create_llm_client = _real_factory()

        # Local Reviewer rejects an empty case_semantics list, so the fake SDK
        # returns a schema-valid semantic verdict for the Reviewer schema only.
        self._original_generate = runner.FakeLLM.generate_structured

        def generate(self_, prompt, schema):
            props = (schema or {}).get("properties") or {}
            if "passed" in props:
                import re
                case_ids = re.findall(
                    r'"test_case_id"\s*:\s*"([^"]+)"', str(prompt))
                req_ids = re.findall(
                    r'"requirement_id"\s*:\s*"([^"]+)"', str(prompt))
                return {
                    "passed": True,
                    "uncovered_requirement_ids": [],
                    "issues": [],
                    "summary": "offline local reviewer pass",
                    "case_semantics": [{
                        "requirement_id": req_ids[0] if req_ids else "REQ-001",
                        "test_case_id": case_ids[0] if case_ids else "AI-TC-007",
                        "semantic_alignment": "CONFORMS",
                        "ac_matches": [],
                        "notes": "offline",
                    }],
                }
            return self._original_generate(self_, prompt, schema)

        patcher = mock.patch.object(runner.FakeLLM, "generate_structured",
                                    generate)
        patcher.start()
        self.addCleanup(patcher.stop)

        # Record the exact prompt handed to the Language wrapper and the exact
        # prompt handed to the SDK.  This is the stage -> SDK trace.
        original_language = client_factory_module._LanguageConstrainedClient.generate_structured
        captures = self._captures

        def language_generate(client, prompt, schema):
            captures.append({
                "pre_prompt": str(prompt),
                "pre_sha16": hashlib.sha256(
                    str(prompt).encode("utf-8")).hexdigest()[:16],
                "clause": client._clause,
                "stack": self._stack_names(),
            })
            return original_language(client, prompt, schema)

        lang_patcher = mock.patch.object(
            client_factory_module._LanguageConstrainedClient,
            "generate_structured", language_generate)
        lang_patcher.start()
        self.addCleanup(lang_patcher.stop)

        # Capture the exact params at the already-established Fake SDK boundary.
        original_create = runner._FakeOpenAI._create
        sdk_calls = self._sdk_calls

        def create_boundary(inner_self, **params):
            sdk_calls.append({
                "messages": params.get("messages") or [],
                "params": dict(params),
                "stack": self._stack_names(),
            })
            return original_create(inner_self, **params)

        create_patcher = mock.patch.object(
            runner._FakeOpenAI, "_create", create_boundary)
        create_patcher.start()
        self.addCleanup(create_patcher.stop)

    def tearDown(self):
        import openai
        if self._openai_backup is not None:
            openai.OpenAI = self._openai_backup
        client_factory_module.create_llm_client = self._factory_backup
        os.environ.clear()
        os.environ.update(self._env_backup)
        shutil.rmtree(self._tmp, ignore_errors=True)

    @staticmethod
    def _stack_names():
        import sys
        names = []
        frame = sys._getframe(1)
        while frame is not None:
            names.append(frame.f_code.co_name)
            frame = frame.f_back
        return names

    def _run_fixture(self, requirement_language, ui_language):
        run = self._tmp / ("run_" + uuid.uuid4().hex[:8])
        run.mkdir()
        sha = hashlib.sha256(
            AITestCaseGeneratorH2DeepSeek.SYSTEM_PROMPT.encode()).hexdigest()
        manifest = {
            "run_id": run.name, "model": "deepseek-v4.1-flash",
            "generator_prompt_version": "H2", "generator_prompt_sha256": sha,
            "llm_backend": "direct_api", "demo_mode": False,
            "generator_setting_sources": "local",
            "requirement_languages": {"REQ-001": requirement_language},
        }
        (run / "experiment_config.json").write_text(
            json.dumps(manifest), encoding="utf-8")
        req = {"requirements": [{
            "requirement_id": "REQ-001", "title": "T", "description": AC,
            "acceptance_criteria": [AC]}]}
        (run / "Requirements_Base.json").write_text(
            json.dumps(req), encoding="utf-8")
        (run / "Requirements_Enhanced.json").write_text(
            json.dumps(req), encoding="utf-8")
        (run / "bank_v1").mkdir()
        (run / "bank_v1" / "ac_ref.json").write_text(
            json.dumps({"cases": {"AI-TC-007": {
                "requirement_id": "REQ-001", "ac_ref": "1"}}}),
            encoding="utf-8")
        rows = [{"Test Case ID": "AI-TC-007", "Requirement ID": "REQ-001",
                 "Scenario": "transfer", "Preconditions": "p",
                 "Test Data": "{}", "Test Steps": "x",
                 "Expected Result": "old", "Test Type": "Positive",
                 "Priority": "High"}]
        memory.save_case_workspace(run, rows)
        context = build_case_context(
            run_dir=run, manifest=manifest, case_id="AI-TC-007",
            workspace_rows=rows, user_text="next", history=[],
            model="deepseek-v4.1-flash", version="H2")
        os.environ["UAT_UI_LANG"] = ui_language
        return manifest, context

    @staticmethod
    def _case():
        return {"requirement_id": "REQ-001", "scenario": "transfer",
                "preconditions": [], "test_data": "{}",
                "test_steps": ["receive duplicate"], "expected_result": AC,
                "test_type": "Negative", "priority": "High"}

    def _sdk_user_contents(self):
        return [call["messages"][1]["content"] for call in self._sdk_calls]

    def test_local_reviewer_uses_requirement_language_not_ui(self):
        # 1) Empty context reproduces the previous "CAPTURED 0" short circuit.
        manifest, _ = self._run_fixture("Chinese", "English")
        calls_before = len(self._runner._FakeOpenAI.calls)
        short = review_chat_draft(case=self._case(), case_id="AI-TC-007",
                                  context={}, manifest=manifest)
        self.assertEqual(len(self._runner._FakeOpenAI.calls), calls_before)
        self.assertEqual(short["decision"], "LOCAL_REVIEW_NEEDS_EVIDENCE")
        self.assertIn("正式 Requirement Base 缺失", short["reasons"])
        self.assertEqual(len(self._captures), 0)

        # 2) Real context (built from a real Run layout) reaches the Reviewer.
        for requirement_language, ui_language in (
                ("Chinese", "English"), ("English", "中文")):
            manifest, context = self._run_fixture(
                requirement_language, ui_language)
            capture_start = len(self._captures)
            calls_start = len(self._runner._FakeOpenAI.calls)
            result = review_chat_draft(
                case=self._case(), case_id="AI-TC-007", context=context,
                manifest=manifest)
            self.assertGreater(len(self._runner._FakeOpenAI.calls), calls_start,
                               "Local Reviewer made no model request")
            self.assertNotEqual(result["decision"],
                                "LOCAL_REVIEW_TECHNICAL_FAILURE", result)
            self.assertTrue(result["reviewer"]["passed"], result["reviewer"])
            self.assertEqual(len(self._captures), capture_start + 1)
            captured = self._captures[capture_start]
            self.assertIn("review_chat_draft", captured["stack"])
            self.assertIn("_review_once", captured["stack"])
            clause = language_constraint({"REQ-001": requirement_language})
            self.assertEqual(captured["clause"], clause)
            user_content = self._sdk_user_contents()[-1]
            self.assertTrue(
                user_content.startswith(
                    captured["pre_prompt"] + "\n\n" + clause),
                "final SDK request is not the wrapper output")
            self.assertIn(f"REQ-001: {requirement_language}", user_content)
            other = ("English" if requirement_language == "Chinese"
                     else "Chinese")
            self.assertNotIn(f"REQ-001: {other}", user_content)
            # The UI language has no channel into the business clause.
            self.assertNotIn(f"UI_LANG: {ui_language}", user_content)
            self.assertIn("Do not use the web interface language", user_content)
            # The runner's SDK log hash is over the joined system+user text.
            self.assertIn(
                "SHA16=" + hashlib.sha256(
                    "\n".join(
                        str(m.get("content") or "")
                        for m in self._sdk_calls[-1]["messages"]
                        if isinstance(m, dict)).encode("utf-8")).hexdigest()[:16],
                self._log.read_text(encoding="utf-8"))
        print("LOCAL_REVIEWER_SDK_CALLS", len(self._sdk_calls),
              "| scenarios=2 | short_circuit_calls=0")
        print("LOCAL_REVIEWER_CLAUSE_ZH",
              "REQ-001: Chinese" in self._sdk_user_contents()[0],
              "| CLAUSE_EN",
              "REQ-001: English" in self._sdk_user_contents()[1])


if __name__ == "__main__":
    unittest.main(verbosity=2)
