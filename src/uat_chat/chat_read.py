"""Read-only access to a Run's chat memory.

Opening the history page must never create or modify a Run's database.  This
reader opens the existing sqlite file in read-only mode and tolerates missing
tables (older Runs).
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path


def _connect_readonly(path: Path):
    return sqlite3.connect("file:%s?mode=ro" % path.as_posix(), uri=True, timeout=3)


def _has_table(db, name: str) -> bool:
    row = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                     (name,)).fetchone()
    return bool(row)


def read_chat(run_dir, *, message_limit: int = 500, proposal_limit: int = 200,
              event_limit: int = 200) -> dict:
    folder = Path(run_dir)
    path = folder / "uat_chat" / "chat_history.db"
    empty = {"available": False, "messages": [], "proposals": [], "events": [],
             "intent_confirmation": None, "revisions": [], "scope": {},
             "path": "uat_chat/chat_history.db"}
    if not path.is_file() or path.is_symlink():
        return empty
    result = dict(empty)
    result["available"] = True
    try:
        db = _connect_readonly(path)
    except sqlite3.Error:
        return result
    try:
        if _has_table(db, "messages"):
            rows = db.execute(
                "SELECT role, content, created_at FROM messages ORDER BY id DESC LIMIT ?",
                (int(message_limit),)).fetchall()
            result["messages"] = [{"role": row[0], "content": row[1], "created_at": row[2]}
                                  for row in reversed(rows)]
        if _has_table(db, "proposals"):
            rows = db.execute(
                "SELECT id, request_id, question, action, target_case_id, case_json, "
                "before_json, status, saved_case_id, saved_row_json, created_at, updated_at, "
                "review_json FROM proposals ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (int(proposal_limit),)).fetchall()
            proposals = []
            for row in rows:
                proposals.append({
                    "id": row[0], "request_id": row[1], "question": row[2],
                    "action": row[3], "target_case_id": row[4] or "",
                    "case": json.loads(row[5]) if row[5] else {},
                    "before": json.loads(row[6]) if row[6] else None,
                    "status": row[7], "saved_case_id": row[8] or "",
                    "saved_row": json.loads(row[9]) if row[9] else None,
                    "created_at": row[10], "updated_at": row[11],
                    "_local_review": json.loads(row[12]) if len(row) > 12 and row[12] else None,
                })
            result["proposals"] = proposals
        if _has_table(db, "events"):
            rows = db.execute(
                "SELECT event_type, case_id, detail, created_at, proposal_id FROM events "
                "ORDER BY id DESC LIMIT ?", (int(event_limit),)).fetchall()
            result["events"] = [{"event_type": row[0], "case_id": row[1], "detail": row[2],
                                 "created_at": row[3], "proposal_id": row[4]}
                                for row in rows]
        if _has_table(db, "state"):
            row = db.execute("SELECT value FROM state WHERE key=?",
                             ("intent_confirmation",)).fetchone()
            if row and row[0]:
                try:
                    result["intent_confirmation"] = json.loads(row[0])
                except ValueError:
                    result["intent_confirmation"] = None
        if _has_table(db, "revisions"):
            rows = db.execute(
                "SELECT case_id, action, before_json, after_json, output_file, created_at "
                "FROM revisions ORDER BY id DESC LIMIT ?", (int(event_limit),)).fetchall()
            result["revisions"] = [{"case_id": row[0], "action": row[1],
                                    "before": json.loads(row[2]) if row[2] else None,
                                    "after": json.loads(row[3]) if row[3] else None,
                                    "output_file": row[4], "created_at": row[5]}
                                   for row in rows]
        if _has_table(db, "identity"):
            row = db.execute("SELECT value FROM identity WHERE key=?",
                             ("run_scope",)).fetchone()
            if row and row[0]:
                try:
                    result["scope"] = json.loads(row[0])
                except ValueError:
                    result["scope"] = {}
    except sqlite3.Error:
        pass
    finally:
        db.close()
    return result
