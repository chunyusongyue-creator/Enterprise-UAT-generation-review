"""Durable per-Job process identity for orphan detection.

Each execution attempt has its own Job directory and process registry.  PIDs are
never trusted alone: the recorded creation time must match the live process.
"""
from __future__ import annotations

import ctypes
import json
import os
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any

_MISSING = object()


def _windows_create_time(pid: int) -> float | None:
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return None
        try:
            created = ctypes.c_ulonglong()
            exited = ctypes.c_ulonglong()
            kernel = ctypes.c_ulonglong()
            user = ctypes.c_ulonglong()
            if not kernel32.GetProcessTimes(
                    handle, ctypes.byref(created), ctypes.byref(exited),
                    ctypes.byref(kernel), ctypes.byref(user)):
                return None
            return created.value / 10_000_000.0 - 11644473600.0
        finally:
            kernel32.CloseHandle(handle)
    except (AttributeError, OSError, ValueError):
        return None


def process_create_time(pid: int) -> float | None:
    if os.name == "nt":
        return _windows_create_time(pid)
    try:
        stat = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8")
        fields = stat.rsplit(")", 1)[1].split()
        started_ticks = int(fields[19])
        boot = time.time() - float(Path("/proc/uptime").read_text().split()[0])
        return boot + started_ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, AttributeError):
        return None


def process_alive(pid: int) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        handle = ctypes.windll.kernel32.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong(0)
            # A terminated process can still have a PID object/handle briefly;
            # OpenProcess alone would incorrectly report it as alive.
            if not ctypes.windll.kernel32.GetExitCodeProcess(
                    handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    try:
        # Linux keeps a zombie entry until the parent reaps it.  A zombie has
        # already exited and must not count as a live Worker.
        try:
            status = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8")
            state = status.rsplit(")", 1)[1].split()[0]
            if state in ("Z", "X"):
                return False
        except (OSError, ValueError, IndexError):
            pass
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def registry_path(job_dir: str | Path) -> Path:
    return Path(job_dir) / "processes.json"


def read_registry(path: str | Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return []
    return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []


def record_process(path: str | Path, role: str, pid: int,
                   *, create_time: float | None = None,
                   attempt: str = "", run_id: str = "") -> None:
    path = Path(path)
    records = read_registry(path)
    created = process_create_time(pid) if create_time is None else create_time
    item = {"role": str(role), "pid": int(pid),
            "create_time": created, "attempt": str(attempt),
            "run_id": str(run_id),
            "recorded_at": datetime.now().astimezone().isoformat()}
    records = [row for row in records
               if not (row.get("role") == item["role"] and row.get("pid") == item["pid"])]
    records.append(item)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".processes_", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(records, handle, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def live_owned_pids(path: str | Path) -> list[int] | None:
    """Return live recorded PIDs; None if the registry cannot be trusted/read.

    A missing registry returns [] for legacy compatibility.  A present but
    unreadable registry returns None so callers keep the slot conservatively.
    """
    path = Path(path)
    if not path.exists():
        return []
    try:
        records = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(records, list):
        return None
    live: list[int] = []
    for row in records:
        if not isinstance(row, dict):
            continue
        try:
            pid = int(row.get("pid") or 0)
        except (TypeError, ValueError):
            continue
        if not process_alive(pid):
            continue
        recorded = row.get("create_time")
        actual = process_create_time(pid)
        if recorded is None or actual is None:
            # Cannot prove this is the same process; do not trust the PID.
            continue
        try:
            if abs(float(recorded) - float(actual)) > 2.0:
                continue
        except (TypeError, ValueError):
            continue
        live.append(pid)
    return live
