# -*- coding: utf-8 -*-
"""Offline: HY4/GLM/DeepSeek route isolation + max documented thinking.

Run from the project root: python check_three_model_react.py
No API key used, no real model calls, no original Runs, Excel, or chats touched.
"""
from __future__ import annotations
import ast
import copy
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bank_uat.react import (BoundedBankReAct, get_react_model_profile,
                            _same_model_family)

REQ = {"requirements": [{"requirement_id": "REQ-001",
                         "description": "最低转账金额为人民币50元。"}]}
CONF = {
    "hy4-preview": ("hunyuan", "hy4-preview"),
    "glm-5.3": ("zhipu", "glm-5.3"),
    "deepseek-v4.1-flash": ("deepseek", "deepseek-flash"),
}


def fake_tool_reply():
    fn = types.SimpleNamespace(name="check_explicit_amount_limits",
                               arguments='{"requirement_id":"REQ-001"}')
    call = types.SimpleNamespace(id="tool-1", function=fn)
    msg = types.SimpleNamespace(content="", reasoning_content="PRIVATE REASONING - NEVER ARCHIVE",
                                tool_calls=[call])
    return types.SimpleNamespace(
        model="", choices=[types.SimpleNamespace(message=msg, finish_reason="tool_calls")],
        usage=types.SimpleNamespace(prompt_tokens=30, completion_tokens=45))


def fake_final_reply():
    msg = types.SimpleNamespace(content="Only the requirement's 50 RMB minimum is authoritative.",
                                reasoning_content="PRIVATE FINAL THOUGHTS", tool_calls=[])
    return types.SimpleNamespace(
        model="", choices=[types.SimpleNamespace(message=msg, finish_reason="stop")],
        usage=types.SimpleNamespace(prompt_tokens=8, completion_tokens=17))


def do_fake_run(selected: str, *, registry_api_model: str | None = None,
                returned_model: str | None = None,
                three_tools: bool = False):
    records = {"clients": [], "requests": [], "keys": [], "closed": 0}

    def get_config(model):
        assert model == selected, "A different model was requested"
        provider, api_model = CONF[model]
        return types.SimpleNamespace(provider=provider,
                                     api_model=registry_api_model or api_model,
                                     base_url="https://example.invalid/" + model)

    def get_key(model):
        records["keys"].append(model)
        return "OFFLINE-FAKE-KEY:" + model

    class Completions:
        def create(self, **kwargs):
            records["requests"].append(copy.deepcopy(kwargs))
            if len(records["requests"]) == 1:
                first = fake_tool_reply()
                if three_tools:
                    call = first.choices[0].message.tool_calls[0]
                    first.choices[0].message.tool_calls = [
                        types.SimpleNamespace(id=f"tool-{i}", function=call.function)
                        for i in range(1, 4)]
                if returned_model:
                    first.model = returned_model
                return first
            return fake_final_reply()

    class FakeOpenAI:
        def __init__(self, **kwargs):
            records["clients"].append(kwargs)
            self.chat = types.SimpleNamespace(completions=Completions())
        def close(self):
            records["closed"] += 1

    fake_openai = types.ModuleType("openai")
    fake_openai.OpenAI = FakeOpenAI
    fake_registry = types.ModuleType("src.llm.model_registry")
    fake_registry.get_api_model_config = get_config
    fake_registry.get_api_key = get_key
    fake_src = types.ModuleType("src")
    fake_llm = types.ModuleType("src.llm")
    with patch.dict(sys.modules, {"openai": fake_openai, "src": fake_src,
                                  "src.llm": fake_llm,
                                  "src.llm.model_registry": fake_registry}):
        result = BoundedBankReAct(REQ, max_tool_rounds=3).run(model=selected, max_tokens=2048)
    return result, records


class CheckThreeIsolatedModels(unittest.TestCase):
    def test_01_configured_maxima_are_distinct(self):
        self.assertEqual(get_react_model_profile("hy4-preview")["reasoning_effort"], "high")
        self.assertEqual(get_react_model_profile("glm-5.3")["reasoning_effort"], "max")
        self.assertEqual(get_react_model_profile("deepseek-v4.1-flash")["reasoning_effort"], "max")

    def _check_route(self, model, expected_effort, extra_body_effort):
        result, rec = do_fake_run(model)
        self.assertEqual(result["requested_model"], model)
        self.assertEqual(rec["keys"], [model])
        self.assertEqual(len(rec["clients"]), 1)
        self.assertEqual(rec["clients"][0]["api_key"], "OFFLINE-FAKE-KEY:" + model)
        self.assertIn(model, rec["clients"][0]["base_url"])
        self.assertEqual(len(rec["requests"]), 2)
        first = rec["requests"][0]
        self.assertEqual(first["model"], CONF[model][1])
        self.assertEqual(result["api_model"], CONF[model][1])
        self.assertEqual(first["extra_body"]["thinking"]["type"], "enabled")
        if extra_body_effort:
            self.assertEqual(first["extra_body"]["reasoning_effort"], expected_effort)
            self.assertNotIn("reasoning_effort", first)
        else:
            self.assertEqual(first["reasoning_effort"], expected_effort)
        self.assertEqual(result["tool_trace"][0]["observation"]["limits"]["min_transfer_amount"]["value"], "50")
        self.assertEqual(rec["requests"][1]["messages"][-1]["tool_call_id"], "tool-1")
        reasoning_msgs = [m for m in rec["requests"][1]["messages"] if m["role"] == "assistant"]
        self.assertEqual("reasoning_content" in reasoning_msgs[-1], model != "glm-5.3")
        self.assertNotIn("PRIVATE", json.dumps(result))
        self.assertEqual(rec["closed"], 1)

    def test_02_hy4_high_and_own_key(self):
        self._check_route("hy4-preview", "high", True)

    def test_03_glm_max_and_own_key(self):
        self._check_route("glm-5.3", "max", True)

    def test_04_deepseek_max_and_own_key(self):
        self._check_route("deepseek-v4.1-flash", "max", False)

    def test_05_no_unknown_model_fallback(self):
        with self.assertRaises(ValueError):
            get_react_model_profile("unknown")

    def test_06_block_mismatched_registry_model(self):
        for model in CONF:
            wrong = next(name for key, (_, name) in CONF.items() if key != model)
            with self.subTest(model=model), self.assertRaises(RuntimeError):
                do_fake_run(model, registry_api_model=wrong)

    def test_07_block_mismatched_response_model(self):
        with self.assertRaises(RuntimeError):
            do_fake_run("glm-5.3", returned_model="deepseek-flash")

    def test_08_capped_tool_calls_and_model_turns(self):
        result, rec = do_fake_run("hy4-preview", three_tools=True)
        self.assertEqual(result["status"], "TOOL_BUDGET_REACHED")
        self.assertEqual(result["tool_actions_executed"], 3)
        self.assertEqual(len(rec["requests"]), 1)

    def test_09_generation_has_no_benchmark(self):
        main = (ROOT / "ai_main.py").read_text(encoding="utf-8-sig")
        self.assertNotIn("compare_groups(", main)
        self.assertIn("benchmark=EVALUATION_ONLY", main)
        self.assertIn("get_react_model_profile(selected_generation_model)", main)

    def test_10_ui_preserves_three_prompt_families_and_three_switches(self):
        app = (ROOT / "app.py").read_text(encoding="utf-8-sig")
        ast.parse(app)
        for key in ("uat_bank_v1_react_hy4_preview", "uat_bank_v1_react_glm53",
                    "uat_bank_v1_react_enabled"):
            self.assertIn(key, app)
        # 三个模型的 H 版本由 model_registry 统一提供，避免页面与后端错配。
        self.assertIn('get_generator_prompt_versions(selected_generation_model)', app)

    def test_11_preserved_generator_and_reviewer_stage(self):
        text = (ROOT / "ai_main.py").read_text(encoding="utf-8-sig")
        ast.parse(text)
        self.assertLess(text.index("bank_v1_plan = prepare_bank_v1("),
                        text.index("    graph = build_uat_workflow("))
        self.assertIn("BankV1GeneratorClient(", text)
        self.assertIn("BankV1ReviewerClient(", text)

    def test_12_configured_model_reply_identity(self):
        self.assertTrue(_same_model_family("hy4-preview", "hy4-preview"))
        self.assertTrue(_same_model_family("glm-5.3", "glm-5.3"))
        self.assertTrue(_same_model_family("deepseek-v4.1-flash", "deepseek-flash"))
        self.assertFalse(_same_model_family("hy4-preview", "deepseek-flash"))


if __name__ == "__main__":
    print("Three-model BANK_V1 ReAct smoke tests; offline mocks only; no real Runs modified.")
    result = unittest.TextTestRunner(verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(CheckThreeIsolatedModels))
    sys.exit(0 if result.wasSuccessful() else 1)
