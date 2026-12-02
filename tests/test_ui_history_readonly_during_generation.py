# -*- coding: utf-8 -*-
"""生成任务运行期间：历史可查看、但写操作被阻断（UI 禁用 + 后端守卫）。

后端守卫是行为级测试：真实执行 app.py 的 ``_restore_selected_history_run``，
注入一个正在运行的 job，断言其在校验 Run 身份后、切换工作台前抛错。
UI 层是源码级断言：确认「修改历史」按钮带有 ``disabled=is_generating``，
且该标志由真实后台任务状态（starting/running）驱动，而非语言/文案。
"""
from __future__ import annotations

import ast
import re
import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app.py"
SOURCE = APP.read_text(encoding="utf-8-sig")
TREE = ast.parse(SOURCE)


class _FakeSessionState(dict):
    def get(self, key, default=None):
        return dict.get(self, key, default)


class _FakeST:
    def __init__(self):
        self.session_state = _FakeSessionState()


def _extract_function(name):
    for node in TREE.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"function {name} not found")


class BackendRestoreGuardTests(unittest.TestCase):
    def setUp(self):
        # Use a project-local temp dir: the DSH sandbox denies writes under the
        # system TEMP for nested dirs on Windows.
        self.tmp = (ROOT / f"__uat_readonly_test_{uuid.uuid4().hex[:8]}").resolve()
        self.runs_dir = self.tmp / "runs"
        self.runs_dir.mkdir(parents=True)
        self.run_dir = self.runs_dir / "20261122_000000"
        self.run_dir.mkdir()
        self.final_excel = self.run_dir / "UAT_Final.xlsx"
        self.final_excel.write_bytes(b"placeholder")
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def _record(self):
        return SimpleNamespace(
            run_dir=self.run_dir, final_excel=self.final_excel,
            run_id="20261122_000000")

    def _load_restore(self, active_job):
        node = _extract_function("_restore_selected_history_run")
        ns = {
            "st": _FakeST(), "Path": Path, "re": re, "json": __import__("json"),
            "datetime": __import__("datetime").datetime,
            "RUNS_DIR": self.runs_dir, "PROJECT_ROOT": self.tmp,
            "_uat_read_active_job": lambda root: active_job,
        }
        exec(compile(ast.fix_missing_locations(
            ast.Module(body=[node], type_ignores=[])), str(APP), "exec"), ns)
        return ns["_restore_selected_history_run"]

    def test_restore_blocked_while_generation_running(self):
        import src.uat_chat.archive as archive
        original = archive._final_excel
        archive._final_excel = lambda run_path: self.final_excel
        try:
            restore = self._load_restore({"status": "running"})
            with self.assertRaises(RuntimeError) as cm:
                restore(self._record())
            self.assertIn("后台生成任务", str(cm.exception))
        finally:
            archive._final_excel = original

    def test_restore_not_blocked_by_generation_guard_when_idle(self):
        import src.uat_chat.archive as archive
        original = archive._final_excel
        archive._final_excel = lambda run_path: self.final_excel
        try:
            restore = self._load_restore(None)
            with self.assertRaises(Exception) as cm:
                restore(self._record())
            # The generation read-only guard must NOT fire when idle; the
            # failure comes from later workspace/identity logic instead.
            self.assertNotIn("后台生成任务", str(cm.exception))
        finally:
            archive._final_excel = original


class UiEditButtonReadonlyTests(unittest.TestCase):
    """The explicit edit-history button must be disabled while generating."""

    def test_edit_history_button_disabled_while_generating(self):
        node = _extract_function("_render_historical_uat_cases_and_chats")
        body = ast.get_source_segment(SOURCE, node)
        self.assertIsNotNone(body)
        self.assertIn(
            "is_generating = bool(job and job.get('status') in ('starting', 'running'))",
            body)
        self.assertIn("disabled=is_generating", body)
        # The read-only notice is shown in both languages during generation.
        self.assertIn("read-only until the task finishes", body)
        self.assertIn("历史记录仅可查看，暂不可修改", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
