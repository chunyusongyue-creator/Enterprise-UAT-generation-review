from __future__ import annotations

import hashlib
import io
import json
import re
import tempfile
import time
from decimal import Decimal, ROUND_HALF_UP
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import streamlit as st

from src.evaluation.uat_scoring import UATScoringService
from src.document.document_parser import DocumentParser
from src.requirements.requirement_extractor import RequirementExtractor
from bank_uat.evaluation_benchmark import (
    requirement_fingerprint as _bank_fingerprint,
    blank_gold_template as _bank_blank_template,
    evaluate_bank_risks as _bank_evaluate,
    write_bank_benchmark as _bank_write,
    read_gold as _bank_read_gold,
    unavailable as _bank_na,
)
from src.utils.experiment_logging import (
    now as _exp_now, log_offsets as _exp_log_offsets,
    save_evaluation_metrics as _exp_save_evaluation_metrics,
    save_json as _exp_save_json, digest_file as _exp_digest_file,
    read_json as _exp_read_json,
)


# ============================================================
# Page Config
# ============================================================

st.set_page_config(
    page_title=("UAT Case Evaluation" if st.session_state.get("ui_language", "中文") == "English" else "UAT 测试案例质量评分"),
    page_icon="📊",
    layout="wide",
)


# Display-only bilingual controls. No model prompts, schemas or exports are translated.
_UI_EN = {
    "AI 辅助 UAT 测试案例生成平台":"AI-Assisted UAT Test Case Generation Platform",
    "上传业务需求文档":"Upload Business Requirements Document",
    "⚡ 网页快速测试":"⚡ Quick UI Test",
    "进入网页快速测试模式":"Enter Quick UI Test Mode",
    "退出网页快速测试模式":"Exit Quick UI Test Mode",
    "开始分析并生成 UAT":"Analyze and Generate UAT",
    "继续上次失败 Run（跳过已成功 Batch）":"Resume Previous Run (Skip Successful Batches)",
    "处理进度":"Processing Progress",
    "本次运行 Excel 结果":"Excel Output from This Run",
    "UAT 人工审核工作台":"Manual UAT Review Workspace",
    "最近一次任务完成摘要":"Latest Run Summary",
    "查看运行详情与完整阶段信息":"Run Details and Full Stage Information",
    "查看最近一次任务详细日志":"View Detailed Logs of Last Run",
    "全部 Requirement":"All Requirements", "当前测试集已覆盖":"Covered in Current Dataset",
    "当前测试集 Coverage":"Current Dataset Coverage", "已确认 Coverage":"Confirmed Coverage",
    "当前案例":"Current Cases", "已确认":"Confirmed", "待审核":"Pending Review",
    "需修改":"Needs Revision", "已执行 Repair":"Repairs Executed",
    "最终待处理 Issue":"Remaining Issues", "最终 Reviewer Issue":"Final Reviewer Issues",
    "可自动 Rewrite":"Auto-rewritable", "可自动 Delete":"Auto-deletable",
    "本次实际耗时":"Actual Run Time", "运行中最终预计总耗时范围":"Estimated Total Duration Range",
    "已进行时间":"Elapsed Time", "动态预计总耗时":"Dynamic Estimated Duration",
    "Reviewer 检查次数":"Reviewer Attempts", "自动删除":"Automatically Deleted",
    "＋ 新增人工案例":"＋ Add Manual Case", "删除选中案例":"Delete Selected Cases",
    "AI 重新生成选中案例":"Regenerate Selected Case with AI", "保存当前审核版本":"Save Current Review Version",
    "保存 Confirmed Excel 到本次运行目录":"Save Confirmed Excel to Run Folder",
    "审核状态":"Review Status", "关联 Requirement *":"Related Requirement *",
    "测试场景 *":"Test Scenario *", "前置条件":"Preconditions", "测试数据":"Test Data",
    "测试步骤 *":"Test Steps *", "预期结果 *":"Expected Result *",
    "重新生成意见（可选）":"Regeneration Instructions (Optional)",
    "案例类型":"Case Type", "优先级":"Priority", "文件大小：":"File Size:",
    "上传 Base Requirement 文件":"Upload Base Requirement File",
    "上传已经生成好的 UAT Case":"Upload Generated UAT Cases",
    "可选：上传同一次 Run 的 Requirements_Enhanced.json":"Optional: Upload Requirements_Enhanced.json from Same Run",
    "可选：上传同一次 Run 的 generation_plan.json / Requirement Gap JSON":"Optional: Upload Generation Plan / Requirement Gap JSON",
    "可选：上传 AI Initial 的 evaluation_results.json":"Optional: Upload AI Initial Evaluation JSON",
    "可选：上传双方共用的 Requirements_Enhanced.json":"Optional: Upload Shared Enhanced Requirements",
    "可选：上传双方评分时使用的 Base Requirement":"Optional: Upload Shared Base Requirements",
    "可选：上传人工确认的 Matched Scenario Pair 文件":"Optional: Upload Manually Confirmed Scenario Pairs",
    "左侧数据集名称":"Left Dataset Name", "右侧数据集名称":"Right Dataset Name",
    "Initial 数据集名称":"Initial Dataset Name", "最新评分结果保存位置":"Latest Results Path",
    "每次评分归档目录":"Evaluation Archive Directory", "UAT Case 文件路径":"UAT Case File Path",
    "📂 读取项目 UAT 文件":"📂 Load Project UAT File",
    "查看全部 Case 分数":"View All Case Scores", "查看 Dimension 对比":"View Dimension Comparison",
    "查看 Score Distribution":"View Score Distribution",
    "上传": "Upload", "已选择文件：":"Selected file: ", "本次将自动执行":"This run will automatically perform",
    "需求": "Requirement", "案例": "Case", "人工审核":"Manual Review", "查看":"View",
    "已完成":"Completed", "失败":"Failed", "成功":"Succeeded", "预计":"Estimated",
    "可选":"Optional", "说明":"Details", "运行":"Run", "输出":"Output",
    "评分":"Score", "比较":"Compare", "对比":"Comparison",
}
_UI_ZH = {
    "📊 CodeBuddy AI — Requirement-Based UAT Evaluation":"📊 CodeBuddy AI — 基于需求的 UAT 质量评价",
    "📈 CodeBuddy AI — UAT Score Comparison":"📈 CodeBuddy AI — UAT 评分对比",
    "1. Load Generated UAT Cases":"1. 导入已生成 UAT 案例",
    "2. Upload Requirement Reference":"2. 上传需求参考材料",
    "2.1 Base Requirement":"2.1 原始需求",
    "2.2 Optional Enhanced Requirement":"2.2 可选：增强需求",
    "2.5 Requirement Gap Scope":"2.5 需求缺口范围",
    "3. Requirement Matching":"3. 需求匹配",
    "4. Run Requirement-Based Evaluation":"4. 执行基于需求的质量评分",
    "Evaluation Settings":"评分设置", "Evaluation Results":"评分结果",
    "Score Summary":"评分摘要", "Case Details":"案例详情",
    "1. Upload Two Evaluation Results":"1. 上传两份评分结果",
    "1.5 Optional AI Initial vs Final Ablation":"1.5 可选：AI 初版与终版对照实验",
    "2. Optional Requirement References":"2. 可选：需求参考材料",
    "2.5 Optional Matched Scenario Pair Inputs":"2.5 可选：场景匹配对照文件",
    "3. Compare Scores":"3. 对比分数",
    "Comparison Settings":"对比设置",
    "Primary Fair Quality Metric":"主要公平质量指标",
    "Raw Output Quality":"原始输出质量",
    "Requirement Coverage":"需求覆盖率",
    "Overall / Fair Scope Summary":"总体／公平范围摘要",
    "Requirement-Level Comparison":"需求级对比",
    "4. Export & Archive Comparison":"4. 导出与归档对比",
    "Matched Scenario Pair Comparison":"匹配场景对照",
    "Matched Pair Threshold Sensitivity":"匹配阈值敏感性",
    "AI Initial → Final → Human Ablation":"AI 初版 → 终版 → 人工对照",
    "🚀 Run CodeBuddy Evaluation":"🚀 开始 CodeBuddy 评分",
    "⬇️ 下载 Evaluation JSON":"⬇️ 下载评分 JSON",
    "⬇️ 下载 Evaluation CSV":"⬇️ 下载评分 CSV",
    "⬇️ 下载 Human vs AI 对比 Excel":"⬇️ 下载人工与 AI 对比 Excel",
    "Requirements":"需求数量", "Run ID":"运行编号", "Reference Mode":"参考模式",
    "Eligible Requirements":"可评分需求", "Partial Gap":"部分需求缺口",
    "Full Gap → N/A":"完整缺口 → 不评分", "UAT Cases":"UAT 案例数",
    "Matched":"已匹配", "Partial / Unmatched":"部分／未匹配",
    "Total Cases":"总案例数", "Requirement Matched":"需求已匹配",
    "Eligible for Scoring":"符合评分条件", "Successfully Scored":"评分成功",
    "Average Valid Score":"有效案例平均分", "Full Gap / N/A":"完整缺口／不适用",
    "Shared Requirements":"共同需求数", "Enhanced Requirements":"增强需求数",
    "Neither Covered":"双方均未覆盖", "Matched Pairs":"匹配案例对数",
    "Reference Requirements":"参考需求数", "Stage":"阶段",
    "Primary Fair Difference":"主要公平指标差异", "Raw Output Difference":"原始输出分差",
    "Case Source":"案例来源", "Evaluation Rules":"评分规则",
    "Evaluation Setting Sources":"评分配置来源", "Model":"模型",
    "Generator Prompt Version":"Generator 提示词版本",
    "Total AI Calls":"AI 调用总数", "Requirement Extraction":"需求提取",
    "Generator":"生成器", "Reviewer":"审核器", "Repair Batch LLM":"修复模型调用",
    "Initial UAT":"初始案例", "Final UAT":"最终案例", "Final Coverage":"最终覆盖率",
    "Python Quality":"Python 质量检查", "Initial Coverage":"初始覆盖率",
    "Test Case ID":"测试案例编号", "Requirement ID":"需求编号", "Scenario":"测试场景",
    "Preconditions":"前置条件", "Test Data":"测试数据", "Test Steps":"测试步骤",
    "Expected Result":"预期结果", "Test Type":"测试类型", "Priority":"优先级",
    "Input":"输入", "Output":"输出", "Score":"得分", "Coverage":"覆盖率",
    "Average":"平均值", "Comparison":"对比", "Download":"下载",
}

_UI_EN.update({'Demo 简洁显示 / Compact demo view': 'Compact Demo View', 'AI 辅助 UAT 测试案例生成平台': 'AI-Assisted UAT Test Case Generation Platform', '上传业务需求文档': 'Upload Business Requirements Document', '上传业务需求文档后，系统将自动完成：文档解析 → Python Requirement 初步提取 → AI Requirement Extraction Agent 自动进行语义增强 → Python Requirement 校验 → Generator Agent 批量生成 UAT → Python 确定性质量检查 → Reviewer Agent 整体语义审查 → Batch Selective Repair（5 条 Rewrite / 次；Delete=Python；Manual=记录）→ 必要时 Delta Review → Coverage、Traceability 与 Excel 输出。': 'The platform processes business requirements through document parsing, Python requirement extraction, AI requirement enhancement, requirement validation, batch UAT generation, Python quality checks, AI semantic review, selective repair and optional delta review. It then produces coverage, traceability and Excel outputs.', '⚡ 网页快速测试 / Quick UI Test (optional)': '⚡ Quick UI Test (Optional)', '⚡ 网页快速测试': '⚡ Quick UI Test', '只测试网页交互，不调用 CodeBuddy、Requirement Extraction Agent、Generator Agent、Reviewer Agent 或 LangGraph。适合快速检查编辑、审核状态、删除、新增、Coverage、Traceability 和导出功能。': 'This mode tests UI interactions without invoking CodeBuddy, agents or LangGraph. Use it to verify editing, review, coverage, traceability and exports.', '开始分析并生成 UAT': 'Analyze and Generate UAT', '继续上次失败 Run（跳过已成功 Batch）': 'Resume Failed Run (Skip Successful Batches)', '本次将自动调用 AI Requirement Enhancement，再生成 UAT。': 'AI Requirement Enhancement will run before UAT generation.', '处理进度': 'Processing Progress', '最近一次任务完成摘要': 'Latest Run Summary', 'UAT 人工审核工作台': 'Manual UAT Review Workspace', '这里是 Reviewer Agent + Selective Repair 后的 Final UAT。业务人员可以继续在线审核、修改、删除、补充人工案例，并将案例标记为“待审核 / 已确认 / 需修改”。': 'This is the final UAT output after semantic review and selective repair. Reviewers can edit, remove, or add cases and change their review statuses.', '#### 人工审核阶段实时 Coverage': '#### Live Coverage During Manual Review', '“当前测试集 Coverage”只表示 Requirement 当前已有 Test Case；“已确认 Coverage”只统计审核状态为“已确认”的 Test Case。两者含义不同。': 'Current coverage counts requirements with at least one case. Confirmed coverage counts only cases marked as confirmed.', '展示当前人工审核测试集中的 Positive / Negative / Boundary 分布；它用于观察测试场景结构，不等同于 Requirement Coverage。': 'Shows the distribution of positive, negative, and boundary cases; this is different from requirement coverage.', '#### 实时 Requirement ↔ Test Case Traceability': '#### Live Requirement ↔ Test Case Traceability', 'Current 表示当前测试集是否已有案例；Confirmed 表示是否已有至少 1 条案例通过人工确认。': 'Current means at least one case exists; Confirmed means at least one case has been approved.', '#### 确认后导出': '#### Export Confirmed Cases', '#### 当前选中案例完整内容': '#### Complete Selected Case', '这里用于查看和编辑完整文字。Case ID 与 Requirement ID 保持只读，避免破坏 Requirement ↔ Test Case Traceability。': 'View and edit the complete case. Case ID and Requirement ID are read-only to protect traceability.', '#### 新增人工 Test Case': '#### Add Manual Test Case', '当前无法取得完整 Requirement ID 基线，因此暂时不能计算人工审核阶段的 Coverage。': 'The full requirement baseline is unavailable, so manual review coverage cannot be calculated yet.', '当前测试集已为全部可执行 Requirement 配置至少 1 条 Test Case。': 'Every executable requirement has at least one test case.', '所有可执行 Requirement 均已有至少 1 条“已确认”案例，Executable Confirmed Coverage 为 100%。': 'Every executable requirement has at least one confirmed case. Executable confirmed coverage is 100%.', '快捷操作：勾选案例后可删除或 AI 单条重生成；勾选 1 条还会在下方展开完整内容编辑区。': 'Select cases to delete or regenerate with AI. Selecting one case also opens its full editor below.', '至少上传一种 Requirement Reference。Base Requirement 支持常见需求文件格式：JSON / DOCX / PDF / Markdown / TXT / Excel / CSV / TSV；Enhanced Requirement 为可选语义辅助。': 'Upload at least one requirement reference. Base requirements support JSON, Word, PDF, Markdown, TXT, Excel, CSV and TSV. Enhanced requirements are optional.', '上传 Base Requirement 文件': 'Upload Base Requirement File', '可选：上传同一次 Run 的 Requirements_Enhanced.json': 'Optional: Upload Requirements_Enhanced.json from the Same Run', 'Evaluation 只对有效 Requirement Evidence 评分。Full Gap 直接记为 N/A，不调用 CodeBuddy，也不计入平均分；Partial Gap 只保留已确认、可测试的 Requirement 内容。': 'Evaluation scores only valid requirement evidence. Full gaps are N/A and excluded without a CodeBuddy call; partial gaps use only confirmed, testable content.', '可选：上传同一次 Run 的 generation_plan.json / Requirement Gap JSON': 'Optional: Upload Generation Plan / Requirement Gap JSON from the Same Run', 'ℹ️ 项目说明 / About this page': 'ℹ️ About This Page', '上传已经生成好的 UAT Case，并至少提供一种 Requirement Reference。Requirements_Base.json 可直接用于评分；Requirements_Enhanced.json 为可选语义辅助。如果两者同时上传，Base 作为原始需求权威证据，Enhanced 仅作为结构化辅助；Evaluation 不会重新执行 AI Requirement Enhancement。Full Gap 记为 N/A，只对有效 Requirement Evidence 评分。': 'Upload generated UAT cases and at least one requirement reference. Base requirements are authoritative; enhanced requirements provide optional structured context. Evaluation does not rerun requirement enhancement. Full gaps are N/A.', 'UAT Case 来源': 'UAT Case Source', '上传文件': 'Upload File', '项目路径': 'Project Path', '最新评分结果保存位置': 'Latest Evaluation Results Path', '每次评分归档目录': 'Evaluation Archive Directory', '单次 CodeBuddy Timeout（秒）': 'CodeBuddy Timeout per Call (Seconds)', '单 Case 最终重试次数': 'Final Retries per Case', '上传已经生成好的 UAT Case': 'Upload Generated UAT Cases', 'UAT Case 文件路径': 'UAT Case File Path', '📂 读取项目 UAT 文件': '📂 Load Project UAT File', '请至少上传 Requirements_Base.json、原始 Requirement Word（.docx）或 Requirements_Enhanced.json 其中一种。': 'Upload at least one of Requirements_Base.json, an original requirements Word file (.docx), or Requirements_Enhanced.json.', '先加载 UAT Case，并至少上传通过 Python 校验的 Requirements_Base.json 或 Requirements_Enhanced.json 其中一种，系统才会进行 Requirement ID 匹配。': 'Load UAT cases and at least one Python-validated requirements JSON file before matching requirement IDs.', 'Scoring Authority：Requirements_Base.json = 原始需求权威证据；Requirements_Enhanced.json = 结构化语义辅助。冲突时以 Base 为准。': 'Scoring authority: Base requirements are authoritative, while enhanced requirements provide structured context. Base takes priority if they conflict.', '存在未完整匹配 Requirement 的 Case。这些 Case 默认不会进行 AI 评分，避免在缺少需求依据时产生误导性的 Requirement Coverage / Traceability 分数。': 'Some cases have unmatched requirements. They will not be AI-scored by default to prevent misleading coverage or traceability scores.', 'Scoring Authority：仅使用 Requirements_Base.json。未使用 Enhanced Requirement，不存在 Enhanced 生成信息优势。': 'Scoring authority: Base requirements only; no enhanced requirements were used.', 'Scoring Authority：当前仅使用 Requirements_Enhanced.json。如用于严格 Benchmark，建议同时上传 Base Requirement。': 'Scoring authority: Enhanced requirements only. For a strict benchmark, also upload base requirements.', '没有 Dimension Score。': 'No dimension scores are available.', '当前页面没有找到可重新评分的失败 Case。': 'No failed cases were found for rescoring.', '可选上传同一 AI Run 的 UAT_Initial 评分结果，用于比较 Generator 初始输出、Reviewer/Repair 后 Final 输出与 Human baseline。必须先用同一最终 Evaluation Rubric 对 UAT_Initial 进行独立评分。': 'Optionally upload evaluation results for the initial UAT from the same run. Compare generator output, post-review final output, and the human baseline. Score the initial UAT separately using the same rubric first.', '可选：上传 AI Initial 的 evaluation_results.json': 'Optional: Upload Initial AI Evaluation Results JSON', '可选：上传双方共用的 Requirements_Enhanced.json': 'Optional: Upload Shared Enhanced Requirements', '可选：上传双方评分时使用的 Base Requirement': 'Optional: Upload Shared Base Requirements', '可选上传双方原始 UAT 文件。页面会在同一 Requirement 内，使用 Scenario + Expected Result 做一对一文字相似度匹配，作为更严格的场景配对对比。该功能完全由 Python 完成，不调用 AI。': 'Optionally upload original UAT files from both sides. Python pairs scenarios within the same requirement using scenario and expected-result text similarity; no AI is called.', '可选：上传人工确认的 Matched Scenario Pair 文件': 'Optional: Upload Manually Confirmed Scenario Pairs', '上传两份已经完成的 Evaluation 评分结果即可进行对比。Base Requirement 与 Requirements_Enhanced.json 都是可选参考；Base 支持 JSON / Word / PDF / Markdown / TXT / Excel / CSV / TSV。该页面不会重新调用 CodeBuddy，只使用 Python 对现有评分做公平对比，并生成 Excel 报告。': 'Compare two completed evaluation result files. Base or enhanced requirements may optionally be provided as references. The comparison uses Python only, makes no CodeBuddy calls, and exports an Excel report.', '正式 Benchmark 建议把 Shared-Requirement Macro Average 作为 Primary Fair Quality Metric，同时保留 Overall、Coverage、Dimension 和 Score Distribution。': 'For formal benchmarks, use the shared-requirement macro average as the primary fair quality metric, alongside overall scores, coverage, dimensions and score distributions.', '请先上传两份 evaluation_results.json。Base Requirement 与 Requirements_Enhanced.json 均为可选。': 'Upload two evaluation_results.json files. Base and enhanced requirements are optional.', 'Primary Fair Quality = Shared-Requirement Macro Average。先在每个双方共有 Requirement 内求平均，再让 Requirement 等权，减少 Case 数量不同和 Full-Gap 单边缺失造成的': 'Primary fair quality is the shared-requirement macro average. Each shared requirement receives equal weight, reducing case-count imbalance and one-sided missing-data effects.', '⬇️ 下载 Human vs AI 对比 Excel': '⬇️ Download Human vs AI Comparison Excel', 'Base 与 Enhanced Requirement 均未上传：当前 Comparison 使用 evaluation_results 中已出现的 Requirement ID 进行结果对比。完整 Requirement Coverage 分母无法恢复，因此': 'Neither base nor enhanced requirements were uploaded. The comparison uses requirement IDs in the evaluation results; full coverage denominators cannot be recovered.', '两边评分维度名称不一致。很可能一边是旧版 Requirement Coverage，另一边是新版 Requirement Alignment and Scenario Coverage。请用同一版 evaluation_rules.json 对 AI 和 Hu': 'Dimension names differ across the two results. Re-evaluate AI and human cases with the same evaluation_rules.json version.', '至少一侧评分结果没有 evaluation_rubric_version（旧版结果常见）。页面仍可用于查看，但正式论文建议用本次新版评分器把 AI 与 Human 都重跑一次。': 'At least one result is missing evaluation_rubric_version. For formal research, rescore both AI and human cases using the same current evaluator.', '固定展示 0.20 / 0.30 / 0.40。若不同阈值下结论方向一致，说明 Matched Pair 结果不是由单一阈值偶然造成。': 'Compare fixed thresholds 0.20, 0.30 and 0.40 to check sensitivity of matched-pair results.', '用于区分 Generator 初始输出质量与 Reviewer / Selective Repair 带来的提升。Three-way Shared Macro 使用三套数据共同覆盖的 Requirement，保证范围一致。': 'Separates initial generator quality from reviewer and repair effects. Three-way shared macro uses requirements covered by all three datasets.', '查看全部 Case 分数': 'View All Case Scores', '查看 Dimension 对比': 'View Dimension Comparison', '查看 Score Distribution': 'View Score Distribution', '本次 Comparison 已自动归档。': 'This comparison has been archived automatically.', 'Initial 数据集名称': 'Initial Dataset Name', '当前主 Matched Scenario Pair 使用人工确认的一对一 Pair，适合作为论文中的严格场景控制结果。自动文字匹配仅作为 Sensitivity Check。': 'The primary matched-scenario analysis uses manually confirmed one-to-one pairs. Automatic text matching is a sensitivity check only.', '当前 Matched Scenario Pair 使用同一 Requirement 内的确定性文字相似度做一对一配对。它是辅助控制指标，正式论文建议再上传人工确认 Pair。': 'Matched scenarios are paired deterministically by text similarity within each requirement. For formal research, add manually confirmed pairs.', '当前没有得到可用的 Matched Scenario Pair。请检查 Raw UAT、相似度阈值或人工 Pair 文件。': 'No valid matched scenario pairs were found. Check raw UAT files, the similarity threshold, or the manual pair file.'})


# Bilingual display labels only. Business data and exports remain unchanged.
_UI_ZH.update({'Requirement': '需求数量', 'Initial UAT': '初始测试案例', 'Final UAT': '最终测试案例', 'Final Coverage': '最终覆盖率', 'Python Quality': 'Python 质量检查', 'Reviewer': 'AI 语义审核', 'Test Case ID': '测试案例编号', 'Requirement ID': '需求编号', 'Scenario': '测试场景', 'Type': '测试类型', 'Priority': '优先级', 'Positive': '正向测试', 'Negative': '负向测试', 'Boundary': '边界测试', 'High': '高', 'Medium': '中', 'Low': '低', 'PASS': '通过', 'FAIL': '未通过', 'Repair Rounds': '修复轮数', 'Remaining Issues': '待处理问题数', 'Final Reviewer Issues': '待处理审核问题', 'Current Dataset Coverage': '当前测试集覆盖率', 'AI Call Summary': 'AI 调用统计', 'Test Type Distribution': '测试类型分布', 'Run Details and Full Stage Information': '运行详情与完整阶段信息', 'View Detailed Logs of Last Run': '查看最近一次运行日志', 'Manual UAT Review Workspace': 'UAT 人工审核工作台', 'Latest Run Summary': '最近一次任务摘要', 'Review Status': '审核状态', 'Select': '选择', 'Confirmed': '已确认', 'Pending Review': '待审核', 'Needs Revision': '需修改', 'Full Gap': '完整缺口', 'Coverage': '覆盖率', 'Initial Coverage': '初始覆盖率', 'Test Cases': '测试案例', 'Total Cases': '案例总数', 'Completed': '已完成', 'Upload': '上传', 'Download': '下载', 'Run': '运行', 'Model': '模型', 'Generator': '生成器', 'Stage': '阶段', 'Score': '评分', 'Case Source': '案例来源', 'Evaluation Settings': '评价设置', 'Comparison Settings': '对比设置', 'Evaluation Results': '评价结果', 'Requirements': '需求数量', 'Input': '输入', 'Output': '输出', 'Dataset': '数据集', 'AI': 'AI'})
_UI_EN.update({'上方列表用于快速浏览、选择案例和修改审核状态。勾选 1 条案例后，下方会显示“当前选中案例完整内容”，Scenario、Preconditions、Test Data、Test Steps、Expected Result 都会完整显示并可编辑。审核区使用局部刷新，不会再把整页跳回上传区域。': 'Use the table to browse and select test cases or change review status. Select one case to open its complete editable details below. Editing refreshes only the review area.', '只测试网页交互，不调用 CodeBuddy、Requirement Extraction Agent、Generator Agent、Reviewer Agent 或 LangGraph。适合快速检查编辑、审核状态、删除、新增、Coverage、Traceability、版本保存和 Confirmed Excel。': 'Test the UI without calling CodeBuddy or the AI workflow. Check editing, review status, deletion, manual additions, coverage, traceability and exports.', 'Requirement ID 使用下拉选择，避免人工输入不存在的 Requirement。新增案例的 Case ID 由系统自动生成，审核状态默认为“待审核”。': 'Select a requirement ID from the dropdown. Case IDs are assigned automatically, and newly added cases start as Pending Review.', '目前没有“已确认”案例。请先在表格的审核状态中将需要正式导出的案例标记为“已确认”。': 'No cases are confirmed yet. Mark the relevant cases as Confirmed before exporting.', '✅ Pipeline 已执行结束。': '✅ Pipeline execution completed.', '❌ 最近一次 Pipeline 未正常结束；下面保留已经完成的阶段和部分结果。': '❌ The last pipeline run did not complete. Completed stages and partial results are retained below.', 'Selective Repair 当前每批最多 5 条 Rewrite Case；Delete 由 Python 直接处理，Manual Review / Requirement Gap 不调用大模型。': 'Selective Repair processes up to five rewrite cases per batch. Python handles deletion; manual reviews and requirement gaps do not invoke the model.', '#### 最终 Reviewer Issue 构成': '#### Final Reviewer Issue Breakdown', '#### Requirement Gap / 待业务确认': '#### Requirement Gaps / Pending Business Confirmation', '这些 Gap 不会被伪装成 Test Case。Full 表示当前整条 Requirement 暂时无法形成可判定 UAT；Partial 表示仍有可测试部分，但部分规则需要业务确认。': 'Gaps are not presented as valid test cases. Full means the requirement is not currently testable; Partial means part is testable while some rules require business clarification.', '这里展示 Reviewer 在本次运行中识别到的重复或相似案例；即使案例后来被 Selective Repair 删除，发现记录仍然保留。': 'Shows duplicate or similar cases found by the reviewer, including findings for cases later removed by selective repair.', '##### 已完成阶段': '##### Completed Stages', '当前为 Demo 模式：使用 3 条模拟 Requirement / 6 条模拟 Test Case，不会产生真实 AI 调用费用或等待时间。': 'Demo mode uses three sample requirements and six sample test cases. It makes no AI calls and incurs no model charges.', '当前 Generator：H0 - Original Baseline（原始 Prompt，未修改）。': 'Current generator: H0 — Original Baseline (unchanged prompt).', '本次将自动执行 AI Requirement 语义增强，无需上传 Enhanced 文件。': 'AI requirement enhancement will run automatically. No enhanced file is needed.', 'Initial = Generator Agent 首次生成结果；Final = Reviewer Agent + Selective Repair 后结果。': 'Initial is the first generator output; Final is the output after AI review and selective repair.', '当前选择了多条 Test Case。多选可用于批量删除；如需查看完整内容或 AI 单条重生成，请只勾选 1 条。': 'Multiple cases selected. Bulk deletion is supported; select only one case to view details or regenerate it.', '提示：在上方列表第一列勾选 1 条 Test Case，即可在这里查看完整内容并编辑。': 'Select one case in the first column to view and edit its complete details here.', '当前无法取得本次 Requirement ID，因此不能新增人工 Test Case。': 'Requirement IDs are unavailable; a manual case cannot be added.', '#### AI 重新生成指定案例': '#### Regenerate Selected Case with AI', '只重新生成这一条；Case ID 和 Requirement ID 保持不变，其他 Test Case 不修改。重新生成后审核状态自动回到“待审核”。': 'Only the selected case is regenerated. Case and requirement IDs remain unchanged; other cases are unaffected. Review status returns to Pending Review.', '✅ Graph 执行完成；自动质量检查与 Reviewer 均无待处理问题。': '✅ Graph completed; no unresolved issues from automated quality checks or AI review.', '本次运行结果目录：': 'Run output directory:', '当前 Generator：H1 - Execution Quality Optimized。仅优化 Generator Prompt；其他 Pipeline 逻辑保持不变。': 'Current generator: H1 — Execution Quality Optimized. Only the generator prompt differs.', '✅ UAT Pipeline 执行完成': '✅ UAT pipeline completed.', '❌ Pipeline 执行过程中出现错误，请查看上方实时日志。': '❌ Pipeline failed. Check the live logs above.', 'Scenario 不能为空。': 'Scenario cannot be empty.', 'Demo 模式不会调用真实 AI，只模拟“单条替换 + 状态重置”。': 'Demo mode does not call AI. It simulates replacing one case and resetting its status.', '无法确定本次运行目录。': 'The run output directory could not be determined.', '⚠️ Graph 已正常完成；自动可修复项已处理完，当前仅保留 Requirement Gap / Manual Review 等人工确认事项。': '⚠️ Graph completed. Automatic fixes are finished; only requirement gaps and manual review items remain.', '当前 Generator：H2 - Evidence-Constrained Execution Optimized。在 H1 执行质量优化基础上加强 Requirement Evidence 约束；其他 Pipeline 逻辑保持不变。': 'Current generator: H2 — Evidence-Constrained Execution. Requirement evidence constraints were strengthened; other pipeline logic is unchanged.', '当前 Generator：H3 - Observable Evidence & Scenario Restraint。在 H2 Evidence Guard 基础上增加 source-supported observation step，并减少无依据的 inverse / partial scenario variation；其他 Pipeline 逻辑保持不变。': 'Current generator: H3 — Observable Evidence & Scenario Restraint. Adds source-grounded observations and reduces unsupported scenario variants; other pipeline logic is unchanged.', '未经 Reviewer Agent 修改的原始生成结果': 'Initial output, before reviewer changes', 'Reviewer Agent + Selective Repair 后的最终结果': 'Final output after AI review and selective repair', '请先在表格第一列勾选需要删除的案例。': 'Select cases to delete in the first column.', '请先在表格第一列勾选 1 条需要重新生成的 Test Case。': 'Select one case to regenerate in the first column.', '无法确定本次运行的 review 保存目录。': 'The review output directory could not be determined.', 'Test Steps 不能为空。': 'Test steps cannot be empty.', '请填写测试场景。': 'Enter a test scenario.', '⚠️ Graph 已正常完成，但 Reviewer 仍存在可自动 Rewrite / Delete 的问题。当前结果可查看与导出，但建议继续处理这些自动可修复项。': '⚠️ Graph completed, but some automatically repairable issues remain. Results can be viewed or exported; resolve the outstanding issues when possible.', '一次只能重新生成 1 条 Test Case，请只保留一个勾选。': 'Only one test case can be regenerated at a time.', 'Expected Result 不能为空。': 'Expected result cannot be empty.', '请填写测试步骤。': 'Enter the test steps.', '⚠️ Graph 执行已正常完成；Reviewer Agent 最终质量门未通过。请查看下方待处理 Issue。': '⚠️ Graph completed, but the AI review quality gate failed. See the unresolved issues below.', '请填写预期结果。': 'Enter the expected result.', '当前表格没有 Case ID 列，无法生成 MANUAL-TC 编号。': 'The table has no Case ID column; a manual case ID cannot be assigned.', '#### Test Type Distribution': '#### Test Type Distribution', '#### AI Call Summary': '#### AI Call Summary', '#### Reviewer Duplicate / Similar Findings': '#### Reviewer Duplicate / Similar Findings', 'Initial Excel：': 'Initial Excel:', 'Final Excel：': 'Final Excel:', '#### Initial UAT': '#### Initial UAT', '#### Final UAT': '#### Final UAT', '自动识别 Full Gap：': 'Automatically identified full gaps:', '已执行 Repair': 'Repairs Executed', '最终待处理 Issue': 'Outstanding Issues', '查看运行详情与完整阶段信息': 'Run Details and Full Stage Information', '查看最近一次任务详细日志': 'View Detailed Logs of Last Run', '上方列表用于快速浏览、选择案例和修改审核状态。': 'Use the table above to browse and select test cases or edit their review statuses.', '当前测试集 Coverage': 'Current Dataset Coverage'})
_UI_EN.update({'🌐 Language / 语言': '🌐 Language / 语言', 'CodeBuddy Evaluation 完成（已启用本地恢复 + 自适应拆批 Retry）。': 'CodeBuddy evaluation completed (local recovery and adaptive batch retries enabled).', '⬇️ 下载 Evaluation JSON': '⬇️ Download Evaluation JSON', '⬇️ 下载 Evaluation CSV': '⬇️ Download Evaluation CSV', '失败 Case 重新评分完成；当前运行归档已同步更新。': 'Failed cases have been rescored and the run archive has been updated.', '至少上传一种 Requirement Reference。Base Requirement 支持常见需求文件格式：JSON / DOCX / PDF / Markdown / TXT / Excel / CSV / TSV；Enhanced Requirement 为可选，不上传时直接使用 Base Requirement 评分。如果两者同时上传，Base 始终作为原始需求权威证据。': 'Upload at least one requirement reference. Base requirements support JSON, DOCX, PDF, Markdown, TXT, Excel, CSV and TSV. Enhanced requirements are optional. When both are provided, Base remains the authoritative evidence.'})

_UI_ZH.update({'#### AI Call Summary': '#### AI 调用统计', '#### Test Type Distribution': '#### 测试类型分布', '#### Reviewer Duplicate / Similar Findings': '#### 审核发现的重复与相似案例', '#### Initial UAT': '#### 初始测试案例', '#### Final UAT': '#### 最终测试案例', 'Initial Excel：': '初始案例 Excel：', 'Final Excel：': '最终案例 Excel：', 'Manual / Requirement-level / Other': '人工审核／需求级／其他', '### Recommendations': '### 改进建议', '### Weaknesses': '### 存在的问题', '### Strengths': '### 优点', '### Dimension Scores': '### 各维度得分', 'Evaluation Initial Batch Size': '初始评分批次大小', 'Requirement': '需求数量', 'Initial UAT': '初始测试案例', 'Final UAT': '最终测试案例', 'Final Coverage': '最终覆盖率', 'Python Quality': 'Python 质量检查', 'Reviewer': 'AI 语义审核', 'Requirement Extraction': '需求提取', 'Repair Batch LLM': '批次修复模型', 'Type': '测试类型', 'Priority': '优先级', 'Test Case ID': '测试案例编号', 'Requirement ID': '需求编号', 'Scenario': '测试场景', 'Test Steps': '测试步骤', 'Expected Result': '预期结果', 'Preconditions': '前置条件', 'Test Data': '测试数据', 'DEMO': '演示模式', '已执行 Repair': '已执行修复', '最终待处理 Issue': '最终待处理问题', '全部 Requirement': '全部需求', '当前测试集 Coverage': '当前测试集覆盖率', '已确认 Coverage': '已确认覆盖率', '#### 人工审核阶段实时 Coverage': '#### 人工审核阶段实时覆盖率', '#### 实时 Requirement ↔ Test Case Traceability': '#### 实时需求与测试案例追溯关系', 'Positive': '正向测试', 'Negative': '负向测试', 'Boundary': '边界测试', 'High': '高', 'Medium': '中', 'Low': '低', 'PASS': '通过', 'FAIL': '失败', 'of current cases': '占当前案例', 'Run ID': '运行编号', 'Case Source': '案例来源'})
_UI_EN.update({'已执行 Repair': 'Repairs Executed', '最终待处理 Issue': 'Outstanding Issues', '全部 Requirement': 'Total Requirements', '当前测试集 Coverage': 'Current Dataset Coverage', '#### 人工审核阶段实时 Coverage': '#### Live Coverage During Manual Review'})

def ui_t(value):
    """Translate only complete UI labels; never substitute fragments in source data."""
    if not isinstance(value, str):
        return value
    language = st.session_state.get("ui_language", "中文")
    if language == "中文":
        return _UI_ZH.get(value, value)
    return _UI_EN.get(value, value)

def ui_log(value):
    """Presentation-only rendering of existing logs; preserve stored raw logs."""
    if not isinstance(value, str) or st.session_state.get("ui_language") != "English":
        return value
    replacements = {
       "网页快速测试模式":"Quick UI test mode", "未调用":"Not invoked",
       "已载入":"Loaded", "完整阶段信息":"Full stage information",
       "已完成":"Completed", "开始运行":"Run started", "运行失败":"Run failed",
       "需求数量":"Requirement count", "失败原因":"Failure reason",
       "已生成":"Generated", "测试案例":"test cases", "需求":"requirements",
       "警告":"Warning", "成功":"Success", "失败":"Failed",
    }
    for src, dst in replacements.items():
        value = value.replace(src, dst)
    return value


# Model identification and log localization are presentation-only.
# Never rewrite stored transcripts, evaluation data, or generated UAT cases.
def _ui_configured_model():
    """Read the explicit CodeBuddyClient model override if it exists."""
    import ast as _ast
    from pathlib import Path as _Path
    paths = [
        _Path(__file__).resolve().parent / 'src' / 'llm' / 'codebuddy_client.py',
        _Path(__file__).resolve().parent / 'codebuddy_client.py',
    ]
    for path in paths:
        if not path.is_file():
            continue
        try:
            tree = _ast.parse(path.read_text(encoding='utf-8'))
            for node in _ast.walk(tree):
                if (isinstance(node, (_ast.Assign, _ast.AnnAssign))
                    and isinstance(node.value, _ast.Constant)
                    and isinstance(node.value.value, str)):
                    targets = node.targets if isinstance(node, _ast.Assign) else [node.target]
                    if any(isinstance(target, _ast.Attribute) and target.attr == 'model'
                           and isinstance(target.value, _ast.Name) and target.value.id == 'self'
                           for target in targets):
                        return node.value.value
        except (OSError, SyntaxError, UnicodeError):
            continue
    return None


_LOG_PAIRS = [
    ('调用已启动', 'Call started'), ('调用超过', 'Call exceeded'),
    ('正在强制结束整个 CodeBuddy 进程树', 'Terminating the CodeBuddy process tree'),
    ('文档解析成功', 'Document parsed successfully'),
    ('Python 初步提取 Requirement 数量', 'Requirements initially extracted by Python'),
    ('正在进行语义增强', 'Performing semantic enhancement'),
    ('正在识别', 'Identifying'), ('需求语义增强', 'Requirement semantic enhancement'),
    ('开始需求提取', 'Beginning requirement extraction'),
    ('已完成业务需求文档解析', 'Business requirements parsed'),
    ('已完成 Requirement Coverage 分析', 'Requirement coverage analysis completed'),
    ('已生成 Requirement ↔ Test Case Traceability', 'Requirement-to-test-case traceability generated'),
    ('已完成', 'Completed'), ('已保存', 'Saved'), ('已载入', 'Loaded'),
    ('已读取', 'Loaded'), ('已生成', 'Generated'), ('已通过', 'Passed'),
    ('未通过', 'Failed'), ('运行失败', 'Run failed'), ('执行失败', 'Execution failed'),
    ('运行成功', 'Run succeeded'), ('执行成功', 'Execution succeeded'),
    ('调用失败', 'Call failed'), ('调用超时', 'Call timed out'),
    ('本次运行 ID', 'Run ID'), ('本次运行结果目录', 'Run output directory'),
    ('文档解析', 'Document parsing'), ('开始运行', 'Starting run'),
    ('语义增强', 'semantic enhancement'), ('初步提取', 'initial extraction'),
    ('数量', 'count'), ('实际耗时', 'actual duration'), ('预计耗时', 'estimated duration'),
    ('正在处理', 'Processing'), ('已完成阶段', 'Completed stages'),
    ('正在等待', 'Waiting'), ('重试', 'Retry'), ('拆批', 'Batch split'),
    ('人工审核', 'Manual review'), ('待处理', 'Pending'),
    ('错误', 'Error'), ('警告', 'Warning'), ('成功', 'Success'), ('失败', 'Failure'),
    ('测试案例', 'test cases'), ('案例', 'cases'), ('需求', 'requirements'),
    ('文件', 'file'), ('秒', 'seconds'), ('条', ''), ('轮', 'rounds'),
]


def _ui_render_log(value):
    """Translate display only; retain the original full log in its source variable."""
    if not isinstance(value, str):
        return value
    language = st.session_state.get('ui_language', '中文')
    lines = value.splitlines()
    displayed = []
    for raw in lines:
        line = raw
        if language == 'English':
            line = re.sub(r'\[DEMO\]\s*已载入\s*(\d+)\s*条\s*Requirement\s*/\s*(\d+)\s*条\s*Test Case。',
                          lambda m: f'[DEMO] Loaded {m.group(1)} requirements and {m.group(2)} test cases.', line)
            line = line.replace('网页快速测试模式：未调用 CodeBuddy / LangGraph。',
                                'Quick UI test mode: CodeBuddy / LangGraph not invoked.')
            for zh, en in _LOG_PAIRS:
                line = line.replace(zh, en)
            if re.search(r'[\u3400-\u9fff]', line):
                # Unknown free-text diagnostics cannot be translated reliably without
                # a model call. Never invent details or alter the original log.
                prefix = re.match(r'^\s*\[[^\]\n]{1,80}\]', line)
                stamp = prefix.group(0) + ' ' if prefix else ''
                line = stamp + '[Additional technical details recorded in the original log]'
        else:
            for zh, en in sorted(_LOG_PAIRS, key=lambda pair: len(pair[1]), reverse=True):
                if len(en) >= 6:
                    line = line.replace(en, zh)
            line = line.replace('Quick UI test mode: CodeBuddy / LangGraph not invoked.',
                                '网页快速测试模式：未调用 CodeBuddy / LangGraph。')
            line = re.sub(r'\[DEMO\] Loaded (\d+) requirements and (\d+) test cases\.',
                          lambda m: f'[DEMO] 已载入 {m.group(1)} 条需求 / {m.group(2)} 条测试案例。', line)
        displayed.append(line)
    return '\n'.join(displayed)

# Evaluation presentation translations. Scoring data remains the uploaded original.
_EVAL_CJK_RE = re.compile(r"[\u3400-\u9fff]")












# Shared Argos module: UI explanations only; all scoring and files remain raw.
from src.utils.offline_translator import ensure_language_pack, ui_display_only


def _eval_display_scoring_explanation(value):
    return ui_display_only(value, st.session_state.get("ui_language", "中文"))


def _eval_display_recommendation(value):
    return _eval_display_scoring_explanation(value)


# Display-only demo mode. Never writes evaluation results or calls the scorer.
# The normal evaluation pipeline remains exactly as it was.
def _render_inline_evaluation_demo() -> None:
    english = st.session_state.get("ui_language", "中文") == "English"

    def label(zh: str, en: str) -> str:
        return en if english else zh

    def make_case(case_id, requirement_id, dims, strengths, weaknesses, recommendations):
        score = sum(item[1] for item in dims)
        maximum = sum(item[2] for item in dims)
        return {
            "case_id": case_id,
            "requirement_ids": [requirement_id],
            "requirement_match": "matched",
            "total_score": score,
            "max_score": maximum,
            "percentage": round(score / maximum * 100, 2),
            "score_status": "SCORED",
            "dimensions": [
                {"name": name, "score": value, "max_score": top, "reason": reason}
                for name, value, top, reason in dims
            ],
            "strengths": strengths,
            "weaknesses": weaknesses,
            "recommendations": recommendations,
        }

    demo_current = [
        make_case("AI-TC-001", "REQ-001", [
            ("Requirement Alignment", 24, 30, "与转账成功场景匹配，但未进一步确认异步交易状态。"),
            ("Execution Clarity", 18, 20, "操作步骤明确，交易查询检查点可以更具体。"),
            ("Test Data Adequacy", 19, 25, "有有效账户和金额，但缺少到账前余额示例。"),
            ("Expected Result Verifiability", 21, 25, "验证了成功状态，但可补充可观察的流水信息。"),
        ], ["覆盖主要转账规则", "步骤清楚"], ["个别检查点不够具体"],
        ["在预期结果中补充交易流水的核对依据"]),
        make_case("AI-TC-002", "REQ-002", [
            ("Requirement Alignment", 27, 30, "与失败后冲正的验收要求直接对应。"),
            ("Execution Clarity", 18, 20, "步骤有清晰的操作顺序。"),
            ("Test Data Adequacy", 20, 25, "具备失败条件，但建议补充原始余额。"),
            ("Expected Result Verifiability", 23, 25, "检查余额恢复和冲正记录，较容易验证。"),
        ], ["覆盖关键异常场景"], ["测试数据仍可增强"], ["增加冲正前后余额示例"]),
    ]
    demo_history = {
        "2026-11-02 10:15 | AI | COMPLETED": demo_current,
        "2026-10-30 16:45 | Human | COMPLETED": [
            make_case("HUMAN-TC-001", "REQ-001", [
                ("Requirement Alignment", 25, 30, "符合需求，场景边界基本明确。"),
                ("Execution Clarity", 19, 20, "测试步骤可以直接复现。"),
                ("Test Data Adequacy", 21, 25, "关键输入已提供。"),
                ("Expected Result Verifiability", 22, 25, "可进行结果核对，但证据字段可再补充。"),
            ], ["执行步骤清楚"], ["少量数据细节缺失"], ["增加核对凭证"])
        ],
    }

    def show_case(result):
        total, maximum = result.get("total_score"), result.get("max_score")
        st.markdown(f"**{result['case_id']} — {total}/{maximum} ({result['percentage']:.1f}%)**")
        st.caption(f"Requirement: {', '.join(result.get('requirement_ids', []))}")
        for dimension in result.get("dimensions", []):
            st.markdown(f"**{dimension['name']} — {dimension['score']}/{dimension['max_score']}**")
            st.write(dimension.get("reason") or label("没有保存评分理由", "No scoring reason was saved"))
        for key, zh, en in (
            ("strengths", "已记录的优点", "Recorded strengths"),
            ("weaknesses", "已记录的不足", "Recorded weaknesses"),
            ("recommendations", "已记录的改进建议", "Recorded recommendations"),
        ):
            if result.get(key):
                st.markdown(f"**{label(zh, en)}**")
                for item in result[key]:
                    st.write("• " + str(item))

    st.title(label("🧪 UAT 评分界面 Demo 模式", "🧪 UAT Evaluation UI Demo"))
    st.info(label(
        "当前是模拟演示：不上传文件、不调用 CodeBuddy、不进行真实评分，也不会写入或覆盖历史归档。切回侧边栏的「正常评分」即可使用原来的全部功能。",
        "This is a UI-only demo. No CodeBuddy calls, file uploads, scoring or archive writes. Switch to Normal Evaluation in the sidebar to use the real workflow.",
    ))
    st.header(label("4. 评分结果（模拟）", "4. Evaluation Results (Mock)"))
    cols = st.columns(3)
    cols[0].metric(label("案例数", "Cases"), len(demo_current))
    cols[1].metric(label("评分成功", "Scored"), len(demo_current))
    cols[2].metric(label("有效平均分", "Average Score"),
                   f"{sum(x['percentage'] for x in demo_current) / len(demo_current):.1f}%")
    st.subheader(label("评分摘要", "Score Summary"))
    st.dataframe(pd.DataFrame([{
        "Case ID": item["case_id"], "Requirement ID": ", ".join(item["requirement_ids"]),
        "Total Score": item["total_score"], "Percentage": item["percentage"],
        "Status": item["score_status"],
    } for item in demo_current]), use_container_width=True, hide_index=True)

    st.subheader(label("每条 Case 的具体评分与理由", "Case Scores and Explanations"))
    with st.expander(label("📝 点击展开每条评分理由", "📝 Expand Case Score Reasons"), expanded=False):
        current_idx = st.selectbox(label("选择 Test Case", "Select Test Case"),
                                   options=range(len(demo_current)),
                                   format_func=lambda i: f"{demo_current[i]['case_id']} | {demo_current[i]['total_score']}/100",
                                   key="evaluation_inline_demo_case")
        show_case(demo_current[current_idx])

    st.divider()
    with st.expander(label("历史评分记录（模拟，点击展开）", "Saved Evaluation History (Mock, Expand)"),
                     expanded=False):
        history_name = st.selectbox(label("选择历史运行", "Select Run"),
                                    options=list(demo_history), key="evaluation_inline_demo_run")
        records = demo_history[history_name]
        st.caption("Run: " + history_name)
        st.dataframe(pd.DataFrame([{
            "Case ID": item["case_id"], "Total Score": item["total_score"],
            "Percentage": item["percentage"],
        } for item in records]), use_container_width=True, hide_index=True)
        with st.expander(label("📝 查看本次历史的逐条 Case 评分详情", "📝 Archived Case Scores and Reasons"),
                         expanded=False):
            history_idx = st.selectbox(label("选择历史 Case", "Select Archived Case"),
                                       options=range(len(records)),
                                       format_func=lambda i: f"{records[i]['case_id']} | {records[i]['total_score']}/100",
                                       key="evaluation_inline_demo_history_case")
            show_case(records[history_idx])
            with st.expander(label("查看模拟 JSON", "View Mock JSON"), expanded=False):
                st.json(records[history_idx], expanded=False)


st.sidebar.selectbox("🌐 Language / 语言", ["中文", "English"],
                     key="ui_language", help="Switch display language only / 仅切换界面文字")
_eval_mode_options = ("正常评分 / Normal Evaluation", "Demo 演示 / Demo")
_eval_ui_mode = st.sidebar.radio(
    "运行模式 / Mode", _eval_mode_options,
    index=0, key="evaluation_runtime_mode",
    help="正常评分保留原有流程；Demo 只演示页面，不调用模型也不保存真实数据。",
)
if _eval_ui_mode == _eval_mode_options[1]:
    _render_inline_evaluation_demo()
    st.stop()
ensure_language_pack()
st.sidebar.checkbox(ui_t("Demo 简洁显示 / Compact demo view"), value=True,
                    key="ui_compact_demo",
                    help="Show a cleaner interface; data, functions and logs remain unchanged.")
st.sidebar.caption("模型由评分设置中的下拉框决定 / Evaluation model is selected below")

if st.session_state.get("ui_compact_demo", True):
    st.markdown("""<style>
       div[data-testid="stCaptionContainer"] { display:none; }
       /* Keep controls, file upload, metrics, errors, code logs and downloads. */
       div[data-testid="stVerticalBlock"] { row-gap: .55rem; }
    </style>""", unsafe_allow_html=True)


st.title(ui_t("📊 CodeBuddy AI — Requirement-Based UAT Evaluation"))

with st.expander(ui_t("ℹ️ 项目说明 / About this page"), expanded=False):
    st.caption(
        ui_t("上传已经生成好的 UAT Case，并至少提供一种 Requirement Reference。"
    "Requirements_Base.json 可直接用于评分；Requirements_Enhanced.json 为可选语义辅助。"
    "如果两者同时上传，Base 作为原始需求权威证据，Enhanced 仅作为结构化辅助；"
    "Evaluation 不会重新执行 AI Requirement Enhancement。"
    "Full Gap 记为 N/A，只对有效 Requirement Evidence 评分。")
)


# ============================================================
# Constants
# ============================================================

CASE_LIST_KEYS = (
    "test_cases",
    "cases",
    "uat_cases",
    "results",
    "data",
)

DEFAULT_RULES_PATH = "src/evaluation/evaluation_rules.json"
DEFAULT_RESULT_PATH = "data/evaluation/evaluation_results.json"
DEFAULT_RUNS_DIR = "data/evaluation/runs"
DEFAULT_CASE_PATH = "data/output/uat_test_cases.json"


# ============================================================
# Generic helpers
# ============================================================

def normalize_records(
    data: Any,
) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [
            item
            for item in data
            if isinstance(item, dict)
        ]

    if isinstance(data, dict):
        for key in CASE_LIST_KEYS:
            value = data.get(key)

            if isinstance(value, list):
                return [
                    item
                    for item in value
                    if isinstance(item, dict)
                ]

        return [data]

    return []


def load_json_bytes(
    raw: bytes,
) -> list[dict[str, Any]]:
    data = json.loads(
        raw.decode("utf-8-sig")
    )

    return normalize_records(data)


def _normalize_header_name(
    value: Any,
) -> str:
    """Normalize Excel/CSV column names for schema detection."""
    if value is None:
        return ""

    text = str(value).strip().lower()
    if not text or text == "nan":
        return ""

    return re.sub(
        r"[\s_\-/:：()（）\[\]{}\.]+",
        "",
        text,
    )


CASE_COLUMN_ALIASES: dict[str, tuple[str, ...]] = {
    "test_case_id": (
        "test case id",
        "case id",
        "test_case_id",
        "case_id",
        "test case no",
        "test case number",
        "tc id",
        "tc_id",
        "案例编号",
        "用例编号",
        "测试用例编号",
    ),
    "requirement_id": (
        "requirement id",
        "requirement ids",
        "requirement_id",
        "requirement_ids",
        "req id",
        "req_id",
        "related requirement id",
        "related requirement",
        "关联需求",
        "需求编号",
        "需求id",
    ),
    "supporting_requirement_ids": (
        "supporting requirement ids",
        "supporting requirement id",
        "supporting_requirement_ids",
        "supporting_requirement_id",
        "evidence requirement ids",
        "related requirement ids",
        "辅助需求编号",
        "关联辅助需求编号",
        "支持需求编号",
    ),
    "source_requirement_id": (
        "source requirement id",
        "source req id",
        "source requirement no",
        "original requirement id",
        "original req id",
        "original requirement no",
        "source id",
        "原需求编号",
        "原始需求编号",
        "原编号",
        "来源需求编号",
    ),
    "title": (
        "title",
        "test case title",
        "test_case_title",
        "case title",
        "测试案例标题",
        "测试用例标题",
        "标题",
    ),
    "scenario": (
        "scenario",
        "test scenario",
        "test scenario description",
        "scenario description",
        "测试场景",
        "场景",
    ),
    "preconditions": (
        "preconditions",
        "precondition",
        "pre conditions",
        "前置条件",
        "前提条件",
    ),
    "test_data": (
        "test data",
        "test_data",
        "testdata",
        "测试数据",
    ),
    "test_steps": (
        "test steps",
        "test step",
        "steps",
        "step",
        "test_steps",
        "测试步骤",
        "操作步骤",
        "执行步骤",
    ),
    "expected_result": (
        "expected result",
        "expected results",
        "expected_result",
        "expected",
        "预期结果",
        "期望结果",
    ),
    "test_type": (
        "test type",
        "test_type",
        "case type",
        "案例类型",
        "用例类型",
        "测试类型",
    ),
    "priority": (
        "priority",
        "优先级",
    ),
}

_NORMALIZED_CASE_COLUMN_ALIASES = {
    field: {
        _normalize_header_name(alias)
        for alias in aliases
    }
    for field, aliases in CASE_COLUMN_ALIASES.items()
}


def _detect_case_columns(
    headers: list[Any],
) -> dict[str, Any]:
    """Return canonical-field -> actual-column mappings."""
    detected: dict[str, Any] = {}

    for header in headers:
        normalized = _normalize_header_name(
            header
        )

        if not normalized:
            continue

        for field, aliases in (
            _NORMALIZED_CASE_COLUMN_ALIASES.items()
        ):
            if (
                field not in detected
                and normalized in aliases
            ):
                detected[field] = header
                break

    return detected


def _case_header_score(
    headers: list[Any],
    *,
    sheet_name: str = "",
) -> tuple[int, dict[str, Any]]:
    """
    Score a potential header row.

    README / Summary sheets normally score 0, while real UAT sheets score high.
    """
    detected = _detect_case_columns(
        headers
    )

    weights = {
        "test_case_id": 5,
        "requirement_id": 3,
        "source_requirement_id": 3,
        "scenario": 5,
        "expected_result": 5,
        "test_steps": 4,
        "preconditions": 2,
        "test_data": 2,
        "title": 2,
        "test_type": 1,
        "priority": 1,
    }

    score = sum(
        weights.get(field, 0)
        for field in detected
    )

    semantic_count = sum(
        1
        for field in (
            "title",
            "scenario",
            "preconditions",
            "test_data",
            "test_steps",
            "expected_result",
        )
        if field in detected
    )

    has_case_anchor = any(
        field in detected
        for field in (
            "test_case_id",
            "title",
            "scenario",
        )
    )

    has_test_body = any(
        field in detected
        for field in (
            "test_steps",
            "expected_result",
            "preconditions",
            "test_data",
        )
    )

    # A real case table should contain meaningful test-case columns,
    # not just generic ID/Description metadata.
    if (
        semantic_count < 2
        or not has_case_anchor
        or not has_test_body
    ):
        return -1, detected

    normalized_sheet_name = (
        _normalize_header_name(
            sheet_name
        )
    )

    if any(
        token in normalized_sheet_name
        for token in (
            "uattestcase",
            "testcase",
            "humangroundtruth",
            "groundtruth",
            "uatcase",
        )
    ):
        score += 3

    if any(
        token in normalized_sheet_name
        for token in (
            "readme",
            "summary",
            "coverage",
            "traceability",
            "rtm",
        )
    ):
        score -= 5

    return score, detected


def _clean_cell_value(
    value: Any,
) -> Any:
    if value is None:
        return None

    try:
        if pd.isna(value):
            return None
    except (TypeError, ValueError):
        pass

    if isinstance(value, str):
        stripped = value.strip()
        return stripped if stripped else None

    return value


def _normalize_case_dataframe(
    df: pd.DataFrame,
    *,
    source_sheet: str = "",
) -> list[dict[str, Any]]:
    """
    Normalize different AI/Human UAT Excel schemas into one internal shape.

    Original business content is not rewritten. Only column aliases are mapped.
    """
    if df is None or df.empty:
        return []

    df = df.dropna(
        axis=0,
        how="all",
    ).dropna(
        axis=1,
        how="all",
    )

    if df.empty:
        return []

    columns = _detect_case_columns(
        list(df.columns)
    )

    rows: list[dict[str, Any]] = []

    for row_index, (_, raw_row) in enumerate(
        df.iterrows(),
        start=1,
    ):
        case: dict[str, Any] = {}

        for canonical_field in (
            "test_case_id",
            "requirement_id",
            "supporting_requirement_ids",
            "title",
            "scenario",
            "preconditions",
            "test_data",
            "test_steps",
            "expected_result",
            "test_type",
            "priority",
        ):
            source_column = columns.get(
                canonical_field
            )

            if source_column is None:
                continue

            value = _clean_cell_value(
                raw_row.get(
                    source_column
                )
            )

            if value is not None:
                case[canonical_field] = value

        source_requirement_column = (
            columns.get(
                "source_requirement_id"
            )
        )

        if source_requirement_column is not None:
            source_requirement_value = (
                _clean_cell_value(
                    raw_row.get(
                        source_requirement_column
                    )
                )
            )

            if source_requirement_value is not None:
                case[
                    "_evaluation_source_requirement_ids"
                ] = [
                    str(
                        source_requirement_value
                    ).strip()
                ]

        has_business_content = any(
            case.get(field) not in (
                None,
                "",
            )
            for field in (
                "test_case_id",
                "title",
                "scenario",
                "preconditions",
                "test_data",
                "test_steps",
                "expected_result",
            )
        )

        if not has_business_content:
            continue

        if not str(
            case.get(
                "test_case_id",
                "",
            )
        ).strip():
            case["test_case_id"] = (
                f"CASE-{row_index:03d}"
            )

        if source_sheet:
            case[
                "_evaluation_source_sheet"
            ] = source_sheet

        rows.append(case)

    return rows


def _read_best_excel_case_table(
    raw: bytes,
) -> tuple[
    pd.DataFrame,
    str,
    int,
]:
    """
    Search every worksheet and the first 30 rows for the most likely UAT table.

    This avoids assuming that Test Cases are always on Sheet1 or that row 1
    is always the header row.
    """
    buffer = io.BytesIO(raw)
    excel_file = pd.ExcelFile(
        buffer
    )

    best: tuple[
        int,
        int,
        str,
        int,
    ] | None = None

    for sheet_index, sheet_name in enumerate(
        excel_file.sheet_names
    ):
        preview = pd.read_excel(
            excel_file,
            sheet_name=sheet_name,
            header=None,
            dtype=object,
        )

        if preview.empty:
            continue

        max_header_rows = min(
            len(preview),
            30,
        )

        for header_row in range(
            max_header_rows
        ):
            header_values = list(
                preview.iloc[
                    header_row
                ].values
            )

            score, _ = (
                _case_header_score(
                    header_values,
                    sheet_name=sheet_name,
                )
            )

            if score < 0:
                continue

            data_rows = max(
                0,
                len(preview)
                - header_row
                - 1,
            )

            candidate = (
                score,
                data_rows,
                sheet_name,
                header_row,
            )

            if (
                best is None
                or candidate[:2]
                > best[:2]
            ):
                best = candidate

    if best is None:
        raise ValueError(
            "Excel 中未找到可识别的 UAT Test Case 表。"
            "系统已扫描全部工作表与前 30 行表头；"
            "请确认文件至少包含 Scenario/Steps/Expected Result 等常见测试字段。"
        )

    _, _, best_sheet, best_header_row = (
        best
    )

    df = pd.read_excel(
        excel_file,
        sheet_name=best_sheet,
        header=best_header_row,
        dtype=object,
    )

    return (
        df,
        best_sheet,
        best_header_row,
    )


def load_excel_bytes(
    raw: bytes,
) -> list[dict[str, Any]]:
    df, sheet_name, _ = (
        _read_best_excel_case_table(
            raw
        )
    )

    rows = _normalize_case_dataframe(
        df,
        source_sheet=sheet_name,
    )

    if not rows:
        raise ValueError(
            f"已识别工作表 {sheet_name!r}，但没有读取到有效 UAT Case。"
        )

    return rows


# Passive experiment provenance. A source run is only "verified" when the
# actual evaluated UAT file (or all canonical Case fields) matches that run's
# archived Initial/Final Excel. Requirement IDs alone are NOT proof.
_PROVENANCE_CASE_FIELDS = (
    "test_case_id", "requirement_id", "supporting_requirement_ids",
    "scenario", "preconditions", "test_data",
    "test_steps", "expected_result", "test_type", "priority",
)


def _provenance_case_signature(rows):
    if not isinstance(rows, list) or not rows:
        return None
    normalized = []
    for item in rows:
        if not isinstance(item, dict):
            return None
        fields = []
        for field in _PROVENANCE_CASE_FIELDS:
            value = item.get(field, "")
            if isinstance(value, (dict, list)):
                value = json.dumps(value, sort_keys=True, ensure_ascii=False)
            fields.append(str(value if value is not None else "").strip())
        if not fields[0] or not fields[1]:
            return None
        normalized.append(tuple(fields))
    ids = [row[0] for row in normalized]
    if len(set(ids)) != len(ids):
        return None
    return tuple(sorted(normalized))


def _resolve_generation_provenance(case_hash, cases, case_source, hinted_run_id=""):
    result = {
        "generation_run_id": str(hinted_run_id or "").strip() or None,
        "source_run_id_verified": False,
        "verification_method": "NOT_VERIFIED",
        "source_case_variant": None,
        "input_sha256": str(case_hash or "") or None,
        "status": "NOT_VERIFIED",
    }
    if str(case_source).upper() != "AI" or not case_hash:
        result["status"] = "NOT_APPLICABLE" if str(case_source).upper() != "AI" else "MISSING_CASE_FILE_HASH"
        return result

    runs_root = Path(__file__).resolve().parent / "data" / "output" / "runs"
    if not runs_root.is_dir():
        result["status"] = "GENERATION_ARCHIVE_UNAVAILABLE"
        return result
    signature = _provenance_case_signature(cases)
    # Identity claims are hints only; they cannot establish provenance.
    runs = [d for d in runs_root.iterdir() if d.is_dir()]
    matches = []
    for run in runs:
        config = run / "experiment_config.json"
        if not config.is_file():
            continue
        for variant in ("Initial", "Final"):
            candidate = run / f"UAT_{variant}.xlsx"
            if not candidate.is_file():
                continue
            verified_by = None
            if _exp_digest_file(candidate) == case_hash:
                verified_by = "EXACT_FILE_SHA256"
            elif signature is not None:
                # Supports JSON/CSV exports of the same full Case set; no fuzzy matching.
                try:
                    source_cases = load_excel_bytes(candidate.read_bytes())
                    if _provenance_case_signature(source_cases) == signature:
                        verified_by = "EXACT_CASE_CONTENT"
                except (ValueError, OSError, ImportError, KeyError):
                    pass
            if verified_by:
                matches.append((run.name, variant, verified_by))

    distinct_run_ids = {item[0] for item in matches}
    if len(distinct_run_ids) == 1:
        run_id = next(iter(distinct_run_ids))
        # A contradictory explicit hint cannot be silently overridden.
        if result["generation_run_id"] and result["generation_run_id"] != run_id:
            result["status"] = "RUN_ID_CONFLICT_WITH_CASES"
            return result
        variants = sorted({item[1] for item in matches})
        result.update({
            "generation_run_id": run_id,
            "source_run_id_verified": True,
            "verification_method": "EXACT_FILE_SHA256" if any(item[2] == "EXACT_FILE_SHA256" for item in matches) else "EXACT_CASE_CONTENT",
            "source_case_variant": "+".join(variants),
            "status": "VERIFIED",
        })
    elif len(distinct_run_ids) > 1:
        result["status"] = "AMBIGUOUS_MULTIPLE_GENERATION_RUNS"
    else:
        result["status"] = "SOURCE_CASES_NOT_FOUND_IN_GENERATION_ARCHIVE"
    return result


def load_csv_bytes(
    raw: bytes,
) -> list[dict[str, Any]]:
    try:
        text = raw.decode(
            "utf-8-sig"
        )
    except UnicodeDecodeError:
        text = raw.decode(
            "gb18030"
        )

    df = pd.read_csv(
        io.StringIO(text),
        dtype=object,
    )

    rows = _normalize_case_dataframe(
        df,
        source_sheet="CSV",
    )

    if not rows:
        raise ValueError(
            "CSV 中未找到可识别的 UAT Case 数据。"
        )

    return rows


def load_cases_from_path(
    file_path: str,
) -> list[dict[str, Any]]:
    path = Path(file_path)

    if not path.exists():
        raise FileNotFoundError(
            f"找不到 UAT Case 文件：{path}"
        )

    suffix = path.suffix.lower()

    if suffix == ".json":
        return load_json_bytes(
            path.read_bytes()
        )

    if suffix in (
        ".xlsx",
        ".xls",
    ):
        return load_excel_bytes(
            path.read_bytes()
        )

    if suffix == ".csv":
        return load_csv_bytes(
            path.read_bytes()
        )

    raise ValueError(
        "目前仅支持 JSON / XLSX / XLS / CSV。"
    )


# ============================================================
# Case field helpers
# ============================================================

def case_id_of(
    case: dict[str, Any],
    index: int,
) -> str:
    for key in (
        "case_id",
        "test_case_id",
        "testcase_id",
        "test_case_no",
        "test_case_number",
        "id",
        "Case ID",
        "Test Case ID",
        "TC_ID",
        "案例编号",
        "用例编号",
        "测试用例编号",
    ):
        value = case.get(key)

        if value not in (
            None,
            "",
        ):
            return str(value).strip()

    return f"CASE-{index}"


def case_title_of(
    case: dict[str, Any],
) -> str:
    for key in (
        "title",
        "test_case_title",
        "name",
        "Test Case Title",
        "Title",
        "测试用例标题",
        "测试案例标题",
        "scenario",
        "Scenario",
        "测试场景",
    ):
        value = case.get(key)

        if value not in (
            None,
            "",
        ):
            return str(value).strip()

    return ""


def _split_identifier_values(
    value: Any,
) -> list[str]:
    if value in (
        None,
        "",
        [],
    ):
        return []

    if isinstance(
        value,
        (list, tuple, set),
    ):
        raw_parts = [
            str(item)
            for item in value
            if item not in (
                None,
                "",
            )
        ]
    else:
        raw_parts = [
            str(value)
        ]

    result: list[str] = []
    seen: set[str] = set()

    for raw in raw_parts:
        # Preserve IDs such as REQ-001, T3.1, F31.
        direct_matches = re.findall(
            r"\b(?:REQ-\d+|[A-Z]{1,8}\d+(?:\.\d+)?)\b",
            raw,
            flags=re.IGNORECASE,
        )

        candidates = (
            direct_matches
            if direct_matches
            else re.split(
                r"[,;|/，；、\s]+",
                raw,
            )
        )

        for candidate in candidates:
            normalized = (
                str(candidate)
                .strip()
                .upper()
            )

            if (
                not normalized
                or normalized in seen
            ):
                continue

            seen.add(normalized)
            result.append(normalized)

    return result


def extract_case_requirement_ids(
    case: dict[str, Any],
) -> list[str]:
    """
    Read Requirement IDs already carried by the Case.

    This function intentionally accepts both internal IDs (REQ-001)
    and source IDs (T1 / T3.1 / F31). Source IDs are resolved later
    against Requirements_Enhanced.json.
    """
    for key in (
        "requirement_ids",
        "requirement_id",
        "requirement_no",
        "req_id",
        "Requirement IDs",
        "Requirement ID",
        "REQ_ID",
        "Related Requirement ID",
        "关联需求",
        "需求编号",
    ):
        candidate = case.get(key)

        if candidate not in (
            None,
            "",
            [],
        ):
            return _split_identifier_values(
                candidate
            )

    return []


def extract_case_source_requirement_ids(
    case: dict[str, Any],
) -> list[str]:
    """Read original/source Requirement IDs from Human/legacy test files."""
    internal_value = case.get(
        "_evaluation_source_requirement_ids"
    )

    if internal_value:
        return _split_identifier_values(
            internal_value
        )

    for key in (
        "Source Requirement ID",
        "Source Req ID",
        "Original Requirement ID",
        "Original Req ID",
        "原需求编号",
        "原始需求编号",
        "原编号",
        "来源需求编号",
    ):
        candidate = case.get(key)

        if candidate not in (
            None,
            "",
            [],
        ):
            return _split_identifier_values(
                candidate
            )

    return []


def _source_requirement_alias_map(
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
) -> dict[str, str]:
    """
    Build source-ID -> REQ-xxx mapping from Enhanced Requirements.

    Examples supported:
    - source_section = "New Account / 原编号 T1"
    - source_section = "Manager / Original Requirement F31"
    - explicit source_requirement_id/original_requirement_id fields
    """
    aliases: dict[str, str] = {}

    explicit_source_fields = (
        "source_requirement_id",
        "original_requirement_id",
        "source_id",
        "original_id",
    )

    marker_patterns = (
        r"(?:原编号|原需求编号|原始需求编号|来源需求编号)\s*[:：]?\s*([A-Z]{1,8}\d+(?:\.\d+)?)",
        r"(?:source|original)\s*(?:requirement\s*)?(?:id|no\.?|number)?\s*[:：]?\s*([A-Z]{1,8}\d+(?:\.\d+)?)",
    )

    for requirement_id, requirement in (
        requirement_map.items()
    ):
        normalized_requirement_id = (
            str(requirement_id)
            .strip()
            .upper()
        )

        for field in explicit_source_fields:
            for alias in _split_identifier_values(
                requirement.get(field)
            ):
                if not alias.startswith("REQ-"):
                    aliases.setdefault(
                        alias,
                        normalized_requirement_id,
                    )

        source_section = str(
            requirement.get(
                "source_section",
                "",
            )
            or ""
        )

        for pattern in marker_patterns:
            for match in re.findall(
                pattern,
                source_section,
                flags=re.IGNORECASE,
            ):
                alias = str(
                    match
                ).strip().upper()

                if alias:
                    aliases.setdefault(
                        alias,
                        normalized_requirement_id,
                    )

    return aliases


def resolve_case_requirement_ids(
    case: dict[str, Any],
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
) -> tuple[
    list[str],
    list[str],
]:
    """
    Resolve both modern REQ-xxx IDs and old/source IDs into current REQ IDs.

    Returns:
    - IDs to use for matching
    - original/source IDs observed on the Case
    """
    source_aliases = (
        _source_requirement_alias_map(
            requirement_map
        )
    )

    raw_ids = extract_case_requirement_ids(
        case
    )
    source_ids = (
        extract_case_source_requirement_ids(
            case
        )
    )

    # Some legacy sheets put T1/F31 directly in "Requirement ID".
    # Treat non-REQ IDs as source IDs as well.
    for raw_id in raw_ids:
        if (
            not raw_id.startswith("REQ-")
            and raw_id not in source_ids
        ):
            source_ids.append(raw_id)

    resolved: list[str] = []
    unresolved: list[str] = []

    for raw_id in raw_ids:
        if raw_id in requirement_map:
            target = raw_id
        else:
            target = source_aliases.get(
                raw_id
            )

        if target:
            if target not in resolved:
                resolved.append(target)
        elif raw_id.startswith("REQ-"):
            unresolved.append(raw_id)

    for source_id in source_ids:
        target = source_aliases.get(
            source_id
        )

        if target:
            if target not in resolved:
                resolved.append(target)
        elif source_id not in unresolved:
            unresolved.append(source_id)

    # Keep unresolved identifiers visible so Step 3 can correctly show
    # Partial/Unmatched instead of silently dropping them.
    for unresolved_id in unresolved:
        if unresolved_id not in resolved:
            resolved.append(unresolved_id)

    return resolved, source_ids


def requirement_id_of(
    case: dict[str, Any],
) -> str:
    ids = extract_case_requirement_ids(
        case
    )

    if ids:
        return ", ".join(ids)

    source_ids = (
        extract_case_source_requirement_ids(
            case
        )
    )

    return ", ".join(
        source_ids
    )


# ============================================================
# Enhanced Requirement JSON helpers
# ============================================================

ENHANCED_REQUIREMENT_LIST_FIELDS = (
    "user_roles",
    "preconditions",
    "business_process",
    "business_rules",
    "inputs",
    "outputs",
    "normal_scenarios",
    "exception_scenarios",
    "acceptance_criteria",
)


def load_enhanced_requirements_bytes(
    raw: bytes,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
    list[str],
]:
    """
    直接读取主生成流程保存的 Requirements_Enhanced.json。

    本步骤只做 Python 校验：
    - 不调用 CodeBuddy
    - 不重新执行 AI Requirement Enhancement
    - 校验 requirements 结构、count、Requirement ID 唯一性
    - 保留 Enhanced Requirement 中已经生成好的语义字段
    """
    payload = json.loads(
        raw.decode("utf-8-sig")
    )

    if isinstance(
        payload,
        list,
    ):
        requirements = payload
        metadata: dict[str, Any] = {
            "run_id": "",
            "stage": "",
            "count": len(payload),
        }

    elif isinstance(
        payload,
        dict,
    ):
        requirements = payload.get(
            "requirements"
        )

        if not isinstance(
            requirements,
            list,
        ):
            raise ValueError(
                "Enhanced Requirement JSON 缺少 requirements list。"
            )

        metadata = {
            "run_id": str(
                payload.get(
                    "run_id",
                    "",
                )
                or ""
            ).strip(),
            "stage": str(
                payload.get(
                    "stage",
                    "",
                )
                or ""
            ).strip(),
            "count": payload.get(
                "count"
            ),
        }

    else:
        raise ValueError(
            "Enhanced Requirement JSON 顶层必须是 object 或 list。"
        )

    if not requirements:
        raise ValueError(
            "Enhanced Requirement JSON 中没有 Requirement。"
        )

    warnings: list[str] = []

    stage = str(
        metadata.get(
            "stage",
            "",
        )
        or ""
    ).strip()

    if (
        stage
        and stage != "ai_enhanced"
    ):
        warnings.append(
            "该文件 stage 不是 ai_enhanced，"
            f"当前值为：{stage}。请确认没有上传 Requirements_Base.json。"
        )

    declared_count = metadata.get(
        "count"
    )

    if declared_count not in (
        None,
        "",
    ):
        try:
            declared_count_int = int(
                declared_count
            )
        except (
            TypeError,
            ValueError,
        ) as exc:
            raise ValueError(
                "Enhanced Requirement JSON 的 count 无效。"
            ) from exc

        if declared_count_int != len(
            requirements
        ):
            raise ValueError(
                "Enhanced Requirement JSON 的 count 与实际 "
                f"requirements 数量不一致："
                f"{declared_count_int} != {len(requirements)}。"
            )

    requirement_map: dict[
        str,
        dict[str, Any],
    ] = {}

    for index, raw_requirement in enumerate(
        requirements,
        start=1,
    ):
        if not isinstance(
            raw_requirement,
            dict,
        ):
            raise ValueError(
                f"requirements[{index}] 必须是 object。"
            )

        requirement = dict(
            raw_requirement
        )

        requirement_id = str(
            requirement.get(
                "requirement_id",
                "",
            )
            or ""
        ).strip().upper()

        if not requirement_id:
            raise ValueError(
                f"requirements[{index}] 缺少 requirement_id。"
            )

        if requirement_id in requirement_map:
            raise ValueError(
                "Enhanced Requirement JSON 中存在重复 Requirement ID："
                f"{requirement_id}。"
            )

        requirement[
            "requirement_id"
        ] = requirement_id

        for field in (
            "title",
            "description",
            "requirement_type",
            "source_section",
        ):
            value = requirement.get(
                field
            )

            if value is None:
                requirement[field] = ""
            elif not isinstance(
                value,
                str,
            ):
                requirement[field] = str(
                    value
                )

        for field in (
            ENHANCED_REQUIREMENT_LIST_FIELDS
        ):
            value = requirement.get(
                field,
                [],
            )

            if value is None:
                requirement[field] = []

            elif not isinstance(
                value,
                list,
            ):
                raise ValueError(
                    f"{requirement_id} 的 {field} 必须是 list。"
                )

        requirement_map[
            requirement_id
        ] = requirement

    metadata[
        "count"
    ] = len(
        requirement_map
    )

    return (
        requirement_map,
        metadata,
        warnings,
    )


def load_base_requirements_bytes(
    raw: bytes,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
]:
    """
    读取同一次 Run 的 Requirements_Base.json。

    Base 与 Enhanced 使用同一 Requirement 快照结构；这里复用同样的
    Python 结构校验，但不要求 stage=ai_enhanced。
    """
    requirement_map, metadata, _ = (
        load_enhanced_requirements_bytes(
            raw
        )
    )

    return requirement_map, metadata


BASE_REQUIREMENT_SNAPSHOT_FIELDS = (
    "requirement_id",
    "title",
    "description",
    "requirement_type",
    "user_roles",
    "preconditions",
    "business_process",
    "business_rules",
    "inputs",
    "outputs",
    "normal_scenarios",
    "exception_scenarios",
    "acceptance_criteria",
    "source_section",
)


def _sanitize_requirement_table_cell(
    value: Any,
) -> str:
    """Convert spreadsheet cells to one-line text safe for RequirementExtractor."""
    if value is None:
        return ""

    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass

    text = str(value).strip()
    if not text or text.lower() == "nan":
        return ""

    return (
        text
        .replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "／")
    )


def _dataframes_to_requirement_text(
    sheets: dict[str, pd.DataFrame],
) -> str:
    """Convert Excel/CSV-like tables to the same [Table N] text used by DocumentParser."""
    blocks: list[str] = []
    table_index = 0

    for sheet_name, dataframe in sheets.items():
        if dataframe is None or dataframe.empty:
            continue

        rows: list[list[str]] = []

        for raw_row in dataframe.itertuples(
            index=False,
            name=None,
        ):
            row = [
                _sanitize_requirement_table_cell(
                    value
                )
                for value in raw_row
            ]

            while row and not row[-1]:
                row.pop()

            if any(row):
                rows.append(row)

        if not rows:
            continue

        # RequirementExtractor normally looks for a requirement header in the
        # first few table rows. For spreadsheets with title/blank rows above
        # the header, locate the header first and start the synthetic table there.
        header_start = None
        detect_header = getattr(
            RequirementExtractor,
            "_detect_requirement_header",
            None,
        )

        if callable(detect_header):
            for index, row in enumerate(rows[:50]):
                try:
                    if detect_header(row) is not None:
                        header_start = index
                        break
                except Exception:
                    break

        if header_start is not None:
            rows = rows[header_start:]

        if not rows:
            continue

        table_index += 1
        lines = [
            f"[Table {table_index}]",
        ]

        lines.extend(
            " | ".join(row)
            for row in rows
        )

        blocks.append(
            "\n".join(lines)
        )

    return "\n\n".join(blocks)


def load_base_requirements_source_bytes(
    raw: bytes,
    filename: str,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
]:
    """
    从常见原始 Requirement 文件直接构建 Base Requirement。

    支持：
    - JSON：Requirements_Base.json 快照
    - DOCX / PDF / Markdown：DocumentParser + RequirementExtractor
    - TXT：文本直接交给 RequirementExtractor
    - XLSX / XLS / XLSM / XLSB / ODS：逐 Sheet 转成需求表文本后提取
    - CSV / TSV：转成需求表文本后提取

    整个过程只使用 Python，不调用 CodeBuddy，也不执行 AI Enhancement。
    """
    suffix = Path(
        filename or ""
    ).suffix.lower()

    if not raw:
        raise ValueError(
            "上传的 Base Requirement 文件为空。"
        )

    if suffix == ".json":
        requirement_map, metadata = (
            load_base_requirements_bytes(
                raw
            )
        )
        metadata = dict(metadata)
        metadata.setdefault(
            "source_format",
            "json",
        )
        metadata.setdefault(
            "source_filename",
            str(filename or "").strip(),
        )
        return requirement_map, metadata

    document_text = ""
    source_format = suffix.lstrip(".")

    if suffix in {
        ".docx",
        ".pdf",
        ".md",
        ".markdown",
    }:
        temp_path: Path | None = None

        try:
            with tempfile.NamedTemporaryFile(
                suffix=suffix,
                delete=False,
            ) as temp_file:
                temp_file.write(raw)
                temp_path = Path(
                    temp_file.name
                )

            parser = DocumentParser()
            document_text = parser.parse(
                str(temp_path)
            )

        finally:
            if temp_path is not None:
                try:
                    temp_path.unlink(
                        missing_ok=True
                    )
                except Exception:
                    pass

    elif suffix == ".txt":
        try:
            document_text = raw.decode(
                "utf-8-sig"
            )
        except UnicodeDecodeError:
            document_text = raw.decode(
                "gb18030"
            )

    elif suffix in {
        ".xlsx",
        ".xls",
        ".xlsm",
        ".xlsb",
        ".ods",
    }:
        try:
            excel_sheets = pd.read_excel(
                io.BytesIO(raw),
                sheet_name=None,
                header=None,
                dtype=str,
                keep_default_na=False,
            )
        except ImportError as exc:
            raise ValueError(
                f"当前环境缺少读取 {suffix} 所需的 Excel 依赖：{exc}"
            ) from exc

        document_text = (
            _dataframes_to_requirement_text(
                excel_sheets
            )
        )

    elif suffix in {
        ".csv",
        ".tsv",
    }:
        separator = (
            "\t"
            if suffix == ".tsv"
            else ","
        )

        dataframe = None
        last_error: Exception | None = None

        for encoding in (
            "utf-8-sig",
            "gb18030",
        ):
            try:
                dataframe = pd.read_csv(
                    io.BytesIO(raw),
                    sep=separator,
                    header=None,
                    dtype=str,
                    keep_default_na=False,
                    encoding=encoding,
                )
                break
            except UnicodeDecodeError as exc:
                last_error = exc

        if dataframe is None:
            raise ValueError(
                "无法读取 CSV/TSV 编码。"
            ) from last_error

        document_text = (
            _dataframes_to_requirement_text({
                "Table": dataframe,
            })
        )

    else:
        raise ValueError(
            "Base Requirement 暂不支持该文件格式。"
            "支持 JSON / DOCX / PDF / MD / TXT / XLSX / XLS / XLSM / XLSB / ODS / CSV / TSV。"
        )

    if not str(document_text or "").strip():
        raise ValueError(
            "未能从该文件读取到可用于 Requirement 提取的内容。"
        )

    requirements = (
        RequirementExtractor.extract(
            document_text
        )
    )

    if not requirements:
        raise ValueError(
            "未能从该文件中识别到 Requirement。"
            "请确认文件包含可识别的需求表、需求标题/描述或 Requirement 内容。"
        )

    requirement_map: dict[
        str,
        dict[str, Any],
    ] = {}

    for requirement in requirements:
        item = {
            field: getattr(
                requirement,
                field,
                None,
            )
            for field in BASE_REQUIREMENT_SNAPSHOT_FIELDS
        }

        requirement_id = str(
            item.get(
                "requirement_id",
                "",
            )
            or ""
        ).strip().upper()

        if not requirement_id:
            raise ValueError(
                "Base Requirement 提取结果存在缺少 requirement_id 的 Requirement。"
            )

        if requirement_id in requirement_map:
            raise ValueError(
                "Base Requirement 提取结果存在重复 Requirement ID："
                f"{requirement_id}。"
            )

        item[
            "requirement_id"
        ] = requirement_id

        requirement_map[
            requirement_id
        ] = item

    metadata = {
        "run_id": "",
        "stage": "python_base_from_source",
        "count": len(
            requirement_map
        ),
        "source_format": source_format,
        "source_filename": str(
            filename or ""
        ).strip(),
    }

    return requirement_map, metadata


def attach_base_requirement_authority(
    enhanced_requirement_map: dict[
        str,
        dict[str, Any],
    ],
    base_requirement_map: dict[
        str,
        dict[str, Any],
    ] | None = None,
) -> dict[str, dict[str, Any]]:
    """
    给评分用的 Enhanced Requirement 副本附加原始 Base Requirement。

    - Base 只作为原始需求权威证据；
    - Enhanced 继续提供结构化语义字段；
    - 不修改上传文件，也不改变 Requirement ID / Gap 逻辑。
    """
    base_requirement_map = (
        base_requirement_map
        or {}
    )

    if base_requirement_map:
        enhanced_ids = set(
            enhanced_requirement_map
        )
        base_ids = set(
            base_requirement_map
        )

        if enhanced_ids != base_ids:
            missing_in_base = sorted(
                enhanced_ids - base_ids
            )
            extra_in_base = sorted(
                base_ids - enhanced_ids
            )

            raise ValueError(
                "Requirements_Base.json 与 Requirements_Enhanced.json 的 "
                "Requirement ID 集合不一致。"
                f" Base 缺少={missing_in_base or '[]'}；"
                f" Base 多出={extra_in_base or '[]'}。"
            )

    result: dict[
        str,
        dict[str, Any],
    ] = {}

    for requirement_id, requirement in (
        enhanced_requirement_map.items()
    ):
        prepared = dict(
            requirement
        )

        base_requirement = (
            base_requirement_map.get(
                requirement_id
            )
        )

        if base_requirement is not None:
            prepared[
                "base_requirement_authority"
            ] = dict(
                base_requirement
            )
            prepared[
                "evaluation_authority_note"
            ] = (
                "base_requirement_authority is the authoritative original "
                "Requirement evidence. Enhanced fields are supporting structured "
                "context only and must not introduce mandatory criteria beyond Base."
            )

        result[
            requirement_id
        ] = prepared

    return result


# ============================================================
# Requirement validity / Gap-aware scoring helpers
# ============================================================

GAP_UNCERTAIN_MARKERS = (
    "待确认",
    "待业务确认",
    "待定",
    "未明确",
    "文档未明确",
    "尚未明确",
    "未知",
    "未定义",
    "无法确定",
    "tbd",
    "todo",
    "to be confirmed",
    "to be determined",
    "not defined",
    "not specified",
    "unknown",
)

STRONG_FULL_GAP_MARKERS = (
    "不能直接落 uat 验收标准",
    "不能直接落uat验收标准",
    "无法形成客观 pass/fail",
    "无法形成客观pass/fail",
    "无法形成客观的 pass/fail",
    "无法形成客观的pass/fail",
    "整条 requirement 都无法",
    "整条requirement都无法",
    "只有方向，不能直接",
    "仅有方向，不能直接",
    "only direction",
    "not testable",
    "not executable as a requirement",
)

# 不上传 generation_plan 时，Gap 只能从 Enhanced Requirement 保守推断。
# 下面这些“不确定信息”通常只是展示/实现/边界补充，不应仅凭它们把整条
# Requirement 从 VALID 降成 PARTIAL。评分阶段仍会删除纯 TBD 文本。
NON_CORE_GAP_HINTS = (
    "具体提示形式",
    "提示形式",
    "提示文案",
    "错误文案",
    "错误提示的具体文案",
    "display form",
    "message text",
    "exact error message",
    "具体功能入口",
    "功能入口",
    "页面访问方式",
    "操作路径",
    "界面位置",
    "页面位置",
    "navigation",
    "具体校验触发时机",
    "校验触发时机",
    "触发时机",
    "提交时/输入时",
    "首尾空格 trim",
    "纯空格是否",
    "是否将纯空格",
    "中间或末尾空格",
    "首字符之外",
    "reset behaviour",
    "reset behavior",
    "relative priority",
    "execution order",
    "执行顺序",
    "优先级",
    "additional consequence",
    "beyond displaying the error",
    "successful transfer outcome",
    "successful-creation output",
    "本条仅规定非空",
    "other rules",
    "其他规则",
)

# 这些词通常说明“不确定项”直接影响执行对象、核心条件或可判定标准。
# 一旦出现在带 TBD/待确认的语句中，应保守判为 PARTIAL。
CORE_BLOCKING_GAP_HINTS = (
    "适用字段",
    "字段归属",
    "具体作用字段",
    "具体字段",
    "判定标准",
    "判定口径",
    "具体口径",
    "具体字符集合",
    "字符集合",
    "字符边界",
    "invalid",
    "not valid",
    "necessary balance",
    "所需余额",
    "关联定义",
    "关联关系",
    "association model",
    "associated with",
    "represents an existing customer",
    "existing customer",
    "确认前无法构造",
    "无法构造确定",
    "无法形成确定的执行对象",
    "测试取值需由业务方给出",
    "definition",
    "criteria",
)

GAP_CONTAINER_KEYS = {
    "requirement_gaps",
    "requirement_gap",
    "gaps",
    "gap_records",
    "gap_items",
}

GAP_STATUS_KEYS = (
    "gap_type",
    "gap_level",
    "gap_status",
    "requirement_gap_type",
    "requirement_gap_status",
    "testability_status",
)

REQUIREMENT_ID_KEYS = (
    "requirement_id",
    "requirementId",
    "req_id",
    "Requirement ID",
    "REQ_ID",
)


def normalize_gap_status(
    value: Any,
) -> str | None:
    if value is None:
        return None

    text_value = str(value).strip().lower()

    if not text_value:
        return None

    normalized = re.sub(
        r"[\s\-]+",
        "_",
        text_value,
    )

    full_tokens = (
        "full_gap",
        "fullgap",
        "full",
        "全部缺失",
        "完全缺失",
        "严重缺失",
        "不可测试",
        "无法测试",
        "not_testable",
        "blocked_full_gap",
    )

    partial_tokens = (
        "partial_gap",
        "partialgap",
        "partial",
        "部分缺失",
        "局部缺失",
        "部分可测",
    )

    valid_tokens = (
        "valid",
        "normal",
        "none",
        "no_gap",
        "nogap",
        "testable",
        "可测试",
        "无缺失",
    )

    if any(token in normalized for token in full_tokens):
        return "FULL"

    if any(token in normalized for token in partial_tokens):
        return "PARTIAL"

    if any(token == normalized for token in valid_tokens):
        return "VALID"

    return None


def explicit_gap_status_from_mapping(
    payload: dict[str, Any],
    *,
    allow_generic_status: bool = False,
) -> str | None:
    for key in (
        "is_full_gap",
        "full_gap",
    ):
        value = payload.get(key)

        if isinstance(value, bool):
            if value:
                return "FULL"

    for key in (
        "is_partial_gap",
        "partial_gap",
    ):
        value = payload.get(key)

        if isinstance(value, bool):
            if value:
                return "PARTIAL"

    for key in GAP_STATUS_KEYS:
        if key in payload:
            status = normalize_gap_status(
                payload.get(key)
            )

            if status:
                return status

    if allow_generic_status:
        for key in (
            "type",
            "status",
            "level",
        ):
            if key in payload:
                status = normalize_gap_status(
                    payload.get(key)
                )

                if status:
                    return status

    return None


def requirement_id_from_mapping(
    payload: dict[str, Any],
) -> str:
    for key in REQUIREMENT_ID_KEYS:
        value = payload.get(key)

        if value not in (
            None,
            "",
        ):
            return str(value).strip().upper()

    return ""


def merge_gap_status(
    target: dict[str, str],
    requirement_id: str,
    status: str | None,
) -> None:
    requirement_id = str(
        requirement_id
        or ""
    ).strip().upper()

    if not requirement_id or not status:
        return

    rank = {
        "VALID": 1,
        "PARTIAL": 2,
        "FULL": 3,
    }

    previous = target.get(
        requirement_id
    )

    if (
        previous is None
        or rank.get(status, 0)
        > rank.get(previous, 0)
    ):
        target[
            requirement_id
        ] = status


def extract_gap_statuses_from_payload(
    payload: Any,
) -> dict[str, str]:
    """
    兼容 generation_plan.json / requirement_gaps.json 等不同包装。
    只读取显式 Gap 元数据，不用 AI，也不根据分数倒推 Full Gap。
    """
    result: dict[str, str] = {}

    def walk(
        node: Any,
        *,
        in_gap_container: bool = False,
    ) -> None:
        if isinstance(node, dict):
            requirement_id = (
                requirement_id_from_mapping(
                    node
                )
            )

            status = (
                explicit_gap_status_from_mapping(
                    node,
                    allow_generic_status=(
                        in_gap_container
                    ),
                )
            )

            if requirement_id:
                merge_gap_status(
                    result,
                    requirement_id,
                    status,
                )

            for key, value in node.items():
                key_text = str(key).strip()
                key_lower = key_text.lower()

                child_in_gap = (
                    in_gap_container
                    or key_lower
                    in GAP_CONTAINER_KEYS
                )

                # 支持 {"requirement_gaps": {"REQ-019": {...}}}
                if (
                    child_in_gap
                    and re.fullmatch(
                        r"REQ-\d+",
                        key_text,
                        flags=re.IGNORECASE,
                    )
                ):
                    if isinstance(value, dict):
                        child_status = (
                            explicit_gap_status_from_mapping(
                                value,
                                allow_generic_status=True,
                            )
                        )
                    else:
                        child_status = (
                            normalize_gap_status(
                                value
                            )
                        )

                    merge_gap_status(
                        result,
                        key_text.upper(),
                        child_status,
                    )

                walk(
                    value,
                    in_gap_container=(
                        child_in_gap
                    ),
                )

        elif isinstance(node, list):
            for item in node:
                walk(
                    item,
                    in_gap_container=(
                        in_gap_container
                    ),
                )

    walk(payload)
    return result


def load_gap_snapshot_bytes(
    raw: bytes,
) -> dict[str, str]:
    payload = json.loads(
        raw.decode("utf-8-sig")
    )

    return extract_gap_statuses_from_payload(
        payload
    )


def contains_uncertain_marker(
    value: str,
) -> bool:
    lowered = str(value).lower()

    return any(
        marker in lowered
        for marker in GAP_UNCERTAIN_MARKERS
    )


def uncertainty_affects_core_requirement(
    value: Any,
) -> bool:
    """
    判断一条 TBD/待确认说明是否真正影响 Requirement 的核心可测试规则。

    原则：
    - 仅缺具体错误文案、展示形式、页面入口、触发时机、实现顺序等，
      不因此把整条 Requirement 判为 PARTIAL；
    - 若缺失的是执行字段、核心判定口径、invalid/余额/关联关系等，
      则属于会影响客观测试条件的核心 Gap。
    """
    text_value = str(
        value
        if value is not None
        else ""
    ).strip()

    if not text_value or not contains_uncertain_marker(
        text_value
    ):
        return False

    lowered = text_value.lower()

    if any(
        hint in lowered
        for hint in CORE_BLOCKING_GAP_HINTS
    ):
        return True

    if any(
        hint in lowered
        for hint in NON_CORE_GAP_HINTS
    ):
        return False

    # 无法明确归类时，只在核心规则/验收语义字段中由调用方判 Partial。
    # 这里返回 True，保持保守，不把潜在业务 Gap 当成普通 UI 细节。
    return True


def clean_requirement_evidence_text(
    value: Any,
) -> str:
    """
    只删除明显的 TBD / 待确认说明，尽量保留同一句中的已确认规则。
    不把“缺页面路径/提示文案”等实现细节当成 Gap。
    """
    text_value = str(
        value
        if value is not None
        else ""
    ).strip()

    if not text_value:
        return ""

    lowered = text_value.lower()

    if any(
        marker in lowered
        for marker in STRONG_FULL_GAP_MARKERS
    ):
        return ""

    # 删除括号中纯粹的待确认说明。
    def remove_uncertain_parenthetical(
        match: re.Match,
    ) -> str:
        inner = match.group(0)

        if contains_uncertain_marker(
            inner
        ):
            return ""

        return inner

    text_value = re.sub(
        r"[（(][^()（）]{0,240}[)）]",
        remove_uncertain_parenthetical,
        text_value,
    )

    # 若逗号后只是“例外/具体口径待确认”等尾注，删除尾注，保留前面的确定规则。
    text_value = re.sub(
        r"[，,]\s*[^；;。\n]{0,120}"
        r"(?:待业务确认|待确认|待定|未明确|文档未明确|尚未明确)"
        r"[^；;。\n]*$",
        "",
        text_value,
        flags=re.IGNORECASE,
    )

    segments = re.split(
        r"[；;。\n]+",
        text_value,
    )

    kept: list[str] = []

    rule_tokens = (
        "必须",
        "应",
        "不得",
        "允许",
        "支持",
        "生成",
        "更新",
        "保留",
        "返回",
        "记录",
        "计算",
        "校验",
        "状态",
        "金额",
        "日期",
        "时间",
        "审批后",
        "must",
        "shall",
        "should",
        "allow",
        "return",
        "update",
        "calculate",
        "record",
    )

    for segment in segments:
        segment = segment.strip(
            " -—:：,，"
        )

        if not segment:
            continue

        segment_lower = (
            segment.lower()
        )

        if any(
            marker in segment_lower
            for marker in STRONG_FULL_GAP_MARKERS
        ):
            continue

        if contains_uncertain_marker(
            segment
        ):
            has_rule = any(
                token in segment_lower
                for token in rule_tokens
            )

            # 纯“待确认项”不作为评分证据；
            # 同时包含已确认规则时保留规则句，避免误删有效信息。
            if not has_rule:
                continue

        kept.append(
            segment
        )

    return "；".join(
        kept
    ).strip()


def prepare_requirement_for_scoring(
    requirement: dict[str, Any],
    gap_status: str,
) -> dict[str, Any]:
    """
    给 Evaluation 的 Requirement Context 只保留可评分证据。

    - Full Gap 根本不会进入评分模型；
    - Partial Gap 删除纯 TBD/待确认条目，只保留可测试事实；
    - 不因为同一 Requirement 的 sibling scenario 没写进当前 Case 就自动扣分。
    """
    prepared = dict(
        requirement
    )

    for field in (
        ENHANCED_REQUIREMENT_LIST_FIELDS
    ):
        value = prepared.get(
            field,
            [],
        )

        cleaned_items = []

        if isinstance(value, list):
            for item in value:
                if isinstance(
                    item,
                    str,
                ):
                    cleaned = (
                        clean_requirement_evidence_text(
                            item
                        )
                    )

                    if cleaned:
                        cleaned_items.append(
                            cleaned
                        )
                else:
                    # 结构化对象不做猜测性清洗，保留原值。
                    cleaned_items.append(
                        item
                    )

        prepared[field] = (
            cleaned_items
        )

    prepared[
        "evaluation_gap_type"
    ] = gap_status

    prepared[
        "evaluation_scoring_scope"
    ] = (
        "Score only confirmed, explicitly stated and applicable Requirement "
        "evidence retained in this normalized context. If Base Requirement "
        "authority is present, Base prevails over Enhanced context. Do not "
        "deduct for excluded TBD / unconfirmed details or for sibling scenarios "
        "tested elsewhere. Do deduct when an unconfirmed fact becomes a "
        "definite acceptance rule. Requirement prose is not proof of exact "
        "error-message text, UI timing, transaction success, balance updates "
        "or downstream postconditions. Score the Case's stated, supportable "
        "test objective, not full-process behavior that was never specified."
    )

    return prepared


def infer_requirement_gap_status(
    requirement: dict[str, Any],
) -> str:
    explicit = (
        explicit_gap_status_from_mapping(
            requirement
        )
    )

    if explicit:
        return explicit

    text_parts = []

    for field in (
        "title",
        "description",
        *ENHANCED_REQUIREMENT_LIST_FIELDS,
    ):
        value = requirement.get(
            field
        )

        if isinstance(value, list):
            text_parts.extend(
                str(item)
                for item in value
            )
        elif value not in (
            None,
            "",
        ):
            text_parts.append(
                str(value)
            )

    all_text = "\n".join(
        text_parts
    )
    all_lower = all_text.lower()

    # 只对非常强的明确表述自动判 Full Gap；
    # 不用“分数低”或“一般性缺细节”倒推 Full Gap。
    if any(
        marker in all_lower
        for marker in STRONG_FULL_GAP_MARKERS
    ):
        return "FULL"

    if not contains_uncertain_marker(
        all_text
    ):
        return "VALID"

    # 只让“影响核心执行对象 / 核心条件 / Acceptance Criteria”的
    # 不确定项把 Requirement 降为 PARTIAL。
    # 具体提示文案、UI 展示、页面入口、触发时机等非核心细节
    # 继续由评分前清洗逻辑处理，但不改变 Requirement 级 Gap Status。
    core_uncertainty_found = False

    for field in (
        "business_rules",
        "inputs",
        "normal_scenarios",
        "exception_scenarios",
        "acceptance_criteria",
    ):
        value = requirement.get(
            field,
            [],
        )

        items = (
            value
            if isinstance(value, list)
            else [value]
        )

        for item in items:
            if uncertainty_affects_core_requirement(
                item
            ):
                core_uncertainty_found = True
                break

        if core_uncertainty_found:
            break

    if not core_uncertainty_found:
        return "VALID"

    prepared = (
        prepare_requirement_for_scoring(
            requirement,
            "PARTIAL",
        )
    )

    evidence_count = 0

    for field in (
        "business_process",
        "business_rules",
        "outputs",
        "normal_scenarios",
        "exception_scenarios",
        "acceptance_criteria",
    ):
        value = prepared.get(
            field,
            [],
        )

        if isinstance(value, list):
            evidence_count += sum(
                1
                for item in value
                if str(item).strip()
            )

    if evidence_count == 0:
        return "FULL"

    return "PARTIAL"


def build_requirement_gap_status_map(
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
    external_gap_statuses: dict[
        str,
        str,
    ] | None = None,
    manual_full_gap_ids: set[str] | None = None,
) -> dict[str, str]:
    result: dict[str, str] = {}

    external_gap_statuses = (
        external_gap_statuses
        or {}
    )

    manual_full_gap_ids = {
        str(item).strip().upper()
        for item in (
            manual_full_gap_ids
            or set()
        )
        if str(item).strip()
    }

    for requirement_id, requirement in (
        requirement_map.items()
    ):
        normalized_id = str(
            requirement_id
        ).strip().upper()

        if normalized_id in manual_full_gap_ids:
            result[normalized_id] = "FULL"
            continue

        external = external_gap_statuses.get(
            normalized_id
        )

        if external:
            result[normalized_id] = external
            continue

        result[normalized_id] = (
            infer_requirement_gap_status(
                requirement
            )
        )

    return result


# Explicitly linked cross-Requirement evidence. Never infer relationships from
# proximity, matching words, banking conventions, or semantic similarity.
_EXPLICIT_SUPPORT_REFERENCE_FIELDS = (
    "supporting_requirement_ids",
    "related_requirement_ids",
    "referenced_requirement_ids",
    "depends_on_requirement_ids",
    "dependency_requirement_ids",
    "applicable_requirement_ids",
    "cross_requirement_ids",
)


def _explicit_support_ids(value: Any, aliases: dict[str, str]) -> list[str]:
    """Normalize only explicit structured Requirement-ID references."""
    if isinstance(value, dict):
        value = [value.get(key) for key in (
            "requirement_id", "ref_id", "source_requirement_id", "id",
        ) if value.get(key)]
    if isinstance(value, (list, tuple, set)):
        values = list(value)
    elif value is None:
        values = []
    else:
        values = [value]

    result: list[str] = []
    for item in values:
        if isinstance(item, dict):
            nested = _explicit_support_ids(item, aliases)
            result.extend(x for x in nested if x not in result)
            continue
        # Require a recognizable ID, not an arbitrary term or numerical value.
        raw_text = str(item or "")
        for token in re.findall(
            r"(?<![A-Za-z0-9_-])(?:REQ-\d+|[A-Z]{1,8}\d+(?:\.\d+)?)(?![A-Za-z0-9_.-])",
            raw_text, flags=re.IGNORECASE,
        ):
            ref = token.strip().upper()
            canonical = aliases.get(ref, ref)
            if canonical not in result:
                result.append(canonical)
    return result


def _linked_supporting_requirement_ids(
    case: dict[str, Any],
    matched_requirements: list[dict[str, Any]],
    requirement_map: dict[str, dict[str, Any]],
) -> list[str]:
    """Use only links explicitly recorded on a Case or authoritative Requirement."""
    aliases = _source_requirement_alias_map(requirement_map)
    linked: list[str] = []
    # Case-declared references are candidates, never proof that the rule applies.
    for key in _EXPLICIT_SUPPORT_REFERENCE_FIELDS:
        linked.extend(_explicit_support_ids(case.get(key), aliases))
    for requirement in matched_requirements:
        # When original Base is available, do not let Enhanced invent links.
        authority = requirement.get("base_requirement_authority")
        source = authority if isinstance(authority, dict) else requirement
        for key in _EXPLICIT_SUPPORT_REFERENCE_FIELDS:
            linked.extend(_explicit_support_ids(source.get(key), aliases))
    unique: list[str] = []
    for ref in linked:
        if ref in requirement_map and ref not in unique:
            unique.append(ref)
    return unique


def match_cases_to_requirements(
    test_cases: list[dict[str, Any]],
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
    gap_status_map: dict[
        str,
        str,
    ] | None = None,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """
    把 Requirement Context 挂到 Case 上。

    Evaluation 只把“有效 Requirement Evidence”送给评分模型：
    - Full Gap Requirement -> 不进入模型，Case 记 N/A；
    - Partial Gap -> 只保留已确认、可测试的 Requirement 事实；
    - Valid -> 正常评分；
    - 未匹配 Requirement -> 不评分。
    """
    gap_status_map = (
        gap_status_map
        or {}
    )

    enriched_cases = []
    match_rows = []

    for index, original_case in enumerate(
        test_cases,
        start=1,
    ):
        case = dict(
            original_case
        )

        case_id = case_id_of(
            case,
            index,
        )

        (
            requirement_ids,
            source_requirement_ids,
        ) = resolve_case_requirement_ids(
            case,
            requirement_map,
        )

        # Normalize legacy/Human source IDs (for example T1 / T3.1 / F31)
        # to the current REQ-xxx IDs for the scoring copy only.
        # The uploaded source file itself is never modified.
        resolved_current_ids = [
            requirement_id
            for requirement_id in requirement_ids
            if requirement_id in requirement_map
        ]

        if resolved_current_ids:
            case["requirement_id"] = (
                ", ".join(
                    resolved_current_ids
                )
            )

        raw_matched_requirements = []
        scoring_requirements = []
        scoreable_requirement_ids = []
        full_gap_ids = []
        partial_gap_ids = []
        missing_ids = []

        for requirement_id in (
            requirement_ids
        ):
            requirement = (
                requirement_map.get(
                    requirement_id
                )
            )

            if requirement is None:
                missing_ids.append(
                    requirement_id
                )
                continue

            raw_matched_requirements.append(
                requirement
            )

            gap_status = (
                gap_status_map.get(
                    requirement_id,
                    "VALID",
                )
            )

            if gap_status == "FULL":
                full_gap_ids.append(
                    requirement_id
                )
                continue

            if gap_status == "PARTIAL":
                partial_gap_ids.append(
                    requirement_id
                )

            scoreable_requirement_ids.append(
                requirement_id
            )

            scoring_requirements.append(
                prepare_requirement_for_scoring(
                    requirement,
                    gap_status,
                )
            )

        # Supporting requirements can clarify an explicitly linked condition,
        # but must never become new primary Requirement IDs or affect coverage.
        primary_ids = set(requirement_ids)
        linked_ids = _linked_supporting_requirement_ids(
            case, raw_matched_requirements, requirement_map,
        )
        supporting_ids = [
            ref for ref in linked_ids
            if ref not in primary_ids
            and gap_status_map.get(ref, "VALID") != "FULL"
        ]
        supporting_requirements = [
            prepare_requirement_for_scoring(
                requirement_map[ref], gap_status_map.get(ref, "VALID")
            )
            for ref in supporting_ids
        ]
        case["_evaluation_supporting_requirement_ids"] = supporting_ids
        case["_evaluation_supporting_requirements"] = supporting_requirements

        if (
            requirement_ids
            and not missing_ids
        ):
            status = "Matched"

        elif raw_matched_requirements:
            status = "Partial"

        else:
            status = "Unmatched"

        if (
            status == "Matched"
            and scoreable_requirement_ids
        ):
            scoreable = True
        else:
            scoreable = False

        if (
            requirement_ids
            and raw_matched_requirements
            and len(full_gap_ids)
            == len(raw_matched_requirements)
            and not missing_ids
        ):
            evaluation_gap_type = "FULL"
        elif (
            full_gap_ids
            or partial_gap_ids
        ):
            evaluation_gap_type = "PARTIAL"
        else:
            evaluation_gap_type = "VALID"

        case[
            "_evaluation_requirement_ids"
        ] = requirement_ids

        case[
            "_evaluation_requirements"
        ] = scoring_requirements

        case[
            "_evaluation_raw_requirements"
        ] = raw_matched_requirements

        case[
            "_evaluation_scoreable_requirement_ids"
        ] = scoreable_requirement_ids

        case[
            "_evaluation_full_gap_requirement_ids"
        ] = full_gap_ids

        case[
            "_evaluation_partial_gap_requirement_ids"
        ] = partial_gap_ids

        case[
            "_evaluation_gap_type"
        ] = evaluation_gap_type

        case[
            "_evaluation_scoreable"
        ] = scoreable

        case[
            "_evaluation_missing_requirement_ids"
        ] = missing_ids

        case[
            "_evaluation_requirement_match"
        ] = status.lower()

        # 给评分模型明确 Case-level 评分边界。
        case[
            "evaluation_scoring_scope"
        ] = (
            "Use the same evidence-first criteria for Human and AI Cases. "
            "Score only the matched, confirmed Requirement evidence and this Case's "
            "declared scenario, not whole-suite coverage or excluded Gap objectives. "
            "Base Requirement, if present, is authoritative; Enhanced is support "
            "only. Assess unconfirmed exact error wording, UI timing, roles, "
            "transaction success, account creation, fund movements and other "
            "unsupported claims in the dimension they actually affect. "
            "Ordinary tester actions such as Tab, moving focus or Submit are "
            "not themselves invented business rules; deduct for a missing "
            "effective trigger or observation, not for undocumented UI choice alone. "
            "The same issue may affect multiple dimensions only where it "
            "independently harms each dimension and this is explained. An exact "
            "error message cannot be validated solely by repeating Requirement text. "
            "Do not demand unsupported success or postconditions merely to reward "
            "a stronger positive Expected Result. A rule-specific no-error check "
            "can be valid when the documented rule was genuinely exercised and "
            "the observation is sufficient to distinguish a true pass from no "
            "response or an unrelated failure. Missing unrelated sibling scenarios "
            "must not lower this Case's score. Score execution and observation "
            "deficiencies normally; do not automatically give full marks to "
            "abstract 'passes validation' without a verifiable observation. "
            "Explicitly linked supporting Requirement evidence may clarify this Case, "
            "but only when its applicability to the tested condition is confirmed. "
            "Supporting IDs never become primary traceability or coverage IDs; "
            "exclude Full Gap and unresolved assertions, and do not import "
            "unlinked sibling-Requirement rules."
        )

        enriched_cases.append(
            case
        )

        match_rows.append({
            "No.": index,
            "Case ID": case_id,
            "Source Requirement ID": (
                ", ".join(
                    source_requirement_ids
                )
            ),
            "Requirement ID": (
                ", ".join(
                    requirement_ids
                )
            ),
            "Requirement Match": status,
            "Gap Type": evaluation_gap_type,
            "Scoring Eligibility": (
                "Eligible"
                if scoreable
                else (
                    "N/A - Full Gap"
                    if evaluation_gap_type
                    == "FULL"
                    else "Not Scored"
                )
            ),
            "Scoreable Requirement ID": (
                ", ".join(
                    scoreable_requirement_ids
                )
            ),
            "Supporting Requirement ID": ", ".join(supporting_ids),
            "Full Gap Requirement ID": (
                ", ".join(
                    full_gap_ids
                )
            ),
            "Missing Requirement ID": (
                ", ".join(
                    missing_ids
                )
            ),
            "Title": case_title_of(
                case
            ),
        })

    return (
        enriched_cases,
        match_rows,
    )


# ============================================================
# Result helpers
# ============================================================

def save_results_json(
    results: list[dict[str, Any]],
    path: str,
) -> Path:
    output_path = Path(path)

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with output_path.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            results,
            file,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

    return output_path



def create_evaluation_run_directory(
    root_dir: str,
    case_source: str = "AI",
) -> Path:
    """
    每次点击 Run CodeBuddy Evaluation 都创建独立归档目录。

    目录名按 Case 来源区分：
        AI    -> YYYYMMDD_HHMMSS_CodeBuddy生成_CodeBuddy评分
        Human -> YYYYMMDD_HHMMSS_人工编写_CodeBuddy评分
        Other -> YYYYMMDD_HHMMSS_其他来源_CodeBuddy评分

    如果同一秒内重复触发，则自动追加 _01 / _02，避免覆盖历史结果。
    """
    root = Path(root_dir)
    root.mkdir(
        parents=True,
        exist_ok=True,
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    source_label_map = {
        "AI": "CodeBuddy生成",
        "Human": "人工编写",
        "Other": "其他来源",
    }

    source_label = source_label_map.get(
        str(case_source).strip(),
        "其他来源",
    )

    base_name = (
        f"{timestamp}_{source_label}_CodeBuddy评分"
    )

    run_dir = root / base_name

    suffix = 1
    while run_dir.exists():
        run_dir = root / (
            f"{base_name}_{suffix:02d}"
        )
        suffix += 1

    run_dir.mkdir(
        parents=True,
        exist_ok=False,
    )

    return run_dir


def save_json_file(
    payload: Any,
    path: str | Path,
) -> Path:
    output_path = Path(path)

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with output_path.open(
        "w",
        encoding="utf-8",
    ) as file:
        json.dump(
            payload,
            file,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

    return output_path


def save_evaluation_run_inputs(
    run_dir: Path,
    test_cases: list[dict[str, Any]],
    requirement_map: dict[str, dict[str, Any]],
    enhanced_metadata: dict[str, Any],
    match_rows: list[dict[str, Any]],
    gap_status_map: dict[str, str] | None = None,
    base_requirement_map: dict[str, dict[str, Any]] | None = None,
    base_requirement_metadata: dict[str, Any] | None = None,
    enhanced_requirement_map: dict[str, dict[str, Any]] | None = None,
) -> None:
    """
    保存本次评分使用的输入快照，确保以后能复现：
    - UAT Cases
    - 本次实际上传的 Base / Enhanced Requirement Reference
    - Requirement Matching 结果
    """
    save_json_file(
        test_cases,
        run_dir / "UAT_Cases_CodeBuddy_Generated.json",
    )

    enhanced_requirement_map = (
        enhanced_requirement_map
        or {}
    )

    if enhanced_requirement_map:
        enhanced_payload = {
            "run_id": str(
                enhanced_metadata.get(
                    "run_id",
                    "",
                )
                or ""
            ),
            "stage": str(
                enhanced_metadata.get(
                    "stage",
                    "ai_enhanced",
                )
                or "ai_enhanced"
            ),
            "count": len(
                enhanced_requirement_map
            ),
            "requirements": [
                {
                    key: value
                    for key, value in requirement.items()
                    if key not in (
                        "base_requirement_authority",
                        "evaluation_authority_note",
                    )
                }
                for requirement in enhanced_requirement_map.values()
            ],
        }

        save_json_file(
            enhanced_payload,
            run_dir / "Requirements_Enhanced.json",
        )

    base_requirement_map = (
        base_requirement_map
        or {}
    )
    base_requirement_metadata = (
        base_requirement_metadata
        or {}
    )

    if base_requirement_map:
        base_payload = {
            "run_id": str(
                base_requirement_metadata.get(
                    "run_id",
                    enhanced_metadata.get(
                        "run_id",
                        "",
                    ),
                )
                or ""
            ),
            "stage": str(
                base_requirement_metadata.get(
                    "stage",
                    "base",
                )
                or "base"
            ),
            "count": len(
                base_requirement_map
            ),
            "requirements": list(
                base_requirement_map.values()
            ),
        }

        save_json_file(
            base_payload,
            run_dir / "Requirements_Base.json",
        )

    if match_rows:
        pd.DataFrame(
            match_rows
        ).to_csv(
            run_dir / "Requirement_Matching.csv",
            index=False,
            encoding="utf-8-sig",
        )

    gap_status_map = gap_status_map or {}

    if gap_status_map:
        gap_rows = [
            {
                "Requirement ID": requirement_id,
                "Gap Type": status,
                "Scoring Eligibility": (
                    "N/A - Full Gap"
                    if status == "FULL"
                    else "Eligible"
                ),
            }
            for requirement_id, status in sorted(
                gap_status_map.items()
            )
        ]

        pd.DataFrame(
            gap_rows
        ).to_csv(
            run_dir / "Requirement_Gap_Status.csv",
            index=False,
            encoding="utf-8-sig",
        )

        valid_requirement_payload = {
            "run_id": str(
                enhanced_metadata.get(
                    "run_id",
                    "",
                )
                or ""
            ),
            "stage": "evaluation_valid_evidence",
            "count": sum(
                1
                for status in gap_status_map.values()
                if status != "FULL"
            ),
            "requirements": [
                prepare_requirement_for_scoring(
                    requirement,
                    gap_status_map.get(
                        requirement_id,
                        "VALID",
                    ),
                )
                for requirement_id, requirement in requirement_map.items()
                if gap_status_map.get(
                    requirement_id,
                    "VALID",
                ) != "FULL"
            ],
        }

        save_json_file(
            valid_requirement_payload,
            run_dir / "Requirements_Valid_For_Scoring.json",
        )


def save_evaluation_run_outputs(
    run_dir: Path,
    results: list[dict[str, Any]],
) -> tuple[Path, Path]:
    """
    保存本次评分结果 JSON + CSV。
    """
    json_path = save_results_json(
        results,
        str(
            run_dir / "evaluation_results.json"
        ),
    )

    csv_path = (
        run_dir / "evaluation_summary.csv"
    )

    summary_dataframe(
        results
    ).to_csv(
        csv_path,
        index=False,
        encoding="utf-8-sig",
    )

    return (
        json_path,
        csv_path,
    )


def save_evaluation_run_metadata(
    run_dir: Path,
    *,
    status: str,
    timeout: int,
    batch_size: int,
    max_single_retries: int,
    setting_sources: str,
    model: str | None,
    total_cases: int,
    matched_cases: int,
    scored_cases: int | None = None,
    failed_cases: int | None = None,
    eligible_cases: int | None = None,
    full_gap_na_cases: int | None = None,
    latest_result_path: str = "",
    error: str = "",
) -> Path:
    payload = {
        "saved_at": (
            datetime.now()
            .astimezone()
            .isoformat(
                timespec="seconds"
            )
        ),
        "status": status,
        "folder_name": run_dir.name,
        "timeout_seconds": int(timeout),
        "initial_batch_size": int(
            batch_size
        ),
        "max_single_retries": int(
            max_single_retries
        ),
        "setting_sources": str(
            setting_sources
        ),
        "model": model or "CodeBuddy default",
        "total_cases": int(
            total_cases
        ),
        "matched_cases": int(
            matched_cases
        ),
        "successfully_scored": (
            int(scored_cases)
            if scored_cases is not None
            else None
        ),
        "failed_or_not_scored": (
            int(failed_cases)
            if failed_cases is not None
            else None
        ),
        "eligible_for_scoring": (
            int(eligible_cases)
            if eligible_cases is not None
            else None
        ),
        "full_gap_na": (
            int(full_gap_na_cases)
            if full_gap_na_cases is not None
            else None
        ),
        "latest_result_path": str(
            latest_result_path
            or ""
        ),
        "error": str(
            error
            or ""
        ),
    }

    return save_json_file(
        payload,
        run_dir / "evaluation_run_metadata.json",
    )


def summary_dataframe(
    results: list[dict[str, Any]],
) -> pd.DataFrame:
    rows = []

    for result in results:
        row = {
            "Case ID": result.get(
                "case_id"
            ),
            "Requirement ID": ", ".join(
                result.get(
                    "requirement_ids",
                    [],
                )
            ),
            "Requirement Match": (
                result.get(
                    "requirement_match",
                    "",
                )
            ),
            "Total Score": result.get(
                "total_score"
            ),
            "Max Score": result.get(
                "max_score"
            ),
            "Percentage": result.get(
                "percentage"
            ),
            "Gap Type": result.get(
                "gap_type",
                "",
            ),
            "Status": (
                result.get(
                    "score_status"
                )
                or (
                    "ERROR"
                    if result.get(
                        "error"
                    )
                    else (
                        "SCORED"
                        if isinstance(
                            result.get(
                                "percentage"
                            ),
                            (int, float),
                        )
                        else "NOT_SCORED"
                    )
                )
            ),
            "Not Scored Reason": result.get(
                "not_scored_reason",
                "",
            ),
        }

        for dimension in result.get(
            "dimensions",
            [],
        ):
            name = dimension.get(
                "name"
            )

            score = dimension.get(
                "score"
            )

            max_score = dimension.get(
                "max_score"
            )

            row[name] = (
                f"{score}/{max_score}"
            )

        rows.append(row)

    return pd.DataFrame(rows)


def _render_case_score_reasons(result: dict[str, Any]) -> None:
    """Display only the scorer's recorded rationales; never derive or change scores.

    Existing evaluation_results.json already archives dimensions[].reason. This
    helper only makes those original reasons readable in a collapsed UI panel.
    """
    is_english = st.session_state.get("ui_language", "中文") == "English"
    case_id = str(result.get("case_id") or "UNKNOWN")
    total = result.get("total_score")
    maximum = result.get("max_score", 100)
    percentage = result.get("percentage")
    headline = (f"{case_id} — {total}/{maximum}"
                if total is not None else f"{case_id} — N/A")
    if isinstance(percentage, (int, float)):
        headline += f" ({percentage:.1f}%)"
    st.markdown(f"**{headline}**")
    _case_requirements = result.get("requirement_ids") or []
    if isinstance(_case_requirements, str):
        _case_requirements = [_case_requirements]
    _case_requirements_text = ", ".join(str(item) for item in _case_requirements)
    _match_status = result.get("requirement_match") or "-"
    st.caption(
        f"Requirement ID: {_case_requirements_text or '-'}  |  "
        f"Requirement Match: {_match_status}"
    )

    error = result.get("error")
    not_scored_reason = result.get("not_scored_reason")
    if total is None:
        message = not_scored_reason or error
        if message:
            st.info(_eval_display_scoring_explanation(str(message)))
        else:
            st.info("This case was not scored." if is_english else "这条案例没有有效评分。")
        return

    dimensions = result.get("dimensions") or []
    if not isinstance(dimensions, list) or not dimensions:
        st.info("No dimension-level score reasons were returned."
                if is_english else "本次结果没有返回逐维度评分理由。")
    else:
        st.caption("The explanations below are the original model output, not a new evaluation."
                   if is_english else "以下理由来自本次评分模型的原始结果，不会重新评分或修改分数。")
        reason_fields = ("reason", "scoring_reason", "rationale", "explanation", "justification")
        reasons_found = 0
        for index, dimension in enumerate(dimensions, start=1):
            if not isinstance(dimension, dict):
                continue
            name = str(dimension.get("name") or f"Dimension {index}")
            score = dimension.get("score", "-")
            max_score = dimension.get("max_score", "-")
            st.markdown(f"**{name} — {score}/{max_score}**")
            reason = next((dimension.get(key) for key in reason_fields
                           if dimension.get(key) not in (None, "", [])), None)
            if isinstance(reason, str) and reason.strip():
                st.write(_eval_display_scoring_explanation(reason.strip()))
                reasons_found += 1
            elif isinstance(reason, list) and reason:
                for item in reason:
                    if str(item).strip():
                        st.write("• " + _eval_display_scoring_explanation(str(item)))
                reasons_found += 1
            elif isinstance(reason, dict) and reason:
                st.json(reason, expanded=False)
                reasons_found += 1
            else:
                st.caption("No explanation was returned for this dimension."
                           if is_english else "评分结果未提供该维度的解释，不能仅根据分数推测原因。")
        if reasons_found == 0:
            st.info("The scorer did not return dimension reasons in this run; they cannot be reconstructed from scores alone."
                    if is_english else "这次评分未保存逐维度理由；无法仅凭分数准确还原模型当时的判断。")

    # Existing strengths / weaknesses are genuine scorer feedback, never inferred.
    for field, label_zh, label_en in (
        ("strengths", "✅ 已记录的优点", "✅ Recorded strengths"),
        ("weaknesses", "⚠️ 已记录的不足", "⚠️ Recorded weaknesses"),
        ("recommendations", "💡 已记录的改进建议", "💡 Recorded recommendations"),
    ):
        items = result.get(field) or []
        if not isinstance(items, list) or not items:
            continue
        st.markdown(f"**{label_en if is_english else label_zh}**")
        for item in items:
            st.write("• " + _eval_display_scoring_explanation(str(item)))


def build_unmatched_result(
    case: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    case_id = case_id_of(
        case,
        index,
    )

    requirement_ids = case.get(
        "_evaluation_requirement_ids",
        [],
    )

    missing_ids = case.get(
        "_evaluation_missing_requirement_ids",
        [],
    )

    match_status = case.get(
        "_evaluation_requirement_match",
        "unmatched",
    )

    if not requirement_ids:
        reason = (
            "该 UAT Case 没有可识别的 Requirement ID，"
            "为避免在缺少 Requirement Context 的情况下产生误导性分数，"
            "本次未执行 AI 评分。"
        )
    else:
        reason = (
            "该 UAT Case 引用的 Requirement 未完整匹配。"
            f" Missing Requirement IDs: {missing_ids}。"
            "为避免 Requirement Coverage / Traceability 被错误评分，"
            "本次未执行 AI 评分。"
        )

    return {
        "case_id": case_id,
        "requirement_ids": requirement_ids,
        "requirement_match": match_status,
        "total_score": None,
        "max_score": 100,
        "percentage": None,
        "dimensions": [],
        "strengths": [],
        "weaknesses": [],
        "recommendations": [],
        "gap_type": case.get(
            "_evaluation_gap_type",
            "UNKNOWN",
        ),
        "score_status": "NOT_SCORED_UNMATCHED",
        "not_scored_reason": reason,
        "error": reason,
    }




def build_full_gap_result(
    case: dict[str, Any],
    index: int,
) -> dict[str, Any]:
    case_id = case_id_of(
        case,
        index,
    )

    full_gap_ids = case.get(
        "_evaluation_full_gap_requirement_ids",
        [],
    )

    reason = (
        "该 Case 对应的 Requirement 被识别为 Full Gap："
        + ", ".join(
            full_gap_ids
        )
        + "。关键业务信息不足以形成客观 PASS/FAIL，"
        "因此本次不调用 CodeBuddy 评分，分数记为 N/A，"
        "也不计入 Average Valid Score。"
    )

    return {
        "case_id": case_id,
        "requirement_ids": case.get(
            "_evaluation_requirement_ids",
            [],
        ),
        "requirement_match": case.get(
            "_evaluation_requirement_match",
            "matched",
        ),
        "gap_type": "FULL",
        "score_status": "N/A_FULL_GAP",
        "total_score": None,
        "max_score": 100,
        "percentage": None,
        "dimensions": [],
        "strengths": [],
        "weaknesses": [],
        "recommendations": [],
        "not_scored_reason": reason,
        "error": "",
    }


# ============================================================
# Evaluation-only usage, RMB reference estimates and batch timing
# Only passive log fields are added; CodeBuddy returned cost is immutable.
# ============================================================

_EVAL_USAGE_HISTORY = Path(__file__).resolve().parent / "data" / "output" / "codebuddy_usage.jsonl"
_EVAL_TIMING_HISTORY = Path(__file__).resolve().parent / "data" / "output" / "agent_timing_history.jsonl"
_EVAL_PRICE_SOURCE = "https://cloud.tencent.com/product/tokenhub"
# Tencent Cloud TokenHub, Guangzhou, published API reference yuan/1M tokens.
# (uncached input, output, cached-read input); NOT CodeBuddy's actual invoice.
_EVAL_PRICE_TABLE = {
    "hy4-preview": ("6", "18", "0.3"),
    "kimi-k3": ("20", "100", "2"),
}


def _eval_valid_tokens(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = Decimal(str(value))
        if number >= 0 and number == number.to_integral_value():
            return int(number)
    except (ValueError, TypeError, ArithmeticError):
        pass
    return None


def _eval_usage_cost(record):
    """Single archived CLI call: reference cost only; never overwrite total_cost_usd."""
    model = str(record.get("model_argument") or record.get("model") or "").lower().strip()
    usage = record.get("usage")
    input_tokens = output_tokens = cache_read = None
    if isinstance(usage, dict):
        input_tokens = _eval_valid_tokens(next((usage[k] for k in (
            "input_tokens", "prompt_tokens", "inputTokens") if k in usage), None))
        output_tokens = _eval_valid_tokens(next((usage[k] for k in (
            "output_tokens", "completion_tokens", "outputTokens") if k in usage), None))
        cache_read = _eval_valid_tokens(next((usage[k] for k in (
            "cache_read_input_tokens", "cache_read_tokens", "cached_tokens") if k in usage), 0))
    token_total = (input_tokens + output_tokens
                   if input_tokens is not None and output_tokens is not None else None)
    estimate = {
        "status": "UNAVAILABLE", "currency": "CNY", "estimated_min_cny": None,
        "estimated_max_cny": None, "display": None, "pricing_model": model or None,
        "pricing_source": _EVAL_PRICE_SOURCE, "pricing_as_of": "2026-10-15",
        "pricing_basis": "Tencent Cloud TokenHub Guangzhou reference API tariff; not actual CodeBuddy billing",
    }
    if model not in _EVAL_PRICE_TABLE:
        estimate["note"] = "No matching verified model reference price."
    elif (input_tokens is None or output_tokens is None or cache_read is None
          or cache_read > input_tokens):
        estimate["note"] = "Missing or inconsistent CLI token usage."
    else:
        miss_price, output_price, hit_price = map(Decimal, _EVAL_PRICE_TABLE[model])
        raw = ((input_tokens - cache_read) * miss_price + output_tokens * output_price
               + cache_read * hit_price) / Decimal(1000000)
        value = raw.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
        estimate.update(status="ESTIMATED", estimated_min_cny=float(value),
                        estimated_max_cny=float(value), display=f"¥{value:.6f}",
                        price_cny_per_million={"uncached_input": float(miss_price),
                                               "cached_read": float(hit_price),
                                               "output": float(output_price)})
    tokens = {"input_tokens": input_tokens, "output_tokens": output_tokens,
              "cache_read_input_tokens": cache_read,
              "total_tokens": token_total}
    return tokens, estimate


def _eval_read_jsonl(path, *, offset=0, run_id=None):
    """Read only complete newly appended JSONL lines from this Evaluation Run."""
    try:
        with Path(path).open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            if size < offset:
                return []
            handle.seek(offset)
            raw = handle.read()
        if raw and not raw.endswith(b"\n"):
            raw = raw.rsplit(b"\n", 1)[0] + b"\n" if b"\n" in raw else b""
        result = []
        for line in raw.splitlines():
            try:
                item = json.loads(line.decode("utf-8-sig"))
            except (ValueError, UnicodeError):
                continue
            if isinstance(item, dict) and (run_id is None or
                str(item.get("run_id") or "") == str(run_id)):
                result.append(item)
        return result
    except OSError:
        return []


def _eval_file_size(path):
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0


def _eval_usage_summary(rows):
    token_inputs = 0
    token_outputs = 0
    valid_tokens = 0
    cost_total = Decimal("0")
    priced = 0
    for row in rows:
        tokens, cost = _eval_usage_cost(row)
        if tokens["total_tokens"] is not None:
            token_inputs += tokens["input_tokens"]
            token_outputs += tokens["output_tokens"]
            valid_tokens += 1
        if cost["status"] == "ESTIMATED":
            cost_total += Decimal(str(cost["estimated_min_cny"]))
            priced += 1
    complete = bool(rows) and valid_tokens == len(rows) and priced == len(rows)
    cost_value = (float(cost_total.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP))
                  if priced and complete else None)
    return {
        "call_count_logged": len(rows),
        "token_consumption": {"input_tokens": token_inputs if valid_tokens == len(rows) and rows else None,
                              "output_tokens": token_outputs if valid_tokens == len(rows) and rows else None,
                              "total_tokens": token_inputs + token_outputs if valid_tokens == len(rows) and rows else None},
        "estimated_api_cost_cny": {"status": "ESTIMATED" if complete else "PARTIAL" if priced else "UNAVAILABLE",
                                   "currency": "CNY", "estimated_min_cny": cost_value,
                                   "estimated_max_cny": cost_value,
                                   "pricing_source": _EVAL_PRICE_SOURCE,
                                   "pricing_note": "Reference API pricing, not the CodeBuddy actual charge",
                                   "priced_calls": priced, "total_logged_calls": len(rows)},
    }


def _eval_write_batch_timing(*, run_id, phase, attempt, cases, duration, status, usage_rows):
    """Append passive timing; original scorer results and exceptions stay untouched."""
    try:
        summary = _eval_usage_summary(usage_rows)
        record = {
            "timestamp": datetime.now().astimezone().isoformat(),
            "run_id": str(run_id), "stage": "evaluation_scoring", "phase": phase,
            "attempt_number": attempt, "test_case_count": len(cases),
            "test_case_ids": list(cases), "duration_seconds": round(duration, 4),
            "status": status, "timeout_seconds": None,
            **summary,
        }
        _EVAL_TIMING_HISTORY.parent.mkdir(parents=True, exist_ok=True)
        with _EVAL_TIMING_HISTORY.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception as exc:
        print("[Evaluation Timing] audit unavailable:", exc)


def _eval_enrich_archived_usage(run_dir):
    """Post-process this Run's archived CLI records with reference cost only.

    Keep original usage, duration, model, session, and total_cost_usd (including 0)
    byte-for-byte as JSON values. Never change global Generation usage history.
    """
    path = Path(run_dir) / "codebuddy_usage_run.jsonl"
    if not path.is_file():
        return
    try:
        rows = _eval_read_jsonl(path, run_id=Path(run_dir).name)
        if not rows:
            return
        # capture_run_logs de-duplicates by full JSON text. After adding our
        # estimate, the same historical CLI call can be copied again on manual
        # Retry in its original (unenriched) form. Collapse only exact call IDs.
        by_call = {}
        for index, item in enumerate(rows):
            identity = (item.get("run_id"), item.get("session_id"),
                        item.get("call_number"), item.get("timestamp"))
            if not identity[1] and identity[2] is None:
                identity = ("unidentified", index)
            if identity not in by_call:
                by_call[identity] = item
        rows = list(by_call.values())
        for item in rows:
            item["token_consumption"], item["estimated_api_cost_cny"] = _eval_usage_cost(item)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_text("".join(json.dumps(item, ensure_ascii=False, default=str) + "\n"
                                     for item in rows), encoding="utf-8")
        temporary.replace(path)
    except Exception as exc:
        print("[Evaluation Usage] RMB estimate archive unavailable:", exc)


def _eval_elapsed_widget(placeholder, start_epoch_ms, *, done_seconds=None):
    """Browser-side 1-second clock, also updating during a blocking model call."""
    if done_seconds is not None:
        minutes, seconds = divmod(int(max(0, done_seconds)), 60)
        placeholder.metric(ui_t("已进行时间"), f"{minutes:02d}:{seconds:02d}")
        return
    label = "Elapsed Time" if st.session_state.get("ui_language") == "English" else "已进行时间"
    # The iframe's own timer continues while Python waits for the synchronous CLI.
    import html as _html
    markup = ("<div style='font:14px sans-serif;color:#667085'>" + _html.escape(label)
              + "</div><div id='clock' style='font:600 23px sans-serif;padding-top:3px'>00:00</div>"
              + "<script>const s=" + str(int(start_epoch_ms)) + ";"
              + "function tick(){const n=Math.max(0,Math.floor((Date.now()-s)/1000));"
              + "document.getElementById('clock').textContent="
              + "String(Math.floor(n/60)).padStart(2,'0')+':' + String(n%60).padStart(2,'0');}"
              + "tick();setInterval(tick,1000);</script>")
    with placeholder:
        st.components.v1.html(markup, height=62, scrolling=False)


# ============================================================
# Evaluation Final Excel — presentation/export only.
# Scores, rationales and recommendations are copied verbatim from the
# existing evaluation results; no AI, scoring or rule changes are made.
# ============================================================

def _eval_final_cell(value: Any) -> str | int | float | None:
    """Preserve existing case contents while making them safe for Excel cells."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        try:
            if pd.isna(value):
                return ""
        except (TypeError, ValueError):
            pass
        return value
    if isinstance(value, (list, dict, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    text = str(value)
    # Preserve text rather than evaluating user-supplied UAT content as formula.
    if text.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + text
    return text[:32767]  # Excel's maximum characters per cell.


def _eval_final_case_table(
    cases: list[dict[str, Any]],
    source_bytes: bytes | None = None,
    source_extension: str = "",
) -> tuple[list[str], list[dict[str, Any]]]:
    """Use original uploaded Excel columns when available, including Review Status."""
    if source_bytes and source_extension.lower() in (".xlsx", ".xls"):
        try:
            original_df, _, _ = _read_best_excel_case_table(source_bytes)
            mapped = _detect_case_columns(list(original_df.columns))
            id_column = mapped.get("test_case_id")
            if id_column is not None:
                columns = [str(col) for col in original_df.columns
                           if not str(col).startswith("Unnamed:")]
                rows = []
                for _, record in original_df.iterrows():
                    raw_id = _clean_cell_value(record.get(id_column))
                    if raw_id is None:
                        continue
                    rows.append({name: record.get(name) for name in columns})
                if len(rows) == len(cases) and len({str(row.get(str(id_column))) for row in rows}) == len(rows):
                    return columns, rows
        except (ValueError, OSError, KeyError, ImportError):
            pass
    base = [
        ("Test Case ID", "test_case_id"), ("Requirement ID", "requirement_id"),
        ("Scenario", "scenario"), ("Preconditions", "preconditions"),
        ("Test Data", "test_data"), ("Test Steps", "test_steps"),
        ("Expected Result", "expected_result"), ("Test Type", "test_type"),
        ("Priority", "priority"), ("Review Status", "review_status"),
    ]
    columns = [name for name, _ in base]
    rows = []
    for idx, case in enumerate(cases, start=1):
        rows.append({name: (case_id_of(case, idx) if field == "test_case_id"
                            else requirement_id_of(case) if field == "requirement_id"
                            else case.get(field, case.get(name, "")))
                     for name, field in base})
    return columns, rows


def _eval_final_archive_source(
    run_dir: Path, input_mode: str = "", uploaded_file=None,
    project_path: str = "",
) -> tuple[bytes | None, str]:
    """Capture evaluated source once for faithful Excel columns and retry exports."""
    for extension in (".xlsx", ".xls", ".csv", ".json"):
        stored = run_dir / ("UAT_Original_Source" + extension)
        if stored.is_file():
            return stored.read_bytes(), extension
    raw: bytes | None = None
    extension = ""
    if input_mode == "上传文件" and uploaded_file is not None:
        raw = uploaded_file.getvalue()
        extension = Path(uploaded_file.name).suffix.lower()
    elif input_mode == "项目路径" and project_path:
        project_file = Path(project_path)
        if project_file.is_file():
            raw = project_file.read_bytes()
            extension = project_file.suffix.lower()
    if raw is not None and extension in (".xlsx", ".xls", ".csv", ".json"):
        (run_dir / ("UAT_Original_Source" + extension)).write_bytes(raw)
        return raw, extension
    return None, ""


def _eval_final_layout_parts(value: Any, chars_per_line: int, max_lines: int = 12) -> list[tuple[str, int]]:
    """Split a very long value into continuation rows without deleting text.

    Excel limits row height to 409 points. Merely enabling wrap_text does not
    make a fixed-height row readable. Each original character belongs to
    exactly one output cell, including embedded newlines and spaces.
    """
    import unicodedata
    rendered = _eval_final_cell(value)
    data = "" if rendered is None else str(rendered)
    if not data:
        return [("", 1)]
    output = []
    start = 0
    lines = 1
    occupied = 0
    for idx, char in enumerate(data):
        if char == "\n":
            lines += 1
            occupied = 0
        else:
            width = 2 if unicodedata.east_asian_width(char) in ("F", "W") else (4 if char == "\t" else 1)
            if occupied + width > chars_per_line:
                lines += 1
                occupied = 0
            occupied += width
        if lines > max_lines:
            # Keep the entire literal text, including the character at the
            # boundary, in exactly one of the adjacent continuation cells.
            if idx > start:
                output.append((data[start:idx], max_lines))
                start = idx
                lines = 1
                occupied = (2 if unicodedata.east_asian_width(char) in ("F", "W") else 1)
            else:
                lines = 1
    output.append((data[start:], min(max(lines, 1), max_lines)))
    return output


def _eval_final_readable_fallback(
    output_path: Path, headers: list[str], all_rows: list[list[Any]],
    column_widths: list[int], original_rows: list[dict[str, Any]],
    req_column: str, dimensions: list[str], dimension_columns: dict,
    score_records: list[tuple], language: str,
) -> Path:
    """Use the pre-existing optional Excel dependency when artifact_tool is absent.

    This is a compatibility path for installations running the old requirements.
    It preserves the same bilingual, percentage-only layout and no AI calls.
    """
    from openpyxl import Workbook as _LegacyWorkbook
    from openpyxl.styles import Font as _Font, PatternFill as _Fill, Alignment as _Alignment
    from openpyxl.utils import get_column_letter as _Letter
    from openpyxl.chart import BarChart as _Chart, Reference as _Reference
    zh = language == "zh"
    workbook = _LegacyWorkbook()
    sheet = workbook.active
    sheet.title = "案例评分详情" if zh else "Case Evaluation Details"
    for col, header in enumerate(headers, start=1):
        target = sheet.cell(1, col, header)
        target.fill = _Fill("solid", fgColor="176A72" if (
            "评分原因" in header or "Score Reason" in header) else "17324F")
        target.font = _Font(name="Calibri", size=9, bold=True, color="FFFFFF")
        target.alignment = _Alignment(wrap_text=True, vertical="center")
        sheet.column_dimensions[_Letter(col)].width = column_widths[col-1]
    sheet.row_dimensions[1].height = 41
    sheet.freeze_panes = "C2"
    pct_columns = [i + 1 for i, key in enumerate(headers) if "%" in key]
    for row, values in enumerate(all_rows, start=2):
        for col, value in enumerate(values, start=1):
            cell = sheet.cell(row, col, value)
            cell.font = _Font(name="Calibri", size=9, color="28374A")
            cell.alignment = _Alignment(vertical="top", wrap_text=True)
            if col in pct_columns:
                cell.number_format = '0.0"%"'
            if row % 2 == 1:
                cell.fill = _Fill("solid", fgColor="F3F7FA")
        lines = max((_eval_final_estimate_lines(v, w) for v,w in
                     zip(values,column_widths)), default=1)
        sheet.row_dimensions[row].height = min(405, max(30, 10+14*lines))
    summary = workbook.create_sheet("关键数据" if zh else "Key Metrics")
    for col, width in enumerate([43,20,28,20,23,20,24,20,17,17,17,17], start=1):
        summary.column_dimensions[_Letter(col)].width = width
    summary.merge_cells("A1:H2")
    h = summary["A1"]
    h.value = "UAT Evaluation | 关键指标" if zh else "UAT Evaluation | Key Metrics"
    h.fill = _Fill("solid", fgColor="17324F")
    h.font = _Font(name="Calibri", size=16, bold=True, color="FFFFFF")
    for row in (1,2):
        summary.row_dimensions[row].height = 27
    summary.freeze_panes = "A3"
    good = [float(pct) for _,pct,status in score_records
            if status == "SCORED" and isinstance(pct,(int,float))]
    count = len(original_rows)
    req_ids = set()
    for rec in original_rows:
        req_ids.update(v.strip() for v in str(rec.get(req_column) or "").split(",") if v.strip())
    if zh:
        top = ["上传案例数",count,"成功评分",len(good),"平均得分率 (%)",
               sum(good)/len(good) if good else None,"未评分 / N/A",count-len(good)]
        second = ["最高得分率 (%)",max(good) if good else None,
                  "最低得分率 (%)",min(good) if good else None,
                  "评分成功率 (%)",100*len(good)/count if count else 0,
                  "涉及需求数量",len(req_ids)]
    else:
        top = ["Uploaded Cases",count,"Cases Scored",len(good),"Average Score (%)",
               sum(good)/len(good) if good else None,"Not Scored / N/A",count-len(good)]
        second = ["Highest Score (%)",max(good) if good else None,
                  "Lowest Score (%)",min(good) if good else None,
                  "Scoring Rate (%)",100*len(good)/count if count else 0,
                  "Requirements",len(req_ids)]
    for row, values in ((4,top),(5,second)):
        for col,value in enumerate(values,start=1):
            cell=summary.cell(row,col,value)
            cell.alignment=_Alignment(wrap_text=True,vertical="center")
            if col%2:
                cell.fill=_Fill("solid",fgColor="E5F0F4")
                cell.font=_Font(bold=True,color="17324F",size=10)
            elif col in ((6,) if row==4 else (2,4,6)):
                cell.number_format='0.0"%"'
        summary.row_dimensions[row].height=33
    summary["A8"]="各维度平均得分率" if zh else "Average Score by Dimension"
    dim_head=("评分维度","平均得分率 (%)","已评分案例数") if zh else (
        "Dimension","Avg Score (%)","Scored Cases")
    for col,name in enumerate(dim_head,start=1):summary.cell(9,col,name)
    end=9
    for offset, name in enumerate(dimensions,start=10):
        end=offset
        label=dimension_columns[name][0]
        index=headers.index(label)
        scores=[float(row[index]) for row in all_rows if isinstance(row[index],(int,float))]
        for col,val in enumerate((_eval_final_dimension_name(name,language,{}),
                sum(scores)/len(scores) if scores else None,len(scores)),start=1):
            summary.cell(offset,col,val)
        summary.cell(offset,2).number_format='0.0"%"'
        summary.row_dimensions[offset].height=28
    section=max(end+3,14)
    counts=[sum(90<=x<=100 for x in good),sum(80<=x<90 for x in good),
            sum(70<=x<80 for x in good),sum(x<70 for x in good)]
    for col,label in enumerate(("得分率区间","案例数") if zh else ("Score Range","Cases"),1):
        summary.cell(section,col,label)
    for offset,(label,num) in enumerate(zip(("90–100%","80–<90%","70–<80%",
                         "低于70%" if zh else "Below 70%"),counts),1):
        summary.cell(section+offset,1,label)
        summary.cell(section+offset,2,num)
    summary.cell(section+5,1,"未评分 / N/A / ERROR" if zh else "Not Scored / N/A / ERROR")
    summary.cell(section+5,2,count-len(good))
    head=section+8
    for col,label in enumerate(("Test Case ID", "得分率 (%)" if zh else "Score (%)",
                                "评分状态" if zh else "Status"),1):
        summary.cell(head,col,label)
    for idx,(cid,pct,status) in enumerate(score_records,start=head+1):
        summary.cell(idx,1,cid)
        summary.cell(idx,2,pct if isinstance(pct,(int,float)) else None)
        summary.cell(idx,2).number_format='0.0"%"'
        summary.cell(idx,3,status)
    for row,last in ((9,3),(section,2),(head,3)):
        for col in range(1,last+1):
            cell=summary.cell(row,col)
            cell.fill=_Fill("solid",fgColor="176A72")
            cell.font=_Font(bold=True,color="FFFFFF",size=10)
        summary.row_dimensions[row].height=30
    if len(score_records)>1:
        chart=_Chart()
        chart.type="col"
        chart.title="各 Test Case 得分率 (%)" if zh else "Score by Test Case (%)"
        chart.add_data(_Reference(summary,min_col=2,min_row=head,max_row=head+len(score_records)),
                       titles_from_data=True)
        chart.set_categories(_Reference(summary,min_col=1,min_row=head+1,
                                        max_row=head+len(score_records)))
        summary.add_chart(chart,f"E{head}")
    output_path.parent.mkdir(parents=True,exist_ok=True)
    workbook.save(output_path)
    return output_path


def _eval_final_estimate_lines(value: Any, column_width: float) -> int:
    """Estimate Excel/WPS wrapped lines; count full-width CJK as two letters.

    Intentionally leave some spare room for word-wrap and varied fonts. This
    changes display geometry only and does not insert/alter the original text.
    """
    import unicodedata
    text = _eval_final_cell(value)
    if text is None or text == "":
        return 1
    if not isinstance(text, str):
        text = str(text)
    # Excel column width is based on a standard character cell; reserve 18%
    # for padding, word boundaries, and rendering differences across WPS/Excel.
    capacity = max(6, int(float(column_width) * 0.82))
    lines = 0
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        used = 0
        lines += 1
        for char in paragraph:
            w = (2 if unicodedata.east_asian_width(char) in ("F", "W") else
                 4 if char == "\t" else 1)
            if used + w > capacity:
                lines += 1
                used = 0
            used += w
    return max(1, lines)


# This report version requires actual translation of Case content and scoring prose,
# not just bilingual column headers. Older archives lack the marker and are rebuilt.
_EVAL_FINAL_LANGUAGE_EXPORT_VERSION = "bidirectional_text_v4_no_placeholders"
_EVAL_FINAL_LANGUAGE_EXPORT_MARKER = ".evaluation_final_language_export_version"
_EVAL_FINAL_CJK = re.compile(r"[\u3400-\u9fff]")
_EVAL_FINAL_WORDS = re.compile(r"[A-Za-z]{3,}")
_EVAL_FINAL_PROTECTED = re.compile(
    r"(?<![\w])(?:REQ-\d+|AI-TC-\d+|TC-[A-Z0-9-]+|"
    r"US-[A-Z0-9-]+|BR-[A-Z0-9-]+|TS-[A-Z0-9-]+|"
    r"AC\d+(?:[–-]AC?\d+)?|SUCCESSFUL|PENDING|FAILED|REVERSED|REFUNDED|"
    r"(?:₦|¥|\$|€)\s*[\d,]+(?:\.\d+)?)(?![\w])",
    re.IGNORECASE,
)
_EVAL_FINAL_VALUE_TRANSLATIONS = {
    "positive": ("正向测试", "Positive"),
    "negative": ("负向测试", "Negative"),
    "boundary": ("边界测试", "Boundary"),
    "high": ("高", "High"),
    "medium": ("中", "Medium"),
    "low": ("低", "Low"),
    "functional": ("功能测试", "Functional"),
    "database": ("数据库", "Database"),
    "security": ("安全测试", "Security"),
    "api": ("API", "API"),
    "audit": ("审计", "Audit"),
    "critical": ("严重", "Critical"),
}


def _eval_final_translation_needed(text: str, language: str) -> bool:
    if language == "en":
        return bool(_EVAL_FINAL_CJK.search(text))
    # English prose must be translated even when a Case mixes Chinese and English.
    words = [x.lower() for x in _EVAL_FINAL_WORDS.findall(text)]
    # Uppercase machine-status values are preserved at export time. Lowercase
    # status words in natural language are not technical codes and must be
    # translated, even when they are the only English words on a line.
    technical = {"uat", "api", "req", "ac", "json", "csv", "sql", "id"}
    return sum(x not in technical for x in words) >= 1


def _eval_final_translate_with_offline(text: str, language: str) -> str:
    """Translate Excel-only prose via shared Argos language-pack management.

    Only used in Excel reporting. This never changes source cases, scores or
    original UI translation, and needs no CodeBuddy / remote translation API.
    """
    from src.utils.offline_translator import translate_report_text

    src, dst = ("en", "zh") if language == "zh" else ("zh", "en")
    translated = translate_report_text(text, src, dst)
    if (not isinstance(translated, str) or not translated.strip()
            or translated.strip() == text.strip()
            or (language == "zh" and not _EVAL_FINAL_CJK.search(translated))
            or (language == "en" and _EVAL_FINAL_CJK.search(translated))):
        raise RuntimeError(
            f"Argos {src}→{dst} 已执行但没有产生有效的目标语言文本。"
            "请检查离线语言包的安装状态和翻译输入。"
        )
    return translated.strip()


def _eval_final_export_text(value: Any, language: str, cache: dict) -> str:
    """Translate ALL natural-language Excel fields to the chosen output language.

    Applies to uploaded Case text (both source languages), dimension reasons,
    strengths, weaknesses, recommendations, and legacy archived runs. Original
    Case identifiers, machine tokens, structured JSON test data and scores stay
    intact. Translation remains presentation-only with no further scoring.
    """
    raw = _eval_final_cell(value)
    text = "" if raw is None else str(raw)
    if not text.strip():
        return ""
    key = (language, text)
    if key in cache:
        return cache[key]

    # Structured test fixtures are data, not prose. Keep JSON keys and IDs intact.
    try:
        decoded = json.loads(text)
        if isinstance(decoded, (dict, list)):
            cache[key] = text
            return text
    except (ValueError, TypeError):
        pass

    normalized = text.strip()
    # Exact categorical metadata can be translated without invoking a package.
    lower = normalized.lower()
    if lower in _EVAL_FINAL_VALUE_TRANSLATIONS:
        selected = _EVAL_FINAL_VALUE_TRANSLATIONS[lower][0 if language == "zh" else 1]
        cache[key] = selected
        return selected
    if language == "en":
        for zh, en in _EVAL_FINAL_VALUE_TRANSLATIONS.values():
            if normalized == zh:
                cache[key] = en
                return en
    else:
        for zh, en in _EVAL_FINAL_VALUE_TRANSLATIONS.values():
            if normalized == en:
                cache[key] = zh
                return zh

    # Preserve numbered steps, bullets and literal newlines. Translate the
    # substantive text only; keep requirement IDs, ACs and status tokens stable.
    lines = []
    for line in text.split("\n"):
        if not line.strip() or not _eval_final_translation_needed(line, language):
            lines.append(line)
            continue
        prefix_match = re.match(r"^(\s*(?:(?:\d+[.)]|[•*\-])\s+))", line)
        prefix = prefix_match.group(0) if prefix_match else ""
        body = line[len(prefix):]
        # Protect business IDs without any placeholder substitution.  Split
        # the ORIGINAL source into prose and literal identifiers, translate only
        # prose spans and concatenate untouched identifiers in their original
        # positions.  This is independent of Argos tokenization and works even
        # when the installed offline_translator.py is an earlier compatible one.
        translated_parts = []
        cursor = 0
        did_translate = False

        def add_prose(part):
            nonlocal did_translate
            needs_translation = _eval_final_translation_needed(part, language)
            # These are ordinary lowercase words, never the literal uppercase
            # transaction-state codes protected above. Translate even a short
            # fragment such as " failed" after a protected Requirement ID.
            if (language == "zh" and not needs_translation
                    and re.search(r"\b(?:failed|pending|reversed|refunded|successful)\b", part)):
                needs_translation = True
            if not part or not needs_translation:
                translated_parts.append(part)
                return
            # Preserve whitespace surrounding the prose fragment explicitly:
            # sentence fragment translation APIs often strip it.
            match = re.fullmatch(r"(\s*)(.*?)(\s*)", part, flags=re.DOTALL)
            leading, substantive, trailing = match.groups()
            if not substantive:
                translated_parts.append(part)
                return
            from src.utils.offline_translator import translate_report_text
            src, dst = ("en", "zh") if language == "zh" else ("zh", "en")
            converted = translate_report_text(substantive, src, dst)
            if not isinstance(converted, str) or not converted.strip():
                raise RuntimeError(f"Argos {src}→{dst} 返回空译文，无法生成 Excel。")
            translated_parts.append(leading + converted.strip() + trailing)
            did_translate = True

        for protected_match in _EVAL_FINAL_PROTECTED.finditer(body):
            literal = protected_match.group(0)
            # Lowercase words in natural prose ("failed", "pending" etc.) are
            # not machine-status constants and must remain translatable.
            if (literal.upper() in {"SUCCESSFUL", "PENDING", "FAILED", "REVERSED", "REFUNDED"}
                    and literal != literal.upper()):
                continue
            add_prose(body[cursor:protected_match.start()])
            translated_parts.append(literal)
            cursor = protected_match.end()
        add_prose(body[cursor:])
        translated = "".join(translated_parts)
        # Check only if actual natural-language translation was required.
        # Status-only / identifier-only values may validly contain no Chinese.
        if did_translate and language == "zh" and not _EVAL_FINAL_CJK.search(translated):
            raise RuntimeError("中文版 Excel 中有英文说明未翻译，请检查离线翻译模型。")
        if did_translate and language == "en" and _EVAL_FINAL_CJK.search(translated):
            raise RuntimeError("英文版 Excel 中有中文说明未翻译，请检查离线翻译模型。")
        lines.append(prefix + translated)
    cache[key] = "\n".join(lines)
    return cache[key]


def _eval_final_header(original_header: str, language: str, cache: dict) -> str:
    """Translate familiar UAT headers while retaining their original ordering."""
    known = {
        "testcaseid": ("测试案例编号", "Test Case ID"),
        "caseid": ("测试案例编号", "Test Case ID"),
        "requirementid": ("需求编号", "Requirement ID"),
        "scenario": ("测试场景", "Scenario"),
        "preconditions": ("前置条件", "Preconditions"),
        "testdata": ("测试数据", "Test Data"),
        "teststeps": ("测试步骤", "Test Steps"),
        "expectedresult": ("预期结果", "Expected Result"),
        "testtype": ("测试类型", "Test Type"),
        "priority": ("优先级", "Priority"),
        "reviewstatus": ("审核状态", "Review Status"),
    }
    normalized = _normalize_header_name(original_header)
    if normalized in known:
        return known[normalized][0 if language == "zh" else 1]
    return _eval_final_export_text(original_header, language, cache)


def _eval_final_dimension_name(original_name: str, language: str, cache: dict) -> str:
    names = {
        "Requirement Alignment and Scenario Coverage": "需求一致性与场景覆盖",
        "Test Steps Quality": "测试步骤质量",
        "Expected Result Quality": "预期结果质量",
        "Preconditions and Test Data": "前置条件与测试数据",
        "Traceability": "需求可追溯性",
        "Clarity and Consistency": "清晰度与一致性",
    }
    if language == "zh":
        return names.get(original_name) or _eval_final_export_text(original_name, language, cache)
    return original_name


def _eval_final_horizontal_report_data(
    cases: list[dict[str, Any]], results: list[dict[str, Any]],
    *, language: str = "zh", source_bytes: bytes | None = None,
    source_extension: str = "",
):
    """One Case per row: only percentage scores + unabridged model explanations.

    Prose is translated solely for Excel presentation; the archived scorer
    results, test case originals, rubrics and dimensions remain unchanged.
    """
    original_columns, original_rows = _eval_final_case_table(
        cases, source_bytes=source_bytes, source_extension=source_extension
    )
    cache = {}
    translated_columns = [_eval_final_header(str(col), language, cache)
                          for col in original_columns]
    by_id = {str(item.get("case_id") or "").strip(): item
             for item in results if isinstance(item, dict)}
    id_column = next((key for key in original_columns
                      if _normalize_header_name(key) in
                      _NORMALIZED_CASE_COLUMN_ALIASES["test_case_id"]), "Test Case ID")
    req_column = next((key for key in original_columns
                       if _normalize_header_name(key) in
                       _NORMALIZED_CASE_COLUMN_ALIASES["requirement_id"]), "Requirement ID")
    dimensions = []
    for result in results:
        if not isinstance(result, dict):
            continue
        for dim in result.get("dimensions", []) or []:
            if isinstance(dim, dict):
                name = str(dim.get("name") or "").strip()
                if name and name not in dimensions:
                    dimensions.append(name)
    dim_labels = {d: _eval_final_dimension_name(d, language, cache) for d in dimensions}
    if language == "zh":
        extras = ["总得分率 (%)", "评分状态", "需求匹配", "Requirement Gap", "未评分原因", "评分规则版本"]
        suffixes = ("得分率 (%)", "评分原因")
        tail = ["优点", "不足", "修改建议"]
    else:
        extras = ["Overall Score (%)", "Score Status", "Requirement Match", "Requirement Gap",
                  "Not Scored Reason", "Rubric Version"]
        suffixes = ("Score (%)", "Score Reason")
        tail = ["Strengths", "Weaknesses", "Recommendations"]
    dim_colnames = {d: (f"{dim_labels[d]}｜{suffixes[0]}",
                         f"{dim_labels[d]}｜{suffixes[1]}") for d in dimensions}
    headers = translated_columns + extras
    for d in dimensions:
        headers.extend(dim_colnames[d])
    headers.extend(tail)
    pct_indices = [headers.index(extras[0])]
    pct_indices += [headers.index(dim_colnames[d][0]) for d in dimensions]
    rows = []
    score_records = []
    for index, original in enumerate(original_rows, start=1):
        fallback = cases[index - 1] if index <= len(cases) else {}
        case_id = str(original.get(id_column) or case_id_of(fallback, index)).strip()
        result = by_id.get(case_id, {})
        status = str(result.get("score_status") or (
            "SCORED" if isinstance(result.get("percentage"), (float, int)) else "NOT_SCORED"))
        pct = result.get("percentage")
        row = []
        for col in original_columns:
            value = _eval_final_cell(original.get(col))
            norm = _normalize_header_name(col)
            # Stable metadata is copied exactly; descriptive business prose is translated.
            if (norm in _NORMALIZED_CASE_COLUMN_ALIASES["test_case_id"]
                or norm in _NORMALIZED_CASE_COLUMN_ALIASES["requirement_id"]):
                row.append(value)
            elif isinstance(value, str):
                row.append(_eval_final_export_text(value, language, cache))
            else:
                row.append(value)
        row.extend([
            pct if isinstance(pct, (int, float)) else None,
            status, result.get("requirement_match", ""), result.get("gap_type", ""),
            _eval_final_export_text(result.get("not_scored_reason") or result.get("error") or "",
                                    language, cache),
            result.get("evaluation_rubric_version") or "",
        ])
        by_dimension = {str(d.get("name") or ""): d
                        for d in result.get("dimensions", []) or [] if isinstance(d, dict)}
        for d in dimensions:
            dim = by_dimension.get(d, {})
            ds, maximum = dim.get("score"), dim.get("max_score")
            ratio = (round(float(ds) / float(maximum) * 100, 4)
                     if isinstance(ds, (int, float)) and isinstance(maximum, (int, float))
                     and maximum > 0 else None)
            reason = next((dim.get(key) for key in (
                "reason", "scoring_reason", "rationale", "explanation", "justification"
            ) if dim.get(key)), "")
            row.extend([ratio, _eval_final_export_text(reason, language, cache)])
        for field in ("strengths", "weaknesses", "recommendations"):
            points = result.get(field) or []
            if not isinstance(points, list):
                points = [points]
            row.append("\n".join("• " + _eval_final_export_text(item, language, cache)
                                 for item in points if str(item).strip()))
        rows.append(row)
        score_records.append((case_id, pct, status))
    return (headers, rows, original_rows, req_column, dimensions, dim_colnames,
            score_records, pct_indices, extras, language)


def _eval_final_horizontal_column_widths(headers: list[str], rows: list[list[Any]]) -> list[int]:
    """Compact non-excessive widths; widths expand only for unusually long content."""
    result = []
    for index, name in enumerate(headers):
        normalized = _normalize_header_name(name)
        if normalized in _NORMALIZED_CASE_COLUMN_ALIASES["test_case_id"]:
            width = 18
        elif normalized in _NORMALIZED_CASE_COLUMN_ALIASES["requirement_id"]:
            width = 18
        elif any(token in normalized for token in ("scenario", "测试场景")):
            width = 31
        elif any(token in normalized for token in ("preconditions", "前置条件")):
            width = 34
        elif any(token in normalized for token in ("testdata", "测试数据")):
            width = 24
        elif any(token in normalized for token in ("teststeps", "测试步骤")):
            width = 38
        elif any(token in normalized for token in ("expectedresult", "预期结果")):
            width = 38
        elif "评分原因" in name or "Score Reason" in name:
            width = 40
        elif name in ("优点", "不足", "修改建议", "未评分原因",
                      "Strengths", "Weaknesses", "Recommendations", "Not Scored Reason"):
            width = 40
        elif "%" in name:
            width = 16
        else:
            width = 17
        # Excel has a 409pt maximum row height. Expand only if 24+ wrapped
        # lines would otherwise hide content; keep ordinary columns narrow.
        longest = max((_eval_final_estimate_lines(row[index], width) for row in rows), default=1)
        if longest > 23 and width >= 24:
            width = min(86, max(width, int(width * longest / 22)))
        result.append(width)
    return result


def _eval_final_create_excel(
    output_path: Path, cases: list[dict[str, Any]], results: list[dict[str, Any]],
    *, source_bytes: bytes | None = None, source_extension: str = "", language: str = "zh",
) -> Path:
    """Export two-sheet compact horizontal bilingual report, no new AI calls."""
    (headers, rows, original_rows, req_column, dims, dim_cols, score_records,
     percent_indices, extras, lang) = _eval_final_horizontal_report_data(
        cases, results, language=language, source_bytes=source_bytes,
        source_extension=source_extension,
    )
    zh = (language == "zh")
    widths = _eval_final_horizontal_column_widths(headers, rows)
    try:
        from artifact_tool import Workbook, SpreadsheetFile
    except ImportError:
        return _eval_final_readable_fallback(
            output_path, headers, rows, widths, original_rows,
            req_column, dims, dim_cols, score_records, language,
        )
    book = Workbook.create()
    detail = book.worksheets.add("案例评分详情" if zh else "Case Evaluation Details")
    detail.get_range_by_indexes(0, 0, 1, len(headers)).values = [headers]
    if rows:
        detail.get_range_by_indexes(1, 0, len(rows), len(headers)).values = rows
    detail.get_range_by_indexes(0, 0, 1, len(headers)).format = {
        "fill": "#17324F", "font": {"bold": True, "color": "#FFFFFF", "size": 9},
        "row_height": 41, "vertical_alignment": "center", "wrap_text": True,
    }
    detail.freeze_panes.freeze_rows(1)
    if rows:
        detail.get_range_by_indexes(1, 0, len(rows), len(headers)).format = {
            "wrap_text": True, "vertical_alignment": "top",
            "font": {"size": 9, "color": "#28374A"},
        }
    for j, (name, width) in enumerate(zip(headers, widths)):
        detail.get_range_by_indexes(0, j, 1, 1).format.column_width = width
        if "评分原因" in name or "Score Reason" in name:
            detail.get_range_by_indexes(0, j, 1, 1).format.fill = "#166D78"
        elif name in ("优点", "不足", "修改建议", "Strengths", "Weaknesses", "Recommendations"):
            detail.get_range_by_indexes(0, j, 1, 1).format.fill = "#32647D"
    for row_index, row in enumerate(rows, start=1):
        needed = max(_eval_final_estimate_lines(value, width)
                     for value, width in zip(row, widths))
        height = min(405, max(30, 10 + needed * 14.0))
        target = detail.get_range_by_indexes(row_index, 0, 1, len(headers))
        target.format.row_height = height
        if row_index % 2 == 0:
            target.format.fill = "#F3F7FA"
    for j in percent_indices:
        if rows:
            detail.get_range_by_indexes(1, j, len(rows), 1).set_number_format('0.0"%"')

    stats = book.worksheets.add("关键数据" if zh else "Key Metrics")
    for letter, width in {"A": 43, "B": 20, "C": 28, "D": 20,
                          "E": 23, "F": 20, "G": 24, "H": 20,
                          "I": 17, "J": 17, "K": 17, "L": 17}.items():
        stats.get_range(f"{letter}:{letter}").format.column_width = width
    stats.merge_cells("A1:H2")
    stats.get_range("A1").values = [["UAT Evaluation  |  关键指标" if zh
                                     else "UAT Evaluation  |  Key Metrics"]]
    stats.get_range("A1:H2").format = {
        "fill": "#17324F", "font": {"bold": True, "color": "#FFFFFF", "size": 17},
        "row_height": 27, "vertical_alignment": "center",
    }
    stats.freeze_panes.freeze_rows(2)
    count = len(original_rows)
    valid = [float(p) for _, p, status in score_records
             if status == "SCORED" and isinstance(p, (int, float))]
    req_ids = set()
    for row in original_rows:
        value = str(row.get(req_column) or "")
        req_ids.update(x.strip() for x in value.split(",") if x.strip())
    if zh:
        kpis = ["上传案例数", count, "成功评分", len(valid), "平均得分率 (%)",
                (sum(valid) / len(valid) if valid else None), "未评分 / N/A", count-len(valid)]
        kpis2 = ["最高得分率 (%)", max(valid) if valid else None,
                 "最低得分率 (%)", min(valid) if valid else None,
                 "评分成功率 (%)", 100*len(valid)/count if count else 0,
                 "涉及需求数量", len(req_ids)]
    else:
        kpis = ["Uploaded Cases", count, "Cases Scored", len(valid), "Average Score (%)",
                (sum(valid) / len(valid) if valid else None), "Not Scored / N/A", count-len(valid)]
        kpis2 = ["Highest Score (%)", max(valid) if valid else None,
                 "Lowest Score (%)", min(valid) if valid else None,
                 "Scoring Rate (%)", 100*len(valid)/count if count else 0,
                 "Requirements", len(req_ids)]
    stats.get_range("A4:H4").values = [kpis]
    stats.get_range("A5:H5").values = [kpis2]
    stats.get_range("A4:H5").format.row_height = 33
    for addr in ("A4", "C4", "E4", "G4", "A5", "C5", "E5", "G5"):
        stats.get_range(addr).format = {
            "fill": "#E5F0F4", "font": {"bold": True, "color": "#17324F", "size": 10},
            "vertical_alignment": "center", "wrap_text": True,
        }
    for addr in ("F4", "B5", "D5", "F5"):
        stats.get_range(addr).set_number_format('0.0"%"')

    stats.merge_cells("A8:C8")
    stats.get_range("A8").values = [["各维度平均得分率" if zh else "Average Score by Dimension"]]
    stats.get_range("A8:C8").format = {
        "fill": "#E5F0F4", "font": {"bold": True, "color": "#17324F"},
        "row_height": 30,
    }
    stats.get_range("A9:C9").values = [[
        "评分维度" if zh else "Dimension", "平均得分率 (%)" if zh else "Avg Score (%)",
        "已评分案例数" if zh else "Scored Cases",
    ]]
    dimension_end = 9
    for row_number, name in enumerate(dims, start=10):
        dimension_end = row_number
        pct_name = dim_cols[name][0]
        index = headers.index(pct_name)
        points = [float(row[index]) for row in rows if isinstance(row[index], (int, float))]
        stats.get_range(f"A{row_number}:C{row_number}").values = [[
            _eval_final_dimension_name(name, language, {}),
            sum(points) / len(points) if points else None,
            len(points),
        ]]
        stats.get_range(f"B{row_number}").set_number_format('0.0"%"')
        stats.get_range(f"A{row_number}:C{row_number}").format.row_height = 28

    section = max(dimension_end + 3, 14)
    stats.get_range(f"A{section}:B{section}").values = [[
        "得分率区间" if zh else "Score Range", "案例数" if zh else "Cases",
    ]]
    intervals = ((90, 100, True), (80, 90, False), (70, 80, False), (0, 70, False))
    range_names = (["90–100%", "80–<90%", "70–<80%", "低于70%"] if zh
                   else ["90–100%", "80–<90%", "70–<80%", "Below 70%"])
    for offset, ((lower, upper, inclusive), name) in enumerate(zip(intervals, range_names), start=1):
        amount = sum((lower <= value <= upper if inclusive else lower <= value < upper)
                     for value in valid)
        stats.get_range(f"A{section+offset}:B{section+offset}").values = [[name, amount]]
    stats.get_range(f"A{section+5}:B{section+5}").values = [[
        "未评分 / N/A / ERROR" if zh else "Not Scored / N/A / ERROR",
        count - len(valid),
    ]]
    case_header = section + 8
    stats.get_range(f"A{case_header}:C{case_header}").values = [[
        "Test Case ID", "得分率 (%)" if zh else "Score (%)",
        "评分状态" if zh else "Status",
    ]]
    if score_records:
        stats.get_range_by_indexes(case_header, 0, len(score_records), 3).values = [
            [cid, pct if isinstance(pct, (int, float)) else None, status]
            for cid, pct, status in score_records
        ]
        stats.get_range(f"B{case_header+1}:B{case_header+len(score_records)}").set_number_format('0.0"%"')
    for heading in ("A9:C9", f"A{section}:B{section}", f"A{case_header}:C{case_header}"):
        stats.get_range(heading).format = {
            "fill": "#176A72", "font": {"color": "#FFFFFF", "bold": True, "size": 10},
            "row_height": 30, "wrap_text": True, "vertical_alignment": "center",
        }
    if len(score_records) >= 2:
        try:
            chart = stats.charts.add("bar", {
                "title": "各 Test Case 得分率 (%)" if zh else "Score by Test Case (%)",
                "has_legend": False,
            })
            chart.bar_options.direction = "column"
            series = chart.series.add("得分率" if zh else "Score")
            end = case_header + len(score_records)
            series.category_formula = f"'{stats.name}'!$A${case_header+1}:$A${end}"
            series.formula = f"'{stats.name}'!$B${case_header+1}:$B${end}"
            chart.set_position(f"E{case_header}", f"L{case_header+16}")
        except (AttributeError, ValueError, TypeError):
            pass
    output_path.parent.mkdir(parents=True, exist_ok=True)
    SpreadsheetFile.export_xlsx(book).save(str(output_path))
    return output_path


def _eval_final_archive_report(
    run_dir: Path, cases: list[dict[str, Any]], results: list[dict[str, Any]],
    *, input_mode: str = "", uploaded_file=None, project_path: str = "",
) -> Path | None:
    """Archive BOTH languages, then preserve the old English file for compatibility."""
    # Existing per-language download markers refer to the PREVIOUS scores.
    # Invalidate them before rebuilding the report after a scoring/retry run.
    for _lang in ("zh", "en"):
        (run_dir / f".evaluation_final_{_lang}_version").unlink(missing_ok=True)
    try:
        from shutil import copyfile
        raw, ext = _eval_final_archive_source(
            run_dir, input_mode=input_mode, uploaded_file=uploaded_file,
            project_path=project_path,
        )
        # Build both target languages before replacing either of the two saved
        # files, so a missing translation pack cannot corrupt old archives.
        tmp_zh = run_dir / "_evaluation_final_translating_中文.xlsx"
        tmp_en = run_dir / "_evaluation_final_translating_English.xlsx"
        _eval_final_create_excel(
            tmp_zh, cases, results,
            source_bytes=raw, source_extension=ext, language="zh",
        )
        _eval_final_create_excel(
            tmp_en, cases, results,
            source_bytes=raw, source_extension=ext, language="en",
        )
        zh_path = run_dir / "evaluation_final_中文.xlsx"
        en_path = run_dir / "evaluation_final_English.xlsx"
        tmp_zh.replace(zh_path)
        tmp_en.replace(en_path)
        copyfile(en_path, run_dir / "evaluation_final.xlsx")
        (run_dir / _EVAL_FINAL_LANGUAGE_EXPORT_MARKER).write_text(
            _EVAL_FINAL_LANGUAGE_EXPORT_VERSION, encoding="utf-8")
        for _lang in ("zh", "en"):
            (run_dir / f".evaluation_final_{_lang}_version").write_text(
                _EVAL_FINAL_LANGUAGE_EXPORT_VERSION, encoding="utf-8")
        (run_dir / ".evaluation_final_export_error.txt").unlink(missing_ok=True)
        return en_path
    except Exception as exc:
        import traceback
        # Report-only diagnosis; never edit scoring JSON or any test case.
        try:
            (run_dir / ".evaluation_final_export_error.txt").write_text(
                f"{type(exc).__name__}: {exc}", encoding="utf-8")
        except OSError:
            pass
        traceback.print_exc()
        for filename in ("_evaluation_final_translating_中文.xlsx",
                         "_evaluation_final_translating_English.xlsx"):
            try:
                (run_dir / filename).unlink(missing_ok=True)
            except OSError:
                pass
        try:
            (run_dir / _EVAL_FINAL_LANGUAGE_EXPORT_MARKER).unlink(missing_ok=True)
        except OSError:
            pass
        print("[Evaluation Final Excel] Export unavailable:", exc)
        return None


# ============================================================
# Resilient Evaluation Helpers
# ============================================================

def build_scoring_service(
    *,
    timeout: int,
    rules_path: str,
    setting_sources: str,
    model: str | None,
    batch_size: int,
) -> UATScoringService:
    """
    每次调用都新建 UATScoringService。

    这样 Normal / Split Retry / Single Retry 不复用失败会话，
    避免上一轮 StructuredOutput 错误、reasoning 或 transcript
    持续膨胀到下一轮。
    """

    return UATScoringService(
        timeout=int(timeout),
        rules_path=rules_path,
        setting_sources=setting_sources,
        model=model,
        batch_size=max(
            1,
            int(batch_size),
        ),
    )


def build_evaluation_error_result(
    case: dict[str, Any],
    index: int,
    message: str,
) -> dict[str, Any]:
    case_id = case_id_of(
        case,
        index,
    )

    return {
        "case_id": case_id,
        "requirement_ids": case.get(
            "_evaluation_requirement_ids",
            [],
        ),
        "requirement_match": case.get(
            "_evaluation_requirement_match",
            "unknown",
        ),
        "total_score": None,
        "max_score": 100,
        "percentage": None,
        "dimensions": [],
        "strengths": [],
        "weaknesses": [],
        "recommendations": [],
        "gap_type": case.get(
            "_evaluation_gap_type",
            "UNKNOWN",
        ),
        "score_status": "ERROR",
        "not_scored_reason": "",
        "error": str(
            message
            or "评分失败，未获得有效结果。"
        ),
    }


def score_cases_resilient(
    cases: list[dict[str, Any]],
    *,
    timeout: int,
    rules_path: str,
    setting_sources: str,
    model: str | None,
    initial_batch_size: int = 10,
    max_single_retries: int = 2,
    progress_callback=None,
    evaluation_run_id: str = "",
) -> list[dict[str, Any]]:
    """
    自适应评分：
    1. Normal Batch 由 Prompt-aware Planner 自适应装入，最多 10 条；
    2. 先保留当前调用已经成功返回的 Case；
    3. 只对 missing / error Case 继续处理；
    4. 多 Case 失败自动拆半，例如 10 -> 5+5 -> 2+3；
    5. 单 Case 最后允许有限次数全新会话 Retry；
    6. 每个真实尝试都新建 ScoringService，避免失败会话上下文膨胀。

    注意：
    - 不会重新评分已经成功的 Case；
    - 不会无限 Retry；
    - UATScoringService 内部若已经做过恢复，这里只处理仍然失败的结果。
    """

    normalized_cases = list(
        cases
        or []
    )

    if not normalized_cases:
        return []

    initial_batch_size = max(
        1,
        min(
            int(
                initial_batch_size
                or 1
            ),
            10,
        ),
    )

    max_single_retries = max(
        0,
        min(
            int(
                max_single_retries
                or 0
            ),
            3,
        ),
    )

    indexed_cases = list(
        enumerate(
            normalized_cases,
            start=1,
        )
    )

    case_by_id: dict[
        str,
        tuple[int, dict[str, Any]],
    ] = {}

    ordered_case_ids: list[str] = []

    for original_index, case in indexed_cases:
        case_id = case_id_of(
            case,
            original_index,
        )

        case_by_id[
            case_id
        ] = (
            original_index,
            case,
        )

        ordered_case_ids.append(
            case_id
        )

    final_by_id: dict[
        str,
        dict[str, Any],
    ] = {}

    last_error_by_id: dict[
        str,
        dict[str, Any],
    ] = {}

    single_retry_count: dict[
        str,
        int,
    ] = {}

    total_count = len(
        normalized_cases
    )

    attempt_counter = 0

    def notify(
        label: str,
    ) -> None:

        if progress_callback is None:
            return

        try:
            progress_callback(
                len(final_by_id),
                total_count,
                label,
            )
        except Exception:
            pass

    def run_group(
        group: list[
            tuple[
                int,
                dict[str, Any],
            ]
        ],
        phase: str,
    ) -> None:
        nonlocal attempt_counter

        if not group:
            return

        # 已经成功完成的 Case 永远不重新调用模型。
        group = [
            (
                original_index,
                case,
            )
            for (
                original_index,
                case
            ) in group
            if case_id_of(
                case,
                original_index,
            )
            not in final_by_id
        ]

        if not group:
            return

        attempt_counter += 1

        group_cases = [
            case
            for _, case in group
        ]

        group_ids = [
            case_id_of(
                case,
                original_index,
            )
            for (
                original_index,
                case
            ) in group
        ]

        notify(
            f"{phase} | Attempt {attempt_counter} | "
            f"{len(group)} case(s): "
            + ", ".join(
                group_ids
            )
        )

        scorer = build_scoring_service(
            timeout=timeout,
            rules_path=rules_path,
            setting_sources=setting_sources,
            model=model,
            batch_size=len(
                group_cases
            ),
        )
        # Audit-only, per-client: no global environment mutation or prompt change.
        scorer.client.audit_run_id = str(evaluation_run_id or "")

        _eval_attempt_start = time.perf_counter()
        _eval_usage_start = _eval_file_size(_EVAL_USAGE_HISTORY)
        batch_exception = None
        batch_results: list[
            dict[str, Any]
        ] = []

        try:
            raw_results = scorer.score_cases(
                group_cases,
                progress_callback=None,
                batch_size=len(
                    group_cases
                ),
            )

            if isinstance(
                raw_results,
                list,
            ):
                batch_results = [
                    dict(item)
                    for item in raw_results
                    if isinstance(
                        item,
                        dict,
                    )
                ]

        except Exception as exc:
            batch_exception = exc
        finally:
            _eval_write_batch_timing(
                run_id=evaluation_run_id,
                phase=phase,
                attempt=attempt_counter,
                cases=group_ids,
                duration=time.perf_counter() - _eval_attempt_start,
                status="ERROR" if batch_exception is not None else "SUCCESS",
                usage_rows=_eval_read_jsonl(_EVAL_USAGE_HISTORY,
                                            offset=_eval_usage_start,
                                            run_id=evaluation_run_id),
            )

        returned_by_id = {
            str(
                item.get(
                    "case_id",
                    "",
                )
                or ""
            ).strip(): item
            for item in batch_results
            if str(
                item.get(
                    "case_id",
                    "",
                )
                or ""
            ).strip()
        }

        unresolved: list[
            tuple[
                int,
                dict[str, Any],
            ]
        ] = []

        for original_index, case in group:
            case_id = case_id_of(
                case,
                original_index,
            )

            result = returned_by_id.get(
                case_id
            )

            if (
                isinstance(
                    result,
                    dict,
                )
                and not result.get(
                    "error"
                )
                and isinstance(
                    result.get(
                        "percentage"
                    ),
                    (
                        int,
                        float,
                    ),
                )
            ):
                final_by_id[
                    case_id
                ] = result
                continue

            if isinstance(
                result,
                dict,
            ):
                last_error_by_id[
                    case_id
                ] = result

            unresolved.append(
                (
                    original_index,
                    case,
                )
            )

        notify(
            f"{phase} 完成："
            f"{len(final_by_id)}/{total_count} 已取得有效评分"
        )

        if not unresolved:
            return

        # 多条失败：不要整批原样重试，直接只对失败 Case 拆半。
        if len(unresolved) > 1:
            middle = max(
                1,
                len(unresolved)
                // 2,
            )

            left = unresolved[
                :middle
            ]

            right = unresolved[
                middle:
            ]

            run_group(
                left,
                "Split Retry",
            )

            run_group(
                right,
                "Split Retry",
            )

            return

        # 已经缩到单 Case：允许有限次数全新会话 Retry。
        original_index, case = (
            unresolved[0]
        )

        case_id = case_id_of(
            case,
            original_index,
        )

        used_retries = (
            single_retry_count.get(
                case_id,
                0,
            )
        )

        if used_retries < max_single_retries:
            single_retry_count[
                case_id
            ] = (
                used_retries
                + 1
            )

            run_group(
                [
                    (
                        original_index,
                        case,
                    )
                ],
                (
                    "Single Retry "
                    f"{used_retries + 1}/"
                    f"{max_single_retries}"
                ),
            )

            return

        # 最终仍失败：优先保留 UATScoringService 返回的详细错误。
        last_result = (
            last_error_by_id.get(
                case_id
            )
        )

        if isinstance(
            last_result,
            dict,
        ):
            final_by_id[
                case_id
            ] = last_result
        else:
            error_message = (
                str(
                    batch_exception
                )
                if batch_exception is not None
                else (
                    "CodeBuddy 在自适应拆批与单 Case Retry 后"
                    "仍未返回有效评分结果。"
                )
            )

            final_by_id[
                case_id
            ] = (
                build_evaluation_error_result(
                    case,
                    original_index,
                    error_message,
                )
            )

        notify(
            f"{case_id} 最终未评分；"
            "已完成自适应拆批与单 Case Retry。"
        )

    # Normal 阶段：主动控制为 <= 5 Case / Batch。
    for start in range(
        0,
        len(indexed_cases),
        initial_batch_size,
    ):
        run_group(
            indexed_cases[
                start:
                start
                + initial_batch_size
            ],
            "Normal Batch",
        )

    # 按原 Case 顺序恢复；理论上每条都会有成功或最终错误结果。
    final_results: list[
        dict[str, Any]
    ] = []

    for case_id in ordered_case_ids:
        result = final_by_id.get(
            case_id
        )

        original_index, case = (
            case_by_id[
                case_id
            ]
        )

        if result is None:
            result = (
                build_evaluation_error_result(
                    case,
                    original_index,
                    "评分流程没有返回该 Case 的最终状态。",
                )
            )

        final_results.append(
            result
        )

    return final_results


# ============================================================
# Read-only local Evaluation history (display only)
# ============================================================

def _list_saved_evaluation_runs(root_dir: str, limit: int = 30) -> list[dict[str, Any]]:
    """Find existing on-disk runs without changing the current evaluation state."""
    root = Path(root_dir).expanduser()
    if not root.is_dir():
        return []

    try:
        directories = sorted(
            (directory for directory in root.iterdir()
             if directory.is_dir() and (
                 (directory / "evaluation_run_metadata.json").is_file()
                 or (directory / "evaluation_results.json").is_file()
             )),
            key=lambda directory: directory.name,
            reverse=True,
        )[:limit]
    except OSError:
        return []

    history = []
    for directory in directories:
        metadata = {}
        metadata_path = directory / "evaluation_run_metadata.json"
        if metadata_path.is_file():
            try:
                parsed = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
                if isinstance(parsed, dict):
                    metadata = parsed
            except (OSError, UnicodeError, ValueError):
                pass
        history.append({"directory": directory, "metadata": metadata})
    return history


def _read_saved_evaluation_results(run_dir: Path) -> list[dict[str, Any]] | None:
    """Load an archived result solely for display; never modify latest/current scoring."""
    results_path = run_dir / "evaluation_results.json"
    if not results_path.is_file():
        return None
    try:
        payload = json.loads(results_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, ValueError):
        return None
    if not isinstance(payload, list) or not all(isinstance(item, dict) for item in payload):
        return None
    return payload


def _eval_final_restore_archived_cases(
    run_dir: Path,
    results: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    """Restore only UAT data actually archived with a past evaluation.

    Never infer a historical scenario or expected result from its scores.
    Old runs may predate the original-Excel snapshot introduced later.
    """
    restored: list[dict[str, Any]] = []
    snapshot = run_dir / "UAT_Cases_CodeBuddy_Generated.json"
    if snapshot.is_file():
        try:
            restored = load_json_bytes(snapshot.read_bytes())
        except (OSError, UnicodeError, ValueError, TypeError):
            restored = []

    if not restored:
        for extension in (".xlsx", ".xls", ".csv", ".json"):
            original = run_dir / ("UAT_Original_Source" + extension)
            if not original.is_file():
                continue
            try:
                contents = original.read_bytes()
                if extension in (".xlsx", ".xls"):
                    restored = load_excel_bytes(contents)
                elif extension == ".csv":
                    restored = load_csv_bytes(contents)
                else:
                    restored = load_json_bytes(contents)
            except (OSError, UnicodeError, ValueError, TypeError, ImportError):
                restored = []
            if restored:
                break

    # Keep precisely the cases that belong to this archived result set.  A
    # mismatched or partially saved snapshot must not attach someone else's
    # scenario to a scored Case merely because list positions coincide.
    by_id: dict[str, dict[str, Any]] = {}
    for index, case in enumerate(restored, start=1):
        if not isinstance(case, dict):
            continue
        case_id = case_id_of(case, index)
        if case_id and case_id not in by_id:
            by_id[case_id] = case

    historical_cases: list[dict[str, Any]] = []
    missing: list[str] = []
    for index, result in enumerate(results, start=1):
        case_id = str(result.get("case_id") or f"CASE-{index}").strip()
        archived = by_id.get(case_id)
        if archived is not None:
            historical_cases.append(dict(archived))
            continue

        raw_ids = result.get("requirement_ids") or []
        if isinstance(raw_ids, str):
            raw_ids = [raw_ids]
        historical_cases.append({
            "test_case_id": case_id,
            "requirement_id": ", ".join(str(item) for item in raw_ids),
            "scenario": "[历史归档未保存该 Test Case 原文；场景/步骤等无法恢复]",
            "preconditions": "",
            "test_data": "",
            "test_steps": "",
            "expected_result": "",
            "test_type": "",
            "priority": "",
        })
        missing.append(case_id)

    warning = (
        "这次历史归档缺少以下 Case 的原始内容：" + ", ".join(missing)
        + "。Excel 已保留真实评分与原始理由，并明确标注缺少原文；"
          "不会根据评分编造场景、测试步骤或预期结果。"
        if missing else ""
    )
    return historical_cases, warning


def _eval_final_export_past_run(
    run_dir: Path,
    results: list[dict[str, Any]],
) -> tuple[Path, str]:
    """On-demand XLSX export for legacy runs, without scoring or modifying JSON."""
    if not results:
        raise ValueError("历史评分记录为空，无法生成评分报告。")
    restored_cases, missing_note = _eval_final_restore_archived_cases(run_dir, results)
    saved_report = _eval_final_archive_report(run_dir, restored_cases, results)
    if saved_report is None or not saved_report.is_file():
        details = run_dir / ".evaluation_final_export_error.txt"
        reason = details.read_text(encoding="utf-8").strip() if details.is_file() else "未知错误（请查看终端日志）"
        raise RuntimeError(f"Excel 生成失败：{reason}")
    return saved_report, missing_note


# History/current report UI: show an actionable button even when Excel is absent.
# Unlike the legacy paired-export gate, one missing translation direction does
# NOT conceal the other language's working report or download button.
def _eval_final_single_language_ready(run_dir: Path, language: str) -> bool:
    filename = "evaluation_final_中文.xlsx" if language == "zh" else "evaluation_final_English.xlsx"
    report = run_dir / filename
    if not report.is_file():
        return False
    local_marker = run_dir / f".evaluation_final_{language}_version"
    common_marker = run_dir / _EVAL_FINAL_LANGUAGE_EXPORT_MARKER
    for marker in (local_marker, common_marker):
        try:
            if (marker.is_file() and marker.read_text(encoding="utf-8").strip()
                    == _EVAL_FINAL_LANGUAGE_EXPORT_VERSION):
                return True
        except OSError:
            pass
    return False


def _eval_final_create_single_language_from_history(
    run_dir: Path, results: list[dict[str, Any]], language: str,
) -> tuple[Path, str]:
    """Build ONLY the selected translation, from genuine archived inputs.

    Does not score, alter historical case/score JSON, or require the other
    translation package. A failed language never removes a good other file.
    """
    if language not in ("zh", "en"):
        raise ValueError("不支持的 Excel 语言")
    if not results:
        raise ValueError("本次历史记录没有可导出的评分结果。")
    run_dir = Path(run_dir)
    original_cases, missing_note = _eval_final_restore_archived_cases(run_dir, results)
    raw, ext = _eval_final_archive_source(run_dir)
    filename = "evaluation_final_中文.xlsx" if language == "zh" else "evaluation_final_English.xlsx"
    target = run_dir / filename
    temporary = run_dir / f"_evaluation_final_selected_language_{language}.xlsx"
    marker = run_dir / f".evaluation_final_{language}_version"
    try:
        _eval_final_create_excel(
            temporary, original_cases, results,
            source_bytes=raw, source_extension=ext, language=language,
        )
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("Excel 生成后文件为空，未保存报告。")
        temporary.replace(target)
        marker.write_text(_EVAL_FINAL_LANGUAGE_EXPORT_VERSION, encoding="utf-8")
        if language == "en":
            # Keep the previous English legacy filename for compatibility.
            from shutil import copyfile
            copyfile(target, run_dir / "evaluation_final.xlsx")
        if ( _eval_final_single_language_ready(run_dir, "zh")
             and _eval_final_single_language_ready(run_dir, "en") ):
            (run_dir / _EVAL_FINAL_LANGUAGE_EXPORT_MARKER).write_text(
                _EVAL_FINAL_LANGUAGE_EXPORT_VERSION, encoding="utf-8")
        return target, missing_note
    finally:
        temporary.unlink(missing_ok=True)


def _eval_final_render_language_downloads(
    run_dir: Path, results: list[dict[str, Any]], *, key_prefix: str,
    is_chinese: bool,
) -> None:
    """Two persistent per-language controls, generating on click if needed."""
    st.caption(
        "Excel：已生成时直接下载；未生成时先点击对应语言的生成按钮。"
        " 两种语言互不影响，不会重新评分。"
        if is_chinese else
        "Excel: Download an existing report, or generate the chosen language first."
        " No rescoring; languages are independent."
    )
    columns = st.columns(2)
    for col, lang, label_zh, label_en in (
        (columns[0], "zh", "中文版", "Chinese"),
        (columns[1], "en", "英文版", "English"),
    ):
        with col:
            file_path = run_dir / ("evaluation_final_中文.xlsx" if lang == "zh"
                                   else "evaluation_final_English.xlsx")
            if _eval_final_single_language_ready(run_dir, lang):
                st.download_button(
                    (f"⬇️ 下载{label_zh} evaluation_final" if is_chinese else
                     f"⬇️ Download {label_en} evaluation_final"),
                    data=file_path.read_bytes(), file_name=file_path.name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key=f"{key_prefix}_{lang}_download", use_container_width=True,
                )
            else:
                generate_clicked = st.button(
                    (f"📄 生成{label_zh} evaluation_final" if is_chinese else
                     f"📄 Generate {label_en} evaluation_final"),
                    key=f"{key_prefix}_{lang}_generate", use_container_width=True,
                )
                if generate_clicked:
                    try:
                        with st.spinner("正在生成所选语言的 Excel..." if is_chinese
                                        else "Generating the selected language Excel..."):
                            output, note = _eval_final_create_single_language_from_history(
                                run_dir, results, lang,
                            )
                    except Exception as exc:
                        st.error((f"{label_zh} Excel 生成失败：" if is_chinese
                                  else f"{label_en} Excel generation failed: ")
                                 + f"{type(exc).__name__}: {exc}")
                    else:
                        if note:
                            st.warning(note if is_chinese else
                                       "Some archived cases have no saved original text;"
                                       " missing fields are identified in the report.")
                        st.success("生成成功，可以下载。" if is_chinese
                                   else "Report ready for download.")
                        st.download_button(
                            (f"⬇️ 下载{label_zh} evaluation_final" if is_chinese else
                             f"⬇️ Download {label_en} evaluation_final"),
                            data=output.read_bytes(), file_name=output.name,
                            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                            key=f"{key_prefix}_{lang}_download_after_generate",
                            use_container_width=True,
                        )


# ============================================================
# Sidebar
# ============================================================

with st.sidebar:
    st.header(
        ui_t("Evaluation Settings")
    )

    input_mode = st.radio(
        ui_t("UAT Case 来源"),
        (
            "上传文件",
            "项目路径",
        ),
        format_func=lambda option: ui_t(option),
    )

    case_source = st.selectbox(
        ui_t("Case Source"),
        (
            "AI",
            "Human",
            "Other",
        ),
        index=0,
        help=(
            "仅用于区分 Evaluation 归档目录命名，不改变评分规则、"
            "Requirement Matching、Gap 判断或 CodeBuddy Prompt。"
        ),
    )

    st.divider()

    rules_path = st.text_input(
        ui_t("Evaluation Rules"),
        DEFAULT_RULES_PATH,
    )

    result_path = st.text_input(
        ui_t("最新评分结果保存位置"),
        DEFAULT_RESULT_PATH,
        help=(
            "这里保留最近一次评分结果文件，但 Evaluation 页面不会自动加载以前的结果。"
            "每次真实运行还会另外保存到独立归档文件夹，不会覆盖历史结果。"
        ),
    )

    archive_root = st.text_input(
        ui_t("每次评分归档目录"),
        DEFAULT_RUNS_DIR,
        help=(
            "每次点击 Run CodeBuddy Evaluation 都会按 Case Source 创建独立目录："
            "AI=日期时间_CodeBuddy生成_CodeBuddy评分；"
            "Human=日期时间_人工编写_CodeBuddy评分；"
            "Other=日期时间_其他来源_CodeBuddy评分。"
        ),
    )

    timeout = st.number_input(
        ui_t("单次 CodeBuddy Timeout（秒）"),
        min_value=120,
        max_value=1800,
        value=480,
        step=30,
        help=(
            "默认 480 秒。Normal Batch 会同时根据 Case 数和实际 Prompt 大小规划，"
            "最多 10 条；失败后会加时并自动缩小，而不是无限等待。"
        ),
    )

    batch_size = st.number_input(
        ui_t("Evaluation Initial Batch Size"),
        min_value=1,
        max_value=10,
        value=10,
        step=1,
        help=(
            "这是 Case 数硬上限，不代表每批一定跑满。系统会根据实际 Prompt + "
            "预计输出大小自动决定 2~10 条；失败后只处理未成功 Case。"
        ),
    )

    max_single_retries = st.number_input(
        ui_t("单 Case 最终重试次数"),
        min_value=0,
        max_value=3,
        value=2,
        step=1,
        help=(
            "批次拆到单 Case 后仍失败时，使用全新 ScoringService "
            "进行有限次数 Retry，避免无限循环。"
        ),
    )

    setting_sources = "project"

    model_name = st.selectbox(
        ("Evaluation Model" if st.session_state.get("ui_language", "中文") == "English" else "评分模型"),
        ("kimi-k3",),
        index=0,
        help="使用 Kimi K3 进行评分 / Use Kimi K3 for evaluation.",
    )

    st.caption(
        ("本次评分模型：" if st.session_state.get("ui_language") == "中文" else "Evaluation request model: ")
        + model_name
    )

    st.divider()


# ============================================================
# Step 1 — Load UAT Cases
# ============================================================

st.header(
    ui_t("1. Load Generated UAT Cases")
)

test_cases: list[
    dict[str, Any]
] = []

load_error = None

if input_mode == "上传文件":
    uploaded_case_file = (
        st.file_uploader(
            ui_t("上传已经生成好的 UAT Case"),
            type=[
                "json",
                "xlsx",
                "xls",
                "csv",
            ],
            key="uat_case_upload",
        )
    )

    if uploaded_case_file is not None:
        try:
            raw = (
                uploaded_case_file
                .getvalue()
            )

            suffix = (
                Path(
                    uploaded_case_file.name
                )
                .suffix
                .lower()
            )

            if suffix == ".json":
                test_cases = (
                    load_json_bytes(
                        raw
                    )
                )

            elif suffix in (
                ".xlsx",
                ".xls",
            ):
                test_cases = (
                    load_excel_bytes(
                        raw
                    )
                )

            elif suffix == ".csv":
                test_cases = (
                    load_csv_bytes(
                        raw
                    )
                )

            current_case_hash = hashlib.sha256(
                raw
            ).hexdigest()

            previous_case_hash = (
                st.session_state.get(
                    "uat_case_input_hash"
                )
            )

            if previous_case_hash != current_case_hash:
                # UAT Case 输入已经切换：清掉上一批评分结果，
                # 避免 Human / AI 文件来回切换时 Summary 串用旧状态。
                st.session_state.pop(
                    "evaluation_results",
                    None,
                )
                st.session_state.pop(
                    "evaluation_run_dir",
                    None,
                )

            st.session_state[
                "uat_case_input_hash"
            ] = current_case_hash

            st.session_state[
                "loaded_test_cases"
            ] = test_cases

        except Exception as exc:
            load_error = str(exc)

else:
    case_path = st.text_input(
        ui_t("UAT Case 文件路径"),
        DEFAULT_CASE_PATH,
    )

    if st.button(
        ui_t("📂 读取项目 UAT 文件"),
        use_container_width=True,
    ):
        try:
            test_cases = (
                load_cases_from_path(
                    case_path
                )
            )

            case_path_obj = Path(
                case_path
            )
            current_case_hash = hashlib.sha256(
                case_path_obj.read_bytes()
            ).hexdigest()

            previous_case_hash = (
                st.session_state.get(
                    "uat_case_input_hash"
                )
            )

            if previous_case_hash != current_case_hash:
                # UAT Case 输入已经切换：清掉上一批评分结果，
                # 避免不同 Case 文件之间复用旧 Summary。
                st.session_state.pop(
                    "evaluation_results",
                    None,
                )
                st.session_state.pop(
                    "evaluation_run_dir",
                    None,
                )

            st.session_state[
                "uat_case_input_hash"
            ] = current_case_hash

            st.session_state[
                "loaded_test_cases"
            ] = test_cases

        except Exception as exc:
            load_error = str(exc)

    elif (
        "loaded_test_cases"
        in st.session_state
    ):
        test_cases = (
            st.session_state[
                "loaded_test_cases"
            ]
        )

if load_error:
    st.error(
        ui_t(f"读取 UAT Case 失败：{load_error}")
    )

if test_cases:
    st.success(
        f"Loaded {len(test_cases)} UAT cases." if st.session_state.get("ui_language") == "English"
        else f"已读取 {len(test_cases)} 个 UAT Case。"
    )


# ============================================================
# Step 2 — Upload Requirement Reference
# ============================================================

st.header(
    ui_t("2. Upload Requirement Reference")
)

st.caption(
    ui_t("至少上传一种 Requirement Reference。Base Requirement 支持常见需求文件格式："
    "JSON / DOCX / PDF / Markdown / TXT / Excel / CSV / TSV；"
    "Enhanced Requirement 为可选，不上传时直接使用 Base Requirement 评分。"
    "如果两者同时上传，Base 始终作为原始需求权威证据。")
)

st.subheader(
    ui_t("2.1 Base Requirement")
)

base_requirement_upload = st.file_uploader(
    ui_t("上传 Base Requirement 文件"),
    type=[
        "json",
        "docx",
        "pdf",
        "md",
        "markdown",
        "txt",
        "xlsx",
        "xls",
        "xlsm",
        "xlsb",
        "ods",
        "csv",
        "tsv",
    ],
    key="base_requirement_upload",
    help=(
        "推荐用于公平 Benchmark。支持 Requirements_Base.json，以及原始需求文档/表格："
        "DOCX、PDF、Markdown、TXT、Excel、CSV、TSV。"
        "非 JSON 文件只通过 Python DocumentParser / pandas / RequirementExtractor 构建 Base Requirement，"
        "不会调用 AI Enhancement。若同时上传 Enhanced，Base 始终作为原始需求权威证据。"
    ),
)

if base_requirement_upload is not None:
    try:
        base_raw = (
            base_requirement_upload
            .getvalue()
        )

        current_base_hash = hashlib.sha256(
            base_raw
        ).hexdigest()

        previous_base_hash = (
            st.session_state.get(
                "base_requirement_hash"
            )
        )

        base_filename = str(
            getattr(
                base_requirement_upload,
                "name",
                "",
            )
            or ""
        ).strip()

        base_suffix = Path(
            base_filename
        ).suffix.lower()

        (
            base_requirement_map,
            base_requirement_metadata,
        ) = load_base_requirements_source_bytes(
            base_raw,
            base_filename,
        )

        st.session_state[
            "base_requirement_hash"
        ] = current_base_hash
        st.session_state[
            "base_requirement_map"
        ] = base_requirement_map
        st.session_state[
            "base_requirement_metadata"
        ] = base_requirement_metadata

        if (
            previous_base_hash
            and previous_base_hash
            != current_base_hash
        ):
            st.session_state.pop(
                "evaluation_results",
                None,
            )

        source_format = str(
            base_requirement_metadata.get(
                "source_format",
                base_suffix.lstrip(".") or "unknown",
            )
            or "unknown"
        ).upper()

        st.success(
            f"Base requirements loaded by Python: {len(base_requirement_map)} requirements ({source_format})."
            if st.session_state.get("ui_language") == "English"
            else f"Base Requirement Python 读取完成：{len(base_requirement_map)} 条 Requirement（{source_format}）。"
        )

    except Exception as exc:
        st.session_state.pop(
            "base_requirement_map",
            None,
        )
        st.session_state.pop(
            "base_requirement_metadata",
            None,
        )

        st.error(
            ui_t("读取或校验 Base Requirement 失败："
            f"{exc}")
        )
else:
    if st.session_state.get(
        "base_requirement_hash"
    ) is not None:
        st.session_state.pop(
            "base_requirement_hash",
            None,
        )
        st.session_state.pop(
            "base_requirement_map",
            None,
        )
        st.session_state.pop(
            "base_requirement_metadata",
            None,
        )
        st.session_state.pop(
            "evaluation_results",
            None,
        )

base_requirement_map = (
    st.session_state.get(
        "base_requirement_map",
        {},
    )
)

base_requirement_metadata = (
    st.session_state.get(
        "base_requirement_metadata",
        {},
    )
)

st.subheader(
    ui_t("2.2 Optional Enhanced Requirement")
)

enhanced_requirement_upload = (
    st.file_uploader(
        ui_t("可选：上传同一次 Run 的 Requirements_Enhanced.json"),
        type=[
            "json",
        ],
        key="enhanced_requirement_upload",
        help=(
            "Enhanced Requirement 不是必需输入。上传时仅作为结构化语义辅助；"
            "如果同时存在 Base Requirement，任何评分依据冲突均以 Base 为准。"
        ),
    )
)

if enhanced_requirement_upload is not None:
    try:
        enhanced_raw = (
            enhanced_requirement_upload
            .getvalue()
        )

        current_hash = hashlib.sha256(
            enhanced_raw
        ).hexdigest()

        previous_hash = (
            st.session_state.get(
                "enhanced_requirement_hash"
            )
        )

        (
            enhanced_requirement_map,
            enhanced_metadata,
            enhanced_warnings,
        ) = (
            load_enhanced_requirements_bytes(
                enhanced_raw
            )
        )

        st.session_state[
            "enhanced_requirement_hash"
        ] = current_hash
        st.session_state[
            "enhanced_requirement_map"
        ] = enhanced_requirement_map
        st.session_state[
            "enhanced_requirement_metadata"
        ] = enhanced_metadata
        st.session_state[
            "enhanced_requirement_warnings"
        ] = enhanced_warnings

        if (
            previous_hash
            and previous_hash != current_hash
        ):
            st.session_state.pop(
                "evaluation_results",
                None,
            )

        st.success(
            (f"Enhanced requirements validated by Python: {len(enhanced_requirement_map)} requirements."
             if st.session_state.get("ui_language") == "English"
             else f"Enhanced Requirement Python 校验完成：{len(enhanced_requirement_map)} 条 Requirement。")
        )

    except Exception as exc:
        st.session_state.pop(
            "enhanced_requirement_map",
            None,
        )
        st.session_state.pop(
            "enhanced_requirement_metadata",
            None,
        )
        st.session_state.pop(
            "enhanced_requirement_warnings",
            None,
        )

        st.error(
            ui_t("读取或校验 Requirements_Enhanced.json 失败："
            f"{exc}")
        )
else:
    if st.session_state.get(
        "enhanced_requirement_hash"
    ) is not None:
        st.session_state.pop(
            "enhanced_requirement_hash",
            None,
        )
        st.session_state.pop(
            "enhanced_requirement_map",
            None,
        )
        st.session_state.pop(
            "enhanced_requirement_metadata",
            None,
        )
        st.session_state.pop(
            "enhanced_requirement_warnings",
            None,
        )
        st.session_state.pop(
            "evaluation_results",
            None,
        )

enhanced_requirement_map = (
    st.session_state.get(
        "enhanced_requirement_map",
        {},
    )
)

enhanced_metadata = (
    st.session_state.get(
        "enhanced_requirement_metadata",
        {},
    )
)

enhanced_warnings = (
    st.session_state.get(
        "enhanced_requirement_warnings",
        [],
    )
)

for warning in enhanced_warnings:
    st.warning(
        warning
    )

try:
    if (
        base_requirement_map
        and enhanced_requirement_map
    ):
        base_run_id = str(
            base_requirement_metadata.get(
                "run_id",
                "",
            )
            or ""
        ).strip()
        enhanced_run_id = str(
            enhanced_metadata.get(
                "run_id",
                "",
            )
            or ""
        ).strip()

        if (
            base_run_id
            and enhanced_run_id
            and base_run_id != enhanced_run_id
        ):
            raise ValueError(
                "Requirements_Base.json 与 Requirements_Enhanced.json "
                f"Run ID 不一致：{base_run_id} != {enhanced_run_id}。"
            )

        requirement_map = (
            attach_base_requirement_authority(
                enhanced_requirement_map,
                base_requirement_map,
            )
        )
        active_requirement_metadata = (
            enhanced_metadata
        )
        scoring_reference_mode = (
            "BASE + ENHANCED"
        )

    elif base_requirement_map:
        requirement_map = {
            requirement_id: dict(
                requirement
            )
            for requirement_id, requirement
            in base_requirement_map.items()
        }
        active_requirement_metadata = (
            base_requirement_metadata
        )
        scoring_reference_mode = (
            "BASE ONLY"
        )

    elif enhanced_requirement_map:
        requirement_map = (
            attach_base_requirement_authority(
                enhanced_requirement_map,
                {},
            )
        )
        active_requirement_metadata = (
            enhanced_metadata
        )
        scoring_reference_mode = (
            "ENHANCED ONLY"
        )

    else:
        requirement_map = {}
        active_requirement_metadata = {}
        scoring_reference_mode = "NONE"

except Exception as exc:
    requirement_map = {}
    active_requirement_metadata = {}
    scoring_reference_mode = "ERROR"
    st.error(
        ui_t("Base / Enhanced Requirement 组合失败："
        f"{exc}")
    )

st.session_state[
    "requirement_map"
] = requirement_map

if requirement_map:
    if scoring_reference_mode == "BASE + ENHANCED":
        st.caption(
            ui_t("Scoring Authority：Requirements_Base.json = 原始需求权威证据；"
            "Requirements_Enhanced.json = 结构化语义辅助。冲突时以 Base 为准。")
        )
    elif scoring_reference_mode == "BASE ONLY":
        st.caption(
            ui_t("Scoring Authority：仅使用 Requirements_Base.json。"
            "未使用 Enhanced Requirement，不存在 Enhanced 生成信息优势。")
        )
    else:
        st.caption(
            ui_t("Scoring Authority：当前仅使用 Requirements_Enhanced.json。"
            "如用于严格 Benchmark，建议同时上传 Base Requirement。")
        )

    metadata_col1, metadata_col2, metadata_col3 = (
        st.columns(3)
    )

    with metadata_col1:
        st.metric(
            ui_t("Requirements"),
            len(
                requirement_map
            ),
        )

    with metadata_col2:
        st.metric(
            ui_t("Run ID"),
            active_requirement_metadata.get(
                "run_id"
            )
            or "-",
        )

    with metadata_col3:
        st.metric(
            ui_t("Reference Mode"),
            scoring_reference_mode,
        )


else:
    st.info(
        ui_t("请至少上传 Requirements_Base.json、原始 Requirement Word（.docx）"
        "或 Requirements_Enhanced.json 其中一种。")
    )


# ============================================================
# Step 2.5 — Requirement Gap Scope / Valid Evidence
# ============================================================

st.header(
    ui_t("2.5 Requirement Gap Scope")
)

st.caption(
    ui_t("Evaluation 只对有效 Requirement Evidence 评分。"
    "Full Gap 直接记为 N/A，不调用 CodeBuddy，也不计入平均分；"
    "Partial Gap 只保留已确认、可测试的 Requirement 内容。")
)

gap_snapshot_upload = st.file_uploader(
    ui_t("可选：上传同一次 Run 的 generation_plan.json / Requirement Gap JSON"),
    type=["json"],
    key="requirement_gap_snapshot_upload",
    help=(
        "如果生成阶段已经保存 requirement_gaps，建议上传。"
        "Evaluation 会优先使用该显式 Gap 结果；不上传时，"
        "仅根据 Enhanced Requirement 中非常明确的 Full/Partial Gap 标记做保守识别。"
    ),
)

external_gap_statuses: dict[str, str] = {}

if gap_snapshot_upload is not None:
    try:
        gap_raw = gap_snapshot_upload.getvalue()
        gap_hash = hashlib.sha256(
            gap_raw
        ).hexdigest()

        previous_gap_hash = st.session_state.get(
            "evaluation_gap_snapshot_hash"
        )

        if previous_gap_hash != gap_hash:
            external_gap_statuses = (
                load_gap_snapshot_bytes(
                    gap_raw
                )
            )

            st.session_state[
                "evaluation_gap_snapshot_hash"
            ] = gap_hash
            st.session_state[
                "evaluation_external_gap_statuses"
            ] = external_gap_statuses
            st.session_state.pop(
                "evaluation_results",
                None,
            )
        else:
            external_gap_statuses = (
                st.session_state.get(
                    "evaluation_external_gap_statuses",
                    {},
                )
            )

        st.success(
            (f"Loaded requirement gap snapshot: {len(external_gap_statuses)} explicit gap statuses."
             if st.session_state.get("ui_language") == "English"
             else f"已读取 Requirement Gap Snapshot：{len(external_gap_statuses)} 条显式 Gap 状态。")
        )

    except Exception as exc:
        st.error(
            ui_t("读取 Requirement Gap Snapshot 失败："
            f"{exc}")
        )
else:
    external_gap_statuses = (
        st.session_state.get(
            "evaluation_external_gap_statuses",
            {},
        )
    )

manual_full_gap_ids: set[str] = set()

if requirement_map:
    preliminary_gap_status_map = (
        build_requirement_gap_status_map(
            requirement_map,
            external_gap_statuses=(
                external_gap_statuses
            ),
        )
    )

    detected_full_gap_ids = sorted(
        requirement_id
        for requirement_id, status in (
            preliminary_gap_status_map.items()
        )
        if status == "FULL"
    )

    manual_extra_full_gap_ids = st.multiselect(
        ("Manually add Full Gap requirements (optional)" if st.session_state.get("ui_language") == "English" else "手动补充 Full Gap Requirement（可选）"),
        options=sorted(
            requirement_map.keys()
        ),
        default=[],
        help=(
            "只用于补充生成阶段已确认但当前 JSON 没有显式携带的 Full Gap。"
            "被标记为 Full Gap 的 Requirement 不会送入 CodeBuddy 评分。"
        ),
    )

    manual_full_gap_ids = set(
        manual_extra_full_gap_ids
    )

    gap_status_map = (
        build_requirement_gap_status_map(
            requirement_map,
            external_gap_statuses=(
                external_gap_statuses
            ),
            manual_full_gap_ids=(
                manual_full_gap_ids
            ),
        )
    )

    gap_rows = [
        {
            "Requirement ID": requirement_id,
            "Gap Type": gap_status_map.get(
                requirement_id,
                "VALID",
            ),
            "Evaluation": (
                ("N/A - Not scored" if st.session_state.get("ui_language") == "English" else "N/A - 不评分")
                if gap_status_map.get(
                    requirement_id
                ) == "FULL"
                else ("Score valid evidence" if st.session_state.get("ui_language") == "English" else "有效数据评分")
            ),
        }
        for requirement_id in sorted(
            requirement_map.keys()
        )
    ]

    full_gap_count = sum(
        1
        for status in gap_status_map.values()
        if status == "FULL"
    )
    partial_gap_count = sum(
        1
        for status in gap_status_map.values()
        if status == "PARTIAL"
    )

    # UI only: avoid presenting default VALID/0-gap figures as an uploaded gap snapshot.
    if gap_snapshot_upload is not None:
        gap_col1, gap_col2, gap_col3 = (
            st.columns(3)
        )

        with gap_col1:
            st.metric(
                ui_t("Eligible Requirements"),
                len(requirement_map)
                - full_gap_count,
            )

        with gap_col2:
            st.metric(
                ui_t("Partial Gap"),
                partial_gap_count,
            )

        with gap_col3:
            st.metric(
                ui_t("Full Gap → N/A"),
                full_gap_count,
            )

        st.dataframe(
            pd.DataFrame(
                gap_rows
            ),
            use_container_width=True,
            hide_index=True,
        )

        if detected_full_gap_ids:
            st.info(
                ("Detected Full Gaps: " if st.session_state.get("ui_language") == "English" else "自动识别 Full Gap：")
                + ", ".join(
                    detected_full_gap_ids
                )
            )
else:
    gap_status_map: dict[str, str] = {}


# ============================================================
# Step 3 — Requirement Matching
# ============================================================

st.header(
    ui_t("3. Requirement Matching")
)

enriched_cases: list[
    dict[str, Any]
] = []

match_rows: list[
    dict[str, Any]
] = []

if (
    test_cases
    and requirement_map
):
    (
        enriched_cases,
        match_rows,
    ) = match_cases_to_requirements(
        test_cases,
        requirement_map,
        gap_status_map=(
            gap_status_map
        ),
    )

    matched_count = sum(
        1
        for row in match_rows
        if row[
            "Requirement Match"
        ] == "Matched"
    )

    partial_count = sum(
        1
        for row in match_rows
        if row[
            "Requirement Match"
        ] == "Partial"
    )

    unmatched_count = sum(
        1
        for row in match_rows
        if row[
            "Requirement Match"
        ] == "Unmatched"
    )

    col1, col2, col3, col4 = (
        st.columns(4)
    )

    with col1:
        st.metric(
            ui_t("UAT Cases"),
            len(
                enriched_cases
            ),
        )

    with col2:
        st.metric(
            ui_t("Requirements"),
            len(
                requirement_map
            ),
        )

    with col3:
        st.metric(
            ui_t("Matched"),
            matched_count,
        )

    with col4:
        st.metric(
            ui_t("Partial / Unmatched"),
            (
                partial_count
                + unmatched_count
            ),
        )

    match_df = pd.DataFrame(
        match_rows
    )
    st.dataframe(
        match_df,
        use_container_width=True,
        hide_index=True,
    )

    if (
        partial_count
        or unmatched_count
    ):
        st.warning(
            ui_t("存在未完整匹配 Requirement 的 Case。"
            "这些 Case 默认不会进行 AI 评分，避免在缺少需求依据时"
            "产生误导性的 Requirement Coverage / Traceability 分数。")
        )

else:
    st.info(
        ui_t("先加载 UAT Case，并至少上传通过 Python 校验的 "
        "Requirements_Base.json 或 Requirements_Enhanced.json 其中一种，"
        "系统才会进行 Requirement ID 匹配。")
    )


# ============================================================
# Optional independent Banking Risk Benchmark — SCORING PHASE ONLY.
# No model calls, no edits to the existing 100-point rubric or 10-col UAT.
# Every calculation is bound to this Evaluation Run's archived input snapshots.
# ============================================================

def _bank_eval_archive_inputs(run_dir: Path):
    case_path = run_dir / "UAT_Cases_CodeBuddy_Generated.json"
    base_path = run_dir / "Requirements_Base.json"
    if not case_path.is_file():
        return [], {}, "N/A（缺少本次归档的 UAT 输入快照）"
    try:
        cases = json.loads(case_path.read_text(encoding="utf-8-sig"))
        if not isinstance(cases, list):
            raise ValueError("UAT 案例快照不是 list")
        # Use the existing verified Requirement Matching archive for legacy
        # Human source IDs (e.g. T1/F31). Never mutate archived original Cases.
        matching_csv = run_dir / "Requirement_Matching.csv"
        if matching_csv.is_file():
            import csv as _bank_csv_module
            with matching_csv.open("r", encoding="utf-8-sig", newline="") as _matched_file:
                _matched_rows = list(_bank_csv_module.DictReader(_matched_file))
            _case_matches = {str(item.get("Case ID") or ""): item
                             for item in _matched_rows if item.get("Case ID")}
            _resolved_cases = []
            for _i, _case in enumerate(cases, 1):
                if not isinstance(_case, dict):
                    continue
                _copy = dict(_case)
                _id = str(_copy.get("test_case_id") or _copy.get("case_id") or f"CASE-{_i}")
                _known = _case_matches.get(_id)
                if _known and _known.get("Requirement Match") == "Matched":
                    _canonical = re.findall(r"REQ-\d+", str(_known.get("Requirement ID") or "").upper())
                    if _canonical:
                        _copy["requirement_id"] = ", ".join(_canonical)
                _resolved_cases.append(_copy)
            cases = _resolved_cases
        if not base_path.is_file():
            return cases, {}, "N/A（未提供 Base Requirement，不能核验银行风险证据）"
        payload = json.loads(base_path.read_text(encoding="utf-8-sig"))
        items = payload.get("requirements", []) if isinstance(payload, dict) else payload
        source = {str(item.get("requirement_id", "")).upper(): item
                  for item in items if isinstance(item, dict) and item.get("requirement_id")}
        return cases, source, None if source else "N/A（缺少有效 Base Requirement）"
    except (OSError, ValueError, TypeError) as exc:
        return [], {}, "N/A（评分归档输入无法解析：" + type(exc).__name__ + "）"


def _bank_eval_generation_identity(run_dir: Path) -> dict:
    # Trust only the existing exact-case provenance verification, not UI labels.
    result = {"generation_model": None, "generator_prompt_version": None,
              "generation_provenance": "NOT_VERIFIED"}
    meta_path = run_dir / "generation_source_provenance.json"
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8-sig"))
        if not meta.get("source_run_id_verified") or meta.get("status") != "VERIFIED":
            return result
        run_id = str(meta.get("generation_run_id") or "")
        if not run_id:
            return result
        generation_root = Path(__file__).resolve().parent / "data" / "output" / "runs"
        candidates = []
        for folder in generation_root.iterdir():
            config = folder / "experiment_config.json"
            if not config.is_file():
                continue
            snapshot = json.loads(config.read_text(encoding="utf-8-sig"))
            if snapshot.get("run_id") == run_id:
                candidates.append(snapshot)
        if len(candidates) != 1:
            return result  # Duplicate original IDs are ambiguous.
        selected = candidates[0]
        result.update(
            generation_model=selected.get("model"),
            generator_prompt_version=selected.get("generator_prompt_version"),
            generation_provenance="VERIFIED_EXACT_CASES_AND_UNIQUE_RUN",
            generation_run_id=run_id,
            bank_v1_enabled=selected.get("bank_v1_enabled"),
            bank_v1_react_enabled=selected.get("bank_v1_react_enabled"),
            llm_backend=selected.get("llm_backend"),
        )
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return result


def _bank_eval_report_for_run(run_dir: Path, uploaded_gold: bytes | None = None):
    cases, requirements, error = _bank_eval_archive_inputs(run_dir)
    identity = _bank_eval_generation_identity(run_dir)
    if error:
        report = _bank_na("N/A_MISSING_AUTHORITY", note=error)
    else:
        fingerprint = _bank_fingerprint(requirements)
        gold = None
        if uploaded_gold is not None:
            try:
                gold = _bank_read_gold(uploaded_gold)
            except (UnicodeError, ValueError):
                report = _bank_na("N/A_INVALID_GOLD", note="上传的 Gold JSON 格式无效。", fp=fingerprint)
            else:
                report = _bank_evaluate(cases, requirements, gold)
                # Archive only data explicitly bound to this dataset. Invalid or
                # unrelated Gold must not replace the previous valid snapshot.
                if report["status"] in ("COMPLETE", "PARTIAL_MAPPING", "N/A_UNMAPPED"):
                    (run_dir / "bank_gold_uploaded.json").write_bytes(uploaded_gold)
        else:
            for path in (
                run_dir / "bank_gold_uploaded.json",
                Path(__file__).resolve().parent / "data" / "evaluation" / "bank_gold" / (fingerprint + ".json"),
            ):
                if path.is_file():
                    try:
                        candidate = _bank_read_gold(path.read_bytes())
                        checked = _bank_evaluate(cases, requirements, candidate)
                        if checked["status"] in ("COMPLETE", "PARTIAL_MAPPING", "N/A_UNMAPPED"):
                            gold = candidate
                            break
                    except (OSError, UnicodeError, ValueError):
                        pass
            report = _bank_evaluate(cases, requirements, gold)
    report.update(identity)
    report["evaluation_run_folder"] = run_dir.name
    report["calculation_stage"] = "EVALUATION_ONLY"
    _bank_write(report, run_dir)
    return report


def _bank_eval_existing_report(run_dir: Path):
    path = run_dir / "bank_benchmark_results.json"
    if path.is_file():
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            if isinstance(value, dict):
                return value
        except (OSError, ValueError, UnicodeError):
            pass
    return None


def _bank_eval_show_report(report: dict, *, compact: bool = False):
    english = st.session_state.get("ui_language", "中文") == "English"
    metrics = (
        ("Risk Recall", "risk_recall"),
        ("Precision", "risk_precision"),
        ("Critical Risk Recall", "critical_risk_recall"),
        ("Evidence Rate", "evidence_rate"),
    )
    cols = st.columns(4)
    for col, (label, field) in zip(cols, metrics):
        value = report.get(field)
        col.metric(label, f"{value * 100:.1f}%" if isinstance(value, (int, float)) else "N/A")
    st.caption(("Status: " if english else "银行专项状态：") + str(report.get("status", "N/A")))
    if not compact:
        st.caption("Model: " + str(report.get("generation_model") or "UNVERIFIED")
                   + " | Prompt: " + str(report.get("generator_prompt_version") or "UNVERIFIED")
                   + " | Risk mapping: " + str(report.get("mapped_cases", 0))
                   + "/" + str(report.get("total_cases", "?")))
    for warning in (report.get("warnings") or [])[:6]:
        st.warning(str(warning))
    if report.get("metric_note") and not compact:
        st.caption(report["metric_note"])


# ============================================================
# Step 4 — Evaluation
# ============================================================

st.header(
    ui_t("4. Run Requirement-Based Evaluation")
)

run_disabled = (
    not enriched_cases
)

_evaluation_start_clicked = st.button(
    ui_t("🚀 Run CodeBuddy Evaluation"),
    type="primary",
    use_container_width=True,
    disabled=run_disabled,
)

# Scoring Process logs: translate presentation only, never stored progress records.
def _eval_process_display(events: list[str]) -> str:
    lines = events[-80:]
    if st.session_state.get("ui_language", "中文") != "English":
        return "\n".join(lines)

    replacements = (
        ("开始评分 / Evaluation started", "Evaluation started"),
        ("评分结束 / Evaluation complete:", "Evaluation complete:"),
        ("评分失败 / Evaluation failed:", "Evaluation failed:"),
        ("人工重试 / Manual retry", "Manual retry"),
        ("已完成自适应拆批与单 Case Retry。",
         "Adaptive batch splitting and single-case retries completed."),
        ("已取得有效评分", "valid scores obtained"),
        ("最终未评分；", "not scored after retries; "),
        (" 完成：", " completed: "),
    )
    displayed = []
    for raw_line in lines:
        line = str(raw_line)
        for zh, en in replacements:
            line = line.replace(zh, en)
        displayed.append(line)
    return "\n".join(displayed)


# 展示现有评分回调信息；不修改评分批次、模型调用或重试行为。
with st.expander(
    "评分过程（点击展开）" if st.session_state.get("ui_language", "中文") == "中文"
    else "Scoring Process (Expand to View)",
    expanded=False,
):
    _evaluation_process_display = st.empty()
    _past_process = st.session_state.get("evaluation_process_log", [])
    if _past_process:
        _evaluation_process_display.code(_eval_process_display(_past_process), language=None)
    else:
        _evaluation_process_display.caption(
            "点击评分按钮后，这里显示批次、Case ID、进度和拆批重试记录；调用期间等待模型返回。"
            if st.session_state.get("ui_language", "中文") == "中文"
            else "Start evaluation to see batches, case IDs, progress and retries. Updates arrive when the model call returns."
        )


def _append_evaluation_process(message: str) -> None:
    """仅更新页面进度日志，原有评分与归档结果均不受影响。"""
    event = f"{datetime.now().strftime('%H:%M:%S')} | {message}"
    events = st.session_state.setdefault("evaluation_process_log", [])
    events.append(event)
    _evaluation_process_display.code(_eval_process_display(events), language=None)


if _evaluation_start_clicked:
    st.session_state["evaluation_process_log"] = []
    _append_evaluation_process("开始评分 / Evaluation started")
    evaluation_run_dir: Path | None = None
    _exp_eval_start = _exp_now()
    _eval_wall_start = time.perf_counter()
    _eval_clock_epoch = int(time.time() * 1000)
    _exp_eval_log_offsets = _exp_log_offsets()
    st.session_state["experiment_eval_log_offsets"] = _exp_eval_log_offsets
    st.session_state["experiment_eval_started_at"] = _exp_eval_start
    _exp_gen_run_id = str(
        (enhanced_metadata or {}).get("run_id")
        or (base_requirement_metadata or {}).get("run_id")
        or ""
    ).strip() or None
    _exp_source_provenance = _resolve_generation_provenance(
        st.session_state.get("uat_case_input_hash"), test_cases,
        case_source, _exp_gen_run_id,
    )
    _exp_gen_run_id = _exp_source_provenance.get("generation_run_id")

    try:
        # 每次真实评分先创建独立归档目录。
        # 即使后续模型调用失败，也保留本次输入与失败信息，避免运行记录丢失。
        evaluation_run_dir = (
            create_evaluation_run_directory(
                archive_root,
                case_source=case_source,
            )
        )

        st.session_state[
            "evaluation_run_dir"
        ] = str(
            evaluation_run_dir
        )
        _exp_save_json(
            evaluation_run_dir / "generation_source_provenance.json",
            _exp_source_provenance,
        )

        save_evaluation_run_inputs(
            evaluation_run_dir,
            test_cases=test_cases,
            requirement_map=requirement_map,
            enhanced_metadata=(
                enhanced_metadata
            ),
            match_rows=match_rows,
            gap_status_map=(
                gap_status_map
            ),
            base_requirement_map=(
                base_requirement_map
            ),
            base_requirement_metadata=(
                base_requirement_metadata
            ),
            enhanced_requirement_map=(
                enhanced_requirement_map
            ),
        )

        matched_case_count_for_run = sum(
            1
            for case in enriched_cases
            if case.get(
                "_evaluation_requirement_match"
            ) == "matched"
        )

        eligible_case_count_for_run = sum(
            1
            for case in enriched_cases
            if (
                case.get(
                    "_evaluation_requirement_match"
                ) == "matched"
                and bool(
                    case.get(
                        "_evaluation_scoreable"
                    )
                )
            )
        )

        full_gap_case_count_for_run = sum(
            1
            for case in enriched_cases
            if (
                case.get(
                    "_evaluation_requirement_match"
                ) == "matched"
                and case.get(
                    "_evaluation_gap_type"
                ) == "FULL"
            )
        )

        save_evaluation_run_metadata(
            evaluation_run_dir,
            status="RUNNING",
            timeout=int(timeout),
            batch_size=int(batch_size),
            max_single_retries=int(
                max_single_retries
            ),
            setting_sources=(
                setting_sources
            ),
            model=(
                model_name.strip()
                or None
            ),
            total_cases=len(
                enriched_cases
            ),
            matched_cases=(
                matched_case_count_for_run
            ),
            eligible_cases=(
                eligible_case_count_for_run
            ),
            full_gap_na_cases=(
                full_gap_case_count_for_run
            ),
            latest_result_path=(
                result_path
            ),
        )

        # 只让“Requirement 已匹配 + 至少存在有效 Requirement Evidence”的 Case 进入 AI 评分。
        # Full Gap 不调用 CodeBuddy，直接记 N/A；Partial Gap 只使用清洗后的有效证据。
        scoreable_cases = [
            case
            for case in enriched_cases
            if (
                case.get(
                    "_evaluation_requirement_match"
                ) == "matched"
                and bool(
                    case.get(
                        "_evaluation_scoreable"
                    )
                )
            )
        ]

        full_gap_cases = [
            case
            for case in enriched_cases
            if (
                case.get(
                    "_evaluation_requirement_match"
                ) == "matched"
                and case.get(
                    "_evaluation_gap_type"
                ) == "FULL"
            )
        ]

        blocked_cases = [
            case
            for case in enriched_cases
            if case.get(
                "_evaluation_requirement_match"
            ) != "matched"
        ]

        progress_bar = st.progress(
            0
        )

        status_text = st.empty()
        elapsed_time_display = st.empty()
        _eval_elapsed_widget(elapsed_time_display, _eval_clock_epoch)

        def on_progress(
            current: int,
            total: int,
            label: str,
        ) -> None:
            _append_evaluation_process(f"{current}/{total} | {label}")
            if st.session_state.get("ui_language") == "English":
                # Presentation only: preserve the original progress label and scoring state.
                display_label = str(label)
                display_label = display_label.replace("已取得有效评分", "valid scores obtained")
                display_label = display_label.replace("最终未评分", "not scored after retries")
                display_label = display_label.replace("已完成自适应拆批与单 Case Retry", "adaptive split and single-case retries completed")
                display_label = display_label.replace("完成：", " completed: ")
                status_text.write(f"Scoring: {display_label}")
            else:
                status_text.write(f"正在评分：{label}")

            if total > 0:
                progress_bar.progress(
                    min(
                        current / total,
                        1.0,
                    )
                )

        if scoreable_cases:
            scored_results = (
                score_cases_resilient(
                    scoreable_cases,
                    timeout=int(
                        timeout
                    ),
                    rules_path=rules_path,
                    setting_sources=(
                        setting_sources
                    ),
                    model=(
                        model_name.strip()
                        or None
                    ),
                    initial_batch_size=int(
                        batch_size
                    ),
                    max_single_retries=int(
                        max_single_retries
                    ),
                    progress_callback=(
                        on_progress
                    ),
                    evaluation_run_id=evaluation_run_dir.name,
                )
            )
        else:
            scored_results = []

        result_by_id = {
            str(
                result.get(
                    "case_id",
                    "",
                )
            ): result
            for result in scored_results
        }

        # Full Gap 不进入 AI 评分，明确记为 N/A。
        for index, case in enumerate(
            full_gap_cases,
            start=1,
        ):
            full_gap_result = (
                build_full_gap_result(
                    case,
                    index,
                )
            )

            result_by_id[
                full_gap_result[
                    "case_id"
                ]
            ] = full_gap_result

        # 未匹配 Requirement 的 Case 不硬打低分，
        # 而是明确记录为什么没有评分。
        for index, case in enumerate(
            blocked_cases,
            start=1,
        ):
            blocked_result = (
                build_unmatched_result(
                    case,
                    index,
                )
            )

            result_by_id[
                blocked_result[
                    "case_id"
                ]
            ] = blocked_result

        # 按原始 UAT Case 顺序恢复结果。
        final_results = []

        for index, case in enumerate(
            enriched_cases,
            start=1,
        ):
            case_id = case_id_of(
                case,
                index,
            )

            result = (
                result_by_id.get(
                    case_id
                )
            )

            if result is None:
                result = {
                    "case_id": case_id,
                    "total_score": None,
                    "max_score": 100,
                    "percentage": None,
                    "dimensions": [],
                    "strengths": [],
                    "weaknesses": [],
                    "recommendations": [],
                    "error": (
                        "评分流程没有返回该 Case 的结果。"
                    ),
                }

            # 无论评分成功或失败，都保留 Requirement 匹配信息。
            # 避免 ERROR Case 显示 Requirement ID: - / Match: -。
            result = dict(result)

            result[
                "requirement_ids"
            ] = case.get(
                "_evaluation_requirement_ids",
                [],
            )

            result[
                "requirement_match"
            ] = case.get(
                "_evaluation_requirement_match",
                "unknown",
            )

            result[
                "gap_type"
            ] = case.get(
                "_evaluation_gap_type",
                result.get(
                    "gap_type",
                    "VALID",
                ),
            )

            if (
                not result.get(
                    "score_status"
                )
                and not result.get(
                    "error"
                )
                and isinstance(
                    result.get(
                        "percentage"
                    ),
                    (int, float),
                )
            ):
                result[
                    "score_status"
                ] = "SCORED"

            final_results.append(
                result
            )

        # 1) 固定 latest 文件：保留当前页面原来的加载逻辑。
        latest_output_path = (
            save_results_json(
                final_results,
                result_path,
            )
        )

        # 2) 本次运行独立归档：永不覆盖以前的评分运行。
        archived_output_path, archived_csv_path = (
            save_evaluation_run_outputs(
                evaluation_run_dir,
                final_results,
            )
        )

        # Banking risk metrics are independent of the original 100-point score.
        # No Gold -> explicit N/A. A matching pre-registered Gold -> automatic metrics.
        try:
            _bank_archived_report = _bank_eval_report_for_run(evaluation_run_dir)
            _append_evaluation_process("[BANK Benchmark] " + _bank_archived_report["status"]
                                       + " | independent evaluation-only sidecar")
        except (OSError, ValueError, TypeError) as _bank_exc:
            _append_evaluation_process("[BANK Benchmark] N/A: " + type(_bank_exc).__name__)
            print("[BANK Benchmark] independent result unavailable:", _bank_exc)

        # Export case-level final report to this run's own archive.
        # This is presentation-only and never calls the scorer.
        _eval_final_archive_report(
            evaluation_run_dir, test_cases, final_results,
            input_mode=input_mode,
            uploaded_file=uploaded_case_file if input_mode == "上传文件" else None,
            project_path=case_path if input_mode == "项目路径" else "",
        )

        successfully_scored_for_run = sum(
            1
            for result in final_results
            if (
                not result.get(
                    "error"
                )
                and isinstance(
                    result.get(
                        "percentage"
                    ),
                    (
                        int,
                        float,
                    ),
                )
            )
        )

        failed_for_run = sum(
            1
            for result in final_results
            if result.get(
                "error"
            )
        )

        save_evaluation_run_metadata(
            evaluation_run_dir,
            status="COMPLETED",
            timeout=int(timeout),
            batch_size=int(batch_size),
            max_single_retries=int(
                max_single_retries
            ),
            setting_sources=(
                setting_sources
            ),
            model=(
                model_name.strip()
                or None
            ),
            total_cases=len(
                enriched_cases
            ),
            matched_cases=(
                matched_case_count_for_run
            ),
            scored_cases=(
                successfully_scored_for_run
            ),
            failed_cases=(
                failed_for_run
            ),
            eligible_cases=(
                eligible_case_count_for_run
            ),
            full_gap_na_cases=(
                full_gap_case_count_for_run
            ),
            latest_result_path=str(
                latest_output_path
            ),
        )

        # Store deterministic per-run metrics; never request another model response.
        try:
            _exp_save_evaluation_metrics(
                evaluation_run_dir, status="COMPLETED", started_at=_exp_eval_start,
                offsets=_exp_eval_log_offsets, model=model_name.strip(),
                generation_run_id=_exp_gen_run_id, case_source=case_source,
                gap_status_map=gap_status_map, results=final_results,
                rules_path=rules_path, source_provenance=_exp_source_provenance,
            )
            _eval_enrich_archived_usage(evaluation_run_dir)
        except Exception as _exp_exc:
            print("[Experiment Logging] evaluation metrics unavailable:", _exp_exc)

        st.session_state[
            "evaluation_results"
        ] = final_results

        st.session_state[
            "evaluation_output_path"
        ] = str(
            archived_output_path
        )

        _eval_elapsed_widget(elapsed_time_display, _eval_clock_epoch,
                             done_seconds=time.perf_counter() - _eval_wall_start)
        status_text.success(
            ui_t("CodeBuddy Evaluation 完成（已启用本地恢复 + 自适应拆批 Retry）。")
        )
        _append_evaluation_process(
            f"评分结束 / Evaluation complete: {successfully_scored_for_run}/{eligible_case_count_for_run} scored"
        )


    except Exception as exc:
        if evaluation_run_dir is not None:
            try:
                save_evaluation_run_metadata(
                    evaluation_run_dir,
                    status="FAILED",
                    timeout=int(timeout),
                    batch_size=int(batch_size),
                    max_single_retries=int(
                        max_single_retries
                    ),
                    setting_sources=(
                        setting_sources
                    ),
                    model=(
                        model_name.strip()
                        or None
                    ),
                    total_cases=len(
                        enriched_cases
                    ),
                    matched_cases=sum(
                        1
                        for case in enriched_cases
                        if case.get(
                            "_evaluation_requirement_match"
                        ) == "matched"
                    ),
                    latest_result_path=(
                        result_path
                    ),
                    error=str(
                        exc
                    ),
                )
            except Exception:
                pass
            try:
                _exp_save_evaluation_metrics(
                    evaluation_run_dir, status="FAILED", started_at=_exp_eval_start,
                    offsets=_exp_eval_log_offsets, model=model_name.strip(),
                    generation_run_id=_exp_gen_run_id, case_source=case_source,
                    gap_status_map=gap_status_map, results=[], error=str(exc),
                    rules_path=rules_path, source_provenance=_exp_source_provenance,
                )
                _eval_enrich_archived_usage(evaluation_run_dir)
            except Exception as _exp_exc:
                print("[Experiment Logging] failed evaluation log unavailable:", _exp_exc)

        if "elapsed_time_display" in locals():
            _eval_elapsed_widget(elapsed_time_display, _eval_clock_epoch,
                                 done_seconds=time.perf_counter() - _eval_wall_start)
        st.error(
            ui_t("评分流程启动失败："
            f"{exc}")
        )
        _append_evaluation_process(f"评分失败 / Evaluation failed: {exc}")


# ============================================================
# Historical Evaluation runs — independent, read-only display.
# This does not populate session_state["evaluation_results"] and
# never changes scoring, retry, input matching, or current exports.
# ============================================================
with st.expander(
    "历史评分记录（最近一次及过往运行） / Saved Evaluation History"
    if st.session_state.get("ui_language", "中文") == "中文"
    else "Saved Evaluation History (Latest and Previous Runs)",
    expanded=False,
):
    _saved_history = _list_saved_evaluation_runs(archive_root)
    if not _saved_history:
        st.info(
            "尚无历史评分归档。完成一次评分后，这里会自动显示历史结果。"
            if st.session_state.get("ui_language", "中文") == "中文"
            else "No archived evaluations yet. Completed runs will appear here automatically."
        )
    else:
        _history_labels = [
            f"{item['directory'].name}  |  "
            f"{item['metadata'].get('status') or 'ARCHIVED'}"
            for item in _saved_history
        ]
        _history_choice = st.selectbox(
            "选择历史运行（默认最近一次）"
            if st.session_state.get("ui_language", "中文") == "中文"
            else "Select archived run (latest first)",
            options=range(len(_saved_history)),
            format_func=lambda index: _history_labels[index],
            index=0,
            key="evaluation_saved_history_selection",
        )
        _chosen = _saved_history[_history_choice]
        _history_dir = _chosen["directory"]
        _history_meta = _chosen["metadata"]
        _history_results = _read_saved_evaluation_results(_history_dir)
        _history_is_zh = st.session_state.get("ui_language", "中文") == "中文"

        st.caption(
            f"Run: {_history_dir.name}  |  "
            f"Status: {_history_meta.get('status') or '-'}  |  "
            f"Model: {_history_meta.get('model') or '-'}  |  "
            f"Saved: {_history_meta.get('saved_at') or '-'}"
        )
        if _history_results is None:
            st.info(
                "这次运行尚无可读取的评分结果（可能在运行中、失败或归档不完整）。"
                if _history_is_zh
                else "No readable scores for this run (unfinished, failed or incomplete archive)."
            )
        else:
            _history_valid = [
                float(item["percentage"])
                for item in _history_results
                if not item.get("error")
                and item.get("score_status") not in ("N/A_FULL_GAP", "NOT_SCORED_UNMATCHED")
                and isinstance(item.get("percentage"), (int, float))
            ]
            _h1, _h2, _h3 = st.columns(3)
            _h1.metric("案例数" if _history_is_zh else "Cases", len(_history_results))
            _h2.metric("有效评分数" if _history_is_zh else "Scored", len(_history_valid))
            _h3.metric(
                "有效平均分" if _history_is_zh else "Average Valid Score",
                f"{sum(_history_valid) / len(_history_valid):.2f}%" if _history_valid else "-",
            )
            st.dataframe(
                summary_dataframe(_history_results),
                use_container_width=True,
                hide_index=True,
            )
            _archive_json = _history_dir / "evaluation_results.json"
            _archive_csv = _history_dir / "evaluation_summary.csv"
            _download_col1, _download_col2 = st.columns(2)
            with _download_col1:
                st.download_button(
                    "⬇️ 下载历史 JSON" if _history_is_zh else "⬇️ Download Archived JSON",
                    data=_archive_json.read_bytes(),
                    file_name=f"{_history_dir.name}_evaluation_results.json",
                    mime="application/json",
                    key="evaluation_history_json_download",
                    use_container_width=True,
                )
            with _download_col2:
                if _archive_csv.is_file():
                    st.download_button(
                        "⬇️ 下载历史 CSV" if _history_is_zh else "⬇️ Download Archived CSV",
                        data=_archive_csv.read_bytes(),
                        file_name=f"{_history_dir.name}_evaluation_summary.csv",
                        mime="text/csv",
                        key="evaluation_history_csv_download",
                        use_container_width=True,
                    )
            _bank_old = _bank_eval_existing_report(_history_dir)
            if _bank_old is not None:
                with st.expander("🏦 银行专项 Benchmark（历史独立结果）" if _history_is_zh
                                 else "🏦 Banking Benchmark (Archived Sidecar)", expanded=False):
                    _bank_eval_show_report(_bank_old, compact=True)
                    _bank_archive_file = _history_dir / "bank_benchmark_results.json"
                    st.download_button("下载历史银行 Benchmark JSON" if _history_is_zh
                                       else "Download Archived Banking Benchmark JSON",
                                       data=_bank_archive_file.read_bytes(),
                                       file_name=f"{_history_dir.name}_bank_benchmark.json",
                                       mime="application/json", key="evaluation_history_bank_json")

            # Two always-available history controls. Missing language-pack
            # support produces a visible error for that language only.
            _eval_final_render_language_downloads(
                _history_dir, _history_results,
                key_prefix="evaluation_history_final_excel",
                is_chinese=_history_is_zh,
            )
            if _history_results:
                with st.expander(
                    "📝 查看本次历史的逐条 Case 评分详情（点击展开）" if _history_is_zh
                    else "📝 Archived Case scores and reasons (Expand)",
                    expanded=False,
                ):
                    _history_case_index = st.selectbox(
                        "查看历史 Case 详情" if _history_is_zh else "View archived case details",
                        options=range(len(_history_results)),
                        format_func=lambda index: (
                            f"{_history_results[index].get('case_id', f'Case {index + 1}')}  |  "
                            f"{_history_results[index].get('total_score') if _history_results[index].get('total_score') is not None else 'N/A'}"
                            f"/{_history_results[index].get('max_score', 100)}"
                        ),
                        key="evaluation_saved_history_case_selection",
                    )
                    _render_case_score_reasons(_history_results[_history_case_index])
                    with st.expander(
                        "查看原始评分 JSON" if _history_is_zh else "View original scoring JSON",
                        expanded=False,
                    ):
                        st.json(_history_results[_history_case_index], expanded=False)


        # Sidecar-only cross-Run comparison. Never merge different Requirement
        # fingerprints or treat unverified model identity as an actual route.
        _bank_compare_rows = []
        for _item in _saved_history:
            _bank_item = _bank_eval_existing_report(_item["directory"])
            if _bank_item is None:
                continue
            _bank_compare_rows.append({
                "Evaluation Run": _item["directory"].name,
                "Requirement Fingerprint": _bank_item.get("requirement_fingerprint") or "UNAVAILABLE",
                "Generation Model": _bank_item.get("generation_model") or "UNVERIFIED",
                "Generator Prompt": _bank_item.get("generator_prompt_version") or "UNVERIFIED",
                "Risk Recall": _bank_item.get("risk_recall"),
                "Risk Precision": _bank_item.get("risk_precision"),
                "Critical Recall": _bank_item.get("critical_risk_recall"),
                "Evidence Rate": _bank_item.get("evidence_rate"),
                "Mapping Status": _bank_item.get("status") or "N/A",
            })
        if _bank_compare_rows:
            with st.expander("🏦 银行风险 Benchmark：跨评分 Run 对照（同文档）" if _history_is_zh
                             else "🏦 Banking Risk Benchmark: Cross-Run Comparison", expanded=False):
                _bank_doc_fps = sorted({row["Requirement Fingerprint"]
                                       for row in _bank_compare_rows})
                _bank_compare_fp = st.selectbox(
                    "选择原始需求指纹（不同文档不能直接对比）" if _history_is_zh
                    else "Original requirement fingerprint (do not mix datasets)",
                    options=_bank_doc_fps,
                    key="evaluation_history_bank_fingerprint",
                    format_func=lambda value: value[:18] + "..." if len(value) > 25 else value,
                )
                _bank_same_document = [row for row in _bank_compare_rows
                                       if row["Requirement Fingerprint"] == _bank_compare_fp]
                st.dataframe(pd.DataFrame(_bank_same_document), use_container_width=True,
                             hide_index=True)
                st.download_button(
                    "⬇️ 下载当前文档银行实验对照 CSV" if _history_is_zh
                    else "⬇️ Download Same-Document Benchmark Comparison CSV",
                    data=pd.DataFrame(_bank_same_document).to_csv(index=False).encode("utf-8-sig"),
                    file_name="bank_benchmark_same_requirement_runs.csv",
                    mime="text/csv", key="evaluation_history_bank_compare_csv")
                st.caption("仅同一份 Base Requirement 指纹的结果可比较；UNVERIFIED 模型/Prompt "
                           "身份需人工核查，N/A 不应当作 0 分。")


# ============================================================
# Existing Result Loading
# ============================================================
#
# 不再从 data/evaluation/evaluation_results.json 自动加载以前的评分结果。
# 页面只显示当前浏览器会话中刚完成的 Evaluation 结果；
# 历史 latest / archive 文件仍照常保存到磁盘，用于下载、审计与后续 Comparison。
# ============================================================

# ============================================================
# Results
# ============================================================

results = (
    st.session_state.get(
        "evaluation_results"
    )
)

if results:
    st.divider()

    st.header(
        ui_t("Evaluation Results")
    )

    # --------------------------------------------------------
    # Retry only previously failed, requirement-matched cases.
    # Successful cases are kept unchanged.
    # Manual Retry 也使用同一套自适应拆批：
    # 先小批量，再只拆失败 Case，最后才单 Case Retry。
    # --------------------------------------------------------

    failed_scoreable_ids = [
        str(
            result.get(
                "case_id",
                "",
            )
        ).strip()
        for result in results
        if (
            result.get(
                "error"
            )
            and result.get(
                "requirement_match"
            ) == "matched"
            and result.get(
                "score_status"
            ) != "N/A_FULL_GAP"
        )
    ]

    if (
        failed_scoreable_ids
        and enriched_cases
    ):
        if st.button(
            ui_t(f"🔁 Retry Failed Cases ({len(failed_scoreable_ids)})"),
            use_container_width=True,
        ):
            try:
                enriched_by_id = {
                    case_id_of(
                        case,
                        index,
                    ): case
                    for index, case in enumerate(
                        enriched_cases,
                        start=1,
                    )
                }

                retry_cases = [
                    enriched_by_id[
                        case_id
                    ]
                    for case_id in failed_scoreable_ids
                    if case_id in enriched_by_id
                ]

                if not retry_cases:
                    st.warning(
                        ui_t("当前页面没有找到可重新评分的失败 Case。")
                    )
                else:
                    retry_progress = st.progress(
                        0
                    )

                    retry_status = st.empty()
                    _eval_retry_start = time.perf_counter()
                    _eval_retry_epoch = int(time.time() * 1000)
                    retry_elapsed_display = st.empty()
                    _eval_elapsed_widget(retry_elapsed_display, _eval_retry_epoch)

                    def on_retry_progress(
                        current: int,
                        total: int,
                        label: str,
                    ) -> None:
                        _append_evaluation_process(f"人工重试 / Manual retry {current}/{total} | {label}")
                        retry_status.write(
                            f"正在重新评分：{label}"
                        )

                        if total > 0:
                            retry_progress.progress(
                                min(
                                    current / total,
                                    1.0,
                                )
                            )

                    retry_results = (
                        score_cases_resilient(
                            retry_cases,
                            timeout=int(
                                timeout
                            ),
                            rules_path=rules_path,
                            setting_sources=(
                                setting_sources
                            ),
                            model=(
                                model_name.strip()
                                or None
                            ),
                            # 手工 Retry 从更小批次开始，优先稳定性。
                            initial_batch_size=min(
                                3,
                                int(
                                    batch_size
                                ),
                            ),
                            max_single_retries=int(
                                max_single_retries
                            ),
                            progress_callback=(
                                on_retry_progress
                            ),
                            evaluation_run_id=str(
                                Path(st.session_state.get("evaluation_run_dir", "")).name
                            ),
                        )
                    )

                    current_by_id = {
                        str(
                            item.get(
                                "case_id",
                                "",
                            )
                        ).strip(): dict(item)
                        for item in results
                    }

                    for retry_result in retry_results:
                        retry_case_id = str(
                            retry_result.get(
                                "case_id",
                                "",
                            )
                        ).strip()

                        source_case = (
                            enriched_by_id.get(
                                retry_case_id
                            )
                        )

                        retry_result = dict(
                            retry_result
                        )

                        if source_case is not None:
                            retry_result[
                                "requirement_ids"
                            ] = source_case.get(
                                "_evaluation_requirement_ids",
                                [],
                            )

                            retry_result[
                                "requirement_match"
                            ] = source_case.get(
                                "_evaluation_requirement_match",
                                "unknown",
                            )

                        current_by_id[
                            retry_case_id
                        ] = retry_result

                    merged_results = [
                        current_by_id[
                            str(
                                item.get(
                                    "case_id",
                                    "",
                                )
                            ).strip()
                        ]
                        for item in results
                    ]

                    # 更新 latest 副本。
                    save_results_json(
                        merged_results,
                        result_path,
                    )

                    # Retry 属于当前这一次 Evaluation Run，
                    # 因此更新当前归档目录，而不是新建第二个运行目录。
                    current_run_dir_text = str(
                        st.session_state.get(
                            "evaluation_run_dir",
                            "",
                        )
                        or ""
                    ).strip()

                    if current_run_dir_text:
                        current_run_dir = Path(
                            current_run_dir_text
                        )

                        if current_run_dir.exists():
                            save_evaluation_run_outputs(
                                current_run_dir,
                                merged_results,
                            )

                            _eval_final_archive_report(
                                current_run_dir, test_cases, merged_results,
                                input_mode=input_mode,
                                uploaded_file=uploaded_case_file if input_mode == "上传文件" else None,
                                project_path=case_path if input_mode == "项目路径" else "",
                            )

                            retry_scored_count = sum(
                                1
                                for result in merged_results
                                if (
                                    not result.get(
                                        "error"
                                    )
                                    and isinstance(
                                        result.get(
                                            "percentage"
                                        ),
                                        (
                                            int,
                                            float,
                                        ),
                                    )
                                )
                            )

                            retry_failed_count = sum(
                                1
                                for result in merged_results
                                if result.get(
                                    "error"
                                )
                            )

                            save_evaluation_run_metadata(
                                current_run_dir,
                                status="COMPLETED_AFTER_RETRY",
                                timeout=int(
                                    timeout
                                ),
                                batch_size=int(
                                    batch_size
                                ),
                                max_single_retries=int(
                                    max_single_retries
                                ),
                                setting_sources=(
                                    setting_sources
                                ),
                                model=(
                                    model_name.strip()
                                    or None
                                ),
                                total_cases=len(
                                    merged_results
                                ),
                                matched_cases=sum(
                                    1
                                    for result in merged_results
                                    if result.get(
                                        "requirement_match"
                                    ) == "matched"
                                ),
                                scored_cases=(
                                    retry_scored_count
                                ),
                                failed_cases=(
                                    retry_failed_count
                                ),
                                latest_result_path=(
                                    result_path
                                ),
                            )

                    if current_run_dir_text and current_run_dir.exists():
                        try:
                            _exp_retry_meta = json.loads((current_run_dir / "evaluation_metrics.json").read_text(encoding="utf-8"))
                            _exp_save_evaluation_metrics(
                                current_run_dir, status="COMPLETED_AFTER_RETRY",
                                started_at=st.session_state.get("experiment_eval_started_at", _exp_retry_meta.get("saved_at", _exp_now())),
                                offsets=st.session_state.get("experiment_eval_log_offsets", _exp_log_offsets()),
                                model=model_name.strip(),
                                generation_run_id=_exp_retry_meta.get("generation_run_id"),
                                case_source=case_source, gap_status_map=gap_status_map,
                                results=merged_results, rules_path=rules_path,
                                source_provenance=_exp_read_json(
                                    current_run_dir / "generation_source_provenance.json", {}
                                ),
                            )
                            _eval_enrich_archived_usage(current_run_dir)
                        except Exception as _exp_exc:
                            print("[Experiment Logging] retry metrics unavailable:", _exp_exc)

                    st.session_state[
                        "evaluation_results"
                    ] = merged_results

                    results = merged_results

                    _eval_elapsed_widget(retry_elapsed_display, _eval_retry_epoch,
                                         done_seconds=time.perf_counter() - _eval_retry_start)
                    retry_status.success(
                        ui_t("失败 Case 重新评分完成；当前运行归档已同步更新。")
                    )

            except Exception as exc:
                st.error(
                    ui_t(f"失败 Case 重新评分失败：{exc}")
                )

    valid_scores = [
        float(
            result[
                "percentage"
            ]
        )
        for result in results
        if (
            not result.get(
                "error"
            )
            and result.get(
                "score_status"
            ) not in (
                "N/A_FULL_GAP",
                "NOT_SCORED_UNMATCHED",
            )
            and isinstance(
                result.get(
                    "percentage"
                ),
                (
                    int,
                    float,
                ),
            )
        )
    ]

    successfully_scored_count = sum(
        1
        for result in results
        if (
            not result.get(
                "error"
            )
            and result.get(
                "score_status"
            ) not in (
                "N/A_FULL_GAP",
                "NOT_SCORED_UNMATCHED",
            )
            and isinstance(
                result.get(
                    "percentage"
                ),
                (
                    int,
                    float,
                ),
            )
        )
    )

    full_gap_na_count = sum(
        1
        for result in results
        if result.get(
            "score_status"
        ) == "N/A_FULL_GAP"
    )

    eligible_case_count = sum(
        1
        for result in results
        if result.get(
            "score_status"
        ) != "N/A_FULL_GAP"
        and result.get(
            "requirement_match"
        ) == "matched"
    )

    error_count = sum(
        1
        for result in results
        if result.get(
            "error"
        )
    )

    # Result Summary 必须只统计当前 results，不能混用页面上的 match_rows。
    # ERROR 结果会保留 requirement_match，因此评分失败也不会影响 Matched 统计。
    # 这样切换 Human / AI Case 文件后，不会出现 Total Cases=30 但 Matched=39。
    matched_result_count = sum(
        1
        for result in results
        if result.get(
            "requirement_match"
        ) == "matched"
    )

    col1, col2, col3, col4, col5, col6 = (
        st.columns(6)
    )

    with col1:
        st.metric(
            ui_t("Total Cases"),
            len(
                results
            ),
        )

    with col2:
        st.metric(
            ui_t("Requirement Matched"),
            matched_result_count,
        )

    with col3:
        st.metric(
            ui_t("Eligible for Scoring"),
            eligible_case_count,
        )

    with col4:
        st.metric(
            ui_t("Successfully Scored"),
            successfully_scored_count,
        )

    with col5:
        st.metric(
            ui_t("Average Valid Score"),
            (
                f"{sum(valid_scores) / len(valid_scores):.1f}%"
                if valid_scores
                else "-"
            ),
        )

    with col6:
        st.metric(
            ui_t("Full Gap / N/A"),
            full_gap_na_count,
        )

    if error_count:
        st.warning(
            f"Failed / Other Not Scored: {error_count}" if st.session_state.get("ui_language") == "English"
            else f"失败或其他未评分案例：{error_count}"
        )

    summary_df = (
        summary_dataframe(
            results
        )
    )

    st.subheader(
        ui_t("Score Summary")
    )

    st.dataframe(
        summary_df,
        use_container_width=True,
        hide_index=True,
    )

    json_bytes = json.dumps(
        results,
        ensure_ascii=False,
        indent=2,
        default=str,
    ).encode(
        "utf-8"
    )

    csv_bytes = (
        summary_df
        .to_csv(
            index=False
        )
        .encode(
            "utf-8-sig"
        )
    )

    download_col1, download_col2 = (
        st.columns(2)
    )

    with download_col1:
        st.download_button(
            ui_t("⬇️ 下载 Evaluation JSON"),
            data=json_bytes,
            file_name=(
                "evaluation_results.json"
            ),
            mime="application/json",
            use_container_width=True,
        )

    with download_col2:
        st.download_button(
            ui_t("⬇️ 下载 Evaluation CSV"),
            data=csv_bytes,
            file_name=(
                "evaluation_summary.csv"
            ),
            mime="text/csv",
            use_container_width=True,
        )

    # Download existing Excel, or regenerate ONLY the chosen language on click.
    # This is presentation-only and reads the archived original cases + scores.
    _report_dir_text = st.session_state.get("evaluation_run_dir") or ""
    if _report_dir_text and Path(_report_dir_text).is_dir():
        _eval_final_render_language_downloads(
            Path(_report_dir_text), results,
            key_prefix="evaluation_final_current",
            is_chinese=st.session_state.get("ui_language", "中文") == "中文",
        )

    st.subheader(
        "每条 Case 的具体评分与理由" if st.session_state.get("ui_language", "中文") == "中文"
        else "Case Scores and Explanations"
    )

    # Explanation-only UI: scores, prompts, rules and saved result JSON remain unchanged.
    with st.expander(
        "📝 Why did each Test Case receive its score? (Expand)"
        if st.session_state.get("ui_language", "中文") == "English"
        else "📝 每条 Test Case 为什么得到这个分数？（点击展开）",
        expanded=False,
    ):
        _reason_case_index = st.selectbox(
            "Choose a Test Case" if st.session_state.get("ui_language", "中文") == "English"
            else "选择要查看评分理由的 Test Case",
            options=range(len(results)),
            format_func=lambda index: (
                f"{results[index].get('case_id', f'Case {index + 1}')}  |  "
                f"{results[index].get('total_score') if results[index].get('total_score') is not None else 'N/A'}"
                f"/{results[index].get('max_score', 100)}"
            ),
            key="evaluation_case_score_reasons_selection",
        )
        _render_case_score_reasons(results[_reason_case_index])




# ============================================================
# Step 5 — Optional, independent Banking Benchmark, AFTER existing scores.
# Does not modify original four scoring steps, model call, rubric or Excel.
# ============================================================
if results:
    with st.expander("🏦 5. 银行专项 Benchmark（可选）" if st.session_state.get("ui_language", "中文") == "中文"
                     else "🏦 5. Banking Risk Benchmark (Optional)", expanded=False):
        _bank_run_text = str(st.session_state.get("evaluation_run_dir") or "")
        _bank_run_dir = Path(_bank_run_text) if _bank_run_text else None
        if _bank_run_dir is None or not _bank_run_dir.is_dir():
            st.info("N/A（未找到本次独立评分归档；原有评分不受影响）")
        else:
            _bank_cases, _bank_source, _bank_source_error = _bank_eval_archive_inputs(_bank_run_dir)
            st.caption("直接复用本次已评分的 UAT；不增加 Risk ID Excel 列、不重新调用评分模型。")
            if not _bank_source_error:
                _bank_template = _bank_blank_template(_bank_source)
                st.download_button(
                    "⬇️ 下载当前业务文档的人工 Gold 模板",
                    data=json.dumps(_bank_template, ensure_ascii=False, indent=2).encode("utf-8"),
                    file_name="bank_gold_template.json", mime="application/json",
                    key="bank_gold_template_download")
            else:
                st.warning(_bank_source_error)
            _bank_uploaded = st.file_uploader("上传人工标注的 Gold Standard JSON（可选）",
                                              type=["json"], key="bank_gold_upload")
            if _bank_uploaded is not None:
                try:
                    _bank_current_report = _bank_eval_report_for_run(
                        _bank_run_dir, uploaded_gold=_bank_uploaded.getvalue())
                except (OSError, ValueError, TypeError) as _bank_err:
                    st.error("BANK Benchmark 无法保存独立报告：" + str(_bank_err))
                    _bank_current_report = _bank_eval_existing_report(_bank_run_dir)
            else:
                _bank_current_report = _bank_eval_existing_report(_bank_run_dir)
                if _bank_current_report is None:
                    try:
                        _bank_current_report = _bank_eval_report_for_run(_bank_run_dir)
                    except (OSError, ValueError, TypeError):
                        _bank_current_report = None
            if _bank_current_report:
                _bank_eval_show_report(_bank_current_report)
                _bank_json = _bank_run_dir / "bank_benchmark_results.json"
                _bank_csv = _bank_run_dir / "bank_benchmark_results.csv"
                if _bank_json.is_file() and _bank_csv.is_file():
                    _bank_c1, _bank_c2 = st.columns(2)
                    with _bank_c1:
                        st.download_button("⬇️ 银行 Benchmark JSON", data=_bank_json.read_bytes(),
                                           file_name="bank_benchmark_results.json",
                                           mime="application/json", key="bank_current_download_json")
                    with _bank_c2:
                        st.download_button("⬇️ 银行 Benchmark CSV", data=_bank_csv.read_bytes(),
                                           file_name="bank_benchmark_results.csv", mime="text/csv",
                                           key="bank_current_download_csv")
            if _bank_uploaded is not None and _bank_source and _bank_current_report and \
                    _bank_current_report.get("status") in ("COMPLETE", "PARTIAL_MAPPING", "N/A_UNMAPPED"):
                if st.button("将本次人工 Gold 保存到本地知识登记册（供相同文档的 12 组实验复用）",
                             key="bank_register_gold"):
                    _gold_fp = _bank_fingerprint(_bank_source)
                    _registry = Path(__file__).resolve().parent / "data" / "evaluation" / "bank_gold"
                    _registry.mkdir(parents=True, exist_ok=True)
                    (_registry / f"{_gold_fp}.json").write_bytes(_bank_uploaded.getvalue())
                    st.success("已登记：同一 Base Requirement 的后续评分会自动匹配这份 Gold。")
            st.caption("Recall/Precision 使用人工风险目录和人工匹配规则；Evidence Rate 为人工证据锚定率。"
                       "映射不足时不把 N/A 解释成模型质量差；原有 100 分制始终独立。")
