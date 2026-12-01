"""Task/progress observation and strictly scoped process termination.

Reads the existing ``pipeline_jobs`` records written by
``src/uat_chat/pipeline_job.py``.  A Stop only ever targets the supervisor and
child of the requested task; unrelated Python/Node processes are never touched.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

from . import paths, process_identity, task_context

RUNNING_STATUSES = ("starting", "running")
# A worker must publish its PID quickly.  These bounds prevent a
# crashed/never-started record from occupying a slot forever.
STARTING_GRACE_SECONDS = 120
RUNNING_NO_PID_GRACE_SECONDS = 120
TERMINAL_STATUSES = ("completed", "failed", "cancelled", "stopped")

# Display-only milestones from actually observed pipeline log text.
STAGE_MILESTONES = (
    ("Final Excel 导出成功", 99, "Excel Output"),
    ("===== AI Traceability Matrix", 95, "Traceability"),
    ("===== AI Coverage Analysis", 92, "Coverage"),
    ("[LangGraph] Selective Repair", 84, "Selective Repair"),
    ("[LangGraph] Batch AI Semantic Review", 74, "Reviewer"),
    ("[LangGraph] Python Quality", 65, "Python Quality"),
    ("[LangGraph] Route: GENERATION", 60, "Generator"),
    ("[BANK_V1][Planner] COMPLETED", 44, "BANK_V1 Planner"),
    ("有效 Requirement 数量", 30, "Requirement Extraction"),
    ("文档解析成功", 12, "Document Parsing"),
)


class TaskError(RuntimeError):
    """A refused task operation; message is user-safe."""


def stage_progress(lines) -> dict:
    text = "\n".join(str(line) for line in (lines or []))
    for marker, percent, stage in STAGE_MILESTONES:
        if marker in text:
            return {"percent": percent, "stage": stage}
    return {"percent": 3, "stage": "Background job starting"}


def job_status(job_id: str) -> dict | None:
    job_id = str(job_id or "").strip()
    if not job_id or not re.fullmatch(r"[0-9a-f]{32}", job_id):
        return None
    folder = paths.PIPELINE_JOBS_DIR / job_id
    if not folder.is_dir():
        return None
    config = paths.read_json(folder / "config.json", {}) or {}
    status = paths.read_json(folder / "status.json", {}) or {}
    if config.get("job_id") != job_id or status.get("job_id") != job_id:
        return None
    return {
        "job_id": job_id,
        "status": str(status.get("status") or "unknown"),
        "pid": status.get("pid"),
        "return_code": status.get("return_code"),
        "started_at": status.get("started_at") or config.get("started_at"),
        "finished_at": status.get("finished_at"),
        "run_id": str(config.get("run_id") or ""),
        "input_name": str(config.get("input_name") or ""),
        "log_file": str(config.get("log_path") or ""),
        "config_file": str(folder / "config.json"),
    }


def active_job() -> dict | None:
    from src.uat_chat.pipeline_job import read_active_job
    # The pointer is the normal production fast path.  Only fall back to the
    # bounded job scan when the pointer is absent/finished/stale.
    pointer_job = read_active_job(paths.PROJECT_ROOT)
    if pointer_job and pointer_job.get("status") in RUNNING_STATUSES:
        detail = job_status(str(pointer_job.get("id") or ""))
        merged = dict(detail) if detail else dict(pointer_job)
        merged.update({"job_id": str(pointer_job.get("id") or ""),
                       "status": str(pointer_job.get("status") or "")})
        merged["log_file"] = str(pointer_job.get("log_file")
                               or merged.get("log_file") or "")
        merged["run_id"] = str(pointer_job.get("run_id")
                              or merged.get("run_id") or "")
        if not job_is_stale(merged):
            return merged
    # With up to two concurrent tasks the single legacy pointer is not enough.
    # Prefer any genuinely running job dir; fall back to the pointer.
    for job in list_jobs(limit=100):
        if job.get("status") in RUNNING_STATUSES and not job_is_stale(job):
            return job
    job = pointer_job or read_active_job(paths.PROJECT_ROOT)
    if not job:
        return None
    job_id = str(job.get("id") or "")
    detail = job_status(job_id) or {}
    merged = dict(detail) if detail else {"job_id": job_id}
    merged.update({"job_id": job_id, "status": str(job.get("status") or detail.get("status") or "unknown")})
    merged["pid"] = job.get("pid") or detail.get("pid")
    merged["run_id"] = str(job.get("run_id") or detail.get("run_id") or "")
    merged["input_name"] = str(job.get("input_name") or detail.get("input_name") or "")
    merged["log_file"] = str(job.get("log_file") or detail.get("log_file") or "")
    return merged


def _folder_mtime(folder: Path) -> float:
    try:
        return folder.stat().st_mtime
    except OSError:
        return 0.0


def list_jobs(limit: int = 100) -> list[dict]:
    jobs = []
    try:
        folders = sorted(paths.PIPELINE_JOBS_DIR.glob("*"),
                         key=_folder_mtime, reverse=True)
    except OSError:
        return jobs
    for folder in folders:
        if len(jobs) >= limit:
            break
        detail = job_status(folder.name)
        if detail:
            jobs.append(detail)
    return jobs


def job_for_run(run_id: str) -> dict | None:
    """The job recorded for this Run (task context first, then a scan).

    One Run can own several jobs (original + Resume).  Prefer the Run's live
    job, then the newest one, so a concurrent Run is never reported against an
    older/finished sibling job.
    """
    context = task_context.load_task_context(run_id)
    job_id = str(context.get("job_id") or "")
    if job_id:
        detail = job_status(job_id)
        if detail and (not detail.get("run_id") or detail.get("run_id") == run_id):
            return detail
    candidates = [job for job in list_jobs(limit=500)
                  if job.get("run_id") == run_id]
    if not candidates:
        return None
    candidates.sort(key=lambda job: str(job.get("started_at") or ""), reverse=True)
    for job in candidates:
        if job.get("status") in RUNNING_STATUSES and not job_is_stale(job):
            return job
    return candidates[0]


def read_log(log_file: str, *, after_line: int = 0, max_lines: int = 400) -> dict:
    """Incremental tail of a running log; never reads a giant file at once."""
    path = Path(str(log_file or ""))
    if not path.is_file() or not paths.is_within(path, paths.PIPELINE_JOBS_DIR):
        return {"lines": [], "total_lines": 0, "next_line": 0, "truncated": False}
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return {"lines": [], "total_lines": 0, "next_line": 0, "truncated": False}
    total = len(raw)
    start = max(0, int(after_line or 0))
    end = min(total, start + max(1, min(int(max_lines or 400), 2000)))
    return {"lines": raw[start:end], "total_lines": total, "next_line": end, "truncated": end < total}


def read_log_bytes(log_file: str, *, after_bytes: int = 0,
                   tail_bytes: int = 0, max_bytes: int = 512000) -> dict:
    """Read only newly appended bytes (or a tail) of a log file.

    This avoids re-reading a multi-MB pipeline log on every progress poll.
    """
    path = Path(str(log_file or ""))
    if not path.is_file() or not paths.is_within(path, paths.PIPELINE_JOBS_DIR):
        return {"lines": [], "next_offset": 0, "total_bytes": 0, "text": ""}
    try:
        size = path.stat().st_size
        start = int(after_bytes or 0)
        if tail_bytes and start <= 0:
            start = max(0, size - int(tail_bytes))
        start = max(0, min(start, size))
        with path.open("rb") as handle:
            handle.seek(start)
            raw = handle.read(max(1024, min(int(max_bytes or 512000), 4_000_000)))
        if start > 0:
            first_newline = raw.find(b"\n")
            if first_newline >= 0:
                start += first_newline + 1
                raw = raw[first_newline + 1:]
            else:
                raw = b""
        last_newline = raw.rfind(b"\n")
        if last_newline >= 0:
            complete = raw[:last_newline + 1]
            next_offset = start + last_newline + 1
        else:
            complete = b""
            next_offset = start
        text = complete.decode("utf-8", errors="replace")
        return {"lines": text.splitlines(), "next_offset": next_offset,
                "total_bytes": size, "start_offset": start, "text": text}
    except OSError:
        return {"lines": [], "next_offset": after_bytes, "total_bytes": 0, "text": ""}


_PROCESS_ALIVE_CACHE: dict[int, tuple[float, bool | None]] = {}


def warm_process_alive_cache(pids) -> None:
    """Warm liveness for many PIDs with one Windows tasklist call."""
    if os.name != "nt":
        return
    wanted = {int(pid) for pid in pids if str(pid or "").isdigit()}
    if not wanted:
        return
    try:
        probe = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, timeout=8, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return
    if probe.returncode != 0:
        return
    import csv
    import io
    alive = set()
    for row in csv.reader(io.StringIO(probe.stdout or "")):
        if len(row) >= 2:
            try:
                alive.add(int(row[1]))
            except (TypeError, ValueError):
                pass
    now = time.monotonic()
    for pid in wanted:
        _PROCESS_ALIVE_CACHE[pid] = (now, pid in alive)


def process_alive(pid) -> bool | None:
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    now = time.monotonic()
    cached = _PROCESS_ALIVE_CACHE.get(pid)
    if cached and now - cached[0] < 5.0:
        return cached[1]
    if os.name != "nt":
        try:
            os.kill(pid, 0)
            result = True
        except ProcessLookupError:
            result = False
        except OSError:
            result = None
    else:
        try:
            probe = subprocess.run(
                ["tasklist", "/FI", "PID eq %d" % pid, "/NH", "/FO", "CSV"],
                capture_output=True, text=True, timeout=8, check=False,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            probe = None
        if probe is None or probe.returncode != 0:
            result = None
        else:
            result = ('"%d"' % pid) in (probe.stdout or "")
    if len(_PROCESS_ALIVE_CACHE) > 512:
        _PROCESS_ALIVE_CACHE.clear()
    _PROCESS_ALIVE_CACHE[pid] = (now, result)
    return result


def job_live_processes(job: dict) -> list[int] | None:
    """Return project ai_main child PIDs still attributable to this Job.

    The Supervisor PID alone is insufficient.  A stale Supervisor may leave a
    real ai_main child alive; in that case the slot must not be released.
    Ownership uses the Job's immutable command/input path and the project
    process scan, not a numeric PID alone.
    """
    if not isinstance(job, dict):
        return []
    config_file = str(job.get("config_file") or "").strip()
    if config_file:
        registry = process_identity.registry_path(Path(config_file).parent)
        recorded = process_identity.live_owned_pids(registry)
        if recorded is None:
            return None
        if recorded:
            return recorded
        if registry.exists():
            return []
    owned = list_owned_processes()
    if owned is None:
        return None
    config_file = str(job.get("config_file") or "").strip()
    command: list[str] = []
    if config_file:
        try:
            config = json.loads(Path(config_file).read_text(encoding="utf-8"))
            command = [str(item) for item in (config.get("command") or [])]
        except (OSError, ValueError, TypeError):
            command = []
    input_tokens = [token for token in command
                    if token.lower().endswith((".docx", ".pdf", ".txt"))]
    live: list[int] = []
    for pid, raw_command in owned.items():
        value = str(raw_command or "")
        if "ai_main.py" not in value:
            continue
        if input_tokens and not any(token in value for token in input_tokens):
            continue
        live.append(int(pid))
    return live


def job_stale_reason(job: dict) -> str:
    """Return the exact stale reason, or empty when the Job is still valid."""
    if not isinstance(job, dict) or job.get("status") not in RUNNING_STATUSES:
        return ""
    pid = job.get("pid")
    alive = process_alive(pid)
    if alive is not None:
        if alive:
            return ""
        children = job_live_processes(job)
        if children is None:
            # Process ownership cannot be proven; keep the slot safely.
            return ""
        if children:
            # Supervisor died but a real Run child is still executing.
            return ""
        return "STALE_WORKER_EXITED"
    # No PID (or the process probe is unavailable): only age can decide, and
    # only after a bounded startup/status grace period.
    raw = str(job.get("started_at") or "")
    try:
        started = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return ""
    if started.tzinfo is None:
        started = started.astimezone()
    age = (datetime.now(started.tzinfo) - started).total_seconds()
    if job.get("status") == "starting":
        return "STALE_STARTING_NO_PID" if age > STARTING_GRACE_SECONDS else ""
    return "STALE_RUNNING_NO_PID" if age > RUNNING_NO_PID_GRACE_SECONDS else ""


def job_is_stale(job: dict) -> bool:
    return bool(job_stale_reason(job))


# ---------------------------------------------------------------- stop support
def _owned_scripts() -> tuple[str, ...]:
    root = paths.PROJECT_ROOT
    return (
        str(root / "ai_main.py").replace("/", "\\").casefold(),
        str(root / "src" / "uat_chat" / "pipeline_worker.py").replace("/", "\\").casefold(),
        str(root / "src" / "uat_chat" / "preflight_worker.py").replace("/", "\\").casefold(),
        str(root / "uat_services" / "scoring_worker.py").replace("/", "\\").casefold(),
    )


def _is_owned_command(command_line: str) -> bool:
    value = str(command_line or "").replace("/", "\\").casefold()
    return any(re.search(re.escape(path) + r'(?=$|[\s"\'])', value)
               for path in _owned_scripts())


def _scan_psutil() -> dict[int, str] | None:
    try:
        import psutil
    except ImportError:
        return None
    owned: dict[int, str] = {}
    try:
        for proc in psutil.process_iter(attrs=["pid", "name", "cmdline"], ad_value=None):
            info = proc.info
            if str(info.get("name") or "").casefold() not in ("python.exe", "pythonw.exe", "py.exe"):
                continue
            pid = info.get("pid")
            if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
                continue
            parts = info.get("cmdline")
            if parts is None:
                continue
            command_line = (subprocess.list2cmdline([str(x) for x in parts])
                            if isinstance(parts, (tuple, list)) else str(parts))
            if _is_owned_command(command_line):
                owned[pid] = command_line
    except (psutil.Error, OSError):
        return None
    return owned


def _scan_cim() -> dict[int, str] | None:
    command = (
        "$ErrorActionPreference='Stop'; "
        "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
        "Get-CimInstance Win32_Process "
        "-Filter \"Name='python.exe' OR Name='pythonw.exe' OR Name='py.exe'\" | "
        "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress -Depth 2"
    )
    try:
        scan = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True, text=True, encoding="utf-8-sig", errors="replace",
            timeout=10, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if scan.returncode != 0:
        return None
    try:
        data = json.loads(scan.stdout.strip() or "[]")
    except (ValueError, TypeError):
        return None
    if isinstance(data, dict):
        data = [data]
    owned: dict[int, str] = {}
    for info in data if isinstance(data, list) else []:
        if not isinstance(info, dict):
            continue
        pid = info.get("ProcessId")
        command_line = str(info.get("CommandLine") or "")
        if command_line and _is_owned_command(command_line):
            try:
                pid = int(pid)
            except (TypeError, ValueError):
                continue
            if pid > 0 and pid != os.getpid():
                owned[pid] = command_line
    return owned


def list_owned_processes() -> dict[int, str] | None:
    if os.name != "nt":
        return None
    scanned = _scan_psutil()
    if scanned is None:
        scanned = _scan_cim()
    return scanned


def _kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True, text=True, errors="replace", timeout=10,
                   check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def stop_task(run_id: str) -> dict:
    """Terminate ONLY the process tree that belongs to ``run_id``.

    Ownership is proven by the job record for this Run plus a live process scan
    whose command line contains this project's supervisor/ai_main script (and,
    for the supervisor, this exact job's config file).
    """
    if os.name != "nt":
        raise TaskError("当前终止功能需要 Windows。")
    job = job_for_run(run_id)
    if job is None:
        raise TaskError("该 Run 没有可终止的后台任务记录。")
    job_id = str(job.get("job_id") or "")
    if job.get("run_id") and job.get("run_id") != run_id:
        raise TaskError("任务归属校验失败：不能停止其他 Run 的进程。")
    if job.get("status") not in RUNNING_STATUSES + ("unknown",):
        raise TaskError("该任务已处于 %s 状态，无需停止。" % job.get("status"))
    owned = list_owned_processes()
    if owned is None:
        raise TaskError("无法可靠读取本项目进程列表，未执行任何终止操作。")
    config_file = str(job.get("config_file") or "").replace("/", "\\").casefold()
    supervisor_pids, child_pids = [], []
    for pid, command_line in owned.items():
        if config_file and config_file in command_line.replace("/", "\\").casefold():
            supervisor_pids.append(pid)
            continue
        try:
            status = job_status(job_id) or {}
            expected_child = int(status.get("pid") or 0)
        except (TypeError, ValueError):
            expected_child = 0
        if expected_child and pid == expected_child and "ai_main.py" in command_line.casefold():
            child_pids.append(pid)
    targets = supervisor_pids + child_pids
    if not targets:
        # The process already exited; only the record is stale.
        paths.atomic_write_json(
            paths.PIPELINE_JOBS_DIR / job_id / "status.json",
            {**(paths.read_json(paths.PIPELINE_JOBS_DIR / job_id / "status.json", {}) or {}),
             "status": "failed", "stopped": True,
             "finished_at": datetime.now().astimezone().isoformat()})
        task_context.update_stage(run_id, task_context.STAGE_FAILED, job_id=job_id)
        return {"stopped": False, "reason": "进程已不存在，仅标记任务结束。", "job_id": job_id}
    for pid in targets:
        _kill_tree(pid)
    paths.atomic_write_json(
        paths.PIPELINE_JOBS_DIR / job_id / "status.json",
        {**(paths.read_json(paths.PIPELINE_JOBS_DIR / job_id / "status.json", {}) or {}),
         "status": "failed", "stopped": True,
         "finished_at": datetime.now().astimezone().isoformat()})
    task_context.update_stage(run_id, task_context.STAGE_FAILED, job_id=job_id)
    return {"stopped": True, "pids": targets, "job_id": job_id}
