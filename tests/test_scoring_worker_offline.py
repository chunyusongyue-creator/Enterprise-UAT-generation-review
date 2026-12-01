"""Recovered offline test: scoring worker input mapping/metadata/result files.

Source: Session temporary ``.tmp_scoring_check.py`` and
``.tmp_check_worker_deepseek.py``.  The real scoring worker is executed; only
UATScoringService is replaced by a deterministic fake.  No model is called.
"""
from __future__ import annotations

import json
import sys
import shutil
import uuid
from contextlib import contextmanager
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from uat_services import case_store
import uat_services.scoring_worker as worker
import src.evaluation.uat_scoring as scoring_module

ROOT = Path(__file__).resolve().parents[1]
MANUAL_XLSX = ROOT / "data/input/复杂requirement/AI_UAT_2_人工手写案例.xlsx"


@contextmanager
def _workdir(root: Path):
    work = root / ("scoring_" + uuid.uuid4().hex)
    work.mkdir()
    try:
        yield str(work)
    finally:
        shutil.rmtree(work, ignore_errors=True)


class _FakeScoringService:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def score_cases(self, cases, progress_callback=None):
        if progress_callback:
            progress_callback(1, 1, "fake semantic scoring")
        return [{
            "case_id": "AI-TC-001", "requirement_ids": ["REQ-001"],
            "requirement_match": "MATCHED", "total_score": 88,
            "max_score": 100, "percentage": 88,
            "dimensions": [{"name": "accuracy", "score": 88}],
            "strengths": [], "weaknesses": [], "recommendations": [],
            "score_status": "SCORED", "error": "",
        }]


class ScoringWorkerOfflineTests(unittest.TestCase):
    def test_deepseek_fallback_worker_writes_metadata_and_results(self):
        tmp_root = Path(__file__).resolve().parent.parent / "test_artifacts" / "offline"
        tmp_root.mkdir(parents=True, exist_ok=True)
        with _workdir(tmp_root) as tmp:
            root = Path(tmp)
            rows = [
                {"Test Case ID": "AI-TC-001", "Requirement ID": "REQ-001",
                 "Scenario": "valid", "Preconditions": "none", "Test Data": "{}",
                 "Steps": "1. do", "Expected Result": "ok", "Test Type": "positive",
                 "Priority": "P1"},
                {"Test Case ID": "AI-TC-002", "Requirement ID": "UNKNOWN",
                 "Scenario": "unmatched", "Preconditions": "none", "Test Data": "{}",
                 "Steps": "1. do", "Expected Result": "ok", "Test Type": "positive",
                 "Priority": "P1"},
            ]
            uat = root / "UAT_Final.xlsx"
            uat.write_bytes(case_store.workbook_bytes(rows))
            requirements = root / "Requirements_Base.json"
            requirements.write_text(json.dumps({"requirements": [{
                "requirement_id": "REQ-001", "title": "T", "description": "D",
                "acceptance_criteria": ["AC1"]}]}, ensure_ascii=False), encoding="utf-8")
            job = root / "job"
            job.mkdir()
            config = {
                "job_id": "offline-scoring", "run_id": "", "source": "upload",
                "source_label": "upload:offline", "uat_path": str(uat),
                "requirements_path": str(requirements), "gaps_path": "",
                "model": "deepseek-v4.1-flash", "backend": "direct_api",
                "timeout": 60, "batch_size": 10,
                "evaluator_fallback_used": True,
                "evaluator_fallback_reason": "test fallback",
                "result_dir": str(job / "result"),
                "log_path": str(job / "log.txt"),
                "status_path": str(job / "status.json"),
                "started_at": "test",
            }
            (job / "config.json").write_text(json.dumps(config), encoding="utf-8")
            original_root = worker.ROOT
            original_argv = sys.argv
            try:
                worker.ROOT = root
                sys.argv = ["scoring_worker.py", str(job / "config.json")]
                with patch.object(scoring_module, "UATScoringService",
                                  _FakeScoringService):
                    code = worker.main()
            finally:
                worker.ROOT = original_root
                sys.argv = original_argv
            self.assertEqual(code, 0)
            status = json.loads((job / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "completed")
            results = json.loads((job / "result" / "evaluation_results.json")
                                 .read_text(encoding="utf-8"))
            self.assertEqual([r["case_id"] for r in results],
                             ["AI-TC-001", "AI-TC-002"])
            self.assertEqual(results[0]["score_status"], "SCORED")
            self.assertEqual(results[1]["score_status"], "UNMATCHED_REQUIREMENT")
            metadata = json.loads((job / "result" / "evaluation_run_metadata.json")
                                  .read_text(encoding="utf-8"))
            self.assertEqual(metadata["evaluator_backend"], "direct_api")
            self.assertEqual(metadata["evaluator_model_id"], "deepseek-v4.1-flash")
            self.assertTrue(metadata["fallback_evaluator"])
            self.assertTrue(metadata["evaluation_prompt_sha256"])
            self.assertEqual(metadata["ac_statistics"]["available"], False)


class _FakeEchoScoringService:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def score_cases(self, cases, progress_callback=None):
        if progress_callback:
            progress_callback(len(cases), len(cases), "fake semantic scoring")
        return [{
            "case_id": case["case_id"], "requirement_ids": ["REQ-001"],
            "requirement_match": "MATCHED", "total_score": 90,
            "max_score": 100, "percentage": 90,
            "dimensions": [{"name": "accuracy", "score": 90}],
            "strengths": [], "weaknesses": [], "recommendations": [],
            "score_status": "SCORED", "error": "",
        } for case in cases]


class ManualExcelScoringReadTests(unittest.TestCase):
    def test_manual_missing_dimension_workbook_reads_three_cases(self):
        headers, rows = case_store.read_workbook(MANUAL_XLSX)
        self.assertIn("Test Case ID", headers)
        self.assertIn("Requirement ID", headers)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["Test Case ID"], "TC-TRANSFER-004")
        self.assertEqual(rows[0]["Requirement ID"], "REQ-001")
        self.assertTrue(rows[0]["Test Steps"])
        self.assertTrue(rows[0]["Expected Result"])
        self.assertTrue(rows[0]["Preconditions"])
        self.assertTrue(rows[0]["Test Data"])

    def test_internal_final_and_multi_blank_sheets(self):
        internal_rows = [{
            "Test Case ID": f"AI-TC-{index:03d}",
            "Requirement ID": "REQ-001",
            "Scenario": f"Synthetic scoring fixture {index}",
            "Preconditions": "P", "Test Data": "D", "Test Steps": "Steps",
            "Expected Result": "Expected",
        } for index in range(1, 12)]
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "UAT Test Cases"
        headers = list(internal_rows[0])
        sheet.append(headers)
        for row in internal_rows:
            sheet.append([row.get(name) for name in headers])
        from io import BytesIO
        buffer = BytesIO()
        workbook.save(buffer)
        headers, internal = case_store.read_workbook(buffer.getvalue())
        self.assertEqual(len(internal), 11)
        workbook = Workbook()
        workbook.active.title = "Coverage Summary"
        workbook.active.append(["Metric", "Value"])
        workbook.active.append(["Total", "1"])
        trace = workbook.create_sheet("Traceability Matrix")
        trace.append(["Requirement ID", "Test Case IDs", "Test Case Count"])
        trace.append(["REQ-001", "TC-1", "1"])
        workbook.create_sheet("Blank")
        sheet = workbook.create_sheet("UAT Test Cases")
        sheet.append(["Test Case ID", "Requirement ID", "Scenario",
                      "Preconditions", "Test Data", "Test Steps",
                      "Expected Result"])
        sheet.append(["TC-1", "REQ-001", "S", "P", "D", "Steps", "Expected"])
        sheet.append([None, None, None, None, None, None, None])
        from io import BytesIO
        buffer = BytesIO()
        workbook.save(buffer)
        headers, rows = case_store.read_workbook(buffer.getvalue())
        self.assertEqual(headers[0], "Test Case ID")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["Test Case ID"], "TC-1")

    def test_workbook_without_case_header_returns_no_cases(self):
        workbook = Workbook()
        workbook.active.title = "Coverage Summary"
        workbook.active.append(["Metric", "Value"])
        workbook.active.append(["Total", "1"])
        from io import BytesIO
        buffer = BytesIO()
        workbook.save(buffer)
        headers, rows = case_store.read_workbook(buffer.getvalue())
        self.assertEqual((headers, rows), ([], []))

    def test_no_case_workbook_worker_fails_explicitly(self):
        root = ROOT / "test_artifacts" / "offline"
        root.mkdir(parents=True, exist_ok=True)
        with _workdir(root) as tmp:
            job = Path(tmp) / "job"
            job.mkdir()
            no_cases = job / "no_cases.xlsx"
            workbook = Workbook()
            workbook.active.title = "Coverage Summary"
            workbook.active.append(["Metric", "Value"])
            workbook.active.append(["Total", "1"])
            workbook.save(no_cases)
            requirements = job / "Requirements_Base.json"
            requirements.write_text(json.dumps({"requirements": [{
                "requirement_id": "REQ-001", "title": "T", "description": "D"}]}),
                encoding="utf-8")
            config = {
                "job_id": "no-case-scoring", "run_id": "", "source": "upload",
                "source_label": "empty", "uat_path": str(no_cases),
                "requirements_path": str(requirements), "gaps_path": "",
                "model": "deepseek-v4.1-flash", "backend": "direct_api",
                "timeout": 60, "batch_size": 10,
                "result_dir": str(job / "result"),
                "log_path": str(job / "log.txt"),
                "status_path": str(job / "status.json"),
                "started_at": "test",
            }
            config_path = job / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            original_root, original_argv = worker.ROOT, sys.argv
            try:
                worker.ROOT = job
                sys.argv = ["scoring_worker.py", str(config_path)]
                code = worker.main()
            finally:
                worker.ROOT, sys.argv = original_root, original_argv
            self.assertEqual(code, 1)
            status = json.loads((job / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "failed")
            self.assertIn("未识别到有效测试案例", status["error"])
            self.assertFalse((job / "result" / "evaluation_results.json").exists())

    def test_manual_excel_enters_worker_with_fake_model_and_saves_results(self):
        root = ROOT / "test_artifacts" / "offline"
        root.mkdir(parents=True, exist_ok=True)
        with _workdir(root) as tmp:
            job = Path(tmp) / "job"
            job.mkdir()
            requirements = job / "Requirements_Base.json"
            requirements.write_text(json.dumps({"requirements": [{
                "requirement_id": "REQ-001", "title": "T", "description": "D",
                "acceptance_criteria": ["AC1"]}]}), encoding="utf-8")
            config = {
                "job_id": "manual-offline-scoring", "run_id": "",
                "source": "upload", "source_label": "manual",
                "uat_path": str(MANUAL_XLSX),
                "requirements_path": str(requirements), "gaps_path": "",
                "model": "deepseek-v4.1-flash", "backend": "direct_api",
                "timeout": 60, "batch_size": 10,
                "result_dir": str(job / "result"),
                "log_path": str(job / "log.txt"),
                "status_path": str(job / "status.json"),
                "started_at": "test",
            }
            config_path = job / "config.json"
            config_path.write_text(json.dumps(config), encoding="utf-8")
            original_root, original_argv = worker.ROOT, sys.argv
            try:
                worker.ROOT = job
                sys.argv = ["scoring_worker.py", str(config_path)]
                with patch.object(scoring_module, "UATScoringService",
                                  _FakeEchoScoringService):
                    code = worker.main()
            finally:
                worker.ROOT, sys.argv = original_root, original_argv
            self.assertEqual(code, 0)
            status = json.loads((job / "status.json").read_text(encoding="utf-8"))
            self.assertEqual(status["status"], "completed")
            self.assertEqual(status["total_cases"], 3)
            results = json.loads((job / "result" / "evaluation_results.json")
                                 .read_text(encoding="utf-8"))
            self.assertEqual([item["case_id"] for item in results],
                             ["TC-TRANSFER-004", "TC-TXN-003", "TC-TXN-005"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
