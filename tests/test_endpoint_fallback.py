# -*- coding: utf-8 -*-
"""Offline tests: DeepSeek 官方端点优先，失败后自动改用 GINKA 备选端点。

不联网、不调用真实模型：用假的 OpenAI 客户端模拟 401 与成功响应。
"""
from __future__ import annotations

import os
import sys
import unittest
from types import SimpleNamespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("DEEPSEEK_API_KEY", "sk-offline-test-key")
# The fallback endpoint deliberately requires its own credential; a distinct
# offline test key keeps the test faithful to that safety rule.
os.environ.setdefault("GINKA_API_KEY", "sk-offline-ginka-test-key")

from src.llm import direct_api_client as api  # noqa: E402
from src.llm.direct_api_client import DirectAPIClient  # noqa: E402
from src.llm.model_registry import api_endpoints, get_api_model_config  # noqa: E402

SCHEMA = {"type": "object", "properties": {"ok": {"type": "integer"}},
          "required": ["ok"]}


class AuthError(Exception):
    status_code = 401


class QuotaError(Exception):
    status_code = 403


class RateLimitError(Exception):
    status_code = 429


class ServerError(Exception):
    status_code = 500


def _response(content='{"ok": 1}'):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content),
                                 finish_reason="stop")],
        model="deepseek-flash",
        usage=None,
    )


class FakeCompletions:
    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        action = self.behaviour(len(self.calls))
        if isinstance(action, Exception):
            raise action
        return action


class FakeOpenAI:
    """Records base_url and replays a scripted sequence of results."""

    script: list = []
    seen_urls: list = []
    seen_models: list = []

    def __init__(self, api_key=None, base_url=None, timeout=None, max_retries=None):
        self.base_url = base_url
        FakeOpenAI.seen_urls.append(base_url)
        index = len(FakeOpenAI.seen_urls) - 1
        result = FakeOpenAI.script[index] if index < len(FakeOpenAI.script) else _response()
        self.chat = SimpleNamespace(completions=FakeCompletions(lambda n: result))
        self.closed = False

    def close(self):
        self.closed = True


class EndpointOrderTests(unittest.TestCase):
    def test_01_official_first_then_ginka(self):
        config = get_api_model_config("deepseek-v4.1-flash")
        self.assertIn("api.deepseek.com", config.base_url)
        self.assertIn("api.ginka.cloud", config.fallback_base_url)
        urls = [item[0] for item in api_endpoints("deepseek-v4.1-flash")]
        self.assertEqual(urls, ["https://api.deepseek.com",
                                "https://api.ginka.cloud/v1"])

    def test_02_other_models_have_no_fallback(self):
        self.assertEqual(get_api_model_config("glm-5.3").fallback_base_url, "")
        self.assertEqual(get_api_model_config("hy4-preview").fallback_base_url, "")

    def test_03_model_alias_only_for_official(self):
        client = DirectAPIClient(model="deepseek-v4.1-flash")
        self.assertEqual(client._request_model_for("https://api.deepseek.com"), "deepseek-flash")
        self.assertEqual(client._request_model_for("https://api.ginka.cloud/v1"),
                         "deepseek-v4.1-flash")

    def test_04_fallback_only_for_endpoint_problems(self):
        self.assertTrue(DirectAPIClient._should_try_fallback(AuthError("401 Invalid token")))
        self.assertTrue(DirectAPIClient._should_try_fallback(QuotaError("insufficient quota")))
        self.assertTrue(DirectAPIClient._should_try_fallback(ServerError("model_not_found")))
        self.assertFalse(DirectAPIClient._should_try_fallback(RateLimitError("429")))
        self.assertFalse(DirectAPIClient._should_try_fallback(ValueError("bad prompt")))


class FallbackRunTests(unittest.TestCase):
    def setUp(self):
        import openai
        self._openai = openai
        self.original = openai.OpenAI
        openai.OpenAI = FakeOpenAI
        FakeOpenAI.seen_urls = []
        FakeOpenAI.script = []

    def tearDown(self):
        self._openai.OpenAI = self.original

    def test_10_auth_failure_falls_back_to_ginka(self):
        FakeOpenAI.script = [AuthError("Error code: 401 - Invalid token"), _response()]
        client = DirectAPIClient(model="deepseek-v4.1-flash")
        result = client.generate_structured("hello", SCHEMA)
        self.assertEqual(result, {"ok": 1})
        self.assertEqual(FakeOpenAI.seen_urls,
                         ["https://api.deepseek.com", "https://api.ginka.cloud/v1"])
        self.assertEqual(client.last_response_model, "deepseek-flash")

    def test_11_official_success_never_touches_ginka(self):
        FakeOpenAI.script = [_response()]
        DirectAPIClient(model="deepseek-v4.1-flash").generate_structured("hello", SCHEMA)
        self.assertEqual(FakeOpenAI.seen_urls, ["https://api.deepseek.com"])

    def test_12_both_fail_raises_original_error(self):
        FakeOpenAI.script = [AuthError("401 Invalid token"),
                             AuthError("401 Invalid token")]
        with self.assertRaises(AuthError):
            DirectAPIClient(model="deepseek-v4.1-flash").generate_structured("hello", SCHEMA)
        self.assertEqual(len(FakeOpenAI.seen_urls), 2)

    def test_13_rate_limit_is_not_silently_replayed(self):
        # Current Direct API policy may retry a 429 within the bounded request
        # budget, but it must never fall back to another endpoint and must
        # surface the failure (no silent success).
        FakeOpenAI.script = [RateLimitError("429 too many requests")] * 3
        with self.assertRaises(Exception):
            DirectAPIClient(model="deepseek-v4.1-flash").generate_structured(
                "hello", SCHEMA)
        self.assertTrue(FakeOpenAI.seen_urls)
        self.assertEqual(set(FakeOpenAI.seen_urls),
                         {"https://api.deepseek.com"})
        self.assertLessEqual(len(FakeOpenAI.seen_urls), 3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
