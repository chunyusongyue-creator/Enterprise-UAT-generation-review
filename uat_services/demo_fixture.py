"""Original app.py demo fixture rows (synthetic, never real bank data)."""
from __future__ import annotations

def build_demo_rows(language: str = "zh"):
    """
    网页快速测试数据。

    仅用于验证 Streamlit 人工审核工作台：
    - 编辑
    - 审核状态
    - 删除
    - 新增人工案例
    - Coverage
    - Traceability
    - 版本保存
    - Confirmed Excel
    - 单条“重生成”交互

    不调用 CodeBuddy / Requirement Extraction Agent /
    Generator Agent / Reviewer Agent / LangGraph。
    """

    demo_rows = [
        {
            "_选择": False,
            "Test Case ID": "AI-TC-001",
            "Requirement ID": "REQ-001",
            "Scenario": "访客填写完整预约信息后提交预约",
            "Preconditions": "员工已登录\n访客信息可用",
            "Test Data": '{"访客姓名": "张三", "来访日期": "2026-09-20"}',
            "Test Steps": "填写访客姓名\n选择来访日期\n选择接待员工\n提交预约",
            "Expected Result": "预约提交成功，并生成预约记录。",
            "Test Type": "Positive",
            "Priority": "High",
            "审核状态": "待审核",
        },
        {
            "_选择": False,
            "Test Case ID": "AI-TC-002",
            "Requirement ID": "REQ-001",
            "Scenario": "缺少必填信息时提交预约",
            "Preconditions": "员工已登录",
            "Test Data": '{"访客姓名": "", "来访日期": "2026-09-20"}',
            "Test Steps": "将访客姓名留空\n填写其他必要信息\n提交预约",
            "Expected Result": "系统不接受信息不完整的预约提交。",
            "Test Type": "Negative",
            "Priority": "High",
            "审核状态": "待审核",
        },
        {
            "_选择": False,
            "Test Case ID": "AI-TC-003",
            "Requirement ID": "REQ-002",
            "Scenario": "员工查看本人发起的预约记录",
            "Preconditions": "当前员工已发起至少一条预约",
            "Test Data": '{"员工": "员工A"}',
            "Test Steps": "进入预约记录查询\n查看本人预约记录",
            "Expected Result": "显示当前员工本人发起的预约记录。",
            "Test Type": "Positive",
            "Priority": "Medium",
            "审核状态": "待审核",
        },
        {
            "_选择": False,
            "Test Case ID": "AI-TC-004",
            "Requirement ID": "REQ-002",
            "Scenario": "员工尝试查看其他员工的预约记录",
            "Preconditions": "员工A和员工B均存在预约记录",
            "Test Data": '{"当前员工": "员工A", "其他员工": "员工B"}',
            "Test Steps": "员工A进入预约记录查询\n尝试查看员工B的预约记录",
            "Expected Result": "员工A不能查看员工B发起的预约记录。",
            "Test Type": "Negative",
            "Priority": "High",
            "审核状态": "待审核",
        },
        {
            "_选择": False,
            "Test Case ID": "AI-TC-005",
            "Requirement ID": "REQ-003",
            "Scenario": "前台查看当天预约记录",
            "Preconditions": "当天存在有效访客预约",
            "Test Data": '{"日期": "当天"}',
            "Test Steps": "前台人员进入当天预约列表\n查看预约记录",
            "Expected Result": "系统显示当天预约记录。",
            "Test Type": "Positive",
            "Priority": "High",
            "审核状态": "待审核",
        },
        {
            "_选择": False,
            "Test Case ID": "AI-TC-006",
            "Requirement ID": "REQ-003",
            "Scenario": "访客到达后完成入场登记",
            "Preconditions": "访客当天存在有效预约",
            "Test Data": '{"访客": "张三"}',
            "Test Steps": "前台查找预约\n核验访客\n完成入场登记",
            "Expected Result": "核验通过后完成入场登记。",
            "Test Type": "Positive",
            "Priority": "High",
            "审核状态": "待审核",
        },
    ]
    if str(language or "zh").lower().startswith("en"):
        english_cases = [
            ("Visitor submits a booking with complete information", "Staff member is logged in; visitor details are available", '{"Visitor": "Alex", "Visit date": "2026-09-20"}', "Enter visitor name; choose visit date and host; submit booking", "The booking is accepted and a booking record is created."),
            ("Visitor submits a booking without a required field", "Staff member is logged in", '{"Visitor": "", "Visit date": "2026-09-20"}', "Leave visitor name blank; complete other required fields; submit booking", "The system rejects the incomplete booking."),
            ("Employee views their own booking records", "The employee has created at least one booking", '{"Employee": "Employee A"}', "Open booking records; view personal booking history", "Only bookings created by the current employee are displayed."),
            ("Employee attempts to view another employee's booking records", "Employees A and B both have bookings", '{"Current employee": "Employee A", "Other employee": "Employee B"}', "Sign in as Employee A; attempt to view Employee B's bookings", "Employee A cannot view booking records created by Employee B."),
            ("Receptionist views today's bookings", "Valid visitor bookings exist for today", '{"Date": "Today"}', "Open today's booking list; review the records", "The system displays today's bookings."),
            ("Visitor completes check-in upon arrival", "The visitor has a valid booking for today", '{"Visitor": "Alex"}', "Locate the booking; verify the visitor; complete check-in", "Visitor check-in completes after successful verification."),
        ]
        for row, (scenario, preconditions, test_data, steps, expected) in zip(demo_rows, english_cases):
            row.update({"Scenario": scenario, "Preconditions": preconditions, "Test Data": test_data, "Test Steps": steps, "Expected Result": expected})
    return demo_rows

__all__ = ["build_demo_rows"]
