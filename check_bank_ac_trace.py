"""BANK_V1 AC provenance regression. Read-only; fake requirements; NO API calls.

Run from project root:
    python check_bank_ac_trace.py
    python check_bank_ac_trace.py --inspect-run 20261106_223112

The optional Run inspector ONLY reads files; it never regenerates reports.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from bank_uat.planner import plan_requirements, render_generator_context
from bank_uat.validation import audit_case_evidence, validate_cases


def demo_base():
    return {"requirements": [
        {"requirement_id": "REQ-001", "title": "External transfer", "description": "Customer sends funds to an external bank.",
         "acceptance_criteria": [
             "1. Given the sender has sufficient balance, when transfer starts, then the system should create a transaction.",
             "2. Given the external provider confirms success, then the transaction should be marked SUCCESSFUL.",
             "3. Given a duplicate request is submitted, then the sender should not be debited twice.",
             "4. Given transfer succeeds, then the customer should receive transaction notification."]},
        {"requirement_id": "REQ-002", "title": "Reversal", "description": "Restore funds on failed debited transactions.",
         "acceptance_criteria": [
             "1. Given a customer is debited and transaction fails, then the debit should be reversed.",
             "2. Given reversal is completed, then wallet balance should return to the correct amount."]},
    ]}


def demo_case(*, rid="REQ-001", quote=""):
    row = {"test_case_id": "AI-TC-001", "requirement_id": rid,
           "scenario": "Duplicate external transfer request must not debit the sender twice",
           "test_steps": ["Send the transfer", "Submit duplicate request", "Check debit records"],
           "expected_result": "Given a duplicate request, the sender should not be debited twice.",
           "test_type": "Negative"}
    if quote:
        row["evidence_quote"] = quote
    return row


class EvidenceLinkChecks(unittest.TestCase):
    def test_01_source_python_syntax(self):
        for path in ("app.py", "ai_main.py", "bank_uat/planner.py", "bank_uat/validation.py"):
            with self.subTest(path=path):
                ast.parse((ROOT / path).read_text(encoding="utf-8-sig"))

    def test_02_original_ac_list_preserved(self):
        base = demo_base()
        old = copy.deepcopy(base)
        audit_case_evidence(base, {"test_cases": [demo_case()]})
        self.assertEqual(base, old)

    def test_03_no_fabricated_ac_id(self):
        result = audit_case_evidence(demo_base(), {"test_cases": [demo_case()]})["case_results"][0]
        self.assertFalse(result["acceptance_criterion_id"])
        primary = result["candidate_acceptance_criteria"][0]
        self.assertEqual(primary["label"], "原文列表第 3 条")
        self.assertIsNone(primary["explicit_ac_id"])

    def test_04_correct_base_json_path(self):
        result = audit_case_evidence(demo_base(), {"test_cases": [demo_case()]})["case_results"][0]
        self.assertEqual(result["candidate_acceptance_criterion_source_path"],
                         "requirements[0].acceptance_criteria[2]")

    def test_05_case_remains_needs_evidence_without_quote(self):
        result = audit_case_evidence(demo_base(), {"test_cases": [demo_case()]})
        self.assertEqual(result["counts"], {"PASS": 0, "FAIL": 0, "NEEDS_EVIDENCE": 1})
        self.assertEqual(result["case_results"][0]["evidence_provenance"], "POST_HOC_AUTOMATIC")

    def test_06_candidates_are_existing_original_ac_verbatim(self):
        base = demo_base()
        result = audit_case_evidence(base, {"test_cases": [demo_case()]})["case_results"][0]
        for item in result["candidate_acceptance_criteria"]:
            rid = item["requirement_id"]
            pos = next(i for i, req in enumerate(base["requirements"])
                       if req["requirement_id"] == rid)
            self.assertEqual(item["text"], base["requirements"][pos]["acceptance_criteria"][item["source_order"] - 1])
            self.assertFalse(item["business_semantics_verified"])

    def test_07_no_cross_requirement_leakage(self):
        row = demo_case(rid="REQ-002")
        result = audit_case_evidence(demo_base(), {"test_cases": [row]})["case_results"][0]
        self.assertFalse(any(x["requirement_id"] != "REQ-002"
                             for x in result["candidate_acceptance_criteria"]))
        self.assertEqual(result["status"], "NEEDS_EVIDENCE")

    def test_08_missing_requirement_must_fail(self):
        row = demo_case(rid="REQ-404")
        r = audit_case_evidence(demo_base(), {"test_cases": [row]})["case_results"][0]
        self.assertEqual(r["status"], "FAIL")

    def test_09_invented_quote_must_fail(self):
        row = demo_case(quote="The bank guarantees a 100000 RMB cash reward.")
        r = audit_case_evidence(demo_base(), {"test_cases": [row]})["case_results"][0]
        self.assertEqual(r["status"], "FAIL")
        self.assertIn("EVIDENCE_QUOTE_MISMATCH", [v["code"] for v in r["violations"]])

    def test_10_verified_quote_distinct_from_business_approval(self):
        quote = demo_base()["requirements"][0]["acceptance_criteria"][2]
        r = audit_case_evidence(demo_base(), {"test_cases": [demo_case(quote=quote)]})["case_results"][0]
        self.assertEqual(r["evidence_provenance"], "CASE_SUPPLIED")
        self.assertTrue(any(x["linkage_verified"] for x in r["candidate_acceptance_criteria"]))
        self.assertFalse(any(x["business_semantics_verified"] for x in r["candidate_acceptance_criteria"]))

    def test_11_no_structured_ac_no_invented_candidates(self):
        no_ac = {"requirements": [{"requirement_id": "REQ-001", "description": "A transaction must be created for a successful transfer."}]}
        r = audit_case_evidence(no_ac, {"test_cases": [demo_case()]})["case_results"][0]
        self.assertEqual(r["candidate_acceptance_criteria"], [])

    def test_12_planner_can_trace_supported_duplicate_to_original_ac(self):
        p = plan_requirements(demo_base())
        supported = [x for item in p["requirements"] for x in item["scenario_candidates"]
                     if x["risk_id"] == "TRANSFER_DUPLICATE" and x["status"] == "SUPPORTED"]
        if supported:
            self.assertEqual(supported[0]["source_criterion_path"],
                             "requirements[0].acceptance_criteria[2]")
            self.assertFalse(supported[0]["acceptance_criterion_id"])

    def test_13_planner_retains_requirement_wins_and_no_synthetic_fact_in_context(self):
        p = plan_requirements(demo_base())
        self.assertEqual(p["source_policy"], "REQUIREMENT_WINS")
        self.assertTrue(p["catalogue_is_synthetic"])
        text = render_generator_context(p)
        self.assertIn("REQUIREMENT", text.upper())
        self.assertNotIn("100000 RMB cash reward", text)

    def test_14_schema_and_mapping_policy(self):
        result = audit_case_evidence(demo_base(), {"test_cases": [demo_case()]})
        self.assertEqual(result["schema_version"], "BANK_V1_EVIDENCE_AUDIT_V8")
        self.assertIn("NO_AUTOMATIC_PASS", result["ac_mapping_policy"])

    def test_15_app_uses_new_signature_to_refresh_old_cache(self):
        s = (ROOT / "app.py").read_text(encoding="utf-8-sig")
        self.assertIn('"version": "BANK_V1_EVIDENCE_AUDIT_V8"', s)
        self.assertIn('cached.get("schema_version") == "BANK_V1_EVIDENCE_AUDIT_V8"', s)

    def test_16_app_shows_ac_text_and_json_path(self):
        s = (ROOT / "app.py").read_text(encoding="utf-8-sig")
        for token in ("candidate_acceptance_criteria", "source_path", "原文第", "AC 原文"):
            self.assertIn(token, s)

    def test_17_new_sidecar_is_separate_from_excel_and_benchmark(self):
        s = (ROOT / "ai_main.py").read_text(encoding="utf-8-sig")
        self.assertIn("'case_evidence.json'", s)
        self.assertIn("'POST_GRAPH_OUTPUT_DETERMINISTIC_AC_MAPPING'", s)
        self.assertIn("'original_uat_modified': False", s)
        self.assertIn('BENCHMARK', s.upper())

    def test_18_validator_also_reports_missing_expected(self):
        row = demo_case(); row["expected_result"] = ''
        r = validate_cases(demo_base(), {"test_cases": [row]})["case_results"][0]
        self.assertNotEqual(r["status"], "PASS")

    def test_19_raw_list_markers_do_not_become_ac_ids(self):
        base = demo_base(); base["requirements"][0]["acceptance_criteria"][2] = "3. Given a duplicate request is submitted, then the sender should not be debited twice."
        r = audit_case_evidence(base, {"test_cases": [demo_case()]})["case_results"][0]
        self.assertNotIn("AC-003", str(r))

    def test_20_explicit_original_ac_id_preserved_when_present(self):
        base = demo_base()
        base["requirements"][0]["acceptance_criteria"][2] = {
            "ac_id": "AC-003", "text": "Given a duplicate request is submitted, then the sender should not be debited twice."}
        r = audit_case_evidence(base, {"test_cases": [demo_case()]})["case_results"][0]
        self.assertEqual(r["candidate_acceptance_criteria"][0]["explicit_ac_id"], "AC-003")

    def test_21_output_never_modifies_case_dict(self):
        case = demo_case(); initial = copy.deepcopy(case)
        audit_case_evidence(demo_base(), [case])
        self.assertEqual(case, initial)

    def test_22_demo_requirements_output_json_serializable(self):
        r = audit_case_evidence(demo_base(), [demo_case()])
        self.assertIsInstance(json.loads(json.dumps(r, ensure_ascii=False))["case_results"], list)


def inspect_run(run_id: str) -> int:
    if not (run_id and len(run_id) < 80 and not any(c in run_id for c in ('/', '\\', '..'))):
        print('Invalid Run ID; refusing to inspect.')
        return 2
    # Locate by trustworthy embedded run-id, not directory name; read-only.
    runs = ROOT / 'data' / 'output' / 'runs'
    matches = []
    for folder in runs.iterdir() if runs.is_dir() else []:
        if not folder.is_dir() or folder.is_symlink():
            continue
        cfg = folder / 'experiment_config.json'
        if not cfg.is_file() or cfg.is_symlink():
            continue
        try:
            manifest = json.loads(cfg.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, UnicodeError):
            continue
        if str(manifest.get('run_id') or '') == run_id:
            matches.append(folder)
    if len(matches) != 1:
        print(f'Run {run_id}: expected one verified directory, found {len(matches)}. No data modified.')
        return 1
    path = matches[0]
    source = path / 'Requirements_Base.json'
    if not source.is_file():
        print('Requirements_Base.json missing; cannot inspect.')
        return 1
    base = json.loads(source.read_text(encoding='utf-8-sig'))
    print('Read-only Run', run_id, 'folder=', path.name)
    for item in base.get('requirements', []):
        print(' ', item.get('requirement_id'), 'Base AC items:', len(item.get('acceptance_criteria') or []))
    for suffix in ('initial', 'final'):
        evidence = path / 'bank_v1' / (suffix + '_evidence_audit.json')
        if evidence.is_file():
            data = json.loads(evidence.read_text(encoding='utf-8-sig'))
            print(' ', evidence.name, ': version=', data.get('schema_version'),
                  'counts=', data.get('counts'))
    print('No Run or Excel file changed. New report is generated by the app when this Run is viewed.')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--inspect-run', metavar='ID')
    args = parser.parse_args()
    if args.inspect_run:
        sys.exit(inspect_run(args.inspect_run))
    print('BANK_V1 AC mapping regression; synthetic data only; no API, Excel writes or Run changes.')
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(EvidenceLinkChecks)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(0 if result.wasSuccessful() else 1)
