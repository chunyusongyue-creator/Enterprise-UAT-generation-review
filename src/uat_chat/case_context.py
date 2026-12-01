"""Read-only Case-level context for human-approved Chat regeneration.

This module never mutates a Run, never calls a model, and never promotes chat,
historical evidence, enhanced fields, or another Requirement's AC into formal
business authority.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def _read_json(path: Path):
    try:
        if path.is_file() and not path.is_symlink():
            return json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        return None
    return None


def _rows(payload):
    if isinstance(payload, dict):
        values = payload.get('requirements')
        if isinstance(values, list):
            return [x for x in values if isinstance(x, dict)]
        return [payload] if payload.get('requirement_id') else []
    return [x for x in payload if isinstance(x, dict)] if isinstance(payload, list) else []


def _requirement_id(item):
    return str(item.get('requirement_id') or item.get('id') or '').strip().upper()


def _acs(item):
    values = item.get('acceptance_criteria') if isinstance(item, dict) else None
    if not isinstance(values, list):
        return []
    return [str(x).strip() for x in values if str(x).strip()]


def _case_hash(row):
    relevant = {str(k): v for k, v in row.items()
                if str(k) not in {'_选择', '_selected', '选择'}}
    return hashlib.sha256(json.dumps(relevant, ensure_ascii=False,
                                     sort_keys=True, default=str).encode('utf-8')).hexdigest()


def _case_id(row):
    return str(row.get('Test Case ID') or row.get('case_id') or row.get('test_case_id') or '').strip().upper()


def _requirement_of(row):
    return str(row.get('Requirement ID') or row.get('requirement_id') or '').strip().upper()


def _claim_map(payload):
    result = {}
    records = payload.get('records') if isinstance(payload, dict) else None
    if isinstance(records, list):
        for item in records:
            if isinstance(item, dict) and item.get('case_id'):
                result[str(item['case_id']).strip().upper()] = item
    return result


def _evidence_case(payload, case_id, stage):
    if not isinstance(payload, dict):
        return None
    stage_doc = payload.get(stage)
    values = stage_doc.get('case_results') if isinstance(stage_doc, dict) else None
    if isinstance(values, list):
        for item in values:
            if isinstance(item, dict) and str(item.get('case_id') or '').strip().upper() == case_id:
                return item
    return None


def build_case_context(*, run_dir, manifest, case_id='', requirement_id='',
                       workspace_rows=None, user_text='', history=None,
                       model='', version=''):
    """Build a compact, authority-labelled package for ONE target Case."""
    run_dir = Path(run_dir).resolve()
    manifest = manifest if isinstance(manifest, dict) else {}
    case_id = str(case_id or '').strip().upper()
    rows = [dict(x) for x in (workspace_rows or []) if isinstance(x, dict)]
    target = None
    if case_id:
        target = next((x for x in rows if _case_id(x) == case_id), None)
        if target is None:
            raise ValueError(f'目标 Case {case_id} 不在当前工作区。')
    req_id = str(requirement_id or ( _requirement_of(target) if target else '')).strip().upper()
    root = run_dir / 'bank_v1'
    base_doc = _read_json(run_dir / 'Requirements_Base.json')
    enhanced_doc = _read_json(run_dir / 'Requirements_Enhanced.json')
    base_reqs = _rows(base_doc)
    enhanced_reqs = _rows(enhanced_doc)
    base_req = next((x for x in base_reqs if _requirement_id(x) == req_id), None)
    enhanced_req = next((x for x in enhanced_reqs if _requirement_id(x) == req_id), None)
    if target and req_id and _requirement_of(target) != req_id:
        raise ValueError(f'目标 Case {case_id} 的 Requirement { _requirement_of(target)} 与上下文 {req_id} 不一致。')
    missing, warnings = [], []
    if not isinstance(manifest, dict) or not manifest:
        missing.append('RUN_MANIFEST')
    if target is None:
        missing.append('TARGET_CASE')
    if base_req is None:
        missing.append('FORMAL_REQUIREMENT_BASE')
    if req_id and base_req is None:
        warnings.append('正式 Requirement Base 中找不到目标 Requirement；不得用 Enhanced 代替正式事实。')
    base_acs = _acs(base_req) if base_req else []
    enhanced_acs = _acs(enhanced_req) if enhanced_req else []
    if enhanced_reqs and base_req and enhanced_acs != base_acs:
        warnings.append('ENHANCED_FORMAL_AC_MISMATCH：Enhanced 的 AC 与正式 Base 不一致；正式依据只使用 Base。')
    # Formal AC stable identity: prefer Generator claims; otherwise derive a
    # transparent ID from the formal Base list (never invent a new AC text).
    claims_doc = _read_json(root / 'generator_ac_claims.json')
    claims_map = _claim_map(claims_doc)
    claim = claims_map.get(case_id) if case_id else None
    ac_ref_doc = _read_json(root / 'ac_ref.json')
    ac_ref_entry = (ac_ref_doc.get('cases', {}).get(case_id)
                    if isinstance(ac_ref_doc, dict) and isinstance(ac_ref_doc.get('cases'), dict)
                    else None)
    ac_ref = str((ac_ref_entry or {}).get('ac_ref') or '')
    ac_ref_rid = str((ac_ref_entry or {}).get('requirement_id') or '').strip().upper()
    ac_ref_status = 'MISSING'
    if ac_ref_entry:
        ac_ref_status = 'VALID' if (not ac_ref_rid or ac_ref_rid == req_id) else 'REQUIREMENT_CONFLICT'
        if ac_ref_status != 'VALID':
            warnings.append(f'AC_REF_REQUIREMENT_CONFLICT：ac_ref 指向 {ac_ref_rid}，目标 Case 属于 {req_id}。')
    if not ac_ref_entry:
        missing.append('CASE_AC_REF')
    formal_acs = []
    if claim and isinstance(claim.get('claims'), list):
        for item in claim['claims']:
            if not isinstance(item, dict):
                continue
            formal_acs.append({
                'ac_id': str(item.get('ac_id') or ''),
                'source_text': str(item.get('source_text') or ''),
                'source_digest': str(item.get('source_digest') or ''),
                'requirement_id': str(item.get('requirement_id') or ''),
                'authority': 'FORMAL_AC_GENERATOR_CLAIM',
                'semantic_status': str(item.get('semantic_status') or ''),
            })
    if not formal_acs:
        for index, text in enumerate(base_acs, 1):
            formal_acs.append({
                'ac_id': f'{req_id}::AC:{index}',
                'source_text': text,
                'source_digest': hashlib.sha256(text.encode('utf-8')).hexdigest(),
                'requirement_id': req_id,
                'authority': 'FORMAL_AC_DERIVED_FROM_BASE_LIST',
                'semantic_status': 'PENDING_INDEPENDENT_REVIEW',
            })
        if base_req is not None:
            missing.append('FORMAL_AC_STABLE_SOURCE_ID')
    # Approved clarifications: only explicitly confirmed items are authoritative.
    clar_doc = _read_json(root / 'approved_clarifications.json')
    clar_items = clar_doc.get('items') if isinstance(clar_doc, dict) else None
    approved = []
    for item in clar_items or []:
        if not isinstance(item, dict):
            continue
        if str(item.get('requirement_id') or '').strip().upper() != req_id:
            continue
        if item.get('confirmed') is not True:
            continue
        approved.append({
            'question_id': str(item.get('question_id') or ''),
            'requirement_id': req_id,
            'question': str(item.get('question') or ''),
            'answer': str(item.get('answer') or ''),
            'source_quote': str(item.get('source_quote') or ''),
            'authority': 'APPROVED_CLARIFICATION',
        })
    if not approved:
        missing.append('APPROVED_CLARIFICATION')
    # Evidence is historical/reference only, never proof for the new draft.
    evidence_doc = _read_json(root / 'case_evidence.json')
    evidence = _evidence_case(evidence_doc, case_id, 'final') or _evidence_case(evidence_doc, case_id, 'initial') if case_id else None
    evidence_summary = None
    if evidence:
        evidence_summary = {
            'case_id': case_id,
            'status': str(evidence.get('status') or ''),
            'provenance': str(evidence.get('evidence_provenance') or ''),
            'acceptance_criterion_id': evidence.get('acceptance_criterion_id'),
            'evidence_quote': str(evidence.get('evidence_quote') or ''),
            'candidate_quote': str((evidence.get('evidence') or {}).get('candidate_quote') or '')[:1200],
            'authority': 'HISTORICAL_EVIDENCE_REFERENCE_ONLY',
            'not_current_validation': True,
        }
    else:
        missing.append('CASE_EVIDENCE')
    # Version check against the Generator's declared case hash.
    current_hash = _case_hash(target) if target else ''
    claim_hash = str((claim or {}).get('case_content_sha256') or '')
    evidence_version = 'UNKNOWN'
    if claim_hash:
        evidence_version = 'MATCH' if claim_hash == current_hash else 'MISMATCH'
        if evidence_version == 'MISMATCH':
            warnings.append('CASE_EVIDENCE_VERSION_MISMATCH：当前 Case 已变化，旧声明/Evidence 只能作为历史参考。')
    elif evidence_summary:
        evidence_version = 'UNVERIFIED_NO_CASE_HASH'
    # Historical Reviewer / Validator state.
    sem_doc = _read_json(root / 'reviewer_semantics.json')
    sem_cases = sem_doc.get('cases') if isinstance(sem_doc, dict) else None
    sem_entry = sem_cases.get(case_id) if isinstance(sem_cases, dict) and case_id else None
    historical_review = {
        'workspace_review_status': str((target or {}).get('Review Status') or (target or {}).get('review_status') or ''),
        'reviewer_semantics': (sem_entry if isinstance(sem_entry, dict) else None),
        'authority': 'HISTORICAL_STATUS_REFERENCE_ONLY',
    }
    # ---- Human-saved history / accepted edit methods (Run-local, read-only) ----
    def _case_value(row, keys):
        for key in keys:
            if isinstance(row, dict) and key in row:
                return row.get(key)
        return None

    def _row_as_case(row):
        if not isinstance(row, dict):
            return None
        return {
            'requirement_id': str(_case_value(row, ('Requirement ID','requirement_id')) or '').strip().upper(),
            'scenario': str(_case_value(row, ('Scenario','scenario')) or ''),
            'preconditions': _case_value(row, ('Preconditions','preconditions')),
            'test_data': str(_case_value(row, ('Test Data','test_data')) or ''),
            'test_steps': _case_value(row, ('Test Steps','steps','test_steps')),
            'expected_result': str(_case_value(row, ('Expected Result','expected','expected_result')) or ''),
            'test_type': str(_case_value(row, ('Test Type','test_type')) or ''),
            'priority': str(_case_value(row, ('Priority','priority')) or ''),
        }

    def _case_sha(value):
        if not isinstance(value, dict):
            return ''
        keys = ('requirement_id','scenario','preconditions','test_data',
                'test_steps','expected_result','test_type','priority')
        return hashlib.sha256(json.dumps(
            {k: value.get(k) for k in keys}, ensure_ascii=False,
            sort_keys=True, default=str).encode('utf-8')).hexdigest()

    accepted_revisions = []
    excluded_unaccepted = []
    accepted_questions = set()
    excluded_questions = set()
    try:
        if case_id and (run_dir / 'uat_chat' / 'chat_history.db').is_file():
            from . import memory as _chat_memory
            proposals = _chat_memory.list_proposals(run_dir, limit=500)
            for proposal in proposals:
                if str(proposal.get('target_case_id') or '').strip().upper() != case_id:
                    continue
                status = str(proposal.get('status') or '').lower()
                question = str(proposal.get('question') or '')
                if status == 'saved':
                    accepted_questions.add(question)
                    before = _row_as_case(proposal.get('before'))
                    after = proposal.get('case') if isinstance(proposal.get('case'), dict) else None
                    changed = []
                    if before and after:
                        for field, key in (('scenario','scenario'), ('test_data','test_data'),
                                           ('test_steps','test_steps'), ('expected_result','expected_result'),
                                           ('test_type','test_type'), ('priority','priority'),
                                           ('preconditions','preconditions')):
                            if before.get(key) != after.get(key):
                                changed.append(field)
                    accepted_revisions.append({
                        'proposal_id': str(proposal.get('id') or ''),
                        'question': question,
                        'status': 'SAVED_BY_HUMAN',
                        'changed_fields': changed,
                        'before_sha256': _case_sha(before),
                        'after_sha256': _case_sha(after),
                        'saved_case_id': str(proposal.get('saved_case_id') or ''),
                        'created_at': str(proposal.get('created_at') or ''),
                    })
                elif status in {'draft','pending','discarded','reverted'}:
                    excluded_questions.add(question)
                    excluded_unaccepted.append({
                        'proposal_id': str(proposal.get('id') or ''),
                        'status': status.upper(),
                        'question': question,
                        'authority': 'UNACCEPTED_NOT_ACCEPTED_REFERENCE',
                    })
            revisions = _chat_memory.list_revisions(run_dir, case_id=case_id, limit=200)
        else:
            revisions = []
    except Exception as exc:
        revisions = []
        warnings.append(f'HUMAN_HISTORY_READ_WARNING：{exc}')
    accepted_revisions.sort(key=lambda x: x.get('created_at') or '')
    excluded_unaccepted = excluded_unaccepted[-20:]
    # The latest *saved workspace row* is the only edit baseline.
    current_saved_case = target
    accepted_edit_patterns = []
    for item in accepted_revisions[-5:]:
        accepted_edit_patterns.append({
            'changed_fields': item['changed_fields'],
            'instruction': item['question'],
            'authority': 'ACCEPTED_EDIT_PATTERN_AUXILIARY',
            'before_sha256': item['before_sha256'],
            'after_sha256': item['after_sha256'],
        })
    # No dedicated HUMAN_VERIFIED state exists in the production schema.
    human_verification = {
        'status': 'NOT_IMPLEMENTED',
        'last_human_verified_case': None,
        'note': '人工保存只表示保存，不自动等于人工核验通过。',
    }
    filtered_history = []
    for message in list(history or []):
        if not isinstance(message, dict):
            continue
        content = str(message.get('content') or '')
        if message.get('role') == 'user' and content in excluded_questions and content not in accepted_questions:
            continue
        filtered_history.append(message)
    # Original Generator context: reuse only Run-local, already-recorded context
    # references. The batch text itself is not persisted, so do not invent it.
    original_context = {
        'source_files': [],
        'attached_batch_selected_ids': [],
        'context_text_available': False,
        'authority': 'CONTEXT_REFERENCE_ONLY_NOT_FORMAL_BUSINESS_FACT',
        'risk_hints': [],
    }
    gc_doc = _read_json(root / 'generator_context.json')
    if isinstance(gc_doc, dict):
        original_context['source_files'].append('bank_v1/generator_context.json')
        for batch in gc_doc.get('batches') or []:
            if not isinstance(batch, dict) or not batch.get('attached'):
                continue
            ids = [str(x).strip().upper() for x in (batch.get('target_requirement_ids') or [])]
            if not ids or req_id in ids:
                original_context['attached_batch_selected_ids'].extend(
                    str(x) for x in (batch.get('selected_ids') or []))
        original_context['attached_batch_selected_ids'] = sorted({
            str(x) for x in original_context['attached_batch_selected_ids']
            if req_id and str(x).upper().startswith(req_id + '::')
        })[:40]
    if (root / 'generator_ac_claims.json').is_file():
        original_context['source_files'].append('bank_v1/generator_ac_claims.json')
    if (root / 'ac_ref.json').is_file():
        original_context['source_files'].append('bank_v1/ac_ref.json')
    if (root / 'requirement_gaps_v2.json').is_file():
        original_context['source_files'].append('bank_v1/requirement_gaps_v2.json')
    # Static risk catalogue is explicitly risk-only and is never a rule source.
    try:
        from bank_uat.knowledge import load_knowledge
        knowledge = load_knowledge()
        original_context['risk_hints'] = [
            {'rule_id': str(x.get('rule_id') or x.get('id') or ''),
             'risk_category': str(x.get('risk_category') or x.get('category') or ''),
             'authority': 'RISK_HINT_ONLY'}
            for x in (knowledge.get('risk_patterns') or [])[:10]
        ]
    except Exception:
        pass

    # Related cases in same Requirement, compact only.
    related = [
        {'case_id': _case_id(x), 'scenario': str(x.get('Scenario') or x.get('scenario') or '')[:300]}
        for x in rows if _requirement_of(x) == req_id and _case_id(x) != case_id
    ]
    related_cases_full = []
    for x in rows:
        if _requirement_of(x) != req_id or _case_id(x) == case_id:
            continue
        related_cases_full.append({
            'case_id': _case_id(x),
            'requirement_id': _requirement_of(x),
            'scenario': str(x.get('Scenario') or x.get('scenario') or ''),
            'preconditions': x.get('Preconditions') or x.get('preconditions') or [],
            'test_data': str(x.get('Test Data') or x.get('test_data') or ''),
            'test_steps': x.get('Test Steps') or x.get('steps') or x.get('test_steps') or [],
            'expected_result': str(x.get('Expected Result') or x.get('expected') or x.get('expected_result') or ''),
            'test_type': str(x.get('Test Type') or x.get('test_type') or ''),
            'priority': str(x.get('Priority') or x.get('priority') or ''),
        })
    try:
        from uat_services import workspace_supplements as _supplements
        workspace_supplement_items = _supplements.list_for_requirement(
            str(manifest.get('run_id') or ''), req_id)
    except Exception:  # noqa: BLE001
        workspace_supplement_items = []
    # Requirement gaps (if any) are read-only references.
    gaps_doc = _read_json(root / 'requirement_gaps_v2.json')
    gaps = []
    if isinstance(gaps_doc, dict):
        raw_gaps = gaps_doc.get('gaps') or gaps_doc.get('requirement_gaps') or []
        if isinstance(raw_gaps, list):
            for item in raw_gaps:
                if isinstance(item, dict) and str(item.get('requirement_id') or '').strip().upper() == req_id:
                    gaps.append({k: item.get(k) for k in ('gap_id','requirement_id','gap_scope','reason','status') if k in item})
    if not gaps_doc:
        missing.append('REQUIREMENT_GAP_FILE')
    return {
        'schema_version': 'BANK_UAT_CASE_CONTEXT_V1',
        'run': {
            'run_id': str(manifest.get('run_id') or ''),
            'model': str(model or manifest.get('model') or ''),
            'generator_prompt_version': str(version or manifest.get('generator_prompt_version') or ''),
        },
        'target': {
            'case_id': case_id,
            'requirement_id': req_id,
            'workspace_case_sha256': current_hash,
            'case': target,
        },
        'authority_order': [
            'FORMAL_REQUIREMENT_BASE',
            'FORMAL_AC',
            'APPROVED_CLARIFICATION',
            'CURRENT_CASE',
            'HISTORICAL_EVIDENCE_REFERENCE_ONLY',
            'USER_REQUEST',
            'RECENT_CHAT_CONTEXT',
        ],
        'formal_business': {
            'requirement_base': base_req,
            'formal_acs': formal_acs,
            'ac_ref': ac_ref,
            'ac_ref_requirement_id': ac_ref_rid,
            'ac_ref_status': ac_ref_status,
            'authority': 'FORMAL_BUSINESS_FACT',
        },
        'approved_clarifications': approved,
        'enhanced_requirement_auxiliary': {
            'requirement': enhanced_req,
            'authority': 'AUXILIARY_ONLY_NOT_FORMAL_SOURCE',
            'formal_ac_mismatch': bool(enhanced_reqs and base_req and enhanced_acs != base_acs),
        },
        'historical_evidence': evidence_summary,
        'evidence_version_check': evidence_version,
        'historical_review': historical_review,
        'related_cases': related,
        'related_cases_full': related_cases_full,
        'workspace_supplements': workspace_supplement_items,
        'current_saved_case': current_saved_case,
        'accepted_revision_history': accepted_revisions[-20:],
        'accepted_edit_patterns': accepted_edit_patterns,
        'last_human_verified_case': human_verification['last_human_verified_case'],
        'human_verification': human_verification,
        'excluded_unaccepted_proposals': excluded_unaccepted,
        'relevant_original_generator_context': original_context,
        'requirement_gaps': gaps,
        'user_request': str(user_text or ''),
        'recent_chat_history': filtered_history[-4:],
        'missing': sorted(set(missing)),
        'warnings': warnings,
        'risk_hint_only': 'Banking domain knowledge may suggest risks but MUST NOT become formal fact.',
    }
