"""Persistent dialogue and pending drafts in each generation Run's own directory."""
from __future__ import annotations

import json
import os
import uuid
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _db(run_dir: Path) -> Path:
    run_dir = Path(run_dir).resolve()
    if not (run_dir / 'experiment_config.json').is_file():
        raise RuntimeError('当前 Run 缺少 experiment_config.json，无法创建对话记忆。')
    location = run_dir / 'uat_chat' / 'chat_history.db'
    location.parent.mkdir(parents=True, exist_ok=True)
    return location


@contextmanager
def _connect(run_dir: Path):
    connection = sqlite3.connect(str(_db(run_dir)), timeout=5)
    connection.execute('PRAGMA busy_timeout=5000')
    connection.execute('CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL CHECK(role IN (\'user\',\'assistant\',\'system\')), content TEXT NOT NULL, created_at TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS revisions (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, action TEXT NOT NULL, before_json TEXT, after_json TEXT NOT NULL, output_file TEXT NOT NULL, created_at TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS invocations (id INTEGER PRIMARY KEY AUTOINCREMENT, model TEXT NOT NULL, generator_version TEXT NOT NULL, user_message TEXT NOT NULL, result_json TEXT NOT NULL, created_at TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS identity (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, request_id TEXT NOT NULL, question TEXT NOT NULL, action TEXT NOT NULL, target_case_id TEXT, case_json TEXT NOT NULL, before_json TEXT, base_target_hash TEXT, status TEXT NOT NULL, saved_case_id TEXT, saved_row_json TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, review_json TEXT)')
    _proposal_cols = {row[1] for row in connection.execute('PRAGMA table_info(proposals)').fetchall()}
    if 'review_json' not in _proposal_cols:
        connection.execute('ALTER TABLE proposals ADD COLUMN review_json TEXT')
    connection.execute('CREATE TABLE IF NOT EXISTS review_executions (id TEXT PRIMARY KEY, run_id TEXT NOT NULL, proposal_id TEXT, action TEXT NOT NULL, target_case_id TEXT, requirement_id TEXT, draft_sha256 TEXT NOT NULL, workspace_base_version TEXT, python_status TEXT, python_validation_json TEXT, reviewer_executed INTEGER NOT NULL, reviewer_semantics_json TEXT, reviewer_issues_json TEXT, local_decision TEXT, created_at TEXT NOT NULL)')
    connection.execute('CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, proposal_id TEXT, event_type TEXT NOT NULL, case_id TEXT, detail TEXT, created_at TEXT NOT NULL)')
    _assert_scope(connection, Path(run_dir))
    connection.commit()
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _stamp():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def add_message(run_dir: Path, role: str, content: str):
    if role not in ('user', 'assistant', 'system'):
        raise ValueError('Invalid message role')
    with _connect(run_dir) as db:
        db.execute('INSERT INTO messages(role,content,created_at) VALUES(?,?,?)', (role, content, _stamp()))


def list_messages(run_dir: Path, limit: int | None = None) -> list[dict[str, Any]]:
    with _connect(run_dir) as db:
        if limit is None:
            records = db.execute('SELECT role,content,created_at FROM messages ORDER BY id').fetchall()
        else:
            records = db.execute('SELECT role,content,created_at FROM (SELECT id,role,content,created_at FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id', (limit,)).fetchall()
    return [dict(role=r[0], content=r[1], created_at=r[2]) for r in records]


def get_intent_confirmation(run_dir: Path) -> dict | None:
    """Load ONLY this Run's proposed ambiguous language interpretation."""
    with _connect(run_dir) as db:
        row = db.execute('SELECT value FROM state WHERE key=?',('intent_confirmation',)).fetchone()
    return json.loads(row[0]) if row else None


def set_intent_confirmation(run_dir: Path, value: dict | None):
    with _connect(run_dir) as db:
        if value is None:
            db.execute('DELETE FROM state WHERE key=?',('intent_confirmation',))
        else:
            db.execute('INSERT OR REPLACE INTO state(key,value,updated_at) VALUES(?,?,?)',
                ('intent_confirmation',json.dumps(value,ensure_ascii=False,default=str),_stamp()))


def get_pending(run_dir: Path) -> dict | None:
    with _connect(run_dir) as db:
        item = db.execute('SELECT value FROM state WHERE key=?', ('pending_draft',)).fetchone()
    return json.loads(item[0]) if item else None


def set_pending(run_dir: Path, pending: dict | None):
    with _connect(run_dir) as db:
        if pending is None:
            db.execute('DELETE FROM state WHERE key=?', ('pending_draft',))
        else:
            db.execute('INSERT OR REPLACE INTO state(key,value,updated_at) VALUES(?,?,?)', ('pending_draft', json.dumps(pending, ensure_ascii=False, default=str), _stamp()))


def record_revision(run_dir: Path, case_id: str, action: str, before: dict | None, after: dict, output_file: Path):
    with _connect(run_dir) as db:
        cursor = db.execute('INSERT INTO revisions(case_id,action,before_json,after_json,output_file,created_at) VALUES(?,?,?,?,?,?)', (case_id, action, json.dumps(before,ensure_ascii=False,default=str) if before is not None else None, json.dumps(after,ensure_ascii=False,default=str), str(output_file), _stamp()))
        return int(cursor.lastrowid)


def list_revisions(run_dir: Path, *, case_id: str = '', limit: int = 100) -> list[dict]:
    """Read-only, Run-local revision history for one Case (or all Cases)."""
    with _connect(run_dir) as db:
        if case_id:
            rows = db.execute(
                'SELECT id,case_id,action,before_json,after_json,output_file,created_at '
                'FROM revisions WHERE case_id=? ORDER BY id DESC LIMIT ?',
                (str(case_id).strip().upper(), int(limit))).fetchall()
        else:
            rows = db.execute(
                'SELECT id,case_id,action,before_json,after_json,output_file,created_at '
                'FROM revisions ORDER BY id DESC LIMIT ?', (int(limit),)).fetchall()
    return [dict(id=r[0], case_id=r[1], action=r[2],
                 before=json.loads(r[3]) if r[3] else None,
                 after=json.loads(r[4]) if r[4] else None,
                 output_file=r[5], created_at=r[6]) for r in rows]


def record_invocation(run_dir: Path, *, model: str, version: str, user_text: str, result: dict):
    """Keep an audit of exactly which selected model/prompt generated each chat reply."""
    with _connect(run_dir) as db:
        db.execute('INSERT INTO invocations(model,generator_version,user_message,result_json,created_at) VALUES(?,?,?,?,?)',
                   (model, version, user_text, json.dumps(result,ensure_ascii=False,default=str), _stamp()))


# ---- Run-locked identity. Do not use a global memory pool or rely on UI state. ----
def run_scope(run_dir: Path) -> dict:
    root = Path(run_dir).resolve()
    config = root / 'experiment_config.json'
    info = json.loads(config.read_text(encoding='utf-8-sig'))
    # A Windows folder may be renamed. The manifest's permanent run_id is
    # authoritative, but it MUST still match the canonical verified folder.
    from .run_identity import verified_folder_id
    fixed_id = str(info.get('run_id') or '').strip() if isinstance(info, dict) else ''
    if not fixed_id or verified_folder_id(root.parent, root) != fixed_id:
        raise RuntimeError('聊天已阻止：当前文件夹不是此 Run ID 的有效保留目录。')
    return {
        'run_id': fixed_id,
        'model': str(info.get('model') or 'legacy-unknown').strip().lower(),
        'version': str(info.get('generator_prompt_version') or '').strip().upper(),
        'prompt_sha256': str(info.get('generator_prompt_sha256') or '').strip().lower(),
        'demo': bool(info.get('demo_mode', False)),
    }


def _assert_scope(db, run_dir):
    scope = run_scope(run_dir)
    value = json.dumps(scope, sort_keys=True, ensure_ascii=False)
    existing = db.execute('SELECT value FROM identity WHERE key=?', ('run_scope',)).fetchone()
    if existing and existing[0] != value:
        raise RuntimeError('聊天记忆隔离检查失败：本目录已有不同模型、Prompt 或 Run 身份的数据；已禁止读取。')
    if not existing:
        # Existing databases may contain dialogue from older UI versions which
        # allowed changing the generator selector inside one Run. Refuse to
        # silently reassign such mixed conversations to a new model.
        calls = db.execute('SELECT DISTINCT model, generator_version FROM invocations').fetchall()
        if any(str(m).lower() != scope['model'] or str(v).upper() != scope['version'] for m, v in calls):
            raise RuntimeError('旧聊天记录包含与该 Run 原始模型/Prompt 不一致的调用；为防止记忆串用，本次拒绝加载。原数据库不会删除。')
        db.execute('INSERT INTO identity(key,value) VALUES(?,?)', ('run_scope', value))


def assert_requested_scope(run_dir: Path, model: str, version: str) -> dict:
    scope = run_scope(run_dir)
    if (scope['model'], scope['version']) != (str(model).strip().lower(), str(version).strip().upper()):
        raise RuntimeError(f"此 Run 锁定 {scope['model']} / {scope['version']}，禁止使用 {model} / {version} 或读取另一模型的会话。")
    return scope


def _proposal_from_row(row):
    return dict(id=row[0], request_id=row[1], question=row[2], action=row[3],
                target_case_id=row[4] or '', case=json.loads(row[5]),
                before=json.loads(row[6]) if row[6] else None,
                base_target_hash=row[7] or '', status=row[8],
                saved_case_id=row[9] or '', saved_row=json.loads(row[10]) if row[10] else None,
                created_at=row[11], updated_at=row[12],
                _local_review=json.loads(row[13]) if len(row) > 13 and row[13] else None)


_PROPOSAL_COLUMNS = 'id,request_id,question,action,target_case_id,case_json,before_json,base_target_hash,status,saved_case_id,saved_row_json,created_at,updated_at,review_json'


def create_proposal(run_dir, *, request_id, question, pending):
    proposal_id = uuid.uuid4().hex
    stamp = _stamp()
    before = pending.get('before')
    with _connect(run_dir) as db:
        db.execute('INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (proposal_id, str(request_id), str(question), pending['action'],
                    pending.get('target_case_id') or '', json.dumps(pending['case'], ensure_ascii=False),
                    json.dumps(before, ensure_ascii=False, default=str) if before is not None else None,
                    pending.get('base_target_hash') or '', 'draft', None, None, stamp, stamp,
                    json.dumps(pending.get('_local_review'), ensure_ascii=False, default=str)
                    if pending.get('_local_review') is not None else None))
        db.execute('INSERT INTO events(proposal_id,event_type,case_id,detail,created_at) VALUES(?,?,?,?,?)',
                   (proposal_id, 'draft_created', pending.get('target_case_id') or '', str(question), stamp))
    review = pending.get('_local_review') if isinstance(pending.get('_local_review'), dict) else {}
    if review.get('review_execution_id'):
        bind_review_execution(run_dir, review['review_execution_id'], proposal_id,
                              action=pending['action'], target_case_id=pending.get('target_case_id') or '',
                              requirement_id=(pending.get('case') or {}).get('requirement_id') or '',
                              draft_sha256=review.get('draft_sha256') or '')
    return proposal_id


def get_proposal(run_dir, proposal_id):
    with _connect(run_dir) as db:
        row = db.execute(f'SELECT {_PROPOSAL_COLUMNS} FROM proposals WHERE id=?', (str(proposal_id),)).fetchone()
    if not row:
        raise KeyError('该 Run 不存在这个草稿或历史版本。')
    return attach_review_trust(run_dir, _proposal_from_row(row))


def list_proposals(run_dir, limit=100):
    with _connect(run_dir) as db:
        records = db.execute(f'SELECT {_PROPOSAL_COLUMNS} FROM proposals ORDER BY created_at DESC, rowid DESC LIMIT ?', (int(limit),)).fetchall()
    return [attach_review_trust(run_dir, _proposal_from_row(x)) for x in records]


def record_review_execution(run_dir, *, review, action, target_case_id='', requirement_id=''):
    """Create a server-side review execution record for the exact current draft."""
    review = dict(review or {})
    execution_id = uuid.uuid4().hex
    scope = run_scope(run_dir)
    reviewer = review.get('reviewer') if isinstance(review.get('reviewer'), dict) else {}
    semantics = reviewer.get('case_semantics') if isinstance(reviewer.get('case_semantics'), list) else []
    target_sem = next((x for x in semantics if str(x.get('test_case_id') or '').upper() == str(target_case_id).upper()), None)
    reviewer_executed = bool(target_sem and str(review.get('decision') or '') not in ('LOCAL_REVIEW_TECHNICAL_FAILURE',))
    payload = dict(
        id=execution_id, run_id=scope['run_id'], proposal_id='', action=str(action),
        target_case_id=str(target_case_id or '').upper(),
        requirement_id=str(requirement_id or '').upper(),
        draft_sha256=str(review.get('draft_sha256') or ''),
        workspace_base_version=str((review.get('context') or {}).get('workspace_base_version') or ''),
        python_status=str(review.get('python_status') or ''),
        python_validation_json=json.dumps(review.get('validator'), ensure_ascii=False, default=str) if review.get('validator') is not None else None,
        reviewer_executed=1 if reviewer_executed else 0,
        reviewer_semantics_json=json.dumps(semantics, ensure_ascii=False, default=str),
        reviewer_issues_json=json.dumps(reviewer.get('issues') or [], ensure_ascii=False, default=str),
        local_decision=str(review.get('decision') or ''),
        created_at=_stamp())
    with _connect(run_dir) as db:
        db.execute('INSERT INTO review_executions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (payload['id'],payload['run_id'],payload['proposal_id'],payload['action'],
                    payload['target_case_id'],payload['requirement_id'],payload['draft_sha256'],
                    payload['workspace_base_version'],payload['python_status'],
                    payload['python_validation_json'],payload['reviewer_executed'],
                    payload['reviewer_semantics_json'],payload['reviewer_issues_json'],
                    payload['local_decision'],payload['created_at']))
    return execution_id


def get_review_execution(run_dir, execution_id):
    with _connect(run_dir) as db:
        row = db.execute('SELECT id,run_id,proposal_id,action,target_case_id,requirement_id,draft_sha256,workspace_base_version,python_status,python_validation_json,reviewer_executed,reviewer_semantics_json,reviewer_issues_json,local_decision,created_at FROM review_executions WHERE id=?', (str(execution_id),)).fetchone()
    if not row:
        return None
    return dict(id=row[0],run_id=row[1],proposal_id=row[2] or '',action=row[3],target_case_id=row[4] or '',requirement_id=row[5] or '',draft_sha256=row[6],workspace_base_version=row[7] or '',python_status=row[8] or '',python_validation_json=row[9],reviewer_executed=bool(row[10]),reviewer_semantics_json=row[11] or '[]',reviewer_issues_json=row[12] or '[]',local_decision=row[13] or '',created_at=row[14])


def bind_review_execution(run_dir, execution_id, proposal_id, *, action, target_case_id, requirement_id, draft_sha256):
    if not execution_id:
        raise RuntimeError('缺少可信审核执行记录。')
    with _connect(run_dir) as db:
        row = db.execute('SELECT proposal_id,run_id,action,target_case_id,requirement_id,draft_sha256,reviewer_executed,local_decision FROM review_executions WHERE id=?', (str(execution_id),)).fetchone()
        scope = run_scope(run_dir)
        if not row or row[1] != scope['run_id']:
            raise RuntimeError('审核记录不属于当前 Run。')
        if row[0]:
            raise RuntimeError('审核记录已经绑定到其他 Proposal。')
        if (row[2] != str(action) or (row[3] or '').upper() != str(target_case_id or '').upper()
                or (row[4] or '').upper() != str(requirement_id or '').upper()
                or row[5] != str(draft_sha256 or '')):
            raise RuntimeError('审核记录与 Proposal 身份或 Draft SHA 不匹配。')
        db.execute('UPDATE review_executions SET proposal_id=? WHERE id=?', (str(proposal_id), str(execution_id)))


def attach_review_trust(run_dir, proposal):
    review = proposal.get('_local_review') if isinstance(proposal, dict) else None
    if not isinstance(review, dict):
        proposal['_review_trusted'] = False
        proposal['_review_trust_error'] = '缺少审核记录'
        return proposal
    execution_id = str(review.get('review_execution_id') or '')
    execution = get_review_execution(run_dir, execution_id) if execution_id else None
    if not execution:
        proposal['_review_trusted'] = False
        proposal['_review_trust_error'] = '审核记录没有服务端执行记录'
        return proposal
    scope = run_scope(run_dir)
    checks = (
        execution['run_id'] == scope['run_id'],
        execution['proposal_id'] == str(proposal.get('id') or ''),
        execution['action'] == str(proposal.get('action') or ''),
        (execution['target_case_id'] or '').upper() == str(proposal.get('target_case_id') or '').upper(),
        execution['requirement_id'].upper() == str((proposal.get('case') or {}).get('requirement_id') or '').upper(),
        execution['draft_sha256'] == str(review.get('draft_sha256') or ''),
        execution['local_decision'] == str(review.get('decision') or ''),
        execution['python_status'] == str(review.get('python_status') or ''),
        execution['python_status'] in ('PYTHON_PASS', 'PYTHON_NEEDS_EVIDENCE'),
        execution['python_validation_json'] is not None,
        execution['python_validation_json'] == json.dumps((review.get('validator') if review else None), ensure_ascii=False, default=str),
        (not str(execution['local_decision']).startswith('LOCAL_REVIEW_TECHNICAL')),
        execution['reviewer_executed'] is True,
        execution['reviewer_semantics_json'] == json.dumps(
            ((review.get('reviewer') or {}).get('case_semantics') or []), ensure_ascii=False, default=str),
        execution['reviewer_issues_json'] == json.dumps(
            ((review.get('reviewer') or {}).get('issues') or []), ensure_ascii=False, default=str),
    )
    proposal['_review_trusted'] = all(checks)
    proposal['_review_trust_error'] = '' if all(checks) else '审核执行记录与当前 Run/Case/Draft/决策不一致'
    return proposal


def restore_proposal(run_dir, proposal_id):
    """Reactivate the SAME discarded proposal; never create a new Draft ID."""
    proposal_id = str(proposal_id)
    with _connect(run_dir) as db:
        row = db.execute('SELECT status FROM proposals WHERE id=?', (proposal_id,)).fetchone()
        if row is None:
            raise KeyError('该 Run 不存在这个草稿或历史版本。')
        status = str(row[0] or '')
        if status == 'draft':
            # Idempotent restore: no duplicate event, no new identity.
            pass
        elif status == 'discarded':
            db.execute('UPDATE proposals SET status=?, updated_at=? WHERE id=?',
                       ('draft', _stamp(), proposal_id))
            db.execute('INSERT INTO events(proposal_id,event_type,case_id,detail,created_at) '
                       'VALUES(?,?,?,?,?)',
                       (proposal_id, 'restored', '', '原 Draft ID 恢复', _stamp()))
        else:
            raise RuntimeError('只有已删除的草稿可以恢复；已保存/已撤回草稿请使用历史复用或撤回。')
    return get_proposal(run_dir, proposal_id)


def set_proposal_status(run_dir, proposal_id, *, expected, status, saved_case_id=None, saved_row=None):
    with _connect(run_dir) as db:
        old = db.execute('SELECT status FROM proposals WHERE id=?', (str(proposal_id),)).fetchone()
        if old is None or old[0] != expected:
            raise RuntimeError('草稿状态已改变，请刷新页面后重试。')
        db.execute('UPDATE proposals SET status=?, saved_case_id=COALESCE(?,saved_case_id), saved_row_json=COALESCE(?,saved_row_json), updated_at=? WHERE id=?',
                   (status, saved_case_id, json.dumps(saved_row,ensure_ascii=False,default=str) if saved_row is not None else None, _stamp(),str(proposal_id)))
        db.execute('INSERT INTO events(proposal_id,event_type,case_id,detail,created_at) VALUES(?,?,?,?,?)',
                   (str(proposal_id), status, saved_case_id or '', '', _stamp()))


def list_events(run_dir, limit=100):
    with _connect(run_dir) as db:
        rows = db.execute('SELECT event_type,case_id,detail,created_at,proposal_id FROM events ORDER BY id DESC LIMIT ?', (int(limit),)).fetchall()
    return [dict(event_type=r[0], case_id=r[1], detail=r[2], created_at=r[3], proposal_id=r[4]) for r in rows]


def record_event(run_dir, event_type, detail='', proposal_id=None, case_id=''):
    with _connect(run_dir) as db:
        db.execute('INSERT INTO events(proposal_id,event_type,case_id,detail,created_at) VALUES(?,?,?,?,?)',
                   (proposal_id, event_type, case_id, detail, _stamp()))


def save_case_workspace(run_dir, rows):
    # Persist the latest saved Case table, without generating any Excel file.
    root = Path(run_dir).resolve()
    scope = run_scope(root)
    doc = {'scope':scope, 'rows':rows, 'updated_at':_stamp()}
    path = root / 'uat_chat' / 'case_workspace.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps(doc,ensure_ascii=False,default=str),encoding='utf-8')
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def load_case_workspace(run_dir):
    root = Path(run_dir).resolve()
    path = root / 'uat_chat' / 'case_workspace.json'
    if not path.is_file():
        return None
    doc = json.loads(path.read_text(encoding='utf-8'))
    if doc.get('scope') != run_scope(root) or not isinstance(doc.get('rows'), list):
        raise RuntimeError('此 Run 的案例工作台身份不匹配，已禁止读取历史工作台。')
    return doc['rows']


def export_fingerprint(run_dir):
    with _connect(run_dir) as db:
        row = db.execute('SELECT value FROM state WHERE key=?', ('last_export_fingerprint',)).fetchone()
    return row[0] if row else None


def set_export_fingerprint(run_dir, fingerprint):
    with _connect(run_dir) as db:
        db.execute('INSERT OR REPLACE INTO state(key,value,updated_at) VALUES(?,?,?)',
                   ('last_export_fingerprint', str(fingerprint), _stamp()))


def migrate_legacy_pending(run_dir):
    """Keep an old single-draft assistant's unsaved work when upgrading UI.

    The migration is idempotent because state deletion happens after the new
    proposal is safely committed. It does not cross any Run/model boundary.
    """
    from .actions import pending_for_persistent_proposal
    pending = get_pending(run_dir)
    if not isinstance(pending, dict) or pending.get('action') not in ('add','edit'):
        return None
    if not isinstance(pending.get('case'),dict):
        return None
    repaired = pending_for_persistent_proposal(pending)
    pid = create_proposal(run_dir, request_id=uuid.uuid4().hex,
                          question='旧版助手未确认草稿（自动迁移）',pending=repaired)
    set_pending(run_dir,None)
    return pid
