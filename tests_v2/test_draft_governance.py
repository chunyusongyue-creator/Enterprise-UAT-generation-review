# -*- coding: utf-8 -*-
"""Deterministic governance for AI Chat drafts: type, duplicate and evidence."""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

from src.uat_chat.draft_governance import assess_draft
from uat_services import paths, workspace_supplements


def _case(**overrides):
    case = {
        "requirement_id": "REQ-001", "scenario": "Transfer",
        "preconditions": [], "test_data": "1000 HKD", "test_steps": ["Submit"],
        "expected_result": "Transfer succeeds.", "test_type": "Positive",
        "priority": "High",
    }
    case.update(overrides)
    return case


def _context(*, current=None, related=None, authority="Transfer money."):
    return {
        "formal_business": {
            "requirement_base": {"requirement_id": "REQ-001",
                                 "description": authority,
                                 "acceptance_criteria": ["Transfer may succeed."]},
            "formal_acs": [{"source_text": "Transfer may succeed."}],
        },
        "approved_clarifications": [],
        "workspace_supplements": [],
        "current_saved_case": current,
        "related_cases_full": related or [],
    }


class DraftGovernanceTests(unittest.TestCase):
    def test_add_boundary_label_without_boundary_content_is_blocked(self):
        result = assess_draft(
            case=_case(test_type="Boundary", scenario="Normal transfer",
                       test_data="1000 HKD", expected_result="Transfer succeeds."),
            context=_context(), case_id="MANUAL-TC-003", action="add")
        self.assertIn("TEST_TYPE_CONTENT_MISMATCH",
                      {item["code"] for item in result["blocking"]})

    def test_unique_positive_changed_to_boundary_is_blocked(self):
        result = assess_draft(
            case=_case(test_type="Boundary", test_data="1000 HKD"),
            context=_context(current=_case()),
            case_id="AI-TC-001", action="edit")
        codes = {item["code"] for item in result["blocking"]}
        self.assertIn("TEST_TYPE_COVERAGE_LOSS", codes)
        self.assertIn("TEST_TYPE_CONTENT_MISMATCH", codes)

    def test_original_type_covered_elsewhere_allows_edit(self):
        result = assess_draft(
            case=_case(test_type="Boundary", test_data="limit 1000 HKD",
                       scenario="Boundary transfer above limit",
                       expected_result="Transfer is rejected."),
            context=_context(
                current=_case(),
                related=[_case(case_id="AI-TC-002", scenario="Other positive",
                               expected_result="Transfer succeeds.")]),
            case_id="AI-TC-001", action="edit")
        self.assertFalse(any(item["code"] == "TEST_TYPE_COVERAGE_LOSS"
                             for item in result["blocking"]))

    def test_exact_duplicate_is_blocked_and_self_is_excluded(self):
        context = _context(related=[{"case_id": "AI-TC-002", **_case()}])
        blocked = assess_draft(case=_case(), context=context,
                               case_id="AI-TC-001", action="edit")
        self.assertIn("DUPLICATE_CASE",
                      {item["code"] for item in blocked["blocking"]})
        self_excluded = assess_draft(
            case=_case(), context=_context(
                related=[{"case_id": "AI-TC-001", **_case()}]),
            case_id="AI-TC-001", action="edit")
        self.assertNotIn("DUPLICATE_CASE",
                         {item["code"] for item in self_excluded["blocking"]})

    def test_unsupported_business_limit_is_blocked_but_test_data_is_not(self):
        unsupported = assess_draft(
            case=_case(scenario="Maximum transfer amount is HKD 50,000",
                       test_data="50000 HKD",
                       expected_result="Transfer above the maximum is rejected."),
            context=_context(), case_id="AI-TC-001", action="add")
        self.assertIn("BUSINESS_LIMIT_UNSUPPORTED",
                      {item["code"] for item in unsupported["blocking"]})
        ordinary = assess_draft(
            case=_case(test_data="1000 HKD", scenario="Use account balance 1000"),
            context=_context(), case_id="AI-TC-001", action="add")
        self.assertFalse(ordinary["blocking"])

    def test_defined_authority_allows_same_boundary(self):
        result = assess_draft(
            case=_case(scenario="Maximum transfer amount is HKD 50,000",
                       test_data="50000 HKD",
                       expected_result="Transfer above the maximum is rejected."),
            context=_context(authority="The maximum transfer amount is HKD 50,000."),
            case_id="AI-TC-001", action="add")
        self.assertFalse(any(item["code"].startswith("BUSINESS_LIMIT")
                             for item in result["blocking"]))

    def test_supplement_is_persisted_and_returned_for_the_requirement(self):
        root = Path("test_artifacts/offline/__supplement_test")
        shutil.rmtree(root, ignore_errors=True)
        root.mkdir(parents=True)
        try:
            with mock.patch.object(paths, "run_folder", return_value=root):
                saved = workspace_supplements.add(
                    "TMP-RUN", requirement_id="REQ-001", case_id="AI-TC-001",
                    text="The maximum transfer amount is HKD 50,000.")
                self.assertTrue(saved["supplement_id"])
                items = workspace_supplements.list_for_requirement(
                    "TMP-RUN", "REQ-001")
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["text"], saved["text"])
                data = json.loads((root / "uat_chat" / "requirement_supplements.json")
                                  .read_text(encoding="utf-8"))
                self.assertEqual(data["schema_version"],
                                 "BANK_UAT_WORKSPACE_SUPPLEMENTS_V1")
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
