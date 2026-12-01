"""Deterministic validation and safe draft application; never silently edit source Final."""
from __future__ import annotations
import hashlib
import json
import re
from typing import Any


def row_fingerprint(rows):
    stable = [{str(k): v for k,v in row.items() if k not in ('_选择', '_selected', '选择')} for row in rows]
    return hashlib.sha256(json.dumps(stable, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8')).hexdigest()


def row_identifier(row, columns):
    return str(row.get(columns['case_id'], '')).strip()


def case_index(rows, columns, case_id):
    hits = [i for i,r in enumerate(rows) if row_identifier(r,columns)==case_id]
    if len(hits) != 1:
        raise ValueError(f'目标 Test Case 不存在或不唯一：{case_id}')
    return hits[0]


def _required_case(data):
    required = ('requirement_id','scenario','preconditions','test_data','test_steps','expected_result','test_type','priority')
    if not isinstance(data, dict) or any(k not in data for k in required):
        raise ValueError('AI 未返回完整结构化 Case 草稿，未执行修改。')
    for k in ('scenario','expected_result','requirement_id'):
        if not isinstance(data[k],str) or not data[k].strip():
            raise ValueError(f'Case 缺少有效 {k}')
    if (not isinstance(data['test_steps'], list) or not data['test_steps']
        or not all(isinstance(x,str) and x.strip() for x in data['test_steps'])):
        raise ValueError('AI 未提供可执行的 Test Steps。')
    if not isinstance(data['preconditions'], list):
        raise ValueError('Preconditions 必须为列表。')
    if not isinstance(data['test_data'], str):
        raise ValueError('Test Data 必须为字符串。')
    return data


def make_pending(result, rows, columns, valid_requirement_ids):
    action = str(result.get('action', 'reply')).strip().lower()
    if action == 'reply':
        return None
    if action == 'delete':
        target = str(result.get('target_case_id') or '').strip()
        index = case_index(rows, columns, target)
        # The full original row and position are kept, but no change happens
        # until a human clicks Save on the deletion proposal.
        original = dict(rows[index])
        return {'action':'delete', 'target_case_id':target,
                'case':{'_deletion_index':index}, 'before':original,
                'base_fingerprint':row_fingerprint(rows)}
    if action not in ('edit','add'):
        raise ValueError('不支持的聊天操作')
    case = _required_case(result.get('case'))
    rid = case['requirement_id'].strip().upper()
    case = dict(case)
    case['requirement_id'] = rid
    if rid not in {str(x).strip().upper() for x in valid_requirement_ids}:
        raise ValueError(f'AI 草稿引用了当前 Run 不存在的需求：{rid}')
    target = str(result.get('target_case_id') or '').strip()
    before = None
    if action == 'edit':
        index = case_index(rows, columns, target)
        before = dict(rows[index])
        original_rid = str(before.get(columns['requirement_id']) or '').strip().upper()
        if rid != original_rid:
            raise ValueError('AI 尝试改变已有 Case 的 Requirement ID，已拒绝。')
    add_target = str(result.get('new_case_id') or '').strip() if action == 'add' else ''
    pending = {'action':action, 'target_case_id':target if action == 'edit' else add_target,
               'case':case,'before':before,'base_fingerprint':row_fingerprint(rows)}
    if isinstance(result.get('_local_review'), dict):
        pending['_local_review'] = dict(result['_local_review'])
    return pending


def apply_pending(pending, rows, columns, next_case_id):
    if row_fingerprint(rows) != pending.get('base_fingerprint'):
        raise RuntimeError('审核表内容已变化，草稿可能过期。请重新生成草稿后确认。')
    case = pending['case']
    if pending['action'] == 'delete':
        index = case_index(rows, columns, pending['target_case_id'])
        updated = [dict(r) for r in rows]
        removed = updated.pop(index)
        return updated, pending['target_case_id'], removed
    if pending['action'] == 'edit':
        index = case_index(rows, columns, pending['target_case_id'])
        row = dict(rows[index])
        case_id = pending['target_case_id']
    else:
        index = None
        row = {key: '' for key in rows[0].keys()} if rows else {str(k): '' for k in columns.values() if k}
        case_id = str(pending.get('target_case_id') or next_case_id)
        if any(row_identifier(x, columns) == case_id for x in rows):
            raise ValueError(f'新增案例编号冲突：{case_id}')
    mapping = {
        'case_id':case_id, 'requirement_id':case['requirement_id'],
        'scenario':case['scenario'],
        'preconditions':'\n'.join(case['preconditions']),
        'test_data':case['test_data'],
        'steps':'\n'.join(case['test_steps']),
        'expected':case['expected_result'],
        'test_type':case['test_type'], 'priority':case['priority'],
    }
    for field, value in mapping.items():
        if columns.get(field):
            row[columns[field]] = value
    if columns.get('review_status'):
        row[columns['review_status']] = '待审核'
    row['_选择'] = False
    updated = [dict(x) for x in rows]
    if index is None:
        updated.append(row)
    else:
        updated[index] = row
    return updated, case_id, row


def explicit_ordinal(message: str):
    values = explicit_ordinals(message)
    return values[0] if values else None


# ---- Multi-task decomposition and per-case reversible saves ----
_ORDINAL_REGEX = re.compile(r'第\s*(\d+|[一二三四五六七八九十百]+)\s*(?:条|个|项|例)(?:\s*(?:Test\s*Case|case|案例))?', re.I)
_CASE_ID_REGEX = re.compile(r'\b(?:AI|MANUAL)-TC-\d+\b', re.I)


def _chinese_number(token: str) -> int | None:
    if token.isdecimal():
        return int(token)
    nums = {'零':0, '一':1, '二':2, '三':3, '四':4, '五':5, '六':6,
            '七':7, '八':8, '九':9}
    if token in nums:
        return nums[token]
    if token == '十':
        return 10
    if token.startswith('十') and len(token)==2 and token[1] in nums:
        return 10+nums[token[1]]
    if token.endswith('十') and len(token)==2 and token[0] in nums:
        return nums[token[0]]*10
    if '十' in token and len(token) == 3 and token[0] in nums and token[2] in nums:
        return nums[token[0]]*10+nums[token[2]]
    return None


def explicit_ordinals(message: str) -> list[int]:
    found = []
    for match in _ORDINAL_REGEX.finditer(message):
        number = _chinese_number(match.group(1))
        # '不要修改第3个' means explicitly excluded, not an action request.
        before = message[max(0,match.start()-12):match.start()]
        if re.search(r'(?:不要|不需|别|不得|禁止)\s*(?:去|再|重新)?\s*(?:修改|变更|重生成|生成|调整)?\s*$', before):
            continue
        if number is not None and number not in found:
            found.append(number)
    return found


def plan_tasks(message: str, rows: list[dict]) -> list[dict]:
    """Create one mandatory task per explicitly requested case, never silently drop one.

    Fallback is one unconstrained request when no case selector can be found.
    """
    result=[]
    # Positions retained to provide localized edit/regenerate verb to each call.
    mentions=[]
    for match in _ORDINAL_REGEX.finditer(message):
        ordinal = _chinese_number(match.group(1))
        if ordinal is None:
            continue
        prefix = message[max(0,match.start()-12):match.start()]
        if re.search(r'(?:不要|别|不需|禁止)\s*(?:去|再|重新)?\s*(?:修改|调整|生成|重生成)?\s*$', prefix):
            continue
        if ordinal < 1 or ordinal > len(rows):
            raise ValueError(f'第{ordinal}条不在当前 {len(rows)} 条案例范围内，未执行该项。')
        mentions.append((match.start(),match.end(),str(rows[ordinal-1]['case_id']),ordinal))
    for match in _CASE_ID_REGEX.finditer(message):
        # Explicit IDs already represented by an ordinal are deduplicated below.
        target = match.group(0).upper()
        if target not in [str(row['case_id']).upper() for row in rows]:
            raise ValueError(f'用户指定的 Test Case 不存在：{target}')
        mentions.append((match.start(),match.end(),target,None))
    seen=set()
    for start,end,case_id,ordinal in sorted(mentions):
        if case_id.upper() in seen:
            continue
        seen.add(case_id.upper())
        before = message[max(0,start-35):start]
        verbs = list(re.finditer(r'重新生成|重生成|重写|修改|调整|完善|补充|重做|regenerate|rewrite|edit|revise', before, re.I))
        verb = verbs[-1].group() if verbs else '修改'
        number_hint = f'第{ordinal}条' if ordinal is not None else case_id
        # Preserve field-level requests such as '第5条的测试步骤' while excluding
        # a later independent target ('并重新生成第2条').
        local_tail = re.split(r'[，,；;\n]|并且|同时|和(?=重新|修改|新增|增加|重写)',
                              message[end:],maxsplit=1)[0].strip()
        local_tail = re.sub(r'^\s*(?:和|及|与)(?=修改|重新|重写|新增)', '',local_tail)
        if len(local_tail)>90:
            local_tail=local_tail[:90]
        result.append({'action':'edit', 'target_case_id':case_id,
                       'ordinal':ordinal, 'text':f'{verb}{number_hint}{local_tail}',
                       'full_request':message})
    # Another independent add task can coexist with edits.
    add_matches = list(re.finditer(r'(?:新增|添加|增加|加上|再生成一条|add|create)[^。；;\n]{0,70}?\b(REQ-\d+)\b', message,re.I))
    add_matches += list(re.finditer(r'(?:根据|基于)\s*\b(REQ-\d+)\b[^。；;\n]{0,70}?(?:新增|添加|增加|再生成一条|add|create)',message,re.I))
    added_reqs=set()
    for match in sorted(add_matches,key=lambda m:m.start()):
        rid = match.group(1).upper()
        if rid in added_reqs:
            continue
        added_reqs.add(rid)
        result.append({'action':'add', 'requirement_id':rid,
                       'text':f'根据 {rid} 新增一条 Test Case', 'full_request':message})
    if not result:
        return [{'action':'auto','text':message,'full_request':message}]
    return result


def validate_task_result(task: dict, result: dict, language: str = "zh"):
    en = str(language or "").lower().startswith("en")
    if task['action']=='edit':
        if result.get('action')!='edit' or str(result.get('target_case_id','')).strip().upper()!=task['target_case_id'].upper():
            if result.get('action')=="reply" and str(result.get("message") or "").strip():
                # A genuine no-change explanation is not an empty draft.
                result["_no_change"] = True
                return
            raise ValueError(
                ("Task %s did not return an edit draft for the requested Case."
                 % (task.get('ordinal') or task['target_case_id'])) if en else
                f"第 {task.get('ordinal') or task['target_case_id']} 条任务未被正确执行；模型没有返回指定案例的修改草稿。")
    if task['action']=='add':
        case = result.get('case') or {}
        if result.get('action')!='add' or str(case.get('requirement_id','')).strip().upper()!=task['requirement_id']:
            raise ValueError(
                ("Task %s did not return an add draft for the requested Requirement."
                 % task['requirement_id']) if en else
                f"{task['requirement_id']} 的新增任务未正确执行；模型没有返回匹配需求的草稿。")


def row_signature(row) -> str:
    ignore={'_选择','_selected','选择'}
    relevant = {str(k): v for k,v in row.items() if k not in ignore}
    return hashlib.sha256(json.dumps(relevant,ensure_ascii=False,sort_keys=True,default=str).encode('utf-8')).hexdigest()


def pending_for_persistent_proposal(pending: dict):
    copy = dict(pending)
    copy['base_target_hash'] = row_signature(copy['before']) if copy.get('before') is not None else ''
    return copy


def plan_demo_tasks(message: str, rows: list[dict]) -> list[dict]:
    """Preserve the original Demo parser for edits/adds; add only local delete.

    No model call occurs in Demo. Each deletion gets its own proposal.
    """
    if not re.search(r'删除|删掉|移除|\bdelete\b|\bremove\b', message, re.I):
        return plan_tasks(message, rows)
    if re.search(r'撤回\s*(?:删除|删掉|移除)|undo\s*delete',message,re.I):
        return [{'action':'auto','text':message,'full_request':message}]
    pieces = re.split(r'[，,、；;\n]|并且|同时|并(?=\s*(?:删除|修改|重生成|重新生成|新增))|和(?=\s*(?:删除|修改|重生成|重新生成|新增))',message)
    result=[]
    for piece in pieces:
        piece=piece.strip()
        if not piece:
            continue
        if re.search(r'(?:^|\s)(?:不要|别|禁止)\s*删除|不要删除|别删除',piece):
            continue
        if not re.search(r'删除|删掉|移除|\bdelete\b|\bremove\b',piece,re.I):
            result.extend(plan_tasks(piece,rows))
            continue
        targets=[]
        for n in explicit_ordinals(piece):
            if not 1 <= n <= len(rows):
                raise ValueError(f'第{n}条不在当前 {len(rows)} 条案例范围内，未删除。')
            targets.append(str(rows[n-1]['case_id']))
        for match in _CASE_ID_REGEX.finditer(piece):
            target=match.group(0).upper()
            if target not in {str(r['case_id']).upper() for r in rows}:
                raise ValueError(f'指定的 Test Case 不存在：{target}，未删除。')
            targets.append(target)
        if not targets:
            return [{'action':'auto','text':message,'full_request':message}]
        for target in dict.fromkeys(targets):
            result.append({'action':'delete','target_case_id':target,
                           'text':f'删除 {target}', 'full_request':message})
    return result or [{'action':'auto','text':message,'full_request':message}]


def apply_independent_proposal(proposal: dict, rows: list, columns: dict, next_case_id: str, *, run_dir=None, allow_human_review: bool = False):
    """Validate only the affected row: saving Case 5 won't invalidate Case 2."""
    # Never trust a flag or review dictionary supplied by the caller. Re-read
    # the server-side Proposal and its bound execution record when a Run is
    # supplied by the production callback.
    if proposal.get('action') in ('edit', 'add') and run_dir is None:
        raise ValueError('缺少服务端 Run 上下文，不能验证审核执行记录。')
    if run_dir is not None:
        from . import memory as _chat_memory
        proposal_id = str(proposal.get('id') or '')
        if not proposal_id:
            raise ValueError('缺少服务端 Proposal ID，不能验证审核身份。')
        proposal = _chat_memory.get_proposal(run_dir, proposal_id)
    if proposal['status'] != 'draft':
        raise ValueError('仅待确认草稿允许保存。')
    review = proposal.get('_local_review')
    if proposal['action'] in ('edit', 'add'):
        if not proposal.get('_review_trusted'):
            raise ValueError('缺少可信的当前 Draft 审核执行记录，不允许保存。')
        decision = str((review or {}).get('decision') or '') if isinstance(review, dict) else ''
        candidate_class = str((review or {}).get('candidate_class') or '')
        if allow_human_review:
            if candidate_class != 'NEED_HUMAN':
                raise ValueError('只有可信的 NEED HUMAN 候选允许风险确认保存。')
            if decision in ('LOCAL_REVIEW_REJECTED',
                            'LOCAL_VALIDATION_FAILED_AFTER_RETRY',
                            'LOCAL_REVIEW_TECHNICAL_FAILURE'):
                raise ValueError('WRONG 或技术失败候选禁止保存。')
            if int((((review or {}).get('validator') or {}).get('counts') or {}).get('FAIL') or 0):
                raise ValueError('Python Validator FAIL 候选禁止保存。')
        elif decision != 'LOCAL_REVIEW_PASSED':
            raise ValueError(
                '当前 Draft 未通过可信审核（%s），不允许普通保存；请继续修复或重新审核。'
                % (decision or 'UNREVIEWED'))
    if isinstance(review, dict):
        expected = str(review.get('draft_sha256') or '')
        actual = hashlib.sha256(json.dumps(
            {k: v for k, v in (proposal.get('case') or {}).items()
             if k in ('requirement_id','scenario','preconditions','test_data',
                      'test_steps','expected_result','test_type','priority')},
            ensure_ascii=False, sort_keys=True, default=str).encode('utf-8')).hexdigest()
        if expected and expected != actual:
            raise ValueError('草稿内容已变化，原局部审核结论已失效。')
    before = proposal.get('before')
    if proposal['action'] in ('edit','delete'):
        idx = case_index(rows, columns, proposal['target_case_id'])
        current = rows[idx]
        if before is None or row_signature(current) != proposal.get('base_target_hash'):
            raise RuntimeError(f"{proposal['target_case_id']} 已被其他操作修改。为防止覆盖，请从历史版本重新生成草稿。")
    pending = {'action':proposal['action'], 'case':proposal['case'],
               'target_case_id':proposal.get('target_case_id') or '',
               'base_fingerprint':row_fingerprint(rows)}
    return apply_pending(pending, rows, columns, next_case_id)


def undo_independent_proposal(proposal: dict, rows: list, columns: dict, *, run_dir=None):
    """Undo exactly one saved operation; delete restores exact original row.

    A later case with the same ID is never overwritten. Other case edits are
    preserved; only the affected Case is restored to its original position.
    """
    if run_dir is None:
        raise ValueError('缺少服务端 Run 上下文，不能验证撤回身份。')
    if run_dir is not None:
        from . import memory as _chat_memory
        proposal_id = str(proposal.get('id') or '')
        if not proposal_id:
            raise ValueError('缺少服务端 Proposal ID，不能验证撤回身份。')
        proposal = _chat_memory.get_proposal(run_dir, proposal_id)
    if proposal['status'] != 'saved':
        raise ValueError('只有已保存且尚未撤回的操作可以撤回。')
    saved_id = proposal.get('saved_case_id')
    updated = [dict(r) for r in rows]
    if proposal['action']=='delete':
        before = proposal.get('before')
        if not isinstance(before,dict) or row_identifier(before,columns)!=saved_id:
            raise RuntimeError('删除前原始案例快照缺失，拒绝恢复不可信的数据。')
        if any(row_identifier(r,columns)==saved_id for r in updated):
            raise RuntimeError(f'{saved_id} 已经存在；不能撤回删除以免出现重复编号。')
        index = (proposal.get('case') or {}).get('_deletion_index')
        if not isinstance(index,int) or index < 0:
            raise RuntimeError('原始案例顺序信息缺失，拒绝自动恢复。')
        updated.insert(min(index,len(updated)),dict(before))
        return updated,saved_id
    idx = case_index(rows,columns,saved_id)
    if row_signature(rows[idx]) != row_signature(proposal.get('saved_row') or {}):
        raise RuntimeError('该案例保存后又被修改，为避免覆盖较新的修改，拒绝直接撤回。可从历史版本恢复为新草稿。')
    if proposal['action']=='add':
        updated.pop(idx)
    elif proposal['action']=='edit':
        before = proposal.get('before')
        if not isinstance(before,dict):
            raise RuntimeError('没有可靠的旧版案例快照，无法执行撤回。')
        updated[idx] = dict(before)
    else:
        raise ValueError('未知草稿操作。')
    return updated, saved_id


def next_manual_case_id(rows, case_id_column):
    """MANUAL-TC-001 / 002 ... — the existing manual Case numbering rule."""
    used = []
    if case_id_column:
        pattern = re.compile(r"^MANUAL-TC-(\d+)$", re.IGNORECASE)
        for row in rows or []:
            match = pattern.match(str(row.get(case_id_column, '')).strip())
            if match:
                used.append(int(match.group(1)))
    return 'MANUAL-TC-%03d' % (max(used, default=0) + 1)
