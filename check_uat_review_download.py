"""UAT review-download regression check (NO production data writes, NO API calls).

Run from project root: python check_uat_review_download.py
The checker AST-loads only the relevant functions from app.py and executes them
against temporary synthetic Runs. It does not import Streamlit or launch the UI.
"""
from __future__ import annotations

import ast
import hashlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
APP_PATH = ROOT / "app.py"
REQUIRED_FUNCTIONS = (
    "_clean_review_rows", "_excel_safe_value", "_rows_to_excel_bytes",
    "_get_review_directory", "_next_review_version_path",
    "_uat_commit_review_download",
)


class State(dict):
    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError as exc:
            raise AttributeError(key) from exc

    def __setattr__(self, key, value):
        self[key] = value


class StreamlitStub:
    def __init__(self):
        self.session_state = State()
        self.errors = []

    def error(self, text):
        self.errors.append(str(text))


def source_functions():
    src = APP_PATH.read_text(encoding="utf-8-sig")
    tree = ast.parse(src, filename=str(APP_PATH))
    indexed = {node.name: node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    absent = sorted(set(REQUIRED_FUNCTIONS) - indexed.keys())
    if absent:
        raise AssertionError("app.py 缺少函数：" + ", ".join(absent))
    selected = [indexed[name] for name in REQUIRED_FUNCTIONS]
    module = ast.fix_missing_locations(ast.Module(body=selected, type_ignores=[]))
    return src, tree, compile(module, str(APP_PATH), "exec")


class ReviewDownloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source, cls.tree, cls.selected_code = source_functions()

    def setUp(self):
        # Keep synthetic Runs inside the authorized workspace; system TEMP can
        # be ACL-blocked on this host, which is an environment issue unrelated
        # to review-download behavior.
        self.root = (ROOT / "data" / "output"
                     / f"_review_download_check_{os.getpid()}")
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.root, True)
        self.runs = self.root / "data" / "output" / "runs"
        self.runs.mkdir(parents=True)
        self.st = StreamlitStub()
        self.rows = [{
            "Test Case ID": "AI-TC-001", "Requirement ID": "REQ-001",
            "Scenario": "边界金额 50 元", "Preconditions": "账户有效",
            "Test Data": "金额=50", "Test Steps": "提交 50 元转账",
            "Expected Result": "符合该需求的预期", "Test Type": "Boundary",
            "Priority": "High", "Review Status": "待审核", "_选择": False,
        }]
        self.st.session_state.update(review_uat_rows=self.rows)

        # Identity helpers mirror the manifest guard, without touching project Runs.
        def resolve(runs_dir, run_id):
            candidates = []
            for p in Path(runs_dir).iterdir():
                if not p.is_dir() or p.is_symlink():
                    continue
                cfg = p / "experiment_config.json"
                if cfg.is_file():
                    try:
                        data = json.loads(cfg.read_text(encoding="utf-8-sig"))
                    except (OSError, ValueError):
                        continue
                    if data.get("run_id") == run_id:
                        candidates.append(p)
            return candidates[0] if len(candidates) == 1 else None

        def verify(runs_dir, run_path):
            p = Path(run_path)
            for child in Path(runs_dir).iterdir():
                if child == p and not p.is_symlink():
                    try:
                        return json.loads((p / "experiment_config.json").read_text(encoding="utf-8-sig")).get("run_id")
                    except (OSError, ValueError):
                        return None
            return None

        def resolve_file(raw):
            if not raw:
                return None
            p = Path(raw)
            return p if p.is_absolute() else self.root / p

        self.env = {
            "Path": Path, "re": re, "json": json, "hashlib": hashlib,
            "io": io, "BytesIO": io.BytesIO, "Workbook": Workbook,
            "Font": Font, "Alignment": Alignment,
            "get_column_letter": get_column_letter,
            "SELECTION_COLUMN": "_选择", "st": self.st,
            "RUNS_DIR": self.runs,
            "_uat_resolve_run_folder": resolve,
            "_uat_verified_folder_id": verify,
            "_resolve_project_file": resolve_file,
            # The UI save path writes a separate audit sidecar; this focused
            # download/version test stubs that optional audit writer only.
            "_write_manual_review_audit": lambda target, rows: None,
        }
        exec(self.selected_code, self.env)
        self.run1 = self.make_run("RUN-A", "20261106_101010_A")
        self.run2 = self.make_run("RUN-B", "20261106_202020_B")
        self.select(self.run1, "RUN-A")

    def make_run(self, run_id, folder_name):
        run = self.runs / folder_name
        run.mkdir()
        (run / "experiment_config.json").write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
        # Actual workbooks are not needed for the source-path ownership check.
        (run / "UAT_Initial.xlsx").write_bytes(b"INITIAL_ORIGINAL_" + run_id.encode())
        (run / "UAT_Final.xlsx").write_bytes(b"FINAL_ORIGINAL_" + run_id.encode())
        return run

    def select(self, run_path, run_id):
        self.st.session_state.last_run_summary = {
            "run_id": run_id, "pipeline_completed": True,
            "run_output_dir": str(run_path),
            "final_excel_file": str(run_path / "UAT_Final.xlsx"),
        }

    def snapshot(self, run):
        return (run / "UAT_Initial.xlsx").read_bytes(), (run / "UAT_Final.xlsx").read_bytes()

    def next_path(self):
        return self.env["_next_review_version_path"]()

    def binary_and_hash(self):
        rows = self.st.session_state.review_uat_rows
        binary = self.env["_rows_to_excel_bytes"](rows, sheet_title="Final Regenerated")
        cleaned = self.env["_clean_review_rows"](rows)
        digest = hashlib.sha256(json.dumps(cleaned, ensure_ascii=False, sort_keys=True, default=str).encode()).hexdigest()
        return binary, digest

    def download_click(self, path=None, run_id=None, data=None, digest=None):
        if path is None:
            path = self.next_path()
        if data is None or digest is None:
            data, digest = self.binary_and_hash()
        if run_id is None:
            run_id = self.st.session_state.last_run_summary["run_id"]
        self.env["_uat_commit_review_download"](str(path), data, run_id, digest)
        return path

    def test_01_app_syntax(self):
        compile(self.source, str(APP_PATH), "exec")

    def test_02_new_download_is_callback_not_old_save_button(self):
        self.assertIn('ui_t("保存人工修订版本")', self.source)
        self.assertIn('key="save_manual_review_version"', self.source)
        self.assertIn("_uat_commit_review_download(",
                      self.source[:self.source.index("with action_col5:")])
        self.assertNotIn("on_click=_uat_commit_review_download", self.source)
        self.assertIn('ui_t("下载已保存人工修订版本")', self.source)
        self.assertIn("data=_selected_path.read_bytes()", self.source)

    def test_03_initial_final_download_before_review_workbench(self):
        node = next(n for n in self.tree.body if isinstance(n, ast.FunctionDef)
                    and n.name == "_uat_render_current_run_results")
        s = ast.get_source_segment(self.source, node)
        self.assertLess(s.index('key="download_initial_uat"'), s.index('render_persistent_uat_table()'))
        self.assertLess(s.index('key="download_final_uat"'), s.index('render_persistent_uat_table()'))
        self.assertLess(s.index('render_persistent_uat_table()'), s.index('_render_run_scoped_chat_assistant()'))

    def test_04_render_does_not_create_review_xlsx(self):
        self.assertEqual(self.next_path().name, "UAT_Reviewed_v001_generated.xlsx")
        self.binary_and_hash()
        self.assertFalse(list(self.run1.rglob("*_generated.xlsx")))
        self.assertFalse((self.run1 / "review").exists())

    def test_05_download_content_matches_fresh_ai_chat_export(self):
        ai_chat_export, expected_hash = self.binary_and_hash()
        p = self.download_click(data=ai_chat_export, digest=expected_hash)
        downloaded = p.read_bytes()
        def workbook_table(binary):
            wb = load_workbook(io.BytesIO(binary), read_only=True)
            try:
                return wb.active.title, list(wb.active.values)
            finally:
                wb.close()
        self.assertEqual(downloaded, ai_chat_export)
        self.assertEqual(workbook_table(downloaded), workbook_table(ai_chat_export))
        title, data = workbook_table(downloaded)
        self.assertEqual(title, "Final Regenerated")
        self.assertEqual(len(data[0]), 10)
        self.assertNotIn("_选择", data[0])

    def test_06_numbering_increments_on_each_click(self):
        p1 = self.download_click()
        p2 = self.download_click()
        self.assertEqual(p1.name, "UAT_Reviewed_v001_generated.xlsx")
        self.assertEqual(p2.name, "UAT_Reviewed_v002_generated.xlsx")
        self.assertTrue(p1.is_file() and p2.is_file())

    def test_07_previous_legacy_review_versions_count(self):
        review = self.run1 / "review"
        review.mkdir(exist_ok=True)
        (review / "UAT_Reviewed_v007.xlsx").write_bytes(b"legacy")
        self.assertEqual(self.next_path().name, "UAT_Reviewed_v008_generated.xlsx")

    def test_08_runs_have_independent_numbering(self):
        self.download_click()
        self.download_click()
        self.select(self.run2, "RUN-B")
        self.assertEqual(self.next_path().name, "UAT_Reviewed_v001_generated.xlsx")
        p2 = self.download_click()
        self.assertEqual(p2.parent, self.run2 / "review")
        self.assertEqual(len(list((self.run1 / "review").glob("*_generated.xlsx"))), 2)

    def test_09_switching_run_before_click_rejects_write(self):
        first = self.next_path()
        data, digest = self.binary_and_hash()
        self.select(self.run2, "RUN-B")
        self.download_click(path=first, run_id="RUN-A", data=data, digest=digest)
        self.assertFalse(first.exists())
        self.assertTrue(self.st.session_state.get("_uat_review_download_error"))

    def test_10_stale_final_excel_path_from_other_run_rejected(self):
        self.st.session_state.last_run_summary["final_excel_file"] = str(self.run2 / "UAT_Final.xlsx")
        self.assertIsNone(self.next_path())
        self.assertFalse((self.run1 / "review").exists())

    def test_11_stale_rows_after_render_rejects_write(self):
        p = self.next_path()
        data, digest = self.binary_and_hash()
        self.st.session_state.review_uat_rows[0]["Scenario"] = "已经改变"
        self.download_click(path=p, data=data, digest=digest)
        self.assertFalse(p.exists())
        self.assertTrue(self.st.session_state.get("_uat_review_download_error"))

    def test_12_existing_file_cannot_be_overwritten(self):
        p = self.next_path()
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(b"preserve_old_version")
        self.download_click(path=p)
        self.assertEqual(p.read_bytes(), b"preserve_old_version")
        self.assertTrue(self.st.session_state.get("_uat_review_download_error"))

    def test_13_windows_style_folder_rename_keeps_run_identity(self):
        new_folder = self.runs / "中文重命名_RUNA"
        self.run1.rename(new_folder)
        self.select(new_folder, "RUN-A")
        p = self.download_click()
        self.assertEqual(p.parent.parent, new_folder)
        self.assertEqual(p.name, "UAT_Reviewed_v001_generated.xlsx")

    def test_14_no_unsaved_ai_chat_proposal_in_workbook(self):
        # A pending draft is intentionally absent from review_uat_rows.
        self.st.session_state["unsaved_ai_chat_draft"] = {"Scenario": "不要导出我"}
        p = self.download_click()
        wb = load_workbook(p, read_only=True)
        try:
            text = str(list(wb.active.values))
            self.assertNotIn("不要导出我", text)
            self.assertIn("边界金额 50 元", text)
        finally:
            wb.close()

    def test_15_original_initial_final_never_modified(self):
        before1 = self.snapshot(self.run1)
        before2 = self.snapshot(self.run2)
        self.download_click()
        self.download_click()
        self.assertEqual(before1, self.snapshot(self.run1))
        self.assertEqual(before2, self.snapshot(self.run2))

    def test_16_download_fails_when_original_final_missing(self):
        (self.run1 / "UAT_Final.xlsx").unlink()
        self.assertIsNone(self.next_path())

    def test_17_unrecognized_file_naming_not_counted(self):
        d = self.run1 / "review"
        d.mkdir(exist_ok=True)
        (d / "UAT_Reviewed_v009_other.xlsx").write_bytes(b"other")
        self.assertEqual(self.next_path().name, "UAT_Reviewed_v001_generated.xlsx")

    def test_18_only_expected_review_folder_accepted(self):
        target = self.run2 / "review" / "UAT_Reviewed_v001_generated.xlsx"
        target.parent.mkdir(exist_ok=True)
        self.download_click(path=target, run_id="RUN-A")
        self.assertFalse(target.exists())
        self.assertTrue(self.st.session_state.get("_uat_review_download_error"))

    def test_19_only_correct_generated_suffix_is_writable(self):
        target = self.run1 / "review" / "UAT_Reviewed_v001.xlsx"
        target.parent.mkdir(exist_ok=True)
        self.download_click(path=target)
        self.assertFalse(target.exists())
        self.assertTrue(self.st.session_state.get("_uat_review_download_error"))


if __name__ == "__main__":
    print("Review download safety check: temporary synthetic Runs only; no API, no real data writes.")
    unittest.main(verbosity=2)
