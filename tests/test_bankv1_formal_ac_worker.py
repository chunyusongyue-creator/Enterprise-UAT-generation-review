# -*- coding: utf-8 -*-
"""BANK_V1 real-Worker Formal AC / coverage / traceability consistency."""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
DOCX = (ROOT / "data/output/runs/20261102_101332/input_document/"
        "AI_UAT_2_Complex_Requirements.docx")
BASE = ROOT / "data/output/runs/20261102_101332/Requirements_Base.json"


class BankV1FormalAcWorkerTests(unittest.TestCase):
    def test_bankv1_formal_ac_registry_and_artifacts_stay_run_scoped(self):
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "1", "UAT_BANK_V1_REACT_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT),
            env=base_env, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=300)
        output = (out or "") + "\n" + (err or "")
        self.assertEqual(proc.returncode, 0, output[-4000:])
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        try:
            bank = run_dir / "bank_v1"
            required = ("ac_ref.json", "generator_ac_claims.json",
                        "final_ac_coverage.json", "formal_evidence_registry.json",
                        "case_evidence.json", "reviewer_semantics.json")
            for name in required:
                self.assertTrue((bank / name).is_file(), name)
            status = json.loads((run_dir / "final_pipeline_status.json").read_text(
                encoding="utf-8"))
            self.assertTrue(str(status.get("pipeline_status") or "").startswith(
                "COMPLETED"), status.get("pipeline_status"))
            self.assertFalse(status.get("official_pass") is True)
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            for name in ("ac_ref.json", "generator_ac_claims.json",
                         "final_ac_coverage.json", "formal_evidence_registry.json",
                         "case_evidence.json"):
                payload = json.loads((bank / name).read_text(encoding="utf-8"))
                self.assertEqual(str(payload.get("run_id") or run_dir.name),
                                 run_dir.name, name)

            def _ids(name):
                payload = json.loads((run_dir / name).read_text(encoding="utf-8"))
                rows = payload.get("requirements") if isinstance(payload, dict) else payload
                return {r["requirement_id"] for r in rows or []}

            base_ids, enhanced_ids = _ids("Requirements_Base.json"), _ids("Requirements_Enhanced.json")
            self.assertEqual(base_ids, enhanced_ids)
            ac_ref = json.loads((bank / "ac_ref.json").read_text(encoding="utf-8"))
            cases = ac_ref.get("cases") or {}
            self.assertTrue(cases)
            for case_id, row in cases.items():
                self.assertIn(row.get("requirement_id"), base_ids, case_id)
                self.assertTrue(str(row.get("ac_ref") or "").strip(), case_id)
            claims = json.loads((bank / "generator_ac_claims.json").read_text(
                encoding="utf-8"))
            claims_json = json.dumps(claims, ensure_ascii=False)
            for req_id in base_ids:
                self.assertIn(req_id, claims_json)
            coverage = json.loads((bank / "final_ac_coverage.json").read_text(
                encoding="utf-8"))
            coverage_text = json.dumps(coverage, ensure_ascii=False)
            for req_id in base_ids:
                self.assertIn(req_id, coverage_text)
            evidence = json.loads((bank / "case_evidence.json").read_text(
                encoding="utf-8"))
            self.assertEqual(str(evidence.get("run_id") or run_dir.name),
                             run_dir.name)
            from openpyxl import load_workbook
            sheet = load_workbook(run_dir / "UAT_Final.xlsx")["UAT Test Cases"]
            header = [str(c.value or "") for c in next(sheet.iter_rows())]
            self.assertIn("Test Case ID", header)
            col = header.index("Test Case ID")
            excel_ids = {str(row[col].value or "").strip()
                         for row in sheet.iter_rows(min_row=2)}
            excel_ids.discard("")
            self.assertTrue(excel_ids)
            for case_id in cases:
                self.assertIn(case_id, excel_ids, case_id)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

