# -*- coding: utf-8 -*-
"""Real FastAPI read/download contract for a new Governed Repair Run.

Seeds a temporary Run from the real Worker acceptance artifacts and calls the
production routers through TestClient.  No browser, no model call, no real user
history modification.
"""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "test_artifacts/offline/governed_acceptance_evidence"
BASE_RUN = ROOT / "data/output/runs/20261102_101332"


class GovernedRepairHttpContractTests(unittest.TestCase):
    def setUp(self):
        from api import main as api_main
        from uat_services import run_index

        if not (EVIDENCE / "false_isolated").is_dir():
            self.skipTest(
                "Governed Repair acceptance evidence fixture is not distributed")
        self.run_id = "__gov_http_" + uuid.uuid4().hex[:8]
        self.folder = ROOT / "data/output/runs" / self.run_id
        shutil.rmtree(self.folder, ignore_errors=True)
        self.folder.mkdir(parents=True)
        (self.folder / "repair_loop").mkdir()
        (self.folder / "enhancement_integrity").mkdir()
        src = EVIDENCE / "false_isolated"
        for name in ("final_classification.json", "governed_rounds.json",
                     "state.json"):
            shutil.copy2(src / name, self.folder / "repair_loop" / name)
        shutil.copy2(src / "final_pipeline_status.json",
                     self.folder / "final_pipeline_status.json")
        shutil.copy2(src / "UAT_Final.xlsx", self.folder / "UAT_Final.xlsx")
        shutil.copy2(src / "repair_history.json",
                     self.folder / "enhancement_integrity"
                     / "repair_history.json")
        for name in ("Requirements_Base.json", "Requirements_Enhanced.json"):
            shutil.copy2(BASE_RUN / name, self.folder / name)
        (self.folder / "experiment_config.json").write_text(
            json.dumps({
                "run_id": self.run_id, "model": "deepseek-v4.1-flash",
                "llm_backend": "direct_api",
                "generator_prompt_version": "H0",
                "bank_v1_enabled": False,
                "input_file_name": "AI_UAT_2_Complex_Requirements.docx",
            }, ensure_ascii=False), encoding="utf-8")
        self.client = TestClient(api_main.create_app())
        self._client_cm = self.client.__enter__()
        run_index.invalidate_run_cache()
        self.headers = {"X-UAT-Client": "gov-http-test"}

    def tearDown(self):
        try:
            self._client_cm.__exit__(None, None, None)
        finally:
            shutil.rmtree(self.folder, ignore_errors=True)

    def test_history_detail_quality_artifacts_and_excel_download(self):
        response = self.client.get(
            f"/api/runs/{self.run_id}", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        detail = response.json()
        self.assertTrue(detail["governed_repair"]["available"])
        self.assertEqual(
            detail["governed_repair"]["counts"],
            {"PASS": 11, "FALSE": 1})
        self.assertEqual(
            [row["round"] for row in detail["governed_repair"]["rounds"]],
            [1, 2, 3])
        self.assertTrue(detail["final_excel"])
        self.assertTrue((ROOT / detail["final_excel"]).is_file())

        listing = self.client.get("/api/runs?page_size=200",
                                  headers=self.headers)
        self.assertEqual(listing.status_code, 200, listing.text)
        item = next(row for row in listing.json()["items"]
                    if row["run_id"] == self.run_id)
        # "completed" is the pipeline lifecycle, not an official UAT pass.
        self.assertNotEqual(item["status"], "PASS")
        self.assertTrue(item["has_final_excel"])

        quality = self.client.get(
            f"/api/runs/{self.run_id}/quality", headers=self.headers)
        self.assertEqual(quality.status_code, 200, quality.text)
        payload = quality.json()
        self.assertEqual(payload["pipeline_status"], "NEEDS_REVIEW")
        self.assertEqual(payload["gate_status"], "NEEDS_REVIEW")
        self.assertTrue(payload["repair"]["available"])
        self.assertEqual(
            payload["repair"]["classification"]["counts"],
            {"PASS": 11, "FALSE": 1, "NEED_HUMAN": 0, "NOT_RUN": 0})
        self.assertEqual(
            [row["round"] for row in payload["repair"]["rounds"]],
            [1, 2, 3])
        self.assertEqual(
            payload["repair"]["classification"]["excluded_cases"][0][
                "case_id"], "AI-TC-001")
        self.assertIn("repair_classification", payload["artifacts"])
        self.assertIn("governed_repair_rounds", payload["artifacts"])

        for artifact, expected in (
                ("repair_classification", "AI-TC-001"),
                ("governed_repair_rounds", "AI-TC-001")):
            download = self.client.get(
                f"/api/runs/{self.run_id}/quality/artifact/"
                f"{artifact}/download", headers=self.headers)
            self.assertEqual(download.status_code, 200,
                             (artifact, download.text))
            self.assertIn(
                expected.encode("utf-8"), download.content, artifact)

        exported = self.client.get(
            f"/api/runs/{self.run_id}/export?source=workspace",
            headers=self.headers)
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertTrue(exported.content.startswith(b"PK"))

        cases = self.client.get(
            f"/api/runs/{self.run_id}/cases?page_size=50",
            headers=self.headers)
        self.assertEqual(cases.status_code, 200, cases.text)
        items = cases.json()["items"]
        self.assertEqual(len(items), 11)
        self.assertEqual(
            {item["case_id"]: item.get("governed_classification")
             for item in items if item.get("governed_classification")},
            {f"AI-TC-{index:03d}": "PASS"
             for index in range(2, 13)})
        self.assertNotIn("AI-TC-001",
                         {item["case_id"] for item in items})
        from openpyxl import load_workbook
        workbook = load_workbook(
            self.folder / "UAT_Final.xlsx", read_only=True, data_only=True)
        try:
            sheet = workbook["Coverage Summary"]
            gate_status = None
            for row in sheet.iter_rows(values_only=True):
                values = [str(value or "") for value in row]
                if values and values[0] == "Final Gate Status":
                    gate_status = values[1] if len(values) > 1 else ""
            self.assertEqual(gate_status, "NEEDS_REVIEW",
                             "candidate Excel must carry the real gate status")
        finally:
            workbook.close()

    def test_old_run_without_new_artifacts_remains_readable(self):
        other = "__gov_http_old_" + uuid.uuid4().hex[:6]
        folder = ROOT / "data/output/runs" / other
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        try:
            (folder / "experiment_config.json").write_text(
                json.dumps({"run_id": other, "model": "deepseek-v4.1-flash",
                            "llm_backend": "direct_api",
                            "generator_prompt_version": "H0"}),
                encoding="utf-8")
            (folder / "final_pipeline_status.json").write_text(
                json.dumps({"run_id": other,
                            "pipeline_status": "COMPLETED_WITH_GAPS",
                            "gate_status": "COMPLETED_WITH_GAPS",
                            "pipeline_completed": True}),
                encoding="utf-8")
            from uat_services import run_index
            run_index.invalidate_run_cache()
            response = self.client.get(
                f"/api/runs/{other}", headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertFalse(
                response.json()["governed_repair"]["available"])
            quality = self.client.get(
                f"/api/runs/{other}/quality", headers=self.headers)
            self.assertEqual(quality.status_code, 200, quality.text)
            self.assertFalse(
                quality.json()["repair"]["governed_repair_available"])
        finally:
            shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
