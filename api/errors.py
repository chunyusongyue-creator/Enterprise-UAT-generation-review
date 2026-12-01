"""Consistent error contract for every API route."""
from __future__ import annotations


class ApiError(Exception):
    """An expected, user-facing failure with an explicit HTTP status."""

    def __init__(self, status_code: int, code: str, message: str,
                 detail: object | None = None):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.detail = detail


def bad_request(message: str, code: str = "BAD_REQUEST", detail=None) -> ApiError:
    return ApiError(400, code, message, detail)


def not_found(message: str, code: str = "NOT_FOUND") -> ApiError:
    return ApiError(404, code, message)


def conflict(message: str, code: str = "CONFLICT") -> ApiError:
    return ApiError(409, code, message)


def forbidden(message: str, code: str = "FORBIDDEN") -> ApiError:
    return ApiError(403, code, message)


def unavailable(message: str, code: str = "UNAVAILABLE") -> ApiError:
    return ApiError(503, code, message)
