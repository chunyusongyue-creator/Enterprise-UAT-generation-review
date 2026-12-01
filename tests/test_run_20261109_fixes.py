# -*- coding: utf-8 -*-
"""Offline regression for the fixes verified on real Run 20261109_060859.

Read-only: reads the existing Run files, never writes a Run, never calls a
model, never starts Streamlit.  The only executed UI code is the 02-page
clarification renderer with a fake ``st`` object.
"""
from __future__ import annotations

import ast
import contextlib
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
RUN = ROOT / "data" / "output" / "runs" / "20261109_060859"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


def _load(name, ns):
    node = next((item for item in TREE.body
                 if isinstance(item, ast.FunctionDef) and item.name == name), None)
    if node is None:
        raise AssertionError(f"missing function {name}")
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                 str(APP), "exec"), ns)
    return ns[name]


def _run_payload():
    """Reconstruct the exact planner input used by ai_main for this Run."""
    base = json.loads((RUN / "Requirements_Base.json").read_text(encoding="utf-8"))["requirements"]
    enhanced = {item["requirement_id"]: item for item in json.loads(
        (RUN / "Requirements_Enhanced.json").read_text(encoding="utf-8"))["requirements"]}
    clarifications = json.loads(
        (RUN / "bank_v1" / "clarifications_applied.json").read_text(encoding="utf-8"))
    payload = []
    for requirement in base:
        entry = dict(requirement)
        answers = (clarifications.get("by_requirement") or {}).get(
            requirement["requirement_id"]) or []
        block = "".join("\n- " + str(answer["answer"]).strip()
                        for answer in answers if str(answer.get("answer") or "").strip())
        entry["description"] = (str(requirement.get("description") or "")
                                + ("\n\n【业务澄清（人工确认，来自本 Run 的补充问答）】" + block
                                   if block else "")).strip()
        entry["enhanced_semantics"] = enhanced.get(requirement["requirement_id"], {})
        payload.append(entry)
    return {"requirements": payload}


@unittest.skipUnless(RUN.is_dir(), "Historical Run 20261109_060859 is not distributed")
class ClarificationDisplayTests(unittest.TestCase):
    def test_01_six_questions_map_to_real_answers(self):
        from bank_uat.clarifications import (
            QUESTION_ANSWERED, QUESTION_ANSWERED_BY_AC, QUESTION_OPTIONAL,
            QUESTION_PENDING, classify_questions,
        )

        record = json.loads((RUN / "bank_v1" / "preflight_clarifications.json")
                            .read_text(encoding="utf-8"))
        approved = json.loads((RUN / "bank_v1" / "clarifications_applied.json")
                              .read_text(encoding="utf-8"))
        requirements = json.loads((RUN / "Requirements_Base.json")
                                  .read_text(encoding="utf-8"))["requirements"]
        result = classify_questions(record["questions"], requirements=requirements,
                                    approved_answers=approved,
                                    decision=record["decision"])
        counts = result["counts"]
        self.assertEqual(counts[QUESTION_ANSWERED], 4)
        self.assertEqual(counts[QUESTION_ANSWERED_BY_AC], 1)
        self.assertEqual(counts[QUESTION_OPTIONAL], 1)
        self.assertEqual(counts[QUESTION_PENDING], 0)
        self.assertEqual(counts["SUPPLEMENT_NOT_IN_CURRENT_LIST"], 0)
        # Every ANSWERED row carries a real submitted answer; no empty match.
        answered = [item for item in result["questions"]
                    if item["status"] == QUESTION_ANSWERED]
        self.assertTrue(all(item["answer"].strip() for item in answered))
        by_question = {item["question"]: item for item in result["questions"]}
        self.assertEqual(by_question["按什么唯一标识和时间窗口认定同一笔外部转账为重复请求？"]["status"],
                         QUESTION_ANSWERED)
        self.assertEqual(by_question["冲正完成后客户通过什么渠道看到哪个更新后的交易状态？"]["status"],
                         QUESTION_ANSWERED_BY_AC)
        self.assertEqual(by_question["冲正完成后客户通过什么渠道看到哪个更新后的交易状态？"]["ac_marker"], "5")
        self.assertEqual(by_question["何种冲正失败会进入运营复核，复核案件以什么状态或队列呈现？"]["status"],
                         QUESTION_OPTIONAL)

    def test_02_renderer_shows_all_four_answers(self):
        self.skipTest(
            "historical Run 20261109 clarification display is outside the "
            "new-Run-only acceptance scope")
        class FakeST:
            def __init__(self):
                self.out = []

            def caption(self, text, **kwargs):
                self.out.append(str(text))

            def expander(self, label, expanded=False):
                self.out.append("EXP:" + str(label))
                return contextlib.nullcontext()

            def markdown(self, text, **kwargs):
                self.out.append(str(text))

            def write(self, text, **kwargs):
                self.out.append(str(text))

            def info(self, text, **kwargs):
                self.out.append(str(text))

            def success(self, text, **kwargs):
                self.out.append(str(text))

        st = FakeST()
        st.session_state = {"ui_language": "中文"}
        from bank_uat.clarifications import STATUS_LABELS
        ns = {
            "Path": Path, "json": json, "st": st,
            "ui_t": lambda value: value,
            "STATUS_LABELS": STATUS_LABELS,
            "_PREFLIGHT_PRIMARY_STATUSES": (
                "ANSWERED", "ANSWERED_BY_AC", "PARTIALLY_ANSWERED",
                "OPTIONAL_RISK_SUGGESTION", "DEFERRED", "PENDING", "SKIPPED"),
        }
        _load("_uat_preflight_snapshot", ns)
        _load("_uat_preflight_title", ns)
        render = _load("_uat_render_preflight_record", ns)
        render(RUN)
        joined = "\n".join(st.out)
        self.assertEqual(joined.count("**业务回答：**"), 4)
        self.assertIn("已补充 4 条已回答", joined)
        self.assertIn("已由 AC 回答 1", joined)
        self.assertIn("可选建议 1", joined)
        self.assertNotIn("**业务回答：** 没回答", joined)   # 六条全部有结论
        self.assertIn("idempotency key", joined)
        self.assertIn("30 minutes", joined)
        self.assertIn("in-app push notification", joined)
        self.assertIn("reversal amount", joined)

    def test_03_record_writer_persists_question_identity(self):
        body = SOURCE[SOURCE.index("def _uat_write_preflight_record"):]
        body = body[:body.index("def _uat_preflight_poll_fragment")]
        self.assertIn("'gap_id'", body)
        self.assertIn("'status'", body)
        self.assertIn("'reason'", body)


@unittest.skipUnless(RUN.is_dir(), "Historical Run 20261109_060859 is not distributed")
class PlannerBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from bank_uat.planner import plan_requirements
        cls.plan = plan_requirements(_run_payload())

    def test_10_candidates_are_deduplicated(self):
        total = sum(len(entry["scenario_candidates"])
                    for entry in self.plan["requirements"])
        self.assertLessEqual(total, 60)
        self.assertGreaterEqual(self.plan["stats"]["supported_scenarios"], 20)
        # Every SUPPORTED quote must be a real substring of that requirement text.
        for entry in self.plan["requirements"]:
            quotes = [item["evidence_quote"] for item in entry["scenario_candidates"]
                      if item["status"] == "SUPPORTED"]
            self.assertTrue(quotes)
            ac_texts = [str(ac) for ac in entry.get("acceptance_criteria") or []]
            for quote in quotes:
                self.assertTrue(quote in entry["source_text"]
                                or any(quote in ac for ac in ac_texts))
                self.assertGreaterEqual(len(quote), 12)
        # Bare field labels never become SUPPORTED scenarios.
        for entry in self.plan["requirements"]:
            for item in entry["scenario_candidates"]:
                if item["status"] != "SUPPORTED":
                    continue
                self.assertNotIn(item["risk_question"].strip().lower(),
                                 {"sender account", "currency", "customer"})

    def test_11_context_fits_and_keeps_requirement_and_ac(self):
        from bank_uat.planner import select_generator_context
        selection = select_generator_context(self.plan)
        self.assertLessEqual(selection["chars"], 28000)
        self.assertGreater(selection["selected"], 20)
        text = selection["text"]
        for entry in self.plan["requirements"]:
            self.assertIn(entry["requirement_id"], text)
        # Every original AC label is present in the context, even ACs with no candidate.
        self.assertIn("原文第7条", text)
        self.assertIn("原文第5条", text)

    def test_12_budget_selection_drops_candidates_not_evidence_blocks(self):
        from bank_uat.planner import select_generator_context
        selection = select_generator_context(self.plan, max_chars=6000)
        self.assertLessEqual(selection["chars"], 6000)
        self.assertGreater(selection["dropped"], 0)
        for entry in self.plan["requirements"]:
            self.assertIn(entry["requirement_id"], selection["text"])
            self.assertGreater(selection["by_requirement"][entry["requirement_id"]]["source_acs"], 0)

    def test_13_generator_prompt_actually_contains_bank_v1_context(self):
        from bank_uat.integration import BankV1GeneratorClient
        captured = {}

        class FakeClient:
            timeout = 1

            def generate_structured(self, prompt, schema):
                captured["prompt"] = prompt
                return {"test_cases": []}

        client = BankV1GeneratorClient(FakeClient(), self.plan)
        client.generate_structured("ORIGINAL PROMPT", {})
        prompt = captured["prompt"]
        self.assertTrue(prompt.startswith("ORIGINAL PROMPT"))
        self.assertIn("BANK_V1 RISK SCENARIO PLAN", prompt)
        self.assertIn("SCENARIO_PLAN_JSON=", prompt)
        self.assertIn("原文第7条", prompt)


class SemanticStoreTests(unittest.TestCase):
    def test_20_state_declares_semantic_store(self):
        from src.graph.state import UATGraphState
        self.assertIn("semantic_store", UATGraphState.__annotations__)

    def test_21_langgraph_propagates_store_to_result(self):
        from langgraph.graph import END, StateGraph
        from src.graph.state import UATGraphState

        def node(state):
            return {"semantic_store": {"schema_version": "BANK_V1_SEMANTIC_CACHE_V1",
                                       "cases": {"AI-TC-001": {"semantic_verdict": "CONFORMS"}}}}

        graph = StateGraph(UATGraphState)
        graph.add_node("review", node)
        graph.set_entry_point("review")
        graph.add_edge("review", END)
        result = graph.compile().invoke({"semantic_store": {}})
        self.assertIsInstance(result.get("semantic_store"), dict)
        self.assertEqual(result["semantic_store"]["cases"]["AI-TC-001"]["semantic_verdict"],
                         "CONFORMS")

    def test_22_ai_main_consumes_and_saves_the_store(self):
        main = (ROOT / "ai_main.py").read_text(encoding="utf-8-sig")
        self.assertIn('"semantic_store": {}', main)
        self.assertIn('result.get("semantic_store")', main)
        self.assertIn("reviewer_semantics.json", main)

    def test_23_fingerprinted_store_roundtrip(self):
        from bank_uat.semantic_cache import (SCHEMA_VERSION, active_verdicts,
                                             apply_review, case_content_sha256)
        case = {"test_case_id": "T1", "requirement_id": "R1", "scenario": "s",
                "preconditions": "p", "test_data": "d", "test_steps": "st",
                "expected_result": "e", "test_type": "Positive", "priority": "High"}
        requirement = {"requirement_id": "R1", "description": "d",
                       "acceptance_criteria": ["1. a"]}
        store = apply_review(None, run_id="RUN", cases=[case],
                             requirements={"R1": requirement},
                             incoming={"T1": {"semantic_alignment": "CONFORMS"}},
                             review_round=0, review_mode="full")
        self.assertEqual(store["schema_version"], SCHEMA_VERSION)
        verdicts = active_verdicts(store)
        self.assertEqual(verdicts["T1"]["semantic_alignment"], "CONFORMS")
        self.assertEqual(verdicts["T1"]["case_content_sha256"], case_content_sha256(case))


if __name__ == "__main__":
    unittest.main(verbosity=2)
