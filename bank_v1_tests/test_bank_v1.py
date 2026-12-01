from __future__ import annotations
import json
import copy
from pathlib import Path
import tempfile
import unittest
import sys
import types
from unittest.mock import patch
from bank_uat.knowledge import load_knowledge, compare_mock_facts, extract_explicit_thresholds
from bank_uat.planner import normalize_requirements, plan_requirements, render_generator_context
from bank_uat.validation import validate_cases
from bank_uat.react import BoundedBankReAct
from bank_uat.benchmark import compare_groups
from bank_uat.integration import prepare_bank_v1, BankV1GeneratorClient, BankV1ReviewerClient

ROOT = Path(__file__).resolve().parents[1]
REQ = json.loads((ROOT / "examples" / "requirements_demo.json").read_text(encoding="utf-8"))
GOOD = json.loads((ROOT / "examples" / "cases_good.json").read_text(encoding="utf-8"))
BAD = json.loads((ROOT / "examples" / "cases_bad.json").read_text(encoding="utf-8"))
GOLD = json.loads((ROOT / "examples" / "gold_benchmark.json").read_text(encoding="utf-8"))


class FakeClient:
    def __init__(self):
        self.timeout = 60
        self.last_prompt = None
    def generate_structured(self, prompt, schema):
        self.last_prompt = prompt
        return GOOD


class BankV1Test(unittest.TestCase):
    def test_synthetic_label_required(self):
        k = load_knowledge()
        self.assertTrue(k["synthetic"])
        self.assertTrue(k["not_official_boc_policy"])

    def test_requirement_wins_over_mock_1000(self):
        text = "最低转账金额为人民币50元。"
        parsed = extract_explicit_thresholds(text)
        self.assertEqual(parsed["min_transfer_amount"]["value"], "50")
        conflicts = compare_mock_facts("REQ-001", text)
        self.assertEqual(conflicts[0]["synthetic_knowledge_value"], "1000")
        self.assertEqual(conflicts[0]["requirement_value"], "50")
        self.assertEqual(conflicts[0]["resolution"], "REQUIREMENT_WINS")

    def test_scenario_plan_no_mock_limits(self):
        plan = plan_requirements(REQ)
        self.assertEqual(plan["stats"]["mock_conflicts"], 1)
        context = render_generator_context(plan)
        self.assertIn('"value":"50"', context)
        self.assertNotIn('"value":"1000"', context)
        self.assertIn("NEEDS_CONFIRMATION", context)
        for entry in plan["requirements"]:
            for s in entry["scenario_candidates"]:
                if s["status"] == "SUPPORTED":
                    self.assertTrue(s["evidence_quote"] in entry["source_text"])
                else:
                    self.assertEqual(s["expected_result_basis"], "")

    def test_failing_case_checked_against_50_not_1000(self):
        result = validate_cases(REQ, BAD)
        self.assertEqual(result["counts"]["FAIL"], 1)
        self.assertEqual(result["case_results"][0]["violations"][0]["code"],
                         "BELOW_EXPLICIT_MIN_MARKED_SUCCESS")
        result2 = validate_cases(REQ, GOOD)
        self.assertEqual(result2["counts"]["FAIL"], 0)

    def test_wrong_quote_rejected(self):
        single = {"test_cases": [{"requirement_id":"REQ-001", "test_data":"转账金额: 50",
                                  "expected_result":"符合金额门槛", "evidence_quote":"无中生有的规则"}]}
        result = validate_cases(REQ, single)
        self.assertEqual(result["counts"]["FAIL"], 1)

    def test_react_tool_is_readonly_and_uses_original(self):
        agent = BoundedBankReAct(REQ)
        obs = agent.execute_tool("check_explicit_amount_limits", {"requirement_id":"REQ-001"})
        self.assertEqual(obs["limits"]["min_transfer_amount"]["value"], "50")
        self.assertEqual(agent.execute_tool("erase_files", {"requirement_id":"REQ-001"})["error"], "TOOL_NOT_ALLOWED")
        self.assertEqual(agent.execute_tool("read_requirement", {"requirement_id":"REQ-001", "shell":"rm"})["error"], "INVALID_TOOL_ARGUMENTS")
        with self.assertRaises(ValueError):
            BoundedBankReAct(REQ, max_tool_rounds=50)

    def test_benchmark_deterministic(self):
        result = compare_groups(GOLD, {"A": BAD, "C": GOOD})
        self.assertEqual(result["groups"]["C"]["risk_id_recall"], 1.0)
        self.assertEqual(result["groups"]["A"]["risk_id_recall"], 0.5)

    def test_client_wrapper_keeps_original_schema_and_timeout(self):
        client = FakeClient()
        with tempfile.TemporaryDirectory() as tmp:
            plan = prepare_bank_v1(REQ, run_dir=tmp)
            bridge = BankV1GeneratorClient(client, plan, run_dir=tmp)
            bridge.timeout = 123
            original_schema = {"type":"object", "properties": {"test_cases":{"type":"array"}}}
            output = bridge.generate_structured("原始提示词", original_schema)
            self.assertEqual(output, GOOD)
            self.assertEqual(client.timeout, 123)
            self.assertIn("原始提示词", client.last_prompt)
            self.assertIn("SCENARIO_PLAN_JSON", client.last_prompt)
            self.assertTrue((Path(tmp) / "bank_v1" / "latest_generator_check.json").exists())

    def test_reviewer_wrapper_preserves_schema(self):
        base = FakeClient()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bank_v1"
            path.mkdir(parents=True)
            (path / "latest_generator_check.json").write_text(
                json.dumps({"counts": {"FAIL": 1}, "case_results": []}), encoding="utf-8")
            wrapper = BankV1ReviewerClient(base, tmp)
            wrapper.generate_structured("审核原文", {"type": "object"})
            self.assertIn("BANK_V1_DETERMINISTIC_VALIDATION", base.last_prompt)
            self.assertIn("审核原文", base.last_prompt)

    def test_react_thinking_tool_roundtrip_protocol(self):
        def fake_choice_with_tool():
            fn = types.SimpleNamespace(name="check_explicit_amount_limits",
                                       arguments='{"requirement_id":"REQ-001"}')
            tool = types.SimpleNamespace(id="tool-1", function=fn)
            msg = types.SimpleNamespace(content=None, reasoning_content="ephemeral reasoning",
                                        tool_calls=[tool])
            return types.SimpleNamespace(choices=[types.SimpleNamespace(
                message=msg, finish_reason="tool_calls")],
                usage=types.SimpleNamespace(prompt_tokens=12, completion_tokens=23))
        def fake_choice_done():
            msg = types.SimpleNamespace(content="确认50元来源于原始需求", reasoning_content="more private reasoning",
                                        tool_calls=[])
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg, finish_reason="stop")],
                usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=9))
        class ChatCompletions:
            def __init__(self):
                self.calls = []
            def create(self, **kwargs):
                self.calls.append(copy.deepcopy(kwargs))
                return [fake_choice_with_tool(), fake_choice_done()][len(self.calls)-1]
        completions = ChatCompletions()
        class FakeOpenAI:
            def __init__(self, **kwargs):
                self.chat = types.SimpleNamespace(completions=completions)
            def close(self):
                pass
        fake_openai = types.ModuleType("openai")
        fake_openai.OpenAI = FakeOpenAI
        src = types.ModuleType("src")
        llm = types.ModuleType("src.llm")
        registry = types.ModuleType("src.llm.model_registry")
        registry.get_api_model_config = lambda model: types.SimpleNamespace(
            provider="deepseek", api_model="deepseek-flash", base_url="https://example.invalid")
        registry.get_api_key = lambda model: "fake-offline-key"
        with patch.dict(sys.modules, {"openai": fake_openai, "src": src,
                                      "src.llm": llm, "src.llm.model_registry": registry}):
            report = BoundedBankReAct(REQ).run()
        self.assertEqual(len(report["tool_trace"]), 1)
        self.assertEqual(report["tool_trace"][0]["observation"]["limits"]["min_transfer_amount"]["value"], "50")
        second_messages = completions.calls[1]["messages"]
        self.assertEqual(second_messages[-2]["reasoning_content"], "ephemeral reasoning")
        self.assertEqual(second_messages[-1]["tool_call_id"], "tool-1")
        self.assertEqual(completions.calls[0]["reasoning_effort"], "max")
        self.assertNotIn("ephemeral reasoning", json.dumps(report))

    def test_duplicate_requirement_id_rejected(self):
        with self.assertRaises(ValueError):
            normalize_requirements([REQ["requirements"][0], REQ["requirements"][0]])


if __name__ == "__main__":
    unittest.main()
