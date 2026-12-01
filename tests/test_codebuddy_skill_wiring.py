# -*- coding: utf-8 -*-
"""CodeBuddy wiring: factory -> CodeBuddyClient -> project-level Skills.

CodeBuddy does not receive Skill text through the Python prompt; the CLI loads
``.codebuddy/skills/`` itself through ``--setting-sources project``. These tests
prove the client is constructed with that setting and that the four Skill files
live exactly where the CLI looks.
"""
from __future__ import annotations

import unittest

from src.llm.client_factory import create_llm_client
from src.llm.codebuddy_client import CodeBuddyClient
from src.llm.skill_loader import SKILL_NAMES, discover_skills, skill_audit


class CodeBuddySkillWiringTests(unittest.TestCase):
    @staticmethod
    def _inner(client):
        # V2 wraps every model client in the transparent request gate.
        return getattr(client, "_inner", client)

    def test_factory_builds_codebuddy_client_with_project_settings(self):
        client = create_llm_client(
            backend="codebuddy_cli", model="deepseek-v4.1-flash",
            skill_names=["uat-test-generation", "banking-requirement-guard"])
        inner = self._inner(client)
        self.assertIsInstance(inner, CodeBuddyClient)
        self.assertEqual(inner.setting_sources, "project")

    def test_skill_names_are_accepted_without_changing_cli_settings(self):
        client = create_llm_client(
            backend="codebuddy_cli", model="m",
            skill_names=["uat-quality-review"])
        self.assertEqual(self._inner(client).setting_sources, "project")

    def test_four_skills_live_in_the_project_skill_root(self):
        found = discover_skills()
        self.assertEqual(set(found), set(SKILL_NAMES))
        for name, path in found.items():
            self.assertIn(".codebuddy", str(path), name)
            self.assertTrue(path.is_file(), name)
            self.assertEqual(path.name, "SKILL.md", name)

    def test_skill_hashes_are_intact(self):
        rows = skill_audit()
        self.assertEqual(len(rows), len(SKILL_NAMES))
        for row in rows:
            self.assertEqual(row["load_status"], "LOADED", row["skill_name"])
            self.assertFalse(row["truncated"], row["skill_name"])
            self.assertEqual(row["source_sha256"], row["loaded_sha256"],
                             row["skill_name"])

    def test_direct_api_still_builds_direct_client(self):
        from src.llm.direct_api_client import DirectAPIClient
        client = create_llm_client(
            backend="direct_api", model="deepseek-v4.1-flash",
            skill_names=["generator"])
        inner = self._inner(client)
        self.assertIsInstance(inner, DirectAPIClient)
        self.assertEqual(inner.skill_names, ["generator"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
