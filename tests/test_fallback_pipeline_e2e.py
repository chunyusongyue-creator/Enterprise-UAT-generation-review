# -*- coding: utf-8 -*-
"""Full offline Pipeline E2E through the REAL ai_main.py on both failed Runs.

The captured historical ``Requirements_Enhanced.json`` is injected as the AI
enhancement response (Fake LLM at the real client boundary), while the Base +
approved clarifications are the real files.  The production Guard, Generator,
Validator, Reviewer and Final Gate run unchanged.

Proves: Guard -> ENHANCEMENT_FALLBACK_CLARIFIED -> Generator receives the
Clarified requirement (formal ACs + human supplement, no AI-only AC).
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
RUN_IDS = ("20261123_044413", "20261123_054218")


def _run_dir(run_id):
    return ROOT / "data" / "output" / "runs" / run_id


class FallbackPipelineE2ETests(unittest.TestCase):
    def _execute(self, run_id):
        run = _run_dir(run_id)
        if not (run / "Requirements_Enhanced.json").is_file():
            self.skipTest(f"{run_id} is not present")
        docx = next((run / "input_document").glob("*.docx"))
        tmp = (ROOT / f"__fallback_e2e_{uuid.uuid4().hex[:8]}").resolve()
        tmp.mkdir()
        self.addCleanup(shutil.rmtree, tmp, True)
        doc = tmp / docx.name
        shutil.copy2(docx, doc)

        env = dict(os.environ)
        env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "1",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_ENHANCED_FIXTURE": str(
                run / "Requirements_Enhanced.json"),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_CLARIFICATIONS_PATH": str(
                run / "bank_v1" / "clarifications_applied.json"),
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), str(doc)], cwd=str(ROOT),
            env=env, text=True, encoding="utf-8", errors="replace",
            capture_output=True, timeout=600)
        out = (result.stdout or "") + "\n" + (result.stderr or "")
        match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", out)
        self.assertIsNotNone(match, out[-4000:])
        new_dirs = [d for d in ast.literal_eval(match.group(1))
                    if Path(d).name not in before]
        self.assertEqual(len(new_dirs), 1, new_dirs)
        run_dir = Path(new_dirs[0])
        self.addCleanup(shutil.rmtree, run_dir, True)
        return run_dir, out

    def _guard(self, run_dir):
        path = run_dir / "bank_v1" / "enhancement_integrity_report.json"
        if not path.is_file():
            path = run_dir / "enhancement_integrity" / (
                "enhancement_integrity_report.json")
        return json.loads(path.read_text(encoding="utf-8"))

    def _verified(self, run_dir):
        path = run_dir / "Requirements_Verified_Enhanced.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        return {str(item.get("requirement_id")): item
                for item in data.get("requirements") or []}

    def _assert_fallback(self, run_id):
        run_dir, out = self._execute(run_id)
        guard = self._guard(run_dir)
        self.assertEqual(guard.get("overall_status"),
                         "ENHANCEMENT_FALLBACK_CLARIFIED",
                         out[-3000:])
        self.assertFalse(guard.get("blocking"))
        self.assertTrue(guard.get("fallback_requirement_ids"))

        status = json.loads(
            (run_dir / "final_pipeline_status.json").read_text(encoding="utf-8"))
        self.assertNotEqual(status.get("pipeline_status"), "EXECUTION_FAILED",
                            status.get("blocking_reasons"))

        verified = self._verified(run_dir)
        self.assertIn("REQ-001", verified)
        self.assertIn("REQ-002", verified)
        for req in verified.values():
            acs = [str(ac) for ac in (req.get("acceptance_criteria") or [])]
            self.assertFalse(any("notification must be sent" in ac
                                 for ac in acs), acs)
            self.assertFalse(any("REVERSED" in ac for ac in acs), acs)
        self.assertIn("REVERSED",
                      str(verified["REQ-002"].get("description") or ""))

        excel = run_dir / "UAT_Final.xlsx"
        self.assertTrue(excel.is_file(), out[-3000:])
        self.assertGreater(excel.stat().st_size, 0)
        return run_dir, guard, verified

    def test_run_044413_fallback_pipeline(self):
        self._assert_fallback("20261123_044413")

    def test_run_054218_fallback_pipeline(self):
        self._assert_fallback("20261123_054218")


if __name__ == "__main__":
    unittest.main(verbosity=2)
