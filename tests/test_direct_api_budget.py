# -*- coding: utf-8 -*-
"""DirectAPIClient request-boundary budget tests (fake transport, no API)."""
from __future__ import annotations

import json
import sys
import types
import unittest
from unittest import mock

from src.llm import direct_api_client as direct_module
from src.llm.direct_api_client import DirectAPIClient


class _Response:
    def __init__(self):
        self.model = "deepseek-v4.1-flash"
        self.usage = types.SimpleNamespace(
            prompt_tokens=1, completion_tokens=1)
        self.choices = [types.SimpleNamespace(
            finish_reason="stop",
            message=types.SimpleNamespace(
                content=json.dumps({"ok": True}),
                tool_calls=None,
                reasoning_content=None))]


class _EndpointUnavailable(RuntimeError):
    """A real endpoint-level rejection (401), not a generic content error."""
    status_code = 401


class _FakeOpenAI:
    calls = []
    fail_first = False

    def __init__(self, **kwargs):
        self.chat = types.SimpleNamespace(
            completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        type(self).calls.append(dict(kwargs))
        if type(self).fail_first and len(type(self).calls) == 1:
            raise _EndpointUnavailable("endpoint unavailable")
        return _Response()

    def close(self):
        return None


class DirectApiBudgetTests(unittest.TestCase):
    def setUp(self):
        _FakeOpenAI.calls = []
        _FakeOpenAI.fail_first = False
        self.config = types.SimpleNamespace(
            base_url="https://a.example", api_model="deepseek-v4.1-flash",
            provider="test", reasoning_effort="max")
        self.patches = [
            mock.patch.object(
                direct_module, "get_api_model_config",
                return_value=self.config),
            mock.patch.object(
                direct_module, "get_api_key", return_value="key"),
        ]
        # Patch the registry helpers imported inside generate_structured.
        self.registry_patches = [
            mock.patch("src.llm.model_registry.api_endpoints",
                       return_value=[("https://a.example", "key", "A")]),
            mock.patch("src.llm.model_registry.request_model_for",
                       return_value="deepseek-v4.1-flash"),
            mock.patch("src.llm.model_registry.is_endpoint_problem",
                       return_value=True),
        ]
        self.fake_openai = types.ModuleType("openai")
        self.fake_openai.OpenAI = _FakeOpenAI
        for patch in self.patches + self.registry_patches:
            patch.start()
        sys.modules["openai"] = self.fake_openai

    def tearDown(self):
        for patch in self.registry_patches + self.patches:
            patch.stop()
        sys.modules.pop("openai", None)

    def _client(self, guard=None):
        return DirectAPIClient(
            model="deepseek-v4.1-flash",
            request_budget_guard=guard)

    def test_one_request_consumes_one_budget(self):
        used = []
        client = self._client(
            lambda stage, rid: used.append(stage))
        client.generate_structured("prompt", {
            "type": "object", "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"]})
        self.assertEqual(len(used), 1)
        self.assertEqual(len(_FakeOpenAI.calls), 1)

    def test_budget_denial_sends_no_request(self):
        def deny(stage, rid):
            raise RuntimeError("BUDGET_EXHAUSTED")

        client = self._client(deny)
        with self.assertRaises(RuntimeError):
            client.generate_structured("prompt", {
                "type": "object", "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"]})
        self.assertEqual(len(_FakeOpenAI.calls), 0)

    def test_fallback_consumes_second_budget(self):
        used = []
        _FakeOpenAI.fail_first = True
        client = self._client(
            lambda stage, rid: used.append(stage))
        with mock.patch(
                "src.llm.model_registry.api_endpoints",
                return_value=[
                    ("https://a.example", "key", "A"),
                    ("https://b.example", "key2", "B"),
                ]):
            client.generate_structured("prompt", {
                "type": "object",
                "properties": {"ok": {"type": "boolean"}},
                "required": ["ok"]})
        self.assertEqual(len(used), 2)
        self.assertEqual(len(_FakeOpenAI.calls), 2)


if __name__ == "__main__":
    unittest.main()
