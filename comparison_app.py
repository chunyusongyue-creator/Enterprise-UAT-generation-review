from __future__ import annotations

import io
import json
import math
import re
import hashlib
import tempfile
from collections import defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median
from typing import Any

import pandas as pd
import streamlit as st
from openpyxl import load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from src.document.document_parser import DocumentParser
from src.requirements.requirement_extractor import RequirementExtractor


# ============================================================
# Page Config
# ============================================================

st.set_page_config(
    page_title="UAT Score Comparison",
    page_icon="📈",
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
_UI_EN.update({'🌐 Language / 语言': '🌐 Language / 语言', '可选上传同一 AI Run 的 UAT_Initial 评分结果，用于比较 Generator 初始输出、Reviewer/Repair 后 Final 输出与 Human baseline。必须先用同一最终 Evaluation Rubric 对 UAT_Initial 单独评分。': 'Optionally upload initial UAT evaluation results from the same AI run for comparison with final UAT and human results. Use the same scoring rubric for all.', 'Primary Fair Quality = Shared-Requirement Macro Average。先在每个双方共有 Requirement 内求平均，再让 Requirement 等权，减少 Case 数量不同和 Full-Gap 单边缺失造成的偏差。': 'Primary fair quality is the shared-requirement macro average. Each shared requirement has equal weight to reduce bias from uneven case counts or one-sided full gaps.', 'Base 与 Enhanced Requirement 均未上传：当前 Comparison 使用 evaluation_results 中已出现的 Requirement ID 进行结果对比。完整 Requirement Coverage 分母无法恢复，因此 Coverage 仅表示已观察到的 Requirement Scope。': 'No base or enhanced requirements provided. Comparison uses the requirement IDs in evaluation results; coverage describes only the observed scope because the full denominator is unavailable.', '两边评分维度名称不一致。很可能一边是旧版 Requirement Coverage，另一边是新版 Requirement Alignment and Scenario Coverage。请用同一版 evaluation_rules.json 对 AI 和 Human 全部重新评分后再作为正式结果。': 'Dimension names differ between datasets. Rescore AI and human cases using the same evaluation_rules.json before formal comparison.', '人工 Pair 文件已读取，但没有得到可用的一对一评分 Pair。请检查 Case ID、Same Test Intent 和 Requirement ID。': 'The manual pair file was loaded, but no usable one-to-one scored pairs were found. Check case IDs, test intent and requirement IDs.', 'Excel 包含 Summary、Coverage_Summary、Per_Requirement、All_Case_Scores、Shared_Scope_Cases、Dimension_Comparison、Score_Distribution、Requirement_Reference、Methodology；如提供对应输入，还会增加 Matched_Scenario_Pairs、Auto_Matched_Pairs、Pair_Sensitivity 和 Pipeline_Ablation。': 'The Excel report includes summary, coverage, per-requirement results, case scores, dimensions, score distributions, references and methodology, plus optional matched-scenario and ablation worksheets.', '归档包含 comparison.xlsx、双方 evaluation_results 和 comparison_metadata.json；如上传 Base Requirement、Requirements_Enhanced.json、Raw UAT、AI Initial 评分或人工确认 Pair，也会一起保存。最新副本同时写入 data/comparison/comparison_latest.xlsx。': 'The archive includes the comparison workbook, evaluation results and metadata, plus any uploaded reference, raw UAT, initial-scoring or manual-pair files.'})

_UI_ZH.update({'#### AI Call Summary': '#### AI 调用统计', '#### Test Type Distribution': '#### 测试类型分布', '#### Reviewer Duplicate / Similar Findings': '#### 审核发现的重复与相似案例', '#### Initial UAT': '#### 初始测试案例', '#### Final UAT': '#### 最终测试案例', 'Initial Excel：': '初始案例 Excel：', 'Final Excel：': '最终案例 Excel：', 'Manual / Requirement-level / Other': '人工审核／需求级／其他', '### Recommendations': '### 改进建议', '### Weaknesses': '### 存在的问题', '### Strengths': '### 优点', '### Dimension Scores': '### 各维度得分', 'Evaluation Initial Batch Size': '初始评分批次大小', 'Requirement': '需求数量', 'Initial UAT': '初始测试案例', 'Final UAT': '最终测试案例', 'Final Coverage': '最终覆盖率', 'Python Quality': 'Python 质量检查', 'Reviewer': 'AI 语义审核', 'Requirement Extraction': '需求提取', 'Repair Batch LLM': '批次修复模型', 'Type': '测试类型', 'Priority': '优先级', 'Test Case ID': '测试案例编号', 'Requirement ID': '需求编号', 'Scenario': '测试场景', 'Test Steps': '测试步骤', 'Expected Result': '预期结果', 'Preconditions': '前置条件', 'Test Data': '测试数据', 'DEMO': '演示模式', '已执行 Repair': '已执行修复', '最终待处理 Issue': '最终待处理问题', '全部 Requirement': '全部需求', '当前测试集 Coverage': '当前测试集覆盖率', '已确认 Coverage': '已确认覆盖率', '#### 人工审核阶段实时 Coverage': '#### 人工审核阶段实时覆盖率', '#### 实时 Requirement ↔ Test Case Traceability': '#### 实时需求与测试案例追溯关系', 'Positive': '正向测试', 'Negative': '负向测试', 'Boundary': '边界测试', 'High': '高', 'Medium': '中', 'Low': '低', 'PASS': '通过', 'FAIL': '失败', 'of current cases': '占当前案例', 'Run ID': '运行编号', 'Case Source': '案例来源'})
_UI_EN.update({'已执行 Repair': 'Repairs Executed', '最终待处理 Issue': 'Outstanding Issues', '全部 Requirement': 'Total Requirements', '当前测试集 Coverage': 'Current Dataset Coverage', '#### 人工审核阶段实时 Coverage': '#### Live Coverage During Manual Review'})


# Comparison-page display translations: keep data, keys, file names and calculation unchanged.
_UI_EN.update({
    "Matched Scenario 文字相似度阈值": "Matched Scenario Text Similarity Threshold",
    "Optional: Upload Raw UAT for": "Optional: Upload Raw UAT for",
    "推荐最终论文使用人工确认 Pair。至少包含 Left/AI Case ID 与 Right/Human Case ID；可增加 Same Test Intent、Requirement ID、Reason。若上传成功，人工确认 Pair 将作为主 Matched Pair 结果；文字相似度只作为敏感性分析。": (
        "For formal research, manually confirmed pairs are recommended. Include Left/AI Case ID and Right/Human Case ID; optional fields include Same Test Intent, Requirement ID and Reason. Valid manual pairs take priority; text similarity is only a sensitivity check."
    ),
    "正式主结果建议使用 0.30。页面同时固定计算 0.20 / 0.30 / 0.40 Sensitivity Check。只在 Requirement 相同、且正/负场景极性不冲突的 Case 之间匹配；这是确定性的文本相似度，不是 AI 语义判断。": (
        "The recommended primary threshold is 0.30. Sensitivity checks are also calculated at 0.20, 0.30 and 0.40. Pairs must share a requirement and compatible positive/negative test types. Matching is deterministic text similarity, not AI semantic evaluation."
    ),
})
_UI_ZH.update({
    "Matched Scenario 文字相似度阈值": "匹配场景文字相似度阈值",
})


# Centralized optional Argos setup, shared with other Streamlit pages.
from src.utils.offline_translator import ensure_language_pack, ui_display_only


def _ui_display_only(value):
    return ui_display_only(value, st.session_state.get("ui_language", "中文"))


def ui_t(value):
    """Translate only complete UI labels; never substitute fragments in source data."""
    if not isinstance(value, str):
        return value
    language = st.session_state.get("ui_language", "中文")
    if language == "中文":
        return _UI_ZH.get(value, value)
    translated = _UI_EN.get(value)
    return translated if translated is not None else _ui_display_only(value)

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

st.sidebar.selectbox("🌐 Language / 语言", ["中文", "English"],
                     key="ui_language", help="Switch display language only / 仅切换界面文字")
ensure_language_pack()  # First page opened installs the optional zh->en language pack once.
st.sidebar.checkbox(ui_t("Demo 简洁显示 / Compact demo view"), value=True,
                    key="ui_compact_demo",
                    help="Show a cleaner interface; data, functions and logs remain unchanged.")
st.sidebar.caption("对比计算模型：不调用大模型（仅 Python）" if st.session_state.get("ui_language") == "中文" else "Comparison model: None (Python only)")

if st.session_state.get("ui_compact_demo", True):
    st.markdown("""<style>
       div[data-testid="stCaptionContainer"] { display:none; }
       /* Keep controls, file upload, metrics, errors, code logs and downloads. */
       div[data-testid="stVerticalBlock"] { row-gap: .55rem; }
    </style>""", unsafe_allow_html=True)


st.title(ui_t("📈 CodeBuddy AI — UAT Score Comparison"))

with st.expander(ui_t("ℹ️ 项目说明 / About this page"), expanded=False):
    st.caption(
        ui_t("上传两份已经完成的 Evaluation 评分结果即可进行对比。"
    "Base Requirement 与 Requirements_Enhanced.json 都是可选参考；"
    "Base 支持 JSON / Word / PDF / Markdown / TXT / Excel / CSV / TSV。"
    "该页面不会重新调用 CodeBuddy，只使用 Python 对现有评分做公平对比，并生成 Excel 报告。")
)


# ============================================================
# Constants
# ============================================================

RESULT_LIST_KEYS = (
    "results",
    "evaluation_results",
    "score_results",
    "cases",
    "data",
)

N_A_STATUSES = {
    "N/A_FULL_GAP",
    "NOT_SCORED_UNMATCHED",
}

SCORE_BANDS = (
    ("90–100", 90.0, 100.000001),
    ("80–89", 80.0, 90.0),
    ("70–79", 70.0, 80.0),
    ("60–69", 60.0, 70.0),
    ("<60", -1e9, 60.0),
)


# ============================================================
# Generic Helpers
# ============================================================

def safe_float(value: Any) -> float | None:
    if value in (None, ""):
        return None

    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    if math.isnan(number) or math.isinf(number):
        return None

    return number


def normalize_requirement_ids(value: Any) -> list[str]:
    if value in (None, "", []):
        return []

    if isinstance(value, (list, tuple, set)):
        raw_parts = [
            str(item)
            for item in value
            if item not in (None, "")
        ]
    else:
        raw_parts = [str(value)]

    result: list[str] = []
    seen: set[str] = set()

    for raw in raw_parts:
        req_matches = re.findall(
            r"\bREQ-\d+\b",
            raw,
            flags=re.IGNORECASE,
        )

        candidates = (
            req_matches
            if req_matches
            else re.split(
                r"[,;|/，；、\s]+",
                raw,
            )
        )

        for candidate in candidates:
            normalized = candidate.strip().upper()

            if (
                normalized
                and normalized not in seen
            ):
                seen.add(normalized)
                result.append(normalized)

    return result


def normalize_result_records(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [
            item
            for item in data
            if isinstance(item, dict)
        ]

    if isinstance(data, dict):
        for key in RESULT_LIST_KEYS:
            value = data.get(key)

            if isinstance(value, list):
                return [
                    item
                    for item in value
                    if isinstance(item, dict)
                ]

        if (
            "case_id" in data
            or "test_case_id" in data
            or "Case ID" in data
        ):
            return [data]

    return []


def load_evaluation_results_bytes(
    raw: bytes,
) -> list[dict[str, Any]]:
    payload = json.loads(
        raw.decode("utf-8-sig")
    )

    records = normalize_result_records(
        payload
    )

    if not records:
        raise ValueError(
            "评分 JSON 中没有识别到 Evaluation Result 列表。"
        )

    normalized: list[dict[str, Any]] = []

    for index, item in enumerate(
        records,
        start=1,
    ):
        case_id = str(
            item.get(
                "case_id",
                item.get(
                    "test_case_id",
                    item.get(
                        "Case ID",
                        f"CASE-{index}",
                    ),
                ),
            )
            or f"CASE-{index}"
        ).strip()

        requirement_ids = normalize_requirement_ids(
            item.get(
                "requirement_ids",
                item.get(
                    "requirement_id",
                    item.get(
                        "Requirement ID",
                        "",
                    ),
                ),
            )
        )

        percentage = safe_float(
            item.get("percentage")
        )

        total_score = safe_float(
            item.get("total_score")
        )

        max_score = safe_float(
            item.get("max_score")
        )

        if (
            percentage is None
            and total_score is not None
            and max_score
            and max_score > 0
        ):
            percentage = (
                total_score
                / max_score
                * 100.0
            )

        score_status = str(
            item.get(
                "score_status",
                "",
            )
            or ""
        ).strip().upper()

        error = str(
            item.get(
                "error",
                "",
            )
            or ""
        ).strip()

        requirement_match = str(
            item.get(
                "requirement_match",
                "",
            )
            or ""
        ).strip().lower()

        dimensions = item.get(
            "dimensions",
            [],
        )

        if not isinstance(
            dimensions,
            list,
        ):
            dimensions = []

        normalized.append({
            "case_id": case_id,
            "requirement_ids": requirement_ids,
            "requirement_match": requirement_match,
            "percentage": percentage,
            "total_score": total_score,
            "max_score": max_score,
            "score_status": score_status,
            "gap_type": str(
                item.get(
                    "gap_type",
                    "",
                )
                or ""
            ).strip().upper(),
            "error": error,
            "not_scored_reason": str(
                item.get(
                    "not_scored_reason",
                    "",
                )
                or ""
            ).strip(),
            "dimensions": dimensions,
            "strengths": item.get(
                "strengths",
                [],
            ),
            "weaknesses": item.get(
                "weaknesses",
                [],
            ),
            "recommendations": item.get(
                "recommendations",
                [],
            ),
            "evaluation_rubric_name": str(
                item.get(
                    "evaluation_rubric_name",
                    "",
                )
                or ""
            ).strip(),
            "evaluation_rubric_version": str(
                item.get(
                    "evaluation_rubric_version",
                    "",
                )
                or ""
            ).strip(),
        })

    return normalized


def load_enhanced_requirements_bytes(
    raw: bytes,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
]:
    payload = json.loads(
        raw.decode("utf-8-sig")
    )

    if isinstance(payload, list):
        requirements = payload
        metadata = {
            "run_id": "",
            "stage": "",
            "count": len(payload),
        }

    elif isinstance(payload, dict):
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
                f"{requirement_id}"
            )

        requirement[
            "requirement_id"
        ] = requirement_id

        requirement_map[
            requirement_id
        ] = requirement

    metadata["count"] = len(
        requirement_map
    )

    return (
        requirement_map,
        metadata,
    )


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


def load_base_requirements_bytes(
    raw: bytes,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
]:
    return load_enhanced_requirements_bytes(
        raw
    )


def _sanitize_requirement_table_cell(
    value: Any,
) -> str:
    if value is None:
        return ""

    try:
        if pd.isna(value):
            return ""
    except Exception:
        pass

    value_text = str(value).strip()

    if (
        not value_text
        or value_text.lower() == "nan"
    ):
        return ""

    return (
        value_text
        .replace("\r\n", " ")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("|", "／")
    )


def _dataframes_to_requirement_text(
    sheets: dict[str, pd.DataFrame],
) -> str:
    blocks: list[str] = []
    table_index = 0

    for _, dataframe in sheets.items():
        if (
            dataframe is None
            or dataframe.empty
        ):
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

            while (
                row
                and not row[-1]
            ):
                row.pop()

            if any(row):
                rows.append(
                    row
                )

        if not rows:
            continue

        header_start = None
        detect_header = getattr(
            RequirementExtractor,
            "_detect_requirement_header",
            None,
        )

        if callable(
            detect_header
        ):
            for index, row in enumerate(
                rows[:50]
            ):
                try:
                    if (
                        detect_header(
                            row
                        )
                        is not None
                    ):
                        header_start = index
                        break
                except Exception:
                    break

        if header_start is not None:
            rows = rows[
                header_start:
            ]

        if not rows:
            continue

        table_index += 1
        lines = [
            f"[Table {table_index}]"
        ]

        lines.extend(
            " | ".join(
                row
            )
            for row in rows
        )

        blocks.append(
            "\n".join(
                lines
            )
        )

    return "\n\n".join(
        blocks
    )


def load_base_requirements_source_bytes(
    raw: bytes,
    filename: str,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, Any],
]:
    """
    Build Base Requirements directly from a common Requirement source.

    Supported:
    JSON / DOCX / PDF / MD / Markdown / TXT /
    XLSX / XLS / XLSM / XLSB / ODS / CSV / TSV.

    Python-only: no CodeBuddy and no AI Requirement Enhancement.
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

        metadata = dict(
            metadata
        )
        metadata.setdefault(
            "source_format",
            "json",
        )
        metadata.setdefault(
            "source_filename",
            str(
                filename or ""
            ).strip(),
        )

        return (
            requirement_map,
            metadata,
        )

    document_text = ""
    source_format = (
        suffix.lstrip(".")
    )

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
                temp_file.write(
                    raw
                )
                temp_path = Path(
                    temp_file.name
                )

            parser = DocumentParser()
            document_text = (
                parser.parse(
                    str(
                        temp_path
                    )
                )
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
            document_text = (
                raw.decode(
                    "utf-8-sig"
                )
            )
        except UnicodeDecodeError:
            document_text = (
                raw.decode(
                    "gb18030"
                )
            )

    elif suffix in {
        ".xlsx",
        ".xls",
        ".xlsm",
        ".xlsb",
        ".ods",
    }:
        try:
            excel_sheets = (
                pd.read_excel(
                    io.BytesIO(
                        raw
                    ),
                    sheet_name=None,
                    header=None,
                    dtype=str,
                    keep_default_na=False,
                )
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
                dataframe = (
                    pd.read_csv(
                        io.BytesIO(
                            raw
                        ),
                        sep=separator,
                        header=None,
                        dtype=str,
                        keep_default_na=False,
                        encoding=encoding,
                    )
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
            "支持 JSON / DOCX / PDF / MD / TXT / "
            "XLSX / XLS / XLSM / XLSB / ODS / CSV / TSV。"
        )

    if not str(
        document_text or ""
    ).strip():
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
            for field in (
                BASE_REQUIREMENT_SNAPSHOT_FIELDS
            )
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

        if (
            requirement_id
            in requirement_map
        ):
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
        "stage": (
            "python_base_from_source"
        ),
        "count": len(
            requirement_map
        ),
        "source_format": (
            source_format
        ),
        "source_filename": str(
            filename or ""
        ).strip(),
    }

    return (
        requirement_map,
        metadata,
    )


def source_requirement_id(
    requirement: dict[str, Any],
) -> str:
    source_section = str(
        requirement.get(
            "source_section",
            "",
        )
        or ""
    )

    patterns = (
        r"原编号\s*([A-Za-z]+\d+(?:\.\d+)?)",
        r"\b([TF]\d+(?:\.\d+)?)\b",
    )

    for pattern in patterns:
        match = re.search(
            pattern,
            source_section,
            flags=re.IGNORECASE,
        )

        if match:
            return match.group(1).upper()

    return ""


def is_scored(
    result: dict[str, Any],
) -> bool:
    if result.get("error"):
        return False

    if result.get(
        "score_status"
    ) in N_A_STATUSES:
        return False

    return isinstance(
        result.get("percentage"),
        (int, float),
    )


def scored_results(
    results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        result
        for result in results
        if is_scored(result)
    ]


def result_requirement_set(
    results: list[dict[str, Any]],
    *,
    scored_only: bool = True,
) -> set[str]:
    result_set: set[str] = set()

    for result in results:
        if (
            scored_only
            and not is_scored(result)
        ):
            continue

        for requirement_id in result.get(
            "requirement_ids",
            [],
        ):
            result_set.add(
                requirement_id
            )

    return result_set


def case_is_in_requirement_scope(
    result: dict[str, Any],
    scope_ids: set[str],
) -> bool:
    requirement_ids = result.get(
        "requirement_ids",
        [],
    )

    if not requirement_ids:
        return False

    # 严格口径：
    # 一个 Case 如果引用多个 Requirement，
    # 必须全部位于双方共有 Scope 内才纳入 Shared Scope。
    return all(
        requirement_id in scope_ids
        for requirement_id in requirement_ids
    )


def mean_or_none(
    values: list[float],
) -> float | None:
    if not values:
        return None

    return sum(values) / len(values)


def median_or_none(
    values: list[float],
) -> float | None:
    if not values:
        return None

    return float(
        median(values)
    )


def fmt_score(
    value: float | None,
) -> str:
    if value is None:
        return "-"

    return f"{value:.1f}"


def basic_metrics(
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    valid = scored_results(
        results
    )

    scores = [
        float(
            result["percentage"]
        )
        for result in valid
    ]

    return {
        "total_cases": len(results),
        "scored_cases": len(valid),
        "na_full_gap": sum(
            1
            for result in results
            if result.get(
                "score_status"
            ) == "N/A_FULL_GAP"
        ),
        "unmatched_or_other_na": sum(
            1
            for result in results
            if result.get(
                "score_status"
            ) == "NOT_SCORED_UNMATCHED"
        ),
        "errors": sum(
            1
            for result in results
            if bool(
                result.get("error")
            )
        ),
        "average": (
            mean_or_none(
                scores
            )
        ),
        "median": (
            median_or_none(
                scores
            )
        ),
        "minimum": (
            min(scores)
            if scores
            else None
        ),
        "maximum": (
            max(scores)
            if scores
            else None
        ),
        "score_ge_80": (
            sum(
                score >= 80
                for score in scores
            )
            / len(scores)
            if scores
            else None
        ),
        "score_ge_90": (
            sum(
                score >= 90
                for score in scores
            )
            / len(scores)
            if scores
            else None
        ),
    }


def per_requirement_stats(
    results: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    bucket: dict[
        str,
        list[float],
    ] = defaultdict(list)

    case_ids_by_requirement: dict[
        str,
        list[str],
    ] = defaultdict(list)

    for result in scored_results(
        results
    ):
        score = float(
            result["percentage"]
        )

        for requirement_id in result.get(
            "requirement_ids",
            [],
        ):
            bucket[
                requirement_id
            ].append(
                score
            )

            case_ids_by_requirement[
                requirement_id
            ].append(
                result["case_id"]
            )

    output: dict[
        str,
        dict[str, Any],
    ] = {}

    for requirement_id, scores in (
        bucket.items()
    ):
        output[
            requirement_id
        ] = {
            "count": len(scores),
            "average": (
                sum(scores)
                / len(scores)
            ),
            "minimum": min(scores),
            "maximum": max(scores),
            "case_ids": (
                case_ids_by_requirement[
                    requirement_id
                ]
            ),
        }

    return output


def shared_requirement_macro_average(
    results: list[dict[str, Any]],
    shared_requirement_ids: set[str],
) -> float | None:
    stats = per_requirement_stats(
        results
    )

    values = [
        stats[
            requirement_id
        ]["average"]
        for requirement_id in sorted(
            shared_requirement_ids
        )
        if requirement_id in stats
    ]

    return mean_or_none(
        values
    )


def dimension_stats(
    results: list[dict[str, Any]],
) -> dict[str, dict[str, float]]:
    score_bucket: dict[
        str,
        list[float],
    ] = defaultdict(list)

    raw_bucket: dict[
        str,
        list[float],
    ] = defaultdict(list)

    max_bucket: dict[
        str,
        list[float],
    ] = defaultdict(list)

    for result in scored_results(
        results
    ):
        dimensions = result.get(
            "dimensions",
            [],
        )

        for dimension in dimensions:
            if not isinstance(
                dimension,
                dict,
            ):
                continue

            name = str(
                dimension.get(
                    "name",
                    "",
                )
                or ""
            ).strip()

            score = safe_float(
                dimension.get("score")
            )

            max_score = safe_float(
                dimension.get(
                    "max_score"
                )
            )

            if (
                not name
                or score is None
                or max_score is None
                or max_score <= 0
            ):
                continue

            score_bucket[
                name
            ].append(
                score
                / max_score
                * 100.0
            )

            raw_bucket[
                name
            ].append(
                score
            )

            max_bucket[
                name
            ].append(
                max_score
            )

    output: dict[
        str,
        dict[str, float],
    ] = {}

    for name, percentages in (
        score_bucket.items()
    ):
        output[name] = {
            "average_percentage": (
                sum(percentages)
                / len(percentages)
            ),
            "case_count": float(
                len(percentages)
            ),
            "average_raw_score": (
                sum(
                    raw_bucket[name]
                )
                / len(
                    raw_bucket[name]
                )
            ),
            "average_max_score": (
                sum(
                    max_bucket[name]
                )
                / len(
                    max_bucket[name]
                )
            ),
        }

    return output


def build_score_band_rows(
    left_results: list[dict[str, Any]],
    right_results: list[dict[str, Any]],
    left_label: str,
    right_label: str,
) -> list[dict[str, Any]]:
    left_scores = [
        float(
            result["percentage"]
        )
        for result in scored_results(
            left_results
        )
    ]

    right_scores = [
        float(
            result["percentage"]
        )
        for result in scored_results(
            right_results
        )
    ]

    rows = []

    for band_name, lower, upper in (
        SCORE_BANDS
    ):
        left_count = sum(
            lower <= score < upper
            for score in left_scores
        )

        right_count = sum(
            lower <= score < upper
            for score in right_scores
        )

        rows.append({
            "Score Band": band_name,
            f"{left_label} Count": (
                left_count
            ),
            f"{left_label} Share": (
                left_count
                / len(left_scores)
                if left_scores
                else 0.0
            ),
            f"{right_label} Count": (
                right_count
            ),
            f"{right_label} Share": (
                right_count
                / len(right_scores)
                if right_scores
                else 0.0
            ),
        })

    return rows


# ============================================================
# Raw UAT / Scenario Matching Helpers
# ============================================================

CASE_ID_ALIASES = (
    "case_id",
    "test_case_id",
    "testcase_id",
    "test_case_no",
    "test_case_number",
    "id",
    "Case ID",
    "Test Case ID",
    "TC_ID",
)

REQ_ID_ALIASES = (
    "requirement_ids",
    "requirement_id",
    "requirement_no",
    "req_id",
    "Requirement IDs",
    "Requirement ID",
    "REQ_ID",
    "Related Requirement ID",
)

SOURCE_REQ_ID_ALIASES = (
    "source_requirement_id",
    "Source Requirement ID",
    "Source Requirement IDs",
    "Source Req ID",
    "Original Requirement ID",
)

SCENARIO_ALIASES = (
    "scenario",
    "test_scenario",
    "test_case_scenario",
    "title",
    "test_case_title",
    "Scenario",
    "Test Scenario",
    "Test Case Title",
    "Title",
    "Human Test Scenario Group",
)

EXPECTED_ALIASES = (
    "expected_result",
    "expected_results",
    "expected",
    "Expected Result",
    "Expected Results",
)

TEST_DATA_ALIASES = (
    "test_data",
    "data",
    "Test Data",
    "Data",
)

STEPS_ALIASES = (
    "test_steps",
    "steps",
    "Test Steps",
    "Steps",
)

TEST_TYPE_ALIASES = (
    "test_type",
    "case_type",
    "Test Type",
    "Case Type",
)


def first_nonempty(
    row: dict[str, Any],
    aliases: tuple[str, ...],
) -> Any:
    for key in aliases:
        value = row.get(key)

        if value not in (
            None,
            "",
            [],
        ):
            return value

    return ""


def source_to_internal_map(
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
) -> dict[str, str]:
    mapping: dict[str, str] = {}

    for requirement_id, requirement in (
        requirement_map.items()
    ):
        source_id = source_requirement_id(
            requirement
        )

        if source_id:
            mapping[
                source_id.upper()
            ] = requirement_id

    return mapping


def normalize_source_requirement_ids(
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
        raw_values = [
            str(item)
            for item in value
            if item not in (
                None,
                "",
            )
        ]
    else:
        raw_values = [str(value)]

    result: list[str] = []
    seen: set[str] = set()

    for raw in raw_values:
        matches = re.findall(
            r"\b[A-Za-z]+\d+(?:\.\d+)?\b",
            raw,
        )

        candidates = (
            matches
            if matches
            else re.split(
                r"[,;|/，；、\s]+",
                raw,
            )
        )

        for candidate in candidates:
            normalized = (
                candidate
                .strip()
                .upper()
            )

            if (
                normalized
                and normalized not in seen
            ):
                seen.add(
                    normalized
                )
                result.append(
                    normalized
                )

    return result


def dataframe_to_case_records(
    dataframe: pd.DataFrame,
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
) -> list[dict[str, Any]]:
    source_map = source_to_internal_map(
        requirement_map
    )

    records: list[dict[str, Any]] = []

    for index, raw_row in enumerate(
        dataframe.fillna("").to_dict(
            orient="records"
        ),
        start=1,
    ):
        row = {
            str(key).strip(): value
            for key, value in raw_row.items()
        }

        case_id = str(
            first_nonempty(
                row,
                CASE_ID_ALIASES,
            )
            or f"CASE-{index}"
        ).strip()

        requirement_ids = (
            normalize_requirement_ids(
                first_nonempty(
                    row,
                    REQ_ID_ALIASES,
                )
            )
        )

        if not requirement_ids:
            source_ids = (
                normalize_source_requirement_ids(
                    first_nonempty(
                        row,
                        SOURCE_REQ_ID_ALIASES,
                    )
                )
            )

            for source_id in source_ids:
                internal_id = (
                    source_map.get(
                        source_id
                    )
                )

                if (
                    internal_id
                    and internal_id
                    not in requirement_ids
                ):
                    requirement_ids.append(
                        internal_id
                    )

        scenario = str(
            first_nonempty(
                row,
                SCENARIO_ALIASES,
            )
            or ""
        ).strip()

        expected = str(
            first_nonempty(
                row,
                EXPECTED_ALIASES,
            )
            or ""
        ).strip()

        test_data = str(
            first_nonempty(
                row,
                TEST_DATA_ALIASES,
            )
            or ""
        ).strip()

        steps = str(
            first_nonempty(
                row,
                STEPS_ALIASES,
            )
            or ""
        ).strip()

        test_type = str(
            first_nonempty(
                row,
                TEST_TYPE_ALIASES,
            )
            or ""
        ).strip()

        records.append({
            "case_id": case_id,
            "requirement_ids": (
                requirement_ids
            ),
            "scenario": scenario,
            "expected_result": expected,
            "test_data": test_data,
            "test_steps": steps,
            "test_type": test_type,
        })

    return records


def dataframe_case_likelihood_score(
    dataframe: pd.DataFrame,
) -> int:
    columns = {
        str(column).strip()
        for column in dataframe.columns
    }

    score = 0

    if any(
        alias in columns
        for alias in CASE_ID_ALIASES
    ):
        score += 5

    if any(
        alias in columns
        for alias in REQ_ID_ALIASES
    ):
        score += 4

    if any(
        alias in columns
        for alias in SOURCE_REQ_ID_ALIASES
    ):
        score += 4

    if any(
        alias in columns
        for alias in SCENARIO_ALIASES
    ):
        score += 3

    if any(
        alias in columns
        for alias in EXPECTED_ALIASES
    ):
        score += 2

    score += min(
        len(dataframe),
        100,
    ) // 10

    return score


def load_raw_uat_bytes(
    raw: bytes,
    file_name: str,
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
) -> tuple[
    list[dict[str, Any]],
    str,
]:
    suffix = Path(
        file_name
    ).suffix.lower()

    if suffix in (
        ".xlsx",
        ".xls",
    ):
        sheets = pd.read_excel(
            io.BytesIO(raw),
            sheet_name=None,
        )

        if not sheets:
            raise ValueError(
                "Excel 中没有可读取的工作表。"
            )

        best_sheet = None
        best_dataframe = None
        best_score = -1

        for sheet_name, dataframe in (
            sheets.items()
        ):
            if dataframe is None:
                continue

            score = (
                dataframe_case_likelihood_score(
                    dataframe
                )
            )

            if score > best_score:
                best_score = score
                best_sheet = str(
                    sheet_name
                )
                best_dataframe = dataframe

        if best_dataframe is None:
            raise ValueError(
                "没有找到可识别的 UAT Case 工作表。"
            )

        records = dataframe_to_case_records(
            best_dataframe,
            requirement_map,
        )

        return (
            records,
            best_sheet or "",
        )

    if suffix == ".csv":
        dataframe = pd.read_csv(
            io.BytesIO(raw)
        )

        return (
            dataframe_to_case_records(
                dataframe,
                requirement_map,
            ),
            "CSV",
        )

    if suffix == ".json":
        payload = json.loads(
            raw.decode(
                "utf-8-sig"
            )
        )

        records = (
            normalize_result_records(
                payload
            )
        )

        if not records:
            if isinstance(
                payload,
                list,
            ):
                records = [
                    item
                    for item in payload
                    if isinstance(
                        item,
                        dict,
                    )
                ]

        dataframe = pd.DataFrame(
            records
        )

        return (
            dataframe_to_case_records(
                dataframe,
                requirement_map,
            ),
            "JSON",
        )

    raise ValueError(
        "Raw UAT 目前支持 XLSX / XLS / CSV / JSON。"
    )


def normalize_scenario_text(
    text: str,
) -> str:
    value = str(
        text
        or ""
    ).lower()

    value = re.sub(
        r"[^0-9a-z\u4e00-\u9fff]+",
        " ",
        value,
    )

    return re.sub(
        r"\s+",
        " ",
        value,
    ).strip()


def scenario_signature(
    case: dict[str, Any],
) -> str:
    parts = [
        str(
            case.get(
                "scenario",
                "",
            )
            or ""
        ),
        str(
            case.get(
                "expected_result",
                "",
            )
            or ""
        ),
        str(
            case.get(
                "test_data",
                "",
            )
            or ""
        ),
    ]

    return normalize_scenario_text(
        " ".join(parts)
    )


def scenario_similarity_score(
    left_signature: str,
    right_signature: str,
) -> float:
    text_similarity = SequenceMatcher(
        None,
        left_signature,
        right_signature,
    ).ratio()

    left_numbers = set(
        re.findall(
            r"\b\d+(?:\.\d+)?\b",
            left_signature,
        )
    )

    right_numbers = set(
        re.findall(
            r"\b\d+(?:\.\d+)?\b",
            right_signature,
        )
    )

    if (
        left_numbers
        and right_numbers
    ):
        number_similarity = (
            len(
                left_numbers
                & right_numbers
            )
            / len(
                left_numbers
                | right_numbers
            )
        )

        return (
            0.65 * text_similarity
            + 0.35 * number_similarity
        )

    return text_similarity


def infer_case_polarity(
    case: dict[str, Any],
) -> str:
    explicit_type = str(
        case.get(
            "test_type",
            "",
        )
        or ""
    ).strip().lower()

    if explicit_type in (
        "positive",
        "negative",
    ):
        return explicit_type

    text = " ".join([
        str(
            case.get(
                "scenario",
                "",
            )
            or ""
        ),
        str(
            case.get(
                "expected_result",
                "",
            )
            or ""
        ),
    ]).lower()

    # Strong positive negation-of-error phrases are checked first because
    # they still contain words such as "error" / "错误".
    if (
        "no system error" in text
        or "no error" in text
        or re.search(
            r"does\s+not\s+display[^.。;；\n]{0,80}error",
            text,
        )
    ):
        return "positive"

    strong_positive_markers = (
        "no error",
        "no manager-customer association error",
        "error is not raised",
        "not raised",
        "does not display an error",
        "doesn't display an error",
        "does not trigger",
        "doesn't trigger",
        "不触发",
        "不出现",
        "无错误",
    )

    negative_markers = (
        "doesn't allow",
        "does not allow",
        "not allow",
        "system error",
        "displays an error",
        "display an error",
        "error is displayed",
        "left blank",
        "invalid",
        "doesn't exist",
        "does not exist",
        "not associated",
        "does not associate",
        "less than 500",
        "below the stated minimum",
        "special characters are entered",
        "characters are entered",
        "为空",
        "未填写",
        "不满足",
        "校验不通过",
        "错误",
        "报错",
        "失败",
        "不足",
        "无效",
        "不存在",
        "不关联",
        "含特殊字符",
        "含字母",
    )

    general_positive_markers = (
        "system allows",
        "allows manager",
        "allows customer",
        "valid customer",
        "valid destination",
        "existing customer",
        "is associated with",
        "more than 500",
        "greater than 500",
        "规则被满足",
        "满足",
        "通过",
        "有效",
        "成功",
    )

    if any(
        marker in text
        for marker in strong_positive_markers
    ):
        return "positive"

    if any(
        marker in text
        for marker in negative_markers
    ):
        return "negative"

    if any(
        marker in text
        for marker in general_positive_markers
    ):
        return "positive"

    return "unknown"

def build_matched_scenario_pairs(
    left_results: list[dict[str, Any]],
    right_results: list[dict[str, Any]],
    left_raw_cases: list[dict[str, Any]],
    right_raw_cases: list[dict[str, Any]],
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
    left_label: str,
    right_label: str,
    similarity_threshold: float,
) -> pd.DataFrame:
    left_score_map = {
        result["case_id"]: result
        for result in scored_results(
            left_results
        )
    }

    right_score_map = {
        result["case_id"]: result
        for result in scored_results(
            right_results
        )
    }

    left_cases = {
        case["case_id"]: case
        for case in left_raw_cases
        if case.get("case_id")
    }

    right_cases = {
        case["case_id"]: case
        for case in right_raw_cases
        if case.get("case_id")
    }

    candidates = []

    for left_case_id, left_result in (
        left_score_map.items()
    ):
        left_case = left_cases.get(
            left_case_id
        )

        if not left_case:
            continue

        left_signature = scenario_signature(
            left_case
        )

        if not left_signature:
            continue

        left_polarity = infer_case_polarity(
            left_case
        )

        left_ids = set(
            left_result.get(
                "requirement_ids",
                [],
            )
        )

        for right_case_id, right_result in (
            right_score_map.items()
        ):
            right_case = right_cases.get(
                right_case_id
            )

            if not right_case:
                continue

            right_ids = set(
                right_result.get(
                    "requirement_ids",
                    [],
                )
            )

            shared_ids = (
                left_ids
                & right_ids
            )

            if not shared_ids:
                continue

            right_signature = scenario_signature(
                right_case
            )

            if not right_signature:
                continue

            right_polarity = infer_case_polarity(
                right_case
            )

            if (
                left_polarity != "unknown"
                and right_polarity != "unknown"
                and left_polarity != right_polarity
            ):
                continue

            similarity = scenario_similarity_score(
                left_signature,
                right_signature,
            )

            if similarity < (
                similarity_threshold
            ):
                continue

            candidates.append((
                similarity,
                left_case_id,
                right_case_id,
                sorted(
                    shared_ids
                ),
            ))

    candidates.sort(
        key=lambda item: item[0],
        reverse=True,
    )

    used_left: set[str] = set()
    used_right: set[str] = set()
    rows = []

    for (
        similarity,
        left_case_id,
        right_case_id,
        shared_ids,
    ) in candidates:
        if (
            left_case_id in used_left
            or right_case_id
            in used_right
        ):
            continue

        left_result = left_score_map[
            left_case_id
        ]

        right_result = right_score_map[
            right_case_id
        ]

        left_case = left_cases[
            left_case_id
        ]

        right_case = right_cases[
            right_case_id
        ]

        requirement_id = (
            shared_ids[0]
            if shared_ids
            else ""
        )

        requirement = (
            requirement_map.get(
                requirement_id,
                {},
            )
        )

        left_score = float(
            left_result[
                "percentage"
            ]
        )

        right_score = float(
            right_result[
                "percentage"
            ]
        )

        rows.append({
            "Requirement ID": (
                requirement_id
            ),
            "Source Requirement ID": (
                source_requirement_id(
                    requirement
                )
            ),
            f"{left_label} Case ID": (
                left_case_id
            ),
            f"{right_label} Case ID": (
                right_case_id
            ),
            f"{left_label} Scenario": (
                left_case.get(
                    "scenario",
                    "",
                )
            ),
            f"{right_label} Scenario": (
                right_case.get(
                    "scenario",
                    "",
                )
            ),
            "Scenario Polarity": (
                infer_case_polarity(
                    left_case
                )
                if infer_case_polarity(
                    left_case
                ) != "unknown"
                else infer_case_polarity(
                    right_case
                )
            ),
            "Scenario Similarity": (
                similarity
            ),
            f"{left_label} Score": (
                left_score
            ),
            f"{right_label} Score": (
                right_score
            ),
            "Score Difference": (
                left_score
                - right_score
            ),
        })

        used_left.add(
            left_case_id
        )
        used_right.add(
            right_case_id
        )

    return pd.DataFrame(
        rows
    )


def _read_pair_input_dataframe(
    raw: bytes,
    file_name: str,
) -> pd.DataFrame:
    suffix = Path(
        file_name
    ).suffix.lower()

    if suffix in (
        ".xlsx",
        ".xls",
    ):
        sheets = pd.read_excel(
            io.BytesIO(raw),
            sheet_name=None,
        )

        if not sheets:
            raise ValueError(
                "Pair 文件中没有可读取的工作表。"
            )

        aliases = {
            "leftcaseid",
            "rightcaseid",
            "aicaseid",
            "humancaseid",
            "sametestintent",
        }

        best_dataframe = None
        best_score = -1

        for dataframe in sheets.values():
            if dataframe is None:
                continue

            normalized_columns = {
                re.sub(
                    r"[^a-z0-9]+",
                    "",
                    str(column).lower(),
                )
                for column in dataframe.columns
            }

            score = len(
                normalized_columns
                & aliases
            )

            if score > best_score:
                best_score = score
                best_dataframe = dataframe

        if best_dataframe is None:
            raise ValueError(
                "Pair Excel 中没有可读取的数据表。"
            )

        return best_dataframe

    if suffix == ".csv":
        return pd.read_csv(
            io.BytesIO(raw)
        )

    if suffix == ".json":
        payload = json.loads(
            raw.decode(
                "utf-8-sig"
            )
        )

        if isinstance(
            payload,
            dict,
        ):
            for key in (
                "pairs",
                "matched_pairs",
                "data",
                "results",
            ):
                if isinstance(
                    payload.get(key),
                    list,
                ):
                    payload = payload[key]
                    break

        if not isinstance(
            payload,
            list,
        ):
            raise ValueError(
                "Pair JSON 顶层必须是 list，或包含 pairs/data/results list。"
            )

        return pd.DataFrame(
            payload
        )

    raise ValueError(
        "Manual Pair 文件支持 XLSX / XLS / CSV / JSON。"
    )


def build_manual_confirmed_pairs(
    raw: bytes,
    file_name: str,
    left_results: list[dict[str, Any]],
    right_results: list[dict[str, Any]],
    requirement_map: dict[str, dict[str, Any]],
    left_label: str,
    right_label: str,
) -> pd.DataFrame:
    """
    使用人工确认的一对一 Pair 文件作为 Matched Scenario Ground Truth。

    推荐列：
    - Left Case ID / AI Case ID
    - Right Case ID / Human Case ID
    - Same Test Intent = Yes / No（可选，默认 Yes）
    - Requirement ID（可选）
    - Reason（可选）
    """
    dataframe = _read_pair_input_dataframe(
        raw,
        file_name,
    )

    normalized_to_actual = {
        re.sub(
            r"[^a-z0-9]+",
            "",
            str(column).lower(),
        ): column
        for column in dataframe.columns
    }

    def choose_column(
        candidates: tuple[str, ...],
    ) -> Any:
        for candidate in candidates:
            normalized = re.sub(
                r"[^a-z0-9]+",
                "",
                candidate.lower(),
            )
            if normalized in normalized_to_actual:
                return normalized_to_actual[normalized]
        return None

    left_col = choose_column((
        f"{left_label} Case ID",
        "Left Case ID",
        "AI Case ID",
        "AI Test Case ID",
        "Case A ID",
    ))
    right_col = choose_column((
        f"{right_label} Case ID",
        "Right Case ID",
        "Human Case ID",
        "Human Test Case ID",
        "Case B ID",
    ))
    same_intent_col = choose_column((
        "Same Test Intent",
        "Confirmed",
        "Use Pair",
        "Match",
        "Same Scenario",
    ))
    requirement_col = choose_column((
        "Requirement ID",
        "Shared Requirement ID",
        "REQ ID",
    ))
    reason_col = choose_column((
        "Reason",
        "Confirmation Reason",
        "Notes",
        "Comment",
    ))

    if left_col is None or right_col is None:
        raise ValueError(
            "Manual Pair 文件至少需要 Left/AI Case ID 与 Right/Human Case ID 两列。"
        )

    left_score_map = {
        result["case_id"]: result
        for result in scored_results(
            left_results
        )
    }
    right_score_map = {
        result["case_id"]: result
        for result in scored_results(
            right_results
        )
    }

    rows = []

    for _, raw_row in dataframe.fillna(
        ""
    ).iterrows():
        left_case_id = str(
            raw_row.get(
                left_col,
                "",
            )
            or ""
        ).strip()
        right_case_id = str(
            raw_row.get(
                right_col,
                "",
            )
            or ""
        ).strip()

        if not left_case_id or not right_case_id:
            continue

        if same_intent_col is not None:
            confirmation = str(
                raw_row.get(
                    same_intent_col,
                    "",
                )
                or ""
            ).strip().lower()

            if confirmation in (
                "no",
                "n",
                "false",
                "0",
                "reject",
                "rejected",
                "否",
                "不一致",
            ):
                continue

        left_result = left_score_map.get(
            left_case_id
        )
        right_result = right_score_map.get(
            right_case_id
        )

        if left_result is None or right_result is None:
            continue

        shared_ids = sorted(
            set(
                left_result.get(
                    "requirement_ids",
                    [],
                )
            )
            & set(
                right_result.get(
                    "requirement_ids",
                    [],
                )
            )
        )

        supplied_ids = (
            normalize_requirement_ids(
                raw_row.get(
                    requirement_col,
                    "",
                )
            )
            if requirement_col
            is not None
            else []
        )

        if supplied_ids:
            shared_ids = [
                requirement_id
                for requirement_id in supplied_ids
                if requirement_id in shared_ids
            ]

        if not shared_ids:
            continue

        requirement_id = shared_ids[0]
        requirement = requirement_map.get(
            requirement_id,
            {},
        )

        left_score = float(
            left_result[
                "percentage"
            ]
        )
        right_score = float(
            right_result[
                "percentage"
            ]
        )

        rows.append({
            "Requirement ID": requirement_id,
            "Source Requirement ID": source_requirement_id(
                requirement
            ),
            f"{left_label} Case ID": left_case_id,
            f"{right_label} Case ID": right_case_id,
            "Pair Method": "Human-confirmed",
            "Confirmation Reason": (
                str(
                    raw_row.get(
                        reason_col,
                        "",
                    )
                    or ""
                ).strip()
                if reason_col
                is not None
                else ""
            ),
            f"{left_label} Score": left_score,
            f"{right_label} Score": right_score,
            "Score Difference": (
                left_score
                - right_score
            ),
        })

    return pd.DataFrame(
        rows
    )


def build_pair_sensitivity_table(
    left_results: list[dict[str, Any]],
    right_results: list[dict[str, Any]],
    left_raw_cases: list[dict[str, Any]],
    right_raw_cases: list[dict[str, Any]],
    requirement_map: dict[str, dict[str, Any]],
    left_label: str,
    right_label: str,
    thresholds: tuple[float, ...] = (
        0.20,
        0.30,
        0.40,
    ),
) -> pd.DataFrame:
    rows = []

    for threshold in thresholds:
        pairs = build_matched_scenario_pairs(
            left_results=left_results,
            right_results=right_results,
            left_raw_cases=left_raw_cases,
            right_raw_cases=right_raw_cases,
            requirement_map=requirement_map,
            left_label=left_label,
            right_label=right_label,
            similarity_threshold=threshold,
        )

        if pairs.empty:
            left_average = None
            right_average = None
        else:
            left_average = float(
                pairs[
                    f"{left_label} Score"
                ].mean()
            )
            right_average = float(
                pairs[
                    f"{right_label} Score"
                ].mean()
            )

        rows.append({
            "Threshold": threshold,
            "Matched Pair Count": len(
                pairs
            ),
            f"{left_label} Pair Avg": left_average,
            f"{right_label} Pair Avg": right_average,
            "Score Difference": (
                left_average
                - right_average
                if (
                    left_average is not None
                    and right_average is not None
                )
                else None
            ),
        })

    return pd.DataFrame(
        rows
    )


def build_pipeline_ablation_table(
    initial_results: list[dict[str, Any]],
    final_results: list[dict[str, Any]],
    human_results: list[dict[str, Any]],
    requirement_map: dict[str, dict[str, Any]],
    initial_label: str,
    final_label: str,
    human_label: str,
) -> pd.DataFrame:
    enhanced_ids = set(
        requirement_map
    )

    dataset_items = (
        (initial_label, initial_results),
        (final_label, final_results),
        (human_label, human_results),
    )

    shared_three_way = (
        result_requirement_set(
            initial_results
        )
        & result_requirement_set(
            final_results
        )
        & result_requirement_set(
            human_results
        )
        & enhanced_ids
    )

    rows = []

    for label, results in dataset_items:
        metrics = basic_metrics(
            results
        )
        covered = (
            result_requirement_set(
                results,
                scored_only=False,
            )
            & enhanced_ids
        )

        rows.append({
            "Dataset": label,
            "Total Cases": metrics[
                "total_cases"
            ],
            "Successfully Scored": metrics[
                "scored_cases"
            ],
            "Requirement Coverage": len(
                covered
            ),
            "Requirement Coverage Rate": (
                len(covered)
                / len(enhanced_ids)
                if enhanced_ids
                else None
            ),
            "Overall Average": metrics[
                "average"
            ],
            "Three-way Shared Requirements": len(
                shared_three_way
            ),
            "Three-way Shared Macro Average": (
                shared_requirement_macro_average(
                    results,
                    shared_three_way,
                )
            ),
        })

    return pd.DataFrame(
        rows
    )


def result_rubric_versions(
    results: list[dict[str, Any]],
) -> set[str]:
    versions = {
        str(
            result.get(
                "evaluation_rubric_version",
                "",
            )
            or ""
        ).strip()
        for result in results
        if is_scored(result)
    }

    return {
        version
        for version in versions
        if version
    }


# ============================================================
# Comparison Builders
# ============================================================

def build_comparison_tables(
    left_results: list[dict[str, Any]],
    right_results: list[dict[str, Any]],
    requirement_map: dict[
        str,
        dict[str, Any],
    ],
    left_label: str,
    right_label: str,
) -> dict[str, Any]:
    left_metrics = basic_metrics(
        left_results
    )

    right_metrics = basic_metrics(
        right_results
    )

    enhanced_requirement_ids = set(
        requirement_map
    )

    left_scored_requirement_ids = (
        result_requirement_set(
            left_results,
            scored_only=True,
        )
    )

    right_scored_requirement_ids = (
        result_requirement_set(
            right_results,
            scored_only=True,
        )
    )

    left_case_requirement_ids = (
        result_requirement_set(
            left_results,
            scored_only=False,
        )
    )

    right_case_requirement_ids = (
        result_requirement_set(
            right_results,
            scored_only=False,
        )
    )

    shared_requirement_ids = (
        left_scored_requirement_ids
        & right_scored_requirement_ids
        & enhanced_requirement_ids
    )

    left_only_ids = (
        left_scored_requirement_ids
        - right_scored_requirement_ids
    )

    right_only_ids = (
        right_scored_requirement_ids
        - left_scored_requirement_ids
    )

    neither_scored_ids = (
        enhanced_requirement_ids
        - (
            left_scored_requirement_ids
            | right_scored_requirement_ids
        )
    )

    left_case_covered_enhanced_ids = (
        left_case_requirement_ids
        & enhanced_requirement_ids
    )

    right_case_covered_enhanced_ids = (
        right_case_requirement_ids
        & enhanced_requirement_ids
    )

    neither_case_covered_ids = (
        enhanced_requirement_ids
        - (
            left_case_covered_enhanced_ids
            | right_case_covered_enhanced_ids
        )
    )

    left_shared_cases = [
        result
        for result in scored_results(
            left_results
        )
        if case_is_in_requirement_scope(
            result,
            shared_requirement_ids,
        )
    ]

    right_shared_cases = [
        result
        for result in scored_results(
            right_results
        )
        if case_is_in_requirement_scope(
            result,
            shared_requirement_ids,
        )
    ]

    left_shared_scores = [
        float(
            result["percentage"]
        )
        for result in left_shared_cases
    ]

    right_shared_scores = [
        float(
            result["percentage"]
        )
        for result in right_shared_cases
    ]

    left_macro = (
        shared_requirement_macro_average(
            left_results,
            shared_requirement_ids,
        )
    )

    right_macro = (
        shared_requirement_macro_average(
            right_results,
            shared_requirement_ids,
        )
    )

    total_enhanced = len(
        enhanced_requirement_ids
    )

    left_coverage_rate = (
        len(
            left_case_covered_enhanced_ids
        )
        / total_enhanced
        if total_enhanced
        else None
    )

    right_coverage_rate = (
        len(
            right_case_covered_enhanced_ids
        )
        / total_enhanced
        if total_enhanced
        else None
    )

    summary_rows = [
        {
            "Metric": "Total Cases",
            "Metric Role": "Volume",
            left_label: (
                left_metrics[
                    "total_cases"
                ]
            ),
            right_label: (
                right_metrics[
                    "total_cases"
                ]
            ),
            "Difference": (
                left_metrics[
                    "total_cases"
                ]
                - right_metrics[
                    "total_cases"
                ]
            ),
        },
        {
            "Metric": "Successfully Scored",
            "Metric Role": "Scoring Reliability",
            left_label: (
                left_metrics[
                    "scored_cases"
                ]
            ),
            right_label: (
                right_metrics[
                    "scored_cases"
                ]
            ),
            "Difference": (
                left_metrics[
                    "scored_cases"
                ]
                - right_metrics[
                    "scored_cases"
                ]
            ),
        },
        {
            "Metric": "Full Gap / N/A Cases",
            "Metric Role": "Gap / N/A",
            left_label: (
                left_metrics[
                    "na_full_gap"
                ]
            ),
            right_label: (
                right_metrics[
                    "na_full_gap"
                ]
            ),
            "Difference": (
                left_metrics[
                    "na_full_gap"
                ]
                - right_metrics[
                    "na_full_gap"
                ]
            ),
        },
        {
            "Metric": "Reference Requirements",
            "Metric Role": "Coverage Denominator",
            left_label: total_enhanced,
            right_label: total_enhanced,
            "Difference": 0,
        },
        {
            "Metric": "Requirement Coverage (with Cases)",
            "Metric Role": "Coverage",
            left_label: len(
                left_case_covered_enhanced_ids
            ),
            right_label: len(
                right_case_covered_enhanced_ids
            ),
            "Difference": (
                len(
                    left_case_covered_enhanced_ids
                )
                - len(
                    right_case_covered_enhanced_ids
                )
            ),
        },
        {
            "Metric": "Requirement Coverage Rate",
            "Metric Role": "Coverage",
            left_label: left_coverage_rate,
            right_label: right_coverage_rate,
            "Difference": (
                (
                    left_coverage_rate
                    - right_coverage_rate
                )
                if (
                    left_coverage_rate
                    is not None
                    and right_coverage_rate
                    is not None
                )
                else None
            ),
        },
        {
            "Metric": "Raw Output Quality - Overall Average Score",
            "Metric Role": "Raw Output Quality",
            left_label: (
                left_metrics[
                    "average"
                ]
            ),
            right_label: (
                right_metrics[
                    "average"
                ]
            ),
            "Difference": (
                (
                    left_metrics[
                        "average"
                    ]
                    - right_metrics[
                        "average"
                    ]
                )
                if (
                    left_metrics[
                        "average"
                    ]
                    is not None
                    and right_metrics[
                        "average"
                    ]
                    is not None
                )
                else None
            ),
        },
        {
            "Metric": "Overall Median Score",
            "Metric Role": "Distribution",
            left_label: (
                left_metrics[
                    "median"
                ]
            ),
            right_label: (
                right_metrics[
                    "median"
                ]
            ),
            "Difference": (
                (
                    left_metrics[
                        "median"
                    ]
                    - right_metrics[
                        "median"
                    ]
                )
                if (
                    left_metrics[
                        "median"
                    ]
                    is not None
                    and right_metrics[
                        "median"
                    ]
                    is not None
                )
                else None
            ),
        },
        {
            "Metric": "Score >= 80",
            "Metric Role": "Distribution",
            left_label: (
                left_metrics[
                    "score_ge_80"
                ]
            ),
            right_label: (
                right_metrics[
                    "score_ge_80"
                ]
            ),
            "Difference": (
                (
                    left_metrics[
                        "score_ge_80"
                    ]
                    - right_metrics[
                        "score_ge_80"
                    ]
                )
                if (
                    left_metrics[
                        "score_ge_80"
                    ]
                    is not None
                    and right_metrics[
                        "score_ge_80"
                    ]
                    is not None
                )
                else None
            ),
        },
        {
            "Metric": "Score >= 90",
            "Metric Role": "Distribution",
            left_label: (
                left_metrics[
                    "score_ge_90"
                ]
            ),
            right_label: (
                right_metrics[
                    "score_ge_90"
                ]
            ),
            "Difference": (
                (
                    left_metrics[
                        "score_ge_90"
                    ]
                    - right_metrics[
                        "score_ge_90"
                    ]
                )
                if (
                    left_metrics[
                        "score_ge_90"
                    ]
                    is not None
                    and right_metrics[
                        "score_ge_90"
                    ]
                    is not None
                )
                else None
            ),
        },
        {
            "Metric": "Shared Scored Requirements",
            "Metric Role": "Fair Scope",
            left_label: len(
                shared_requirement_ids
            ),
            right_label: len(
                shared_requirement_ids
            ),
            "Difference": 0,
        },
        {
            "Metric": "Shared-Scope Case Count",
            "Metric Role": "Fair Scope",
            left_label: len(
                left_shared_cases
            ),
            right_label: len(
                right_shared_cases
            ),
            "Difference": (
                len(
                    left_shared_cases
                )
                - len(
                    right_shared_cases
                )
            ),
        },
        {
            "Metric": "Fair Quality - Shared-Scope Case-weighted Avg",
            "Metric Role": "Fair Quality",
            left_label: mean_or_none(
                left_shared_scores
            ),
            right_label: mean_or_none(
                right_shared_scores
            ),
            "Difference": (
                (
                    mean_or_none(
                        left_shared_scores
                    )
                    - mean_or_none(
                        right_shared_scores
                    )
                )
                if (
                    mean_or_none(
                        left_shared_scores
                    )
                    is not None
                    and mean_or_none(
                        right_shared_scores
                    )
                    is not None
                )
                else None
            ),
        },
        {
            "Metric": "Primary Fair Quality - Shared-Requirement Macro Avg",
            "Metric Role": "PRIMARY FAIR QUALITY",
            left_label: left_macro,
            right_label: right_macro,
            "Difference": (
                (
                    left_macro
                    - right_macro
                )
                if (
                    left_macro
                    is not None
                    and right_macro
                    is not None
                )
                else None
            ),
        },
    ]

    left_req_stats = (
        per_requirement_stats(
            left_results
        )
    )

    right_req_stats = (
        per_requirement_stats(
            right_results
        )
    )

    all_requirement_ids = sorted(
        enhanced_requirement_ids
        | left_case_requirement_ids
        | right_case_requirement_ids
    )

    requirement_rows = []

    for requirement_id in (
        all_requirement_ids
    ):
        requirement = (
            requirement_map.get(
                requirement_id,
                {},
            )
        )

        left_stat = (
            left_req_stats.get(
                requirement_id
            )
        )

        right_stat = (
            right_req_stats.get(
                requirement_id
            )
        )

        left_scored = (
            requirement_id
            in left_scored_requirement_ids
        )

        right_scored = (
            requirement_id
            in right_scored_requirement_ids
        )

        if (
            left_scored
            and right_scored
        ):
            scope = "Shared"
        elif left_scored:
            scope = f"{left_label} Only"
        elif right_scored:
            scope = f"{right_label} Only"
        else:
            scope = "Neither"

        left_average = (
            left_stat[
                "average"
            ]
            if left_stat
            else None
        )

        right_average = (
            right_stat[
                "average"
            ]
            if right_stat
            else None
        )

        requirement_rows.append({
            "Requirement ID": (
                requirement_id
            ),
            "Source Requirement ID": (
                source_requirement_id(
                    requirement
                )
            ),
            "Title": str(
                requirement.get(
                    "title",
                    "",
                )
                or ""
            ),
            "Requirement Type": str(
                requirement.get(
                    "requirement_type",
                    "",
                )
                or ""
            ),
            "Scope": scope,
            f"{left_label} Has Case": (
                "Yes"
                if requirement_id
                in left_case_requirement_ids
                else "No"
            ),
            f"{right_label} Has Case": (
                "Yes"
                if requirement_id
                in right_case_requirement_ids
                else "No"
            ),
            f"{left_label} Case Count": (
                left_stat[
                    "count"
                ]
                if left_stat
                else 0
            ),
            f"{left_label} Avg Score": (
                left_average
            ),
            f"{right_label} Case Count": (
                right_stat[
                    "count"
                ]
                if right_stat
                else 0
            ),
            f"{right_label} Avg Score": (
                right_average
            ),
            "Avg Score Difference": (
                (
                    left_average
                    - right_average
                )
                if (
                    left_average
                    is not None
                    and right_average
                    is not None
                )
                else None
            ),
        })

    coverage_rows = []

    for requirement_id in sorted(
        enhanced_requirement_ids
    ):
        requirement = (
            requirement_map[
                requirement_id
            ]
        )

        left_has_case = (
            requirement_id
            in left_case_covered_enhanced_ids
        )

        right_has_case = (
            requirement_id
            in right_case_covered_enhanced_ids
        )

        if (
            left_has_case
            and right_has_case
        ):
            coverage_scope = "Shared"
        elif left_has_case:
            coverage_scope = (
                f"{left_label} Only"
            )
        elif right_has_case:
            coverage_scope = (
                f"{right_label} Only"
            )
        else:
            coverage_scope = "Neither"

        coverage_rows.append({
            "Requirement ID": (
                requirement_id
            ),
            "Source Requirement ID": (
                source_requirement_id(
                    requirement
                )
            ),
            "Title": str(
                requirement.get(
                    "title",
                    "",
                )
                or ""
            ),
            "Coverage Scope": (
                coverage_scope
            ),
            f"{left_label} Has Case": (
                "Yes"
                if left_has_case
                else "No"
            ),
            f"{right_label} Has Case": (
                "Yes"
                if right_has_case
                else "No"
            ),
            f"{left_label} Scored": (
                "Yes"
                if requirement_id
                in left_scored_requirement_ids
                else "No"
            ),
            f"{right_label} Scored": (
                "Yes"
                if requirement_id
                in right_scored_requirement_ids
                else "No"
            ),
        })

    case_rows = []

    for dataset_label, results in (
        (left_label, left_results),
        (right_label, right_results),
    ):
        for result in results:
            requirement_ids = (
                result.get(
                    "requirement_ids",
                    [],
                )
            )

            case_rows.append({
                "Dataset": (
                    dataset_label
                ),
                "Case ID": (
                    result[
                        "case_id"
                    ]
                ),
                "Requirement IDs": (
                    ", ".join(
                        requirement_ids
                    )
                ),
                "Shared Scope": (
                    "Yes"
                    if (
                        is_scored(
                            result
                        )
                        and case_is_in_requirement_scope(
                            result,
                            shared_requirement_ids,
                        )
                    )
                    else "No"
                ),
                "Score Status": (
                    result.get(
                        "score_status",
                        "",
                    )
                ),
                "Percentage": (
                    result.get(
                        "percentage"
                    )
                ),
                "Gap Type": (
                    result.get(
                        "gap_type",
                        "",
                    )
                ),
                "Requirement Match": (
                    result.get(
                        "requirement_match",
                        "",
                    )
                ),
                "Error / Not Scored Reason": (
                    result.get(
                        "error"
                    )
                    or result.get(
                        "not_scored_reason"
                    )
                    or ""
                ),
            })

    left_dimension_stats = (
        dimension_stats(
            left_results
        )
    )

    right_dimension_stats = (
        dimension_stats(
            right_results
        )
    )

    dimension_names = sorted(
        set(
            left_dimension_stats
        )
        | set(
            right_dimension_stats
        )
    )

    dimension_rows = []

    for dimension_name in (
        dimension_names
    ):
        left_stat = (
            left_dimension_stats.get(
                dimension_name,
                {},
            )
        )

        right_stat = (
            right_dimension_stats.get(
                dimension_name,
                {},
            )
        )

        left_value = (
            left_stat.get(
                "average_percentage"
            )
        )

        right_value = (
            right_stat.get(
                "average_percentage"
            )
        )

        dimension_rows.append({
            "Dimension": (
                dimension_name
            ),
            f"{left_label} Avg %": (
                left_value
            ),
            f"{right_label} Avg %": (
                right_value
            ),
            "Difference": (
                (
                    left_value
                    - right_value
                )
                if (
                    left_value
                    is not None
                    and right_value
                    is not None
                )
                else None
            ),
            f"{left_label} Cases": (
                int(
                    left_stat.get(
                        "case_count",
                        0,
                    )
                )
            ),
            f"{right_label} Cases": (
                int(
                    right_stat.get(
                        "case_count",
                        0,
                    )
                )
            ),
        })

    reference_rows = []

    for requirement_id in sorted(
        requirement_map
    ):
        requirement = (
            requirement_map[
                requirement_id
            ]
        )

        reference_rows.append({
            "Requirement ID": (
                requirement_id
            ),
            "Source Requirement ID": (
                source_requirement_id(
                    requirement
                )
            ),
            "Title": str(
                requirement.get(
                    "title",
                    "",
                )
                or ""
            ),
            "Description": str(
                requirement.get(
                    "description",
                    "",
                )
                or ""
            ),
            "Requirement Type": str(
                requirement.get(
                    "requirement_type",
                    "",
                )
                or ""
            ),
            "Source Section": str(
                requirement.get(
                    "source_section",
                    "",
                )
                or ""
            ),
        })

    return {
        "summary_df": pd.DataFrame(
            summary_rows
        ),
        "coverage_df": pd.DataFrame(
            coverage_rows
        ),
        "requirement_df": pd.DataFrame(
            requirement_rows
        ),
        "case_df": pd.DataFrame(
            case_rows
        ),
        "shared_case_df": pd.DataFrame(
            [
                row
                for row in case_rows
                if row[
                    "Shared Scope"
                ] == "Yes"
            ]
        ),
        "dimension_df": pd.DataFrame(
            dimension_rows
        ),
        "distribution_df": pd.DataFrame(
            build_score_band_rows(
                left_results,
                right_results,
                left_label,
                right_label,
            )
        ),
        "requirement_reference_df": (
            pd.DataFrame(
                reference_rows
            )
        ),
        "shared_requirement_ids": (
            shared_requirement_ids
        ),
        "left_only_ids": (
            left_only_ids
        ),
        "right_only_ids": (
            right_only_ids
        ),
        "neither_scored_ids": (
            neither_scored_ids
        ),
        "neither_case_covered_ids": (
            neither_case_covered_ids
        ),
        "left_case_covered_ids": (
            left_case_covered_enhanced_ids
        ),
        "right_case_covered_ids": (
            right_case_covered_enhanced_ids
        ),
        "left_metrics": (
            left_metrics
        ),
        "right_metrics": (
            right_metrics
        ),
        "left_macro": left_macro,
        "right_macro": right_macro,
        "left_coverage_rate": (
            left_coverage_rate
        ),
        "right_coverage_rate": (
            right_coverage_rate
        ),
    }


# ============================================================
# Excel Export
# ============================================================

def style_workbook(
    excel_bytes: io.BytesIO,
) -> io.BytesIO:
    excel_bytes.seek(0)

    workbook = load_workbook(
        excel_bytes
    )

    header_fill = PatternFill(
        "solid",
        fgColor="1F4E78",
    )

    primary_fill = PatternFill(
        "solid",
        fgColor="E2F0D9",
    )

    warning_fill = PatternFill(
        "solid",
        fgColor="FFF2CC",
    )

    neutral_fill = PatternFill(
        "solid",
        fgColor="E7E6E6",
    )

    for worksheet in (
        workbook.worksheets
    ):
        worksheet.freeze_panes = "A2"

        for cell in worksheet[1]:
            cell.fill = header_fill
            cell.font = Font(
                bold=True,
                color="FFFFFF",
            )
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center",
                wrap_text=True,
            )

        for row in worksheet.iter_rows(
            min_row=2
        ):
            for cell in row:
                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=True,
                )

        for column_index in range(
            1,
            worksheet.max_column + 1,
        ):
            max_length = 0

            for row_index in range(
                1,
                min(
                    worksheet.max_row,
                    250,
                ) + 1,
            ):
                value = worksheet.cell(
                    row=row_index,
                    column=column_index,
                ).value

                if value is None:
                    continue

                max_length = max(
                    max_length,
                    len(
                        str(value)
                    ),
                )

            worksheet.column_dimensions[
                get_column_letter(
                    column_index
                )
            ].width = min(
                max(
                    max_length + 2,
                    12,
                ),
                48,
            )

    if "Summary" in workbook.sheetnames:
        ws = workbook["Summary"]

        for row in range(
            2,
            ws.max_row + 1,
        ):
            metric = str(
                ws.cell(
                    row=row,
                    column=1,
                ).value
                or ""
            )

            role = str(
                ws.cell(
                    row=row,
                    column=2,
                ).value
                or ""
            )

            if (
                "PRIMARY FAIR QUALITY"
                in role
            ):
                fill = primary_fill
            elif (
                "Fair"
                in role
                or "Coverage"
                in role
            ):
                fill = warning_fill
            else:
                fill = None

            if fill:
                for col in range(
                    1,
                    ws.max_column + 1,
                ):
                    ws.cell(
                        row=row,
                        column=col,
                    ).fill = fill

            if metric in (
                "Requirement Coverage Rate",
                "Score >= 80",
                "Score >= 90",
            ):
                for col in (3, 4, 5):
                    ws.cell(
                        row=row,
                        column=col,
                    ).number_format = "0.0%"

        chart = BarChart()
        chart.type = "col"
        chart.style = 10
        chart.title = (
            "Raw Output vs Fair Quality Scores"
        )
        chart.y_axis.title = "Score"
        chart.height = 8
        chart.width = 14

        start_col = (
            ws.max_column + 2
        )

        for offset, value in enumerate(
            ("Metric", "Left", "Right")
        ):
            cell = ws.cell(
                row=1,
                column=start_col + offset,
                value=value,
            )
            cell.fill = header_fill
            cell.font = Font(
                bold=True,
                color="FFFFFF",
            )

        wanted_metrics = [
            "Raw Output Quality - Overall Average Score",
            "Fair Quality - Shared-Scope Case-weighted Avg",
            "Primary Fair Quality - Shared-Requirement Macro Avg",
        ]

        source_rows = []

        for metric in wanted_metrics:
            for row in range(
                2,
                ws.max_row + 1,
            ):
                if (
                    ws.cell(
                        row=row,
                        column=1,
                    ).value
                    == metric
                ):
                    source_rows.append(
                        row
                    )
                    break

        for output_row, source_row in (
            enumerate(
                source_rows,
                start=2,
            )
        ):
            ws.cell(
                row=output_row,
                column=start_col,
                value=ws.cell(
                    row=source_row,
                    column=1,
                ).value,
            )
            ws.cell(
                row=output_row,
                column=start_col + 1,
                value=ws.cell(
                    row=source_row,
                    column=3,
                ).value,
            )
            ws.cell(
                row=output_row,
                column=start_col + 2,
                value=ws.cell(
                    row=source_row,
                    column=4,
                ).value,
            )

        if source_rows:
            data = Reference(
                ws,
                min_col=start_col + 1,
                max_col=start_col + 2,
                min_row=1,
                max_row=1 + len(
                    source_rows
                ),
            )

            categories = Reference(
                ws,
                min_col=start_col,
                min_row=2,
                max_row=1 + len(
                    source_rows
                ),
            )

            chart.add_data(
                data,
                titles_from_data=True,
            )

            chart.set_categories(
                categories
            )

            ws.add_chart(
                chart,
                f"{get_column_letter(start_col)}7",
            )

    for sheet_name in (
        "Coverage_Summary",
        "Per_Requirement",
    ):
        if sheet_name not in (
            workbook.sheetnames
        ):
            continue

        ws = workbook[
            sheet_name
        ]

        scope_col = None

        for cell in ws[1]:
            if cell.value in (
                "Coverage Scope",
                "Scope",
            ):
                scope_col = (
                    cell.column
                )
                break

        if not scope_col:
            continue

        for row in range(
            2,
            ws.max_row + 1,
        ):
            scope_value = str(
                ws.cell(
                    row=row,
                    column=scope_col,
                ).value
                or ""
            )

            if scope_value == "Shared":
                fill = primary_fill
            elif scope_value == "Neither":
                fill = neutral_fill
            else:
                fill = warning_fill

            ws.cell(
                row=row,
                column=scope_col,
            ).fill = fill

    if "Score_Distribution" in workbook.sheetnames:
        ws = workbook[
            "Score_Distribution"
        ]

        for row in range(
            2,
            ws.max_row + 1,
        ):
            for col in (3, 5):
                ws.cell(
                    row=row,
                    column=col,
                ).number_format = "0.0%"

    if "Matched_Scenario_Pairs" in workbook.sheetnames:
        ws = workbook[
            "Matched_Scenario_Pairs"
        ]

        similarity_col = None

        for cell in ws[1]:
            if cell.value == "Scenario Similarity":
                similarity_col = cell.column
                break

        if similarity_col:
            for row in range(
                2,
                ws.max_row + 1,
            ):
                ws.cell(
                    row=row,
                    column=similarity_col,
                ).number_format = "0.0%"

    output = io.BytesIO()

    workbook.save(
        output
    )

    output.seek(0)

    return output


def build_excel_report(
    tables: dict[str, Any],
    left_label: str,
    right_label: str,
    enhanced_metadata: dict[str, Any],
    base_metadata: dict[str, Any] | None = None,
) -> bytes:
    output = io.BytesIO()

    with pd.ExcelWriter(
        output,
        engine="openpyxl",
    ) as writer:
        tables[
            "summary_df"
        ].to_excel(
            writer,
            sheet_name="Summary",
            index=False,
        )

        tables[
            "coverage_df"
        ].to_excel(
            writer,
            sheet_name="Coverage_Summary",
            index=False,
        )

        tables[
            "requirement_df"
        ].to_excel(
            writer,
            sheet_name="Per_Requirement",
            index=False,
        )

        tables[
            "case_df"
        ].to_excel(
            writer,
            sheet_name="All_Case_Scores",
            index=False,
        )

        tables[
            "shared_case_df"
        ].to_excel(
            writer,
            sheet_name="Shared_Scope_Cases",
            index=False,
        )

        tables[
            "dimension_df"
        ].to_excel(
            writer,
            sheet_name="Dimension_Comparison",
            index=False,
        )

        tables[
            "distribution_df"
        ].to_excel(
            writer,
            sheet_name="Score_Distribution",
            index=False,
        )

        tables[
            "requirement_reference_df"
        ].to_excel(
            writer,
            sheet_name="Requirement_Reference",
            index=False,
        )

        matched_pair_df = tables.get(
            "matched_pair_df"
        )

        if (
            isinstance(
                matched_pair_df,
                pd.DataFrame,
            )
            and not matched_pair_df.empty
        ):
            matched_pair_df.to_excel(
                writer,
                sheet_name="Matched_Scenario_Pairs",
                index=False,
            )

        auto_pair_df = tables.get(
            "auto_matched_pair_df"
        )
        if (
            isinstance(
                auto_pair_df,
                pd.DataFrame,
            )
            and not auto_pair_df.empty
            and tables.get(
                "pair_method"
            ) == "Human-confirmed"
        ):
            auto_pair_df.to_excel(
                writer,
                sheet_name="Auto_Matched_Pairs",
                index=False,
            )

        pair_sensitivity_df = tables.get(
            "pair_sensitivity_df"
        )
        if (
            isinstance(
                pair_sensitivity_df,
                pd.DataFrame,
            )
            and not pair_sensitivity_df.empty
        ):
            pair_sensitivity_df.to_excel(
                writer,
                sheet_name="Pair_Sensitivity",
                index=False,
            )

        pipeline_ablation_df = tables.get(
            "pipeline_ablation_df"
        )
        if (
            isinstance(
                pipeline_ablation_df,
                pd.DataFrame,
            )
            and not pipeline_ablation_df.empty
        ):
            pipeline_ablation_df.to_excel(
                writer,
                sheet_name="Pipeline_Ablation",
                index=False,
            )

        methodology_rows = [
            {
                "Item": "Left Dataset",
                "Description": left_label,
            },
            {
                "Item": "Right Dataset",
                "Description": right_label,
            },
            {
                "Item": "Enhanced Requirement Run ID",
                "Description": (
                    enhanced_metadata.get(
                        "run_id",
                        "",
                    )
                ),
            },
            {
                "Item": "Enhanced Requirement Stage",
                "Description": (
                    enhanced_metadata.get(
                        "stage",
                        "",
                    )
                ),
            },
            {
                "Item": "Base Requirement Authority",
                "Description": (
                    "Base Requirement reference supplied for reproducibility; Base is the original requirement authority used by the final evaluator."
                    if base_metadata
                    else "Not supplied to the comparison page."
                ),
            },
            {
                "Item": "Comparison Principle",
                "Description": (
                    "The page compares already-generated Evaluation results only; "
                    "it does not call CodeBuddy or re-score either dataset."
                ),
            },
            {
                "Item": "Raw Output Quality",
                "Description": (
                    "Case-weighted average across all successfully scored cases in each dataset. "
                    "Useful for describing the actual output, but not the primary fairness metric."
                ),
            },
            {
                "Item": "Requirement Coverage",
                "Description": (
                    "Coverage is calculated against the active Requirement reference when Base or Enhanced is supplied. "
                    "If neither is supplied, only Requirement IDs observed in the saved Evaluation results are available."
                ),
            },
            {
                "Item": "Shared Requirement Scope",
                "Description": (
                    "Only Requirement IDs that have at least one successfully scored case on both sides. "
                    "This reduces one-sided scope bias, including Full-Gap omissions."
                ),
            },
            {
                "Item": "Shared-Scope Case-weighted Average",
                "Description": (
                    "Average score of cases whose Requirement IDs are entirely inside the shared scored Requirement set."
                ),
            },
            {
                "Item": "PRIMARY Fair Quality Metric",
                "Description": (
                    "Shared-Requirement Macro Average: first calculate each shared Requirement's mean score, "
                    "then average Requirements equally. This reduces bias from one side generating more Cases per Requirement."
                ),
            },
            {
                "Item": "Full Gap / N/A",
                "Description": (
                    "Uses the score_status saved in each Evaluation result. "
                    "This comparison page does not re-infer Full Gap from uploaded Requirement references."
                ),
            },
            {
                "Item": "Matched Scenario Pair Comparison",
                "Description": (
                    "If a human-confirmed pair file is uploaded, it is used as the primary pair ground truth. "
                    "Otherwise the page falls back to deterministic one-to-one lexical matching within the same Requirement."
                ),
            },
            {
                "Item": "Lexical Pair Sensitivity",
                "Description": (
                    "When both raw UAT files are available, thresholds 0.20 / 0.30 / 0.40 are reported as a robustness check. "
                    "The default main lexical threshold is 0.30."
                ),
            },
            {
                "Item": "AI Pipeline Ablation",
                "Description": (
                    "Optional AI Initial results can be compared with AI Final and Human using the same Requirement set. "
                    "This separates Generator output quality from Reviewer / Selective Repair improvements."
                ),
            },
            {
                "Item": "Rubric Compatibility",
                "Description": (
                    "Formal benchmark results should only compare datasets scored with the same final evaluation rubric. "
                    "The page warns when rubric versions or dimension names differ."
                ),
            },
        ]

        pd.DataFrame(
            methodology_rows
        ).to_excel(
            writer,
            sheet_name="Methodology",
            index=False,
        )

    output.seek(0)

    styled = style_workbook(
        output
    )

    return styled.getvalue()


# ============================================================
# Archive Helpers
# ============================================================

def sha256_bytes(
    raw: bytes,
) -> str:
    return hashlib.sha256(
        raw
    ).hexdigest()


def safe_path_label(
    value: str,
) -> str:
    cleaned = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        str(value),
    ).strip("_")

    return cleaned or "Dataset"


def comparison_fingerprint(
    *,
    left_raw: bytes,
    right_raw: bytes,
    enhanced_raw: bytes | None,
    base_raw: bytes | None = None,
    left_label: str,
    right_label: str,
    left_uat_raw: bytes | None = None,
    right_uat_raw: bytes | None = None,
    initial_result_raw: bytes | None = None,
    manual_pair_raw: bytes | None = None,
    similarity_threshold: float | None = None,
) -> str:
    hasher = hashlib.sha256()

    for raw in (
        left_raw,
        right_raw,
        enhanced_raw or b"",
        base_raw or b"",
        left_uat_raw or b"",
        right_uat_raw or b"",
        initial_result_raw or b"",
        manual_pair_raw or b"",
    ):
        hasher.update(raw)
        hasher.update(b"\0")

    hasher.update(
        left_label.encode(
            "utf-8"
        )
    )
    hasher.update(b"\0")
    hasher.update(
        right_label.encode(
            "utf-8"
        )
    )

    if similarity_threshold is not None:
        hasher.update(
            f"{similarity_threshold:.6f}".encode(
                "ascii"
            )
        )

    return hasher.hexdigest()


def write_archive(
    *,
    archive_root: Path,
    excel_bytes: bytes,
    left_result_raw: bytes,
    right_result_raw: bytes,
    enhanced_raw: bytes | None,
    base_raw: bytes | None = None,
    left_result_name: str,
    right_result_name: str,
    enhanced_name: str | None,
    base_name: str | None = None,
    left_label: str,
    right_label: str,
    tables: dict[str, Any],
    enhanced_metadata: dict[str, Any],
    fingerprint: str,
    left_uat_raw: bytes | None = None,
    right_uat_raw: bytes | None = None,
    left_uat_name: str | None = None,
    right_uat_name: str | None = None,
    initial_result_raw: bytes | None = None,
    initial_result_name: str | None = None,
    manual_pair_raw: bytes | None = None,
    manual_pair_name: str | None = None,
    similarity_threshold: float | None = None,
) -> Path:
    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    run_dir = (
        archive_root
        / "runs"
        / (
            f"{timestamp}_"
            f"{safe_path_label(left_label)}_vs_"
            f"{safe_path_label(right_label)}"
        )
    )

    run_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    comparison_path = (
        run_dir
        / "comparison.xlsx"
    )

    comparison_path.write_bytes(
        excel_bytes
    )

    (run_dir / "left_evaluation_results.json").write_bytes(
        left_result_raw
    )

    (run_dir / "right_evaluation_results.json").write_bytes(
        right_result_raw
    )

    if enhanced_raw is not None:
        (run_dir / "Requirements_Enhanced.json").write_bytes(
            enhanced_raw
        )

    if base_raw is not None:
        base_suffix = Path(
            base_name or "Requirements_Base.json"
        ).suffix

        if not base_suffix:
            base_suffix = ".bin"

        (
            run_dir
            / f"Requirements_Base{base_suffix}"
        ).write_bytes(
            base_raw
        )

    if left_uat_raw is not None:
        suffix = Path(
            left_uat_name or "left_uat.xlsx"
        ).suffix or ".bin"

        (run_dir / f"left_raw_uat{suffix}").write_bytes(
            left_uat_raw
        )

    if right_uat_raw is not None:
        suffix = Path(
            right_uat_name or "right_uat.xlsx"
        ).suffix or ".bin"

        (run_dir / f"right_raw_uat{suffix}").write_bytes(
            right_uat_raw
        )

    if initial_result_raw is not None:
        (run_dir / "ai_initial_evaluation_results.json").write_bytes(
            initial_result_raw
        )

    if manual_pair_raw is not None:
        suffix = Path(
            manual_pair_name or "manual_matched_pairs.xlsx"
        ).suffix or ".bin"

        (run_dir / f"manual_matched_pairs{suffix}").write_bytes(
            manual_pair_raw
        )

    metadata = {
        "archived_at": datetime.now().isoformat(
            timespec="seconds"
        ),
        "fingerprint": fingerprint,
        "left_label": left_label,
        "right_label": right_label,
        "input_files": {
            "left_evaluation": {
                "name": left_result_name,
                "sha256": sha256_bytes(
                    left_result_raw
                ),
            },
            "right_evaluation": {
                "name": right_result_name,
                "sha256": sha256_bytes(
                    right_result_raw
                ),
            },
            "enhanced_requirements": (
                {
                    "name": enhanced_name,
                    "sha256": sha256_bytes(
                        enhanced_raw
                    ),
                }
                if enhanced_raw
                is not None
                else None
            ),
            "base_requirements": (
                {
                    "name": base_name,
                    "sha256": sha256_bytes(
                        base_raw
                    ),
                }
                if base_raw
                is not None
                else None
            ),
            "left_raw_uat": (
                {
                    "name": (
                        left_uat_name
                    ),
                    "sha256": sha256_bytes(
                        left_uat_raw
                    ),
                }
                if left_uat_raw
                is not None
                else None
            ),
            "right_raw_uat": (
                {
                    "name": (
                        right_uat_name
                    ),
                    "sha256": sha256_bytes(
                        right_uat_raw
                    ),
                }
                if right_uat_raw
                is not None
                else None
            ),
            "ai_initial_evaluation": (
                {
                    "name": initial_result_name,
                    "sha256": sha256_bytes(
                        initial_result_raw
                    ),
                }
                if initial_result_raw
                is not None
                else None
            ),
            "manual_matched_pairs": (
                {
                    "name": manual_pair_name,
                    "sha256": sha256_bytes(
                        manual_pair_raw
                    ),
                }
                if manual_pair_raw
                is not None
                else None
            ),
        },
        "enhanced_metadata": (
            enhanced_metadata
        ),
        "comparison": {
            "left_total_cases": (
                tables[
                    "left_metrics"
                ][
                    "total_cases"
                ]
            ),
            "right_total_cases": (
                tables[
                    "right_metrics"
                ][
                    "total_cases"
                ]
            ),
            "left_overall_average": (
                tables[
                    "left_metrics"
                ][
                    "average"
                ]
            ),
            "right_overall_average": (
                tables[
                    "right_metrics"
                ][
                    "average"
                ]
            ),
            "left_requirement_coverage_rate": (
                tables[
                    "left_coverage_rate"
                ]
            ),
            "right_requirement_coverage_rate": (
                tables[
                    "right_coverage_rate"
                ]
            ),
            "shared_requirement_count": len(
                tables[
                    "shared_requirement_ids"
                ]
            ),
            "left_shared_requirement_macro_average": (
                tables[
                    "left_macro"
                ]
            ),
            "right_shared_requirement_macro_average": (
                tables[
                    "right_macro"
                ]
            ),
            "matched_scenario_pair_count": (
                len(
                    tables.get(
                        "matched_pair_df",
                        pd.DataFrame(),
                    )
                )
            ),
            "scenario_similarity_threshold": (
                similarity_threshold
            ),
            "matched_pair_method": (
                tables.get(
                    "pair_method",
                    "None",
                )
            ),
            "benchmark_rubric_compatible": bool(
                tables.get(
                    "benchmark_compatible",
                    True,
                )
            ),
            "pipeline_ablation_available": bool(
                isinstance(
                    tables.get(
                        "pipeline_ablation_df"
                    ),
                    pd.DataFrame,
                )
                and not tables.get(
                    "pipeline_ablation_df",
                    pd.DataFrame(),
                ).empty
            ),
        },
    }

    (run_dir / "comparison_metadata.json").write_text(
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    archive_root.mkdir(
        parents=True,
        exist_ok=True,
    )

    (archive_root / "comparison_latest.xlsx").write_bytes(
        excel_bytes
    )

    (archive_root / "comparison_latest_metadata.json").write_text(
        json.dumps(
            metadata,
            ensure_ascii=False,
            indent=2,
            default=str,
        ),
        encoding="utf-8",
    )

    return run_dir


# ============================================================
# Sidebar
# ============================================================

with st.sidebar:
    st.header(
        ui_t("Comparison Settings")
    )

    left_label = st.text_input(
        ui_t("左侧数据集名称"),
        value="AI Generated",
    ).strip() or "Dataset A"

    right_label = st.text_input(
        ui_t("右侧数据集名称"),
        value="Human Written",
    ).strip() or "Dataset B"

    st.divider()

    st.caption(
        ui_t("正式 Benchmark 建议把 Shared-Requirement Macro Average "
        "作为 Primary Fair Quality Metric，同时保留 Overall、Coverage、"
        "Dimension 和 Score Distribution。")
    )


# ============================================================
# Step 1 — Upload Two Evaluation Results
# ============================================================

st.header(
    ui_t("1. Upload Two Evaluation Results")
)

left_col, right_col = st.columns(
    2
)

with left_col:
    left_upload = st.file_uploader(
        (f"Upload {left_label} evaluation_results.json" if st.session_state.get("ui_language") == "English" else f"上传 {left_label} 的 evaluation_results.json"),
        type=["json"],
        key="left_evaluation_results",
    )

with right_col:
    right_upload = st.file_uploader(
        (f"Upload {right_label} evaluation_results.json" if st.session_state.get("ui_language") == "English" else f"上传 {right_label} 的 evaluation_results.json"),
        type=["json"],
        key="right_evaluation_results",
    )

left_results: list[
    dict[str, Any]
] = []

right_results: list[
    dict[str, Any]
] = []

left_result_raw: bytes | None = None
right_result_raw: bytes | None = None

load_errors = []

if left_upload is not None:
    try:
        left_result_raw = (
            left_upload.getvalue()
        )

        left_results = (
            load_evaluation_results_bytes(
                left_result_raw
            )
        )

        st.success(
            ui_t(f"{left_label}：已读取 "
            f"{len(left_results)} 条评分结果。")
        )

    except Exception as exc:
        load_errors.append(
            f"{left_label}: {exc}"
        )

if right_upload is not None:
    try:
        right_result_raw = (
            right_upload.getvalue()
        )

        right_results = (
            load_evaluation_results_bytes(
                right_result_raw
            )
        )

        st.success(
            ui_t(f"{right_label}：已读取 "
            f"{len(right_results)} 条评分结果。")
        )

    except Exception as exc:
        load_errors.append(
            f"{right_label}: {exc}"
        )

for error in load_errors:
    st.error(
        error
    )


# ============================================================
# Step 1.5 — Optional AI Initial for Pipeline Ablation
# ============================================================

st.subheader(
    ui_t("1.5 Optional AI Initial vs Final Ablation")
)

st.caption(
    ui_t("可选上传同一 AI Run 的 UAT_Initial 评分结果，用于比较 Generator 初始输出、"
    "Reviewer/Repair 后 Final 输出与 Human baseline。必须先用同一最终 Evaluation "
    "Rubric 对 UAT_Initial 单独评分。")
)

initial_label = st.text_input(
    ui_t("Initial 数据集名称"),
    value="AI Initial",
    key="initial_dataset_label",
).strip() or "AI Initial"

initial_upload = st.file_uploader(
    ui_t("可选：上传 AI Initial 的 evaluation_results.json"),
    type=["json"],
    key="initial_evaluation_results",
)

initial_results: list[
    dict[str, Any]
] = []
initial_result_raw: bytes | None = None

if initial_upload is not None:
    try:
        initial_result_raw = (
            initial_upload.getvalue()
        )
        initial_results = (
            load_evaluation_results_bytes(
                initial_result_raw
            )
        )
        st.success(
            ui_t(f"{initial_label}：已读取 {len(initial_results)} 条评分结果。")
        )
    except Exception as exc:
        st.warning(
            ui_t(f"{initial_label} 读取失败：{exc}")
        )


# ============================================================
# Step 2 — Optional Requirement References
# ============================================================

st.header(
    ui_t("2. Optional Requirement References")
)

enhanced_upload = st.file_uploader(
    ui_t("可选：上传双方共用的 Requirements_Enhanced.json"),
    type=["json"],
    key="comparison_enhanced_requirements",
    help=(
        "可选参考。上传后用于完整 Requirement Coverage、Requirement ID 校验、"
        "Title / Source ID 映射和公平 Scope 对比。不会重新做 Requirement Enhancement。"
    ),
)

requirement_map: dict[
    str,
    dict[str, Any],
] = {}

enhanced_metadata: dict[
    str,
    Any,
] = {}

enhanced_raw: bytes | None = None

if enhanced_upload is not None:
    try:
        enhanced_raw = (
            enhanced_upload.getvalue()
        )

        (
            requirement_map,
            enhanced_metadata,
        ) = (
            load_enhanced_requirements_bytes(
                enhanced_raw
            )
        )

        meta1, meta2, meta3 = (
            st.columns(3)
        )

        with meta1:
            st.metric(
                ui_t("Reference Requirements"),
                len(
                    requirement_map
                ),
            )

        with meta2:
            st.metric(
                ui_t("Run ID"),
                enhanced_metadata.get(
                    "run_id"
                )
                or "-",
            )

        with meta3:
            st.metric(
                ui_t("Stage"),
                enhanced_metadata.get(
                    "stage"
                )
                or "-",
            )

    except Exception as exc:
        st.error(
            ui_t("读取 Requirements_Enhanced.json 失败："
            f"{exc}")
        )

base_upload = st.file_uploader(
    ui_t("可选：上传双方评分时使用的 Base Requirement"),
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
    key="comparison_base_requirements",
    help=(
        "支持 Requirements_Base.json，或原始 Requirement 的 DOCX / PDF / "
        "Markdown / TXT / Excel / CSV / TSV。非 JSON 文件只用 Python "
        "解析并构建 Base Requirement，不调用 CodeBuddy、也不执行 AI Enhancement。"
        "该文件用于 Benchmark 归档与可复现性核对。"
    ),
)

base_raw: bytes | None = None
base_metadata: dict[str, Any] = {}
base_requirement_map: dict[str, dict[str, Any]] = {}

if base_upload is not None:
    try:
        base_raw = (
            base_upload.getvalue()
        )

        (
            base_requirement_map,
            base_metadata,
        ) = (
            load_base_requirements_source_bytes(
                base_raw,
                base_upload.name,
            )
        )

        if requirement_map:
            if set(
                base_requirement_map
            ) != set(
                requirement_map
            ):
                raise ValueError(
                    "Base Requirement 与 Requirements_Enhanced.json 的 "
                    "Requirement ID 集合不一致。"
                )

            enhanced_run_id = str(
                enhanced_metadata.get(
                    "run_id",
                    "",
                )
                or ""
            ).strip()

            base_run_id = str(
                base_metadata.get(
                    "run_id",
                    "",
                )
                or ""
            ).strip()

            if (
                enhanced_run_id
                and base_run_id
                and enhanced_run_id
                != base_run_id
            ):
                raise ValueError(
                    "Base Requirement 与 Requirements_Enhanced.json Run ID 不一致。"
                )

        st.success(
            ui_t("Base Requirement 已读取并完成 ID / Run 一致性检查。"
            f"识别 {len(base_requirement_map)} 条 Requirement；"
            f"来源格式：{base_metadata.get('source_format') or 'json'}。")
        )

    except Exception as exc:
        base_raw = None
        base_metadata = {}

        st.warning(
            ui_t("Base Requirement 校验失败："
            f"{exc}")
        )


# Enhanced 未上传时，如果提供了 Base，则使用 Base 作为 Requirement Reference。
# Enhanced 已上传时保持原有逻辑不变。
if (
    not requirement_map
    and base_requirement_map
):
    requirement_map = dict(
        base_requirement_map
    )

# Base / Enhanced 都未上传时仍允许对比。
# 此时只使用 evaluation_results 中已经出现的 Requirement ID 建立最小 Reference。
# 这不会恢复双方都未覆盖的 Requirement，因此完整 Coverage 分母不可得。
if not requirement_map:
    observed_requirement_ids = sorted(
        result_requirement_set(
            left_results,
            scored_only=False,
        )
        | result_requirement_set(
            right_results,
            scored_only=False,
        )
        | (
            result_requirement_set(
                initial_results,
                scored_only=False,
            )
            if initial_results
            else set()
        )
    )

    requirement_map = {
        requirement_id: {
            "requirement_id": requirement_id,
            "title": "",
            "description": "",
            "requirement_type": "",
            "source_section": "",
        }
        for requirement_id
        in observed_requirement_ids
    }

    if requirement_map:
        st.info(
            ui_t("Base 与 Enhanced Requirement 均未上传："
            "当前 Comparison 使用 evaluation_results 中已出现的 Requirement ID "
            "进行结果对比。完整 Requirement Coverage 分母无法恢复，"
            "因此 Coverage 仅表示已观察到的 Requirement Scope。")
        )


# ============================================================
# Step 2.5 — Optional Raw UAT for Matched Scenario Pairs
# ============================================================

st.header(
    ui_t("2.5 Optional Matched Scenario Pair Inputs")
)

st.caption(
    ui_t("可选上传双方原始 UAT 文件。页面会在同一 Requirement 内，"
    "使用 Scenario + Expected Result 做一对一文字相似度匹配，"
    "作为更严格的场景配对对比。该功能完全由 Python 完成，不调用 AI。")
)

raw_left_col, raw_right_col = (
    st.columns(2)
)

with raw_left_col:
    left_raw_uat_upload = (
        st.file_uploader(
            ui_t("Optional: Upload Raw UAT for") + f" {left_label}" if st.session_state.get("ui_language") == "English" else f"可选：上传 {left_label} 原始测试案例",
            type=[
                "xlsx",
                "xls",
                "csv",
                "json",
            ],
            key="left_raw_uat",
        )
    )

with raw_right_col:
    right_raw_uat_upload = (
        st.file_uploader(
            ui_t("Optional: Upload Raw UAT for") + f" {right_label}" if st.session_state.get("ui_language") == "English" else f"可选：上传 {right_label} 原始测试案例",
            type=[
                "xlsx",
                "xls",
                "csv",
                "json",
            ],
            key="right_raw_uat",
        )
    )

manual_pair_upload = st.file_uploader(
    ui_t("可选：上传人工确认的 Matched Scenario Pair 文件"),
    type=[
        "xlsx",
        "xls",
        "csv",
        "json",
    ],
    key="manual_matched_pair_file",
    help=ui_t(
        "推荐最终论文使用人工确认 Pair。至少包含 Left/AI Case ID 与 "
        "Right/Human Case ID；可增加 Same Test Intent、Requirement ID、Reason。"
        "若上传成功，人工确认 Pair 将作为主 Matched Pair 结果；文字相似度只作为敏感性分析。"
    ),
)

manual_pair_raw: bytes | None = None

similarity_threshold = st.slider(
    ui_t("Matched Scenario 文字相似度阈值"),
    min_value=0.20,
    max_value=0.90,
    value=0.30,
    step=0.05,
    help=ui_t(
        "正式主结果建议使用 0.30。页面同时固定计算 0.20 / 0.30 / 0.40 "
        "Sensitivity Check。只在 Requirement 相同、且正/负场景极性不冲突的 "
        "Case 之间匹配；这是确定性的文本相似度，不是 AI 语义判断。"
    ),
)

left_raw_uat: bytes | None = None
right_raw_uat: bytes | None = None
left_raw_cases: list[dict[str, Any]] = []
right_raw_cases: list[dict[str, Any]] = []

if (
    requirement_map
    and left_raw_uat_upload
    is not None
):
    try:
        left_raw_uat = (
            left_raw_uat_upload
            .getvalue()
        )

        (
            left_raw_cases,
            left_raw_sheet,
        ) = load_raw_uat_bytes(
            left_raw_uat,
            left_raw_uat_upload.name,
            requirement_map,
        )

        st.success(
            ui_t(f"{left_label} Raw UAT："
            f"读取 {len(left_raw_cases)} 条；"
            f"来源 {left_raw_sheet or '-'}。")
        )

    except Exception as exc:
        st.warning(
            ui_t(f"{left_label} Raw UAT 读取失败：{exc}")
        )

if (
    requirement_map
    and right_raw_uat_upload
    is not None
):
    try:
        right_raw_uat = (
            right_raw_uat_upload
            .getvalue()
        )

        (
            right_raw_cases,
            right_raw_sheet,
        ) = load_raw_uat_bytes(
            right_raw_uat,
            right_raw_uat_upload.name,
            requirement_map,
        )

        st.success(
            ui_t(f"{right_label} Raw UAT："
            f"读取 {len(right_raw_cases)} 条；"
            f"来源 {right_raw_sheet or '-'}。")
        )

    except Exception as exc:
        st.warning(
            ui_t(f"{right_label} Raw UAT 读取失败：{exc}")
        )


# ============================================================
# Step 3 — Compare
# ============================================================

st.header(
    ui_t("3. Compare Scores")
)

ready = bool(
    left_results
    and right_results
    and left_result_raw
    is not None
    and right_result_raw
    is not None
)

if not ready:
    st.info(
        ui_t("请先上传两份 evaluation_results.json。"
        "Base Requirement 与 Requirements_Enhanced.json 均为可选。")
    )

else:
    tables = build_comparison_tables(
        left_results=left_results,
        right_results=right_results,
        requirement_map=requirement_map,
        left_label=left_label,
        right_label=right_label,
    )

    # --------------------------------------------------------
    # Rubric compatibility check
    # --------------------------------------------------------
    left_rubric_versions = result_rubric_versions(
        left_results
    )
    right_rubric_versions = result_rubric_versions(
        right_results
    )

    left_dimension_names = {
        str(
            dimension.get(
                "name",
                "",
            )
            or ""
        ).strip()
        for result in scored_results(
            left_results
        )
        for dimension in result.get(
            "dimensions",
            [],
        )
        if isinstance(
            dimension,
            dict,
        )
        and str(
            dimension.get(
                "name",
                "",
            )
            or ""
        ).strip()
    }

    right_dimension_names = {
        str(
            dimension.get(
                "name",
                "",
            )
            or ""
        ).strip()
        for result in scored_results(
            right_results
        )
        for dimension in result.get(
            "dimensions",
            [],
        )
        if isinstance(
            dimension,
            dict,
        )
        and str(
            dimension.get(
                "name",
                "",
            )
            or ""
        ).strip()
    }

    benchmark_compatible = True

    if (
        left_rubric_versions
        and right_rubric_versions
        and left_rubric_versions
        != right_rubric_versions
    ):
        benchmark_compatible = False
        st.error(
            ui_t("两边 evaluation_results 使用的 Evaluation Rubric Version 不一致："
            f"{left_label}={sorted(left_rubric_versions)}；"
            f"{right_label}={sorted(right_rubric_versions)}。"
            "正式 Benchmark 必须使用同一最终 Rubric 重新评分。")
        )

    if (
        left_dimension_names
        and right_dimension_names
        and left_dimension_names
        != right_dimension_names
    ):
        benchmark_compatible = False
        st.error(
            ui_t("两边评分维度名称不一致。很可能一边是旧版 Requirement Coverage，"
            "另一边是新版 Requirement Alignment and Scenario Coverage。"
            "请用同一版 evaluation_rules.json 对 AI 和 Human 全部重新评分后再作为正式结果。")
        )

    if (
        not left_rubric_versions
        or not right_rubric_versions
    ):
        st.warning(
            ui_t("至少一侧评分结果没有 evaluation_rubric_version（旧版结果常见）。"
            "页面仍可用于查看，但正式论文建议用本次新版评分器把 AI 与 Human 都重跑一次。")
        )

    if initial_results:
        initial_rubric_versions = result_rubric_versions(
            initial_results
        )
        reference_versions = (
            left_rubric_versions
            | right_rubric_versions
        )
        if (
            initial_rubric_versions
            and reference_versions
            and initial_rubric_versions
            != reference_versions
        ):
            st.warning(
                ui_t(f"{initial_label} 的 Rubric Version 与 Final/Human 不一致，"
                "Pipeline Ablation 只能作为参考，不能作为正式实验结论。")
            )

    tables[
        "benchmark_compatible"
    ] = benchmark_compatible

    # --------------------------------------------------------
    # Optional Matched Scenario Pair controls
    # --------------------------------------------------------
    manual_pair_df = pd.DataFrame()
    auto_matched_pair_df = pd.DataFrame()
    pair_sensitivity_df = pd.DataFrame()
    matched_pair_df = pd.DataFrame()
    pair_method = "None"

    if manual_pair_upload is not None:
        try:
            manual_pair_raw = (
                manual_pair_upload
                .getvalue()
            )

            manual_pair_df = (
                build_manual_confirmed_pairs(
                    raw=manual_pair_raw,
                    file_name=(
                        manual_pair_upload.name
                    ),
                    left_results=left_results,
                    right_results=right_results,
                    requirement_map=(
                        requirement_map
                    ),
                    left_label=left_label,
                    right_label=right_label,
                )
            )

            if manual_pair_df.empty:
                st.warning(
                    ui_t("人工 Pair 文件已读取，但没有得到可用的一对一评分 Pair。"
                    "请检查 Case ID、Same Test Intent 和 Requirement ID。")
                )
            else:
                st.success(
                    ui_t("人工确认 Matched Pair："
                    f"{len(manual_pair_df)} 对。正式 Pair 结果优先使用人工确认表。")
                )

        except Exception as exc:
            st.warning(
                ui_t("人工 Matched Pair 文件读取失败："
                f"{exc}")
            )

    if (
        left_raw_cases
        and right_raw_cases
    ):
        auto_matched_pair_df = (
            build_matched_scenario_pairs(
                left_results=(
                    left_results
                ),
                right_results=(
                    right_results
                ),
                left_raw_cases=(
                    left_raw_cases
                ),
                right_raw_cases=(
                    right_raw_cases
                ),
                requirement_map=(
                    requirement_map
                ),
                left_label=left_label,
                right_label=right_label,
                similarity_threshold=(
                    similarity_threshold
                ),
            )
        )

        if not auto_matched_pair_df.empty:
            auto_matched_pair_df[
                "Pair Method"
            ] = (
                f"Lexical auto @ {similarity_threshold:.2f}"
            )

        pair_sensitivity_df = (
            build_pair_sensitivity_table(
                left_results=left_results,
                right_results=right_results,
                left_raw_cases=left_raw_cases,
                right_raw_cases=right_raw_cases,
                requirement_map=requirement_map,
                left_label=left_label,
                right_label=right_label,
            )
        )

    if not manual_pair_df.empty:
        matched_pair_df = (
            manual_pair_df
        )
        pair_method = (
            "Human-confirmed"
        )
    elif not auto_matched_pair_df.empty:
        matched_pair_df = (
            auto_matched_pair_df
        )
        pair_method = (
            f"Lexical auto @ {similarity_threshold:.2f}"
        )

    tables[
        "matched_pair_df"
    ] = matched_pair_df
    tables[
        "auto_matched_pair_df"
    ] = auto_matched_pair_df
    tables[
        "pair_sensitivity_df"
    ] = pair_sensitivity_df
    tables[
        "pair_method"
    ] = pair_method

    if not matched_pair_df.empty:
        left_pair_score_col = (
            f"{left_label} Score"
        )
        right_pair_score_col = (
            f"{right_label} Score"
        )

        left_pair_avg = float(
            matched_pair_df[
                left_pair_score_col
            ].mean()
        )

        right_pair_avg = float(
            matched_pair_df[
                right_pair_score_col
            ].mean()
        )

        pair_rows = pd.DataFrame([
            {
                "Metric": (
                    "Matched Scenario Pair Count"
                ),
                "Metric Role": (
                    "Strict Pair Control"
                ),
                left_label: len(
                    matched_pair_df
                ),
                right_label: len(
                    matched_pair_df
                ),
                "Difference": 0,
            },
            {
                "Metric": (
                    "Matched Scenario Pair Average Score"
                ),
                "Metric Role": (
                    f"Strict Pair Control ({pair_method})"
                ),
                left_label: (
                    left_pair_avg
                ),
                right_label: (
                    right_pair_avg
                ),
                "Difference": (
                    left_pair_avg
                    - right_pair_avg
                ),
            },
        ])

        tables[
            "summary_df"
        ] = pd.concat(
            [
                tables[
                    "summary_df"
                ],
                pair_rows,
            ],
            ignore_index=True,
        )

    # --------------------------------------------------------
    # Optional AI Initial -> Final -> Human pipeline ablation
    # --------------------------------------------------------
    pipeline_ablation_df = pd.DataFrame()

    if initial_results:
        pipeline_ablation_df = (
            build_pipeline_ablation_table(
                initial_results=(
                    initial_results
                ),
                final_results=(
                    left_results
                ),
                human_results=(
                    right_results
                ),
                requirement_map=(
                    requirement_map
                ),
                initial_label=(
                    initial_label
                ),
                final_label=(
                    left_label
                ),
                human_label=(
                    right_label
                ),
            )
        )

        tables[
            "pipeline_ablation_df"
        ] = pipeline_ablation_df

    left_metrics = (
        tables[
            "left_metrics"
        ]
    )

    right_metrics = (
        tables[
            "right_metrics"
        ]
    )

    st.subheader(
        ui_t("Primary Fair Quality Metric")
    )

    primary1, primary2, primary3 = (
        st.columns(3)
    )

    with primary1:
        st.metric(
            ui_t(f"{left_label} Shared Macro"),
            fmt_score(
                tables[
                    "left_macro"
                ]
            ),
        )

    with primary2:
        st.metric(
            ui_t(f"{right_label} Shared Macro"),
            fmt_score(
                tables[
                    "right_macro"
                ]
            ),
        )

    with primary3:
        primary_difference = None

        if (
            tables[
                "left_macro"
            ]
            is not None
            and tables[
                "right_macro"
            ]
            is not None
        ):
            primary_difference = (
                tables[
                    "left_macro"
                ]
                - tables[
                    "right_macro"
                ]
            )

        st.metric(
            ui_t("Primary Fair Difference"),
            (
                f"{primary_difference:+.1f}"
                if primary_difference
                is not None
                else "-"
            ),
        )

    st.caption(
        ui_t("Primary Fair Quality = Shared-Requirement Macro Average。"
        "先在每个双方共有 Requirement 内求平均，再让 Requirement 等权，"
        "减少 Case 数量不同和 Full-Gap 单边缺失造成的偏差。")
    )

    st.subheader(
        ui_t("Raw Output Quality")
    )

    raw1, raw2, raw3, raw4 = (
        st.columns(4)
    )

    with raw1:
        st.metric(
            ui_t(f"{left_label} Overall"),
            fmt_score(
                left_metrics[
                    "average"
                ]
            ),
        )

    with raw2:
        st.metric(
            ui_t(f"{right_label} Overall"),
            fmt_score(
                right_metrics[
                    "average"
                ]
            ),
        )

    with raw3:
        average_difference = None

        if (
            left_metrics[
                "average"
            ]
            is not None
            and right_metrics[
                "average"
            ]
            is not None
        ):
            average_difference = (
                left_metrics[
                    "average"
                ]
                - right_metrics[
                    "average"
                ]
            )

        st.metric(
            ui_t("Raw Output Difference"),
            (
                f"{average_difference:+.1f}"
                if average_difference
                is not None
                else "-"
            ),
        )

    with raw4:
        st.metric(
            ui_t("Shared Requirements"),
            len(
                tables[
                    "shared_requirement_ids"
                ]
            ),
        )

    st.subheader(
        ui_t("Requirement Coverage")
    )

    cov1, cov2, cov3, cov4 = (
        st.columns(4)
    )

    with cov1:
        st.metric(
            ui_t("Enhanced Requirements"),
            len(
                requirement_map
            ),
        )

    with cov2:
        st.metric(
            ui_t(f"{left_label} Coverage"),
            (
                f"{len(tables['left_case_covered_ids'])}/"
                f"{len(requirement_map)} "
                f"({(tables['left_coverage_rate'] or 0) * 100:.1f}%)"
            ),
        )

    with cov3:
        st.metric(
            ui_t(f"{right_label} Coverage"),
            (
                f"{len(tables['right_case_covered_ids'])}/"
                f"{len(requirement_map)} "
                f"({(tables['right_coverage_rate'] or 0) * 100:.1f}%)"
            ),
        )

    with cov4:
        st.metric(
            ui_t("Neither Covered"),
            len(
                tables[
                    "neither_case_covered_ids"
                ]
            ),
        )

    st.dataframe(
        tables[
            "coverage_df"
        ],
        use_container_width=True,
        hide_index=True,
    )

    st.subheader(
        ui_t("Overall / Fair Scope Summary")
    )

    st.dataframe(
        tables[
            "summary_df"
        ],
        use_container_width=True,
        hide_index=True,
    )

    st.subheader(
        ui_t("Requirement-Level Comparison")
    )

    st.dataframe(
        tables[
            "requirement_df"
        ],
        use_container_width=True,
        hide_index=True,
    )

    if (
        isinstance(
            matched_pair_df,
            pd.DataFrame,
        )
        and not matched_pair_df.empty
    ):
        st.subheader(
            ui_t("Matched Scenario Pair Comparison")
        )

        pair1, pair2, pair3 = (
            st.columns(3)
        )

        left_pair_avg = float(
            matched_pair_df[
                f"{left_label} Score"
            ].mean()
        )

        right_pair_avg = float(
            matched_pair_df[
                f"{right_label} Score"
            ].mean()
        )

        with pair1:
            st.metric(
                ui_t("Matched Pairs"),
                len(
                    matched_pair_df
                ),
            )

        with pair2:
            st.metric(
                ui_t(f"{left_label} Pair Avg"),
                f"{left_pair_avg:.1f}",
            )

        with pair3:
            st.metric(
                ui_t(f"{right_label} Pair Avg"),
                f"{right_pair_avg:.1f}",
                delta=(
                    f"{left_pair_avg - right_pair_avg:+.1f} Left-Right"
                ),
            )

        st.dataframe(
            matched_pair_df,
            use_container_width=True,
            hide_index=True,
        )

        if pair_method == "Human-confirmed":
            st.caption(
                ui_t("当前主 Matched Scenario Pair 使用人工确认的一对一 Pair，"
                "适合作为论文中的严格场景控制结果。自动文字匹配仅作为 Sensitivity Check。")
            )
        else:
            st.caption(
                ui_t("当前 Matched Scenario Pair 使用同一 Requirement 内的确定性文字相似度做一对一配对。"
                "它是辅助控制指标，正式论文建议再上传人工确认 Pair。")
            )

    elif (
        left_raw_uat_upload
        is not None
        or right_raw_uat_upload
        is not None
        or manual_pair_upload
        is not None
    ):
        st.info(
            ui_t("当前没有得到可用的 Matched Scenario Pair。请检查 Raw UAT、相似度阈值或人工 Pair 文件。")
        )

    if (
        isinstance(
            pair_sensitivity_df,
            pd.DataFrame,
        )
        and not pair_sensitivity_df.empty
    ):
        st.subheader(
            ui_t("Matched Pair Threshold Sensitivity")
        )
        st.caption(
            ui_t("固定展示 0.20 / 0.30 / 0.40。若不同阈值下结论方向一致，"
            "说明 Matched Pair 结果不是由单一阈值偶然造成。")
        )
        st.dataframe(
            pair_sensitivity_df,
            use_container_width=True,
            hide_index=True,
        )

    if (
        isinstance(
            pipeline_ablation_df,
            pd.DataFrame,
        )
        and not pipeline_ablation_df.empty
    ):
        st.subheader(
            ui_t("AI Initial → Final → Human Ablation")
        )
        st.caption(
            ui_t("用于区分 Generator 初始输出质量与 Reviewer / Selective Repair 带来的提升。"
            "Three-way Shared Macro 使用三套数据共同覆盖的 Requirement，保证范围一致。")
        )
        st.dataframe(
            pipeline_ablation_df,
            use_container_width=True,
            hide_index=True,
        )

    with st.expander(
        ui_t("查看全部 Case 分数")
    ):
        st.dataframe(
            tables[
                "case_df"
            ],
            use_container_width=True,
            hide_index=True,
        )

    with st.expander(
        ui_t("查看 Dimension 对比")
    ):
        st.dataframe(
            tables[
                "dimension_df"
            ],
            use_container_width=True,
            hide_index=True,
        )

    with st.expander(
        ui_t("查看 Score Distribution")
    ):
        st.dataframe(
            tables[
                "distribution_df"
            ],
            use_container_width=True,
            hide_index=True,
        )

    result_ids = (
        result_requirement_set(
            left_results,
            scored_only=False,
        )
        | result_requirement_set(
            right_results,
            scored_only=False,
        )
    )

    missing_from_reference = sorted(
        result_ids
        - set(
            requirement_map
        )
    )

    if missing_from_reference:
        st.warning(
            "以下 Requirement ID 出现在评分结果中，但不在当前 "
            "Requirement Reference 中："
            + ", ".join(
                missing_from_reference
            )
        )

    # ========================================================
    # Step 4 — Export + Automatic Archive
    # ========================================================

    st.header(
        ui_t("4. Export & Archive Comparison")
    )

    excel_bytes = build_excel_report(
        tables=tables,
        left_label=left_label,
        right_label=right_label,
        enhanced_metadata=(
            enhanced_metadata
        ),
        base_metadata=(
            base_metadata
        ),
    )

    fingerprint = comparison_fingerprint(
        left_raw=left_result_raw,
        right_raw=right_result_raw,
        enhanced_raw=enhanced_raw,
        base_raw=(
            base_raw
        ),
        left_label=left_label,
        right_label=right_label,
        left_uat_raw=(
            left_raw_uat
        ),
        right_uat_raw=(
            right_raw_uat
        ),
        initial_result_raw=(
            initial_result_raw
        ),
        manual_pair_raw=(
            manual_pair_raw
        ),
        similarity_threshold=(
            similarity_threshold
        ),
    )

    archive_root = Path(
        "data/comparison"
    )

    archive_registry = (
        st.session_state.setdefault(
            "comparison_archive_registry",
            {},
        )
    )

    archive_path_text = (
        archive_registry.get(
            fingerprint
        )
    )

    if not archive_path_text:
        try:
            archive_path = write_archive(
                archive_root=(
                    archive_root
                ),
                excel_bytes=excel_bytes,
                left_result_raw=(
                    left_result_raw
                ),
                right_result_raw=(
                    right_result_raw
                ),
                enhanced_raw=(
                    enhanced_raw
                ),
                base_raw=(
                    base_raw
                ),
                left_result_name=(
                    left_upload.name
                ),
                right_result_name=(
                    right_upload.name
                ),
                enhanced_name=(
                    enhanced_upload.name
                    if enhanced_upload
                    is not None
                    else None
                ),
                base_name=(
                    base_upload.name
                    if base_upload
                    is not None
                    else None
                ),
                left_label=left_label,
                right_label=right_label,
                tables=tables,
                enhanced_metadata=(
                    enhanced_metadata
                ),
                fingerprint=fingerprint,
                left_uat_raw=(
                    left_raw_uat
                ),
                right_uat_raw=(
                    right_raw_uat
                ),
                left_uat_name=(
                    left_raw_uat_upload.name
                    if left_raw_uat_upload
                    is not None
                    else None
                ),
                right_uat_name=(
                    right_raw_uat_upload.name
                    if right_raw_uat_upload
                    is not None
                    else None
                ),
                initial_result_raw=(
                    initial_result_raw
                ),
                initial_result_name=(
                    initial_upload.name
                    if initial_upload
                    is not None
                    else None
                ),
                manual_pair_raw=(
                    manual_pair_raw
                ),
                manual_pair_name=(
                    manual_pair_upload.name
                    if manual_pair_upload
                    is not None
                    else None
                ),
                similarity_threshold=(
                    similarity_threshold
                ),
            )

            archive_path_text = str(
                archive_path
            )

            archive_registry[
                fingerprint
            ] = archive_path_text

        except Exception as exc:
            st.error(
                ui_t("自动归档失败，但仍可下载 Excel："
                f"{exc}")
            )

    if archive_path_text:
        st.success(
            ui_t("本次 Comparison 已自动归档。")
        )

        st.code(
            archive_path_text,
            language=None,
        )

        st.caption(
            ui_t("归档包含 comparison.xlsx、双方 evaluation_results 和 comparison_metadata.json；"
            "如上传 Base Requirement、Requirements_Enhanced.json、Raw UAT、"
            "AI Initial 评分或人工确认 Pair，也会一起保存。"
            "最新副本同时写入 data/comparison/comparison_latest.xlsx。")
        )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    safe_left = safe_path_label(
        left_label
    )

    safe_right = safe_path_label(
        right_label
    )

    file_name = (
        f"{timestamp}_{safe_left}_vs_"
        f"{safe_right}_Comparison.xlsx"
    )

    st.download_button(
        ui_t("⬇️ 下载 Human vs AI 对比 Excel"),
        data=excel_bytes,
        file_name=file_name,
        mime=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        use_container_width=True,
        type="primary",
    )

    st.caption(
        ui_t("Excel 包含 Summary、Coverage_Summary、Per_Requirement、"
        "All_Case_Scores、Shared_Scope_Cases、Dimension_Comparison、"
        "Score_Distribution、Requirement_Reference、Methodology；"
        "如提供对应输入，还会增加 Matched_Scenario_Pairs、Auto_Matched_Pairs、"
        "Pair_Sensitivity 和 Pipeline_Ablation。")
    )
