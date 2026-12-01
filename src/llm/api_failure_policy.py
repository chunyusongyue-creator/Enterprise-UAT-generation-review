"""Unified API failure classification and attempt budget for BANK AI-UAT.

One logical model request owns at most ``MAX_REQUEST_ATTEMPTS`` (3) HTTP
attempts, counted across the primary endpoint and any configured fallback.
The budget lives with the ``DirectAPIClient`` call, so Generator, Reviewer,
Repair and the Batch Planner can never multiply it by retrying again.

Error classes
-------------
TRANSIENT        connection errors, timeouts, HTTP 408/409/429/5xx - retry
AUTH             HTTP 401/403 - never retried blindly, one fallback endpoint
REQUEST_INVALID  HTTP 400/404/405/422 - fail fast, request will not get better
MODEL_INVALID    unknown/unsupported model - fail fast
CONTENT          schema/output-shape problems - owned by the workflow
UNKNOWN          anything else - fail fast

Only ``TRANSIENT`` is retried on the same endpoint.  A different endpoint may
be tried once when the rejection is endpoint-scoped (AUTH / bad model / 4xx),
and only when that endpoint has its own valid credential.  API keys are never
logged: endpoints are recorded by host only.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

MAX_REQUEST_ATTEMPTS = 3

TRANSIENT = "TRANSIENT"
AUTH = "AUTH"
REQUEST_INVALID = "REQUEST_INVALID"
MODEL_INVALID = "MODEL_INVALID"
CONTENT = "CONTENT"
UNKNOWN = "UNKNOWN"
SUCCESS = "SUCCESS"
TECHNICAL_FAILURE = "TECHNICAL_FAILURE"

#: Categories that justify one retry against the same endpoint.
RETRYABLE = frozenset({TRANSIENT})
#: Categories that are endpoint-scoped enough to try a different provider once.
ENDPOINT_SWITCHABLE = frozenset({AUTH, REQUEST_INVALID, MODEL_INVALID})

_STATUS_RE = re.compile(r"(?:error code|status_code|http)\D{0,8}(\d{3})", re.I)
_RETRY_AFTER_RE = re.compile(r"retry[- ]after\D{0,8}(\d+(?:\.\d+)?)", re.I)

_AUTH_MARKERS = (
    "invalid token", "invalid api key", "authentication", "unauthorized",
    "invalid_api_key", "incorrect api key", "401",
)
_PERMISSION_MARKERS = ("forbidden", "permission denied", "insufficient quota",
                       "insufficient_user_quota", "402", "403")
_MODEL_MARKERS = ("model_not_found", "does not exist", "unknown model",
                  "model not found", "unsupported model", "no such model")
_TRANSIENT_MARKERS = (
    "connection error", "apiconnectionerror", "connection reset",
    "connection aborted", "connection refused", "timeout", "timed out",
    "temporary failure", "name or service not known", "getaddrinfo",
    "ssl", "eof occurred", "502", "503", "504", "429", "rate limit",
    "server overloaded", "service unavailable", "bad gateway",
    "gateway timeout", "network_error",
)
_CONTENT_MARKERS = (
    "schema_output", "schema 校验失败", "结构化", "finish_reason=length",
    "output_truncated", "输出被截断", "不是 json", "json object",
)
_REQUEST_MARKERS = (
    "invalid request", "request format", "response_format", "json_schema",
    "unsupported schema", "400", "422",
)


def endpoint_label(url: str) -> str:
    """Host name only - never include a key, query or path fragment."""
    try:
        host = urlparse(str(url or "")).hostname or ""
    except ValueError:
        host = ""
    return host or "endpoint"


def _status_code(exc: BaseException) -> int | None:
    for attr in ("status_code", "http_status", "code"):
        value = getattr(exc, attr, None)
        try:
            code = int(value)
        except (TypeError, ValueError):
            continue
        if 100 <= code <= 599:
            return code
    match = _STATUS_RE.search(str(exc))
    if match:
        return int(match.group(1))
    return None


def classify_exception(exc: BaseException) -> str:
    """Return one of the categories documented at module level."""
    if isinstance(exc, ApiTechnicalFailure):
        return TECHNICAL_FAILURE
    declared = str(getattr(exc, "error_category", "") or "").upper()
    if declared == "NETWORK_ERROR":
        return TRANSIENT
    if declared in {TRANSIENT, AUTH, REQUEST_INVALID, MODEL_INVALID, CONTENT}:
        return declared

    text = str(exc or "")
    lowered = text.lower()
    status = _status_code(exc)

    if status in (401, 402, 403):
        return AUTH
    if status in (408, 409, 425, 429) or (status is not None and 500 <= status <= 599):
        return TRANSIENT
    if status in (400, 404, 405, 422):
        if any(marker in lowered for marker in _MODEL_MARKERS):
            return MODEL_INVALID
        return REQUEST_INVALID

    if any(marker in lowered for marker in _MODEL_MARKERS):
        return MODEL_INVALID
    if any(marker in lowered for marker in _TRANSIENT_MARKERS):
        return TRANSIENT
    if any(marker in lowered for marker in _AUTH_MARKERS):
        return AUTH
    if any(marker in lowered for marker in _PERMISSION_MARKERS):
        return AUTH
    if any(marker in lowered for marker in _CONTENT_MARKERS):
        return CONTENT
    if any(marker in lowered for marker in _REQUEST_MARKERS):
        return REQUEST_INVALID
    return UNKNOWN


def is_transient(exc: BaseException) -> bool:
    return classify_exception(exc) == TRANSIENT


def retry_after_seconds(exc: BaseException) -> float | None:
    """Honour a provider ``Retry-After`` header or message when present."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers:
        try:
            raw = headers.get("retry-after") or headers.get("Retry-After")
        except Exception:  # noqa: BLE001 - defensive: headers may be odd
            raw = None
        if raw:
            try:
                return max(0.0, float(str(raw).strip()))
            except ValueError:
                pass
    match = _RETRY_AFTER_RE.search(str(exc or ""))
    if match:
        try:
            return max(0.0, float(match.group(1)))
        except ValueError:
            return None
    return None


def backoff_seconds(attempt_number: int) -> float:
    """Short bounded backoff; tests set the base to 0."""
    try:
        base = float(os.getenv("UAT_API_RETRY_BACKOFF_BASE", "0.5"))
    except ValueError:
        base = 0.5
    delay = base * (2 ** max(0, attempt_number - 1))
    return max(0.0, min(delay, 4.0))


def sleep_before_retry(seconds: float) -> None:
    if seconds > 0:
        time.sleep(seconds)


@dataclass
class AttemptRecord:
    """One auditable HTTP attempt.  Never stores a credential."""

    attempt: int
    provider: str
    endpoint: str
    category: str = ""
    status_code: int | None = None
    error_type: str = ""
    error: str = ""
    retry_after: float | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_attempt": self.attempt,
            "provider": self.provider,
            "endpoint": self.endpoint,
            "category": self.category,
            "status_code": self.status_code,
            "error_type": self.error_type,
            "error": self.error[:600],
            "retry_after": self.retry_after,
        }


class ApiTechnicalFailure(RuntimeError):
    """Raised when the shared attempt budget is exhausted by transient errors."""

    error_category = TECHNICAL_FAILURE
    attempts_exhausted = True
    recoverable = False

    def __init__(self, message: str, *, module: str, attempts: list[AttemptRecord],
                 skipped_endpoints: list[dict] | None = None) -> None:
        super().__init__(message)
        self.module = module
        self.attempts = list(attempts)
        self.attempts_used = len(self.attempts)
        self.max_attempts = MAX_REQUEST_ATTEMPTS
        self.endpoints_used = sorted({item.provider for item in self.attempts})
        self.last_category = self.attempts[-1].category if self.attempts else ""
        self.last_error = self.attempts[-1].error if self.attempts else ""
        self.skipped_endpoints = list(skipped_endpoints or [])

    def summary(self) -> dict[str, Any]:
        return {
            "category": TECHNICAL_FAILURE,
            "module": self.module,
            "attempts_used": self.attempts_used,
            "max_attempts": self.max_attempts,
            "endpoints": self.endpoints_used,
            "last_category": self.last_category,
            "last_error": self.last_error[:600],
            "skipped_endpoints": self.skipped_endpoints,
            "attempts": [item.as_dict() for item in self.attempts],
            "resumable": True,
        }


class ApiAttemptBudget:
    """The single, auditable attempt budget for one logical model request."""

    def __init__(self, *, module: str = "DirectAPI",
                 max_attempts: int = MAX_REQUEST_ATTEMPTS) -> None:
        self.module = module
        self.max_attempts = max(1, int(max_attempts))
        self.attempts: list[AttemptRecord] = []
        self.skipped_endpoints: list[dict[str, Any]] = []

    @property
    def used(self) -> int:
        return len(self.attempts)

    @property
    def remaining(self) -> int:
        return max(0, self.max_attempts - self.used)

    def can_attempt(self) -> bool:
        return self.remaining > 0

    def begin(self, provider: str, base_url: str) -> AttemptRecord:
        record = AttemptRecord(
            attempt=self.used + 1,
            provider=str(provider or ""),
            endpoint=endpoint_label(base_url),
        )
        self.attempts.append(record)
        return record

    def finish(self, record: AttemptRecord, exc: BaseException | None = None,
               category: str = SUCCESS,
               retry_after: float | None = None) -> None:
        record.category = category
        record.retry_after = retry_after
        if exc is not None:
            record.status_code = _status_code(exc)
            record.error_type = type(exc).__name__
            record.error = str(exc)

    def skip_endpoint(self, provider: str, endpoint: str, reason: str) -> None:
        self.skipped_endpoints.append({
            "provider": provider,
            "endpoint": endpoint_label(endpoint),
            "reason": reason,
        })

    def exhausted_failure(self, last_exc: BaseException | None = None) -> ApiTechnicalFailure:
        last = self.attempts[-1] if self.attempts else None
        detail = (f"{last.category}: {last.error[:300]}" if last
                  else str(last_exc or "")[:300])
        endpoints = ", ".join(sorted({item.provider for item in self.attempts})) or "-"
        message = (
            "TECHNICAL_FAILURE: 模型 API 重试预算已耗尽。"
            f" module={self.module}"
            f" | request_attempt={self.used}/{self.max_attempts}"
            f" | endpoints={endpoints}"
            f" | last={detail}"
            " | 已完成结果已保留，可稍后单独恢复失败 Batch。"
        )
        return ApiTechnicalFailure(
            message, module=self.module, attempts=self.attempts,
            skipped_endpoints=self.skipped_endpoints)

    def summary(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "attempts_used": self.used,
            "max_attempts": self.max_attempts,
            "skipped_endpoints": self.skipped_endpoints,
            "attempts": [item.as_dict() for item in self.attempts],
        }


def describe_failure(exc: BaseException) -> dict[str, Any]:
    """Machine-readable description used by workflow checkpoints and the UI."""
    category = classify_exception(exc)
    record = {
        "category": category,
        "error_type": type(exc).__name__,
        "error": str(exc)[:600],
        "status_code": _status_code(exc),
        "retryable": category in RETRYABLE,
    }
    if isinstance(exc, ApiTechnicalFailure):
        record.update(exc.summary())
    return record
