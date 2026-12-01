"""Conservative, deterministic BANK_V1 evidence audit (no mutations to UAT cases).

A source match is not bank approval. The report explicitly distinguishes evidence
supplied by a generator from evidence found *after* generation by this audit.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import json
import hashlib
import re
from typing import Any

from .planner import normalize_requirements
from .knowledge import (extract_explicit_thresholds, extract_variable_constraints,
                       evaluate_variable_constraints, parse_case_variables)

_ID_FIELDS = ("requirement_id", "Requirement ID", "关联需求", "related_requirement", "requirementId")
_EVIDENCE_FIELDS = ("evidence_quote", "evidence", "source_quote", "source_evidence", "requirement_evidence")
_EXPECT_FIELDS = ("expected_result", "Expected Result", "预期结果", "expected", "expected_results")
_SCENARIO_FIELDS = ("scenario", "Scenario", "测试场景", "test_scenario", "title")
_STEPS_FIELDS = ("test_steps", "Test Steps", "测试步骤", "steps")
_TEST_DATA_FIELDS = ("test_data", "Test Data", "测试数据", "input", "inputs")
_CASE_FIELDS = ("test_cases", "cases", "uat_cases", "initial_test_cases", "final_test_cases", "TestCases")

# Generic UAT terms must NOT be enough to validate a banking expected result.
_COMMON_ENGLISH = frozenset("""
    a an and are as at be by can case data do does for from has have if in into
    is it its of on or our should shall system test tests testing that the their
    then there these this to use user users using was were when where will with
    must bank banking requirement requirements scenario scenarios result results
    expected actual given precondition step steps value values check checks verify
    verified confirm confirmed response returns return transaction transactions
    process processing operation operations request requests status state states
""".split())
_COMMON_CHINESE = frozenset("银行 系统 测试 案例 业务 需求 场景 检查 验证 确认 状态 操作 应当 应该 必须 返回 结果 记录 用户 交易 进行 需要 成功 失败".split())
_AC_LABEL = re.compile(r"(?:\bAC\s*[-_#:]?\s*\d+[A-Za-z]?\b|\bAcceptance\s+Criterion\s*[-_#:]?\s*\d+\b|验收标准\s*[-：:#]?\s*\d+)", re.I)


def extract_case_records(payload: Any) -> list[dict]:
    """Read case containers without changing the original dictionary records."""
    if isinstance(payload, list):
        if all(isinstance(x, dict) for x in payload):
            return payload
        raise ValueError("Case 列表必须全部是 object。")
    if isinstance(payload, dict):
        for key in _CASE_FIELDS:
            if key in payload and isinstance(payload[key], list):
                return extract_case_records(payload[key])
        for key in ("result", "data", "output"):
            if isinstance(payload.get(key), (list, dict)):
                return extract_case_records(payload[key])
    raise ValueError('无法找到案例列表。请把 AI 输出映射为 {"test_cases":[...]}。')


def _first(row: dict, keys: tuple[str, ...]) -> str:
    for key in keys:
        if key in row and row[key] is not None:
            value = row[key]
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    return ""


def _amount_from_test_data(text: str) -> Decimal | None:
    if not text:
        return None
    try:
        loaded = json.loads(text)
        if isinstance(loaded, dict):
            for key in ("transfer_amount", "amount", "交易金额", "转账金额", "金额"):
                if key in loaded:
                    raw = str(loaded[key]).replace("人民币", "").replace("元", "").replace(",", "").strip()
                    return Decimal(raw)
    except (json.JSONDecodeError, InvalidOperation, TypeError, ValueError):
        pass
    match = re.search(r"(?:转账金额|交易金额|金额|amount)\s*[=:：]?\s*(?:人民币|RMB|￥|¥)?\s*([\d,]+(?:\.\d+)?)", text, re.I)
    if match:
        try:
            return Decimal(match.group(1).replace(",", ""))
        except InvalidOperation:
            pass
    return None


_NEGATIVE_OUTCOME = re.compile(
    r"未通过|未能通过|未成功|未能成功|未完成|未入账|不成功|不能成功|不允许|"
    r"拒绝|驳回|失败|阻止|禁止|不予|冲正失败|"
    r"not\s+accepted|rejected|denied|declined|failed|failure", re.I)

# “受理完成 / 审核通过”只说明流程被接收，不等于交易最终成功，故意不列入。
_POSITIVE_OUTCOME = re.compile(
    r"成功|入账|交易完成|转账完成|冲正成功|"
    r"accepted|completed|success(?:ful)?|credited", re.I)

_CLAUSE_SPLIT_OUTCOME = re.compile(r"[。；;\n]|(?<=[.!?])\s+")


def classify_expected_outcome(expected: str) -> str:
    """把预期结果分成 SUCCESS / FAILURE / UNKNOWN 三类。

    逐句判断：先看否定（否定优先），再看肯定；分不清就返回 UNKNOWN，
    绝不为了触发硬规则而猜成“成功”。
    """
    text = str(expected or "").strip()
    if not text:
        return "UNKNOWN"
    saw_positive = False
    for clause in _CLAUSE_SPLIT_OUTCOME.split(text):
        clause = clause.strip()
        if not clause:
            continue
        if _NEGATIVE_OUTCOME.search(clause):
            # “失败后成功冲正”仍以原交易失败为准（否定优先）。
            return "FAILURE"
        if _POSITIVE_OUTCOME.search(clause):
            saw_positive = True
    return "SUCCESS" if saw_positive else "UNKNOWN"


def _has_positive_outcome(expected: str) -> bool:
    """兼容旧调用：只有明确判定为 SUCCESS 才返回 True。"""
    return classify_expected_outcome(expected) == "SUCCESS"


def _tokens(value: str) -> set[str]:
    """Language-neutral lexical hints; NEVER substitute for business approval."""
    words = set()
    for word in re.findall(r"[A-Za-z][A-Za-z0-9_-]{2,}", value.lower()):
        if word not in _COMMON_ENGLISH and not word.startswith(("req-", "ai-tc-")):
            words.add(word[:-1] if word.endswith("s") and len(word) >= 5 else word)
    for block in re.findall(r"[\u3400-\u9fff]{2,}", value):
        if len(block) <= 4 and block not in _COMMON_CHINESE:
            words.add(block)
        for size in (2, 3):
            for start in range(len(block) - size + 1):
                token = block[start:start + size]
                if token not in _COMMON_CHINESE:
                    words.add(token)
    return words


def _source_segments(source_text: str) -> list[dict]:
    """Segments are exact substrings of uploaded source text, not paraphrases."""
    result = []
    # Newline and sentence-boundary split, retaining every nonempty source slice.
    for line in source_text.splitlines() or [source_text]:
        for part in re.split(r"(?<=[。；;!?])|(?<=\.)\s+(?=[A-Z])", line):
            phrase = part.strip()
            if not phrase:
                continue
            # If a user supplied very long unpunctuated paragraphs, avoid
            # selecting the entire requirement as a single "supporting" quote.
            if len(phrase) <= 500:
                slices = [phrase]
            else:
                slices = [phrase[start:start + 450] for start in range(0, len(phrase), 350)]
            for snippet in slices:
                offset = source_text.find(snippet)
                if offset < 0:  # Never create a quote not verifiable in the source.
                    continue
                earlier = source_text[:offset]
                labels = list(_AC_LABEL.finditer(earlier))
                # A label can appear in the same evidence sentence.
                within = _AC_LABEL.search(snippet)
                ac_id = within.group(0).strip() if within else (labels[-1].group(0).strip() if labels else "")
                result.append({"quote": snippet, "ac_id": ac_id,
                               "source_line": source_text.count("\n", 0, offset) + 1,
                               "source_offset": offset})
    return result


def _score_quote(quote: str, scenario: str, expected: str, steps: str) -> dict:
    source_terms = _tokens(quote)
    scenario_terms = _tokens(scenario)
    expected_terms = _tokens(expected)
    step_terms = _tokens(steps)
    scenario_hits = source_terms & scenario_terms
    expected_hits = source_terms & expected_terms
    step_hits = source_terms & step_terms
    # Require evidence of BOTH the tested situation and the expected behaviour.
    # A quote merely mentioning "bank" or "transfer" must not pass.
    sufficient = (len(scenario_hits) >= 1 and len(expected_hits) >= 2
                  and len(scenario_hits | expected_hits) >= 3)
    if not scenario_terms and step_terms:
        sufficient = (len(step_hits) >= 2 and len(expected_hits) >= 2
                      and len(step_hits | expected_hits) >= 3)
    value = len(expected_hits) * 3 + len(scenario_hits) * 2 + len(step_hits)
    return {"score": value, "sufficient": sufficient,
            "scenario_terms": sorted(scenario_hits)[:12],
            "expected_terms": sorted(expected_hits)[:12]}


def _map_case_evidence(source_text: str, scenario: str, expected: str,
                       steps: str, supplied_quote: str,
                       provenance_override: str = "") -> dict:
    """Map only against the source text for THIS requirement ID."""
    mapping = {"source_authority": "Requirements_Base.json / uploaded requirement",
               "provenance": (provenance_override
                              or ("CASE_SUPPLIED" if supplied_quote
                                  else "POST_HOC_AUTOMATIC")),
               "evidence_quote": "", "candidate_quote": "", "acceptance_criterion_id": "",
               "source_line": None, "source_offset": None, "match_terms": {},
               "mapping_status": "NOT_FOUND", "reason": ""}
    if not source_text:
        mapping["reason"] = "没有有效原始 Requirement，不能核验。"
        return mapping
    if supplied_quote:
        if supplied_quote not in source_text:
            mapping["mapping_status"] = "INVALID_SOURCE_QUOTE"
            mapping["reason"] = "案例自带引用不属于对应 Requirement 的原文。"
            return mapping
        quote = supplied_quote
        matches = _score_quote(quote, scenario, expected, steps)
        offset = source_text.find(quote)
        prior_labels = list(_AC_LABEL.finditer(source_text[:offset]))
        within = _AC_LABEL.search(quote)
        matching = {"quote": quote, "source_offset": offset,
                    "source_line": source_text.count("\n", 0, offset) + 1,
                    "ac_id": within.group(0) if within else (prior_labels[-1].group(0) if prior_labels else "")}
    else:
        scored = []
        for segment in _source_segments(source_text):
            s = _score_quote(segment["quote"], scenario, expected, steps)
            scored.append((s["score"], s["sufficient"], -len(segment["quote"]), segment, s))
        if not scored:
            mapping["reason"] = "原始 Requirement 没有可核验的文本片段。"
            return mapping
        # Prefer substantiated evidence over a high but one-sided lexical score.
        _, _, _, matching, matches = max(scored, key=lambda x: (x[1], x[0], x[2]))
        if matches["score"] <= 0:
            mapping["reason"] = "未找到与测试场景及预期结果相关的原始需求片段。"
            return mapping
    mapping["candidate_quote"] = matching["quote"]
    mapping["acceptance_criterion_id"] = matching["ac_id"]
    mapping["source_line"] = matching["source_line"]
    mapping["source_offset"] = matching["source_offset"]
    mapping["match_terms"] = {"scenario": matches["scenario_terms"],
                              "expected_result": matches["expected_terms"]}
    # Obvious opposite-polarity wording must NEVER be promoted to PASS based
    # solely on matching the same banking nouns. Ambiguous cases remain pending.
    contradiction_hint = bool(
        _has_positive_outcome(expected)
        and re.search(r"\b(?:must|shall|should)\s+(?:not\s+allow|reject|deny|prevent)\b|"
                      r"\b(?:cannot|must not|shall not|rejected|denied|prohibited)\b|"
                      r"不允许|不得|拒绝|禁止|不予|不能成功",
                      matching["quote"], re.I)
    )
    if contradiction_hint:
        mapping["mapping_status"] = "POSSIBLE_OUTCOME_CONTRADICTION"
        mapping["reason"] = "候选原文含拒绝／禁止类规则，而案例预期为成功；不能凭文字重叠判 PASS，需人工核对条件。"
    elif matches["sufficient"]:
        mapping["evidence_quote"] = matching["quote"]
        mapping["mapping_status"] = "SOURCE_MATCHED"
        mapping["reason"] = ("案例已提供原文引用且通过保守的文字关联检查。"
                             if supplied_quote else
                             "事后从原始需求中自动找到相关原文；不代表模型生成时提供了该引用，也不等于人工认可。")
    else:
        mapping["mapping_status"] = "NEEDS_HUMAN_CONFIRMATION"
        mapping["reason"] = "找到候选原文，但不足以同时证明测试场景和预期结果；需人工确认。"
    return mapping


def _native_claim_quote(native: dict, rid: str, source_text: str,
                        scenario: str, expected: str, steps: str,
                        run_id: str = ""):
    """Return (quote, mapping) for a verifiable Generator-native AC claim."""
    if not isinstance(native, dict) or str(native.get("requirement_id") or "") != rid:
        return "", None
    verified = []
    for claim in native.get("claims") or []:
        if not isinstance(claim, dict):
            continue
        quote = str(claim.get("source_text") or "")
        try:
            order = int(claim.get("source_order") or 0)
        except (TypeError, ValueError):
            continue
        if not quote or order < 1 or quote not in source_text:
            continue
        if str(claim.get("provenance") or "") != "GENERATOR_DECLARED":
            continue
        if str(claim.get("requirement_id") or "") != rid:
            continue
        claim_run = str(claim.get("run_id") or "")
        if run_id and claim_run and claim_run != run_id:
            continue
        if str(claim.get("ac_id") or "") != f"{rid}::AC:{order}":
            continue
        digest = hashlib.sha256(
            (rid + "|" + str(order) + "|" + quote).encode("utf-8")).hexdigest()
        if str(claim.get("source_digest") or "") != digest:
            continue
        verified.append((quote, order))
    if not verified:
        return "", None
    best = None
    for quote, order in verified:
        mapping = _map_case_evidence(
            source_text, scenario, expected, steps, quote,
            provenance_override="NATIVE_AC_CLAIM")
        mapping["native_ac_id"] = f"{rid}::AC:{order}"
        if mapping["mapping_status"] == "SOURCE_MATCHED":
            mapping["acceptance_criterion_id"] = f"{rid}::AC:{order}"
            return quote, mapping
        if best is None:
            best = (quote, mapping)
    return best


def validate_cases(requirements: Any, cases: Any,
                   native_claims: dict | None = None,
                   run_id: str = "") -> dict:
    """Write a per-case source evidence sidecar; never change the generated cases.

    PASS = conservative lexical correlation and implemented deterministic rules,
    NOT authoritative semantic/business approval. FAIL = objective contradiction
    or an explicit fabricated quote. NEEDS_EVIDENCE = insufficient source support.
    """
    normalized_reqs = normalize_requirements(requirements)
    req_map = {x["requirement_id"]: x["source_text"] for x in normalized_reqs}
    raw_items = requirements
    if isinstance(requirements, dict):
        raw_items = requirements.get("requirements") or []
    clar_by_req = {}
    clar_by_ac = {}
    for item in raw_items or []:
        if isinstance(item, dict):
            rid = str(item.get("requirement_id") or "")
            rows = item.get("approved_clarifications") or []
            if rid and rows:
                clar_by_req[rid] = rows
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    ac_id = str(row.get("formal_ac_id")
                                or row.get("target_formal_ac_id") or "")
                    answer = str(row.get("answer") or "").strip()
                    if ac_id and answer:
                        clar_by_ac[ac_id] = {
                            "answer": answer,
                            "question_id": str(row.get("question_id") or ""),
                        }
    rows = extract_case_records(cases)
    native_by_case = {}
    if isinstance(native_claims, dict):
        for record in native_claims.get("records") or []:
            if isinstance(record, dict) and str(record.get("case_id") or ""):
                native_by_case[str(record.get("case_id"))] = record
    results = []
    for index, row in enumerate(rows, start=1):
        rid = _first(row, _ID_FIELDS).strip()
        case_id = _first(row, ("test_case_id", "Test Case ID", "case_id", "Case ID", "案例编号")) or f"row-{index}"
        violations, notes, observations = [], [], []
        source_text = req_map.get(rid, "")
        if not source_text:
            violations.append({"code": "UNKNOWN_REQUIREMENT_ID", "detail": "引用的 Requirement ID 不存在。"})
        supplied_quote = _first(row, _EVIDENCE_FIELDS).strip()
        if isinstance(row.get("evidence"), dict):
            supplied_quote = str(row["evidence"].get("source_quote") or row["evidence"].get("quote") or "").strip()
        scenario = _first(row, _SCENARIO_FIELDS)
        expected = _first(row, _EXPECT_FIELDS)
        steps = _first(row, _STEPS_FIELDS)
        native_quote = ""
        native_mapping = None
        if not supplied_quote:
            native_quote, native_mapping = _native_claim_quote(
                native_by_case.get(str(case_id)) or {}, rid, source_text,
                scenario, expected, steps, run_id=run_id)
            if native_quote:
                supplied_quote = native_quote
        mapped = (native_mapping if native_mapping is not None
                  else _map_case_evidence(
                      source_text, scenario, expected, steps, supplied_quote))
        if clar_by_req.get(rid):
            mapped["source_authority"] = (
                "Requirements_Base.json + approved clarifications")
            mapped["clarification_refs"] = [
                f"CLAR|{rid}|{str(item.get('question_id') or '')}"
                for item in clar_by_req[rid]
                if isinstance(item, dict) and item.get("question_id")]
            mapped["clarification_consumed"] = True
        native_record = native_by_case.get(str(case_id)) or {}
        native_claims = native_record.get("claims") if isinstance(native_record, dict) else []
        native_ac_ref = ""
        if isinstance(native_claims, list) and native_claims:
            native_ac_ref = str((native_claims[0] or {}).get("ac_id") or "")
        case_ac_ref = _first(row, (
            "ac_ref", "ac_reference", "acceptance_criterion_id",
            "formal_ac_id")) or native_ac_ref
        clarification = None
        clarification_ref = ""
        for candidate_ref in (
                case_ac_ref, mapped.get("native_ac_id"),
                mapped.get("acceptance_criterion_id")):
            if candidate_ref and candidate_ref in clar_by_ac:
                clarification = clar_by_ac[candidate_ref]
                clarification_ref = str(candidate_ref)
                break
        if clarification and mapped.get("mapping_status") != "SOURCE_MATCHED":
            mapped["evidence_quote"] = clarification["answer"]
            mapped["mapping_status"] = "SOURCE_MATCHED"
            mapped["acceptance_criterion_id"] = clarification_ref
            mapped["source_authority"] = (
                "Requirements_Base.json + approved clarifications")
            mapped["provenance"] = "APPROVED_CLARIFICATION"
            mapped["reason"] = (
                "已批准澄清直接补充了该 Formal AC 的业务事实，"
                "作为当前 Requirement 的合法证据。")
            mapped["clarification_ref"] = (
                f"CLAR|{rid}|{clarification['question_id']}")
            mapped["clarification_consumed"] = True
        if (not supplied_quote and mapped["mapping_status"] == "SOURCE_MATCHED"
                and not mapped.get("clarification_consumed")):
            # Source text found after generation is a CANDIDATE only. The case
            # never supplied this citation; do not mark it evidence PASS.
            mapped["mapping_status"] = "POST_HOC_CANDIDATE_ONLY"
            mapped["evidence_quote"] = ""
            mapped["reason"] = (
                "从原始需求事后找到相关原文，但案例没有提供逐条证据引用；"
                "不能自动判 PASS，需人工确认。"
            )
        if mapped["mapping_status"] == "INVALID_SOURCE_QUOTE":
            violations.append({"code": "EVIDENCE_QUOTE_MISMATCH", "detail": mapped["reason"]})
        elif mapped["mapping_status"] != "SOURCE_MATCHED":
            notes.append(mapped["reason"])
        if not expected.strip():
            notes.append("没有明确预期结果，需要补充。")
        amount = _amount_from_test_data(_first(row, _TEST_DATA_FIELDS))
        thresholds = extract_explicit_thresholds(source_text)
        outcome = classify_expected_outcome(expected)
        if amount is not None and outcome == "SUCCESS":
            floor = thresholds.get("min_transfer_amount")
            ceiling = thresholds.get("max_transfer_amount")
            # 手续费、每日累计限额都不是单笔转账本金限制，不参与判定。
            if floor and floor.get("scope") not in ("fee", "daily"):
                floor_value = Decimal(floor["value"])
                violated = (amount <= floor_value if floor.get("boundary") == "exclusive"
                            else amount < floor_value)
                if violated:
                    violations.append({
                        "code": "BELOW_EXPLICIT_MIN_MARKED_SUCCESS",
                        "detail": (f"测试金额 {amount} 低于原始需求的最低金额 "
                                   f"{floor_value} {floor.get('currency', '')}；"
                                   "案例预期却是成功，属于业务硬冲突。")})
            if ceiling and ceiling.get("scope") not in ("fee", "daily"):
                ceiling_value = Decimal(ceiling["value"])
                violated = (amount >= ceiling_value if ceiling.get("boundary") == "exclusive"
                            else amount > ceiling_value)
                if violated:
                    violations.append({
                        "code": "ABOVE_EXPLICIT_MAX_MARKED_SUCCESS",
                        "detail": (f"测试金额 {amount} 高于原始需求的最高金额 "
                                   f"{ceiling_value} {ceiling.get('currency', '')}；"
                                   "案例预期却是成功，属于业务硬冲突。")})
        # 变量型约束：没有固定金额也不等于没有硬规则。
        variables = extract_variable_constraints(source_text)
        if variables:
            test_data_text = _first(row, _TEST_DATA_FIELDS)
            unresolved = [item for item in variables
                          if item["variable_label"] not in test_data_text
                          and item["variable_name"] not in test_data_text]
            if unresolved:
                notes.append(
                    "VARIABLE_CONSTRAINT_UNVERIFIED：" +
                    "、".join(f"{item['variable_label']}（{item['scope']}）"
                             for item in unresolved) +
                    " 未在测试数据中给出，无法验证该约束。")
            else:
                observations.append("变量型约束已由测试数据提供具体取值：" +
                                    "、".join(item["variable_label"] for item in variables))
        if amount is not None and not thresholds:
            observations.append("原文未规定可解析的转账金额上下限；仅记录，不凭空推定限制或因此判失败。")
        status = "FAIL" if violations else "NEEDS_EVIDENCE" if notes else "PASS"
        results.append({"case_id": case_id, "requirement_id": rid, "status": status,
                        "acceptance_criterion_id": mapped["acceptance_criterion_id"],
                        "native_claim_ac_id": mapped.get("native_ac_id", ""),
                        "evidence": mapped,
                        "evidence_quote": mapped["evidence_quote"],
                        "evidence_provenance": mapped["provenance"],
                        "validation_reason": "; ".join([v["detail"] for v in violations] + notes)
                                             or "原文关联检查通过；仍需业务人员确认完整语义与业务规则。",
                        "violations": violations, "notes": notes, "observations": observations,
                        "checked_amount": str(amount) if amount is not None else None})
    return {"schema_version": "BANK_V1_EVIDENCE_AUDIT_V2",
            "rule_engine": "BANK_V1_DETERMINISTIC_V2",
            "evidence_layer": "CASE_LEVEL_INDEPENDENT_VALIDATOR",
            "count_unit": "CASE",
            "source_file": "bank_v1/final_validation.json",
            "source_policy": "REQUIREMENT_WINS",
            "evidence_authority": "UPLOADED_REQUIREMENT_ONLY",
            "mapping_policy": "POST_HOC_AUTOMATIC is NOT model-provided evidence; do not score it as generator evidence rate.",
            "disclaimer": "PASS 仅代表保守文字关联及已实现确定性规则通过；不等于银行业务验收或人工语义审核通过。",
            "counts": {label: sum(item["status"] == label for item in results)
                       for label in ("PASS", "FAIL", "NEEDS_EVIDENCE")},
            "case_results": results}


# Conservative post-hoc mapping for the evidence UI. An automatic source quote
# is a REVIEW CANDIDATE, never proof that the Generator supplied the quote.
# This is independent of the original 100-point rubric and Generator Excel.

_AC_ITEM_ORDINAL = re.compile(r"^\s*(\d{1,4})[.、)．]\s+(?=\S)")
_AC_EXPLICIT_AT_START = re.compile(
    r"^\s*((?:AC[-_#:]?\s*\d+[A-Za-z]?)|(?:验收标准\s*[-：:#]?\s*\d+))\b", re.I)


def _structured_base_criteria(requirements: Any) -> dict[str, list[dict]]:
    """Index only AC content actually present in this Run's Base Requirement.

    A bullet number is a document list marker, NEVER a newly minted AC ID.
    The JSON source path identifies the authoritative item even if the DOCX
    had no explicit acceptance criterion ID or line-number metadata.
    """
    if isinstance(requirements, dict):
        items = requirements.get('requirements')
        prefix = 'requirements'
        if not isinstance(items, list):
            items, prefix = [requirements], 'requirement'
    elif isinstance(requirements, list):
        items, prefix = requirements, 'requirements'
    else:
        return {}
    index: dict[str, list[dict]] = {}
    for req_index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        rid = _first(item, _ID_FIELDS + ('id', 'ID', '编号', '需求编号')).strip()
        if not rid:
            continue
        ac_key = next((name for name in ('acceptance_criteria', 'Acceptance Criteria', '验收标准')
                       if item.get(name)), '')
        if not ac_key:
            continue
        ac_values = item[ac_key]
        if isinstance(ac_values, dict):
            ac_values = [ac_values]
        elif isinstance(ac_values, str):
            ac_values = [line.strip() for line in ac_values.splitlines() if line.strip()]
        if not isinstance(ac_values, list):
            continue
        found = []
        for ac_index, ac in enumerate(ac_values):
            if isinstance(ac, dict):
                raw_text = _first(ac, ('text', 'description', 'criterion', 'content', 'requirement_text')).strip()
                explicit_id = _first(ac, ('ac_id', 'acceptance_criterion_id', 'AC ID')).strip()
                if not explicit_id:
                    candidate = _first(ac, ('id',)).strip()
                    # Only accept existing, clearly AC-marked labels as AC IDs.
                    explicit_id = candidate if _AC_EXPLICIT_AT_START.match(candidate) else ''
            elif isinstance(ac, str):
                raw_text, explicit_id = ac.strip(), ''
            else:
                continue
            if not raw_text:
                continue
            ordinal = _AC_ITEM_ORDINAL.match(raw_text)
            marker = ordinal.group(1) if ordinal else ''
            ac_text = raw_text[ordinal.end():].strip() if ordinal else raw_text
            if not explicit_id:
                explicit = _AC_EXPLICIT_AT_START.match(ac_text)
                explicit_id = explicit.group(1).strip() if explicit else ''
            if not ac_text:
                continue
            source_path = (f'{prefix}[{req_index}].{ac_key}[{ac_index}]'
                           if prefix == 'requirements' else f'{prefix}.{ac_key}[{ac_index}]')
            label = (explicit_id if explicit_id else
                     f'原文列表第 {marker} 条' if marker else f'原文顺序第 {ac_index + 1} 条')
            found.append({
                'requirement_id': rid,
                'label': label,
                'explicit_ac_id': explicit_id or None,
                'source_order': ac_index + 1,
                'original_list_marker': marker or None,
                'text': raw_text,  # exact Base JSON item including original numbering
                'source_path': source_path,
                'provenance': 'BASE_REQUIREMENT_STRUCTURED_AC',
            })
        if found:
            index[rid] = found
    return index


def _rank_case_criteria(criteria: list[dict], row: dict, supplied_quote: str = '',
                        candidate_quote: str = '') -> list[dict]:
    """Evidence-oriented lexical hints; never claim semantic coverage or PASS.

    Do not force a single match: one UAT case can test multiple given/then ACs.
    Restrict every candidate to the exact requirement ID's original AC list.
    """
    scenario = _first(row, _SCENARIO_FIELDS)
    expected = _first(row, _EXPECT_FIELDS)
    steps = _first(row, _STEPS_FIELDS)
    ranked = []
    for ac in criteria:
        raw = ac['text']
        clean = _AC_ITEM_ORDINAL.sub('', raw, count=1).strip()
        score = _score_quote(clean, scenario, expected, steps)
        matches_exact = bool(supplied_quote and (
            supplied_quote in raw or raw in supplied_quote or
            supplied_quote in clean or clean in supplied_quote))
        candidate_overlap = bool(candidate_quote and (
            candidate_quote in raw or raw in candidate_quote or
            candidate_quote in clean or clean in candidate_quote))
        # An exact original quote is stronger evidence of *linkage*, not proof
        # that every step and expected result is correct.
        if not (matches_exact or candidate_overlap or score['sufficient']):
            continue
        ranked.append((matches_exact, candidate_overlap, score['score'],
                       len(score['expected_terms']), ac, score))
    if not ranked:
        return []
    # Prefer source-exact matches; otherwise only strong, specific lexical ties.
    ranked.sort(key=lambda x: (-int(x[0]), -int(x[1]), -x[2], -x[3], x[4]['source_order']))
    best_score = ranked[0][2]
    found = []
    for exact, candidate, points, n_expected, ac, score in ranked:
        if not (exact or candidate):
            if (not score['sufficient'] or n_expected < 2 or
                    points < max(7, best_score * .76)):
                continue
        found.append({**ac, 'match_type': ('CASE_SUPPLIED_QUOTE' if exact else
                                           'POST_HOC_QUOTE_CANDIDATE' if candidate else
                                           'POST_HOC_LEXICAL_CANDIDATE'),
                      'match_score': points,
                      'matched_expected_terms': score['expected_terms'],
                      'matched_scenario_terms': score['scenario_terms'],
                      'linkage_verified': bool(exact),
                      'business_semantics_verified': False})
        if len(found) >= 5:
            break
    return found

def _resolve_attribution(ac_ref: str, raw_requirement: dict) -> list:
    """把「原文第2条、第7条」解析成真实存在的 AC 条目（只读）。"""
    if not raw_requirement or not ac_ref:
        return []
    raw_acs = (raw_requirement.get('acceptance_criteria')
               or raw_requirement.get('Acceptance Criteria') or [])
    if isinstance(raw_acs, dict):
        raw_acs = [raw_acs]
    if not isinstance(raw_acs, list):
        return []
    by_marker = {}
    for position, entry in enumerate(raw_acs, start=1):
        content = (str(entry.get('text') or '') if isinstance(entry, dict)
                   else str(entry or '')).strip()
        if not content:
            continue
        match = re.match(r'^\s*(\d{1,4})[.、)．]\s+', content)
        if match:
            by_marker[match.group(1)] = content[match.end():].strip()
        else:
            by_marker[str(position)] = content
    resolved = []
    for label in re.split(r'[、,，;；]', str(ac_ref or '')):
        marker = re.search(r'(\d{1,4})', label)
        if not marker:
            continue
        key = marker.group(1)
        if key in by_marker and key not in {item['marker'] for item in resolved}:
            resolved.append({'marker': key, 'text': by_marker[key]})
    return resolved


def _ac_marker_key(value) -> str:
    match = re.search(r"(\d{1,4})", str(value or ""))
    return match.group(1) if match else ""


def _evidence_fragments(text: str) -> list[str]:
    """Split Reviewer evidence into independently checkable content fragments.

    Reviewer often writes ``步骤3：...。预期结果：...`` while the case stores
    steps and expected result as separate fields.  Checking that composite
    string against the joined case text fails even when every quoted fact is
    present.  Structural labels are removed; every substantive fragment must
    still occur in the case, so this does not weaken source verification.
    """
    normalized = re.sub(r"\s+", " ", str(text or "")).strip().casefold()
    if not normalized:
        return []
    normalized = normalized.replace("“", " ").replace("”", " ").replace('"', " ")
    normalized = re.sub(
        r"(?:步骤|step)\s*\d+\s*[:：]?", " ", normalized)
    normalized = re.sub(r"预期结果\s*[:：]?", " ", normalized)
    normalized = re.sub(r"观察结果\s*[:：]?", " ", normalized)
    fragments = [
        item.strip(" ，,。.;；:：\"“”")
        for item in re.split(r"[。；;\n]+|\s+/\s+", normalized)]
    return [item for item in fragments if len(item) >= 4]


def _check_evidence_fragments(evidence: str, case_blob: str) -> bool:
    fragments = _evidence_fragments(evidence)
    return bool(fragments and case_blob
                and all(fragment in case_blob for fragment in fragments))


def _case_text_for_evidence(case: dict) -> str:
    if not isinstance(case, dict):
        return ""
    raw_test_data = _first(case, _TEST_DATA_FIELDS)
    test_data_parts = [raw_test_data]
    # Reviewer evidence may quote a JSON Test Data key and value as
    # "expected_wallet_balance: balance before the original debit".  Include
    # a flat key:value view while retaining the original JSON string.
    try:
        parsed = json.loads(raw_test_data) if raw_test_data else None
        if isinstance(parsed, dict):
            for key, value in parsed.items():
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, sort_keys=True)
                test_data_parts.append(str(key) + ": " + str(value))
    except (TypeError, ValueError):
        pass
    parts = [
        _first(case, _SCENARIO_FIELDS),
        _first(case, ("preconditions", "Preconditions", "前置条件")),
        *test_data_parts,
        _first(case, _STEPS_FIELDS),
        _first(case, _EXPECT_FIELDS),
    ]
    return re.sub(r"\s+", " ", " ".join(part for part in parts if part)).casefold()


def semantic_verdicts_current(entry: dict, case: dict, ac_ref: str = "",
                              source_text: str = "") -> str:
    """Return EXACT / EVIDENCE_MATCH / MISMATCH for one Reviewer record.

    Reviewers store one batch result per Run; it may only be reused when it
    still belongs to the current case content.  Exact content fingerprints are
    preferred.  Legacy stores were hashed from in-memory dataclass values that
    cannot be reproduced from the exported Excel, so a conservative fallback
    verifies the Reviewer's claimed-AC evidence excerpts against the current
    case text; any missing excerpt invalidates the record.
    """
    if not isinstance(entry, dict) or not isinstance(case, dict):
        return "MISMATCH"
    stored = str(entry.get("case_content_sha256") or "")
    if stored:
        try:
            from .semantic_cache import case_content_sha256
            candidates = [case]
            # The Reviewer graph hashed dataclass dicts that omitted
            # test_type/priority; try the same reduced shape as well.
            reduced = {key: case.get(key) for key in
                       ("test_case_id", "requirement_id", "scenario",
                        "preconditions", "test_data", "test_steps",
                        "expected_result") if key in case}
            candidates.append(reduced)
            for candidate in candidates:
                if case_content_sha256(candidate) == stored:
                    return "EXACT"
        except (TypeError, ValueError, KeyError, AttributeError):
            pass
    # The stored content hash did not match.  Reviewer evidence may still be
    # checked, but a modified case must not inherit an old CONFORMS verdict for
    # newly invented channels/time limits.
    blob = _case_text_for_evidence(case)
    stored_normalized = str(entry.get("normalized_case_sha256") or "")
    if stored_normalized:
        try:
            from .semantic_cache import normalized_case_sha256
            if normalized_case_sha256(case) == stored_normalized:
                return "EXACT"
        except (TypeError, ValueError, KeyError, AttributeError):
            pass
    if source_text:
        # Production identity is the full normalized case fingerprint.  Old
        # Reviewer stores without a normalized fingerprint cannot be reused.
        return "MISMATCH"
    claims = [item for item in (entry.get("ac_matches") or [])
              if isinstance(item, dict)]
    if not claims:
        return "MISMATCH"
    markers = re.findall(r"\d{1,4}", str(ac_ref or ""))
    relevant = [item for item in claims
                if not markers or _ac_marker_key(item.get("ac_marker")) in markers]
    if not relevant:
        return "MISMATCH"
    blob = _case_text_for_evidence(case)
    if not blob:
        return "MISMATCH"
    for item in relevant:
        evidence = re.sub(r"\s+", " ", str(item.get("evidence") or "")).strip().casefold()
        if not _check_evidence_fragments(evidence, blob):
            return "MISMATCH"
    return "EVIDENCE_MATCH"


def audit_case_evidence(requirements: Any, cases: Any,
                        ac_attribution: dict | None = None,
                        semantic_verdicts: dict | None = None,
                        generator_ac_claims: dict | None = None,
                        run_id: str = "") -> dict:
    """Annotate deterministic checks with exact Base-source provenance.

    ``semantic_verdicts`` 来自 Reviewer 同一次批量调用（case_id → 语义判断），
    用于 business_semantics 维度；缺失时退回 AC 归属判断，绝不伪造 CONFORMS。

    三个维度分开记录（互不覆盖）：
    * business_semantics —— 业务是否被模型语义归属到真实 AC；
    * source_trust      —— 引用/归属是否真的来自上传需求；
    * human_review      —— 业务人员是否确认（默认 PENDING）。

    旧的 ``status`` 保持原样以免破坏既有导出与测试；
    新的 ``status_v2`` 在“语义归属到真实 AC”时不再要求逐字引用。
    """
    from .planner import normalize_requirements
    rows = extract_case_records(cases)
    # Read-only identity audit; never changes counts, status_v2 or Final Gate.
    from .formal_evidence import verify_generator_ac_claims
    _claim_audit = verify_generator_ac_claims(
        run_id, requirements, rows, generator_ac_claims)
    _claims_by_case = {
        str(item.get("case_id") or ""): item
        for item in (_claim_audit.get("records") or [])
        if isinstance(item, dict)}
    _raw_claim_records = {
        str(item.get("case_id") or ""): item
        for item in (
            (generator_ac_claims or {}).get("records") or [])
        if isinstance(item, dict)}
    base = validate_cases(requirements, rows)
    reqs = normalize_requirements(requirements)
    req_map = {item['requirement_id']: item['source_text'] for item in reqs}
    structured_ac_index = _structured_base_criteria(requirements)
    raw_reqs = (requirements.get('requirements') if isinstance(requirements, dict)
                and isinstance(requirements.get('requirements'), list) else requirements)
    raw_index = {}
    if isinstance(raw_reqs, list):
        for item in raw_reqs:
            if isinstance(item, dict):
                rid = _first(item, _ID_FIELDS + ('id', 'ID', '编号', '需求编号')).strip()
                if rid:
                    raw_index[rid] = item
    for row, checked in zip(rows, base['case_results']):
        rid = checked['requirement_id']
        source = req_map.get(rid, '')
        quote = _first(row, _EVIDENCE_FIELDS).strip()
        if isinstance(row.get('evidence'), dict):
            quote = str(row['evidence'].get('source_quote') or row['evidence'].get('quote') or '').strip()
        # Check the FULL verbatim citation. Truncating an existing source quote
        # could falsely relabel it as invented, while leaving a PASS behind.
        exact = bool(source and quote and quote in source)
        # A candidate quote is a literal substring of the same Requirement.
        # Its location is useful for human review, but is NOT a verified
        # generator citation and cannot upgrade the verdict to PASS.
        line_number = None
        if exact:
            line_number = source[:source.find(quote)].count('\n') + 1
        # Only show an exact substring from the same Requirement as a candidate.
        # This is not an authority claim and cannot turn an ungrounded case green.
        candidate = ''
        original_mapping = checked.get('evidence') or {}
        if not quote:
            candidate = original_mapping.get('candidate_quote') or ''
        if source and not quote and not candidate:
            # Prefer one normative source sentence with lexical overlap. Never
            # use a generic entire Requirement as definitive case evidence.
            body = ' '.join(_first(row, (
                'scenario', 'Scenario', 'Test Scenario', '测试场景',
                'steps', 'Test Steps', '测试步骤',
                'expected_result', 'Expected Result', '预期结果')).split())
            words = set(re.findall(r'[a-z]{5,}|[\u4e00-\u9fff]{2,}', body.casefold()))
            chunks = [x.strip() for x in re.split(r'[。；;\n]+', source) if x.strip()]
            scored = []
            for chunk in chunks:
                chunk_words = set(re.findall(r'[a-z]{5,}|[\u4e00-\u9fff]{2,}', chunk.casefold()))
                overlap = len(words & chunk_words)
                if overlap >= 2 and re.search(
                    r'必须|应当|应|不得|不能|不允许|允许|拒绝|失败|成功|至少|最低|最高|不超过|上限|需要|只能|方可|must|shall|should|reject|allow|minimum|maximum', chunk, re.I
                ) and len(chunk) <= 1200:
                    scored.append((overlap, chunk))
            if scored:
                candidate = max(scored, key=lambda item: (item[0], -len(item[1])))[1]
        if not exact and candidate and source and candidate in source:
            line_number = source[:source.find(candidate)].count('\n') + 1
        mapped = {
            'provenance': ('CASE_SUPPLIED' if quote else 'POST_HOC_CANDIDATE'),
            'mapping_status': ('EXACT_QUOTE_VERIFIED' if exact else
                               'INVALID_SOURCE_QUOTE' if quote else
                               'CANDIDATE_ONLY' if candidate else 'NO_SOURCE_MAPPING'),
            'evidence_quote': quote if exact else '',
            'candidate_quote': candidate,
            'source_line': line_number,
            'source_file': 'Requirements_Base.json',
        }
        checked['evidence'] = mapped
        # Only link an acceptance criterion when its ID was explicitly present
        # in this same Requirement and the verified quote belongs to its text.
        ac_id = None
        if exact:
            raw = raw_index.get(rid, {})
            acs = raw.get('acceptance_criteria') or raw.get('Acceptance Criteria') or []
            if isinstance(acs, dict):
                acs = [acs]
            if isinstance(acs, list):
                matches = []
                for ac in acs:
                    if not isinstance(ac, dict):
                        continue
                    code = _first(ac, ('ac_id', 'acceptance_criterion_id', 'id', 'AC ID')).strip()
                    content = _first(ac, ('text', 'description', 'criterion', 'content')).strip()
                    if code and content and (quote in content or content in quote):
                        matches.append(code)
                if len(set(matches)) == 1:
                    ac_id = matches[0]
            if not ac_id:
                # A literal AC marker on the very same quoted source line is
                # acceptable; a nearby unrelated AC marker is not.
                line = source.splitlines()[line_number - 1] if line_number else ''
                marker = re.search(r'(?<![A-Za-z0-9])AC[-_ ]?\d{1,5}(?![A-Za-z0-9])', line, re.I)
                if marker and quote in line:
                    ac_id = marker.group(0)
        checked['acceptance_criterion_id'] = ac_id
        # A labelled structured AC may be linked as a POST-HOC CANDIDATE.
        # Do NOT promote it to a verified AC or mark a case PASS: the UAT itself
        # did not supply the evidence citation. Never fabricate an AC ID from
        # enumerated Given/When/Then bullet numbers.
        candidate_ac_id = None
        if not quote and candidate and candidate in source:
            raw = raw_index.get(rid, {})
            acs = raw.get('acceptance_criteria') or raw.get('Acceptance Criteria') or []
            if isinstance(acs, dict):
                acs = [acs]
            if isinstance(acs, list):
                matches = []
                for ac in acs:
                    if not isinstance(ac, dict):
                        continue
                    code = _first(ac, ('ac_id', 'acceptance_criterion_id', 'id', 'AC ID')).strip()
                    content = _first(ac, ('text', 'description', 'criterion', 'content')).strip()
                    if code and content and (candidate in content or content in candidate):
                        matches.append(code)
                if len(set(matches)) == 1:
                    candidate_ac_id = matches[0]
        checked['candidate_acceptance_criterion_id'] = candidate_ac_id
        # AC contents in this project are structured strings such as
        # "7. Given transfer succeeds...", not objects with an explicit AC ID.
        # Preserve the original list marker and JSON path, and allow multiple
        # possible ACs. This is a candidate mapping, NEVER model-written proof.
        structured_candidates = _rank_case_criteria(
            structured_ac_index.get(rid, []), row,
            supplied_quote=quote if exact else '', candidate_quote=candidate)
        checked['candidate_acceptance_criteria'] = structured_candidates
        checked['candidate_criterion_count'] = len(structured_candidates)
        if structured_candidates:
            primary = structured_candidates[0]
            # When the Base document repeats an identical AC under multiple
            # existing identifiers, never select one identifier arbitrarily.
            same_text = [item for item in structured_candidates
                         if item['text'] == primary['text']]
            ambiguous = len(same_text) > 1
            checked['candidate_criterion_ambiguous'] = ambiguous
            if ambiguous:
                checked['candidate_acceptance_criterion_text'] = ''
                checked['candidate_acceptance_criterion_label'] = '多个相同原文候选（需人工确认）'
                checked['candidate_acceptance_criterion_source_path'] = ''
                checked['candidate_acceptance_criterion_id'] = None
            else:
                checked['candidate_acceptance_criterion_text'] = primary['text']
                checked['candidate_acceptance_criterion_label'] = primary['label']
                checked['candidate_acceptance_criterion_source_path'] = primary['source_path']
                if not candidate_ac_id and primary['explicit_ac_id']:
                    checked['candidate_acceptance_criterion_id'] = primary['explicit_ac_id']
                if not quote:
                    mapped['candidate_criterion_source_path'] = primary['source_path']
            # Retain the audit's verbatim quote and reconstructed-text line,
            # where available. Its exact structured AC is shown separately,
            # with a source_path; no DOCX page/line location is fabricated.
        else:
            checked['candidate_criterion_ambiguous'] = False
            checked['candidate_acceptance_criterion_text'] = ''
            checked['candidate_acceptance_criterion_label'] = ''
            checked['candidate_acceptance_criterion_source_path'] = ''
        if checked['violations']:
            checked['validation_reason'] = '；'.join(str(x.get('detail') or x.get('code')) for x in checked['violations'])
        elif not quote:
            checked['validation_reason'] = (
                '原始 UAT 没有逐条证据引用；事后找到的原文仅供人工确认，不能据此标记 PASS。'
                if candidate else '原始 UAT 缺少可核实的逐条证据引用，需要业务人员确认。'
            )
        elif not exact:
            checked['validation_reason'] = '案例提供的证据引用不属于该 Requirement 的原文，不能通过核验。'
        else:
            checked['validation_reason'] = (
                '已确认引用是原始 Requirement 的逐字子串，且有限确定性规则未发现问题；'
                '并未证明所有步骤和预期结果已完成银行业务语义验收。'
            )
        # A source supplied quote in a non-existent Requirement must not pass.
        if not source and checked['status'] == 'PASS':
            checked['status'] = 'FAIL'

        # ---- 三维度判定（不覆盖上面的旧 status）----
        case_id = str(checked.get('case_id') or checked.get('test_case_id') or '')
        attribution_entry = {}
        if isinstance(ac_attribution, dict):
            attribution_entry = ac_attribution.get(case_id) or {}
        model_ac_ref = str(row.get('ac_ref') or attribution_entry.get('ac_ref') or '').strip()
        resolved_ac = _resolve_attribution(model_ac_ref, raw_index.get(rid, {}))
        source_trust = ('EXACT_QUOTE' if exact else
                        'AC_ATTRIBUTION' if resolved_ac else
                        'CANDIDATE_ONLY' if candidate else 'NONE')
        business_semantics = ('VIOLATES_EXPLICIT_RULE' if checked['violations'] else
                              'MODEL_AC_ATTRIBUTED' if resolved_ac else 'UNRESOLVED')
        # Reviewer 同一次批量调用的语义结论（若本次 Run 有）。
        _reviewer_semantic = {}
        if isinstance(semantic_verdicts, dict):
            _reviewer_semantic = (semantic_verdicts.get(case_id)
                                  or semantic_verdicts.get(
                                      str(checked.get('requirement_id') or '') + '|'
                                      + case_id) or {})
        _alignment = str(_reviewer_semantic.get('semantic_alignment') or '').upper()
        if _alignment == 'CONFORMS':
            business_semantics = ('VIOLATES_EXPLICIT_RULE' if checked['violations']
                                  else 'REVIEWER_CONFORMS')
        elif _alignment == 'DEVIATES':
            business_semantics = 'REVIEWER_DEVIATES'
        elif _alignment == 'UNCERTAIN' and not checked['violations']:
            business_semantics = 'UNRESOLVED'

        checked['verdict'] = {
            'business_semantics': business_semantics,
            'source_trust': source_trust,
            'human_review': 'PENDING',
        }
        checked['reviewer_semantics'] = _reviewer_semantic or None
        _identity = dict(_claims_by_case.get(case_id) or {})
        _raw_claim = _raw_claim_records.get(case_id) or {}
        _advisories = []
        _preconditions_text = " ".join(
            _first(row, ("preconditions", "Preconditions", "前置条件")).split()).casefold()
        _steps_text = " ".join(
            _first(row, _STEPS_FIELDS).split()).casefold()
        _pre_already_started = bool(re.search(
            r"\b(?:has been|already)\s+initiated\b|已发起|已提交",
            _preconditions_text, re.I))
        _step_initiates = bool(re.search(
            r"\binitiate\b|发起|提交", _steps_text, re.I))
        if _pre_already_started and _step_initiates:
            _advisories.append({
                'category': 'STEP_PRECONDITION_INCONSISTENCY',
                'severity': 'WARNING',
                'status': 'OPEN_ADVISORY',
                'blocking': False,
                'case_id': case_id,
                'requirement_id': str(checked.get('requirement_id') or ''),
                'description': (
                    'Preconditions state the transfer has already been initiated, '
                    'but a later test step initiates it again; this may create '
                    'duplicate submission or ambiguous test flow.'),
                'reviewer_note': str(_reviewer_semantic.get('notes') or ''),
                'repair_action': 'NONE',
                'source': 'STRUCTURAL_DESIGN_CHECK',
                'case_content_sha256': __import__(
                    'bank_uat.semantic_cache', fromlist=['case_content_sha256']
                ).case_content_sha256(row),
            })
        checked['design_advisories'] = _advisories
        checked['generator_ac_identity'] = {
            'case_id': case_id,
            'requirement_id': str(checked.get('requirement_id') or ''),
            'status': str(_identity.get('status') or 'MISSING'),
            'claimed_case_sha256': str(
                _raw_claim.get('normalized_case_sha256')
                or _raw_claim.get('case_content_sha256') or ''),
            'claims': list(_identity.get('claims') or []),
            'provenance': str(
                _raw_claim.get('provenance')
                or (generator_ac_claims or {}).get('provenance') or ''),
            'declared_stage': str(
                _raw_claim.get('declared_stage')
                or (generator_ac_claims or {}).get('declared_stage') or ''),
            'semantic_status': 'PENDING_INDEPENDENT_REVIEW',
            'invalid_reason': str(_identity.get('reason') or ''),
            'current_case_sha256': str(
                _identity.get('current_case_sha256') or ''),
            'current_ac_ref': str(_identity.get('current_ac_ref') or ''),
        }

        # 变量型约束：已知变量用 Decimal 求值；缺变量说明缺什么；不适用不影响。
        _variable_constraints = extract_variable_constraints(source)
        _amount_value = _amount_from_test_data(_first(row, _TEST_DATA_FIELDS))
        _case_variables = parse_case_variables(_first(row, _TEST_DATA_FIELDS))
        _variable_results = evaluate_variable_constraints(
            _variable_constraints, _amount_value, _case_variables)
        _unverified_variables = [item for item in _variable_results
                                 if item.get("evaluation") == "UNKNOWN"]
        for _item in _variable_results:
            if _item.get("evaluation") == "VIOLATED":
                if classify_expected_outcome(_first(row, _EXPECT_FIELDS)) == "SUCCESS":
                    checked.setdefault('violations', []).append({
                        "code": "VARIABLE_CONSTRAINT_VIOLATION",
                        "detail": (_item.get("reason", "") +
                                   " 案例预期为成功，与原文变量约束冲突。"),
                    })
                else:
                    checked.setdefault('observations', []).append(
                        "负向用例与变量约束一致（预期非成功）：" + _item.get("reason", ""))
            elif _item.get("evaluation") == "SATISFIED":
                checked.setdefault('observations', []).append(
                    "变量约束已满足：" + _item.get("reason", ""))
        checked['variable_constraints'] = {
            'detected': len(_variable_constraints),
            'unverified': [item.get('missing', []) for item in _unverified_variables],
            'evaluations': [{k: item.get(k) for k in
                             ('scope', 'evaluation', 'actual', 'limit', 'missing')}
                            for item in _variable_results],
        }

        # ---- D. AC Verification：只核验本案例“声称覆盖”的 AC ----
        # Reviewer 的 ac_matches 会列出该 Requirement 的全部 AC；对一条案例
        # 而言，它没有声称覆盖的 AC 属于 NOT_TESTED 是正常现象，不能因此把
        # 整条案例判为 BLOCKED。这里只匹配 Generator ac_ref 指向的真实 AC。
        def _marker_key(value):
            match = re.search(r"(\d{1,4})", str(value or ""))
            return match.group(1) if match else ""

        _claims_by_marker = {}
        for _item in (_reviewer_semantic.get("ac_matches") or []):
            if not isinstance(_item, dict):
                continue
            _key = _marker_key(_item.get("ac_marker"))
            if _key:
                _claims_by_marker.setdefault(_key, []).append(_item)
        _claimed_markers = [str(item["marker"]) for item in resolved_ac]
        _case_blob = _case_text_for_evidence(row)
        _claims_for_case = []
        _missing_claims = []
        for _marker in _claimed_markers:
            _claim_group = _claims_by_marker.get(_marker) or []
            if not _claim_group:
                _missing_claims.append(_marker)
                continue
            _verdicts = [str(item.get("verdict") or "").upper()
                         for item in _claim_group]
            _evidences = [re.sub(r"\s+", " ", str(item.get("evidence") or ""))
                          .strip().casefold() for item in _claim_group]
            _evidence_in_case = all(
                _check_evidence_fragments(evidence, _case_blob)
                for evidence in _evidences)
            _verdict = ("VERIFIED" if all(verdict == "VERIFIED" for verdict in _verdicts)
                        else next((verdict for verdict in _verdicts
                                   if verdict != "VERIFIED"), "UNCERTAIN"))
            _primary = _claim_group[0]
            _claims_for_case.append({
                "ac_marker": _marker,
                "reviewer_marker": str(_primary.get("ac_marker") or ""),
                "verdict": _verdict,
                "reason": str(_primary.get("reason") or "")[:300],
                "evidence": str(_primary.get("evidence") or "")[:500],
                "evidence_in_case": _evidence_in_case,
                "duplicate_claims": len(_claim_group) - 1,
            })
        _blocking_ac = [item for item in _claims_for_case
                        if item["verdict"] != "VERIFIED" or not item["evidence_in_case"]]
        if not _claimed_markers:
            _ac_status = "NOT_APPLICABLE"
        elif _missing_claims:
            _ac_status = "NOT_EVALUATED"
        elif _blocking_ac:
            _ac_status = "BLOCKED"
        else:
            _ac_status = "VERIFIED"
        checked["ac_verification"] = {
            "status": _ac_status,
            "claimed": len(_claimed_markers),
            "claims": _claims_for_case,
            "missing": _missing_claims,
            "blocking": _blocking_ac,
            "coverage": "CLAIMED_ACS_ONLY",
            "fingerprint_check": str(_reviewer_semantic.get("fingerprint_check") or ""),
        }
        checked["semantic_source_fingerprint"] = str(
            _reviewer_semantic.get("fingerprint_check") or "")
        checked['attributed_acs'] = [
            {'marker': item['marker'], 'text': item['text'][:400]} for item in resolved_ac
        ]
        # When the case carries no embedded quote, show the attributed AC text
        # as the source candidate instead of a generic User Story sentence.
        if resolved_ac and not quote:
            mapped['candidate_quote'] = "；".join(
                "[" + item['marker'] + "] " + item['text'] for item in resolved_ac)[:1000]
            mapped['mapping_status'] = 'AC_ATTRIBUTION_SOURCE'
            mapped['reason'] = ('案例没有内嵌引用；这里使用本案例归属的 AC 原文，'
                                '是否足以支持结论由独立 Reviewer 逐 AC 判断。')
        # PASS 闸门：独立语义 CONFORMS + Python 核实过的真实 AC 来源
        # + 该案例声称覆盖的每条 AC 都被 Reviewer 判为 VERIFIED。
        _source_ok = bool(exact or resolved_ac)
        if checked['violations']:
            checked['status_v2'] = 'FAIL'
            checked['status_reason_v2'] = 'HARD_RULE_VIOLATION'
        elif (_unverified_variables and not checked['violations']):
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'VARIABLE_CONSTRAINT_UNVERIFIED'
        elif (business_semantics == 'REVIEWER_CONFORMS' and _source_ok
              and _ac_status == 'VERIFIED'):
            checked['status_v2'] = 'PASS'
            checked['status_reason_v2'] = 'SEMANTICS_AND_SOURCE_VERIFIED'
        elif (business_semantics == 'REVIEWER_CONFORMS'
              and _ac_status == 'BLOCKED'):
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'AC_VERIFICATION_INCOMPLETE'
        elif (business_semantics == 'REVIEWER_CONFORMS'
              and _ac_status == 'NOT_EVALUATED'):
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'AC_SEMANTICS_NOT_EVALUATED'
        elif business_semantics == 'REVIEWER_CONFORMS':
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'AC_SOURCE_UNVERIFIED'
        elif business_semantics == 'REVIEWER_DEVIATES':
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'REVIEWER_DEVIATES'
        elif business_semantics == 'MODEL_AC_ATTRIBUTED':
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'REVIEWER_SEMANTICS_MISSING'
        else:
            checked['status_v2'] = 'NEEDS_EVIDENCE'
            checked['status_reason_v2'] = 'SEMANTICS_NOT_EVALUATED'
    base['counts'] = {name: sum(r['status'] == name for r in base['case_results'])
                      for name in ('PASS', 'FAIL', 'NEEDS_EVIDENCE')}
    base['counts_v2'] = {name: sum(r.get('status_v2') == name for r in base['case_results'])
                         for name in ('PASS', 'FAIL', 'NEEDS_EVIDENCE')}
    base['dimension_counts'] = {
        'business_semantics': {key: sum(1 for r in base['case_results']
                                        if r.get('verdict', {}).get('business_semantics') == key)
                               for key in ('MODEL_AC_ATTRIBUTED', 'REVIEWER_CONFORMS',
                                           'REVIEWER_DEVIATES', 'UNRESOLVED',
                                           'VIOLATES_EXPLICIT_RULE')},
        'ac_verification': {key: sum(1 for r in base['case_results']
                                     if (r.get('ac_verification') or {}).get('status') == key)
                            for key in ('VERIFIED', 'BLOCKED', 'NOT_EVALUATED',
                                        'NOT_APPLICABLE')},
        'source_trust': {key: sum(1 for r in base['case_results']
                                  if r.get('verdict', {}).get('source_trust') == key)
                         for key in ('EXACT_QUOTE', 'AC_ATTRIBUTION',
                                     'CANDIDATE_ONLY', 'NONE')},
    }
    _identity_statuses = {}
    for _case in base['case_results']:
        _st = str((_case.get('generator_ac_identity') or {}).get('status')
                  or 'MISSING')
        _identity_statuses[_st] = _identity_statuses.get(_st, 0) + 1
    base['generator_ac_identity'] = {
        'status': str(_claim_audit.get('status') or 'MISSING'),
        'counts': _identity_statuses,
        'claims_are_not_semantic_verification': True,
        'source': 'bank_v1/generator_ac_claims.json',
    }
    base['design_advisories'] = [
        advisory
        for _case in base['case_results']
        for advisory in (_case.get('design_advisories') or [])]
    base['schema_version'] = 'BANK_V1_EVIDENCE_AUDIT_V8'
    base['mapping_policy'] = 'ONLY_EXACT_CASE_SUPPLIED_SOURCE_QUOTE_CAN_PASS_DETERMINISTIC_EVIDENCE_CHECKS'
    base['ac_mapping_policy'] = 'STRUCTURED_BASE_AC_CANDIDATES_ONLY; BULLET_NUMBERS_ARE_NOT_AC_IDS; NO_AUTOMATIC_PASS'
    base['disclaimer'] = ('PASS = deterministic linkage/explicit-rule check only; '
                          'post-hoc candidate is not model-provided evidence; '
                          'business-semantic correctness requires human validation.')
    return base
