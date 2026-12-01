# -*- coding: utf-8 -*-
"""Run-level authoritative Issue ReAct request-attempt budget."""
from __future__ import annotations

import json
import os
from pathlib import Path
from threading import Lock

from .atomic_write import replace_with_retry

SCHEMA_VERSION = "BANK_V1_ISSUE_REQUEST_BUDGET_V1"


class _ProcessFileLock:
    """Cross-process lock for the Run budget ledger (Windows/Unix)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._file = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._file = open(self.path, "a+b")
        if self._file.tell() == 0:
            self._file.write(b"\0")
            self._file.flush()
        self._file.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(self._file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(self._file.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if os.name == "nt":
                import msvcrt
                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        finally:
            self._file.close()
            self._file = None


class IssueRequestBudget:
    def __init__(self, run_dir, max_calls: int):
        self.run_dir = Path(run_dir)
        self.path = self.run_dir / "issue_request_budget.json"
        self.lock_path = self.run_dir / "issue_request_budget.lock"
        self.max_calls = max(0, int(max_calls or 0))
        self._lock = Lock()

    def _read(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault("schema_version", SCHEMA_VERSION)
        data.setdefault("used_attempts", 0)
        data.setdefault("reserved_reviewer", 0)
        data.setdefault("events", [])
        return data

    def used(self) -> int:
        return int(self._read().get("used_attempts", 0))

    def reserved(self) -> int:
        return int(self._read().get("reserved_reviewer", 0))

    def remaining(self) -> int:
        data = self._read()
        return max(0, self.max_calls
                   - int(data.get("used_attempts", 0))
                   - int(data.get("reserved_reviewer", 0)))

    def protect_reviewer(self, count: int, reserve_repair: int = 0) -> dict:
        """Atomically reserve reviewer quota (optionally plus one repair slot)."""
        count = max(0, int(count or 0))
        reserve_repair = max(0, int(reserve_repair or 0))
        with self._lock, _ProcessFileLock(self.lock_path):
            data = self._read()
            used = int(data.get("used_attempts", 0))
            reserved = int(data.get("reserved_reviewer", 0))
            if used + reserved + count + reserve_repair > self.max_calls:
                return {"allowed": False,
                        "status": "REVIEWER_ALLOCATION_DENIED",
                        "used_attempts": used,
                        "reserved_reviewer": reserved,
                        "max_calls": self.max_calls}
            data["reserved_reviewer"] = reserved + count
            data["events"].append({
                "stage": "reviewer",
                "status": "REVIEWER_PROTECTED",
                "reserved": count,
                "used_attempts": used,
                "reserved_reviewer": reserved + count,
            })
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name("." + self.path.name + ".tmp")
            temp.write_text(json.dumps(
                data, ensure_ascii=False, indent=2), encoding="utf-8")
            replace_with_retry(temp, self.path)
            return {"allowed": True,
                    "status": "REVIEWER_PROTECTED",
                    "used_attempts": used,
                    "reserved_reviewer": reserved + count,
                    "max_calls": self.max_calls}

    def reserve(self, stage: str, request_id: str = "") -> dict:
        """Atomically reserve one actual request attempt before sending it."""
        with self._lock, _ProcessFileLock(self.lock_path):
            data = self._read()
            used = int(data.get("used_attempts", 0))
            reserved = int(data.get("reserved_reviewer", 0))
            is_reviewer = str(stage or "").lower() == "reviewer"
            if is_reviewer and reserved > 0:
                data["reserved_reviewer"] = reserved - 1
            elif used + reserved >= self.max_calls:
                return {
                    "allowed": False,
                    "status": "ISSUE_REQUEST_BUDGET_EXHAUSTED",
                    "used_attempts": used,
                    "max_calls": self.max_calls,
                    "remaining": 0,
                }
            data["used_attempts"] = used + 1
            event = {
                "request_attempt_id": str(request_id or ""),
                "stage": str(stage or ""),
                "status": "REQUEST_RESERVED",
                "used_attempts": used + 1,
                "remaining": max(0, self.max_calls - used - 1
                                 - int(data.get("reserved_reviewer", 0))),
            }
            data["events"].append(event)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name("." + self.path.name + ".tmp")
            temp.write_text(json.dumps(
                data, ensure_ascii=False, indent=2), encoding="utf-8")
            replace_with_retry(temp, self.path)
            return {
                "allowed": True,
                "status": "REQUEST_RESERVED",
                "used_attempts": used + 1,
                "max_calls": self.max_calls,
                "remaining": max(0, self.max_calls - used - 1),
            }

    def guard(self, stage: str, request_id: str = ""):
        result = self.reserve(stage, request_id)
        if not result.get("allowed"):
            raise RuntimeError(
                "ISSUE_REQUEST_BUDGET_EXHAUSTED: "
                f"stage={stage} used={result.get('used_attempts')} "
                f"max={result.get('max_calls')}")
        return result

    def mark_unknown(self, request_id: str, reason: str = "") -> dict:
        """Mark an in-flight request as uncertain; never refund its attempt."""
        with self._lock, _ProcessFileLock(self.lock_path):
            data = self._read()
            data["events"].append({
                "request_attempt_id": str(request_id or ""),
                "stage": "unknown",
                "status": "REQUEST_UNKNOWN",
                "reason": str(reason or "")[:500],
                "used_attempts": int(data.get("used_attempts", 0)),
                "remaining": self.remaining(),
            })
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name("." + self.path.name + ".tmp")
            temp.write_text(json.dumps(
                data, ensure_ascii=False, indent=2), encoding="utf-8")
            replace_with_retry(temp, self.path)
            return data


def budget_limit_from_env(default: int = 2) -> int:
    try:
        return max(0, int(os.environ.get(
            "UAT_ISSUE_MODEL_BUDGET", str(default))))
    except (TypeError, ValueError):
        return int(default)
