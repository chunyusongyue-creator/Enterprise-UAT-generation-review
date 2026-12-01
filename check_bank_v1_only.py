# -*- coding: utf-8 -*-
"""BANK_V1 专项离线检查。运行：python check_bank_v1_only.py

只检查独立的 BANK_V1 五个模块，绝不收集 tests/ 下的旧测试。
不请求网络、不调用真实 DeepSeek、不修改 app.py/Run/Excel/聊天历史。
这是工程冒烟测试，不是银行专家质量评估或真实 API 联调。
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
if not (ROOT / "bank_uat" / "__init__.py").is_file():
    print("未发现 bank_uat：请把 check_bank_v1_only.py 放在项目根目录，与 bank_uat 文件夹并列。")
    sys.exit(2)

from bank_uat.knowledge import load_knowledge, compare_mock_facts, extract_explicit_thresholds
from bank_uat.planner import plan_requirements, render_generator_context
from bank_uat.validation import validate_cases
from bank_uat.react import BoundedBankReAct
from bank_uat.benchmark import compare_groups
from bank_uat.integration import prepare_bank_v1, BankV1GeneratorClient

REQ = {"requirements": [
    {"requirement_id": "REQ-001", "description":
     "客户发起人民币转账。最低转账金额为人民币50元。低于50元时系统必须拒绝提交。"},
    {"requirement_id": "REQ-002", "description":
     "客户重复提交相同交易时，系统必须根据请求流水号进行幂等处理，不得重复扣款。"},
]}
VALID = {"test_cases": [
    {"test_case_id": "T1", "requirement_id": "REQ-001", "risk_id": "TRANSFER_MIN",
     "test_data": "转账金额: 30", "expected_result": "系统拒绝提交",
     "evidence_quote": "低于50元时系统必须拒绝提交"},
    {"test_case_id": "T2", "requirement_id": "REQ-002", "risk_id": "TRANSFER_DUPLICATE",
     "test_data": "请求流水号: A1", "expected_result": "不得重复扣款",
     "evidence_quote": "不得重复扣款"},
]}
INVALID = {"test_cases": [
    {"test_case_id": "T_BAD", "requirement_id": "REQ-001", "risk_id": "TRANSFER_MIN",
     "test_data": "转账金额: 30", "expected_result": "转账成功",
     "evidence_quote": "最低转账金额为人民币50元"},
]}
GOLD = {"requirements": REQ["requirements"], "gold_scenarios": [
    {"requirement_id": "REQ-001", "risk_id": "TRANSFER_MIN", "critical": True},
    {"requirement_id": "REQ-002", "risk_id": "TRANSFER_DUPLICATE", "critical": True},
]}


class TestOnlyBankV1(unittest.TestCase):
    def test_01_knowledge_is_simulated_not_official(self):
        knowledge = load_knowledge()
        self.assertIs(knowledge.get("synthetic"), True)
        self.assertIs(knowledge.get("not_official_boc_policy"), True)
        self.assertEqual(knowledge.get("authority"), "RISK_HINT_ONLY")

    def test_02_requirement_overrides_mock_minimum(self):
        text = REQ["requirements"][0]["description"]
        self.assertEqual(extract_explicit_thresholds(text)["min_transfer_amount"]["value"], "50")
        conflicts = compare_mock_facts("REQ-001", text)
        self.assertTrue(any(c["resolution"] == "REQUIREMENT_WINS"
                            and c["requirement_value"] == "50"
                            and c["synthetic_knowledge_value"] == "1000"
                            for c in conflicts))

    def test_03_no_requirement_limit_means_no_simulated_limit(self):
        text = "客户可以提交人民币转账，具体金额下限由业务部门另行确认。"
        self.assertNotIn("min_transfer_amount", extract_explicit_thresholds(text))
        self.assertEqual(compare_mock_facts("REQ-003", text), [])

    def test_04_planner_respects_evidence_and_marks_gaps(self):
        plan = plan_requirements(REQ)
        self.assertEqual(plan["stats"]["requirements"], 2)
        self.assertGreaterEqual(plan["stats"]["mock_conflicts"], 1)
        context = render_generator_context(plan)
        self.assertIn('"value":"50"', context)
        self.assertNotIn('"value":"1000"', context)
        all_scenarios = [s for req in plan["requirements"] for s in req["scenario_candidates"]]
        self.assertGreater(len(all_scenarios), 0)
        for req in plan["requirements"]:
            for candidate in req["scenario_candidates"]:
                if candidate["status"] == "SUPPORTED":
                    self.assertIn(candidate["evidence_quote"], req["source_text"])
                else:
                    self.assertEqual(candidate["expected_result_basis"], "")

    def test_05_validator_rejects_wrong_bank_outcome(self):
        result = validate_cases(REQ, INVALID)
        self.assertEqual(result["counts"]["FAIL"], 1)
        self.assertTrue(any(v["code"] == "BELOW_EXPLICIT_MIN_MARKED_SUCCESS"
                            for v in result["case_results"][0]["violations"]))
        self.assertEqual(validate_cases(REQ, VALID)["counts"]["FAIL"], 0)
        # 这个 PASS 只代表已实现的静态校验通过，不等于中国银行业务认可。

    def test_06_react_readonly_and_max_thinking_offline_mock(self):
        agent = BoundedBankReAct(REQ)
        self.assertEqual(agent.execute_tool("check_explicit_amount_limits", {
            "requirement_id": "REQ-001"})["limits"]["min_transfer_amount"]["value"], "50")
        self.assertEqual(agent.execute_tool("delete_files", {
            "requirement_id": "REQ-001"})["error"], "TOOL_NOT_ALLOWED")
        self.assertEqual(agent.execute_tool("read_requirement", {
            "requirement_id": "REQ-001", "shell": "cmd"})["error"], "INVALID_TOOL_ARGUMENTS")
        with self.assertRaises(ValueError):
            BoundedBankReAct(REQ, max_tool_rounds=4)

        requests = []
        def fake_response(i):
            if i == 0:
                fn = types.SimpleNamespace(name="check_explicit_amount_limits",
                                           arguments='{"requirement_id":"REQ-001"}')
                call = types.SimpleNamespace(id="call-1", function=fn)
                message = types.SimpleNamespace(content=None, tool_calls=[call],
                                                reasoning_content="private-thinking")
                reason = "tool_calls"
            else:
                message = types.SimpleNamespace(content="已核对需求中的最低金额。", tool_calls=[],
                                                reasoning_content="private-thinking-second")
                reason = "stop"
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(message=message, finish_reason=reason)],
                usage=types.SimpleNamespace(prompt_tokens=4, completion_tokens=8))
        class Completions:
            def create(self, **kwargs):
                requests.append(copy.deepcopy(kwargs))
                return fake_response(len(requests) - 1)
        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.chat = types.SimpleNamespace(completions=Completions())
            def close(self):
                pass
        fake_openai = types.ModuleType("openai")
        fake_openai.OpenAI = FakeOpenAI
        fake_src = types.ModuleType("src")
        fake_src.__path__ = []
        fake_llm = types.ModuleType("src.llm")
        fake_llm.__path__ = []
        fake_registry = types.ModuleType("src.llm.model_registry")
        fake_registry.get_api_model_config = lambda model: types.SimpleNamespace(
            provider="deepseek", api_model="deepseek-flash", base_url="https://example.invalid")
        fake_registry.get_api_key = lambda model: "offline-fake-key"
        with patch.dict(sys.modules, {"openai": fake_openai, "src": fake_src,
                                     "src.llm": fake_llm, "src.llm.model_registry": fake_registry}):
            result = agent.run()
        self.assertEqual(len(result["tool_trace"]), 1)
        self.assertEqual(requests[0]["reasoning_effort"], "max")
        self.assertEqual(requests[1]["messages"][-1]["tool_call_id"], "call-1")
        self.assertEqual(requests[1]["messages"][-2]["reasoning_content"], "private-thinking")
        self.assertNotIn("private-thinking", json.dumps(result, ensure_ascii=False))

    def test_07_benchmark_compares_groups_no_model_call(self):
        report = compare_groups(GOLD, {"BASELINE": INVALID, "BANK_V1": VALID})
        self.assertLess(report["groups"]["BASELINE"]["risk_id_recall"],
                        report["groups"]["BANK_V1"]["risk_id_recall"])
        self.assertEqual(report["groups"]["BANK_V1"]["risk_id_recall"], 1.0)
        self.assertIn("fairness_note", report)

    def test_08_integration_keeps_generator_schema_and_output(self):
        class FakeGenerator:
            def __init__(self):
                self.timeout = 42
                self.last_schema = None
                self.last_prompt = None
            def generate_structured(self, prompt, schema):
                self.last_prompt = prompt
                self.last_schema = schema
                return copy.deepcopy(VALID)
        with tempfile.TemporaryDirectory(prefix="bank_v1_check_") as temporary:
            plan = prepare_bank_v1(REQ, run_dir=temporary)
            fake = FakeGenerator()
            wrapper = BankV1GeneratorClient(fake, plan, run_dir=temporary)
            original_schema = {"type": "object", "properties": {"test_cases": {"type": "array"}}}
            result = wrapper.generate_structured("原始 Generator 需求", original_schema)
            self.assertEqual(result, VALID)
            self.assertIs(fake.last_schema, original_schema)
            self.assertIn("原始 Generator 需求", fake.last_prompt)
            self.assertTrue((Path(temporary) / "bank_v1" / "latest_generator_check.json").is_file())


if __name__ == "__main__":
    print("BANK_V1 独立专项检查：不扫描 tests/，不使用真实 API，不改任何 Run/历史文件。")
    unittest.main(verbosity=2)
