# -*- coding: utf-8 -*-
"""Case repair history and Escalation Gate tests; no API calls."""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path

from bank_uat.issue_controller import (
    GlobalIssueController,
    evaluate_escalation_eligibility,
    evaluate_second_repair_eligibility,
)
from bank_uat.repair_history import (
    build_case_repair_history,
    case_fingerprint,
)
from src.models.requirement import Requirement
from src.models.test_case import TestCase


def _case(case_id="TC-1", scenario="old"):
    return TestCase(
        test_case_id=case_id,
        requirement_id="R",
        scenario=scenario,
        preconditions=[],
        test_data={},
        test_steps=["old step"],
        expected_result="expected",
        test_type="Positive",
        priority="High",
        ac_ref="原文第1条",
        ac_reason="base",
    )


class RepairHistoryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__repair_history_test")
        shutil.rmtree(self.root, ignore_errors=True)
        (self.root / "repair_batches").mkdir(parents=True)
        self.initial = [_case("TC-1", "old")]
        self.final = [_case("TC-1", "repaired")]
        self.review = {
            "passed": False,
            "issues": [{
                "issue_id": "ISS-1",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "recommended_action": "rewrite",
            }],
        }
        (self.root / "repair_batches" / "round_1_x_success.json").write_text(
            json.dumps({
                "round": 1,
                "batch_ids": ["TC-1"],
                "repaired_test_cases": [{
                    "test_case_id": "TC-1",
                    "requirement_id": "R",
                    "repair_status": "repaired",
                }],
            }), encoding="utf-8")
        self.observation_path = (
            self.root / "repair_batches"
            / "repair_review_observations.json")
        self.observation_path.write_text(json.dumps({
            "schema_version": "BANK_V1_REPAIR_REVIEW_OBSERVATIONS_V1",
            "events": [{
                "case_id": "TC-1",
                "repair_round": 1,
                "repair_checkpoint_file": "round_1_x_success.json",
                "reviewer_input_case_fingerprint": case_fingerprint(
                    self.final[0]),
                "reviewer_executed": True,
                "reviewer_execution_status": "COMPLETED",
                "reviewer_passed": False,
                "remaining_issue_ids": ["ISS-1"],
            }],
        }), encoding="utf-8")
        (self.root / "repair_batches"
         / "repair_round_diffs.json").write_text(json.dumps({
             "events": [{
                 "case_id": "TC-1",
                 "repair_round": 1,
                 "before_fingerprint": case_fingerprint(self.initial[0]),
                 "after_fingerprint": case_fingerprint(self.final[0]),
                 "changed_fields": ["scenario"],
                 "targeted_case_fields": ["scenario"],
                 "formal_evidence_refs_targeted": [],
             }],
         }), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _history(self, review=None):
        return build_case_repair_history(
            self.root, run_id="RUN-1",
            initial_cases=self.initial,
            final_cases=self.final,
            review_result=self.review if review is None else review)

    def _gate(self, history, *, uncertainty="conflict", version=None,
              budget_used=0, budget_max=2, attempt=0, already=None):
        case = self.final[0]
        return evaluate_escalation_eligibility(
            {
                "issue_id": "ISS-1",
                "test_case_id": "TC-1",
                "requirement_id": "R",
                "case_version": version or case_fingerprint(case),
                "uncertainty": uncertainty,
            },
            repair_history=history,
            current_cases={"TC-1": case},
            review_result=self.review,
            enabled=True,
            budget_used=budget_used,
            budget_max=budget_max,
            attempt_count=attempt,
            max_attempts=2,
            already_investigated_versions=already or [],
        )

    def test_history_records_real_checkpoint_and_unresolved_issue(self):
        history = self._history()
        self.assertTrue(history["history_available"])
        event = history["events"][0]
        self.assertTrue(event["repair_executed"])
        self.assertTrue(event["reviewer_rechecked"])
        self.assertEqual(event["reviewer_result"], "FAIL")
        self.assertEqual(event["remaining_issue_ids"], ["ISS-1"])
        self.assertEqual(event["after_fingerprint"],
                         case_fingerprint(self.final[0]))

    def test_repair_success_without_remaining_issue_is_not_eligible(self):
        self.observation_path.write_text(json.dumps({
            "schema_version": "BANK_V1_REPAIR_REVIEW_OBSERVATIONS_V1",
            "events": [{
                "case_id": "TC-1",
                "repair_round": 1,
                "repair_checkpoint_file": "round_1_x_success.json",
                "reviewer_input_case_fingerprint": case_fingerprint(
                    self.final[0]),
                "reviewer_executed": True,
                "reviewer_execution_status": "COMPLETED",
                "reviewer_passed": True,
                "remaining_issue_ids": [],
            }],
        }), encoding="utf-8")
        history = self._history(review={"passed": True, "issues": []})
        self.assertFalse(self._gate(history)["eligible"])

    def test_missing_review_observation_is_not_rechecked(self):
        self.observation_path.unlink()
        history = self._history()
        self.assertFalse(history["events"][0]["reviewer_rechecked"])
        self.assertEqual(
            history["events"][0]["reviewer_result"], "NOT_RECHECKED")
        self.assertFalse(self._gate(history)["eligible"])

    def test_no_history_is_not_eligible(self):
        empty = {
            "history_available": False, "events": []}
        self.assertFalse(self._gate(empty)["eligible"])

    def test_other_case_repair_does_not_match(self):
        empty = {
            "history_available": True,
            "events": [{
                "case_id": "OTHER", "requirement_id": "R",
                "repair_executed": True, "reviewer_rechecked": True,
                "reviewer_result": "FAIL",
                "after_fingerprint": case_fingerprint(self.final[0]),
            }],
        }
        self.assertFalse(self._gate(empty)["eligible"])

    def test_no_uncertainty_is_not_eligible(self):
        self.assertFalse(self._gate(self._history(), uncertainty="")[
            "eligible"])

    def test_budget_and_duplicate_versions_block(self):
        history = self._history()
        gate = self._gate(history, budget_used=2, budget_max=2)
        self.assertFalse(gate["eligible"])
        gate = self._gate(
            history, already=[case_fingerprint(self.final[0])])
        self.assertFalse(gate["eligible"])
        self.assertEqual(gate["eligibility_status"],
                         "DUPLICATE_INVESTIGATION_FOR_CASE_VERSION")

    def test_stale_case_version_is_not_eligible(self):
        self.assertFalse(
            self._gate(self._history(), version="stale")["eligible"])

    def test_all_three_conditions_are_eligible(self):
        gate = self._gate(self._history())
        self.assertTrue(gate["eligible"])
        self.assertTrue(gate["repair_history_confirmed"])
        self.assertTrue(gate["investigable_uncertainty_confirmed"])
        self.assertTrue(gate["budget_available"])


class StrictResolvedTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__issue_resolved_test")
        shutil.rmtree(self.root, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _run(self, observation):
        controller = GlobalIssueController(
            self.root, "RUN-1", max_model_calls=2)
        issue = controller.submit(
            stage="reviewer",
            issue_type="STEP_EXPECT_CONTRADICTION",
            target_id="TC-1",
            requirement_id="R",
        )
        return controller.handle(
            issue,
            investigator=lambda item: {"summary": "conflict"},
            repairer=lambda item, evidence: "repaired",
            observer=lambda item, evidence, repaired: observation,
        )

    def _valid(self):
        return {
            "resolved": True,
            "case_version": "v1",
            "ac_ref_status": "MAPPED",
            "reviewer": {"passed": True},
            "validator": {"passed": True},
        }

    def test_valid_observation_can_resolve(self):
        self.assertEqual(self._run(self._valid())["status"], "RESOLVED")

    def test_missing_validator_cannot_resolve(self):
        observation = self._valid()
        observation.pop("validator")
        self.assertNotEqual(self._run(observation)["status"], "RESOLVED")

    def test_validator_none_cannot_resolve(self):
        observation = self._valid()
        observation["validator"] = None
        self.assertNotEqual(self._run(observation)["status"], "RESOLVED")

    def test_validator_fail_cannot_resolve(self):
        observation = self._valid()
        observation["validator"] = {"passed": False}
        self.assertNotEqual(self._run(observation)["status"], "RESOLVED")

    def test_reviewer_fail_cannot_resolve(self):
        observation = self._valid()
        observation["reviewer"] = {"passed": False}
        self.assertNotEqual(self._run(observation)["status"], "RESOLVED")

    def test_missing_case_version_cannot_resolve(self):
        observation = self._valid()
        observation.pop("case_version")
        self.assertNotEqual(self._run(observation)["status"], "RESOLVED")

    def test_invalid_ac_status_cannot_resolve(self):
        observation = self._valid()
        observation["ac_ref_status"] = "NEEDS_EVIDENCE"
        self.assertNotEqual(self._run(observation)["status"], "RESOLVED")


class SecondRepairGateTests(unittest.TestCase):
    def setUp(self):
        self.case = _case("TC-1", "repaired")
        self.case.ac_reference_status = "MAPPED"
        self.version = case_fingerprint(self.case)
        self.issue = {
            "issue_id": "ISS-1",
            "test_case_id": "TC-1",
            "requirement_id": "R",
        }
        self.gate1 = {
            "eligible": True,
            "run_id": "RUN-1",
            "case_version": self.version,
        }
        self.investigation = {
            "new_evidence_refs": [{"source": "BASE", "ref": "FACT-1"}],
            "related_issue_ids": ["ISS-1"],
            "proposed_action": "rewrite",
            "proposed_change_fields": ["test_steps"],
        }
        self.previous = {
            "reviewer_result": "FAIL",
            "evidence_refs": [],
            "changed_fields": ["expected_result"],
        }

    def _gate(self, **overrides):
        kwargs = {
            "gate1": self.gate1,
            "investigation": self.investigation,
            "current_case": self.case,
            "previous_repair": self.previous,
            "remaining_budget": 3,
            "extra_repair_count": 0,
            "executed_action_fingerprints": [],
        }
        kwargs.update(overrides)
        return evaluate_second_repair_eligibility(
            self.issue, **kwargs)

    def test_new_formal_evidence_and_new_scope_is_eligible(self):
        gate = self._gate()
        self.assertTrue(gate["eligible"])
        self.assertEqual(gate["stop_reason"], "ALL_CONDITIONS_MET")

    def test_verified_previous_diff_can_substitute_evidence_availability(self):
        previous = dict(self.previous)
        previous["previous_repair_evidence_available"] = False
        previous["change_record_verified"] = True
        gate = self._gate(previous_repair=previous)
        self.assertTrue(gate["eligible"])

    def test_no_new_evidence_is_not_eligible(self):
        investigation = dict(self.investigation)
        investigation["new_evidence_refs"] = []
        self.assertFalse(self._gate(investigation=investigation)["eligible"])

    def test_bank_hint_is_not_formal_evidence(self):
        investigation = dict(self.investigation)
        investigation["new_evidence_refs"] = [
            {"source": "BANK_UAT", "ref": "GENERIC-RISK"}]
        self.assertFalse(self._gate(investigation=investigation)["eligible"])

    def test_evidence_not_related_to_issue_is_not_eligible(self):
        investigation = dict(self.investigation)
        investigation["related_issue_ids"] = ["OTHER"]
        self.assertFalse(self._gate(investigation=investigation)["eligible"])

    def test_same_change_scope_is_not_eligible(self):
        previous = dict(self.previous)
        previous["changed_fields"] = ["test_steps"]
        self.assertFalse(self._gate(previous_repair=previous)["eligible"])

    def test_delete_is_not_supported(self):
        investigation = dict(self.investigation)
        investigation["proposed_action"] = "delete"
        self.assertFalse(self._gate(investigation=investigation)["eligible"])

    def test_stale_case_version_is_not_eligible(self):
        gate1 = dict(self.gate1)
        gate1["case_version"] = "stale"
        self.assertFalse(self._gate(gate1=gate1)["eligible"])

    def test_invalid_ac_identity_is_not_eligible(self):
        self.case.ac_reference_status = "NEEDS_EVIDENCE"
        self.assertFalse(self._gate()["eligible"])

    def test_insufficient_budget_is_not_eligible(self):
        self.assertFalse(self._gate(remaining_budget=1)["eligible"])

    def test_second_extra_repair_is_not_eligible(self):
        self.assertFalse(self._gate(extra_repair_count=1)["eligible"])

    def test_duplicate_action_fingerprint_is_not_eligible(self):
        first = self._gate()
        self.assertFalse(self._gate(
            executed_action_fingerprints=[
                first["action_fingerprint"]])["eligible"])


if __name__ == "__main__":
    unittest.main()
