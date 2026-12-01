# -*- coding: utf-8 -*-
"""Tests: independent Enhancement Integrity Guard and Base authority guards."""
from __future__ import annotations

import copy
import unittest
from pathlib import Path

from bank_uat.enhancement_integrity import (
    BLOCKED,
    GUARD_VERSION,
    NEEDS_REVIEW,
    PASS,
    assert_enhancement_integrity,
    evaluate_enhancement_integrity,
)
from src.models.requirement import Requirement
from src.graph.uat_workflow import _enhancement_checkpoint_identity


def _req(rid, *, description="A customer submits a transfer.",
         acs=None, rules=None, roles=None, preconditions=None):
    return Requirement(
        requirement_id=rid,
        title=rid,
        description=description,
        acceptance_criteria=list(acs or []),
        business_rules=list(rules or []),
        user_roles=list(roles or []),
        preconditions=list(preconditions or []),
    )


def _document(*requirements):
    parts = []
    for req in requirements:
        parts.append(req.description)
        parts.extend(req.user_roles)
        parts.extend(req.preconditions)
        parts.extend(req.business_rules)
        parts.extend(req.acceptance_criteria)
    return "\n".join(parts)


class EnhancementIntegrityGuardTests(unittest.TestCase):
    def test_01_aligned_base_and_enhanced_pass(self):
        base = [_req(
            "REQ-001",
            acs=["Minimum transfer amount is 500 CNY."],
            rules=["Every transfer must be recorded."])]
        enhanced = copy.deepcopy(base)
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], PASS)
        self.assertEqual(report["verified_requirement_ids"], ["REQ-001"])
        self.assertTrue(report["verified_requirements"])
        assert_enhancement_integrity(report)

    def test_02_ai_only_fact_needs_review_without_semantic_evidence(self):
        base = [_req(
            "REQ-001",
            acs=["Minimum transfer amount is 500 CNY."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].business_rules.append(
            "Transfers below 500 CNY are not allowed.")
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], NEEDS_REVIEW)
        self.assertFalse(report["verified_requirements"])
        record = report["records"][0]
        self.assertTrue(record["ai_only_candidates"])
        self.assertEqual(record["ai_only_candidates"][0]["source"],
                         "AI_ENHANCED_ONLY")
        with self.assertRaises(RuntimeError):
            assert_enhancement_integrity(report)

    def test_03_legal_paraphrase_passes_with_evidence_backed_judge(self):
        base = [_req(
            "REQ-001",
            acs=["Transfers below 500 CNY are not allowed."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].business_rules.append(
            "A transfer under 500 CNY must be rejected.")

        def judge(**kwargs):
            return {
                item["item_id"]: {
                    "verdict": "EQUIVALENT",
                    "evidence_quote": base[0].acceptance_criteria[0],
                }
                for item in kwargs["items"]
            }

        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base),
            semantic_judge=judge)
        self.assertEqual(report["overall_status"], PASS)
        self.assertTrue(report["verified_requirements"])
        verified = report["verified_requirements"][0]
        self.assertIn("A transfer under 500 CNY must be rejected.",
                      verified.business_rules)
        self.assertEqual(
            report["records"][0]["ai_only_candidates"][0]["source"],
            "AI_VERIFIED")

    def test_04_amount_change_is_blocked(self):
        base = [_req(
            "REQ-001",
            acs=["Minimum transfer amount is 500 CNY."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].acceptance_criteria[0] = (
            "Minimum transfer amount is 600 CNY.")
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], BLOCKED)
        self.assertFalse(report["verified_requirements"])

    def test_05_prohibited_to_allowed_is_blocked(self):
        base = [_req(
            "REQ-001",
            rules=["Transfers to external accounts are prohibited."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].business_rules[0] = (
            "Transfers to external accounts are allowed.")
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], BLOCKED)
        self.assertTrue(any("BASE_FACT_REMOVED" in reason
                            for reason in report["records"][0]["reasons"]))

    def test_06_ai_created_ac_is_blocked(self):
        base = [_req("REQ-001", acs=["Source AC."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].acceptance_criteria.append("AI-created AC.")
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], BLOCKED)
        self.assertEqual(report["ac_identity"]["overall_status"],
                         "AC_SOURCE_MISMATCH")

    def test_07_base_zero_enhanced_five_is_blocked(self):
        base = [_req("REQ-001", acs=[])]
        enhanced = copy.deepcopy(base)
        enhanced[0].acceptance_criteria = [
            f"AI AC {i}" for i in range(1, 6)]
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], BLOCKED)
        self.assertFalse(report["verified_requirements"])

    def test_08_approved_clarification_can_supply_a_fact(self):
        base = [_req("REQ-001", acs=["Source AC."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].business_rules.append(
            "The new audit field must be recorded.")
        clarifications = {
            "REQ-001": [{
                "question_id": "Q-1",
                "question": "What new field is required?",
                "answer": "The new audit field must be recorded.",
            }]
        }
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base),
            approved_clarifications=clarifications)
        self.assertEqual(report["overall_status"], PASS)
        source = report["records"][0]["fact_sources"]["business_rules"][0]
        self.assertEqual(source["source"], "APPROVED_CLARIFICATION")
        self.assertIn("The new audit field must be recorded.",
                      report["verified_requirements"][0].business_rules)

    def test_09_new_error_code_needs_review(self):
        base = [_req("REQ-001", acs=["Source AC."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].business_rules.append(
            "The system must return error code E-42.")
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], NEEDS_REVIEW)
        candidate = report["records"][0]["ai_only_candidates"][0]
        self.assertIn("NUMBER", candidate["risk_flags"])
        self.assertFalse(report["verified_requirements"])

    def test_10_missing_base_evidence_needs_review(self):
        base = [_req(
            "REQ-001",
            acs=["This sentence is not in the document."])]
        enhanced = copy.deepcopy(base)
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text="Only a short unrelated document.")
        self.assertEqual(report["overall_status"], NEEDS_REVIEW)
        self.assertTrue(any("BASE_FACT_DOCUMENT_EVIDENCE_MISSING" in reason
                            for reason in report["records"][0]["reasons"]))

    def test_11_multi_requirement_ac1_remains_independent(self):
        base = [
            _req("REQ-A", acs=["A AC1."], description="A context."),
            _req("REQ-B", acs=["B AC1."], description="B context."),
        ]
        enhanced = copy.deepcopy(base)
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(report["overall_status"], PASS)
        self.assertEqual(len(report["verified_requirements"]), 2)

        bad = copy.deepcopy(enhanced)
        bad[1].acceptance_criteria[0] = "B AC1 changed."
        bad_report = evaluate_enhancement_integrity(
            base, bad, document_text=_document(*base))
        self.assertEqual(bad_report["overall_status"], BLOCKED)
        self.assertEqual(
            [item["status"] for item in bad_report["records"]],
            [PASS, BLOCKED])

    def test_12_guard_versions_are_reported_and_cache_identity_is_bound(self):
        base = [_req("REQ-001", acs=["Source AC."])]
        enhanced = copy.deepcopy(base)
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base),
            source_versions={"model": "mock", "prompt": "H-test",
                             "guard_version": GUARD_VERSION})
        self.assertEqual(report["source_versions"]["guard_version"],
                         GUARD_VERSION)

        class Client:
            model = "model-a"
            timeout = 1

        class Extractor:
            client = Client()

            def extract(self, *args, **kwargs):
                return []

        identity = _enhancement_checkpoint_identity(
            Extractor(), base, "doc-digest")
        self.assertEqual(identity["checkpoint_contract_version"],
                         "BANK_V1_ENHANCEMENT_CHECKPOINT_V2")
        self.assertEqual(identity["guard_version"], GUARD_VERSION)
        Extractor.client.model = "model-b"
        changed = _enhancement_checkpoint_identity(
            Extractor(), base, "doc-digest")
        self.assertNotEqual(identity, changed)

    def test_13_four_business_domains_and_field_shapes(self):
        domains = {
            "transfer": ("Transfer amount is capped at 500 CNY.",
                         "preconditions"),
            "loan": ("Loan term is 36 months.", "business_rules"),
            "card": ("Card status is ACTIVE.", "outputs"),
            "trade_finance": ("Letter of credit fee is 2 percent.",
                              "inputs"),
        }
        for domain, (fact, field) in domains.items():
            with self.subTest(domain=domain):
                base = [_req(domain + "-REQ", acs=[fact])]
                enhanced = copy.deepcopy(base)
                report = evaluate_enhancement_integrity(
                    base, enhanced, document_text=_document(*base))
                self.assertEqual(report["overall_status"], PASS)

                modified = copy.deepcopy(enhanced)
                if field == "preconditions":
                    modified[0].preconditions.append("Extra AI condition.")
                elif field == "business_rules":
                    modified[0].business_rules.append("Extra AI rule.")
                elif field == "outputs":
                    modified[0].outputs.append("Extra AI output.")
                else:
                    modified[0].inputs.append("Extra AI input.")
                changed_report = evaluate_enhancement_integrity(
                    base, modified, document_text=_document(*base))
                self.assertEqual(changed_report["overall_status"],
                                 NEEDS_REVIEW)

    def test_14_formal_ai_main_disables_base_ai_fallback(self):
        source = (Path(__file__).parent.parent / "ai_main.py").read_text(
            encoding="utf-8")
        self.assertIn("allow_ai_fallback=False", source)

    def test_15_llm_judge_is_lazy_and_returns_item_verdicts(self):
        from bank_uat.enhancement_integrity import build_llm_semantic_judge

        calls = []

        class Client:
            def generate_structured(self, prompt, schema):
                calls.append((prompt, schema))
                return {"items": [{
                    "item_id": "REQ-X::business_rules::abc",
                    "verdict": "UNSUPPORTED",
                    "evidence_quote": "",
                }]}

        base = [_req("REQ-X", acs=["Base fact."])]
        enhanced = copy.deepcopy(base)
        enhanced[0].business_rules.append("AI-only fact.")
        guard = build_llm_semantic_judge(Client())
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base),
            semantic_judge=guard)
        self.assertEqual(report["overall_status"], NEEDS_REVIEW)
        self.assertEqual(len(calls), 1)
        self.assertIn("BASE_REQUIREMENT", calls[0][0])

    def test_16_python_only_base_extraction_does_not_call_ai_fallback(self):
        from unittest.mock import patch
        from src.requirements.requirement_extractor import RequirementExtractor

        with patch.object(
                RequirementExtractor, "_extract_with_ai_fallback",
                side_effect=AssertionError("AI fallback must not run")):
            result = RequirementExtractor.extract(
                "", allow_ai_fallback=False)
        self.assertEqual(result, [])

    def test_17_report_binds_enhanced_snapshot_identity(self):
        from bank_uat.enhancement_integrity import requirement_set_digest

        base = [_req("REQ-001", acs=["Source AC."])]
        enhanced = copy.deepcopy(base)
        report = evaluate_enhancement_integrity(
            base, enhanced, document_text=_document(*base))
        self.assertEqual(
            report["enhanced_requirements_sha256"],
            requirement_set_digest(enhanced))
        changed = copy.deepcopy(enhanced)
        changed[0].business_rules.append("AI-only fact.")
        self.assertNotEqual(
            report["enhanced_requirements_sha256"],
            requirement_set_digest(changed))

    def test_18_formal_graph_rejects_unattested_requirements(self):
        from src.graph.uat_workflow import build_uat_workflow

        graph = build_uat_workflow(
            generator=object(), reviewer=object(),
            formal_run=True, verification_attestation=None)
        node = graph.nodes["batch_generate_test_cases"].bound.func
        with self.assertRaisesRegex(
                RuntimeError, "FORMAL_GRAPH_BLOCKED"):
            node({"requirements": [_req("REQ-001", acs=["AC."])]})

    def test_19_legacy_main_entrypoint_is_disabled(self):
        import subprocess
        import sys

        root = Path(__file__).parent.parent
        completed = subprocess.run(
            [sys.executable, "main.py"],
            cwd=root, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("main.py is disabled", (
            completed.stderr or "") + (completed.stdout or ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
