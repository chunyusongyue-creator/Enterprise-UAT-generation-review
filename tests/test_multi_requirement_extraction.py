# -*- coding: utf-8 -*-
"""Multi-section Requirement extraction must never merge or drop sections."""
from __future__ import annotations

import unittest

from src.requirements.requirement_extractor import RequirementExtractor

US2 = (
    "US-REQ-001: Transfer Reversal Notification\n"
    "As a retail banking customer, I want to be notified when a failed transfer is reversed.\n"
    "Acceptance Criteria:\n"
    "1. Given a transfer was debited but later failed, then the customer must receive an SMS.\n"
    "2. Given the reversal is completed, then the status must be updated to REVERSED.\n"
    "\n"
    "US-REQ-002: Transfer Duplicate Protection\n"
    "As a retail banking customer, I want a duplicate transfer to be rejected.\n"
    "Acceptance Criteria:\n"
    "1. Given the same request is submitted twice, then the sender must be debited once.\n"
    "2. Given the duplicate is rejected, then the customer must see a REJECTED status.\n"
)
US3 = US2 + (
    "\nUS-REQ-003: Reversal Audit Trail\n"
    "As an operations reviewer, I want every reversal to be auditable.\n"
    "Acceptance Criteria:\n"
    "1. Given a reversal is completed, then an audit record must be created.\n"
)


def _extract(text):
    return RequirementExtractor().extract(text)


class MultiRequirementExtractionTests(unittest.TestCase):
    def test_two_requirements_are_not_merged(self):
        reqs = _extract(US2)
        self.assertEqual(len(reqs), 2)
        self.assertEqual([r.title for r in reqs],
                         ["Transfer Reversal Notification",
                          "Transfer Duplicate Protection"])
        self.assertEqual([len(r.acceptance_criteria) for r in reqs], [2, 2])

    def test_bom_does_not_drop_first_requirement(self):
        reqs = _extract("\ufeff" + US2)
        self.assertEqual(len(reqs), 2)
        self.assertEqual(reqs[0].title, "Transfer Reversal Notification")

    def test_three_requirements(self):
        reqs = _extract(US3)
        self.assertEqual(len(reqs), 3)
        self.assertEqual(reqs[2].title, "Reversal Audit Trail")

    def test_adjacent_sections_without_blank_line(self):
        text = US2.replace(
            "REVERSED.\n\nUS-REQ-002", "REVERSED.\nUS-REQ-002")
        reqs = _extract(text)
        self.assertEqual(len(reqs), 2)

    def test_multiple_acs_are_not_split_into_requirements(self):
        reqs = _extract(US2)
        self.assertEqual(len(reqs), 2)
        self.assertTrue(all(len(r.acceptance_criteria) == 2 for r in reqs))

    def test_ac_attribution_is_per_requirement(self):
        reqs = _extract(US2)
        self.assertIn("SMS", " ".join(reqs[0].acceptance_criteria))
        self.assertNotIn("SMS", " ".join(reqs[1].acceptance_criteria))
        self.assertIn("REJECTED", " ".join(reqs[1].acceptance_criteria))

    def test_single_requirement_still_works(self):
        reqs = _extract(US2.split("\n\nUS-REQ-002")[0] + "\n")
        self.assertEqual(len(reqs), 1)
        self.assertEqual(reqs[0].title, "Transfer Reversal Notification")

    def test_duplicate_source_id_is_deduplicated_not_overwritten(self):
        text = US2 + "\n" + US2
        reqs = _extract(text)
        self.assertEqual(len(reqs), 2)

    def test_chinese_titles(self):
        text = (
            "US-REQ-001: 转账冲正通知\n"
            "作为零售客户，我希望冲正后收到通知。\n"
            "Acceptance Criteria:\n"
            "1. Given 冲正完成, then 客户必须收到短信通知。\n"
            "\n"
            "US-REQ-002: 重复转账拦截\n"
            "作为零售客户，我希望重复请求被拒绝。\n"
            "Acceptance Criteria:\n"
            "1. Given 重复提交, then 只能扣款一次。\n"
        )
        reqs = _extract(text)
        self.assertEqual(len(reqs), 2)
        self.assertEqual(reqs[0].title, "转账冲正通知")


if __name__ == "__main__":
    unittest.main(verbosity=2)
