"""One bounded single-Case business repair for Chat.
Never creates another Generator/Reviewer and never runs the main Pipeline.
"""
from __future__ import annotations

import json

from .prompts import ASSISTANT_SCHEMA, REPAIR_RULES


def repair_chat_draft(*, client, generator_prompt, manifest, context, case,
                      case_id, review, user_text, history):
    """Make at most one repair request using the existing Generator client."""
    payload = {
        'run_id': str((manifest or {}).get('run_id') or ''),
        'model': str((manifest or {}).get('model') or ''),
        'generator_prompt_version': str((manifest or {}).get('generator_prompt_version') or ''),
        'target_case_id': str(case_id or ''),
        'target_requirement_id': str((case or {}).get('requirement_id') or ''),
        'current_draft': case,
        'original_user_request': str(user_text or ''),
        'formal_business': (context or {}).get('formal_business') or {},
        'approved_clarifications': (context or {}).get('approved_clarifications') or [],
        'accepted_edit_patterns': (context or {}).get('accepted_edit_patterns') or [],
        'current_saved_case': (context or {}).get('current_saved_case'),
        'workspace_case_sha256': ((context or {}).get('target') or {}).get('workspace_case_sha256'),
        'confirmed_issues': {
            'decision': (review or {}).get('decision'),
            'reasons': (review or {}).get('reasons') or [],
            'validator': (review or {}).get('validator'),
            'validator_feedback': (review or {}).get('validator_feedback'),
            'reviewer': (review or {}).get('reviewer'),
            'source_status': (review or {}).get('source_status'),
            'source_findings': (review or {}).get('source_findings') or [],
        },
        'allowed_change_scope': [
            'scenario', 'preconditions', 'test_data', 'test_steps',
            'expected_result', 'test_type', 'priority',
        ],
        'recent_chat_history': list(history or [])[-2:],
    }
    prompt = ('Return ONE repaired edit JSON object for exactly this Case. '
              'Use only supplied formal evidence. ' +
              json.dumps(payload, ensure_ascii=False, default=str))
    previous_system = getattr(client, 'system_prompt', None)
    try:
        # Reuse the same Generator client/model; only the added repair rules
        # differ for this one bounded request.
        if previous_system is not None:
            client.system_prompt = generator_prompt + REPAIR_RULES
        result = client.generate_structured(prompt, ASSISTANT_SCHEMA)
    finally:
        if previous_system is not None:
            client.system_prompt = previous_system
    if not isinstance(result, dict):
        raise RuntimeError('Repair 返回非 JSON 对象。')
    if str(result.get('action') or '').lower() != 'edit':
        raise RuntimeError('Repair 返回了非 edit 操作。')
    if str(result.get('target_case_id') or '').strip().upper() != str(case_id).strip().upper():
        raise RuntimeError('Repair 返回了未指定的 Case ID。')
    return result
