# -*- coding: utf-8 -*-
"""API read-model tests for the Governed Repair classification artifacts.

Only already-produced Run files are read; no model call and no pipeline run.
"""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path

from uat_services import paths, quality_read, run_index


class GovernedRepairApiReadModelTests(unittest.TestCase):
    def setUp(self):
        self.run_id = f"__gov_api_{uuid.uuid4().hex[:8]}"
        self.folder = Path("data/output/runs") / self.run_id
        shutil.rmtree(self.folder, ignore_errors=True)
        (self.folder / "repair_loop").mkdir(parents=True)
        (self.folder / "bank_v1").mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.folder, ignore_errors=True)

    def _write(self, relative: str, payload) -> None:
        path = self.folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                        encoding="utf-8")

    def _seed(self):
        cases = {
            "AI-TC-001": {
                "case_id": "AI-TC-001", "requirement_id": "REQ-001",
                "classification": "PASS",
                "classification_reason": "SAME_VERSION_VALIDATOR_AND_REVIEWER_PASS",
                "rounds": [{"round": 1, "status": "REVIEWED",
                            "validator_passed": True}],
                "repair_rounds_executed": 1, "max_rounds": 3,
                "locked_version": "v-pass", "legal_version": "v-pass",
                "final_version": "v-pass", "final_case_version": "v-pass",
                "manual_review": False, "not_run_rounds": [2, 3],
            },
            "AI-TC-002": {
                "case_id": "AI-TC-002", "requirement_id": "REQ-001",
                "classification": "FALSE",
                "classification_reason": (
                    "THREE_REPAIR_ROUNDS_VALIDATOR_FAILED_NO_LEGAL_VERSION"),
                "rounds": [
                    {"round": index, "status": "REVIEWED",
                     "validator_passed": False} for index in (1, 2, 3)],
                "repair_rounds_executed": 3, "max_rounds": 3,
                "locked_version": "", "legal_version": "",
                "final_version": "v-false",
                "final_case_version": "v-false",
                "manual_review": False, "not_run_rounds": [],
            },
            "AI-TC-003": {
                "case_id": "AI-TC-003", "requirement_id": "REQ-002",
                "classification": "NEED_HUMAN",
                "classification_reason": (
                    "BUSINESS_UNRESOLVED_WITH_LEGAL_VERSION"),
                "rounds": [{"round": 1, "status": "REVIEWED",
                            "validator_passed": True}],
                "repair_rounds_executed": 1, "max_rounds": 3,
                "locked_version": "", "legal_version": "v-legal",
                "final_version": "v-legal", "final_case_version": "v-legal",
                "manual_review": True, "not_run_rounds": [2, 3],
            },
        }
        self._write("repair_loop/final_classification.json", {
            "schema_version": "BANK_V1_REPAIR_CASE_CLASSIFICATION_V2",
            "run_id": self.run_id, "max_rounds": 3, "cases": cases,
            "excluded_cases": [{"case_id": "AI-TC-002",
                                "classification": "FALSE"}],
            "rollbacks": [{"case_id": "AI-TC-003",
                           "reason": "RESTORE_LAST_LEGAL_VERSION"}],
        })
        self._write("repair_loop/governed_rounds.json", {
            "schema_version": "BANK_V1_GOVERNED_REPAIR_ROUNDS_V1",
            "run_id": self.run_id,
            "rounds": {
                "1": {"round": 1, "status": "EXECUTED", "batch_count": 1,
                      "batch_size_config": 5,
                      "batches": [["AI-TC-001", "AI-TC-002"]],
                      "authorizations": {"AI-TC-001": {"authorization_id": "A"},
                                         "AI-TC-002": {"authorization_id": "B"}},
                      "gates": {"AI-TC-001": {"gate1": {"decision": "INVESTIGATE"}}},
                      "repairs": [{"case_id": "AI-TC-001",
                                   "status": "REPAIRED"}]},
                "2": {"round": 2, "status": "EXECUTED", "batch_count": 1,
                      "batch_size_config": 5, "batches": [["AI-TC-002"]],
                      "authorizations": {"AI-TC-002": {"authorization_id": "C"}},
                      "gates": {}, "repairs": []},
                "3": {"round": 3, "status": "EXECUTED", "batch_count": 1,
                      "batch_size_config": 5, "batches": [["AI-TC-002"]],
                      "authorizations": {"AI-TC-002": {"authorization_id": "D"}},
                      "gates": {}, "repairs": []},
            },
        })
        self._write("bank_v1/repair_history.json", {
            "schema_version": "BANK_V1_CASE_REPAIR_HISTORY_V1",
            "run_id": self.run_id,
            "events": [{"case_id": "AI-TC-001", "repair_round": 1}],
            "governed_repair": {
                "schema_version": "BANK_V1_GOVERNED_REPAIR_SUMMARY_V1",
                "max_rounds": 3,
                "cases": cases,
                "counts": {"PASS": 1, "FALSE": 1, "NEED_HUMAN": 1},
                "excluded_cases": [], "rollbacks": [],
            },
        })
        self._write("final_pipeline_status.json", {
            "run_id": self.run_id, "pipeline_status": "NEEDS_REVIEW",
            "gate_status": "NEEDS_REVIEW", "pipeline_completed": False,
            "official_pass": False, "blocking_reasons": [],
        })

    def test_quality_read_exposes_real_repair_events_and_classification(self):
        self._seed()
        quality = quality_read.run_quality(self.run_id)
        self.assertTrue(quality["repair"]["available"])
        self.assertEqual(len(quality["repair"]["records"]), 1)
        self.assertTrue(quality["repair"]["governed_repair_available"])
        self.assertEqual(quality["repair"]["classification"]["counts"],
                         {"PASS": 1, "FALSE": 1, "NEED_HUMAN": 1})
        self.assertEqual(len(quality["repair"]["classification"]["cases"]), 3)
        self.assertEqual(quality["repair"]["max_rounds"], 3)
        self.assertEqual([row["round"] for row in quality["repair"]["rounds"]],
                         [1, 2, 3])
        self.assertEqual(
            quality["repair"]["rounds"][0]["batch_size_config"], 5)
        self.assertIn("repair_classification", quality["artifacts"])
        self.assertIn("governed_repair_rounds", quality["artifacts"])

    def test_run_detail_exposes_governed_repair_summary(self):
        self._seed()
        detail = run_index.run_detail(self.run_id)
        governed = detail["governed_repair"]
        self.assertTrue(governed["available"])
        self.assertEqual(governed["counts"],
                         {"PASS": 1, "FALSE": 1, "NEED_HUMAN": 1})
        self.assertEqual([row["round"] for row in governed["rounds"]],
                         [1, 2, 3])
        self.assertEqual(governed["max_rounds"], 3)

    def test_cases_api_maps_classification_per_case(self):
        from api.routers.cases import _governed_classification
        self._seed()
        rows = _governed_classification(self.run_id)
        self.assertEqual(rows["AI-TC-001"]["classification"], "PASS")
        self.assertEqual(rows["AI-TC-002"]["classification"], "FALSE")
        self.assertEqual(rows["AI-TC-003"]["classification"], "NEED_HUMAN")
        self.assertEqual(rows["AI-TC-003"]["legal_version"], "v-legal")

    def test_legacy_run_without_new_artifacts_still_reads(self):
        self._write("final_pipeline_status.json", {
            "run_id": self.run_id, "pipeline_status": "COMPLETED_WITH_GAPS",
            "gate_status": "COMPLETED_WITH_GAPS", "pipeline_completed": True,
        })
        quality = quality_read.run_quality(self.run_id)
        self.assertFalse(quality["repair"]["governed_repair_available"])
        self.assertEqual(quality["repair"]["classification"]["counts"], {})
        detail = run_index.run_detail(self.run_id)
        self.assertFalse(detail["governed_repair"]["available"])


if __name__ == "__main__":
    unittest.main()
