# -*- coding: utf-8 -*-
"""Security tests for the trusted controlled-candidate registry."""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from bank_uat.controlled_candidate_registry import claim, register


class ControlledCandidateRegistryTests(unittest.TestCase):
    def setUp(self):
        self.run_id = "REG-" + uuid.uuid4().hex
        self.run_dir = Path("data/output/runs") / self.run_id
        self.issue = {
            "test_case_id": "AI-TC-001",
            "requirement_id": "REQ-001",
            "issue_type": "Vague Test Design",
            "recommended_action": "rewrite",
        }
        self.candidate = {
            "source": "ORDINARY_REPAIR_EXHAUSTED",
            "case_id": "AI-TC-001",
            "requirement_id": "REQ-001",
            "case_version": "v1",
            "issue": self.issue,
        }

    def tearDown(self):
        shutil.rmtree(self.run_dir, ignore_errors=True)

    def test_registered_candidate_claimed_once(self):
        handle = register(self.run_id, self.candidate, self.issue)
        self.assertTrue(claim(self.run_id, handle, "AI-TC-001", "v1",
                              self.issue))
        self.assertFalse(claim(self.run_id, handle, "AI-TC-001", "v1",
                               self.issue))

    def test_forged_source_and_missing_handle_rejected(self):
        self.assertFalse(claim(self.run_id, "", "AI-TC-001", "v1",
                               self.issue))
        self.assertFalse(claim(self.run_id, "forged", "AI-TC-001", "v1",
                               self.issue))

    def test_wrong_run_case_version_or_issue_rejected(self):
        handle = register(self.run_id, self.candidate, self.issue)
        self.assertFalse(claim("OTHER-" + self.run_id, handle, "AI-TC-001",
                               "v1", self.issue))
        self.assertFalse(claim(self.run_id, handle, "AI-TC-002", "v1",
                               self.issue))
        self.assertFalse(claim(self.run_id, handle, "AI-TC-001", "v2",
                               self.issue))
        changed = dict(self.issue)
        changed["recommended_action"] = "manual_review"
        self.assertFalse(claim(self.run_id, handle, "AI-TC-001", "v1",
                               changed))

    def test_concurrent_claim_has_one_winner(self):
        handle = register(self.run_id, self.candidate, self.issue)

        def attempt(_):
            return claim(self.run_id, handle, "AI-TC-001", "v1", self.issue)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(8)))
        self.assertEqual(sum(bool(x) for x in results), 1, results)


if __name__ == "__main__":
    unittest.main()
