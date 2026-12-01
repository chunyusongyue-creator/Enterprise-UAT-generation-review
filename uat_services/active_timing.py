"""Authoritative active-execution timing for Task Centre.

Wall-clock time is not active time.  Only a segment that is genuinely running
is accumulated; queued, clarification-wait and paused periods are excluded.
The values live in the durable task context, so a browser refresh is irrelevant.
"""
from __future__ import annotations

from datetime import datetime


def _now() -> datetime:
    return datetime.now().astimezone()


def parse_time(value) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed


def _seconds(start, end) -> float:
    if not start or not end:
        return 0.0
    return max(0.0, (end - start).total_seconds())


def start_active(record: dict, at: datetime | None = None) -> dict:
    if record.get("active_segment_started_at"):
        return record
    now = at or _now()
    record["active_segment_started_at"] = now.isoformat()
    record["started_at"] = record.get("started_at") or now.isoformat()
    record["execution_attempt"] = int(record.get("execution_attempt") or 0) + 1
    record["last_state_transition_at"] = now.isoformat()
    return record


def stop_active(record: dict, at: datetime | None = None, reason: str = "") -> dict:
    now = at or _now()
    segment = parse_time(record.get("active_segment_started_at"))
    if segment:
        record["active_elapsed_seconds"] = round(
            float(record.get("active_elapsed_seconds") or 0)
            + _seconds(segment, now), 3)
        record["active_segment_started_at"] = ""
    if reason:
        record["last_stop_reason"] = reason
    record["last_state_transition_at"] = now.isoformat()
    return record


def mark_clarification_wait(record: dict, at: datetime | None = None) -> dict:
    now = at or _now()
    stop_active(record, now)
    if not record.get("clarification_wait_started_at"):
        record["clarification_wait_started_at"] = now.isoformat()
    return record


def mark_running(record: dict, at: datetime | None = None) -> dict:
    now = at or _now()
    waiting = parse_time(record.get("clarification_wait_started_at"))
    if waiting:
        record["accumulated_clarification_wait_seconds"] = round(
            float(record.get("accumulated_clarification_wait_seconds") or 0)
            + _seconds(waiting, now), 3)
        record["clarification_wait_started_at"] = ""
    return start_active(record, now)


def mark_paused(record: dict, at: datetime | None = None, reason: str = "") -> dict:
    now = at or _now()
    stop_active(record, now, reason)
    record["pause_started_at"] = now.isoformat()
    record["paused"] = True
    return record


def mark_finished(record: dict, at: datetime | None = None) -> dict:
    now = at or _now()
    stop_active(record, now)
    record["completed_at"] = now.isoformat()
    return record


def active_elapsed(record: dict, at: datetime | None = None) -> float | None:
    """Accumulated active seconds; None for legacy records without timing data."""
    if not any(key in record for key in (
            "active_elapsed_seconds", "active_segment_started_at", "started_at")):
        return None
    total = float(record.get("active_elapsed_seconds") or 0)
    segment = parse_time(record.get("active_segment_started_at"))
    if segment:
        total += _seconds(segment, at or _now())
    return round(max(0.0, total), 3)


def wall_clock(record: dict, at: datetime | None = None) -> float | None:
    start = parse_time(record.get("created_at"))
    if not start:
        return None
    end = parse_time(record.get("completed_at")) or (at or _now())
    return round(max(0.0, (end - start).total_seconds()), 3)
