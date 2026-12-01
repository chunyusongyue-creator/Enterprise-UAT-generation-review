# -*- coding: utf-8 -*-
"""Read-only offline audit: Planner -> Generator batching under large bank docs.

Does NOT call any model, does NOT modify production files or Runs.
Run: .venv\\Scripts\\python.exe audit_batch_capacity.py
"""
from __future__ import annotations

import contextlib
import io
import json
import statistics
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from bank_uat.integration import (  # noqa: E402
    BankV1GeneratorClient, prepare_bank_v1,
)
from bank_uat.planner import plan_requirements, select_generator_context  # noqa: E402
from src.generation.ai_test_case_generator import AITestCaseGenerator  # noqa: E402
from src.graph.uat_workflow import build_uat_workflow  # noqa: E402
from src.models.requirement import Requirement  # noqa: E402

DOMAINS = (
    ("跨境汇款", "跨境汇款金额不得超过等值 50,000 美元，超过时必须转人工审批。"),
    ("个人贷款", "贷款月供收入比不得超过 55%，超过时不得自动批准。"),
    ("信用卡分期", "分期手续费率必须按 0.6% 每期计算，提前结清不得退还已收手续费。"),
    ("账户开户", "客户身份证件有效期不足 30 天时不得开立一类账户。"),
    ("定期存款", "定期存款提前支取必须按活期利率计息，并收取 0.5% 违约金。"),
    ("手机转账", "手机银行单日累计转账不得超过 200,000 元，超过时必须使用 U 盾。"),
    ("票据贴现", "票据到期日超过 180 天的贴现申请必须由分行审批。"),
    ("理财赎回", "理财产品赎回资金必须在 T+1 日 17:00 前到账。"),
    ("争议拒付", "持卡人拒付申请必须在交易入账后 120 天内提交。"),
    ("现金归集", "集团账户归集阈值低于 100,000 元时不得触发自动归集。"),
)


def make_requirements(count: int) -> list[dict]:
    items = []
    for index in range(count):
        domain, rule = DOMAINS[index % len(DOMAINS)]
        rid = "REQ-%03d" % (index + 1)
        amount = 1000 + index * 37
        description = (
            f"{domain}业务规则：{rule} "
            f"本需求编号 {rid}，适用金额示例 {amount} 元；"
            f"当客户提交申请时，系统必须校验上述规则，并在不满足时拒绝。"
        )
        acs = [
            f"1. Given 客户提交{domain}申请且金额为 {amount} 元，when 校验通过，then 系统必须受理并记录申请编号。",
            f"2. Given 客户提交{domain}申请且金额超过规定上限，when 系统校验，then 系统必须拒绝并返回明确失败原因。",
            f"3. Given 客户在 {domain}流程中撤回申请，when 尚未完成审批，then 系统必须允许撤回并保留审计记录。",
        ]
        if index % 5 == 0:
            acs.append(
                f"4. Given {domain}申请发生异常，when 连续重试 3 次仍失败，then 系统必须转人工处理并保留 90 天日志。"
            )
        items.append({
            "requirement_id": rid,
            "title": f"{domain}规则 {index + 1}",
            "description": description,
            "business_rules": [rule, f"{domain}申请必须记录审计日志。"],
            "preconditions": [f"客户已开通{domain}服务。"],
            "normal_scenarios": [f"客户正常提交{domain}申请。"],
            "exception_scenarios": [f"{domain}校验失败时拒绝申请。"],
            "acceptance_criteria": acs,
        })
    return items


def make_dependency_requirements(count: int = 100) -> list[dict]:
    items = make_requirements(count)
    # Neutral wording: the base rule is deliberately not one of the top-12
    # bigram-overlap candidates for the dependent target.
    items[0]["title"] = "跨境汇款基础条款"
    items[0]["description"] = (
        "跨境汇款业务说明：记录交易、校验客户风险等级并保存审计信息。"
        "本条为独立基础条款，不重复其他需求的主题词。"
    )
    items[0]["business_rules"] = [
        "跨境汇款必须记录审计日志。",
        "跨境汇款申请必须校验客户风险等级。",
        "DEPENDENCY_BASE_RULE: 跨境汇款单笔金额超过 50,000 美元时，必须由分行合规专员审批。",
    ]
    items[-1] = {
        "requirement_id": "REQ-DEP",
        "title": "退款手续费继承规则",
        "description": "退款手续费计算必须继承文档中另一条基础条款，不得自行假设。",
        "business_rules": ["退款手续费必须按原交易规则计算。"],
        "acceptance_criteria": [
            "1. Given 客户申请退款，when 计算手续费，then 必须按文档中另一条基础条款判断是否需要合规审批。",
        ],
    }
    # Twelve high-overlap decoys occupy the top-12 relevance slots, pushing the
    # genuinely referenced base clause out of the compact support list.
    decoys = []
    for index in range(12):
        decoys.append({
            "requirement_id": "REQ-DEC-%02d" % (index + 1),
            "title": "退款手续费补充条款 %d" % (index + 1),
            "description": (
                "退款手续费必须按原交易规则计算，合规审批要求必须明确，"
                "退款手续费的判断依据必须来自原交易规则。"
            ),
            "business_rules": ["退款手续费必须按原交易规则计算。"],
            "acceptance_criteria": [
                "1. Given 客户申请退款，when 计算手续费，then 必须按原交易规则判断是否需要合规审批。",
            ],
        })
    items = items[:-13] + decoys + [items[-1]]
    # Push the document past the Generator's 52K full-support threshold so the
    # compressed cross-document path is exercised instead of full support.
    padding = (
        "补充审计说明：本条规则必须保留完整业务事实、适用主体、触发条件、"
        "可观察结果和审计追踪要求，不得省略任何判定依据。"
    )
    for item in items:
        item["description"] = str(item["description"]) + " " + padding * 6
    return items


def to_objects(raw: list[dict]) -> list[Requirement]:
    return [Requirement(
        requirement_id=item["requirement_id"], title=item.get("title", ""),
        description=item.get("description", ""),
        business_rules=list(item.get("business_rules") or []),
        preconditions=list(item.get("preconditions") or []),
        normal_scenarios=list(item.get("normal_scenarios") or []),
        exception_scenarios=list(item.get("exception_scenarios") or []),
        acceptance_criteria=list(item.get("acceptance_criteria") or []),
    ) for item in raw]


def context_breakdown(plan: dict, max_chars: int = 28000,
                      target_ids=None) -> dict:
    selection = select_generator_context(
        plan, max_chars=max_chars, target_requirement_ids=target_ids)
    marker = "SCENARIO_PLAN_JSON="
    if marker in selection["text"]:
        serialized = selection["text"].split(marker, 1)[1].split("\n", 1)[0]
        payload = json.loads(serialized)
    else:
        payload = {"risk_plan": []}
    target_set = ({str(rid) for rid in target_ids}
                  if target_ids is not None else None)
    selected = Counter()
    for block in payload.get("risk_plan") or []:
        rid = str(block.get("requirement_id") or "")
        for item in block.get("risk_candidates") or []:
            selected[(rid, str(item.get("risk_id") or ""),
                      str(item.get("question") or ""))] += 1
    dropped_ids = []
    total = 0
    for req in plan["requirements"]:
        if target_set is not None and req["requirement_id"] not in target_set:
            total += len(req.get("scenario_candidates") or [])
            continue
        for candidate in req.get("scenario_candidates") or []:
            total += 1
            key = (req["requirement_id"], str(candidate.get("risk_id") or ""),
                   str(candidate.get("risk_question") or ""))
            if selected.get(key, 0) > 0:
                selected[key] -= 1
            else:
                dropped_ids.append(candidate.get("scenario_id") or key)
    source_acs = sum(len(req.get("acceptance_criteria") or [])
                     for req in plan["requirements"]
                     if target_set is None or req["requirement_id"] in target_set)
    context_acs = sum(len(block.get("source_acceptance_criteria") or [])
                      for block in payload.get("risk_plan") or [])
    return {
        "chars": selection["chars"],
        "max_chars": selection["max_chars"],
        "over_budget": selection["chars"] > max_chars,
        "too_large": selection.get("too_large", False),
        "too_large_reason": selection.get("too_large_reason", ""),
        "selected": selection["selected"],
        "dropped": selection["dropped"],
        "out_of_scope": selection.get("out_of_scope", 0),
        "total_candidates": total,
        "selected_plus_dropped": selection["selected"] + selection["dropped"],
        "dropped_ids": dropped_ids,
        "dropped_details": selection.get("dropped_ids", []),
        "selected_ids": selection.get("selected_ids", []),
        "out_of_scope_ids": selection.get("out_of_scope_ids", []),
        "source_acs": source_acs,
        "context_acs": context_acs,
        "source_acs_kept": selection.get("source_acs_kept"),
        "requirements": len(plan["requirements"]),
        "target_requirements": len(selection.get("target_requirement_ids") or []),
        "by_requirement": selection.get("by_requirement", {}),
    }


class FakeClient:
    timeout = 300

    def generate_structured(self, prompt, schema):
        return {"test_cases": [], "requirement_gaps": []}


class OfflineGenerator(AITestCaseGenerator):
    """Uses the real planner/merge code; only the model call is replaced."""

    def generate(self, requirements, review_feedback=None,
                 document_requirements=None):
        cases = []
        for req in requirements:
            cases.append({
                "requirement_id": req.requirement_id,
                "scenario": "Offline happy path: " + req.title,
                "preconditions": ["offline"],
                "test_data": {"amount": "100"},
                "test_steps": ["submit"],
                "expected_result": "accepted",
                "test_type": "Positive",
                "priority": "P1",
                "ac_ref": "原文第1条",
                "ac_reason": "offline coverage sentinel",
            })
        return cases


class DummyReviewer:
    pass


def batch_plan(raw: list[dict]) -> dict:
    reqs = to_objects(raw)
    gen = OfflineGenerator(FakeClient())
    graph = build_uat_workflow(
        gen, DummyReviewer(), run_id="", formal_run=False)
    node = graph.nodes["batch_generate_test_cases"]
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        out = node.invoke({"requirements": reqs, "run_id": ""})
    plan = out.get("generation_plan") or {}
    batches = plan.get("initial_batches") or []
    union = [rid for batch in batches for rid in batch.get("requirement_ids") or []]
    expected = [item["requirement_id"] for item in raw]
    case_req_ids = [case.requirement_id for case in out.get("initial_test_cases") or []]
    missing_batches = sorted(set(expected) - set(union))
    duplicated = sorted(rid for rid, n in Counter(union).items() if n > 1)
    missing_cases = sorted(set(expected) - set(case_req_ids))
    prompt_chars = [int((b.get("prompt_workload") or {}).get("prompt_chars") or 0)
                    for b in batches]
    total_chars = [int((b.get("prompt_workload") or {}).get("estimated_total_chars") or 0)
                   for b in batches]
    return {
        "requirements": len(expected),
        "batches": len(batches),
        "batch_requirement_ids": [list(b.get("requirement_ids") or []) for b in batches],
        "batch_sizes": [len(b.get("requirement_ids") or []) for b in batches],
        "batch_prompt_workloads": [dict(b.get("prompt_workload") or {})
                                   for b in batches],
        "max_batch_size": max([len(b.get("requirement_ids") or []) for b in batches] or [0]),
        "min_batch_size": min([len(b.get("requirement_ids") or []) for b in batches] or [0]),
        "missing_from_any_batch": missing_batches,
        "duplicated_in_batches": duplicated,
        "missing_cases": missing_cases,
        "max_prompt_chars": max(prompt_chars or [0]),
        "max_estimated_total_chars": max(total_chars or [0]),
        "over_52k_batches": sum(1 for value in prompt_chars if value > 52000),
        "over_70k_batches": sum(1 for value in prompt_chars if value > 70000),
        "batch_records": len(out.get("generation_batches") or []),
    }


def dependency_support(raw: list[dict]) -> dict:
    reqs = to_objects(raw)
    gen = OfflineGenerator(FakeClient())
    all_payload = gen._build_document_support_payload(
        reqs, {"REQ-DEP"}, target_requirements=[reqs[-1]])
    indexed = {item.get("requirement_id"): item for item in all_payload}
    base = indexed.get("REQ-001") or {}
    dep = indexed.get("REQ-DEP") or {}
    base_rules = list(base.get("business_rules") or [])
    base_acs = list(base.get("acceptance_criteria") or [])
    rule_visible = any("DEPENDENCY_BASE_RULE" in str(rule) for rule in base_rules)
    description = str(base.get("description") or "")
    mode = ("FULL" if len(description) >= 500 else
            "COMPACT" if description else "INDEX_ONLY")
    return {
        "support_payload_chars": len(json.dumps(all_payload, ensure_ascii=False)),
        "base_payload_mode": mode,
        "base_description_chars": len(description),
        "base_business_rules_count": len(base_rules),
        "base_acs_count": len(base_acs),
        "dependency_rule_visible": rule_visible,
        "dependent_target_payload": bool(dep.get("acceptance_criteria")),
        "base_rule_excerpt": " | ".join(str(rule) for rule in base_rules)[:300],
    }


def one_long_requirement() -> dict:
    long_description = " ".join(
        f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志，"
        f"同时通知客户和合规人员，不得自动放行。"
        for i in range(400)
    )
    acs = [f"{i}. Given 条件 {i}，when 客户提交，then 系统必须记录状态 {i} 并返回结果。"
           for i in range(1, 61)]
    raw = [{"requirement_id": "REQ-LONG", "title": "超长综合银行规则",
            "description": long_description, "acceptance_criteria": acs,
            "business_rules": [long_description[:500]]}]
    plan = plan_requirements({"requirements": raw})
    context = context_breakdown(plan)
    batch = batch_plan(raw)
    return {
        "description_chars": len(long_description),
        "acs": len(acs),
        "candidates": len(plan["requirements"][0]["scenario_candidates"]),
        "context": context,
        "batch": batch,
        "budget": budget_for_batch(plan, ["REQ-LONG"], 35900),
    }


class CaptureClient:
    timeout = 300

    def __init__(self):
        self.prompts = []
        self.calls = 0

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompts.append(str(prompt))
        return {}


def bank_context_per_batch(plan: dict, target_ids) -> dict:
    """Real wrapper call with explicit batch metadata in the synthetic prompt."""
    inner = CaptureClient()
    wrapper = BankV1GeneratorClient(inner, plan, run_dir=None)
    prompt_a = ('TARGET_REQUIREMENT_IDS=' + json.dumps(target_ids)
                + '\nBASE_PROMPT_FOR_BATCH_A')
    other_ids = [rid for rid in
                 (req.get("requirement_id") for req in plan.get("requirements") or [])
                 if rid not in set(target_ids)][:len(target_ids) or 1]
    prompt_b = ('TARGET_REQUIREMENT_IDS=' + json.dumps(other_ids)
                + '\nBASE_PROMPT_FOR_BATCH_B')
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        wrapper.generate_structured(prompt_a, {})
        wrapper.generate_structured(prompt_b, {})
    suffix_a = inner.prompts[0][len(prompt_a):]
    suffix_b = inner.prompts[1][len(prompt_b):]
    return {
        "same_context_for_different_batches": suffix_a == suffix_b,
        "target_ids": target_ids,
        "context_chars": len(suffix_a),
        "total_prompt_chars": len(inner.prompts[0]),
        "base_prompt_preserved": inner.prompts[0].startswith(prompt_a),
        "context_mentions_only_target": all(
            rid in suffix_a for rid in target_ids),
        "context_mentions_non_target": any(
            rid in suffix_a for rid in other_ids),
    }


def budget_for_batch(plan: dict, target_ids: list[str], base_chars: int) -> dict:
    """Invoke the real wrapper with a fake model; no API leaves this process."""
    from bank_uat.integration import BankV1RequiresSplit, BankV1BatchShouldSplit
    head = 'TARGET_REQUIREMENT_IDS=' + json.dumps(target_ids) + '\n'
    prompt = head + ('x' * max(0, int(base_chars) - len(head)))
    inner = CaptureClient()
    wrapper = BankV1GeneratorClient(inner, plan)
    error = ''
    should_split = False
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            wrapper.generate_structured(prompt, {})
    except BankV1RequiresSplit as exc:
        error = exc.reason
    except BankV1BatchShouldSplit as exc:
        error = exc.reason
        should_split = True
    stats = dict(getattr(wrapper, 'last_context_stats', {}) or {})
    return {
        'base_prompt_chars': len(prompt),
        'bank_context_chars': stats.get('chars', 0),
        'final_input_chars': stats.get('final_input_chars', len(prompt)),
        'estimated_output_chars': stats.get('estimated_output_chars', 0),
        'final_total_chars': stats.get('final_total_chars', 0),
        'selected': stats.get('selected', 0),
        'dropped': stats.get('dropped', 0),
        'out_of_scope': stats.get('out_of_scope', 0),
        'budget_status': stats.get('budget_status', ''),
        'requires_split': bool(error),
        'batch_should_split': should_split,
        'split_reason': error,
        'dropped_ids': stats.get('dropped_ids', []),
        'selected_ids': stats.get('selected_ids', []),
        'api_called': inner.calls,
    }


class RecordingBankClient(BankV1GeneratorClient):
    def __init__(self, client, plan):
        super().__init__(client, plan)
        self.stats = []

    def generate_structured(self, prompt, schema):
        try:
            return super().generate_structured(prompt, schema)
        finally:
            if getattr(self, 'last_context_stats', None):
                self.stats.append(dict(self.last_context_stats))


class BudgetedOfflineGenerator(AITestCaseGenerator):
    def __init__(self, inner, plan):
        super().__init__(inner)
        self.bank = RecordingBankClient(inner, plan)

    def generate(self, requirements, review_feedback=None,
                 document_requirements=None):
        metrics = self.estimate_batch_workload(
            requirements, document_requirements=document_requirements)
        target_ids = [req.requirement_id for req in requirements]
        head = 'TARGET_REQUIREMENT_IDS=' + json.dumps(target_ids) + '\n'
        base_chars = int(metrics.get('prompt_chars') or 0)
        prompt = head + ('x' * max(0, base_chars - len(head)))
        # This is the real pre-request budget gate. It may raise
        # BankV1BatchShouldSplit or BankV1RequiresSplit; the LangGraph node
        # catches it and exercises its existing recursive split.
        self.bank.generate_structured(prompt, {})
        return [{
            'requirement_id': req.requirement_id,
            'scenario': 'Offline happy path: ' + req.title,
            'preconditions': ['offline'],
            'test_data': {'amount': '100'},
            'test_steps': ['submit'],
            'expected_result': 'accepted',
            'test_type': 'Positive',
            'priority': 'P1',
            'ac_ref': '原文第1条',
            'ac_reason': 'offline coverage sentinel',
        } for req in requirements]


def budget_split_plan(raw: list[dict]) -> dict:
    plan = plan_requirements({'requirements': raw})
    inner = CaptureClient()
    gen = BudgetedOfflineGenerator(inner, plan)
    graph = build_uat_workflow(
        gen, DummyReviewer(), run_id="", formal_run=False)
    sink = io.StringIO()
    with contextlib.redirect_stdout(sink):
        out = graph.nodes["batch_generate_test_cases"].invoke(
            {'requirements': to_objects(raw), 'run_id': ''})
    records = list(out.get("generation_batches") or [])
    leaves = [item for item in records if item.get("status") == "SUCCESS"]
    split_attempts = [item for item in records if item.get("status") == "SPLIT"]
    leaf_ids = [rid for item in leaves for rid in (item.get("requirement_ids") or [])]
    expected = [item["requirement_id"] for item in raw]
    case_ids = [case.requirement_id for case in out.get("initial_test_cases") or []]
    plan_by_id = {candidate.get("scenario_id"): candidate
                  for req in plan["requirements"]
                  for candidate in req.get("scenario_candidates") or []}
    delivered_stats = [item for item in gen.bank.stats
                       if item.get("budget_status") != "BATCH_SHOULD_SPLIT"]
    for item in delivered_stats:
        item["selected_supported"] = sum(
            1 for selected in (item.get("selected_ids") or [])
            if str(selected.get("status") or "").upper() == "SUPPORTED")
    selected_ids = [
        selected.get("scenario_id")
        for item in delivered_stats
        for selected in (item.get("selected_ids") or [])
    ]
    covered = set(selected_ids)
    supported_uncovered = [
        scenario_id for scenario_id, candidate in plan_by_id.items()
        if candidate.get("status") == "SUPPORTED" and scenario_id not in covered
    ]
    return {
        "requirements": len(expected),
        "before_batches": len((out.get("generation_plan") or {}).get("initial_batches") or []),
        "after_batches": len(leaves),
        "split_attempts": len(split_attempts),
        "leaf_requirement_ids": leaf_ids,
        "missing_from_leaves": sorted(set(expected) - set(leaf_ids)),
        "duplicated_in_leaves": sorted(
            rid for rid, count in Counter(leaf_ids).items() if count > 1),
        "missing_cases": sorted(set(expected) - set(case_ids)),
        "fake_api_calls": inner.calls,
        "recording_calls": len(gen.bank.stats),
        "selected_unique": len(covered),
        "supported_uncovered": sorted(supported_uncovered),
        "supported_uncovered_count": len(supported_uncovered),
        "per_batch": delivered_stats,
        "leaves": leaves,
    }
def main() -> None:
    result = {"planner": {}, "long": None, "dependency": None, "batch": {}}
    for count in (2, 10, 30, 100):
        raw = make_requirements(count)
        tmp = ROOT / ".audit_tmp_run"
        (tmp / "bank_v1").mkdir(parents=True, exist_ok=True)
        with contextlib.redirect_stdout(io.StringIO()):
            plan = prepare_bank_v1({"requirements": raw}, run_dir=tmp)
        saved = json.loads((tmp / "bank_v1" / "scenario_plan.json")
                           .read_text(encoding="utf-8"))
        saved_ids = [item["requirement_id"] for item in saved.get("requirements") or []]
        source_acs = sum(len(item["acceptance_criteria"]) for item in raw)
        result["planner"][count] = {
            "requirements": len(plan["requirements"]),
            "saved_requirements": len(saved_ids),
            "all_ids_saved": saved_ids == [item["requirement_id"] for item in raw],
            "source_acs": source_acs,
            "total_candidates": sum(len(item.get("scenario_candidates") or [])
                                    for item in plan["requirements"]),
            "supported": plan["stats"]["supported_scenarios"],
            "pending": plan["stats"]["pending_scenarios"],
            "context": context_breakdown(plan),
        }
        batch_info = batch_plan(raw)
        before_per_batch = []
        for index, target_ids in enumerate(batch_info["batch_requirement_ids"]):
            selector = context_breakdown(plan, target_ids=target_ids)
            workload = (batch_info.get("batch_prompt_workloads") or [{}])[index]
            base_chars = int(workload.get("prompt_chars") or 0)
            before_per_batch.append({
                "target_ids": target_ids,
                "selected": selector["selected"],
                "dropped": selector["dropped"],
                "out_of_scope": selector["out_of_scope"],
                "base_prompt_chars": base_chars,
                "bank_context_chars": selector["chars"],
                "final_input_chars": base_chars + selector["chars"],
                "estimated_output_chars": int(
                    workload.get("estimated_output_chars") or 0),
                "final_total_chars": (base_chars + selector["chars"]
                                      + int(workload.get("estimated_output_chars") or 0)),
                "budget_status": "BEFORE_BUDGET_GATE",
            })
        split_info = budget_split_plan(raw)
        batch_info["before_batches"] = batch_info["batches"]
        batch_info["before_per_batch"] = before_per_batch
        batch_info["after"] = split_info
        batch_info["per_batch"] = split_info["per_batch"]
        batch_info["selected_unique"] = split_info["selected_unique"]
        batch_info["supported_uncovered"] = split_info["supported_uncovered"]
        batch_info["supported_uncovered_count"] = split_info[
            "supported_uncovered_count"]
        batch_info["duplicate_selected"] = []
        batch_info["missing_from_any_batch"] = split_info["missing_from_leaves"]
        batch_info["duplicated_in_batches"] = split_info["duplicated_in_leaves"]
        batch_info["missing_cases"] = split_info["missing_cases"]
        batch_info["after_batches"] = split_info["after_batches"]
        batch_info["split_attempts"] = split_info["split_attempts"]
        batch_info["fake_api_calls"] = split_info["fake_api_calls"]
        result["batch"][count] = batch_info
        result["planner"][count]["bank_context"] = bank_context_per_batch(
            plan, batch_info["batch_requirement_ids"][0])

    result["long"] = one_long_requirement()
    raw_dep = make_dependency_requirements(100)
    result["dependency"] = dependency_support(raw_dep)
    # The dependency requirement is last; measure whether the base rule is
    # visible to that target's cross-document support payload.
    dep_plan = plan_requirements({"requirements": raw_dep})
    dep_context = context_breakdown(dep_plan)
    result["dependency"]["context"] = {
        "requirements": dep_context["requirements"],
        "selected": dep_context["selected"],
        "dropped": dep_context["dropped"],
        "over_budget": dep_context["over_budget"],
        "base_requirement_candidates": {
            rid: dep_context["by_requirement"].get(rid)
            for rid in ("REQ-001", "REQ-DEP")
        },
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
