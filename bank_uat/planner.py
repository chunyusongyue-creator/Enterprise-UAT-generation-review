"""Grounded scenario planner: questions first, authoritative outcomes only from SRS."""
from __future__ import annotations
import hashlib
import json
from difflib import SequenceMatcher
from pathlib import Path
import re
from typing import Any
from .knowledge import (load_knowledge, matching_risk_patterns,
                        extract_explicit_thresholds, compare_mock_facts)

_ID_FIELDS = ("requirement_id", "requirementId", "Requirement ID", "id", "ID", "编号", "需求编号")
_TEXT_FIELDS = ("source_text", "description", "business_rules", "acceptance_criteria", "content",
                "requirement_text", "requirement", "details", "rules", "text",
                "标题", "标题名称", "业务规则", "需求描述", "验收标准", "title", "name",
                "description_enhanced", "steps", "constraints")


def _get_text(data: Any) -> str:
    if isinstance(data, str):
        return data
    if isinstance(data, list):
        return "\n".join(_get_text(value) for value in data if value is not None)
    if isinstance(data, dict):
        return "\n".join(f"{key}: {_get_text(value)}" for key, value in data.items()
                         if value is not None and key not in ("run_id", "generator_prompt_sha256"))
    return str(data) if data is not None else ""


def normalize_requirements(payload: Any) -> list[dict[str, str]]:
    if isinstance(payload, dict):
        for key in ("requirements", "Requirements", "enhanced_requirements", "data", "items"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
        else:
            payload = [payload]
    if not isinstance(payload, list):
        raise ValueError("Requirement 输入必须为列表或包含 requirements 数组的 JSON。")
    result = []
    seen = set()
    for index, raw in enumerate(payload, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"第 {index} 条 Requirement 不是 object。")
        req_id = next((str(raw.get(key)).strip() for key in _ID_FIELDS
                       if raw.get(key) is not None and str(raw[key]).strip()), "")
        if not req_id:
            raise ValueError(f"第 {index} 条 Requirement 缺少 ID；不能静默生成新 ID。")
        if req_id in seen:
            raise ValueError(f"Requirement ID 重复：{req_id}")
        seen.add(req_id)
        selected = {key: raw[key] for key in _TEXT_FIELDS if key in raw and raw[key] is not None}
        source_text = (str(raw["source_text"]) if isinstance(raw.get("source_text"), str) and raw["source_text"].strip()
                       else (_get_text(selected) if selected else _get_text(
            {key: value for key, value in raw.items() if key not in _ID_FIELDS})))
        if not source_text.strip():
            raise ValueError(f"Requirement {req_id} 没有可分析的业务描述。")
        result.append({"requirement_id": req_id, "source_text": source_text})
    return result


def load_requirements(path: str | Path) -> list[dict[str, str]]:
    return normalize_requirements(json.loads(Path(path).read_text(encoding="utf-8-sig")))


def _evidence_clause(source_text: str, triggers: list[str]) -> str:
    # Keep quotes verbatim; no paraphrased text may be marked as verified evidence.
    # Split on Chinese and English sentence boundaries so one risk cannot cite a
    # whole clarification paragraph (which also duplicated semantic scenarios).
    clauses = [_strip_bullet(x) for x in
               re.split(r"[。；;\n]+|(?<=[.!?])\s+", str(source_text or "")) if x.strip()]
    matching = [clause for clause in clauses
                if any(trigger.casefold() in clause.casefold() for trigger in triggers)]
    # Prefer a clause that actually states an obligation; a topic mention alone
    # ("a duplicate request is submitted") is not enough to claim SUPPORTED.
    for clause in matching:
        if _normative(clause):
            return clause[:1000]
    return matching[0][:1000] if matching else ""


def _normative(clause: str) -> bool:
    return bool(re.search(r"必须|应当|应|不得|不能|不允许|允许|拒绝|失败|成功|至少|最低|最高|不得超过|不超过|上限|需要|只能|方可|must|shall|should|reject|allow|minimum|maximum", clause, re.I))



def _planner_structured_ac_link(raw_requirement: dict, evidence: str, source_index: int) -> dict:
    """Annotate a supported risk with an existing, matching AC list item.

    Never invent an AC ID from '1.' / '2.' numbering. Never promote a
    knowledge-base risk question to an authoritative AC or expected result.
    """
    if not evidence or not isinstance(raw_requirement, dict):
        return {}
    acs = raw_requirement.get('acceptance_criteria')
    if not isinstance(acs, list):
        return {}
    matches = []
    for index, raw in enumerate(acs):
        if isinstance(raw, str):
            content, explicit_id = raw.strip(), ''
        elif isinstance(raw, dict):
            content = str(raw.get('text') or raw.get('content') or raw.get('description') or '').strip()
            explicit_id = str(raw.get('ac_id') or raw.get('acceptance_criterion_id') or '').strip()
        else:
            continue
        if not content or not (evidence in content or content in evidence):
            continue
        ordinal = re.match(r'^\s*(\d{1,4})[.、)．]\s+', content)
        marker = ordinal.group(1) if ordinal else ''
        if not explicit_id:
            match = re.match(r'^\s*(AC[-_#:]?\s*\d+[A-Za-z]?)\b', content, re.I)
            explicit_id = match.group(1) if match else ''
        matches.append({
            'source_criterion_label': (explicit_id or (
                f'原文列表第 {marker} 条' if marker else f'原文顺序第 {index + 1} 条')),
            'source_criterion_text': content,
            'source_criterion_path': f'requirements[{source_index}].acceptance_criteria[{index}]',
            'source_criterion_explicit_id': explicit_id,
        })
    return matches[0] if len(matches) == 1 else {}

_ENHANCED_FIELDS = (
    "business_rules", "exception_scenarios", "normal_scenarios", "business_process",
    "preconditions", "inputs", "outputs", "user_roles",
)


def extract_enhanced_semantics(raw_requirement: dict) -> dict:
    """把 Enhanced 语义层读成结构化列表（非权威，只用于候选发现）。"""
    layer = raw_requirement.get("enhanced_semantics") if isinstance(raw_requirement, dict) else None
    if not isinstance(layer, dict):
        return {"items": [], "text": ""}
    items = []
    for field in _ENHANCED_FIELDS:
        value = layer.get(field)
        if not value:
            continue
        values = value if isinstance(value, list) else [value]
        for entry in values:
            text = _get_text(entry).strip()
            if text:
                items.append({"field": field, "text": text})
    return {"items": items, "text": "\n".join(item["text"] for item in items)}


_SEMANTIC_FIELD_CATEGORY = {
    "exception_scenarios": "ABNORMAL_PATH",
    "normal_scenarios": "NORMAL_PATH",
    "business_process": "PROCESS",
    "business_rules": "RULE",
    "preconditions": "PRECONDITION",
    "inputs": "INPUT",
    "outputs": "OUTPUT",
    "user_roles": "ROLE",
}


def _normalize_semantic_text(text: str) -> str:
    return re.sub(r"[\s\u3000，。；;,.:：!?！？\"'“”‘’()（）\[\]【】\-—_/\\]+", "",
                  str(text or "")).lower()


# ---------------------------------------------------------------------------
# Candidate quality / budget helpers
#
# A 2-Requirement document produced 158 candidates: every enhanced-semantics
# field value (including bare field labels such as "Sender account") and every
# sentence fragment that shared 12 characters with the source became an
# independent SUPPORTED scenario.  The resulting plan (213 KB) exceeded the
# Generator context budget, so the whole BANK_V1 context was dropped.
#
# The rules below keep the same "requirement wins" policy but refuse fragments
# and merge equivalent restatements before anything reaches the Generator.
# ---------------------------------------------------------------------------

_MIN_STATEMENT_CHARS = 12
_MIN_EVIDENCE_CHARS = 12
_MAX_CLAUSE_CHARS = 700
_CLAUSE_BOUNDARY = re.compile(r"[。；;!?\n]|(?<=[.!?])\s+")
_BULLET_PREFIX = re.compile(r"^\s*(?:[-*•·]|\d{1,3}[.、)．])\s*")
_STATEMENT_HINT = re.compile(
    r"\b(?:must|shall|should|may|can|will|reject|return|mark|enter|send|prevent|"
    r"reverse|record|verify|create|remain|allow|require)\b"
    r"|必须|应当|应|不得|不能|不允许|允许|拒绝|返回|标记|进入|发送|防止|冲正|"
    r"记录|校验|验证|创建|恢复|扣款|退回|保持|要求",
    re.I)
_STORY_FRAGMENT = re.compile(
    r"^\s*(?:so that\b|as a\b|as an\b|i want\b|in order to\b|such that\b|"
    r"以便|从而|为了|作为一个|我想要)", re.I)
_ACCEPTANCE_MARKER = re.compile(r"^\s*(\d{1,4})[.、)．]\s+")


def _strip_bullet(text: str) -> str:
    return _BULLET_PREFIX.sub("", str(text or "").strip()).strip()


def _statement_like(text: str) -> bool:
    """Reject bare field labels / noun fragments / user-story tails.

    "Sender account" or "Currency" are field labels, not business rules.  A
    short Chinese rule that ends with a full stop and carries an obligation
    ("远期结汇须收取 500 元保证金。") is still accepted.
    """
    value = _strip_bullet(text)
    if _STORY_FRAGMENT.match(value):
        return False
    normalized = _normalize_semantic_text(value)
    if len(normalized) < _MIN_STATEMENT_CHARS:
        return False
    if value.endswith((".", "!", "?", "。", "！", "？")):
        return True
    return bool(_STATEMENT_HINT.search(value)) or bool(re.search(r"\d", value))


def _clause_span(source: str, start: int, end: int) -> str:
    """Expand a character block to the enclosing sentence, never mid-word."""
    source = str(source or "")
    left = 0
    for match in _CLAUSE_BOUNDARY.finditer(source, 0, start):
        left = match.end()
    match = _CLAUSE_BOUNDARY.search(source, end)
    right = match.end() if match else len(source)
    if right - left > _MAX_CLAUSE_CHARS or right <= left:
        left, right = start, end
        while left > 0 and source[left - 1] not in " \t\n，。；;,.!?、:：":
            left -= 1
        while right < len(source) and source[right] not in " \t\n，。；;,.!?、:：":
            right += 1
    quote = _strip_bullet(source[left:right])
    return re.sub(r"\s+", " ", quote).strip()


def _ac_index(acs: list[str]) -> dict[str, str]:
    """normalized AC text -> original list marker ("5")."""
    index = {}
    for position, ac in enumerate(acs or [], start=1):
        text = _strip_bullet(str(ac or ""))
        if not text:
            continue
        marker = position
        match = _ACCEPTANCE_MARKER.match(text)
        if match:
            marker = int(match.group(1))
            text = text[match.end():]
        key = _normalize_semantic_text(text)
        if key:
            index.setdefault(key, str(marker))
    return index


def _match_acceptance(quote: str, acs: list[str]) -> tuple[str, str]:
    """Return (marker, ac_text) only for a real single AC match."""
    normalized_quote = _normalize_semantic_text(quote)
    if not normalized_quote:
        return "", ""
    matches = []
    for position, ac in enumerate(acs or [], start=1):
        text = _strip_bullet(str(ac or ""))
        if not text:
            continue
        marker = str(position)
        match = _ACCEPTANCE_MARKER.match(text)
        if match:
            marker = match.group(1)
            text = text[match.end():]
        normalized_ac = _normalize_semantic_text(text)
        if not normalized_ac:
            continue
        if normalized_quote in normalized_ac or normalized_ac in normalized_quote:
            matches.append((marker, text.strip()))
    if len(matches) != 1:
        return "", ""
    return matches[0]


def _verbatim_support(semantic_text: str, channels: list[tuple[str, str]]) -> tuple[str, str]:
    """返回 (逐字原文片段, 来源通道)；找不到就返回 ("", "")。

    只用字符串公共片段做“是否能在原文中定位”的确定性校验，不做业务关键词判断。
    匹配到的片段必须能扩展成原文中的完整句子，且足够长；12 个字符的
    词中片段（如 "he external provider confirms success"）不再算依据。
    """
    target = str(semantic_text or "")
    normalized_target = _normalize_semantic_text(target)
    if len(normalized_target) < _MIN_EVIDENCE_CHARS:
        return "", ""
    required = max(_MIN_EVIDENCE_CHARS, int(len(normalized_target) * 0.4))
    best_size, best_source, best_channel, best_pos = 0, "", "", 0
    for name, source in channels:
        source = str(source or "")
        if not source:
            continue
        matcher = SequenceMatcher(None, target, source, autojunk=False)
        block = matcher.find_longest_match(0, len(target), 0, len(source))
        if block.size > best_size:
            best_size, best_source, best_channel, best_pos = (
                block.size, source, name, block.b)
    if best_size < required:
        return "", ""
    quote = _clause_span(best_source, best_pos, best_pos + best_size)
    if len(_normalize_semantic_text(quote)) < _MIN_EVIDENCE_CHARS:
        return "", ""
    return quote, best_channel


def derive_generic_scenarios(requirement_id: str, base_text: str, acs: list[str],
                            existing_ids: set[str], *,
                            covered_quotes: set[str] | None = None,
                            clarification_text: str = "") -> list[dict]:
    """从原文/AC 的结构化子句派生通用测试目标（不依赖任何业务关键词）。

    规则很窄：只把“包含确定性信息（数字/量化词/AC 条目）”且能读成
    完整句子的子句变成候选；与已有场景引用同一出处的不再重复生成。
    """
    covered_quotes = covered_quotes if covered_quotes is not None else set()
    clauses = []
    for line in re.split(r"[。；;\n]|(?<=[.!?])\s+", str(base_text or "")):
        clause = _strip_bullet(line)
        if len(_normalize_semantic_text(clause)) >= 8:
            clauses.append(clause)
    for index, ac in enumerate(acs or [], start=1):
        text = _strip_bullet(str(ac or ""))
        if len(_normalize_semantic_text(text)) >= 8:
            clauses.append(text)
    scenarios = []
    for clause in clauses:
        if not _statement_like(clause):
            continue
        has_quantity = bool(re.search(r"\d", clause))
        has_modals = bool(re.search(r"\b(?:must|shall|should|may|not)\b", clause, re.I))
        if not (has_quantity or has_modals):
            continue
        normalized_quote = _normalize_semantic_text(clause)
        if normalized_quote in covered_quotes:
            continue
        covered_quotes.add(normalized_quote)
        digest = hashlib.sha1(
            (requirement_id + "|GENERIC|" + normalized_quote).encode(
                "utf-8")).hexdigest()[:10]
        scenario_id = f"{requirement_id}::GEN::{digest}"
        if scenario_id in existing_ids:
            continue
        existing_ids.add(scenario_id)
        marker, ac_text = _match_acceptance(clause, acs)
        from_clarification = bool(clarification_text and clause in clarification_text)
        scenarios.append({
            "scenario_id": scenario_id,
            "requirement_id": requirement_id,
            "risk_id": "GENERIC_RULE",
            "risk_category": "GENERIC_STRUCTURED_CLAUSE",
            "risk_question": clause[:300],
            "status": "SUPPORTED",
            "evidence_quote": clause,
            "expected_result_basis": clause,
            "threshold": {},
            "source_authority": ("HUMAN_APPROVED_CLARIFICATION" if from_clarification
                                 else "UPLOADED_REQUIREMENT"),
            "evidence_source": ("APPROVED_CLARIFICATION" if from_clarification
                                else "SOURCE_SUPPORTED"),
            "semantic_field": "base_clause",
            "semantic_text": clause,
            "standard": "SOURCE_SUPPORTED",
            "tool_observation_id": "",
            "status_reason": "原文中可直接引用的结构化子句，可作为测试目标。",
            "pending_reason": "",
            "acceptance_criterion_id": ("AC" + marker if marker else ""),
            "source_criterion_label": ("原文第" + marker + "条" if marker else ""),
            "source_criterion_text": ac_text if marker else "",
            "evidence_source_line": None,
            "conflict": None,
        })
    return scenarios


def derive_semantic_scenarios(requirement_id: str, base_text: str, acs: list[str],
                              enhanced: dict, existing_ids: set[str], *,
                              covered_quotes: set[str] | None = None,
                              clarification_text: str = "") -> list[dict]:
    """从 Enhancement 语义结构直接派生场景候选（不依赖固定 risk 目录）。

    只接受完整句子；裸字段标题（"Sender account"）和半句片段不再成为
    独立场景。同一原文句子的多种改写只保留一条，并尽量挂到真实 AC 上。
    """
    covered_quotes = covered_quotes if covered_quotes is not None else set()
    channels = [("BASE_REQUIREMENT", base_text)]
    for index, ac in enumerate(acs or [], start=1):
        channels.append((f"AC_{index}", ac))
    scenarios = []
    for item in enhanced.get("items") or []:
        text = _strip_bullet(str(item.get("text") or "").strip())
        if not text or not _statement_like(text):
            continue
        field = str(item.get("field") or "business_rules")
        category = _SEMANTIC_FIELD_CATEGORY.get(field, "SEMANTIC")
        normalized = _normalize_semantic_text(text)
        digest = hashlib.sha1(
            (requirement_id + "|" + field + "|" + normalized).encode("utf-8")).hexdigest()[:10]
        scenario_id = f"{requirement_id}::SEM::{digest}"
        if scenario_id in existing_ids:
            continue
        support, channel = _verbatim_support(text, channels)
        if support:
            normalized_quote = _normalize_semantic_text(support)
            # 同一句原文的等价改写只保留第一条（通常是信息最完整的规则）。
            if normalized_quote in covered_quotes:
                continue
            covered_quotes.add(normalized_quote)
        existing_ids.add(scenario_id)
        supported = bool(support)
        marker, ac_text = _match_acceptance(support, acs)
        from_clarification = bool(clarification_text and support and support in clarification_text)
        scenarios.append({
            "scenario_id": scenario_id,
            "requirement_id": requirement_id,
            "risk_id": "SEMANTIC_" + category,
            "risk_category": "SEMANTIC_" + category,
            "risk_question": text[:300],
            "status": "SUPPORTED" if supported else "NEEDS_CONFIRMATION",
            "evidence_quote": support,
            "expected_result_basis": support,
            "threshold": {},
            "source_authority": ("NONE" if not supported else
                                 "HUMAN_APPROVED_CLARIFICATION" if from_clarification
                                 else "UPLOADED_REQUIREMENT"),
            "evidence_source": ("SEMANTIC_DERIVED_SUPPORTED" if supported
                                else "ENHANCED_ONLY"),
            "semantic_field": field,
            "semantic_text": text,
            "standard": ("SEMANTIC_DERIVED_SUPPORTED" if supported else "NEEDS_CONFIRMATION"),
            "tool_observation_id": "",
            "status_reason": ("增强语义与原文存在逐字可定位的等价片段（来源：" + channel + "）。"
                              if supported else
                              "增强语义提出了可测试目标，但原文中找不到逐字依据；"
                              "只能作为待确认候选。"),
            "pending_reason": "" if supported else "NO_VERBATIM_SOURCE_IN_BASE",
            "acceptance_criterion_id": ("AC" + marker if marker else ""),
            "source_criterion_label": ("原文第" + marker + "条" if marker else ""),
            "source_criterion_text": ac_text if marker else "",
            "evidence_source_line": (base_text.find(support) >= 0 and
                                     base_text.count("\n", 0, base_text.find(support)) + 1) or None,
        })
    return scenarios


def _react_index(react_observations) -> dict:
    """按 requirement_id 归集已校验的只读工具观察。"""
    index = {}
    for position, action in enumerate(react_observations or []):
        if not isinstance(action, dict):
            continue
        observation = action.get("observation")
        if not isinstance(observation, dict) or "error" in observation:
            continue
        requirement_id = str(observation.get("requirement_id") or "").strip()
        if not requirement_id:
            continue
        index.setdefault(requirement_id, []).append({
            "tool": action.get("tool"),
            "observation": observation,
            "observation_id": f"react#{position}",
        })
    return index


def plan_requirements(requirements: Any, knowledge: dict | None = None,
                      react_observations: list[dict] | None = None) -> dict:
    """Return candidate questions; unsupported items cannot become confirmed outcomes."""
    knowledge = knowledge or load_knowledge()
    reqs = normalize_requirements(requirements)
    raw_requirements = (requirements.get('requirements', []) if isinstance(requirements, dict)
                        else requirements if isinstance(requirements, list) else [])
    raw_index = {}
    if isinstance(raw_requirements, list):
        for _pos, _raw in enumerate(raw_requirements):
            if isinstance(_raw, dict):
                _raw_id = next((str(_raw.get(k)).strip() for k in _ID_FIELDS
                                if _raw.get(k) is not None and str(_raw[k]).strip()), '')
                if _raw_id:
                    raw_index[_raw_id] = (_pos, _raw)
    entries = []
    conflicts = []
    conflicts_detected = []
    react_by_requirement = _react_index(react_observations)
    for requirement in reqs:
        rid, text = requirement["requirement_id"], requirement["source_text"]
        _raw_pos, _raw_req = raw_index.get(rid, (None, {}))
        enhanced = extract_enhanced_semantics(_raw_req)
        # Evidence may only come from the uploaded Base description (which
        # includes the human-approved clarification block). Enhanced fields are
        # candidate hints; treating them as source would let a paraphrase
        # "support" itself and inflate SUPPORTED scenarios.
        _base_text = ""
        if isinstance(_raw_req, dict):
            _base_text = str(_raw_req.get("description") or "").strip()
        _base_text = _base_text or text
        thresholds = extract_explicit_thresholds(_base_text)
        conflicts.extend(compare_mock_facts(rid, _base_text, knowledge))

        # 候选来源 1/2：原始原文 + Enhanced 语义层（非权威，只做候选发现）
        candidates = {risk["risk_id"]: dict(risk)
                      for risk in matching_risk_patterns(text, knowledge)}
        if enhanced["text"]:
            for risk in matching_risk_patterns(enhanced["text"], knowledge):
                candidates.setdefault(risk["risk_id"], dict(risk))

        # 候选来源 3：ReAct 只读工具观察（已校验、无 error）
        observations = react_by_requirement.get(rid, [])
        react_hints = {}
        for item in observations:
            if item["tool"] != "lookup_risk_questions":
                continue
            for question in (item["observation"].get("risk_questions") or []):
                risk_id = str(question.get("risk_id") or "").strip()
                if not risk_id:
                    continue
                react_hints.setdefault(risk_id, {
                    "risk_id": risk_id,
                    "risk_category": "REACT_RISK_HINT",
                    "scenario_question": str(question.get("question") or ""),
                    "evidence_triggers": [],
                    "observation_id": item["observation_id"],
                })
                candidates.setdefault(risk_id, dict(react_hints[risk_id]))

        # 工具给出的金额限制只有在原文能逐字定位时才算来源。
        tool_limit_quotes = {}
        for item in observations:
            if item["tool"] != "check_explicit_amount_limits":
                continue
            for key, limit in (item["observation"].get("limits") or {}).items():
                quote = str((limit or {}).get("quote") or "").strip()
                if quote and quote in _base_text:
                    tool_limit_quotes[key] = {
                        "quote": quote,
                        "observation_id": item["observation_id"],
                        "value": str((limit or {}).get("value") or ""),
                        "currency": str((limit or {}).get("currency") or "UNKNOWN"),
                    }

        scenarios = []
        for risk in candidates.values():
            risk_id = risk["risk_id"]
            triggers = [str(t) for t in (risk.get("evidence_triggers") or [])]
            trigger_clause = _evidence_clause(_base_text, triggers) if triggers else ""
            explicit = (thresholds.get("min_transfer_amount") if risk_id == "TRANSFER_MIN"
                        else thresholds.get("max_transfer_amount") if risk_id == "TRANSFER_MAX"
                        else None)
            evidence_source = "NONE"
            tool_observation_id = ""
            evidence = ""
            status = "NEEDS_CONFIRMATION"
            reason = ""
            if risk_id in ("TRANSFER_MIN", "TRANSFER_MAX"):
                if explicit:
                    evidence, evidence_source = explicit.get("quote", ""), "BASE_REQUIREMENT"
                else:
                    key = ("min_transfer_amount" if risk_id == "TRANSFER_MIN"
                           else "max_transfer_amount")
                    if key in tool_limit_quotes:
                        evidence = tool_limit_quotes[key]["quote"]
                        evidence_source = "REACT_TOOL_VERIFIED"
                        tool_observation_id = tool_limit_quotes[key]["observation_id"]
                status = "SUPPORTED" if evidence else "NEEDS_CONFIRMATION"
            elif trigger_clause and _normative(trigger_clause):
                evidence, evidence_source = trigger_clause, "BASE_REQUIREMENT"
                status = "SUPPORTED"
            elif enhanced["text"] and triggers and any(
                    trigger.casefold() in enhanced["text"].casefold() for trigger in triggers):
                status = "NEEDS_CONFIRMATION"
                reason = "ENHANCED_ONLY_NO_BASE_EVIDENCE"
            elif risk_id in react_hints:
                status = "NEEDS_CONFIRMATION"
                reason = "REACT_HINT_ONLY"
            if status == "SUPPORTED":
                decision_reason = ("原文明确给出金额限制，已核对原文引用。"
                                   if explicit else
                                   "原始需求中存在包含该风险触发词的规范性表述；"
                                   "仍需人工确认场景语义。")
            elif reason == "ENHANCED_ONLY_NO_BASE_EVIDENCE":
                decision_reason = ("AI 增强语义提示该风险，但原始 Requirement/AC 里"
                                   "没有可引用的依据；不得据此判 SUPPORTED。")
            elif reason == "REACT_HINT_ONLY":
                decision_reason = ("ReAct 只读工具提出了该风险候选，但没有找到"
                                   "原始需求依据；需业务确认。")
            elif risk_id in ("TRANSFER_MIN", "TRANSFER_MAX"):
                decision_reason = ("原始 Requirement 没有明确的该项金额阈值；"
                                   "不能采用合成知识库中的数值。")
            else:
                decision_reason = ("知识库提示了此类风险，但没有找到足以确认"
                                   "业务处理结果的明确需求表述。")
            # ReAct / Enhanced 与 Base 的确定性冲突：Base 优先并记录。
            _scenario_conflicts = []
            if risk_id in ("TRANSFER_MIN", "TRANSFER_MAX"):
                _key = ("min_transfer_amount" if risk_id == "TRANSFER_MIN"
                        else "max_transfer_amount")
                _tool = tool_limit_quotes.get(_key)
                if explicit and _tool:
                    _base_value = str(explicit.get("value"))
                    _tool_value = str(_tool.get("value") or "")
                    _currency_differs = (explicit.get("currency") not in ("UNKNOWN", "")
                                         and _tool.get("currency") not in ("UNKNOWN", "")
                                         and explicit.get("currency") != _tool.get("currency"))
                    if _tool_value and (_tool_value != _base_value or _currency_differs):
                        _scenario_conflicts.append({
                            "type": "REACT_VS_BASE",
                            "requirement_id": rid,
                            "field": _key,
                            "base_value": _base_value,
                            "base_currency": explicit.get("currency", "UNKNOWN"),
                            "observation_value": _tool_value,
                            "observation_currency": _tool.get("currency"),
                            "base_quote": explicit.get("quote", ""),
                            "observation_id": _tool.get("observation_id", ""),
                            "authority": "BASE_REQUIREMENT",
                            "resolution": "BASE_WINS",
                        })
                if explicit:
                    for _item in enhanced.get("items") or []:
                        _parsed = extract_explicit_thresholds(_item.get("text", ""))
                        _candidate = _parsed.get(_key)
                        if not _candidate:
                            continue
                        if (str(_candidate.get("value")) != str(explicit.get("value"))
                                or (_candidate.get("currency") not in ("UNKNOWN", "")
                                    and explicit.get("currency") not in ("UNKNOWN", "")
                                    and _candidate.get("currency") != explicit.get("currency"))):
                            _scenario_conflicts.append({
                                "type": "ENHANCED_VS_BASE",
                                "requirement_id": rid,
                                "field": _key,
                                "base_value": str(explicit.get("value")),
                                "base_currency": explicit.get("currency", "UNKNOWN"),
                                "enhanced_value": str(_candidate.get("value")),
                                "enhanced_currency": _candidate.get("currency", "UNKNOWN"),
                                "base_quote": explicit.get("quote", ""),
                                "enhanced_quote": _candidate.get("quote", ""),
                                "authority": "BASE_REQUIREMENT",
                                "resolution": "BASE_WINS",
                            })
            if _scenario_conflicts:
                conflicts_detected.extend(_scenario_conflicts)

            position = _base_text.find(evidence) if evidence else -1
            source_line = (_base_text.count("\n", 0, position) + 1) if position >= 0 else None
            ac_candidates = list(re.finditer(
                r"\bAC\s*[-_#:]?\s*\d+[A-Za-z]?\b|验收标准\s*[-：:#]?\s*\d+",
                evidence, re.I)) if evidence else []
            ac_id = ac_candidates[-1].group(0) if ac_candidates else ""
            _ac_source = (_planner_structured_ac_link(_raw_req, evidence, _raw_pos)
                          if _raw_pos is not None and evidence else {})
            scenarios.append({
                "scenario_id": f"{rid}::{risk_id}",
                "requirement_id": rid,
                "risk_id": risk_id,
                "risk_category": risk.get("risk_category", ""),
                "risk_question": risk.get("scenario_question", ""),
                "status": status,
                "evidence_quote": evidence,
                "expected_result_basis": evidence if status == "SUPPORTED" else "",
                "threshold": explicit or {},
                "source_authority": ("UPLOADED_REQUIREMENT"
                                     if evidence_source == "BASE_REQUIREMENT" else
                                     "REACT_TOOL_VERIFIED"
                                     if evidence_source == "REACT_TOOL_VERIFIED" else "NONE"),
                "evidence_source": evidence_source,
                "tool_observation_id": tool_observation_id,
                "status_reason": decision_reason,
                "pending_reason": decision_reason if status != "SUPPORTED" else "",
                "acceptance_criterion_id": ac_id,
                "evidence_source_line": source_line,
                "source_criterion_label": _ac_source.get("source_criterion_label", ""),
                "source_criterion_text": _ac_source.get("source_criterion_text", ""),
                "source_criterion_path": _ac_source.get("source_criterion_path", ""),
                "conflict": (None if not _scenario_conflicts else
                             _scenario_conflicts[0] if len(_scenario_conflicts) == 1
                             else _scenario_conflicts),
            })
        # 开放式语义场景：直接来自 Enhancement 语义结构，不要求目录里有 risk_id。
        _ac_list = []
        if isinstance(_raw_req, dict):
            _raw_acs = _raw_req.get("acceptance_criteria") or []
            if isinstance(_raw_acs, list):
                _ac_list = [str(ac) for ac in _raw_acs if str(ac).strip()]
        _existing_ids = {scenario["scenario_id"] for scenario in scenarios}
        # 已被风险目录场景引用的原文句不再重复生成语义/通用场景。
        _covered_quotes = {_normalize_semantic_text(s.get("evidence_quote"))
                           for s in scenarios if s.get("evidence_quote")}
        _clarification_text = ""
        if "【业务澄清" in _base_text:
            _clarification_text = _base_text[_base_text.index("【业务澄清"):]
        scenarios.extend(derive_semantic_scenarios(
            rid, _base_text, _ac_list, enhanced, _existing_ids,
            covered_quotes=_covered_quotes, clarification_text=_clarification_text))
        scenarios.extend(derive_generic_scenarios(
            rid, _base_text, _ac_list, _existing_ids,
            covered_quotes=_covered_quotes, clarification_text=_clarification_text))
        scenarios = _dedupe_scenarios(scenarios)

        entries.append({
            "requirement_id": rid,
            "source_text": _base_text,
            "acceptance_criteria": _ac_list,
            "explicit_thresholds": thresholds,
            "enhanced_semantics": enhanced["items"],
            "react_observations_used": [item["observation_id"] for item in observations],
            "scenario_candidates": scenarios,
        })
    return {
        "schema_version": "BANK_V1.0",
        "catalogue_id": knowledge["knowledge_id"],
        "catalogue_is_synthetic": True,
        "source_policy": "REQUIREMENT_WINS",
        "requirements": entries,
        "conflicts": conflicts_detected,
        "mock_conflicts": conflicts,
        "tool_observations": list(react_observations or []),
        "stats": {
            "requirements": len(entries),
            "supported_scenarios": sum(s["status"] == "SUPPORTED" for e in entries for s in e["scenario_candidates"]),
            "pending_scenarios": sum(s["status"] == "NEEDS_CONFIRMATION" for e in entries for s in e["scenario_candidates"]),
            "mock_conflicts": len(conflicts),
            "source_conflicts": len(conflicts_detected),
        },
    }


def _scenario_rank(scenario: dict) -> tuple:
    """Higher is better when two derived candidates restate one sentence."""
    return (
        1 if scenario.get("status") == "SUPPORTED" else 0,
        1 if scenario.get("acceptance_criterion_id") else 0,
        len(_normalize_semantic_text(scenario.get("evidence_quote") or "")),
        len(_normalize_semantic_text(scenario.get("risk_question") or "")),
    )


def _is_derived_scenario(scenario: dict) -> bool:
    scenario_id = str(scenario.get("scenario_id") or "")
    return "::SEM::" in scenario_id or "::GEN::" in scenario_id


def _dedupe_scenarios(scenarios: list[dict]) -> list[dict]:
    """Merge semantic duplicates, source duplicates and same-AC equivalents.

    Two candidates that cite the same verbatim sentence are the same business
    rule written twice (enhanced "business_rules" vs "normal_scenarios").
    Risk-catalogue candidates are kept (each carries a distinct risk id); only
    the strongest derived restatement per cited sentence remains.
    """
    seen = set()
    unique = []
    for scenario in scenarios:
        key = (_normalize_semantic_text(scenario.get("evidence_quote") or ""),
               _normalize_semantic_text(scenario.get("risk_question") or ""))
        if key != ("", "") and key in seen:
            continue
        seen.add(key)
        unique.append(scenario)
    best_derived: dict[str, int] = {}
    risk_quotes = {_normalize_semantic_text(scenario.get("evidence_quote") or "")
                   for scenario in unique if not _is_derived_scenario(scenario)}
    risk_quotes.discard("")
    for index, scenario in enumerate(unique):
        if not _is_derived_scenario(scenario):
            continue
        quote = _normalize_semantic_text(scenario.get("evidence_quote") or "")
        if not quote:
            continue
        # The risk-catalogue scenario already carries this exact sentence.
        if quote in risk_quotes:
            continue
        current = best_derived.get(quote)
        if current is None or _scenario_rank(scenario) > _scenario_rank(unique[current]):
            best_derived[quote] = index
    result = []
    for index, scenario in enumerate(unique):
        if _is_derived_scenario(scenario):
            quote = _normalize_semantic_text(scenario.get("evidence_quote") or "")
            if quote and quote in risk_quotes:
                continue
            if quote and best_derived.get(quote, index) != index:
                continue
        result.append(scenario)
    return result


def _select_generator_context_global(plan: dict, *, max_chars: int = 28000) -> dict:
    """Choose the most valuable candidates that actually fit the budget.

    The original Requirement and its Acceptance Criteria stay in the Generator
    prompt (this add-on is append-only), and each requirement block in this
    context always keeps its source AC list.  Only *derived risk candidates*
    are ranked and dropped when the budget is exhausted: SUPPORTED with a real
    AC first, then SUPPORTED quotes, then NEEDS_CONFIRMATION.  Nothing is
    silently truncated: every drop is counted and reported.
    """
    if plan.get("source_policy") != "REQUIREMENT_WINS" or not plan.get("catalogue_is_synthetic"):
        raise ValueError("Banking plan 缺少强制 Requirement 优先规则。")
    # Only deterministic observations returned by our read-only tool allowlist
    # may enter Generator context. Never include the model's private reasoning.
    vetted_tools = {"read_requirement", "lookup_risk_questions", "check_explicit_amount_limits"}
    tool_evidence = []
    for action in plan.get("tool_observations", []):
        if isinstance(action, dict) and action.get("tool") in vetted_tools:
            observation = action.get("observation")
            if isinstance(observation, dict) and "error" not in observation:
                # The Generator already sees the full uploaded Requirement. Do
                # not repeat up to 12K of source text from read_requirement.
                if action["tool"] == "read_requirement":
                    observation = {"requirement_id": observation.get("requirement_id"),
                                   "authority": "UPLOADED_REQUIREMENT",
                                   "verified_read": True}
                tool_evidence.append({"tool": action["tool"], "observation": observation})

    def to_item(item):
        return {
            "risk_id": item["risk_id"],
            "question": item["risk_question"],
            "evidence_status": item["status"],
            "verbatim_requirement_evidence": item["evidence_quote"],
            "threshold_from_requirement": item["threshold"],
            "scenario_origin": item.get("evidence_source", ""),
            "semantic_field": item.get("semantic_field", ""),
            "acceptance_criterion_id": item.get("acceptance_criterion_id", ""),
            "acceptance_criterion_label": item.get("source_criterion_label", ""),
        }

    def source_acs(req):
        values = []
        original_positions = req.get("_ac_original_indices")
        for local_position, ac in enumerate(req.get("acceptance_criteria") or [],
                                             start=1):
            text = _strip_bullet(str(ac or ""))
            if not text:
                continue
            marker = str(local_position)
            if (isinstance(original_positions, list)
                    and local_position - 1 < len(original_positions)):
                marker = str(original_positions[local_position - 1])
            match = _ACCEPTANCE_MARKER.match(text)
            if match:
                marker = match.group(1)
                text = text[match.end():]
            values.append({"label": "原文第" + marker + "条",
                           "original_index": int(marker),
                           "text": text.strip()})
        return values

    blocks = []
    for req in plan["requirements"]:
        grouped = {"SUPPORTED_AC": [], "SUPPORTED": [], "PENDING": []}
        for item in req["scenario_candidates"]:
            if item.get("status") == "SUPPORTED" and item.get("acceptance_criterion_id"):
                grouped["SUPPORTED_AC"].append(item)
            elif item.get("status") == "SUPPORTED":
                grouped["SUPPORTED"].append(item)
            else:
                grouped["PENDING"].append(item)
        blocks.append({
            "requirement_id": req["requirement_id"],
            "source_acceptance_criteria": source_acs(req),
            "risk_candidates": [],
            "_order": grouped,
            "counts": {
                "available": len(req["scenario_candidates"]),
                "supported": len(grouped["SUPPORTED_AC"]) + len(grouped["SUPPORTED"]),
                "pending": len(grouped["PENDING"]),
            },
        })

    payload = {"risk_plan": [{"requirement_id": b["requirement_id"],
                              "source_acceptance_criteria": b["source_acceptance_criteria"],
                              "risk_candidates": []} for b in blocks],
               "verified_tool_observations": tool_evidence}
    selected = {b["requirement_id"]: 0 for b in blocks}
    dropped = {b["requirement_id"]: 0 for b in blocks}
    selected_ids = []
    dropped_ids = []
    header_prefix = (
        "\n\n### BANK_V1 RISK SCENARIO PLAN (SIMULATED NON-AUTHORITATIVE CATALOGUE)\n"
        "Authoritative source is ONLY the uploaded requirements and approved supplementary specifications.\n"
        "Risk questions are prompts for coverage, NOT bank rules.\n"
        "For SUPPORTED use exact cited requirement text to write test steps/expected results.\n"
        "For NEEDS_CONFIRMATION output Requirement Gap or human-review note; "
        "NEVER invent a definite business outcome.\n"
        "If any simulated catalogue value conflicts with the uploaded requirement, "
        "always choose the requirement.\n"
        "### ACCEPTANCE-CRITERION ATTRIBUTION (SAME OUTPUT, NO EXTRA CALL)\n"
        "Every test case must also carry two extra fields:\n"
        "- ac_ref: the 1-based position of the acceptance_criteria item of the SAME "
        "requirement that this case verifies, written exactly as \"原文第N条\" "
        "(several items: at most 3, ascending, joined with \"、\"). Use \"\" when that "
        "requirement has no acceptance_criteria list.\n"
        "- ac_reason: one short sentence (<=40 characters) explaining why this case "
        "verifies that item, in the requirement's language.\n"
        "Never invent an AC number: ac_ref may only point at items that exist under "
        "the case's own requirement_id.\n"
    )
    # The fixed explanation is part of the prompt: budget it too.
    budget = max(0, max_chars - len(header_prefix) - len("SCENARIO_PLAN_JSON=\n"))

    def serialize():
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    # Round-robin so one large requirement cannot starve the other.
    for layer in ("SUPPORTED_AC", "SUPPORTED", "PENDING"):
        for position, block in enumerate(blocks):
            target = payload["risk_plan"][position]["risk_candidates"]
            for item in block["_order"][layer]:
                target.append(to_item(item))
                if len(serialize()) > budget:
                    target.pop()
                    dropped[block["requirement_id"]] += 1
                    dropped_ids.append({
                        "scenario_id": item.get("scenario_id", ""),
                        "requirement_id": block["requirement_id"],
                        "status": item.get("status", ""),
                        "reason": "BATCH_BUDGET_EXHAUSTED",
                    })
                    continue
                selected[block["requirement_id"]] += 1
                selected_ids.append({
                    "scenario_id": item.get("scenario_id", ""),
                    "requirement_id": block["requirement_id"],
                    "status": item.get("status", ""),
                })
    context = serialize()
    for block in blocks:
        block.pop("_order", None)
        block["counts"]["selected"] = selected[block["requirement_id"]]
        block["counts"]["dropped"] = dropped[block["requirement_id"]]
    header = header_prefix + f"SCENARIO_PLAN_JSON={context}\n"
    return {
        "text": header,
        "chars": len(header),
        "max_chars": max_chars,
        "selected": sum(selected.values()),
        "dropped": sum(dropped.values()),
        "selected_ids": selected_ids,
        "dropped_ids": dropped_ids,
        "by_requirement": {
            block["requirement_id"]: {
                "available": block["counts"]["available"],
                "selected": block["counts"]["selected"],
                "dropped": block["counts"]["dropped"],
                "source_acs": len(block["source_acceptance_criteria"]),
            } for block in blocks
        },
        "source_acs_kept": all(block["source_acceptance_criteria"]
                               for block in blocks),
    }


def _scenario_ac_reference(candidate: dict, total_acs: int):
    """Resolve only explicit AC metadata; never infer from wording."""
    markers = []
    claim_without_number = False
    for key in ("acceptance_criterion_id", "source_criterion_label"):
        raw = str(candidate.get(key) or "").strip()
        if not raw:
            continue
        found = [int(value) for value in re.findall(r"\d{1,3}", raw)]
        if not found:
            if key == "acceptance_criterion_id":
                claim_without_number = True
            continue
        markers.extend(found)
    if claim_without_number and not markers:
        return None, "AMBIGUOUS"
    if not markers:
        return None, "UNLABELED"
    unique = sorted(set(markers))
    if len(unique) != 1:
        return None, "AMBIGUOUS"
    index = unique[0]
    if not 1 <= index <= total_acs:
        return None, "INVALID"
    return index, "LABELED"


def _select_generator_context_ac_scope(
    plan: dict, *, max_chars: int, target_requirement_ids,
    target_ac_indices,
) -> dict:
    """AC-scoped variant of the target-Requirement selector.

    AC indices are ORIGINAL 1-based positions.  Only the selected original ACs
    are serialized; AC-specific scenarios are included only when their explicit
    marker is one of those positions.  Unlabelled requirement-level scenarios
    and other ACs' scenarios stay in the global plan and are reported as
    unassigned / out-of-scope, never as dropped.
    """
    if isinstance(target_ac_indices, dict):
        raw_scopes = {
            str(key): list(values or [])
            for key, values in target_ac_indices.items()
        }
        if target_requirement_ids is None:
            target_requirement_ids = list(raw_scopes)
    else:
        raw_scopes = {}
        if target_requirement_ids is None:
            raise ValueError(
                "target_ac_indices requires target_requirement_ids.")
        provided_ids = [str(value or "").strip()
                        for value in target_requirement_ids or []]
        provided_ids = [value for value in provided_ids if value]
        if len(provided_ids) != 1:
            raise ValueError(
                "A flat target_ac_indices requires exactly one target Requirement.")
        raw_scopes[provided_ids[0]] = list(target_ac_indices or [])

    target_ids = []
    seen_ids = set()
    for value in target_requirement_ids or []:
        requirement_id = str(value or "").strip()
        if requirement_id and requirement_id not in seen_ids:
            seen_ids.add(requirement_id)
            target_ids.append(requirement_id)

    all_requirements = list(plan.get("requirements") or [])
    by_id = {str(req.get("requirement_id") or ""): req
             for req in all_requirements}
    target_set = set(target_ids)
    unknown_ids = [rid for rid in target_ids if rid not in by_id]

    out_of_scope_ids = []
    out_of_scope_ac_ids = []
    unassigned_ids = []
    ambiguous_ids = []
    invalid_scope = {}
    empty_scope = {}
    target_scopes = {}
    filtered_targets = []

    for req in all_requirements:
        requirement_id = str(req.get("requirement_id") or "")
        if requirement_id not in target_set:
            for candidate in req.get("scenario_candidates") or []:
                out_of_scope_ids.append({
                    "scenario_id": candidate.get("scenario_id", ""),
                    "requirement_id": requirement_id,
                    "reason": "OUT_OF_SCOPE_FOR_BATCH",
                })
            continue

        acs = list(req.get("acceptance_criteria") or [])
        total_acs = len(acs)
        raw_scope = raw_scopes.get(requirement_id)
        if raw_scope is None:
            scope = list(range(1, total_acs + 1))
        else:
            scope = []
            for value in raw_scope:
                try:
                    index = int(value)
                except (TypeError, ValueError):
                    invalid_scope.setdefault(requirement_id, []).append(value)
                    continue
                if 1 <= index <= total_acs:
                    if index not in scope:
                        scope.append(index)
                else:
                    invalid_scope.setdefault(requirement_id, []).append(index)
            scope.sort()
        target_scopes[requirement_id] = scope
        if not scope:
            empty_scope[requirement_id] = []
            continue

        scoped_req = dict(req)
        scoped_req["acceptance_criteria"] = [acs[index - 1] for index in scope]
        scoped_req["_ac_original_indices"] = list(scope)
        in_scope_candidates = []
        for candidate in req.get("scenario_candidates") or []:
            marker, attribution = _scenario_ac_reference(candidate, total_acs)
            if attribution == "UNLABELED":
                unassigned_ids.append({
                    "scenario_id": candidate.get("scenario_id", ""),
                    "requirement_id": requirement_id,
                    "reason": "REQUIREMENT_LEVEL_UNASSIGNED",
                })
                continue
            if attribution in ("AMBIGUOUS", "INVALID"):
                ambiguous_ids.append({
                    "scenario_id": candidate.get("scenario_id", ""),
                    "requirement_id": requirement_id,
                    "reason": ("AMBIGUOUS_AC_ATTRIBUTION"
                               if attribution == "AMBIGUOUS"
                               else "INVALID_AC_ATTRIBUTION"),
                })
                continue
            if marker not in scope:
                out_of_scope_ac_ids.append({
                    "scenario_id": candidate.get("scenario_id", ""),
                    "requirement_id": requirement_id,
                    "ac_index": marker,
                    "reason": "OUT_OF_SCOPE_FOR_AC_BATCH",
                })
                continue
            in_scope_candidates.append(candidate)
        scoped_req["scenario_candidates"] = in_scope_candidates
        filtered_targets.append(scoped_req)

    if not filtered_targets:
        return {
            "text": "",
            "chars": 0,
            "max_chars": max_chars,
            "selected": 0,
            "dropped": 0,
            "selected_ids": [],
            "dropped_ids": [],
            "out_of_scope": len(out_of_scope_ids),
            "out_of_scope_ids": out_of_scope_ids,
            "out_of_scope_ac": len(out_of_scope_ac_ids),
            "out_of_scope_ac_ids": out_of_scope_ac_ids,
            "requirement_level_unassigned": len(unassigned_ids),
            "requirement_level_unassigned_ids": unassigned_ids,
            "ambiguous_ac_attribution": len(ambiguous_ids),
            "ambiguous_ac_attribution_ids": ambiguous_ids,
            "plan_candidates": sum(
                len(req.get("scenario_candidates") or [])
                for req in all_requirements),
            "accounted": (len(out_of_scope_ids) + len(out_of_scope_ac_ids)
                          + len(unassigned_ids) + len(ambiguous_ids)),
            "too_large": True,
            "too_large_reason": ("INVALID_AC_SCOPE" if invalid_scope
                                 else "EMPTY_AC_SCOPE" if empty_scope
                                 else "NO_TARGET_REQUIREMENTS"),
            "target_requirement_ids": target_ids,
            "target_ac_scope": target_scopes,
            "invalid_ac_scope": invalid_scope,
            "empty_ac_scope": empty_scope,
            "unknown_target_requirement_ids": unknown_ids,
            "by_requirement": {
                str(req.get("requirement_id") or ""): {
                    "available": len(req.get("scenario_candidates") or []),
                    "selected": 0,
                    "dropped": 0,
                    "out_of_scope": len(req.get("scenario_candidates") or []),
                    "out_of_scope_ac": 0,
                    "requirement_level_unassigned": 0,
                    "source_acs": len(req.get("acceptance_criteria") or []),
                } for req in all_requirements
            },
            "source_acs_kept": False,
            "ac_scope_applied": True,
        }

    filtered_plan = dict(plan)
    filtered_plan["requirements"] = filtered_targets
    filtered_plan["tool_observations"] = [
        action for action in (plan.get("tool_observations") or [])
        if (not str(action.get("requirement_id") or "").strip()
            or str(action.get("requirement_id")) in target_set)
    ]
    base = _select_generator_context_global(filtered_plan, max_chars=max_chars)
    too_large = base["chars"] > max_chars or bool(invalid_scope) or bool(empty_scope)
    if too_large:
        in_scope_count = sum(
            len(req.get("scenario_candidates") or [])
            for req in filtered_targets)
        base["text"] = ""
        base["selected"] = 0
        base["dropped"] = in_scope_count
        base["selected_ids"] = []
        base["dropped_ids"] = [
            {"scenario_id": candidate.get("scenario_id", ""),
             "requirement_id": req.get("requirement_id", ""),
             "status": candidate.get("status", ""),
             "reason": "TARGET_ACS_EXCEED_BUDGET"}
            for req in filtered_targets
            for candidate in req.get("scenario_candidates") or []
        ]
        base["by_requirement"] = {
            req["requirement_id"]: {
                "available": len(req.get("scenario_candidates") or []),
                "selected": 0,
                "dropped": len(req.get("scenario_candidates") or []),
                "out_of_scope_ac": 0,
                "requirement_level_unassigned": 0,
                "source_acs": len(req.get("acceptance_criteria") or []),
            } for req in filtered_targets
        }
    base["too_large"] = too_large
    base["too_large_reason"] = (
        "INVALID_AC_SCOPE" if invalid_scope else
        "EMPTY_AC_SCOPE" if empty_scope else
        "TARGET_ACS_EXCEED_BUDGET" if too_large else "")
    base["target_requirement_ids"] = target_ids
    base["target_ac_scope"] = target_scopes
    base["invalid_ac_scope"] = invalid_scope
    base["empty_ac_scope"] = empty_scope
    base["unknown_target_requirement_ids"] = unknown_ids
    base["ac_scope_applied"] = True
    base["out_of_scope"] = len(out_of_scope_ids)
    base["out_of_scope_ids"] = out_of_scope_ids
    base["out_of_scope_ac"] = len(out_of_scope_ac_ids)
    base["out_of_scope_ac_ids"] = out_of_scope_ac_ids
    base["requirement_level_unassigned"] = len(unassigned_ids)
    base["requirement_level_unassigned_ids"] = unassigned_ids
    base["ambiguous_ac_attribution"] = len(ambiguous_ids)
    base["ambiguous_ac_attribution_ids"] = ambiguous_ids
    base["plan_candidates"] = sum(
        len(req.get("scenario_candidates") or [])
        for req in all_requirements)
    base["accounted"] = (base["selected"] + base["dropped"]
                         + len(out_of_scope_ids) + len(out_of_scope_ac_ids)
                         + len(unassigned_ids) + len(ambiguous_ids))
    by_requirement = {}
    scope_lookup = {req["requirement_id"]: req for req in filtered_targets}
    for req in all_requirements:
        requirement_id = str(req.get("requirement_id") or "")
        if requirement_id in scope_lookup:
            entry = dict((base.get("by_requirement") or {}).get(
                requirement_id) or {})
            entry["out_of_scope_ac"] = sum(
                1 for item in out_of_scope_ac_ids
                if item["requirement_id"] == requirement_id)
            entry["requirement_level_unassigned"] = sum(
                1 for item in unassigned_ids
                if item["requirement_id"] == requirement_id)
            entry["source_acs"] = len(
                scope_lookup[requirement_id].get("acceptance_criteria") or [])
        else:
            entry = {
                "available": len(req.get("scenario_candidates") or []),
                "selected": 0,
                "dropped": 0,
                "out_of_scope": len(req.get("scenario_candidates") or []),
                "out_of_scope_ac": 0,
                "requirement_level_unassigned": 0,
                "source_acs": len(req.get("acceptance_criteria") or []),
            }
        by_requirement[requirement_id] = entry
    base["by_requirement"] = by_requirement
    return base


def select_generator_context(plan: dict, *, max_chars: int = 28000,
                             target_requirement_ids=None,
                             target_ac_indices=None) -> dict:
    """Select BANK_V1 context for the current Generator batch.

    ``target_requirement_ids=None`` keeps the legacy whole-document selection
    (used by standalone rendering/tests).  When target IDs are supplied by the
    batch metadata, only those Requirements and their original ACs are
    budgeted; all other Requirements are marked OUT_OF_SCOPE_FOR_BATCH and are
    never counted as dropped.

    ``target_ac_indices`` optionally narrows a target Requirement to ORIGINAL
    1-based AC positions.  A flat list is allowed for exactly one target
    Requirement; a dict is allowed for multiple Requirements.
    """
    if target_ac_indices is not None:
        return _select_generator_context_ac_scope(
            plan, max_chars=max_chars,
            target_requirement_ids=target_requirement_ids,
            target_ac_indices=target_ac_indices)
    if target_requirement_ids is None:
        result = _select_generator_context_global(plan, max_chars=max_chars)
        result.setdefault("too_large", False)
        result.setdefault("too_large_reason", "")
        return result

    target_ids = []
    seen_ids = set()
    for value in target_requirement_ids or []:
        requirement_id = str(value or "").strip()
        if requirement_id and requirement_id not in seen_ids:
            seen_ids.add(requirement_id)
            target_ids.append(requirement_id)

    all_requirements = list(plan.get("requirements") or [])
    target_set = set(target_ids)
    target_requirements = [req for req in all_requirements
                           if str(req.get("requirement_id") or "") in target_set]
    unknown_ids = [rid for rid in target_ids
                   if rid not in {str(req.get("requirement_id") or "")
                                  for req in all_requirements}]
    out_of_scope_ids = []
    for req in all_requirements:
        requirement_id = str(req.get("requirement_id") or "")
        if requirement_id in target_set:
            continue
        for candidate in req.get("scenario_candidates") or []:
            out_of_scope_ids.append({
                "scenario_id": candidate.get("scenario_id", ""),
                "requirement_id": requirement_id,
                "reason": "OUT_OF_SCOPE_FOR_BATCH",
            })

    if not target_requirements:
        return {
            "text": "",
            "chars": 0,
            "max_chars": max_chars,
            "selected": 0,
            "dropped": 0,
            "selected_ids": [],
            "dropped_ids": [],
            "out_of_scope": len(out_of_scope_ids),
            "out_of_scope_ids": out_of_scope_ids,
            "plan_candidates": len(out_of_scope_ids),
            "accounted": len(out_of_scope_ids),
            "too_large": True,
            "too_large_reason": "NO_TARGET_REQUIREMENTS",
            "target_requirement_ids": target_ids,
            "unknown_target_requirement_ids": unknown_ids,
            "by_requirement": {
                str(req.get("requirement_id") or ""): {
                    "available": len(req.get("scenario_candidates") or []),
                    "selected": 0,
                    "dropped": 0,
                    "out_of_scope": len(req.get("scenario_candidates") or []),
                    "source_acs": len(req.get("acceptance_criteria") or []),
                } for req in all_requirements
            },
            "source_acs_kept": False,
        }

    filtered_plan = dict(plan)
    filtered_plan["requirements"] = target_requirements
    filtered_plan["tool_observations"] = [
        action for action in (plan.get("tool_observations") or [])
        if (not str(action.get("requirement_id") or "").strip()
            or str(action.get("requirement_id")) in target_set)
    ]
    base = _select_generator_context_global(filtered_plan, max_chars=max_chars)
    too_large = base["chars"] > max_chars
    if too_large:
        target_candidates = sum(len(req.get("scenario_candidates") or [])
                                for req in target_requirements)
        base["text"] = ""
        base["selected"] = 0
        base["dropped"] = target_candidates
        base["selected_ids"] = []
        base["dropped_ids"] = [
            {"scenario_id": candidate.get("scenario_id", ""),
             "requirement_id": req.get("requirement_id", ""),
             "status": candidate.get("status", ""),
             "reason": "TARGET_ACS_EXCEED_BUDGET"}
            for req in target_requirements
            for candidate in req.get("scenario_candidates") or []
        ]
        base["by_requirement"] = {
            req["requirement_id"]: {
                "available": len(req.get("scenario_candidates") or []),
                "selected": 0,
                "dropped": len(req.get("scenario_candidates") or []),
                "source_acs": len(req.get("acceptance_criteria") or []),
            } for req in target_requirements
        }
    base["too_large"] = too_large
    base["too_large_reason"] = "TARGET_ACS_EXCEED_BUDGET" if too_large else ""
    base["target_requirement_ids"] = target_ids
    base["unknown_target_requirement_ids"] = unknown_ids
    base["out_of_scope"] = len(out_of_scope_ids)
    base["out_of_scope_ids"] = out_of_scope_ids
    base["plan_candidates"] = (base["selected"] + base["dropped"]
                               + len(out_of_scope_ids))
    base["accounted"] = base["plan_candidates"]
    by_requirement = {}
    for req in all_requirements:
        requirement_id = str(req.get("requirement_id") or "")
        if requirement_id in target_set:
            entry = dict((base.get("by_requirement") or {}).get(requirement_id) or {})
            entry["out_of_scope"] = 0
        else:
            entry = {
                "available": len(req.get("scenario_candidates") or []),
                "selected": 0,
                "dropped": 0,
                "out_of_scope": len(req.get("scenario_candidates") or []),
                "source_acs": len(req.get("acceptance_criteria") or []),
            }
        by_requirement[requirement_id] = entry
    base["by_requirement"] = by_requirement
    return base


def render_generator_context(plan: dict, *, max_chars: int = 28000) -> str:
    """Append-only BANK_V1 context; never raises because the plan is large."""
    return select_generator_context(plan, max_chars=max_chars)["text"]
