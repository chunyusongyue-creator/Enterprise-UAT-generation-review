"""Immutable per-Run original-generation summary and full pipeline log.

The archive is independent of chat memory and review edits. Original Final Excel
must exist in the SAME Run. Legacy Runs with no archive stay read-only for logs:
existing log files may be inspected but are NEVER recreated from AI guesses.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone
from uuid import uuid4
from .archive import _final_excel

_ARCHIVE_DIR = "generation_history"
_MANIFEST = "completion_summary.json"
_LOG = "pipeline.log"


def _run_from_summary(project_root: Path, summary: dict) -> Path | None:
    root = Path(project_root).resolve()
    runs = (root / "data" / "output" / "runs").resolve()
    if not isinstance(summary, dict) or summary.get("pipeline_completed") is not True:
        return None
    original = str(summary.get("run_output_dir") or "").strip()
    if not original:
        return None
    folder = Path(original)
    folder = (folder if folder.is_absolute() else root / folder).resolve()
    if folder.parent != runs or folder.is_symlink() or not folder.is_dir():
        return None
    final = _final_excel(folder)
    if final is None or not final.is_file() or final.is_symlink():
        return None
    claimed_final = str(summary.get("final_excel_file") or "").strip()
    if not claimed_final:
        return None
    claimed = Path(claimed_final)
    claimed = (claimed if claimed.is_absolute() else root / claimed).resolve()
    if claimed != final.resolve():
        return None
    run_id = str(summary.get("run_id") or "").strip()
    if run_id and run_id != folder.name:
        return None
    return folder


def _atomic_write(path: Path, content: bytes) -> None:
    tmp = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        tmp.write_bytes(content)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def capture_original_generation(project_root: Path, summary: dict, logs) -> bool:
    """Capture ONCE after successful generation, before UI starts editing.

    Does not overwrite either original Final workbook or an existing archive.
    Existing history selections/reconstructed summaries are never snapshotted.
    """
    if not isinstance(summary, dict) or (summary.get("_uat_history_selection") or
                                          summary.get("_uat_history_reconstructed")):
        return False
    folder = _run_from_summary(project_root, summary)
    if folder is None:
        return False
    archive = folder / _ARCHIVE_DIR
    if archive.is_symlink():
        return False
    archive.mkdir(exist_ok=True)
    manifest_path = archive / _MANIFEST
    log_path = archive / _LOG
    if manifest_path.exists() or log_path.exists():
        return False
    if not isinstance(logs, (list, tuple)):
        logs = []
    log_lines = [str(line).rstrip("\r\n") for line in logs]
    log_bytes = ("\n".join(log_lines) + ("\n" if log_lines else "")).encode("utf-8")
    # A limit is deliberately not imposed: this is the ORIGINAL full output.
    report = dict(summary)
    report.setdefault("run_id", folder.name)
    manifest = {
        "schema": 1,
        "run_id": folder.name,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "source": "original_generation",
        "summary": report,
        "pipeline_log_lines": len(log_lines),
        "pipeline_log_sha256": hashlib.sha256(log_bytes).hexdigest(),
    }
    _atomic_write(log_path, log_bytes)
    try:
        _atomic_write(manifest_path, json.dumps(
            manifest, ensure_ascii=False, indent=2, default=str
        ).encode("utf-8"))
    except BaseException:
        log_path.unlink(missing_ok=True)
        raise
    return True


def _safe_run(project_root: Path, run_path: Path) -> Path | None:
    root = Path(project_root).resolve()
    runs = (root / "data" / "output" / "runs").resolve()
    candidate = Path(run_path)
    if candidate.is_symlink():
        return None
    candidate = candidate.resolve()
    if candidate.parent != runs or not candidate.is_dir():
        return None
    final = _final_excel(candidate)
    if final is None or final.is_symlink() or not final.is_file():
        return None
    return candidate


def read_original_generation(project_root: Path, run_path: Path) -> dict | None:
    """Load original summary AND full log, never an edited workspace summary."""
    folder = _safe_run(project_root, run_path)
    if folder is None:
        return None
    archive = folder / _ARCHIVE_DIR
    if archive.is_symlink():
        return None
    manifest_path = archive / _MANIFEST
    log_path = archive / _LOG
    if manifest_path.is_symlink() or log_path.is_symlink():
        return None
    try:
        obj = json.loads(manifest_path.read_text(encoding="utf-8"))
        if obj.get("schema") != 1 or obj.get("run_id") != folder.name:
            return None
        summary = obj.get("summary")
        if not isinstance(summary, dict) or _run_from_summary(project_root, summary) != folder:
            return None
        log_bytes = log_path.read_bytes()
        if hashlib.sha256(log_bytes).hexdigest() != obj.get("pipeline_log_sha256"):
            return None
        return {"summary": summary, "log_lines": log_bytes.decode("utf-8").splitlines(),
                "source": "original_snapshot", "log_file": log_path, "full_log": True}
    except (OSError, ValueError, TypeError, UnicodeError):
        return None


_LEGACY_LOG_NAMES = (
    "pipeline.log", "generation.log", "run.log", "execution.log",
    "ai_main.log", "pipeline_stdout.log", "generation_output.txt",
    "logs/pipeline.log", "logs/generation.log", "logs/ai_main.log",
)


def read_legacy_generation_log(project_root: Path, run_path: Path) -> dict | None:
    """Best-effort ORIGINAL log discovery; no chat, other Run or global pools."""
    folder = _safe_run(project_root, run_path)
    if folder is None:
        return None
    for name in _LEGACY_LOG_NAMES:
        file = folder / name
        try:
            if file.is_symlink() or not file.is_file():
                continue
            size = file.stat().st_size
            if not (0 < size <= 32 * 1024 * 1024) or not file.resolve().is_relative_to(folder):
                continue
            return {"log_lines": file.read_text(encoding="utf-8-sig", errors="replace").splitlines(),
                    "source": "legacy_local_log", "log_file": file, "full_log": True}
        except (OSError, ValueError):
            continue
    return None
