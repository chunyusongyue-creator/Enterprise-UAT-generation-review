# -*- coding: utf-8 -*-
"""Reviewer issue optional metadata tests; no model calls."""
from __future__ import annotations

import unittest

from src.review.ai_test_case_reviewer import AITestCaseReviewer


class ReviewerIssueSchemaTests(unittest.TestCase):
    def test_original_required_fields_are_unchanged(self):
        schema = AITestCaseReviewer.OUTPUT_SCHEMA["properties"]["issues"][
            "items"]
        self.assertEqual(schema["required"], [
            "requirement_id",
            "test_case_id",
            "issue_type",
            "description",
            "suggestion",
            "recommended_action",
        ])

    def test_new_metadata_fields_are_optional(self):
        schema = AITestCaseReviewer.OUTPUT_SCHEMA["properties"]["issues"][
            "items"]["properties"]
        for field in (
                "target_fields", "uncertainty_kind",
                "unresolved_constraint_hint", "evidence_lookup_needed",
                "case_version", "concrete_error", "ac_refs",
                "evidence_refs", "evidence_sources",
                "missing_business_information", "requires_investigation",
                "requires_human_confirmation", "repair_basis",
                "repair_direction"):
            self.assertIn(field, schema)
            self.assertNotIn(
                field,
                AITestCaseReviewer.OUTPUT_SCHEMA["properties"]["issues"][
                    "items"]["required"])

    def test_structured_issue_identity_is_bound_to_real_case(self):
        from src.models.test_case import TestCase
        from src.review.ai_test_case_reviewer import (
            _bind_structured_issue_identity,
        )

        case = TestCase(
            test_case_id="AI-TC-001", requirement_id="REQ-001",
            scenario="s", test_steps=["a", "b"], expected_result="e",
            ac_ref="原文第2条")
        result = _bind_structured_issue_identity({
            "issues": [{
                "requirement_id": "REQ-001",
                "test_case_id": "AI-TC-001",
                "issue_type": "Vague Test Design",
                "description": "d",
                "suggestion": "s",
                "recommended_action": "rewrite",
                "case_version": "model-guess",
                "uncertainty_kind": "FORMAL_SOURCE_LOOKUP_NEEDED",
            }]
        }, [case])
        issue = result["issues"][0]
        self.assertNotEqual(issue["case_version"], "model-guess")
        self.assertEqual(issue["ac_refs"], ["原文第2条"])
        self.assertTrue(issue["requires_investigation"])
        self.assertFalse(issue["requires_human_confirmation"])
        self.assertEqual(issue["concrete_error"], "d")

    def test_uncertainty_enum_does_not_include_free_text(self):
        schema = AITestCaseReviewer.OUTPUT_SCHEMA["properties"]["issues"][
            "items"]["properties"]["uncertainty_kind"]
        self.assertIn("NONE", schema["enum"])
        self.assertIn("FORMAL_CONSTRAINT_INTERPRETATION", schema["enum"])
        self.assertNotIn("ANY", schema["enum"])


if __name__ == "__main__":
    unittest.main()
