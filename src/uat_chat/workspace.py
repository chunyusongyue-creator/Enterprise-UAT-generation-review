"""Run-isolated, durable Streamlit workbench snapshots.

chat_history.db is always kept under its Run. The root-wide pointer stores only
one Run ID, never conversations, Test Case contents, requirements or prompts.
"""
from __future__ import annotations

import json
import os
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping
from .archive import _final_excel
import zipfile

_MUTEX = threading.RLock()
_SCHEMA = 1
_FIELDS = (
    "demo_mode", "last_run_summary", "last_run_logs", "last_run_status",
    "last_failed_run_id", "last_failed_input_path", "last_failed_enhanced_path",
    "last_uat_rows", "last_uat_headers", "review_uat_rows",
    "review_editor_version", "last_saved_review_version", "confirmed_excel_path",
    "review_requirement_ids", "last_regenerated_case_id",
    "show_manual_case_form", "show_regeneration_panel",
    "last_review_status_reset_case_id", "ui_language", "ui_compact_demo",
    "uat_generation_model", "uat_llm_backend", "generator_prompt_version_selector",
    "_uat_review_initialized",
)


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _paths(project_root: Path):
    root = Path(project_root).resolve()
    runs = root / "data" / "output" / "runs"
    pointer = root / "data" / "output" / "active_workspace.json"
    return root, runs, pointer


def is_legacy_manual_run(run_path: Path) -> bool:
    """Only manifest-less/pre-chat archives are restricted to manual mode.

    A genuine modern Run whose Windows folder was renamed is NOT legacy:
    its manifest Run ID stays authoritative regardless of the folder name.
    """
    folder = Path(run_path)
    manifest_file = folder / 'experiment_config.json'
    if not manifest_file.is_file():
        return not (folder / 'uat_chat' / 'chat_history.db').is_file()
    try:
        manifest = json.loads(manifest_file.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, TypeError):
        return False
    if not isinstance(manifest, dict):
        return False
    if str(manifest.get('run_id') or '').strip():
        return False
    return not ((folder / 'uat_chat' / 'chat_history.db').is_file()
                or (folder / 'uat_chat' / 'case_workspace.json').is_file())


# Run IDs are immutable; folder names are physical locations, never identity.
from .run_identity import (resolve_run_folder, verified_folder_id,
                           rename_run_folder as _rename_run_folder,
                           scan_run_locations)

_DISPLAY_NAME_FILE = 'run_display_name.json'


def _safe_run_folder(runs: Path, run_id: str) -> Path | None:
    return resolve_run_folder(runs, run_id)


def _display_file(runs: Path, run_id: str) -> Path | None:
    folder = _safe_run_folder(runs, run_id)
    return (folder / 'uat_chat' / _DISPLAY_NAME_FILE) if folder is not None else None


def read_run_display_name(project_root: Path, run_id: str) -> str:
    """Legacy UI label only; folder name is used for actual Windows renaming."""
    _, runs, _ = _paths(project_root)
    filename = _display_file(runs, run_id)
    if filename is None or filename.is_symlink() or not filename.is_file():
        return ''
    try:
        data = json.loads(filename.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return ''
    if not isinstance(data, dict) or data.get('run_id') != run_id:
        return ''
    return str(data.get('display_name') or '')[:120]


def save_run_display_name(project_root: Path, run_id: str, name: str) -> str:
    """Retained for old callers: edits label only, not a Windows folder."""
    _, runs, _ = _paths(project_root)
    filename = _display_file(runs, run_id)
    if filename is None or filename.is_symlink():
        raise ValueError('Run ID 校验失败：不能修改显示名称。')
    if not isinstance(name, str):
        raise ValueError('显示名称必须是文本。')
    label = ' '.join(name.strip().split())
    if len(label) > 120:
        raise ValueError('显示名称最多 120 个字符。')
    with _MUTEX:
        _atomic_json(filename, {'schema': 1, 'run_id': run_id,
                                'display_name': label, 'updated_at': _stamp()})
    return label


def rename_history_run_folder(project_root: Path, run_id: str, new_name: str) -> Path:
    """Rename the real Windows folder; keep experiment_config Run ID intact."""
    _, runs, _ = _paths(project_root)
    return _rename_run_folder(runs, run_id, new_name)


def repair_renamed_run_folders(project_root: Path) -> list[tuple[str, str]]:
    """Compatibility no-op. NEVER rename a folder back against user's wishes."""
    return []


def _expected_demo(run_path: Path) -> bool:
    manifest_file = run_path / 'experiment_config.json'
    if manifest_file.is_file():
        data = json.loads(manifest_file.read_text(encoding='utf-8-sig'))
        if isinstance(data, dict):
            return bool(data.get('demo_mode'))
    return run_path.name.lower().startswith('demo_')


def _valid_dir(runs: Path, run_id: str) -> Path | None:
    candidate = resolve_run_folder(runs, run_id)
    if candidate is None:
        return None
    try:
        final = _final_excel(candidate)
        if (final is None or final.is_symlink() or final.stat().st_size == 0
                or (is_legacy_manual_run(candidate) and not zipfile.is_zipfile(final))):
            return None
    except (OSError, ValueError):
        return None
    return candidate


def _check_old_path(root: Path, runs: Path, value: str, current: Path, *, is_file=False) -> bool:
    """Accept old paths only when gone; never attach an existing other Run."""
    if not value:
        return True
    old = Path(value)
    if not old.is_absolute():
        old = root / old
    try:
        old = old.resolve()
        if (old.parent if not is_file else old.parent.parent) != runs.resolve():
            return False
        target = current if not is_file else _final_excel(current)
        if target is None:
            return False
        if old == target.resolve():
            return True
        if not old.exists() and not old.is_symlink():
            return True  # A genuinely renamed old path: rebase to current.
        if old.is_symlink():
            return False
        # When the Windows user copies the old folder back to its previous
        # name, that path exists but is an EXCLUDED duplicate.  It must not
        # prevent the genuine primary Run from restoring its own workbench.
        from .run_identity import verified_folder_id
        old_folder = old.parent if is_file else old
        meta = old_folder / 'experiment_config.json'
        try:
            stored = json.loads(meta.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, TypeError):
            return False
        expected_id = verified_folder_id(runs, current)
        return (isinstance(stored, dict) and stored.get('run_id') == expected_id
                and verified_folder_id(runs, old_folder) is None)
    except (OSError, ValueError):
        return False


def _run_from_summary(root: Path, runs: Path, summary: Any) -> Path | None:
    if not isinstance(summary, dict) or summary.get('pipeline_completed') is not True:
        return None
    run_id = str(summary.get('run_id') or '').strip()
    folder = _valid_dir(runs, run_id)
    if folder is None:
        return None
    if not _check_old_path(root, runs, str(summary.get('run_output_dir') or ''), folder):
        return None
    final_path = str(summary.get('final_excel_file') or '')
    if not final_path or not _check_old_path(root, runs, final_path, folder, is_file=True):
        return None
    return folder


def _rebase_summary(root: Path, folder: Path, summary: dict) -> dict:
    """Repair only cached locations, without changing any source Run identity."""
    result = dict(summary)
    run_id = verified_folder_id(root / 'data' / 'output' / 'runs', folder)
    if run_id is None:
        raise ValueError('Run ID 冲突或目录身份无效。')
    final = _final_excel(folder)
    if final is None:
        raise ValueError('原始 Final Excel 不存在。')
    result['run_id'] = run_id
    result['run_output_dir'] = str(folder.relative_to(root))
    result['final_excel_file'] = str(final.relative_to(root))
    initial = folder / 'UAT_Initial.xlsx'
    if initial.is_file():
        result['initial_excel_file'] = str(initial.relative_to(root))
    return result


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, default=str,
                                   separators=(',', ':')), encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def clear_active_workspace(project_root: Path) -> None:
    _, _, pointer = _paths(project_root)
    with _MUTEX:
        pointer.unlink(missing_ok=True)



def _rebase_confirmed_excel(root: Path, folder: Path, value: Any) -> Any:
    """Rebase a previously saved review export only if this Run owns the file."""
    if not isinstance(value, str) or not value:
        return value
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        if candidate.resolve().parent == folder.resolve():
            return value
        dest = folder / candidate.name
        if (dest.is_file() and not dest.is_symlink()
                and 'confirmed' in dest.name.casefold()):
            return str(dest.relative_to(root))
    except (OSError, ValueError):
        pass
    return value

def _restore_saved_values(root: Path, runs: Path, folder: Path, data: dict) -> dict | None:
    if not isinstance(data, dict):
        return None
    summary = data.get('last_run_summary')
    if _run_from_summary(root, runs, summary) != folder:
        return None
    expected_demo = _expected_demo(folder)
    if expected_demo != bool(data.get('demo_mode')):
        return None
    result = {k: data[k] for k in _FIELDS if k in data}
    result['last_run_summary'] = _rebase_summary(root, folder, summary)
    if 'confirmed_excel_path' in result:
        result['confirmed_excel_path'] = _rebase_confirmed_excel(
            root, folder, result['confirmed_excel_path'])
    return result


def save_workspace(project_root: Path, state: Mapping[str, Any]) -> Path | None:
    root, runs, pointer = _paths(project_root)
    if state.get('_uat_workspace_suspended'):
        return None
    folder = _run_from_summary(root, runs, state.get('last_run_summary'))
    if folder is None or _expected_demo(folder) != bool(state.get('demo_mode')):
        return None
    run_id = verified_folder_id(runs, folder)
    if run_id is None:
        return None
    values = {k: state[k] for k in _FIELDS if k in state}
    values['last_run_summary'] = _rebase_summary(root, folder, values['last_run_summary'])
    values['_uat_review_initialized'] = bool(state.get('_uat_review_initialized', True))
    snapshot = {'schema': _SCHEMA, 'run_id': run_id,
                'updated_at': _stamp(), 'state': values}
    snapshot_file = folder / 'uat_chat' / 'workspace_state.json'
    with _MUTEX:
        serialized = json.dumps(values, ensure_ascii=False, sort_keys=True, default=str)
        if state.get('_uat_workspace_last_written') != (run_id, serialized):
            _atomic_json(snapshot_file, snapshot)
            try:
                state['_uat_workspace_last_written'] = (run_id, serialized)
            except (TypeError, AttributeError):
                pass
        _atomic_json(pointer, {'schema': _SCHEMA, 'active_run_id': run_id,
                               'updated_at': _stamp()})
    return snapshot_file


def restore_active_workspace(project_root: Path, state: Any) -> bool:
    if state.get('_uat_workspace_checked'):
        return False
    state['_uat_workspace_checked'] = True
    root, runs, pointer = _paths(project_root)
    try:
        info = json.loads(pointer.read_text(encoding='utf-8'))
        if not isinstance(info, dict) or info.get('schema') != _SCHEMA:
            return False
        run_id = info.get('active_run_id')
        folder = _valid_dir(runs, run_id)
        if folder is None:
            return False
        snapshot = json.loads((folder / 'uat_chat' / 'workspace_state.json').read_text(encoding='utf-8'))
        if not isinstance(snapshot, dict) or snapshot.get('schema') != _SCHEMA or snapshot.get('run_id') != run_id:
            return False
        values = _restore_saved_values(root, runs, folder, snapshot.get('state'))
        if values is None:
            return False
        state.update(values)
        state['demo_mode'] = _expected_demo(folder)
        state['_uat_review_initialized'] = True
        state['_uat_workspace_restored'] = run_id
        return True
    except (OSError, ValueError, TypeError, AttributeError):
        return False


def read_run_workspace(project_root: Path, run_id: str) -> dict | None:
    root, runs, _ = _paths(project_root)
    folder = _valid_dir(runs, run_id)
    if folder is None:
        return None
    try:
        snapshot = json.loads((folder / 'uat_chat' / 'workspace_state.json').read_text(encoding='utf-8'))
        if (not isinstance(snapshot, dict) or snapshot.get('schema') != _SCHEMA
                or snapshot.get('run_id') != run_id):
            return None
        return _restore_saved_values(root, runs, folder, snapshot.get('state'))
    except (OSError, ValueError, TypeError, AttributeError):
        return None


def refresh_workbench_paths(project_root: Path, state: Any) -> bool:
    """Rebase an already open browser workbench after a Windows rename.

    This never changes rows, chat, prompts, widget keys or the fixed Run ID.
    """
    root, runs, _ = _paths(project_root)
    current = state.get('last_run_summary')
    folder = _run_from_summary(root, runs, current)
    if folder is None:
        return False
    rebased = _rebase_summary(root, folder, current)
    changed = False
    if rebased != current:
        state['last_run_summary'] = rebased
        changed = True
    confirmed = state.get('confirmed_excel_path')
    updated = _rebase_confirmed_excel(root, folder, confirmed)
    if updated != confirmed:
        state['confirmed_excel_path'] = updated
        changed = True
    return changed
