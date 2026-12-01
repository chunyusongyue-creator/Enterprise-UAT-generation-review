"""Display-only Run labels, keyed by the immutable Run ID.

The label lives at ``<Run>/uat_chat/run_display_name.json`` (the existing
Streamlit display-name file).  It is never a business key and never moves the
physical Run directory.
"""
from __future__ import annotations

from datetime import datetime

from . import paths

FILE_NAME = "run_display_name.json"


def _path(run_id: str):
    folder = paths.run_folder(run_id)
    if folder is None:
        raise ValueError("Run ID 校验失败：不能修改显示名称。")
    file = folder / "uat_chat" / FILE_NAME
    if file.is_symlink():
        raise ValueError("显示名称文件是符号链接，拒绝读写。")
    return file


def read(run_id: str) -> str:
    try:
        file = _path(run_id)
    except ValueError:
        return ""
    if not file.is_file():
        return ""
    data = paths.read_json(file, {})
    if not isinstance(data, dict) or str(data.get("run_id")) != str(run_id):
        return ""
    return str(data.get("display_name") or "")[:120]


def save(run_id: str, name: str) -> str:
    if not isinstance(name, str):
        raise ValueError("显示名称必须是文本。")
    label = " ".join(name.strip().split())
    if len(label) > 120:
        raise ValueError("显示名称最多 120 个字符。")
    file = _path(run_id)
    paths.atomic_write_json(file, {
        "schema": 1, "run_id": str(run_id), "display_name": label,
        "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "physical_folder_unchanged": True,
    })
    return label
