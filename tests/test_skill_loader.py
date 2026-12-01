# -*- coding: utf-8 -*-
"""Four .codebuddy Skills: discovered / loaded / invoked / result consumed."""
from __future__ import annotations

import unittest

from src.llm.skill_loader import (
    AGENT_SKILLS, SKILL_NAMES, augment_system_prompt,
    augment_system_prompt_for, discover_skills, load_skill, skill_audit,
    skills_for_agent, skills_for_prompt,
)


class SkillLoaderTests(unittest.TestCase):
    def test_all_four_discovered(self):
        found = discover_skills()
        self.assertEqual(set(found), set(SKILL_NAMES))
        for name, path in found.items():
            self.assertTrue(path.is_file(), name)

    def test_each_skill_loads_content(self):
        for name in discover_skills():
            text = load_skill(name)
            self.assertGreater(len(text), 100, name)

    def test_only_named_skills_are_triggered(self):
        self.assertEqual(skills_for_prompt("no skill here"), [])
        self.assertEqual(skills_for_prompt("use uat-quality-review"),
                         ["uat-quality-review"])
        self.assertEqual(
            skills_for_prompt("uat-test-generation + banking-requirement-guard"),
            ["banking-requirement-guard", "uat-test-generation"])

    def test_result_is_consumed_into_the_prompt(self):
        base = "Generator prompt: uat-test-generation"
        out = augment_system_prompt(base)
        self.assertTrue(out.startswith(base))
        self.assertIn("===== SKILL: uat-test-generation =====", out)
        self.assertGreater(len(out), len(base))

    def test_prompt_without_skill_is_unchanged(self):
        self.assertEqual(augment_system_prompt("plain prompt"), "plain prompt")

    def test_unknown_skill_is_not_injected(self):
        self.assertEqual(load_skill("does-not-exist"), "")
        self.assertEqual(augment_system_prompt("crypto-skill only"),
                         "crypto-skill only")


    def test_no_skill_is_truncated(self):
        for name, path in discover_skills().items():
            raw = path.read_text(encoding="utf-8").strip()
            self.assertEqual(load_skill(name), raw, name)

    def test_audit_records_prove_full_load(self):
        rows = skill_audit()
        self.assertEqual(len(rows), len(SKILL_NAMES))
        for row in rows:
            self.assertEqual(row["load_status"], "LOADED", row["skill_name"])
            self.assertFalse(row["truncated"], row["skill_name"])
            self.assertEqual(row["loaded_sha256"], row["source_sha256"],
                             row["skill_name"])



    def test_explicit_agent_mapping(self):
        self.assertEqual(skills_for_agent("generator"),
                         ["uat-test-generation", "banking-requirement-guard"])
        self.assertEqual(skills_for_agent("reviewer"),
                         ["uat-quality-review", "banking-requirement-guard"])
        self.assertEqual(skills_for_agent("requirement_extractor"),
                         ["requirement-extraction",
                          "banking-requirement-guard"])
        self.assertEqual(skills_for_agent("banking_requirement_guard"),
                         ["banking-requirement-guard"])

    def test_unrelated_agent_gets_nothing(self):
        self.assertEqual(skills_for_agent("not_an_agent"), [])
        self.assertEqual(skills_for_agent(""), [])

    def test_explicit_injection_does_not_need_prompt_names(self):
        base = "Generator prompt without any Skill name."
        out = augment_system_prompt_for(base, skills_for_agent("generator"))
        self.assertTrue(out.startswith(base))
        self.assertEqual(out.count("===== SKILL:"), 2)
        self.assertIn("===== SKILL: uat-test-generation =====", out)
        self.assertIn("===== SKILL: banking-requirement-guard =====", out)
        self.assertNotIn("===== SKILL: uat-quality-review =====", out)

    def test_no_duplicate_injection(self):
        out = augment_system_prompt_for(
            "x", ["uat-test-generation", "uat-test-generation"])
        self.assertEqual(out.count("===== SKILL:"), 1)

    def test_agent_mapping_covers_four_skills(self):
        covered = {name for names in AGENT_SKILLS.values() for name in names}
        self.assertEqual(covered, set(SKILL_NAMES))



if __name__ == "__main__":
    unittest.main(verbosity=2)
