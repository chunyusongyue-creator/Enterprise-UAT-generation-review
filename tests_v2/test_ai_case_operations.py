# -*- coding: utf-8 -*-
"""Targeted field-level Undo, current provenance and operation audit tests."""
from __future__ import annotations

import json
import shutil
import unittest
from pathlib import Path
from unittest import mock

from api import errors
from api.routers import cases as cases_router
from api.schemas import CasePatchIn
from src.uat_chat import memory
from uat_services import case_meta, case_operations, paths

ROOT = Path("test_artifacts/offline/__case_ops")
RUN_ID = "TMP-CASE-OPS"
CASE_ID = "AI-TC-001"


def row(**overrides):
    base = {
        "Test Case ID": CASE_ID, "Requirement ID": "REQ-001",
        "Scenario": "S", "Preconditions": "P", "Test Data": "100",
        "Test Steps": "step", "Expected Result": "A",
        "Test Type": "Positive", "Priority": "High",
        "Review Status": "待审核",
    }
    base.update(overrides)
    return base


class CaseOperationUndoTests(unittest.TestCase):
    def setUp(self):
        shutil.rmtree(ROOT, ignore_errors=True)
        (ROOT / "uat_chat").mkdir(parents=True)
        (ROOT / "experiment_config.json").write_text(json.dumps({
            "run_id": RUN_ID, "model": "m", "generator_prompt_version": "H0",
            "llm_backend": "direct_api"}), encoding="utf-8")
        self.original = row()
        memory.save_case_workspace(ROOT, [self.original])
        self.patches = [
            mock.patch.object(paths, "run_folder", return_value=ROOT),
            mock.patch.object(cases_router, "_require_editable", return_value=ROOT),
        ]
        for patcher in self.patches:
            patcher.start()
        case_meta.ensure(RUN_ID, [self.original])

    def tearDown(self):
        for patcher in reversed(self.patches):
            patcher.stop()
        shutil.rmtree(ROOT, ignore_errors=True)

    def _record(self, before, after, source="Human", action="manual_edit"):
        return case_operations.record_operation(
            RUN_ID, case_id=CASE_ID, requirement_id="REQ-001",
            source=source, action=action, before=before, after=after,
            before_version=1, after_version=2)

    def _save(self, value):
        memory.save_case_workspace(ROOT, [value])

    def test_single_undo_restores_only_its_field_and_provenance(self):
        after_a = row(**{"Test Data": "200"})
        op_a = self._record(self.original, after_a)
        after_b = row(**{"Test Data": "200", "Expected Result": "B"})
        op_b = self._record(after_a, after_b)
        self._save(after_b)
        self.assertEqual(
            case_meta.current_provenance(RUN_ID, CASE_ID, after_b),
            ["Human Modified"])
        result = cases_router.undo_case_operation(
            RUN_ID, CASE_ID, op_a["operation_id"], session=None)
        restored = result["row"]
        self.assertEqual(restored["Test Data"], "100")
        self.assertEqual(restored["Expected Result"], "B")
        self.assertEqual(
            case_meta.current_provenance(RUN_ID, CASE_ID, restored),
            ["Human Modified"])
        self.assertTrue(case_operations.get_operation(
            RUN_ID, op_a["operation_id"])["undone"])
        self.assertFalse(case_operations.get_operation(
            RUN_ID, op_b["operation_id"])["undone"])
        audit = case_operations.audit(RUN_ID)
        undo_row = next(item for item in audit if item["action"] == "manual_undo")
        self.assertEqual(undo_row["undo_of"], op_a["operation_id"])
        self.assertIn("test_data", undo_row["changed_fields"])

    def test_second_undo_is_blocked_and_original_provenance_returns(self):
        after = row(**{"Test Data": "200"})
        operation = self._record(self.original, after)
        self._save(after)
        cases_router.undo_case_operation(
            RUN_ID, CASE_ID, operation["operation_id"], session=None)
        with self.assertRaises(errors.ApiError) as first:
            cases_router.undo_case_operation(
                RUN_ID, CASE_ID, operation["operation_id"], session=None)
        self.assertEqual(first.exception.status_code, 409)
        self.assertEqual(first.exception.code, "OPERATION_ALREADY_UNDONE")
        restored = memory.load_case_workspace(ROOT)[0]
        self.assertEqual(restored["Test Data"], "100")
        self.assertEqual(
            case_meta.current_provenance(RUN_ID, CASE_ID, restored),
            ["AI Generated"])

    def test_same_field_later_change_blocks_unsafe_undo(self):
        after_a = row(**{"Test Data": "200"})
        op_a = self._record(self.original, after_a)
        after_b = row(**{"Test Data": "300"})
        self._record(after_a, after_b)
        self._save(after_b)
        with self.assertRaises(errors.ApiError) as blocked:
            cases_router.undo_case_operation(
                RUN_ID, CASE_ID, op_a["operation_id"], session=None)
        self.assertEqual(blocked.exception.status_code, 409)
        self.assertEqual(blocked.exception.code, "UNDO_CONFLICT")
        self.assertEqual(memory.load_case_workspace(ROOT)[0]["Test Data"], "300")

    def test_mixed_ai_and_human_sources_are_current(self):
        after_ai = row(**{"Test Data": "AI"})
        self._record(self.original, after_ai, source="AI", action="ai_edit")
        after_human = row(**{"Test Data": "AI", "Expected Result": "B"})
        self._record(after_ai, after_human, source="Human")
        self.assertEqual(
            case_meta.current_provenance(RUN_ID, CASE_ID, after_human),
            ["Human Modified", "AI Modified"])

    def test_undo_ai_operation_keeps_later_human_field(self):
        after_ai = row(**{"Test Data": "AI"})
        op_ai = self._record(self.original, after_ai, source="AI",
                             action="ai_edit")
        after_human = row(**{"Test Data": "AI", "Expected Result": "B"})
        self._record(after_ai, after_human, source="Human")
        self._save(after_human)
        result = cases_router.undo_case_operation(
            RUN_ID, CASE_ID, op_ai["operation_id"], session=None)
        restored = result["row"]
        self.assertEqual(restored["Test Data"], "100")
        self.assertEqual(restored["Expected Result"], "B")
        self.assertEqual(
            case_meta.current_provenance(RUN_ID, CASE_ID, restored),
            ["Human Modified"])

    def test_operation_audit_has_full_before_after(self):
        after = row(**{"Expected Result": "long B"})
        operation = self._record(self.original, after)
        audit = case_operations.audit(RUN_ID)
        item = next(row for row in audit
                    if row["operation_id"] == operation["operation_id"])
        self.assertEqual(item["before"]["expected"], "A")
        self.assertEqual(item["after"]["expected"], "long B")
        self.assertEqual(item["changed_fields"], ["expected"])
        self.assertEqual(item["case_id"], CASE_ID)
        self.assertEqual(item["requirement_id"], "REQ-001")

    def test_manual_update_writes_operation_and_current_provenance(self):
        result = cases_router.update_case(
            RUN_ID, CASE_ID, CasePatchIn(test_data="200"), session=None)
        self.assertTrue(result["content_changed"])
        rows = memory.load_case_workspace(ROOT)
        self.assertEqual(json.loads(rows[0]["Test Data"])["value"], "200")
        stored = rows[0]["Test Data"]
        self.assertEqual(
            case_meta.current_provenance(RUN_ID, CASE_ID, rows[0]),
            ["Human Modified"])
        operation = next(item for item in case_operations.list_operations(RUN_ID)
                         if item["action"] == "manual_edit")
        self.assertEqual(operation["changed_fields"], ["test_data"])
        self.assertEqual(operation["before"]["test_data"], "100")
        self.assertEqual(operation["after"]["test_data"], stored)
        self.assertFalse(operation["undone"])

    def test_delete_and_restore_human_or_ai_case_has_no_name_error(self):
        deleted = cases_router.delete_case(RUN_ID, CASE_ID, session=None)
        self.assertTrue(deleted["ok"])
        self.assertEqual(deleted["remaining"], 0)
        self.assertEqual(memory.load_case_workspace(ROOT), [])
        self.assertEqual(case_operations.list_operations(RUN_ID)[0]["action"],
                         "manual_delete")
        restored = cases_router.restore_case(RUN_ID, CASE_ID, session=None)
        self.assertTrue(restored["ok"])
        self.assertEqual(memory.load_case_workspace(ROOT)[0]["Test Case ID"], CASE_ID)

    def test_saved_ai_draft_remains_pending_not_verified(self):
        after = row(**{"Scenario": "changed"})
        proposal = {
            "id": "proposal-1", "action": "edit", "before": self.original,
            "case": after, "_local_review": {
                "decision": "LOCAL_REVIEW_PASSED", "draft_sha256": "sha"},
        }
        entry = case_meta.mark_ai_saved(
            RUN_ID, case_id=CASE_ID, proposal=proposal, row=after)
        self.assertEqual(entry["human_review_status"], "待审核")
        self.assertEqual(entry["ai_review_status"], "Not Re-reviewed")
        self.assertFalse(entry["ai_valid"])

    def test_no_uat_final_or_real_run_is_written(self):
        before = sorted(p.name for p in ROOT.iterdir())
        after = row(**{"Test Data": "200"})
        self._record(self.original, after)
        self._save(after)
        after_names = sorted(p.name for p in ROOT.iterdir())
        self.assertEqual(before, after_names)
        self.assertFalse((ROOT / "UAT_Final.xlsx").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
