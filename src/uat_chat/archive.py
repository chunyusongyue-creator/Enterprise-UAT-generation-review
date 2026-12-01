"""Read-only discovery of successful UAT Runs with rename-safe identities.

Modern Run IDs are taken from each Run's immutable experiment_config.json,
not from the physical folder name. Later copies with duplicate IDs are never
made into a new history entry. A duplicate warning is available for the UI.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import zipfile

from .run_identity import scan_run_locations, DuplicateIdentity


@dataclass(frozen=True)
class GeneratedRun:
    run_id: str
    run_dir: Path
    final_excel: Path | None
    generated_at: datetime
    has_manifest: bool
    has_chat_history: bool
    has_final_excel: bool = True


_TIMESTAMP = re.compile(r"(?<!\d)(20\d{6})_(\d{6})(?!\d)")


def _run_timestamp(run_name: str, excel_file: Path) -> datetime:
    match = _TIMESTAMP.search(run_name)
    if match:
        try:
            return datetime.strptime('_'.join(match.groups()), '%Y%m%d_%H%M%S')
        except ValueError:
            pass
    return datetime.fromtimestamp(excel_file.stat().st_mtime)


def _final_excel(run_dir: Path) -> Path | None:
    """Prefer original Final, never silently replace it with AI-edited file."""
    for file in run_dir.iterdir():
        if (file.is_file() and not file.is_symlink()
                and file.name.casefold() == 'uat_final.xlsx'):
            return file
    alternatives = [p for p in run_dir.iterdir()
                    if p.is_file() and not p.is_symlink() and p.suffix.casefold() == '.xlsx'
                    and ('uat_final' in p.stem.casefold() or 'final_uat' in p.stem.casefold())
                    and 'regenerated' not in p.stem.casefold()
                    and 'initial' not in p.stem.casefold()]
    return sorted(alternatives, key=lambda p: p.name)[0] if alternatives else None


def list_duplicate_run_ids(runs_dir: Path) -> list[DuplicateIdentity]:
    """For warning display only; never writes or deletes any Run."""
    _, duplicates = scan_run_locations(runs_dir)
    return duplicates


def list_recent_successful_runs(runs_dir: Path, limit: int = 20) -> list[GeneratedRun]:
    """Return latest verified success history, skipping repeated Run identities."""
    root = Path(runs_dir).resolve()
    if not root.is_dir():
        return []
    accepted, _ = scan_run_locations(root)
    found: list[GeneratedRun] = []
    for item in accepted:
        try:
            excel = _final_excel(item.folder)
            if excel is None or excel.stat().st_size == 0 or not zipfile.is_zipfile(excel):
                continue
            found.append(GeneratedRun(
                run_id=item.run_id,
                run_dir=item.folder,
                final_excel=excel,
                generated_at=_run_timestamp(item.run_id, excel),
                has_manifest=item.has_manifest,
                has_chat_history=(item.folder / 'uat_chat' / 'chat_history.db').is_file(),
            ))
        except (OSError, ValueError, zipfile.BadZipFile):
            continue
    found.sort(key=lambda r: (r.generated_at, r.run_id), reverse=True)
    return found[:max(0, int(limit))]

def list_all_runs(runs_dir: Path, limit: int = 40) -> list[GeneratedRun]:
    """Every identity-verified Run, including failed ones without a Final Excel.

    Read-only and offline: no model call, no file creation, no workspace load.
    A failed Run is kept so the reviewer can still open its logs and the error
    that the generator recorded.
    """
    root = Path(runs_dir).resolve()
    if not root.is_dir():
        return []
    accepted, _ = scan_run_locations(root)
    found: list[GeneratedRun] = []
    for item in accepted:
        excel: Path | None = None
        usable = False
        try:
            candidate = _final_excel(item.folder)
            if (candidate is not None and candidate.stat().st_size > 0
                    and zipfile.is_zipfile(candidate)):
                excel, usable = candidate, True
        except (OSError, ValueError, zipfile.BadZipFile):
            excel, usable = None, False
        try:
            generated_at = _run_timestamp(item.run_id, excel if usable else item.folder)
        except (OSError, ValueError):
            continue
        found.append(GeneratedRun(
            run_id=item.run_id,
            run_dir=item.folder,
            final_excel=excel if usable else None,
            generated_at=generated_at,
            has_manifest=item.has_manifest,
            has_chat_history=(item.folder / 'uat_chat' / 'chat_history.db').is_file(),
            has_final_excel=usable,
        ))
    found.sort(key=lambda r: (r.generated_at, r.run_id), reverse=True)
    return found[:max(0, int(limit))]
