# -*- coding: utf-8 -*-
"""History summary snapshot capture for normal and review-candidate Runs."""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

from uat_services import paths, run_summary_service

ROOT = Path(__file__).resolve().parents[1]
MANUAL_XLSX = ROOT / "data/input/复杂requirement/AI_UAT_2_人工手写案例.xlsx"


class RunSummarySnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = ROOT / ("__summary_snapshot_" + uuid.uuid4().hex[:8])
        self.runs = self.tmp / "data" / "output" / "runs"
        self.runs.mkdir(parents=True)
        self.run_id = "__summary_run_" + uuid.uuid4().hex[:6]
        self.folder = self.runs / self.run_id
        self.folder.mkdir()
        for name in ("UAT_Final.xlsx", "UAT_Initial.xlsx"):
            shutil.copy2(MANUAL_XLSX, self.folder / name)
        requirements = {"requirements": [
            {"requirement_id": "REQ-001", "title": "Transfer",
             "description": "External transfer", "acceptance_criteria": ["AC1"]},
            {"requirement_id": "REQ-002", "title": "Reversal",
             "description": "Transaction reversal", "acceptance_criteria": ["AC2"]},
        ]}
        for name in ("Requirements_Base.json", "Requirements_Enhanced.json"):
            (self.folder / name).write_text(
                json.dumps(requirements, ensure_ascii=False), encoding="utf-8")
        (self.folder / "experiment_config.json").write_text(json.dumps({
            "run_id": self.run_id, "model": "deepseek-v4.1-flash",
            "llm_backend": "direct_api", "generator_prompt_version": "H2",
            "source_requirement_mode": "AUTO_ENHANCED",
        }), encoding="utf-8")
        (self.folder / "final_pipeline_status.json").write_text(json.dumps({
            "run_id": self.run_id, "pipeline_status": "COMPLETED_WITH_REVIEW",
            "gate_status": "COMPLETED_WITH_REVIEW", "pipeline_completed": True,
            "official_pass": False,
            "checks": {"graph": "PASS", "python_quality": "PASS",
                       "validator": "NEEDS_EVIDENCE", "reviewer": "PASS",
                       "repair": "PASS"},
            "coverage": {"status": "CANDIDATE_COVERAGE_COMPLETE",
                         "total_formal_acs": 12},
        }), encoding="utf-8")
        (self.folder / "generation_metrics.json").write_text(json.dumps({
            "requirement_count": 2, "initial_case_count": 11,
            "final_case_count": 11, "repair_rounds": 0,
            "initial_coverage_pct": 100.0, "final_coverage_pct": 100.0,
            "wall_elapsed_seconds": 12.5,
            "usage": {"recorded_successful_calls": 3,
                      "input_tokens": 100, "output_tokens": 50,
                      "reasoning_tokens": 10},
        }), encoding="utf-8")
        (self.folder / "bank_v1").mkdir()
        (self.folder / "bank_v1" / "final_validation.json").write_text(json.dumps({
            "counts": {"PASS": 9, "FAIL": 0, "NEEDS_EVIDENCE": 2},
            "counts_v2": {"PASS": 10, "FAIL": 0, "NEEDS_EVIDENCE": 1},
            "evidence_counts": {"PASS": 0, "FAIL": 0, "NEEDS_EVIDENCE": 11},
        }), encoding="utf-8")
        (self.folder / "bank_v1" / "final_ac_coverage.json").write_text(json.dumps({
            "total_formal_acs": 12, "candidate_coverage_status":
            "CANDIDATE_COVERAGE_COMPLETE",
        }), encoding="utf-8")
        (self.folder / "repair_loop").mkdir()
        (self.folder / "repair_loop" / "final_classification.json").write_text(
            json.dumps({"cases": {"AI-TC-001": {"classification": "PASS"},
                                  "AI-TC-002": {"classification": "NEED_HUMAN"}},
                        "counts": {}}), encoding="utf-8")
        self.patch = mock.patch.multiple(
            paths, PROJECT_ROOT=self.tmp, RUNS_DIR=self.runs,
            OUTPUT_DIR=self.tmp / "data" / "output",
            TASK_CONTEXT_DIR=self.tmp / "data" / "output" / "_uat_task_context",
            CLARIFICATION_DIR=self.tmp / "data" / "output" / "_uat_clarifications",
            PREFLIGHT_RECORD_DIR=self.tmp / "data" / "output" / "_uat_preflight_records",
        )
        self.patch.start()
        for name in ("_uat_task_context", "_uat_clarifications",
                     "_uat_preflight_records"):
            (self.tmp / "data" / "output" / name).mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.patch.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_candidate_run_captures_complete_snapshot(self):
        result = run_summary_service.capture_if_needed(self.run_id)
        self.assertEqual(result, {"captured": True, "reason": "OK"})
        archive = self.folder / "generation_history" / "completion_summary.json"
        self.assertTrue(archive.is_file())
        summary = json.loads(archive.read_text("utf-8"))["summary"]
        self.assertEqual(summary["final_pipeline_status"],
                         "COMPLETED_WITH_REVIEW")
        self.assertEqual(summary["model"], "deepseek-v4.1-flash")
        self.assertEqual(summary["formal_ac_count"], 12)
        self.assertEqual(summary["validator_counts_v1"]["NEEDS_EVIDENCE"], 2)
        self.assertEqual(summary["validator_counts_v2"]["NEEDS_EVIDENCE"], 1)
        self.assertEqual(summary["input_tokens"], 100)
        self.assertEqual(summary["output_tokens"], 50)
        self.assertEqual(summary["total_tokens"], 150)
        self.assertEqual(summary["token_usage_status"], "RECORDED")
        self.assertEqual(summary["pass_count"], 1)
        self.assertEqual(summary["need_human_count"], 1)
        self.assertEqual(summary["false_count"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
