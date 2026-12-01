"""The single production execution channel: ai_main.py via pipeline_job.

Both user interfaces build the same command and environment here, then hand it
to the existing ``src/uat_chat/pipeline_job.launch_job`` supervisor.  No second
task system, no in-process worker and no re-implementation of the pipeline.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from . import paths, task_context


class LaunchError(RuntimeError):
    """A refused launch; the message is safe to show to the user."""


def resolve_resume_plan(run_id: str) -> dict:
    """Validate a resumable Run and inherit its ORIGINAL configuration.

    Mirrors the production rules in ``app.py``: the manifest identity must match
    the folder, the Run must not already own a Final/Initial baseline, and a
    recorded terminal status must be a technical failure (never a business
    PASS/FAIL).  Never overwrites anything.
    """
    fixed_id = str(run_id or "").strip()
    if not fixed_id:
        raise LaunchError("没有可以继续的 Run ID。")
    folder = paths.run_folder(fixed_id)
    if folder is None or not folder.is_dir():
        raise LaunchError("续跑 Run 不存在或身份校验未通过：" + fixed_id)
    config_file = folder / "experiment_config.json"
    if not config_file.is_file() or config_file.is_symlink():
        raise LaunchError("续跑 Run 缺少 experiment_config.json，无法继承原任务配置。")
    manifest = paths.read_json(config_file, None)
    if not isinstance(manifest, dict):
        raise LaunchError("续跑 Run 的 experiment_config.json 格式无效。")
    if str(manifest.get("run_id") or "") != fixed_id:
        raise LaunchError("续跑 Run ID 与 experiment_config 的固定 Run ID 不一致，已拒绝恢复。")
    if ((folder / "UAT_Initial.xlsx").is_file()
            or (folder / "UAT_Final.xlsx").is_file()):
        raise LaunchError("该 Run 已生成 Initial/Final Excel 基线；不能覆盖或重复启动。")
    status_file = folder / "final_pipeline_status.json"
    if status_file.is_file():
        status = paths.read_json(status_file, None)
        if not isinstance(status, dict):
            raise LaunchError("续跑 Run 的 final_pipeline_status.json 格式无效。")
        status_text = str(status.get("pipeline_status") or "").upper()
        if status_text not in ("TECHNICAL_FAILURE", "EXECUTION_FAILED",
                               "PAUSED_RESUMABLE"):
            raise LaunchError(
                "该 Run 的最终状态为 %s，不是可恢复的技术失败。" % (status_text or "UNKNOWN"))
    backend = str(manifest.get("llm_backend") or "codebuddy_cli")
    model = str(manifest.get("model") or "").strip().lower()
    prompt = str(manifest.get("generator_prompt_version") or "H0").strip().upper()
    bank_v1 = bool(manifest.get("bank_v1_enabled", False))
    react = bool(manifest.get("bank_v1_react_enabled", False)) and bank_v1
    expected_sha = str(manifest.get("input_sha256") or "").strip().lower()
    context = task_context.load_task_context(fixed_id)
    candidates: list[Path] = []
    if context.get("input_path"):
        candidates.append(Path(str(context["input_path"])))
    if manifest.get("input_document_snapshot"):
        candidates.append(Path(str(manifest["input_document_snapshot"])))
    if manifest.get("input_file_name"):
        candidates.append(paths.UPLOAD_DIR / Path(str(manifest["input_file_name"])).name)
    input_path = None
    for candidate in candidates:
        if not candidate.is_file():
            continue
        if expected_sha:
            actual = hashlib.sha256(candidate.read_bytes()).hexdigest()
            if actual != expected_sha:
                # A different document is never accepted for a resume.
                raise LaunchError("续跑输入文件与原 Run 的 input_sha256 不一致；拒绝复用 Batch checkpoint。")
        input_path = candidate
        break
    if input_path is None:
        raise LaunchError("续跑需求原文件已不存在；请重新上传与原 Run 相同的需求文件。")
    clarification_path = ""
    clar = Path(str(context.get("clarification_path") or ""))
    if clar.is_file():
        payload = paths.read_json(clar, {})
        if (isinstance(payload, dict)
                and str(payload.get("run_id") or "") in ("", fixed_id)
                and (not expected_sha
                     or str(payload.get("input_sha256") or "").strip().lower() == expected_sha)):
            clarification_path = str(clar)
    if not clarification_path:
        local_clar = folder / "bank_v1" / "clarifications_applied.json"
        if local_clar.is_file() and not local_clar.is_symlink():
            payload = paths.read_json(local_clar, {})
            if (isinstance(payload, dict)
                    and str(payload.get("run_id") or "") in ("", fixed_id)
                    and (not expected_sha
                         or str(payload.get("input_sha256") or "").strip().lower() == expected_sha)):
                clarification_path = str(local_clar)
    return {
        "run_id": fixed_id,
        "input_path": str(input_path),
        "input_name": input_path.name,
        "input_sha256": expected_sha,
        "backend": backend,
        "model": model or str(manifest.get("UAT_CODEBUDDY_MODEL") or ""),
        "prompt_version": prompt,
        "bank_v1": bank_v1,
        "react": react,
        "clarifications_path": clarification_path,
        "manifest": manifest,
    }


def build_command(input_path: str | Path, prompt_version: str,
                  resume_run_id: str = "") -> list[str]:
    command = [sys.executable, "-u", str(paths.AI_MAIN_FILE), str(input_path),
               "--generator-version", str(prompt_version).strip().upper()]
    if resume_run_id:
        command.extend(["--resume-run", str(resume_run_id)])
    return command


def build_env(*, run_id: str, backend: str, model: str, prompt_version: str,
              bank_v1: bool, react: bool, issue_agent: bool,
              ui_language: str = "zh", clarifications_path: str = "",
              preflight_record_path: str = "") -> dict:
    """Exactly the production environment contract used by app.py.

    Secrets are inherited from the parent process environment and are never
    written to any task file, response or log.
    """
    env = os.environ.copy()
    env["UAT_UI_LANG"] = "en" if str(ui_language).lower().startswith("en") else "zh"
    if run_id:
        env["UAT_APP_RUN_ID"] = str(run_id)
    env.update({
        "UAT_CODEBUDDY_MODEL": str(model),
        "UAT_LLM_BACKEND": str(backend),
        "UAT_MODEL_FAMILY": str(model),
        "UAT_BANK_V1_ENABLED": "1" if bank_v1 else "0",
        "UAT_BANK_V1_REACT_ENABLED": "1" if react else "0",
        "UAT_ISSUE_REACT_ENABLED": "1" if issue_agent else "0",
        "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "1" if issue_agent else "0",
        "UAT_ISSUE_MODEL_BUDGET": "8" if issue_agent else "0",
        "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
    })
    if clarifications_path and Path(clarifications_path).is_file():
        env["UAT_CLARIFICATIONS_PATH"] = str(clarifications_path)
    if preflight_record_path and Path(preflight_record_path).is_file():
        env["UAT_PREFLIGHT_RECORD_PATH"] = str(preflight_record_path)
    # Internal offline-test seam: inert unless the test process explicitly sets
    # the harness switch. No API/user input can set these values.
    # Independent offline-test boundary: test facilities present without the
    # harness switch means the Fake SDK/CLI would not be injected.  Refuse to
    # launch instead of letting the Worker inherit real credentials.
    test_facilities = [os.getenv("UAT_TEST_BARRIER_DIR", "").strip(),
                       os.getenv("UAT_OFFLINE_BASE_FIXTURE", "").strip(),
                       os.getenv("UAT_TEST_REQUEST_LOG", "").strip()]
    if any(test_facilities) and os.getenv("UAT_TEST_HARNESS", "") != "1":
        raise LaunchError(
            "OFFLINE_TEST_HARNESS_MISSING: 检测到离线测试设施但无 Harness，拒绝启动 Worker。")
    if os.getenv("UAT_TEST_HARNESS", "") == "1":
        harness_dir = os.getenv("UAT_TEST_HARNESS_DIR", "").strip()
        if not harness_dir or not Path(harness_dir).is_dir():
            # Fail closed: with the offline switch on but no usable harness, a
            # Worker would inherit real credentials.  Never launch it.
            raise LaunchError(
                "OFFLINE_TEST_HARNESS_MISSING: 离线 Harness 不可用，拒绝启动 Worker。")
        env["UAT_TEST_HARNESS"] = "1"
        env["UAT_TEST_HARNESS_DIR"] = harness_dir
        env["UAT_TEST_PROJECT_ROOT"] = str(paths.PROJECT_ROOT)
        env["PYTHONPATH"] = harness_dir + os.pathsep + env.get("PYTHONPATH", "")
    return env


def launch_pipeline(*, run_id: str, input_path: str | Path, input_name: str,
                    backend: str, model: str, prompt_version: str,
                    bank_v1: bool, react: bool, issue_agent: bool,
                    ui_language: str = "zh", clarifications_path: str = "",
                    preflight_record_path: str = "", resume_run_id: str = "",
                    run_config: dict | None = None, upload_id: str = "",
                    request_gate: bool = False,
                    extra_env: dict | None = None) -> dict:
    """Start ai_main.py detached and persist the task context. Non-blocking."""
    from src.uat_chat.pipeline_job import launch_job, read_active_job
    from . import control

    # Worker-side authority: a direct pipeline launch with a persisted Run
    # context must not bypass unresolved blocking clarification.
    try:
        from . import clarification as _clarification
        _context = task_context.load_task_context(run_id)
        if _context:
            _blocking = (_clarification.has_required_unresolved(
                _context.get("preflight_payload") or {})
                or _clarification.has_required_unresolved(
                    {"questions": _context.get("questions") or []}))
            if _blocking and not clarifications_path:
                raise LaunchError("仍有必须补充的澄清未解决，Worker 拒绝启动。")
    except LaunchError:
        raise
    except Exception:  # noqa: BLE001 - never block launch on an optional context read
        pass
    input_path = Path(input_path)
    if not input_path.is_file():
        raise LaunchError("需求文件不存在或不可读。")
    command = build_command(input_path, prompt_version, resume_run_id)
    env = build_env(run_id=run_id, backend=backend, model=model,
                    prompt_version=prompt_version, bank_v1=bank_v1, react=react,
                    issue_agent=issue_agent, ui_language=ui_language,
                    clarifications_path=clarifications_path,
                    preflight_record_path=preflight_record_path)
    if request_gate:
        env.update(control.admission_env())
    if extra_env:
        for key, value in dict(extra_env).items():
            if str(key).startswith("UAT_") and value is not None:
                env[str(key)] = str(value)
    process = launch_job(paths.PROJECT_ROOT, command, env, input_name=input_name)
    # Attribute THIS launch to THIS Run.  The legacy global pointer is written
    # by every launch, so reading it here mixed Run/job identities as soon as
    # two (or three) Runs were launched concurrently.
    job_id = str(getattr(process, "_uat_job_id", "") or "")
    log_file = str(getattr(process, "_uat_job_log_path", "") or "")
    if not job_id:
        job = read_active_job(paths.PROJECT_ROOT) or {}
        job_id = str(job.get("id") or "")
        log_file = str(job.get("log_file") or "")
    task_context.save_task_context(
        run_id, input_path=str(input_path), input_name=input_name,
        stage=task_context.STAGE_RUNNING, clarification_path=clarifications_path,
        preflight_confirmed=bool(clarifications_path or preflight_record_path),
        run_config=run_config or {}, job_id=job_id,
        upload_id=upload_id)
    return {"job_id": job_id, "run_id": run_id,
            "log_file": log_file, "status": "running"}


def job_command_preview(input_path: str | Path, prompt_version: str,
                        resume_run_id: str = "") -> list[str]:
    """Command shown in the UI for auditing; contains no secret."""
    return build_command(input_path, prompt_version, resume_run_id)
