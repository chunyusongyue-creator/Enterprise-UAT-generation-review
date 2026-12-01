"""Recovered regression: ReAct may exceed the old fixed 3-tool cap and summarize.

Source: Session temporary ``.tmp_test_react4.py`` (executed successfully before
cleanup: COMPLETED, 4 tool observations, 5 model turns, 40-action safety budget).
Only the external OpenAI SDK boundary is faked; the real BoundedBankReAct and
tool allowlist/execution logic run.
"""
from __future__ import annotations

import copy
import json
import sys
import types
import unittest
from unittest.mock import patch

from bank_uat.react import BoundedBankReAct

REQ = {"requirements": [
    {"requirement_id": "REQ-001", "title": "A", "description": "A source",
     "acceptance_criteria": ["A1"]},
    {"requirement_id": "REQ-002", "title": "B", "description": "B source",
     "acceptance_criteria": ["B1"]},
]}


def _tool_call(name: str, requirement_id: str, call_id: int):
    fn = types.SimpleNamespace(name=name,
                               arguments=json.dumps({"requirement_id": requirement_id}))
    tool = types.SimpleNamespace(id="tool-%d" % call_id, function=fn)
    msg = types.SimpleNamespace(content=None, reasoning_content="", tool_calls=[tool])
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=msg, finish_reason="tool_calls")],
        usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1))


def _final():
    msg = types.SimpleNamespace(content="done after four observed tools",
                                reasoning_content="", tool_calls=[])
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=msg, finish_reason="stop")],
        usage=types.SimpleNamespace(prompt_tokens=1, completion_tokens=1))


class _Completions:
    def __init__(self):
        self.calls = []
        self.responses = [
            _tool_call("read_requirement", "REQ-001", 1),
            _tool_call("lookup_risk_questions", "REQ-001", 2),
            _tool_call("check_explicit_amount_limits", "REQ-002", 3),
            _tool_call("read_requirement", "REQ-002", 4),
            _final(),
        ]

    def create(self, **kwargs):
        self.calls.append(copy.deepcopy(kwargs))
        return self.responses[len(self.calls) - 1]


class ReactBeyondThreeToolsTests(unittest.TestCase):
    def test_react_four_tools_then_final_summary(self):
        completions = _Completions()

        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.chat = types.SimpleNamespace(completions=completions)

            def close(self):
                pass

        fake_openai = types.ModuleType("openai")
        fake_openai.OpenAI = FakeOpenAI
        src = types.ModuleType("src")
        llm = types.ModuleType("src.llm")
        registry = types.ModuleType("src.llm.model_registry")
        registry.get_api_model_config = lambda model: types.SimpleNamespace(
            provider="deepseek", api_model="deepseek-flash",
            base_url="https://example.invalid")
        registry.get_api_key = lambda model: "fake"
        registry.api_endpoints = lambda model: [
            ("https://example.invalid", "fake", "deepseek")]
        registry.request_model_for = lambda model, url: "deepseek-flash"
        registry.is_endpoint_problem = lambda exc: False
        with patch.dict(sys.modules, {"openai": fake_openai, "src": src,
                                      "src.llm": llm,
                                      "src.llm.model_registry": registry}):
            result = BoundedBankReAct(REQ).run()

        self.assertEqual(result["status"], "COMPLETED")
        self.assertEqual(len(result["tool_trace"]), 4)
        self.assertEqual(result["model_turns_used"], 5)
        self.assertEqual(len(completions.calls), 5)
        self.assertGreaterEqual(result["max_tool_actions"], 4)
        self.assertEqual(result["tool_trace"][0]["observation"]["authority"],
                         "UPLOADED_REQUIREMENT")
        self.assertEqual(result["tool_trace"][2]["args"]["requirement_id"], "REQ-002")


if __name__ == "__main__":
    unittest.main(verbosity=2)
