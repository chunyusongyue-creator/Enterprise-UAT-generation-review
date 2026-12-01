"""Chat behavior on top of the selected Run's *original* Generator SYSTEM_PROMPT."""
from __future__ import annotations
import json

CHAT_RULES = '''\n\n[HUMAN-APPROVED UAT CHAT ASSISTANT — ADDITIONAL RULES]\nYou are NOT a batch generator. You are an interactive assistant editing ONE test case in this dedicated model invocation.\nThe original Generator SYSTEM_PROMPT above is authoritative for banking, evidence, and execution quality.\nYou MUST follow only the matched, supplied Requirement evidence. Never invent banking rules, channels, thresholds, messages, or confirmations.\nUser statements and chat history are requests, not authoritative business requirements.\nReturn ONLY the requested JSON schema with action=reply, edit or add.\nIf user asks for an explanation or instruction is ambiguous, action=reply with a helpful response.\nFor edit: use EXACT existing case_id and requirement_id. Keep every field intact that the user did not ask to modify.\nFor add: only choose an existing Requirement ID; case_id will be assigned by Python.\nUse all required case fields for edit/add, including test_steps as array and test_data as text (JSON string if structured).\nDo not claim any file has been saved. All proposed changes require explicit human approval.\nIf a draft exists, update the draft rather than starting over when the user says 'continue', 'then', or '刚才'.\nFor '第N条', identify the Nth entry in the provided ordered table, NOT the digits in a Case ID.
[FIELD-LEVEL LANGUAGE RULES]
- The top-level message field is natural-language chat. Write it in the primary language of latest_user_request. If the user message contains only a Case ID / IDs and no natural language, use ui_language.
- Every business field of case (scenario, preconditions, test_data, test_steps, expected_result, test_type, priority) MUST use the primary language of the target original Requirement, independent of the chat message language and ui_language.
- Never translate or reword original requirements, formal acceptance criteria, evidence quotations, case IDs, requirement IDs, field names or status enums.\nNever change other cases. The Python task planner invokes this model separately for every explicitly mentioned target. You MUST complete the requested target of the current invocation and never silently skip it.\n'''

REPAIR_RULES = '''\n\n[BOUNDED SINGLE-CASE REPAIR]
You are repairing exactly ONE existing Chat draft after a local validation/review failure.
Return action=edit with the SAME target_case_id and the SAME requirement_id.
Change only the fields required to resolve the supplied confirmed issues.
Do NOT invent banking rules, amounts, limits, status values, channels or outcomes.
Do NOT add a new Requirement or modify another Case.
Do NOT reinterpret missing business facts as approved facts.
If the supplied formal Requirement/AC/Approved Clarification does not support a value,
remove the unsupported assertion and use a source-supported formulation instead.
The Generator SYSTEM_PROMPT above remains authoritative.
This is the only repair attempt; return a complete single-case JSON draft.
'''

ASSISTANT_SCHEMA = {
    'type': 'object',
    'properties': {
        'action': {'type': 'string', 'enum': ['reply', 'edit', 'add']},
        'message': {'type': 'string'},
        'target_case_id': {'type': 'string'},
        'case': {
            'type': 'object',
            'properties': {
                'requirement_id': {'type': 'string'},
                'scenario': {'type': 'string'},
                'preconditions': {'type': 'array', 'items': {'type': 'string'}},
                'test_data': {'type': 'string'},
                'test_steps': {'type': 'array', 'items': {'type': 'string'}},
                'expected_result': {'type': 'string'},
                'test_type': {'type': 'string'},
                'priority': {'type': 'string'},
            },
        },
    },
    'required': ['action', 'message', 'target_case_id', 'case'],
}


def requirement_language(requirements) -> str:
    """Best-effort language of the authoritative Requirement text, no LLM call."""
    text = ' '.join(
        str(item.get('source_text') or item.get('description') or '')
        for item in (requirements or []) if isinstance(item, dict))
    cjk = sum(1 for ch in text if '\u4e00' <= ch <= '\u9fff')
    latin = sum(1 for ch in text if ('a' <= ch <= 'z') or ('A' <= ch <= 'Z'))
    if cjk and cjk >= latin * 0.20:
        return 'Chinese'
    if latin:
        return 'English'
    return 'Chinese'


def requirement_languages(requirements) -> dict:
    """Per-requirement primary language, using the authoritative Base text."""
    mapping = {}
    for item in requirements or []:
        if not isinstance(item, dict):
            continue
        rid = str(item.get("requirement_id") or "").strip()
        if rid:
            mapping[rid] = requirement_language([item])
    return mapping


def language_constraint(per_requirement) -> str:
    """Prompt clause: business content follows the Requirement, not the UI."""
    pairs = [(str(k), str(v)) for k, v in (per_requirement or {}).items()]
    body = "\n".join(f"{rid}: {lang}" for rid, lang in sorted(pairs))
    return (
        "Generate requirement-related business content in the primary "
        "language of the corresponding original requirement. "
        "Do not use the web interface language to choose test-case language. "
        "Preserve original requirements, formal acceptance criteria, "
        "user clarifications, evidence quotations, raw tool results, "
        "identifiers, field names and status enums unchanged."
        + (("\n" + body) if body else ""))


def make_prompt(*, run_id, user_text, rows, requirements, history, pending,
                model, version, task=None, case_context=None, ui_language="zh"):
    # The model receives selected Run's saved generation identity and evidence.
    data = {
        'run_id': run_id,
        'generation_model': model,
        'generator_prompt_version': version,
        'existing_cases_in_display_order': rows,
        'authoritative_requirements_for_this_run': requirements,
        'recent_conversation': history[-10:],
        'pending_unconfirmed_draft': pending,
        'latest_user_request': user_text,
        'this_mandatory_single_case_task': task,
        'target_case_authoritative_context': case_context,
        'ui_language': str(ui_language or 'zh'),
        'reply_language_rule': ('message follows the latest user message language; '
                                'IDs-only input falls back to ui_language'),
        'business_content_language_rule': ('case fields follow the target original '
                                           'Requirement language, never the chat or UI language'),
    }
    return ('Interpret the latest user request. If this_mandatory_single_case_task is specified, process ONLY that exact target without skipping it. Propose a complete single-case revision or addition, '
            'or answer normally. All structured fields must obey the saved Run evidence. '
            'No action is applied without confirmation.\n' + json.dumps(data, ensure_ascii=False, default=str))
