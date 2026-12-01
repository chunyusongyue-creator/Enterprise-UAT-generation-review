"""LLM intent planning for *real* Runs only; fail-closed Python validation.

Demo keeps its existing deterministic NLP. This module invokes the same
CodeBuddy model and unmodified Generator system prompt verified for the Run.
Nothing here can directly mutate rows or create Excel files.
"""
from __future__ import annotations

import json
import re

from .actions import (_ORDINAL_REGEX, _chinese_number)
from .assistant import run_manifest, selected_prompt
from .memory import assert_requested_scope

INTENT_SCHEMA = {
    'type':'object',
    'properties':{
        'tasks':{'type':'array','items':{'type':'object','properties':{
            'action':{'type':'string','enum':['edit','add','delete']},
            'target_case_id':{'type':'string'},
            'requirement_id':{'type':'string'},
            'instruction':{'type':'string'},
            'uncertain':{'type':'boolean'},
            'note':{'type':'string'},
        },'required':['action','target_case_id','requirement_id','instruction','uncertain','note']}},
        'message':{'type':'string'},
    },'required':['tasks','message'],
}

INTENT_RULES = '''\n\n[CHAT INTENT ANALYSIS — UNDERSTAND, NEVER EXECUTE]
This invocation ONLY interprets the user's message and its context. It does not
produce Test Cases, save files, or modify any case. The original Generator
SYSTEM_PROMPT is the authoritative banking constraint.

You, the selected CodeBuddy model, are the SINGLE semantic interpreter. Understand
natural Chinese/English expressions, paraphrases, conversational follow-ups and
common typos. Classify each independent request into edit/add/delete tasks; a
regeneration of an existing case is edit, while producing an EXTRA case is add.
Do NOT rely on any fixed list of trigger words, and do not invent a task from
an explanation, comparison, question, or a statement of what NOT to do.
Examples of add requests: "额外生成一条 REQ-002 的正向测试", "再来一条",
"补个新场景", "给我多做一份类似的案例".
Examples of questions (tasks=[]): "解释一下 REQ-002", "第5条有什么问题?".

Return a JSON object with tasks (array) and message. Include EVERY independent
requested action, and assign each existing-case action an ID from the numbered
list. Separate actions on different cases; never drop a second task. Treat
cases mentioned only for reference, comparison or exclusion as NOT targets.
For an add task, link the new case to an existing Requirement ID in the
supplied current Run; never invent a Requirement or its business rules.
If a user explicitly names an existing Case or Requirement, never substitute
another one. Number words and mistaken measure words can be inferred when
unambiguous, but you MUST set uncertain=true and explain the correction in note.
If the correct target, action, or requirement is uncertain, request user
confirmation: return uncertain=true for each plausible bounded task, or
return tasks=[] and ask a question if no safe target can be chosen.
"修改第九天" with nine existing cases may mean case 9 and needs confirmation;
"修改第十天" with nine cases must NEVER be redirected to case 9 or case 1.
If the user wants to undo a prior saved operation, return tasks=[] and
explain that the corresponding saved proposal has an Undo button.
Never use another Run's cases, conversation or model settings.
Never assert that a task has been executed; it only creates a reviewable draft.
'''# These patterns are DATA INTEGRITY checks for explicit case IDs/ordinals,
# not semantic action classifiers. The selected model alone decides add/edit/delete.
# A typo in the classifier of a case ordinal is only checked if the model
# actually proposes changing an existing Case; never reinterpret calendar chat.
_TYPO_ORDINAL = re.compile(r'第\s*(\d+|[零一二三四五六七八九十百]+)\s*(?:天|填|调)')
_REQUIREMENT_ID = re.compile(r'(?<![A-Za-z0-9_])REQ-\d+(?![A-Za-z0-9_])', re.I)
_EXPLICIT_CASE_ID = re.compile(r'(?<![A-Za-z0-9_])(?:AI|MANUAL)-TC-\d+(?![A-Za-z0-9_])', re.I)
_EXCLUDED_OR_CONTEXT = re.compile(
    r'(?:不要|别|禁止|不需要|不需|无需|不用|不得)\s*'
    r'(?:(?:再|去|对|将|把|进行|继续)\s*)?'
    r'(?:(?:修改|删除|删掉|移除|重生成|重新生成|变更|调整|编辑|重写|重做)\s*)?$', re.I)
_REFERENCE_ONLY = re.compile(
    r'(?:参考|对照|参照|按照|基于|借鉴|模仿|比较|解释|介绍|说明|查看|看看)\s*$', re.I)


_CLAUSE_BOUNDARY = re.compile(r"[，,。；;\n]|(?:但|只|同时|并且|另外)")
_NEGATIVE_SCOPE = re.compile(
    r"(?:不要|别|禁止|不许|无需|不用|不得|不需要)\s*"
    r"(?:(?:再|去|对|将|把|进行|继续)\s*)?"
    r"(?:(?:修改|删除|删掉|移除|重生成|重新生成|变更|调整|编辑|重写|重做|动|碰|改)\s*)?"
)
_POSITIVE_SCOPE = re.compile(
    r"(?:修改|删除|删掉|移除|重生成|重新生成|变更|调整|编辑|重写|重做|新增|添加|补充)")
def _target_scope(user_text, ids):
    """Return positive/negated Case IDs from the user's clause-local wording."""
    text = str(user_text or "")
    lookup = {case_id.upper(): case_id for case_id in ids}
    positive, negative = set(), set()
    mentions = []
    for match in _ORDINAL_REGEX.finditer(text):
        ordinal = _chinese_number(match.group(1))
        if ordinal is None or not 1 <= ordinal <= len(ids):
            continue
        mentions.append((match.start(), match.end(), ids[ordinal - 1]))
    for match in _EXPLICIT_CASE_ID.finditer(text):
        code = match.group(0).upper()
        if code in lookup:
            mentions.append((match.start(), match.end(), lookup[code]))
    for start, end, case_id in sorted(mentions):
        prefix = _CLAUSE_BOUNDARY.split(text[max(0, start - 40):start])[-1]
        suffix = _CLAUSE_BOUNDARY.split(text[end:end + 30])[0]
        negated = bool(_NEGATIVE_SCOPE.search(prefix)
                       or re.match(r"\s*(?:保持不变|不要动|别碰|不要改|不许动)",
                                   suffix))
        # A suffix such as "第3条重新生成" is positive even when the
        # previous clause was negative.
        positive_action = bool(_POSITIVE_SCOPE.search(prefix)
                               or _POSITIVE_SCOPE.search(suffix))
        if negated:
            negative.add(case_id)
        elif positive_action:
            positive.add(case_id)
    return positive, negative, positive & negative


def _not_an_operation_target(prefix: str) -> bool:
    # Only disambiguate whether a literal case reference is *excluded/reference*
    # so the model is not forced to edit cases explicitly excluded by the user.
    tail = str(prefix or '')[-36:]
    return bool(_EXCLUDED_OR_CONTEXT.search(tail) or _REFERENCE_ONLY.search(tail))


def _listed_ids(rows):
    ids = [str(row.get('case_id','')).strip() for row in rows]
    if len(ids)!=len(set(ids)) or not all(ids):
        raise ValueError('当前 Run 的 Test Case ID 缺失或重复，禁止 AI 猜测目标。')
    return ids


def _explicit_targets(user_text, ids):
    """Case IDs explicitly named by the user that a mutation plan must not lose.

    This checks *which existing entities* were mentioned, not *what operation*
    the user intended. A reference-only or negated mention is not a target.
    """
    required = set()
    lookup = {case_id.upper(): case_id for case_id in ids}
    _positive, _negative, _conflicts = _target_scope(user_text, ids)
    if _conflicts:
        raise ValueError(
            "同一 Case 同时被要求操作和禁止操作，请明确先后顺序："
            + ", ".join(sorted(_conflicts)))
    for match in _ORDINAL_REGEX.finditer(user_text):
        if _not_an_operation_target(user_text[max(0, match.start() - 36):match.start()]):
            continue
        ordinal = _chinese_number(match.group(1))
        if ordinal is None or not 1 <= ordinal <= len(ids):
            raise ValueError(
                f'明确提及的第{ordinal if ordinal is not None else "?"}条不存在，'
                f'当前只有{len(ids)}条案例；未执行任何操作。'
            )
        required.add(ids[ordinal - 1])
    for match in _EXPLICIT_CASE_ID.finditer(user_text):
        if _not_an_operation_target(user_text[max(0, match.start() - 36):match.start()]):
            continue
        code = match.group(0).upper()
        if code not in lookup:
            raise ValueError(f'指定的 Test Case 不存在：{code}；未执行操作。')
        required.add(lookup[code])
    return required - _negative


def validate_intent_plan(raw, user_text, rows, valid_requirement_ids):
    """Validate the *entities and structure* of the model's intent, not its wording.

    The LLM alone understands add/edit/delete. Python never attempts to
    classify the user's action by matching verbs or synonyms. All resulting
    changes are still proposals requiring an explicit user save.

    Returns (tasks, confirmation_reason, message); non-empty confirmation
    requires the UI's *additional* approval before generating a proposal.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get('tasks'), list):
        raise ValueError('大模型没有返回有效的任务理解结构，未操作 Case。')
    ids = _listed_ids(rows)
    lookup = {case_id.upper(): case_id for case_id in ids}
    req_ids = {str(x).strip().upper() for x in valid_requirement_ids}
    text = str(user_text or '').strip()
    if not text:
        raise ValueError('请输入交互指令。')

    # No action: ordinary conversation/question. No semantic overrides by
    # Python. Mentioning a case in a question is never itself authorization.
    if not raw['tasks']:
        return [], '', str(raw.get('message') or '')

    parsed = []
    seen = set()
    for item in raw['tasks']:
        if not isinstance(item, dict) or item.get('action') not in ('edit', 'add', 'delete'):
            raise ValueError('大模型返回了未知操作，已取消。')
        action = item['action']
        target = str(item.get('target_case_id') or '').strip().upper()
        req = str(item.get('requirement_id') or '').strip().upper()
        if action in ('edit', 'delete'):
            if target not in lookup:
                raise ValueError(f'大模型指定了不存在的 Case：{target or "(空)"}，未执行。')
            target = lookup[target]
            identity = (action, target)
        else:
            if not req or req not in req_ids:
                raise ValueError(f'新增任务引用了不存在的 Requirement：{req or "(空)"}，未执行。')
            # Separate same-requirement add tasks are valid (e.g. add 2 cases).
            # They remain independent drafts, each reviewed and saved separately.
            identity = None
        if identity is not None and identity in seen:
            raise ValueError(f'大模型重复指定任务：{identity}，已停止以防重复。')
        if identity is not None:
            seen.add(identity)
        parsed.append({
            'action': action,
            'target_case_id': target if action != 'add' else '',
            'requirement_id': req if action == 'add' else '',
            'text': str(item.get('instruction') or text).strip() or text,
            'full_request': text,
            'uncertain': bool(item.get('uncertain')),
            'note': str(item.get('note') or ''),
        })

    modified = [p for p in parsed if p['action'] in ('edit', 'delete')]
    supplied = {p['target_case_id'] for p in modified}
    confirmation_reasons = []
    if modified:
        # Deterministically check explicit *case references* for omissions
        # and hallucinated substitutions. This is a coverage check, NOT a
        # second natural-language classifier for the user's verb.
        required = _explicit_targets(text, ids)
        _positive, _negative, _conflicts = _target_scope(text, ids)
        if _conflicts:
            raise ValueError(
                "同一 Case 同时被要求操作和禁止操作，请明确先后顺序："
                + ", ".join(sorted(_conflicts)))
        if supplied & _negative:
            raise ValueError(
                "模型计划操作了用户明确禁止修改的 Case："
                + ", ".join(sorted(supplied & _negative)))
        if not required.issubset(supplied):
            missing = ', '.join(sorted(required - supplied))
            raise ValueError(f'大模型漏掉明确指定的操作目标 {missing}；未执行任何任务。')
        if required and not supplied.issubset(required):
            extra = ', '.join(sorted(supplied - required))
            raise ValueError(f'大模型自行增加未指定的操作目标 {extra}；未执行。')
        # Cases mentioned with mistaken classifiers are a risky inference.
        for match in _TYPO_ORDINAL.finditer(text):
            if _not_an_operation_target(text[max(0, match.start() - 36):match.start()]):
                continue
            number = _chinese_number(match.group(1))
            if number is None or not 1 <= number <= len(ids):
                raise ValueError(
                    f'你输入的“{match.group(0)}”可能表示第{number}条，'
                    f'但当前只有{len(ids)}条；未执行任何操作。'
                )
            expected = ids[number - 1]
            if expected not in supplied:
                raise ValueError(f'“{match.group(0)}”应当指向 {expected}，但模型未正确定位。')
            confirmation_reasons.append(f'“{match.group(0)}”可能指 {expected}')
        # If the model selected a case solely using previous dialogue, require
        # *extra confirmation* even if it says its own interpretation is certain.
        if not required and not confirmation_reasons:
            confirmation_reasons.append('目标案例由上下文推断，请确认本次要操作的 Case ID')
        if len(supplied) != len(modified):
            raise ValueError('同一 Case 同时出现重复或相互冲突的操作，已停止。')

    # Requirement integrity: never silently substitute a different explicitly
    # referenced Requirement for a new Case. No keyword interpretation.
    adds = [p for p in parsed if p['action'] == 'add']
    if adds:
        mentioned_reqs = {m.group(0).upper() for m in _REQUIREMENT_ID.finditer(text)}
        unknown = mentioned_reqs - req_ids
        if unknown:
            raise ValueError('用户指定的 Requirement 不属于当前 Run：' + ', '.join(sorted(unknown)))
        if len(mentioned_reqs) == 1:
            requested_req = next(iter(mentioned_reqs))
            if any(p['requirement_id'] != requested_req for p in adds):
                raise ValueError(f'新增草稿的 Requirement 与用户明确指定的 {requested_req} 不一致，未执行。')
        elif len(mentioned_reqs) > 1:
            if any(p['requirement_id'] not in mentioned_reqs for p in adds):
                raise ValueError('新增草稿关联了用户未提及的 Requirement，未执行。')
            confirmation_reasons.append('用户提到多个 Requirement，请确认新增案例关联的目标需求')
        elif not mentioned_reqs:
            confirmation_reasons.append('新增案例的 Requirement 由对话上下文推断，请确认目标需求')

    for p in parsed:
        if p['uncertain']:
            confirmation_reasons.append(
                p['note'] or f"{p['action']} {p['target_case_id'] or p['requirement_id']} 的意图不够明确"
            )
    # The UI requires explicit manual save of each proposal in every case.
    return parsed, '；'.join(dict.fromkeys(confirmation_reasons)), str(raw.get('message') or '')



def validate_intent_plan_partial(raw, user_text, rows, valid_requirement_ids):
    """Validate independent real-model tasks separately; never bypass case/REQ checks.

    Returns (ready_tasks, confirmation_tasks, rejected_reasons, model_message).
    Nothing here modifies any Case. Every accepted task still needs explicit
    human saving after the Generator produces its independent draft.

    A bad Requirement, absent Case or duplicate task rejects only that task.
    A suspected typo or context-inferred target requires extra confirmation,
    but unrelated unambiguous tasks may already be sent for draft generation.
    """
    if not isinstance(raw, dict) or not isinstance(raw.get('tasks'), list):
        raise ValueError('大模型没有返回有效任务列表，未执行任何操作。')
    text = str(user_text or '').strip()
    if not text:
        raise ValueError('请输入交互指令。')
    ids = _listed_ids(rows)
    lookup = {code.upper(): code for code in ids}
    req_ids = {str(x).strip().upper() for x in valid_requirement_ids}
    model_message = str(raw.get('message') or '')
    _positive_scope, _negative_scope, _conflict_scope = _target_scope(text, ids)
    if _conflict_scope:
        add_rejection(
            "同一 Case 同时被要求操作和禁止操作，请明确先后顺序："
            + ", ".join(sorted(_conflict_scope)))
    if not raw['tasks']:
        return [], [], [], model_message

    # Explicit case references are data-integrity constraints, not a second
    # Python interpretation of add/edit/delete. Reject missing references one
    # at a time rather than cancelling other valid, independent tasks.
    required_targets = set()
    invalid_case_reference = False
    typo_targets = {}
    rejected = []
    def add_rejection(reason):
        reason = str(reason).strip()
        if reason and reason not in rejected:
            rejected.append(reason)

    for match in _ORDINAL_REGEX.finditer(text):
        if _not_an_operation_target(text[max(0, match.start()-36):match.start()]):
            continue
        number = _chinese_number(match.group(1))
        if number is None or not 1 <= number <= len(ids):
            invalid_case_reference = True
            add_rejection(f'第{number if number is not None else "?"}条不存在（当前只有{len(ids)}条），相关操作未执行')
            continue
        required_targets.add(ids[number-1])
    for match in _EXPLICIT_CASE_ID.finditer(text):
        if _not_an_operation_target(text[max(0, match.start()-36):match.start()]):
            continue
        code = match.group(0).upper()
        if code not in lookup:
            invalid_case_reference = True
            add_rejection(f'指定的 Case {code} 不属于当前 Run，相关操作未执行')
            continue
        required_targets.add(lookup[code])
    for match in _TYPO_ORDINAL.finditer(text):
        if _not_an_operation_target(text[max(0, match.start()-36):match.start()]):
            continue
        number = _chinese_number(match.group(1))
        if number is None or not 1 <= number <= len(ids):
            invalid_case_reference = True
            add_rejection(f'“{match.group(0)}”可能表示第{number}条，但当前只有{len(ids)}条；相关操作未执行')
            continue
        case_id = ids[number-1]
        required_targets.add(case_id)
        typo_targets[case_id] = f'“{match.group(0)}”可能表示 {case_id}，请确认'

    named_reqs = {match.group(0).upper() for match in _REQUIREMENT_ID.finditer(text)}
    bad_named_reqs = named_reqs - req_ids
    # An invalid explicit Requirement never blocks a separate existing-Case edit.
    for rid in sorted(bad_named_reqs):
        add_rejection(f'{rid} 不属于当前 Run，不能据此新增案例')

    candidates = []
    seen = set()
    for position, item in enumerate(raw['tasks'], 1):
        label = f'任务{position}'
        if not isinstance(item, dict) or item.get('action') not in ('edit','add','delete'):
            add_rejection(f'{label}：模型返回未知的操作类型，已跳过')
            continue
        action = item['action']
        target = str(item.get('target_case_id') or '').strip().upper()
        req = str(item.get('requirement_id') or '').strip().upper()
        uncertain = bool(item.get('uncertain'))
        notes = [str(item.get('note') or '').strip()] if uncertain and item.get('note') else []
        if action in ('edit', 'delete'):
            if target not in lookup:
                add_rejection(f'{label}：{target or "(空)"} 不属于当前 Run，{action} 操作已跳过')
                continue
            target = lookup[target]
            if target in _negative_scope or target in _conflict_scope:
                add_rejection(
                    f'{label}：{target} 被用户明确禁止操作或存在冲突，已跳过')
                continue
            if invalid_case_reference and target not in required_targets:
                add_rejection(f'{label}：原指令含不存在的 Case，模型不能自行改为 {target}；已跳过')
                continue
            if required_targets and target not in required_targets:
                add_rejection(f'{label}：模型指定的 {target} 不是用户明确指定的案例，已跳过，避免误改')
                continue
            if target in typo_targets:
                notes.append(typo_targets[target])
                uncertain = True
            if not required_targets:
                notes.append(f'操作目标 {target} 仅由对话上下文推断，请确认')
                uncertain = True
            identity = (action, target)
        else:
            if not req or req not in req_ids:
                add_rejection(f'{label}：新增任务的 {req or "Requirement ID 为空"} 不属于当前 Run，已跳过')
                continue
            # Do not allow the LLM to replace an explicitly supplied missing
            # requirement with an unrelated one that happens to be valid.
            if named_reqs and req not in named_reqs:
                add_rejection(f'{label}：用户指定的是 {", ".join(sorted(named_reqs))}，模型却改用了 {req}；已跳过')
                continue
            if bad_named_reqs and not (named_reqs & req_ids):
                add_rejection(f'{label}：用户指定的 {", ".join(sorted(bad_named_reqs))} 不存在，禁止替换成 {req}')
                continue
            if len(named_reqs)>1:
                notes.append(f'指令提到多个 Requirement，确认新增目标为 {req}')
                uncertain = True
            elif not named_reqs:
                notes.append(f'新增目标 {req} 来自上下文推断，请确认')
                uncertain = True
            identity = None  # Multiple new cases under one REQ are valid.
        if identity is not None:
            if identity in seen:
                add_rejection(f'{label}：{target} 重复的 {action} 操作已跳过')
                continue
            seen.add(identity)
        candidates.append({
            'action':action,
            'target_case_id':target if action != 'add' else '',
            'requirement_id':req if action == 'add' else '',
            'text':str(item.get('instruction') or text).strip() or text,
            'full_request':text,
            'uncertain':uncertain,
            'note':'；'.join(dict.fromkeys(x for x in notes if x)),
        })

    # Editing AND deleting the same case in the same command is ambiguous;
    # put only that case on hold, not unrelated tasks.
    action_by_case = {}
    for item in candidates:
        if item['action'] in ('edit','delete'):
            action_by_case.setdefault(item['target_case_id'], set()).add(item['action'])
    conflicts = {case_id for case_id, actions in action_by_case.items() if len(actions)>1}
    for case_id in sorted(conflicts):
        add_rejection(f'{case_id} 同时要求修改和删除，两个操作均跳过；请明确先后顺序')
    candidates = [item for item in candidates if item['target_case_id'] not in conflicts]

    required_targets = required_targets - _negative_scope
    supplied = {item['target_case_id'] for item in candidates if item['action'] in ('edit','delete')}
    for missing in sorted(required_targets - supplied - conflicts):
        add_rejection(f'明确指定的 {missing} 未被模型正确安排，相关任务未执行；其他有效任务继续')

    ready = [item for item in candidates if not item['uncertain']]
    review = [item for item in candidates if item['uncertain']]
    return ready, review, rejected, model_message

def interpret_real_request(*, run_dir, model, version, user_text, rows, history, valid_requirement_ids, partial=False, selected_case=None):
    """One CodeBuddy call, always locked to original Run model and prompt."""
    from src.llm.client_factory import create_llm_client
    manifest=run_manifest(run_dir)
    assert_requested_scope(run_dir,model,version)
    generator_prompt=selected_prompt(model,version,manifest)
    payload={
        'run_id':manifest['run_id'],
        'model':model,'generator_prompt_version':version,
        'current_cases_in_display_order':[
            {'number':i,'case_id':r.get('case_id'), 'requirement_id':r.get('requirement_id'),
             'scenario':str(r.get('scenario') or '')[:250]}
            for i,r in enumerate(rows,1)],
        'valid_requirement_ids':sorted({str(x).upper() for x in valid_requirement_ids}),
        'recent_run_local_conversation':history[-8:],
        'latest_user_message':user_text,
        'selected_case':selected_case or None,
    }
    client=create_llm_client(backend=manifest.get('llm_backend', 'codebuddy_cli'), model=model,
        setting_sources=str(manifest.get('generator_setting_sources') or 'local'),
        system_prompt=generator_prompt+INTENT_RULES)
    raw=client.generate_structured(
        'Interpret ALL independent user instructions into JSON tasks. '
        'For ordinary explanations output tasks=[] and a helpful message. '
        'Never execute any change.\n'+json.dumps(payload,ensure_ascii=False,default=str),
        INTENT_SCHEMA)
    if partial:
        ready, review, rejected, message = validate_intent_plan_partial(
            raw, user_text, rows, valid_requirement_ids)
        # Keep the existing four-item API. The UI reads the attached validation
        # report for per-task feedback and additional confirmation requests.
        raw['_partial_validation'] = {'rejected':rejected, 'needs_confirmation':review}
        confirmation = '；'.join(x.get('note') or '请确认目标' for x in review)
        return ready, confirmation, message, raw
    parsed, confirmation, message=validate_intent_plan(
        raw,user_text,rows,valid_requirement_ids)
    return parsed,confirmation,message,raw
