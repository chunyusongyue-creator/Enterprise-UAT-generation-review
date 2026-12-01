# -*- coding: utf-8 -*-
"""Dual-path human clarification: ADD_NEW_AC vs SUPPLEMENT_EXISTING_AC."""
from __future__ import annotations

import ast
import unittest
from pathlib import Path
from types import SimpleNamespace

from bank_uat.clarifications import build_validated_clarification_payload

ROOT = Path(__file__).resolve().parents[1]
AI = (ROOT / "ai_main.py").read_text(encoding="utf-8-sig")


def _load_merge():
    tree = ast.parse(AI)
    node = next(n for n in tree.body
                if isinstance(n, ast.FunctionDef)
                and n.name == "_uat_merge_clarifications_into_requirements")
    ns = {"Path": Path}
    exec(compile(ast.fix_missing_locations(
        ast.Module(body=[node], type_ignores=[])), str(ROOT / "ai_main.py"),
        "exec"), ns)
    return ns["_uat_merge_clarifications_into_requirements"]


REQS = [
    {"requirement_id": "REQ-001", "acceptance_criteria": ["AC1"]},
    {"requirement_id": "REQ-002", "acceptance_criteria": [
        "1. a", "2. b", "3. c", "4. d",
        "5. Given reversal is completed, then the customer should see the "
        "updated transaction status."]},
]


def _payload():
    validation = {"status": "COMPLETED", "items": [
        {"requirement_id": "REQ-002", "question_id": "GAP-1",
         "question": "status?", "answer": "REVERSED",
         "source_quote": "Given reversal is completed, then the customer "
                         "should see the updated transaction status.",
         "origin": "MANDATORY_GAP", "status": "ANSWERED_VALID", "reason": "ok"},
        {"requirement_id": "REQ-001", "question_id": "GAP-2",
         "question": "missing AC?", "answer": "The system must log every transfer.",
         "origin": "MANDATORY_GAP", "status": "ANSWERED_VALID", "reason": "ok",
         "gap_kind": "MISSING_AC"},
    ]}
    return build_validated_clarification_payload(
        validation, input_sha256="x", input_file_name="d.docx",
        backend="b", model="m", requirements=REQS)


class ClarificationActionPayloadTests(unittest.TestCase):
    def test_supplement_and_add_actions_are_distinct(self):
        payload = _payload()
        req2 = payload["by_requirement"]["REQ-002"][0]
        req1 = payload["by_requirement"]["REQ-001"][0]
        self.assertEqual(req2["clarification_action"],
                         "SUPPLEMENT_EXISTING_AC")
        self.assertEqual(req2["target_formal_ac_id"], "REQ-002::AC:5")
        self.assertEqual(req1["clarification_action"], "ADD_NEW_AC")
        self.assertEqual(req1["target_formal_ac_id"], "")


class MergeClarifiedAcTests(unittest.TestCase):
    def setUp(self):
        self.merge = _load_merge()

    def _req(self, rid, acs):
        return SimpleNamespace(requirement_id=rid, description="d",
                               acceptance_criteria=list(acs))

    def test_supplement_merges_into_target_ac_identity_kept(self):
        requirement = self._req("REQ-002", REQS[1]["acceptance_criteria"])
        by_req = {"REQ-002": [{
            "answer": "REVERSED",
            "clarification_action": "SUPPLEMENT_EXISTING_AC",
            "target_formal_ac_id": "REQ-002::AC:5"}]}
        merged = self.merge([requirement], by_req)
        self.assertEqual(merged, 1)
        self.assertEqual(len(requirement.acceptance_criteria), 5)
        self.assertIn("REVERSED", requirement.acceptance_criteria[4])
        self.assertTrue(requirement.acceptance_criteria[4].startswith(
            "5. Given reversal is completed"))
        self.assertIn("REVERSED", requirement.description)

    def test_add_new_ac_appends_and_keeps_base(self):
        requirement = self._req("REQ-001", ["AC1"])
        by_req = {"REQ-001": [{
            "answer": "The system must log every transfer.",
            "clarification_action": "ADD_NEW_AC",
            "target_formal_ac_id": ""}]}
        merged = self.merge([requirement], by_req)
        self.assertEqual(merged, 1)
        self.assertEqual(len(requirement.acceptance_criteria), 2)
        self.assertEqual(requirement.acceptance_criteria[0], "AC1")
        self.assertEqual(requirement.acceptance_criteria[1],
                         "The system must log every transfer.")

    def test_unresolved_target_does_not_mutate_acs(self):
        requirement = self._req("REQ-002", ["a", "b"])
        by_req = {"REQ-002": [{
            "answer": "x",
            "clarification_action": "SUPPLEMENT_EXISTING_AC",
            "target_formal_ac_id": ""}]}
        self.merge([requirement], by_req)
        self.assertEqual(requirement.acceptance_criteria, ["a", "b"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
