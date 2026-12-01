"""Deterministic Demo assistant: UI workflow only, never calls CodeBuddy or LangGraph.

It exercises the same dialogue -> pending -> human approval -> regenerated Excel
path as the real assistant. Its text is explicitly labelled simulated, not AI output.
"""
from __future__ import annotations

import re

from .actions import explicit_ordinal


def _as_lines(value):
    if isinstance(value, list):
        return [str(x) for x in value if str(x).strip()]
    return [x.strip() for x in str(value or '').splitlines() if x.strip()]


def _to_case(row):
    return {
        'requirement_id': str(row['requirement_id']),
        'scenario': str(row['scenario']),
        'preconditions': _as_lines(row['preconditions']),
        'test_data': str(row['test_data']),
        'test_steps': _as_lines(row['test_steps']),
        'expected_result': str(row['expected_result']),
        'test_type': str(row['test_type']),
        'priority': str(row['priority']),
    }


def _reply(message):
    return {'action':'reply', 'target_case_id':'', 'case':{}, 'message':message}


def generate_demo_reply(*, user_text, rows, history=None, pending=None, reference_rows=None):
    """Return a schema-compatible *simulated* action with strict target selection."""
    message = str(user_text or '').strip()
    if not message:
        return _reply('请输入想修改的案例编号或需求编号。')
    if re.fullmatch(r'\s*(保存|确认|提交|approve|save)\s*[。.!！]?', message, flags=re.I):
        return _reply('请点击对应草稿的「保存」按钮；Excel 需另外点击「导出」，不会自动生成。')

    explicit_ids = list(dict.fromkeys(x.upper() for x in
        re.findall(r'\b(?:AI|MANUAL)-TC-\d+\b', message, flags=re.I)))
    explicit_reqs = list(dict.fromkeys(x.upper() for x in
        re.findall(r'\bREQ-\d+\b', message, flags=re.I)))
    ordinal = explicit_ordinal(message)
    if len(explicit_ids)>1 or len(explicit_reqs)>1:
        return _reply('Demo 一次仅模拟处理一条 Case 或一个 Requirement，请分别输入。')

    add = bool(re.search(r'新增|添加|加一条|增加一条|再生成一条|new case|add case|create case', message, flags=re.I))
    if add:
        rid = explicit_reqs[0] if explicit_reqs else ''
        if not rid:
            return _reply('请指定新增案例对应的 Requirement ID，例如「根据 REQ-002 新增一条 Case」。')
        example = next((r for r in rows if r.get('requirement_id','').upper()==rid),None)
        if example is None and reference_rows:
            example = next((r for r in reference_rows if r.get('requirement_id','').upper()==rid),None)
        if not example:
            return _reply(f'当前 Demo 没有 {rid} 的已知案例，不模拟新增。')
        case = _to_case(example)
        case['scenario'] = '【Demo 模拟新增】' + case['scenario']
        case['test_steps'] = case['test_steps'] + ['记录执行结果，并与当前 Requirement 规定的预期行为核对（演示步骤）']
        return {'action':'add', 'target_case_id':'', 'case':case,
                'message':f'已根据 {rid} 生成一条 Demo 模拟新增草稿；请预览、修改并人工确认。此过程未调用 AI。'}

    selected = None
    if explicit_ids:
        selected = next((r for r in rows if r.get('case_id','').upper()==explicit_ids[0]),None)
        if selected is None:
            return _reply(f'未找到 {explicit_ids[0]}；请确认案例未被删除。')
    elif ordinal is not None:
        if not 1 <= ordinal <= len(rows):
            return _reply(f'当前 Demo 只有 {len(rows)} 条案例，第 {ordinal} 条不存在。')
        selected = rows[ordinal-1]
    elif pending and pending.get('action')=='edit' and re.search(r'刚才|继续|再|然后|前面|上一次|previous|continue|also',message,flags=re.I):
        target = str(pending.get('target_case_id','')).upper()
        selected = next((r for r in rows if r.get('case_id','').upper()==target),None)
    if selected is None:
        return _reply('Demo 模拟助手支持：①「修改第5条的测试步骤」②「再补充前置条件」③「根据 REQ-002 新增一条 Case」。不会调用真实模型。')

    current_id = selected['case_id']
    case = (_to_case(pending['case']) if pending and pending.get('action')=='edit'
            and pending.get('target_case_id')==current_id else _to_case(selected))
    has_step = bool(re.search(r'步骤|操作|step',message,flags=re.I))
    has_pre = bool(re.search(r'前置|条件|precondition',message,flags=re.I))
    has_expected = bool(re.search(r'预期|结果|expected',message,flags=re.I))
    has_scenario = bool(re.search(r'场景|scenario', message, flags=re.I)) or (
        not any((has_step,has_pre,has_expected)) and
        bool(re.search(r'重生成|重新生成|重写|重做|regenerate|rewrite|^(?:修改|调整)第',message,flags=re.I)))
    def append_unique(values, content):
        if content not in values:
            values.append(content)
    if has_step and not re.search(r'不(?:要|需|用)(?:修改|改变|调整)[^。，\n]{0,8}步骤',message):
        append_unique(case['test_steps'], '【Demo 示例】记录实际操作结果并核对原有预期（演示步骤）')
    if has_pre:
        append_unique(case['preconditions'], '【Demo 示例】确认原案例前置条件已满足')
    if has_expected and not re.search(r'不(?:要|需|用)(?:修改|改变|调整)[^。，\n]{0,8}(?:预期|结果)',message):
        case['expected_result'] += '（Demo：补充核对原要求所定义的预期行为。）' if 'Demo：' not in case['expected_result'] else ''
    if has_scenario and not case['scenario'].startswith('【Demo 修订】'):
        case['scenario']='【Demo 修订】'+case['scenario']
    if has_scenario and re.search(r'重新生成|重生成|重写|重做|regenerate|rewrite', message, flags=re.I):
        append_unique(case['test_steps'], '【Demo 示例】重新核对该案例的执行步骤（不添加任何新业务规则）')
    if not any((has_step,has_pre,has_expected,has_scenario)):
        # Do not fabricate business logic when instructions are vague.
        return _reply(f'已定位 {current_id}，请指定要修改的字段，例如「补充测试步骤」或「完善前置条件」。')
    return {'action':'edit', 'target_case_id':current_id, 'case':case,
            'message':f'已为 {current_id} 准备 Demo 模拟修改草稿，请人工确认后另存 Excel。不会调用真实 AI。'}
