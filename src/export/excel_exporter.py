import json
import os
import shutil
import tempfile

from openpyxl import Workbook
from openpyxl.styles import Font, Alignment
from openpyxl.utils import get_column_letter


def _export_review_status(value: str) -> str:
    """English runs must not leak the Chinese default status into the Excel."""
    text = str(value or "")
    if not os.environ.get("UAT_UI_LANG", "").lower().startswith("en"):
        return text
    try:
        from ..ui.i18n import lookup
        return lookup(text, "en") or text
    except Exception:  # noqa: BLE001 - fall back to the raw value
        return text


class ExcelExporter:

    @staticmethod
    def export(
        test_cases,
        coverage_report,
        traceability_matrix,
        output_path,
        *,
        allow_overwrite=True,
        formal_ac_coverage=None,
        case_evidence=None,
        requirement_gaps=None,
        final_pipeline_status=None,
    ):
        """
        将 UAT Test Cases、Coverage 和 Traceability
        导出到一个 Excel 文件。

        正式 Initial / Final 使用 allow_overwrite=False；文件一旦存在，
        写入层直接拒绝。先写同目录临时文件，再原子提交，避免半成品。
        """

        output_path = os.fspath(output_path)
        if not allow_overwrite and os.path.exists(output_path):
            raise FileExistsError(
                f"基线 Excel 已存在，拒绝覆盖：{output_path}")

        # 确保输出目录存在
        output_dir = os.path.dirname(output_path)

        if output_dir:
            os.makedirs(output_dir, exist_ok=True)

        # Use a unique temporary path: concurrent writers must not share or
        # truncate each other's in-progress workbook.
        temp_fd, temporary_path = tempfile.mkstemp(
            prefix="." + os.path.basename(output_path) + ".",
            suffix=".tmp",
            dir=output_dir or ".")
        os.close(temp_fd)

        # 创建 Workbook
        workbook = Workbook()

        # =================================================
        # Sheet 1: UAT Test Cases
        # =================================================

        worksheet = workbook.active
        worksheet.title = "UAT Test Cases"

        headers = [
            "Test Case ID",
            "Requirement ID",
            "Scenario",
            "Preconditions",
            "Test Data",
            "Test Steps",
            "Expected Result",
            "Test Type",
            "Priority",
            "Review Status"
        ]

        worksheet.append(headers)

        # 表头加粗
        for cell in worksheet[1]:
            cell.font = Font(bold=True)
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center"
            )

        # 写入 Test Case
        for test_case in test_cases:

            preconditions = "\n".join(
                test_case.preconditions
            )

            test_data = json.dumps(
                test_case.test_data,
                ensure_ascii=False
            )

            test_steps = "\n".join(
                f"{index}. {step}"
                for index, step in enumerate(
                    test_case.test_steps,
                    start=1
                )
            )

            worksheet.append([
                test_case.test_case_id,
                test_case.requirement_id,
                test_case.scenario,
                preconditions,
                test_data,
                test_steps,
                test_case.expected_result,
                test_case.test_type,
                test_case.priority,
                _export_review_status(test_case.review_status)
            ])

        # 自动换行
        for row in worksheet.iter_rows():
            for cell in row:
                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=True
                )

        # 设置列宽
        column_widths = {
            1: 15,
            2: 18,
            3: 30,
            4: 35,
            5: 35,
            6: 50,
            7: 45,
            8: 15,
            9: 12,
            10: 15
        }

        for column_number, width in column_widths.items():

            column_letter = get_column_letter(
                column_number
            )

            worksheet.column_dimensions[
                column_letter
            ].width = width

        # 冻结表头
        worksheet.freeze_panes = "A2"


        # =================================================
        # Sheet 2: Traceability Matrix
        # =================================================

        trace_sheet = workbook.create_sheet(
            "Traceability Matrix"
        )

        trace_sheet.append([
            "Requirement ID",
            "Test Case IDs",
            "Test Case Count"
        ])

        for cell in trace_sheet[1]:
            cell.font = Font(bold=True)

        for requirement_id, test_case_ids in (
            traceability_matrix.items()
        ):

            trace_sheet.append([
                requirement_id,
                ", ".join(test_case_ids),
                len(test_case_ids)
            ])

        trace_sheet.column_dimensions["A"].width = 20
        trace_sheet.column_dimensions["B"].width = 60
        trace_sheet.column_dimensions["C"].width = 20


        # =================================================
        # Sheet 3: Coverage Summary
        # =================================================

        coverage_sheet = workbook.create_sheet(
            "Coverage Summary"
        )

        coverage_sheet.append([
            "Metric",
            "Value"
        ])

        for cell in coverage_sheet[1]:
            cell.font = Font(bold=True)

        coverage_sheet.append([
            "Total Requirements",
            coverage_report["total_requirements"]
        ])

        coverage_sheet.append([
            "Covered Requirements",
            coverage_report["covered_requirements"]
        ])

        coverage_sheet.append([
            "Uncovered Requirements",
            coverage_report["uncovered_requirements"]
        ])

        coverage_sheet.append([
            "Coverage Rate",
            f'{coverage_report["coverage_rate"]}%'
        ])

        coverage_sheet.append([
            "Uncovered Requirement IDs",
            ", ".join(
                coverage_report[
                    "uncovered_requirement_ids"
                ]
            )
        ])

        # The original five rows describe Requirement-level coverage only.
        # Keep them unchanged; add explicitly-labelled AC/GO status rows when
        # the caller supplies already-computed sidecars.
        if (isinstance(formal_ac_coverage, dict)
                or isinstance(final_pipeline_status, dict)):
            coverage_sheet.append([
                "Coverage Scope",
                "REQUIREMENT_LEVEL_ONLY (not Formal AC coverage)"
            ])

        evidence_rows = {}
        if isinstance(case_evidence, dict):
            final_evidence = case_evidence.get("final")
            if not isinstance(final_evidence, dict):
                final_evidence = case_evidence
            for row in (final_evidence.get("case_results") or []):
                if isinstance(row, dict):
                    evidence_rows[str(row.get("case_id") or "")] = row

        if isinstance(formal_ac_coverage, dict):
            _ac_total = int(formal_ac_coverage.get("total_formal_acs") or 0)
            _ac_covered = int(
                formal_ac_coverage.get("candidate_covered_ac_count") or 0)
            coverage_sheet.append([
                "Formal AC Candidate Coverage",
                f"{_ac_covered}/{_ac_total}"
            ])
            coverage_sheet.append([
                "Formal AC Candidate Coverage Rate",
                f"{(100.0 * _ac_covered / _ac_total) if _ac_total else 0.0:.2f}%"
            ])
            coverage_sheet.append([
                "Formal AC Candidate Coverage Meaning",
                "CANDIDATE ONLY; not verified and not Official Pass"
            ])

        if isinstance(final_pipeline_status, dict):
            coverage_sheet.append([
                "Pipeline Execution Completed",
                str(bool(final_pipeline_status.get("pipeline_completed")))
            ])
            coverage_sheet.append([
                "Final Gate Status",
                str(final_pipeline_status.get("pipeline_status")
                    or final_pipeline_status.get("gate_status")
                    or "NOT_AVAILABLE")
            ])
            coverage_sheet.append([
                "Official Pass",
                str(bool(final_pipeline_status.get("official_pass")))
            ])
            coverage_sheet.append([
                "Final Gate Blocking Reasons",
                "; ".join(
                    str(item.get("code") or "")
                    for item in (final_pipeline_status.get(
                        "blocking_reasons") or [])
                    if isinstance(item, dict))
                or "NONE"
            ])

        coverage_sheet.column_dimensions["A"].width = 38
        coverage_sheet.column_dimensions["B"].width = 70

        # =================================================
        # Sheet 4: Formal AC Traceability (optional sidecars only)
        # =================================================
        if isinstance(formal_ac_coverage, dict):
            ac_sheet = workbook.create_sheet(
                "Formal AC Traceability")
            ac_headers = [
                "Requirement ID",
                "Formal AC ID",
                "Formal AC Text",
                "Candidate Case IDs",
                "Candidate Case Count",
                "Candidate Coverage Status",
                "Linked Requirement Gaps",
                "AC Reference / Identity Status",
                "Source Evidence Status",
                "Validator Status",
                "Reviewer Semantic Status",
                "Human Review Status",
                "Final Gate Status",
            ]
            ac_sheet.append(ac_headers)
            for cell in ac_sheet[1]:
                cell.font = Font(bold=True)
                cell.alignment = Alignment(
                    horizontal="center", vertical="center")

            for req in formal_ac_coverage.get("requirements") or []:
                if not isinstance(req, dict):
                    continue
                rid = str(req.get("requirement_id") or "")
                identity = str(req.get("formal_identity_valid"))
                for ac in req.get("acs") or []:
                    if not isinstance(ac, dict):
                        continue
                    index = ac.get("original_ac_index")
                    acid = f"{rid}::AC:{index}"
                    cases = [str(x) for x in (
                        ac.get("candidate_case_ids") or [])]
                    gaps = []
                    for gap in (ac.get("linked_gaps") or []):
                        if isinstance(gap, dict):
                            gaps.append(
                                str(gap.get("gap_scope") or "")
                                + ": "
                                + str(gap.get("reason") or ""))
                    source_parts = []
                    validator_parts = []
                    reviewer_parts = []
                    human_parts = []
                    for cid in cases:
                        row = evidence_rows.get(cid) or {}
                        gid = row.get("generator_ac_identity") or {}
                        source_parts.append(
                            f"{cid}: {gid.get('status') or 'NOT_AVAILABLE'}")
                        validator_parts.append(
                            f"{cid}: {row.get('status') or 'NOT_AVAILABLE'}"
                            + (f" / {row.get('ac_verification', {}).get('status')}"
                               if isinstance(row.get("ac_verification"), dict)
                               and row.get("ac_verification", {}).get("status")
                               else ""))
                        reviewer = row.get("reviewer_semantics") or {}
                        reviewer_parts.append(
                            f"{cid}: {reviewer.get('semantic_alignment') or 'NOT_AVAILABLE'}")
                        verdict = row.get("verdict") or {}
                        human_parts.append(
                            f"{cid}: {verdict.get('human_review') or 'PENDING'}")
                    if isinstance(final_pipeline_status, dict):
                        gate_status = (
                            str(final_pipeline_status.get("pipeline_status")
                                or final_pipeline_status.get("gate_status")
                                or "NOT_AVAILABLE")
                            + "; official_pass="
                            + str(bool(final_pipeline_status.get(
                                "official_pass"))))
                    else:
                        gate_status = "NOT_AVAILABLE"
                    ac_sheet.append([
                        rid,
                        acid,
                        str(ac.get("original_ac_text") or ""),
                        ", ".join(cases),
                        len(cases),
                        str(ac.get("coverage_status") or "NOT_AVAILABLE"),
                        " | ".join(gaps),
                        f"formal_identity_valid={identity};"
                        f" formal_source={ac.get('formal_source') or 'NOT_AVAILABLE'}",
                        " | ".join(source_parts) or "NOT_APPLICABLE",
                        " | ".join(validator_parts) or "NOT_APPLICABLE",
                        " | ".join(reviewer_parts) or "NOT_APPLICABLE",
                        " | ".join(human_parts) or "NOT_APPLICABLE",
                        gate_status,
                    ])
            for column_number, width in {
                    1: 16, 2: 20, 3: 55, 4: 30, 5: 12, 6: 24,
                    7: 40, 8: 35, 9: 40, 10: 40, 11: 35,
                    12: 30, 13: 35}.items():
                ac_sheet.column_dimensions[
                    get_column_letter(column_number)].width = width
            ac_sheet.freeze_panes = "A2"


        # =================================================
        # 保存 Excel
        # =================================================

        if not allow_overwrite and os.path.exists(output_path):
            raise FileExistsError(
                f"基线 Excel 已存在，拒绝覆盖：{output_path}")
        try:
            workbook.save(temporary_path)
            if allow_overwrite:
                os.replace(temporary_path, output_path)
            else:
                # Atomic no-overwrite publish.  os.link fails if target exists;
                # never use os.replace for an immutable baseline.
                try:
                    os.link(temporary_path, output_path)
                except FileExistsError:
                    raise
                except OSError:
                    created = False
                    try:
                        target_fd = os.open(
                            output_path,
                            os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                            0o600)
                        created = True
                        with os.fdopen(target_fd, "wb") as target_file:
                            with open(temporary_path, "rb") as source_file:
                                shutil.copyfileobj(source_file, target_file)
                    except BaseException:
                        if created:
                            try:
                                os.unlink(output_path)
                            except OSError:
                                pass
                        raise
        finally:
            if os.path.exists(temporary_path):
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass

        return output_path