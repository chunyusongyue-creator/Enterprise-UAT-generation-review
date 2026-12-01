# -*- coding: utf-8 -*-
"""Read-only validation of ai_main's protected-Run artifact guard."""
from __future__ import annotations

import ast
import hashlib
import json
import shutil
import unittest
from pathlib import Path


class ProtectedRunGuardTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data/output/runs/__protected_guard_test")
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self.source = Path("ai_main.py").read_text(encoding="utf-8")
        tree = ast.parse(self.source)
        assignment = next(
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(target, ast.Name)
                    and target.id == "_protected_existing"
                    for target in node.targets))
        guard = next(
            node for node in tree.body
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == "_protected_existing")
        self.code = (
            ast.get_source_segment(self.source, assignment) + "\n"
            + ast.get_source_segment(self.source, guard))

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def _namespace(self):
        return {
            "Path": Path,
            "_resume_failed_run": False,
            "run_id": "RUN-EXISTING",
            "initial_output_path": self.root / "UAT_Initial.xlsx",
            "final_output_path": self.root / "UAT_Final.xlsx",
            "run_output_dir": self.root,
        }

    def test_existing_final_gate_without_baseline_blocks_rerun(self):
        status = self.root / "final_pipeline_status.json"
        status.write_text(json.dumps({
            "pipeline_status": "PASS", "run_id": "RUN-EXISTING"}),
            encoding="utf-8")
        before = status.read_bytes()
        with self.assertRaises(RuntimeError) as raised:
            exec(compile(self.code, "ai_main.py:protected_guard", "exec"),
                 self._namespace())
        self.assertIn("Run ID 已存在", str(raised.exception))
        self.assertEqual(status.read_bytes(), before)

    def test_existing_initial_is_not_modified(self):
        initial = self.root / "UAT_Initial.xlsx"
        initial.write_bytes(b"ORIGINAL")
        before = hashlib.sha256(initial.read_bytes()).hexdigest()
        with self.assertRaises(RuntimeError):
            exec(compile(self.code, "ai_main.py:protected_guard", "exec"),
                 self._namespace())
        self.assertEqual(
            hashlib.sha256(initial.read_bytes()).hexdigest(), before)

    def test_empty_run_directory_is_allowed(self):
        exec(compile(self.code, "ai_main.py:protected_guard", "exec"),
             self._namespace())


if __name__ == "__main__":
    unittest.main()
