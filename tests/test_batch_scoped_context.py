# -*- coding: utf-8 -*-
"""Offline tests: BANK_V1 context is scoped to the current Generator batch."""
from __future__ import annotations

import copy
import json
import unittest

from audit_batch_capacity import make_requirements
from bank_uat.integration import (
    BankV1GeneratorClient, BankV1RequiresSplit,
)
from bank_uat.planner import plan_requirements, select_generator_context


class BatchScopedContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan30 = plan_requirements({"requirements": make_requirements(30)})
        cls.plan100 = plan_requirements({"requirements": make_requirements(100)})
        cls.ids30 = [item["requirement_id"] for item in cls.plan30["requirements"]]
        cls.ids100 = [item["requirement_id"] for item in cls.plan100["requirements"]]

    def test_01_target_scope_includes_only_batch_requirements(self):
        batch = self.ids30[:10]
        selection = select_generator_context(
            self.plan30, target_requirement_ids=batch)
        self.assertLessEqual(selection["chars"], 28000)
        self.assertTrue(selection["target_requirement_ids"] == batch)
        self.assertEqual(selection["selected"], 54)
        self.assertEqual(selection["dropped"], 0)
        self.assertEqual(selection["out_of_scope"], 108)
        self.assertFalse(selection["too_large"])
        payload = json.loads(selection["text"].split("SCENARIO_PLAN_JSON=", 1)[1]
                             .split("\n", 1)[0])
        present = {block["requirement_id"] for block in payload["risk_plan"]}
        self.assertEqual(present, set(batch))
        for block in payload["risk_plan"]:
            self.assertTrue(block["source_acceptance_criteria"])

    def test_02_two_batches_have_different_context(self):
        first = select_generator_context(
            self.plan30, target_requirement_ids=self.ids30[:10])
        second = select_generator_context(
            self.plan30, target_requirement_ids=self.ids30[10:20])
        self.assertNotEqual(first["text"], second["text"])
        self.assertIn(self.ids30[0], first["text"])
        self.assertNotIn(self.ids30[10], first["text"])
        self.assertIn(self.ids30[10], second["text"])

    def test_03_100_requirement_batch_still_selects_scenarios(self):
        batch = self.ids100[:7]
        selection = select_generator_context(
            self.plan100, target_requirement_ids=batch)
        self.assertLessEqual(selection["chars"], 28000)
        self.assertGreater(selection["selected"], 0)
        self.assertEqual(selection["dropped"], 0)
        self.assertEqual(selection["out_of_scope"], 500)
        self.assertEqual(selection["selected"] + selection["dropped"]
                         + selection["out_of_scope"], 540)
        self.assertFalse(selection["too_large"])

    def test_04_global_plan_is_not_mutated(self):
        before = copy.deepcopy(self.plan30)
        select_generator_context(self.plan30,
                                 target_requirement_ids=self.ids30[:10])
        self.assertEqual(len(self.plan30["requirements"]),
                         len(before["requirements"]))
        self.assertEqual(
            sum(len(req["scenario_candidates"])
                for req in self.plan30["requirements"]),
            sum(len(req["scenario_candidates"]) for req in before["requirements"]))

    def test_05_wrapper_reads_explicit_target_ids_from_prompt(self):
        class Capture:
            timeout = 1

            def __init__(self):
                self.prompts = []

            def generate_structured(self, prompt, schema):
                self.prompts.append(prompt)
                return {}

        inner = Capture()
        wrapper = BankV1GeneratorClient(inner, self.plan30)
        prompt_a = ('TARGET_REQUIREMENT_IDS=' + json.dumps(self.ids30[:5])
                    + '\nBASE A')
        prompt_b = ('TARGET_REQUIREMENT_IDS=' + json.dumps(self.ids30[5:10])
                    + '\nBASE B')
        wrapper.generate_structured(prompt_a, {})
        wrapper.generate_structured(prompt_b, {})
        self.assertTrue(inner.prompts[0].startswith(prompt_a))
        self.assertTrue(inner.prompts[1].startswith(prompt_b))
        suffix_a = inner.prompts[0][len(prompt_a):]
        suffix_b = inner.prompts[1][len(prompt_b):]
        self.assertNotEqual(suffix_a, suffix_b)
        self.assertIn(self.ids30[0], suffix_a)
        self.assertNotIn(self.ids30[5], suffix_a)
        self.assertIn(self.ids30[5], suffix_b)

    def test_06_target_acs_too_large_skips_context_safely(self):
        all_ids = self.ids100
        selection = select_generator_context(
            self.plan100, target_requirement_ids=all_ids)
        self.assertTrue(selection["too_large"])
        self.assertEqual(selection["too_large_reason"],
                         "TARGET_ACS_EXCEED_BUDGET")
        self.assertEqual(selection["text"], "")
        self.assertEqual(selection["selected"], 0)

        class Capture:
            timeout = 1

            def __init__(self):
                self.prompt = ""
                self.calls = 0

            def generate_structured(self, prompt, schema):
                self.prompt = prompt
                self.calls += 1
                return {}

        inner = Capture()
        wrapper = BankV1GeneratorClient(inner, self.plan100)
        base = 'TARGET_REQUIREMENT_IDS=' + json.dumps(all_ids) + '\nBASE'
        with self.assertRaises(BankV1RequiresSplit):
            wrapper.generate_structured(base, {})
        self.assertEqual(inner.calls, 0)
        self.assertEqual(inner.prompt, "")

    def test_07_legacy_prompt_without_metadata_keeps_global_context(self):
        class Capture:
            timeout = 1

            def __init__(self):
                self.prompt = ""

            def generate_structured(self, prompt, schema):
                self.prompt = prompt
                return {}

        inner = Capture()
        wrapper = BankV1GeneratorClient(inner, self.plan30)
        wrapper.generate_structured("ORIGINAL PROMPT", {})
        self.assertTrue(inner.prompt.startswith("ORIGINAL PROMPT"))
        self.assertIn("SCENARIO_PLAN_JSON=", inner.prompt)


    def test_08_real_two_requirement_run_stays_connected(self):
        from pathlib import Path
        run = Path(__file__).resolve().parents[1] / "data" / "output" / "runs" / "20261109_132514"
        if not run.is_dir():
            self.skipTest("Historical Run 20261109_132514 is not distributed")
        self.assertTrue((run / "Requirements_Base.json").is_file())
        raw = json.loads((run / "Requirements_Base.json").read_text(encoding="utf-8"))
        plan = plan_requirements(raw)
        ids = [item["requirement_id"] for item in plan["requirements"]]
        self.assertEqual(len(ids), 2)
        selection = select_generator_context(plan, target_requirement_ids=ids)
        self.assertLessEqual(selection["chars"], 28000)
        self.assertEqual(selection["out_of_scope"], 0)
        self.assertGreater(selection["selected"], 0)
        self.assertTrue(set(ids).issubset(set(selection["target_requirement_ids"])))
        self.assertIn(ids[0], selection["text"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
