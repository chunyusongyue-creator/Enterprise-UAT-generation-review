# -*- coding: utf-8 -*-
"""app.py Run-ID lifecycle: created before Preflight, kept on refresh, reused on resume."""
from __future__ import annotations

import ast
import json
import os
import shutil
import uuid
from datetime import datetime
import unittest
from pathlib import Path

from bank_uat.clarifications import build_validated_clarification_payload

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8-sig")


class _St:
    def __init__(self):
        self.session_state = {}


def _fn(st):
    tree = ast.parse(APP)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef)
                and n.name == "_uat_task_run_id")
    ns = {"os": os, "st": st}
    exec(compile(ast.fix_missing_locations(
        ast.Module(body=[node], type_ignores=[])), str(ROOT / "app.py"),
        "exec"), ns)
    return ns["_uat_task_run_id"]


class AppRunIdLifecycleTests(unittest.TestCase):
    def test_new_task_creates_id(self):
        st = _St()
        rid = _fn(st)()
        self.assertTrue(rid)
        self.assertEqual(st.session_state["_uat_run_id"], rid)

    def test_rerun_keeps_same_id(self):
        st = _St()
        self.assertEqual(_fn(st)(), _fn(st)())

    def test_resume_reuses_original_id(self):
        st = _St()
        _fn(st)()
        rid = _fn(st)(resume_run_id="RUN-20261123_044413")
        self.assertEqual(rid, "RUN-20261123_044413")
        self.assertEqual(st.session_state["_uat_run_id"],
                         "RUN-20261123_044413")

    def test_two_sessions_are_isolated(self):
        a, b = _St(), _St()
        self.assertNotEqual(_fn(a)(), _fn(b)())

    def test_force_new_creates_new_id(self):
        st = _St()
        first = _fn(st)()
        second = _fn(st)(force_new=True)
        self.assertNotEqual(first, second)
        self.assertEqual(st.session_state["_uat_run_id"], second)

    def test_payload_carries_run_id(self):
        payload = build_validated_clarification_payload(
            {"status": "COMPLETED", "items": []},
            input_sha256="sha", input_file_name="d.docx", backend="b",
            model="m", requirements=[], run_id="RUN-A")
        self.assertEqual(payload["run_id"], "RUN-A")


class RunContextPersistenceTests(unittest.TestCase):
    def _ctx(self, tmp):
        tree = ast.parse(APP)
        names = ("_uat_task_context_path", "_uat_write_json_atomic",
                 "_uat_save_task_context", "_uat_save_run_context",
                 "_uat_load_task_context", "_uat_load_run_context",
                 "_uat_list_resumable_tasks", "_uat_restore_task_context")
        nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                 and n.name in names]
        ns = {"json": json, "os": os, "datetime": datetime, "Path": Path,
              "PROJECT_ROOT": tmp, "st": _St(),
              "_UAT_TASK_CONTEXT_DIR": tmp / "_uat_task_context",
              "_UAT_RUN_CONTEXT": tmp / "ctx.json"}
        exec(compile(ast.fix_missing_locations(
            ast.Module(body=nodes, type_ignores=[])), str(ROOT / "app.py"),
            "exec"), ns)
        return ns

    def _tmp(self):
        return (ROOT / ("__run_ctx_" + uuid.uuid4().hex[:8])).resolve()

    def test_context_round_trip(self):
        tmp = self._tmp()
        try:
            ns = self._ctx(tmp)
            ns["_uat_save_run_context"]("RUN-1", input_sha256="sha",
                                        input_name="a.docx")
            data = ns["_uat_load_task_context"]("RUN-1")
            self.assertEqual(data["run_id"], "RUN-1")
            self.assertEqual(data["input_sha256"], "sha")
            self.assertEqual(data["input_name"], "a.docx")
            self.assertEqual(data["stage"], "PREFLIGHT")
            self.assertTrue(data["saved_at"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_missing_context_returns_empty(self):
        tmp = self._tmp()
        try:
            ns = self._ctx(tmp)
            self.assertEqual(ns["_uat_load_run_context"](), {})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)



if __name__ == "__main__":
    unittest.main(verbosity=2)
