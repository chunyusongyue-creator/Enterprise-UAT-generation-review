"""System configuration metadata. Secrets are never returned."""
from __future__ import annotations

import os
import sys

from fastapi import APIRouter

from uat_services import paths

from .. import deps

router = APIRouter(prefix="/api/config", tags=["config"])

BACKENDS = (
    {"id": "codebuddy_cli", "label_zh": "CodeBuddy CLI", "label_en": "CodeBuddy CLI",
     "bank_v1": False, "react": False, "issue_agent": True},
    {"id": "direct_api", "label_zh": "Direct API", "label_en": "Direct API",
     "bank_v1": True, "react": True, "issue_agent": True},
)

MODEL_LABELS = {
    "hy4-preview": {"zh": "HY4 Preview", "en": "HY4 Preview"},
    "glm-5.3": {"zh": "GLM-5.3", "en": "GLM-5.3"},
    "deepseek-v4.1-flash": {"zh": "DeepSeek V4.1 Flash", "en": "DeepSeek V4.1 Flash"},
}

PROMPT_LABELS = {
    "H0": {"zh": "H0 - 原始基准版本", "en": "H0 - Original baseline"},
    "H1": {"zh": "H1 - 执行质量 / 可执行性优化", "en": "H1 - Execution quality optimized"},
    "H2": {"zh": "H2 - 证据约束 / 可执行性校准", "en": "H2 - Evidence-constrained execution"},
    "H3": {"zh": "H3 - 可观察证据与场景约束", "en": "H3 - Observable evidence & scenario restraint"},
    "H4": {"zh": "H4 - Evidence-First 可执行核心", "en": "H4 - Evidence-first executable core"},
}


def _prompt_versions(model: str) -> list[str]:
    try:
        from src.llm.model_registry import get_generator_prompt_versions
        return list(get_generator_prompt_versions(model))
    except Exception:  # noqa: BLE001 - report H0 only if the registry is unavailable
        return ["H0"]


def _secret_flags() -> dict:
    """Only booleans; no key value, prefix or length is ever exposed."""
    names = ("DEEPSEEK_API_KEY", "GINKA_API_KEY", "OPENAI_API_KEY")
    flags = {name.lower(): bool(str(os.environ.get(name) or "").strip()) for name in names}
    env_file = paths.PROJECT_ROOT / ".env"
    if env_file.is_file():
        try:
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip().lower()
                if key in flags and str(value).strip():
                    flags[key] = True
        except OSError:
            pass
    return flags


@router.get("")
def get_config() -> dict:
    models = []
    for model in ("hy4-preview", "glm-5.3", "deepseek-v4.1-flash"):
        versions = _prompt_versions(model)
        models.append({
            "id": model,
            "label": MODEL_LABELS.get(model, {"zh": model, "en": model}),
            "prompt_versions": [{"id": version,
                                 "label": PROMPT_LABELS.get(version, {"zh": version, "en": version})}
                                for version in versions],
        })
    features = {}
    for name, module in (("bank_v1", "bank_uat"), ("scoring_engine", "src.evaluation.uat_scoring"),
                         ("model_evaluation", "src.model_evaluation.model_evaluation_engine")):
        try:
            __import__(module)
            features[name] = True
        except Exception:  # noqa: BLE001
            features[name] = False
    from uat_services import case_scoring
    return {
        "scoring_models": case_scoring.models(),
        "default_scoring_model": case_scoring.default_model(),
        "app": {"version": "V2", "name": "Bank AI UAT V2", "mode": "local",
                "api_port_default": 8765},
        "project": {
            "ai_main_exists": paths.AI_MAIN_FILE.is_file(),
            "streamlit_app_exists": (paths.PROJECT_ROOT / "app.py").is_file(),
            "runs_dir": paths.relative_to_project(paths.RUNS_DIR),
            "frontend_built": (paths.PROJECT_ROOT / "frontend" / "dist" / "index.html").is_file(),
        },
        "backends": BACKENDS,
        "models": models,
        "upload": {
            "suffixes": list(deps.ALLOWED_UPLOAD_SUFFIXES),
            "max_mb": deps.MAX_UPLOAD_BYTES // (1024 * 1024),
        },
        "language": {"default": "zh", "supported": ["zh", "en"]},
        "demonstration": {
            "supported": True,
            "note_zh": "Demo 模式只使用模拟数据，不调用任何模型；生产 Run 仍为真实结果。",
            "note_en": "Demo mode uses simulated data only and never calls a model.",
        },
        "features": features,
        "secrets": _secret_flags(),
        "permissions": {
            "api_keys_managed_by_python": True,
            "local_only": True,
            "delete_run": "quarantine",
        },
        "limits": {"page_size_max": 200, "log_tail_max": 2000,
                   "upload_max_mb": deps.MAX_UPLOAD_BYTES // (1024 * 1024)},
    }


@router.get("/health")
def health() -> dict:
    import fastapi
    checks = {
        "python": sys.version.split()[0],
        "fastapi": getattr(fastapi, "__version__", ""),
        "ai_main": paths.AI_MAIN_FILE.is_file(),
        "streamlit_app": (paths.PROJECT_ROOT / "app.py").is_file(),
        "runs_dir": paths.RUNS_DIR.is_dir(),
        "writable": os.access(paths.OUTPUT_DIR, os.W_OK),
        "frontend_built": (paths.PROJECT_ROOT / "frontend" / "dist" / "index.html").is_file(),
    }
    return {"status": "ok" if checks["ai_main"] else "degraded", "checks": checks,
            "project_root": str(paths.PROJECT_ROOT)}

