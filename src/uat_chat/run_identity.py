"""Immutable Run-ID resolution independent of a Windows folder name.

The Run ID is read from experiment_config.json for modern runs, and is NEVER
rewritten to match a renamed directory.  Duplicate identities are excluded from
history (except the oldest/primary folder) and reported without touching data.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

_LOCK = threading.RLock()
_SCAN_CACHE: dict[tuple[str, int], tuple[float, int, list["RunLocation"], list["DuplicateIdentity"]]] = {}
_SCAN_TTL_SECONDS = 30.0
_WINDOWS_RESERVED = re.compile(r"^(?:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


@dataclass(frozen=True)
class RunLocation:
    run_id: str
    folder: Path
    has_manifest: bool
    created_ns: int


@dataclass(frozen=True)
class DuplicateIdentity:
    run_id: str
    original_folder: Path
    duplicate_folder: Path


def safe_id(value: str) -> bool:
    return (isinstance(value, str) and bool(value) and len(value) <= 200
            and value not in ('.', '..')
            and not any(char in value for char in ('/', '\\', ':', '\x00')))


def _parse_folder(folder: Path, root: Path) -> RunLocation | None:
    if not folder.is_dir() or folder.is_symlink():
        return None
    try:
        folder = folder.resolve(strict=True)
        if folder.parent != root:
            return None
        manifest_path = folder / 'experiment_config.json'
        if manifest_path.is_symlink() or (folder / 'uat_chat').is_symlink():
            return None
        if manifest_path.is_file():
            manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
            if not isinstance(manifest, dict):
                return None
            stored_id = manifest.get('run_id')
            if not safe_id(stored_id):
                # Missing identity is not sufficient to authenticate a renamed
                # modern Run; retain manual-only compatibility for exact names.
                if stored_id not in (None, ''):
                    return None
                if (folder / 'uat_chat' / 'chat_history.db').exists():
                    return None
                stored_id = folder.name
            run_id = stored_id
        else:
            # Old runs without a manifest have no independent stable identifier.
            # Do not guess their identity from an arbitrary renamed folder.
            if (folder / 'uat_chat' / 'chat_history.db').exists():
                return None
            run_id = folder.name
        if not safe_id(run_id):
            return None
        stat = folder.stat()
        # Creation time is stable across Windows renames. On Unix, ctime is
        # modified by rename, so prefer birthtime when available, otherwise a
        # stable inode tie-breaker rather than a mutable modification time.
        created_key = (getattr(stat, 'st_birthtime_ns', None)
                       or (stat.st_ctime_ns if os.name == 'nt' else stat.st_ino))
        return RunLocation(run_id, folder, manifest_path.is_file(), created_key)
    except (OSError, ValueError, TypeError):
        return None


def scan_run_locations(runs_dir: Path) -> tuple[list[RunLocation], list[DuplicateIdentity]]:
    root = Path(runs_dir).resolve()
    if not root.is_dir():
        return [], []
    try:
        folder_mtime = root.stat().st_mtime_ns
    except OSError:
        return [], []
    cache_key = (str(root), folder_mtime)
    now = time.monotonic()
    with _LOCK:
        cached = _SCAN_CACHE.get(cache_key)
        if cached and now - cached[0] < _SCAN_TTL_SECONDS:
            return list(cached[2]), list(cached[3])
        possible = []
        try:
            children = list(root.iterdir())
        except OSError:
            return [], []
        for folder in children:
            location = _parse_folder(folder, root)
            if location:
                possible.append(location)
        # Windows preserves a folder's creation time when its name changes.
        # Deterministic tie-breaking prevents the duplicate from replacing an
        # earlier original in the history index.
        possible.sort(key=lambda x: (x.created_ns, x.folder.name.casefold()))
        selected: dict[str, RunLocation] = {}
        duplicates = []
        for item in possible:
            existing = selected.get(item.run_id)
            if existing is not None:
                duplicates.append(DuplicateIdentity(item.run_id, existing.folder, item.folder))
            else:
                selected[item.run_id] = item
        locations = list(selected.values())
        if len(_SCAN_CACHE) > 8:
            _SCAN_CACHE.clear()
        _SCAN_CACHE[cache_key] = (now, folder_mtime, locations, duplicates)
        return list(locations), list(duplicates)


def resolve_run_folder(runs_dir: Path, run_id: str) -> Path | None:
    if not safe_id(run_id):
        return None
    locations, _ = scan_run_locations(runs_dir)
    for location in locations:
        if location.run_id == run_id:
            return location.folder
    return None


def verified_folder_id(runs_dir: Path, run_dir: Path) -> str | None:
    """Return canonical identity ONLY for the accepted primary folder."""
    try:
        folder = Path(run_dir).resolve(strict=True)
    except (OSError, ValueError):
        return None
    locations, _ = scan_run_locations(runs_dir)
    return next((item.run_id for item in locations if item.folder == folder), None)


def _validate_new_folder_name(name: str) -> str:
    if not isinstance(name, str):
        raise ValueError('文件夹名称必须是文本。')
    # Do not silently trim a name: the UI must display the real NTFS name.
    if not name or len(name) > 120 or name != name.strip() or name.endswith('.'):
        raise ValueError('名称需为 1–120 字符，不能以空格或句点结尾。')
    if name in ('.', '..') or _WINDOWS_RESERVED.search(name):
        raise ValueError('此名称属于 Windows 系统保留名称。')
    if any(ord(c) < 32 or c in '<>:"/\\|?*' for c in name):
        raise ValueError('文件夹名称包含 Windows 不允许的字符。')
    return name


def rename_run_folder(runs_dir: Path, run_id: str, new_name: str) -> Path:
    """Rename only the primary folder, preserving its manifest Run ID and data.

    A duplicate copy is never made into a historical Run, and no other Run is
    overwritten.  All running-job checks belong to the calling UI.
    """
    name = _validate_new_folder_name(new_name)
    with _LOCK:
        src = resolve_run_folder(runs_dir, run_id)
        if src is None:
            raise ValueError('原始 Run ID 未找到或身份校验未通过。')
        if src.name == name:
            return src
        dest = src.parent / name
        for candidate in src.parent.iterdir():
            if candidate.name.casefold() == name.casefold() and candidate != src:
                raise ValueError('文件夹名称已存在，不能覆盖其他历史记录。')
        if dest.exists() or dest.is_symlink():
            raise ValueError('目标文件夹已存在，不能覆盖。')
        try:
            # A case-only rename on Windows may require a temporary hop.
            if src.name.casefold() == name.casefold() and os.name == 'nt':
                from uuid import uuid4
                intermediate = src.parent / ('.rename-' + uuid4().hex)
                os.rename(src, intermediate)
                try:
                    os.rename(intermediate, dest)
                except OSError:
                    os.rename(intermediate, src)
                    raise
            else:
                os.rename(src, dest)
        except OSError as exc:
            raise OSError('Windows 无法重命名该目录，请确认没有文件正在写入。') from exc
        # The original manifest is immutable, and no copied chat/Case data is
        # rewritten; saved workbench paths are rebased at read time.
        return dest
