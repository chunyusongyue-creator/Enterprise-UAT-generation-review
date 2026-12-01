# -*- coding: utf-8 -*-
"""Resume unfinished task: per-Run context, drafts, restore from disk."""
from __future__ import annotations

import ast
import json
import os
import shutil
import unittest
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8-sig")

NAMES = ("_uat_task_context_path", "_uat_write_json_atomic",
         "_uat_save_task_context", "_uat_save_run_context",
         "_uat_load_task_context", "_uat_load_run_context",
         "_uat_list_resumable_tasks", "_uat_restore_task_context",
         "_uat_task_run_id", "_uat_save_preflight_draft")


class _St:
    def __init__(self):
        self.session_state = {}


def _ns(st, root):
    tree = ast.parse(APP)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
             and n.name in NAMES]
    ns = {"json": json, "os": os, "datetime": datetime, "Path": Path,
          "PROJECT_ROOT": root, "st": st,
          "_UAT_TASK_CONTEXT_DIR": root / "_uat_task_context",
          "_UAT_RUN_CONTEXT": root / "_uat_run_context.json"}
    exec(compile(ast.fix_missing_locations(
        ast.Module(body=nodes, type_ignores=[])), str(ROOT / "app.py"),
        "exec"), ns)
    return ns


class ResumeUnfinishedTaskTests(unittest.TestCase):
    def setUp(self):
        self.tmp = (ROOT / ("__resume_" + uuid.uuid4().hex[:8])).resolve()
        self.tmp.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_partial_drafts_restored_after_session_loss(self):
        payload = {"questions": [
            {"gap_id": f"G{i}", "requirement_id": "REQ-001",
             "question": f"q{i}"} for i in range(5)]}
        _ns(_St(), self.tmp)["_uat_save_task_context"](
            "RUN-A", payload=payload,
            drafts={"G0": "a0", "G1": "a1", "G2": "a2"})
        st = _St()  # fresh session: the page was closed
        ns = _ns(st, self.tmp)
        ns["_uat_restore_task_context"](ns["_uat_load_task_context"]("RUN-A"))
        self.assertEqual(st.session_state["_uat_run_id"], "RUN-A")
        questions = st.session_state["uat_preflight_questions"]["questions"]
        self.assertEqual(len(questions), 5)
        self.assertEqual(st.session_state["uat_pre_ans_G0"], "a0")
        self.assertEqual(st.session_state["uat_pre_ans_G2"], "a2")
        self.assertNotIn("uat_pre_ans_G3", st.session_state)

    def test_two_unfinished_tasks_do_not_overwrite(self):
        ns = _ns(_St(), self.tmp)
        ns["_uat_save_task_context"](
            "RUN-A", payload={"questions": [{"gap_id": "A1"}]},
            drafts={"A1": "draft-a"})
        ns["_uat_save_task_context"](
            "RUN-B", payload={"questions": [{"gap_id": "B1"}]},
            drafts={"B1": "draft-b"})
        tasks = ns["_uat_list_resumable_tasks"]()
        self.assertEqual({t["run_id"] for t in tasks}, {"RUN-A", "RUN-B"})
        st = _St()
        ns2 = _ns(st, self.tmp)
        ns2["_uat_restore_task_context"](ns2["_uat_load_task_context"]("RUN-A"))
        self.assertEqual(st.session_state["uat_pre_ans_A1"], "draft-a")
        self.assertNotIn("uat_pre_ans_B1", st.session_state)

    def test_completed_task_is_not_resumable(self):
        ns = _ns(_St(), self.tmp)
        ns["_uat_save_task_context"]("RUN-C", stage="COMPLETED")
        self.assertNotIn("RUN-C",
                         {t["run_id"] for t in ns["_uat_list_resumable_tasks"]()})

    def test_atomic_write_leaves_no_tmp(self):
        ns = _ns(_St(), self.tmp)
        ns["_uat_save_task_context"]("RUN-D")
        self.assertTrue(ns["_uat_task_context_path"]("RUN-D").is_file())
        self.assertFalse(
            (self.tmp / "_uat_task_context" / "RUN-D.json.tmp").exists())

    def test_drafts_are_not_approvals(self):
        ns = _ns(_St(), self.tmp)
        record = ns["_uat_save_task_context"](
            "RUN-E", drafts={"G1": "typed"})
        self.assertEqual(record["drafts"], {"G1": "typed"})
        self.assertNotIn("approved", record)
        self.assertNotIn("validation", record)


    def test_draft_saved_on_widget_change_before_submit(self):
        st = _St()
        st.session_state["_uat_run_id"] = "RUN-W"
        st.session_state["uat_preflight_questions"] = {
            "questions": [{"gap_id": f"G{i}", "requirement_id": "REQ-001"}
                          for i in range(5)],
            "optional_suggestions": []}
        for i in range(3):
            st.session_state["uat_pre_ans_G%d" % i] = "typed-%d" % i
        drafts = _ns(st, self.tmp)["_uat_save_preflight_draft"]()
        self.assertEqual(drafts, {"G0": "typed-0", "G1": "typed-1",
                                  "G2": "typed-2"})
        ctx = _ns(_St(), self.tmp)["_uat_load_task_context"]("RUN-W")
        self.assertEqual(len(ctx["questions"]), 5)
        self.assertEqual(ctx["drafts"], {"G0": "typed-0", "G1": "typed-1",
                                         "G2": "typed-2"})
        self.assertNotIn("G3", ctx["drafts"])
        self.assertEqual(ctx["stage"], "WAITING_FOR_HUMAN")



    def test_trusted_approved_state_restored(self):
        payload_file = self.tmp / "clar.json"
        payload_file.write_text(json.dumps({
            "run_id": "RUN-P", "input_sha256": "sha-1",
            "by_requirement": {}}), encoding="utf-8")
        _ns(_St(), self.tmp)["_uat_save_task_context"](
            "RUN-P", input_sha256="sha-1",
            stage="CLARIFICATION_APPROVED",
            payload={"questions": [{"gap_id": "G1"}]},
            clarification_path=str(payload_file), preflight_confirmed=True)
        st = _St()
        ns2 = _ns(st, self.tmp)
        ns2["_uat_restore_task_context"](ns2["_uat_load_task_context"]("RUN-P"))
        self.assertTrue(st.session_state.get("_uat_preflight_confirmed"))
        self.assertEqual(st.session_state.get("_uat_clarifications_path"),
                         str(payload_file))

    def test_untrusted_approved_state_not_restored(self):
        payload_file = self.tmp / "clar.json"
        payload_file.write_text(json.dumps({
            "run_id": "RUN-OTHER", "input_sha256": "sha-1"}),
            encoding="utf-8")
        _ns(_St(), self.tmp)["_uat_save_task_context"](
            "RUN-P", input_sha256="sha-1",
            clarification_path=str(payload_file), preflight_confirmed=True)
        st = _St()
        ns2 = _ns(st, self.tmp)
        ns2["_uat_restore_task_context"](ns2["_uat_load_task_context"]("RUN-P"))
        self.assertNotIn("_uat_preflight_confirmed", st.session_state)

    def test_draft_save_failure_is_visible(self):
        st = _St()
        st.session_state["_uat_run_id"] = "RUN-F"
        st.session_state["uat_preflight_questions"] = {
            "questions": [{"gap_id": "G1"}]}
        st.session_state["uat_pre_ans_G1"] = "typed"
        (self.tmp / "_uat_task_context").write_text("not a dir",
                                                     encoding="utf-8")
        _ns(st, self.tmp)["_uat_save_preflight_draft"]()
        self.assertIn("_uat_draft_save_error", st.session_state)



if __name__ == "__main__":
    unittest.main(verbosity=2)
