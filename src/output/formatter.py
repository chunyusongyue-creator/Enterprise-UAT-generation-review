"""Output formatter — writes test cases to Excel, JSON, and Markdown."""

import json
import os
from typing import Any

from src.utils.logger import get_logger


class OutputFormatter:
    """Formats and writes test cases to multiple output formats.

    Supported formats:
        - Excel (.xlsx) via openpyxl
        - JSON
        - Markdown
    """

    def __init__(self) -> None:
        self.logger = get_logger("output_formatter")

    def format(
        self,
        test_cases: list[dict[str, Any]],
        traceability: dict[str, Any],
        requirements: list[dict[str, Any]],
        coverage_report: dict[str, Any],
        quality_report: dict[str, Any],
        output_dir: str,
        formats: list[str],
    ) -> dict[str, str]:
        """Format and write output files.

        Args:
            test_cases: List of test case dicts.
            traceability: Traceability matrix dict.
            requirements: List of requirement dicts.
            coverage_report: Coverage report dict.
            quality_report: Quality report dict.
            output_dir: Output directory path.
            formats: List of format names ("excel", "json", "markdown").

        Returns:
            Dict mapping format name → output file path.
        """
        os.makedirs(output_dir, exist_ok=True)
        paths: dict[str, str] = {}

        for fmt in formats:
            fmt = fmt.strip().lower()
            if fmt == "excel":
                path = self._write_excel(
                    test_cases, traceability, requirements,
                    coverage_report, output_dir,
                )
                paths["excel"] = path
            elif fmt == "json":
                path = self._write_json(
                    test_cases, traceability, requirements,
                    coverage_report, quality_report, output_dir,
                )
                paths["json"] = path
            elif fmt == "markdown":
                path = self._write_markdown(
                    test_cases, traceability, requirements,
                    coverage_report, quality_report, output_dir,
                )
                paths["markdown"] = path
            else:
                self.logger.warning("Unknown output format: %s", fmt)

        self.logger.info("Output written: %s", list(paths.keys()))
        return paths

    # ------------------------------------------------------------------ #
    #  Excel output                                                      #
    # ------------------------------------------------------------------ #
    def _write_excel(
        self,
        test_cases: list[dict[str, Any]],
        traceability: dict[str, Any],
        requirements: list[dict[str, Any]],
        coverage_report: dict[str, Any],
        output_dir: str,
    ) -> str:
        """Write test cases to an Excel file with multiple sheets."""
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill

        path = os.path.join(output_dir, "08_AI_Agent_test_cases.xlsx")
        wb = Workbook()

        # --- Sheet 1: Test Cases ---
        ws = wb.active
        ws.title = "Test Cases"
        headers = [
            "Test Case ID", "Requirement ID", "Test Scenario", "Test Type",
            "Priority", "Preconditions", "Test Steps", "Test Data",
            "Expected Result", "Actual Result", "Status", "Notes",
        ]
        ws.append(headers)
        for cell in ws[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="4472C4", end_color="4472C4",
                                   fill_type="solid")
            cell.font = Font(bold=True, color="FFFFFF")

        for tc in test_cases:
            steps = tc.get("test_steps", [])
            steps_text = "\n".join(
                f"{i+1}. {s}" for i, s in enumerate(steps)
            ) if isinstance(steps, list) else str(steps)
            ws.append([
                tc.get("test_case_id", ""),
                tc.get("requirement_id", ""),
                tc.get("test_scenario", ""),
                tc.get("test_type", ""),
                tc.get("priority", ""),
                tc.get("preconditions", ""),
                steps_text,
                tc.get("test_data", ""),
                tc.get("expected_result", ""),
                tc.get("actual_result", ""),
                tc.get("status", ""),
                tc.get("notes", ""),
            ])

        # Auto-width (approximate)
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 50)

        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(wrap_text=True, vertical="top")

        # --- Sheet 2: Requirements ---
        ws2 = wb.create_sheet("Requirements")
        req_headers = [
            "Requirement ID", "Title", "Description", "Category",
            "Priority", "Source Reference", "User Roles",
            "Inputs", "Outputs", "Acceptance Criteria", "Dependencies",
        ]
        ws2.append(req_headers)
        for cell in ws2[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="4472C4", end_color="4472C4",
                                   fill_type="solid")
            cell.font = Font(bold=True, color="FFFFFF")

        for req in requirements:
            ws2.append([
                req.get("requirement_id", ""),
                req.get("title", ""),
                req.get("description", ""),
                req.get("category", ""),
                req.get("priority", ""),
                req.get("source_reference", ""),
                ", ".join(req.get("user_roles", [])),
                ", ".join(req.get("inputs", [])),
                ", ".join(req.get("outputs", [])),
                "; ".join(req.get("acceptance_criteria", [])),
                ", ".join(req.get("dependencies", [])),
            ])

        # --- Sheet 3: Traceability Matrix ---
        ws3 = wb.create_sheet("Traceability")
        trace_headers = ["Requirement ID", "Title", "Test Case IDs", "Coverage Status"]
        ws3.append(trace_headers)
        for cell in ws3[1]:
            cell.font = Font(bold=True)
            cell.fill = PatternFill(start_color="4472C4", end_color="4472C4",
                                   fill_type="solid")
            cell.font = Font(bold=True, color="FFFFFF")

        req_map = {r.get("requirement_id", ""): r for r in requirements}
        for rid, tc_ids in traceability.get("forward", {}).items():
            req = req_map.get(rid, {})
            ws3.append([
                rid,
                req.get("title", ""),
                ", ".join(tc_ids) if tc_ids else "",
                "Covered" if tc_ids else "Uncovered",
            ])

        # --- Sheet 4: Coverage Summary ---
        ws4 = wb.create_sheet("Coverage Summary")
        ws4.append(["Metric", "Value"])
        ws4.append(["Total Requirements", coverage_report.get("total_requirements", 0)])
        ws4.append(["Covered Requirements", coverage_report.get("covered_requirements", 0)])
        ws4.append(["Coverage Rate", f"{coverage_report.get('coverage_rate', 0):.1%}"])
        ws4.append(["Uncovered Requirements",
                     ", ".join(coverage_report.get("uncovered_requirements", []))])
        ws4.append([])
        ws4.append(["Per Type Coverage"])
        for t, rate in coverage_report.get("per_type_coverage", {}).items():
            ws4.append([t, f"{rate:.1%}"])
        ws4.append([])
        ws4.append(["Gaps Identified"])
        for gap in coverage_report.get("gaps", []):
            ws4.append([
                gap.get("requirement_id", ""),
                gap.get("gap_type", ""),
                gap.get("description", ""),
            ])

        for cell in ws4[1]:
            cell.font = Font(bold=True)

        wb.save(path)
        self.logger.info("Excel written: %s", path)
        return path

    # ------------------------------------------------------------------ #
    #  JSON output                                                       #
    # ------------------------------------------------------------------ #
    def _write_json(
        self,
        test_cases: list[dict[str, Any]],
        traceability: dict[str, Any],
        requirements: list[dict[str, Any]],
        coverage_report: dict[str, Any],
        quality_report: dict[str, Any],
        output_dir: str,
    ) -> str:
        """Write all data to a JSON file."""
        path = os.path.join(output_dir, "08_AI_Agent_test_cases.json")
        data = {
            "test_cases": test_cases,
            "requirements": requirements,
            "traceability": traceability,
            "coverage_report": coverage_report,
            "quality_report": quality_report,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        self.logger.info("JSON written: %s", path)
        return path

    # ------------------------------------------------------------------ #
    #  Markdown output                                                   #
    # ------------------------------------------------------------------ #
    def _write_markdown(
        self,
        test_cases: list[dict[str, Any]],
        traceability: dict[str, Any],
        requirements: list[dict[str, Any]],
        coverage_report: dict[str, Any],
        quality_report: dict[str, Any],
        output_dir: str,
    ) -> str:
        """Write a Markdown summary report."""
        path = os.path.join(output_dir, "08_AI_Agent_test_cases.md")
        lines: list[str] = []

        lines.append("# AI Agent Generated Test Cases — Report\n")
        lines.append(f"**Total Test Cases:** {len(test_cases)}\n")
        lines.append(f"**Total Requirements:** {len(requirements)}\n")
        lines.append(f"**Coverage Rate:** {coverage_report.get('coverage_rate', 0):.1%}\n")
        lines.append(f"**Quality Status:** {'PASSED' if quality_report.get('passed') else 'ISSUES FOUND'}\n")
        lines.append("\n---\n")

        # Requirements table
        lines.append("## Requirements\n")
        lines.append("| ID | Title | Category | Priority |")
        lines.append("|----|-------|----------|----------|")
        for req in requirements:
            lines.append(
                f"| {req.get('requirement_id', '')} | {req.get('title', '')} "
                f"| {req.get('category', '')} | {req.get('priority', '')} |"
            )
        lines.append("")

        # Test cases table
        lines.append("## Test Cases\n")
        lines.append("| TC ID | Req ID | Scenario | Type | Priority | Expected Result |")
        lines.append("|-------|--------|----------|------|----------|-----------------|")
        for tc in test_cases:
            expected = tc.get("expected_result", "")[:80]
            lines.append(
                f"| {tc.get('test_case_id', '')} | {tc.get('requirement_id', '')} "
                f"| {tc.get('test_scenario', '')[:60]} | {tc.get('test_type', '')} "
                f"| {tc.get('priority', '')} | {expected} |"
            )
        lines.append("")

        # Traceability
        lines.append("## Traceability Matrix\n")
        lines.append("| Requirement ID | Title | Test Case IDs | Status |")
        lines.append("|----------------|-------|---------------|--------|")
        req_map = {r.get("requirement_id", ""): r for r in requirements}
        for rid, tc_ids in traceability.get("forward", {}).items():
            req = req_map.get(rid, {})
            lines.append(
                f"| {rid} | {req.get('title', '')} "
                f"| {', '.join(tc_ids) if tc_ids else '—'} "
                f"| {'Covered' if tc_ids else 'Uncovered'} |"
            )
        lines.append("")

        # Coverage gaps
        gaps = coverage_report.get("gaps", [])
        if gaps:
            lines.append("## Coverage Gaps\n")
            lines.append("| Requirement ID | Gap Type | Description |")
            lines.append("|----------------|----------|-------------|")
            for gap in gaps:
                lines.append(
                    f"| {gap.get('requirement_id', '')} "
                    f"| {gap.get('gap_type', '')} "
                    f"| {gap.get('description', '')} |"
                )
            lines.append("")

        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

        self.logger.info("Markdown written: %s", path)
        return path
