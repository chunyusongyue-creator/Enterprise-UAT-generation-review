"""Direct OpenAI-compatible UAT client for Hy4, GLM and DeepSeek.

Public contract (unchanged): DirectAPIClient.generate_structured(prompt, schema).
No CodeBuddy CLI or subprocess; no hidden per-call model retries. The existing
Adaptive Generator remains the sole owner of failed-batch retry/split policy.
The exact caller-provided UAT JSON Schema is validated before returning.
"""
from __future__ import annotations

import json
import os
import hashlib
from typing import Any, Iterator

from .api_failure_policy import (
    ApiAttemptBudget,
    ENDPOINT_SWITCHABLE,
    SUCCESS,
    TRANSIENT,
    backoff_seconds,
    classify_exception,
    retry_after_seconds,
    sleep_before_retry,
)
from .model_registry import get_api_key, get_api_model_config


class DirectAPIClient:
    def __init__(
        self,
        model: str | None = None,
        timeout: int = 300,
        setting_sources: str = "project",
        system_prompt: str | None = None,
        skill_names: Any = None,
        request_budget_guard=None,
        **kwargs: Any,
    ) -> None:
        # Optional Issue-ReAct request-level guard. Normal Generator/Reviewer
        # clients leave this None and keep their existing behaviour.
        self.request_budget_guard = request_budget_guard
        # Keep the original registry/key lookup and the mutable timeout.
        self.model = (model or os.getenv("UAT_MODEL_FAMILY")
                      or os.getenv("UAT_CODEBUDDY_MODEL") or "").strip().lower()
        self.config = get_api_model_config(self.model)
        self.timeout = int(timeout)
        self.setting_sources = setting_sources
        self.system_prompt = system_prompt or ""
        self.skill_names = list(skill_names or [])
        self.last_usage: dict[str, int] = {}
        self.last_response_model = ""

    @property
    def _request_model(self) -> str:
        """Correct the historic UI model alias only for DeepSeek's own API."""
        return self._request_model_for(self.config.base_url)

    def _request_model_for(self, base_url: str) -> str:
        from src.llm.model_registry import request_model_for
        return request_model_for(self.model, base_url)

    def _api_endpoints(self) -> list[tuple[str, str, str]]:
        """Primary endpoint first; configured fallback (e.g. GINKA) second."""
        from src.llm.model_registry import api_endpoints as _api_endpoints
        return _api_endpoints(self.model)

    def _api_endpoints_with_status(self):
        """Endpoints plus the explicit reasons any fallback was skipped."""
        from src.llm.model_registry import api_endpoints_with_status
        return api_endpoints_with_status(self.model)

    @staticmethod
    def _should_try_fallback(exc: Exception) -> bool:
        """Only endpoint-level rejections justify another provider."""
        from src.llm.model_registry import is_endpoint_problem
        return is_endpoint_problem(exc)

    @property
    def _is_hy4(self) -> bool:
        return self._request_model.lower().startswith("hy4")

    @staticmethod
    def _response_format(schema: dict[str, Any], is_hy4: bool) -> dict[str, Any]:
        # Tencent TokenHub documents native schema-constrained JSON output.
        # DeepSeek's Chat Completions endpoint supports json_object, NOT
        # json_schema; the same is used for GLM for broad compatibility.
        if is_hy4:
            return {
                "type": "json_schema",
                "json_schema": {"name": "uat_structured_output", "schema": schema},
            }
        return {"type": "json_object"}

    @staticmethod
    def _strip_fence(value: str) -> str:
        s = value.lstrip("\ufeff").strip()
        if s.startswith("```"):
            lines = s.splitlines()
            if len(lines) >= 2 and lines[-1].strip() == "```":
                return "\n".join(lines[1:-1]).strip()
            s = s.split("\n", 1)[-1]
            s = s.rsplit("```", 1)[0]
        return s.strip()

    @classmethod
    def _decode_json(cls, raw: Any) -> Any:
        """Only parse actual JSON; never guess missing business fields."""
        current = raw
        for _ in range(4):
            if not isinstance(current, str):
                return current
            text = cls._strip_fence(current)
            if not text:
                return current
            try:
                decoded = json.loads(text)
            except (ValueError, TypeError):
                return current
            if decoded == current:
                return decoded
            current = decoded
        return current

    @classmethod
    def _parse_object(cls, content: str) -> dict[str, Any]:
        """Maintain compatibility with code calling the old helper."""
        data = cls._decode_json(content)
        if not isinstance(data, dict):
            raise RuntimeError("Direct API 返回内容不是 JSON object（可能为空或被截断）。")
        return data

    @classmethod
    def _iter_candidates(cls, value: Any, depth: int = 0) -> Iterator[dict[str, Any]]:
        """Recover common gateway wrappers without fabricating test cases."""
        if depth > 8:
            return
        if isinstance(value, str):
            parsed = cls._decode_json(value)
            if parsed is not value and not (isinstance(parsed, str) and parsed == value):
                yield from cls._iter_candidates(parsed, depth + 1)
                return
            # Only the complete JSON document can be trusted; do not recover
            # snippets from truncated responses or invent closing braces.
            return
        if isinstance(value, dict):
            yield value
            for key in (
                "structured_output", "structuredOutput", "result", "output",
                "final_output", "finalOutput", "response", "data", "payload",
                "content", "message", "text", "value", "arguments", "json",
            ):
                if key in value:
                    yield from cls._iter_candidates(value[key], depth + 1)
        elif isinstance(value, list):
            # Some gateways return [{type: 'text', text: '{...}'}].
            for item in value:
                yield from cls._iter_candidates(item, depth + 1)

    @classmethod
    def _normalize_to_schema(cls, value: Any, schema: dict[str, Any]) -> Any:
        """Convert ONLY provably encoded JSON strings to required object/array types.

        Does not add required fields, change numbers, rewrite business content,
        or relax any JSON Schema constraints.
        """
        if not isinstance(schema, dict):
            return value
        wanted = schema.get("type")
        if isinstance(wanted, list):
            wanted = next((item for item in wanted if item != "null"), None)
        if isinstance(value, str) and wanted in ("object", "array"):
            parsed = cls._decode_json(value)
            if (wanted == "object" and isinstance(parsed, dict)) or (
                wanted == "array" and isinstance(parsed, list)
            ):
                value = parsed
        if isinstance(value, dict):
            props = schema.get("properties")
            if not isinstance(props, dict):
                return value
            return {
                key: cls._normalize_to_schema(item, props[key]) if key in props else item
                for key, item in value.items()
            }
        if isinstance(value, list) and isinstance(schema.get("items"), dict):
            return [cls._normalize_to_schema(item, schema["items"]) for item in value]
        return value

    @classmethod
    def _validated_result(cls, content: Any, schema: dict[str, Any]) -> dict[str, Any]:
        from jsonschema import ValidationError, validate

        # Validate with the original caller schema; no weaker subset is used.
        first_failure: str | None = None
        candidates = 0
        for candidate in cls._iter_candidates(content):
            candidates += 1
            clean = cls._normalize_to_schema(candidate, schema)
            try:
                validate(instance=clean, schema=schema)
                return clean
            except ValidationError as exc:
                if first_failure is None:
                    path = "/".join(str(part) for part in exc.absolute_path) or "<root>"
                    first_failure = f"Path={path}; Rule={exc.validator}; Detail={exc.message[:240]}"
        if first_failure:
            raise RuntimeError(
                "SCHEMA_OUTPUT: Direct API 返回了 JSON，但不满足原 UAT Schema。"
                f" 检查了 {candidates} 个候选；{first_failure}"
            )
        raise RuntimeError(
            "SCHEMA_OUTPUT: Direct API 未返回可解析的完整 JSON object。"
            "可能是 JSON 模式返回空白、只有推理内容、或响应被截断。"
        )

    @staticmethod
    def _format_unsupported(exc: Exception) -> bool:
        """One fallback on an explicit request-format 400/422 only (no model retry)."""
        code = getattr(exc, "status_code", None)
        if code not in (400, 422):
            return False
        msg = str(exc).lower()
        return ("response_format" in msg or "json_schema" in msg or
                "unsupported schema" in msg or "schema is not supported" in msg)

    def _max_reasoning_effort(self) -> str:
        """Require each registered Direct API model's documented maximum.

        Fail closed if a registry value is unexpectedly lowered or missing.
        This setting applies to every call through this client, including
        Requirement Extraction, Generator, Reviewer and Selective Repair.
        """
        expected_max = {
            "hy4-preview": "high",
            "glm-5.3": "max",
            "deepseek-v4.1-flash": "max",
        }
        required = expected_max.get(self.model)
        configured = str(getattr(self.config, "reasoning_effort", "") or "").strip().lower()
        if required is None or configured != required:
            raise RuntimeError(
                f"Direct API 最高思考配置不一致：model={self.model!r}, "
                f"registry_effort={configured!r}, required_max={required!r}。"
                "已停止调用，不会静默降级到默认思考程度。"
            )
        return required

    def generate_structured(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(schema, dict) or not schema:
            raise ValueError("Direct API 必须提供非空 JSON Schema。")
        if not str(prompt or "").strip():
            raise ValueError("Direct API Prompt 不能为空。")

        try:
            from openai import OpenAI
        except ImportError as exc:
            raise RuntimeError("Direct API 需要安装 openai：pip install openai jsonschema") from exc
        try:
            import jsonschema  # noqa: F401; validate locally below
        except ImportError as exc:
            raise RuntimeError("Direct API 需要安装 jsonschema：pip install openai jsonschema") from exc

        schema_text = json.dumps(schema, ensure_ascii=False, separators=(",", ":"))
        # Audit-only fingerprint: no prompt contents or API keys are written.
        # This helps prove which exact upstream Prompt reached the API branch.
        prompt_sha256 = hashlib.sha256(str(prompt).encode("utf-8")).hexdigest()
        system_sha256 = hashlib.sha256(self.system_prompt.encode("utf-8")).hexdigest()
        print(
            f"[DirectAPI Prompt] UI_Model={self.model} | "
            f"UserChars={len(str(prompt))} | SystemChars={len(self.system_prompt)} | "
            f"UserSHA256={prompt_sha256} | SystemSHA256={system_sha256}",
            flush=True,
        )
        # Same four Skill files CodeBuddy loads via --setting-sources project.
        _system_prompt = self.system_prompt
        try:
            from .skill_loader import (
                augment_system_prompt, augment_system_prompt_for as _augment_for,
                skills_for_prompt,
            )
            _explicit_names = list(getattr(self, "skill_names", []) or [])
            _skill_names = list(_explicit_names) or skills_for_prompt(
                self.system_prompt)
            _system_prompt = (_augment_for(self.system_prompt, _skill_names)
                              if _explicit_names
                              else augment_system_prompt(self.system_prompt))
            if _skill_names:
                print(f"[DirectAPI Skill] injected={_skill_names}", flush=True)
        except Exception:  # noqa: BLE001 - skill injection must not break calls
            _system_prompt = self.system_prompt
        messages = [
            {
                "role": "system",
                "content": (
                    (_system_prompt + "\n\n" if _system_prompt else "")
                    + "Return only one valid JSON object matching the REQUIRED_OUTPUT_JSON_SCHEMA. "
                    "Include every required key, preserve the exact field types (array vs object vs string), "
                    "and ensure each array item matches its items schema. "
                    "Do not return the schema itself, Markdown, commentary or reasoning. "
                    "Never invent absent business rules."
                ),
            },
            {
                "role": "user",
                "content": (
                    str(prompt) + "\n\nREQUIRED_OUTPUT_JSON_SCHEMA=\n" + schema_text
                    + "\n\nOutput the completed JSON object only."
                ),
            },
        ]
        requested_max_output_tokens = int(os.getenv("UAT_API_MAX_OUTPUT_TOKENS", "100000"))
        if requested_max_output_tokens <= 0:
            raise ValueError("UAT_API_MAX_OUTPUT_TOKENS 必须为正整数。")
        # TokenHub limits hy4-preview to 64K output tokens. Keep the requested
        # 100K budget for other models, but never send an invalid HY4 limit.
        max_output_tokens = (min(requested_max_output_tokens, 65536)
                             if self._is_hy4 else requested_max_output_tokens)
        if max_output_tokens != requested_max_output_tokens:
            print(
                f"[DirectAPI Output Limit] Model={self._request_model} | "
                f"Requested={requested_max_output_tokens} | ProviderMax=65536 | "
                f"Effective={max_output_tokens}",
                flush=True,
            )

        reasoning_effort = self._max_reasoning_effort()
        response_format = self._response_format(schema, self._is_hy4)
        print(
            f"[DirectAPI Reasoning] Provider={self.config.provider} | "
            f"Model={self._request_model} | Thinking=enabled | "
            f"RequestedEffort={reasoning_effort} | HighestSupported=YES | "
            "FallbackToDefault=DISABLED",
            flush=True,
        )
        self.last_usage = {}
        self.last_response_model = ""
        budget = ApiAttemptBudget(
            module=str(os.getenv("UAT_API_STAGE", "") or "DirectAPI"))
        endpoints, skipped_endpoints = self._api_endpoints_with_status()
        for skipped in skipped_endpoints:
            budget.skip_endpoint(
                str(skipped.get("provider") or ""),
                str(skipped.get("endpoint") or ""),
                str(skipped.get("reason") or "FALLBACK_SKIPPED"))
            print(
                f"[DirectAPI Skip] Provider={skipped.get('provider')} | "
                f"Reason={skipped.get('reason')} | {skipped.get('detail', '')}",
                flush=True,
            )
        self.last_budget = budget
        response = None
        endpoint_index = 0
        while budget.can_attempt() and endpoint_index < len(endpoints):
            base_url, api_key, provider_label = endpoints[endpoint_index]
            request_model = self._request_model_for(base_url)
            attempt = budget.begin(provider_label, base_url)
            print(
                f"[DirectAPI] Provider={provider_label} | "
                f"Model={request_model} | request_attempt={attempt.attempt}/"
                f"{budget.max_attempts} | Timeout={self.timeout}s | "
                f"Max Output Tokens={max_output_tokens} | "
                f"Format={response_format['type']}",
                flush=True,
            )
            client = OpenAI(
                api_key=api_key,
                base_url=base_url,
                timeout=max(1, float(self.timeout)),
                max_retries=0,  # the shared budget is the only retry owner
            )
            try:
                parameters = {
                    "model": request_model,
                    "messages": messages,
                    "response_format": response_format,
                    "max_tokens": max_output_tokens,
                    # OpenAI SDK passes extra_body through to the provider's top-level
                    # JSON request. This works with older compatible SDK versions.
                    # Both fields remain present during the existing HY4 JSON-format
                    # fallback; no silent downgrade to provider defaults is allowed.
                    "extra_body": {
                        "thinking": {"type": "enabled"},
                        "reasoning_effort": reasoning_effort,
                    },
                }
                try:
                    if self.request_budget_guard is not None:
                        self.request_budget_guard(
                            "repair_or_reviewer",
                            f"direct-api-{provider_label}")
                    response = client.chat.completions.create(**parameters)
                except Exception as exc:
                    # Tencent's nonstandard gateways may reject json_schema.
                    # Fallback ONLY after a request-format 400/422, never for
                    # timeouts, missing keys, rate limits, or schema-invalid output.
                    if self._is_hy4 and self._format_unsupported(exc):
                        budget.finish(attempt, exc, "REQUEST_INVALID")
                        if not budget.can_attempt():
                            raise
                        attempt = budget.begin(provider_label, base_url)
                        print("[DirectAPI] Hy4 gateway rejected native schema format; "
                              "using json_object + unchanged local validation.",
                              flush=True)
                        parameters["response_format"] = {"type": "json_object"}
                        if self.request_budget_guard is not None:
                            self.request_budget_guard(
                                "repair_or_reviewer",
                                f"direct-api-{provider_label}-retry")
                        response = client.chat.completions.create(**parameters)
                    else:
                        raise
            except Exception as exc:
                category = classify_exception(exc)
                retry_after = (retry_after_seconds(exc)
                               if category == TRANSIENT else None)
                budget.finish(attempt, exc, category, retry_after)
                print(
                    f"[DirectAPI Error] Provider={provider_label} | Model={request_model} | "
                    f"request_attempt={attempt.attempt}/{budget.max_attempts} | "
                    f"Category={category} | Type={type(exc).__name__}: {str(exc)[:1200]}",
                    flush=True,
                )
                if category == TRANSIENT and budget.can_attempt():
                    delay = (retry_after if retry_after is not None
                             else backoff_seconds(attempt.attempt))
                    print(
                        f"[DirectAPI Retry] Provider={provider_label} | "
                        f"request_attempt={attempt.attempt + 1}/{budget.max_attempts} | "
                        f"Wait={delay:.1f}s",
                        flush=True,
                    )
                    sleep_before_retry(delay)
                    continue
                if (category in ENDPOINT_SWITCHABLE
                        and endpoint_index + 1 < len(endpoints)
                        and budget.can_attempt()):
                    print(
                        f"[DirectAPI Fallback] {provider_label} 拒绝请求"
                        f"（{category}: {type(exc).__name__}），"
                        f"改用备选端点 {endpoints[endpoint_index + 1][2]}",
                        flush=True,
                    )
                    endpoint_index += 1
                    continue
                if category == TRANSIENT:
                    raise budget.exhausted_failure(exc) from exc
                raise
            else:
                budget.finish(attempt, None, SUCCESS)
            finally:
                client.close()
            break

        if not getattr(response, "choices", None):
            raise RuntimeError("Direct API 请求返回成功，但没有任何 choices。")
        first = response.choices[0]
        self.last_response_model = str(getattr(response, "model", "") or "")
        usage = getattr(response, "usage", None)
        self.last_usage = {
            "prompt_tokens": int(getattr(usage, "prompt_tokens", 0) or 0),
            "completion_tokens": int(getattr(usage, "completion_tokens", 0) or 0),
            "total_tokens": int(getattr(usage, "total_tokens", 0) or 0),
        }
        reasoning_tokens = int(getattr(getattr(usage, "completion_tokens_details", None),
                                       "reasoning_tokens", 0) or 0)
        reason = str(getattr(first, "finish_reason", "") or "")
        print(
            f"[DirectAPI Usage] Provider={self.config.provider} | "
            f"Model={self.last_response_model or request_model} | "
            f"Input={self.last_usage['prompt_tokens']} | "
            f"Output={self.last_usage['completion_tokens']} | "
            f"Reasoning={reasoning_tokens} | Total={self.last_usage['total_tokens']} | "
            f"Finish={reason or '-'}", flush=True,
        )
        if reason == "length":
            raise RuntimeError(
                "OUTPUT_TRUNCATED: Direct API 在 max_tokens 达到上限后中断生成。"
                f" 当前 UAT_API_MAX_OUTPUT_TOKENS={max_output_tokens}；"
                "请提高上限或让 Generator 拆成更小 Batch。"
            )
        if reason and reason not in ("stop",):
            raise RuntimeError(f"Direct API 提前停止生成（finish_reason={reason}），未产生可用 UAT 结果。")
        try:
            # Reasoning text isn't a final JSON answer and must never be parsed.
            content = getattr(first.message, "content", None)
            return self._validated_result(content, schema)
        except Exception as exc:
            print(
                f"[DirectAPI Error] Provider={self.config.provider} | Model={request_model} | "
                f"Type={type(exc).__name__}: {str(exc)[:1200]}", flush=True,
            )
            raise RuntimeError(f"Direct API 输出解析或 Schema 校验失败：{exc}") from exc
