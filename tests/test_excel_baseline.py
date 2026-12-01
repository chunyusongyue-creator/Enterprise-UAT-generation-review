# -*- coding: utf-8 -*-
"""Offline tests for immutable Initial/Final baselines and 10-column exports."""
from __future__ import annotations

import hashlib
import shutil
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from openpyxl import Workbook, load_workbook

from src.export.excel_exporter import ExcelExporter
from src.models.test_case import TestCase


def _case(case_id="TC-1"):
    return TestCase(
        test_case_id=case_id,
        requirement_id="R",
        scenario="S",
        preconditions=["P"],
        test_data={"amount": "100"},
        test_steps=["step"],
        expected_result="E",
        test_type="Positive",
        priority="High",
        review_status="待审核",
    )


def _coverage():
    return {
        "total_requirements": 1,
        "covered_requirements": 1,
        "uncovered_requirements": 0,
        "coverage_rate": 100,
        "uncovered_requirement_ids": [],
    }


class ExcelBaselineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path("data") / "output" / "runs" / "__dsh_excel_baseline_test"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "UAT_Initial.xlsx"

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_first_write_and_second_write_rejected(self):
        ExcelExporter.export(
            [_case()], _coverage(), {"R": ["TC-1"]}, str(self.path),
            allow_overwrite=False)
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        with self.assertRaises(FileExistsError):
            ExcelExporter.export(
                [_case("TC-2")], _coverage(), {"R": ["TC-2"]},
                str(self.path), allow_overwrite=False)
        self.assertEqual(
            hashlib.sha256(self.path.read_bytes()).hexdigest(), digest)

    def test_baseline_has_exact_ten_columns(self):
        ExcelExporter.export(
            [_case()], _coverage(), {"R": ["TC-1"]}, str(self.path),
            allow_overwrite=False)
        workbook = load_workbook(self.path, read_only=True)
        headers = [cell.value for cell in next(
            workbook["UAT Test Cases"].iter_rows(min_row=1, max_row=1))]
        self.assertEqual(headers, [
            "Test Case ID", "Requirement ID", "Scenario", "Preconditions",
            "Test Data", "Test Steps", "Expected Result", "Test Type",
            "Priority", "Review Status",
        ])
        self.assertEqual(
            workbook["UAT Test Cases"].max_column, 10)
        workbook.close()

    def test_failed_second_write_does_not_remove_existing_file(self):
        ExcelExporter.export(
            [_case()], _coverage(), {"R": ["TC-1"]}, str(self.path),
            allow_overwrite=False)
        before = hashlib.sha256(self.path.read_bytes()).hexdigest()
        try:
            ExcelExporter.export(
                [_case("TC-X")], _coverage(), {"R": ["TC-X"]},
                str(self.path), allow_overwrite=False)
        except FileExistsError:
            pass
        self.assertTrue(self.path.is_file())
        self.assertEqual(
            hashlib.sha256(self.path.read_bytes()).hexdigest(), before)

    def test_concurrent_writers_have_exactly_one_winner(self):
        def write(index):
            try:
                ExcelExporter.export(
                    [_case(f"TC-{index}")], _coverage(),
                    {"R": [f"TC-{index}"]}, str(self.path),
                    allow_overwrite=False)
                return "created"
            except FileExistsError:
                return "exists"

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(write, range(8)))
        self.assertEqual(results.count("created"), 1)
        self.assertEqual(results.count("exists"), 7)
        self.assertTrue(self.path.is_file())
        workbook = load_workbook(self.path, read_only=True)
        values = [row[0] for row in workbook["UAT Test Cases"].iter_rows(
            min_row=2, max_row=2, max_col=1, values_only=True)]
        self.assertTrue(str(values[0]).startswith("TC-"))
        workbook.close()


    def test_save_failure_does_not_publish_a_baseline(self):
        for name in ("UAT_Initial.xlsx", "UAT_Final.xlsx"):
            path = self.root / name
            with self.subTest(name=name):
                with mock.patch.object(
                        Workbook, "save", side_effect=OSError("disk full")):
                    with self.assertRaises(OSError):
                        ExcelExporter.export(
                            [_case()], _coverage(), {"R": ["TC-1"]},
                            str(path), allow_overwrite=False)
                self.assertFalse(path.exists())
                self.assertEqual(
                    list(path.parent.glob(f".{path.name}.*.tmp")), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
