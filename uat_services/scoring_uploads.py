"""Scoring file uploads for the independent comparison UI.

Only opaque upload tokens are accepted from the browser.  The existing
``ModelEvaluationEngine`` performs every calculation; this module stores files
and prepares in-memory handles, adding no scoring rule.
"""
from __future__ import annotations

import hashlib
import io
import re
import time
from datetime import datetime
from pathlib import Path

from . import paths

UPLOAD_ROOT = paths.OUTPUT_DIR / "_scoring_uploads"
MAX_BYTES = 30 * 1024 * 1024
KINDS = {
    "evaluation_results": (".json",),
    "uat": (".xlsx", ".json"),
    "usage": (".jsonl",),
    "timing": (".jsonl",),
    "plan": (".json",),
    "requirements": (".json",),
    "evaluation_metadata": (".json",),
}
TTL_SECONDS = 24 * 3600


class ScoringUploadError(RuntimeError):
    code = "SCORING_UPLOAD_ERROR"


def _safe(name: str) -> str:
    base = Path(str(name or "upload")).name
    base = re.sub(r"[^A-Za-z0-9_.\-\u4e00-\u9fff]", "_", base)[:160]
    return base or "upload"


def _cleanup_old() -> None:
    if not UPLOAD_ROOT.is_dir():
        return
    cutoff = time.time() - TTL_SECONDS
    for folder in UPLOAD_ROOT.iterdir():
        try:
            if folder.is_dir() and folder.stat().st_mtime < cutoff:
                for item in folder.iterdir():
                    item.unlink(missing_ok=True)
                folder.rmdir()
        except OSError:
            continue


def save_upload(filename: str, content: bytes, *, kind: str) -> dict:
    if kind not in KINDS:
        raise ScoringUploadError("未知的评分文件类型。")
    if not content:
        raise ScoringUploadError("上传文件为空。")
    if len(content) > MAX_BYTES:
        raise ScoringUploadError("评分文件超过 30MB 限制。")
    safe = _safe(filename)
    if not safe.lower().endswith(KINDS[kind]):
        raise ScoringUploadError("文件类型不匹配：%s 需要 %s" % (kind, KINDS[kind]))
    _cleanup_old()
    digest = hashlib.sha256(content).hexdigest()
    token = digest[:16]
    folder = paths.ensure_dir(UPLOAD_ROOT / token)
    target = folder / (kind + "__" + safe)
    paths.atomic_write_bytes(target, content)
    record = {
        "upload_id": token, "kind": kind, "name": safe, "size": len(content),
        "sha256": digest, "path": str(target),
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    paths.atomic_write_json(folder / (kind + ".json"), record)
    return record


def resolve(upload_id: str, kind: str) -> Path:
    token = str(upload_id or "").strip()
    if not re.fullmatch(r"[0-9a-f]{16}", token):
        raise ScoringUploadError("评分上传 ID 无效。")
    if kind not in KINDS:
        raise ScoringUploadError("未知的评分文件类型。")
    record = paths.read_json(UPLOAD_ROOT / token / (kind + ".json"), {})
    if not isinstance(record, dict) or record.get("upload_id") != token:
        raise ScoringUploadError("评分上传记录不存在，请重新上传。")
    path = Path(str(record.get("path") or ""))
    if not paths.is_within(path, UPLOAD_ROOT) or not path.is_file():
        raise ScoringUploadError("评分文件已不可用，请重新上传。")
    return path


def handle(upload_id: str, kind: str) -> io.BytesIO:
    path = resolve(upload_id, kind)
    if path.stat().st_size > MAX_BYTES:
        raise ScoringUploadError("评分文件过大。")
    return io.BytesIO(path.read_bytes())
