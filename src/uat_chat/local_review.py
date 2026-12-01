"""Single-Case local validation and independent Reviewer adapter for Chat.

This module reuses the production candidate validator and the production
AITestCaseReviewer. It does not create a new Reviewer, does not run the
batch pipeline, and never grants Official Pass.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from src.models.requirement import Requirement
from src.models.test_case import TestCase

DRAFT_FIELDS = ('requirement_id', 'scenario', 'preconditions', 'test_data',
                'test_steps', 'expected_result', 'test_type', 'priority')
_STATUS_RE = __import__('re').compile(r'\b(REVERSED|REFUNDED|FAILED|PENDING|SUCCESSFUL|COMPLETED|CANCELLED|DECLINED|REJECTED)\b')
_AMOUNT_RE = __import__('re').compile(r'(?:(?:limit|限额|限额为|金额|amount)\s*(?:of|is|为)?\s*([0-9][0-9,]*(?:\.\d+)?)|([0-9][0-9,]*(?:\.\d+)?)\s*(万|万元|元|million|m|k|USD|CNY|RMB))', __import__('re').I)
_NEG_RE = __import__('re').compile(r'(?:prohibited|not\s+allowed|not\s+permitted|forbidden|must\s+not|shall\s+not|禁止|不允许|不得|不可|不能)', __import__('re').I)
_POS_RE = __import__('re').compile(r'(?:allowed|permitted|may|can|is\s+valid|可以|允许|支持|有效)', __import__('re').I)
_COND_RE = __import__('re').compile(r'(?:only\s+if|only\s+when|if\s+|when\s+|provided|condition|仅当|仅限|条件下|如果|前提|适用于)', __import__('re').I)


def _row_as_case(row):
    if not isinstance(row, dict):
        return None
    def val(*keys):
        for key in keys:
            if key in row:
                return row.get(key)
        return None
    return {
        'requirement_id': str(val('Requirement ID', 'requirement_id') or '').strip().upper(),
        'scenario': str(val('Scenario', 'scenario') or ''),
        'preconditions': val('Preconditions', 'preconditions'),
        'test_data': str(val('Test Data', 'test_data') or ''),
        'test_steps': val('Test Steps', 'steps', 'test_steps'),
        'expected_result': str(val('Expected Result', 'expected', 'expected_result') or ''),
        'test_type': str(val('Test Type', 'test_type') or ''),
        'priority': str(val('Priority', 'priority') or ''),
    }


def _business_text(case):
    return ' '.join([
        str(case.get('scenario') or ''),
        *[str(x) for x in (case.get('test_steps') or [])],
        str(case.get('expected_result') or ''),
    ])


def _amounts(text):
    text = str(text or '')
    found = set()
    for match in __import__('re').finditer(r'([0-9][0-9,]*(?:\.\d+)?)\s*(万|万元|元|million|m|k|USD|CNY|RMB)', text, __import__('re').I):
        found.add((match.group(1).replace(',', ''), match.group(2).lower()))
    for match in __import__('re').finditer(r'(?:limit|限额|限额为|金额|amount)\s*(?:of|is|为)?\s*([0-9][0-9,]*(?:\.\d+)?)', text, __import__('re').I):
        found.add((match.group(1).replace(',', ''), ''))
    return found

_POLARITY = (
    ('ALLOW', __import__('re').compile(r'(?:allowed|permitted|may|can|批准|允许|可以|继续交易|继续)', __import__('re').I)),
    ('DENY', __import__('re').compile(r'(?:prohibited|not\s+allowed|not\s+permitted|must\s+not|reject|declined|block|拒绝|阻止|不得|不允许|禁止)', __import__('re').I)),
    ('SUCCESS', __import__('re').compile(r'(?:success|successful|succeeded|成功)', __import__('re').I)),
    ('FAILURE', __import__('re').compile(r'(?:fail|failure|failed|失败)', __import__('re').I)),
    ('ABOVE', __import__('re').compile(r'(?:above|exceed|超过|高于)', __import__('re').I)),
    ('BELOW', __import__('re').compile(r'(?:below|less\s+than|低于|少于)', __import__('re').I)),
    ('LIMIT_REACHED', __import__('re').compile(r'(?:limit\s+reached|达到限额|达到上限)', __import__('re').I)),
)


def _polarity(text):
    text = str(text or '')
    return {name for name, pattern in _POLARITY if pattern.search(text)}


def _formal_evidence_for_status(formal_text, token):
    upper = formal_text.upper()
    if token not in upper:
        return 'SOURCE_UNRESOLVED', False
    occurrences = [m.start() for m in __import__('re').finditer(__import__('re').escape(token), upper)]
    prohibited = any(_NEG_RE.search(formal_text[max(0, i-100):i+len(token)+100]) for i in occurrences)
    allowed = any(_POS_RE.search(formal_text[max(0, i-100):i+len(token)+100]) for i in occurrences)
    conditional = any(_COND_RE.search(formal_text[max(0, i-140):i+len(token)+140]) for i in occurrences)
    if prohibited:
        return 'CONFIRMED_CONFLICT', True
    if allowed and not conditional:
        return 'SOURCE_VERIFIED', False
    return 'SOURCE_TEXT_MATCHED', False


def _source_scan(case: dict, context: dict):
    """Conservative source classification.

    NO_NEW_BUSINESS_ASSERTION means the draft has no *new* status/amount
    relative to the saved baseline. Mere keyword presence in a formal AC is
    never treated as authorization.
    """
    context = context or {}
    formal = context.get('formal_business') or {}
    req = formal.get('requirement_base') or {}
    acs = formal.get('formal_acs') or []
    approved = context.get('approved_clarifications') or []
    formal_text = ' '.join([
        str(req.get('description') or ''),
        *[str(x.get('source_text') or '') for x in acs if isinstance(x, dict)],
        *[str(x.get('answer') or '') + ' ' + str(x.get('source_quote') or '')
          for x in approved if isinstance(x, dict)],
    ])
    baseline = _row_as_case((context or {}).get('current_saved_case'))
    draft_text = _business_text(case)
    # Existing assertions are judged from the saved Expected Result. Scenario
    # and step prose frequently contain ordinary words such as "successful";
    # treating those as standing business assertions overblocks valid Cases.
    base_text = str((baseline or {}).get('expected_result') or '')
    draft_status = {m.group(1).upper() for m in _STATUS_RE.finditer(draft_text)}
    base_status = {m.group(1).upper() for m in _STATUS_RE.finditer(base_text)}
    draft_amounts = set(_amounts(draft_text))
    base_amounts = set(_amounts(base_text))
    new_status = draft_status - base_status
    new_amounts = draft_amounts - base_amounts
    base_markers = _polarity(base_text)
    draft_markers = _polarity(draft_text)
    new_markers = draft_markers - base_markers
    findings = []
    formal_upper = formal_text.upper()
    # Existing assertions are not automatically authorized by historical save.
    for token in sorted(base_status):
        state, conflict = _formal_evidence_for_status(formal_text, token)
        if state == 'SOURCE_UNRESOLVED':
            findings.append({'kind': 'EXISTING_STATUS', 'value': token,
                             'source_status': 'SOURCE_UNRESOLVED'})
        elif state == 'SOURCE_TEXT_MATCHED':
            findings.append({'kind': 'EXISTING_STATUS', 'value': token,
                             'source_status': 'SOURCE_TEXT_MATCHED'})
        elif state == 'CONFIRMED_CONFLICT':
            findings.append({'kind': 'EXISTING_STATUS', 'value': token,
                             'source_status': 'CONFIRMED_CONFLICT'})
    for value, unit in sorted(base_amounts):
        if (value, unit) not in _amounts(formal_text) and not any(
                value == v for v, _u in _amounts(formal_text)):
            findings.append({'kind': 'EXISTING_AMOUNT', 'value': value,
                             'unit': unit, 'source_status': 'SOURCE_UNRESOLVED'})
    if not new_status and not new_amounts and not new_markers and not findings:
        return 'NO_NEW_BUSINESS_ASSERTION', []
    # A changed polarity/condition with the same status/amount set is not
    # "no new business assertion"; require formal support or a conflict.
    for marker in sorted(new_markers):
        formal_markers = _polarity(formal_text)
        if marker in formal_markers and 'DENY' not in formal_markers:
            findings.append({'kind': 'BUSINESS_POLARITY', 'value': marker,
                             'source_status': 'SOURCE_VERIFIED'})
        elif marker == 'ALLOW' and 'DENY' in formal_markers:
            findings.append({'kind': 'BUSINESS_POLARITY', 'value': marker,
                             'source_status': 'CONFIRMED_CONFLICT'})
        elif marker in formal_markers:
            findings.append({'kind': 'BUSINESS_POLARITY', 'value': marker,
                             'source_status': 'SOURCE_TEXT_MATCHED'})
        else:
            findings.append({'kind': 'BUSINESS_POLARITY', 'value': marker,
                             'source_status': 'SOURCE_UNRESOLVED'})
    draft_upper = draft_text.upper()
    # Status assertions.
    for token in sorted(new_status):
        if token not in formal_upper:
            findings.append({'kind': 'STATUS', 'value': token,
                             'source_status': 'SOURCE_UNRESOLVED'})
            continue
        occurrences = [m.start() for m in __import__('re').finditer(__import__('re').escape(token), formal_upper)]
        prohibited = any(_NEG_RE.search(formal_text[max(0, i-100):i+len(token)+100]) for i in occurrences)
        allowed = any(_POS_RE.search(formal_text[max(0, i-100):i+len(token)+100]) for i in occurrences)
        conditional = any(_COND_RE.search(formal_text[max(0, i-140):i+len(token)+140]) for i in occurrences)
        draft_negative = bool(_NEG_RE.search(draft_text))
        if prohibited and not draft_negative:
            findings.append({'kind': 'STATUS', 'value': token,
                             'source_status': 'CONFIRMED_CONFLICT'})
        elif allowed and not conditional and not prohibited:
            findings.append({'kind': 'STATUS', 'value': token,
                             'source_status': 'SOURCE_VERIFIED'})
        else:
            findings.append({'kind': 'STATUS', 'value': token,
                             'source_status': 'SOURCE_TEXT_MATCHED'})
    # Amount assertions.
    formal_amounts = _amounts(formal_text)
    for value, unit in sorted(new_amounts):
        exact = (value, unit) in formal_amounts
        if not formal_amounts:
            findings.append({'kind': 'AMOUNT', 'value': value, 'unit': unit,
                             'source_status': 'SOURCE_UNRESOLVED'})
            continue
        # A formal limit with a different amount/unit is a conflict for a
        # new draft limit; otherwise it is only unresolved/text matched.
        formal_limit = bool(__import__('re').search(r'(?:limit|限额|金额|不超过|不得超过)', formal_text, __import__('re').I)) or bool(formal_amounts)
        formal_negated = bool(_NEG_RE.search(formal_text))
        draft_positive = bool(_POS_RE.search(draft_text)) or bool(__import__('re').search(r'(?:超过|above|more\s+than)', draft_text, __import__('re').I))
        if formal_negated and draft_positive:
            findings.append({'kind': 'AMOUNT', 'value': value, 'unit': unit,
                             'source_status': 'CONFIRMED_CONFLICT'})
        elif formal_limit and not exact:
            findings.append({'kind': 'AMOUNT', 'value': value, 'unit': unit,
                             'source_status': 'CONFIRMED_CONFLICT'})
        elif exact:
            findings.append({'kind': 'AMOUNT', 'value': value, 'unit': unit,
                             'source_status': 'SOURCE_VERIFIED'})
        else:
            findings.append({'kind': 'AMOUNT', 'value': value, 'unit': unit,
                             'source_status': 'SOURCE_TEXT_MATCHED'})
    statuses = {x['source_status'] for x in findings}
    if 'CONFIRMED_CONFLICT' in statuses:
        return 'CONFIRMED_CONFLICT', findings
    if 'SOURCE_UNRESOLVED' in statuses:
        return 'SOURCE_UNRESOLVED', findings
    if 'SOURCE_TEXT_MATCHED' in statuses:
        return 'SOURCE_TEXT_MATCHED', findings
    if findings:
        return 'SOURCE_VERIFIED', findings
    return 'NO_NEW_BUSINESS_ASSERTION', []

def draft_sha256(case: dict) -> str:
    relevant = {str(k): v for k, v in (case or {}).items()
                if str(k) in DRAFT_FIELDS}
    return hashlib.sha256(json.dumps(relevant, ensure_ascii=False,
                                     sort_keys=True, default=str).encode('utf-8')).hexdigest()


def _as_requirement(payload: dict) -> Requirement:
    payload = dict(payload or {})
    return Requirement(
        requirement_id=str(payload.get('requirement_id') or ''),
        title=str(payload.get('title') or ''),
        description=str(payload.get('description') or ''),
        requirement_type=str(payload.get('requirement_type') or ''),
        user_roles=list(payload.get('user_roles') or []),
        preconditions=list(payload.get('preconditions') or []),
        business_process=list(payload.get('business_process') or []),
        business_rules=list(payload.get('business_rules') or []),
        inputs=list(payload.get('inputs') or []),
        outputs=list(payload.get('outputs') or []),
        normal_scenarios=list(payload.get('normal_scenarios') or []),
        exception_scenarios=list(payload.get('exception_scenarios') or []),
        acceptance_criteria=list(payload.get('acceptance_criteria') or []),
        source_section=str(payload.get('source_section') or ''),
    )


def _as_test_case(case: dict, case_id: str) -> TestCase:
    return TestCase(
        test_case_id=str(case_id or ''),
        requirement_id=str(case.get('requirement_id') or ''),
        scenario=str(case.get('scenario') or ''),
        preconditions=list(case.get('preconditions') or []),
        test_data=case.get('test_data') if isinstance(case.get('test_data'), dict) else {'value': str(case.get('test_data') or '')},
        test_steps=list(case.get('test_steps') or []),
        expected_result=str(case.get('expected_result') or ''),
        test_type=str(case.get('test_type') or ''),
        priority=str(case.get('priority') or ''),
    )


def _technical(message: str) -> dict:
    return {'status': 'LOCAL_REVIEW_TECHNICAL_FAILURE', 'reason': str(message),
            'validator': None, 'reviewer': None,
            'authority': 'TECHNICAL_FAILURE_NOT_BUSINESS_VERDICT'}


def review_chat_draft(*, case: dict, case_id: str, context: dict, manifest: dict,
                      reviewer_client=None, action: str = 'edit') -> dict:
    """Validate one Chat draft and optionally run the production Reviewer once."""
    case = dict(case or {})
    case_id = str(case_id or '').strip().upper()
    context = context if isinstance(context, dict) else {}
    base = _technical('未执行') if False else None
    sha = draft_sha256(case)
    result = {
        'schema_version': 'BANK_UAT_CHAT_LOCAL_REVIEW_V1',
        'decision': 'LOCAL_REVIEW_TECHNICAL_FAILURE',
        'draft_sha256': sha,
        'case_id': case_id,
        'requirement_id': str(case.get('requirement_id') or '').strip().upper(),
        'run_id': str((manifest or {}).get('run_id') or ''),
        'model': str((manifest or {}).get('model') or ''),
        'generator_prompt_version': str((manifest or {}).get('generator_prompt_version') or ''),
        'reviewed_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'validator': None,
        'reviewer': None,
        'reasons': [],
        'official_pass': False,
        'source_status': 'SOURCE_UNRESOLVED',
        'source_findings': [],
        'repairable': False,
        'python_status': 'PYTHON_TECHNICAL_FAILURE',
    }
    # ---- 1. Deterministic identity / structure checks ----
    missing = [name for name in DRAFT_FIELDS if name not in case]
    if missing:
        result.update(decision='LOCAL_REVIEW_REJECTED',
                      python_status='PYTHON_REPAIRABLE_FAIL',
                      repairable=True,
                      reasons=[f'草稿缺少字段：{", ".join(missing)}'],
                      validator_feedback={'issue_code': 'MISSING_REQUIRED_FIELDS',
                                          'field_name': missing,
                                          'actual_value': sorted(case.keys()),
                                          'expected_constraint': list(DRAFT_FIELDS),
                                          'failure_reason': '生成草稿结构不完整',
                                          'suggested_fix': '补齐必填字段并保持目标身份不变',
                                          'repairable': True})
        return result
    is_add = str(action or '').strip().lower() == 'add'
    if not case_id and not is_add:
        result.update(decision='LOCAL_REVIEW_REJECTED', reasons=['缺少目标 Case ID'])
        return result
    target = (context.get('target') or {}) if isinstance(context, dict) else {}
    expected_case_id = str(target.get('case_id') or '').strip().upper()
    if (not is_add) and expected_case_id and expected_case_id != case_id:
        result.update(
            decision='LOCAL_REVIEW_REJECTED',
            python_status='PYTHON_REPAIRABLE_FAIL',
            repairable=True,
            reasons=[f'生成目标 Case 与用户目标不一致：期望 {expected_case_id}，实际 {case_id}'],
            validator_feedback={'issue_code': 'TARGET_CASE_ID_MISMATCH',
                                'field_name': 'target_case_id',
                                'actual_value': case_id,
                                'expected_constraint': expected_case_id,
                                'failure_reason': '生成草稿指向了错误的 Case ID',
                                'suggested_fix': '恢复用户指定的目标 Case ID，不修改其他 Case',
                                'repairable': True})
        return result
    expected_requirement_id = str(target.get('requirement_id') or '').strip().upper()
    if expected_requirement_id and expected_requirement_id != result['requirement_id']:
        result.update(
            decision='LOCAL_REVIEW_REJECTED',
            python_status='PYTHON_REPAIRABLE_FAIL',
            repairable=True,
            reasons=['草稿 Requirement 与 Context 不一致'],
            validator_feedback={'issue_code': 'TARGET_REQUIREMENT_MISMATCH',
                                'field_name': 'requirement_id',
                                'actual_value': result['requirement_id'],
                                'expected_constraint': expected_requirement_id,
                                'failure_reason': '生成草稿引用了错误的 Requirement ID',
                                'suggested_fix': '恢复目标 Requirement ID，不改变正式授权范围',
                                'repairable': True})
        return result
    formal = context.get('formal_business') or {}
    if not formal.get('requirement_base'):
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE', reasons=['正式 Requirement Base 缺失'])
        return result
    if formal.get('ac_ref_status') == 'REQUIREMENT_CONFLICT':
        result.update(decision='LOCAL_REVIEW_REJECTED', reasons=['ac_ref 指向其他 Requirement'])
        return result
    if formal.get('ac_ref_status') == 'MISSING' and action != 'add':
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE', reasons=['ac_ref 缺失'])
        return result
    if not formal.get('formal_acs'):
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE', reasons=['Formal AC 缺失'])
        return result
    try:
        from .draft_governance import assess_draft
        governance = assess_draft(case=case, context=context, case_id=case_id,
                                  action=action)
    except Exception as exc:  # noqa: BLE001 - a failed guard must not auto-pass
        result.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                      python_status='PYTHON_TECHNICAL_FAILURE',
                      reasons=[f'Draft governance technical failure: {exc}'])
        return result
    result['governance'] = governance
    if governance.get('blocking'):
        result.update(
            decision='LOCAL_REVIEW_REJECTED',
            python_status='PYTHON_HARD_BLOCK',
            repairable=False,
            reasons=['GOVERNANCE_' + str(item.get('code') or 'BLOCKED')
                     for item in governance['blocking']])
        return result
    if governance.get('warnings'):
        result['governance_warning'] = list(governance['warnings'])
    source_status, source_findings = _source_scan(case, context)
    result['source_status'] = source_status
    result['source_findings'] = source_findings
    if source_status == 'CONFIRMED_CONFLICT':
        result.update(decision='LOCAL_REVIEW_REJECTED',
                      python_status='PYTHON_HARD_BLOCK',
                      reasons=['正式 AC 明确禁止或与当前业务断言冲突'])
        return result
    # Source ambiguity is not a Python rejection: it must reach the independent
    # semantic Reviewer. It remains NEEDS_EVIDENCE even if the Reviewer agrees.
    source_ambiguous = source_status in ('SOURCE_UNRESOLVED', 'SOURCE_TEXT_MATCHED')
    source_safe = source_status in ('SOURCE_VERIFIED', 'NO_NEW_BUSINESS_ASSERTION')
    # ---- 2. Production candidate evidence validator ----
    try:
        from bank_uat.candidate_validation import validate_candidate_with_evidence
        validator_case = dict(case)
        # The Chat draft schema does not expose internal AC attribution; inject
        # only the already-verified Context ac_ref for deterministic validation.
        validator_case['ac_ref'] = str(formal.get('ac_ref') or '')
        validator = validate_candidate_with_evidence(validator_case, [formal['requirement_base']])
        result['validator'] = validator
    except Exception as exc:
        result.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                      python_status='PYTHON_TECHNICAL_FAILURE',
                      reasons=[f'Validator 技术失败：{exc}'])
        return result
    counts = (validator or {}).get('counts') or {}
    validator_needs = int(counts.get('NEEDS_EVIDENCE') or 0) > 0
    result['python_status'] = ('PYTHON_NEEDS_EVIDENCE' if validator_needs
                               else 'PYTHON_PASS' if not int(counts.get('FAIL') or 0)
                               else 'PYTHON_REPAIRABLE_FAIL')
    if int(counts.get('FAIL') or 0) > 0:
        result['validator_feedback'] = {
            'issue_code': 'PYTHON_VALIDATOR_FAIL',
            'repairable': bool(source_safe),
            'counts': counts,
            'case_results': (validator or {}).get('case_results') or [],
            'failure_reason': 'Python Validator 确定性检查 FAIL',
        }
        result.update(decision='LOCAL_REVIEW_REJECTED',
                      reasons=['Python Validator 发现 FAIL'],
                      python_status=('PYTHON_REPAIRABLE_FAIL' if source_safe else 'PYTHON_HARD_BLOCK'),
                      repairable=source_safe)
        return result
    # A Validator NEEDS_EVIDENCE does not suppress the semantic Reviewer when
    # the formal Requirement/AC is available; it remains a final NEEDS_EVIDENCE.
    # ---- 3. Independent production Reviewer, single Case ----
    if reviewer_client is None:
        try:
            from src.llm.client_factory import create_llm_client
            reviewer_client = create_llm_client(
        skill_names=["uat-quality-review", "banking-requirement-guard"],
                language_map=((manifest or {}).get("requirement_languages")
                              or {}),
                backend=str((manifest or {}).get('llm_backend') or 'codebuddy_cli'),
                model=str((manifest or {}).get('model') or ''),
                setting_sources='project')
        except Exception as exc:
            result.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                          python_status='PYTHON_TECHNICAL_FAILURE',
                          reasons=[f'Reviewer Client 技术失败：{exc}'])
            return result
    try:
        from src.review.ai_test_case_reviewer import AITestCaseReviewer
        reviewer = AITestCaseReviewer(reviewer_client, batch_size=1,
                                      max_batch_retries=0, run_id='')
        review = reviewer.review(
            requirements=[_as_requirement(formal['requirement_base'])],
            test_cases=[_as_test_case(case, case_id)],
            changed_test_case_ids=[case_id])
        result['reviewer'] = {
            'passed': bool(review.get('passed')),
            'case_semantics': review.get('case_semantics') or [],
            'issues': review.get('issues') or [],
            'summary': str(review.get('summary') or ''),
            'checkpoint': 'DISABLED_EMPTY_RUN_ID',
        }
    except Exception as exc:
        result.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                      python_status='PYTHON_TECHNICAL_FAILURE',
                      reasons=[f'Reviewer 技术失败：{exc}'])
        return result
    semantics = result['reviewer']['case_semantics'] or []
    target_sem = next((x for x in semantics if str(x.get('test_case_id') or '').upper() == case_id), None)
    if target_sem is None:
        result.update(decision='LOCAL_REVIEW_TECHNICAL_FAILURE',
                      reasons=['Reviewer 未返回目标 Case 的有效语义结论'])
        return result
    status = str((target_sem or {}).get('review_status') or (target_sem or {}).get('status') or '').upper()
    if status == 'DEVIATES':
        # Reviewer semantics are not a Python hard rejection. Keep the draft
        # available for one bounded repair or explicit human review.
        if result.get('python_status') not in ('PYTHON_HARD_BLOCK',):
            result['python_status'] = ('PYTHON_NEEDS_EVIDENCE' if source_ambiguous else 'PYTHON_PASS')
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE',
                      reasons=['Reviewer 判定 DEVIATES；保留问题与证据，需人工确认'],
                      repairable=source_safe,
                      human_review_required=True,
                      reviewer_verdict='DEVIATES')
    elif source_ambiguous:
        result['python_status'] = ('PYTHON_NEEDS_EVIDENCE' if not validator_needs else 'PYTHON_NEEDS_EVIDENCE')
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE',
                      reasons=['来源仍待确认；Reviewer 语义意见已保留，需人工核验'])
    elif validator_needs:
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE',
                      reasons=['Python Validator 需要补充证据'])
    elif status == 'UNCERTAIN' or not result['reviewer']['passed']:
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE',
                      reasons=['Reviewer 未确认 CONFORMS'])
    elif status in ('CONFORMS', ''):
        result.update(decision='LOCAL_REVIEW_PASSED',
                      reasons=['Python Validator 与独立 Reviewer 均通过；仍需人工保存'])
    else:
        result.update(decision='LOCAL_REVIEW_NEEDS_EVIDENCE',
                      reasons=[f'Reviewer 状态 {status} 需人工确认'])
    return result
