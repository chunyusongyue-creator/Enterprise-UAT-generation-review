"""Legacy rule-based UAT entrypoint.

This entrypoint never ran the mandatory AI Enhancement or Enhancement
Integrity Guard, so it must not generate formal UAT output.  Use ai_main.py
(CLI/UI formal entrypoint) instead.
"""
raise SystemExit(
    "main.py is disabled: legacy rule-based generation bypasses mandatory "
    "AI Enhancement and Enhancement Integrity Guard. Use ai_main.py."
)

from src.document.document_parser import DocumentParser, DocumentParseError
from src.requirements.requirement_extractor import RequirementExtractor
from src.requirements.validator import RequirementValidator
from src.generation.scenario_generator import ScenarioGenerator
from src.generation.test_case_generator import TestCaseGenerator
from src.analysis.coverage_analyzer import CoverageAnalyzer
from src.analysis.traceability_builder import TraceabilityBuilder
from src.analysis.test_case_quality_analyzer import TestCaseQualityAnalyzer
from src.export.excel_exporter import ExcelExporter


# =========================================================
# 1. 读取业务需求文档
# =========================================================

file_path = (
    "data/input/"
    "01_GPT生成的原始业务需求_个人消费贷款申请系统.docx"
)

try:
    # =====================================================
    # 1. Document Parsing
    # =====================================================

    parser = DocumentParser()

    text = parser.parse(file_path)

    print("===== 文档解析成功 =====")
    print("文档名称：", parser.get_document_name(file_path))
    print("文本长度：", len(text))

    print("\n===== 前2000个字符 =====")
    print(text[:2000])


    # =====================================================
    # 2. Requirement Extraction
    # =====================================================

    print("\n===== Requirement Extraction =====")

    requirements = RequirementExtractor.extract(text)

    print("提取需求数量：", len(requirements))

    for requirement in requirements:
        print(
            requirement.requirement_id,
            "|",
            requirement.title,
            "|",
            requirement.description
        )


    # =====================================================
    # 3. Requirement Validation
    # =====================================================

    print("\n===== Requirement Validation =====")

    valid_requirements = []
    invalid_requirements = []

    for requirement in requirements:

        errors = RequirementValidator.validate(requirement)

        if errors:
            invalid_requirements.append(requirement)

            print(
                f"❌ {requirement.requirement_id} "
                f"{requirement.title} 校验失败"
            )

            for error in errors:
                print("   -", error)

        else:
            valid_requirements.append(requirement)

            print(
                f"✅ {requirement.requirement_id} "
                f"{requirement.title} 校验通过"
            )


    print("\n===== Validation Summary =====")
    print("总需求数量：", len(requirements))
    print("校验通过：", len(valid_requirements))
    print("校验失败：", len(invalid_requirements))


    # =====================================================
    # 4. Scenario Generation
    # =====================================================

    print("\n===== Scenario Generation =====")

    all_scenarios = []

    for requirement in valid_requirements:

        scenarios = ScenarioGenerator.generate(requirement)

        all_scenarios.extend(scenarios)

        for scenario in scenarios:
            print(
                scenario.scenario_id,
                "|",
                scenario.requirement_id,
                "|",
                scenario.scenario_type,
                "|",
                scenario.title
            )


    print("\n===== Scenario Summary =====")
    print("有效需求数量：", len(valid_requirements))
    print("生成场景数量：", len(all_scenarios))


    # =====================================================
    # 5. Test Case Generation
    # =====================================================

    print("\n===== Test Case Generation =====")

    all_test_cases = []

    # Requirement ID -> Requirement
    requirement_map = {
        requirement.requirement_id: requirement
        for requirement in valid_requirements
    }

    for index, scenario in enumerate(
        all_scenarios,
        start=1
    ):

        requirement = requirement_map.get(
            scenario.requirement_id
        )

        if requirement is None:
            print(
                f"❌ 找不到 Scenario "
                f"{scenario.scenario_id} "
                f"对应的 Requirement"
            )
            continue

        test_case = TestCaseGenerator.generate(
            requirement=requirement,
            scenario=scenario,
            case_number=index
        )

        all_test_cases.append(test_case)

        print(
            test_case.test_case_id,
            "|",
            test_case.requirement_id,
            "|",
            test_case.test_type,
            "|",
            test_case.scenario
        )


    print("\n===== Test Case Summary =====")
    print("Scenario 数量：", len(all_scenarios))
    print("生成 Test Case 数量：", len(all_test_cases))


    # =====================================================
    # 6. Coverage Analysis
    # =====================================================

    print("\n===== Coverage Analysis =====")

    coverage_report = CoverageAnalyzer.calculate(
        requirements=valid_requirements,
        test_cases=all_test_cases
    )

    print(
        "总需求数量：",
        coverage_report["total_requirements"]
    )

    print(
        "已覆盖需求：",
        coverage_report["covered_requirements"]
    )

    print(
        "未覆盖需求：",
        coverage_report["uncovered_requirements"]
    )

    print(
        "需求覆盖率：",
        coverage_report["coverage_rate"],
        "%"
    )

    print(
        "未覆盖需求ID：",
        coverage_report["uncovered_requirement_ids"]
    )


    # =====================================================
    # 7. Traceability Matrix
    # =====================================================

    print("\n===== Traceability Matrix =====")

    traceability_matrix = TraceabilityBuilder.build(
        requirements=valid_requirements,
        test_cases=all_test_cases
    )

    for requirement_id, test_case_ids in (
        traceability_matrix.items()
    ):

        print(
            requirement_id,
            "->",
            test_case_ids
        )


    # =====================================================
    # 8. Test Case Quality Analysis
    # =====================================================

    print("\n===== Test Case Quality Analysis =====")

    quality_reports = []

    for test_case in all_test_cases:

        report = TestCaseQualityAnalyzer.analyze(
            test_case
        )

        quality_reports.append(report)

        if report["passed"]:
            status = "✅ PASS"
        else:
            status = "❌ FAIL"

        print(
            report["test_case_id"],
            "|",
            report["requirement_id"],
            "|",
            status,
            "| Score:",
            report["score"]
        )

        for problem in report["problems"]:
            print("   -", problem)


    # =====================================================
    # 9. Quality Summary
    # =====================================================

    passed_count = sum(
        1
        for report in quality_reports
        if report["passed"]
    )

    failed_count = (
        len(quality_reports)
        - passed_count
    )

    if quality_reports:
        average_score = sum(
            report["score"]
            for report in quality_reports
        ) / len(quality_reports)
    else:
        average_score = 0


    print("\n===== Quality Summary =====")

    print(
        "Test Case 总数：",
        len(quality_reports)
    )

    print(
        "质量检查通过：",
        passed_count
    )

    print(
        "质量检查失败：",
        failed_count
    )

    print(
        "平均质量分数：",
        round(average_score, 2)
    )


    # =====================================================
    # 10. Excel Export
    # =====================================================

    print("\n===== Excel Export =====")

    output_path = (
        "data/output/"
        "RuleBased_UAT_Test_Cases_v1.xlsx"
    )

    exported_file = ExcelExporter.export(
        test_cases=all_test_cases,
        coverage_report=coverage_report,
        traceability_matrix=traceability_matrix,
        output_path=output_path
    )

    print(
        "✅ Excel 导出成功：",
        exported_file
    )


    # =====================================================
    # 11. Final Summary
    # =====================================================

    print("\n===== Final Summary =====")

    print(
        "原始需求数量：",
        len(requirements)
    )

    print(
        "有效需求数量：",
        len(valid_requirements)
    )

    print(
        "测试场景数量：",
        len(all_scenarios)
    )

    print(
        "UAT Test Case 数量：",
        len(all_test_cases)
    )

    print(
        "Requirement Coverage：",
        coverage_report["coverage_rate"],
        "%"
    )

    print(
        "质量检查通过：",
        passed_count
    )

    print(
        "质量检查失败：",
        failed_count
    )

    print(
        "平均质量分数：",
        round(average_score, 2)
    )

    print(
        "Excel 文件：",
        exported_file
    )


except DocumentParseError as e:
    print(
        "❌ 文档解析失败：",
        e
    )