"""Read-only synthetic risk catalogue; source requirements always outrank mock values."""
from __future__ import annotations
from decimal import Decimal, InvalidOperation
from functools import lru_cache
import json
from pathlib import Path
import re
from typing import Any

_CATALOGUE = Path(__file__).resolve().parent / "data" / "synthetic_boc_knowledge.json"


@lru_cache(maxsize=1)
def load_knowledge() -> dict[str, Any]:
    source = json.loads(_CATALOGUE.read_text(encoding="utf-8"))
    if (source.get("synthetic") is not True or
            source.get("not_official_boc_policy") is not True or
            source.get("authority") != "RISK_HINT_ONLY"):
        raise RuntimeError("知识库必须声明为模拟数据且仅用于风险提示，不能作为银行真实规则。")
    return source


def _dec(value: str) -> Decimal:
    return Decimal(str(value).replace(",", "").strip())


_CURRENCY = (
    (re.compile(r"人民币|RMB|CNY|(?<![美港欧英])元(?!气)|￥|¥", re.I), "CNY"),
    (re.compile(r"港币|港元|HKD|HK\$", re.I), "HKD"),
    (re.compile(r"美元|USD|US\$", re.I), "USD"),
    (re.compile(r"欧元|EUR", re.I), "EUR"),
    (re.compile(r"英镑|GBP", re.I), "GBP"),
)

_NUMBER = r"([\d][\d,]*(?:\.\d+)?)"

# 方向：min / max
_MIN_HINTS = re.compile(
    r"不得低于|不低于|不少于|至少|最低|最小|"
    r"not\s+(?:be\s+)?less\s+than|no\s+less\s+than|at\s+least|minimum|min\b|"
    r"greater\s+than|more\s+than|不能少于|不得少于|不可少于|少于|"
    r"\bno\b[^.;]{0,40}?\bbelow|\bnot\b[^.;]{0,20}?\bbelow|≥|>=", re.I)
_MAX_HINTS = re.compile(
    r"不得超过|不超过|不高于|至多|最高|最大|上限|限额|"
    r"must\s+not\s+exceed|not\s+exceed|no\s+more\s+than|at\s+most|maximum|max\b|"
    r"\bno\b[^.;]{0,40}?\bmore\s+than|not\s+be\s+more\s+than|≤|<=", re.I)

# 作用对象 / 范围：手续费、每日累计不能当成单笔转账本金限制
_FEE_HINT = re.compile(r"手续费|费用|服务费|fee|charge", re.I)
_DAILY_HINT = re.compile(r"每日|每天|日累计|当日累计|daily|per\s+day|per-day", re.I)
_PER_TXN_HINT = re.compile(r"单笔|每笔|per\s+transaction|per-transaction|single\s+transaction", re.I)


def _currency_of(clause: str) -> str:
    for pattern, code in _CURRENCY:
        if pattern.search(clause):
            return code
    return "UNKNOWN"


def _scope_of(clause: str) -> str:
    if _FEE_HINT.search(clause):
        return "fee"
    if _DAILY_HINT.search(clause):
        return "daily"
    if _PER_TXN_HINT.search(clause):
        return "per_transaction"
    if re.search(r"转账|汇款|交易|取现|还款|存款|结汇|transfer|payment|repayment|deposit|exchange",
                 clause, re.I):
        return "per_transaction"
    # 金额约束默认按“单笔”理解；daily/fee 会在前面优先命中。
    return "per_transaction"


def _boundary_of(clause: str, direction: str) -> str:
    if re.search(r"≥|>=|≤|<=", clause):
        return "inclusive"
    if direction == "max":
        if re.search(r"不得超过|不超过|不高于|至多|上限|限额|at\s+most|no\s+more\s+than|not\s+exceed|\bno\b[^.;]{0,40}?\bmore\s+than",
                     clause, re.I):
            return "inclusive"
        if re.search(r"超过|大于|greater\s+than|more\s+than", clause, re.I):
            return "exclusive"
        return "inclusive"
    if re.search(r"不得低于|不低于|不少于|至少|最低|最小|at\s+least|no\s+less\s+than|"
                 r"not\s+(?:be\s+)?less\s+than", clause, re.I):
        return "inclusive"
    if re.search(r"低于|小于|less\s+than|greater\s+than|more\s+than", clause, re.I):
        return "exclusive"
    return "inclusive"


def _iter_amount_clauses(text: str):
    """把原文切成短句，逐个找“方向 + 金额”的组合。"""
    for clause in re.split(r"[。；;\n]|(?<=[.!?])\s+", str(text or "")):
        clause = clause.strip()
        if not clause or not _NUMBER:
            continue
        if not re.search(_NUMBER, clause):
            continue
        yield clause


def extract_explicit_thresholds(requirement_text: str) -> dict[str, dict[str, str]]:
    """Only explicit limits in the supplied source text; never the mock catalogue.

    识别方向（上下限）、币种（不默认 CNY）、作用范围（单笔/每日/手续费）
    与开闭边界；拿不准的宁可不解析，交人工确认。
    """
    text = str(requirement_text or "")
    found: dict[str, dict[str, str]] = {}

    def _record(amount_match, clause: str, direction: str) -> None:
        field = "min_transfer_amount" if direction == "min" else "max_transfer_amount"
        if field in found:
            return
        try:
            amount = _dec(amount_match.group(1))
        except (InvalidOperation, ValueError):
            return
        if amount < 0:
            return
        found[field] = {
            "value": str(amount),
            "currency": _currency_of(clause),
            "scope": _scope_of(clause),
            "boundary": _boundary_of(clause, direction),
            "quote": clause[:200],
        }

    for clause in _iter_amount_clauses(text):
        direction = None
        if _MAX_HINTS.search(clause):
            direction = "max"
        elif _MIN_HINTS.search(clause):
            direction = "min"
        if direction is None:
            continue
        match = re.search(_NUMBER, clause)
        if not match:
            continue
        _record(match, clause, direction)
    return found


def compare_mock_facts(requirement_id: str, source_text: str,
                       knowledge: dict | None = None) -> list[dict]:
    """Report conflicts; ALWAYS choose the uploaded requirement. Never mutate it."""
    knowledge = knowledge or load_knowledge()
    explicit = extract_explicit_thresholds(source_text)
    notices = []
    for fact in knowledge.get("mock_business_facts", []):
        key = str(fact.get("parameter_key", ""))
        supplied = explicit.get(key)
        if not supplied:
            continue
        if _dec(supplied["value"]) == _dec(fact.get("value", "0")):
            continue
        notices.append({
            "requirement_id": requirement_id,
            "parameter": key,
            "mock_fact_id": fact.get("fact_id"),
            "synthetic_knowledge_value": str(fact.get("value")),
            "requirement_value": supplied["value"],
            "source_quote": supplied["quote"],
            "resolution": "REQUIREMENT_WINS",
            "message": "演示知识库数值与需求不一致；仅使用上传 Requirement 的数值。",
        })
    return notices


def matching_risk_patterns(text: str, knowledge: dict | None = None) -> list[dict]:
    """Risk questions are hints, not banking facts or acceptance criteria."""
    knowledge = knowledge or load_knowledge()
    lowered = text.casefold()
    return [
        rule for rule in knowledge.get("risk_patterns", [])
        if any(trigger.casefold() in lowered for trigger in rule["business_triggers"])
    ]

# 变量型约束：没有固定数字，但仍是明确的业务限制。
_VARIABLE_SCOPES = (
    # 顺序很重要：先判“余额”，再判“每日累计”，最后才是泛化的“获批额度”。
    (re.compile(r"可用余额|账户余额|余额不足|available\s+(?:daily\s+)?balance|available\s+funds", re.I),
     "ACCOUNT_BALANCE", "available_balance", "可用余额"),
    (re.compile(r"每日累计|日累计|当日累计|daily\s+aggregate|aggregate\s+outgoing|daily\s+ceiling|"
                r"approved\s+daily\s+ceiling|per\s+day", re.I),
     "DAILY_AGGREGATE", "daily_used", "当日已用额度"),
    (re.compile(r"获批额度|批准额度|核准额度|授信额度|approved\s+(?:\w+\s+){0,2}(?:limit|ceiling)", re.I),
     "APPROVED_LIMIT", "approved_limit", "客户获批额度"),
    (re.compile(r"当月累计|月累计|monthly\s+aggregate|per\s+month", re.I),
     "MONTHLY_AGGREGATE", "monthly_used", "当月已用额度"),
)


def extract_variable_constraints(requirement_text: str) -> list[dict]:
    """识别“依赖变量而非固定金额”的业务约束（只识别，不编造数值）。"""
    text = str(requirement_text or "")
    found = []
    for clause in re.split(r"[。；;\n]|(?<=[.!?])\s+", text):
        clause = clause.strip()
        if not clause:
            continue
        for pattern, scope, variable, label in _VARIABLE_SCOPES:
            if not pattern.search(clause):
                continue
            found.append({
                "constraint_type": "VARIABLE_LIMIT",
                "business_object": "transfer",
                "operator": "WITHIN",
                "operand_kind": "VARIABLE",
                "variable_name": variable,
                "variable_label": label,
                "scope": scope,
                "currency": _currency_of(clause),
                "source_evidence": clause[:200],
                "verification_status": "UNVERIFIED",
            })
            break
    return found


_VARIABLE_ALIASES = {
    "available_balance": ("available_balance", "可用余额", "账户余额", "余额"),
    "approved_limit": ("approved_limit", "获批额度", "批准额度", "授信额度", "剩余额度", "remaining_credit"),
    "daily_used": ("daily_used", "当日已用", "每日已用", "当日累计", "daily_used"),
    "monthly_used": ("monthly_used", "当月已用", "月累计", "monthly_used"),
}


def parse_case_variables(test_data) -> dict[str, Decimal]:
    """从 Case 的 Test Data 中解析已知变量值；解析不到就留空。"""
    text = str(test_data or "")
    values: dict[str, Decimal] = {}
    # 支持 JSON 与 "变量: 值" 两种常见写法。
    try:
        payload = json.loads(text) if text.strip().startswith("{") else None
    except (ValueError, TypeError):
        payload = None
    pairs = {}
    if isinstance(payload, dict):
        pairs = {str(k): v for k, v in payload.items()}
    else:
        for line in text.splitlines():
            for key, raw in re.findall(r"([^:：,，;；\s][^:：,，;；]*)\s*[:：=]\s*([^,，;；\n]+)", line):
                pairs[key.strip()] = raw.strip()
    for key, value in pairs.items():
        number = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(value))
        if not number:
            continue
        try:
            amount = _dec(number.group(0))
        except (InvalidOperation, ValueError):
            continue
        for variable, aliases in _VARIABLE_ALIASES.items():
            if any(alias.casefold() in str(key).casefold() for alias in aliases):
                values.setdefault(variable, amount)
    return values


def evaluate_variable_constraints(constraints: list[dict], case_amount: Decimal | None,
                                  variables: dict[str, Decimal]) -> list[dict]:
    """用 Python（Decimal）对变量型约束做确定性求值；不执行任何动态代码。"""
    results = []
    for constraint in constraints or []:
        variable = str(constraint.get("variable_name") or "")
        label = str(constraint.get("variable_label") or variable)
        scope = str(constraint.get("scope") or "")
        if case_amount is None:
            results.append({**constraint, "evaluation": "NOT_APPLICABLE",
                            "reason": "该 Case 没有金额，变量约束不参与判定。"})
            continue
        if variable not in variables:
            results.append({**constraint, "evaluation": "UNKNOWN",
                            "missing": [label],
                            "reason": f"缺少变量值：{label}。"})
            continue
        limit = variables[variable]
        satisfied = case_amount <= limit
        results.append({
            **constraint,
            "evaluation": "SATISFIED" if satisfied else "VIOLATED",
            "actual": str(case_amount), "limit": str(limit), "scope": scope,
            "reason": (f"金额 {case_amount} 未超过 {label} {limit}。" if satisfied
                       else f"金额 {case_amount} 超过 {label} {limit}。"),
        })
    return results
