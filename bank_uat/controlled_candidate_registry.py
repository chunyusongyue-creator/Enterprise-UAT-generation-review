"""Trusted, run-scoped registry for controlled escalation candidates.

The registry is deliberately small and local to the current Run.  A candidate
can only be consumed through an opaque handle previously registered by the
Graph in this Run.  The handle is not a signature; this protects against
accidental/crafted candidate dictionaries inside the normal application flow,
not against arbitrary code execution in the process.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"))


def issue_identity(issue: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical(dict(issue)).encode("utf-8")).hexdigest()


def _path(run_id: str) -> Path:
    return (Path("data") / "output" / "runs" / str(run_id)
            / "bank_v1" / "controlled_candidates.sqlite3")


def _connect(run_id: str) -> sqlite3.Connection:
    if not str(run_id or "").strip():
        raise ValueError("trusted run_id required")
    path = _path(run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=10.0,
                                 isolation_level=None)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=10000")
    connection.execute("""
        CREATE TABLE IF NOT EXISTS candidates (
            handle TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            source TEXT NOT NULL,
            case_id TEXT NOT NULL,
            requirement_id TEXT NOT NULL,
            case_fingerprint TEXT NOT NULL,
            issue_identity TEXT NOT NULL,
            issue_json TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL,
            consumed_at TEXT
        )
    """)
    return connection


def register(run_id: str, candidate: Mapping[str, Any],
             issue: Mapping[str, Any]) -> str:
    """Register a Graph-produced candidate and return its opaque handle."""
    handle = hashlib.sha256(
        (str(run_id) + "\0" + _canonical(candidate)).encode("utf-8")
    ).hexdigest()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection = _connect(run_id)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT OR IGNORE INTO candidates "
            "(handle,run_id,source,case_id,requirement_id,case_fingerprint,"
            "issue_identity,issue_json,status,created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (handle, str(run_id), str(candidate.get("source") or ""),
             str(candidate.get("case_id") or ""),
             str(candidate.get("requirement_id") or ""),
             str(candidate.get("case_version") or ""),
             issue_identity(issue), _canonical(dict(issue)), "REGISTERED", now))
        row = connection.execute(
            "SELECT status FROM candidates WHERE handle=?", (handle,)
        ).fetchone()
        if row is None or row[0] != "REGISTERED":
            raise ValueError("candidate registration conflict")
        connection.execute("COMMIT")
        return handle
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()


def claim(run_id: str, handle: str, case_id: str,
          case_fingerprint: str, issue: Mapping[str, Any]) -> bool:
    """Atomically consume a handle at most once for this Run and identity."""
    if not str(handle or "").strip():
        return False
    connection = _connect(run_id)
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT run_id,case_id,case_fingerprint,issue_identity,status "
            "FROM candidates WHERE handle=?", (str(handle),)
        ).fetchone()
        expected_issue = issue_identity(issue)
        if (row is None
                or row[0] != str(run_id)
                or row[1] != str(case_id)
                or row[2] != str(case_fingerprint)
                or row[3] != expected_issue
                or row[4] != "REGISTERED"):
            connection.execute("ROLLBACK")
            return False
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        cursor = connection.execute(
            "UPDATE candidates SET status='CLAIMED', consumed_at=? "
            "WHERE handle=? AND status='REGISTERED'", (now, str(handle)))
        if cursor.rowcount != 1:
            connection.execute("ROLLBACK")
            return False
        connection.execute("COMMIT")
        return True
    except Exception:
        connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
