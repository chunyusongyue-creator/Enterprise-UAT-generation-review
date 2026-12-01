# -*- coding: utf-8 -*-
"""Offline tests: normalize AC refs on a single AC sub-batch result."""
from __future__ import annotations

import copy
import json
import unittest

from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import _generate_requirement_ac_batch
from src.models.requirement import Requirement


def _long_data():
    description = " ".join(
        f"第{i}项规则：当交易金额超过 {1000 + i} 元时，系统必须拒绝并记录审计日志。"
        for i in range(400))
    acs = [f"{i}. Given 条件 {i}，when 提交，then 系统必须返回状态 {i}。"
           for i in range(1, 61)]
    plan = plan_requirements({"requirements": [{
        "requirement_id": "REQ-LONG", "title": "超长",
        "description": description, "acceptance_criteria": acs,
        "business_rules": [description[:500]],
    }]})
    return plan, acs, description


def _case(ac_ref, requirement_id="REQ-LONG", **extra):
    data = {
        "requirement_id": requirement_id,
        "scenario": "场景",
        "preconditions": ["前置"],
        "test_data": {"amount": "100"},
        "test_steps": ["1. submit"],
        "expected_result": "accepted",
        "test_type": "Positive",
        "priority": "P1",
        "ac_ref": ac_ref,
        "ac_reason": "reason",
    }
    data.update(extra)
    return data


class FakeLLM:
    timeout = 1

    def __init__(self, cases):
        self.cases = copy.deepcopy(cases)
        self.calls = 0
        self.prompts = []

    def generate_structured(self, prompt, schema):
        self.calls += 1
        self.prompts.append(prompt)
        return {"test_cases": copy.deepcopy(self.cases),
                "requirement_gaps": []}


def _run(plan, requirement, cases, start, end):
    llm = FakeLLM(cases)
    gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
    result = _generate_requirement_ac_batch(
        gen, requirement, list(range(start, end + 1)), f"B{start}")
    return llm, gen, result


class AcBatchResultNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan, cls.acs, description = _long_data()
        cls.requirement = Requirement(
            requirement_id="REQ-LONG", title="超长", description=description,
            acceptance_criteria=cls.acs, business_rules=[description[:500]])

    def test_01_identity_scope_keeps_original_acs(self):
        cases = [_case("AC1"), _case("AC24")]
        original = copy.deepcopy(cases)
        requirement_before = list(self.requirement.acceptance_criteria)
        llm, gen, result = _run(self.plan, self.requirement, cases, 1, 24)
        self.assertEqual(llm.calls, 1)
        self.assertEqual(self.requirement.acceptance_criteria,
                         requirement_before)
        self.assertEqual([case["ac_ref"] for case in result["raw_cases"]],
                         ["原文第1条", "原文第24条"])
        self.assertEqual(result["ac_reference_summary"]["mapped"], 2)
        self.assertEqual(cases, original)
        self.assertIsNone(gen.client.batch_scope)
        for case, original_ref in zip(result["raw_cases"], ("AC1", "AC24")):
            self.assertTrue(case["coverage_eligible"])
            self.assertEqual(case["original_ac_ref"], original_ref)
            self.assertEqual(case["ac_reference_status"], "MAPPED")
            self.assertEqual(case["scenario"], "场景")
            self.assertEqual(case["expected_result"], "accepted")

    def test_02_scope_25_48_maps_local_1_and_2(self):
        cases = [_case("AC1"), _case("AC2")]
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        self.assertEqual([case["ac_ref"] for case in result["raw_cases"]],
                         ["原文第25条", "原文第26条"])
        self.assertEqual([case["original_ac_ref"] for case in result["raw_cases"]],
                         ["AC1", "AC2"])
        self.assertEqual(result["raw_cases"][0]["ac_reference_audit"]["mappings"][0]["basis"],
                         "LOCAL_INDEX_MAPPED")

    def test_03_scope_49_60_maps_local_12_to_60(self):
        cases = [_case("AC12")]
        _, _, result = _run(self.plan, self.requirement, cases, 49, 60)
        case = result["raw_cases"][0]
        self.assertEqual(case["ac_ref"], "原文第60条")
        self.assertEqual(case["normalized_ac_ref"], "原文第60条")
        self.assertEqual(case["coverage_eligible"], True)

    def test_04_multi_reference_maps_every_item(self):
        cases = [_case("AC1、AC12")]
        _, _, result = _run(self.plan, self.requirement, cases, 49, 60)
        case = result["raw_cases"][0]
        self.assertEqual(case["ac_ref"], "原文第49条、原文第60条")
        audit = case["ac_reference_audit"]
        self.assertEqual(audit["original_ac_ref"], "AC1、AC12")
        self.assertEqual(audit["normalized_ac_ref"], "原文第49条、原文第60条")
        self.assertEqual(len(audit["mappings"]), 2)

    def test_05_explicit_original_25_stays_25(self):
        cases = [_case("AC25")]
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        case = result["raw_cases"][0]
        self.assertEqual(case["ac_ref"], "原文第25条")
        self.assertEqual(
            case["ac_reference_audit"]["mappings"][0]["basis"],
            "ORIGINAL_SCOPE_MATCH")

    def test_06_invalid_reference_is_retained_not_dropped(self):
        cases = [_case("AC60"), _case("AC1")]
        original = copy.deepcopy(cases)
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        self.assertEqual(len(result["raw_cases"]), 2)
        self.assertEqual(result["raw_cases"][0]["ac_ref"], "")
        self.assertEqual(result["raw_cases"][0]["original_ac_ref"], "AC60")
        self.assertFalse(result["raw_cases"][0]["coverage_eligible"])
        self.assertFalse(result["raw_cases"][0]["safe_for_ac_attribution"])
        self.assertIn("AC_BATCH_REFERENCE_AUDIT",
                      result["raw_cases"][0]["ac_reason"])
        self.assertIn("ORIGINAL_AC_OUTSIDE_SCOPE",
                      result["raw_cases"][0]["ac_reason"])
        self.assertEqual(result["raw_cases"][0]["ac_reference_status"],
                         "AC_REFERENCE_INVALID")
        self.assertEqual(result["raw_cases"][1]["ac_ref"], "原文第25条")
        self.assertTrue(result["raw_cases"][1]["coverage_eligible"])
        self.assertEqual(result["ac_reference_summary"]["invalid"], 1)
        self.assertEqual(result["ac_reference_summary"]["mapped"], 1)
        self.assertEqual(cases, original)

    def test_07_ambiguous_reference_is_not_guessed(self):
        description = "短需求"
        acs = [f"{i}. Given 条件 {i}。" for i in range(1, 6)]
        plan = plan_requirements({"requirements": [{
            "requirement_id": "REQ-AMB", "title": "歧义",
            "description": description, "acceptance_criteria": acs}]})
        req = Requirement(
            requirement_id="REQ-AMB", title="歧义", description=description,
            acceptance_criteria=acs)
        cases = [_case("AC3", requirement_id="REQ-AMB")]
        _, _, result = _run(plan, req, cases, 3, 5)
        case = result["raw_cases"][0]
        self.assertEqual(case["ac_reference_status"],
                         "AC_REFERENCE_AMBIGUOUS")
        self.assertEqual(case["ac_ref"], "")
        self.assertEqual(case["original_ac_ref"], "AC3")
        self.assertEqual(case["normalized_ac_ref"], "")
        self.assertFalse(case["coverage_eligible"])
        self.assertFalse(case["safe_for_ac_attribution"])
        self.assertTrue(case["ac_reference_audit"]["ambiguous_references"])

    def test_08_no_reference_is_retained_and_not_coverage(self):
        cases = [dict(_case(""), ac_ref="")]
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        case = result["raw_cases"][0]
        self.assertEqual(case["ac_reference_status"], "NO_AC_REFERENCE")
        self.assertFalse(case["coverage_eligible"])
        self.assertEqual(result["raw_cases"][0]["scenario"], "场景")

    def test_09_downstream_converter_and_attribution_use_original_number(self):
        from bank_uat.validation import _resolve_attribution
        cases = [_case("AC1")]
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        converted = AITestCaseGenerator.convert_raw_cases_to_test_cases(
            result["raw_cases"], [self.requirement])
        self.assertEqual(converted[0].requirement_id, "REQ-LONG")
        self.assertEqual(converted[0].ac_ref, "原文第25条")
        resolved = _resolve_attribution(
            converted[0].ac_ref,
            {"acceptance_criteria": self.acs})
        self.assertEqual([item["marker"] for item in resolved], ["25"])

    def test_10_declared_case_basis_is_not_trusted(self):
        # The Case claims ORIGINAL, but the controlled scope says local AC1.
        cases = [_case("AC1", ac_reference_basis="ORIGINAL")]
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        self.assertEqual(result["raw_cases"][0]["ac_ref"], "原文第25条")
        self.assertEqual(
            result["raw_cases"][0]["ac_reference_audit"]["mappings"][0]["basis"],
            "LOCAL_INDEX_MAPPED")

    def test_11_downstream_attribution_does_not_cover_cleared_case(self):
        from bank_uat.integration import bank_v1_case_records
        from bank_uat.validation import _resolve_attribution, audit_case_evidence
        # The old raw AC60 would resolve against the full 60-AC Requirement;
        # this is exactly the false-coverage risk the safe copy must remove.
        self.assertEqual(
            [item["marker"] for item in _resolve_attribution(
                "AC60", {"acceptance_criteria": self.acs})], ["60"])
        cases = [_case("AC1"), _case("AC60")]
        _, _, result = _run(self.plan, self.requirement, cases, 25, 48)
        converted = AITestCaseGenerator.convert_raw_cases_to_test_cases(
            result["raw_cases"], [self.requirement])
        self.assertEqual([case.ac_ref for case in converted],
                         ["原文第25条", ""])
        self.assertIn("AC_BATCH_REFERENCE_AUDIT", converted[1].ac_reason)
        self.assertIn("AC60", converted[1].ac_reason)

        records = bank_v1_case_records(converted)
        ac_attribution = {
            case.test_case_id: {
                "requirement_id": case.requirement_id,
                "ac_ref": case.ac_ref,
            } for case in converted}
        report = audit_case_evidence(
            {"requirements": [{
                "requirement_id": "REQ-LONG",
                "description": self.requirement.description,
                "acceptance_criteria": self.acs,
            }]},
            {"test_cases": records},
            ac_attribution=ac_attribution)
        rows = {row["case_id"]: row for row in report["case_results"]}
        self.assertEqual(rows["AI-TC-001"]["ac_verification"]["claimed"], 1)
        self.assertEqual(rows["AI-TC-001"]["attributed_acs"][0]["marker"], "25")
        self.assertEqual(rows["AI-TC-002"]["ac_verification"]["claimed"], 0)
        self.assertEqual(rows["AI-TC-002"]["attributed_acs"], [])
        self.assertEqual(rows["AI-TC-002"]["verdict"]["source_trust"], "NONE")



if __name__ == "__main__":
    unittest.main(verbosity=2)
