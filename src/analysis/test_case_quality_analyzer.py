class TestCaseQualityAnalyzer:
    """
    对生成的 UAT Test Case 做基础质量检查。

    当前检查：
    1. 必要字段是否为空
    2. 测试步骤是否过少
    3. 是否包含过于模糊、不可执行的占位描述
    """

    VAGUE_WORDS = [
        "有效业务数据",
        "无效或不满足业务规则的数据",
        "边界条件数据",
        "相关的功能",
        "执行正常业务操作",
        "执行业务操作",
        "正确处理",
        "满足该业务需求的正常前置条件"
    ]

    @staticmethod
    def analyze(test_case):

        problems = []

        # 1. 检查 Requirement ID
        if not test_case.requirement_id:
            problems.append("缺少 Requirement ID")

        # 2. 检查 Scenario
        if not test_case.scenario:
            problems.append("缺少测试场景")

        # 3. 检查 Preconditions
        if not test_case.preconditions:
            problems.append("缺少前置条件")

        # 4. 检查 Test Data
        if not test_case.test_data:
            problems.append("缺少测试数据")

        # 5. 检查 Test Steps
        if not test_case.test_steps:
            problems.append("缺少测试步骤")

        elif len(test_case.test_steps) < 2:
            problems.append("测试步骤过少")

        # 6. 检查 Expected Result
        if not test_case.expected_result:
            problems.append("缺少预期结果")

        # 将案例内容合并成字符串
        content = " ".join(
            [
                str(test_case.preconditions),
                str(test_case.test_data),
                str(test_case.test_steps),
                str(test_case.expected_result)
            ]
        )

        # 7. 检查模糊描述
        vague_found = []

        for word in TestCaseQualityAnalyzer.VAGUE_WORDS:
            if word in content:
                vague_found.append(word)

        if vague_found:
            problems.append(
                "包含模糊或不可执行描述："
                + "、".join(vague_found)
            )

        # 8. 计算简单质量分数
        score = 100

        score -= len(problems) * 20

        if score < 0:
            score = 0

        return {
            "test_case_id": test_case.test_case_id,
            "requirement_id": test_case.requirement_id,
            "score": score,
            "passed": len(problems) == 0,
            "problems": problems
        }