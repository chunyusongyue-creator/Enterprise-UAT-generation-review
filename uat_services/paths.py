"""Authoritative project paths and small, safe filesystem helpers.

The FastAPI layer never trusts a path supplied by the browser. Every Run is
resolved through the existing identity rules in ``src.uat_chat.run_identity``
and every other file is derived from a validated Run folder here.
"""
from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
OUTPUT_DIR = DATA_DIR / "output"
INPUT_DIR = DATA_DIR / "input"
UPLOAD_DIR = INPUT_DIR / "uploads"
RUNS_DIR = OUTPUT_DIR / "runs"
TASK_CONTEXT_DIR = OUTPUT_DIR / "_uat_task_context"
PREFLIGHT_DIR = OUTPUT_DIR / "preflight_jobs"
PIPELINE_JOBS_DIR = OUTPUT_DIR / "pipeline_jobs"
CLARIFICATION_DIR = OUTPUT_DIR / "clarifications"
PREFLIGHT_RECORD_DIR = OUTPUT_DIR / "preflight_records"
UPLOAD_REGISTRY_DIR = OUTPUT_DIR / "_web_uploads"
AI_MAIN_FILE = PROJECT_ROOT / "ai_main.py"

# Chat/UI language values used by the existing Streamlit app and the pipeline.
LANGUAGES = ("zh", "en")


def ensure_dir(path: Path) -> Path:
    Path(path).mkdir(parents=True, exist_ok=True)
    return Path(path)


def atomic_write_json(path: Path, payload: Any) -> Path:
    """Write JSON with a temp file + atomic replace (no half-written file)."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str),
                        encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def atomic_write_bytes(path: Path, content: bytes) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError, UnicodeError):
        return default


def run_folder(run_id: str) -> Path | None:
    """Resolve a Run ID to its verified primary folder (never guessed)."""
    from src.uat_chat.run_identity import resolve_run_folder
    if not str(run_id or "").strip():
        return None
    return resolve_run_folder(RUNS_DIR, str(run_id).strip())


def verified_run_id(folder: Path) -> str | None:
    from src.uat_chat.run_identity import verified_folder_id
    return verified_folder_id(RUNS_DIR, Path(folder))


def is_within(path: Path, parent: Path) -> bool:
    try:
        return Path(path).resolve().is_relative_to(Path(parent).resolve())
    except (OSError, ValueError):
        return False


def relative_to_project(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(PROJECT_ROOT))
    except (OSError, ValueError):
        return str(path)


def file_signature(path: Path) -> dict:
    """Cheap version token used by caches and by the client for stale-response checks."""
    try:
        stat = Path(path).stat()
        return {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns}
    except OSError:
        return {"size": 0, "mtime_ns": 0}


def version_token(*parts: Any) -> str:
    import hashlib
    raw = json.dumps([str(part) for part in parts], sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def ensure_runtime_dirs() -> None:
    for folder in (UPLOAD_DIR, RUNS_DIR, TASK_CONTEXT_DIR, PREFLIGHT_DIR,
                   PIPELINE_JOBS_DIR, CLARIFICATION_DIR, PREFLIGHT_RECORD_DIR,
                   UPLOAD_REGISTRY_DIR):
        ensure_dir(folder)
