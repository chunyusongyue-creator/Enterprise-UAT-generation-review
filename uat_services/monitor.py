"""Real system monitoring data (no fabricated counters)."""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

from . import control, paths, scheduler, task_context, task_manager

TIMING_FILE = paths.OUTPUT_DIR / "_web_api_timing.jsonl"
TIMING_MAX_LINES = 6000


def _timing_entries() -> list[dict]:
    if not TIMING_FILE.is_file():
        return []
    try:
        lines = TIMING_FILE.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines[-TIMING_MAX_LINES:]:
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            entries.append(item)
    return entries


def _percentile(values: list[float], ratio: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(ratio * (len(ordered) - 1)))))
    return round(ordered[index], 1)


def _api_timings() -> dict:
    entries = _timing_entries()
    durations = [float(item["ms"]) for item in entries if isinstance(item.get("ms"), (int, float))]
    by_route: dict[str, list[float]] = {}
    errors = []
    for item in entries:
        route = str(item.get("route") or "")
        if isinstance(item.get("ms"), (int, float)):
            by_route.setdefault(route, []).append(float(item["ms"]))
        if int(item.get("status") or 0) >= 500:
            errors.append(item)
    slowest = sorted(
        ({"route": route, "count": len(values),
          "p95_ms": _percentile(values, 0.95),
          "max_ms": round(max(values), 1)}
         for route, values in by_route.items()),
        key=lambda item: item["p95_ms"] or 0, reverse=True)[:10]
    return {
        "available": bool(entries),
        "sample_size": len(entries),
        "p50_ms": _percentile(durations, 0.5),
        "p95_ms": _percentile(durations, 0.95),
        "max_ms": round(max(durations), 1) if durations else None,
        "slowest_routes": slowest,
        "server_errors": len(errors),
        "recent_errors": errors[-10:],
        "source": "data/output/_web_api_timing.jsonl",
    }


def _usage_tokens(folder: Path) -> dict:
    total = {"input_tokens": 0, "output_tokens": 0, "cache_tokens": 0,
             "reasoning_tokens": 0, "total_tokens": 0, "calls": 0}
    available = False
    for name in ("codebuddy_usage_run.jsonl", "usage_run.jsonl"):
        file = folder / name
        if not file.is_file():
            continue
        try:
            lines = file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[-2000:]:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            for key in ("input_tokens", "output_tokens", "cache_tokens",
                        "reasoning_tokens", "total_tokens"):
                value = item.get(key)
                if isinstance(value, (int, float)):
                    total[key] += int(value)
                    available = True
            total["calls"] += 1
            available = True
    return {"available": available, **total}


def _run_metrics(run_id: str) -> dict:
    folder = paths.run_folder(run_id)
    if folder is None:
        return {"available": False}
    metrics = paths.read_json(folder / "generation_metrics.json", {}) or {}
    tokens = _usage_tokens(folder)
    agent_stage = ""
    job = task_manager.job_for_run(run_id)
    if job:
        log = task_manager.read_log(job.get("log_file"), after_line=0, max_lines=120)
        agent_stage = task_manager.stage_progress(log.get("lines"))["stage"]
    retry_hits = 0
    rate_limit_hits = 0
    if job:
        log = task_manager.read_log(job.get("log_file"), after_line=0, max_lines=4000)
        text = "\n".join(log.get("lines") or []).lower()
        retry_hits = text.count("retry") + text.count("attempt ")
        rate_limit_hits = text.count("429") + text.count("rate limit")
    metrics_available = bool(metrics)
    react = paths.read_json(folder / "bank_v1" / "react_status.json", {}) or {}
    return {
        "run_id": run_id,
        "react": {
            "status": str(react.get("status") or ""),
            "engine_status": str(react.get("engine_status") or ""),
            "model_turns": react.get("model_turns_used"),
            "tool_actions": react.get("tool_actions_executed"),
            "verified_observations": react.get("verified_tool_observations"),
            "requested_model": react.get("requested_model"),
            "response_model": react.get("response_model"),
        } if react else {"status": "NOT_TRIGGERED"},
        "available": metrics_available or tokens["available"],
        "ai_call_total": metrics.get("ai_call_total") if metrics_available else None,
        "elapsed_seconds": metrics.get("elapsed_seconds") if metrics_available else None,
        "tokens": tokens,
        "agent_stage": agent_stage,
        "retry_hits_log_pattern": retry_hits if job else None,
        "rate_limit_hits_log_pattern": rate_limit_hits if job else None,
        "retry_source": "log pattern (not provider counters)" if job else "unavailable",
    }


def status() -> dict:
    snap = scheduler.snapshot()
    control_state = control.snapshot()
    preflight_contexts = [
        {"run_id": item.get("run_id"), "stage": item.get("stage"),
         "job_id": item.get("preflight_job_id")}
        for item in task_context.list_task_contexts()
        if item.get("preflight_job_id")
        and str(item.get("stage") or "") in (task_context.STAGE_PREFLIGHT,
                                             task_context.STAGE_WAITING)
    ]
    return {
        "control": control_state,
        "scheduler": snap,
        "running_count": snap["running_count"],
        "queued_count": snap["queued_count"],
        "concurrency_limit": snap["concurrency_limit"],
        "codebuddy_limit": snap["codebuddy_limit"],
        "preflight_jobs": preflight_contexts,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def monitor() -> dict:
    import fastapi

    snap = scheduler.snapshot()
    running = snap["running"]
    processes = task_manager.list_owned_processes()
    worker_processes = None
    if processes is not None:
        worker_processes = [
            {"pid": pid, "script": (
                "pipeline_worker.py" if "pipeline_worker.py" in command.replace("/", "\\").casefold()
                else "scoring_worker.py" if "scoring_worker.py" in command.replace("/", "\\").casefold()
                else "ai_main.py")}
            for pid, command in processes.items()
        ]
    api_timings = _api_timings()
    run_metrics = [_run_metrics(item["run_id"]) for item in running]
    metrics_available = [item for item in run_metrics if item.get("available")]
    tokens = {"available": False, "input_tokens": 0, "output_tokens": 0,
              "cache_tokens": 0, "reasoning_tokens": 0, "total_tokens": 0,
              "calls": 0}
    for item in run_metrics:
        token = item.get("tokens") or {}
        if token.get("available"):
            tokens["available"] = True
            for key in ("input_tokens", "output_tokens", "cache_tokens",
                        "reasoning_tokens", "total_tokens", "calls"):
                tokens[key] += int(token.get(key) or 0)
    failures = []
    for context in task_context.list_task_contexts():
        if str(context.get("stage") or "") == task_context.STAGE_FAILED:
            failures.append({"run_id": context.get("run_id"), "kind": "task_failed",
                             "reason": str(context.get("pipeline_status") or "")})
    return {
        "health": {
            "status": "ok" if paths.AI_MAIN_FILE.is_file() else "degraded",
            "python": sys.version.split()[0],
            "fastapi": getattr(fastapi, "__version__", ""),
            "ai_main": paths.AI_MAIN_FILE.is_file(),
            "streamlit_app": (paths.PROJECT_ROOT / "app.py").is_file(),
            "project_root": str(paths.PROJECT_ROOT),
            "local_only": True,
        },
        "control": control.snapshot(),
        "tasks": snap,
        "workers": {
            "running_tasks": snap["running_count"],
            "queued_tasks": snap["queued_count"],
            "owned_processes": worker_processes,
            "owned_process_count": len(worker_processes) if worker_processes is not None else None,
            "process_scan_available": worker_processes is not None,
        },
        "model_usage": {
            "available": bool(metrics_available) or tokens["available"],
            "running_runs": run_metrics,
            "tokens": tokens,
            "ai_call_total": sum(int(item.get("ai_call_total") or 0)
                                 for item in run_metrics
                                 if isinstance(item.get("ai_call_total"), (int, float))),
            "note": "Only counters the local artifacts actually expose are shown.",
        },
        "agent_stages": [{"run_id": item["run_id"], "stage": item.get("agent_stage")}
                         for item in run_metrics],
        "react": [{"run_id": item["run_id"], **(item.get("react") or {})}
                  for item in run_metrics],
        "api_timings": api_timings,
        "exceptions": {
            "recent_api_errors": _api_timings()["recent_errors"],
            "failed_tasks": failures[-20:],
        },
        "limits": {
            "concurrency_limit": snap["concurrency_limit"],
            "codebuddy_limit": snap["codebuddy_limit"],
            "task_time_limit_minutes": snap["task_time_limit_minutes"],
            "model_call_budget_supported": False,
            "budget_note": "ai_main does not expose a per-task model-call budget; "
                           "only the existing Issue Agent budget exists.",
        },
        "unavailable": [
            "provider-side rate-limit headers and cache-hit counters (not exposed locally)",
            "per-task monetary cost (no provider pricing table in the project)",
            "in-flight external request cancellation (only new requests can be blocked)",
        ],
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
