# -*- coding: utf-8 -*-
"""Full offline Pipeline E2E for the two clarification paths through ai_main.py.

Fake LLM only at the model-call boundary; the real Guard, Verified construction,
Generator, Validator, Reviewer and Final Gate all run.
"""
from __future__ import annotations

import ast
import hashlib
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
DOC = (
    "US-REQ-001: Reversal Handling\n"
    "As a customer, I want failed debited transactions to be reversed.\n"
    "Acceptance Criteria:\n"
    "1. Given a reversal is completed, then the original transaction status must be updated.\n"
)
AC1 = ("1. Given a reversal is completed, then the original transaction status "
       "must be updated.")
NEW_AC = "The system must send a reversal notification to the customer."


def _fixture(ac_text):
    return {"run_id": "x", "stage": "python_base", "count": 1,
            "requirements": [{
                "requirement_id": "REQ-001", "title": "Reversal Handling",
                "description": "As a customer, I want failed debited transactions to be reversed.",
                "acceptance_criteria": [ac_text], "requirement_type": "",
                "user_roles": [], "preconditions": [], "business_process": [],
                "business_rules": [], "inputs": [], "outputs": [],
                "normal_scenarios": [], "exception_scenarios": [],
                "source_section": ""}]}


def _clar_payload(sha, answer, action, target, source_quote=""):
    return {
        "schema_version": "BANK_V1_CLARIFICATIONS_V1",
        "authority": "HUMAN_APPROVED_CLARIFICATION",
        "source_requirement_modified": False,
        "user_confirmed": True, "approved": True,
        "input_sha256": sha, "input_file_name": "req.md",
        "by_requirement": {"REQ-001": [{
            "question_id": "GAP-DUAL-1", "question": "missing?",
            "answer": answer, "source_quote": source_quote,
            "origin": "MANDATORY_GAP", "approved": True,
            "clarification_action": action, "gap_kind": (
                "MISSING_AC" if action == "ADD_NEW_AC"
                else "INCOMPLETE_EXISTING_AC"),
            "target_formal_ac_id": target,
            "validation": {"status": "ANSWERED_VALID", "reason": "ok"},
        }]},
        "answers_audit": [],
    }


def _run(doc_text, clar, fixture, base_fixture=None, run_id=None,
         payload_run_id=None):
    tmp = (ROOT / f"__dual_e2e_{uuid.uuid4().hex[:8]}").resolve()
    tmp.mkdir()
    doc = tmp / "req.md"
    doc.write_text(doc_text, encoding="utf-8")
    sha = hashlib.sha256(doc.read_bytes()).hexdigest()
    run_id = run_id or ("RUN-" + uuid.uuid4().hex[:10])
    clar = dict(clar, input_sha256=sha,
                run_id=payload_run_id or run_id)
    clar_path = tmp / "clar.json"
    clar_path.write_text(json.dumps(clar, ensure_ascii=False, indent=2),
                         encoding="utf-8")
    fix_path = tmp / "fixture.json"
    fix_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2),
                        encoding="utf-8")
    base_path = tmp / "base_fixture.json"
    base_path.write_text(
        json.dumps(base_fixture if base_fixture is not None else fixture,
                   ensure_ascii=False, indent=2), encoding="utf-8")
    env = dict(os.environ)
    env.update({
        "UAT_LLM_BACKEND": "direct_api",
        "UAT_MODEL_FAMILY": "deepseek-v4.1-flash",
        "UAT_BANK_V1_ENABLED": "1",
        "UAT_ISSUE_REACT_ENABLED": "0",
        "UAT_ISSUE_REPAIR_EXECUTION_ENABLED": "0",
        "UAT_OFFLINE_BASE_FIXTURE": str(base_path),
        "UAT_OFFLINE_ENHANCED_FIXTURE": str(fix_path),
        "UAT_OFFLINE_REAL_DIRECT": "1",
        "UAT_CLARIFICATIONS_PATH": str(clar_path),
        "UAT_APP_RUN_ID": run_id,
        "DEEPSEEK_API_KEY": "offline-test-key",
    })
    before = {p.name for p in (ROOT / "data/output/runs").iterdir()
              if p.is_dir()}
    result = subprocess.run([sys.executable, str(LAUNCHER), str(doc)],
                            cwd=str(ROOT), env=env, text=True,
                            encoding="utf-8", errors="replace",
                            capture_output=True, timeout=600)
    out = (result.stdout or "") + "\n" + (result.stderr or "")
    match = re.search(r"NEW_RUN_DIRS (\[[^\n]*\])", out)
    new_dirs = [d for d in ast.literal_eval(match.group(1))
                if Path(d).name not in before]
    run_dir = Path(new_dirs[0])
    return tmp, run_dir, out


def _ac_list(run_dir, name):
    data = json.loads((run_dir / name).read_text(encoding="utf-8"))
    for req in data.get("requirements") or []:
        if str(req.get("requirement_id")) == "REQ-001":
            return [str(ac) for ac in req.get("acceptance_criteria") or []]
    return []


class DualPathPipelineE2ETests(unittest.TestCase):
    def test_add_new_ac_enters_generator(self):
        tmp, run_dir, out = _run(DOC, _clar_payload(
            "", NEW_AC, "ADD_NEW_AC", "",
            source_quote=""), _fixture(AC1))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(shutil.rmtree, run_dir, True)
        base = _ac_list(run_dir, "Requirements_Base.json")
        clarified = _ac_list(run_dir, "Requirements_With_Clarifications.json")
        enhanced = _ac_list(run_dir, "Requirements_Enhanced.json")
        verified = _ac_list(run_dir, "Requirements_Verified_Enhanced.json")
        self.assertEqual(len(base), 1, out[-2000:])
        self.assertEqual(len(clarified), 2, clarified)
        self.assertEqual(len(enhanced), 2, enhanced)
        self.assertEqual(len(verified), 2, verified)
        self.assertIn(NEW_AC, clarified)
        self.assertIn(NEW_AC, verified)
        status = json.loads(
            (run_dir / "final_pipeline_status.json").read_text(encoding="utf-8"))
        self.assertNotEqual(status.get("pipeline_status"), "EXECUTION_FAILED",
                            status.get("blocking_reasons"))
        claims = json.loads((run_dir / "bank_v1" / "generator_ac_claims.json")
                            .read_text(encoding="utf-8"))
        ids = {c.get("ac_id") for r in claims.get("records") or []
               for c in r.get("claims") or []}
        # The new AC entered the Verified/Generator input; the Fake LLM's minimal
        # generation may not cover every AC, but every claim must be legitimate.
        verified_ids = {f"REQ-001::AC:{i}" for i in range(1, len(verified) + 1)}
        self.assertTrue(ids, "no generator claims")
        self.assertTrue(ids <= verified_ids, (ids, verified_ids))
        self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())

    def test_supplement_existing_ac_keeps_identity(self):
        appended = AC1 + " [The status must be REVERSED.]"
        tmp, run_dir, out = _run(DOC, _clar_payload(
            "", "The status must be REVERSED.", "SUPPLEMENT_EXISTING_AC",
            "REQ-001::AC:1", source_quote=AC1), _fixture(appended))
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(shutil.rmtree, run_dir, True)
        base = _ac_list(run_dir, "Requirements_Base.json")
        clarified = _ac_list(run_dir, "Requirements_With_Clarifications.json")
        verified = _ac_list(run_dir, "Requirements_Verified_Enhanced.json")
        self.assertEqual(len(base), 1, out[-2000:])
        self.assertEqual(len(clarified), 1, clarified)
        self.assertEqual(len(verified), 1, verified)
        self.assertIn("REVERSED", clarified[0])
        self.assertTrue(clarified[0].startswith(AC1))
        self.assertTrue((run_dir / "UAT_Final.xlsx").is_file())


    def test_new_ac_gets_generated_case_and_claim(self):
        two = _fixture(AC1)
        two["requirements"][0]["acceptance_criteria"] = [AC1, NEW_AC]
        tmp, run_dir, out = _run(DOC, _clar_payload(
            "", NEW_AC, "ADD_NEW_AC", ""), two, base_fixture=two)
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(shutil.rmtree, run_dir, True)
        verified = _ac_list(run_dir, "Requirements_Verified_Enhanced.json")
        self.assertEqual(len(verified), 2, out[-2000:])
        claims = json.loads((run_dir / "bank_v1" / "generator_ac_claims.json")
                            .read_text(encoding="utf-8"))
        rows = [c for r in claims.get("records") or []
                for c in r.get("claims") or []]
        claim2 = next((c for c in rows
                       if c.get("ac_id") == "REQ-001::AC:2"), None)
        self.assertIsNotNone(claim2, [c.get("ac_id") for c in rows])
        self.assertEqual(claim2.get("source_text"), NEW_AC)
        self.assertEqual(claim2.get("source_order"), 2)
        final = json.loads((run_dir / "bank_v1" / "final_validation.json")
                           .read_text(encoding="utf-8"))
        self.assertEqual(final.get("counts"),
                         {"PASS": 2, "FAIL": 0, "NEEDS_EVIDENCE": 0})
        # counts_v2 must be persisted BEFORE Final Gate so the audit is
        # reproducible from final_validation.json alone.
        self.assertIn("counts_v2", final)
        self.assertIn("counts_v2_source", final)
        self.assertEqual(final.get("counts_v2_count_unit"), "CASE")
        excel = run_dir / "UAT_Final.xlsx"
        self.assertTrue(excel.is_file())
        from openpyxl import load_workbook
        sheet = load_workbook(excel).active
        cells = "\n".join(str(cell.value) for row in sheet.iter_rows()
                          for cell in row if cell.value is not None)
        self.assertIn("AI-TC-002", cells)
        self.assertIn(NEW_AC, cells)



    def test_cross_run_clarification_rejected(self):
        tmp, run_dir, out = _run(
            DOC, _clar_payload("", NEW_AC, "ADD_NEW_AC", ""), _fixture(AC1),
            run_id="RUN-B-" + uuid.uuid4().hex[:6],
            payload_run_id="RUN-A-" + uuid.uuid4().hex[:6])
        self.addCleanup(shutil.rmtree, tmp, True)
        self.addCleanup(shutil.rmtree, run_dir, True)
        enhanced = _ac_list(run_dir, "Requirements_Enhanced.json")
        self.assertEqual(len(enhanced), 1, out[-2000:])
        self.assertNotIn(NEW_AC, enhanced)



if __name__ == "__main__":
    unittest.main(verbosity=2)
