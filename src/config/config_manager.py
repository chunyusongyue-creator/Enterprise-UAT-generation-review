"""Configuration manager — loads config.yaml and .env."""

import os
from typing import Any

import yaml
from dotenv import load_dotenv


class ConfigManager:
    """Centralized configuration loader.

    Reads ``config.yaml`` for static settings and ``.env`` for secrets.
    All LLM provider/model/API key settings are configurable — never hardcoded.
    """

    def __init__(self, config_path: str = "config.yaml") -> None:
        self._config_path = config_path
        self._config: dict[str, Any] = self._load_yaml(config_path)
        load_dotenv()  # load .env if present

    # ------------------------------------------------------------------ #
    #  internal helpers                                                   #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _load_yaml(path: str) -> dict[str, Any]:
        if not os.path.exists(path):
            return {}
        with open(path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def _get(self, *keys: str, default: Any = None) -> Any:
        node = self._config
        for k in keys:
            if isinstance(node, dict) and k in node:
                node = node[k]
            else:
                return default
        return node

    # ------------------------------------------------------------------ #
    #  LLM settings                                                       #
    # ------------------------------------------------------------------ #
    @property
    def llm_provider(self) -> str:
        return self._get("llm", "provider", default="codebuddy")

    @property
    def llm_model(self) -> str:
        return self._get("llm", "model", default="codebuddy-auto")

    @property
    def llm_temperature(self) -> float:
        return float(self._get("llm", "temperature", default=0.3))

    @property
    def llm_max_tokens(self) -> int:
        return int(self._get("llm", "max_tokens", default=4096))

    @property
    def llm_timeout(self) -> int:
        return int(self._get("llm", "timeout", default=120))

    @property
    def llm_max_retries(self) -> int:
        return int(self._get("llm", "max_retries", default=3))

    @property
    def llm_retry_backoff_base(self) -> int:
        return int(self._get("llm", "retry_backoff_base", default=2))

    # ------------------------------------------------------------------ #
    #  CodeBuddy CLI settings                                             #
    # ------------------------------------------------------------------ #
    @property
    def codebuddy_cli_path(self) -> str:
        return os.getenv("CODEBUDDY_CLI_PATH",
                         self._get("codebuddy", "cli_path", default="codebuddy"))

    # ------------------------------------------------------------------ #
    #  Workflow settings                                                  #
    # ------------------------------------------------------------------ #
    @property
    def workflow_max_retry_rounds(self) -> int:
        return int(self._get("workflow", "max_retry_rounds", default=3))

    @property
    def coverage_threshold(self) -> float:
        return float(self._get("workflow", "coverage_threshold", default=0.80))

    @property
    def min_scenario_coverage(self) -> float:
        return float(self._get("workflow", "min_scenario_coverage", default=0.60))

    @property
    def supplement_batch_size(self) -> int:
        return int(self._get("workflow", "supplement_batch_size", default=5))

    # ------------------------------------------------------------------ #
    #  Logging settings                                                   #
    # ------------------------------------------------------------------ #
    @property
    def log_level(self) -> str:
        return self._get("logging", "level", default="INFO")

    @property
    def log_file(self) -> str:
        return self._get("logging", "file", default="logs/agent.log")

    # ------------------------------------------------------------------ #
    #  Output settings                                                    #
    # ------------------------------------------------------------------ #
    @property
    def output_dir(self) -> str:
        return self._get("output", "directory", default="output")

    @property
    def output_formats(self) -> list[str]:
        return self._get("output", "formats", default=["excel", "json", "markdown"])

    # ------------------------------------------------------------------ #
    #  Document parser settings                                           #
    # ------------------------------------------------------------------ #
    @property
    def supported_formats(self) -> list[str]:
        return self._get("document_parser", "supported_formats",
                         default=["docx", "txt", "md"])

    @property
    def max_chunk_tokens(self) -> int:
        return int(self._get("document_parser", "max_chunk_tokens", default=4000))

    @property
    def chunk_overlap(self) -> int:
        return int(self._get("document_parser", "chunk_overlap", default=200))
