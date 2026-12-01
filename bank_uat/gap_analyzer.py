"""Deterministic Requirement Gap Analyzer (no LLM, no network).

Inserted between Python requirement extraction and the full AI enhancement.
It answers ONE question per requirement:

    "Can a tester write a definite Expected Result in the Excel, and run the
     test, with a very small chance of a Requirement Gap?"

If yes, ask nothing. If no, emit a *question* with a verbatim source quote.
It never invents business answers, defaults or bank rules: the only permitted
output is a clarification question plus its evidence.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

SCHEMA_VERSION = "BANK_V1_GAP_ANALYZER_V1"

# How many questions a single requirement may generate.
# AC testability: an AC that depends on "duplicate request" needs a formally
# defined identification rule somewhere in the requirement. This is a general
# check, not a per-Requirement exception.
_REPEAT_TRIGGER = re.compile(
    r"duplicate|重复|idempoten|重试|retry", re.I)
_IDENTIFICATION_DEFINED = re.compile(
    r"request\s*id|idempotency|幂等|唯一标识|唯一键|唯一编号|identifier|dedup|去重",
    re.I)

MAX_QUESTIONS_PER_REQUIREMENT = 3

_ID_FIELDS = ("requirement_id", "Requirement ID", "编号", "需求编号", "id", "ID")
_TEXT_FIELDS = ("source_text", "description", "content", "requirement_text",
                "business_rules", "title")

# --- Language-agnostic-ish markers -----------------------------------------
_TRIGGER = re.compile(
    r"\b(?:given|when|while|if|once|after|before|upon)\b"
    r"|若|如果|当|一旦|在.{0,12}时|发起|提交|触发", re.I)

# 允许词形变化：fails / failed / reversal / completed 等都要算命中。
_OBSERVABLE = re.compile(
    r"\b(?:shall|should|must|will|return\w*|respond\w*|reject\w*|accept\w*|allow\w*|"
    r"deny|denies|display\w*|show\w*|appear\w*|status|mark\w*|remain\w*|block\w*|"
    r"fail\w*|success\w*|pending|complet\w*|revers\w*|record\w*|notif\w*)\b"
    r"|必须|应|需要|返回|提示|显示|拒绝|允许|成功|失败|状态|标记|保持|不得|不能|"
    r"记录|通知", re.I)

_EXCEPTION = re.compile(
    r"\b(?:fail\w*|error\w*|timeout\w*|timed out|exception\w*|retr(?:y|ies)|"
    r"duplicate\w*|reject\w*|decline\w*|cancel\w*|insufficient|invalid)\b"
    r"|失败|异常|超时|错误|重试|重复|拒绝|取消|不足|无效|冲正|回退", re.I)

_ROLE = re.compile(r"\b(?:customer|user|operator|admin|system|provider|merchant)\b"
                   r"|客户|用户|操作员|柜员|管理员|系统|供应商|商户", re.I)

# A concrete bound the tests can exercise: amount / time limit / count.
_PARAM = re.compile(
    r"(?:最低|最高|不超过|不少于|至少|至多|上限|下限|人民币|RMB|CNY|¥|￥)\s*[\d,]+(?:\.\d+)?"
    r"|\b(?:at least|at most|no more than|minimum|maximum|within)\b"
    r"[\s\S]{0,12}?([\d,]+(?:\.\d+)?)"
    r"|(\d{1,3}(?:,\d{3})+|\d+)\s*(?:元|块|天|小时|分钟|秒|次|days?|hours?|minutes?|seconds?)",
    re.I)

# Contradiction probes: one clause forbids an action while another allows it.
# Negated forms ("must not allow", "不允许") must NOT count as permission.
_FORBID = re.compile(r"不得|禁止|不允许|不能|must not|shall not|may not|forbidden", re.I)
_ALLOW = re.compile(
    r"(?<!not )(?<!n't )\b(?:allow|allows|allowed|may|permitted)\b"
    r"|(?<!不)允许|可以",
    re.I)

_CLAUSE_SPLIT = re.compile(r"[。；;.!?！？\n]+")

_NOTIFICATION = re.compile(r"通知|notif(?:y|ication)|alert|message", re.I)
_NOTIFICATION_CHANNEL = re.compile(
    r"短信|邮件|推送|站内|APP|应用内|微信|电话|SMS|e-?mail|push|in-app|notification channel",
    re.I)
_NOTIFICATION_TIMING = re.compile(
    r"秒|分钟|小时|立即|实时|即时|时限|within\s+\d+|immediately|real[- ]?time|"
    r"seconds?|minutes?|hours?|deadline", re.I)
_NOTIFICATION_CONTENT = re.compile(
    r"通知内容|消息内容|包含|金额|交易号|详情|格式|content|message|details|amount|reference",
    re.I)


def _first_text(item: dict) -> str:
    """Requirement prose + its acceptance criteria, used for testability only.

    A user-story description such as "As a customer I want to transfer money"
    carries no observable outcome, but its acceptance_criteria usually do. Both
    belong to the same requirement, so the analyser must read them together —
    otherwise a complete requirement would be needlessly questioned.
    """
    primary = ""
    for key in _TEXT_FIELDS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            primary = value.strip()
            break
    parts = [primary] if primary else []
    for key in ("title", "description", "business_rules", "acceptance_criteria",
                "Acceptance Criteria", "验收标准"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            if value.strip() not in parts:
                parts.append(value.strip())
        elif isinstance(value, list):
            for entry in value:
                text = (str(entry.get("text") or "") if isinstance(entry, dict)
                        else str(entry or "")).strip()
                if text and text not in parts:
                    parts.append(text)
    return "\n".join(parts)


def _requirement_id(item: dict) -> str:
    for key in _ID_FIELDS:
        value = item.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _quote_for(text: str, pattern: re.Pattern) -> str:
    """Return the verbatim clause that triggered the check (never paraphrased)."""
    for clause in _CLAUSE_SPLIT.split(text):
        clause = clause.strip()
        if clause and pattern.search(clause):
            return clause[:600]
    return ""


def _question_id(rid: str, gap_type: str, quote: str) -> str:
    digest = hashlib.sha256((rid + "|" + gap_type + "|" + quote).encode("utf-8")).hexdigest()
    return "GAP-" + digest[:12]


_GAP_TEXT = {
    "NO_OBSERVABLE_OUTCOME": (
        "这条需求没有写明可观察的预期结果（成功/失败/状态/返回内容），"
        "测试人员无法在 Expected Result 栏写出确定值。请问系统应当表现出什么可观察结果？",
        "blocking"),
    "NO_TRIGGER_CONDITION": (
        "这条需求没有写明触发条件（在什么前提/操作下发生），"
        "无法确定用例的前置条件。请问这条规则在什么场景下触发？",
        "blocking"),
    "NO_BOUNDARY_VALUE": (
        "这条需求提到限额/时限/次数等约束，但没有给出具体数值，无法设计边界用例。"
        "请问该约束的具体数值与单位是什么？",
        "blocking"),
    "NO_EXCEPTION_HANDLING": (
        "这条需求描述了正常路径，但没有说明失败/异常时系统应如何处理，"
        "无法写出异常场景的预期结果。请问异常时的处理方式是什么？",
        "advisory"),
    "AMBIGUOUS_ACTOR": (
        "这条需求没有明确主体（客户/柜员/系统/外部机构），"
        "无法确定由谁执行、由谁观察。请问该规则适用于哪个主体？",
        "advisory"),
    "CONFLICT_NEEDS_RESOLUTION": (
        "这条需求对同一动作同时出现“禁止”和“允许”的表述，条款存在冲突，"
        "必须先由业务人员确认哪一条为准，否则无法确定预期结果。",
        "blocking"),
    "NOTIFICATION_CHANNEL_UNDEFINED": (
        "原始需求要求发送交易通知，但没有规定通知渠道（短信/邮件/推送等）。"
        "该缺失不影响已有通知 AC 的用例生成，但会影响实际执行与观察方式。",
        "advisory"),
    "NOTIFICATION_TIMING_UNDEFINED": (
        "原始需求要求发送交易通知，但没有规定发送或到达时限。"
        "该缺失不应被 AI 自行补造为具体秒数/分钟数，需由业务补充或作为执行准备事项。",
        "advisory"),
    "NOTIFICATION_CONTENT_UNDEFINED": (
        "原始需求要求发送交易通知，但没有规定通知内容或格式。"
        "该缺失不应由 AI 自行编造，需记录为 Requirement Gap。",
        "advisory"),
}

_BLOCKING = {"blocking"}


def analyze_requirement(item: dict) -> dict:
    """Analyse ONE requirement; returns gaps plus a testability verdict."""
    rid = _requirement_id(item)
    text = _first_text(item)
    gaps: list[dict] = []

    def add(gap_type: str, severity: str) -> None:
        message, default_severity = _GAP_TEXT[gap_type]
        quote = _quote_for(text, {
            "NO_OBSERVABLE_OUTCOME": _TRIGGER,
            "NO_TRIGGER_CONDITION": _OBSERVABLE,
            "NO_BOUNDARY_VALUE": _PARAM,
            "NO_EXCEPTION_HANDLING": _TRIGGER,
            "AMBIGUOUS_ACTOR": _OBSERVABLE,
            "CONFLICT_NEEDS_RESOLUTION": _FORBID,
            "NOTIFICATION_CHANNEL_UNDEFINED": _NOTIFICATION,
            "NOTIFICATION_TIMING_UNDEFINED": _NOTIFICATION,
            "NOTIFICATION_CONTENT_UNDEFINED": _NOTIFICATION,
        }[gap_type])
        gaps.append({
            "gap_id": _question_id(rid, gap_type, quote),
            "gap_type": gap_type,
            "classification": ("BLOCKING_GAP" if severity in _BLOCKING
                               else "OPTIONAL_RISK_SUGGESTION"),
            "fact_key": gap_type,
            "answered_facts": "",
            "unanswered_facts": message,
            "ac_ref": "",
            "ac_text": "",
            "classification_reason": message,
            "severity": severity,
            "blocking": severity in _BLOCKING,
            "question": message,
            "source_quote": quote,
            "requirement_id": rid,
            "detected_by": "PYTHON_RULE",
        })

    if not text.strip():
        add("NO_OBSERVABLE_OUTCOME", "blocking")
    else:
        # 先看该 Requirement 的每条 AC 是否已经回答了这个问题：
        # 只要有一条 AC 覆盖，就不再向用户提问。
        ac_texts = [str(entry.get("text") or "") if isinstance(entry, dict)
                    else str(entry or "")
                    for entry in (item.get('acceptance_criteria') or [])]
        ac_texts = [entry for entry in ac_texts if entry.strip()]

        def ac_covers(pattern):
            return any(pattern.search(entry) for entry in ac_texts)

        has_trigger = bool(_TRIGGER.search(text)) or ac_covers(_TRIGGER)
        has_observable = bool(_OBSERVABLE.search(text)) or ac_covers(_OBSERVABLE)
        has_exception = bool(_EXCEPTION.search(text)) or ac_covers(_EXCEPTION)
        has_param_words = bool(re.search(r"最低|最高|不超过|至少|上限|下限|minimum|maximum|at least|no more than", text, re.I))
        has_concrete_param = bool(_PARAM.search(text)) or ac_covers(_PARAM)
        has_actor = bool(_ROLE.search(text)) or ac_covers(_ROLE)
        clause_forbid = [c for c in _CLAUSE_SPLIT.split(text) if _FORBID.search(c)]
        clause_allow = [c for c in _CLAUSE_SPLIT.split(text) if _ALLOW.search(c)]
        conflict = bool(clause_forbid and clause_allow)

        # 1) Testability "soul question": no observable outcome => cannot write Expected Result.
        if not has_observable:
            add("NO_OBSERVABLE_OUTCOME", "blocking")
        # 2) No trigger => cannot set preconditions.
        if not has_trigger:
            add("NO_TRIGGER_CONDITION", "blocking")
        # 3) A limit is named but never quantified.
        if has_param_words and not has_concrete_param:
            add("NO_BOUNDARY_VALUE", "blocking")
        # 4) Normal path only: exception behaviour unspecified.
        if has_observable and not has_exception:
            add("NO_EXCEPTION_HANDLING", "advisory")
        # 5) Actor unclear.
        if not has_actor:
            add("AMBIGUOUS_ACTOR", "advisory")
        # 6) Notification AC is testable, but channel/timing/content are
        #    separately recorded business gaps.  They must not make the case
        #    NEEDS_EVIDENCE or invite the model to invent SMS/5-second rules.
        if _NOTIFICATION.search(text):
            if not _NOTIFICATION_CHANNEL.search(text) and not ac_covers(_NOTIFICATION_CHANNEL):
                add("NOTIFICATION_CHANNEL_UNDEFINED", "advisory")
            if not _NOTIFICATION_TIMING.search(text) and not ac_covers(_NOTIFICATION_TIMING):
                add("NOTIFICATION_TIMING_UNDEFINED", "advisory")
            if not _NOTIFICATION_CONTENT.search(text) and not ac_covers(_NOTIFICATION_CONTENT):
                add("NOTIFICATION_CONTENT_UNDEFINED", "advisory")
        # 7) Direct contradiction between clauses.
        if conflict:
            add("CONFLICT_NEEDS_RESOLUTION", "blocking")

    # AC-level testability: a duplicate-request AC is only executable when the
    # requirement itself defines how two requests are recognised as the same
    # business request. Generic rule, applied to every requirement.
    _ac_values = item.get("acceptance_criteria") or []
    if isinstance(_ac_values, str):
        _ac_values = [_ac_values]
    for _index, _ac in enumerate(_ac_values, start=1):
        _ac_text = str(_ac or "").strip()
        if not _ac_text or not _REPEAT_TRIGGER.search(_ac_text):
            continue
        if _IDENTIFICATION_DEFINED.search(text):
            continue
        gaps.append({
            "gap_id": _question_id(
                rid, "DUPLICATE_REQUEST_IDENTIFICATION_UNDEFINED", _ac_text),
            "gap_type": "DUPLICATE_REQUEST_IDENTIFICATION_UNDEFINED",
            "classification": "GAP_RISK_CANDIDATE",
            "fact_key": "DUPLICATE_REQUEST_IDENTIFICATION_UNDEFINED",
            "requires_llm_classification": True,
            "answered_facts": "",
            "unanswered_facts": (
                "原文要求重复请求不得重复扣款，但没有定义如何识别重复请求。"),
            "ac_ref": "AC" + str(_index),
            "ac_text": _ac_text,
            "classification_reason": (
                "缺少决定该 AC 能否可靠执行与判定的重复请求识别机制。"),
            "severity": "candidate",
            "blocking": False,
            "question": (
                "系统使用什么正式规则识别重复转账请求？例如相同 Request ID、"
                "Idempotency Key，还是其他业务标识？请说明识别字段、"
                "重试与新交易的边界，以及重复请求的处理方式。"),
            "source_quote": _ac_text,
            "requirement_id": rid,
            "detected_by": "PYTHON_AC_TESTABILITY",
        })
        break

    # Keep the highest-value questions only, stable order.
    order = {"CONFLICT_NEEDS_RESOLUTION": 0, "NO_OBSERVABLE_OUTCOME": 1,
             "NO_TRIGGER_CONDITION": 2, "NO_BOUNDARY_VALUE": 3,
             "NOTIFICATION_CHANNEL_UNDEFINED": 4,
             "NOTIFICATION_TIMING_UNDEFINED": 5,
             "NOTIFICATION_CONTENT_UNDEFINED": 6,
             "NO_EXCEPTION_HANDLING": 7, "AMBIGUOUS_ACTOR": 8}
    gaps.sort(key=lambda g: order.get(g["gap_type"], 9))
    gaps = gaps[:MAX_QUESTIONS_PER_REQUIREMENT]

    blocking = [g for g in gaps if g["blocking"]]
    return {
        "requirement_id": rid,
        "testable": not blocking,
        "status": ("NEEDS_CLARIFICATION" if blocking
                   else "TESTABLE_WITH_HINTS" if gaps else "TESTABLE"),
        "gaps": gaps,
        "risk_candidates": [g for g in gaps
                            if g.get("classification") == "GAP_RISK_CANDIDATE"],
        "source_excerpt": text[:400],
    }


def annotate_gap_identity(report: dict) -> dict:
    """给每条 Gap 加稳定的业务事实身份（Requirement + 类型 + 原文依据）。

    身份锚定在“缺失事实对应的原文片段”，而不是问题措辞，因此
    中英文同义提问会得到同一个 identity，不同业务事实不会合并。
    """
    for requirement in report.get("requirements", []) or []:
        for gap in requirement.get("gaps", []) or []:
            gap["gap_identity"] = {
                "requirement_id": str(gap.get("requirement_id") or ""),
                "gap_type": str(gap.get("gap_type") or ""),
                "source_quote": str(gap.get("source_quote") or ""),
                "identity": str(gap.get("gap_id") or ""),
            }
    return report


def analyze_requirements(requirements: Any) -> dict:
    """Analyse a whole Base Requirement document.

    Never blocks other requirements: each one gets its own verdict so a single
    unclear clause cannot stop the rest of the Run.
    """
    items = requirements
    if isinstance(requirements, dict):
        items = requirements.get("requirements") or requirements.get("Requirements") or [requirements]
    if not isinstance(items, list):
        raise ValueError("需求输入必须是列表或包含 requirements 数组的 JSON。")

    results = [analyze_requirement(item) for item in items if isinstance(item, dict)]
    all_gaps = [g for r in results for g in r["gaps"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "policy": "QUESTIONS_ONLY_NO_INVENTED_ANSWERS",
        "authority": "UPLOADED_REQUIREMENT",
        "counts": {
            "requirements": len(results),
            "testable": sum(1 for r in results if r["testable"]),
            "needs_clarification": sum(1 for r in results if not r["testable"]),
            "questions": len(all_gaps),
            "blocking": sum(1 for g in all_gaps if g["blocking"]),
        },
        "requirements": results,
    }
    return annotate_gap_identity(report)

# ============================================================
# 轻量语义复核（一次模型调用）
#
# 确定性规则只看“形式上缺什么”，看不出“语义上还差什么”。这里让模型
# 只回答一个问题：拿着这条需求，测试人员能否写出确定的 Expected Result？
# 它只能提出问题，不能给业务答案；每条问题必须逐字引用原文，引不到就丢弃。
# ============================================================

SEMANTIC_SCHEMA = {
    "type": "object",
    "properties": {
        "requirements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "requirement_id": {"type": "string"},
                    "testable": {"type": "boolean"},
                    "questions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "gap_type": {"type": "string"},
                                "question": {"type": "string"},
                                "source_quote": {"type": "string"},
                                "classification": {"type": "string"},
                                "fact_key": {"type": "string"},
                                "answered_facts": {"type": "string"},
                                "unanswered_facts": {"type": "string"},
                                "ac_ref": {"type": "string"},
                                "reason": {"type": "string"},
                                "blocking": {"type": "boolean"},
                                "gap_kind": {"type": "string"},
                            },
                            "required": ["gap_type", "question", "source_quote",
                                         "classification", "reason"],
                            "additionalProperties": False,
                        },
                    },
                    "ac_reviews": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "formal_ac_id": {"type": "string"},
                                "review_status": {"type": "string"},
                                "gap_classification": {"type": "string"},
                                "evidence_reference": {"type": "string"},
                                "reasoning": {"type": "string"},
                            },
                            "required": ["formal_ac_id", "review_status"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["requirement_id", "testable", "questions"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["requirements"],
    "additionalProperties": False,
}

_QUESTION_CLASSIFICATIONS = (
    "BLOCKING_GAP",
    "PARTIALLY_ANSWERED",
    "OPTIONAL_RISK_SUGGESTION",
    "ANSWERED_BY_AC",
    "DEFERRED",
)

_SEMANTIC_SYSTEM = (
    "你是银行 UAT 需求评审员。先完整阅读每条 Requirement 的 description 和全部 "
    "acceptance_criteria，再判断是否还需要向用户提问。绝不编造业务答案、默认值或银行政策。"
    "任何问题都必须逐字引用需求原文；引不到就不要提。如果 Requirement/AC 已经能支持"
    "客观的 PASS/FAIL 预期结果，就不要把‘实现细节’包装成阻断问题。"
)

_QUESTION_CLASSIFICATION_RULES = (
    "对每个问题必须给出 classification（只能是以下之一）：\n"
    "- ANSWERED_BY_AC：Requirement/AC 已经明确回答了该问题的核心业务事实"
    "（允许中英文同义、不同措辞，不要只按关键词匹配）。必须在 ac_ref 写出对应 AC"
    "（如“原文第5条”或 AC 原文片段），并在 answered_facts 写已回答的事实。\n"
    "- PARTIALLY_ANSWERED：问题包含多个事实，Requirement/AC 只回答了其中一部分。"
    "必须写 answered_facts（已规定）和 unanswered_facts（未规定）；"
    "只有在未回答部分确实会阻止形成客观 Expected Result 时，blocking 才为 true；"
    "如果未回答部分只是队列、界面、渠道、日志、实现方式等非必要细节，"
    "不得标 blocking=true，应改为 OPTIONAL_RISK_SUGGESTION。\n"
    "- OPTIONAL_RISK_SUGGESTION：Requirement/AC 已能生成客观测试，问题只是银行风险提示、"
    "异常建议或实现细节（例如额外通知渠道、重试、内部队列、展示格式）。"
    "这类问题建议用户考虑，但不阻断生成，也绝不能自动成为正式银行规则。\n"
    "- BLOCKING_GAP：Requirement、AC 和有效人工澄清都没有回答某个重要业务事实，"
    "缺了它就无法写出客观、可验证的 PASS/FAIL 预期结果。必须写 unanswered_facts"
    "（缺失的具体事实）、reason（为什么现有 Requirement/AC 不足以判断，以及受影响的"
    "测试目标）。不能仅因为缺少实现细节就判 BLOCKING_GAP。\n"
    "- DEFERRED：信息不足或无法可靠判断；不得当作已回答或阻断。\n"
    "银行模拟知识/常识只能作为 OPTIONAL_RISK_SUGGESTION 的来源，不能凭空创造阻断性事实。\n"
    "fact_key：同一业务事实在不同问题中的稳定标识（简短字符串）；"
    "同一需求内相同事实必须复用同一 fact_key，不同事实不得复用。\n"
    "blocking 仅为兼容字段：分类为 BLOCKING_GAP 或 PARTIALLY_ANSWERED 且未回答部分阻断时"
    "才为 true，其余为 false。"
)


def _normalize(text):
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _ac_reference_exists(ac_ref, ac_texts):
    """True only when ac_ref points at a real AC of THIS requirement."""
    return bool(_resolve_ac_text(ac_ref, ac_texts))


def _resolve_ac_text(ac_ref, ac_texts):
    """Return the cited AC text when the reference is verifiable, else ''."""
    reference = _normalize(ac_ref)
    if not reference or not ac_texts:
        return ""
    markers = re.findall(r"(?:原文第|AC\s*[-_#:]?\s*)(\d{1,3})", reference, re.I)
    if markers:
        selected = []
        for marker in markers:
            index = int(marker)
            if not 1 <= index <= len(ac_texts):
                return ""
            selected.append(_normalize(ac_texts[index - 1]))
        return "；".join(text for text in selected if text)
    reference_key = reference.casefold()
    for ac in ac_texts:
        ac_key = _normalize(ac).casefold()
        if ac_key and (ac_key in reference_key or reference_key in ac_key):
            return _normalize(ac)
    return ""


def analyze_with_model(requirements, *, client, max_requirements=15, max_chars=8000):
    """调用一次模型做语义缺口复核；失败时抛异常，由调用方决定是否降级。"""
    items = []
    used = 0
    for item in requirements:
        rid = _requirement_id(item)
        text = _first_text(item)
        if not text:
            continue
        if used + len(text) > max_chars:
            text = text[:max(0, max_chars - used)]
        if not text:
            break
        used += len(text)
        _acs = item.get("acceptance_criteria") or []
        if isinstance(_acs, str):
            _acs = [_acs]
        items.append({
            "requirement_id": rid,
            "text": text,
            "formal_acs": [
                {"formal_ac_id": f"{rid}::AC:{index}",
                 "formal_ac_text": str(ac or "")}
                for index, ac in enumerate(_acs, start=1)],
            "risk_candidates": [
                {"gap_type": gap.get("gap_type"),
                 "ac_ref": gap.get("ac_ref"),
                 "source_quote": gap.get("source_quote"),
                 "reason": gap.get("classification_reason")}
                for gap in (item.get("risk_candidates") or [])
                if isinstance(gap, dict)],
        })
        if len(items) >= max_requirements:
            break
    if not items:
        return {"schema_version": SCHEMA_VERSION, "source": "MODEL", "requirements": [],
                "counts": {"requirements": 0, "testable": 0, "needs_clarification": 0,
                           "questions": 0, "blocking": 0}}

    prompt = (
        _SEMANTIC_SYSTEM + "\n" + _QUESTION_CLASSIFICATION_RULES
        + "\n必须对每个 Requirement 的每一条 formal_acs 返回一条 ac_reviews 记录："
        + "formal_ac_id、review_status（EVALUATED / UNCERTAIN / NOT_EVALUATED）、"
        + "gap_classification（MANDATORY_GAP / OPTIONAL_SUGGESTION / NO_GAP，"
        + "UNCERTAIN 时可留空）、reasoning。逐条独立审查，不得漏项。\n"
        + "\n每个 question 必须给出 gap_kind：MISSING_AC（缺少一整条独立 AC，"
        + "此时 ac_ref 必须为空）/ INCOMPLETE_EXISTING_AC（已有 AC 缺少具体"
        + "条件、结果、状态或异常处理，此时 ac_ref 必须指向真实存在的 AC）/ "
        + "NO_GAP（不应创建该问题）。\n"
        + "\nrisk_candidates 是 Python 发现的候选风险，不是业务结论。"
        + "请根据当前 Requirement 与正式 AC 的语义，独立判断每个候选属于 "
        + "MANDATORY / OPTIONAL / NO_GAP；只有确实影响 AC 可执行性时才判 "
        + "MANDATORY。若现有 AC 或原文已明确所需规则，则判 NO_GAP。\n"
        + "\n待分析需求（JSON，text 已包含 description 与 acceptance_criteria）：\n"
        + json.dumps(items, ensure_ascii=False)
        + "\n只返回 JSON。"
    )
    try:
        from src.uat_chat.prompts import (
            language_constraint, requirement_languages,
        )
        _lang_map = requirement_languages(requirements)
        if _lang_map:
            prompt = prompt + "\n\n" + language_constraint(_lang_map)
    except Exception as _lang_exc:  # noqa: BLE001 - never block the call
        print("[Language] preflight constraint not injected:",
              type(_lang_exc).__name__, _lang_exc, flush=True)
    payload = client.generate_structured(prompt, SEMANTIC_SCHEMA)
    return validate_model_report(payload, requirements)


def validate_model_report(payload, requirements):
    """丢弃任何引用不到原文的问题（防模型编造），并统一成 Python 版结构。"""
    originals = {}
    ac_texts_by_requirement = {}
    for item in requirements:
        rid = _requirement_id(item)
        originals[rid] = _normalize(_first_text(item))
        ac_texts_by_requirement[rid] = [
            str(entry.get("text") or "") if isinstance(entry, dict) else str(entry or "")
            for entry in (item.get("acceptance_criteria") or [])]

    results = []
    raw_items = payload.get("requirements") if isinstance(payload, dict) else None
    for raw in (raw_items or []):
        if not isinstance(raw, dict):
            continue
        rid = str(raw.get("requirement_id") or "").strip()
        source_text = originals.get(rid, "")
        if not source_text:
            continue
        gaps = []
        for index, question in enumerate(raw.get("questions") or []):
            if not isinstance(question, dict):
                continue
            quote = _normalize(question.get("source_quote"))
            text = str(question.get("question") or "").strip()
            if not text or not quote or quote not in source_text:
                continue    # 引用不存在 → 视为编造，直接丢弃
            classification = str(question.get("classification") or "DEFERRED").strip().upper()
            if classification not in _QUESTION_CLASSIFICATIONS:
                classification = "DEFERRED"
            answered_facts = str(question.get("answered_facts") or "").strip()[:800]
            unanswered_facts = str(question.get("unanswered_facts") or "").strip()[:800]
            ac_ref = str(question.get("ac_ref") or "").strip()[:300]
            ac_text = _resolve_ac_text(
                ac_ref, ac_texts_by_requirement.get(rid) or []) if ac_ref else ""
            reason = str(question.get("reason") or "").strip()[:600]
            fact_key = str(question.get("fact_key") or "").strip()[:120]
            gap_kind = str(question.get("gap_kind") or "").strip().upper()
            if gap_kind not in ("MISSING_AC", "INCOMPLETE_EXISTING_AC",
                                "NO_GAP"):
                gap_kind = ""
            if gap_kind == "NO_GAP":
                continue
            if gap_kind == "MISSING_AC":
                ac_ref, ac_text = "", ""
            elif gap_kind == "INCOMPLETE_EXISTING_AC":
                if not _ac_reference_exists(
                        ac_ref, ac_texts_by_requirement.get(rid) or []):
                    classification = "DEFERRED"
                    reason = ("模型声称是已有 AC 缺少细节，但 AC 引用无法核实；"
                              "按未验证处理，不建立正式关联。")
                    gap_kind = ""
            blocking = False
            if classification == "ANSWERED_BY_AC":
                if not answered_facts or not _ac_reference_exists(
                        ac_ref, ac_texts_by_requirement.get(rid) or []):
                    classification = "DEFERRED"
                    reason = ("模型声称由 AC 回答，但 AC 引用无法核实或未写明已回答事实；"
                              "按未验证处理，不当作已回答。")
            elif classification == "PARTIALLY_ANSWERED":
                if (not answered_facts or not unanswered_facts
                        or not _ac_reference_exists(
                            ac_ref, ac_texts_by_requirement.get(rid) or [])):
                    classification = "DEFERRED"
                    reason = "部分回答缺少可核实的 AC 引用/已答或未答事实，按未验证处理。"
                else:
                    blocking = bool(question.get("blocking"))
            elif classification == "BLOCKING_GAP":
                if not unanswered_facts or not reason:
                    classification = "DEFERRED"
                    reason = "阻断性 Gap 未给出缺失事实或判断依据，按未验证处理。"
                else:
                    blocking = True
            elif classification == "OPTIONAL_RISK_SUGGESTION":
                if not reason:
                    classification = "DEFERRED"
                    reason = "可选建议未说明为何不阻断，按未验证处理。"
            gaps.append({
                "gap_id": _question_id(rid, "MODEL_" + str(question.get("gap_type") or "GAP"),
                                       quote + str(index)),
                "gap_type": "MODEL_" + str(question.get("gap_type") or "SEMANTIC_GAP").upper()[:40],
                "classification": classification,
                "fact_key": fact_key,
                "answered_facts": answered_facts,
                "unanswered_facts": unanswered_facts,
                "ac_ref": ac_ref,
                "ac_text": ac_text,
                "classification_reason": reason,
                "severity": "blocking" if blocking else "advisory",
                "blocking": blocking,
                "question": text,
                "source_quote": quote[:600],
                "requirement_id": rid,
                "detected_by": "MODEL",
                "gap_kind": gap_kind,
            })
        blocking_gaps = [gap for gap in gaps if gap["blocking"]]
        expected_acs = {
            f"{rid}::AC:{index}": str(ac_text or "")
            for index, ac_text in enumerate(
                ac_texts_by_requirement.get(rid) or [], start=1)}
        reviews = {}
        for review in (raw.get("ac_reviews") or []):
            if not isinstance(review, dict):
                continue
            ac_id = str(review.get("formal_ac_id") or "").strip()
            if ac_id not in expected_acs or ac_id in reviews:
                continue
            status = str(review.get("review_status") or "").upper()
            if status not in ("EVALUATED", "UNCERTAIN", "NOT_EVALUATED"):
                status = "UNCERTAIN"
            classification = str(
                review.get("gap_classification") or "").upper()
            if classification not in ("MANDATORY_GAP", "OPTIONAL_SUGGESTION",
                                      "NO_GAP"):
                classification = ""
            reviews[ac_id] = {
                "requirement_id": rid,
                "formal_ac_id": ac_id,
                "formal_ac_text": expected_acs[ac_id],
                "review_status": status,
                "gap_classification": classification,
                "evidence_reference": str(
                    review.get("evidence_reference") or "")[:600],
                "reasoning": str(review.get("reasoning") or "")[:800],
            }
        for ac_id, ac_text in expected_acs.items():
            if ac_id not in reviews:
                reviews[ac_id] = {
                    "requirement_id": rid,
                    "formal_ac_id": ac_id,
                    "formal_ac_text": ac_text,
                    "review_status": "NOT_EVALUATED",
                    "gap_classification": "",
                    "evidence_reference": "",
                    "reasoning": "模型未返回该 AC 的有效审查结果。",
                }
        results.append({
            "requirement_id": rid,
            "ac_reviews": [reviews[key] for key in sorted(reviews)],
            "testable": not blocking_gaps,
            "status": ("NEEDS_CLARIFICATION" if blocking_gaps
                       else "TESTABLE_WITH_HINTS" if gaps else "TESTABLE"),
            "gaps": gaps[:MAX_QUESTIONS_PER_REQUIREMENT],
            "source_excerpt": source_text[:400],
        })

    all_gaps = [gap for result in results for gap in result["gaps"]]
    report = {
        "schema_version": SCHEMA_VERSION,
        "source": "MODEL",
        "policy": "QUESTIONS_ONLY_NO_INVENTED_ANSWERS",
        "authority": "UPLOADED_REQUIREMENT",
        "counts": {
            "requirements": len(results),
            "testable": sum(1 for result in results if result["testable"]),
            "needs_clarification": sum(1 for result in results if not result["testable"]),
            "questions": len(all_gaps),
            "blocking": sum(1 for gap in all_gaps if gap["blocking"]),
        },
        "requirements": results,
    }
    return annotate_gap_identity(report)


def merge_reports(*reports):
    """合并多次分析（Python 规则 + 模型复核），同一问题不重复出现。"""
    merged = {}
    order = []
    for report in reports:
        if not isinstance(report, dict):
            continue
        for result in report.get("requirements", []) or []:
            rid = str(result.get("requirement_id") or "")
            if not rid:
                continue
            if rid not in merged:
                merged[rid] = {"requirement_id": rid, "gaps": [], "source_excerpt":
                               str(result.get("source_excerpt") or "")[:400]}
                order.append(rid)
            bucket = merged[rid]
            seen = {(_normalize(gap.get("question"))[:80]) for gap in bucket["gaps"]}
            seen_facts = {_normalize(gap.get("fact_key")).casefold()
                          for gap in bucket["gaps"] if gap.get("fact_key")}
            for gap in result.get("gaps", []) or []:
                fact_key = _normalize(gap.get("fact_key")).casefold()
                key = _normalize(gap.get("question"))[:80]
                if fact_key and fact_key in seen_facts:
                    continue
                if key and key in seen:
                    continue
                seen.add(key)
                if fact_key:
                    seen_facts.add(fact_key)
                bucket["gaps"].append(dict(gap))
            bucket["gaps"] = bucket["gaps"][:MAX_QUESTIONS_PER_REQUIREMENT]

    results = []
    for rid in order:
        bucket = merged[rid]
        blocking_gaps = [gap for gap in bucket["gaps"] if gap.get("blocking")]
        results.append({
            "requirement_id": rid,
            "testable": not blocking_gaps,
            "status": ("NEEDS_CLARIFICATION" if blocking_gaps
                       else "TESTABLE_WITH_HINTS" if bucket["gaps"] else "TESTABLE"),
            "gaps": bucket["gaps"],
            "source_excerpt": bucket["source_excerpt"],
        })
    all_gaps = [gap for result in results for gap in result["gaps"]]
    report = {
        "schema_version": SCHEMA_VERSION,
        "source": "PYTHON_PLUS_MODEL",
        "policy": "QUESTIONS_ONLY_NO_INVENTED_ANSWERS",
        "authority": "UPLOADED_REQUIREMENT",
        "counts": {
            "requirements": len(results),
            "testable": sum(1 for result in results if result["testable"]),
            "needs_clarification": sum(1 for result in results if not result["testable"]),
            "questions": len(all_gaps),
            "blocking": sum(1 for gap in all_gaps if gap["blocking"]),
        },
        "requirements": results,
    }
    return annotate_gap_identity(report)


_analyze_requirements_impl = analyze_requirements


def analyze_requirements(requirements):  # noqa: F811 - 统一附加业务事实身份
    """所有调用方都得到同一份带 gap_identity 的报告。"""
    return annotate_gap_identity(_analyze_requirements_impl(requirements))
