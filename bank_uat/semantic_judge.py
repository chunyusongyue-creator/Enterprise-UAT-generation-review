"""Semantic case -> acceptance-criterion judgement for generation quality.

WHY THIS EXISTS (and why it is not ``validation.py``):

``validation.validate_cases`` answers an AUDIT question: "did the generator
supply a verifiable verbatim citation?"  Only an exact source substring can
reach PASS there.  That is the right rule for a compliance trace, but it is
the wrong rule for judging whether a generated UAT case is *good enough for
a bank*, because a case that paraphrases the requirement correctly is a good
case.

This module answers the GENERATION-QUALITY question instead:

    "Does this case actually verify what it claims to verify?"

so semantic equivalence is accepted.  Two things deliberately stay outside
the model's authority:

1. Deterministic hard errors (an explicit amount limit violated while the
   case still expects success, an unknown requirement id) are computed by
   ``validation.validate_cases`` and always win - a confident model must not
   be able to talk its way past an arithmetic contradiction.
2. Every judgement must name a verbatim fragment of the CASE that supports
   it (``case_basis``).  That fragment is verified locally; if it is not
   really in the case text the verdict is downgraded to UNCERTAIN.  This is
   what stops the judge from rubber-stamping the generator's own output.

The judge is deliberately BLIND to the AC markers the generator wrote into
its own expected result (``(AC3)`` etc.).  Those markers are extracted
separately and reported next to the verdict, so "what the generator claimed"
and "what an independent reader concludes" stay distinguishable signals.

Nothing here mutates a Run, an Excel file, a score or a Validator status.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# --------------------------------------------------------------------------
# Status vocabulary - shown to business users, so it is plain language.
# --------------------------------------------------------------------------
STATUS_PASS = "符合"
STATUS_PARTIAL = "基本符合"
STATUS_FAIL = "不符合"
STATUS_PENDING = "待人工"

LEGACY_TO_NEW = {"PASS": STATUS_PASS, "NEEDS_EVIDENCE": STATUS_PENDING, "FAIL": STATUS_FAIL}

VERDICT_TO_STATUS = {
    "MATCH": STATUS_PASS,
    "PARTIAL": STATUS_PARTIAL,
    "NO_MATCH": STATUS_FAIL,
    "UNCERTAIN": STATUS_PENDING,
}

JUDGE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "judgements": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "case_id": {"type": "string"},
                    "verdict": {
                        "type": "string",
                        "enum": ["MATCH", "PARTIAL", "NO_MATCH", "UNCERTAIN"],
                    },
                    "matched_acs": {"type": "array", "items": {"type": "string"}},
                    "case_basis": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["case_id", "verdict", "matched_acs", "case_basis", "reason"],
            },
        }
    },
    "required": ["judgements"],
}

# The generator writes "(AC3)" / "AC-2" into its expected result.  The judge
# must not see those, otherwise it only confirms the generator's own claim.
_AC_MARKER = re.compile(r"\(\s*AC[-\s]?\d{1,3}[A-Za-z]?\s*\)|\bAC[-\s]?\d{1,3}[A-Za-z]?\b", re.I)

_CASE_ID_KEYS = ("test_case_id", "Test Case ID", "case_id", "Case ID", "案例编号")
_REQ_ID_KEYS = ("requirement_id", "Requirement ID", "关联需求", "requirementId")
_SCENARIO_KEYS = ("scenario", "Scenario", "测试场景", "test_scenario", "title")
_PRECOND_KEYS = ("preconditions", "Preconditions", "前置条件")
_STEPS_KEYS = ("test_steps", "Test Steps", "测试步骤", "steps")
_EXPECT_KEYS = ("expected_result", "Expected Result", "预期结果", "expected")
_DATA_KEYS = ("test_data", "Test Data", "测试数据")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def _first(row: dict, keys: Iterable[str]) -> str:
    for key in keys:
        if row.get(key) is not None:
            value = row[key]
            if isinstance(value, str):
                return value
            try:
                import json

                return json.dumps(value, ensure_ascii=False)
            except (TypeError, ValueError):
                return str(value)
    return ""


def _flat(text: str) -> str:
    """Collapse whitespace so substring checks survive line wrapping."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


def strip_ac_markers(text: str) -> str:
    """Remove the generator's self-declared AC labels before judging."""
    cleaned = _AC_MARKER.sub(" ", str(text or ""))
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def declared_acs(row: dict) -> list[str]:
    """What the GENERATOR claims, read out of its expected result.

    Reported for comparison only; never used as truth.
    """
    raw = " ".join(_first(row, keys) for keys in (_SCENARIO_KEYS, _STEPS_KEYS, _EXPECT_KEYS))
    found: list[str] = []
    for match in _AC_MARKER.finditer(raw):
        label = re.sub(r"[()\s]", "", match.group(0)).upper()
        label = label.replace("AC-", "AC")
        if label not in found:
            found.append(label)
    return found


def ac_catalogue(requirements: Any) -> dict[str, list[dict[str, str]]]:
    """Index the AC text that is actually present in this Run's Base JSON.

    The leading list number ("7. ") is a DOCX list marker, never an AC id, so
    it is stripped from the text and the synthetic id AC1..ACn is used only as
    a prompt handle.  ``original_marker`` preserves the source numbering.
    """
    if isinstance(requirements, dict):
        items = requirements.get("requirements")
        if not isinstance(items, list):
            items = [requirements]
    elif isinstance(requirements, list):
        items = requirements
    else:
        return {}

    index: dict[str, list[dict[str, str]]] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        rid = _first(item, _REQ_ID_KEYS).strip()
        if not rid:
            continue
        acs = item.get("acceptance_criteria")
        if acs is None:
            acs = item.get("Acceptance Criteria")
        if acs is None:
            acs = item.get("验收标准")
        if isinstance(acs, dict):
            acs = [acs]
        if isinstance(acs, str):
            acs = [line.strip() for line in acs.splitlines() if line.strip()]
        if not isinstance(acs, list):
            continue
        catalogue: list[dict[str, str]] = []
        for ac in acs:
            if isinstance(ac, dict):
                text = _first(ac, ("text", "description", "criterion", "content")).strip()
                explicit = _first(ac, ("ac_id", "acceptance_criterion_id", "id", "AC ID")).strip()
            elif isinstance(ac, str):
                text, explicit = ac.strip(), ""
            else:
                continue
            if not text:
                continue
            marker = ""
            numbered = re.match(r"^\s*(\d{1,4})[.、)．]\s+(?=\S)", text)
            if numbered:
                marker = numbered.group(1)
                text = text[numbered.end():].strip()
            catalogue.append({
                "id": f"AC{len(catalogue) + 1}",
                "original_marker": marker,
                "explicit_ac_id": explicit,
                "text": text,
            })
        if catalogue:
            index[rid] = catalogue
    return index


def _requirement_text(item: dict) -> str:
    for key in ("source_text", "description", "requirement_text", "requirement", "content"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    parts = []
    for key in ("title", "description"):
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
    return "\n".join(parts)


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------
_PROMPT_HEADER = """你是银行 UAT 案例的业务评审员。你的任务不是检查文字是否相同，而是判断
"这条测试案例是否真的在验证我给它的那些验收条件(AC)"。

判断原则：
1. 允许同义表达和改写。案例用不同的措辞、不同的操作顺序、不同的数据值，只要
   验证的是同一条业务规则，就算对上。
2. 一条案例可以同时对应多条 AC（例如同时验证"创建交易"和"状态为PENDING"）。
3. 如果案例验证的是另一条规则（哪怕它在同一个需求下），必须判 NO_MATCH，并在
   reason 里指出它实际验证的是哪条。
4. 如果案例只验证了 AC 的一部分条件（例如只测了成功路径，没测失败路径），判
   PARTIAL 而不是 MATCH。
5. 如果案例描述太空泛、看不出在验证什么具体规则，判 UNCERTAIN。
6. 不要为了省事而全部给 MATCH。若你找不到证据，就如实说找不到。

强制要求（会被程序自动核对）：
- case_basis 必须是从【案例文本】里逐字复制的一段话（10 个字以上），它是你做出
  该判断的依据。程序会在案例原文中检索这段文字，检索不到的判断会被作废。
- 不要引用上面 AC 列表里的文字充当 case_basis，必须是案例自己的文字。
"""


def _render_requirements(requirements: Any, catalogue: dict[str, list[dict[str, str]]]) -> str:
    items = requirements.get("requirements") if isinstance(requirements, dict) else requirements
    if not isinstance(items, list):
        items = [requirements] if isinstance(requirements, dict) else []
    blocks: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        rid = _first(item, _REQ_ID_KEYS).strip()
        if not rid:
            continue
        lines = [f"### Requirement {rid}"]
        title = str(item.get("title") or "").strip()
        if title:
            lines.append(f"标题：{title}")
        body = _requirement_text(item)
        if body:
            lines.append("原文：\n" + body)
        for ac in catalogue.get(rid, []):
            marker = f"（原文编号 {ac['original_marker']}）" if ac["original_marker"] else ""
            lines.append(f"- {ac['id']}{marker}: {ac['text']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _render_cases(cases: list[dict]) -> str:
    blocks: list[str] = []
    for index, row in enumerate(cases, start=1):
        case_id = _first(row, _CASE_ID_KEYS).strip() or f"row-{index}"
        rid = _first(row, _REQ_ID_KEYS).strip()
        blocks.append("\n".join([
            f"### Case {case_id}（Requirement {rid}）",
            "场景：" + strip_ac_markers(_first(row, _SCENARIO_KEYS)),
            "前置条件：" + strip_ac_markers(_first(row, _PRECOND_KEYS)),
            "测试数据：" + strip_ac_markers(_first(row, _DATA_KEYS)),
            "测试步骤：" + strip_ac_markers(_first(row, _STEPS_KEYS)),
            "预期结果：" + strip_ac_markers(_first(row, _EXPECT_KEYS)),
        ]))
    return "\n\n".join(blocks)


def build_judge_prompt(requirements: Any, cases: list[dict],
                       catalogue: dict[str, list[dict[str, str]]] | None = None) -> str:
    catalogue = catalogue if catalogue is not None else ac_catalogue(requirements)
    return "\n\n".join([
        _PROMPT_HEADER,
        "## 验收条件清单（AC 编号仅为本轮对话的代号，不是原文编号）\n\n"
        + _render_requirements(requirements, catalogue),
        "## 待判断的案例\n\n" + _render_cases(cases),
        "## 输出\n"
        "对每一条案例各输出一个 judgement。matched_acs 只能使用上面出现过的 AC 编号；"
        "无法对应任何 AC 时给空数组。verdict 只能是 MATCH / PARTIAL / NO_MATCH / UNCERTAIN。\n"
        "输出 JSON：{\"judgements\":[{\"case_id\":...,\"verdict\":...,"
        "\"matched_acs\":[...],\"case_basis\":...,\"reason\":...}]}",
    ])


# --------------------------------------------------------------------------
# Verification of the model's own evidence
# --------------------------------------------------------------------------
def verify_basis(basis: str, case_row: dict) -> bool:
    """True only when ``basis`` is a verbatim fragment of this case."""
    needle = _flat(basis)
    if len(needle) < 8:
        return False
    haystack = _flat(" ".join(
        _first(case_row, keys)
        for keys in (_SCENARIO_KEYS, _PRECOND_KEYS, _DATA_KEYS, _STEPS_KEYS, _EXPECT_KEYS)
    ))
    # The judge may quote text that still contains an AC marker we stripped.
    if needle in haystack:
        return True
    return needle in _flat(strip_ac_markers(haystack))


def _normalise_verdict(verdict: str, matched: list[str], basis_ok: bool) -> tuple[str, list[str]]:
    """Guard rails applied after the model answers."""
    notes: list[str] = []
    verdict = str(verdict or "").strip().upper()
    if verdict not in VERDICT_TO_STATUS:
        verdict = "UNCERTAIN"
        notes.append("模型返回了未定义的判定值")
    if verdict in ("MATCH", "PARTIAL") and not matched:
        verdict = "PARTIAL" if verdict == "MATCH" else "UNCERTAIN"
        notes.append("判定为符合但未指出对应 AC")
    if verdict in ("MATCH", "PARTIAL") and not basis_ok:
        verdict = "UNCERTAIN"
        notes.append("模型给出的案例依据无法在案例原文中检索到，判断作废")
    return verdict, notes


# --------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------
def judge_cases(requirements: Any, cases: list[dict], client: Any,
                *, model: str = "", extra_note: str = "") -> dict:
    """Run one semantic judgement call and return a verified sidecar report.

    ``client`` must expose ``generate_structured(prompt, schema)``.  It should
    be a FRESH client with no generator conversation history, otherwise the
    judge is anchored on the text it just wrote.
    """
    catalogue = ac_catalogue(requirements)
    prompt = build_judge_prompt(requirements, cases, catalogue)
    if extra_note:
        prompt = prompt + "\n\n## 补充说明\n" + extra_note

    raw = client.generate_structured(prompt, JUDGE_SCHEMA)
    judgements = raw.get("judgements") if isinstance(raw, dict) else None
    if not isinstance(judgements, list):
        raise RuntimeError("语义判断返回缺少 judgements 数组。")

    by_case: dict[str, dict] = {}
    for item in judgements:
        if not isinstance(item, dict):
            continue
        key = str(item.get("case_id") or "").strip()
        if key:
            by_case[key] = item

    results: list[dict] = []
    for index, row in enumerate(cases, start=1):
        case_id = _first(row, _CASE_ID_KEYS).strip() or f"row-{index}"
        rid = _first(row, _REQ_ID_KEYS).strip()
        item = by_case.get(case_id, {})
        known_ids = {ac["id"] for ac in catalogue.get(rid, [])}
        matched = [str(x).strip().upper().replace("AC-", "AC")
                   for x in (item.get("matched_acs") or [])
                   if str(x).strip().upper().replace("AC-", "AC") in known_ids]
        matched = list(dict.fromkeys(matched))
        basis = str(item.get("case_basis") or "").strip()
        basis_ok = verify_basis(basis, row)
        verdict, notes = _normalise_verdict(item.get("verdict", ""), matched, basis_ok)
        if not item:
            notes.append("模型未返回该案例的判断")

        ac_texts = {ac["id"]: ac for ac in catalogue.get(rid, [])}
        results.append({
            "case_id": case_id,
            "requirement_id": rid,
            "verdict": verdict,
            "status": VERDICT_TO_STATUS[verdict],
            "matched_acs": matched,
            "matched_ac_texts": [
                {"id": ac_id,
                 "marker": ac_texts[ac_id]["original_marker"],
                 "text": ac_texts[ac_id]["text"]} for ac_id in matched
            ],
            "case_basis": basis,
            "case_basis_verified": basis_ok,
            "reason": str(item.get("reason") or "").strip(),
            "guard_notes": notes,
            "declared_acs": declared_acs(row),
        })

    for record in results:
        declared = {x.replace("AC-", "AC") for x in record["declared_acs"]}
        judged = set(record["matched_acs"])
        if not declared:
            record["declared_vs_judged"] = "NO_CLAIM"
        elif declared & judged:
            record["declared_vs_judged"] = "AGREE"
        elif judged:
            record["declared_vs_judged"] = "DIFFER"
        else:
            record["declared_vs_judged"] = "JUDGE_FOUND_NONE"

    return {
        "schema_version": "BANK_V1_SEMANTIC_JUDGE_V1",
        "judge_model": model,
        "policy": "SEMANTIC_MATCH_ALLOWED; DETERMINISTIC_HARD_ERRORS_STILL_WIN; MODEL_EVIDENCE_VERIFIED",
        "blind_to_declared_ac": True,
        "disclaimer": (
            "这是生成质量判断，不是合规审计，也不等于银行业务验收。"
            "模型给出的 case_basis 已在本机核对；核对不到的判断被降级为待人工。"
        ),
        "counts": {
            status: sum(1 for r in results if r["status"] == status)
            for status in (STATUS_PASS, STATUS_PARTIAL, STATUS_FAIL, STATUS_PENDING)
        },
        "case_results": results,
        "_prompt_chars": len(prompt),
    }


def merge_with_deterministic(semantic_report: dict, deterministic_report: dict) -> dict:
    """Deterministic hard errors override a model that says the case is fine."""
    hard = {}
    for row in deterministic_report.get("case_results", []) or []:
        if not isinstance(row, dict):
            continue
        if row.get("status") == "FAIL" or row.get("violations"):
            hard[str(row.get("case_id") or "")] = row
    merged = dict(semantic_report)
    results = []
    for record in semantic_report.get("case_results", []) or []:
        record = dict(record)
        forced = hard.get(str(record.get("case_id") or ""))
        if forced:
            record["verdict"] = "NO_MATCH"
            record["status"] = STATUS_FAIL
            record["deterministic_override"] = True
            record["deterministic_reason"] = str(forced.get("validation_reason") or "")
        else:
            record["deterministic_override"] = False
        results.append(record)
    merged["case_results"] = results
    merged["counts"] = {
        status: sum(1 for r in results if r["status"] == status)
        for status in (STATUS_PASS, STATUS_PARTIAL, STATUS_FAIL, STATUS_PENDING)
    }
    merged["deterministic_override_applied"] = sum(
        1 for r in results if r.get("deterministic_override"))
    return merged
