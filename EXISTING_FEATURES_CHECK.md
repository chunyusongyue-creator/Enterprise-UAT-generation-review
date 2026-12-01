# EXISTING_FEATURES_CHECK.md

一次性核验（Prompt 第 0 / B 节）。**未重做已通过的能力**，只记录事实与一处真实缺陷修复。

## 结论：`VERIFIED_EXISTING`（1 项 `GAP_FOUND` 已最小修复）

| # | 已有能力 | 定位（函数 / 文件） | 验证方式 | 结果 |
|---|---|---|---|---|
| 1 | Case→Requirement 与 Case→AC **同一次**模型调用完成 | `src/generation/ai_test_case_generator.py` 的 `OUTPUT_SCHEMA`（`ac_ref`/`ac_reason`）+ `planner.render_generator_context` 指令 | `check_uat_ac_attribution.py::test_13` 断言 schema 含两字段且非 required | **VERIFIED**（无第二次 AC 匹配调用） |
| 2 | AC 关联以语义为准，不设字面相似度阈值 | 生成时由模型给出 `ac_ref`；`semantic_judge.py` 为可选复核（默认不跑） | `check_uat_ac_attribution.py::test_18`（`UAT_SEMANTIC_JUDGE` 默认 `0`）、`test_23` | **VERIFIED** |
| 3 | BANK_V1 只作参考，模拟库数值不同不判 FAIL | `knowledge.compare_mock_facts`（REQUIREMENT_WINS）；`validation.validate_cases` 只用本 Run 原文阈值 | `test_gap_and_issues.py::BusinessAuthorityTests::test_E1` | **VERIFIED** |
| 4 | 需求明确的硬规则被违反 → FAIL | `validation._score_quote` + `BELOW_EXPLICIT_MIN_MARKED_SUCCESS` | `test_E2` | **VERIFIED** |
| 5 | Negative Case（越界输入预期拒绝）不误判 | `validation._has_positive_outcome(expected)` 守门 | `test_E3` | **VERIFIED** |
| 6 | 原始 Case 完整预览含 Requirement/AC 与**完整原话** | `app._uat_bank_enrich_cases_with_ac`（新增 4 列：关联需求原文 / 对应 AC / AC 原文 / AC 理由） | `check_uat_ac_attribution.py::test_17d/17g/17n` | **VERIFIED**（长文本换行、不截断） |
| 7 | 人工工作台保留 AC 全文、**原因**、人工判断、**自由备注** | `app._uat_bank_case_ac_review_in_form`（卡片：确认/否决/暂不判断 + 备注） | `test_17c/17k/17m`、`check_bank_human_ac_ui.py`（22 项） | **VERIFIED** |
| 8 | 原始 Final 与人工审核版本严格隔离 | 人工决定只写 `bank_v1/human_evidence_review.json`；Excel 从不写 | `check_bank_human_ac_ui.py::test_09`、`test_gap_and_issues.py::test_29` | **VERIFIED** |
| 9 | 保存操作不触发大模型 | 卡片按钮走 `on_click` 回调，仅本地写盘 | `test_17k`（fragment 内 `st.rerun` 调用数 = 0） | **VERIFIED** |
| 10 | 共享 ReAct 能力可复用 | `bank_uat/react.py::BoundedBankReAct` + 新增 `investigate_issue()`（同一工具白名单，不另起循环） | `test_gap_and_issues.py::test_24/25/26/28` | **VERIFIED** |

## 本次真正修复的缺陷（仅此一处）

**`GAP_FOUND` → 已修**：AC 归属显示与卡片不一致。

- 现象：表头「对应：原文第1条、原文第5条」，卡片却显示「第5条、第3条」。
- 根因：卡片读的是关键词候选 `final_evidence_audit.json`，表头读的是语义归属 `ac_ref.json`。
- 原文件事实：`UAT_Final.xlsx` 的 Expected Result 明确写 `(AC1)` 与 `(AC5)`，与表头一致；关键词候选漏第1条、误选第3条。
- 修复：卡片改读 `_uat_bank_attribution_items()`（归属 → 需求原文），两处同源；关键词候选函数删除。
- 回归：`test_17n` 断言归属为 1、5 时不得出现第 3 条。

## 与 Prompt「app.py 只加不减」的差异说明（业务已确认）

以下区块由**业务方明确要求删除**，因此与 Prompt 的「保留原有区块」描述不同：

| 区块 | 当前状态 | 原因 |
|---|---|---|
| 「此案例对应的业务需求与验收条件」内嵌区块 | 已合并进案例编辑区卡片 | 与卡片重复 |
| 主结果页「业务需求与验收条件 · 自动关联」面板 | 已删除 | 与预览表/工作台重复 |
| 「🏦 BANK_V1 · 银行专项检查」整块（指标 + 日志 + AC 明细表 + 人工记录 + 审计下载 + Planner） | **已删除渲染** | AC/人工内容与工作台重复；BANK_V1 只辅助生成，且模拟银行与本次需求不是同一家银行，不应在此判 PASS/FAIL |
| 历史预览里的「银行证据审计」入口 | **已删除渲染** | 同上 |

**保留**（用户明确要求）：案例编辑区底部的人工审核卡片
——`✓ 确认关联 / ✕ 否决关联 / ○ 暂不判断` + 备注，仍在 `render_persistent_uat_table` 的表单内。

`_uat_bank_show_evidence_audit`、`_uat_bank_evidence_active_fragment` 等函数定义保留（不再渲染），
审计 sidecar（`final_evidence_audit.json`）仍照常生成，供离线分析与测试使用，不影响页面。

## 本次新增（不属于“已有能力”，需独立测试）

| 模块 | 文件 | 测试 |
|---|---|---|
| Requirement Gap Analyzer | `bank_uat/gap_analyzer.py` | `test_gap_and_issues.py::GapAnalyzerTests`（8 项） |
| 澄清问答存储（原文保存/冲突/超时） | `bank_uat/clarifications.py` | `ClarificationTests`（6 项） |
| Global Issue Controller | `bank_uat/issue_controller.py` | `IssueControllerTests`（11 项） |
| 共享 ReAct 入口 | `bank_uat/react.py::investigate_issue` | `test_24/25/26` |
| 澄清 UI（可选、只增） | `app.py::_uat_render_clarification_panel` | 由 `check_bank_business_ui.py` 保障 app 可编译/可渲染 |

## 测试汇总（离线，无真实模型调用）

```
bank_v1_tests            72 tests  OK   （含新增 28 项）
check_uat_ac_attribution 43 tests  OK
check_bank_human_ac_ui   22 tests  OK
check_bank_business_ui   15 tests  OK
check_bank_v1_connected  14 tests  OK
check_bank_v1_only        8 tests  OK
check_bank_evaluation_connected 6 tests OK
check_three_model_react  12 tests  OK
```

## 回滚方式

新增文件可整文件删除，不影响既有流程：

```
bank_uat/gap_analyzer.py
bank_uat/clarifications.py
bank_uat/issue_controller.py
bank_v1_tests/test_gap_and_issues.py
```

`bank_uat/react.py` 仅追加 `investigate_issue()`；`ai_main.py` 仅新增 2.5 节缺口分析块（try/except 包裹，失败不阻断）；`app.py` 仅新增 `_uat_render_clarification_panel` 及其一行调用。

## Token 用量

**无法从当前工具可靠测量**。本次未调用任何真实付费模型 API，仅运行离线测试。
