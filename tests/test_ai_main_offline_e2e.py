# -*- coding: utf-8 -*-
"""Execute the real ai_main.py offline and inspect the exported XLSX.

The launcher blocks sockets, installs a schema-aware fake LLM before runpy,
and then executes the actual production script.  No paid API is called.
"""
from __future__ import annotations

import json
import ast
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
FIXTURE = (ROOT / "data/input/Guru99 Bank manual testing/"
           "modefied data 10+15/（10）Guru99_Requirements.docx")


class AiMainOfflineE2ETests(unittest.TestCase):
    def test_real_ai_main_exports_final_xlsx_offline(self):
        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
        })
        before = {
            path.name for path in (ROOT / "data/output/runs").iterdir()
            if path.is_dir()} if (ROOT / "data/output/runs").is_dir() else set()
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(FIXTURE)],
            cwd=str(ROOT), env=env, text=True, encoding="utf-8",
            errors="replace", capture_output=True, timeout=240)
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output)
        self.assertIsNotNone(match, output[-4000:])
        new_dirs = ast.literal_eval(match.group(1))
        self.assertTrue(new_dirs, output[-4000:])
        run_dir = Path(new_dirs[-1])
        try:
            final_status = json.loads(
                (run_dir / "final_pipeline_status.json").read_text(
                    encoding="utf-8"))
            # The fixture has no formal evidence, so the real Final Gate must
            # not be reported as PASS.
            self.assertNotEqual(final_status.get("status"), "PASS")
            self.assertTrue((run_dir / "UAT_Initial.xlsx").is_file())
            self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())
            workbook = load_workbook(run_dir / "UAT_Final.xlsx")
            sheet = workbook["UAT Test Cases"]
            headers = [sheet.cell(1, column).value
                       for column in range(1, sheet.max_column + 1)]
            self.assertEqual(len(headers), 10)
            self.assertEqual(headers[0], "Test Case ID")
            self.assertEqual(headers[1], "Requirement ID")
            self.assertGreater(sheet.max_row, 1)
            case_ids = [sheet.cell(row, 1).value
                        for row in range(2, sheet.max_row + 1)]
            requirement_ids = [sheet.cell(row, 2).value
                               for row in range(2, sheet.max_row + 1)]
            self.assertTrue(all(case_ids))
            self.assertTrue(all(requirement_ids))
            self.assertEqual(len(case_ids), len(set(case_ids)))
            self.assertTrue((run_dir / "UAT_Final.xlsx").stat().st_size > 0)
        finally:
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
