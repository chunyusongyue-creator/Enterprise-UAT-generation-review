"""Model identity for the optional Direct API backend.

Keep the old public model IDs in the UI and experiment manifests.  Only map
those IDs to provider-specific API IDs here; CodeBuddy CLI is unaffected.
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class APIModelConfig:
    ui_model: str
    api_model: str
    provider: str
    base_url: str
    api_key_env: str
    reasoning_effort: str = "high"  # HY4-preview supports High as its maximum; GLM/DeepSeek override to Max.
    # Optional second endpoint: used only when the primary one rejects the
    # request (bad token / wrong model name / quota), never silently for
    # ordinary content errors.
    fallback_base_url: str = ""
    fallback_provider: str = ""
    fallback_api_key_env: str = ""


API_MODELS: dict[str, APIModelConfig] = {
    "hy4-preview": APIModelConfig(
        ui_model="hy4-preview",
        api_model="hy4-preview",
        provider="Tencent Cloud TokenHub",
        base_url="https://tokenhub.tencentmaas.com/v1",
        api_key_env="TENCENT_TOKENHUB_API_KEY",
    ),
    "glm-5.3": APIModelConfig(
        ui_model="glm-5.3",
        api_model="glm-5.3",
        provider="CodeDuo",
        base_url="https://api.codeduo.ai",
        api_key_env="GLM53_API_KEY",
        reasoning_effort="max",
    ),
    "deepseek-v4.1-flash": APIModelConfig(
        ui_model="deepseek-v4.1-flash",
        # api_model="deepseek-flash",
        api_model="deepseek-v4.1-flash",
        provider="DeepSeek",
        base_url="https://api.deepseek.com",
        api_key_env="DEEPSEEK_API_KEY",
        reasoning_effort="max",
        # 官方端点不通/无额度时自动改走 GINKA 网关（同一把 Key，除非另设 GINKA_API_KEY）。
        fallback_base_url="https://api.ginka.cloud/v1",
        fallback_provider="GINKA",
        fallback_api_key_env="GINKA_API_KEY",
    ),
}


def api_endpoints_with_status(
        model: str) -> tuple[list[tuple[str, str, str]], list[dict]]:
    """[(base_url, api_key, provider)] in attempt order, plus skip reasons.

    A fallback endpoint is only eligible when it has its OWN credential.
    Reusing the primary provider's key for a different gateway is not a valid
    fallback: it would spend the same credential twice and hide a missing
    configuration, so such an endpoint is skipped and the reason is recorded.
    """
    config = get_api_model_config(model)
    primary = (str(config.base_url), get_api_key(model), str(config.provider))
    endpoints = [primary]
    skipped: list[dict] = []
    fallback_url = str(config.fallback_base_url or "").strip()
    if fallback_url and fallback_url != primary[0]:
        provider = str(config.fallback_provider or "FALLBACK")
        env_name = str(config.fallback_api_key_env or "").strip()
        fallback_key = os.getenv(env_name, "").strip() if env_name else ""
        if not fallback_key:
            skipped.append({
                "provider": provider,
                "endpoint": fallback_url,
                "reason": "FALLBACK_KEY_MISSING",
                "detail": (
                    f"{env_name or 'fallback credential'} 未配置；"
                    "不会复用主端点 Key 冒充备选凭据。"),
            })
        elif fallback_key == primary[1]:
            skipped.append({
                "provider": provider,
                "endpoint": fallback_url,
                "reason": "FALLBACK_KEY_REUSES_PRIMARY",
                "detail": (
                    f"{env_name} 与主端点 Key 相同；不视为独立备选凭据。"),
            })
        else:
            endpoints.append((fallback_url, fallback_key, provider))
    return endpoints, skipped


def api_endpoints(model: str) -> list[tuple[str, str, str]]:
    """[(base_url, api_key, provider)] in attempt order: primary, valid fallback."""
    return api_endpoints_with_status(model)[0]


_DEEPSEEK_OFFICIAL_ALIASES = {
    "deepseek-v4.1-flash", "deepseek-v4.1-flash-1017", "deepseek-v4.1-flash-0910",
}


def request_model_for(model: str, base_url: str) -> str:
    """Provider-specific model id for one endpoint (DeepSeek official uses the alias)."""
    configured = str(get_api_model_config(model).api_model)
    if "api.deepseek.com" in str(base_url).lower() and configured.lower() in _DEEPSEEK_OFFICIAL_ALIASES:
        return "deepseek-flash"
    return configured


def is_endpoint_problem(exc: BaseException) -> bool:
    """True only for endpoint-level rejections worth retrying on the fallback.

    Bad/expired token, unknown model, over-quota, 4xx request-format rejection
    and connection failures are endpoint problems. Rate limits and ordinary
    content errors are not silently replayed elsewhere.
    """
    status = getattr(exc, "status_code", None)
    if status in (400, 401, 402, 403, 404):
        return True
    text = str(exc).lower()
    for marker in ("invalid token", "authentication", "unauthorized",
                   "insufficient quota", "insufficient_user_quota",
                   "model_not_found", "does not exist", "invalid api key",
                   "connection error", "apiconnectionerror",
                   "name or service not known", "getaddrinfo", "ssl"):
        if marker in text:
            return True
    return False


def get_api_model_config(model: str) -> APIModelConfig:
    normalized = str(model or "").strip().lower()
    if normalized not in API_MODELS:
        raise ValueError(
            f"Direct API 不支持模型 {model!r}；"
            f"可选择：{', '.join(API_MODELS)}"
        )
    return API_MODELS[normalized]


def get_api_key(model: str) -> str:
    config = get_api_model_config(model)
    value = os.getenv(config.api_key_env, "").strip()
    if not value:
        raise RuntimeError(
            f"Direct API credential missing for {config.provider}: set "
            f"{config.api_key_env} in the project .env or the environment, then "
            "restart the local service. Never write the key into source code."
        )
    return value


# ============================================================
# Generator prompt routing manifest (shared by BOTH backends)
# ============================================================
# H0 uses the common baseline generator.  H1+ choose the
# corresponding model-specific generator implementation.
# This manifest deliberately does NOT load or rewrite any prompt.
# The upstream ai_main/Agent must select the implementation and
# pass its actual Prompt to create_llm_client(...).
GENERATOR_PROMPT_CLASS_NAMES: dict[str, dict[str, str]] = {
    "hy4-preview": {
        "H0": "AITestCaseGenerator",
        "H1": "AITestCaseGeneratorH1",
        "H2": "AITestCaseGeneratorH2",
        "H3": "AITestCaseGeneratorH3",
        "H4": "AITestCaseGeneratorH4",
    },
    "glm-5.3": {
        "H0": "AITestCaseGenerator",
        "H1": "AITestCaseGeneratorH1GLM53",
        "H2": "AITestCaseGeneratorH2GLM53",
        "H3": "AITestCaseGeneratorH3GLM53",
    },
    "deepseek-v4.1-flash": {
        "H0": "AITestCaseGenerator",
        "H1": "AITestCaseGeneratorH1DeepSeek",
        "H2": "AITestCaseGeneratorH2DeepSeek",
    },
}


def get_generator_prompt_versions(model: str) -> tuple[str, ...]:
    """Return allowed H versions for the UI model identity, not the API alias."""
    config = get_api_model_config(model)
    return tuple(GENERATOR_PROMPT_CLASS_NAMES[config.ui_model])


def get_generator_prompt_class_name(model: str, version: str) -> str:
    """Fail closed for unsupported model/H combinations (never silently use HY4)."""
    config = get_api_model_config(model)
    normalized_version = str(version or "").strip().upper()
    routes = GENERATOR_PROMPT_CLASS_NAMES[config.ui_model]
    if normalized_version not in routes:
        raise ValueError(
            f"{config.ui_model} 不支持 Generator Prompt {version!r}；"
            f"只支持：{', '.join(routes)}"
        )
    return routes[normalized_version]


def get_all_generator_prompt_routes() -> tuple[tuple[str, str, str, str], ...]:
    """24 expected route declarations: backend, UI model, H version, Agent class."""
    return tuple(
        (backend, model, version, generator_class)
        for backend in ("codebuddy_cli", "direct_api")
        for model, versions in GENERATOR_PROMPT_CLASS_NAMES.items()
        for version, generator_class in versions.items()
    )
