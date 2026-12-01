# -*- coding: utf-8 -*-
"""Offline tests: isolated AC sub-batch checkpoints and safe resume."""
from __future__ import annotations

import copy
import json
import hashlib
import shutil
import unittest
from pathlib import Path

from bank_uat.integration import BankV1GeneratorClient
from bank_uat.planner import plan_requirements
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.graph.uat_workflow import (
    _dispatch_requirement_ac_sub_batches,
    _merge_ac_subbatch_raw_cases,
    _merge_ac_subbatch_requirement_gaps,
    _prompt_json_after_marker,
)
from src.models.requirement import Requirement
from test_ac_subbatch_merge import _case, _long_data


LONG_ID = "REQ-LONG"


class CheckpointLLM:
    timeout = 1

    def __init__(self, fail_call=None, test_case_id="", invalid_extra=False):
        self.calls = 0
        self.fail_call = fail_call
        self.test_case_id = test_case_id
        self.invalid_extra = invalid_extra

    def generate_structured(self, prompt, schema):
        self.calls += 1
        if self.fail_call is not None and self.calls == self.fail_call:
            raise RuntimeError("fake checkpoint sub-batch failure")
        cases = []
        for item in _prompt_json_after_marker(
                prompt, "TARGET_REQUIREMENTS") or []:
            requirement_id = str(item.get("requirement_id") or "")
            for local in range(
                    1, len(item.get("acceptance_criteria") or []) + 1):
                case = _case(f"AC{local}", self.test_case_id)
                case["requirement_id"] = requirement_id
                cases.append(case)
        if self.invalid_extra and self.calls == 1:
            bad = _case("AC99")
            cases.append(bad)
        return {"test_cases": cases, "requirement_gaps": []}


def _dispatch(plan, requirement, llm, checkpoint_dir):
    gen = AITestCaseGenerator(BankV1GeneratorClient(llm, plan))
    return _dispatch_requirement_ac_sub_batches(
        gen, requirement, parent_batch_id="CHECKPOINT-DISPATCH",
        all_document_requirements=[requirement],
        checkpoint_dir=checkpoint_dir)


class AcSubBatchCheckpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(__file__).parent / ".ac_checkpoint_test"
        shutil.rmtree(cls.tmp, ignore_errors=True)
        cls.tmp.mkdir(parents=True, exist_ok=True)
        cls.plan, cls.requirement, cls.acs = _long_data()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)
        self.tmp.mkdir(parents=True, exist_ok=True)

    def test_01_three_isolated_checkpoints_one_per_scope(self):
        result = _dispatch(
            self.plan, self.requirement, CheckpointLLM(), self.tmp)
        self.assertEqual(result["status"], "AC_SUBBATCH_DISPATCH_COMPLETED")
        files = sorted(self.tmp.glob("*.json"))
        self.assertEqual(len(files), 3)
        digests = {
            batch["checkpoint_identity_digest"]
            for batch in result["sub_batches"]}
        self.assertEqual(len(digests), 3)
        scopes = {
            tuple(batch["original_ac_indices"])
            for batch in result["sub_batches"]}
        self.assertEqual(len(scopes), 3)
        self.assertEqual(len({batch["checkpoint_path"]
                              for batch in result["sub_batches"]}), 3)
        self.assertFalse(any(self.tmp.glob("*.tmp")))

    def test_02_failed_second_batch_resumes_only_that_batch(self):
        first_llm = CheckpointLLM(fail_call=2)
        first = _dispatch(
            self.plan, self.requirement, first_llm, self.tmp)
        self.assertEqual(first["status"],
                         "AC_SUBBATCH_DISPATCH_PARTIAL_FAILED")
        self.assertEqual(first_llm.calls, 3)
        self.assertEqual(first["cached_batch_count"], 0)
        self.assertEqual(len(list(self.tmp.glob("*.json"))), 2)

        second_llm = CheckpointLLM()
        second = _dispatch(
            self.plan, self.requirement, second_llm, self.tmp)
        self.assertEqual(second["status"],
                         "AC_SUBBATCH_DISPATCH_COMPLETED")
        self.assertEqual(second_llm.calls, 1)
        self.assertEqual(second["total_api_calls"], 1)
        self.assertEqual(second["actual_api_call_count"], 1)
        self.assertEqual(second["cached_batch_count"], 2)
        self.assertEqual(second["cached_historical_api_calls"], 2)
        self.assertEqual(
            [batch["state"] for batch in second["sub_batches"]],
            ["SUCCESS", "SUCCESS", "SUCCESS"])
        self.assertEqual(
            [batch["checkpoint_status"] for batch in second["sub_batches"]],
            ["HIT_VALID", "WRITTEN", "HIT_VALID"])
        self.assertEqual(
            [batch["api_call_count"] for batch in second["sub_batches"]],
            [0, 1, 0])
        self.assertEqual(
            [batch["historical_api_call_count"]
             for batch in second["sub_batches"]], [1, 0, 1])
        self.assertEqual(len(second["successful_batch_ids"]), 3)
        self.assertFalse(second["final_generation_pass"])
        self.assertFalse(second["global_coverage_verified"])

    def test_03_different_ac_text_invalidates_old_checkpoint(self):
        _dispatch(self.plan, self.requirement, CheckpointLLM(), self.tmp)
        old_files = {path.name for path in self.tmp.glob("*.json")}
        changed_acs = list(self.acs)
        changed_acs[3] = "4. Given 条件4 已修改，then 返回新状态。"
        changed = Requirement(
            requirement_id=LONG_ID, title="超长",
            description=self.requirement.description,
            acceptance_criteria=changed_acs,
            business_rules=list(self.requirement.business_rules))
        llm = CheckpointLLM()
        result = _dispatch(self.plan, changed, llm, self.tmp)
        self.assertEqual(llm.calls, 3)
        self.assertEqual(result["cached_batch_count"], 0)
        new_files = {path.name for path in self.tmp.glob("*.json")}
        self.assertGreater(len(new_files), len(old_files))

    def test_04_planner_context_change_invalidates_old_checkpoint(self):
        _dispatch(self.plan, self.requirement, CheckpointLLM(), self.tmp)
        changed_plan = copy.deepcopy(self.plan)
        changed_plan["catalogue_id"] = (
            str(changed_plan.get("catalogue_id") or "") + "-CHANGED")
        llm = CheckpointLLM()
        gen = AITestCaseGenerator(
            BankV1GeneratorClient(llm, changed_plan))
        result = _dispatch_requirement_ac_sub_batches(
            gen, self.requirement, parent_batch_id="CHECKPOINT-DISPATCH",
            all_document_requirements=[self.requirement],
            checkpoint_dir=self.tmp)
        self.assertEqual(llm.calls, 3)
        self.assertEqual(result["cached_batch_count"], 0)

    def test_05_model_config_change_invalidates_old_checkpoint(self):
        _dispatch(self.plan, self.requirement, CheckpointLLM(), self.tmp)
        llm = CheckpointLLM()
        llm.model = "different-model"
        result = _dispatch(self.plan, self.requirement, llm, self.tmp)
        self.assertEqual(llm.calls, 3)
        self.assertEqual(result["cached_batch_count"], 0)

    def test_06_corrupt_checkpoint_is_not_treated_as_success(self):
        first = _dispatch(
            self.plan, self.requirement, CheckpointLLM(), self.tmp)
        path = Path(first["sub_batches"][0]["checkpoint_path"])
        path.write_text("{this is not valid json", encoding="utf-8")
        llm = CheckpointLLM()
        second = _dispatch(self.plan, self.requirement, llm, self.tmp)
        self.assertEqual(llm.calls, 1)
        self.assertEqual(second["cached_batch_count"], 2)
        states = [batch["state"] for batch in second["sub_batches"]]
        self.assertEqual(states, ["SUCCESS", "SUCCESS", "SUCCESS"])
        self.assertEqual(
            [batch["checkpoint_status"] for batch in second["sub_batches"]],
            ["WRITTEN", "HIT_VALID", "HIT_VALID"])
        self.assertEqual(second["sub_batches"][0]["checkpoint_status"],
                         "WRITTEN")
        events = second["checkpoint_events"]
        self.assertTrue(any(event["status"] == "INVALID"
                            for event in events))

    def test_07_invalid_ac_case_remains_safe_after_resume(self):
        _dispatch(
            self.plan, self.requirement,
            CheckpointLLM(invalid_extra=True), self.tmp)
        llm = CheckpointLLM()
        second = _dispatch(self.plan, self.requirement, llm, self.tmp)
        self.assertEqual(llm.calls, 0)
        cases = second["sub_batches"][0]["raw_cases"]
        bad = [case for case in cases
               if case.get("original_ac_ref") == "AC99"]
        self.assertEqual(len(bad), 1)
        self.assertEqual(bad[0]["ac_ref"], "")
        self.assertFalse(bad[0]["coverage_eligible"])
        merged = _merge_ac_subbatch_raw_cases(
            self.requirement, second)
        bad_merged = [case for case in merged["merged_raw_cases"]
                      if case.get("original_ac_ref") == "AC99"]
        self.assertEqual(bad_merged[0]["ac_ref"], "")
        self.assertFalse(bad_merged[0]["coverage_eligible"])

    def test_08_same_temporary_id_survives_cache_roundtrip(self):
        _dispatch(
            self.plan, self.requirement,
            CheckpointLLM(test_case_id="TMP-CACHE"), self.tmp)
        llm = CheckpointLLM(test_case_id="TMP-CACHE")
        second = _dispatch(self.plan, self.requirement, llm, self.tmp)
        self.assertEqual(llm.calls, 0)
        self.assertEqual(
            len(second["sub_batches"]), 3)
        all_cases = [case for batch in second["sub_batches"]
                     for case in batch["raw_cases"]]
        self.assertEqual(len(all_cases), 60)
        self.assertTrue(all(case["test_case_id"] == "TMP-CACHE"
                            for case in all_cases))
        merged = _merge_ac_subbatch_raw_cases(
            self.requirement, second)
        self.assertEqual(len(merged["merged_raw_cases"]), 60)

    def test_09_unassigned_scenarios_stay_unconsumed_after_resume(self):
        gen = AITestCaseGenerator(
            BankV1GeneratorClient(CheckpointLLM(), self.plan))
        first = _dispatch_requirement_ac_sub_batches(
            gen, self.requirement, parent_batch_id="CHECKPOINT-UNASSIGNED",
            all_document_requirements=[self.requirement],
            planner_kwargs={
                "unassigned_scenario_ids": ["UNASSIGNED-X"],
                "unassigned_scenario_count": 402,
            },
            checkpoint_dir=self.tmp)
        self.assertEqual(first["unassigned_scenarios"]["count"], 402)
        gen2 = AITestCaseGenerator(
            BankV1GeneratorClient(CheckpointLLM(), self.plan))
        second = _dispatch_requirement_ac_sub_batches(
            gen2, self.requirement, parent_batch_id="CHECKPOINT-UNASSIGNED",
            all_document_requirements=[self.requirement],
            planner_kwargs={
                "unassigned_scenario_ids": ["UNASSIGNED-X"],
                "unassigned_scenario_count": 402,
            },
            checkpoint_dir=self.tmp)
        self.assertEqual(second["cached_batch_count"], 3)
        self.assertEqual(second["unassigned_scenarios"]["count"], 402)
        self.assertFalse(second["unassigned_scenarios"]["consumed"])
        self.assertFalse(second["unassigned_scenarios"]["included_in_ac_batches"])

    def test_10_cached_dispatch_feeds_both_merge_functions(self):
        _dispatch(self.plan, self.requirement, CheckpointLLM(), self.tmp)
        llm = CheckpointLLM()
        cached = _dispatch(self.plan, self.requirement, llm, self.tmp)
        self.assertEqual(llm.calls, 0)
        self.assertEqual(cached["cached_batch_count"], 3)
        raw_merged = _merge_ac_subbatch_raw_cases(
            self.requirement, cached)
        gap_merged = _merge_ac_subbatch_requirement_gaps(
            self.requirement, cached)
        self.assertEqual(len(raw_merged["merged_raw_cases"]), 60)
        self.assertEqual(raw_merged["merge_status"], "SUCCESS")
        self.assertEqual(gap_merged["formal_gap_count"], 0)
        self.assertEqual(gap_merged["merge_status"], "SUCCESS")
        self.assertFalse(raw_merged["final_generation_pass"])
        self.assertFalse(gap_merged["final_generation_pass"])


    def test_11_checkpoint_write_failure_is_not_a_success_and_resume_retries_it(self):
        import src.graph.uat_workflow as workflow
        from unittest.mock import patch

        real_write = workflow._atomic_write_json
        attempts = {"count": 0}

        def _flaky(path, payload):
            attempts["count"] += 1
            if attempts["count"] == 2:
                raise OSError("injected checkpoint write failure")
            return real_write(path, payload)

        with patch.object(workflow, "_atomic_write_json", side_effect=_flaky):
            first = _dispatch(self.plan, self.requirement, CheckpointLLM(), self.tmp)
        self.assertEqual(attempts["count"], 3)
        self.assertEqual(len(first["checkpoint_write_errors"]), 1)
        failed_record = first["sub_batches"][1]
        self.assertEqual(failed_record["checkpoint_status"], "WRITE_FAILED")
        self.assertIn("OSError", failed_record["checkpoint_error"])
        self.assertFalse(Path(failed_record["checkpoint_path"]).is_file())
        self.assertEqual([batch["checkpoint_status"] for batch in first["sub_batches"]],
                         ["WRITTEN", "WRITE_FAILED", "WRITTEN"])
        # A failed checkpoint never becomes a fake resume success.
        def _ac_fingerprint(result):
            rows = [{
                "digest": batch.get("checkpoint_identity_digest"),
                "raw_cases": batch.get("raw_cases"),
                "audit": batch.get("ac_reference_audit"),
                "summary": batch.get("ac_reference_summary"),
            } for batch in result["sub_batches"]]
            return hashlib.sha256(json.dumps(
                rows, ensure_ascii=False, sort_keys=True,
                default=str).encode("utf-8")).hexdigest()

        def _ac_row(batch):
            return {
                "digest": batch.get("checkpoint_identity_digest"),
                "raw_cases": batch.get("raw_cases"),
                "audit": batch.get("ac_reference_audit"),
                "summary": batch.get("ac_reference_summary"),
                "gaps": batch.get("requirement_gaps"),
            }

        written = {batch["checkpoint_identity_digest"]: _ac_row(batch)
                   for batch in first["sub_batches"]
                   if batch.get("checkpoint_status") == "WRITTEN"}
        saved = sorted(self.tmp.glob("*.json"))
        self.assertEqual(len(saved), 2)
        digests = {path.name: path.read_bytes() for path in saved}
        llm = CheckpointLLM()
        second = _dispatch(self.plan, self.requirement, llm, self.tmp)
        self.assertEqual(llm.calls, 1, "failed checkpoint batch must be re-executed")
        self.assertEqual(second["cached_batch_count"], 2)
        self.assertEqual([batch["checkpoint_status"] for batch in second["sub_batches"]],
                         ["HIT_VALID", "WRITTEN", "HIT_VALID"])
        for batch in second["sub_batches"]:
            digest = batch.get("checkpoint_identity_digest")
            if digest in written:
                self.assertEqual(_ac_row(batch), written[digest],
                                 "cached AC content/mapping changed after Resume")
        for path in saved:
            self.assertEqual(path.read_bytes(), digests[path.name],
                             "previously saved checkpoint was altered")
        self.assertFalse(any(self.tmp.glob("*.tmp")))

if __name__ == "__main__":
    unittest.main(verbosity=2)




