# -*- coding: utf-8 -*-
"""Tests: parent checkpoint strategy compatibility with AC sub-batches."""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
import unittest
from pathlib import Path
from types import SimpleNamespace

from audit_batch_capacity import make_requirements, to_objects
from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    GENERATION_BATCH_CHECKPOINT_CONTRACT,
    GENERATION_STRATEGY_VERSION,
    build_uat_workflow,
)
from test_ac_coverage_audit import CoverageLLM
from test_ac_subbatch_merge import _case, _long_data


class _EmptyClient:
    timeout = 1


def _node(generator, run_id):
    graph = build_uat_workflow(
        generator, SimpleNamespace(client=_EmptyClient()), run_id=run_id,
        formal_run=False)
    return graph.nodes["batch_generate_test_cases"].bound.func


def _requirement_digest(generator, documents):
    return hashlib.sha256(
        json.dumps(
            [generator._build_requirements_payload(documents)],
            ensure_ascii=False, sort_keys=True, default=str,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _old_parent_checkpoint(generator, requirement, documents, run_id,
                           batch_id="batch_001"):
    path = (Path("data") / "output" / "runs" / run_id / "generation_batches"
            / f"{batch_id}_success.json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "batch_id": batch_id,
        "status": "SUCCESS",
        "requirement_ids": [requirement.requirement_id],
        "requirement_digest": _requirement_digest(generator, documents),
        "test_cases": [_case("AC1")],
        "requirement_gaps": [],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


class ParentCheckpointCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.run_root = Path("data") / "output" / "runs"

    def _run_id(self, suffix):
        run_id = f"__dsh_ckpt_compat_{suffix}"
        shutil.rmtree(self.run_root / run_id, ignore_errors=True)
        return run_id

    def _cleanup(self, run_id):
        if run_id:
            shutil.rmtree(self.run_root / run_id, ignore_errors=True)

    def test_01_legacy_long_parent_checkpoint_is_rejected(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("legacy_long")
        try:
            generator = AITestCaseGenerator(
                BankV1GeneratorClient(CoverageLLM(), plan))
            old_path = _old_parent_checkpoint(
                generator, req, [req], run_id)
            llm = CoverageLLM()
            result = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(llm, plan)), run_id)(
                        {"requirements": [req]})
            self.assertFalse(result.get("error"))
            self.assertEqual(len(result.get("test_cases", [])), 60)
            self.assertEqual(llm.calls, 3)
            ac_batch = result["generation_batches"][0]
            self.assertEqual(ac_batch["status"],
                             "AC_SUBBATCH_STRUCTURAL_READY")
            self.assertNotEqual(ac_batch["status"], "RESUMED_SUCCESS")
            self.assertTrue(old_path.exists())
            rejected = json.loads(
                (old_path.parent / "batch_001_checkpoint_rejected.json")
                .read_text(encoding="utf-8"))
            self.assertEqual(rejected["status"], "CHECKPOINT_REJECTED")
            self.assertIn("INCOMPATIBLE_GENERATION_STRATEGY",
                          rejected["reason"])
        finally:
            self._cleanup(run_id)

    def test_02_compatible_short_checkpoint_still_resumes(self):
        raw = make_requirements(2)
        plan = plan_requirements({"requirements": raw})
        reqs = to_objects(raw)
        run_id = self._run_id("short_compatible")
        try:
            first_llm = CoverageLLM()
            first = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(first_llm, plan)), run_id)(
                        {"requirements": reqs})
            self.assertFalse(first.get("error"))
            self.assertEqual(first_llm.calls, 1)
            ckpt = json.loads(
                (self.run_root / run_id / "generation_batches"
                 / "batch_001_success.json").read_text(encoding="utf-8"))
            self.assertEqual(ckpt["checkpoint_contract_version"],
                             GENERATION_BATCH_CHECKPOINT_CONTRACT)
            self.assertEqual(ckpt["generation_strategy_version"],
                             GENERATION_STRATEGY_VERSION)
            self.assertTrue(ckpt["checkpoint_strategy_digest"])

            second_llm = CoverageLLM()
            second = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(second_llm, plan)), run_id)(
                        {"requirements": reqs})
            self.assertFalse(second.get("error"))
            self.assertEqual(second_llm.calls, 0)
            self.assertEqual(second["generation_batches"][0]["status"],
                             "RESUMED_SUCCESS")
        finally:
            self._cleanup(run_id)

    def test_03_old_parent_rejected_while_ac_checkpoints_resume(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("coexist")
        try:
            first_llm = CoverageLLM(fail_call=2)
            first = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(first_llm, plan)), run_id)(
                        {"requirements": [req]})
            self.assertEqual(len(first.get("test_cases", [])), 33)
            self.assertEqual(len(first.get("generation_failures", [])), 1)

            generator_for_old = AITestCaseGenerator(
                BankV1GeneratorClient(CoverageLLM(), plan))
            _old_parent_checkpoint(
                generator_for_old, req, [req], run_id)

            second_llm = CoverageLLM()
            second = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(second_llm, plan)), run_id)(
                        {"requirements": [req]})
            self.assertFalse(second.get("error"))
            self.assertEqual(second_llm.calls, 1)
            self.assertEqual(len(second.get("test_cases", [])), 60)
            summary = second["generation_plan"]["ac_subbatch_summaries"][0]
            self.assertEqual(summary["cached_batch_count"], 2)
            self.assertEqual(summary["actual_api_calls"], 1)
            rejected = json.loads(
                (self.run_root / run_id / "generation_batches"
                 / "batch_001_checkpoint_rejected.json")
                .read_text(encoding="utf-8"))
            self.assertIn("INCOMPATIBLE_GENERATION_STRATEGY",
                          rejected["reason"])
        finally:
            self._cleanup(run_id)

    def test_04_changed_input_does_not_reuse_parent_checkpoint(self):
        raw = make_requirements(1)
        plan = plan_requirements({"requirements": raw})
        req = to_objects(raw)[0]
        run_id = self._run_id("changed_input")
        try:
            first_llm = CoverageLLM()
            first = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(first_llm, plan)), run_id)(
                        {"requirements": [req]})
            self.assertEqual(first_llm.calls, 1)
            changed_acs = list(req.acceptance_criteria)
            changed_acs[0] = changed_acs[0] + " 修改业务规则。"
            changed = type(req)(
                requirement_id=req.requirement_id,
                title=req.title,
                description=req.description,
                acceptance_criteria=changed_acs,
                business_rules=list(req.business_rules))
            second_llm = CoverageLLM()
            second = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(second_llm, plan)), run_id)(
                        {"requirements": [changed]})
            self.assertFalse(second.get("error"))
            self.assertEqual(second_llm.calls, 1)
            self.assertNotEqual(second["generation_batches"][0]["status"],
                                "RESUMED_SUCCESS")
        finally:
            self._cleanup(run_id)

    def test_05_corrupt_or_legacy_incomplete_cache_is_rejected(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("corrupt")
        try:
            path = (self.run_root / run_id / "generation_batches"
                    / "batch_001_success.json")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("{broken json", encoding="utf-8")
            llm = CoverageLLM()
            result = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(llm, plan)), run_id)(
                        {"requirements": [req]})
            self.assertFalse(result.get("error"))
            self.assertEqual(llm.calls, 3)
            rejected = json.loads(
                (path.parent / "batch_001_checkpoint_rejected.json")
                .read_text(encoding="utf-8"))
            self.assertIn("CHECKPOINT_READ_ERROR", rejected["reason"])
        finally:
            self._cleanup(run_id)

    def test_06_legacy_cache_with_fake_new_fields_but_bad_digest_rejected(self):
        plan, req, _ = _long_data()
        run_id = self._run_id("bad_digest")
        try:
            generator = AITestCaseGenerator(
                BankV1GeneratorClient(CoverageLLM(), plan))
            old_path = _old_parent_checkpoint(
                generator, req, [req], run_id)
            payload = json.loads(old_path.read_text(encoding="utf-8"))
            payload["checkpoint_contract_version"] = (
                GENERATION_BATCH_CHECKPOINT_CONTRACT)
            payload["generation_strategy_version"] = (
                GENERATION_STRATEGY_VERSION)
            payload["checkpoint_strategy_digest"] = "wrong-digest"
            old_path.write_text(json.dumps(payload), encoding="utf-8")
            llm = CoverageLLM()
            result = _node(
                AITestCaseGenerator(
                    BankV1GeneratorClient(llm, plan)), run_id)(
                        {"requirements": [req]})
            self.assertEqual(llm.calls, 3)
            rejected = json.loads(
                (old_path.parent / "batch_001_checkpoint_rejected.json")
                .read_text(encoding="utf-8"))
            self.assertIn("STRATEGY_DIGEST_MISMATCH", rejected["reason"])
            self.assertEqual(result["generation_batches"][0]["status"],
                             "AC_SUBBATCH_STRUCTURAL_READY")
        finally:
            self._cleanup(run_id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
