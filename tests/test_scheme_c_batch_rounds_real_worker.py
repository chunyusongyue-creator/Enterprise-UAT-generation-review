# -*- coding: utf-8 -*-
"""Real Worker: Scheme C controller wired into the existing Batch Repair loop.

Uses the existing Fake reviewer failure switch so the real graph runs two
Selective Repair rounds.  Proves: run-level round authority, default batch size
<= 5, round 1 and round 2 executed, no round 3, controller state persisted.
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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "tests" / "offline_ai_main_runner.py"
DOCX = (ROOT / "data/output/runs/20261102_101332/input_document/"
        "AI_UAT_2_Complex_Requirements.docx")
BASE = ROOT / "data/output/runs/20261102_101332/Requirements_Base.json"


class SchemeCBatchRoundsRealWorkerTests(unittest.TestCase):
    def test_second_batch_repair_round_is_reachable_and_bounded(self):
        prompt_log = (ROOT / "test_artifacts" / "offline"
                      / "scheme_c_repair_prompts.log")
        prompt_log.parent.mkdir(parents=True, exist_ok=True)
        prompt_log.unlink(missing_ok=True)
        base_env = dict(os.environ)
        base_env.update({
            "UAT_LLM_BACKEND": "direct_api",
            "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
            "UAT_BANK_V1_ENABLED": "0",
            "UAT_ISSUE_REACT_ENABLED": "0",
            "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
            "UAT_OFFLINE_REVIEW_FAIL": "1",
            "UAT_OFFLINE_REVIEW_FAIL_UNTIL": "3",
            "UAT_OFFLINE_BASE_FIXTURE": str(BASE),
            "UAT_OFFLINE_REAL_DIRECT": "1",
            "UAT_OFFLINE_PROMPT_LOG": str(prompt_log),
            "DEEPSEEK_API_KEY": "offline-test-key",
        })
        before = {p.name for p in (ROOT / "data/output/runs").iterdir()
                  if p.is_dir()}
        proc = subprocess.Popen(
            [sys.executable, str(LAUNCHER), str(DOCX)], cwd=str(ROOT),
            env=base_env, text=True, encoding="utf-8", errors="replace",
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        out, err = proc.communicate(timeout=420)
        output = (out or "") + "\n" + (err or "")
        self.assertIn("Governed Repair Gate", output, output[-4000:])
        self.assertIn("'gate1': 'INVESTIGATE'", output)
        self.assertIn("'gate2': 'ELIGIBLE'", output)
        self.assertIn("'authorized': True", output)
        self.assertIn("Governed Repair Round Context", output)
        self.assertIn("'initial_round': True", output)
        self.assertIn("'initial_round': False", output)
        self.assertNotIn("Repair Scope Rejected", output)
        self.assertIn("Selective Repair (Round 1)", output, output[-3000:])
        self.assertIn("Selective Repair (Round 2)", output, output[-3000:])
        self.assertIn("Selective Repair (Round 2)", output)
        self.assertNotIn("Selective Repair (Round 4)", output)
        run_dir = Path(ast.literal_eval(
            re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", output).group(1))[-1])
        self.assertNotIn(run_dir.name, before)
        try:
            state_file = run_dir / "repair_loop" / "state.json"
            self.assertTrue(state_file.is_file())
            state = json.loads(state_file.read_text(encoding="utf-8"))
            self.assertEqual(state.get("max_rounds"), 3)
            self.assertEqual(state.get("rounds_authorized"), [1, 2])
            plans = state.get("batch_plans") or []
            self.assertEqual([plan.get("round") for plan in plans], [1, 2])
            for plan in plans:
                self.assertLessEqual(int(plan.get("batch_size") or 0), 5)
                self.assertGreaterEqual(int(plan.get("batch_size") or 0), 1)
            executions = state.get("batch_executions") or []
            self.assertTrue(executions)
            self.assertEqual({int(item["round"]) for item in executions},
                             {1, 2})
            self.assertNotIn(3, {int(item["round"]) for item in executions})
            final = run_dir / "final_pipeline_status.json"
            if final.is_file():
                status = json.loads(final.read_text(encoding="utf-8"))
                self.assertTrue(status.get("pipeline_status"))
            governed = run_dir / "repair_loop" / "governed_rounds.json"
            self.assertTrue(governed.is_file())
            governed_data = json.loads(governed.read_text(encoding="utf-8"))
            self.assertEqual(sorted(governed_data.get("rounds") or {}),
                             ["1", "2"])
            self.assertEqual(
                (governed_data["rounds"]["1"].get("run_context") or {}
                 ).get("initial_round"), True)
            self.assertEqual(
                (governed_data["rounds"]["2"].get("run_context") or {}
                 ).get("initial_round"), False)
            for round_row in governed_data["rounds"].values():
                for auth in (round_row.get("authorizations") or {}).values():
                    self.assertTrue(auth.get("authorization_id"))
                    self.assertEqual(auth.get("run_id"), run_dir.name)
                    self.assertTrue(auth.get("allowed_fields"))
                    self.assertTrue(auth.get("action_fingerprint"))
            classification = run_dir / "repair_loop" / "final_classification.json"
            self.assertTrue(classification.is_file())
            classification_data = json.loads(
                classification.read_text(encoding="utf-8"))
            self.assertEqual(
                classification_data.get("schema_version"),
                "BANK_V1_REPAIR_CASE_CLASSIFICATION_V2")
            self.assertTrue(classification_data.get("cases"))
            for row in classification_data["cases"].values():
                self.assertIn(row.get("classification"),
                              {"PASS", "FALSE", "NEED_HUMAN"})
            prompt_text = prompt_log.read_text(encoding="utf-8")
            self.assertIn("Gate 2 授权（Python 生成", prompt_text)
            self.assertIn("repair_authorization", prompt_text)
            self.assertIn("allowed_fields", prompt_text)
            self.assertIn('"round": 1', prompt_text)
            self.assertIn('"round": 2', prompt_text)
        finally:
            prompt_log.unlink(missing_ok=True)
            shutil.rmtree(run_dir, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)




