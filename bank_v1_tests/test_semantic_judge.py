"""Offline tests for bank_uat.semantic_judge (no API call, no Run mutation)."""
from __future__ import annotations

import json
import shutil
import sys
import unittest
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bank_uat.semantic_judge import (  # noqa: E402
    STATUS_FAIL, STATUS_PARTIAL, STATUS_PASS, STATUS_PENDING,
    ac_catalogue, build_judge_prompt, declared_acs, judge_cases,
    merge_with_deterministic, strip_ac_markers, verify_basis,
)
from bank_uat.semantic_runner import (  # noqa: E402
    default_model_for_run, judge_and_write, load_cases_from_xlsx,
)

REQUIREMENTS = {
    "requirements": [
        {
            "requirement_id": "REQ-001",
            "title": "External Bank Transfer",
            "description": "Transfer money to an external bank account.",
            "acceptance_criteria": [
                "1. Given the sender has sufficient balance, then a transfer transaction is created.",
                "2. Given provider confirmation is delayed, then the transaction should remain `PENDING`.",
                "3. Given the provider fails before debit, then wallet balance should not reduce.",
            ],
        }
    ]
}


def _case(**overrides):
    case = {
        "test_case_id": "TC-001",
        "requirement_id": "REQ-001",
        "scenario": "Delayed provider confirmation leaves the transaction PENDING.",
        "preconditions": "Sender has sufficient balance.",
        "test_data": "{}",
        "test_steps": "1. Initiate an external transfer.\n2. Keep provider confirmation outstanding.",
        "expected_result": "PASS: the transfer transaction exists and its status is PENDING (AC2).",
    }
    case.update(overrides)
    return case


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.prompt = ""

    def generate_structured(self, prompt, schema):
        self.prompt = prompt
        return self.payload


class TestCatalogue(unittest.TestCase):
    def test_list_marker_is_not_an_ac_id(self):
        catalogue = ac_catalogue(REQUIREMENTS)["REQ-001"]
        self.assertEqual([ac["id"] for ac in catalogue], ["AC1", "AC2", "AC3"])
        self.assertEqual(catalogue[1]["original_marker"], "2")
        # The DOCX numbering must not survive inside the AC text.
        self.assertFalse(catalogue[1]["text"].startswith("2."))
        self.assertIn("PENDING", catalogue[1]["text"])


class TestMarkerStripping(unittest.TestCase):
    def test_markers_removed(self):
        text = "the status is PENDING (AC2), see AC-5 and ( AC 7 )."
        cleaned = strip_ac_markers(text)
        self.assertNotIn("AC2", cleaned)
        self.assertNotIn("AC-5", cleaned)
        self.assertNotIn("AC 7", cleaned)
        self.assertIn("PENDING", cleaned)

    def test_declared_acs_read_from_expected_result(self):
        self.assertEqual(declared_acs(_case()), ["AC2"])

    def test_judge_prompt_hides_declared_markers(self):
        client = FakeClient({"judgements": []})
        judge_cases(REQUIREMENTS, [_case()], client)
        case_section = client.prompt.split("## 待判断的案例", 1)[1]
        self.assertNotIn("(AC2)", case_section)


class TestBasisVerification(unittest.TestCase):
    def test_verbatim_basis_accepted(self):
        self.assertTrue(verify_basis("its status is PENDING", _case()))

    def test_invented_basis_rejected(self):
        self.assertFalse(verify_basis("the audit committee approved this case", _case()))

    def test_too_short_basis_rejected(self):
        self.assertFalse(verify_basis("PENDING", _case()))


class TestGuards(unittest.TestCase):
    def _run(self, payload):
        return judge_cases(REQUIREMENTS, [_case()], FakeClient(payload), model="test")

    def test_confident_match_without_basis_is_downgraded(self):
        report = self._run({"judgements": [{
            "case_id": "TC-001", "verdict": "MATCH", "matched_acs": ["AC2"],
            "case_basis": "文字并不在案例里的一句话", "reason": "looks fine",
        }]})
        record = report["case_results"][0]
        self.assertEqual(record["verdict"], "UNCERTAIN")
        self.assertFalse(record["case_basis_verified"])
        self.assertEqual(record["status"], STATUS_PENDING)
        self.assertTrue(record["guard_notes"])

    def test_match_with_unknown_ac_becomes_partial(self):
        report = self._run({"judgements": [{
            "case_id": "TC-001", "verdict": "MATCH", "matched_acs": ["AC9"],
            "case_basis": "its status is PENDING", "reason": "ok",
        }]})
        self.assertEqual(report["case_results"][0]["verdict"], "PARTIAL")
        self.assertEqual(report["case_results"][0]["matched_acs"], [])

    def test_clean_match_passes(self):
        report = self._run({"judgements": [{
            "case_id": "TC-001", "verdict": "MATCH", "matched_acs": ["AC2"],
            "case_basis": "its status is PENDING", "reason": "verifies AC2",
        }]})
        record = report["case_results"][0]
        self.assertEqual(record["status"], STATUS_PASS)
        self.assertEqual(record["declared_vs_judged"], "AGREE")
        self.assertEqual(record["matched_ac_texts"][0]["id"], "AC2")

    def test_missing_judgement_is_pending(self):
        report = self._run({"judgements": []})
        self.assertEqual(report["case_results"][0]["status"], STATUS_PENDING)


class TestDeterministicOverride(unittest.TestCase):
    def test_hard_error_beats_model(self):
        semantic = {
            "case_results": [{"case_id": "TC-001", "verdict": "MATCH", "status": STATUS_PASS}],
            "counts": {},
        }
        deterministic = {
            "case_results": [{
                "case_id": "TC-001", "status": "FAIL",
                "violations": [{"code": "BELOW_EXPLICIT_MIN_MARKED_SUCCESS"}],
                "validation_reason": "测试金额低于明确下限却预期成功",
            }]
        }
        merged = merge_with_deterministic(semantic, deterministic)
        record = merged["case_results"][0]
        self.assertEqual(record["status"], STATUS_FAIL)
        self.assertTrue(record["deterministic_override"])
        self.assertEqual(merged["deterministic_override_applied"], 1)
        self.assertEqual(merged["counts"][STATUS_FAIL], 1)


class TestPromptShape(unittest.TestCase):
    def test_prompt_carries_ac_and_case(self):
        prompt = build_judge_prompt(REQUIREMENTS, [_case()])
        self.assertIn("AC2", prompt)
        self.assertIn("Delayed provider confirmation", prompt)
        self.assertIn("case_basis", prompt)


# --------------------------------------------------------------------------
# Runner: Excel loading + sidecar writing (what the pipeline hook and the CLI
# both use). No API call: the judge client is faked.
# --------------------------------------------------------------------------
class TestRunnerXlsxLoading(unittest.TestCase):
    def _book(self, header, rows):
        import openpyxl

        folder = ROOT / (".uat_runner_" + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, str(folder), True)
        path = folder / "UAT_Final.xlsx"
        workbook = openpyxl.Workbook()
        sheet = workbook.active
        sheet.title = "UAT Test Cases"
        sheet.append(header)
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        return path

    def test_english_header(self):
        path = self._book(
            ["Test Case ID", "Requirement ID", "Scenario", "Preconditions", "Test Data",
             "Test Steps", "Expected Result", "Test Type", "Priority", "Review Status"],
            [["AI-TC-001", "REQ-001", "Delayed confirmation", "balance ok", "{}",
              "1. initiate", "PASS: status PENDING (AC2)", "Positive", "High", "待确认"]],
        )
        cases = load_cases_from_xlsx(path)
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["test_case_id"], "AI-TC-001")
        self.assertIn("PENDING", cases[0]["expected_result"])

    def test_chinese_header(self):
        path = self._book(
            ["测试案例编号", "关联需求", "测试场景", "前置条件", "测试数据",
             "测试步骤", "预期结果"],
            [["ZH-001", "REQ-001", "确认延迟", "余额充足", "{}", "1. 发起", "状态为 PENDING"]],
        )
        cases = load_cases_from_xlsx(path)
        self.assertEqual(cases[0]["test_case_id"], "ZH-001")
        self.assertEqual(cases[0]["requirement_id"], "REQ-001")
        self.assertEqual(cases[0]["expected_result"], "状态为 PENDING")

    def test_unknown_schema_fails_closed(self):
        path = self._book(["A", "B", "C"], [["1", "2", "3"]])
        with self.assertRaises(ValueError):
            load_cases_from_xlsx(path)

    def test_traceability_sheet_is_skipped(self):
        import openpyxl

        folder = ROOT / (".uat_runner_" + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, str(folder), True)
        path = folder / "UAT_Final.xlsx"
        workbook = openpyxl.Workbook()
        cover = workbook.active
        cover.title = "Traceability Matrix"
        cover.append(["Requirement ID", "Test Case IDs", "Test Case Count"])
        cover.append(["REQ-001", "AI-TC-001", "1"])
        cases_sheet = workbook.create_sheet("UAT Test Cases")
        cases_sheet.append(["Test Case ID", "Requirement ID", "Scenario", "Preconditions",
                            "Test Data", "Test Steps", "Expected Result"])
        cases_sheet.append(["AI-TC-001", "REQ-001", "s", "p", "{}", "1. a", "e"])
        workbook.save(path)
        cases = load_cases_from_xlsx(path)
        self.assertEqual(len(cases), 1)
        self.assertEqual(cases[0]["test_case_id"], "AI-TC-001")


class TestRunnerWrite(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / (".uat_runner_" + uuid.uuid4().hex[:8])
        (self.folder / "bank_v1").mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, str(self.folder), True)

    def _judge(self, payload, **kwargs):
        client = FakeClient(payload)
        return judge_and_write(self.folder, REQUIREMENTS, [_case()], model="test",
                               client=client, **kwargs)

    def _payload(self):
        return {"judgements": [{
            "case_id": "TC-001", "verdict": "MATCH", "matched_acs": ["AC2"],
            "case_basis": "its status is PENDING", "reason": "verifies AC2",
        }]}

    def test_writes_sidecar(self):
        status = self._judge(self._payload())
        self.assertEqual(status["status"], "WRITTEN")
        written = json.loads((self.folder / "bank_v1" / "semantic_judge.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(written["counts"][STATUS_PASS], 1)
        self.assertEqual(written["case_file"], "UAT_Final.xlsx")
        self.assertEqual(written["ac_total"], 3)
        self.assertEqual(written["schema_version"], "BANK_V1_SEMANTIC_JUDGE_V1")

    def test_second_call_skips_without_force(self):
        self._judge(self._payload())
        again = self._judge(self._payload())
        self.assertEqual(again["status"], "SKIPPED_EXISTS")

    def test_force_rewrites(self):
        self._judge(self._payload())
        again = self._judge(self._payload(), force=True)
        self.assertEqual(again["status"], "WRITTEN")

    def test_no_ac_skips_and_writes_nothing(self):
        empty = {"requirements": [{"requirement_id": "REQ-001",
                                   "description": "no criteria here"}]}
        status = judge_and_write(self.folder, empty, [_case()], model="test",
                                 client=FakeClient({"judgements": []}))
        self.assertEqual(status["status"], "SKIPPED_NO_AC")
        self.assertFalse((self.folder / "bank_v1" / "semantic_judge.json").exists())

    def test_no_cases_skips(self):
        status = judge_and_write(self.folder, REQUIREMENTS, [], model="test",
                                 client=FakeClient({"judgements": []}))
        self.assertEqual(status["status"], "SKIPPED_NO_CASES")

    def test_deterministic_override_applied(self):
        deterministic = {"case_results": [{
            "case_id": "TC-001", "status": "FAIL",
            "violations": [{"code": "BELOW_EXPLICIT_MIN_MARKED_SUCCESS"}],
            "validation_reason": "低于明确下限却预期成功"}]}
        self._judge(self._payload(), deterministic=deterministic)
        written = json.loads((self.folder / "bank_v1" / "semantic_judge.json")
                            .read_text(encoding="utf-8"))
        self.assertEqual(written["counts"][STATUS_FAIL], 1)
        self.assertEqual(written["case_results"][0]["status"], STATUS_FAIL)

    def test_default_model_reads_experiment_config(self):
        (self.folder / "experiment_config.json").write_text(
            json.dumps({"model": "glm-5.3"}), encoding="utf-8")
        self.assertEqual(default_model_for_run(self.folder), "glm-5.3")
        (self.folder / "experiment_config.json").unlink()
        self.assertEqual(default_model_for_run(self.folder), "deepseek-v4.1-flash")


if __name__ == "__main__":
    unittest.main(verbosity=2)
