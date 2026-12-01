"""Per-Run exclusive write lock shared by all V2 write endpoints.

Uses an exclusive-create lock file (cross-process) plus an in-process guard.
A stale lock (owner process gone or held far too long) is reclaimed so a crash
cannot block a Run forever.  A busy Run returns a conflict to the caller.
"""
from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import control, paths

_LOCK = threading.RLock()
_LOCAL: set[str] = set()
STALE_SECONDS = 15 * 60


class RunBusyError(RuntimeError):
    code = "RUN_WRITE_BUSY"


def _lock_dir() -> Path:
    return paths.ensure_dir(paths.OUTPUT_DIR / "_run_locks")


def _lock_file(run_id: str) -> Path:
    safe = str(run_id or "").strip()
    if not safe or any(char in safe for char in ("/", "\\", ":", "\x00")):
        raise RunBusyError("无效的 Run ID，不能加写锁。")
    return _lock_dir() / (safe + ".lock")


def _process_alive(pid: int) -> bool | None:
    if pid <= 0:
        return None
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return None
    try:
        import subprocess
        result = subprocess.run(
            ["tasklist", "/FI", "PID eq %d" % pid, "/NH", "/FO", "CSV"],
            capture_output=True, text=True, timeout=5, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, Exception):  # noqa: BLE001 - lock reclaim is best effort
        return None
    if result.returncode != 0:
        return None
    return ('"%d"' % pid) in (result.stdout or "")


def _read_owner(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


def _stale(path: Path) -> bool:
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return True
    if age > STALE_SECONDS:
        return True
    owner = _read_owner(path)
    pid = int(owner.get("pid") or 0)
    alive = _process_alive(pid)
    return alive is False


@contextmanager
def run_lock(run_id: str, *, purpose: str = "write"):
    """Exclusive write scope for ONE Run; never blocks other Runs."""
    key = str(run_id or "").strip()
    path = _lock_file(key)
    with _LOCK:
        if key in _LOCAL:
            raise RunBusyError("该 Run 正在被另一个写操作处理，请稍后重试。")
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
        try:
            fd = os.open(str(path), flags)
        except FileExistsError:
            if not _stale(path):
                raise RunBusyError("该 Run 正在被另一个写操作处理，请稍后重试。")
            try:
                path.unlink(missing_ok=True)
                fd = os.open(str(path), flags)
            except (OSError, FileExistsError) as exc:
                raise RunBusyError("无法获取该 Run 的写锁，请稍后重试。") from exc
        except OSError as exc:
            raise RunBusyError("无法创建 Run 写锁：" + str(exc)) from exc
        try:
            os.write(fd, json.dumps({
                "run_id": key, "pid": os.getpid(), "purpose": str(purpose),
                "acquired_at": time.time(),
            }).encode("utf-8"))
        finally:
            os.close(fd)
        _LOCAL.add(key)
    try:
        yield
    finally:
        with _LOCK:
            _LOCAL.discard(key)
            path.unlink(missing_ok=True)
