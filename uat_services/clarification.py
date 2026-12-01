"""Preflight (requirement gap) jobs and the human clarification gate.

Preflight runs in the existing ``src/uat_chat/preflight_worker.py`` child
process, so a blocked model call can be terminated without killing the web
server.  Answer validation and the clarification payload are produced by the
existing ``bank_uat.clarifications`` rules — this module only orchestrates them
and writes the per-Run audit files.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import uuid
from datetime import datetime
from pathlib import Path

from . import paths, task_context, task_manager


class ClarificationError(RuntimeError):
    pass


def start_preflight(input_path: str | Path, *, backend: str, model: str) -> dict:
    input_path = Path(input_path)
    if not input_path.is_file():
        raise ClarificationError("需求文件不存在或不可读。")
    job_id = uuid.uuid4().hex
    folder = paths.ensure_dir(paths.PREFLIGHT_DIR / job_id)
    status_path = folder / "status.json"
    config_path = folder / "config.json"
    log_path = folder / "worker.log"
    config = {"job_id": job_id, "status_path": str(status_path),
              "input_path": str(input_path.resolve()),
              "backend": backend, "model": model}
    config_path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    status_path.write_text(json.dumps(
        {"job_id": job_id, "status": "running", "stage": "准备检查需求…"},
        ensure_ascii=False), encoding="utf-8")
    worker_path = paths.PROJECT_ROOT / "src" / "uat_chat" / "preflight_worker.py"
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = startupinfo
    else:
        kwargs["start_new_session"] = True
    with log_path.open("ab") as output:
        process = subprocess.Popen(
            [sys.executable, "-u", str(worker_path), str(config_path)],
            cwd=str(paths.PROJECT_ROOT), env=os.environ.copy(),
            stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
            close_fds=True, **kwargs)
    paths.atomic_write_json(folder / "worker.json", {
        "job_id": job_id, "pid": process.pid,
        "input_path": str(input_path.resolve()),
        "started_at": datetime.now().isoformat(timespec="seconds"),
    })
    return {"job_id": job_id, "status": "running", "pid": process.pid}


def preflight_status(job_id: str) -> dict:
    folder = paths.PREFLIGHT_DIR / str(job_id or "").strip()
    if not folder.is_dir():
        raise KeyError(job_id)
    data = paths.read_json(folder / "status.json", {}) or {}
    if str(data.get("job_id") or "") != str(job_id):
        raise KeyError(job_id)
    return {
        "job_id": job_id,
        "status": str(data.get("status") or "unknown"),
        "stage": str(data.get("stage") or ""),
        "payload": data.get("payload"),
        "error": str(data.get("error") or ""),
    }


def stop_preflight(job_id: str) -> dict:
    folder = paths.PREFLIGHT_DIR / str(job_id or "").strip()
    meta = paths.read_json(folder / "worker.json", {}) or {}
    pid = int(meta.get("pid") or 0)
    if not pid:
        raise ClarificationError("该需求检测任务没有可终止的进程。")
    owned = task_manager.list_owned_processes()
    if owned is None or pid not in owned:
        raise ClarificationError("进程归属校验失败，未执行终止。")
    if "preflight_worker.py" not in owned[pid].replace("/", "\\").casefold():
        raise ClarificationError("进程归属校验失败，未执行终止。")
    task_manager._kill_tree(pid)
    paths.atomic_write_json(folder / "status.json",
                            {"job_id": job_id, "status": "done", "payload": None,
                             "stage": "已停止", "error": "CANCELLED_BY_USER"})
    return {"stopped": True, "pid": pid}


def _record_path(run_id: str) -> Path:
    return paths.PREFLIGHT_RECORD_DIR / (str(run_id) + ".json")


def write_preflight_record(run_id: str, decision: str, questions, answers) -> Path:
    """Audit what was asked/answered for THIS Run (never a global file)."""
    rows = []
    for question in questions or []:
        if not isinstance(question, dict):
            continue
        row = {"requirement_id": str(question.get("requirement_id") or ""),
               "gap_type": str(question.get("gap_type") or ""),
               "question": str(question.get("question") or ""),
               "source_quote": str(question.get("source_quote") or "")}
        for key in ("gap_id", "question_id", "status", "reason", "answer",
                    "reason_zh", "reason_en",
                    "ac_marker", "ac_text", "blocking", "validation_status",
                    "validation_reason", "classification", "classification_reason",
                    "answered_facts", "unanswered_facts", "ac_ref", "fact_key"):
            value = question.get(key)
            if value not in (None, ""):
                row[key] = value
        rows.append(row)
    target = _record_path(run_id)
    paths.atomic_write_json(target, {"decision": str(decision), "questions": rows,
                                     "answers": {str(k): str(v) for k, v in (answers or {}).items()},
                                     "source_requirement_modified": False})
    return target


def clarification_path(run_id: str) -> Path:
    return paths.CLARIFICATION_DIR / (str(run_id) + ".json")


def _is_blocking_question(item: dict) -> bool:
    if not isinstance(item, dict):
        return False
    blocking = bool(item.get("blocking"))
    classification = str(item.get("classification") or "").upper()
    origin = str(item.get("origin") or "").upper()
    severity = str(item.get("severity") or "").lower()
    return bool(
        blocking or origin == "MANDATORY_GAP"
        or classification in ("BLOCKING_GAP", "REQUIRED", "MANDATORY")
        or severity == "blocking")


def required_questions(payload: dict) -> list[dict]:
    """Return genuinely blocking clarification items from the real payload.

    ``questions`` is the mandatory bucket; ``all_questions`` is used only as a
    compatibility fallback.  A question is blocking only when the existing
    classifier marks it blocking (or explicitly MANDATORY_GAP/BLOCKING_GAP).
    Optional risk suggestions never block generation.
    """
    payload = payload if isinstance(payload, dict) else {}
    candidates = list(payload.get("questions") or [])
    candidates += list(payload.get("all_questions") or [])
    result, seen = [], set()
    for item in candidates:
        if not isinstance(item, dict):
            continue
        qid = str(item.get("gap_id") or item.get("question_id") or "").strip()
        key = qid or str(item.get("question") or "")[:200]
        if key in seen:
            continue
        if _is_blocking_question(item):
            seen.add(key)
            row = dict(item)
            row["blocking"] = True
            if qid:
                row.setdefault("gap_id", qid)
            result.append(row)
    return result


def _optional_question_list(payload: dict) -> list[dict]:
    payload = payload if isinstance(payload, dict) else {}
    explicit = [item for item in (payload.get("optional_suggestions") or [])
                if isinstance(item, dict)]
    if explicit:
        return explicit
    result = []
    for item in (payload.get("all_questions") or []):
        if isinstance(item, dict) and not _is_blocking_question(item):
            result.append(dict(item))
    return result


def has_required_unresolved(payload: dict) -> bool:
    return bool(required_questions(payload))


def _answered_questions(payload: dict, answers: dict) -> tuple[list[dict], dict, list[dict]]:
    # V2 preflight persists all_questions (not always questions); accept both.
    mandatory = required_questions(payload)
    optional = _optional_question_list(payload)
    optional_ids = {str(item.get("gap_id") or "") for item in optional}
    optional_ids.discard("")
    display = [item for item in (payload.get("all_questions") or mandatory)
               if isinstance(item, dict)]
    normalized = {}
    for question in mandatory + optional:
        qid = str(question.get("gap_id") or "")
        if qid:
            normalized[qid] = str(answers.get(qid) or "").strip()
    answered, seen = [], set()
    for question in mandatory:
        qid = str(question.get("gap_id") or "")
        text = normalized.get(qid, "")
        if not qid or not text or qid in seen:
            continue
        seen.add(qid)
        row = dict(question)
        row["answer"] = text
        row["origin"] = "OPTIONAL_SUGGESTION" if qid in optional_ids else "MANDATORY_GAP"
        answered.append(row)
    for question in optional:
        qid = str(question.get("gap_id") or "")
        text = normalized.get(qid, "")
        if not qid or not text or qid in seen:
            continue
        seen.add(qid)
        row = dict(question)
        row["answer"] = text
        row["origin"] = "OPTIONAL_SUGGESTION"
        answered.append(row)
    return answered, normalized, display


def apply_answers(*, run_id: str, payload: dict, answers: dict, backend: str,
                  model: str, input_sha256: str = "", input_name: str = "",
                  input_path: str = "", ui_language: str = "zh") -> dict:
    """Validate human answers in ONE model call, then decide the gate.

    Identical production rules as the Streamlit panel: only ANSWERED_VALID rows
    may enter the Generator context; an unavailable validation blocks mandatory
    answers (they stay in the audit file) and never auto-approves anything.
    """
    from bank_uat.clarifications import (ANSWERED_VALID, build_validated_clarification_payload,
                                         validate_answers)
    en = str(ui_language or "").lower().startswith("en")
    answered, normalized, display = _answered_questions(payload, answers)
    blocking = required_questions(payload)
    missing_required = [
        item for item in blocking
        if not normalized.get(str(item.get("gap_id") or item.get("question_id") or ""))
    ]
    if missing_required:
        # Never spend a model call on an empty required answer, and never let a
        # valid optional answer auto-confirm a run with missing mandatory ones.
        record_questions = []
        for question in display:
            qid = str(question.get("gap_id") or "")
            row = dict(question)
            row["answer"] = normalized.get(qid, "")
            row["validation_status"] = "UNANSWERED"
            row["validation_reason"] = (
                "Required clarification is missing; complete it before generation."
                if en else "必填澄清尚未填写，不能开始正式生成。")
            record_questions.append(row)
        write_preflight_record(run_id, "blocking_unanswered", record_questions,
                               normalized)
        return {
            "run_id": run_id, "clarification_path": "", "validation": {},
            "rows": {}, "questions": record_questions, "answers": normalized,
            "ok": False, "decision": "blocking_unanswered",
            "blocking_questions": missing_required,
            "message": ("Required clarification is missing; complete it before generation."
                        if en else "仍有必须补充的澄清未填写，不能开始正式生成。"),
        }
    client, client_error = None, ""
    if answered:
        try:
            from src.llm.client_factory import create_llm_client
            client = create_llm_client(backend=backend, model=model, setting_sources="user")
        except Exception as exc:  # noqa: BLE001 - degrade, never auto-approve
            client_error = "%s: %s" % (type(exc).__name__, exc)
    validation = validate_answers(answered, payload.get("requirements") or [], client=client)
    if client_error and not validation.get("model_error"):
        validation["model_error"] = client_error
    built = build_validated_clarification_payload(
        validation, input_sha256=input_sha256, input_file_name=input_name,
        backend=backend, model=model, requirements=payload.get("requirements") or [],
        run_id=run_id)
    target = paths.ensure_dir(paths.CLARIFICATION_DIR) / (str(run_id) + ".json")
    paths.atomic_write_json(target, built)
    rows_by_id = {str(item.get("question_id") or ""): item
                  for item in (validation.get("items") or []) if isinstance(item, dict)}
    record_questions = []
    for question in display:
        qid = str(question.get("gap_id") or "")
        row = dict(question)
        row["answer"] = normalized.get(qid, "")
        item = rows_by_id.get(qid)
        if item:
            row["validation_status"] = item.get("status") or ""
            row["validation_reason"] = item.get("reason") or ""
            row["reason_zh"] = item.get("reason_zh") or ""
            row["reason_en"] = item.get("reason_en") or ""
        record_questions.append(row)
    base = {"run_id": run_id, "clarification_path": str(target),
            "validation": validation, "rows": rows_by_id,
            "questions": record_questions, "answers": normalized}
    if not answered:
        blocking = required_questions(payload)
        if blocking:
            write_preflight_record(run_id, "blocking_unanswered", record_questions, {})
            return {**base, "ok": False, "decision": "blocking_unanswered",
                    "blocking_questions": blocking,
                    "message": ("Required clarification is missing; complete it before generation."
                                if en else "仍有必须补充的澄清未填写，不能开始正式生成。")}
        write_preflight_record(run_id, "answered", record_questions, {})
        task_context.save_task_context(
            run_id, input_path=input_path, input_name=input_name, input_sha256=input_sha256,
            stage=task_context.STAGE_CLARIFICATION_APPROVED, payload=payload,
            preflight_payload=payload, preflight_confirmed=True,
            clarification_path="")
        return {**base, "ok": True, "decision": "skipped",
                "message": ("No answer was entered; generation continues from the source document."
                            if en else "未填写任何回答，已按原始需求继续。")}
    if validation.get("status") != "COMPLETED":
        mandatory_answered = any(str(q.get("origin")) == "MANDATORY_GAP" for q in answered)
        write_preflight_record(run_id, "answer_validation_failed", record_questions, normalized)
        if mandatory_answered:
            return {**base, "ok": False, "decision": "validation_failed",
                    "message": ("Answers cannot be applied yet: business relevance validation "
                                "did not complete." if en else
                                "回答暂不能应用：业务相关性校验未完成。")}
        task_context.save_task_context(
            run_id, input_path=input_path, input_name=input_name, input_sha256=input_sha256,
            stage=task_context.STAGE_CLARIFICATION_APPROVED, payload=payload,
            preflight_payload=payload, preflight_confirmed=True,
            clarification_path="")
        return {**base, "ok": True, "decision": "optional_only_unvalidated",
                "message": ("Only optional clarifications were submitted and could not be "
                            "validated; generation continues from the source document."
                            if en else
                            "仅提交了可选补充且校验未完成，已按原需求继续。")}
    rejected = [item for item in (validation.get("items") or [])
                if str(item.get("status") or "") != ANSWERED_VALID]
    rejected_mandatory = [item for item in rejected
                          if str(item.get("origin") or "MANDATORY_GAP") != "OPTIONAL_SUGGESTION"]
    if rejected_mandatory:
        write_preflight_record(run_id, "answer_validation_failed", record_questions, normalized)
        return {**base, "ok": False, "decision": "mandatory_rejected",
                "rejected": rejected_mandatory,
                "message": ("Some required answers were rejected and will not enter the formal "
                            "requirement. Fix them or skip clarification." if en else
                            "部分必填回答未通过校验，不会进入正式需求；请修改后重试或选择先按原文生成。")}
    write_preflight_record(run_id, "answered", record_questions, normalized)
    task_context.save_task_context(
        run_id, input_path=input_path, input_name=input_name, input_sha256=input_sha256,
        stage=task_context.STAGE_CLARIFICATION_APPROVED, payload=payload,
        preflight_payload=payload, preflight_confirmed=True,
        clarification_path=str(target), run_config={})
    return {**base, "ok": True, "decision": "applied",
            "rejected": [item for item in rejected
                         if str(item.get("origin") or "") == "OPTIONAL_SUGGESTION"],
            "message": ("Validated clarifications were recorded for this Run." if en
                        else "已通过校验的澄清已记录到本 Run。")}


def skip_clarification(*, run_id: str, payload: dict, input_sha256: str = "",
                       input_name: str = "", input_path: str = "",
                       ui_language: str = "zh") -> dict:
    """Explicit user choice: continue from the source document.

    This is NOT a fabricated clarification approval: every question is recorded
    as SKIPPED and no answer enters the formal Requirement.  It is allowed even
    when mandatory questions remain unanswered, matching the original product
    entry point "Skip answers and generate from source".
    """
    en = str(ui_language or "").lower().startswith("en")
    payload = payload if isinstance(payload, dict) else {}
    questions = list(payload.get("all_questions")
                     or payload.get("questions") or [])
    record_questions = []
    for question in questions:
        if not isinstance(question, dict):
            continue
        row = dict(question)
        row["answer"] = str(question.get("answer") or "")
        row["validation_status"] = "SKIPPED"
        row["validation_reason"] = (
            "User chose to generate from the source document; this answer is "
            "not used." if en else "用户主动选择按原文生成；该回答不进入正式需求。")
        record_questions.append(row)
    write_preflight_record(run_id, "skipped", record_questions, {})
    task_context.save_task_context(
        run_id, input_path=input_path, input_name=input_name,
        input_sha256=input_sha256,
        stage=task_context.STAGE_CLARIFICATION_APPROVED, payload=payload,
        preflight_payload=payload, preflight_confirmed=True,
        clarification_path="", run_config={})
    return {"ok": True, "decision": "skipped",
            "clarification_path": "",
            "message": ("Clarification skipped; generation continues from the source document."
                        if en else "已跳过补充澄清，按原始需求继续生成。")}


def approved_payload(run_id: str) -> dict:
    data = paths.read_json(clarification_path(run_id), {})
    return data if isinstance(data, dict) else {}
