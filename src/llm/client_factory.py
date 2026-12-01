"""Single switching point; the existing CodeBuddyClient remains untouched."""
from __future__ import annotations

import os
from typing import Any


def normalize_backend(backend: str | None = None) -> str:
    value = str(backend or os.getenv("UAT_LLM_BACKEND") or "codebuddy_cli").strip().lower()
    if value not in ("codebuddy_cli", "direct_api"):
        raise ValueError(f"未知 LLM Backend：{value!r}")
    return value


class _LanguageConstrainedClient:
    """Append the Requirement-language clause to every business prompt."""

    def __init__(self, inner, clause: str) -> None:
        self._inner = inner
        self._clause = clause

    def generate_structured(self, prompt, schema):
        if not self._clause:
            return self._inner.generate_structured(prompt, schema)
        return self._inner.generate_structured(
            str(prompt) + "\n\n" + self._clause, schema)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def _with_language(client, language_map):
    if not language_map:
        return client
    try:
        from src.uat_chat.prompts import language_constraint
        clause = language_constraint(language_map)
    except Exception:  # noqa: BLE001 - never block a client
        return client
    return _LanguageConstrainedClient(client, clause)


def create_llm_client(*, backend: str | None = None, model: str | None = None,
                      prompt_version: str | None = None,
                      skill_names: Any = None,
                      language_map: Any = None, **kwargs: Any):
    """Keep CodeBuddy behavior; use the *web-selected* model for Direct API.

    ``prompt_version`` is optional so existing Agent call sites are unchanged.
    When supplied by the pipeline it validates the model/H combination, but
    it NEVER synthesizes or substitutes the actual Prompt text.
    """
    choice = normalize_backend(backend)
    selected_model = str(model).strip() if model is not None else ""

    if prompt_version is not None:
        # The pipeline is still responsible for choosing the right Agent class.
        from .model_registry import get_generator_prompt_class_name
        version_model = (selected_model or os.getenv("UAT_CODEBUDDY_MODEL", "").strip()
                         or os.getenv("UAT_MODEL_FAMILY", "").strip())
        get_generator_prompt_class_name(version_model, prompt_version)

    if choice == "codebuddy_cli":
        from .codebuddy_client import CodeBuddyClient
        if model is not None:
            kwargs["model"] = model
        from .request_gate import GatedClient
        return GatedClient(_with_language(CodeBuddyClient(**kwargs), language_map))

    # The UI/ai_main set UAT_CODEBUDDY_MODEL to the selected public model ID.
    # Never let the legacy UAT_MODEL_FAMILY override that selection.
    selected_model = (selected_model or os.getenv("UAT_CODEBUDDY_MODEL", "").strip()
                      or os.getenv("UAT_MODEL_FAMILY", "").strip())
    from .direct_api_client import DirectAPIClient
    if skill_names:
        kwargs["skill_names"] = list(skill_names)
    from .request_gate import GatedClient
    return GatedClient(_with_language(
        DirectAPIClient(model=selected_model, **kwargs), language_map))
