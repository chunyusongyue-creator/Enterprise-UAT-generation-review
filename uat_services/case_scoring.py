"""Independent Case Scoring jobs (Kimi K3 via the existing CodeBuddy client).

The scoring rules, prompts, weights and output structure come from the existing
``src.evaluation.uat_scoring.UATScoringService``.  This module only runs one
scoring job in a separate, stoppable worker process.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

from . import control, paths, scoring_uploads, task_manager

_LOCK = threading.RLock()
_START_LOCK = threading.RLock()
JOBS_DIR = paths.OUTPUT_DIR / "scoring_jobs"
SCORING_MODELS = {
    "kimi-k3": {
        "id": "kimi-k3",
        "label": {"zh": "Kimi K3（首选）", "en": "Kimi K3 (preferred)"},
        "backend": "codebuddy_cli",
        "model": "kimi-k3",
        "preferred": True,
    },
    "deepseek-v4.1-flash": {
        "id": "deepseek-v4.1-flash",
        "label": {"zh": "DeepSeek V4.1 Flash（备用）",
                  "en": "DeepSeek V4.1 Flash (fallback)"},
        "backend": "direct_api",
        "model": "deepseek-v4.1-flash",
        "preferred": False,
    },
}
DEFAULT_TIMEOUT = 600
DEFAULT_BATCH = 10


class ScoringError(RuntimeError):
    pass


def _stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _job_dir(job_id: str) -> Path:
    return JOBS_DIR / job_id


def _read(path: Path, default=None):
    return paths.read_json(path, default)


def _write(path: Path, payload: dict):
    paths.atomic_write_json(path, payload)


def _process_alive(pid) -> bool:
    try:
        pid = int(pid or 0)
    except (TypeError, ValueError):
        return False
    return task_manager.process_alive(pid) is True


def _deepseek_configured() -> bool:
    return bool(str(os.getenv("DEEPSEEK_API_KEY") or "").strip()
                or str(os.getenv("GINKA_API_KEY") or "").strip())


def models() -> list[dict]:
    codebuddy = bool(shutil.which("codebuddy") or shutil.which("codebuddy.cmd"))
    deepseek = _deepseek_configured()
    result = []
    for item in SCORING_MODELS.values():
        backend = item["backend"]
        available = codebuddy if backend == "codebuddy_cli" else deepseek
        reason = ""
        if not available:
            reason = ("CodeBuddy CLI not found on PATH; Kimi K3 scoring is unavailable."
                      if backend == "codebuddy_cli"
                      else "DEEPSEEK_API_KEY/GINKA_API_KEY is not configured; "
                           "DeepSeek scoring is unavailable.")
        result.append({
            **{key: value for key, value in item.items() if key != "model"},
            "available": available,
            "unavailable_reason": reason,
        })
    return result


def default_model() -> str:
    ordered = sorted(SCORING_MODELS.values(), key=lambda item: 0 if item["preferred"] else 1)
    available = {item["id"]: item["available"] for item in models()}
    for item in ordered:
        if available.get(item["id"]):
            return item["id"]
    return ordered[0]["id"]


def _status_of(job_id: str) -> dict | None:
    data = _read(_job_dir(job_id) / "status.json", None)
    return data if isinstance(data, dict) else None


def active_job() -> dict | None:
    if not JOBS_DIR.is_dir():
        return None
    for folder in sorted(JOBS_DIR.iterdir(), reverse=True):
        data = _read(folder / "status.json", None)
        if isinstance(data, dict) and data.get("status") in ("starting", "running"):
            if data.get("pid") and not _process_alive(data.get("pid")):
                data = dict(data)
                data.update({"status": "failed", "error": "SCORING_PROCESS_EXITED",
                             "finished_at": _stamp()})
                _write(folder / "status.json", data)
                continue
            return {**data, "job_id": folder.name}
    return None


def list_jobs(limit: int = 100) -> list[dict]:
    result = []
    if not JOBS_DIR.is_dir():
        return result
    for folder in sorted(JOBS_DIR.iterdir(), reverse=True):
        if len(result) >= limit:
            break
        data = _read(folder / "status.json", None)
        if isinstance(data, dict):
            data = dict(data)
            data["job_id"] = folder.name
            result.append(data)
    return result


def _check_codebuddy_slot() -> None:
    from . import scheduler
    active = active_job()
    if active:
        raise ScoringError("另一个独立评分任务正在运行，请等待完成。")
    try:
        snapshot = scheduler.snapshot()
    except Exception:  # noqa: BLE001
        snapshot = {"running": []}
    for task in snapshot.get("running", []):
        if str(task.get("backend")) == "codebuddy_cli":
            raise ScoringError(
                "CodeBuddy 并发限制为 1：已有 CodeBuddy UAT 生成任务正在运行；"
                "请等待其结束或使用 Direct API 生成后再评分。")


def start_job(*, run_id: str = "", uat_upload: str = "", requirements_upload: str = "",
              model: str = "kimi-k3", timeout: int = DEFAULT_TIMEOUT,
              batch_size: int = DEFAULT_BATCH) -> dict:
    with _START_LOCK:
        return _start_job(run_id=run_id, uat_upload=uat_upload,
                          requirements_upload=requirements_upload, model=model,
                          timeout=timeout, batch_size=batch_size)


def _start_job(*, run_id: str = "", uat_upload: str = "", requirements_upload: str = "",
               model: str = "kimi-k3", timeout: int = DEFAULT_TIMEOUT,
               batch_size: int = DEFAULT_BATCH) -> dict:
    control.require_models_allowed()
    if model not in SCORING_MODELS:
        raise ScoringError("不支持的独立评分模型：%s" % model)
    selected = next(item for item in models() if item["id"] == model)
    if not selected["available"]:
        raise ScoringError(selected["unavailable_reason"] or
                           "所选独立评分模型当前不可用。")
    backend = str(SCORING_MODELS[model]["backend"])
    kimi = next(item for item in models() if item["id"] == "kimi-k3")
    fallback_reason = ""
    if model != "kimi-k3":
        fallback_reason = ("Kimi K3 unavailable: " + (kimi["unavailable_reason"] or "not configured")
                           if not kimi["available"]
                           else "Operator selected the configured DeepSeek fallback evaluator.")
    if backend == "codebuddy_cli":
        _check_codebuddy_slot()

    run_folder = None
    gaps_path = ""
    if run_id:
        run_folder = paths.run_folder(run_id)
        if run_folder is None:
            raise ScoringError("目标 Run 不存在或身份校验失败。")
        final = run_folder / "UAT_Final.xlsx"
        if not final.is_file():
            raise ScoringError("目标 Run 没有 UAT_Final.xlsx，不能评分。")
        uat_path = final
        requirements_path = None
        for name in ("Requirements_Base.json", "Requirements_Enhanced.json"):
            candidate = run_folder / name
            if candidate.is_file():
                requirements_path = candidate
                break
        if requirements_path is None:
            raise ScoringError("目标 Run 缺少 Requirements_Base/Enhanced JSON，不能评分。")
        gaps = run_folder / "bank_v1" / "requirement_gaps_v2.json"
        gaps_path = str(gaps) if gaps.is_file() else ""
        source_label = run_id
    else:
        if not uat_upload or not requirements_upload:
            raise ScoringError("请选择 Run，或同时上传 UAT 文件与 Requirements JSON。")
        try:
            uat_path = scoring_uploads.resolve(uat_upload, "uat")
            requirements_path = scoring_uploads.resolve(requirements_upload, "requirements")
        except scoring_uploads.ScoringUploadError as exc:
            raise ScoringError(str(exc))
        source_label = "upload:" + uat_path.name

    job_id = uuid.uuid4().hex
    folder = paths.ensure_dir(_job_dir(job_id))
    status_path = folder / "status.json"
    log_path = folder / "log.txt"
    config_path = folder / "config.json"
    log_path.touch()
    config = {
        "job_id": job_id,
        "run_id": str(run_id or ""),
        "source": "run" if run_folder else "upload",
        "source_label": source_label,
        "uat_path": str(uat_path),
        "requirements_path": str(requirements_path),
        "gaps_path": gaps_path,
        "model": SCORING_MODELS[model]["model"],
        "backend": backend,
        "evaluator_requested_model": model,
        "evaluator_fallback_used": model != "kimi-k3",
        "evaluator_fallback_reason": fallback_reason,
        "timeout": max(60, min(int(timeout or DEFAULT_TIMEOUT), 3600)),
        "batch_size": max(1, min(int(batch_size or DEFAULT_BATCH), 10)),
        "result_dir": str(folder / "result"),
        "log_path": str(log_path),
        "status_path": str(status_path),
        "started_at": _stamp(),
    }
    _write(config_path, config)
    _write(status_path, {
        "job_id": job_id, "status": "starting", "model": model,
        "backend": config["backend"], "run_id": config["run_id"],
        "source": config["source"], "source_label": source_label,
        "stage": "Starting independent scoring", "percent": 0,
        "started_at": config["started_at"],
    })
    env = os.environ.copy()
    env.update(control.admission_env())
    env["UAT_REQUEST_GATE"] = "1"
    env["UAT_MODEL_ADMISSION_FILE"] = str(control.control_path())
    env["PYTHONPATH"] = str(paths.PROJECT_ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    worker = paths.PROJECT_ROOT / "uat_services" / "scoring_worker.py"
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = startup
    try:
        with log_path.open("ab") as output:
            process = subprocess.Popen(
                [sys.executable, "-u", str(worker), str(config_path)],
                cwd=str(paths.PROJECT_ROOT), env=env, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT, close_fds=True, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        _write(status_path, {
            "job_id": job_id, "status": "failed", "model": model,
            "backend": config["backend"], "run_id": config["run_id"],
            "source": config["source"], "source_label": source_label,
            "stage": "Failed to start worker", "percent": 0,
            "error": "WORKER_START_FAILED: %s" % exc,
            "started_at": config["started_at"], "finished_at": _stamp(),
        })
        raise ScoringError("评分 Worker 启动失败：%s" % exc)
    _write(status_path, {
        **_read(status_path, {}), "pid": process.pid, "status": "running",
    })
    return {**_read(status_path, {}), "job_id": job_id}


def status(job_id: str) -> dict:
    folder = _job_dir(str(job_id))
    data = _read(folder / "status.json", None)
    if not isinstance(data, dict):
        raise ScoringError("评分任务不存在：%s" % job_id)
    data = dict(data)
    data["job_id"] = str(job_id)
    if data.get("status") in ("starting", "running") and data.get("pid") \
            and not _process_alive(data.get("pid")):
        data.update({"status": "failed", "error": "SCORING_PROCESS_EXITED"})
    return data


def read_log(job_id: str, *, after_bytes: int = 0, max_bytes: int = 256000) -> dict:
    folder = _job_dir(str(job_id))
    file = folder / "log.txt"
    if not file.is_file():
        return {"lines": [], "next_offset": 0, "text": ""}
    try:
        size = file.stat().st_size
        start = max(0, int(after_bytes or 0))
        if start > size:
            start = 0
        with file.open("rb") as handle:
            handle.seek(start)
            raw = handle.read(max(1024, min(int(max_bytes), 2_000_000)))
        text = raw.decode("utf-8", errors="replace")
        # Return only complete lines and advance to the last newline.
        cutoff = text.rfind("\n")
        if cutoff >= 0:
            text_out = text[:cutoff]
            next_offset = start + len(text[:cutoff + 1].encode("utf-8"))
        else:
            text_out = ""
            next_offset = start
        return {"lines": text_out.splitlines(), "next_offset": next_offset,
                "text": text_out}
    except OSError:
        return {"lines": [], "next_offset": after_bytes, "text": ""}


def stop_job(job_id: str) -> dict:
    data = _read(_job_dir(str(job_id)) / "status.json", None)
    if not isinstance(data, dict):
        raise ScoringError("评分任务不存在：%s" % job_id)
    if data.get("status") not in ("starting", "running"):
        return {"job_id": job_id, "status": data.get("status"), "stopped": False}
    pid = int(data.get("pid") or 0)
    killed = False
    owned = task_manager.list_owned_processes()
    job_token = str(_job_dir(str(job_id))).replace("/", "\\").casefold()
    if owned is not None:
        for owned_pid, command in owned.items():
            normalized = command.replace("/", "\\").casefold()
            if "scoring_worker.py" in normalized and job_token in normalized:
                task_manager._kill_tree(owned_pid)
                killed = True
    if not killed and pid and owned is not None and pid in owned:
        task_manager._kill_tree(pid)
        killed = True
    if not killed and pid and owned is None:
        # The process scan is unavailable, but this pid came from THIS job's
        # own status file; /T also stops its CodeBuddy child tree.
        task_manager._kill_tree(pid)
        killed = True
    data.update({"status": "stopped", "finished_at": _stamp(),
                 "error": "STOPPED_BY_USER"})
    _write(_job_dir(str(job_id)) / "status.json", data)
    return {"job_id": job_id, "status": "stopped", "stopped": killed}


def stop_all() -> list[dict]:
    stopped = []
    for job in list_jobs(limit=500):
        if job.get("status") in ("starting", "running"):
            try:
                stop_job(job["job_id"])
                stopped.append({"job_id": job["job_id"], "status": "stopped"})
            except Exception as exc:  # noqa: BLE001
                stopped.append({"job_id": job.get("job_id"), "error": str(exc)[:200]})
    return stopped


def result(job_id: str) -> dict:
    folder = _job_dir(str(job_id))
    results_path = folder / "result" / "evaluation_results.json"
    metadata_path = folder / "result" / "evaluation_run_metadata.json"
    if not results_path.is_file():
        raise ScoringError("评分结果尚未生成。")
    return {
        "job_id": str(job_id),
        "results": _read(results_path, []) or [],
        "metadata": _read(metadata_path, {}) or {},
        "results_path": str(results_path),
        "metadata_path": str(metadata_path) if metadata_path.is_file() else "",
    }
