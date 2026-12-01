# -*- coding: utf-8 -*-
"""历史读取的重复执行防护：未变化的数据不重复扫描 / 重复解析。

两个真实测量：
1. ``_uat_cached_history_index`` 在文件夹集合未变化且 60s 内时，第二次调用
   不再调用 ``list_all_runs``（目录扫描只发生一次）。
2. ``_uat_cached_original_excel`` 以 (path, size, mtime) 为缓存键，同一版本
   历史 Excel 只解析一次（修复前该函数名含 cached 但未加 @st.cache_data）。
"""
from __future__ import annotations

import ast
import shutil
import time
import unittest
import uuid
from pathlib import Path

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


def _exec_func(name, ns):
    node = _extract_function(name)
    exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])),
                 str(APP), "exec"), ns)
    return ns[name]


class HistoryIndexCacheTests(unittest.TestCase):
    def setUp(self):
        self.runs_dir = (ROOT / f"__hist_perf_{uuid.uuid4().hex[:8]}").resolve()
        self.runs_dir.mkdir()
        self.addCleanup(shutil.rmtree, self.runs_dir, True)

    def test_second_render_does_not_rescan_history_directory(self):
        import src.uat_chat.archive as archive
        scans = []
        original_list = archive.list_all_runs
        original_dup = archive.list_duplicate_run_ids
        archive.list_all_runs = lambda runs_dir, limit=40: scans.append(1) or []
        archive.list_duplicate_run_ids = lambda runs_dir: []
        try:
            ns = {"st": _FakeST(), "time": time, "RUNS_DIR": self.runs_dir}
            index = _exec_func("_uat_cached_history_index", ns)
            index()
            index()
            self.assertEqual(len(scans), 1, "history directory was rescanned")
        finally:
            archive.list_all_runs = original_list
            archive.list_duplicate_run_ids = original_dup

    def test_folder_set_change_invalidates_index_cache(self):
        import src.uat_chat.archive as archive
        scans = []
        original_list = archive.list_all_runs
        original_dup = archive.list_duplicate_run_ids
        archive.list_all_runs = lambda runs_dir, limit=40: scans.append(1) or []
        archive.list_duplicate_run_ids = lambda runs_dir: []
        try:
            ns = {"st": _FakeST(), "time": time, "RUNS_DIR": self.runs_dir}
            index = _exec_func("_uat_cached_history_index", ns)
            index()
            (self.runs_dir / "20261122_000000").mkdir()
            index()
            self.assertEqual(len(scans), 2, "new Run folder must invalidate the cache")
        finally:
            archive.list_all_runs = original_list
            archive.list_duplicate_run_ids = original_dup


class OriginalExcelCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = (ROOT / f"__excel_perf_{uuid.uuid4().hex[:8]}").resolve()
        self.tmp.mkdir()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.excel = self.tmp / "UAT_Final.xlsx"
        self.excel.write_bytes(b"fake-xlsx-bytes")

    def test_unchanged_excel_is_parsed_once(self):
        import streamlit as real_st
        parses = []

        def fake_load(path):
            parses.append(str(path))
            return (["Case ID"], [{"Case ID": "AI-TC-001"}])

        ns = {"st": real_st, "Path": Path,
              "load_uat_excel_for_display": fake_load}
        cached = _exec_func("_uat_cached_original_excel", ns)
        info = self.excel.stat()
        first = cached(str(self.excel), info.st_size, info.st_mtime_ns)
        second = cached(str(self.excel), info.st_size, info.st_mtime_ns)
        self.assertEqual(first, second)
        self.assertEqual(len(parses), 1, "same Excel version was parsed twice")

    def test_changed_excel_is_reparsed(self):
        import streamlit as real_st
        parses = []

        def fake_load(path):
            parses.append(str(path))
            return (["Case ID"], [{"Case ID": f"AI-TC-{len(parses):03d}"}])

        ns = {"st": real_st, "Path": Path,
              "load_uat_excel_for_display": fake_load}
        cached = _exec_func("_uat_cached_original_excel", ns)
        info = self.excel.stat()
        cached(str(self.excel), info.st_size, info.st_mtime_ns)
        self.excel.write_bytes(b"changed-xlsx-bytes")
        info2 = self.excel.stat()
        cached(str(self.excel), info2.st_size, info2.st_mtime_ns)
        self.assertEqual(len(parses), 2, "changed Excel must be re-parsed")


if __name__ == "__main__":
    unittest.main(verbosity=2)
