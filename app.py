from pathlib import Path

# 读取项目根目录 .env，让 Streamlit 进程和它启动的 ai_main 子进程都能拿到密钥。
# 密钥只留在 .env，不写进任何源码。
try:
    from dotenv import load_dotenv as _uat_load_dotenv
    _uat_load_dotenv(Path(__file__).resolve().parent / '.env', override=False)
except (ImportError, OSError):
    pass
from io import BytesIO
from datetime import datetime
import ast
import copy
import hashlib
import json
import os
import queue
import re
import statistics
import subprocess
import sys
import threading
import time

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter
import pandas as pd
import streamlit as st

from src.document.document_parser import DocumentParser
from src.requirements.requirement_extractor import RequirementExtractor
from src.requirements.ai_requirement_extractor import AIRequirementExtractor
from src.requirements.validator import RequirementValidator
from src.llm.client_factory import create_llm_client
from src.generation.ai_test_case_generator import AITestCaseGenerator
from src.models.test_case import TestCase
from src.models.requirement import Requirement
from src.utils.experiment_logging import record_ui_run as _exp_record_ui_run
from src.uat_chat.workspace import (
    restore_active_workspace as _uat_restore_active_workspace,
    save_workspace as _uat_save_workspace,
    clear_active_workspace as _uat_clear_active_workspace,
    read_run_workspace as _uat_read_run_workspace,
    rename_history_run_folder as _uat_rename_history_run_folder,
    refresh_workbench_paths as _uat_refresh_workbench_paths,
)
from src.uat_chat.generation_archive import (
    capture_original_generation as _uat_capture_original_generation,
    read_original_generation as _uat_read_original_generation,
    read_legacy_generation_log as _uat_read_legacy_generation_log,
)
from src.uat_chat.pipeline_job import (
    launch_job as _uat_launch_job,
    read_active_job as _uat_read_active_job,
    read_job_lines as _uat_read_job_lines,
    clear_active_job as _uat_clear_active_job,
)

# Streamlit recreates Session State after closing a tab. Restore this Run's
# saved workbench BEFORE any widgets are constructed, not in the chat overlay.
_UAT_PROJECT_ROOT = Path(__file__).resolve().parent
_uat_restore_active_workspace(_UAT_PROJECT_ROOT, st.session_state)
_uat_refresh_workbench_paths(_UAT_PROJECT_ROOT, st.session_state)

# An archived Run is selected from a picker much later in this script. By then
# the sidebar controls have already been instantiated. Streamlit prohibits
# modifying those widget-backed keys in that same rerun. Stage their desired
# values and apply them at the TOP of the next rerun, before any widgets exist.
_UAT_HISTORY_SIDEBAR_KEYS = ('ui_language', 'ui_compact_demo', 'uat_generation_model', 'uat_llm_backend')
_uat_history_pending_sidebar = st.session_state.pop('_uat_history_pending_sidebar', None)
if isinstance(_uat_history_pending_sidebar, dict):
    for _key in _UAT_HISTORY_SIDEBAR_KEYS:
        if _key not in _uat_history_pending_sidebar:
            continue
        _value = _uat_history_pending_sidebar[_key]
        if _key == 'ui_language' and _value not in ('中文', 'English'):
            continue
        if _key == 'ui_compact_demo' and not isinstance(_value, bool):
            continue
        if (_key == 'uat_generation_model'
                and _value not in ('hy4-preview', 'glm-5.3', 'deepseek-v4.1-flash')):
            continue
        if _key == 'uat_llm_backend' and _value not in ('codebuddy_cli', 'direct_api'):
            continue
        st.session_state[_key] = _value


def _uat_checkpoint():
    """Persist the complete post-generation web workbench (no model calls)."""
    return _uat_save_workspace(_UAT_PROJECT_ROOT, st.session_state)


# UI-only reset before Streamlit constructs any widgets. A long-running model
# request would otherwise leave the previous result widgets GREYED OUT (stale)
# until the generation script finally reaches Section 02. First finish one
# clean, non-generating rerun; launch the pipeline on the following rerun.
def _uat_prepare_for_new_generation_click():
    """Detach prior display, never delete the previous Run or its AI chat."""
    # Save any earlier manual edits under their original Run before detaching.
    _uat_checkpoint()
    _uat_clear_active_workspace(_UAT_PROJECT_ROOT)
    _uat_clear_active_job(_UAT_PROJECT_ROOT)
    st.session_state.update({
        'demo_mode': False,
        'last_run_summary': None,
        'last_run_logs': [],
        'last_run_status': 'running',
        'last_uat_rows': [],
        'last_uat_headers': [],
        'review_uat_rows': [],
        'review_requirement_ids': [],
        '_uat_review_initialized': False,
        '_uat_workspace_suspended': True,
        '_uat_workspace_restored': '',
        '_uat_original_log_is_complete': False,
        '_uat_original_log_source': '',
        'last_saved_review_version': '',
        'confirmed_excel_path': '',
        'last_regenerated_case_id': '',
        'last_review_status_reset_case_id': '',
        'show_manual_case_form': False,
        'show_regeneration_panel': False,
        # 新一轮生成重新走“先问后生成”，不沿用上一轮的澄清记录。
        '_uat_preflight_confirmed': False,
        '_uat_clarifications_path': '',
        '_uat_preflight_record_path': '',
        'uat_preflight_questions': None,
        '_uat_confirm_regenerate': False,
        # An open read-only history pane is independent of the new generation.
        # Preserve its visibility and selected Run through both clean-frame
        # and live-progress reruns (no old editable workbench is retained).
    })
    # 点击生成不隐藏历史：用户收起就保持收起，展开就保持展开。
    if '_uat_history_panel_open' in st.session_state:
        _history_was_open = bool(st.session_state.get('_uat_history_panel_open'))
    else:
        _history_was_open = bool(
            st.session_state.get('uat_chat_history_run_picker') not in
            (None, '不查看历史 Run'))
    st.session_state['_uat_history_panel_open'] = _history_was_open
    st.session_state['review_editor_version'] = int(
        st.session_state.get('review_editor_version', 0) or 0) + 1
    # Preserve the read-only selection and panel.  The prior editable scope
    # has been cleared above, so this is only a preview and cannot mutate it.
    # A pending one-shot picker reset from an older navigation must not close
    # the selection after a new generation click.
    st.session_state.pop('_uat_history_selected_changed', None)
    st.session_state.pop('_uat_history_loaded_run', None)
    st.session_state.pop('_uat_history_pending_sidebar', None)
    st.session_state.pop('_uat_history_pending_model', None)
    st.session_state.pop('_uat_clean_generation_view_ready', None)



def _uat_capture_generation_safely(summary, log_lines):
    """Save the original completion report and a Run-local safety copy."""
    archived = False
    try:
        archived = bool(_uat_capture_original_generation(PROJECT_ROOT, summary, log_lines))
    except (OSError, ValueError, TypeError) as exc:
        print('[UAT generation archive] 保存原始完成页失败：', type(exc).__name__, exc)
    # The main archive may fail for a detached/background Run. The independent
    # copy makes its original summary and COMPLETE log recoverable in history.
    try:
        copied = _uat_save_generation_history_copy(summary, log_lines)
    except (OSError, ValueError, TypeError) as exc:
        print('[UAT generation archive] 保存独立备份失败：', type(exc).__name__, exc)
        copied = False
    return archived or copied


# ---------------------------------------------------------
# Web <-> production execution channel (task state only).
# Production (ai_main.py) accepts ANY safe Run ID through UAT_APP_RUN_ID.
# The web must therefore never assume a timestamp-only Run ID, and a Run is
# always identified by exactly the ID ai_main.py itself printed.
# ---------------------------------------------------------
def _uat_valid_run_id(value):
    """Return a safe production Run ID token, or '' when it is not usable."""
    token = str(value or '').strip().strip('[](){}<>"\'`')
    token = token.rstrip('.;,，。；、')
    if not token:
        return ''
    try:
        from src.uat_chat.run_identity import safe_id
    except ImportError:
        return ''
    if not safe_id(token) or token in ('.', '..'):
        return ''
    return token


def _uat_run_id_from_log_lines(lines, *, limit=400):
    """Read the Run ID ai_main.py printed, for every supported Run-ID format."""
    pending = list(lines or [])[-max(1, int(limit)):]
    for raw in reversed(pending):
        text = str(raw)
        for marker in ('本次运行 ID：', '本次运行 ID:',
                       '运行 ID：', '运行 ID:'):
            index = text.find(marker)
            if index < 0:
                continue
            tail = text[index + len(marker):].strip()
            token = tail.split()[0] if tail else ''
            run_id = _uat_valid_run_id(token)
            if run_id:
                return run_id
    return ''


def _uat_job_process_alive(job):
    """True/False when the detached ai_main process state can be verified."""
    if not isinstance(job, dict):
        return None
    try:
        pid = int(job.get('pid') or 0)
    except (TypeError, ValueError):
        return None
    if pid <= 0:
        return None
    if os.name != 'nt':
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except OSError:
            return None
    try:
        result = subprocess.run(
            ['tasklist', '/FI', f'PID eq {pid}', '/NH', '/FO', 'CSV'],
            capture_output=True, text=True, timeout=8, check=False,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None  # Never guess when the process list is unavailable.
    return ('"%d"' % pid) in (result.stdout or '')


def _uat_job_is_stale(job):
    """A running job is stale only when its own process is verifiably gone.

    A worker that dies before spawning ai_main keeps status='starting' with no
    pid; only that case uses a long local age limit so generation is not locked
    forever after a host restart.  History files are never modified here.
    """
    if not isinstance(job, dict) or job.get('status') not in ('starting', 'running'):
        return False
    alive = _uat_job_process_alive(job)
    if alive is not None:
        return alive is False
    if job.get('status') != 'starting':
        return False
    raw = str(job.get('started_at') or '')
    try:
        started = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return False
    if started.tzinfo is None:
        started = started.astimezone()
    return (datetime.now(started.tzinfo) - started).total_seconds() > 1800


# =========================================================
# 页面配置
# =========================================================

st.set_page_config(
    page_title=("AI-Assisted UAT Test Case Generation Platform"
                if st.session_state.get("ui_language", "中文") == "English"
                else "AI 辅助 UAT 测试案例生成平台"),
    page_icon="🧪",
    layout="wide"
)


# =========================================================
# UI Refresh (presentation-only): lightweight banking dashboard styling.
# No session-state, generation, history, chat or scoring data is changed.
# =========================================================
st.markdown("""
<style>
:root { --uat-blue:#2563eb; --uat-cyan:#0d9488; --uat-radius:15px; }
/* Streamlit 每次 rerun 会把“旧内容”淡成灰色再换新内容，看起来像整页黑→灰→黑。
   这里取消这层淡出，页面内容保持原色，交互后不再出现整页变灰。 */
[data-stale="true"], [data-stale="true"] * { opacity: 1 !important; transition: none !important; }
.stApp [data-testid="stAppViewContainer"] > section { transition: none !important; }
[data-testid="stAppViewContainer"] {
  background:
    radial-gradient(ellipse 520px 260px at 85% 0%, rgba(37,99,235,.070), transparent 75%),
    radial-gradient(ellipse 420px 220px at 15% 12%, rgba(13,148,136,.055), transparent 75%),
    var(--background-color);
}
[data-testid="stMainBlockContainer"] { max-width: 1320px; padding-top:1.55rem; padding-bottom:3.5rem; }
[data-testid="stSidebar"] { border-right:1px solid rgba(120,136,155,.17); }
[data-testid="stSidebar"] [data-testid="stMarkdownContainer"] h3 { letter-spacing:.012em; }
h1, h2, h3 { letter-spacing: -.025em; }
h1 { font-weight:760 !important; }
[data-testid="stMetric"] {
  border: 1px solid rgba(128,142,161,.22);
  border-radius: 14px;
  padding: .85rem 1rem;
  background: color-mix(in srgb, var(--secondary-background-color) 65%, transparent);
  box-shadow:0 3px 15px rgba(40,58,90,.025);
}
[data-testid="stMetricLabel"] { font-size:.80rem; font-weight:580; }
[data-testid="stMetricValue"] { font-weight:750; letter-spacing:-.04em; }
[data-testid="stVerticalBlockBorderWrapper"] > div {
  border-radius: 16px;
}
div[data-testid="stExpander"] {
  border-radius:12px;
  border-color:rgba(121,139,161,.24);
  background:color-mix(in srgb, var(--secondary-background-color) 36%, transparent);
}
div[data-testid="stExpander"] summary { font-weight:620; }
div[data-testid="stButton"] button[kind="primary"] {
  background:linear-gradient(115deg,#1d4ed8,#2563eb);
  border-color:transparent;
  border-radius:10px;
  box-shadow:0 5px 14px rgba(37,99,235,.17);
  font-weight:680;
}
/* 需求检测/生成进行中：整颗主按钮变灰，而不只是文字变浅。 */
.st-key-uat_start_generate button:disabled,
.st-key-uat_start_generate button[disabled],
.st-key-uat_start_generate button[kind="primary"]:disabled {
  background:#9aa3b2 !important;
  background-image:none !important;
  border-color:#9aa3b2 !important;
  color:#ffffff !important;
  opacity:1 !important;
  box-shadow:none !important;
  cursor:not-allowed !important;
}
div[data-testid="stButton"] button[kind="secondary"],
div[data-testid="stDownloadButton"] button { border-radius:10px; }
[data-testid="stFileUploader"] { border-radius:12px; }
[data-testid="stDataFrame"] { border-radius:12px; overflow:hidden; }
.uat-section-kicker {
  color:#2563eb; font-weight:780; font-size:clamp(.68rem, 1.2vw, .79rem);
  letter-spacing:.07em; text-transform:uppercase; margin:.5rem 0 .32rem;
  line-height:1.7; padding:.12rem 0; display:block; width:100%; max-width:100%;
  white-space:normal; overflow:visible; overflow-wrap:anywhere;
}
.uat-hero-lead { color:var(--text-color); opacity:.72; font-size:.96rem; margin:.18rem 0 .75rem; }
.uat-quicknav { display:flex; gap:.46rem; flex-wrap:wrap; margin:.4rem 0 1.25rem; }
.uat-quicknav a {
  display:inline-flex; align-items:center; gap:.3rem;
  border:1px solid rgba(118,139,167,.25);
  padding:.45rem .86rem; border-radius:999px;
  font-size:.84rem; font-weight:600; text-decoration:none !important;
  color:inherit !important; background:color-mix(in srgb, var(--secondary-background-color) 60%, transparent);
}
.uat-quicknav a:hover { border-color:#2563eb; background:rgba(37,99,235,.055); }
.uat-section-anchor { height:0; scroll-margin-top:80px; }
/* Long business text must wrap inside the page, never be cut off.
   Native st.dataframe truncates cells; all case tables use a wrapped HTML
   table instead, and these rules keep markdown/code blocks readable too. */
[data-testid="stMarkdownContainer"] table { table-layout:fixed; width:100%; }
[data-testid="stMarkdownContainer"] th,
[data-testid="stMarkdownContainer"] td {
  white-space:normal !important;
  overflow-wrap:anywhere; word-break:break-word; vertical-align:top;
}
[data-testid="stMarkdownContainer"] p,
[data-testid="stMarkdownContainer"] li,
[data-testid="stCaptionContainer"] { overflow-wrap:anywhere; }
[data-testid="stCode"] pre,
[data-testid="stCode"] code {
  white-space:pre-wrap !important;
  overflow-wrap:anywhere; word-break:break-word;
}
[data-testid="stJson"] { overflow-wrap:anywhere; }
@media (max-width:740px) {
 [data-testid="stMainBlockContainer"] { padding-left:1rem; padding-right:1rem; }
 .uat-quicknav { gap:.36rem; }
 .uat-quicknav a { font-size:.77rem; padding:.39rem .61rem; }
}
/* Dashboard intro: no full-width wall of text beneath the title. */
.uat-workspace-intro { max-width:940px; margin:.16rem 0 1.15rem; }
.uat-workspace-subtitle { font-size:1.03rem; line-height:1.72;
  color:var(--text-color); opacity:.78; margin:.2rem 0 .8rem; }
.uat-feature-chips { display:flex; gap:.5rem; flex-wrap:wrap; margin:.75rem 0 .9rem; }
.uat-feature-chip { border:1px solid rgba(112,133,161,.25);
  background:color-mix(in srgb, var(--secondary-background-color) 58%, transparent);
  border-radius:10px; padding:.40rem .72rem; font-size:.83rem; font-weight:560;
  color:var(--text-color); }
.uat-feature-chip strong { color:#2070c6; font-weight:780; }
.uat-steps { display:grid; grid-template-columns:repeat(4,minmax(0,1fr));
  gap:.5rem; max-width:1100px; margin:.5rem 0 1.08rem; }
.uat-step { display:flex; align-items:center; gap:.5rem;
  background:color-mix(in srgb, var(--secondary-background-color) 62%, transparent);
  border:1px solid rgba(112,133,161,.19); border-radius:12px; padding:.65rem .75rem; }
.uat-step-num { flex-shrink:0; width:27px; height:27px; border-radius:8px;
  background:rgba(37,99,235,.12); color:#2563eb;
  display:flex; align-items:center; justify-content:center; font-weight:800; font-size:.8rem; }
.uat-step-label { min-width:0; font-size:.84rem; font-weight:620; line-height:1.4; }
.uat-bank-note { border-left:3px solid #0d9488; padding:.45rem .7rem;
  margin:.38rem 0 .7rem; border-radius:0 8px 8px 0;
  background:rgba(13,148,136,.055); font-size:.87rem; line-height:1.65; }
.uat-run-scope { background:rgba(37,99,235,.055); border:1px solid rgba(37,99,235,.17);
  padding:.6rem .85rem; border-radius:11px; font-size:.89rem; line-height:1.6;
  margin:.55rem 0 .95rem; overflow-wrap:anywhere; }
.uat-run-scope code { font-size:.85rem; }
@media (max-width:960px) {
 .uat-steps { grid-template-columns:repeat(2,minmax(0,1fr)); }
}
@media (max-width:600px) {
 .uat-steps { grid-template-columns:repeat(1,minmax(0,1fr)); }
 .uat-workspace-subtitle { font-size:.92rem; }
 .uat-feature-chips { gap:.35rem; }
 .uat-feature-chip { font-size:.75rem; padding:.35rem .5rem; }
 [data-testid="stMainBlockContainer"] { padding-top:1rem; }
}
</style>
""", unsafe_allow_html=True)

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
    "AI 重新生成选中案例":"Regenerate Selected Case with AI", "保存当前审核版本":"Save Current Review Version", "下载当前审核版本":"Download Current Review Version",
    "保存人工修订版本":"Save Manual Review Version",
    "下载已保存人工修订版本":"Download Saved Manual Review Version",
    "人工修订版本":"Manual Review Version",
    "有未保存的人工修订更改。":"There are unsaved manual review changes.",
    "人工修订版本已保存：":"Manual review version saved: ",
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

_UI_EN.update({
    "选择": "Select",
    "审核状态": "Review Status",
    "全部 Requirement": "Total Requirements",
    "当前测试集已覆盖": "Requirements Covered",
    "当前测试集 Coverage": "Current Case Coverage",
    "已确认 Coverage": "Confirmed Coverage",
    "当前测试集已为全部可执行 Requirement 配置至少 1 条 Test Case。": "Every executable requirement has at least one test case.",
    "按“已确认”案例计算，尚未确认覆盖的可执行 Requirement：": "Executable requirements not yet covered by confirmed cases: ",
    "当前测试集中尚无 Test Case 的可执行 Requirement：": "Executable requirements without any test cases: ",
    "发现 Test Case 关联了本次 Requirement 集合之外的 ID：": "Test cases reference requirement IDs outside the current dataset: ",
    "。请检查人工新增或编辑的关联需求。": ". Check requirement IDs in manually added or edited cases.",
    "勾选 1 条后可查看完整内容、AI 单条重生成；也可勾选多条后删除。": "Select one case to view details or regenerate it with AI. Select multiple cases to delete.",
    "保存当前案例修改": "Save Case Changes",
})

_REVIEW_STATUS_EN = {"待审核": "Pending Review", "已确认": "Confirmed", "需修改": "Needs Revision"}
_REVIEW_STATUS_ZH = {value: key for key, value in _REVIEW_STATUS_EN.items()}


# Bilingual display labels only. Business data and exports remain unchanged.
_UI_ZH.update({'Requirement': '需求数量', 'Initial UAT': '初始测试案例', 'Final UAT': '最终测试案例', 'Final Coverage': '最终覆盖率', 'Python Quality': 'Python 质量检查', 'Reviewer': 'AI 语义审核', 'Test Case ID': '测试案例编号', 'Requirement ID': '需求编号', 'Scenario': '测试场景', 'Type': '测试类型', 'Priority': '优先级', 'Positive': '正向测试', 'Negative': '负向测试', 'Boundary': '边界测试', 'High': '高', 'Medium': '中', 'Low': '低', 'PASS': '通过', 'FAIL': '未通过', 'Repair Rounds': '修复轮数', 'Remaining Issues': '待处理问题数', 'Final Reviewer Issues': '待处理审核问题', 'Current Dataset Coverage': '当前测试集覆盖率', 'AI Call Summary': 'AI 调用统计', 'Test Type Distribution': '测试类型分布', 'Run Details and Full Stage Information': '运行详情与完整阶段信息', 'View Detailed Logs of Last Run': '查看最近一次运行日志', 'Manual UAT Review Workspace': 'UAT 人工审核工作台', 'Latest Run Summary': '最近一次任务摘要', 'Review Status': '审核状态', 'Select': '选择', 'Confirmed': '已确认', 'Pending Review': '待审核', 'Needs Revision': '需修改', 'Full Gap': '完整缺口', 'Coverage': '覆盖率', 'Initial Coverage': '初始覆盖率', 'Test Cases': '测试案例', 'Total Cases': '案例总数', 'Completed': '已完成', 'Upload': '上传', 'Download': '下载', 'Run': '运行', 'Model': '模型', 'Generator': '生成器', 'Stage': '阶段', 'Score': '评分', 'Case Source': '案例来源', 'Evaluation Settings': '评价设置', 'Comparison Settings': '对比设置', 'Evaluation Results': '评价结果', 'Requirements': '需求数量', 'Input': '输入', 'Output': '输出', 'Dataset': '数据集', 'AI': 'AI'})
_UI_EN.update({'上方列表用于快速浏览、选择案例和修改审核状态。勾选 1 条案例后，下方会显示“当前选中案例完整内容”，Scenario、Preconditions、Test Data、Test Steps、Expected Result 都会完整显示并可编辑。审核区使用局部刷新，不会再把整页跳回上传区域。': 'Use the table to browse and select test cases or change review status. Select one case to open its complete editable details below. Editing refreshes only the review area.', '只测试网页交互，不调用 CodeBuddy、Requirement Extraction Agent、Generator Agent、Reviewer Agent 或 LangGraph。适合快速检查编辑、审核状态、删除、新增、Coverage、Traceability、版本保存和 Confirmed Excel。': 'Test the UI without calling CodeBuddy or the AI workflow. Check editing, review status, deletion, manual additions, coverage, traceability and exports.', 'Requirement ID 使用下拉选择，避免人工输入不存在的 Requirement。新增案例的 Case ID 由系统自动生成，审核状态默认为“待审核”。': 'Select a requirement ID from the dropdown. Case IDs are assigned automatically, and newly added cases start as Pending Review.', '目前没有“已确认”案例。请先在表格的审核状态中将需要正式导出的案例标记为“已确认”。': 'No cases are confirmed yet. Mark the relevant cases as Confirmed before exporting.', '✅ Pipeline 已执行结束。': '✅ Pipeline execution completed.', '❌ 最近一次 Pipeline 未正常结束；下面保留已经完成的阶段和部分结果。': '❌ The last pipeline run did not complete. Completed stages and partial results are retained below.', 'Selective Repair 当前每批最多 5 条 Rewrite Case；Delete 由 Python 直接处理，Manual Review / Requirement Gap 不调用大模型。': 'Selective Repair processes up to five rewrite cases per batch. Python handles deletion; manual reviews and requirement gaps do not invoke the model.', '#### 最终 Reviewer Issue 构成': '#### Final Reviewer Issue Breakdown', '#### Requirement Gap / 待业务确认': '#### Requirement Gaps / Pending Business Confirmation', '这些 Gap 不会被伪装成 Test Case。Full 表示当前整条 Requirement 暂时无法形成可判定 UAT；Partial 表示仍有可测试部分，但部分规则需要业务确认。': 'Gaps are not presented as valid test cases. Full means the requirement is not currently testable; Partial means part is testable while some rules require business clarification.', '这里展示 Reviewer 在本次运行中识别到的重复或相似案例；即使案例后来被 Selective Repair 删除，发现记录仍然保留。': 'Shows duplicate or similar cases found by the reviewer, including findings for cases later removed by selective repair.', '##### 已完成阶段': '##### Completed Stages', '当前为 Demo 模式：使用 3 条模拟 Requirement / 6 条模拟 Test Case，不会产生真实 AI 调用费用或等待时间。': 'Demo mode uses three sample requirements and six sample test cases. It makes no AI calls and incurs no model charges.', '当前 Generator：H0 - Original Baseline（原始 Prompt，未修改）。': 'Current generator: H0 — Original Baseline (unchanged prompt).', '本次将自动执行 AI Requirement 语义增强，无需上传 Enhanced 文件。': 'AI requirement enhancement will run automatically. No enhanced file is needed.', 'Initial = Generator Agent 首次生成结果；Final = Reviewer Agent + Selective Repair 后结果。': 'Initial is the first generator output; Final is the output after AI review and selective repair.', '当前选择了多条 Test Case。多选可用于批量删除；如需查看完整内容或 AI 单条重生成，请只勾选 1 条。': 'Multiple cases selected. Bulk deletion is supported; select only one case to view details or regenerate it.', '提示：在上方列表第一列勾选 1 条 Test Case，即可在这里查看完整内容并编辑。': 'Select one case in the first column to view and edit its complete details here.', '当前无法取得本次 Requirement ID，因此不能新增人工 Test Case。': 'Requirement IDs are unavailable; a manual case cannot be added.', '#### AI 重新生成指定案例': '#### Regenerate Selected Case with AI', '只重新生成这一条；Case ID 和 Requirement ID 保持不变，其他 Test Case 不修改。重新生成后审核状态自动回到“待审核”。': 'Only the selected case is regenerated. Case and requirement IDs remain unchanged; other cases are unaffected. Review status returns to Pending Review.', '✅ Graph 执行完成；自动质量检查与 Reviewer 均无待处理问题。': '✅ Graph completed; no unresolved issues from automated quality checks or AI review.', '本次运行结果目录：': 'Run output directory:', '当前 Generator：H1 - Execution Quality Optimized。仅优化 Generator Prompt；其他 Pipeline 逻辑保持不变。': 'Current generator: H1 — Execution Quality Optimized. Only the generator prompt differs.', '✅ UAT Pipeline 执行完成': '✅ UAT pipeline completed.', '❌ Pipeline 执行过程中出现错误，请查看上方实时日志。': '❌ Pipeline failed. Check the live logs above.', 'Scenario 不能为空。': 'Scenario cannot be empty.', 'Demo 模式不会调用真实 AI，只模拟“单条替换 + 状态重置”。': 'Demo mode does not call AI. It simulates replacing one case and resetting its status.', '无法确定本次运行目录。': 'The run output directory could not be determined.', '⚠️ Graph 已正常完成；自动可修复项已处理完，当前仅保留 Requirement Gap / Manual Review 等人工确认事项。': '⚠️ Graph completed. Automatic fixes are finished; only requirement gaps and manual review items remain.', '当前 Generator：H2 - Evidence-Constrained Execution Optimized。在 H1 执行质量优化基础上加强 Requirement Evidence 约束；其他 Pipeline 逻辑保持不变。': 'Current generator: H2 — Evidence-Constrained Execution. Requirement evidence constraints were strengthened; other pipeline logic is unchanged.', '当前 Generator：H3 - Observable Evidence & Scenario Restraint。在 H2 Evidence Guard 基础上增加 source-supported observation step，并减少无依据的 inverse / partial scenario variation；其他 Pipeline 逻辑保持不变。': 'Current generator: H3 — Observable Evidence & Scenario Restraint. Adds source-grounded observations and reduces unsupported scenario variants; other pipeline logic is unchanged.', '未经 Reviewer Agent 修改的原始生成结果': 'Initial output, before reviewer changes', 'Reviewer Agent + Selective Repair 后的最终结果': 'Final output after AI review and selective repair', '请先在表格第一列勾选需要删除的案例。': 'Select cases to delete in the first column.', '请先在表格第一列勾选 1 条需要重新生成的 Test Case。': 'Select one case to regenerate in the first column.', '无法确定本次运行的 review 保存目录。': 'The review output directory could not be determined.', 'Test Steps 不能为空。': 'Test steps cannot be empty.', '请填写测试场景。': 'Enter a test scenario.', '⚠️ Graph 已正常完成，但 Reviewer 仍存在可自动 Rewrite / Delete 的问题。当前结果可查看与导出，但建议继续处理这些自动可修复项。': '⚠️ Graph completed, but some automatically repairable issues remain. Results can be viewed or exported; resolve the outstanding issues when possible.', '一次只能重新生成 1 条 Test Case，请只保留一个勾选。': 'Only one test case can be regenerated at a time.', 'Expected Result 不能为空。': 'Expected result cannot be empty.', '请填写测试步骤。': 'Enter the test steps.', '⚠️ Graph 执行已正常完成；Reviewer Agent 最终质量门未通过。请查看下方待处理 Issue。': '⚠️ Graph completed, but the AI review quality gate failed. See the unresolved issues below.', '请填写预期结果。': 'Enter the expected result.', '当前表格没有 Case ID 列，无法生成 MANUAL-TC 编号。': 'The table has no Case ID column; a manual case ID cannot be assigned.', '#### Test Type Distribution': '#### Test Type Distribution', '#### AI Call Summary': '#### AI Call Summary', '#### Reviewer Duplicate / Similar Findings': '#### Reviewer Duplicate / Similar Findings', 'Initial Excel：': 'Initial Excel:', 'Final Excel：': 'Final Excel:', '#### Initial UAT': '#### Initial UAT', '#### Final UAT': '#### Final UAT', '自动识别 Full Gap：': 'Automatically identified full gaps:', '已执行 Repair': 'Repairs Executed', '最终待处理 Issue': 'Outstanding Issues', '查看运行详情与完整阶段信息': 'Run Details and Full Stage Information', '查看最近一次任务详细日志': 'View Detailed Logs of Last Run', '上方列表用于快速浏览、选择案例和修改审核状态。': 'Use the table above to browse and select test cases or edit their review statuses.', '当前测试集 Coverage': 'Current Dataset Coverage'})
_UI_EN.update({'🌐 Language / 语言': '🌐 Language / 语言', 'Pipeline 执行失败': 'Pipeline execution failed', '启动失败': 'Startup failed', '未找到本次 Initial Excel 文件。': 'Initial Excel file not found for this run.', '未找到本次 Final Excel 文件。': 'Final Excel file not found for this run.', 'Generator Agent 未完成': 'Generator agent incomplete', 'Generator 未完成：自动 Timeout Recovery 后仍未在允许时间内返回。已完成的 Requirement Extraction 结果会保留，但本次没有完整 Initial UAT Test Cases，后续 Reviewer / Repair / Coverage 不会继续。': 'Generator did not complete; see timeout recovery status and saved extraction results.', 'Generator 已达到本次允许的 Timeout Recovery 上限，Pipeline 已停止；Requirement Extraction 已完成，但尚未生成完整 Initial UAT，因此不会进入后续 Python Quality / Reviewer / Repair。': 'Generator reached the timeout recovery limit. The pipeline stopped; completed extraction results are retained.'})

# Missing review-form labels and placeholders: display translation only.
# Do not translate persisted review statuses, generated cases or Excel data.
_UI_EN.update({
    "确认新增": "Confirm Add",
    "取消": "Cancel",
    "确认 AI 重新生成": "Confirm AI Regeneration",
    "下载已确认 UAT Excel": "Download Confirmed UAT Excel",
    "下载 Initial UAT Excel": "Download Initial UAT Excel",
    "下载 Final UAT Excel": "Download Final UAT Excel",
    "例如：访客填写完整预约信息后提交预约":
        "Example: A visitor submits a booking after completing all required details",
    "每行一个条件，例如：\n员工已登录\n系统中不存在同日有效预约":
        "One condition per line, e.g.:\nStaff member is logged in\nNo valid booking exists for the same day",
    '可填写 JSON 或键值文本，例如：\n{"访客姓名": "张三", "来访日期": "2026-09-20"}':
        'Enter JSON or key-value text, e.g.:\n{"Visitor Name": "Alex", "Visit Date": "2026-09-20"}',
    "每行一个步骤，例如：\n填写访客信息\n选择来访日期\n提交预约":
        "One step per line, e.g.:\nEnter visitor details\nSelect visit date\nSubmit booking",
    "填写业务上可验证的预期结果":
        "Enter a business-verifiable expected result",
    "例如：测试步骤过于笼统，请让步骤更可执行；不要添加需求中没有的业务规则。":
        "Example: The test steps are too vague. Make them executable without adding unsupported business rules.",
})

# Extra bilingual text for demo presentation. These dictionaries affect display only.
_UI_ZH.update({
    "Generator Prompt Version": "生成提示词版本",
    "Python Quality FAIL": "Python 质量检查未通过",
    "AI Call Summary": "AI 调用统计",
    "Repairs Executed": "已执行修复",
    "Outstanding Issues": "待处理问题",
    "Final Reviewer Issues": "最终审核问题",
    "Positive": "正向测试", "Negative": "负向测试", "Boundary": "边界测试",
    "High": "高", "Medium": "中", "Low": "低",
    "DEMO": "演示模式",
})
_UI_EN.update({
    "已执行 Repair": "Repairs Executed",
    "最终待处理 Issue": "Outstanding Issues",
    "UAT 人工审核工作台": "Manual UAT Review Workspace",
})

_UI_ZH.update({'#### AI Call Summary': '#### AI 调用统计', '#### Test Type Distribution': '#### 测试类型分布', '#### Reviewer Duplicate / Similar Findings': '#### 审核发现的重复与相似案例', '#### Initial UAT': '#### 初始测试案例', '#### Final UAT': '#### 最终测试案例', 'Initial Excel：': '初始案例 Excel：', 'Final Excel：': '最终案例 Excel：', 'Manual / Requirement-level / Other': '人工审核／需求级／其他', '### Recommendations': '### 改进建议', '### Weaknesses': '### 存在的问题', '### Strengths': '### 优点', '### Dimension Scores': '### 各维度得分', 'Evaluation Initial Batch Size': '初始评分批次大小', 'Requirement': '需求数量', 'Initial UAT': '初始测试案例', 'Final UAT': '最终测试案例', 'Final Coverage': '最终覆盖率', 'Python Quality': 'Python 质量检查', 'Reviewer': 'AI 语义审核', 'Requirement Extraction': '需求提取', 'Repair Batch LLM': '批次修复模型', 'Type': '测试类型', 'Priority': '优先级', 'Test Case ID': '测试案例编号', 'Requirement ID': '需求编号', 'Scenario': '测试场景', 'Test Steps': '测试步骤', 'Expected Result': '预期结果', 'Preconditions': '前置条件', 'Test Data': '测试数据', 'DEMO': '演示模式', '已执行 Repair': '已执行修复', '最终待处理 Issue': '最终待处理问题', '全部 Requirement': '全部需求', '当前测试集 Coverage': '当前测试集覆盖率', '已确认 Coverage': '已确认覆盖率', '#### 人工审核阶段实时 Coverage': '#### 人工审核阶段实时覆盖率', '#### 实时 Requirement ↔ Test Case Traceability': '#### 实时需求与测试案例追溯关系', 'Positive': '正向测试', 'Negative': '负向测试', 'Boundary': '边界测试', 'High': '高', 'Medium': '中', 'Low': '低', 'PASS': '通过', 'FAIL': '失败', 'of current cases': '占当前案例', 'Run ID': '运行编号', 'Case Source': '案例来源'})
_UI_EN.update({'已执行 Repair': 'Repairs Executed', '最终待处理 Issue': 'Outstanding Issues', '全部 Requirement': 'Total Requirements', '当前测试集 Coverage': 'Current Dataset Coverage', '#### 人工审核阶段实时 Coverage': '#### Live Coverage During Manual Review'})


# Display-only translations for the completed-stage summary.
_UI_EN.update({'✅ 已完成业务需求文档解析。': '✅ Business requirements document parsed.', '✅ Python 已完成 Requirement 初步识别与结构化。': '✅ Initial requirements extracted and structured with Python.', '✅ 已读取上传的 Enhanced Requirement 作为生成参考。': '✅ Uploaded enhanced requirements loaded as generation reference.', '✅ 本次跳过 Requirement AI 语义增强，直接使用 Base Requirement。': '✅ AI requirement enhancement skipped; base requirements used directly.', '✅ Requirement Extraction Agent 已完成 AI 语义增强。': '✅ Requirement Extraction Agent completed semantic enhancement.', '✅ Python 已完成本次 Requirement 的最终校验。': '✅ Python completed final requirement validation.', '✅ Generator Agent 已完成完整 UAT Test Case 生成。': '✅ Generator Agent completed UAT test case generation.', '✅ Python 已完成确定性质量检查。': '✅ Python completed deterministic quality checks.', '✅ Reviewer Agent 已独立完成语义审查。': '✅ Reviewer Agent completed independent semantic review.', '✅ 已执行 Batch Selective Repair：Rewrite 每批最多 5 条；Delete 由 Python 直接处理；没有对完整测试集进行 Batch Retry。': '✅ Batch Selective Repair completed: up to five rewrites per batch; deletions handled by Python; no full-dataset retry.', '✅ 已完成 Requirement Coverage 分析。': '✅ Requirement coverage analysis completed.', '✅ 已生成 Requirement ↔ Test Case Traceability。': '✅ Requirement-to-test-case traceability generated.', '✅ 已保存 UAT_Initial.xlsx。': '✅ UAT_Initial.xlsx saved.', '✅ 已保存 UAT_Final.xlsx。': '✅ UAT_Final.xlsx saved.'})

# Waiting-state label: visual localization only (timing logic unchanged).
_UI_EN["等待 Requirement 数量..."] = "Waiting for requirement count..."
_UI_EN["✅ Pipeline 已执行结束。"] = "✅ Pipeline execution finished (review quality shown below)."
_UI_EN["✅ UAT Pipeline 执行完成"] = "✅ UAT pipeline execution finished (review quality shown separately)."

# Dynamic message prefixes are translated before attaching filenames/paths.
_UI_EN.update({
    "文件已保存到：": "File saved to: ",
    "输入文件：": "Input file: ",
})


# Display-only, deterministic English translations for live progress.
# The original log data and its detection markers are unchanged.
_UI_PROGRESS_EN = {
    '正在启动 UAT Pipeline...': 'Starting UAT pipeline...',
    '正在启动 LangGraph UAT Pipeline...': 'Starting LangGraph UAT pipeline...',
    '文档解析完成': 'Document parsing completed',
    'Python Requirement 初步提取完成': 'Initial Python requirement extraction completed',
    '正在读取上传的 Enhanced Requirement...': 'Loading uploaded enhanced requirements...',
    'Enhanced Requirement 参考完成': 'Enhanced requirement reference loaded',
    '使用 Base Requirement 直接生成': 'Generating directly from base requirements',
    'Requirement Extraction Agent 正在进行语义增强...': 'Requirement Extraction Agent is enhancing requirements...',
    'Requirement Extraction Agent 已调用 CodeBuddy LLM': 'Requirement Extraction Agent has called CodeBuddy LLM',
    'AI Requirement 语义增强完成': 'AI requirement enhancement completed',
    'Requirement Extraction Agent 完成': 'Requirement Extraction Agent completed',
    'Python Requirement 校验完成': 'Python requirement validation completed',
    '已确定本次处理范围': 'Processing scope determined',
    'LangGraph Workflow 已构建': 'LangGraph workflow initialized',
    '准备开始完整 UAT 生成...': 'Preparing UAT generation...',
    'Generator Agent 正在生成完整 UAT Test Case 集合...': 'Generator Agent is generating the UAT test suite...',
    'AI 调用首次超时，正在执行自动恢复重试...': 'AI call timed out; performing automatic recovery...',
    'AI 长调用已达到拆分阈值，不再继续扩大 Timeout，正在处理更小批次...': 'AI call reached the batch-split threshold; processing smaller batches...',
    'Generator Agent 已完成首次生成': 'Generator Agent completed initial generation',
    '正在对 Selective Repair 后的测试集重新执行 Python Quality...': 'Rerunning Python quality checks after Selective Repair...',
    '正在执行 Python 确定性质量检查...': 'Running deterministic Python quality checks...',
    'Repair 后 Python Quality 检查完成': 'Post-repair Python quality checks completed',
    '首次 Python Quality 检查完成': 'Initial Python quality checks completed',
    'Reviewer Agent 正在进行 Repair 后语义复审...': 'Reviewer Agent is conducting post-repair semantic review...',
    'Reviewer Agent 正在独立审查 Generator 输出...': 'Reviewer Agent is independently reviewing generated cases...',
    'Reviewer Agent 已切换为 Delta Review': 'Reviewer Agent switched to Delta Review',
    'Reviewer Agent 使用 Full Review': 'Reviewer Agent is using Full Review',
    'Reviewer Agent 本轮语义审查完成': 'Reviewer Agent completed this semantic review round',
    'Reviewer Agent 正在记录语义问题...': 'Reviewer Agent is recording semantic issues...',
    'Reviewer Agent 发现实质问题，进入 Selective Repair...': 'Reviewer Agent found issues; starting Selective Repair...',
    '已确定需要 Rewrite 的 Test Case': 'Cases selected for rewrite',
    '已确定需要删除的重复 Test Case': 'Duplicate cases selected for deletion',
    '已识别需要人工确认的 Test Case': 'Cases requiring manual review identified',
    '已生成 Batch Selective Repair 计划': 'Batch Selective Repair plan prepared',
    'AI 正在执行一批 Selective Repair': 'AI is processing a Selective Repair batch',
    '发现 Requirement-Level 人工确认事项': 'Requirement-level items need manual confirmation',
    'Selective Repair 已完成': 'Selective Repair completed',
    'Selective Repair：Rewrite 统计': 'Selective Repair: rewrite count',
    'Selective Repair：Delete 统计': 'Selective Repair: delete count',
    'Selective Repair：Manual Review 统计': 'Selective Repair: manual-review count',
    'Selective Repair 已修改测试集，准备重新质量检查...': 'Selective Repair changed the suite; preparing to rerun quality checks...',
    '本轮只有 Manual Review 项，没有自动修改': 'This round contains manual-review items only; no automatic changes',
    'Selective Repair 执行失败': 'Selective Repair failed',
    'Reviewer Agent 审查通过，质量门 PASS': 'Reviewer Agent passed the quality gate',
    'Reviewer Agent 最终仍发现问题': 'Reviewer Agent still reports issues',
    'Reviewer Agent 调用出现错误': 'Reviewer Agent call encountered an error',
    '正在计算 Requirement Coverage...': 'Calculating requirement coverage...',
    '正在建立 Requirement ↔ Test Case Traceability...': 'Building requirement-to-test-case traceability...',
    '正在汇总 Python Quality 结果...': 'Summarizing Python quality results...',
    '正在汇总 Reviewer Agent 审查结果...': 'Summarizing Reviewer Agent results...',
    '正在整理 Review History 与 Repair 记录...': 'Organizing review history and repair records...',
    '正在生成 UAT Excel...': 'Generating UAT Excel output...',
    'Initial UAT Excel 已生成': 'Initial UAT Excel generated',
    'Final UAT Excel 已生成': 'Final UAT Excel generated',
    'UAT Pipeline 执行完成': 'UAT pipeline execution completed',
    '准备执行：Python Requirement 初步提取 → Requirement Extraction Agent → Python Requirement 校验 → Generator Agent → Python Quality → Reviewer Agent → Selective Repair。': 'Next: Python requirement extraction → AI enhancement → Python validation → UAT generation → quality checks → semantic review → selective repair.',
    '仅把语义增强字段作为生成参考；Base Requirement 保持业务事实权威。': 'Enhanced fields are supporting context only; base requirements remain authoritative business evidence.',
    '本次未执行 AI Requirement Enhancement。': 'AI requirement enhancement was not performed in this run.',
    '正在识别 User Roles、Preconditions、Business Process、Business Rules、Inputs/Outputs、Normal/Exception Scenarios 与 Acceptance Criteria。': 'Identifying roles, preconditions, business processes, business rules, inputs, outputs, normal and exception scenarios, and acceptance criteria.',
    '正在等待结构化 Requirement 语义结果。': 'Waiting for structured requirement extraction results.',
    'Requirement 数量和 ID 已通过一致性保护检查。': 'Requirement count and IDs passed consistency checks.',
    'Requirement Extraction Agent 已在 LangGraph 前完成语义增强；Generator Agent 与 Reviewer Agent 已接入 LangGraph 工作流。': 'Requirement Extraction Agent completed semantic enhancement before LangGraph. Generator Agent and Reviewer Agent are connected to the LangGraph workflow.',
    '当前版本优先使用 Delta Review：完整复审本轮修改案例，并用未修改案例精简索引检查 Coverage、Traceability 与重复关系。': 'Delta Review checks modified cases in full, and unchanged cases through a compact index for coverage, traceability and duplicate checks.',
    '正在从完整测试集角度检查：Coverage、Traceability、重复案例、需求偏离、Unsupported Assumption、Cross Requirement 和业务幻觉。': 'Checking full-suite coverage, traceability, duplicates, requirement drift, unsupported assumptions, cross-requirement issues and invented business rules.',
    '只对本轮修改 Case 发送完整内容；未修改 Case 仅发送精简索引用于 Coverage / Traceability / Duplicate 对照。': 'Full details are sent for modified cases only; unchanged cases use a compact index for coverage, traceability and duplicate checks.',
    '首次审查仍检查完整 Test Case 集。': 'The initial review checks the complete UAT suite.',
    '系统不会重新生成全部测试集。Rewrite 每 5 条组成一个 Batch 调用一次大模型；Delete 由 Python 直接执行；Manual Review / Requirement Gap 只记录。': 'The full suite will not be regenerated. Up to five rewrites share one model call; Python handles deletions and manual-review/gap items are recorded.',
    '正在读取 Reviewer Agent 给出的 recommended_action。': 'Reading actions recommended by Reviewer Agent.',
    '只修正这一条问题案例；其他已通过 Test Case 保持不变。': 'Only this case is repaired; other previously accepted cases remain unchanged.',
    'Reviewer Agent 判定该案例没有新增有效测试价值。': 'Reviewer Agent determined this case adds no distinct testing value.',
    '自动修改已完成；如果发生 rewrite/delete，接下来会重新执行 Python Quality 和 Reviewer Agent Delta Review。': 'Automated changes finished; when applicable, Python quality checks and Reviewer Agent Delta Review will run again.',
    '不会重复调用 Reviewer；流程直接进入 Coverage、Traceability 和结果汇总。': 'Reviewer will not be called again; proceeding to coverage, traceability and final summary.',
    '原测试集已保留，流程将进入结果汇总。': 'The original suite was retained; proceeding to final results.',
    '准备进入 Coverage、Traceability 与结果导出。': 'Preparing coverage, traceability and results export.',
    '不会继续自动 Repair，正在保留已有结果。': 'Automatic repair will stop; existing results are being preserved.',
    '已保存 Generator Agent 首次生成的原始测试集。': 'The original Generator Agent test suite was saved.',
    '已保存 Reviewer Agent + Selective Repair 后的最终测试集。': 'The final suite after Reviewer Agent and Selective Repair was saved.',
    'Requirement Extraction Agent、Generator Agent、Python Quality、Reviewer Agent、Batch Selective Repair / Delta Review、Coverage、Traceability 与 Excel 流程已结束。': 'Requirement extraction, generation, Python quality, semantic review, repair and delta review, coverage, traceability and Excel processing have finished.',
    '下一步自动调用 AI Requirement Enhancement。': 'AI Requirement Enhancement will run next.',
}


_UI_EN.update({
    "已执行 Batch Selective Repair｜": "Batch Selective Repair completed | ",
    "最终 Reviewer 仍待处理｜": "Final reviewer actions pending | ",
    "最近保存版本：": "Last saved version: ",
    "Confirmed 文件：": "Confirmed file: ",
})

# Centralized optional Argos setup, shared with other Streamlit pages.
from src.utils.offline_translator import ensure_language_pack, ui_display_only


def _ui_display_only(value):
    translated = ui_display_only(value, st.session_state.get("ui_language", "中文"))
    # Offline translator may leave its temporary proper-name placeholders in
    # display text. Show the original instead of leaking broken markers.
    if isinstance(translated, str) and re.search(r"Z(?:X)*QMARKER\d+Z(?:X)*Q", translated):
        return value
    return translated


def _uat_field_label(value):
    """Fixed-vocabulary labels only; requirement prose is NEVER machine-translated.

    The offline model produced degenerate loops on long banking sentences
    ("转账转帐转帐转帐…"), so only these closed enums are shown in Chinese.
    Enum labels follow the current UI language: Chinese maps Positive/High/etc.
    to their fixed Chinese equivalents; English keeps the original values.
    """
    text = str(value or '').strip()
    if st.session_state.get("ui_language", "中文") == "English":
        return value
    return _UAT_VALUE_LABELS.get(text, value)


_UAT_VALUE_LABELS = {
    'Positive': '正向',
    'Negative': '反向',
    'Boundary': '边界',
    'High': '高',
    'Medium': '中',
    'Low': '低',
}



_UI_DYNAMIC_PATTERNS_EN = (
    (r'^Full Gap 按 Coverage N/A 排除：(.+?)；Executable Coverage=([\d.]+)%；Executable Confirmed Coverage=([\d.]+)%\.$',
     lambda m: f'Full gaps excluded: {m[1]}; executable coverage: {m[2]}%; confirmed executable coverage: {m[3]}%.'),
    (r'^发现 (\d+) 条 Test Case 的 Test Type 不是 Positive / Negative / Boundary，请检查人工编辑数据。$',
     lambda m: f'{m[1]} test cases have an invalid test type. Please check manually edited data.'),
    (r'^最近一次已重新生成：(.+?)。请重新人工审核该案例。$',
     lambda m: f'Regenerated most recently: {m[1]}. Please review this case again.'),
    (r'^案例 (.+?) 原状态为“已确认”，但内容已发生修改；系统已自动重置为“待审核”，请重新确认。$',
     lambda m: f'Case {m[1]} changed after confirmation. Its review status was reset to Pending Review.'),
    (r'^当前共有 (\d+) 条案例已确认，正式导出只包含这些已确认案例。$',
     lambda m: f'{m[1]} confirmed cases. The official export includes only confirmed cases.'),
    (r'^继续已有 Run：(.+?)；成功 Batch 将读取 checkpoint 并跳过。$',
     lambda m: f'Resuming run {m[1]}; previously successful batches will be skipped using checkpoints.'),
    (r'^最终 Reviewer Agent 仍保留 (\d+) 个语义 Issue；当前没有可直接映射的 Test Case / Requirement 动作 ID，请在详细日志或人工审核工作台中继续处理。$',
     lambda m: f'Reviewer Agent still has {m[1]} semantic issues without directly mapped case or requirement action IDs. Check the detailed logs or manual-review workspace.'),
    (r'^启动 UAT Pipeline 失败：(.*)$', lambda m: f'Failed to start UAT pipeline: {m[1]}'),
    (r'^Confirmed Excel 已保存：(.*)$', lambda m: f'Confirmed Excel saved: {m[1]}'),
    (r'^审核版本已保存：(.*)$', lambda m: f'Review version saved: {m[1]}'),
    (r'^AI 单条重新生成失败：(.*)$', lambda m: f'AI regeneration failed: {m[1]}'),
)

def _ui_dynamic_text(value):
    if not isinstance(value, str) or st.session_state.get("ui_language", "中文") != "English":
        return value
    for pattern, format_match in _UI_DYNAMIC_PATTERNS_EN:
        matched = re.fullmatch(pattern, value)
        if matched:
            return format_match(matched)
    return value



def _ui_timing_basis(value, mode=""):
    """Localize estimated-duration explanations for display only."""
    value = str(value or "")
    if st.session_state.get("ui_language", "中文") != "English":
        return value
    if not re.search(r'[\u3400-\u9fff]', value):
        return value
    # Avoid running offline machine translation during the 0.5s timing refresh.
    # Preserve available technical statistics in a deterministic English summary.
    labels = {
        "stage_history": "stage timing history",
        "complexity_stage_history": "stage timing history adjusted for workload",
        "profile_total_history": "completed runs with the same timing profile",
        "complexity_adjusted_fallback": "historical runs adjusted for requirement complexity and batching",
        "legacy_total_history": "historical completed runs",
    }
    details = []
    profile = re.search(r'Timing Profile=([^；;]+)', value)
    if profile:
        details.append('Timing profile: ' + profile.group(1))
    for key in ('Extraction', 'Generator', 'Reviewer', 'Initial Batches',
                'Batch Attempts', 'Recursive Splits', 'Generator Timeout Recovery',
                'Complexity Units'):
        match = re.search(re.escape(key) + r'\s*=\s*([\d.]+)', value)
        if match:
            details.append(key + ': ' + match.group(1))
    description = 'Estimated from ' + labels.get(str(mode), 'historical run timing and adaptive pipeline workload')
    return description + ('. ' + '; '.join(details) if details else '.')


_UI_EN.update({
    '❌ 查看本次失败原因（哪个环节出错 · 只读）':
        '❌ View failure cause for this Run (read-only)',
    '本次 Run 没有记录到具体错误信息；日志文件不存在或尚未生成。':
        'This Run has no recorded detailed error; the log file is missing or not generated.',
    '当前 Run ID': 'Current Run ID',
    '后台任务 ID': 'Background Job ID',
    '失败环节': 'Failing Stage',
    'Unknown（无法从日志确定）': 'Unknown (not determinable from logs)',
    'Pipeline 最终状态': 'Final Pipeline Status',
    '失败类型': 'Failure Type',
    '受影响需求': 'Affected Requirements',
    '本次模型': 'Configured Model',
    '后端': 'Backend',
    '网关': 'Endpoint',
    '以下为本次 Run 实际记录的原始错误，未经改写。':
        'Raw errors recorded by this Run (unmodified).',
    '失败批次文件：': 'Failed batch files: ',
    '日志文件不存在或尚未生成。':
        'Log file does not exist or has not been generated.',
    '以下日志严格来自本次 Run / 本次后台任务，默认显示最近 200 行。':
        'These logs belong to this Run / job; the latest 200 lines are shown.',
    '日志文件': 'Log File',
    '下载完整日志': 'Download Full Log',
    '检测方式：Python 规则 + 一次模型语义复核（只提问，不代填答案）。':
        'Detection: Python rules + one semantic model check (questions only; answers are not filled in).',
    '模型语义复核不可用，已降级为本地规则：':
        'Model semantic check unavailable; falling back to local rules: ',
    '原文：': 'Source: ',
    '已由 Requirement/AC 回答：': 'Answered by Requirement/AC: ',
    '仍需补充：': 'Still required: ',
    '补充说明（按原文保存）': 'Supplementary answer (stored verbatim)',
    '直接写业务答复；会随需求一起交给模型，意思不会被改动':
        'Write the business answer; it is passed to the model unchanged.',
    '✅ 已通过业务相关性校验。': '✅ Business relevance check passed.',
    '⚠️ 回答不充分：': '⚠️ Answer insufficient: ',
    '⛔ 回答与当前问题无关，不会进入正式需求：':
        '⛔ Answer is unrelated and will not enter the formal requirement: ',
    '⏳ 该回答暂未通过校验：': '⏳ Answer not yet validated: ',
    '💡 可选风险建议（不阻断生成，仅供参考）':
        '💡 Optional risk suggestions (non-blocking, reference only)',
    '这些不是缺失的业务事实：现有 Requirement/AC 已能生成客观测试，'
    '以下只是银行风险或实现细节建议，不会被自动写入正式需求。':
        'These are not missing business facts; current Requirement/AC support objective tests. '
        'They are banking-risk or implementation suggestions and are not added automatically.',
    'AC 已回答：': 'Answered by AC: ',
    '题干提到但原文未规定：': 'Mentioned but not specified in the source: ',
    '为何不阻断：': 'Why non-blocking: ',
    '✅ 确认补充并开始生成': '✅ Confirm answers and start generation',
    '暂不补充，先按原文生成': 'Skip answers and generate from source',
    '### 02 · 生成结果、AC 核验与人工审核':
        '### 02 · Results, AC Checks & Review',
    '### 03 · 历史 Run、AI 助手与文件管理':
        '### 03 · History, Assistant & Runs',
    '### 01 · 需求上传、模型与银行配置':
        '### 01 · Upload, Model & Banking Setup',
    '#### 📚 历史生成案例、AI 问答与操作记录（可继续交流）':
        '#### 📚 Historical cases, AI chat & operation history',
    '▾ 收起历史记录': '▾ Collapse history',
    '▾ 📚 历史 Run｜原始案例、AI 聊天与操作记录':
        '▾ 📚 History | Original cases, AI chat & operations',
    '▸ 📚 历史 Run｜原始案例、AI 聊天与操作记录':
        '▸ 📚 History | Original cases, AI chat & operations',
    '只收起本区块；不刷新页面、不删除任何 Run、案例或 AI 对话。':
        'Collapse this panel only; it does not refresh the page or delete any Run/case/chat.',
    '单击展开或收起历史记录；不删除任何 Run、案例或 AI 对话。':
        'Expand or collapse history; no Run, case, or chat is deleted.',
    '单击展开历史记录；不删除任何 Run、案例或 AI 对话。':
        'Expand history; no Run, case, or chat is deleted.',
    '历史生成结果（从原始 Excel 恢复）':
        'Historical results (restored from original Excel)',
    '当前 Run 的人工审核案例列表为空；已保留删除结果，刷新页面也不会自动把删除的 Case 加回来。':
        'The manual-review case list for this Run is empty; deletions are preserved across refreshes.',
    '🧪 网页操作演示（不调用 AI） / UI demo only':
        '🧪 UI demo (no AI calls)',
    'UAT AI 案例助手': 'UAT AI Case Assistant',
    '助手暂时不可用；页面其余功能不受影响。':
        'The assistant is temporarily unavailable; the rest of the page is unaffected.',
    '🏦 银行专项增强 BANK_V1（点击配置） / Banking extension':
        '🏦 Banking extension: BANK_V1 (click to configure)',
    '📖 提示词版本与实验说明 / Prompt details':
        '📖 Prompt versions and experiment details',
    '⚙️ 维护与安全操作（低频） / Maintenance':
        '⚙️ Maintenance and safety actions (low frequency)',
    '本次运行结果目录：': 'Run output directory: ',
    '历史 Run：': 'Historical Run: ',
    '原始生成案例数：': 'Original generated case count: ',
    '原始 Final Excel：': 'Original Final Excel: ',
    '状态：': 'Status: ',
    '　需求：': ' Requirements: ',
    '**历史问答（最近 100 条）**': '**Historical chat (latest 100)**',
    '**操作记录（最近 100 条）**': '**Operation records (latest 100)**',
    '**原始 AC：**': '**Source AC:**',
    '**判断依据：**': '**Decision basis:**',
    '无直接关联 AC': 'No directly linked AC',
    '任务完成摘要': 'Run Completion Summary',
    '⏳ 新 UAT 正在生成，AI Chat 暂不可操作。历史 Run 与聊天记录均已保留；生成完成后可使用本次 Run 的 AI Chat。':
        '⏳ A new UAT Run is generating; AI Chat is temporarily unavailable. History and chats are preserved and this Run’s chat will be available when generation completes.',
    '当前没有完成的 UAT 测试集。请先成功生成案例，或在页面最下方的历史记录中打开保留的 Run，之后即可使用该 Run 的聊天和案例修改功能。':
        'No completed UAT test set is currently available. Please generate test cases successfully or open a saved Run from the history section below to use its chat and test case editing features.',
    '当前 Run 缺少可验证的 Final Excel，AI Chat 暂不可用。请检查生成结果或从历史记录打开有效 Run。':
        'This Run has no verifiable Final Excel, so AI Chat is unavailable. Check the generation result or open a valid Run from history.',
    '⚠️ Graph 已正常完成；存在 NEEDS_EVIDENCE 或待业务确认项。结果可作为候选导出，但不是正式 OFFICIAL_PASS。':
        '⚠️ Graph completed; some cases have NEEDS_EVIDENCE or pending business confirmation. Results may be exported as provisional, but are not an official PASS.',
})


# CJK_I18N_SUPPLEMENT_V1
_UI_EN.update({
    '阶段进度和预计时间来自已输出的日志及本地时间历史；生成期间可直接查看下方历史记录。':
        'Stage progress and estimated time come from the emitted logs and local timing history; you can view the history below while generation runs.',
    '### ❌ 这次 Run 未生成 Final（失败记录 · 只读）':
        '### ❌ This Run did not generate a Final (failure record · read-only)',
    '📈 详细统计、需求覆盖与追溯（点击展开） / Detailed coverage':
        '📈 Detailed statistics, requirement coverage and traceability (click to expand)',
    '❔ 查看案例审核操作说明 / How to review':
        '❔ How to review cases',
    '后端 Final Gate / AC Coverage / Enhancement Guard':
        'Backend Final Gate / AC Coverage / Enhancement Guard',
    '以下内容来自这次 Run 已保存的原始文件；缺失的运行指标不会推测。':
        'The following comes from the original files saved by this Run; missing metrics are not inferred.',
    '##### 已保存的运行阶段证据':
        '##### Saved Run stage evidence',
    '已恢复这次 Run 的 Test Case 和人工审核工作台。':
        "Restored this Run's test cases and manual-review workspace.",
    '旧版 Run 未保存完整运行摘要；模型调用、阶段统计及历史 Coverage 无法可靠重建，因此不显示虚构指标。':
        'This legacy Run has no complete summary saved; model calls, stage statistics and historical coverage cannot be reliably rebuilt, so no invented metrics are shown.',
    '本次完成摘要依据该 Run 文件夹保存的原始流水日志重建；未保存的信息不补造。':
        'This completion summary is rebuilt from the original pipeline log saved in the Run folder; missing information is not fabricated.',
    '⚠️ 已有生成结果，要重新生成吗？重新生成不会删除已有的 Run 文件、历史记录或已保存的审核内容。':
        '⚠️ Generation results already exist. Regenerate? Regenerating does not delete existing Run files, history or saved reviews.',
    '✅ 是，重新生成':
        '✅ Yes, regenerate',
    '取消，保留当前结果':
        'Cancel, keep current results',
    '复用同一个 run_id。Generator / Reviewer 的成功 checkpoint 可按原机制复用；语义增强仍会执行。':
        'Reuses the same run_id. Successful Generator / Reviewer checkpoints are reused as before; semantic enhancement still runs.',
    '正在准备恢复失败 Run；上一轮页面结果已隐藏。':
        'Preparing to resume the failed Run; the previous results are hidden.',
    '需求检查已中断（后台任务丢失或超时），已恢复可操作状态；可以重新点击“开始分析并生成 UAT”。':
        'Requirement check was interrupted (background job lost or timed out); controls are restored. You can click "Analyze and Generate UAT" again.',
    '已终止需求检查，本次不会自动开始生成。':
        'Requirement check was stopped; generation will not start automatically.',
    '后台任务已结束，但无法读取日志；原有 Run 文件夹仍保留。':
        'The background job ended but its log is unreadable; the existing Run folder is preserved.',
    '❌ 后台 UAT 生成失败，已保留日志及 Run 输出文件。':
        '❌ Background UAT generation failed; logs and Run output files are preserved.',
    '📜 完整生成日志（模型、Prompt、各阶段及修复原因）':
        '📜 Full generation log (model, prompt, stages and repair reasons)',
    '🔒 本次 Run 的 AI 助手使用生成时锁定的模型/Prompt；不会跟随后来更改的选择器串用历史。':
        '🔒 The AI assistant for this Run uses the model/prompt locked at generation time; it never follows later selector changes.',
    '选中历史 Run 后，下方立即展示其原始生成摘要和案例；只有点击“切换到完整可编辑工作台”才会改变当前工作台。重复 ID 只显示冲突信息。':
        'After selecting a historical Run, its original summary and cases appear below immediately; only clicking "Switch to the full editable workbench" changes the current workbench. Duplicate IDs show conflict information only.',
    '所选历史 Run 的保留文件夹已变化，已拒绝读取其他 Run。':
        'The reserved folder of the selected historical Run changed; reading another Run was refused.',
    '历史 Run 的路径校验未通过或已被移走，已停止展示原始案例。':
        'The historical Run failed path verification or was moved; showing original cases stopped.',
    '### 本次原始成功生成的 Test Case（完整字段预览）':
        '### Originally generated test cases (full field preview)',
    '暂无明细。':
        'No details available.',
    '该 Run 没有可核验的原始 Test Case。':
        'This Run has no verifiable original test cases.',
    '使用上方表格浏览、选择测试案例并修改审核状态。选中一条案例后，可在下方编辑测试场景、前置条件、测试数据、测试步骤和预期结果。审核区域采用局部刷新。':
        'Use the table above to browse, select and review test cases. Select one case to edit its scenario, preconditions, test data, test steps and expected result below. The review area refreshes in place.',
    '这次历史生成未保存可验证的原模型和 Prompt：人工编辑、新增、删除、审核及下载正常开放；AI 单条重新生成已禁用。':
        'This historical Run did not save a verifiable original model and prompt: manual edit, add, delete, review and download remain available; single-case AI regeneration is disabled.',
    'PASS 只代表本地 Pipeline 后端门禁通过，不代表真实银行 UAT 已完成。':
        'PASS only means the local pipeline backend gate passed; it does not mean a real bank UAT is complete.',
    '该 Run 没有后端 Final Gate 状态文件；不显示新规则 PASS。':
        'This Run has no backend Final Gate status file; a new-rule PASS is not shown.',
    'Candidate Coverage 不等于 Reviewer/Validator 质量通过。':
        'Candidate Coverage does not mean Reviewer/Validator quality passed.',
    '这次 Run 没有找到可验证的原始日志。已保留运行文件和案例；不会把别次 Run 的日志当作本次记录。':
        'No verifiable original log was found for this Run. Run files and cases are preserved; logs from other Runs are never shown as this Run.',
    '⬇️ 下载生成日志 TXT':
        '⬇️ Download generation log TXT',
    '正在准备新的独立 Run；上一轮结果已从当前工作台隐藏。':
        'Preparing a new independent Run; the previous results are hidden from the current workbench.',
    '等待 Requirement 数量...':
        'Waiting for requirement count...',
    '✅ 已自动恢复关闭网页期间完成的 UAT 生成结果。':
        '✅ Automatically restored the UAT results completed while the page was closed.',
    '后台生成结束，但该 Run 的结果尚不满足完整恢复条件；请检查输出文件与运行配置。':
        'Background generation finished, but this Run does not yet meet full-restore conditions; check the output files and run configuration.',
    '❌ 上次后台生成进程已异常退出，任务已中断；Run 输出文件与日志均已保留。':
        '❌ The previous background generation process exited unexpectedly and the task was interrupted. Run outputs and logs are preserved.',
    '日志中未找到可核验的 Run ID，本次无法自动建立 Resume 记录；原有 Run 文件与日志均未被修改。':
        'No verifiable Run ID was found in the log, so a Resume record could not be created automatically. Existing Run files and logs were not modified.',
    '原需求文件已不在上传目录；续跑前请在 01 区重新上传同名文件。':
        'The original requirement file is no longer in the upload folder; re-upload the same file in section 01 before resuming.',
    '该 Run 已产出 Final Excel，不能作为续跑目标；请从历史记录查看。':
        'This Run already produced a Final Excel and cannot be resumed; open it from History instead.',
    '生成进程返回成功，但无法在 production runs 目录中核验本次 Run ID，因此未自动登记结果；Run 文件与日志均已保留。':
        'The generation process returned success, but this Run ID could not be verified under the production runs directory, so no result was registered. Run files and logs are preserved.',
    '该 Run 目录中没有可展示的中间产物。':
        'This Run folder has no intermediate artifacts to display.',
    '##### 生成批次':
        '##### Generation batches',
    '⬇️ 这次历史 Run 的原始 Excel 下载':
        '⬇️ Original Excel download for this historical Run',
    '这只是重复 ID 检查项，不能作为独立 Run 打开或修改；为避免显示其他 Run 的数据，下方历史详情已隐藏。请选择保留的历史 Run 查看完整内容。':
        'This is only a duplicate-ID check and cannot be opened or edited as a separate Run; the history details below are hidden to avoid showing another Run. Select the reserved historical Run to view its full content.',
    '🚪 退出历史查看 / 返回之前的工作台':
        '🚪 Exit history view / return to the previous workbench',
    '✏️ 文件夹重命名及管理 / Folder management':
        '✏️ Folder rename & management',
    '重命名历史文件夹（保存后 Windows 文件夹会同步改名，原始 Run ID 不变）':
        'Rename the historical folder (saving renames the Windows folder; the original Run ID stays unchanged)',
    '💾 保存 Windows 文件夹名称':
        '💾 Save Windows folder name',
    '选择后直接在下方展开该 Run 的原始生成详情；上方正在生成或已结束的结果不受影响。':
        "After selecting, this Run's original generation details expand below; results above are unaffected.",
    '✏️ 修改历史｜切换到此 Run 的完整可编辑工作台':
        "✏️ Edit history | switch to this Run's full editable workbench",
    '旧版历史 Run：仅能恢复本目录内可验证的 Test Case 和人工审核内容；不能借用其他 Run 的 AI 记忆。':
        'Legacy historical Run: only verifiable test cases and manual reviews in this folder are restored; AI memory from other Runs is never reused.',
    '这次历史 Run 的原始 Final Excel 已不存在。':
        'The original Final Excel of this historical Run no longer exists.',
    '原始 Final Excel 中没有可展示的 Test Case。':
        'The original Final Excel has no test cases to display.',
    '审核备注（可选）':
        'Review note (optional)',
    '记录独立于原始评分和原始 UAT；确认 AC 不会把 Validator NEEDS_EVIDENCE 自动改为 PASS。':
        'Records are separate from the original scoring and UAT; confirming an AC never turns a Validator NEEDS_EVIDENCE into PASS.',
    '⚠️ 历史分类未计算：旧 Schema 没有 classification 字段；下面只显示原始记录状态，不把新模型的只读推断冒充历史结论。':
        '⚠️ Historical classification not computed: the old schema has no classification field; only the raw record status is shown, and new-model inferences are never presented as historical conclusions.',
    '⚠️ 历史记录：本 Run 的澄清回答产生于业务相关性校验之前，未经过新校验；不能视为已验证的业务事实。':
        "⚠️ Historical record: this Run's clarification answers predate business-relevance validation and were not re-validated; they are not verified business facts.",
    '本次没有记录到问题。':
        'No questions were recorded for this Run.',
    '业务回答（按原文保存）':
        'Business answer (stored verbatim)',
    '**业务需求与验收条件**':
        '**Business requirements and acceptance criteria**',
    '**阻断原因**':
        '**Blocking reasons**',
    'Requirement / AC Gap 明细':
        'Requirement / AC Gap details',
    '📜 本次历史 Run 的 AI 问答和操作记录（只读）':
        '📜 AI Q&A and operation records of this historical Run (read-only)',
    '暂未找到已成功生成并保留 Final Excel 的历史 Run。':
        'No historical Run with a retained Final Excel was found yet.',
    '保留历史 Run 的所有修改、聊天与文件，只隐藏历史页面并恢复进入前的工作台。':
        'Keeps all edits, chats and files of the historical Run; only hides the history page and restores the previous workbench.',
    '这次 Run 的独立聊天记录保留在其自己的 uat_chat/chat_history.db 中。':
        "This Run's independent chat records stay in its own uat_chat/chat_history.db.",
    '某条候选 AC 缺少可靠的原文位置或内容，未纳入审核。':
        'A candidate AC lacks a reliable source position or content and was excluded from review.',
    '说明为什么确认或否决这条 AC 关联':
        'Explain why this AC link is confirmed or rejected',
    '尚无人工确认或否决记录。':
        'No human confirm/reject records yet.',
    '选择风险场景查看简要结论':
        'Select a risk scenario to view a brief conclusion',
    '此 Run 的 Planner 没有记录风险候选场景。':
        "This Run's Planner recorded no risk candidate scenarios.",
    '这些回答来自本 Run 已提交的澄清文件；当前问题列表里没有同身份的问题，因此只作为补充记录展示，不强行归并。':
        "These answers come from this Run's submitted clarification file; the current question list has no matching identity, so they are shown as supplementary records and are not force-merged.",
    '直接写业务答复；保存后按原文进入增强上下文':
        'Write the business answer; it enters the enhancement context verbatim after saving',
    '当前 Run 没有可验证的审核目录，保存已停止。':
        'The current Run has no verifiable review directory; saving stopped.',
    '生成器没有给出验收条件归属。':
        'The generator did not provide acceptance-criteria attribution.',
    '**理由**':
        '**Reason**',
    '##### 原始生成指标（generation_metrics.json）':
        '##### Original generation metrics (generation_metrics.json)',
    '生成指标文件存在，但无法解析；原文件没有被修改。':
        'The generation metrics file exists but cannot be parsed; the original file was not modified.',
    '后端 Final Gate PASS 只代表本地 Pipeline 门禁通过，不代表真实银行系统 UAT 已完成。':
        'Backend Final Gate PASS only means the local pipeline gate passed; it does not mean a real bank system UAT is complete.',
    '⬇️ 下载这次 Run 的历史问答与操作记录 JSON':
        "⬇️ Download this Run's Q&A and operation history JSON",
    '后台生成正在运行，为避免文件占用或写入失败，暂不允许重命名。':
        'Background generation is running; renaming is disabled to avoid file locks or write failures.',
    '查看所有场景、原文及详细证据':
        'View all scenarios, source text and detailed evidence',
    '对应：':
        'Maps to: ',
    '##### 本次生成配置（原始记录）':
        '##### Generation configuration of this Run (original record)',
    '（无法解析，原文件未修改）':
        '(cannot be parsed; original file not modified)',
    '这次 Run 还没有历史问答。':
        'This Run has no Q&A history yet.',
    '这次 Run 还没有人工审核通过的案例。':
        'This Run has no manually approved cases yet.',
    '。请查看该 Run 的最终状态和审计信息。':
        ". Please check this Run's final status and audit information.",
    'Final Excel 不作为正常交付提供：':
        'Final Excel is not offered as a normal deliverable: ',
    '⚠️ Pipeline 已执行，但最终 AC Coverage、输出或所需审计不完整；不能视为完整 PASS。':
        '⚠️ The pipeline ran, but final AC coverage, outputs or required audits are incomplete; this is not a full PASS.',
    '⚠️ Pipeline 已执行，但仍需人工或审核确认；当前状态不是 PASS。':
        '⚠️ The pipeline ran but still needs manual or review confirmation; the current status is not PASS.',
    '**业务回答：** 已跳过（按原文生成）':
        '**Business answer:** skipped (generated from source)',
    '**业务回答：** 没回答 · 待确认':
        '**Business answer:** not answered · pending confirmation',
    '❌ Pipeline 存在技术失败；当前状态不是 PASS。':
        '❌ The pipeline had a technical failure; the current status is not PASS.',
    '⚠️ 旧版 Run 没有后端 Final Gate 状态文件；旧日志/Excel 存在不等于经新规则验证的 PASS。':
        '⚠️ This legacy Run has no backend Final Gate status file; old logs/Excel do not equal a new-rule PASS.',
})



# CJK_I18N_PROGRESS_V2: preflight-worker stage strings shown in the live bar.
_UI_EN.update({
    "准备检查需求…": "Preparing to check requirements…",
    "正在启动需求检查…": "Starting requirement check…",
    "读取文档并解析需求": "Reading and parsing the document",
    "本地规则：检查每条需求能否写出确定的预期结果":
        "Local rules: checking whether each requirement has a deterministic expected result",
    "模型语义复核：判断还有哪些隐性缺口（只提问）":
        "Model semantic review: identifying implicit gaps (questions only)",
    "合并两层结果并整理澄清问题":
        "Merging both layers and preparing clarification questions",
    "完成": "Completed",
    "失败": "Failed",
})
_UI_ZH.update({
    "Document Parsing": "文档解析",
    "Excel Output": "Excel 输出",
    "Background job starting": "后台任务正在启动",
})


try:
    from src.ui import i18n as _ui_i18n
    from src.ui import state as _ui_state
    _ui_i18n.install(zh=_UI_ZH, en=_UI_EN)
except Exception:  # pragma: no cover - the UI must never fail to import
    _ui_i18n = None
    _ui_state = None


def ui_t(value):
    """Single i18n entry: deterministic catalog first, dynamic fallback last."""
    if not isinstance(value, str):
        return value
    language = st.session_state.get("ui_language", "中文")
    if _ui_i18n is not None:
        hit = _ui_i18n.lookup(value, language)
        if hit is not None:
            return hit
    # Legacy fallback for dynamic strings only (never system labels). A missing
    # English system key is recorded by src/ui/i18n.lookup for the contract test.
    if language == "中文":
        return _UI_ZH.get(value, value)
    dynamic = _ui_dynamic_text(value)
    return dynamic if dynamic != value else _ui_display_only(value)

# Display-only English text for Final Gate blocking reasons. Keyed by the
# stable code so historical runs render correctly without editing any file.
_UAT_GATE_REASON_EN = {
    "VALIDATOR_NEEDS_EVIDENCE": (
        "The Validator identified cases requiring additional evidence. "
        "Results may only be delivered as provisional candidates."),
    "VALIDATOR_NOT_PASS": (
        "The Validator reported cases that did not pass. Results cannot be "
        "delivered as a formal pass."),
    "FINAL_COVERAGE_INCOMPLETE": (
        "Formal acceptance-criteria coverage is incomplete."),
    "REVIEWER_NOT_PASS": (
        "The AI semantic review did not pass."),
    "MANDATORY_GAP_UNRESOLVED": (
        "A mandatory clarification is still unresolved."),
    "ENHANCEMENT_GUARD_BLOCKED": (
        "The enhancement integrity guard blocked this run."),
}

# Display-only English names for the quality-summary rows.
_QUALITY_ROW_EN = {
    "Python 质量检查": "Python quality checks",
    "Graph 执行 / 内部质量": "Graph execution / internal quality",
    "Reviewer 语义审查（AI）": "Reviewer semantic review (AI)",
    "原始来源引用审计（Validator counts）": (
        "Source-citation audit (Validator counts)"),
    "AC 逐条证据核验（存储快照）": (
        "Per-AC evidence check (stored snapshot)"),
    "独立 AC 语义及证据审计（counts_v2）": (
        "Independent AC semantic & evidence audit (counts_v2)"),
    "Generator 原生 AC 声明": "Generator-native AC claims",
    "AC 候选覆盖率（ac_ref 触达口径）": (
        "AC candidate coverage (ac_ref reach)"),
    "AC 覆盖缺口": "AC coverage gaps",
    "AC 已验证覆盖": "Verified AC coverage",
    "需求缺口（生成后复检）": (
        "Requirement gaps (post-generation recheck)"),
    "AC 归属有效": "Valid AC links",
    "IssueController OPEN（Gap/风险待确认）": (
        "IssueController OPEN (unconfirmed gaps/risks)"),
    "最终交付门禁": "Final delivery gate",
}


# Display-only English meanings for the quality-summary rows (keyed by name).
_QUALITY_MEANING_EN = {
    "Python 质量检查": (
        "Deterministic rules only: format, required fields and ID/reference "
        "integrity."),
    "Graph 执行 / 内部质量": (
        "Graph execution and internal quality status. This is not the Final "
        "Delivery Gate and does not constitute an official pass."),
    "Reviewer 语义审查（AI）": (
        "Model judgement on requirement coverage, hallucination and "
        "duplicates; it is not per-item evidence verification."),
    "原始来源引用审计（Validator counts）": (
        "PASS only when the case itself supplies a verbatim source quote that "
        "passes the deterministic checks."),
    "AC 逐条证据核验（存储快照）": (
        "Only verifies cases whose Generator ac_ref claim is already "
        "confirmed by Python."),
    "独立 AC 语义及证据审计（counts_v2）": (
        "Design-level audit: real formal AC + per-AC Reviewer VERIFIED + no "
        "hard-rule conflict."),
    "Generator 原生 AC 声明": (
        "ACs the Generator declared in the same call. A claim, not a verified "
        "verdict."),
    "AC 候选覆盖率（ac_ref 触达口径）": (
        "Share of formal ACs reached by a Generator ac_ref. Candidate "
        "coverage, not evidence verification."),
    "AC 覆盖缺口": "Formal ACs that no case claims.",
    "AC 已验证覆盖": (
        "Formal ACs with confirmed evidence; stricter than candidate "
        "coverage."),
    "需求缺口（生成后复检）": (
        "Requirement gaps detected after generation; separate from preflight "
        "clarifications."),
    "AC 归属有效": "Cases whose ac_ref resolves to a real formal AC.",
    "IssueController OPEN（Gap/风险待确认）": (
        "Issues still open and awaiting human confirmation; not automatically "
        "fixed."),
    "最终交付门禁": (
        "Final delivery gate. An official pass requires every check green; "
        "otherwise the run is only a provisional candidate."),
}


def _uat_result_en(text):
    """Translate Chinese count/status wording in a metric value (numbers kept)."""
    import re as _re
    value = str(text)
    value = _re.sub(r"共\s*(\d+)\s*条", r"\1 total", value)
    value = _re.sub(r"(\d+)\s*条\s*OPEN", r"\1 OPEN", value)
    for zh, en in (("未计算", "Not computed"), ("未记录", "Not recorded"),
                   ("读取失败", "Read failed"), ("未执行", "Not run"),
                   ("未验证", "Not verified"),
                   ("非 Official Pass", "Not an official pass"),
                   ("无", "None")):
        value = value.replace(zh, en)
    return value


def ui_log(value):
    """Presentation-only rendering of existing logs; preserve stored raw logs."""
    if not isinstance(value, str) or st.session_state.get("ui_language") != "English":
        return value
    if "[DEMO]" in value:
        value = re.sub(
            r"\[DEMO\]\s*网页快速测试模式：未调用 CodeBuddy / LangGraph。",
            "[DEMO] Quick UI test mode: CodeBuddy and LangGraph were not invoked.",
            value,
        )
        value = re.sub(
            r"\[DEMO\]\s*已载入\s*(\d+)\s*条\s*Requirement\s*/\s*(\d+)\s*条\s*Test Case。",
            lambda m: f"[DEMO] Loaded {m.group(1)} requirements and {m.group(2)} test cases.",
            value,
        )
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
    ('Requirement Extraction Agent 正在进行语义增强...', 'Requirement Extraction Agent is performing semantic enhancement...'),
    ('正在识别 User Roles、Preconditions、Business Process、Business Rules、Inputs/Outputs、Normal/Exception Scenarios 与 Acceptance Criteria。', 'Identifying user roles, preconditions, business processes, business rules, inputs and outputs, normal and exception scenarios, and acceptance criteria.'),
    ('Requirement Extraction Agent 已调用 CodeBuddy LLM', 'Requirement Extraction Agent has called the CodeBuddy LLM'),
    ('正在等待结构化 Requirement 语义结果。', 'Waiting for structured requirement extraction results.'),
    ('正在启动 UAT Pipeline...', 'Starting UAT pipeline...'),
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


# Backend diagnostics shown in Live Logs (never applied to stored log text).
_UI_LOG_EXTRA_EN = (
    ("调用已启动，PID=", "Call started, PID="),
    ("LangGraph Workflow 构建成功", "LangGraph workflow initialized"),
    ("AI Requirement Extraction 完成，Requirement 数量和 ID 均保持不变", "AI requirement extraction completed; requirement count and IDs are unchanged"),
    ("有效 Requirement 数量", "Valid requirements"),
    ("本次处理 Requirement 数量", "Requirements processed in this run"),
    ("AI 语义增强后 Requirement 数量", "Requirement count after AI enhancement"),
    ("Python 初步提取 Requirement 数量", "Requirements initially extracted by Python"),
    ("External Enhanced Requirement 参考完成", "External enhanced requirement reference loaded"),
    ("文档解析失败", "Document parsing failed"),
    ("导出成功", "exported successfully"),
    ("需求校验失败", "Requirement validation failed"),
    ("调用次数", "call count"),
    ("超时恢复", "timeout recovery"),
    ("自动重试", "automatic retry"),
    ("已删除", "Deleted"),
    ("已修正", "Rewritten"),
    ("实际生成", "Generated"),
)

# Fixed, non-business diagnostic lines from the running backend.
# Match before generic word substitutions so partial translations cannot
# trigger the protective raw-line fallback. No saved log or case is modified.
_UI_LOG_EXACT_EN = {
    "✅ AI Requirement Extraction 完成，Requirement 数量和 ID 均保持不变。":
        "✅ AI requirement extraction completed; requirement count and IDs are unchanged.",
    "首次审查仍检查完整 Test Case 集。":
        "The initial review still checks the complete test case suite.",
    "AI Requirement Extraction 完成":
        "AI requirement extraction completed",
    "LangGraph Workflow 已构建":
        "LangGraph workflow initialized",
    "AI Requirement Extraction 完成，Requirement 数量和 ID 均保持不变。":
        "AI requirement extraction completed; requirement count and IDs are unchanged.",
    "LangGraph Workflow 构建成功": "LangGraph workflow initialized successfully",
}
_UI_LOG_DYNAMIC_EN = (
    (r"^有效 Requirement 数量[：:]\s*(\d+)\s*$",
     lambda match: f"Valid requirements: {match.group(1)}"),
    (r"^本次处理 Requirement 数量[：:]\s*(\d+)\s*$",
     lambda match: f"Requirements processed in this run: {match.group(1)}"),
    (r"^AI 语义增强后 Requirement 数量[：:]\s*(\d+)\s*$",
     lambda match: f"Requirements after AI enhancement: {match.group(1)}"),
)


def _ui_known_log_english(raw):
    """Return an exact English UI log line, or None for unrecognized content."""
    direct = _UI_LOG_EXACT_EN.get(raw.strip())
    if direct is not None:
        return direct
    for pattern, formatter in _UI_LOG_DYNAMIC_EN:
        match = re.fullmatch(pattern, raw.strip())
        if match is not None:
            return formatter(match)
    return None


def _ui_render_log(value):
    """Translate display only; retain the original full log in its source variable."""
    if not isinstance(value, str):
        return value
    language = st.session_state.get('ui_language', '中文')
    lines = value.splitlines()
    displayed = []
    for raw in lines:
        # Business Gap evidence is source text, not a UI label. Never translate it.
        if "[Generator] Requirement Gap:" in raw:
            displayed.append(raw)
            continue
        line = raw
        if language == 'English':
            known = _ui_known_log_english(raw)
            if known is not None:
                displayed.append(known)
                continue
            line = re.sub(r'\[DEMO\]\s*已载入\s*(\d+)\s*条\s*Requirement\s*/\s*(\d+)\s*条\s*Test Case。',
                          lambda m: f'[DEMO] Loaded {m.group(1)} requirements and {m.group(2)} test cases.', line)
            line = line.replace('网页快速测试模式：未调用 CodeBuddy / LangGraph。',
                                'Quick UI test mode: CodeBuddy / LangGraph not invoked.')
            # Replace specific phrases first. Generic terms such as "数量" must
            # not consume text needed for a longer exact diagnostic translation.
            for zh, en in sorted(_UI_LOG_EXTRA_EN, key=lambda pair: len(pair[0]), reverse=True):
                line = line.replace(zh, en)
            for zh, en in sorted(_LOG_PAIRS, key=lambda pair: len(pair[0]), reverse=True):
                line = line.replace(zh, en)
            if re.search(r'[\u3400-\u9fff]', line):
                # Try the existing offline display-only translator for free-form
                # backend diagnostics; never mutate or discard original logs.
                attempted = _ui_display_only(raw)
                if isinstance(attempted, str) and not re.search(r'[\u3400-\u9fff]', attempted):
                    line = attempted
                else:
                    line = raw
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


# A live full-log viewer exists only during this Streamlit script pass.
# On a later rerun the archived Run viewer is displayed instead.
_uat_live_log_rendered_this_pass = False

# Display-only grouping. Source logs, source prompts and archived TXT stay byte-for-byte unchanged.
def _uat_log_display_section(line):
    """Identify stage transitions in their actual chronological log order."""
    value = str(line or '').strip()
    lower = value.casefold()
    if not value:
        return None
    if any(k in value for k in ('Initial Excel 导出成功', 'Final Excel 导出成功',
                               '===== AI Coverage Analysis', '===== AI Traceability Matrix',
                               'UAT Pipeline 执行完成', 'Final UAT 数量', 'Initial UAT 数量')):
        return 'EXPORT'
    if any(k in value for k in ('[BANK_V1][Validator]', '[BANK_V1][Benchmark]',
                               '[BANK_V1][Reviewer]')):
        return 'BANK_VALIDATION'
    if any(k in value for k in ('[BANK_V1][ReAct]', '[BANK_V1][Planner]',
                               '[BANK_V1][Requirement Wins]')):
        return 'BANK_PLAN'
    if '[LangGraph]' in value:
        if any(k in lower for k in ('selective repair', 'rewrite', 'delet', 'manual review')):
            return 'REPAIR'
        if any(k in lower for k in ('semantic review', 'reviewer')):
            return 'REVIEW'
        if 'python quality' in lower:
            return 'QUALITY'
        if any(k in lower for k in ('generat', 'batch')):
            return 'GENERATION'
    if value.startswith('--- Review History') or value.startswith('--- AI Reviewer Agent'):
        return 'REVIEW'
    if value.startswith('Attempt ') or value.lstrip().startswith(('Issue:', 'Description:', 'Suggestion:')):
        return 'REVIEW'
    if any(k in value for k in ('[Pipeline Prompts] Reviewer', '[Pipeline Files] Reviewer')):
        return 'REVIEW'
    if any(k in value for k in ('[Pipeline Prompts] Generator', '[Pipeline Files] Generator',
                               '[BANK_V1][Generator]', '[Adaptive Timeout] generator',
                               '[Adaptive Timeout] Generator')):
        return 'GENERATION'
    if any(k in value for k in ('[Pipeline Files]', '[Pipeline Prompts]',
                               'Generator Prompt Version', 'Requirement Source Mode',
                               '本次运行 ID：', '[DirectAPI] Provider:')):
        return 'CONFIG'
    if any(k in value for k in ('AI Requirement Extraction', 'Python 初步提取 Requirement',
                               '文档解析成功', '有效 Requirement 数量',
                               '本次处理 Requirement 数量')):
        return 'REQUIREMENTS'
    if any(k in value for k in ('===== AI Reviewer', 'Semantic Review:',
                               'Semantic Review Issue', 'Review History Summary')):
        return 'REVIEW'
    return None


def _uat_format_stage_spaced_log(value):
    """Insert ONE blank line between stages; neither drop nor rewrite any log line."""
    lines = str(value or '').splitlines()
    result = []
    previous = None
    for line in lines:
        if not line.strip():
            # Existing empty lines are meaningful but should not multiply.
            if result and result[-1] != '':
                result.append('')
            continue
        stage = _uat_log_display_section(line)
        if stage and previous and stage != previous and result and result[-1] != '':
            result.append('')
        result.append(line)
        if stage:
            previous = stage
    return '\n'.join(result)


def _uat_current_selection_log_header(model, prompt, backend):
    """Selected UI configuration, not a claim that a provider request succeeded."""
    return ('[Run Configuration · selected, not API verification]\n'
            f'Model: {model or "UNKNOWN"}\n'
            f'Generator Prompt: {prompt or "UNKNOWN"}\n'
            f'LLM Backend: {backend or "UNKNOWN"}\n'
            'Actual API/Prompt execution: see [Pipeline Files], [Pipeline Prompts], '
            '[DirectAPI] and [BANK_V1] records below.\n')


def _uat_review_explanations_from_log(lines, summary=None):
    """Explain failures/deletions from recorded Reviewer issues, never guess."""
    raw = [str(x) for x in (lines or [])]
    review_section = False
    current_attempt = None
    failed_attempts = []
    by_case = {}
    last_issue = None
    for line in raw:
        text = line.strip()
        if text.startswith('--- Review History ---'):
            review_section = True
            current_attempt = None
            continue
        if review_section and text.startswith(('=====', '--- ')):
            review_section = False
            current_attempt = None
        if review_section and text.startswith('Attempt '):
            m = re.search(r'Attempt\s+(\d+).*?Semantic=(PASS|FAIL).*?Issues=(\d+)', text, re.I)
            if m:
                current_attempt = {'attempt': int(m.group(1)), 'failed': m.group(2).upper() == 'FAIL',
                                   'issue_count': int(m.group(3)), 'issues': []}
                if current_attempt['failed']:
                    failed_attempts.append(current_attempt)
            continue
        if (text.startswith('Issue:') or text.startswith('Issue :')):
            # A first-round failure remains attached to the actual attempt.
            parts = [p.strip() for p in text.split('|')]
            if len(parts) >= 3:
                cid = parts[1]
                info = {'case_id': cid, 'raw': text, 'description': '', 'suggestion': '',
                        'attempt': current_attempt['attempt'] if review_section and current_attempt else None}
                if review_section and current_attempt and current_attempt['failed']:
                    current_attempt['issues'].append(info)
                if cid:
                    by_case.setdefault(cid, []).append(info)
                last_issue = info
            continue
        if text.startswith(('Description:', 'Suggestion:')) and last_issue is not None:
            field = 'description' if text.startswith('Description:') else 'suggestion'
            last_issue[field] = text.split(':', 1)[1].strip()
            continue
        last_issue = None
    result = []
    for attempt in failed_attempts:
        result.append(f"Reviewer Attempt {attempt['attempt']}：FAIL | Issues={attempt['issue_count']}")
        for issue in attempt['issues']:
            result.append('  ' + issue['raw'])
            if issue.get('description'):
                result.append('    Reviewer 具体原因：' + issue['description'])
            if issue.get('suggestion'):
                result.append('    Reviewer 修复建议：' + issue['suggestion'])
        if attempt['issue_count'] > 0 and not attempt['issues']:
            result.append('  原日志没有保存该轮 Reviewer Issue 明细，不能还原失败原因。')
    current_findings = (summary or {}).get('duplicate_findings') or []
    deletes = set(str(x) for x in ((summary or {}).get('deleted_ids') or
                                   (summary or {}).get('delete_targets') or []))
    if not deletes:
        for line in raw:
            if '[LangGraph] Delete Targets:' in line:
                # ID extraction only; no arbitrary code evaluation.
                deletes.update(re.findall(r'AI-TC-\d+', line))
    confirmed_deletions = {str(x) for x in ((summary or {}).get('deleted_ids') or [])}
    for cid in sorted(deletes):
        related = [f for f in current_findings if isinstance(f, dict)
                   and str(f.get('test_case_id') or '') == cid]
        deletion_label = ('已执行删除（本 Run 删除记录）' if cid in confirmed_deletions
                          else '列为删除目标（未单独证实删除成功）')
        result.append(f'Case {cid}：Delete / {deletion_label}')
        for finding in related:
            issue_type = str(finding.get('issue_type') or '').strip()
            detail = str(finding.get('detail') or '').strip()
            if issue_type:
                result.append('  Reviewer 问题类型：' + issue_type)
            if detail:
                result.append('  Reviewer 原始原因：' + detail)
        if not related:
            related_raw = [x for x in by_case.get(cid, []) if x.get('raw')]
            if related_raw:
                for item in related_raw[:3]:
                    result.append('  Reviewer 记录：' + item['raw'])
                    if item.get('description'):
                        result.append('  Reviewer 原始原因：' + item['description'])
                    if item.get('suggestion'):
                        result.append('  Reviewer 原始修复建议：' + item['suggestion'])
                if not any(x.get('description') for x in related_raw):
                    result.append('  详细 Description 未在当前日志中找到，不推测业务原因。')
            else:
                result.append('  这份日志没有保存该 Case 的详细删除原因；不可补造。')
    if not result:
        return '本次没有从可用的 Review History 中找到失败或删除依据；不编造原因。'
    return '\n'.join(result)


# Live status strings are not user requirements or generated test cases.
# Translate them at rendering time only, leaving the pipeline untouched.
_UI_PROGRESS_DYNAMIC_EN = (
    (r'^Python 已初步识别 (\d+) 条 Requirement；(.+)$',
     lambda m: f'Python initially identified {m[1]} requirements. {_UI_PROGRESS_EN.get(m[2], m[2])}'),
    (r'^AI 增强后仍保持 (\d+) 条 Requirement。$',
     lambda m: f'{m[1]} requirements remain after AI enhancement.'),
    (r'^本次将一次处理 (\d+) 条 Requirement。$',
     lambda m: f'This run will process {m[1]} requirements.'),
    (r'^输入：(\d+) 条 Requirement。当前正在等待 AI Generator 返回完整测试集。$',
     lambda m: f'Input: {m[1]} requirements. Waiting for the AI generator to return the UAT suite.'),
    (r'^已生成 (\d+) 条 Test Case。$',
     lambda m: f'Generated {m[1]} test cases.'),
    (r'^当前测试集约 (\d+) 条；正在重新检查结构与确定性质量规则。$',
     lambda m: f'Current suite: approximately {m[1]} cases. Rechecking structure and deterministic quality rules.'),
    (r'^正在检查 (\d+) 条 Test Case 的结构和基础质量。$',
     lambda m: f'Checking the structure and quality of {m[1]} test cases.'),
    (r'^正在执行 Selective Repair 第 (\d+) 轮\.\.\.$',
     lambda m: f'Running Selective Repair round {m[1]}...'),
    (r'^AI 正在定向 Rewrite：(.*)$',
     lambda m: f'AI is rewriting case: {m[1]}'),
    (r'^正在删除重复案例：(.*)$',
     lambda m: f'Deleting duplicate case: {m[1]}'),
)

def _ui_progress_text(value):
    if isinstance(value, str) and "[Generator] Requirement Gap:" in value:
        return value  # Preserve the source language in progress messages too.
    if not isinstance(value, str) or st.session_state.get('ui_language', '中文') != 'English':
        return value
    translated = _UI_PROGRESS_EN.get(value)
    if translated is not None:
        return translated
    for pattern, format_match in _UI_PROGRESS_DYNAMIC_EN:
        matched = re.fullmatch(pattern, value)
        if matched:
            return format_match(matched)
    # Handle dynamic diagnostic lines without changing their source contents.
    displayed = _ui_render_log(value)
    if re.search(r'[\u3400-\u9fff]', displayed):
        optional = _ui_display_only(displayed)
        return optional if isinstance(optional, str) else displayed
    return displayed


# Unified, display-only bilingual notices. The underlying payload and logs remain unchanged.
# Variable filenames, paths, counts and requirement IDs are never translated.
_NOTICE_TEMPLATES = (
    ("已选择文件：", "Selected file: "),
    ("文件已保存到：", "File saved to: "),
    ("输入文件：", "Input file: "),
    ("继续已有 Run：", "Resuming run: "),
    ("当前测试集中尚无 Test Case 的可执行 Requirement：", "Executable requirements without test cases:"),
    ("按“已确认”案例计算，尚未确认覆盖的可执行 Requirement：", "Executable requirements without confirmed cases:"),
    ("发现 Test Case 关联了本次 Requirement 集合之外的 ID：", "Test cases reference IDs outside this requirement set:"),
    ("本次运行结果目录：", "Run output directory: "),
    ("已保存到：", "Saved to: "),
    ("评分结果保存到：", "Evaluation results saved to:"),
)
_NOTICE_EN_TO_ZH = {en: zh for zh, en in _NOTICE_TEMPLATES}
_NOTICE_ZH_TO_EN = dict(_NOTICE_TEMPLATES)

def _ui_notice_text(message):
    """Localize known whole messages / dynamic prefixes; do not modify source data."""
    if not isinstance(message, str):
        return message
    language = st.session_state.get("ui_language", "中文")
    mapping = _UI_EN if language == "English" else _UI_ZH
    full = mapping.get(message)
    if full is not None:
        return full
    prefixes = _NOTICE_ZH_TO_EN if language == "English" else _NOTICE_EN_TO_ZH
    for source, target in sorted(prefixes.items(), key=lambda item: len(item[0]), reverse=True):
        if message.startswith(source):
            return target + message[len(source):]
    # Handle optional status emoji without changing their meaning.
    m = re.match(r"^(\s*[✅⚠️❌ℹ️]+\s*)(.*)$", message)
    if m:
        prefix, rest = m.groups()
        rest_localized = mapping.get(rest)
        if rest_localized is not None:
            return prefix + rest_localized
        for source, target in sorted(prefixes.items(), key=lambda item: len(item[0]), reverse=True):
            if rest.startswith(source):
                return prefix + target + rest[len(source):]
    if language == "English" and re.search(r'[\u3400-\u9fff]', message):
        # Best-effort offline translation for uncommon diagnostic notices.
        # Keep original text if no trustworthy translation is available.
        translated = _ui_display_only(message)
        if isinstance(translated, str) and not re.search(r'[\u3400-\u9fff]', translated):
            return translated
    return message

# Streamlit notices share this one presentation adapter. Original functions and
# parameters are preserved; only a string passed as the first argument changes.
from functools import wraps as _ui_wraps

def _ui_notice_adapter(original):
    @_ui_wraps(original)
    def display_notice(body, *args, **kwargs):
        return original(_ui_notice_text(body), *args, **kwargs)
    return display_notice

for _notice_kind in ("success", "info", "warning", "error"):
    setattr(st, _notice_kind, _ui_notice_adapter(getattr(st, _notice_kind)))

st.sidebar.selectbox(
    "🌐 Language" if st.session_state.get("ui_language") == "English" else "🌐 Language / 语言",
    ["中文", "English"], key="ui_language",
    help="Switch display language only" if st.session_state.get("ui_language") == "English" else "Switch display language only / 仅切换界面文字",
)
# The language pack is a per-session resource, not a per-widget-change action.
# Preserve first-use installation; switching language still uses the same pack.
# 只有真正切到英文界面才加载离线翻译包（argostranslate 会连带加载
# torch，首屏约 10 秒以上；中文界面完全用不到，不能拖慢页面）。
if (st.session_state.get('ui_language') == 'English'
        and not st.session_state.get('_uat_language_pack_ready_for_session', False)):
    ensure_language_pack()
    st.session_state['_uat_language_pack_ready_for_session'] = True
st.sidebar.checkbox(ui_t("Demo 简洁显示 / Compact demo view"), value=True,
                    key="ui_compact_demo",
                    help="Show a cleaner interface; data, functions and logs remain unchanged.")
# The actual selection is forwarded only to the launched ai_main.py process.
# All Agents in that run use the same selected CodeBuddy model.
# A Run picker lower on the page cannot directly write an already-created
# Streamlit widget key. Apply the recorded model BEFORE the sidebar is built.
# 侧边栏模型选择独立渲染：切换模型时只重跑这个 fragment，
_historical_model_on_next_rerun = st.session_state.pop('_uat_history_pending_model', None)
if _historical_model_on_next_rerun in ('hy4-preview','glm-5.3','deepseek-v4.1-flash'):
    st.session_state['uat_generation_model'] = _historical_model_on_next_rerun
selected_backend = st.sidebar.radio(
    "LLM Backend" if st.session_state.get("ui_language") == "English" else "模型调用方式 / LLM Backend",
    ("codebuddy_cli", "direct_api"),
    key="uat_llm_backend",
    format_func=lambda mode: ("CodeBuddy CLI" if mode == "codebuddy_cli" else "Direct API"),
)
selected_generation_model = st.sidebar.selectbox(
    "Generation Model" if st.session_state.get("ui_language") == "English" else "生成模型 / Generation Model",
    ("hy4-preview", "glm-5.3", "deepseek-v4.1-flash"),
    index=0,
    key="uat_generation_model",
    help=("使用你的 CodeBuddy 账号支持的模型 ID：hy4-preview、glm-5.3、deepseek-v4.1-flash。"
          if st.session_state.get("ui_language") == "中文" else
          "Use model IDs supported by your CodeBuddy account: "
          "hy4-preview, glm-5.3, and deepseek-v4.1-flash."),
)
st.sidebar.caption(("本次真实调用模型：" if st.session_state.get("ui_language") == "中文" else "Selected request model: ") + selected_generation_model)

with st.sidebar.expander(ui_t("⚙️ 维护与安全操作（低频） / Maintenance"), expanded=False):
# The only intentional reset of a restored workspace. Browser F5, closing a
    # tab, screen lock and reconnect do NOT clear persisted workbench state.
    if st.button(
        "🔄 Refresh / Reset Workspace" if st.session_state.get("ui_language") == "English"
        else "🔄 刷新 / 回到初始页面",
        key="uat_explicit_reset_workspace",
        help="Clear the current displayed workbench; keep every Run folder, chat database and Excel file."
             if st.session_state.get("ui_language") == "English" else
             "仅重置网页当前工作台；不会删除任何 Run、聊天记忆、Test Case Excel 或评分记录。",
    ):
        _uat_clear_active_workspace(_UAT_PROJECT_ROOT)
        _uat_clear_active_job(_UAT_PROJECT_ROOT)
        st.session_state.clear()
        st.session_state["_uat_workspace_checked"] = True
        st.rerun()

    # ---------------------------------------------------------
    # Stop ONLY UAT generation processes belonging to this project.
    # This does not change the Refresh button or delete Run results.
    # ---------------------------------------------------------
    def _uat_stop_all_generation_tasks(project_root, *, require_verified_scan=False):
        """Stop this project's generation processes; never kill unrelated Python.

        Windows may deny CIM or termination. The UI's explicit Stop action
        requires a successful process scan; history navigation retains its
        pre-existing idle-job fallback for compatibility.
        """
        if os.name != "nt":
            raise RuntimeError("当前终止功能需要 Windows。")

        project_root = Path(project_root).resolve()
        own_scripts = (
            str(project_root / "ai_main.py").replace("/", "\\").casefold(),
            str(project_root / "src" / "uat_chat" / "pipeline_worker.py")
            .replace("/", "\\").casefold(),
            str(project_root / "src" / "uat_chat" / "preflight_worker.py")
            .replace("/", "\\").casefold(),
        )
        no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        jobs_dir = project_root / "data" / "output" / "pipeline_jobs"

        class _ProcessScanDenied(RuntimeError):
            """Cannot reliably enumerate processes with this account."""

        def jobs_marked_running():
            marked = []
            if not jobs_dir.is_dir():
                return marked
            for status_file in jobs_dir.glob("*/status.json"):
                try:
                    record = json.loads(status_file.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if isinstance(record, dict) and record.get("status") in ("starting", "running"):
                    marked.append(status_file)
            return marked

        def is_owned_command(command_line):
            command_line = str(command_line or "").replace("/", "\\").casefold()
            # Match a complete absolute script argument, never a folder name or
            # any generic python.exe / node.exe process.
            return any(re.search(re.escape(path) + r'(?=$|[\s"\'])', command_line)
                       for path in own_scripts)

        def scan_cim():
            command = (
                "$ErrorActionPreference='Stop'; "
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
                "Get-CimInstance Win32_Process "
                "-Filter \"Name='python.exe' OR Name='pythonw.exe' OR Name='py.exe'\" | "
                "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress -Depth 2"
            )
            scan = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True, text=True, encoding="utf-8-sig", errors="replace",
                timeout=8, check=False, creationflags=no_window,
            )
            if scan.returncode != 0:
                raise _ProcessScanDenied((scan.stderr or scan.stdout or "CIM query failed").strip()[:350])
            try:
                processes = json.loads(scan.stdout.strip() or "[]")
            except (ValueError, TypeError) as exc:
                raise _ProcessScanDenied("CIM 返回的进程列表不是有效 JSON") from exc
            if isinstance(processes, dict):
                processes = [processes]
            if not isinstance(processes, list):
                raise _ProcessScanDenied("CIM 进程列表结构不正确")
            owned = {}
            unreadable_python = 0
            for info in processes:
                if not isinstance(info, dict):
                    continue
                if info.get("CommandLine") is None:
                    unreadable_python += 1
                    continue
                if not is_owned_command(info.get("CommandLine")):
                    continue
                try:
                    pid = int(info.get("ProcessId"))
                except (ValueError, TypeError):
                    continue
                if pid > 0 and pid != os.getpid():
                    owned[pid] = str(info.get("CommandLine") or "").casefold()
            if unreadable_python:
                raise _ProcessScanDenied(
                    f"CIM 有 {unreadable_python} 个 Python 进程的命令行不可读取，无法确认进程归属"
                )
            return owned

        def scan_psutil():
            """Optional fallback: psutil does not depend on Windows WMI/CIM."""
            try:
                import psutil
            except ImportError as exc:
                raise _ProcessScanDenied("未安装可选的 psutil，无法使用备用进程查询") from exc
            owned = {}
            unreadable_python = 0
            try:
                for proc in psutil.process_iter(attrs=["pid", "name", "cmdline"], ad_value=None):
                    info = proc.info
                    name = str(info.get("name") or "").casefold()
                    if name not in ("python.exe", "pythonw.exe", "py.exe"):
                        continue
                    pid = info.get("pid")
                    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
                        continue
                    command_parts = info.get("cmdline")
                    if command_parts is None:
                        # Avoid a false "all stopped" report when another Python
                        # process could not be inspected at all.
                        unreadable_python += 1
                        continue
                    if isinstance(command_parts, (tuple, list)):
                        command_line = subprocess.list2cmdline([str(x) for x in command_parts])
                    else:
                        command_line = str(command_parts)
                    if is_owned_command(command_line):
                        owned[pid] = command_line.casefold()
            except (psutil.Error, OSError) as exc:
                raise _ProcessScanDenied("psutil 查询失败：" + str(exc)[:300]) from exc
            if unreadable_python:
                raise _ProcessScanDenied(
                    f"有 {unreadable_python} 个 Python 进程无法读取命令行，不能安全确认归属"
                )
            return owned

        def list_owned_processes():
            # psutil is faster than starting a new PowerShell/CIM request for
            # every verification scan. Fall back to CIM if unavailable/denied.
            try:
                return scan_psutil()
            except (OSError, _ProcessScanDenied) as first:
                try:
                    return scan_cim()
                except (OSError, subprocess.TimeoutExpired, _ProcessScanDenied) as second:
                    raise _ProcessScanDenied(
                        f"psutil: {str(first)[:250]}；Windows CIM: {str(second)[:250]}"
                    ) from second

        try:
            found = list_owned_processes()
        except _ProcessScanDenied as exc:
            # The explicit Stop button must NEVER say "no jobs found" without a
            # verified scan. Preserve the older idle-history behavior only for
            # history navigation, which does not request a strict scan.
            if require_verified_scan or jobs_marked_running():
                raise RuntimeError(
                    "无法可靠读取本项目的进程列表，不能确认所有任务已终止，也未清除任务标记。"
                    "请在当前 Windows 用户的普通终端启动 Streamlit；若仍被拒绝，"
                    "检查当前进程权限。系统权限拒绝不能由网页强行绕过。详情："
                    + str(exc)
                ) from exc
            _uat_clear_active_job(project_root)
            return 0

        remaining = found
        kill_errors = {}
        # A detached supervisor is attempted before ai_main.py so taskkill /T
        # can reach the child process tree. Never kill unrelated Python.
        for _ in range(2):
            if not remaining:
                break
            ordered = sorted(remaining, key=lambda pid: (
                "pipeline_worker.py" not in remaining[pid], pid
            ))
            for pid in ordered:
                # A prior worker kill may already have stopped its child.
                if pid not in list_owned_processes():
                    continue
                try:
                    result = subprocess.run(
                        ["taskkill", "/PID", str(pid), "/T", "/F"],
                        capture_output=True, text=True, errors="replace",
                        timeout=8, check=False, creationflags=no_window,
                    )
                    if result.returncode != 0:
                        details = (result.stderr or result.stdout or "taskkill 未提供原因").strip()
                        kill_errors[pid] = f"taskkill PID {pid}: {details[:350]}"
                        # Windows os.kill(SIGTERM) invokes another termination
                        # API. Re-check this exact project script before using
                        # a PID so a reused PID cannot target another program.
                        try:
                            import signal
                            if pid in list_owned_processes():
                                os.kill(pid, signal.SIGTERM)
                        except (OSError, RuntimeError) as exc:
                            kill_errors[pid] += (
                                f"；备用终止失败: {type(exc).__name__}: {str(exc)[:200]}"
                            )
                except (OSError, subprocess.TimeoutExpired) as exc:
                    kill_errors[pid] = (
                        f"taskkill PID {pid}: {type(exc).__name__}: {str(exc)[:300]}"
                    )
            time.sleep(0.4)
            remaining = list_owned_processes()

        # Verify again even when no process was initially found. This reduces
        # races with a supervisor starting while the button was clicked.
        time.sleep(0.2)
        remaining = list_owned_processes()
        if remaining:
            details = [kill_errors[pid] for pid in sorted(remaining) if pid in kill_errors]
            raise RuntimeError(
                "以下属于本项目的 UAT 生成进程仍在运行："
                + ", ".join(map(str, sorted(remaining)))
                + "。未清除任务标记，也不会报告终止成功。"
                + (("\n具体失败原因：\n" + "\n".join(details)) if details else "")
                + "\n如 Windows 提示拒绝访问，网页无法绕过操作系统权限；"
                  "请使用同一用户的正常终端核查，必要时重启后再启动新的生成任务。"
            )

        # Update unfinished job markers only after verifying that the project's
        # generation Python processes have exited. Never delete historical data.
        if jobs_dir.is_dir():
            for status_file in jobs_dir.glob("*/status.json"):
                try:
                    record = json.loads(status_file.read_text(encoding="utf-8"))
                    if not isinstance(record, dict) or record.get("status") not in ("starting", "running"):
                        continue
                    record.update(
                        status="cancelled",
                        finished_at=datetime.now().astimezone().isoformat(timespec="seconds"),
                        return_code=-1,
                    )
                    temporary = status_file.with_name(
                        status_file.name + ".cancel_" + str(os.getpid()) + ".tmp"
                    )
                    try:
                        temporary.write_text(
                            json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
                        )
                        os.replace(temporary, status_file)
                    finally:
                        temporary.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError):
                    pass

        # Persist preflight cancellation across Streamlit tabs/sessions after
        # verifying that all of this project's preflight worker PIDs exited.
        preflight_dir = project_root / "data" / "output" / "preflight_jobs"
        if preflight_dir.is_dir():
            for status_file in preflight_dir.glob("*/status.json"):
                try:
                    record = json.loads(status_file.read_text(encoding="utf-8"))
                    if not isinstance(record, dict) or record.get("status") != "running":
                        continue
                    record.update(status="done", error="CANCELLED_BY_USER",
                                  payload=None, stage="已取消")
                    temp_file = status_file.with_name(
                        status_file.name + ".cancel_" + str(os.getpid()) + ".tmp"
                    )
                    try:
                        temp_file.write_text(json.dumps(record, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
                        os.replace(temp_file, status_file)
                    finally:
                        temp_file.unlink(missing_ok=True)
                except (OSError, ValueError, TypeError):
                    pass
        _uat_clear_active_job(project_root)
        return len(found)


    def _uat_cancel_preflight_jobs():
        """终止进行中的需求检查：线程无法强杀，但立即停止等待并丢弃结果。"""
        jobs = st.session_state.get("_uat_preflight_jobs")
        cancelled = 0
        if isinstance(jobs, dict):
            for job in jobs.values():
                if not isinstance(job, dict) or job.get("status") == "done":
                    continue
                job["cancel"] = True
                job["status"] = "done"
                job["payload"] = None
                job["error"] = "CANCELLED_BY_USER"
                cancelled += 1
        st.session_state.pop("_uat_preflight_wait", None)
        st.session_state.pop("_uat_preflight_started_at", None)
        st.session_state.pop("uat_preflight_questions", None)
        return cancelled

    # One click, without a confirmation page. The backend must actually exit
    # before a success message is displayed. An already-submitted remote API
    # request cannot necessarily be recalled by killing its local caller.
    if st.button(
        "⛔ Stop all UAT tasks (including local API callers)"
        if st.session_state.get("ui_language") == "English"
        else "⛔ 一键停止全部 UAT 任务（含本地 API 调用）",
        key="uat_stop_all_generation_tasks",
        help=("Stops identified generation and preflight child processes; "
              "cannot reverse requests already received by a remote API."
              if st.session_state.get("ui_language") == "English" else
              "单击即停止本项目已识别的生成和需求预检子进程；远程 API 已接收的请求无法保证撤回。"),
    ):
        # Prevent a completed preflight/queued run from relaunching work after
        # the stop action. Clear only pending generation, never history/results.
        for pending_key in (
            "_uat_pending_pipeline_execute",
            "_uat_clean_generation_view_ready",
            "_uat_live_generation_config",
            "_uat_live_generation_started_at",
            "_uat_live_estimate_key",
            "_uat_live_estimate_range",
            "_uat_preflight_confirmed",
        ):
            st.session_state.pop(pending_key, None)
        st.session_state.pop("_uat_stop_success_notice", None)
        # Mark current-session preflight as cancelled BEFORE killing workers:
        # even on access-denied it must never restart the generation pipeline.
        cancelled_preflight_count = _uat_cancel_preflight_jobs()
        try:
            stopped_count = _uat_stop_all_generation_tasks(
                _UAT_PROJECT_ROOT, require_verified_scan=True
            )
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            st.error("未能确认所有 UAT 后台任务停止：" + str(exc))
        else:
            stopped_count += cancelled_preflight_count
            st.session_state["last_run_status"] = "cancelled"
            st.session_state["last_run_error"] = "USER_CANCELLED"
            st.session_state["_uat_stop_success_notice"] = (
                f"已确认停止本项目 {stopped_count} 项进程/检查任务；"
                "本地 API 调用不再由这些进程继续等待或重试。"
                "远程服务已接收的请求仍可能继续处理或计费。"
                if st.session_state.get("ui_language") != "English" else
                f"Confirmed: {stopped_count} project processes/preflight jobs stopped. "
                "Local API callers are no longer running; a remote provider "
                "may still process or bill submitted requests."
            )
    if st.session_state.get("_uat_stop_success_notice"):
        st.success(st.session_state["_uat_stop_success_notice"])


if st.session_state.get("_uat_workspace_restored"):
    st.sidebar.success(
        ("Restored workbench for Run " if st.session_state.get("ui_language") == "English"
         else "已自动恢复上次生成的工作台：Run ")
        + str(st.session_state["_uat_workspace_restored"])
    )

if st.session_state.get("ui_compact_demo", True):
    st.markdown("""<style>
       /* Compact mode may only tighten spacing. It must never hide captions,
          warnings, errors, review status, clarification hints, history or
          export limits: those are required for safe operation. */
       div[data-testid="stVerticalBlock"] { row-gap: .55rem; }
    </style>""", unsafe_allow_html=True)



# =========================================================
# 项目路径
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parent

UPLOAD_DIR = (
    PROJECT_ROOT
    / "data"
    / "input"
    / "uploads"
)

RUNS_DIR = (
    PROJECT_ROOT
    / "data"
    / "output"
    / "runs"
)

RUN_TIMING_HISTORY_FILE = (
    PROJECT_ROOT
    / "data"
    / "output"
    / "run_timing_history.jsonl"
)

AI_MAIN_FILE = (
    PROJECT_ROOT
    / "ai_main.py"
)


def _verify_glm_h2_connection():
    """Fail fast before a costly run if the GLM H2 backend is not wired up.

    Static verification only; actual CodeBuddy CLI execution still needs a local smoke test.
    This check runs ONLY for glm-5.3/H2 and leaves other configurations untouched.
    """
    h1_file = PROJECT_ROOT / "src" / "generation" / "ai_test_case_generator_h1_GLM53.py"
    h2_file = PROJECT_ROOT / "src" / "generation" / "ai_test_case_generator_h2_GLM53.py"
    for required in (h1_file, h2_file, AI_MAIN_FILE):
        if not required.is_file():
            raise RuntimeError(
                "GLM H2 接入检查失败：缺少 " + str(required)
                + "。请将 H1/H2 Generator 放入 src/generation/，并确认 ai_main.py 已接入 GLM H2。"
            )

    try:
        h2_tree = ast.parse(h2_file.read_text(encoding="utf-8-sig"))
        main_tree = ast.parse(AI_MAIN_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise RuntimeError("GLM H2 接入检查失败：无法解析后端 Python 文件。") from exc

    h2_class = next((node for node in h2_tree.body
                     if isinstance(node, ast.ClassDef)
                     and node.name == "AITestCaseGeneratorH2GLM53"), None)
    if h2_class is None:
        raise RuntimeError("GLM H2 文件没有找到 AITestCaseGeneratorH2GLM53 类。")
    h2_class_ok = any(isinstance(node, (ast.Assign, ast.AnnAssign))
                      and any(isinstance(t, ast.Name) and t.id == "SYSTEM_PROMPT"
                              for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))
                      for node in h2_class.body)
    if not h2_class_ok:
        raise RuntimeError("GLM H2 Generator 没有设置 SYSTEM_PROMPT；请核对 H2 文件。")

    h2_imported = any(isinstance(node, ast.ImportFrom)
                      and (node.module or "").endswith("ai_test_case_generator_h2_GLM53")
                      and any(alias.name == "AITestCaseGeneratorH2GLM53" for alias in node.names)
                      for node in main_tree.body)
    h2_routed = any(isinstance(node, ast.Name) and node.id == "AITestCaseGeneratorH2GLM53"
                    for node in ast.walk(main_tree))
    prompt_forwarded = any(isinstance(node, ast.Call)
                           and any(k.arg == "system_prompt"
                                   and isinstance(k.value, ast.Attribute)
                                   and k.value.attr == "SYSTEM_PROMPT"
                                   and isinstance(k.value.value, ast.Name)
                                   and k.value.value.id == "GeneratorClass"
                                   for k in node.keywords)
                           for node in ast.walk(main_tree))
    if not (h2_imported and h2_routed and prompt_forwarded):
        raise RuntimeError(
            "GLM H2 接入检查失败：ai_main.py 尚未同时满足 GLM H2 导入、版本路由"
            "和 GeneratorClass.SYSTEM_PROMPT 传给 CodeBuddyClient。"
            "请使用已接入 GLM H2 的 ai_main.py，避免误运行旧 Prompt。"
        )

def _verify_glm_h3_connection():
    """Static GLM H3 wiring check; no model call and no changes to H2."""
    _verify_glm_h2_connection()
    h3_file = PROJECT_ROOT / "src" / "generation" / "ai_test_case_generator_h3_GLM53.py"
    if not h3_file.is_file():
        raise RuntimeError("GLM H3 接入检查失败：缺少 " + str(h3_file))
    try:
        h3_tree = ast.parse(h3_file.read_text(encoding="utf-8-sig"))
        main_tree = ast.parse(AI_MAIN_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise RuntimeError("GLM H3 接入检查失败：无法解析后端 Python 文件。") from exc
    h3_class = next((node for node in h3_tree.body
                     if isinstance(node, ast.ClassDef)
                     and node.name == "AITestCaseGeneratorH3GLM53"), None)
    if h3_class is None or not any(
        isinstance(node, (ast.Assign, ast.AnnAssign))
        and any(isinstance(t, ast.Name) and t.id == "SYSTEM_PROMPT"
                for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))
        for node in h3_class.body
    ):
        raise RuntimeError("GLM H3 Generator 缺少 AITestCaseGeneratorH3GLM53 或 SYSTEM_PROMPT。")
    imported = any(isinstance(node, ast.ImportFrom)
                   and (node.module or "").endswith("ai_test_case_generator_h3_GLM53")
                   and any(alias.name == "AITestCaseGeneratorH3GLM53" for alias in node.names)
                   for node in main_tree.body)
    routed = any(isinstance(node, ast.Name) and node.id == "AITestCaseGeneratorH3GLM53"
                 for node in ast.walk(main_tree))
    if not (imported and routed):
        raise RuntimeError("GLM H3 接入检查失败：ai_main.py 未导入或路由 GLM H3 Generator。")


def _verify_deepseek_h2_connection():
    """Check the new DeepSeek H2 module and CLI version route before a paid run."""
    h2_file = PROJECT_ROOT / "src" / "generation" / "ai_test_case_generator_h2_DeepSeek.py"
    if not h2_file.is_file():
        raise RuntimeError("DeepSeek H2 接入检查失败：缺少 " + str(h2_file))
    try:
        h2_tree = ast.parse(h2_file.read_text(encoding="utf-8-sig"))
        main_tree = ast.parse(AI_MAIN_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeError, SyntaxError) as exc:
        raise RuntimeError("DeepSeek H2 接入检查失败：无法解析 H2 或 ai_main.py 文件。") from exc
    has_class = any(isinstance(node, ast.ClassDef)
                    and node.name == "AITestCaseGeneratorH2DeepSeek"
                    and any(isinstance(x, (ast.Assign, ast.AnnAssign))
                            and any(isinstance(t, ast.Name) and t.id == "SYSTEM_PROMPT"
                                    for t in (x.targets if isinstance(x, ast.Assign) else [x.target]))
                            for x in node.body)
                    for node in h2_tree.body)
    has_route_import = any(isinstance(node, ast.ImportFrom)
                           and node.module == "src.generation.ai_test_case_generator_h2_DeepSeek"
                           and any(alias.name == "AITestCaseGeneratorH2DeepSeek"
                                   for alias in node.names)
                           for node in ast.walk(main_tree))
    if not (has_class and has_route_import):
        raise RuntimeError("DeepSeek H2 接入检查失败：Generator 类或 ai_main.py 的 H2 路由缺失。")


# =========================================================
# Runtime Estimation Profile / Range
# =========================================================
#
# 与 RuntimeTimeoutManager 当前 Profile 对齐。
# 旧版 run_timing_history.jsonl 不删除，但不会直接参与新版 Stage rate。
# 当当前 Profile 的 Stage 样本不足时，旧历史只作为“总耗时保守基线”兜底。
RUNTIME_ESTIMATION_PROFILE_VERSION = "2026-10-prompt-aware-resilient-v5"

# 至少积累 2 次当前 Profile 的关键 Stage 成功样本后，
# 才启用 Stage-aware 精细预测；否则使用总耗时 fallback。
RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES = 2

# Selective Repair 与 LangGraph 保持一致：每 5 条 rewrite Case 一批。
SELECTIVE_REPAIR_BATCH_SIZE = 5

# 预测范围：
# - Stage History 样本充足时范围较窄；
# - 当前 Profile 样本不足 / 使用旧历史 fallback 时范围更宽。
RUNTIME_RANGE_FACTORS = {
    "stage_history": (0.85, 1.35),
    "complexity_stage_history": (0.85, 1.45),
    "profile_total_history": (0.85, 1.50),
    "complexity_adjusted_fallback": (0.80, 1.75),
    "legacy_total_history": (0.80, 1.70),
}

UPLOAD_DIR.mkdir(
    parents=True,
    exist_ok=True
)

RUNS_DIR.mkdir(
    parents=True,
    exist_ok=True
)

# Run identity is never the folder name. A Windows rename cannot change it.
from src.uat_chat.run_identity import resolve_run_folder as _uat_resolve_run_folder
from src.uat_chat.run_identity import verified_folder_id as _uat_verified_folder_id


# =========================================================
# Runtime Estimation / Timing History
# =========================================================

def _format_duration(
    seconds
):
    """
    把秒数格式化为：
    - 45 秒
    - 03:12
    - 01:05:20
    """

    if seconds is None:
        return "—"

    try:
        total_seconds = max(
            0,
            int(round(float(seconds)))
        )
    except (TypeError, ValueError):
        return "—"

    hours, remainder = divmod(
        total_seconds,
        3600
    )

    minutes, secs = divmod(
        remainder,
        60
    )

    if hours > 0:
        return (
            f"{hours:02d}:"
            f"{minutes:02d}:"
            f"{secs:02d}"
        )

    return (
        f"{minutes:02d}:"
        f"{secs:02d}"
    )


def _load_timing_history():
    """
    读取历史运行时间。

    每行格式：
    {
        "run_id": "...",
        "requirement_count": 8,
        "elapsed_seconds": 420.5,
        "success": true,
        "source": "live" | "existing_run"
    }
    """

    if not RUN_TIMING_HISTORY_FILE.exists():
        return []

    records = []

    try:
        with RUN_TIMING_HISTORY_FILE.open(
            "r",
            encoding="utf-8"
        ) as file:

            for line in file:

                line = line.strip()

                if not line:
                    continue

                try:
                    item = json.loads(
                        line
                    )
                except json.JSONDecodeError:
                    continue

                if not isinstance(
                    item,
                    dict
                ):
                    continue

                records.append(
                    item
                )

    except OSError:
        return []

    return records


def _append_timing_history(
    record
):
    """追加一条运行时间记录。"""

    try:

        RUN_TIMING_HISTORY_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with RUN_TIMING_HISTORY_FILE.open(
            "a",
            encoding="utf-8"
        ) as file:

            file.write(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    default=str
                )
                + "\n"
            )

    except OSError:
        # 时间历史写入失败不影响主 Pipeline。
        pass


def _infer_requirement_count_from_final_excel(
    excel_path
):
    """
    从已有 UAT_Final.xlsx 中统计唯一 Requirement ID。

    用于把之前已经完成的运行自动变成时间估算基线，
    不要求用户手工输入“8 条用了几分钟”。
    """

    excel_path = Path(
        excel_path
    )

    if not excel_path.exists():
        return 0

    workbook = load_workbook(
        excel_path,
        read_only=True,
        data_only=True
    )

    try:

        for worksheet in workbook.worksheets:

            if worksheet.max_row < 2:
                continue

            rows = worksheet.iter_rows(
                values_only=True
            )

            try:
                headers = next(
                    rows
                )
            except StopIteration:
                continue

            normalized_headers = [
                (
                    str(value).strip().lower()
                    if value is not None
                    else ""
                )
                for value in headers
            ]

            aliases = {
                "requirement id",
                "requirement_id",
                "关联需求",
                "related requirement",
            }

            requirement_column_index = None

            for index, header in enumerate(
                normalized_headers
            ):

                if header in aliases:
                    requirement_column_index = index
                    break

            if requirement_column_index is None:
                continue

            requirement_ids = set()

            for row in rows:

                if (
                    requirement_column_index
                    >= len(row)
                ):
                    continue

                value = row[
                    requirement_column_index
                ]

                requirement_id = (
                    str(value).strip()
                    if value is not None
                    else ""
                )

                if requirement_id:
                    requirement_ids.add(
                        requirement_id
                    )

            if requirement_ids:
                return len(
                    requirement_ids
                )

    finally:
        workbook.close()

    return 0


def _bootstrap_timing_history_from_existing_runs():
    """
    自动扫描已有成功 run：

    run_id 文件夹名 = ai_main.py 创建时间
    UAT_Final.xlsx mtime = 接近 Pipeline 完成时间

    因此可用：
        Final Excel 修改时间 - run_id 开始时间

    近似恢复旧运行的总耗时。

    这让刚刚完成的 8 Requirement 成功运行，
    即使当时 app.py 还没记录 elapsed_seconds，
    也可以作为后续预估的初始基线。
    """

    existing_records = (
        _load_timing_history()
    )

    known_run_ids = {
        str(
            record.get(
                "run_id",
                ""
            )
        )
        for record in existing_records
    }

    if not RUNS_DIR.exists():
        return

    for run_dir in sorted(
        RUNS_DIR.iterdir()
    ):

        if not run_dir.is_dir():
            continue

        run_id = (
            run_dir.name
        )

        if run_id in known_run_ids:
            continue

        try:
            started_at = datetime.strptime(
                run_id,
                "%Y%m%d_%H%M%S"
            )
        except ValueError:
            continue

        final_excel = (
            run_dir
            / "UAT_Final.xlsx"
        )

        if not final_excel.exists():
            continue

        requirement_count = (
            _infer_requirement_count_from_final_excel(
                final_excel
            )
        )

        if requirement_count <= 0:
            continue

        # Windows 本机环境下，run_id 与文件 mtime 都使用本地时间。
        finished_at = datetime.fromtimestamp(
            final_excel.stat().st_mtime
        )

        elapsed_seconds = (
            finished_at
            - started_at
        ).total_seconds()

        # 防止异常文件时间污染估算。
        if not (
            5
            <= elapsed_seconds
            <= 4 * 60 * 60
        ):
            continue

        _append_timing_history({
            "run_id": run_id,
            "requirement_count": (
                requirement_count
            ),
            "elapsed_seconds": round(
                elapsed_seconds,
                2
            ),
            "success": True,
            "source": "existing_run",
            "timing_profile_version": "legacy-bootstrap",
            "recorded_at": (
                datetime.now()
                .astimezone()
                .isoformat()
            ),
        })


def _positive_float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number if number > 0 else None


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None

    return number if number > 0 else None


def _median_or_none(values):
    cleaned = [
        float(value)
        for value in values
        if _positive_float(value) is not None
    ]

    if not cleaned:
        return None

    return float(statistics.median(cleaned))


def _round_duration_up(
    seconds,
    step_seconds=30
):
    """把预测值向上取整到固定秒数，避免展示过度精确。"""

    value = _positive_float(seconds)

    if value is None:
        return None

    step_seconds = max(
        1,
        int(step_seconds)
    )

    return float(
        (
            int(value)
            + step_seconds
            - 1
        )
        // step_seconds
        * step_seconds
    )


def _format_duration_range(
    lower_seconds,
    upper_seconds
):
    """格式化为 08:30 - 14:00。"""

    if (
        _positive_float(lower_seconds) is None
        or
        _positive_float(upper_seconds) is None
    ):
        return "—"

    lower = min(
        float(lower_seconds),
        float(upper_seconds)
    )

    upper = max(
        float(lower_seconds),
        float(upper_seconds)
    )

    return (
        f"{_format_duration(lower)}"
        " - "
        f"{_format_duration(upper)}"
    )


def _build_runtime_range(
    estimate_seconds,
    estimate_mode
):
    """
    根据预测模式生成保守时间范围。

    stage_history:
        当前 Profile 的 Stage 样本已经足够，范围较窄。

    profile_total_history:
        当前 Profile 有同规模总耗时历史，但 Stage 样本不足。

    legacy_total_history:
        当前 Profile 样本不足，只能使用旧历史 / 最近邻作为基线，
        因此给出更宽的上界，覆盖 AI 响应波动。
    """

    estimate = _positive_float(
        estimate_seconds
    )

    if estimate is None:
        return None, None

    lower_factor, upper_factor = (
        RUNTIME_RANGE_FACTORS.get(
            estimate_mode,
            RUNTIME_RANGE_FACTORS[
                "legacy_total_history"
            ]
        )
    )

    lower = _round_duration_up(
        estimate * lower_factor
    )

    upper = _round_duration_up(
        estimate * upper_factor
    )

    # 至少保留 2 分钟宽度，避免 AI 流程被展示成“精确到几十秒”。
    if (
        lower is not None
        and upper is not None
        and upper - lower < 120
    ):
        upper = _round_duration_up(
            lower + 120
        )

    return lower, upper


def _estimate_total_runtime_legacy(
    requirement_count,
    successful_records
):
    """旧版总耗时估算，作为没有 Stage 历史时的兼容兜底。"""

    same_count_records = [
        record
        for record in successful_records
        if record["requirement_count"] == requirement_count
    ]

    if same_count_records:
        recent_same_count = same_count_records[-5:]
        estimate = statistics.median([
            record["elapsed_seconds"]
            for record in recent_same_count
        ])

        return (
            float(estimate),
            (
                f"按最近 {len(recent_same_count)} 次 "
                f"{requirement_count} 条 Requirement "
                "成功运行的总耗时中位数估算"
            )
        )

    nearest = min(
        successful_records,
        key=lambda record: abs(
            record["requirement_count"] - requirement_count
        )
    )

    estimate = (
        nearest["elapsed_seconds"]
        * requirement_count
        / nearest["requirement_count"]
    )

    return (
        float(estimate),
        (
            "按最近邻总耗时估算："
            f"{nearest['requirement_count']} 条 Requirement "
            f"实际 {_format_duration(nearest['elapsed_seconds'])}"
        )
    )


def _runtime_complexity_adjustment(
    requirement_count,
    complexity_units=None,
    initial_batch_count=None,
    generation_batch_attempts=None,
    generation_split_count=None,
    generator_timeout_retry_count=None,
    baseline_complexity_density=1.0,
    baseline_batch_count=1.0,
):
    """
    把新版 Adaptive Generation 的真实工作量加入总耗时估算。

    只影响网页时间预测，不改变 Pipeline、Timeout、Batch、Reviewer
    或任何生成逻辑。

    调整依据：
    - complexity_units / Requirement 数量；
    - 初始 Batch 数；
    - 运行中实际 Batch Attempt；
    - Recursive Split 次数；
    - Generator Timeout Recovery 次数。

    历史样本已有 complexity / batch 信息时，使用相对历史基线，
    避免重复放大；旧历史没有这些字段时，以 1.0 作为保守基线。
    """

    try:
        req_count = max(
            1,
            int(requirement_count or 1)
        )
    except (TypeError, ValueError):
        req_count = 1

    complexity_value = _positive_int(
        complexity_units
    )

    batch_count = _positive_int(
        initial_batch_count
    ) or 1

    batch_attempts = _positive_int(
        generation_batch_attempts
    ) or batch_count

    split_count = max(
        0,
        int(generation_split_count or 0)
    )

    timeout_retries = max(
        0,
        int(generator_timeout_retry_count or 0)
    )

    if complexity_value is not None:
        complexity_density = max(
            1.0,
            complexity_value / req_count
        )
    else:
        complexity_density = 1.0

    baseline_density = max(
        1.0,
        float(
            baseline_complexity_density
            or 1.0
        )
    )

    relative_density = max(
        1.0,
        complexity_density
        / baseline_density
    )

    baseline_batches = max(
        1.0,
        float(
            baseline_batch_count
            or 1.0
        )
    )

    relative_batches = max(
        1.0,
        batch_count
        / baseline_batches
    )

    # Complexity 主要增加 Generator 工作量；Batch 增加顺序调用开销。
    complexity_factor = 1.0 + min(
        1.40,
        max(
            0.0,
            relative_density - 1.0
        ) * 0.35
    )

    batch_factor = 1.0 + min(
        0.45,
        max(
            0.0,
            relative_batches - 1.0
        ) * 0.10
    )

    extra_batch_attempts = max(
        0,
        batch_attempts - batch_count
    )

    recovery_factor = 1.0 + min(
        0.75,
        (
            extra_batch_attempts * 0.07
            + split_count * 0.10
            + timeout_retries * 0.12
        )
    )

    generator_factor = min(
        2.75,
        complexity_factor
        * batch_factor
        * recovery_factor
    )

    # 总耗时不全部由 Generator 构成，因此只把 Generator 增量的
    # 一部分传播到总耗时中心值。
    total_factor = 1.0 + (
        generator_factor - 1.0
    ) * 0.55

    has_adaptive_signal = bool(
        complexity_value is not None
        or batch_count > 1
        or batch_attempts > batch_count
        or split_count > 0
        or timeout_retries > 0
    )

    detail = (
        f"Complexity Units={complexity_value or req_count}"
        f"（density={complexity_density:.2f}）"
        f"，Initial Batches={batch_count}"
        f"，Batch Attempts={batch_attempts}"
        f"，Recursive Splits={split_count}"
        f"，Generator Timeout Recovery={timeout_retries}"
    )

    return {
        "generator_factor": float(generator_factor),
        "total_factor": float(total_factor),
        "has_adaptive_signal": has_adaptive_signal,
        "detail": detail,
    }


def _estimate_total_runtime(
    requirement_count,
    test_case_count=None,
    review_attempts=None,
    rewrite_count=None,
    repair_batch_count=None,
    complexity_units=None,
    complexity_level=None,
    initial_batch_count=None,
    generation_batch_attempts=None,
    generation_split_count=None,
    generator_timeout_retry_count=None,
):
    """
    返回：
        estimate_seconds,
        estimate_basis,
        estimate_mode

    预测模式：
    - stage_history:
        当前 Timing Profile 已有足够 Stage 样本。
    - profile_total_history:
        当前 Profile Stage 样本不足，但已有同 Profile 总耗时历史。
    - legacy_total_history:
        当前 Profile 历史不足，使用旧历史总耗时保守兜底。

    Stage 模型：
    - Requirement Extraction：按 Requirement Count
    - Generator：Requirement Count + Complexity Units + Adaptive Batch / Split
    - Reviewer：按 Test Case Count × Review Attempt
    - Selective Repair：优先按 Repair Batch Count（每批最多 5 条 Rewrite）
    - Other：Python Quality / Coverage / Traceability / Excel 等固定开销
    """

    try:
        requirement_count = int(
            requirement_count
        )
    except (TypeError, ValueError):
        return None, "", "legacy_total_history"

    if requirement_count <= 0:
        return None, "", "legacy_total_history"

    _uat_bootstrap_timing_when_needed()
    successful_records = []

    for record in _load_timing_history():
        if not bool(
            record.get(
                "success",
                False
            )
        ):
            continue

        count = _positive_int(
            record.get(
                "requirement_count"
            )
        )

        elapsed = _positive_float(
            record.get(
                "elapsed_seconds"
            )
        )

        if (
            count is None
            or elapsed is None
        ):
            continue

        successful_records.append({
            **record,
            "requirement_count": count,
            "elapsed_seconds": elapsed,
        })

    if not successful_records:
        return None, "", "legacy_total_history"

    current_profile_records = [
        record
        for record in successful_records
        if str(
            record.get(
                "timing_profile_version",
                ""
            )
        ).strip()
        == RUNTIME_ESTIMATION_PROFILE_VERSION
    ]

    current_profile_same_count = [
        record
        for record in current_profile_records
        if record["requirement_count"] == requirement_count
    ]

    stage_records = [
        record
        for record in current_profile_records
        if isinstance(
            record.get(
                "stage_seconds"
            ),
            dict
        )
        and any(
            _positive_float(value) is not None
            for value in record.get(
                "stage_seconds",
                {}
            ).values()
        )
    ]

    recent_stage_records = (
        stage_records[-12:]
    )

    extraction_rates = []
    generator_rates = []
    case_per_requirement = []
    reviewer_rates = []
    repair_rates = []
    repair_batch_rates = []
    other_seconds_samples = []
    review_attempt_samples = []
    rewrite_rate_samples = []

    for record in recent_stage_records:
        req_count = _positive_int(
            record.get(
                "requirement_count"
            )
        )

        stages = record.get(
            "stage_seconds",
            {}
        )

        if req_count is None:
            continue

        extraction_seconds = (
            _positive_float(
                stages.get(
                    "requirement_extraction"
                )
            )
        )

        generator_seconds = (
            _positive_float(
                stages.get(
                    "generator"
                )
            )
        )

        if extraction_seconds is not None:
            extraction_rates.append(
                extraction_seconds
                / req_count
            )

        if generator_seconds is not None:
            generator_rates.append(
                generator_seconds
                / req_count
            )

        historical_case_count = (
            _positive_int(
                record.get(
                    "initial_test_case_count"
                )
            )
        )

        if historical_case_count is not None:
            case_per_requirement.append(
                historical_case_count
                / req_count
            )

        historical_review_attempts = (
            _positive_int(
                record.get(
                    "review_attempts"
                )
            )
            or 1
        )

        review_attempt_samples.append(
            historical_review_attempts
        )

        reviewer_seconds = (
            _positive_float(
                stages.get(
                    "reviewer"
                )
            )
        )

        if (
            reviewer_seconds is not None
            and historical_case_count is not None
        ):
            historical_reviewer_workload = (
                _positive_int(
                    record.get(
                        "reviewer_workload_count"
                    )
                )
                or (
                    historical_case_count
                    * historical_review_attempts
                )
            )

            reviewer_rates.append(
                reviewer_seconds
                / historical_reviewer_workload
            )

        historical_rewrite_count = max(
            0,
            int(
                record.get(
                    "rewrite_count",
                    0
                )
                or 0
            )
        )

        if historical_case_count is not None:
            rewrite_rate_samples.append(
                historical_rewrite_count
                / historical_case_count
            )

        repair_seconds = (
            _positive_float(
                stages.get(
                    "selective_repair"
                )
            )
        )

        if (
            repair_seconds is not None
            and historical_rewrite_count > 0
        ):
            # 兼容旧历史：仍保留 per-rewrite rate。
            repair_rates.append(
                repair_seconds
                / historical_rewrite_count
            )

            historical_repair_batch_count = max(
                1,
                int(
                    record.get(
                        "repair_batch_count",
                        0
                    )
                    or (
                        historical_rewrite_count
                        + SELECTIVE_REPAIR_BATCH_SIZE
                        - 1
                    )
                    // SELECTIVE_REPAIR_BATCH_SIZE
                )
            )

            repair_batch_rates.append(
                repair_seconds
                / historical_repair_batch_count
            )

        other_seconds = (
            _positive_float(
                stages.get(
                    "other"
                )
            )
        )

        if other_seconds is not None:
            other_seconds_samples.append(
                other_seconds
            )

    extraction_rate = (
        _median_or_none(
            extraction_rates
        )
    )

    generator_rate = (
        _median_or_none(
            generator_rates
        )
    )

    reviewer_rate = (
        _median_or_none(
            reviewer_rates
        )
    )

    repair_rate = (
        _median_or_none(
            repair_rates
        )
    )

    repair_batch_rate = (
        _median_or_none(
            repair_batch_rates
        )
    )

    other_estimate = (
        _median_or_none(
            other_seconds_samples
        )
        or 0.0
    )

    # -----------------------------------------------------
    # 当前 Profile 的关键 Stage 样本不足时：
    # 1) 优先使用同 Profile、同 Requirement 数的总耗时；
    # 2) 否则才使用旧历史 / 最近邻总耗时。
    # -----------------------------------------------------
    enough_stage_samples = (
        len(extraction_rates)
        >= RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES
        and
        len(generator_rates)
        >= RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES
        and
        len(reviewer_rates)
        >= RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES
    )

    if not enough_stage_samples:
        if current_profile_same_count:
            recent_same_count = (
                current_profile_same_count[-5:]
            )

            estimate = statistics.median([
                record[
                    "elapsed_seconds"
                ]
                for record
                in recent_same_count
            ])

            basis = (
                f"Timing Profile={RUNTIME_ESTIMATION_PROFILE_VERSION}；"
                f"当前 Profile 的 Stage 样本不足 "
                f"(Extraction={len(extraction_rates)}, "
                f"Generator={len(generator_rates)}, "
                f"Reviewer={len(reviewer_rates)}；"
                f"启用阈值={RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES})，"
                f"暂按最近 {len(recent_same_count)} 次同 Profile、"
                f"同为 {requirement_count} 条 Requirement 的"
                "成功总耗时中位数估算"
            )

            historical_densities = [
                (
                    float(record.get("complexity_units"))
                    / max(
                        1,
                        int(record["requirement_count"])
                    )
                )
                for record in recent_same_count
                if _positive_float(
                    record.get("complexity_units")
                ) is not None
            ]

            historical_batches = [
                int(record.get("initial_batch_count"))
                for record in recent_same_count
                if _positive_int(
                    record.get("initial_batch_count")
                ) is not None
            ]

            adaptive = _runtime_complexity_adjustment(
                requirement_count=requirement_count,
                complexity_units=complexity_units,
                initial_batch_count=initial_batch_count,
                generation_batch_attempts=(
                    generation_batch_attempts
                ),
                generation_split_count=(
                    generation_split_count
                ),
                generator_timeout_retry_count=(
                    generator_timeout_retry_count
                ),
                baseline_complexity_density=(
                    _median_or_none(
                        historical_densities
                    )
                    or 1.0
                ),
                baseline_batch_count=(
                    _median_or_none(
                        historical_batches
                    )
                    or 1.0
                ),
            )

            estimate = (
                float(estimate)
                * adaptive["total_factor"]
            )

            if adaptive["has_adaptive_signal"]:
                basis += (
                    "；再按当前 Complexity-aware Adaptive Generation "
                    + adaptive["detail"]
                    + f" 调整总耗时中心值×{adaptive['total_factor']:.2f}"
                )

            return (
                float(estimate),
                basis,
                (
                    "complexity_adjusted_fallback"
                    if adaptive["has_adaptive_signal"]
                    else "profile_total_history"
                )
            )

        legacy_estimate, legacy_basis = (
            _estimate_total_runtime_legacy(
                requirement_count=(
                    requirement_count
                ),
                successful_records=(
                    successful_records
                )
            )
        )

        basis = (
            f"Timing Profile={RUNTIME_ESTIMATION_PROFILE_VERSION}；"
            f"当前 Profile 的 Stage 样本不足 "
            f"(Extraction={len(extraction_rates)}, "
            f"Generator={len(generator_rates)}, "
            f"Reviewer={len(reviewer_rates)}；"
            f"启用阈值={RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES})，"
            "暂使用旧历史作为保守总耗时基线："
            + legacy_basis
        )

        adaptive = _runtime_complexity_adjustment(
            requirement_count=requirement_count,
            complexity_units=complexity_units,
            initial_batch_count=initial_batch_count,
            generation_batch_attempts=(
                generation_batch_attempts
            ),
            generation_split_count=(
                generation_split_count
            ),
            generator_timeout_retry_count=(
                generator_timeout_retry_count
            ),
            baseline_complexity_density=1.0,
            baseline_batch_count=1.0,
        )

        adjusted_legacy_estimate = (
            float(legacy_estimate)
            * adaptive["total_factor"]
        )

        if adaptive["has_adaptive_signal"]:
            basis += (
                "；旧历史只作为基础耗时，当前再按 "
                "Complexity-aware Adaptive Generation "
                + adaptive["detail"]
                + f" 调整总耗时中心值×{adaptive['total_factor']:.2f}"
            )

        return (
            adjusted_legacy_estimate,
            basis,
            (
                "complexity_adjusted_fallback"
                if adaptive["has_adaptive_signal"]
                else "legacy_total_history"
            )
        )

    if (
        test_case_count is None
        or int(
            test_case_count
            or 0
        ) <= 0
    ):
        cases_per_req = (
            _median_or_none(
                case_per_requirement
            )
        )

        if cases_per_req is not None:
            estimated_case_count = max(
                1,
                int(
                    round(
                        cases_per_req
                        * requirement_count
                    )
                )
            )
        else:
            estimated_case_count = (
                requirement_count
            )
    else:
        estimated_case_count = int(
            test_case_count
        )

    if (
        review_attempts is None
        or int(
            review_attempts
            or 0
        ) <= 0
    ):
        estimated_review_attempts = max(
            1,
            int(
                round(
                    _median_or_none(
                        review_attempt_samples
                    )
                    or 1
                )
            )
        )
    else:
        estimated_review_attempts = int(
            review_attempts
        )

    if rewrite_count is None:
        rewrite_rate = (
            _median_or_none(
                rewrite_rate_samples
            )
            or 0.0
        )

        estimated_rewrite_count = max(
            0,
            int(
                round(
                    rewrite_rate
                    * estimated_case_count
                )
            )
        )
    else:
        estimated_rewrite_count = max(
            0,
            int(
                rewrite_count
                or 0
            )
        )

    if repair_batch_count is None:
        estimated_repair_batch_count = (
            (
                estimated_rewrite_count
                + SELECTIVE_REPAIR_BATCH_SIZE
                - 1
            )
            // SELECTIVE_REPAIR_BATCH_SIZE
            if estimated_rewrite_count > 0
            else 0
        )
    else:
        estimated_repair_batch_count = max(
            0,
            int(
                repair_batch_count
                or 0
            )
        )

    extraction_estimate = (
        extraction_rate
        * requirement_count
    )

    historical_complexity_densities = [
        (
            float(record.get("complexity_units"))
            / max(
                1,
                int(record["requirement_count"])
            )
        )
        for record in recent_stage_records
        if (
            _positive_float(
                record.get("complexity_units")
            ) is not None
            and _positive_int(
                record.get("requirement_count")
            ) is not None
        )
    ]

    historical_initial_batches = [
        int(record.get("initial_batch_count"))
        for record in recent_stage_records
        if _positive_int(
            record.get("initial_batch_count")
        ) is not None
    ]

    adaptive = _runtime_complexity_adjustment(
        requirement_count=requirement_count,
        complexity_units=complexity_units,
        initial_batch_count=initial_batch_count,
        generation_batch_attempts=(
            generation_batch_attempts
        ),
        generation_split_count=(
            generation_split_count
        ),
        generator_timeout_retry_count=(
            generator_timeout_retry_count
        ),
        baseline_complexity_density=(
            _median_or_none(
                historical_complexity_densities
            )
            or 1.0
        ),
        baseline_batch_count=(
            _median_or_none(
                historical_initial_batches
            )
            or 1.0
        ),
    )

    generator_estimate = (
        generator_rate
        * requirement_count
        * adaptive["generator_factor"]
    )

    estimated_delta_changed_count = min(
        estimated_case_count,
        max(
            1,
            estimated_rewrite_count
        )
    )

    estimated_delta_workload = max(
        1,
        estimated_delta_changed_count
        + (
            max(
                0,
                estimated_case_count
                - estimated_delta_changed_count
            )
            + 4
        )
        // 5
    )

    estimated_reviewer_workload = (
        estimated_case_count
        + max(
            0,
            estimated_review_attempts - 1
        )
        * estimated_delta_workload
    )

    reviewer_estimate = (
        reviewer_rate
        * estimated_reviewer_workload
    )

    repair_estimate = 0.0

    if (
        repair_batch_rate is not None
        and estimated_repair_batch_count > 0
    ):
        repair_estimate = (
            repair_batch_rate
            * estimated_repair_batch_count
        )
    elif (
        repair_rate is not None
        and estimated_rewrite_count > 0
    ):
        # 兼容还没有 Batch Repair 历史的情况。
        repair_estimate = (
            repair_rate
            * estimated_rewrite_count
        )

    estimate = (
        extraction_estimate
        + generator_estimate
        + reviewer_estimate
        + repair_estimate
        + other_estimate
    )

    basis = (
        f"Timing Profile={RUNTIME_ESTIMATION_PROFILE_VERSION}；"
        "按当前 Profile Stage 历史估算："
        f"Requirement Extraction≈{_format_duration(extraction_estimate)}，"
        f"Generator≈{_format_duration(generator_estimate)}，"
        f"Reviewer≈{_format_duration(reviewer_estimate)} "
        f"(Full={estimated_case_count} workload，"
        f"Review Attempts={estimated_review_attempts}，"
        f"Delta≈{estimated_delta_workload} workload/attempt)，"
        f"Selective Repair≈{_format_duration(repair_estimate)} "
        f"({estimated_rewrite_count} Rewrite / "
        f"{estimated_repair_batch_count} Batch)，"
        f"Other≈{_format_duration(other_estimate)}；"
        f"Stage 样本：Extraction={len(extraction_rates)}，"
        f"Generator={len(generator_rates)}，"
        f"Reviewer={len(reviewer_rates)}"
    )

    if adaptive["has_adaptive_signal"]:
        complexity_label = str(
            complexity_level
            or "UNKNOWN"
        ).strip()

        basis += (
            "；当前 Adaptive Generator："
            f"Complexity={complexity_label}，"
            + adaptive["detail"]
            + f"，Generator Stage 调整×{adaptive['generator_factor']:.2f}"
        )

    return (
        float(estimate),
        basis,
        (
            "complexity_stage_history"
            if adaptive["has_adaptive_signal"]
            else "stage_history"
        )
    )


def _iter_process_output(
    process,
    on_wait=None,
    poll_interval=0.5
):
    """
    非阻塞地读取子进程 stdout。

    原来的：
        for line in process.stdout

    在 CodeBuddy 几分钟没有输出时会一直阻塞，
    页面上的“已进行时间”也无法刷新。

    现在：
    - 后台线程负责读取 stdout
    - 主线程每 poll_interval 秒醒来一次
    - 即使 CodeBuddy 没有新日志，也能刷新计时器
    """

    # A detached supervisor writes logs to disk. Tail that file without
    # requiring Streamlit to own ai_main.py's stdout pipe. If the browser
    # disconnects, the supervisor and ai_main.py keep running normally.
    log_path = getattr(process, "_uat_job_log_path", None)
    if log_path is not None:
        leftover = ""
        with Path(log_path).open("r", encoding="utf-8", errors="replace") as output:
            while True:
                chunk = output.read()
                if chunk:
                    leftover += chunk
                    pieces = leftover.splitlines(keepends=True)
                    leftover = ""
                    for piece in pieces:
                        if piece.endswith(("\n", "\r")):
                            yield piece
                        else:
                            leftover = piece
                if on_wait is not None:
                    on_wait()
                if process.poll() is not None:
                    chunk = output.read()
                    if chunk:
                        leftover += chunk
                    if leftover:
                        yield leftover
                    break
                time.sleep(poll_interval)
        return

    if process.stdout is None:
        return

    output_queue = queue.Queue()
    sentinel = object()

    def _reader():

        try:
            for raw_line in process.stdout:
                output_queue.put(
                    raw_line
                )
        finally:
            output_queue.put(
                sentinel
            )

    reader_thread = threading.Thread(
        target=_reader,
        daemon=True
    )

    reader_thread.start()

    reader_finished = False

    while True:

        try:
            item = output_queue.get(
                timeout=poll_interval
            )

        except queue.Empty:

            if on_wait is not None:
                on_wait()

            if (
                reader_finished
                and
                process.poll()
                is not None
            ):
                break

            continue

        if item is sentinel:

            reader_finished = True

            if (
                process.poll()
                is not None
                and
                output_queue.empty()
            ):
                break

            continue

        if on_wait is not None:
            on_wait()

        yield item


# Bootstrap old timings on demand, when the first actual estimate is made.
# Historical UI toggles/selections must not open old Excel workbooks.
def _uat_bootstrap_timing_when_needed():
    last = st.session_state.get('_uat_timing_bootstrap_at')
    now = time.monotonic()
    if last is not None and now - last < 180:
        return
    _bootstrap_timing_history_from_existing_runs()
    st.session_state['_uat_timing_bootstrap_at'] = now


# =========================================================
# 页面标题
# =========================================================

_uat_ui_english = st.session_state.get("ui_language", "中文") == "English"
st.markdown(
    '<div class="uat-section-kicker">BANKING EXTENSION · UAT QUALITY WORKSPACE</div>',
    unsafe_allow_html=True,
)
st.title("AI-UAT 智能测试工作台" if not _uat_ui_english else "AI-UAT Quality Workspace")
st.markdown(
    '<div class="uat-workspace-intro">'
    '<p class="uat-workspace-subtitle">'
    + ('面向银行多业务场景，依据业务需求生成可追溯、可审核的 UAT 测试案例。'
       '保留原有 UAT 生成与质量审核流程；BANK_V1 可增强银行风险场景识别、测试规划与证据核验。'
       if not _uat_ui_english else
       'Generate traceable, reviewable UAT cases for different banking workflows. '
       'The existing UAT generation and quality-review pipeline remains available; '
       'BANK_V1 optionally enhances banking risk scenarios, test planning, and evidence checks.')
    + '</p></div>', unsafe_allow_html=True,
)
st.markdown(
    '<div class="uat-feature-chips">'
    + ('<span class="uat-feature-chip">✓ <strong>标准 UAT</strong> 生成流程</span>'
       '<span class="uat-feature-chip">🏦 <strong>BANK_V1</strong> 银行专项风险增强</span>'
       '<span class="uat-feature-chip">🧭 <strong>原始业务需求</strong> 优先</span>'
       '<span class="uat-feature-chip">📁 <strong>独立运行记录</strong> 与追溯</span>'
       if not _uat_ui_english else
       '<span class="uat-feature-chip">✓ Standard UAT workflow</span>'
       '<span class="uat-feature-chip">🏦 BANK_V1 banking risk extension</span>'
       '<span class="uat-feature-chip">🧭 Original requirements first</span>'
       '<span class="uat-feature-chip">📁 Isolated run history & traceability</span>')
    + '</div>', unsafe_allow_html=True,
)
st.markdown(
    '<div class="uat-steps">'
    + ('<div class="uat-step"><span class="uat-step-num">01</span><span class="uat-step-label">上传与配置</span></div>'
       '<div class="uat-step"><span class="uat-step-num">02</span><span class="uat-step-label">AI 分阶段生成</span></div>'
       '<div class="uat-step"><span class="uat-step-num">03</span><span class="uat-step-label">质量检查与人工审核</span></div>'
       '<div class="uat-step"><span class="uat-step-num">04</span><span class="uat-step-label">追溯、Excel 与历史</span></div>'
       if not _uat_ui_english else
       '<div class="uat-step"><span class="uat-step-num">01</span><span class="uat-step-label">Upload & configure</span></div>'
       '<div class="uat-step"><span class="uat-step-num">02</span><span class="uat-step-label">AI generation</span></div>'
       '<div class="uat-step"><span class="uat-step-num">03</span><span class="uat-step-label">Quality & review</span></div>'
       '<div class="uat-step"><span class="uat-step-num">04</span><span class="uat-step-label">Traceability & export</span></div>')
    + '</div>', unsafe_allow_html=True,
)
st.markdown(
    ('<nav class="uat-quicknav">'
     '<a href="#uat-create">✦ 需求与模型配置</a>'
     '<a href="#uat-results">▥ 生成结果与审核</a>'
     '<a href="#uat-history">◷ 历史与 AI 助手</a>'
     '</nav>' if not _uat_ui_english else
     '<nav class="uat-quicknav">'
     '<a href="#uat-create">✦ Generate</a>'
     '<a href="#uat-results">▥ Results & review</a>'
     '<a href="#uat-history">◷ History & assistant</a>'
     '</nav>'), unsafe_allow_html=True,
)
# The model selected in the existing sidebar is not changed by this label.
st.caption(
    ("当前模型：" if not _uat_ui_english else "Selected model: ")
    + str(selected_generation_model)
    + (" · 调用方式：" if not _uat_ui_english else " · Backend: ")
    + ("Direct API" if selected_backend == "direct_api" else "CodeBuddy CLI")
)
with st.expander(
    "🧭 查看完整流程与银行专项能力说明" if not _uat_ui_english
    else "🧭 Full workflow & banking extension details",
    expanded=False,
):
    # Keep all original pipeline stages and their order, with no missing details.
    st.write(
        ui_t("上传业务需求文档后，系统将自动完成："
        "文档解析 → Python Requirement 初步提取 → "
        "AI Requirement Extraction Agent 自动进行语义增强 → "
        "Python Requirement 校验 → "
        "Generator Agent 批量生成 UAT → "
        "Python 确定性质量检查 → "
        "Reviewer Agent 整体语义审查 → "
        "Batch Selective Repair（5 条 Rewrite / 次；Delete=Python；Manual=记录）→ "
        "必要时 Delta Review → "
        "Coverage、Traceability 与 Excel 输出。")
    )
    st.markdown(
        "**BANK_V1（可选）**：以原始 Requirement 为事实依据，银行虚构知识库仅提供风险提示；"
        "Scenario Planner 规划场景，ReAct 可按模型单独开启；"
        "Validator 独立报告证据与覆盖检查。风险召回率需要人工审核的 Gold Standard，"
        "只在 Evaluation 中计算，不会因生成成功而自动认定为 100%。"
        if not _uat_ui_english else
        "**Optional BANK_V1** uses source requirements as the authority and a synthetic, "
        "non-official bank catalogue as risk hints. Scenario Planner, optional model-scoped ReAct, "
        "and Validator provide additional checks. Gold-standard risk recall is evaluated "
        "separately; generation success is not 100% risk recall."
    )


# =========================================================
# Session State
#
# Streamlit 每次点击按钮、下载文件或页面重新运行时，
# 都会从头执行 app.py。
#
# 如果处理进度和结果只存在于 button 的 if 代码块中，
# 下一次 rerun 时这些临时组件就会消失。
#
# 因此把“最近一次任务结果”保存到 session_state，
# 这样任务结束后即使页面 rerun，
# 完成摘要仍会保留。
# =========================================================

if "last_run_summary" not in st.session_state:
    st.session_state.last_run_summary = None

if "last_run_logs" not in st.session_state:
    st.session_state.last_run_logs = []

if "last_run_status" not in st.session_state:
    st.session_state.last_run_status = None

if "last_failed_run_id" not in st.session_state:
    st.session_state.last_failed_run_id = ""

if "last_failed_input_path" not in st.session_state:
    st.session_state.last_failed_input_path = ""

if "last_failed_enhanced_path" not in st.session_state:
    st.session_state.last_failed_enhanced_path = ""

if "last_uat_rows" not in st.session_state:
    st.session_state.last_uat_rows = []

if "last_uat_headers" not in st.session_state:
    st.session_state.last_uat_headers = []

# 人工审核工作台当前数据。
# 与 last_uat_rows 分开，避免编辑后覆盖 AI Final 原始结果。
if "review_uat_rows" not in st.session_state:
    st.session_state.review_uat_rows = []

if "review_editor_version" not in st.session_state:
    st.session_state.review_editor_version = 0

if "last_saved_review_version" not in st.session_state:
    st.session_state.last_saved_review_version = ""

if "last_saved_review_hash" not in st.session_state:
    st.session_state.last_saved_review_hash = ""

if "last_saved_review_run_id" not in st.session_state:
    st.session_state.last_saved_review_run_id = ""

if "review_baseline_rows" not in st.session_state:
    st.session_state.review_baseline_rows = []

if "review_baseline_run_id" not in st.session_state:
    st.session_state.review_baseline_run_id = ""

if "confirmed_excel_path" not in st.session_state:
    st.session_state.confirmed_excel_path = ""

if "demo_mode" not in st.session_state:
    st.session_state.demo_mode = False

# 本次运行的完整 Requirement ID 基线。
# 人工删除 Test Case 后仍需要保留它，
# 才能正确识别“未覆盖 Requirement”。
if "review_requirement_ids" not in st.session_state:
    st.session_state.review_requirement_ids = []

if "last_regenerated_case_id" not in st.session_state:
    st.session_state.last_regenerated_case_id = ""

if "show_manual_case_form" not in st.session_state:
    st.session_state.show_manual_case_form = False

if "show_regeneration_panel" not in st.session_state:
    st.session_state.show_regeneration_panel = False

if "last_review_status_reset_case_id" not in st.session_state:
    st.session_state.last_review_status_reset_case_id = ""



def _build_demo_rows():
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
    if st.session_state.get("ui_language") == "English":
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



def _demo_cases_display_by_language(language):
    # Only built-in demo fixtures are translated. AI-generated cases are never rewritten.
    _cases = _build_demo_rows()
    if language == st.session_state.get("ui_language"):
        return _cases
    # The demo fixture builds from Chinese originals, optionally substituting English by UI state.
    # Use the fixed language-independent English text below for display, without changing session state.
    _english = [
        "Visitor submits a booking with complete information",
        "Visitor submits a booking without a required field",
        "Employee views their own booking records",
        "Employee attempts to view another employee's booking records",
        "Receptionist views today's bookings",
        "Visitor completes check-in upon arrival",
    ]
    if language == "English":
        for _row, _scene in zip(_cases, _english):
            _row["Scenario"] = _scene
    else:
        _chinese = [
            "访客填写完整预约信息后提交预约", "缺少必填信息时提交预约",
            "员工查看本人发起的预约记录", "员工尝试查看其他员工的预约记录",
            "前台查看当天预约记录", "访客到达后完成入场登记",
        ]
        for _row, _scene in zip(_cases, _chinese):
            _row["Scenario"] = _scene
    return _cases

def _start_demo_mode():
    """
    直接注入模拟数据，不运行 ai_main.py。
    """

    # Every Demo starts a distinct Run; its chat memory cannot leak into
    # another Demo or real run. Existing history is never deleted.
    from uuid import uuid4
    demo_run_id = "demo_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid4().hex[:8]
    demo_dir = RUNS_DIR / demo_run_id
    demo_dir.mkdir(parents=True, exist_ok=False)
    demo_rows = _build_demo_rows()
    (demo_dir / "experiment_config.json").write_text(
        json.dumps({"run_id": demo_run_id, "demo_mode": True,
                    "model": "demo-local", "generator_prompt_version": "DEMO"},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    # Only built-in synthetic Test Cases; no AI generation or scoring.
    (demo_dir / "UAT_Final.xlsx").write_bytes(
        _rows_to_excel_bytes(demo_rows, sheet_title="Demo Final"))

    _uat_clear_active_workspace(_UAT_PROJECT_ROOT)
    _uat_clear_active_job(_UAT_PROJECT_ROOT)
    st.session_state["_uat_workspace_suspended"] = False
    st.session_state["_uat_workspace_restored"] = ""
    st.session_state["_uat_review_initialized"] = True
    st.session_state.demo_mode = True
    st.session_state.last_run_status = "success"
    st.session_state.last_run_logs = [
        "[DEMO] 网页快速测试模式：未调用 CodeBuddy / LangGraph。",
        "[DEMO] 已载入 3 条 Requirement / 6 条 Test Case。",
    ]

    st.session_state.last_run_summary = {
        "pipeline_completed": True,
        "run_id": demo_run_id,
        "input_file": "DEMO_网页快速测试数据",
        "requirement_count": 3,
        "requirement_ids": [
            "REQ-001",
            "REQ-002",
            "REQ-003",
        ],
        "initial_test_case_count": 6,
        "final_test_case_count": 6,
        "graph_execution_status": "COMPLETED",
        "graph_status": "DEMO",
        "final_pipeline_status": "PASS",
        "initial_coverage_rate": 100.0,
        "final_coverage_rate": 100.0,
        "python_quality_pass": 6,
        "python_quality_fail": 0,
        "reviewer_status": "DEMO",
        "review_attempts": 0,
        "repair_count": 0,
        "repair_batch_count": 0,
        "deleted_count": 0,
        "deleted_ids": [],
        "manual_review_ids": [],
        "semantic_issue_count": 0,
        "executed_rewrite_count": 0,
        "ai_call_total": 0,
        "ai_call_source_counts": {},
        "requirement_gaps": [],
        "duplicate_findings": [],
        "rewrite_targets": [],
        "delete_targets": [],
        "manual_targets": [],
        "run_output_dir": str(
            demo_dir.relative_to(PROJECT_ROOT)
        ),
        "initial_excel_file": "",
        "final_excel_file": str((demo_dir / "UAT_Final.xlsx").relative_to(PROJECT_ROOT)),
        "document_parsed": False,
        "python_requirement_extraction_completed": False,
        "ai_requirement_extraction_completed": False,
        "requirement_validation_completed": False,
        "generator_completed": False,
        "python_quality_completed": False,
        "reviewer_completed": False,
        "coverage_completed": True,
        "traceability_completed": True,
        "initial_excel_completed": False,
        "final_excel_completed": True,
        "demo_mode": True,
    }

    st.session_state.last_uat_headers = [
        key
        for key in demo_rows[0].keys()
        if key != "_选择"
    ]

    st.session_state.last_uat_rows = [
        {
            key: value
            for key, value in row.items()
            if key != "_选择"
        }
        for row in demo_rows
    ]

    st.session_state.review_uat_rows = [
        dict(row)
        for row in demo_rows
    ]

    st.session_state.review_requirement_ids = [
        "REQ-001",
        "REQ-002",
        "REQ-003",
    ]

    st.session_state.review_editor_version += 1
    st.session_state.last_saved_review_version = ""
    st.session_state.last_saved_review_hash = ""
    st.session_state.last_saved_review_run_id = ""
    st.session_state.review_baseline_rows = []
    st.session_state.review_baseline_run_id = ""
    st.session_state.confirmed_excel_path = ""
    st.session_state.last_regenerated_case_id = ""
    st.session_state.show_manual_case_form = False
    st.session_state.show_regeneration_panel = False
    st.session_state.last_review_status_reset_case_id = ""
    # The original completed Demo page is recoverable with its own Run.
    _uat_capture_generation_safely(st.session_state.last_run_summary,
                                     st.session_state.last_run_logs)


def _stop_demo_mode():
    """
    退出 Demo，并清理模拟状态。
    """

    _uat_clear_active_workspace(_UAT_PROJECT_ROOT)
    st.session_state.demo_mode = False
    st.session_state["_uat_workspace_suspended"] = False
    st.session_state["_uat_review_initialized"] = False
    st.session_state.last_run_summary = None
    st.session_state.last_run_logs = []
    st.session_state.last_run_status = None
    st.session_state.last_uat_rows = []
    st.session_state.last_uat_headers = []
    st.session_state.review_uat_rows = []
    st.session_state.review_requirement_ids = []
    st.session_state.review_editor_version += 1
    st.session_state.last_saved_review_version = ""
    st.session_state.last_saved_review_hash = ""
    st.session_state.last_saved_review_run_id = ""
    st.session_state.review_baseline_rows = []
    st.session_state.review_baseline_run_id = ""
    st.session_state.confirmed_excel_path = ""
    st.session_state.last_regenerated_case_id = ""
    st.session_state.show_manual_case_form = False
    st.session_state.show_regeneration_panel = False
    st.session_state.last_review_status_reset_case_id = ""


def _last_log_value(
    lines,
    marker
):
    """
    从日志末尾向前寻找 marker，
    返回 marker 后面的文本。
    """

    for log_line in reversed(lines):

        if marker in log_line:

            return (
                log_line
                .split(
                    marker,
                    1
                )[-1]
                .strip()
            )

    return ""


def _parse_int_value(
    value,
    default=0
):
    match = re.search(
        r"-?\d+",
        str(value)
    )

    if not match:
        return default

    return int(
        match.group(0)
    )


def _parse_float_value(
    value,
    default=0.0
):
    match = re.search(
        r"-?\d+(?:\.\d+)?",
        str(value)
    )

    if not match:
        return default

    return float(
        match.group(0)
    )


def _parse_list_value(
    value
):
    if not value:
        return []

    try:

        parsed = ast.literal_eval(
            value
        )

        if isinstance(
            parsed,
            list
        ):
            return [
                str(item)
                for item in parsed
            ]

    except Exception:
        pass

    return []


def _parse_requirement_gaps_from_logs(
    lines
):
    """
    解析 Generator 输出的 Requirement Gap。

    日志格式：
    [Generator] Requirement Gap:
    REQ-xxx | Full/Partial | reason | Missing: ...
    """

    gaps = []
    seen = set()

    marker = "[Generator] Requirement Gap:"

    for line in lines:

        if marker not in line:
            continue

        body = (
            line.split(
                marker,
                1
            )[-1]
            .strip()
        )

        parts = [
            part.strip()
            for part in body.split("|")
        ]

        if len(parts) < 3:
            continue

        requirement_id = parts[0]
        gap_scope = parts[1]
        reason = parts[2]

        missing_information = ""

        for part in parts[3:]:

            if part.startswith(
                "Missing:"
            ):
                missing_information = (
                    part.split(
                        "Missing:",
                        1
                    )[-1]
                    .strip()
                )

        key = (
            requirement_id,
            gap_scope,
            reason,
            missing_information
        )

        if key in seen:
            continue

        seen.add(
            key
        )

        gaps.append({
            "requirement_id": requirement_id,
            "gap_scope": gap_scope,
            "reason": reason,
            "missing_information": missing_information,
        })

    return gaps


def _parse_duplicate_findings_from_logs(
    lines
):
    """
    从 Reviewer / Review History 日志中提取
    Duplicate / Similar 类问题。

    这里只用于网页展示，不改变 Reviewer 的判定结果。
    """

    findings = []
    seen = set()
    last_finding = None

    for line in lines:
        stripped = str(line).strip()
        if stripped.startswith(("Description:", "Suggestion:")) and last_finding is not None:
            extra = stripped.split(':', 1)[1].strip()
            if extra and extra not in last_finding['detail']:
                last_finding['detail'] = (last_finding['detail'] + ' | ' + stripped).strip(' |')
            continue
        last_finding = None

        lowered = line.lower()

        if (
            "duplicate" not in lowered
            and
            "similar" not in lowered
        ):
            continue

        if "issue:" not in lowered:
            continue

        body = (
            line.split(
                "Issue:",
                1
            )[-1]
            .strip()
        )

        parts = [
            part.strip()
            for part in body.split("|")
        ]

        requirement_id = (
            parts[0]
            if len(parts) >= 1
            else ""
        )

        test_case_id = (
            parts[1]
            if len(parts) >= 2
            else ""
        )

        issue_type = (
            parts[2]
            if len(parts) >= 3
            else "Duplicate / Similar"
        )

        detail_parts = (
            parts[3:]
            if len(parts) >= 4
            else []
        )

        detail = " | ".join(
            detail_parts
        )

        key = (
            requirement_id,
            test_case_id,
            issue_type
        )

        if key in seen:
            continue

        seen.add(
            key
        )

        finding = {
            "requirement_id": requirement_id,
            "test_case_id": test_case_id,
            "issue_type": issue_type,
            "detail": detail,
        }
        findings.append(finding)
        last_finding = finding

    return findings


def _is_compact_live_log_line(
    line
):
    """
    实时页面只显示关键阶段日志。

    完整原始日志仍然保存在 log_lines，
    build_run_summary() 仍然读取完整日志，
    因此不会影响 Summary、Coverage、Reviewer、
    Selective Repair、Excel 或错误排查。
    """

    markers = (
        "文档解析成功",
        "Python 初步提取 Requirement 数量",
        "Requirement Source Mode：",
        "Generator Prompt Version：",
        "[Pipeline Files]", "[Pipeline Prompts]", "[BANK_V1]",
        "[DirectAPI]", "[Model Routing]", "[Pipeline Model]",
        "--- Review History ---", "Attempt ", "  Issue:",
        "Description:", "Suggestion:", "--- AI Reviewer Agent Semantic Review ---",
        "Semantic Review:", "Semantic Review Issue Count:",
        "===== External Enhanced Requirement Reference =====",
        "External Enhanced Requirement 参考完成",
        "===== Base Requirement Direct Generation =====",
        "未上传 Enhanced Requirement",
        "===== AI Requirement Extraction =====",
        "AI Requirement Extraction 完成",
        "有效 Requirement 数量",
        "本次处理 Requirement 数量",
        "LangGraph Workflow 构建成功",
        "[Generator] Requirement Gap:",
        "[LangGraph] Batch Generate",
        "[LangGraph] Generated Test Case Count:",
        "[LangGraph] Python Quality PASS:",
        "[LangGraph] Batch AI Semantic Review",
        "[LangGraph] Semantic Review Passed:",
        "[LangGraph] Route:",
        "[LangGraph] Rewrite Targets:",
        "[LangGraph] Delete Targets:",
        "[LangGraph] Manual Review Targets:",
        "[LangGraph] Rewriting:",
        "[LangGraph] Deleting:",
        "[LangGraph] Selective Repair Completed",
        "[LangGraph] Rewritten Count:",
        "[LangGraph] Deleted Count:",
        "[LangGraph] Manual Review Count:",
        "[CodeBuddy] 调用已启动",
        "[CodeBuddy] 调用超过",
        "[DirectAPI] Provider:",
        "[DirectAPI Error]",
        "[Adaptive Timeout]",
        "[Adaptive Timeout Recovery]",
        "TIMEOUT -> AUTO RETRY",
        "[LangGraph] Batch Generate Failed:",
        "[LangGraph] Route: GENERATION FAILED -> END",
        "===== AI Coverage Analysis =====",
        "===== AI Traceability Matrix =====",
        "✅ Initial Excel 导出成功",
        "✅ Final Excel 导出成功",
        "❌ Pipeline 执行失败",
        "❌ 文档解析失败",
    )

    # Show only the failed batch lines, not the entire verbose batch trace.
    if "[Adaptive Generation]" in line and "FAILED" in line:
        return True
    return any(
        marker in line
        for marker in markers
    )


def _resolve_project_file(
    path_value
):
    """
    把 ai_main.py 日志中的文件路径转换为本机绝对路径。

    允许：
    - 相对项目根目录路径
    - 已经是绝对路径的路径

    同时限制最终文件必须位于当前项目目录内，
    避免下载按钮误读项目外文件。
    """

    if not path_value:
        return None

    candidate = Path(
        str(path_value).strip()
    )

    if not candidate.is_absolute():

        candidate = (
            PROJECT_ROOT
            / candidate
        )

    try:

        resolved = candidate.resolve()

        resolved.relative_to(
            PROJECT_ROOT.resolve()
        )

    except Exception:
        return None

    return resolved


def load_uat_excel_for_display(
    excel_path
):
    """
    从 Final UAT Excel 中读取第一张包含数据的工作表，
    用于网页持久化显示。
    """

    if (
        excel_path is None
        or
        not excel_path.exists()
    ):
        return [], []

    workbook = load_workbook(
        excel_path,
        read_only=True,
        data_only=True
    )

    try:

        selected_sheet = None

        for worksheet in workbook.worksheets:

            if (
                worksheet.max_row >= 2
                and
                worksheet.max_column >= 1
            ):
                selected_sheet = worksheet
                break

        if selected_sheet is None:
            return [], []

        raw_rows = list(
            selected_sheet.iter_rows(
                values_only=True
            )
        )

        if not raw_rows:
            return [], []

        headers = []

        for index, value in enumerate(
            raw_rows[0],
            start=1
        ):

            header = (
                str(value).strip()
                if value is not None
                else ""
            )

            if not header:
                header = f"Column_{index}"

            headers.append(
                header
            )

        rows = []

        for raw_row in raw_rows[1:]:

            if not any(
                value is not None
                and
                str(value).strip() != ""
                for value in raw_row
            ):
                continue

            row_dict = {}

            for index, header in enumerate(
                headers
            ):

                value = (
                    raw_row[index]
                    if index < len(raw_row)
                    else None
                )

                row_dict[header] = (
                    "" if value is None else value
                )

            rows.append(
                row_dict
            )

        return headers, rows

    finally:

        workbook.close()


REVIEW_STATUS_OPTIONS = [
    "待审核",
    "已确认",
    "需修改"
]

SELECTION_COLUMN = "_选择"


def _find_column(
    headers,
    aliases
):
    """
    根据常见中英文别名寻找列名。
    """

    normalized_aliases = {
        str(alias).strip().lower()
        for alias in aliases
    }

    for header in headers:

        normalized_header = (
            str(header)
            .strip()
            .lower()
        )

        if normalized_header in normalized_aliases:
            return header

    return None


def _get_review_column_names(
    rows
):
    """
    自动识别常见 UAT 字段。
    """

    if not rows:
        return {
            "case_id": None,
            "requirement_id": None,
            "scenario": None,
            "preconditions": None,
            "test_data": None,
            "steps": None,
            "expected": None,
            "test_type": None,
            "priority": None,
            "review_status": None
        }

    headers = list(
        rows[0].keys()
    )

    return {
        "case_id": _find_column(
            headers,
            [
                "案例编号",
                "Case ID",
                "Test Case ID",
                "test_case_id",
                "case_id"
            ]
        ),
        "requirement_id": _find_column(
            headers,
            [
                "关联需求",
                "Requirement ID",
                "requirement_id",
                "Related Requirement"
            ]
        ),
        "scenario": _find_column(
            headers,
            [
                "测试场景",
                "Scenario",
                "scenario"
            ]
        ),
        "preconditions": _find_column(
            headers,
            [
                "前置条件",
                "Preconditions",
                "Precondition",
                "preconditions"
            ]
        ),
        "test_data": _find_column(
            headers,
            [
                "测试数据",
                "Test Data",
                "test_data"
            ]
        ),
        "steps": _find_column(
            headers,
            [
                "操作步骤",
                "测试步骤",
                "Steps",
                "Test Steps",
                "steps"
            ]
        ),
        "expected": _find_column(
            headers,
            [
                "预期结果",
                "Expected Result",
                "Expected Results",
                "expected_result"
            ]
        ),
        "test_type": _find_column(
            headers,
            [
                "案例类型",
                "Test Type",
                "test_type"
            ]
        ),
        "priority": _find_column(
            headers,
            [
                "优先级",
                "Priority",
                "priority"
            ]
        ),
        "review_status": _find_column(
            headers,
            [
                "审核状态",
                "Review Status",
                "review_status"
            ]
        )
    }


def _ensure_review_fields(
    rows
):
    """
    给 Final UAT 增加人工审核所需字段：
    - _选择
    - 审核状态（如果原 Excel 没有）
    """

    if not rows:
        return []

    copied_rows = [
        dict(row)
        for row in rows
    ]

    columns = _get_review_column_names(
        copied_rows
    )

    review_status_column = (
        columns["review_status"]
        or
        "审核状态"
    )

    for row in copied_rows:

        if SELECTION_COLUMN not in row:
            row[SELECTION_COLUMN] = False

        current_status = (
            str(
                row.get(
                    review_status_column,
                    ""
                )
            )
            .strip()
        )

        if (
            current_status
            not in REVIEW_STATUS_OPTIONS
        ):
            row[
                review_status_column
            ] = "待审核"

    return copied_rows


def _clean_review_rows(
    rows
):
    """
    删除网页控制列，得到可以保存/导出的正式 UAT 数据。
    """

    cleaned = []

    for row in rows:

        cleaned_row = {
            key: value
            for key, value
            in dict(row).items()
            if key != SELECTION_COLUMN
        }

        cleaned.append(
            cleaned_row
        )

    return cleaned


def _excel_safe_value(
    value
):
    """
    openpyxl 单元格安全值。
    """

    if value is None:
        return ""

    if isinstance(
        value,
        (
            list,
            tuple,
            dict,
            set
        )
    ):
        return str(value)

    return value


def _rows_to_excel_bytes(
    rows,
    sheet_title="UAT"
):
    """
    把当前审核数据转换为 Excel bytes，
    供 Streamlit 下载按钮直接使用。

    同时设置：
    - 合理列宽
    - 自动换行
    - 顶部对齐
    - 根据内容估算行高

    这样 Scenario / Preconditions / Test Data /
    Test Steps / Expected Result 等长文本在 Excel
    中可以完整显示，不再只看到一小段。
    """

    cleaned_rows = _clean_review_rows(
        rows
    )

    workbook = Workbook()

    worksheet = workbook.active
    worksheet.title = sheet_title

    if cleaned_rows:

        headers = list(
            cleaned_rows[0].keys()
        )

        worksheet.append(
            headers
        )

        for row in cleaned_rows:

            worksheet.append([
                _excel_safe_value(
                    row.get(
                        header,
                        ""
                    )
                )
                for header in headers
            ])

        worksheet.freeze_panes = "A2"
        worksheet.auto_filter.ref = (
            worksheet.dimensions
        )

        # -------------------------------------------------
        # Excel 可读性格式
        # -------------------------------------------------

        header_widths = {
            "Test Case ID": 16,
            "Case ID": 16,
            "案例编号": 16,

            "Requirement ID": 16,
            "Related Requirement": 16,
            "关联需求": 16,

            "Scenario": 36,
            "测试场景": 36,

            "Preconditions": 34,
            "Precondition": 34,
            "前置条件": 34,

            "Test Data": 34,
            "测试数据": 34,

            "Test Steps": 48,
            "Steps": 48,
            "测试步骤": 48,
            "操作步骤": 48,

            "Expected Result": 48,
            "Expected Results": 48,
            "预期结果": 48,

            "Test Type": 14,
            "案例类型": 14,

            "Priority": 12,
            "优先级": 12,

            "审核状态": 14,
            "Review Status": 14,
        }

        column_width_by_index = {}

        for column_index, header in enumerate(
            headers,
            start=1
        ):

            width = header_widths.get(
                str(header).strip(),
                24
            )

            column_letter = get_column_letter(
                column_index
            )

            worksheet.column_dimensions[
                column_letter
            ].width = width

            column_width_by_index[
                column_index
            ] = width

        # 表头
        for cell in worksheet[1]:

            cell.font = Font(
                bold=True
            )

            cell.alignment = Alignment(
                horizontal="center",
                vertical="center",
                wrap_text=True
            )

        worksheet.row_dimensions[1].height = 30

        # 正文：自动换行 + 顶部对齐
        for row_index in range(
            2,
            worksheet.max_row + 1
        ):

            estimated_max_lines = 1

            for column_index in range(
                1,
                worksheet.max_column + 1
            ):

                cell = worksheet.cell(
                    row=row_index,
                    column=column_index
                )

                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=True
                )

                value = (
                    ""
                    if cell.value is None
                    else str(
                        cell.value
                    )
                )

                # 根据列宽和文本长度粗略估算需要几行，
                # 避免 Excel 初次打开时仍然只有默认行高。
                column_width = (
                    column_width_by_index.get(
                        column_index,
                        24
                    )
                )

                chars_per_line = max(
                    8,
                    int(
                        column_width * 1.5
                    )
                )

                logical_lines = (
                    value.splitlines()
                    if value
                    else [""]
                )

                estimated_lines = 0

                for logical_line in logical_lines:

                    estimated_lines += max(
                        1,
                        (
                            len(logical_line)
                            + chars_per_line
                            - 1
                        )
                        // chars_per_line
                    )

                estimated_max_lines = max(
                    estimated_max_lines,
                    estimated_lines
                )

            worksheet.row_dimensions[
                row_index
            ].height = min(
                180,
                max(
                    24,
                    estimated_max_lines * 18
                )
            )

    buffer = BytesIO()

    workbook.save(
        buffer
    )

    workbook.close()

    buffer.seek(0)

    return buffer.getvalue()



def _write_rows_to_excel(
    rows,
    output_path,
    sheet_title="UAT"
):
    """
    把审核结果保存到本次 run/review 目录。
    """

    output_path = Path(
        output_path
    )

    output_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    output_path.write_bytes(
        _rows_to_excel_bytes(
            rows=rows,
            sheet_title=sheet_title
        )
    )

    return output_path


def _get_review_directory():
    """Resolve ONLY the active, verified Run's review folder (rename-safe)."""
    summary = st.session_state.get("last_run_summary") or {}
    run_id = str(summary.get("run_id") or "").strip()
    if not run_id or summary.get("pipeline_completed") is not True:
        return None
    run_dir = _uat_resolve_run_folder(RUNS_DIR, run_id)
    if (run_dir is None or run_dir.is_symlink()
            or _uat_verified_folder_id(RUNS_DIR, run_dir) != run_id):
        return None
    # A stale final_excel_file from another Run must never authorize a write.
    final_path = _resolve_project_file(summary.get("final_excel_file", ""))
    if (final_path is None or not final_path.is_file()
            or final_path.is_symlink() or final_path.parent.resolve() != run_dir.resolve()):
        return None
    review_dir = run_dir / "review"
    if review_dir.is_symlink():
        return None
    return review_dir


def _next_review_version_path():
    """
    生成独立审核版本（不会覆盖 UAT_Initial.xlsx / UAT_Final.xlsx）：
    UAT_Reviewed_v001_generated.xlsx
    UAT_Reviewed_v002_generated.xlsx
    ...
    旧版 UAT_Reviewed_vNNN.xlsx 仍计入版本号，以免文件重名。
    """

    review_dir = (
        _get_review_directory()
    )

    if review_dir is None:
        return None

    max_version = 0

    pattern = re.compile(
        r"^UAT_Reviewed_v(\d{3})(?:_generated)?\.xlsx$",
        re.IGNORECASE
    )

    for path in review_dir.glob(
        "UAT_Reviewed_v*.xlsx"
    ):

        match = pattern.match(
            path.name
        )

        if not match:
            continue

        max_version = max(
            max_version,
            int(
                match.group(1)
            )
        )

    next_version = (
        max_version + 1
    )

    return (
        review_dir
        / (
            "UAT_Reviewed_"
            f"v{next_version:03d}_generated.xlsx"
        )
    )



def _review_rows_hash(rows):
    return hashlib.sha256(json.dumps(
        _clean_review_rows(rows), ensure_ascii=False,
        sort_keys=True, default=str
    ).encode("utf-8")).hexdigest()


def _changed_review_case_ids(baseline_rows, current_rows, case_id_column):
    """Return added/removed/modified case IDs without changing either list."""
    if not case_id_column:
        return [], []
    baseline = {
        str(row.get(case_id_column) or "").strip(): {
            key: value for key, value in row.items()
            if key != SELECTION_COLUMN
        }
        for row in baseline_rows or []
        if str(row.get(case_id_column) or "").strip()
    }
    current = {
        str(row.get(case_id_column) or "").strip(): {
            key: value for key, value in row.items()
            if key != SELECTION_COLUMN
        }
        for row in current_rows or []
        if str(row.get(case_id_column) or "").strip()
    }
    changed = []
    change_types = set()
    for case_id in sorted(set(baseline) | set(current)):
        if case_id not in baseline:
            changed.append(case_id)
            change_types.add("ADDED")
        elif case_id not in current:
            changed.append(case_id)
            change_types.add("DELETED")
        elif baseline[case_id] != current[case_id]:
            changed.append(case_id)
            change_types.add("MODIFIED")
    return changed, sorted(change_types)


def _manual_candidate_coverage(run_dir, rows, columns):
    """Recompute candidate-only coverage for a saved manual version.

    The manual Excel has the frozen 10 columns and therefore no AC column.
    Original Generator ac_ref claims are joined by case ID from ac_ref.json.
    Newly added manual cases have no formal AC claim and are not counted.
    """
    try:
        from bank_uat.ac_identity import build_formal_ac_identity
        from src.graph.uat_workflow import build_final_ac_coverage
        from src.models.requirement import Requirement
    except ImportError:
        return {"source": "UNAVAILABLE", "manual_coverage_recomputed": False}
    verified_path = Path(run_dir) / "Requirements_Verified_Enhanced.json"
    ac_ref_path = Path(run_dir) / "bank_v1" / "ac_ref.json"
    identity_path = Path(run_dir) / "bank_v1" / "ac_identity_check.json"
    if not verified_path.is_file() or not ac_ref_path.is_file():
        return {"source": "UNAVAILABLE", "manual_coverage_recomputed": False}
    try:
        snapshot = json.loads(verified_path.read_text(encoding="utf-8"))
        ac_ref_payload = json.loads(ac_ref_path.read_text(encoding="utf-8"))
        identity_payload = (json.loads(identity_path.read_text(encoding="utf-8"))
                            if identity_path.is_file() else {})
    except (OSError, ValueError, TypeError, UnicodeError):
        return {"source": "UNAVAILABLE", "manual_coverage_recomputed": False}
    raw_requirements = (snapshot.get("requirements")
                        if isinstance(snapshot, dict) else None) or []
    ac_identity_by_id = {
        str(item.get("requirement_id") or ""): item
        for item in (identity_payload.get("requirements") or [])
        if isinstance(item, dict)}
    requirements = []
    for raw in raw_requirements:
        if not isinstance(raw, dict):
            continue
        requirement = Requirement(
            requirement_id=str(raw.get("requirement_id") or ""),
            title=str(raw.get("title") or ""),
            description=str(raw.get("description") or ""),
            acceptance_criteria=list(raw.get("acceptance_criteria") or []),
        )
        formal = build_formal_ac_identity(
            ac_identity_by_id.get(requirement.requirement_id) or {})
        if formal:
            setattr(requirement, "formal_ac_identity", formal)
        requirements.append(requirement)
    claims = (ac_ref_payload.get("cases")
              if isinstance(ac_ref_payload, dict) else {}) or {}
    case_id_column = columns.get("case_id")
    cases = []
    for row in rows or []:
        case_id = str(row.get(case_id_column) or "").strip()
        claim = claims.get(case_id) if case_id else None
        if not isinstance(claim, dict):
            continue
        cases.append({
            "test_case_id": case_id,
            "requirement_id": str(claim.get("requirement_id") or ""),
            "ac_ref": str(claim.get("ac_ref") or ""),
            "ac_reason": str(claim.get("ac_reason") or ""),
        })
    report = build_final_ac_coverage(
        requirements, cases, require_formal_identity=True)
    return {
        "source": "RECOMPUTED_FROM_MANUAL_ROWS_AND_ORIGINAL_AC_REF",
        "manual_coverage_recomputed": True,
        "total_formal_acs": report.get("total_formal_acs"),
        "candidate_covered": report.get("candidate_covered_ac_count"),
        "candidate_uncovered": report.get("candidate_uncovered_ac_count"),
        "candidate_coverage_status": report.get(
            "candidate_coverage_status"),
        "invalid_reference_count": report.get(
            "invalid_case_reference_count"),
        "technical_failure_ac_count": report.get(
            "technical_failure_ac_count"),
        "candidate_coverage_is_not_quality_pass": True,
        "review_status": "NOT_RERUN",
        "validation_status": "NOT_RERUN",
    }


def _write_manual_review_audit(target, rows):
    """Write a sidecar for a saved manual version; never touches Final Gate."""
    summary = st.session_state.get("last_run_summary") or {}
    run_dir = _uat_run_dir(summary)
    if run_dir is None:
        raise RuntimeError("人工修订文件没有可验证的 Run 目录。")
    target = Path(target)
    if (target.parent.resolve() != (run_dir / "review").resolve()
            or target.suffix.lower() != ".xlsx"
            or not target.name.startswith("UAT_Reviewed_v")):
        raise RuntimeError("人工修订文件路径不合规。")
    case_columns = _get_review_column_names(rows)
    baseline_rows = list(st.session_state.get("review_baseline_rows") or [])
    changed_ids, change_types = _changed_review_case_ids(
        baseline_rows, rows, case_columns["case_id"])
    formal_ac_version = ""
    ac_path = run_dir / "bank_v1" / "ac_identity_check.json"
    if ac_path.is_file():
        try:
            formal_ac_version = hashlib.sha256(
                ac_path.read_bytes()).hexdigest()
        except OSError:
            formal_ac_version = ""
    coverage_summary = _manual_candidate_coverage(
        run_dir, rows, case_columns)
    parent = Path(str(
        st.session_state.get("last_saved_review_version") or ""))
    payload = {
        "schema_version": "UAT_MANUAL_REVIEW_VERSION_V1",
        "run_id": str(summary.get("run_id") or ""),
        "manual_version": target.stem,
        "parent_version": parent.stem if parent.name else "",
        "baseline_file": str(summary.get("final_excel_file") or ""),
        "saved_file": str(target.relative_to(run_dir)),
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "changed_case_ids": changed_ids,
        "change_types": change_types,
        "formal_ac_identity_version": formal_ac_version,
        "candidate_coverage_summary": coverage_summary,
        "review_status": "NOT_RERUN",
        "validation_status": "NOT_RERUN",
        "manual_revision_not_pipeline_pass": True,
        "source_pipeline_final_gate_unchanged": True,
    }
    sidecar = target.with_suffix(".json")
    temporary = sidecar.with_name("." + sidecar.name + ".tmp")
    try:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8")
        temporary.replace(sidecar)
    finally:
        temporary.unlink(missing_ok=True)


def _uat_commit_review_download(expected_path, excel_bytes, expected_run_id, expected_rows_hash):
    """Persist the workbook attached to the user's download, never a new workbook.

    No file is created merely by rendering the page. The click is scoped to
    the immutable Run ID; exclusive create protects existing version numbers.
    """
    try:
        summary = st.session_state.get("last_run_summary") or {}
        if str(summary.get("run_id") or "").strip() != expected_run_id:
            raise RuntimeError("当前 Run 已切换，拒绝保存其他 Run 的审核文件。")
        current_rows = _clean_review_rows(st.session_state.get("review_uat_rows") or [])
        current_hash = hashlib.sha256(json.dumps(
            current_rows, ensure_ascii=False, sort_keys=True, default=str
        ).encode("utf-8")).hexdigest()
        if current_hash != expected_rows_hash:
            raise RuntimeError("审核案例已更新，请刷新下载按钮后重试。")
        review_dir = _get_review_directory()
        target = Path(expected_path)
        if (review_dir is None or target.parent.resolve() != review_dir.resolve()
                or not re.fullmatch(r"UAT_Reviewed_v\d{3}_generated\.xlsx", target.name)):
            raise RuntimeError("审核文件路径或 Run 身份校验失败，未写入文件。")
        # Creating the folder/file happens only on an actual Download click.
        review_dir.mkdir(parents=True, exist_ok=True)
        # 'xb' forbids overwriting any existing version, including concurrent tabs.
        created = False
        try:
            with target.open("xb") as file:
                created = True
                file.write(excel_bytes)
        except BaseException:
            if created:
                target.unlink(missing_ok=True)
            raise
        _write_manual_review_audit(
            target, st.session_state.get("review_uat_rows") or [])
        st.session_state.last_saved_review_version = str(target)
        st.session_state.last_saved_review_hash = expected_rows_hash
        st.session_state.last_saved_review_run_id = expected_run_id
        st.session_state.pop("_uat_review_download_error", None)
    except (OSError, ValueError, RuntimeError) as exc:
        # Streamlit callbacks run before page setup. Report on the next fragment
        # render instead of calling st.error() from the callback itself.
        st.session_state["_uat_review_download_error"] = (
            "人工修订版本保存失败：" + str(exc))


def _next_manual_case_id(
    rows,
    case_id_column
):
    """
    生成 MANUAL-TC-001 / 002 / ...

    规则由公共生产模块 src/uat_chat/actions.py 提供，Streamlit 与 FastAPI
    共用同一份实现，避免两套编号逻辑。
    """

    from src.uat_chat.actions import next_manual_case_id as _shared_next_manual_case_id

    return _shared_next_manual_case_id(
        rows,
        case_id_column
    )


def _uat_rows_equal_except_selection(left, right):
    """两个案例列表是否只在“勾选”这一列上不同。

    勾选属于界面状态，不是案例内容：仅勾选变化时不需要写整份工作区。
    """
    if not isinstance(left, list) or not isinstance(right, list):
        return False
    if len(left) != len(right):
        return False
    for first, second in zip(left, right):
        if not isinstance(first, dict) or not isinstance(second, dict):
            return False
        if ({k: v for k, v in first.items() if k != SELECTION_COLUMN} !=
                {k: v for k, v in second.items() if k != SELECTION_COLUMN}):
            return False
    return True


def _uat_review_snapshot(rows):
    """不含勾选列的浅快照，用于判断内容是否真的变了。"""
    return [{k: v for k, v in row.items() if k != SELECTION_COLUMN}
            for row in rows or [] if isinstance(row, dict)]


def _uat_workspace_fingerprint():
    """足够便宜的“是否需要落盘”指纹。

    只包含人工审核真正会改的字段：案例内容（不含勾选）、Confirmed 路径、
    已保存版本、以及两个面板开关。纯勾选/纯浏览不会改变它，因此不会写盘。
    """
    state = st.session_state
    return (
        json.dumps(_uat_review_snapshot(state.get('review_uat_rows')),
                   ensure_ascii=False, sort_keys=True, default=str),
        str(state.get('confirmed_excel_path') or ''),
        str(state.get('last_saved_review_version') or ''),
        bool(state.get('show_manual_case_form')),
        bool(state.get('show_regeneration_panel')),
    )


def _set_review_rows(
    rows
):
    """
    更新审核工作台数据，并重建 data_editor。
    """

    st.session_state.review_uat_rows = [
        dict(row)
        for row in rows
    ]
    st.session_state['_uat_last_review_snapshot'] = _uat_review_snapshot(
        st.session_state.review_uat_rows)

    st.session_state.review_editor_version += 1
    _uat_checkpoint()
    st.session_state['_uat_workspace_fingerprint'] = _uat_workspace_fingerprint()


def _rerun_review_fragment():
    """
    优先只重跑人工审核区域，避免编辑审核状态后整页跳回上传区域。
    老版本 Streamlit 不支持 fragment scope 时，回退为普通 rerun。
    """

    _uat_checkpoint()
    try:
        st.rerun(scope="fragment")
    except Exception:
        st.rerun()


def _parse_list_cell(value):
    """
    把 Excel / data_editor 中的单元格内容恢复为 list[str]。
    """

    if value is None:
        return []

    if isinstance(value, list):
        return [
            str(item).strip()
            for item in value
            if str(item).strip()
        ]

    if isinstance(value, tuple):
        return [
            str(item).strip()
            for item in value
            if str(item).strip()
        ]

    text_value = str(value).strip()

    if not text_value:
        return []

    try:
        parsed = ast.literal_eval(text_value)
        if isinstance(parsed, (list, tuple)):
            return [
                str(item).strip()
                for item in parsed
                if str(item).strip()
            ]
    except Exception:
        pass

    lines = [
        re.sub(r"^\s*(?:\d+[.、)]|[-*•])\s*", "", line).strip()
        for line in text_value.splitlines()
        if line.strip()
    ]

    if len(lines) > 1:
        return lines

    return [text_value]


def _parse_test_data_cell(value):
    """
    把测试数据单元格恢复为 dict[str, str]。
    """

    if value is None:
        return {}

    if isinstance(value, dict):
        return {
            str(key): str(item)
            for key, item in value.items()
        }

    text_value = str(value).strip()

    if not text_value:
        return {}

    for parser in (json.loads, ast.literal_eval):
        try:
            parsed = parser(text_value)
            if isinstance(parsed, dict):
                return {
                    str(key): str(item)
                    for key, item in parsed.items()
                }
        except Exception:
            pass

    parsed_lines = {}

    for line in text_value.splitlines():
        stripped = line.strip()
        if not stripped:
            continue

        separator = None
        for candidate in (":", "：", "="):
            if candidate in stripped:
                separator = candidate
                break

        if separator is None:
            continue

        key, item = stripped.split(separator, 1)
        key = key.strip()
        item = item.strip()

        if key:
            parsed_lines[key] = item

    if parsed_lines:
        return parsed_lines

    # 无法识别键值结构时保留原内容，避免丢失人工编辑的数据。
    return {
        "value": text_value
    }


def _format_list_for_editor(values):
    """把 list[str] 转回适合 data_editor 展示的多行文本。"""

    if not values:
        return ""

    return "\n".join(
        str(item)
        for item in values
    )


def _format_test_data_for_editor(test_data):
    """把测试数据字典转成稳定、可读的 JSON 文本。"""

    if not test_data:
        return ""

    return json.dumps(
        test_data,
        ensure_ascii=False,
        indent=2
    )


def _row_to_test_case(row):
    """
    把人工审核表格中的一行转换为项目 TestCase 对象。
    """

    columns = _get_review_column_names([row])

    required_columns = {
        "case_id": columns["case_id"],
        "requirement_id": columns["requirement_id"],
        "scenario": columns["scenario"],
        "steps": columns["steps"],
        "expected": columns["expected"],
        "test_type": columns["test_type"],
        "priority": columns["priority"],
    }

    missing = [
        name
        for name, column_name in required_columns.items()
        if not column_name
    ]

    if missing:
        raise RuntimeError(
            "当前 UAT 表格缺少单条重新生成所需字段："
            + ", ".join(missing)
        )

    case_id = _normalize_identifier(
        row.get(columns["case_id"], "")
    )

    requirement_id = _normalize_identifier(
        row.get(columns["requirement_id"], "")
    )

    if not case_id:
        raise RuntimeError("选中的 Test Case 缺少 Case ID")

    if not requirement_id:
        raise RuntimeError("选中的 Test Case 缺少 Requirement ID")

    preconditions = []
    if columns["preconditions"]:
        preconditions = _parse_list_cell(
            row.get(columns["preconditions"], "")
        )

    test_data = {}
    if columns["test_data"]:
        test_data = _parse_test_data_cell(
            row.get(columns["test_data"], "")
        )

    return TestCase(
        test_case_id=case_id,
        requirement_id=requirement_id,
        scenario=str(
            row.get(columns["scenario"], "")
        ).strip(),
        preconditions=preconditions,
        test_data=test_data,
        test_steps=_parse_list_cell(
            row.get(columns["steps"], "")
        ),
        expected_result=str(
            row.get(columns["expected"], "")
        ).strip(),
        test_type=str(
            row.get(columns["test_type"], "")
        ).strip(),
        priority=str(
            row.get(columns["priority"], "")
        ).strip(),
        review_status=(
            str(
                row.get(
                    columns["review_status"] or "审核状态",
                    "待审核"
                )
            ).strip()
            or "待审核"
        )
    )


def _load_external_enhanced_requirements_for_review(
    base_requirements,
    enhanced_path
):
    """
    将本次 run 保存的外部 Enhanced Requirement 语义字段
    合并到当前重新提取的 Base Requirement。

    Requirement ID / title / description / source_section
    仍以当前 Base Requirement 为准。
    """
    enhanced_path = Path(
        enhanced_path
    )

    if not enhanced_path.exists():
        raise RuntimeError(
            "找不到本次运行保存的 Requirements_Enhanced.json："
            f"{enhanced_path}"
        )

    with enhanced_path.open(
        "r",
        encoding="utf-8-sig",
    ) as file:
        payload = json.load(
            file
        )

    if isinstance(payload, list):
        items = payload
    elif isinstance(payload, dict):
        items = payload.get(
            "requirements"
        )
    else:
        items = None

    if not isinstance(items, list):
        raise RuntimeError(
            "Requirements_Enhanced.json 缺少 requirements list。"
        )

    enhanced_by_id = {}

    for item in items:
        if not isinstance(item, dict):
            continue

        requirement_id = str(
            item.get(
                "requirement_id",
                "",
            )
            or ""
        ).strip()

        if requirement_id:
            enhanced_by_id[
                requirement_id
            ] = item

    base_ids = [
        requirement.requirement_id
        for requirement in base_requirements
    ]

    if (
        len(enhanced_by_id)
        != len(base_ids)
        or set(enhanced_by_id)
        != set(base_ids)
    ):
        raise RuntimeError(
            "本次运行保存的 Enhanced Requirement 与重新提取的 "
            "Base Requirement ID 不一致。"
        )

    list_fields = (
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

    merged = []

    for base in base_requirements:
        item = enhanced_by_id[
            base.requirement_id
        ]

        values = {}

        for field_name in list_fields:
            value = item.get(
                field_name,
                getattr(
                    base,
                    field_name,
                    [],
                ),
            )

            values[field_name] = (
                list(value)
                if isinstance(value, list)
                else list(
                    getattr(
                        base,
                        field_name,
                        [],
                    )
                    or []
                )
            )

        merged.append(
            Requirement(
                requirement_id=(
                    base.requirement_id
                ),
                title=base.title,
                description=base.description,
                requirement_type=(
                    str(
                        item.get(
                            "requirement_type",
                            "",
                        )
                        or ""
                    ).strip()
                    or base.requirement_type
                ),
                user_roles=values[
                    "user_roles"
                ],
                preconditions=values[
                    "preconditions"
                ],
                business_process=values[
                    "business_process"
                ],
                business_rules=values[
                    "business_rules"
                ],
                inputs=values[
                    "inputs"
                ],
                outputs=values[
                    "outputs"
                ],
                normal_scenarios=values[
                    "normal_scenarios"
                ],
                exception_scenarios=values[
                    "exception_scenarios"
                ],
                acceptance_criteria=values[
                    "acceptance_criteria"
                ],
                source_section=(
                    base.source_section
                ),
            )
        )

    return merged


def _assert_review_enhancement_guard(run_output_dir, enhanced_requirements):
    """Review regeneration may only use a Guard-PASS Enhanced snapshot."""
    if run_output_dir is None:
        raise RuntimeError("找不到本次 Run 目录，已停止单条重新生成。")
    from bank_uat.enhancement_integrity import requirement_set_digest

    report_candidates = (
        Path(run_output_dir) / "bank_v1" / "enhancement_integrity_report.json",
        Path(run_output_dir) / "enhancement_integrity"
        / "enhancement_integrity_report.json",
    )
    report_path = next(
        (path for path in report_candidates if path.is_file()), None)
    if report_path is None:
        raise RuntimeError(
            "该 Run 没有 Enhancement Integrity Guard 审计；"
            "为防止使用未验证的 Enhancement 重新生成，已停止。")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise RuntimeError("Enhancement Integrity 审计无法读取，已停止。") from exc
    if str(report.get("overall_status") or "") != "PASS":
        raise RuntimeError(
            "该 Run 的 Enhancement Integrity Guard 不是 PASS；"
            "禁止重新生成未经核验的 Test Case。")
    expected = str(report.get("verified_requirements_sha256") or "")
    actual = requirement_set_digest(enhanced_requirements)
    if not expected or expected != actual:
        raise RuntimeError(
            "Verified Enhanced Requirement 与 Guard 审计身份不一致；"
            "可能被修改或来自其他 Run，已停止重新生成。")


def _load_processing_requirements_for_review(model=None, backend="codebuddy_cli"):
    """
    根据最近一次运行使用的上传文档重新构建 Requirement。

    与主 Pipeline 保持一致：
    Python Requirement 初步提取
    -> Requirement Extraction Agent 语义增强
       （setting_sources="user"，精简上下文）
    -> Python Requirement Validation。

    这样人工审核阶段调用 Generator Agent 做单条重生成时，
    使用的仍然是 AI 增强后的 Requirement；
    Generator Agent 本身继续使用 setting_sources="project"，
    保留项目级 UAT Generation Skills，
    又不需要重新运行整套 LangGraph Pipeline。
    """

    summary = st.session_state.last_run_summary or {}

    input_file_name = str(
        summary.get("input_file", "")
    ).strip()

    if not input_file_name:
        raise RuntimeError("找不到最近一次运行的输入文件名")

    source_path = (
        UPLOAD_DIR
        / Path(input_file_name).name
    )

    if not source_path.exists():
        raise RuntimeError(
            "找不到最近一次运行使用的需求文档："
            f"{source_path}"
        )

    parser = DocumentParser()
    text = parser.parse(str(source_path))

    # 与主 Pipeline 保持一致：
    # Python 初步 Requirement 提取
    # -> Requirement Extraction Agent 语义增强
    # -> Python Validator
    base_requirements = RequirementExtractor.extract(
        text, allow_ai_fallback=False)

    if not base_requirements:
        raise RuntimeError(
            "重新读取需求文档后，Python 未识别到任何 Requirement"
        )

    requirement_source_mode = str(
        summary.get(
            "requirement_source_mode",
            "AUTO_ENHANCED",
        )
        or "AUTO_ENHANCED"
    ).strip().upper()

    # 优先复用本次真正由 AI 生成并保存的 Verified Enhanced Requirement 快照。
    # 单条重新生成不是新的正式 Enhancement 阶段；没有 Guard-PASS 快照时
    # 必须停止，不能临时补跑 AI Enhancement 绕过主 Pipeline 的 Guard。
    run_output_dir = _resolve_project_file(summary.get("run_output_dir", ""))
    enhanced_snapshot = (
        run_output_dir / "Requirements_Verified_Enhanced.json"
        if run_output_dir is not None else None
    )
    if enhanced_snapshot is not None and enhanced_snapshot.is_file():
        requirements = _load_external_enhanced_requirements_for_review(
            base_requirements=base_requirements,
            enhanced_path=enhanced_snapshot,
        )
        _assert_review_enhancement_guard(
            run_output_dir, requirements)
    else:
        raise RuntimeError(
            "该 Run 没有 Requirements_Verified_Enhanced.json 及其 Guard 审计；"
            "禁止在人工审核阶段临时执行未受 Guard 保护的 AI Enhancement。")

    valid_requirements = []

    for requirement in requirements:
        errors = RequirementValidator.validate(requirement)
        if not errors:
            valid_requirements.append(requirement)

    if not valid_requirements:
        raise RuntimeError(
            "重新读取需求文档后没有找到有效 Requirement"
        )

    required_ids = list(
        st.session_state.review_requirement_ids
    )

    if not required_ids:
        required_ids = list(
            summary.get("requirement_ids", [])
        )

    if required_ids:
        required_id_set = set(required_ids)
        valid_requirements = [
            requirement
            for requirement in valid_requirements
            if requirement.requirement_id in required_id_set
        ]

        found_ids = {
            requirement.requirement_id
            for requirement in valid_requirements
        }

        missing_ids = [
            requirement_id
            for requirement_id in required_ids
            if requirement_id not in found_ids
        ]

        if missing_ids:
            raise RuntimeError(
                "重新解析后缺少以下 Requirement："
                + ", ".join(missing_ids)
            )

    return valid_requirements


def _replace_row_with_regenerated_case(
    original_row,
    regenerated_case
):
    """
    用 Generator Agent 返回的新 TestCase 替换当前行的业务字段。

    Case ID / Requirement ID 保持不变；
    审核状态重置为“待审核”；
    选择框清空，避免重复操作。
    """

    updated_row = dict(original_row)
    columns = _get_review_column_names([updated_row])

    if columns["case_id"]:
        updated_row[columns["case_id"]] = regenerated_case.test_case_id

    if columns["requirement_id"]:
        updated_row[columns["requirement_id"]] = regenerated_case.requirement_id

    if columns["scenario"]:
        updated_row[columns["scenario"]] = regenerated_case.scenario

    if columns["preconditions"]:
        updated_row[columns["preconditions"]] = _format_list_for_editor(
            regenerated_case.preconditions
        )

    if columns["test_data"]:
        updated_row[columns["test_data"]] = _format_test_data_for_editor(
            regenerated_case.test_data
        )

    if columns["steps"]:
        updated_row[columns["steps"]] = _format_list_for_editor(
            regenerated_case.test_steps
        )

    if columns["expected"]:
        updated_row[columns["expected"]] = regenerated_case.expected_result

    if columns["test_type"]:
        updated_row[columns["test_type"]] = regenerated_case.test_type

    if columns["priority"]:
        updated_row[columns["priority"]] = regenerated_case.priority

    review_status_column = (
        columns["review_status"]
        or "审核状态"
    )

    updated_row[review_status_column] = "待审核"
    updated_row[SELECTION_COLUMN] = False

    return updated_row


def _load_review_generator_from_run():
    """Use this run's recorded model and generator prompt, not current UI picks.

    Fail closed when identity cannot be established. This is only called from
    single-case regeneration, never from the main Pipeline or demo mode.
    """
    from importlib import import_module
    from hashlib import sha256

    summary = st.session_state.last_run_summary or {}

    # A Windows folder name is never evidence of Run identity. Resolve this
    # original Run through its immutable manifest ID, then validate the same
    # Generator/Prompt fingerprints as before.
    expected_run_id = str(summary.get('run_id') or '').strip()
    run_dir = _uat_run_dir(summary)
    if not expected_run_id or run_dir is None:
        raise RuntimeError('无法通过原始 Run ID 找到安全且唯一的历史生成目录。')
    manifest = run_dir / 'experiment_config.json'
    if not manifest.is_file() or manifest.is_symlink():
        raise RuntimeError('历史 Run 缺少可验证的 experiment_config.json。')
    try:
        config = json.loads(manifest.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as exc:
        raise RuntimeError('本次 Run 的 experiment_config.json 无法读取或解析。') from exc
    if not isinstance(config, dict):
        raise RuntimeError('本次 Run 的 experiment_config.json 格式无效。')
    recorded_run_id = str(config.get('run_id') or '').strip()
    if (recorded_run_id != expected_run_id
            or _uat_verified_folder_id(RUNS_DIR, run_dir) != expected_run_id):
        raise RuntimeError('experiment_config.json 的固定 Run ID 与历史记录不一致；拒绝修改。')
    recorded_input_name = str(config.get("input_file_name") or "").strip()
    summary_input_name = str(summary.get("input_file") or "").strip()
    if recorded_input_name and summary_input_name and recorded_input_name != summary_input_name:
        raise RuntimeError(
            "experiment_config.json 的输入文件名与当前运行摘要不一致；"
            "为避免混用 Run，已停止单条重新生成。"
        )
    model = str(config.get("model") or "").strip().lower()
    version = str(config.get("generator_prompt_version") or "").strip().upper()
    # Explicit, audited family/version choices. Do not default to HY4/H0.
    generator_routes = {
        "hy4-preview": {
            "H0": ("src.generation.ai_test_case_generator", "AITestCaseGenerator"),
            "H1": ("src.generation.ai_test_case_generator_h1_Hy4", "AITestCaseGeneratorH1"),
            "H2": ("src.generation.ai_test_case_generator_h2_Hy4", "AITestCaseGeneratorH2"),
            "H3": ("src.generation.ai_test_case_generator_h3_Hy4", "AITestCaseGeneratorH3"),
            "H4": ("src.generation.ai_test_case_generator_h4_Hy4", "AITestCaseGeneratorH4"),
        },
        "glm-5.3": {
            "H0": ("src.generation.ai_test_case_generator", "AITestCaseGenerator"),
            "H1": ("src.generation.ai_test_case_generator_h1_GLM53", "AITestCaseGeneratorH1GLM53"),
            "H2": ("src.generation.ai_test_case_generator_h2_GLM53", "AITestCaseGeneratorH2GLM53"),
            "H3": ("src.generation.ai_test_case_generator_h3_GLM53", "AITestCaseGeneratorH3GLM53"),
        },
        "deepseek-v4.1-flash": {
            "H0": ("src.generation.ai_test_case_generator", "AITestCaseGenerator"),
            "H1": ("src.generation.ai_test_case_generator_h1_DeepSeek", "AITestCaseGeneratorH1DeepSeek"),
            "H2": ("src.generation.ai_test_case_generator_h2_DeepSeek", "AITestCaseGeneratorH2DeepSeek"),
        },
    }
    route = generator_routes.get(model, {}).get(version)
    if route is None:
        raise RuntimeError(f"原 Run 的生成模型/Prompt 不受支持：{model}/{version}。")
    module_name, class_name = route
    try:
        generator_class = getattr(import_module(module_name), class_name)
    except (ImportError, AttributeError) as exc:
        raise RuntimeError(f"找不到原 Run 对应的 Generator：{module_name}.{class_name}") from exc

    recorded_class = str(config.get("generator_class") or "").strip()
    if recorded_class and recorded_class != class_name:
        raise RuntimeError(
            f"原 Run 记录的 Generator 为 {recorded_class}，"
            f"当前对应 {class_name}；为避免错误路由，已停止重新生成。"
        )
    prompt = getattr(generator_class, "SYSTEM_PROMPT", None)
    if not isinstance(prompt, str) or not prompt.strip():
        raise RuntimeError(f"Generator {class_name} 缺少有效 SYSTEM_PROMPT。")
    expected_hash = str(config.get("generator_prompt_sha256") or "").strip().lower()
    if expected_hash and sha256(prompt.encode("utf-8")).hexdigest() != expected_hash:
        raise RuntimeError(
            "当前 Generator Prompt 与本次 Run 的保存指纹不一致；"
            "为保持实验一致性，请恢复该 Run 的原 Prompt 后再重生成。"
        )
    return model, version, generator_class, str(config.get("llm_backend") or "codebuddy_cli")


def _regenerate_selected_review_case(
    rows,
    human_feedback
):
    """
    人工审核阶段，只重新生成被勾选的 1 条 Test Case。
    """

    selected_indexes = [
        index
        for index, row in enumerate(rows)
        if bool(row.get(SELECTION_COLUMN, False))
    ]

    if not selected_indexes:
        raise RuntimeError(
            "请先在表格第一列勾选 1 条需要 AI 重新生成的 Test Case。"
        )

    if len(selected_indexes) > 1:
        raise RuntimeError(
            "单条 AI 重新生成一次只能选择 1 条 Test Case。"
        )

    selected_index = selected_indexes[0]
    selected_row = dict(rows[selected_index])
    selected_case = _row_to_test_case(selected_row)

    if st.session_state.demo_mode:
        requirements = []
        valid_requirement_ids = set(
            st.session_state.review_requirement_ids
        )
    else:
        review_model, review_prompt_version, review_generator_class, review_backend = (
            _load_review_generator_from_run()
        )
        requirements = _load_processing_requirements_for_review(
            model=review_model, backend=review_backend
        )
        valid_requirement_ids = {
            requirement.requirement_id
            for requirement in requirements
        }

    if selected_case.requirement_id not in valid_requirement_ids:
        raise RuntimeError(
            "选中案例的 Requirement ID 不属于本次有效 Requirement："
            f"{selected_case.requirement_id}"
        )

    feedback_text = str(human_feedback or "").strip()

    if not feedback_text:
        feedback_text = (
            "业务人员在人工审核阶段要求重新生成该 Test Case。"
            "请提高测试步骤与预期结果的清晰度和可执行性，"
            "但必须严格依据源 Requirement，不得补造业务规则。"
        )

    human_issue = {
        "test_case_id": selected_case.test_case_id,
        "requirement_id": selected_case.requirement_id,
        "issue_type": "Other",
        "description": feedback_text,
        "suggestion": (
            "根据业务人员的人工审核意见定向重生成当前 Test Case；"
            "保持 Case ID 和 Requirement ID 不变。"
        ),
        "recommended_action": "rewrite",
    }

    if st.session_state.demo_mode:
        # Demo 模式只验证网页交互，不调用真实 AI。
        regenerated_case = TestCase(
            test_case_id=selected_case.test_case_id,
            requirement_id=selected_case.requirement_id,
            scenario=(
                selected_case.scenario
                + "【Demo 已重新生成】"
            ),
            preconditions=selected_case.preconditions,
            test_data=selected_case.test_data,
            test_steps=(
                selected_case.test_steps
                + [
                    "Demo：根据人工意见完成定向重生成。"
                ]
            ),
            expected_result=(
                "Demo 重生成结果："
                + feedback_text
            ),
            test_type=selected_case.test_type,
            priority=selected_case.priority,
            review_status="待审核",
        )
    else:
        # Generator Agent 继续加载 project settings / Skills，
        # 与 Requirement Extraction Agent 的精简上下文隔离。
        # Use the backend recorded by the original Run, not the current sidebar.
        generator_client = create_llm_client(
            backend=review_backend,
            model=review_model,
            setting_sources="project",
            system_prompt=review_generator_class.SYSTEM_PROMPT,
        )

        generator = review_generator_class(
            client=generator_client
        )

        regenerated_case = generator.regenerate_selected_test_case(
            requirements=requirements,
            test_case=selected_case,
            review_issues=[human_issue],
        )

    updated_rows = [
        dict(row)
        for row in rows
    ]

    updated_rows[selected_index] = _replace_row_with_regenerated_case(
        original_row=selected_row,
        regenerated_case=regenerated_case
    )

    return updated_rows, regenerated_case.test_case_id


def _normalize_identifier(
    value
):
    """
    统一 ID 字段为去空格字符串。
    """

    if value is None:
        return ""

    return str(
        value
    ).strip()


def _calculate_review_coverage(
    rows,
    requirement_ids,
    only_confirmed=False
):
    """
    根据当前人工审核表格实时计算“需求条目覆盖率”。

    注意：
    这里计算的是 Requirement Item Coverage，
    不是代码覆盖率。

    Coverage =
        当前至少存在 1 条有效 Test Case 的 Requirement 数
        /
        本次全部 Requirement 数
    """

    if not rows:
        return {
            "total_requirements": len(
                requirement_ids
            ),
            "covered_requirements": 0,
            "uncovered_requirements": len(
                requirement_ids
            ),
            "coverage_rate": 0.0,
            "uncovered_requirement_ids": list(
                requirement_ids
            ),
            "invalid_requirement_ids": []
        }

    columns = _get_review_column_names(
        rows
    )

    requirement_id_column = (
        columns["requirement_id"]
    )

    review_status_column = (
        columns["review_status"]
        or
        "审核状态"
    )

    normalized_requirement_ids = []

    for requirement_id in requirement_ids:

        normalized = _normalize_identifier(
            requirement_id
        )

        if (
            normalized
            and
            normalized
            not in normalized_requirement_ids
        ):
            normalized_requirement_ids.append(
                normalized
            )

    if not normalized_requirement_ids:
        return {
            "total_requirements": 0,
            "covered_requirements": 0,
            "uncovered_requirements": 0,
            "coverage_rate": 0.0,
            "uncovered_requirement_ids": [],
            "invalid_requirement_ids": []
        }

    if not requirement_id_column:
        return {
            "total_requirements": len(
                normalized_requirement_ids
            ),
            "covered_requirements": 0,
            "uncovered_requirements": len(
                normalized_requirement_ids
            ),
            "coverage_rate": 0.0,
            "uncovered_requirement_ids": list(
                normalized_requirement_ids
            ),
            "invalid_requirement_ids": []
        }

    valid_requirement_set = set(
        normalized_requirement_ids
    )

    covered_requirement_ids = set()

    invalid_requirement_ids = set()

    for row in rows:

        if only_confirmed:

            review_status = (
                _normalize_identifier(
                    row.get(
                        review_status_column,
                        ""
                    )
                )
            )

            if review_status != "已确认":
                continue

        requirement_id = (
            _normalize_identifier(
                row.get(
                    requirement_id_column,
                    ""
                )
            )
        )

        if not requirement_id:
            continue

        if requirement_id in valid_requirement_set:

            covered_requirement_ids.add(
                requirement_id
            )

        else:

            invalid_requirement_ids.add(
                requirement_id
            )

    uncovered_requirement_ids = [
        requirement_id
        for requirement_id
        in normalized_requirement_ids
        if requirement_id
        not in covered_requirement_ids
    ]

    total_requirements = len(
        normalized_requirement_ids
    )

    covered_requirements = len(
        covered_requirement_ids
    )

    uncovered_requirements = len(
        uncovered_requirement_ids
    )

    coverage_rate = (
        (
            covered_requirements
            /
            total_requirements
        )
        * 100
        if total_requirements
        else 0.0
    )

    return {
        "total_requirements": total_requirements,
        "covered_requirements": covered_requirements,
        "uncovered_requirements": uncovered_requirements,
        "coverage_rate": round(
            coverage_rate,
            2
        ),
        "uncovered_requirement_ids": (
            uncovered_requirement_ids
        ),
        "invalid_requirement_ids": sorted(
            invalid_requirement_ids
        )
    }


def _build_review_traceability(
    rows,
    requirement_ids
):
    """
    根据当前人工审核后的 Test Case，
    实时生成 Requirement -> Test Case Traceability。

    同时明确区分两种状态：

    1. 当前测试集覆盖
       只表示当前测试集中存在至少 1 条 Test Case，
       不代表业务人员已经审核确认。

    2. 已确认覆盖
       只有至少 1 条审核状态为“已确认”的 Test Case，
       才算该 Requirement 已确认覆盖。
    """

    if not rows:
        return [
            {
                "Requirement ID": requirement_id,
                "Current Case Count": 0,
                "Current Test Case IDs": "",
                "Confirmed Case Count": 0,
                "Confirmed Test Case IDs": "",
                "Current Coverage Status": "❌ 无案例",
                "Confirmed Coverage Status": "⏳ 未确认覆盖"
            }
            for requirement_id
            in requirement_ids
        ]

    columns = _get_review_column_names(
        rows
    )

    requirement_id_column = (
        columns["requirement_id"]
    )

    case_id_column = (
        columns["case_id"]
    )

    review_status_column = (
        columns["review_status"]
        or
        "审核状态"
    )

    traceability_map = {}

    for requirement_id in requirement_ids:

        normalized_requirement_id = (
            _normalize_identifier(
                requirement_id
            )
        )

        if normalized_requirement_id:

            traceability_map[
                normalized_requirement_id
            ] = {
                "current": [],
                "confirmed": []
            }

    if (
        not requirement_id_column
        or
        not case_id_column
    ):

        return [
            {
                "Requirement ID": requirement_id,
                "Current Case Count": 0,
                "Current Test Case IDs": "",
                "Confirmed Case Count": 0,
                "Confirmed Test Case IDs": "",
                "Current Coverage Status": "❌ 无法建立追溯",
                "Confirmed Coverage Status": "❌ 无法建立追溯"
            }
            for requirement_id
            in traceability_map
        ]

    for row in rows:

        requirement_id = (
            _normalize_identifier(
                row.get(
                    requirement_id_column,
                    ""
                )
            )
        )

        test_case_id = (
            _normalize_identifier(
                row.get(
                    case_id_column,
                    ""
                )
            )
        )

        if (
            not requirement_id
            or
            not test_case_id
            or
            requirement_id
            not in traceability_map
        ):
            continue

        if (
            test_case_id
            not in traceability_map[
                requirement_id
            ]["current"]
        ):

            traceability_map[
                requirement_id
            ]["current"].append(
                test_case_id
            )

        review_status = (
            _normalize_identifier(
                row.get(
                    review_status_column,
                    ""
                )
            )
        )

        if (
            review_status == "已确认"
            and
            test_case_id
            not in traceability_map[
                requirement_id
            ]["confirmed"]
        ):

            traceability_map[
                requirement_id
            ]["confirmed"].append(
                test_case_id
            )

    traceability_rows = []

    for (
        requirement_id,
        case_groups
    ) in traceability_map.items():

        current_case_ids = (
            case_groups["current"]
        )

        confirmed_case_ids = (
            case_groups["confirmed"]
        )

        traceability_rows.append({
            "Requirement ID": (
                requirement_id
            ),
            "Current Case Count": (
                len(
                    current_case_ids
                )
            ),
            "Current Test Case IDs": (
                ", ".join(
                    current_case_ids
                )
            ),
            "Confirmed Case Count": (
                len(
                    confirmed_case_ids
                )
            ),
            "Confirmed Test Case IDs": (
                ", ".join(
                    confirmed_case_ids
                )
            ),
            "Current Coverage Status": (
                "✅ 有案例"
                if current_case_ids
                else
                "❌ 无案例"
            ),
            "Confirmed Coverage Status": (
                "✅ 已确认覆盖"
                if confirmed_case_ids
                else
                "⏳ 未确认覆盖"
            )
        })

    return traceability_rows



def _calculate_test_type_distribution(
    rows
):
    """
    统计当前人工审核测试集中的
    Positive / Negative / Boundary 分布。

    这是 UAT Test Type Distribution，
    与 Requirement Coverage 是两个不同指标。
    """

    counts = {
        "Positive": 0,
        "Negative": 0,
        "Boundary": 0,
    }

    if not rows:
        return {
            "counts": counts,
            "total": 0,
            "unknown_count": 0,
        }

    columns = _get_review_column_names(
        rows
    )

    test_type_column = (
        columns[
            "test_type"
        ]
    )

    if not test_type_column:
        return {
            "counts": counts,
            "total": 0,
            "unknown_count": len(
                rows
            ),
        }

    unknown_count = 0

    for row in rows:

        test_type = (
            _normalize_identifier(
                row.get(
                    test_type_column,
                    ""
                )
            )
        )

        if test_type in counts:

            counts[
                test_type
            ] += 1

        else:

            unknown_count += 1

    total = sum(
        counts.values()
    )

    return {
        "counts": counts,
        "total": total,
        "unknown_count": unknown_count,
    }


def _render_review_coverage_and_traceability(
    rows
):
    """
    在人工审核工作台中实时展示：

    1. 当前测试集 Requirement Coverage
       - 只表示 Requirement 当前是否存在 Test Case
       - 不代表已经人工审核确认

    2. 已确认 Requirement Coverage
       - 只有“已确认”案例才计入

    3. Requirement -> Test Case Traceability
       - 同时显示 Current 与 Confirmed 两种状态
    """

    summary = (
        st.session_state
        .last_run_summary
        or
        {}
    )

    requirement_ids = list(
        st.session_state
        .review_requirement_ids
    )

    # 老版本运行结果没有 requirement_ids 时，
    # 尝试从 summary 恢复。
    if not requirement_ids:

        requirement_ids = list(
            summary.get(
                "requirement_ids",
                []
            )
        )

    # 再兜底：从 Final UAT 的关联需求列建立基线。
    if (
        not requirement_ids
        and
        st.session_state.last_uat_rows
    ):

        baseline_columns = (
            _get_review_column_names(
                st.session_state
                .last_uat_rows
            )
        )

        requirement_column = (
            baseline_columns[
                "requirement_id"
            ]
        )

        if requirement_column:

            for row in (
                st.session_state
                .last_uat_rows
            ):

                requirement_id = (
                    _normalize_identifier(
                        row.get(
                            requirement_column,
                            ""
                        )
                    )
                )

                if (
                    requirement_id
                    and
                    requirement_id
                    not in requirement_ids
                ):

                    requirement_ids.append(
                        requirement_id
                    )

    if not requirement_ids:

        st.warning(
            ui_t("当前无法取得完整 Requirement ID 基线，"
            "因此暂时不能计算人工审核阶段的 Coverage。")
        )

        return

    st.session_state.review_requirement_ids = (
        requirement_ids
    )

    full_gap_requirement_ids = {
        _normalize_identifier(
            gap.get(
                "requirement_id",
                ""
            )
        )
        for gap in (
            summary.get(
                "requirement_gaps",
                []
            )
            or []
        )
        if (
            isinstance(gap, dict)
            and str(
                gap.get(
                    "gap_scope",
                    ""
                )
                or ""
            ).strip()
            == "Full"
            and _normalize_identifier(
                gap.get(
                    "requirement_id",
                    ""
                )
            )
        )
    }

    executable_requirement_ids = [
        requirement_id
        for requirement_id in requirement_ids
        if _normalize_identifier(
            requirement_id
        )
        not in full_gap_requirement_ids
    ]

    current_coverage = (
        _calculate_review_coverage(
            rows=rows,
            requirement_ids=(
                requirement_ids
            ),
            only_confirmed=False
        )
    )

    executable_current_coverage = (
        _calculate_review_coverage(
            rows=rows,
            requirement_ids=(
                executable_requirement_ids
            ),
            only_confirmed=False
        )
    )

    confirmed_coverage = (
        _calculate_review_coverage(
            rows=rows,
            requirement_ids=(
                requirement_ids
            ),
            only_confirmed=True
        )
    )

    executable_confirmed_coverage = (
        _calculate_review_coverage(
            rows=rows,
            requirement_ids=(
                executable_requirement_ids
            ),
            only_confirmed=True
        )
    )

    traceability_rows = (
        _build_review_traceability(
            rows=rows,
            requirement_ids=(
                requirement_ids
            )
        )
    )

    st.markdown(
        ui_t("#### 人工审核阶段实时 Coverage")
    )

    st.caption(
        ui_t("“当前测试集 Coverage”只表示 Requirement 当前已有 Test Case；"
        "“已确认 Coverage”只统计审核状态为“已确认”的 Test Case。"
        "两者含义不同。")
    )

    coverage_col1, coverage_col2, coverage_col3, coverage_col4 = (
        st.columns(4)
    )

    coverage_col1.metric(
        ui_t("全部 Requirement"),
        current_coverage[
            "total_requirements"
        ]
    )

    coverage_col2.metric(
        ui_t("当前测试集已覆盖"),
        current_coverage[
            "covered_requirements"
        ]
    )

    coverage_col3.metric(
        ui_t("当前测试集 Coverage"),
        (
            f"{current_coverage['coverage_rate']:.2f}%"
        )
    )

    coverage_col4.metric(
        ui_t("已确认 Coverage"),
        (
            f"{confirmed_coverage['coverage_rate']:.2f}%"
        )
    )

    if full_gap_requirement_ids:
        st.caption(
            ui_t("Full Gap 按 Coverage N/A 排除："
            f"{', '.join(sorted(full_gap_requirement_ids))}；"
            "Executable Coverage="
            f"{executable_current_coverage['coverage_rate']:.2f}%；"
            "Executable Confirmed Coverage="
            f"{executable_confirmed_coverage['coverage_rate']:.2f}%.")
        )

    if executable_current_coverage[
        "uncovered_requirement_ids"
    ]:

        st.warning(
            ui_t("当前测试集中尚无 Test Case 的可执行 Requirement：")
            + ", ".join(
                executable_current_coverage[
                    "uncovered_requirement_ids"
                ]
            )
        )

    else:

        st.success(
            ui_t("当前测试集已为全部可执行 Requirement "
            "配置至少 1 条 Test Case。")
        )

    if executable_confirmed_coverage[
        "uncovered_requirement_ids"
    ]:

        st.info(
            ui_t("按“已确认”案例计算，尚未确认覆盖的可执行 Requirement：")
            + ", ".join(
                executable_confirmed_coverage[
                    "uncovered_requirement_ids"
                ]
            )
        )

    else:

        st.success(
            ui_t("所有可执行 Requirement 均已有至少 1 条“已确认”案例，"
            "Executable Confirmed Coverage 为 100%。")
        )

    invalid_requirement_ids = sorted(
        set(
            current_coverage[
                "invalid_requirement_ids"
            ]
        )
        |
        set(
            confirmed_coverage[
                "invalid_requirement_ids"
            ]
        )
    )

    if invalid_requirement_ids:

        st.error(
            ui_t("发现 Test Case 关联了本次 Requirement 集合之外的 ID：")
            + ", ".join(
                invalid_requirement_ids
            )
            + ui_t("。请检查人工新增或编辑的关联需求。")
        )

    with st.expander(ui_t("📈 详细统计、需求覆盖与追溯（点击展开） / Detailed coverage"), expanded=False):
    # -----------------------------------------------------
    # Test Type Distribution
        # -----------------------------------------------------

        distribution = (
            _calculate_test_type_distribution(
                rows
            )
        )

        st.markdown(
            ui_t("#### Test Type Distribution")
        )

        st.caption(
            ui_t("展示当前人工审核测试集中的 Positive / Negative / Boundary "
            "分布；它用于观察测试场景结构，不等同于 Requirement Coverage。")
        )

        distribution_total = (
            distribution[
                "total"
            ]
        )

        distribution_columns = (
            st.columns(3)
        )

        for index, test_type in enumerate([
            "Positive",
            "Negative",
            "Boundary",
        ]):

            count = (
                distribution[
                    "counts"
                ][
                    test_type
                ]
            )

            percentage = (
                (
                    count
                    /
                    distribution_total
                )
                * 100
                if distribution_total
                else 0.0
            )

            distribution_columns[
                index
            ].metric(
                ui_t(test_type),
                count,
                (
                    f"{percentage:.1f}% "
                    + ui_t("of current cases")
                )
            )

        if (
            distribution[
                "unknown_count"
            ] > 0
        ):

            st.warning(
                ui_t("发现 "
                f"{distribution['unknown_count']} "
                "条 Test Case 的 Test Type "
                "不是 Positive / Negative / Boundary，"
                "请检查人工编辑数据。")
            )

        st.markdown(
            ui_t("#### 实时 Requirement ↔ Test Case Traceability")
        )

        st.caption(
            ui_t("Current 表示当前测试集是否已有案例；"
            "Confirmed 表示是否已有至少 1 条案例通过人工确认。")
        )

        # Localized view copy only; never alter traceability source records.
        display_traceability = pd.DataFrame(traceability_rows).copy()
        if st.session_state.get("ui_language", "中文") == "English":
            _status_display_en = {
                "✅ 有案例": "✅ Has cases",
                "❌ 无案例": "❌ No cases",
                "⏳ 未确认覆盖": "⏳ Not confirmed",
                "✅ 已确认覆盖": "✅ Confirmed",
                "❌ 无法建立追溯": "❌ Traceability unavailable",
            }
            for _col in ["Current Coverage Status", "Confirmed Coverage Status"]:
                if _col in display_traceability:
                    display_traceability[_col] = display_traceability[_col].replace(_status_display_en)
        else:
            display_traceability = display_traceability.rename(columns={
                "Requirement ID":"需求编号", "Current Case Count":"当前案例数量",
                "Current Test Case IDs":"当前测试案例编号",
                "Confirmed Case Count":"已确认案例数量",
                "Confirmed Test Case IDs":"已确认测试案例编号",
                "Current Coverage Status":"当前覆盖状态",
                "Confirmed Coverage Status":"已确认覆盖状态",
            })
        _uat_ui_wrapped_readonly_table(display_traceability, height=320)



def refresh_last_uat_cache():
    """
    根据最近一次运行的 Final Excel，
    刷新 session_state 中的 UAT 案例缓存。
    """

    summary = (
        st.session_state
        .last_run_summary
    )

    if not summary:
        return

    final_excel_path = _resolve_project_file(
        summary.get(
            "final_excel_file",
            ""
        )
    )

    if (
        final_excel_path is None
        or
        not final_excel_path.exists()
    ):
        return

    headers, rows = (
        load_uat_excel_for_display(
            final_excel_path
        )
    )

    st.session_state.last_uat_headers = (
        headers
    )

    st.session_state.last_uat_rows = (
        rows
    )

    summary_requirement_ids = list(
        summary.get(
            "requirement_ids",
            []
        )
    )

    if summary_requirement_ids:

        st.session_state.review_requirement_ids = (
            summary_requirement_ids
        )

    else:

        # 兼容旧日志：从 Final UAT 中提取 Requirement ID。
        columns = _get_review_column_names(
            rows
        )

        requirement_id_column = (
            columns["requirement_id"]
        )

        inferred_requirement_ids = []

        if requirement_id_column:

            for row in rows:

                requirement_id = (
                    _normalize_identifier(
                        row.get(
                            requirement_id_column,
                            ""
                        )
                    )
                )

                if (
                    requirement_id
                    and
                    requirement_id
                    not in inferred_requirement_ids
                ):

                    inferred_requirement_ids.append(
                        requirement_id
                    )

        st.session_state.review_requirement_ids = (
            inferred_requirement_ids
        )

    # 仅在新任务尚未建立人工审核数据时初始化。
    # 后续 rerun 不重新覆盖人工修改结果。
    if not st.session_state.review_uat_rows and not st.session_state.get("_uat_review_initialized"):

        st.session_state.review_uat_rows = (
            _ensure_review_fields(
                rows
            )
        )

        st.session_state.review_editor_version += 1
        st.session_state["_uat_review_initialized"] = True


@st.fragment
def render_persistent_uat_table():
    """
    UAT 人工审核工作台。

    支持：
    - 在线编辑
    - 审核状态
    - 删除
    - 新增人工案例
    - 保存不同版本
    - 仅导出已确认案例

    所有数据保存在 session_state，
    点击下载或 Streamlit rerun 后不会消失。
    """

    summary = (
        st.session_state
        .last_run_summary
    )

    if not summary:
        return

    if not st.session_state.review_uat_rows and not st.session_state.get("_uat_review_initialized"):
        refresh_last_uat_cache()

    rows = (
        st.session_state
        .review_uat_rows
    )

    if not rows:
        # Distinguish "pipeline failed / never produced cases" from "the user
        # deleted every case". A failed Run must never show the deletion text.
        _empty_dir = _uat_run_dir(summary)
        _empty_failed = False
        _empty_has_final = False
        if _empty_dir is not None:
            _empty_has_final = (_empty_dir / 'UAT_Final.xlsx').is_file()
            _status_path = _empty_dir / 'final_pipeline_status.json'
            if _status_path.is_file():
                try:
                    _status_obj = json.loads(
                        _status_path.read_text(encoding='utf-8'))
                except (OSError, ValueError, TypeError):
                    _status_obj = {}
                _pipeline_status = str(
                    _status_obj.get('pipeline_status') or '').upper()
                _empty_failed = bool(
                    _pipeline_status in ('EXECUTION_FAILED', 'FAILED',
                                         'BLOCKED', 'GATE_FAILED')
                    or (_pipeline_status and _pipeline_status != 'PASS'
                        and not _status_obj.get('official_pass')))
            if not _empty_has_final:
                _empty_failed = True
        if _empty_failed:
            st.warning(
                '本次 Run 没有生成可审核案例：Pipeline 未通过或未产出 '
                'Final Excel。这不是“用户删除全部案例”。'
                if st.session_state.get('ui_language') == '中文' else
                'This Run produced no reviewable cases: the pipeline did not '
                'pass or did not export a Final Excel. This is not an '
                '"all cases were deleted" state.')
        else:
            st.info(ui_t("当前 Run 的人工审核案例列表为空；已保留删除结果，刷新页面也不会自动把删除的 Case 加回来。"))
        return

    # Baseline is the final generated workbook loaded into the review session;
    # it is read-only reference for change auditing, never written back.
    _review_run_id = str((summary or {}).get("run_id") or "")
    if (st.session_state.get("review_baseline_run_id") != _review_run_id
            or not st.session_state.get("review_baseline_rows")):
        st.session_state.review_baseline_rows = copy.deepcopy(rows)
        st.session_state.review_baseline_run_id = _review_run_id
        st.session_state.last_saved_review_version = ""
        st.session_state.last_saved_review_hash = ""
        st.session_state.last_saved_review_run_id = ""

    # 确保历史缓存也具备审核字段
    rows = _ensure_review_fields(
        rows
    )

    st.session_state.review_uat_rows = (
        rows
    )

    columns = _get_review_column_names(
        rows
    )

    case_id_column = (
        columns["case_id"]
    )

    review_status_column = (
        columns["review_status"]
        or
        "审核状态"
    )

    st.divider()

    st.subheader(
        ui_t("UAT 人工审核工作台")
    )

    st.caption(
        ui_t("这里是 Reviewer Agent + Selective Repair 后的 Final UAT。"
        "业务人员可以继续在线审核、修改、删除、补充人工案例，"
        "并将案例标记为“待审核 / 已确认 / 需修改”。")
    )

    # -----------------------------------------------------
    # 当前审核统计
    # -----------------------------------------------------

    total_count = len(
        rows
    )

    confirmed_count = sum(
        1
        for row in rows
        if (
            str(
                row.get(
                    review_status_column,
                    ""
                )
            )
            .strip()
            == "已确认"
        )
    )

    pending_count = sum(
        1
        for row in rows
        if (
            str(
                row.get(
                    review_status_column,
                    ""
                )
            )
            .strip()
            == "待审核"
        )
    )

    needs_change_count = sum(
        1
        for row in rows
        if (
            str(
                row.get(
                    review_status_column,
                    ""
                )
            )
            .strip()
            == "需修改"
        )
    )

    metric_col1, metric_col2, metric_col3, metric_col4 = (
        st.columns(4)
    )

    metric_col1.metric(
        ui_t("当前案例"),
        total_count
    )

    metric_col2.metric(
        ui_t("已确认"),
        confirmed_count
    )

    metric_col3.metric(
        ui_t("待审核"),
        pending_count
    )

    metric_col4.metric(
        ui_t("需修改"),
        needs_change_count
    )

    with st.expander(ui_t("❔ 查看案例审核操作说明 / How to review"), expanded=False):
        if st.session_state.get("ui_language") == "中文":
            st.info(ui_t("使用上方表格浏览、选择测试案例并修改审核状态。选中一条案例后，可在下方编辑测试场景、前置条件、测试数据、测试步骤和预期结果。审核区域采用局部刷新。"))
        else:
            st.info(
                ui_t("上方列表用于快速浏览、选择案例和修改审核状态。"
            "勾选 1 条案例后，下方会显示“当前选中案例完整内容”，"
            "Scenario、Preconditions、Test Data、Test Steps、Expected Result "
            "都会完整显示并可编辑。"
            "审核区使用局部刷新，不会再把整页跳回上传区域。")
        )

    # -----------------------------------------------------
    # 紧凑案例列表
    #
    # 不再把 Preconditions / Test Data / Test Steps /
    # Expected Result 全部横向塞进一张超宽表。
    #
    # 列表只显示审核时最需要快速浏览的字段；
    # 勾选 1 条后，在下面的“完整内容”区域查看和编辑全部字段。
    # -----------------------------------------------------

    # -----------------------------------------------------
    # 表格快捷操作显示位置
    #
    # 视觉上按钮显示在表格上方；
    # 实际按钮逻辑仍在 data_editor 读取最新选择状态之后执行，
    # 避免“已经勾选但按钮读不到”的问题。
    # -----------------------------------------------------

    toolbar_placeholder = st.empty()

    full_dataframe = pd.DataFrame(
        rows
    )

    compact_columns = []

    for candidate in [
        SELECTION_COLUMN,
        case_id_column,
        columns["requirement_id"],
        columns["scenario"],
        columns["test_type"],
        columns["priority"],
        review_status_column,
    ]:
        if (
            candidate
            and
            candidate in full_dataframe.columns
            and
            candidate not in compact_columns
        ):
            compact_columns.append(
                candidate
            )

    compact_dataframe = full_dataframe[
        compact_columns
    ].copy()

    # View-only replacement of cached demo scenarios; no mutations of session data.
    if st.session_state.get("demo_mode") and "Scenario" in compact_dataframe.columns and "Test Case ID" in compact_dataframe.columns:
        _demo_scenes = {r["Test Case ID"]:r["Scenario"] for r in _demo_cases_display_by_language(st.session_state.get("ui_language","中文"))}
        compact_dataframe["Scenario"] = compact_dataframe["Test Case ID"].map(lambda key: _demo_scenes.get(key, compact_dataframe.loc[compact_dataframe["Test Case ID"] == key, "Scenario"].iloc[0]))
    english_review = st.session_state.get("ui_language") == "English"
    if english_review:
        compact_dataframe[review_status_column] = compact_dataframe[review_status_column].map(
            lambda value: _REVIEW_STATUS_EN.get(value, value)
        )

    # The test-type and priority columns are read-only here. Translate only
    # their display copies, leaving underlying cases and exported files intact.
    if not english_review:
        if columns["test_type"] in compact_dataframe.columns:
            compact_dataframe[columns["test_type"]] = compact_dataframe[columns["test_type"]].map(
                lambda v: {"Positive":"正向测试", "Negative":"负向测试", "Boundary":"边界测试"}.get(v, v)
            )
        if columns["priority"] in compact_dataframe.columns:
            compact_dataframe[columns["priority"]] = compact_dataframe[columns["priority"]].map(
                lambda v: {"High":"高", "Medium":"中", "Low":"低"}.get(v, v)
            )

    column_config = {
        SELECTION_COLUMN: (
            st.column_config.CheckboxColumn(
                ui_t("选择"),
                help=ui_t("勾选 1 条后可查看完整内容、AI 单条重生成；也可勾选多条后删除。"),
                default=False
            )
        ),
        review_status_column: (
            st.column_config.SelectboxColumn(
                ui_t("审核状态"),
                options=(
                    [_REVIEW_STATUS_EN.get(x, x) for x in REVIEW_STATUS_OPTIONS]
                    if english_review else REVIEW_STATUS_OPTIONS
                ),
                required=True,
                width="medium"
            )
        )
    }

    if case_id_column:
        column_config[
            case_id_column
        ] = st.column_config.TextColumn(
            ui_t("Test Case ID"),
            width="small"
        )

    if columns["requirement_id"]:
        column_config[
            columns["requirement_id"]
        ] = st.column_config.TextColumn(
            ui_t("Requirement ID"),
            width="small"
        )

    if columns["scenario"]:
        column_config[
            columns["scenario"]
        ] = st.column_config.TextColumn(
            ui_t("Scenario"),
            width="large"
        )

    if columns["test_type"]:
        column_config[
            columns["test_type"]
        ] = st.column_config.TextColumn(
            ui_t("Type"),
            width="small"
        )

    if columns["priority"]:
        column_config[
            columns["priority"]
        ] = st.column_config.TextColumn(
            ui_t("Priority"),
            width="small"
        )

    compact_disabled_columns = [
        column_name
        for column_name in [
            case_id_column,
            columns["requirement_id"],
            columns["scenario"],
            columns["test_type"],
            columns["priority"],
        ]
        if column_name
    ]

    compact_edited_df = st.data_editor(
        compact_dataframe,
        width="stretch",
        hide_index=True,
        num_rows="fixed",
        height=520,
        row_height=76,  # Taller display rows for multiline scenarios (data unchanged).
        column_config=column_config,
        disabled=compact_disabled_columns,
        key=(
            "uat_review_editor_"
            f"{st.session_state.review_editor_version}_"
            f"{st.session_state.get('ui_language', '中文')}"
        )
    )

    # 把紧凑列表中允许修改的字段
    # （选择 + 审核状态）合并回完整 Test Case 数据。
    compact_records = (
        compact_edited_df
        .to_dict(
            orient="records"
        )
    )

    edited_records = [
        dict(row)
        for row in rows
    ]

    for index, compact_row in enumerate(
        compact_records
    ):

        if index >= len(
            edited_records
        ):
            break

        edited_records[index][
            SELECTION_COLUMN
        ] = bool(
            compact_row.get(
                SELECTION_COLUMN,
                False
            )
        )

        edited_records[index][
            review_status_column
        ] = (
            str(
                compact_row.get(
                    review_status_column,
                    edited_records[index].get(
                        review_status_column,
                        "待审核"
                    )
                )
            ).strip()
            or "待审核"
        )
        if english_review:
            edited_records[index][review_status_column] = _REVIEW_STATUS_ZH.get(
                edited_records[index][review_status_column], edited_records[index][review_status_column]
            )

    st.session_state.review_uat_rows = (
        edited_records
    )
    # 勾选状态只保存在 session_state；是否落盘由分片末尾的指纹判断。
    st.session_state['_uat_last_review_snapshot'] = _uat_review_snapshot(
        edited_records)

    # -----------------------------------------------------
    # 表格快捷操作
    #
    # 页面显示在表格上方，但逻辑在读取 data_editor 最新状态后执行。
    # -----------------------------------------------------

    # Older pre-chat Runs can be edited/downloaded, but must never borrow the
    # current sidebar's model/Prompt for one-case AI regeneration.
    _current_review_run_dir = _resolve_project_file((summary or {}).get('run_output_dir',''))
    _legacy_review_without_model = False
    if _current_review_run_dir is not None and _current_review_run_dir.is_dir():
        from src.uat_chat.assistant import run_manifest, ROUTES
        try:
            _review_manifest = run_manifest(_current_review_run_dir)
            if not bool(_review_manifest.get('demo_mode')):
                _m = str(_review_manifest.get('model') or '').strip().lower()
                _v = str(_review_manifest.get('generator_prompt_version') or '').strip().upper()
                _legacy_review_without_model = (_v not in ROUTES.get(_m, {}))
        except (OSError, ValueError, RuntimeError):
            # Renamed pre-chat Runs can still be edited and downloaded, but
            # NEVER borrow the current sidebar's model for AI regeneration.
            _legacy_review_without_model = True
    with toolbar_placeholder.container():
        if _legacy_review_without_model:
            st.info(ui_t('这次历史生成未保存可验证的原模型和 Prompt：人工编辑、新增、删除、审核及下载正常开放；AI 单条重新生成已禁用。'))
        st.caption(
            ui_t("快捷操作：勾选案例后可删除或 AI 单条重生成；"
            "勾选 1 条还会在下方展开完整内容编辑区。")
        )

        action_col1, action_col2, action_col3, action_col4, action_col5 = (
            st.columns(5)
        )

        # -----------------------------------------------------
        # 新增人工案例：打开表单，不再直接生成空白行
        # -----------------------------------------------------

        with action_col1:

            if st.button(
                ui_t("＋ 新增人工案例"),
                width="stretch"
            ):
                st.session_state.show_manual_case_form = (
                    not st.session_state.show_manual_case_form
                )
                st.session_state.show_regeneration_panel = False

        # -----------------------------------------------------
        # 删除选中案例
        # -----------------------------------------------------

        with action_col2:

            if st.button(
                ui_t("删除选中案例"),
                width="stretch"
            ):

                current_rows = [
                    dict(row)
                    for row in (
                        st.session_state
                        .review_uat_rows
                    )
                ]

                selected_rows = [
                    row
                    for row in current_rows
                    if bool(
                        row.get(
                            SELECTION_COLUMN,
                            False
                        )
                    )
                ]

                if not selected_rows:

                    st.warning(
                        ui_t("请先在表格第一列勾选需要删除的案例。")
                    )

                else:

                    remaining_rows = [
                        {
                            **row,
                            SELECTION_COLUMN: False
                        }
                        for row in current_rows
                        if not bool(
                            row.get(
                                SELECTION_COLUMN,
                                False
                            )
                        )
                    ]

                    _set_review_rows(
                        remaining_rows
                    )

                    st.session_state.show_manual_case_form = False
                    st.session_state.show_regeneration_panel = False

                    _rerun_review_fragment()

        # -----------------------------------------------------
        # AI 单条重生成：先检查选中数量，再打开意见面板
        # -----------------------------------------------------

        with action_col3:

            if st.button(
                ui_t("AI 重新生成选中案例"),
                width="stretch",
                type="secondary",
                disabled=_legacy_review_without_model,
                help=('旧历史缺少原生成模型/Prompt 记录，禁止借用当前模型。'
                      if _legacy_review_without_model else None),
            ):

                current_rows = [
                    dict(row)
                    for row in (
                        st.session_state
                        .review_uat_rows
                    )
                ]

                selected_rows = [
                    row
                    for row in current_rows
                    if bool(
                        row.get(
                            SELECTION_COLUMN,
                            False
                        )
                    )
                ]

                if len(selected_rows) == 0:

                    st.warning(
                        ui_t("请先在表格第一列勾选 1 条需要重新生成的 Test Case。")
                    )

                    st.session_state.show_regeneration_panel = False

                elif len(selected_rows) > 1:

                    st.warning(
                        ui_t("一次只能重新生成 1 条 Test Case，"
                        "请只保留一个勾选。")
                    )

                    st.session_state.show_regeneration_panel = False

                else:

                    st.session_state.show_regeneration_panel = True
                    st.session_state.show_manual_case_form = False

        # -----------------------------------------------------
        # 人工修订版本：必须显式点击“保存人工修订版本”才写盘。
        # UAT_Initial / UAT_Final 永远不被这里写入。
        # -----------------------------------------------------
        with action_col4:
            current_rows = st.session_state.get("review_uat_rows") or []
            review_hash = _review_rows_hash(current_rows)
            version_path = _next_review_version_path()
            unsaved = bool(
                current_rows
                and review_hash != str(
                    st.session_state.get("last_saved_review_hash") or ""))
            if unsaved:
                st.warning(ui_t("有未保存的人工修订更改。"))
            if st.button(
                    ui_t("保存人工修订版本"),
                    width="stretch",
                    disabled=version_path is None,
                    key="save_manual_review_version"):
                if version_path is None:
                    st.error(ui_t("当前 Run 没有可验证的审核目录，保存已停止。"))
                else:
                    review_binary = _rows_to_excel_bytes(
                        current_rows, sheet_title="Final Regenerated")
                    _uat_commit_review_download(
                        str(version_path), review_binary,
                        str((st.session_state.get("last_run_summary") or {}).get("run_id") or ""),
                        review_hash)
                    _save_error = st.session_state.get(
                        "_uat_review_download_error")
                    if _save_error:
                        st.error(_save_error)
                    else:
                        st.success(ui_t("人工修订版本已保存：") + version_path.name)
                        st.rerun()

        with action_col5:
            _review_dir = _get_review_directory()
            _versions = []
            if _review_dir is not None:
                _versions = sorted(
                    _review_dir.glob("UAT_Reviewed_v*_generated.xlsx"))
            _saved_raw = str(
                st.session_state.get("last_saved_review_version") or "")
            _saved_path = Path(_saved_raw) if _saved_raw else None
            if _versions:
                _version_names = [path.name for path in _versions]
                _last_name = _saved_path.name if _saved_path else ""
                _selected_index = (
                    _version_names.index(_last_name)
                    if _last_name in _version_names else len(_version_names) - 1)
                _selected_name = st.selectbox(
                    ui_t("人工修订版本"),
                    options=_version_names,
                    index=_selected_index,
                    key="saved_review_version_select")
                _selected_path = _review_dir / _selected_name
                st.download_button(
                    label=ui_t("下载已保存人工修订版本"),
                    data=_selected_path.read_bytes(),
                    file_name=_selected_path.name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    key="download_saved_review_version",
                    width="stretch",
                )
            else:
                st.button(
                    ui_t("下载已保存人工修订版本"),
                    disabled=True, width="stretch")
            _review_download_error = st.session_state.pop("_uat_review_download_error", None)
            if _review_download_error:
                st.error(_review_download_error)

    # -----------------------------------------------------
    # 当前选中案例完整内容
    #
    # 列表中只保留摘要字段。
    # 当且仅当勾选 1 条 Test Case 时，
    # 在这里完整显示并编辑所有业务字段。
    # -----------------------------------------------------

    current_detail_rows = [
        dict(row)
        for row in (
            st.session_state
            .review_uat_rows
        )
    ]

    selected_detail_indexes = [
        index
        for index, row in enumerate(
            current_detail_rows
        )
        if bool(
            row.get(
                SELECTION_COLUMN,
                False
            )
        )
    ]

    if len(selected_detail_indexes) == 1:

        selected_detail_index = (
            selected_detail_indexes[0]
        )

        selected_detail_row = dict(
            current_detail_rows[
                selected_detail_index
            ]
        )

        selected_detail_columns = (
            _get_review_column_names(
                [selected_detail_row]
            )
        )

        selected_detail_case_id = (
            _normalize_identifier(
                selected_detail_row.get(
                    selected_detail_columns[
                        "case_id"
                    ],
                    ""
                )
            )
            if selected_detail_columns[
                "case_id"
            ]
            else ""
        )

        selected_detail_requirement_id = (
            _normalize_identifier(
                selected_detail_row.get(
                    selected_detail_columns[
                        "requirement_id"
                    ],
                    ""
                )
            )
            if selected_detail_columns[
                "requirement_id"
            ]
            else ""
        )

        st.markdown(
            ui_t("#### 当前选中案例完整内容")
        )

        st.caption(
            ui_t("这里用于查看和编辑完整文字。"
            "Case ID 与 Requirement ID 保持只读，"
            "避免破坏 Requirement ↔ Test Case Traceability。")
        )

        with st.form(
            (
                "selected_case_detail_form_"
                f"{selected_detail_case_id}_"
                f"{st.session_state.review_editor_version}"
            )
        ):

            id_col1, id_col2 = st.columns(2)

            with id_col1:

                st.text_input(
                    ui_t("Test Case ID"),
                    value=(
                        selected_detail_case_id
                    ),
                    disabled=True
                )

            with id_col2:

                st.text_input(
                    ui_t("Requirement ID"),
                    value=(
                        selected_detail_requirement_id
                    ),
                    disabled=True
                )

            detail_scenario = st.text_area(
                ui_t("Scenario"),
                value=(
                    str(
                        selected_detail_row.get(
                            selected_detail_columns[
                                "scenario"
                            ],
                            ""
                        )
                    )
                    if selected_detail_columns[
                        "scenario"
                    ]
                    else ""
                ),
                height=110
            )

            detail_preconditions = st.text_area(
                ui_t("Preconditions"),
                value=(
                    str(
                        selected_detail_row.get(
                            selected_detail_columns[
                                "preconditions"
                            ],
                            ""
                        )
                    )
                    if selected_detail_columns[
                        "preconditions"
                    ]
                    else ""
                ),
                height=150
            )

            detail_test_data = st.text_area(
                ui_t("Test Data"),
                value=(
                    str(
                        selected_detail_row.get(
                            selected_detail_columns[
                                "test_data"
                            ],
                            ""
                        )
                    )
                    if selected_detail_columns[
                        "test_data"
                    ]
                    else ""
                ),
                height=160
            )

            detail_steps = st.text_area(
                ui_t("Test Steps"),
                value=(
                    str(
                        selected_detail_row.get(
                            selected_detail_columns[
                                "steps"
                            ],
                            ""
                        )
                    )
                    if selected_detail_columns[
                        "steps"
                    ]
                    else ""
                ),
                height=220
            )

            detail_expected = st.text_area(
                ui_t("Expected Result"),
                value=(
                    str(
                        selected_detail_row.get(
                            selected_detail_columns[
                                "expected"
                            ],
                            ""
                        )
                    )
                    if selected_detail_columns[
                        "expected"
                    ]
                    else ""
                ),
                height=170
            )

            detail_meta_col1, detail_meta_col2, detail_meta_col3 = (
                st.columns(3)
            )

            current_test_type = (
                str(
                    selected_detail_row.get(
                        selected_detail_columns[
                            "test_type"
                        ],
                        "Positive"
                    )
                ).strip()
                if selected_detail_columns[
                    "test_type"
                ]
                else "Positive"
            )

            if current_test_type not in [
                "Positive",
                "Negative",
                "Boundary"
            ]:
                current_test_type = "Positive"

            current_priority = (
                str(
                    selected_detail_row.get(
                        selected_detail_columns[
                            "priority"
                        ],
                        "Medium"
                    )
                ).strip()
                if selected_detail_columns[
                    "priority"
                ]
                else "Medium"
            )

            if current_priority not in [
                "High",
                "Medium",
                "Low"
            ]:
                current_priority = "Medium"

            current_review_status = (
                str(
                    selected_detail_row.get(
                        selected_detail_columns[
                            "review_status"
                        ]
                        or
                        review_status_column,
                        "待审核"
                    )
                ).strip()
                or "待审核"
            )

            if (
                current_review_status
                not in REVIEW_STATUS_OPTIONS
            ):
                current_review_status = "待审核"

            with detail_meta_col1:

                detail_test_type = st.selectbox(
                    ui_t("Test Type"),
                    options=[
                        "Positive",
                        "Negative",
                        "Boundary"
                    ],
                    index=[
                        "Positive",
                        "Negative",
                        "Boundary"
                    ].index(
                        current_test_type
                    ),
                    format_func=_uat_field_label
                )

            with detail_meta_col2:

                detail_priority = st.selectbox(
                    ui_t("Priority"),
                    options=[
                        "High",
                        "Medium",
                        "Low"
                    ],
                    index=[
                        "High",
                        "Medium",
                        "Low"
                    ].index(
                        current_priority
                    ),
                    format_func=_uat_field_label
                )

            with detail_meta_col3:

                detail_review_status = st.selectbox(
                    ui_t("审核状态"),
                    options=(
                        REVIEW_STATUS_OPTIONS
                    ),
                    index=(
                        REVIEW_STATUS_OPTIONS.index(
                            current_review_status
                        )
                    ),
                    format_func=ui_t
                )

            # ---- Business requirement + AC, merged into the save area ----
            # Only the semantic attribution is used here; the old keyword
            # candidate list was noise and is no longer shown. The main results
            # page never displays a verdict either.
            _ac_summary = st.session_state.get('last_run_summary') or {}
            _ac_run_id = str(_ac_summary.get('run_id') or '')
            _ac_folder = _uat_bank_verified_folder(_ac_run_id) if _ac_run_id else None
            _ac_info = (
                _uat_bank_read_ac_attribution(_ac_folder, _ac_run_id, selected_detail_case_id)
                if _ac_folder is not None else {}
            )
            if _ac_info and _ac_info.get('generated'):
                st.markdown(ui_t("**业务需求与验收条件**"))
                st.write(ui_t("Requirement：")
                         + str(selected_detail_requirement_id or '—'))
                if _ac_info.get('ac_ref'):
                    st.write(ui_t("对应：") + _ac_info['ac_ref'])
                else:
                    st.caption(ui_t("生成器没有给出验收条件归属。"))
                _ac_editable = (
                    str((st.session_state.get('last_run_summary') or {}).get('run_id') or '')
                    == str(_ac_run_id)
                    and st.session_state.get('last_run_status') != 'running'
                )
                # Each decision saves through an on_click callback, so the click
                # needs one fragment rerun and no explicit st.rerun().
                _uat_bank_case_ac_review_in_form(
                    _ac_run_id, selected_detail_case_id,
                    selected_detail_requirement_id, _ac_editable)
                if _ac_info.get('ac_reason'):
                    st.markdown(ui_t("**理由**"))
                    st.write(_ac_info['ac_reason'])

            save_detail = st.form_submit_button(
                ui_t("保存当前案例修改"),
                width="stretch",
                type="primary"
            )

        if save_detail:

            if (
                selected_detail_columns[
                    "scenario"
                ]
                and
                not str(
                    detail_scenario
                ).strip()
            ):

                st.error(
                    ui_t("Scenario 不能为空。")
                )

            elif (
                selected_detail_columns[
                    "steps"
                ]
                and
                not str(
                    detail_steps
                ).strip()
            ):

                st.error(
                    ui_t("Test Steps 不能为空。")
                )

            elif (
                selected_detail_columns[
                    "expected"
                ]
                and
                not str(
                    detail_expected
                ).strip()
            ):

                st.error(
                    ui_t("Expected Result 不能为空。")
                )

            else:

                updated_detail_row = dict(
                    selected_detail_row
                )

                # -----------------------------------------
                # 已确认案例的内容一旦发生实质修改，
                # 必须重新审核。
                #
                # 只改变“审核状态”本身不算内容修改；
                # Scenario / Preconditions / Test Data /
                # Steps / Expected / Type / Priority 任一变化
                # 都会触发状态重置。
                # -----------------------------------------

                original_business_values = {
                    "scenario": (
                        str(
                            selected_detail_row.get(
                                selected_detail_columns[
                                    "scenario"
                                ],
                                ""
                            )
                        ).strip()
                        if selected_detail_columns[
                            "scenario"
                        ]
                        else ""
                    ),
                    "preconditions": (
                        str(
                            selected_detail_row.get(
                                selected_detail_columns[
                                    "preconditions"
                                ],
                                ""
                            )
                        ).strip()
                        if selected_detail_columns[
                            "preconditions"
                        ]
                        else ""
                    ),
                    "test_data": (
                        str(
                            selected_detail_row.get(
                                selected_detail_columns[
                                    "test_data"
                                ],
                                ""
                            )
                        ).strip()
                        if selected_detail_columns[
                            "test_data"
                        ]
                        else ""
                    ),
                    "steps": (
                        str(
                            selected_detail_row.get(
                                selected_detail_columns[
                                    "steps"
                                ],
                                ""
                            )
                        ).strip()
                        if selected_detail_columns[
                            "steps"
                        ]
                        else ""
                    ),
                    "expected": (
                        str(
                            selected_detail_row.get(
                                selected_detail_columns[
                                    "expected"
                                ],
                                ""
                            )
                        ).strip()
                        if selected_detail_columns[
                            "expected"
                        ]
                        else ""
                    ),
                    "test_type": (
                        current_test_type
                    ),
                    "priority": (
                        current_priority
                    ),
                }

                new_business_values = {
                    "scenario": str(
                        detail_scenario
                    ).strip(),
                    "preconditions": str(
                        detail_preconditions
                    ).strip(),
                    "test_data": str(
                        detail_test_data
                    ).strip(),
                    "steps": str(
                        detail_steps
                    ).strip(),
                    "expected": str(
                        detail_expected
                    ).strip(),
                    "test_type": (
                        detail_test_type
                    ),
                    "priority": (
                        detail_priority
                    ),
                }

                business_content_changed = (
                    original_business_values
                    !=
                    new_business_values
                )

                original_review_status = (
                    current_review_status
                )

                final_detail_review_status = (
                    detail_review_status
                )

                if (
                    business_content_changed
                    and
                    original_review_status
                    == "已确认"
                ):

                    final_detail_review_status = (
                        "待审核"
                    )

                    st.session_state.last_review_status_reset_case_id = (
                        selected_detail_case_id
                    )

                if selected_detail_columns[
                    "scenario"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "scenario"
                        ]
                    ] = str(
                        detail_scenario
                    ).strip()

                if selected_detail_columns[
                    "preconditions"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "preconditions"
                        ]
                    ] = str(
                        detail_preconditions
                    ).strip()

                if selected_detail_columns[
                    "test_data"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "test_data"
                        ]
                    ] = str(
                        detail_test_data
                    ).strip()

                if selected_detail_columns[
                    "steps"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "steps"
                        ]
                    ] = str(
                        detail_steps
                    ).strip()

                if selected_detail_columns[
                    "expected"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "expected"
                        ]
                    ] = str(
                        detail_expected
                    ).strip()

                if selected_detail_columns[
                    "test_type"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "test_type"
                        ]
                    ] = (
                        detail_test_type
                    )

                if selected_detail_columns[
                    "priority"
                ]:

                    updated_detail_row[
                        selected_detail_columns[
                            "priority"
                        ]
                    ] = (
                        detail_priority
                    )

                updated_detail_row[
                    selected_detail_columns[
                        "review_status"
                    ]
                    or
                    review_status_column
                ] = (
                    final_detail_review_status
                )

                # 保存后收起当前案例详情：清掉勾选，让工作台回到列表视图。
                # 如需继续编辑，重新勾选该案例即可重新展开。
                updated_detail_row[
                    SELECTION_COLUMN
                ] = False

                updated_rows = [
                    dict(row)
                    for row in (
                        st.session_state
                        .review_uat_rows
                    )
                ]

                updated_rows[
                    selected_detail_index
                ] = updated_detail_row

                _set_review_rows(
                    updated_rows
                )

                _rerun_review_fragment()

    elif len(
        selected_detail_indexes
    ) > 1:

        st.info(
            ui_t("当前选择了多条 Test Case。"
            "多选可用于批量删除；"
            "如需查看完整内容或 AI 单条重生成，请只勾选 1 条。")
        )

    else:

        st.caption(
            ui_t("提示：在上方列表第一列勾选 1 条 Test Case，"
            "即可在这里查看完整内容并编辑。")
        )

    # -----------------------------------------------------
    # 人工新增 Test Case 表单
    #
    # Requirement ID 必须从本次 Requirement 集合中选择，
    # 不允许手工输入不存在的 REQ-xxx。
    # -----------------------------------------------------

    if st.session_state.show_manual_case_form:

        st.markdown(
            ui_t("#### 新增人工 Test Case")
        )

        st.caption(
            ui_t("Requirement ID 使用下拉选择，"
            "避免人工输入不存在的 Requirement。"
            "新增案例的 Case ID 由系统自动生成，审核状态默认为“待审核”。")
        )

        requirement_options = list(
            st.session_state.review_requirement_ids
        )

        if not requirement_options:

            requirement_options = list(
                (
                    st.session_state
                    .last_run_summary
                    or {}
                ).get(
                    "requirement_ids",
                    []
                )
            )

        if not requirement_options:

            requirement_id_column = (
                columns["requirement_id"]
            )

            if requirement_id_column:

                for row in edited_records:

                    requirement_id = (
                        _normalize_identifier(
                            row.get(
                                requirement_id_column,
                                ""
                            )
                        )
                    )

                    if (
                        requirement_id
                        and
                        requirement_id
                        not in requirement_options
                    ):
                        requirement_options.append(
                            requirement_id
                        )

        if not requirement_options:

            st.error(
                ui_t("当前无法取得本次 Requirement ID，"
                "因此不能新增人工 Test Case。")
            )

        else:

            with st.form(
                "manual_case_form",
                clear_on_submit=True
            ):

                manual_requirement_id = st.selectbox(
                    ui_t("关联 Requirement *"),
                    options=requirement_options
                )

                manual_scenario = st.text_input(
                    ui_t("测试场景 *"),
                    placeholder=ui_t("例如：访客填写完整预约信息后提交预约")
                )

                manual_preconditions = st.text_area(
                    ui_t("前置条件"),
                    placeholder=ui_t(
                        "每行一个条件，例如：\n"
                        "员工已登录\n"
                        "系统中不存在同日有效预约"
                    )
                )

                manual_test_data = st.text_area(
                    ui_t("测试数据"),
                    placeholder=ui_t(
                        "可填写 JSON 或键值文本，例如：\n"
                        '{"访客姓名": "张三", "来访日期": "2026-09-20"}'
                    )
                )

                manual_steps = st.text_area(
                    ui_t("测试步骤 *"),
                    placeholder=ui_t(
                        "每行一个步骤，例如：\n"
                        "填写访客信息\n"
                        "选择来访日期\n"
                        "提交预约"
                    )
                )

                manual_expected = st.text_area(
                    ui_t("预期结果 *"),
                    placeholder=ui_t("填写业务上可验证的预期结果")
                )

                form_col1, form_col2 = st.columns(2)

                with form_col1:

                    manual_test_type = st.selectbox(
                        ui_t("案例类型"),
                        options=[
                            "Positive",
                            "Negative",
                            "Boundary"
                        ]
                    )

                with form_col2:

                    manual_priority = st.selectbox(
                        ui_t("优先级"),
                        options=[
                            "High",
                            "Medium",
                            "Low"
                        ]
                    )

                submit_col1, submit_col2 = st.columns(2)

                with submit_col1:

                    submit_manual_case = (
                        st.form_submit_button(
                            ui_t("确认新增"),
                            width="stretch",
                            type="primary"
                        )
                    )

                with submit_col2:

                    cancel_manual_case = (
                        st.form_submit_button(
                            ui_t("取消"),
                            width="stretch"
                        )
                    )

            if cancel_manual_case:

                st.session_state.show_manual_case_form = False
                _rerun_review_fragment()

            if submit_manual_case:

                if not str(
                    manual_scenario
                ).strip():

                    st.error(
                        ui_t("请填写测试场景。")
                    )

                elif not str(
                    manual_steps
                ).strip():

                    st.error(
                        ui_t("请填写测试步骤。")
                    )

                elif not str(
                    manual_expected
                ).strip():

                    st.error(
                        ui_t("请填写预期结果。")
                    )

                elif not case_id_column:

                    st.error(
                        ui_t("当前表格没有 Case ID 列，"
                        "无法生成 MANUAL-TC 编号。")
                    )

                else:

                    current_rows = [
                        dict(row)
                        for row in (
                            st.session_state
                            .review_uat_rows
                        )
                    ]

                    headers = list(
                        current_rows[0].keys()
                    )

                    new_row = {
                        header: ""
                        for header in headers
                    }

                    new_row[
                        SELECTION_COLUMN
                    ] = False

                    new_row[
                        case_id_column
                    ] = (
                        _next_manual_case_id(
                            current_rows,
                            case_id_column
                        )
                    )

                    if columns["requirement_id"]:

                        new_row[
                            columns["requirement_id"]
                        ] = manual_requirement_id

                    if columns["scenario"]:

                        new_row[
                            columns["scenario"]
                        ] = str(
                            manual_scenario
                        ).strip()

                    if columns["preconditions"]:

                        new_row[
                            columns["preconditions"]
                        ] = str(
                            manual_preconditions
                        ).strip()

                    if columns["test_data"]:

                        new_row[
                            columns["test_data"]
                        ] = str(
                            manual_test_data
                        ).strip()

                    if columns["steps"]:

                        new_row[
                            columns["steps"]
                        ] = str(
                            manual_steps
                        ).strip()

                    if columns["expected"]:

                        new_row[
                            columns["expected"]
                        ] = str(
                            manual_expected
                        ).strip()

                    if columns["test_type"]:

                        new_row[
                            columns["test_type"]
                        ] = manual_test_type

                    if columns["priority"]:

                        new_row[
                            columns["priority"]
                        ] = manual_priority

                    new_row[
                        review_status_column
                    ] = "待审核"

                    current_rows.append(
                        new_row
                    )

                    _set_review_rows(
                        current_rows
                    )

                    st.session_state.show_manual_case_form = False

                    _rerun_review_fragment()

    # -----------------------------------------------------
    # AI 单条重新生成意见面板
    #
    # 位置紧跟在表格操作按钮后，
    # 不再放到 Coverage / Traceability 下面。
    # -----------------------------------------------------

    if st.session_state.show_regeneration_panel:

        current_rows = [
            dict(row)
            for row in (
                st.session_state
                .review_uat_rows
            )
        ]

        selected_rows = [
            row
            for row in current_rows
            if bool(
                row.get(
                    SELECTION_COLUMN,
                    False
                )
            )
        ]

        if len(selected_rows) != 1:

            st.session_state.show_regeneration_panel = False

        else:

            selected_columns = (
                _get_review_column_names(
                    selected_rows
                )
            )

            selected_case_id = (
                _normalize_identifier(
                    selected_rows[0].get(
                        selected_columns["case_id"],
                        ""
                    )
                )
                if selected_columns["case_id"]
                else ""
            )

            selected_requirement_id = (
                _normalize_identifier(
                    selected_rows[0].get(
                        selected_columns["requirement_id"],
                        ""
                    )
                )
                if selected_columns["requirement_id"]
                else ""
            )

            st.markdown(
                ui_t("#### AI 重新生成指定案例")
            )

            st.write(
                ("Current selection: " if st.session_state.get("ui_language") == "English"
                 else "当前选中：")
                + f"**{selected_case_id}** ({selected_requirement_id})"
            )

            st.caption(
                ui_t("只重新生成这一条；"
                "Case ID 和 Requirement ID 保持不变，"
                "其他 Test Case 不修改。"
                "重新生成后审核状态自动回到“待审核”。")
            )

            if st.session_state.demo_mode:

                st.info(
                    ui_t("Demo 模式不会调用真实 AI，"
                    "只模拟“单条替换 + 状态重置”。")
                )

            with st.form(
                "regenerate_selected_case_form"
            ):

                regeneration_feedback = st.text_area(
                    ui_t("重新生成意见（可选）"),
                    placeholder=ui_t(
                        "例如：测试步骤过于笼统，请让步骤更可执行；"
                        "不要添加需求中没有的业务规则。"
                    )
                )

                regenerate_col1, regenerate_col2 = (
                    st.columns(2)
                )

                with regenerate_col1:

                    confirm_regenerate = (
                        st.form_submit_button(
                            ui_t("确认 AI 重新生成"),
                            width="stretch",
                            type="primary"
                        )
                    )

                with regenerate_col2:

                    cancel_regenerate = (
                        st.form_submit_button(
                            ui_t("取消"),
                            width="stretch"
                        )
                    )

            if cancel_regenerate:

                st.session_state.show_regeneration_panel = False
                _rerun_review_fragment()

            if confirm_regenerate:

                try:

                    with st.spinner(
                        "Generator Agent is regenerating the selected test case..."
                        if st.session_state.get("ui_language") == "English"
                        else "Generator Agent 正在定向重新生成选中的 Test Case..."
                    ):

                        updated_rows, regenerated_case_id = (
                            _regenerate_selected_review_case(
                                rows=current_rows,
                                human_feedback=regeneration_feedback
                            )
                        )

                    st.session_state.last_regenerated_case_id = (
                        regenerated_case_id
                    )

                    _set_review_rows(
                        updated_rows
                    )

                    st.session_state.show_regeneration_panel = False

                    _rerun_review_fragment()

                except Exception as exc:

                    st.error(
                        ui_t("AI 单条重新生成失败："
                        f"{exc}")
                    )

    # -----------------------------------------------------
    # 最近保存 / 最近重生成提示
    # -----------------------------------------------------

    if (
        st.session_state
        .last_saved_review_version
    ):

        st.caption(
            ui_t("最近保存版本：")
            + (
                st.session_state
                .last_saved_review_version
            )
        )

    if (
        st.session_state
        .last_regenerated_case_id
    ):

        st.success(
            ui_t("最近一次已重新生成："
            f"{st.session_state.last_regenerated_case_id}。"
            "请重新人工审核该案例。")
        )

    if (
        st.session_state
        .last_review_status_reset_case_id
    ):

        st.warning(
            ui_t("案例 "
            f"{st.session_state.last_review_status_reset_case_id} "
            "原状态为“已确认”，但内容已发生修改；"
            "系统已自动重置为“待审核”，请重新确认。")
        )

        st.session_state.last_review_status_reset_case_id = ""

    # -----------------------------------------------------
    # 实时 Coverage + Traceability
    #
    # 所有 Test Case 操作完成后，再查看 Coverage 与追溯变化。
    # -----------------------------------------------------

    _render_review_coverage_and_traceability(
        st.session_state.review_uat_rows
    )

    # -----------------------------------------------------
    # 已确认案例导出
    # -----------------------------------------------------

    current_rows = (
        st.session_state
        .review_uat_rows
    )

    confirmed_rows = [
        row
        for row in current_rows
        if (
            str(
                row.get(
                    review_status_column,
                    ""
                )
            )
            .strip()
            == "已确认"
        )
    ]

    st.markdown(
        ui_t("#### 确认后导出")
    )

    if confirmed_rows:

        st.write(
            ui_t(f"当前共有 {len(confirmed_rows)} 条案例已确认，"
            "正式导出只包含这些已确认案例。")
        )

        confirmed_excel_bytes = (
            _rows_to_excel_bytes(
                rows=confirmed_rows,
                sheet_title=(
                    "Confirmed UAT"
                )
            )
        )

        st.download_button(
            label=ui_t("下载已确认 UAT Excel"),
            data=(
                confirmed_excel_bytes
            ),
            file_name=(
                "UAT_Confirmed.xlsx"
            ),
            mime=(
                "application/"
                "vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            key="download_confirmed_uat",
            on_click="ignore"
        )

        if st.button(
            ui_t("保存 Confirmed Excel 到本次运行目录")
        ):

            review_dir = (
                _get_review_directory()
            )

            if review_dir is None:

                st.error(
                    ui_t("无法确定本次运行目录。")
                )

            else:

                confirmed_path = (
                    review_dir
                    / "UAT_Confirmed.xlsx"
                )

                _write_rows_to_excel(
                    rows=confirmed_rows,
                    output_path=confirmed_path,
                    sheet_title=(
                        "Confirmed UAT"
                    )
                )

                st.session_state.confirmed_excel_path = (
                    str(
                        confirmed_path
                    )
                )

                st.success(
                    ui_t("Confirmed Excel 已保存："
                    f"{confirmed_path}")
                )

    else:

        st.warning(
            ui_t("目前没有“已确认”案例。"
            "请先在表格的审核状态中将需要正式导出的案例标记为“已确认”。")
        )

    if (
        st.session_state
        .confirmed_excel_path
    ):

        st.caption(
            ui_t("Confirmed 文件：")
            + (
                st.session_state
                .confirmed_excel_path
            )
        )

    # 分片重跑不会走到页面底部的保存逻辑，所以这里补一次。
    # 但只有“案例内容/版本/开关”真的变化时才写盘：勾选、切换选中行、
    # 展开折叠等纯界面操作不再序列化整份工作区。
    _fingerprint = _uat_workspace_fingerprint()
    if st.session_state.get('_uat_workspace_fingerprint') != _fingerprint:
        _uat_checkpoint()
        st.session_state['_uat_workspace_fingerprint'] = _fingerprint


def build_run_summary(
    lines,
    input_file_name,
    return_code
):
    """
    根据 ai_main.py 最终日志，
    生成可以长期显示在网页上的任务摘要。
    """

    requirement_count = _parse_int_value(
        _last_log_value(
            lines,
            "处理 Requirement 数量："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "本次处理 Requirement 数量："
            )
        )
    )

    requirement_ids = _parse_list_value(
        _last_log_value(
            lines,
            "本次 Requirement："
        )
    )

    requirement_source_mode = (
        _last_log_value(
            lines,
            "Requirement Source Mode："
        )
        or "AUTO_ENHANCED"
    )

    initial_test_case_count = _parse_int_value(
        _last_log_value(
            lines,
            "Initial UAT 数量："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "Generator Agent Initial Test Case 数量："
            ),
            default=_parse_int_value(
                _last_log_value(
                    lines,
                    "[LangGraph] Generated Test Case Count:"
                )
            )
        )
    )

    final_test_case_count = _parse_int_value(
        _last_log_value(
            lines,
            "Final UAT 数量："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "Selective Repair 后 Final Test Case 数量："
            ),
            default=_parse_int_value(
                _last_log_value(
                    lines,
                    "当前保留 AI Test Case 数量："
                )
            )
        )
    )

    graph_execution_status = (
        _last_log_value(
            lines,
            "Graph Execution Status："
        )
        or
        (
            "COMPLETED"
            if return_code == 0
            else "FAILED"
        )
    )

    # graph_status 保留为“语义质量门状态”，用于兼容旧历史。
    # 不再把 FAIL 解读为程序执行失败。
    graph_status = (
        _last_log_value(
            lines,
            "Graph Semantic Quality Gate："
        )
        or
        _last_log_value(
            lines,
            "Graph 最终状态："
        )
        or
        _last_log_value(
            lines,
            "Batch Graph 最终状态："
        )
        or
        "UNKNOWN"
    )

    initial_coverage_rate = _parse_float_value(
        _last_log_value(
            lines,
            "Initial Requirement Coverage："
        )
    )

    final_coverage_rate = _parse_float_value(
        _last_log_value(
            lines,
            "Final Requirement Coverage："
        ),
        default=_parse_float_value(
            _last_log_value(
                lines,
                "Requirement Coverage："
            )
        )
    )

    python_quality_pass = _parse_int_value(
        _last_log_value(
            lines,
            "Python Quality PASS："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "质量检查通过："
            )
        )
    )

    python_quality_fail = _parse_int_value(
        _last_log_value(
            lines,
            "Python Quality FAIL："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "质量检查失败："
            )
        )
    )

    reviewer_status = (
        _last_log_value(
            lines,
            "Final Reviewer Agent Semantic Review："
        )
        or
        _last_log_value(
            lines,
            "Final Batch Semantic Review："
        )
        or
        "UNKNOWN"
    )

    review_attempts = _parse_int_value(
        _last_log_value(
            lines,
            "总 Review Attempt："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "总 Review Attempt 数量："
            )
        )
    )

    repair_count = _parse_int_value(
        _last_log_value(
            lines,
            "Selective Repair 次数："
        ),
        default=_parse_int_value(
            _last_log_value(
                lines,
                "Selective Repair Count:"
            )
        )
    )

    deleted_count = _parse_int_value(
        _last_log_value(
            lines,
            "自动删除 Test Case 数量："
        )
    )

    deleted_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Deleted Test Case IDs:"
        )
    )

    manual_review_ids = _parse_list_value(
        _last_log_value(
            lines,
            "需要 Manual Review 的 Test Case："
        )
        or
        _last_log_value(
            lines,
            "Manual Review Test Case IDs:"
        )
    )

    semantic_issue_count = _parse_int_value(
        _last_log_value(
            lines,
            "Semantic Review Issue 数量："
        )
    )

    # 实际执行的 Rewrite Case 数量。
    # 新版 Batch Repair 每 5 条最多只调用 1 次大模型，
    # 因此 Rewrite Case 数与 AI 调用次数必须分开统计。
    rewritten_count_values = [
        _parse_int_value(
            log_line.split(
                "[LangGraph] Rewritten Count:",
                1
            )[-1]
        )
        for log_line in lines
        if "[LangGraph] Rewritten Count:" in log_line
    ]

    if rewritten_count_values:
        executed_rewrite_count = sum(
            rewritten_count_values
        )
    else:
        # 兼容旧日志。
        executed_rewrite_count = sum(
            1
            for log_line in lines
            if "[LangGraph] Rewriting:" in log_line
        )

    repair_batch_count = sum(
        1
        for log_line in lines
        if (
            "[LangGraph] Repair Batch "
            in log_line
            and "| Targets:" in log_line
        )
    )

    ai_call_source_counts = {}

    # 新版 CodeBuddyClient 会在真正启动 CLI 前记录 Call Attempt，
    # 因此 Timeout Retry / 失败尝试也能计入真实调用次数。
    for log_line in lines:
        if (
            "[CodeBuddy] Call Attempt #"
            not in log_line
            or "| Source:" not in log_line
        ):
            continue

        source = (
            log_line.split(
                "| Source:",
                1
            )[-1]
            .strip()
        )

        if not source:
            continue

        ai_call_source_counts[source] = (
            ai_call_source_counts.get(
                source,
                0
            )
            + 1
        )

    # 兼容旧日志：没有 Call Attempt 时退回 Usage 成功调用记录。
    if not ai_call_source_counts:
        for log_line in lines:
            marker = "[CodeBuddy Usage] Source:"

            if marker not in log_line:
                continue

            source = (
                log_line.split(
                    marker,
                    1
                )[-1]
                .strip()
            )

            if not source:
                continue

            ai_call_source_counts[source] = (
                ai_call_source_counts.get(
                    source,
                    0
                )
                + 1
            )

    ai_call_total = sum(
        ai_call_source_counts.values()
    )

    requirement_gaps = (
        _parse_requirement_gaps_from_logs(
            lines
        )
    )

    full_gap_requirement_ids = list(
        dict.fromkeys(
            str(
                gap.get(
                    "requirement_id",
                    ""
                )
                or ""
            ).strip()
            for gap in requirement_gaps
            if (
                isinstance(gap, dict)
                and str(
                    gap.get(
                        "gap_scope",
                        ""
                    )
                    or ""
                ).strip()
                == "Full"
                and str(
                    gap.get(
                        "requirement_id",
                        ""
                    )
                    or ""
                ).strip()
            )
        )
    )

    full_gap_count = len(
        full_gap_requirement_ids
    )

    executable_requirement_count = max(
        0,
        int(
            requirement_count
            or 0
        )
        - full_gap_count
    )

    raw_covered_requirement_count = max(
        0,
        min(
            int(
                requirement_count
                or 0
            ),
            int(
                round(
                    float(
                        final_coverage_rate
                        or 0.0
                    )
                    * int(
                        requirement_count
                        or 0
                    )
                    / 100.0
                )
            )
        )
    )

    executable_covered_requirement_count = min(
        executable_requirement_count,
        raw_covered_requirement_count
    )

    executable_coverage_rate = (
        round(
            executable_covered_requirement_count
            / executable_requirement_count
            * 100.0,
            2
        )
        if executable_requirement_count > 0
        else None
    )

    duplicate_findings = (
        _parse_duplicate_findings_from_logs(
            lines
        )
    )

    # 最终 Reviewer 仍待处理的建议。
    # 这和前面已经实际执行过的 Selective Repair 分开统计。
    final_pending_rewrite_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Rewrite IDs:"
        )
    )

    final_pending_delete_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Delete IDs:"
        )
    )

    final_pending_manual_review_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Manual Review IDs:"
        )
    )

    final_pending_requirement_manual_review_ids = _parse_list_value(
        _last_log_value(
            lines,
            "Final Pending Requirement Manual Review IDs:"
        )
        or
        _last_log_value(
            lines,
            "需要 Requirement-level Manual Review："
        )
    )

    rewrite_targets = _parse_list_value(
        _last_log_value(
            lines,
            "[LangGraph] Rewrite Targets:"
        )
    )

    delete_targets = _parse_list_value(
        _last_log_value(
            lines,
            "[LangGraph] Delete Targets:"
        )
    )

    manual_targets = _parse_list_value(
        _last_log_value(
            lines,
            "[LangGraph] Manual Review Targets:"
        )
    )

    run_output_dir = (
        _last_log_value(
            lines,
            "运行结果目录："
        )
        or
        _last_log_value(
            lines,
            "本次结果目录："
        )
    )

    initial_excel_file = (
        _last_log_value(
            lines,
            "Initial Excel 文件："
        )
        or
        _last_log_value(
            lines,
            "✅ Initial Excel 导出成功："
        )
    )

    final_excel_file = (
        _last_log_value(
            lines,
            "Final Excel 文件："
        )
        or
        _last_log_value(
            lines,
            "✅ Final Excel 导出成功："
        )
    )

    _backend_gate_dir = _resolve_project_file(run_output_dir)
    backend_final_gate = _load_backend_final_gate(_backend_gate_dir)
    final_status_source = (
        "BACKEND_FINAL_GATE" if backend_final_gate
        else "LEGACY_LOG_INFERENCE")

    has_pending_auto_fix = bool(
        final_pending_rewrite_ids
        or final_pending_delete_ids
    )

    has_manual_or_gap = bool(
        final_pending_manual_review_ids
        or final_pending_requirement_manual_review_ids
        or requirement_gaps
    )

    if backend_final_gate:
        final_pipeline_status = str(
            backend_final_gate.get("pipeline_status") or "NEEDS_REVIEW")
    elif (
        return_code != 0
        or str(
            graph_execution_status
        ).upper() == "FAILED"
    ):
        final_pipeline_status = "EXECUTION_FAILED"
    elif has_pending_auto_fix:
        final_pipeline_status = "NEEDS_REPAIR"
    elif (
        has_manual_or_gap
        or semantic_issue_count > 0
    ):
        final_pipeline_status = "COMPLETED_WITH_GAPS"
    else:
        # A legacy Run has no backend Final Gate.  Excel existence or old log
        # inference must not be presented as a newly verified PASS.
        final_pipeline_status = "LEGACY_UNVERIFIED"

    return {
        "pipeline_completed": (
            return_code == 0
        ),
        "input_file": (
            input_file_name
        ),
        "requirement_count": (
            requirement_count
        ),
        "requirement_ids": (
            requirement_ids
        ),
        "requirement_source_mode": (
            requirement_source_mode
        ),
        "initial_test_case_count": (
            initial_test_case_count
        ),
        "final_test_case_count": (
            final_test_case_count
        ),
        "graph_execution_status": (
            graph_execution_status
        ),
        "graph_status": (
            graph_status
        ),
        "final_pipeline_status": (
            final_pipeline_status
        ),
        "backend_final_gate": backend_final_gate,
        "final_status_source": final_status_source,
        "initial_coverage_rate": (
            initial_coverage_rate
        ),
        "final_coverage_rate": (
            final_coverage_rate
        ),
        "python_quality_pass": (
            python_quality_pass
        ),
        "python_quality_fail": (
            python_quality_fail
        ),
        "reviewer_status": (
            reviewer_status
        ),
        "review_attempts": (
            review_attempts
        ),
        "repair_count": (
            repair_count
        ),
        "repair_batch_count": (
            repair_batch_count
        ),
        "deleted_count": (
            deleted_count
        ),
        "deleted_ids": (
            deleted_ids
        ),
        "manual_review_ids": (
            manual_review_ids
        ),
        "semantic_issue_count": (
            semantic_issue_count
        ),
        "executed_rewrite_count": (
            executed_rewrite_count
        ),
        "ai_call_total": (
            ai_call_total
        ),
        "ai_call_source_counts": (
            ai_call_source_counts
        ),
        "requirement_gaps": (
            requirement_gaps
        ),
        "full_gap_requirement_ids": (
            full_gap_requirement_ids
        ),
        "full_gap_count": (
            full_gap_count
        ),
        "executable_requirement_count": (
            executable_requirement_count
        ),
        "executable_coverage_rate": (
            executable_coverage_rate
        ),
        "duplicate_findings": (
            duplicate_findings
        ),
        "final_pending_rewrite_ids": (
            final_pending_rewrite_ids
        ),
        "final_pending_delete_ids": (
            final_pending_delete_ids
        ),
        "final_pending_manual_review_ids": (
            final_pending_manual_review_ids
        ),
        "final_pending_requirement_manual_review_ids": (
            final_pending_requirement_manual_review_ids
        ),
        "rewrite_targets": (
            rewrite_targets
        ),
        "delete_targets": (
            delete_targets
        ),
        "manual_targets": (
            manual_targets
        ),
        "run_output_dir": (
            run_output_dir
        ),
        "initial_excel_file": (
            initial_excel_file
        ),
        "final_excel_file": (
            final_excel_file
        ),
        "document_parsed": any(
            "文档解析成功"
            in log_line
            for log_line in lines
        ),
        "python_requirement_extraction_completed": any(
            (
                "Python 初步提取 Requirement 数量"
                in log_line
            )
            or
            (
                "提取 Requirement 数量"
                in log_line
                and
                "AI 语义增强后"
                not in log_line
            )
            for log_line in lines
        ),
        "ai_requirement_extraction_completed": any(
            "AI Requirement Extraction 完成"
            in log_line
            for log_line in lines
        ),
        "requirement_validation_completed": any(
            "有效 Requirement 数量"
            in log_line
            for log_line in lines
        ),
        "generator_completed": any(
            "[LangGraph] Generated Test Case Count:"
            in log_line
            for log_line in lines
        ),
        "python_quality_completed": any(
            "[LangGraph] Python Quality PASS:"
            in log_line
            for log_line in lines
        ),
        "reviewer_completed": any(
            "[LangGraph] Semantic Review Passed:"
            in log_line
            for log_line in lines
        ),
        "coverage_completed": any(
            "AI Coverage Analysis"
            in log_line
            for log_line in lines
        ),
        "traceability_completed": any(
            "AI Traceability Matrix"
            in log_line
            for log_line in lines
        ),
        "initial_excel_completed": any(
            "Initial Excel 导出成功"
            in log_line
            for log_line in lines
        ),
        "final_excel_completed": any(
            "Final Excel 导出成功"
            in log_line
            for log_line in lines
        )
    }


def _uat_classify_failure(message):
    """把原始错误归类成「哪个环节 + 什么类型」，只做归类，不编造原因。"""
    text = str(message or '')
    low = text.lower()
    if '403' in low or 'insufficient' in low or 'quota' in low or '余额' in text:
        return ('模型调用失败 · 账户额度不足（HTTP 403）',
                '这是 API 账户余额/额度问题，与已生成的 Run 文件无关；充值或更换 Key 后重试。')
    if '401' in low or 'unauthorized' in low or 'invalid api key' in low or 'api key' in low:
        return ('模型调用失败 · API Key 无效或缺失',
                '检查环境变量/配置中的 API Key 是否有效。')
    if '429' in low or 'rate limit' in low:
        return ('模型调用失败 · 触发限流（HTTP 429）',
                '稍后重试，或降低并发/批次大小。')
    if 'timeout' in low or 'timed out' in low:
        return ('模型调用超时', '稍后重试；必要时减小单批需求数量。')
    if 'connect' in low or 'network' in low or 'ssl' in low or 'proxy' in low:
        return ('网络连接失败', '检查网络、代理或防火墙设置。')
    if ('json' in low and ('parse' in low or 'decode' in low)) or 'schema' in low:
        return ('模型输出格式错误', '重试；持续出现时更换模型或检查 Prompt 版本。')
    return ('生成阶段报错', '查看下面的原始错误文本定位具体原因。')





def _uat_redact_log_text(value):
    """Redact common credentials before displaying or downloading a log."""
    text = str(value or '')
    text = re.sub(r'(?i)(authorization|api[_-]?key|access[_-]?token|bearer)'
                  r'(\s*[:=]\s*)\S+', r'\1\2[REDACTED]', text)
    text = re.sub(r'(?i)\bsk-[A-Za-z0-9_-]{8,}\b', '[REDACTED]', text)
    return text


def _uat_failure_log_sources(summary):
    """Read only this Run's or this active job's approved log files."""
    sources = []
    seen = set()
    folder = _uat_run_dir(summary)
    if folder is not None:
        for name in ('pipeline_stdout.log', 'pipeline.log', 'generation.log'):
            path = folder / name
            if path.is_file() and not path.is_symlink():
                sources.append((path, f'Run/{name}'))
                seen.add(path.resolve())
    job_id = str((summary or {}).get('job_id') or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', job_id):
        return sources
    job_dir = (PROJECT_ROOT / 'data' / 'output' / 'pipeline_jobs'
               / job_id).resolve()
    if job_dir.parent != (PROJECT_ROOT / 'data' / 'output'
                          / 'pipeline_jobs').resolve():
        return sources
    path = job_dir / 'pipeline.log'
    if not path.is_file() or path.is_symlink() or path.resolve() in seen:
        return sources
    status = {}
    try:
        status = json.loads((job_dir / 'status.json').read_text(
            encoding='utf-8'))
    except (OSError, ValueError, TypeError, UnicodeError):
        status = {}
    if not isinstance(status, dict) or status.get('job_id') != job_id:
        return sources
    sources.append((path, f'pipeline_jobs/{job_id}/pipeline.log'))
    return sources


def _uat_failure_stage(summary, text):
    """Best-effort stage label from existing log markers; never invent one."""
    known = (
        (r'Requirement Parsing|parse.*document|Document parsed', 'Requirement Parsing'),
        (r'Requirement Enhancement|enhanc', 'Semantic Enhancement'),
        (r'Requirement.*Valid|integrity', 'Requirement Validation'),
        (r'Batch Planning|Adaptive Generation|generation_batch', 'Batch Planning'),
        (r'Generator|DirectAPI|CodeBuddy CLI', 'LLM Generation'),
        (r'Reviewer|semantic review', 'Reviewer'),
        (r'Selective Repair|Ordinary Repair', 'Ordinary Repair'),
        (r'Gate 1|Issue Escalation', 'Issue Gate 1'),
        (r'BoundedBankReAct|ReAct', 'Bounded ReAct'),
        (r'Gate 2|second_repair', 'Issue Gate 2'),
        (r'Extra Repair', 'Extra Repair'),
        (r'Candidate Valid|validate_cases', 'Candidate Validation'),
        (r'Final Valid|final_validation', 'Final Validation'),
        (r'Excel|export', 'Excel Export'),
    )
    best_pos = -1
    best_label = 'Unknown'
    for pattern, label in known:
        for match in re.finditer(pattern, text, re.IGNORECASE):
            if match.start() >= best_pos:
                best_pos = match.start()
                best_label = label
    return best_label


def _uat_render_failure_reason(summary):
    """只读展示本次失败的「哪个环节 + 什么错误」，来自本 Run 的失败批次文件。

    不推测原因、不改任何文件；目的只是让业务人员能直接看到“哪里出错”。
    """
    folder = _uat_run_dir(summary)
    errors: list[str] = []
    stages: list[str] = []
    failed_files: list[str] = []
    affected: list[str] = []
    failure_logs = _uat_failure_log_sources(summary)
    if folder is not None:
        batch_dir = folder / 'generation_batches'
        if batch_dir.is_dir() and not batch_dir.is_symlink():
            for path in sorted(batch_dir.glob('*_failed.json')):
                failed_files.append(path.name)
                try:
                    payload = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError, UnicodeError):
                    continue
                if not isinstance(payload, dict):
                    continue
                message = str(payload.get('error') or '').strip()
                if message and message not in errors:
                    errors.append(message)
                if 'Generator Agent（AI 生成批次）' not in stages:
                    stages.append('Generator Agent（AI 生成批次）')
                for rid in (payload.get('requirement_ids') or []):
                    if str(rid) not in affected:
                        affected.append(str(rid))
    reason = str((summary or {}).get('error') or '').strip()
    if reason and reason not in errors:
        errors.insert(0, reason)

    log_text = ''
    log_sources = []
    for path, label in failure_logs:
        try:
            if (path.is_symlink() or not path.is_file()
                    or path.stat().st_size > 32 * 1024 * 1024):
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
        except (OSError, UnicodeError, ValueError):
            continue
        log_text += '\n' + text
        log_sources.append((path, label, text))

    headline, advice = _uat_classify_failure(errors[0] if errors else '')
    if not stages and log_text:
        detected = _uat_failure_stage(summary, log_text)
        if detected != 'Unknown':
            stages.append(detected)
    with st.expander(
            ui_t('❌ 查看本次失败原因（哪个环节出错 · 只读）'),
            expanded=bool(errors or stages or log_text)):
        if not errors and not stages and not log_text:
            st.info(ui_t('本次 Run 没有记录到具体错误信息；'
                         '日志文件不存在或尚未生成。'))
        st.markdown('**' + ui_t('当前 Run ID') + '：** '
                    + str((summary or {}).get('run_id') or '—'))
        if (summary or {}).get('job_id'):
            st.markdown('**' + ui_t('后台任务 ID') + '：** '
                        + str(summary.get('job_id')))
        st.markdown('**' + ui_t('失败环节') + '：** '
                    + ('、'.join(stages) if stages else ui_t('Unknown（无法从日志确定）')))
        st.markdown('**' + ui_t('Pipeline 最终状态') + '：** '
                    + str((summary or {}).get('pipeline_status')
                          or (summary or {}).get('status') or '—'))
        if errors:
            st.markdown('**' + ui_t('失败类型') + '：** ' + headline)
        if affected:
            st.markdown('**' + ui_t('受影响需求') + '：** ' + '、'.join(affected))
        # 显示本次实际使用的模型与网关：401/403 时能一眼看出是哪个端点拒绝了 Key。
        if folder is not None:
            manifest_path = folder / 'experiment_config.json'
            if manifest_path.is_file():
                try:
                    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                except (OSError, ValueError, UnicodeError):
                    manifest = {}
                if isinstance(manifest, dict):
                    endpoint, provider = '', ''
                    try:
                        from src.llm.model_registry import get_api_model_config
                        _conf = get_api_model_config(str(manifest.get('model') or ''))
                        endpoint, provider = str(_conf.base_url or ''), str(_conf.provider or '')
                    except (ValueError, TypeError, ImportError):
                        pass
                    st.markdown(
                        '**' + ui_t('本次模型') + '：** ' + str(manifest.get('model') or '—')
                        + '　·　**' + ui_t('后端') + '：** '
                        + str(manifest.get('llm_backend') or '—')
                        + '　·　**' + ui_t('网关') + '：** '
                        + (provider + ' ' + endpoint if endpoint else '—'))
        if errors:
            st.warning(advice)
            st.caption(ui_t('以下为本次 Run 实际记录的原始错误，未经改写。'))
            for message in errors:
                st.code(_uat_redact_log_text(message), language='text')
        if failed_files:
            st.caption(ui_t('失败批次文件：') + '、'.join(failed_files))

        if not log_sources:
            st.info(ui_t('日志文件不存在或尚未生成。'))
        else:
            st.caption(ui_t('以下日志严格来自本次 Run / 本次后台任务，'
                            '默认显示最近 200 行。'))
            for path, label, text in log_sources:
                st.markdown('**' + ui_t('日志文件') + '：** `' + label + '`')
            combined = _uat_redact_log_text('\n'.join(
                text for _, _, text in log_sources))
            tail = combined.splitlines()[-200:]
            st.code('\n'.join(tail), language='text')
            st.download_button(
                ui_t('下载完整日志'),
                data=combined.encode('utf-8'),
                file_name='pipeline_failure.log',
                mime='text/plain',
                key='failure_log_download_' + str(
                    (summary or {}).get('run_id')
                    or (summary or {}).get('job_id') or 'current'),
            )


_BACKEND_FINAL_GATE_STATUSES = {
    "PASS", "COMPLETED_WITH_GAPS", "COMPLETED_WITH_REVIEW", "INCOMPLETE",
    "NEEDS_REVIEW", "TECHNICAL_FAILURE", "EXECUTION_FAILED",
}


def _load_backend_final_gate(folder):
    """Read the backend Final Gate only from the verified Run folder."""
    if folder is None:
        return None
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir():
        return None
    path = folder / "final_pipeline_status.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError, UnicodeError):
        return None
    if not isinstance(payload, dict):
        return None
    status = str(payload.get("pipeline_status") or "").upper()
    if status not in _BACKEND_FINAL_GATE_STATUSES:
        return None
    return payload


def _uat_render_backend_audits(folder):
    """Read-only audit pane backed by backend JSON files."""
    if folder is None:
        return
    folder = Path(folder)
    gate = _load_backend_final_gate(folder)
    coverage = None
    coverage_path = folder / "bank_v1" / "final_ac_coverage.json"
    if not coverage_path.is_file():
        coverage_path = (folder / "enhancement_integrity"
                         / "final_ac_coverage.json")
    if coverage_path.is_file():
        try:
            coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            coverage = None
    guard = None
    for relative in (
            "bank_v1/enhancement_integrity_report.json",
            "enhancement_integrity/enhancement_integrity_report.json"):
        path = folder / relative
        if path.is_file():
            try:
                guard = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError):
                guard = None
            if guard:
                break
    ac_identity = None
    ac_path = folder / "bank_v1" / "ac_identity_check.json"
    if ac_path.is_file():
        try:
            ac_identity = json.loads(ac_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            ac_identity = None
    if ac_identity is None and guard:
        ac_identity = guard.get("ac_identity")

    with st.expander(ui_t("后端 Final Gate / AC Coverage / Enhancement Guard"),
                     expanded=False):
        if gate:
            st.markdown(
                _uat_clarification_text("**Pipeline 最终状态：**",
                                        "**Pipeline Status:**")
                + f" `{gate.get('pipeline_status')}`")
            st.caption(
                ui_t("PASS 只代表本地 Pipeline 后端门禁通过，不代表真实银行 UAT 已完成。"))
            reasons = gate.get("blocking_reasons") or []
            if reasons:
                st.markdown(ui_t("**阻断原因**"))
                for item in reasons[:20]:
                    _reason = item.get('message')
                    if st.session_state.get("ui_language") == "English":
                        _reason = _UAT_GATE_REASON_EN.get(
                            str(item.get('code') or ''), _reason)
                    st.write(
                        f"- `{item.get('code')}` · {item.get('check')} · "
                        f"{_reason}")
        else:
            st.info(ui_t("该 Run 没有后端 Final Gate 状态文件；不显示新规则 PASS。"))
        if guard:
            st.markdown(
                _uat_clarification_text("**增强完整性校验：**",
                                        "**Enhancement Guard:**")
                + f" `{guard.get('overall_status')}`")
            st.caption(
                _uat_clarification_text("已核验增强需求：", "Verified Enhanced: ")
                + f"{len(guard.get('verified_requirements') or [])}"
                + _uat_clarification_text(" | 已批准澄清：",
                                          " | approved clarifications: ")
                + f"{guard.get('approved_clarification_count', 0)}")
        if ac_identity:
            st.markdown(
                _uat_clarification_text("**AC 身份校验：**",
                                        "**AC Identity:**")
                + f" `{ac_identity.get('overall_status')}`")
        if coverage:
            st.markdown(
                _uat_clarification_text("**最终 AC 覆盖率：**",
                                        "**Final AC Coverage:**")
                + " "
                f"`{coverage.get('candidate_coverage_status')}` | "
                f"formal={coverage.get('total_formal_acs')} | "
                f"candidate={coverage.get('candidate_covered_ac_count')} | "
                f"uncovered={coverage.get('candidate_uncovered_ac_count')} | "
                f"invalid_refs={coverage.get('invalid_case_reference_count')} | "
                f"technical={coverage.get('technical_failure_ac_count')}")
            st.caption(ui_t("Candidate Coverage 不等于 Reviewer/Validator 质量通过。"))

    plan_path = folder / "generation_plan.json"
    if plan_path.is_file():
        try:
            plan = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            plan = {}
        gaps = plan.get("requirement_gaps") or []
        if gaps:
            with st.expander(ui_t("Requirement / AC Gap 明细"), expanded=False):
                for gap in gaps[:100]:
                    if not isinstance(gap, dict):
                        continue
                    st.write(
                        f"- `{gap.get('requirement_id')}` · "
                        f"`{gap.get('gap_scope')}` · "
                        f"scope_basis=`{gap.get('scope_basis')}` · "
                        f"batch=`{gap.get('source_batch_id') or ''}` · "
                        f"AC={gap.get('original_ac_indices') or []}")
                    reason = str(gap.get("reason") or "").strip()
                    if reason:
                        st.caption(reason[:500])


def _uat_run_dir(summary):
    """Find active Run by immutable manifest identity, not Windows folder name."""
    if not isinstance(summary, dict):
        return None
    run_id = str(summary.get('run_id') or '').strip()
    folder = _uat_resolve_run_folder(RUNS_DIR, run_id)
    if folder is None:
        return None
    previous = str(summary.get('run_output_dir') or '')
    if previous:
        old = Path(previous)
        old = (old if old.is_absolute() else PROJECT_ROOT / old).resolve()
        if old.parent != RUNS_DIR.resolve():
            return None
        # An existing different Run must never masquerade as a renamed path.
        if old != folder and (old.exists() or old.is_symlink()):
            return None
    return folder


# ---------------------------------------------------------
# Original UAT completion history: independent per-Run backup.
# This never replaces UAT_Final.xlsx, review snapshots or chat memory.
# ---------------------------------------------------------
def _uat_generation_history_dir(summary):
    """Resolve only a real, completed Run inside this project's runs folder."""
    if not isinstance(summary, dict) or not summary.get('pipeline_completed'):
        return None
    folder = _uat_run_dir(summary)
    if folder is None:
        run_id = str(summary.get('run_id') or '').strip()
        if re.fullmatch(r'(?:\d{8}_\d{6}|demo_[A-Za-z0-9_]+|[0-9a-f]{32})',
                        run_id):
            folder = _uat_resolve_run_folder(RUNS_DIR, run_id)
            if folder is None:
                return None
        else:
            return None
    if folder.is_symlink() or not (folder / 'UAT_Final.xlsx').is_file():
        return None
    return folder


def _uat_save_generation_history_copy(summary, log_lines):
    """Keep an immutable raw log + original metrics even if web state changes."""
    folder = _uat_generation_history_dir(summary)
    if folder is None or not isinstance(log_lines, (list, tuple)) or not log_lines:
        return False
    original_id = str(summary.get('run_id') or '')
    if not original_id or _uat_verified_folder_id(RUNS_DIR, folder) != original_id:
        return False
    archive_dir = folder / 'uat_chat'
    archive_dir.mkdir(parents=True, exist_ok=True)
    summary_file = archive_dir / 'original_completion_summary_backup.json'
    log_file = archive_dir / 'original_completion_full_backup.log'
    # A saved original is never overwritten by later edits, history visits,
    # resuming an already finished Run or a Streamlit widget rerun.
    if summary_file.is_file() and log_file.is_file():
        return True
    original = dict(summary)
    original.update(run_id=original_id, pipeline_completed=True,
                    run_output_dir=str(folder.relative_to(PROJECT_ROOT)))
    original.pop('_uat_history_selection', None)
    original.pop('_uat_history_reconstructed', None)
    original.pop('_uat_history_log_recovered', None)
    original_log = '\n'.join(str(line) for line in log_lines) + '\n'
    from uuid import uuid4
    for target, content in (
        (log_file, original_log),
        (summary_file, json.dumps(original, ensure_ascii=False, indent=2, default=str)),
    ):
        if target.is_file():
            continue
        temp = target.with_name(target.name + '.' + uuid4().hex + '.tmp')
        try:
            temp.write_text(content, encoding='utf-8')
            # Never clobber another completed archive, including concurrent tabs.
            if not target.exists():
                try:
                    os.link(temp, target)  # atomic create-if-absent on Windows/NTFS
                except (OSError, NotImplementedError):
                    if not target.exists():
                        os.replace(temp, target)
        finally:
            temp.unlink(missing_ok=True)
    return summary_file.is_file() and log_file.is_file()


def _uat_read_saved_generation(folder):
    """Read a verified per-Run original, preferring the longer complete backup."""
    try:
        original = _uat_read_original_generation(PROJECT_ROOT, folder)
    except (OSError, ValueError, TypeError, RuntimeError):
        original = None  # An older archive may still enforce folder == Run ID.
    folder = Path(folder).resolve()
    if folder.parent != RUNS_DIR.resolve() or not folder.is_dir():
        return None
    base = folder / 'uat_chat'
    summary_file = base / 'original_completion_summary_backup.json'
    log_file = base / 'original_completion_full_backup.log'
    if not summary_file.is_file() or not log_file.is_file():
        return original
    try:
        summary = json.loads(summary_file.read_text(encoding='utf-8'))
        lines = log_file.read_text(encoding='utf-8', errors='replace').splitlines()
    except (OSError, ValueError, TypeError):
        return original
    if (not isinstance(summary, dict) or not summary.get('pipeline_completed')
            or str(summary.get('run_id')) != _uat_verified_folder_id(RUNS_DIR, folder) or not lines):
        return original
    backup = {'summary': summary, 'log_lines': lines}
    if isinstance(original, dict) and len(original.get('log_lines') or []) >= len(lines):
        return original
    return backup


def _uat_run_ids_in_generation_log(lines):
    """Extract Run IDs only from diagnostic Run declarations and output paths.

    Production writes the authoritative ID through ``UAT_APP_RUN_ID``, so the
    web must accept ANY safe Run ID here, not only the legacy timestamp form.
    """
    ids = set()
    declaration = re.compile(
        r'(?:^|[\s\]\[>|（(])(?:本次)?运行\s*ID\s*[：:]\s*([^\s,;，；、]+)')
    for raw in lines:
        line = str(raw).strip()
        for match in declaration.finditer(line):
            run_id = _uat_valid_run_id(match.group(1))
            if run_id:
                ids.add(run_id)
        for pattern in (
            r'(?:^|\]\s*)Run\s*ID\s*[：:]\s*([^\s,;，；、]+)',
            r'(?:^|\]\s*)(?:本次)?(?:运行结果目录|结果目录|Run output directory)\s*[：:]'
            r'[^\r\n]*?[\\/]runs[\\/]([^\s\\/"\'<>|]+)',
            r'(?<![A-Za-z0-9_])(?:data[\\/]output[\\/])?runs[\\/]([^\s\\/"\'<>|]+)',
        ):
            for match in re.finditer(pattern, line, re.IGNORECASE):
                run_id = _uat_valid_run_id(match.group(1))
                if run_id:
                    ids.add(run_id)
    return ids


def _uat_read_verified_run_log(run_dir):
    """Locate the exact original full log; never associate a different Run.

    The detached worker stores logs under pipeline_jobs/<job_id>/pipeline.log,
    while ai_main creates runs/<YYYYMMDD_HHMMSS> itself. Some CodeBuddy/Run
    versions do not print an explicit Run ID. For those versions, a completed
    worker can be associated ONLY when both start and finish times agree and
    it is the uniquely closest completed Run; otherwise leave it unmatched.
    """
    run_dir = Path(run_dir).resolve()
    if (run_dir.parent != RUNS_DIR.resolve() or run_dir.is_symlink()
            or not (run_dir / 'UAT_Final.xlsx').is_file()):
        return None

    def _time(value):
        if not isinstance(value, str) or not value.strip():
            return None
        try:
            parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
            return parsed.astimezone().replace(tzinfo=None) if parsed.tzinfo else parsed
        except ValueError:
            return None

    def _run_start(folder):
        folder_id = _uat_verified_folder_id(RUNS_DIR, folder) or ''
        match = re.search(r'(?<!\d)(\d{8}_\d{6})(?!\d)', folder_id)
        if not match:
            return None
        try:
            return datetime.strptime(match.group(1), '%Y%m%d_%H%M%S')
        except ValueError:
            return None

    def _input_agrees(job_config):
        # Compare only source filenames, never assume a renamed Run's file.
        meta_path = run_dir / 'experiment_config.json'
        try:
            meta = json.loads(meta_path.read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError):
            return True
        if not isinstance(meta, dict):
            return True
        run_name = str(meta.get('input_file_name') or meta.get('input_filename') or '').strip()
        job_name = str(job_config.get('input_name') or '').strip()
        if run_name and job_name:
            return Path(run_name).name.casefold() == Path(job_name).name.casefold()
        return True

    def _job_time_match(job_config, job_status):
        # Exact log Run ID is best. Without it, require independent time
        # evidence from job timestamps and UAT_Final.xlsx written by ai_main.
        run_started = _run_start(run_dir)
        job_started = _time(job_config.get('started_at') or job_status.get('started_at'))
        job_finished = _time(job_status.get('finished_at'))
        if not (run_started and job_started and job_finished):
            return False
        start_offset = (run_started - job_started).total_seconds()
        # ai_main starts just after the detached worker; modest clock/rerun
        # margin is allowed, not multi-hour same-day guesses.
        if not (-30 <= start_offset <= 180):
            return False
        final_mtime = datetime.fromtimestamp((run_dir / 'UAT_Final.xlsx').stat().st_mtime)
        if abs((final_mtime - job_finished).total_seconds()) > 300:
            return False
        # A single job must never be assigned to two Run folders. If another
        # completed Run has a nearer start AND a matching completion window,
        # this one cannot own the log.
        for other in RUNS_DIR.iterdir():
            if other == run_dir or not other.is_dir() or other.is_symlink():
                continue
            other_start = _run_start(other)
            other_excel = other / 'UAT_Final.xlsx'
            if not other_start or not other_excel.is_file():
                continue
            other_offset = (other_start - job_started).total_seconds()
            if (-30 <= other_offset <= 180
                    and abs((datetime.fromtimestamp(other_excel.stat().st_mtime)
                             - job_finished).total_seconds()) <= 300
                    and abs(other_offset) <= abs(start_offset)):
                return False
        return True

    candidates = []
    for name in ('pipeline_stdout.log', 'pipeline.log', 'generation.log'):
        path = run_dir / name
        if path.is_file() and not path.is_symlink():
            candidates.append((path, False, '本 Run 目录保存的原始日志', '', None, None))

    job_root = PROJECT_ROOT / 'data' / 'output' / 'pipeline_jobs'
    if job_root.is_dir():
        for status_file in job_root.glob('*/status.json'):
            try:
                status = json.loads(status_file.read_text(encoding='utf-8'))
                config = json.loads((status_file.parent / 'config.json').read_text(encoding='utf-8'))
                if (not isinstance(status, dict) or not isinstance(config, dict)
                        or status.get('job_id') != status_file.parent.name
                        or config.get('job_id') != status_file.parent.name
                        or status.get('status') != 'completed'
                        or int(status.get('return_code', 1)) != 0
                        or not _input_agrees(config)):
                    continue
                path = status_file.parent / 'pipeline.log'
                if path.is_file() and not path.is_symlink():
                    candidates.append((path, True, '后台任务原始完整日志',
                                       str(config.get('input_name') or ''), config, status))
            except (OSError, ValueError, TypeError):
                continue

    best = None
    for path, is_job, label, input_name, config, status in candidates:
        try:
            if not 0 < path.stat().st_size <= 32 * 1024 * 1024:
                continue
            lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
        except (OSError, ValueError):
            continue
        if not lines:
            continue
        ids = _uat_run_ids_in_generation_log(lines)
        if ids and ids != {_uat_verified_folder_id(RUNS_DIR, run_dir)}:
            continue
        if is_job:
            if not ids and not _job_time_match(config, status):
                continue
        else:
            # A Run-local file must show successful completion; do not label
            # a partial/failed local tail as an immutable full-run log.
            terminal = ('UAT Pipeline 执行完成', 'Final Excel 导出成功',
                        'UAT pipeline completed', 'Final Excel exported')
            if not any(any(marker in line for marker in terminal) for line in lines):
                continue
        record = {'log_lines': lines, 'input_file_name': input_name,
                  'source': label, 'log_path': path}
        if best is None or len(lines) > len(best['log_lines']):
            best = record
    return best


def _uat_backfill_generation_for_run(run_dir):
    """Write ONE immutable complete-run snapshot when sufficient evidence exists."""
    run_dir = Path(run_dir).resolve()
    if _uat_read_saved_generation(run_dir):
        return True
    if (run_dir / 'uat_chat' / 'verified_completion_log_only.log').is_file():
        return True
    evidence = _uat_read_verified_run_log(run_dir)
    if evidence is None:
        return False
    lines = evidence['log_lines']
    input_name = evidence['input_file_name']
    # Recover a real saved filename if the log itself lacks it.
    config_file = run_dir / 'experiment_config.json'
    if not input_name and config_file.is_file():
        try:
            meta = json.loads(config_file.read_text(encoding='utf-8'))
            if isinstance(meta, dict):
                input_name = str(meta.get('input_file_name') or '')
        except (OSError, ValueError, TypeError):
            pass
    summary = build_run_summary(lines, input_name, 0)
    summary.update(run_id=_uat_verified_folder_id(RUNS_DIR, run_dir), pipeline_completed=True,
                   run_output_dir=str(run_dir.relative_to(PROJECT_ROOT)),
                   final_excel_file=str((run_dir / 'UAT_Final.xlsx').relative_to(PROJECT_ROOT)))
    original_initial = run_dir / 'UAT_Initial.xlsx'
    if original_initial.is_file():
        summary['initial_excel_file'] = str(original_initial.relative_to(PROJECT_ROOT))
    # Never make up a count when the persisted log lacks the metric.
    # The existing history view already has a validated Excel-only fallback;
    # use that instead of presenting zeros as verified historical counts.
    essential_groups = (
        ('处理 Requirement 数量：', '本次处理 Requirement 数量：'),
        ('Initial UAT 数量：', 'Generator Agent Initial Test Case 数量：',
         '[LangGraph] Generated Test Case Count:'),
        ('Final UAT 数量：', 'Selective Repair 后 Final Test Case 数量：'),
        ('Final Requirement Coverage：', 'Requirement Coverage：'),
    )
    has_complete_metrics = all(
        any(marker in line for line in lines for marker in alternatives)
        for alternatives in essential_groups)
    if not has_complete_metrics:
        # Persist the authentic complete log independently, but keep the
        # history UI's reconstructed-summary safeguards intact.
        try:
            target = run_dir / 'uat_chat' / 'verified_completion_log_only.log'
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                from uuid import uuid4
                temp = target.with_name(target.name + '.' + uuid4().hex + '.tmp')
                try:
                    temp.write_text('\n'.join(lines) + '\n', encoding='utf-8')
                    if not target.exists():
                        try:
                            os.link(temp, target)
                        except (OSError, NotImplementedError):
                            if not target.exists():
                                os.replace(temp, target)
                finally:
                    temp.unlink(missing_ok=True)
            return target.is_file()
        except OSError:
            return False
    return bool(_uat_capture_generation_safely(summary, lines))


def _uat_archive_completed_detached_jobs():
    """Backfill archived completion evidence for recent real Runs only."""
    # Scan only the same recent successful Run folders shown in history.
    # A later page load can repair a Run that finished while the tab was closed.
    if not RUNS_DIR.is_dir():
        return
    from src.uat_chat.run_identity import scan_run_locations
    accepted, _ = scan_run_locations(RUNS_DIR)
    recent = sorted((item.folder for item in accepted
                     if (item.folder / 'UAT_Final.xlsx').is_file()),
                    key=lambda p: p.stat().st_mtime, reverse=True)[:30]
    # Repeated Streamlit reruns must not reread thousands of completed AI
    # logs. Changes to job status or per-Run logs invalidate the scan cache.
    job_root = PROJECT_ROOT / 'data' / 'output' / 'pipeline_jobs'
    job_status_files = (list(job_root.glob('*/status.json'))
                        if job_root.is_dir() else [])
    signature = (
        tuple((p.name, p.stat().st_mtime_ns) for p in recent),
        tuple(sorted((p.parent.name, p.stat().st_mtime_ns)
                     for p in job_status_files)),
    )
    if st.session_state.get('_uat_history_backfill_signature') == signature:
        return
    st.session_state['_uat_history_backfill_signature'] = signature
    for folder in recent:
        try:
            _uat_backfill_generation_for_run(folder)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            print('[UAT history backup] Run 日志补档跳过：', folder.name,
                  type(exc).__name__, exc)


def _uat_recorded_model_for_log(run_dir):
    """Read the selected model from THIS Run's saved config, not today's sidebar."""
    if run_dir is None:
        return ""
    config_path = Path(run_dir) / 'experiment_config.json'
    try:
        config = json.loads(config_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError):
        return ""
    if not isinstance(config, dict):
        return ""
    # A renamed/mismatched archive must not silently borrow another Run's model.
    recorded_id = str(config.get('run_id') or '').strip()
    if recorded_id and recorded_id != _uat_verified_folder_id(RUNS_DIR, Path(run_dir)):
        return ""
    return str(config.get('model') or config.get('model_name') or '').strip()


def _uat_render_original_log_details(summary_override=None, key_prefix=''):
    """Show this exact Run's persisted log without leaking another Run's cache."""
    if summary_override is None and _uat_live_log_rendered_this_pass:
        # The active Run's single live viewer already shows every source line.
        # Keep the persisted pane available on the next rerun and in history.
        return
    summary = (summary_override if summary_override is not None else
               st.session_state.get('last_run_summary') or {})
    if not summary.get('pipeline_completed'):
        return
    # Never borrow the active Run's cached logs for a historical preview.
    logs = ([] if summary_override is not None else
            st.session_state.get('last_run_logs') or [])
    _dir = _uat_run_dir(summary) if summary.get('pipeline_completed') else None
    _archive = (_uat_history_completion(_dir) if summary.get('_uat_history_selection')
                else _uat_read_saved_generation(_dir)) if _dir else None
    _legacy_log = (_uat_read_legacy_generation_log(PROJECT_ROOT, _dir)
                   if _dir and not _archive and summary.get('_uat_history_selection') else None)
    # Discover a detached worker's original log without requiring an old
    # browser session to have saved it. Reading never invokes CodeBuddy.
    if _dir and not _archive and not _legacy_log:
        _evidence = _uat_read_verified_run_log(_dir)
        if _evidence:
            _legacy_log = _evidence
    if _dir and not _archive and not _legacy_log:
        log_only = _dir / 'uat_chat' / 'verified_completion_log_only.log'
        if log_only.is_file():
            _legacy_log = {'log_lines': log_only.read_text(
                encoding='utf-8', errors='replace').splitlines()}
    if _archive or _legacy_log:
        logs = (_archive or _legacy_log)['log_lines']
    source = ('' if summary_override is not None else
              st.session_state.get('_uat_original_log_source', ''))
    full = (False if summary_override is not None else
            bool(st.session_state.get('_uat_original_log_is_complete')))
    if _archive:
        source = _uat_clarification_text(
            '该 Run 生成结束时保存的原始流水日志',
            'Original execution log saved at the end of this run')
        full = True
    elif _legacy_log:
        source = '该 Run 文件夹中保留的原始流水日志'
        full = True
    if not source and not summary.get('_uat_history_selection'):
        source = '本次生成日志（仅网页已缓存部分）'
    # The complete-log pane must also exist in the older Excel-only history
    # view. Never present cached fragments as original full logs.
    title = (
        _uat_clarification_text(
            '📜 本次原始生成日志（完整）',
            '📜 Full original generation log')
        if full or not logs else
        _uat_clarification_text(
            '📜 本次生成日志（已有记录）',
            '📜 Generation log (available records)'))
    with st.expander(title, expanded=False):
        if not logs:
            st.info(ui_t('这次 Run 没有找到可验证的原始日志。已保留运行文件和案例；不会把别次 Run 的日志当作本次记录。'))
        else:
            st.caption(source + (' · 完整原始记录' if full else ' · 仅保留可验证的片段'))
            log_text = '\n'.join(str(item) for item in logs)
            # Display the saved model choice above the original first log line.
            # Never change the authentic stored/downloadable log or use the
            # CURRENT page's model for a different historical Run.
            recorded_model = _uat_recorded_model_for_log(_dir)
            label = ('Selected generation model (Run record): '
                     if st.session_state.get('ui_language') == 'English'
                     else '本次选择的生成模型（Run 记录）：')
            unknown = ('Not recorded' if st.session_state.get('ui_language') == 'English'
                       else '未记录')
            _log_meta = ''
            if _dir is not None:
                _config = Path(_dir) / 'experiment_config.json'
                try:
                    _record = json.loads(_config.read_text(encoding='utf-8-sig'))
                    if isinstance(_record, dict):
                        _record_id = str(_record.get('run_id') or '').strip()
                        if not _record_id or _record_id == _uat_verified_folder_id(RUNS_DIR, Path(_dir)):
                            _version = str(_record.get('generator_prompt_version') or '').strip()
                            _backend = str(_record.get('llm_backend') or '').strip()
                            _log_meta = ('Generator Prompt (Run record): ' + (_version or unknown)
                                         + '\nLLM Backend (Run record): ' + (_backend or unknown) + '\n')
                except (OSError, ValueError, TypeError, UnicodeError):
                    pass
            st.code(
                label + (recorded_model or unknown) + '\n' + _log_meta
                + _uat_format_stage_spaced_log(_ui_render_log(log_text)),
                language='text', height=340,
            )
            st.download_button(ui_t('⬇️ 下载生成日志 TXT'), data=log_text.encode('utf-8'),
                               file_name=f"{summary.get('run_id') or 'uat_run'}_generation.log.txt",
                               mime='text/plain',
                               key=('download_generation_log_' + key_prefix
                                    if key_prefix else 'download_generation_log'),
                               on_click='ignore')


def _uat_render_artifact_backed_history_details(summary):
    """Display verified persisted evidence for older runs without a UI summary.

    This pane uses existing JSON/Excel outputs only, never made-up historical
    model calls, zero counters, or a synthetic Pipeline log.
    """
    folder = _uat_run_dir(summary)
    if folder is None:
        return
    _uat_render_backend_audits(folder)
    with st.expander(ui_t("查看运行详情与完整阶段信息"), expanded=False):
        st.caption(ui_t("以下内容来自这次 Run 已保存的原始文件；缺失的运行指标不会推测。"))
        _evidence_en = st.session_state.get('ui_language') == 'English'
        st.write(("Run ID: " if _evidence_en else "Run ID："),
                 _uat_verified_folder_id(RUNS_DIR, folder))
        supported = (
            (("Requirements extracted" if _evidence_en else "需求提取结果"),
             "Requirements_Base.json"),
            (("Requirements enhanced" if _evidence_en else "语义增强结果"),
             "Requirements_Enhanced.json"),
            (("Generation plan" if _evidence_en else "生成计划"),
             "generation_plan.json"),
            (("Initial test cases" if _evidence_en else "初始测试案例"),
             "UAT_Initial.xlsx"),
            (("Final test cases" if _evidence_en else "最终测试案例"),
             "UAT_Final.xlsx"),
            (("Generation metrics" if _evidence_en else "生成指标"),
             "generation_metrics.json"),
        )
        st.markdown(ui_t("##### 已保存的运行阶段证据"))
        for label, filename in supported:
            if (folder / filename).is_file():
                st.write("✅ " + label + (": " if _evidence_en else "：") + filename)
        metrics_path = folder / "generation_metrics.json"
        if metrics_path.is_file():
            try:
                recorded_metrics = json.loads(metrics_path.read_text(encoding="utf-8"))
                if isinstance(recorded_metrics, dict):
                    st.markdown(ui_t("##### 原始生成指标（generation_metrics.json）"))
                    st.json(recorded_metrics, expanded=False)
            except (OSError, ValueError, TypeError):
                st.caption(ui_t("生成指标文件存在，但无法解析；原文件没有被修改。"))
        config_path = folder / "experiment_config.json"
        if config_path.is_file():
            try:
                recorded_config = json.loads(config_path.read_text(encoding="utf-8"))
                if isinstance(recorded_config, dict):
                    # The source document/config may contain credentials or
                    # local environment data; show only non-secret model keys.
                    fields = (
                        'run_id', 'model', 'model_name', 'generator_version',
                        'generator_prompt_version', 'requirement_source_mode',
                        'input_file_name', 'generator_source_file',
                    )
                    selected = {key: recorded_config[key] for key in fields if key in recorded_config}
                    if selected:
                        st.markdown(ui_t("##### 本次生成配置（原始记录）"))
                        st.json(selected, expanded=False)
            except (OSError, ValueError, TypeError):
                pass
        st.write(ui_t("本次运行结果目录："), str(folder.relative_to(PROJECT_ROOT)))
        if (folder / "UAT_Initial.xlsx").is_file():
            st.write(ui_t("Initial Excel："), str((folder / "UAT_Initial.xlsx").relative_to(PROJECT_ROOT)))
        st.write(ui_t("Final Excel："), str((folder / "UAT_Final.xlsx").relative_to(PROJECT_ROOT)))


def render_last_run_summary(summary_override=None):
    """
    显示最近一次任务的持久化完成摘要。

    页面只保留核心结果；
    阶段详情、路径和原始日志放入折叠区域，
    避免与实时进度和人工审核工作台重复。
    """

    summary = (summary_override if summary_override is not None else
               st.session_state.last_run_summary)

    if not summary:
        return
    # A historical preview is read-only and does not replace the currently
    # running/completed/failed generator result in Streamlit session state.
    history_preview = summary_override is not None
    log_key_prefix = ('uat_history_' + str(summary.get('run_id') or '')
                      if history_preview else '')

    if summary.get('_uat_history_reconstructed'):
        st.divider()
        st.subheader(ui_t('历史生成结果（从原始 Excel 恢复）'))
        st.success(ui_t('已恢复这次 Run 的 Test Case 和人工审核工作台。'))
        st.caption(ui_t('旧版 Run 未保存完整运行摘要；模型调用、阶段统计及历史 Coverage 无法可靠重建，因此不显示虚构指标。'))
        st.write(ui_t('历史 Run：'), summary.get('run_id', ''))
        st.write(ui_t('原始生成案例数：'), summary.get('final_test_case_count', 0))
        st.write(ui_t('原始 Final Excel：'), summary.get('final_excel_file', ''))
        _uat_render_artifact_backed_history_details(summary)
        _uat_render_original_log_details(summary_override=summary if history_preview else None,
                                         key_prefix=log_key_prefix)
        return

    st.divider()

    st.subheader(
        '这次历史 Run · 原始生成完成摘要' if summary.get('_uat_history_selection')
        else (ui_t("任务完成摘要") if summary.get('pipeline_completed')
              else ui_t("最近一次任务完成摘要"))
    )
    if summary.get('_uat_history_log_recovered'):
        st.caption(ui_t('本次完成摘要依据该 Run 文件夹保存的原始流水日志重建；未保存的信息不补造。'))

    st.caption(
        f"{ui_t('输入文件：')}{summary['input_file']}"
    )

    if summary[
        "pipeline_completed"
    ]:

        st.info(
            ui_t("✅ Pipeline 已执行结束。")
        )

    else:

        st.error(
            ui_t("❌ 最近一次 Pipeline 未正常结束；"
            "下面保留已经完成的阶段和部分结果。")
        )
        # 只读展示原始错误，便于定位“哪里出错”；不推测、不改任何文件。
        _uat_render_failure_reason(summary)

    execution_status = str(
        summary.get(
            "graph_execution_status",
            "UNKNOWN"
        )
    ).upper()

    quality_gate_status = str(
        summary.get(
            "graph_status",
            "UNKNOWN"
        )
    ).upper()

    final_pipeline_status = str(
        summary.get(
            "final_pipeline_status",
            "UNKNOWN"
        )
    ).upper()

    if (
        summary["pipeline_completed"]
        and
        execution_status == "COMPLETED"
    ):
        if quality_gate_status == "FAIL":
            st.warning(
                ui_t("⚠️ Graph 执行已正常完成；Reviewer Agent 最终质量门未通过。"
                "请查看下方待处理 Issue。")
            )
        elif final_pipeline_status == "PASS":
            st.success(
                ui_t("✅ Graph 执行完成；自动质量检查与 Reviewer 均无待处理问题。")
            )
            if summary.get("final_status_source") == "BACKEND_FINAL_GATE":
                st.caption(ui_t(
                    "后端 Final Gate PASS 只代表本地 Pipeline 门禁通过，"
                    "不代表真实银行系统 UAT 已完成。"))
        elif final_pipeline_status == "COMPLETED_WITH_GAPS":
            st.warning(
                ui_t("⚠️ Graph 已正常完成；自动可修复项已处理完，"
                "当前仅保留 Requirement Gap / Manual Review 等人工确认事项。")
            )
        elif final_pipeline_status == "COMPLETED_WITH_REVIEW":
            st.warning(
                ui_t("⚠️ Graph 已正常完成；存在 NEEDS_EVIDENCE 或待业务确认项。"
                     "结果可作为候选导出，但不是正式 OFFICIAL_PASS。"))
        elif final_pipeline_status == "NEEDS_REPAIR":
            st.warning(
                ui_t("⚠️ Graph 已正常完成，但 Reviewer 仍存在可自动 Rewrite / Delete 的问题。"
                "当前结果可查看与导出，但建议继续处理这些自动可修复项。")
            )
        elif final_pipeline_status == "INCOMPLETE":
            st.warning(
                ui_t("⚠️ Pipeline 已执行，但最终 AC Coverage、输出或所需审计不完整；"
                "不能视为完整 PASS。"))
        elif final_pipeline_status == "NEEDS_REVIEW":
            st.warning(
                ui_t("⚠️ Pipeline 已执行，但仍需人工或审核确认；"
                "当前状态不是 PASS。"))
        elif final_pipeline_status == "TECHNICAL_FAILURE":
            st.error(
                ui_t("❌ Pipeline 存在技术失败；当前状态不是 PASS。"))
        elif final_pipeline_status == "LEGACY_UNVERIFIED":
            st.warning(
                ui_t("⚠️ 旧版 Run 没有后端 Final Gate 状态文件；"
                "旧日志/Excel 存在不等于经新规则验证的 PASS。"))
    elif (
        final_pipeline_status == "EXECUTION_FAILED"
        or not summary["pipeline_completed"]
    ):
        # 上方已经显示 Pipeline 未正常结束。
        pass

    _uat_render_backend_audits(_uat_run_dir(summary))

    # -----------------------------------------------------
    # 核心结果：只保留最重要的 8 个指标
    # -----------------------------------------------------

    core_col1, core_col2, core_col3, core_col4, core_col5 = (
        st.columns(5)
    )

    core_col1.metric(
        ui_t("Requirement"),
        summary[
            "requirement_count"
        ]
    )

    core_col2.metric(
        ui_t("Initial UAT"),
        summary[
            "initial_test_case_count"
        ]
    )

    core_col3.metric(
        ui_t("Final UAT"),
        summary[
            "final_test_case_count"
        ]
    )

    core_col4.metric(
        ui_t("Final Coverage"),
        (
            f"{summary['final_coverage_rate']:.1f}%"
        )
    )

    # AC 覆盖率：本 Run 的验收条件被案例覆盖的比例（来自 ac_ref.json）。
    _ac_run_id = str(summary.get('run_id') or '')
    _ac_coverage = _uat_bank_ac_coverage(
        _uat_bank_verified_folder(_ac_run_id), _ac_run_id)
    core_col5.metric(
        'AC 候选覆盖率' if st.session_state.get("ui_language") == "中文" else 'AC Candidate Coverage',
        (f"{_ac_coverage['ratio'] * 100:.1f}%" if _ac_coverage else '—'),
        help=(
            _uat_clarification_text(
                f"候选触达 {_ac_coverage['covered']} / 共 {_ac_coverage['total']} 条验收条件"
                '（按 Generator ac_ref 归属统计；不等于证据验证通过）',
                f"Candidate coverage {_ac_coverage['covered']} / {_ac_coverage['total']} acceptance criteria"
                ' (by Generator ac_ref; not evidence verification)')
            if _ac_coverage else
            _uat_clarification_text('本 Run 没有可统计的 AC 归属记录',
                                    'No AC attribution records for this run')
        ),
    )

    # 自动指标：全部由本 Run 文件直接算出，不需要人工判断。
    _auto_metrics = _uat_bank_auto_metrics(
        _uat_bank_verified_folder(_ac_run_id), _ac_run_id)
    if _auto_metrics and _auto_metrics.get('total_cases'):
        auto_col1, auto_col2, auto_col3 = st.columns(3)
        _ratio = _auto_metrics.get('executable_ratio')
        auto_col1.metric(
            '字段完整率（非可执行性验证）' if st.session_state.get("ui_language") == "中文" else 'Field Completeness (not execution readiness)',
            (f"{_ratio * 100:.1f}%" if _ratio is not None else '—'),
            help=_uat_clarification_text(
                'Test Data / Test Steps / Expected Result 三项都非空；'
                '只代表字段完整，不代表测试环境、观察渠道或业务可执行性已验证',
                'Test Data / Test Steps / Expected Result are all non-empty; '
                'this is field completeness, not verified execution readiness'),
        )
        auto_col2.metric(
            'AC 归属有效' if st.session_state.get("ui_language") == "中文" else 'Valid AC Links',
            f"{_auto_metrics['cited_cases']} / {_auto_metrics['total_cases']}",
            help=_uat_clarification_text(
                'ac_ref 能定位到真实验收条件的案例数；其余标记为无效归属',
                'Cases whose ac_ref resolves to a real acceptance criterion; '
                'the rest are invalid links'),
        )
        _uncovered = _auto_metrics.get('uncovered_acs')
        auto_col3.metric(
            '未覆盖 AC' if st.session_state.get("ui_language") == "中文" else 'Uncovered ACs',
            ('—' if _uncovered is None else str(_uncovered)),
            help=_uat_clarification_text(
                '需求里还没有任何案例覆盖的验收条件数量',
                'Acceptance criteria not covered by any case yet'),
        )

    # 统一质量摘要：保留上面所有指标，只额外解释每个维度的范围与含义。
    _quality_rows = _uat_quality_summary_rows(
        summary, _uat_bank_verified_folder(_ac_run_id), _ac_run_id)
    if _quality_rows:
        with st.container(border=True):
            st.markdown('##### 🧭 质量摘要（各检查维度的口径）'
                        if st.session_state.get("ui_language") == "中文"
                        else '##### 🧭 Quality summary (what each check covers)')
            _head_name, _head_result, _head_info = st.columns([2.0, 2.4, 0.8])
            _en_ui = st.session_state.get("ui_language") == "English"
            _head_name.caption('Dimension' if _en_ui else '检查维度')
            _head_result.caption('Current result' if _en_ui else '当前结果')
            _head_info.caption('Meaning' if _en_ui else '含义')
            for _row in _quality_rows:
                _name_col, _result_col, _info_col = st.columns([2.0, 2.4, 0.8])
                _row_name = (_QUALITY_ROW_EN.get(_row['name'], _row['name'])
                             if st.session_state.get("ui_language") == "English"
                             else _row['name'])
                _name_col.markdown('**' + _row_name + '**')
                _result_col.markdown(
                    _uat_result_en(_row['result'])
                    if st.session_state.get("ui_language") == "English"
                    else _row['result'])
                with _info_col:
                    with st.popover('ⓘ', use_container_width=True):
                        st.markdown('**' + _row_name + '**')
                        st.markdown(
                            _QUALITY_MEANING_EN.get(_row['name'],
                                                    _row['meaning'])
                            if st.session_state.get("ui_language") == "English"
                            else _row['meaning'])

    full_gap_count = int(
        summary.get(
            "full_gap_count",
            0
        )
        or 0
    )

    if full_gap_count > 0:
        executable_coverage_rate = (
            summary.get(
                "executable_coverage_rate"
            )
        )

        st.caption(
            ((f"Coverage basis: Raw Coverage={summary['final_coverage_rate']:.1f}%; "
              f"Full Gap={full_gap_count} (N/A); Executable Coverage=")
             if st.session_state.get("ui_language") == "English" else
             ("Coverage 口径："
              f"Raw Coverage={summary['final_coverage_rate']:.1f}%；"
              f"Full Gap={full_gap_count}（Coverage N/A）；"
              "Executable Coverage="))
            + (
                f"{float(executable_coverage_rate):.1f}%"
                if executable_coverage_rate is not None
                else "N/A"
            )
            + ("." if st.session_state.get("ui_language") == "English" else "。")
        )

    python_quality_total = (
        summary[
            "python_quality_pass"
        ]
        +
        summary[
            "python_quality_fail"
        ]
    )

    status_col1, status_col2, status_col3, status_col4 = (
        st.columns(4)
    )

    status_col1.metric(
        ui_t("Python Quality"),
        (
            f"{summary['python_quality_pass']}"
            f"/{python_quality_total} PASS"
            if python_quality_total
            else "—"
        )
    )

    status_col2.metric(
        ui_t("Reviewer"),
        (ui_t("DEMO") if summary["reviewer_status"] == "DEMO" else summary["reviewer_status"])
    )

    # `repair_count` is the number of Repair DECISION rounds, not a count of
    # changed cases. Never present "decided 1 round" as "auto-repaired 1 case".
    _repair_rounds = int(summary.get("repair_count", 0) or 0)
    _ui_en = st.session_state.get("ui_language") == "English"
    status_col3.metric(
        "Repair decision rounds" if _ui_en else "Repair 决策轮数",
        (f"{_repair_rounds} rounds" if _ui_en
         else f"{_repair_rounds} 轮"))
    _rewrite_n = summary.get("rewrite_count")
    _delete_n = summary.get("delete_count")
    _manual_n = summary.get("manual_review_count")
    _repair_facts = []
    if _rewrite_n is not None:
        _repair_facts.append(
            f"Rewrite {int(_rewrite_n)}")
    if _delete_n is not None:
        _repair_facts.append(f"Delete {int(_delete_n)}")
    if _manual_n is not None:
        _repair_facts.append(("Manual review " if _ui_en else "人工审核 ")
                             + str(int(_manual_n)))
    if _repair_facts:
        status_col3.caption(" · ".join(_repair_facts))

    status_col4.metric(
        ui_t("最终待处理 Issue"),
        summary[
            "semantic_issue_count"
        ]
    )

    ai_call_source_counts = dict(
        summary.get(
            "ai_call_source_counts",
            {}
        )
        or {}
    )

    if (
        summary.get(
            "ai_call_total",
            0
        )
        or ai_call_source_counts
    ):
        st.markdown(
            ui_t("#### AI Call Summary")
        )

        requirement_extraction_calls = int(
            ai_call_source_counts.get(
                "Requirement Extraction Agent",
                0
            )
            or 0
        )

        generator_calls = int(
            ai_call_source_counts.get(
                "Generator Agent",
                0
            )
            or 0
        )

        reviewer_calls = int(
            ai_call_source_counts.get(
                "Reviewer Agent",
                0
            )
            or 0
        )

        repair_batch_calls = (
            int(
                ai_call_source_counts.get(
                    "Generator Agent (Selective Repair Batch)",
                    0
                )
                or 0
            )
            + int(
                ai_call_source_counts.get(
                    "Generator Agent (Selective Rewrite / Regenerate)",
                    0
                )
                or 0
            )
        )

        call_col1, call_col2, call_col3, call_col4, call_col5 = (
            st.columns(5)
        )

        call_col1.metric(
            ui_t("Total AI Calls"),
            int(
                summary.get(
                    "ai_call_total",
                    0
                )
                or 0
            )
        )
        call_col2.metric(
            ui_t("Requirement Extraction"),
            requirement_extraction_calls
        )
        call_col3.metric(
            ui_t("Generator"),
            generator_calls
        )
        call_col4.metric(
            ui_t("Reviewer"),
            reviewer_calls
        )
        call_col5.metric(
            ui_t("Repair Batch LLM"),
            repair_batch_calls
        )

        st.caption(
            ui_t("Selective Repair 当前每批最多 5 条 Rewrite Case；"
            "Delete 由 Python 直接处理，Manual Review / Requirement Gap 不调用大模型。")
        )

    # -----------------------------------------------------
    # 时间：显示 Stage-aware 运行前估算与实际耗时
    # -----------------------------------------------------

    if summary.get(
        "elapsed_seconds"
    ) is not None:

        timing_summary_col1, timing_summary_col2 = (
            st.columns(2)
        )

        timing_summary_col1.metric(
            ui_t("本次实际耗时"),
            _format_duration(
                summary.get(
                    "elapsed_seconds"
                )
            )
        )

        timing_summary_col2.metric(
            ui_t("运行中最终预计总耗时范围"),
            _format_duration_range(
                summary.get(
                    "estimated_total_lower_seconds"
                ),
                summary.get(
                    "estimated_total_upper_seconds"
                )
            )
        )

        if summary.get(
            "estimated_total_seconds"
        ) is not None:

            st.caption(
                ("Estimated duration midpoint: " if st.session_state.get("ui_language") == "English" else "本次动态预测中心值：")
                + _format_duration(
                    summary.get(
                        "estimated_total_seconds"
                    )
                )
                + (". The page shows a time range rather than an overly precise single estimate."
                   if st.session_state.get("ui_language") == "English"
                   else "。页面优先显示范围，而不是把 AI Workflow 耗时表示成一个过度精确的单点值。")
            )

        if summary.get(
            "estimate_basis"
        ):

            st.caption(
                ("Time estimate basis: " if st.session_state.get("ui_language") == "English" else "本次时间预估依据：")
                + _ui_timing_basis(
                    summary.get("estimate_basis"), summary.get("estimate_mode", "")
                )
            )

    # -----------------------------------------------------
    # Repair 与最终待处理：只显示真正需要用户知道的 ID
    # -----------------------------------------------------

    executed_actions = []

    if summary.get(
        "rewrite_targets"
    ):

        executed_actions.append(
            "Rewrite："
            + ", ".join(
                summary[
                    "rewrite_targets"
                ]
            )
        )

    if summary.get(
        "deleted_ids"
    ):

        executed_actions.append(
            "Delete："
            + ", ".join(
                summary[
                    "deleted_ids"
                ]
            )
        )

    elif summary.get(
        "delete_targets"
    ):

        executed_actions.append(
            "Delete："
            + ", ".join(
                summary[
                    "delete_targets"
                ]
            )
        )

    if summary.get(
        "manual_review_ids"
    ):

        executed_actions.append(
            "Manual Review："
            + ", ".join(
                summary[
                    "manual_review_ids"
                ]
            )
        )

    elif summary.get(
        "manual_targets"
    ):

        executed_actions.append(
            "Manual Review："
            + ", ".join(
                summary[
                    "manual_targets"
                ]
            )
        )

    if executed_actions:

        # Localize the dynamically assembled notice at render time only.
        # Keep original summary, action IDs, logs and exported files unchanged.
        if st.session_state.get("ui_language", "中文") == "English":
            _display_actions = [
                action.replace("：", ": ") for action in executed_actions
            ]
            _display_repair_notice = "Batch Selective Repair executed | "
            if summary.get("repair_count", 0):
                _display_repair_notice += (
                    f"Repair Batch LLM: {int(summary.get('repair_batch_count', 0) or 0)} call(s); "
                )
            _display_repair_notice += "; ".join(_display_actions)
            st.info(_display_repair_notice)
        else:
            st.info(
                "已执行 Batch Selective Repair｜"
                + (
                    f"Repair Batch LLM：{int(summary.get('repair_batch_count', 0) or 0)} 次；"
                    if summary.get("repair_count", 0)
                    else ""
                )
                + "；".join(executed_actions)
            )

    pending_rewrite_ids = list(
        summary.get(
            "final_pending_rewrite_ids",
            []
        )
    )

    pending_delete_ids = list(
        summary.get(
            "final_pending_delete_ids",
            []
        )
    )

    pending_manual_ids = list(
        summary.get(
            "final_pending_manual_review_ids",
            []
        )
    )

    pending_requirement_manual_ids = list(
        summary.get(
            "final_pending_requirement_manual_review_ids",
            []
        )
    )

    pending_actions = []

    if pending_rewrite_ids:

        pending_actions.append(
            "Rewrite："
            + ", ".join(
                pending_rewrite_ids
            )
        )

    if pending_delete_ids:

        pending_actions.append(
            "Delete："
            + ", ".join(
                pending_delete_ids
            )
        )

    if pending_manual_ids:

        pending_actions.append(
            "Manual Review Test Case："
            + ", ".join(
                pending_manual_ids
            )
        )

    if pending_requirement_manual_ids:

        pending_actions.append(
            "Requirement Manual Review："
            + ", ".join(
                pending_requirement_manual_ids
            )
        )

    final_issue_count = int(
        summary.get("semantic_issue_count", 0)
        or 0
    )

    # Reviewer 的 Issue 数量与动作目标数量不是同一个概念。
    # 页面明确拆开，避免出现“12 个 Issue，但下面只看到 9 个动作”
    # 这种答辩时难以解释的视觉不一致。
    auto_rewrite_count = len(
        dict.fromkeys(pending_rewrite_ids)
    )
    auto_delete_count = len(
        dict.fromkeys(pending_delete_ids)
    )
    auto_action_target_count = (
        auto_rewrite_count
        + auto_delete_count
    )

    non_auto_issue_count = max(
        0,
        final_issue_count
        - auto_action_target_count
    )

    if final_issue_count > 0:

        st.markdown(
            ui_t("#### 最终 Reviewer Issue 构成")
        )

        issue_col1, issue_col2, issue_col3, issue_col4 = (
            st.columns(4)
        )

        issue_col1.metric(
            ui_t("最终 Reviewer Issue"),
            final_issue_count
        )

        issue_col2.metric(
            ui_t("可自动 Rewrite"),
            auto_rewrite_count
        )

        issue_col3.metric(
            ui_t("可自动 Delete"),
            auto_delete_count
        )

        issue_col4.metric(
            ui_t("Manual / Requirement-level / Other"),
            non_auto_issue_count
        )

        if st.session_state.get("ui_language") == "English":
            st.caption(
                "Issue totals come from the final semantic review; rewrite/delete targets are deduplicated. "
                f"Requirement-level manual review: {len(pending_requirement_manual_ids)}"
                + (" (" + ", ".join(pending_requirement_manual_ids) + ")" if pending_requirement_manual_ids else "")
                + ". Other issues may require manual review or lack an automatic action target."
            )
        else:
            st.caption(
                "Issue 总数按 Reviewer 最终语义审查统计；"
                "Rewrite / Delete 按最终动作目标 ID 去重统计。"
                f"当前 Requirement-level Manual Review：{len(pending_requirement_manual_ids)} 个"
                + (
                    "（" + ", ".join(pending_requirement_manual_ids) + "）"
                    if pending_requirement_manual_ids else ""
                )
                + "；其余可能为 Test Case Manual Review、Other 或无法直接映射为自动动作的 Issue。"
            )

    if pending_actions:

        st.warning(
            ("Final reviewer actions pending: " if st.session_state.get("ui_language") == "English" else "最终 Reviewer 仍待处理｜")
            + ("; " if st.session_state.get("ui_language") == "English" else "；").join(
                _ui_display_only(action) for action in pending_actions
            )
        )

    elif final_issue_count > 0:

        st.info(
            ui_t("最终 Reviewer Agent 仍保留 "
            f"{final_issue_count} "
            "个语义 Issue；"
            "当前没有可直接映射的 Test Case / Requirement 动作 ID，"
            "请在详细日志或人工审核工作台中继续处理。")
        )

    # -----------------------------------------------------
    # Requirement Gap
    # -----------------------------------------------------

    requirement_gaps = list(
        summary.get(
            "requirement_gaps",
            []
        )
    )

    if requirement_gaps:

        st.markdown(
            ui_t("#### Requirement Gap / 待业务确认")
        )

        st.caption(
            ui_t("这些 Gap 不会被伪装成 Test Case。"
            "Full 表示当前整条 Requirement 暂时无法形成可判定 UAT；"
            "Partial 表示仍有可测试部分，但部分规则需要业务确认。")
        )

        # Default to all items, so existing Gap display behavior is unchanged.
        gap_ids = list(dict.fromkeys(
            str(gap.get("requirement_id", "") or "").strip()
            for gap in requirement_gaps
            if isinstance(gap, dict) and str(gap.get("requirement_id", "") or "").strip()
        ))
        chosen_gap = st.selectbox(
            "Filter Requirement Gap" if st.session_state.get("ui_language") == "English"
            else "选择 Requirement Gap",
            options=["__ALL__", *gap_ids],
            format_func=lambda item: (
                "All Requirements" if st.session_state.get("ui_language") == "English"
                else "全部 Requirement"
            ) if item == "__ALL__" else item,
            key=("requirement_gap_display_filter_" + log_key_prefix
                 if history_preview else "requirement_gap_display_filter"),
        )

        # On Streamlit reruns the global notice adapter may become nested.
        # Unwrap only our adapters to display Gap text without translation.
        raw_gap_warning = st.warning
        while (
            getattr(raw_gap_warning, "__wrapped__", None) is not None
            and getattr(getattr(raw_gap_warning, "__code__", None), "co_name", "") == "display_notice"
        ):
            raw_gap_warning = raw_gap_warning.__wrapped__

        for gap in requirement_gaps:
            if chosen_gap != "__ALL__" and str(gap.get("requirement_id", "") or "").strip() != chosen_gap:
                continue

            missing_text = str(
                gap.get(
                    "missing_information",
                    ""
                )
                or ""
            ).strip()

            # Preserve raw model text irrespective of Chinese/English UI setting.
            message = (
                f"{gap.get('requirement_id', '')} "
                f"| {gap.get('gap_scope', '')} "
                f"| {str(gap.get('reason', ''))}"
            )

            if missing_text:
                message += " | Missing: " + missing_text

            raw_gap_warning(message)

    # -----------------------------------------------------
    # Duplicate / Similar Findings
    # -----------------------------------------------------

    duplicate_findings = list(
        summary.get(
            "duplicate_findings",
            []
        )
    )

    if duplicate_findings:

        st.markdown(
            ui_t("#### Reviewer Duplicate / Similar Findings")
        )

        st.caption(
            ui_t("这里展示 Reviewer 在本次运行中识别到的重复或相似案例；"
            "即使案例后来被 Selective Repair 删除，发现记录仍然保留。")
        )

        for finding in duplicate_findings:

            message = (
                f"{finding.get('requirement_id', '')} "
                f"| {finding.get('test_case_id', '')} "
                f"| {_ui_display_only(str(finding.get('issue_type', '')))}"
            )

            detail = str(
                finding.get(
                    "detail",
                    ""
                )
                or ""
            ).strip()

            if detail:

                message += (
                    f" | {_ui_display_only(detail)}"
                )

            st.info(message)

    # -----------------------------------------------------
    # 详细信息全部折叠，避免主页重复堆叠
    # -----------------------------------------------------

    with st.expander(
        ui_t("查看运行详情与完整阶段信息")
    ):

        detail_col1, detail_col2, detail_col3, detail_col4 = (
            st.columns(4)
        )

        detail_col1.metric(
            ui_t("Initial Coverage"),
            (
                f"{summary['initial_coverage_rate']:.1f}%"
            )
        )

        detail_col2.metric(
            ui_t("Reviewer 检查次数"),
            summary[
                "review_attempts"
            ]
        )

        detail_col3.metric(
            ui_t("Python Quality FAIL"),
            summary[
                "python_quality_fail"
            ]
        )

        detail_col4.metric(
            ui_t("自动删除"),
            summary[
                "deleted_count"
            ]
        )

        st.markdown(
            ui_t("##### 已完成阶段")
        )

        completed_items = []

        if summary[
            "document_parsed"
        ]:
            completed_items.append(
                "✅ 已完成业务需求文档解析。"
            )

        if summary.get(
            "python_requirement_extraction_completed",
            False
        ):
            completed_items.append(
                "✅ Python 已完成 Requirement 初步识别与结构化。"
            )

        requirement_source_mode = str(
            summary.get(
                "requirement_source_mode",
                "AUTO_ENHANCED",
            )
            or "AUTO_ENHANCED"
        ).strip().upper()

        if (
            requirement_source_mode
            == "EXTERNAL_ENHANCED"
        ):
            completed_items.append(
                "✅ 已读取上传的 Enhanced Requirement 作为生成参考。"
            )

        elif (
            requirement_source_mode
            == "BASE_DIRECT"
        ):
            completed_items.append(
                "✅ 本次跳过 Requirement AI 语义增强，直接使用 Base Requirement。"
            )

        elif summary.get(
            "ai_requirement_extraction_completed",
            False
        ):
            completed_items.append(
                "✅ Requirement Extraction Agent 已完成 AI 语义增强。"
            )

        if summary.get(
            "requirement_validation_completed",
            False
        ):
            completed_items.append(
                "✅ Python 已完成本次 Requirement 的最终校验。"
            )

        if summary[
            "generator_completed"
        ]:
            completed_items.append(
                "✅ Generator Agent 已完成完整 UAT Test Case 生成。"
            )

        if summary[
            "python_quality_completed"
        ]:
            completed_items.append(
                "✅ Python 已完成确定性质量检查。"
            )

        if summary[
            "reviewer_completed"
        ]:
            completed_items.append(
                "✅ Reviewer Agent 已独立完成语义审查。"
            )

        if summary[
            "repair_count"
        ] > 0:
            completed_items.append(
                "✅ 已执行 Batch Selective Repair："
                "Rewrite 每批最多 5 条；Delete 由 Python 直接处理；"
                "没有对完整测试集进行 Batch Retry。"
            )

        if summary[
            "coverage_completed"
        ]:
            completed_items.append(
                "✅ 已完成 Requirement Coverage 分析。"
            )

        if summary[
            "traceability_completed"
        ]:
            completed_items.append(
                "✅ 已生成 Requirement ↔ Test Case Traceability。"
            )

        if summary[
            "initial_excel_completed"
        ]:
            completed_items.append(
                "✅ 已保存 UAT_Initial.xlsx。"
            )

        if summary[
            "final_excel_completed"
        ]:
            completed_items.append(
                "✅ 已保存 UAT_Final.xlsx。"
            )

        for item in completed_items:
            st.write(
                ui_t(item)
            )

        if summary[
            "run_output_dir"
        ]:

            st.write(
                ui_t("本次运行结果目录："),
                summary[
                    "run_output_dir"
                ]
            )

        if summary[
            "initial_excel_file"
        ]:

            st.write(
                ui_t("Initial Excel："),
                summary[
                    "initial_excel_file"
                ]
            )

        if summary[
            "final_excel_file"
        ]:

            st.write(
                ui_t("Final Excel："),
                summary[
                    "final_excel_file"
                ]
            )

    # Reviewer decisions are shown separately from the final PASS. Explanations
    # are sourced from THIS Run only and do not modify its saved generation log.
    _explain_lines = ([] if history_preview else
                      list(st.session_state.get('last_run_logs') or []))
    _explain_run_dir = _uat_run_dir(summary)
    if _explain_run_dir is not None:
        _stored_completion = _uat_read_saved_generation(_explain_run_dir)
        if isinstance(_stored_completion, dict) and _stored_completion.get('log_lines'):
            _explain_lines = _stored_completion['log_lines']
        elif history_preview:
            _historical_log = _uat_read_verified_run_log(_explain_run_dir)
            if isinstance(_historical_log, dict):
                _explain_lines = _historical_log.get('log_lines') or []
    if (summary.get('rewrite_targets') or summary.get('delete_targets') or
            summary.get('deleted_ids') or any('Semantic=FAIL' in str(v) for v in _explain_lines)):
        with st.expander('🧩 Reviewer FAIL 原因与 Rewrite / Delete 依据（本 Run）'
                         if st.session_state.get('ui_language') == '中文'
                         else '🧩 Reviewer Failures and Repair / Deletion Reasons (This Run)',
                         expanded=False):
            st.code(_uat_review_explanations_from_log(_explain_lines, summary),
                    language='text', height=260)
            st.caption('只显示原日志、Reviewer Issue 或本 Run 摘要中的证据；缺失的首轮 Description 不推测。'
                       if st.session_state.get('ui_language') == '中文' else
                       'Reasons are drawn only from recorded issues of this Run; missing detail is not invented.')

    _uat_render_original_log_details(summary_override=summary if history_preview else None,
                                         key_prefix=log_key_prefix)


with st.expander(ui_t("🧪 网页操作演示（不调用 AI） / UI demo only"), expanded=False):
    # =========================================================
    # 网页快速测试模式
    # =========================================================

    st.divider()

    st.subheader(
        ui_t("⚡ 网页快速测试")
    )

    st.caption(
        ui_t("只测试网页交互，不调用 CodeBuddy、Requirement Extraction Agent、"
        "Generator Agent、Reviewer Agent 或 LangGraph。"
        "适合快速检查编辑、审核状态、删除、新增、Coverage、Traceability、"
        "版本保存和 Confirmed Excel。")
    )

    demo_col1, demo_col2 = st.columns(2)

    with demo_col1:

        if st.button(
            ui_t("进入网页快速测试模式"),
            width="stretch",
            type="secondary",
            disabled=st.session_state.demo_mode,
        ):
            _start_demo_mode()
            st.rerun()

    with demo_col2:

        if st.button(
            ui_t("退出网页快速测试模式"),
            width="stretch",
            disabled=not st.session_state.demo_mode,
        ):
            _stop_demo_mode()
            st.rerun()

    if st.session_state.demo_mode:
        st.success(
            ui_t("当前为 Demo 模式：使用 3 条模拟 Requirement / 6 条模拟 Test Case，"
            "不会产生真实 AI 调用费用或等待时间。")
        )


# =========================================================
# 上传文件
# =========================================================
#
# Demo / 网页快速测试模式使用内置模拟数据，
# 因此不显示“上传业务需求文档”控件。
# 退出 Demo 后恢复原来的上传区域。
# 仅修改页面展示，不改变真实 Pipeline 逻辑。
# =========================================================

uploaded_file = None
generator_prompt_version = "H0"
bank_v1_enabled = False
bank_v1_react_enabled = False
issue_agent_enabled = False


def _uat_mark_business_document_selected():
    """Handle a NEW uploader selection; do not alter Run data or AI memory."""
    st.session_state['_uat_new_business_document_selected'] = True


if not st.session_state.demo_mode:
    st.markdown('<div id="uat-create" class="uat-section-anchor"></div>', unsafe_allow_html=True)
    st.markdown(ui_t('### 01 · 需求上传、模型与银行配置'))
    st.caption("先上传原始需求，再选择模型和 Prompt；原有 UAT 流程保持不变，BANK_V1 可按需增加银行专项检查。" if st.session_state.get("ui_language", "中文") == "中文" else "Upload source requirements, choose a model and prompt; optional BANK_V1 banking checks do not replace the UAT workflow.")
    with st.container(border=True):

        uploaded_file = st.file_uploader(
            ui_t("上传业务需求文档"),
            type=[
                "docx",
                "pdf",
                "md"
            ],
            on_change=_uat_mark_business_document_selected,
        )

        # HY4 supports H0-H4; GLM-5.3 supports H0-H3; DeepSeek supports H0-H2.
        # Reset persisted widget state BEFORE creating the selectbox when switching
        # models, so an unsupported version cannot leak into the next run.
        _hy4_prompt_options = selected_generation_model == "hy4-preview"
        _deepseek_prompt_options = selected_generation_model == "deepseek-v4.1-flash"
        _glm_prompt_options = selected_generation_model == "glm-5.3"
        try:
            from src.llm.model_registry import get_generator_prompt_versions
            _allowed_prompt_versions = get_generator_prompt_versions(selected_generation_model)
        except (ValueError, ImportError):
            _allowed_prompt_versions = ("H0",)
        if st.session_state.get("generator_prompt_version_selector") not in _allowed_prompt_versions:
            st.session_state["generator_prompt_version_selector"] = "H0"

        def _normalize_prompt_version(value):
            text = str(value or "").strip()
            if text in _allowed_prompt_versions:
                return text
            match = re.match(r"(H[0-4])\b", text)
            if match and match.group(1) in _allowed_prompt_versions:
                return match.group(1)
            return "H0"

        _prompt_widget_key = f"generator_prompt_version_selector_display_{selected_generation_model}"
        _stored_version = _normalize_prompt_version(
            st.session_state.get("generator_prompt_version_selector"))
        _english_prompt_ui = st.session_state.get("ui_language", "中文") == "English"
        _prompt_descriptions = ({
            "H0": "Original baseline",
            "H1": ("Verifiable & atomic UAT" if _glm_prompt_options else
                   "Observable results & execution verification" if _deepseek_prompt_options else
                   "Execution quality optimized"),
            "H2": ("Evidence-grounded executable UAT" if _deepseek_prompt_options else
                   "Fixture & executability calibration" if _glm_prompt_options else
                   "Evidence-constrained execution"),
            "H3": ("Observable evidence precision" if _glm_prompt_options else
                   "Observable evidence & scenario restraint"),
            "H4": "Evidence-first executable core",
        } if _english_prompt_ui else {
            "H0": "原始基准版本",
            "H1": ("可验证原子化测试优化" if _glm_prompt_options else
                   "可观察结果与执行验证" if _deepseek_prompt_options else
                   "测试案例可执行性优化"),
            "H2": ("证据约束与真实可执行性" if _deepseek_prompt_options else
                   "测试数据与可执行性校准" if _glm_prompt_options else
                   "增强需求证据约束"),
            "H3": ("可观察证据与判定精度优化" if _glm_prompt_options else
                   "可观察结果与场景约束"),
            "H4": "Evidence-First 可执行测试核心优化",
        })
        _prompt_labels = {
            code: f"{code} - {_prompt_descriptions.get(code, code)} ({selected_generation_model})"
            for code in _allowed_prompt_versions}
        _prompt_labels_reverse = {label: code for code, label in _prompt_labels.items()}
        # A selectbox value from the current rerun is the user's latest
        # explicit choice.  Do not overwrite it with the previously stored
        # selector (that was the DS-H2 / HY4-H4 reset-to-H0 bug).
        _widget_value = st.session_state.get(_prompt_widget_key)
        _widget_version = _prompt_labels_reverse.get(
            str(_widget_value)) if _widget_value in _prompt_labels_reverse else None
        _current_prompt_version = (
            _widget_version
            if _widget_version in _allowed_prompt_versions
            else _stored_version)
        st.session_state["generator_prompt_version_selector"] = _current_prompt_version
        _current_label = _prompt_labels[_current_prompt_version]
        if _widget_version != _current_prompt_version:
            st.session_state[_prompt_widget_key] = _current_label

        generator_prompt_label = st.selectbox(
            ui_t("Generator Prompt Version"),
            options=list(_prompt_labels.values()),
            index=0,
            key=_prompt_widget_key,
            help=(
                "HY4 H0-H4: baseline, execution quality, evidence constraints, "
                "observable scenario restraint, and evidence-first executable core. "
                "GLM H1 is the verifiable atomic baseline; GLM H2 adds fixture and "
                "executability calibration on H1; GLM H3 adds observable evidence precision; "
                "DeepSeek H2 adds evidence-grounded execution checks on top of H1."
                if st.session_state.get("ui_language") == "English" else
                "HY4 提供 H0-H4；GLM-5.3 提供 H0-H3，H2 优化测试数据和可执行性，H3 优化可观察判定；"
                "DeepSeek 提供 H0-H2，H2 强化可执行性与需求证据。其他 Pipeline 逻辑不变。"
            ),
        )
        # Save the underlying H0-H4 code; never save translated labels.
        generator_prompt_version = _prompt_labels_reverse.get(
            str(generator_prompt_label), _normalize_prompt_version(generator_prompt_label))
        st.session_state["generator_prompt_version_selector"] = generator_prompt_version
        st.caption(
            ("当前执行配置（只读）：Model ID = " if st.session_state.get("ui_language", "中文") == "中文"
             else "Active execution configuration (read-only): Model ID = ")
            + str(selected_generation_model)
            + " · Backend = " + str(selected_backend)
            + " · Generator Prompt = " + str(generator_prompt_version)
        )

        # BANK_V1 is an explicit experiment mode; original model-specific prompts remain untouched.
        with st.expander(ui_t("🏦 银行专项增强 BANK_V1（点击配置） / Banking extension"), expanded=False):
            # Each selected Direct API model has its OWN bounded ReAct route and toggle.
            if selected_backend == "direct_api" and selected_generation_model in (
                "hy4-preview", "glm-5.3", "deepseek-v4.1-flash"
            ):
                bank_v1_enabled = st.checkbox(
                    "启用 BANK_V1 银行场景增强（虚构知识库；Requirement 优先）"
                    if st.session_state.get("ui_language", "中文") == "中文"
                    else "Enable BANK_V1 banking scenario enhancement (synthetic; requirements win)",
                    value=True, key="uat_bank_v1_enabled",
                )
                if bank_v1_enabled:
                    # Separate widget identities prevent toggling one model's ReAct from
                    # silently changing another model's experiment configuration.
                    _bank_react_keys = {
                        "hy4-preview": "uat_bank_v1_react_hy4_preview",
                        "glm-5.3": "uat_bank_v1_react_glm53",
                        "deepseek-v4.1-flash": "uat_bank_v1_react_enabled",
                    }
                    _bank_react_efforts = {
                        "hy4-preview": "high", "glm-5.3": "max", "deepseek-v4.1-flash": "max",
                    }
                    bank_v1_react_enabled = st.checkbox(
                        f"启用 BANK_V1 有界 ReAct（{selected_generation_model} 独立工具调用；最高思考强度 "
                        f"{_bank_react_efforts[selected_generation_model]}；额外 API 时间与费用）"
                        if st.session_state.get("ui_language", "中文") == "中文"
                        else f"Enable bounded ReAct for {selected_generation_model} "
                             f"(max supported effort: {_bank_react_efforts[selected_generation_model]}; additional API cost)",
                        value=True, key=_bank_react_keys[selected_generation_model],
                    )
                else:
                    bank_v1_react_enabled = False
                if bank_v1_enabled:
                    st.caption("BANK_V1 为独立增强实验；三模型保持各自 H0–H4 / H0–H3 / H0–H2 Prompt；"
                               "ReAct 只调用当前选中的模型，分别使用对应最高思考档位，不跨模型共享对话。"
                               if st.session_state.get("ui_language", "中文") == "中文"
                               else "BANK_V1 preserves each prompt family. Bounded ReAct calls only the selected model at its highest documented thinking effort.")
            else:
                # The backend itself refuses BANK_V1 (ai_main raises); tell the
                # user instead of silently pretending the option exists.
                bank_v1_enabled = False
                bank_v1_react_enabled = False
                st.caption(
                    "当前后端（" + str(selected_backend) + "）不支持 BANK_V1 银行知识增强；"
                    "切换到 Direct API 后可启用。"
                    if st.session_state.get("ui_language", "中文") == "中文"
                    else "BANK_V1 banking enhancement is unavailable on the "
                         + str(selected_backend)
                         + " backend; switch to Direct API to enable it.")

        issue_agent_enabled = st.checkbox(
            "启用 AI Agent 深度检测与自动修复（可能增加模型调用与费用）"
            if st.session_state.get("ui_language", "中文") == "中文"
            else "Enable AI Agent deep investigation and repair (may increase model calls and cost)",
            value=False,
            key="uat_issue_agent_enabled",
            help=(
                "独立于 BANK_V1。关闭时保持原有生成流程；开启后允许符合正式条件的 "
                "Issue 进入 Gate 1 / ReAct / Gate 2 / Extra Repair 流程。"
                if st.session_state.get("ui_language", "中文") == "中文" else
                "Independent of BANK_V1. Off keeps the original generation flow; "
                "on allows eligible Issues to enter Gate 1 / ReAct / Gate 2 / Extra Repair."
            ),
        )

        if selected_backend == "direct_api":
            st.markdown(
                '<div class="uat-bank-note">'
                + ("<b>银行专项状态：</b>" if st.session_state.get("ui_language", "中文") == "中文"
                   else "<b>Banking extension:</b> ")
                + ("BANK_V1 " + ("已开启" if bank_v1_enabled else "已关闭")
                   + " · ReAct " + ("已开启" if bank_v1_react_enabled else "已关闭")
                   + " · 原始需求优先 · Gold 风险召回率在评价页独立计算"
                   if st.session_state.get("ui_language", "中文") == "中文" else
                   "BANK_V1 " + ("ON" if bank_v1_enabled else "OFF")
                   + " · ReAct " + ("ON" if bank_v1_react_enabled else "OFF")
                   + " · Source requirements first · Gold recall assessed separately")
                + '</div>', unsafe_allow_html=True,
            )
            st.caption(
                (f"🏦 BANK_V1：{'开启' if bank_v1_enabled else '关闭'} · "
                 f"ReAct：{'开启' if bank_v1_react_enabled else '关闭'}（详细选项请展开上方区域）")
                if st.session_state.get("ui_language", "中文") == "中文" else
                (f"🏦 BANK_V1: {'ON' if bank_v1_enabled else 'OFF'} · "
                 f"ReAct: {'ON' if bank_v1_react_enabled else 'OFF'} (expand settings above)")
            )

        with st.expander(ui_t("📖 提示词版本与实验说明 / Prompt details"), expanded=False):
            if not (_hy4_prompt_options or _deepseek_prompt_options or _glm_prompt_options):
                st.caption(
                    "当前模型仅支持 H0 原始基准 Prompt。"
                    if st.session_state.get("ui_language", "中文") == "中文"
                    else "This model currently supports H0 Original Baseline only."
                )
            elif st.session_state.get("ui_language") == "中文":
                _prompt_explanation = {
                    "H0": "当前版本 H0：原始基准提示词，不作优化。",
                    "H1": ("GLM H1：使用原 GLM H4 的可验证原子化测试优化 Prompt；其他流程不变。"
                           if _glm_prompt_options else
                           "DeepSeek H1：使用原 DeepSeek H2 的可观察结果与执行验证 Prompt；其他流程不变。"
                           if _deepseek_prompt_options else
                           "HY4 H1：提高前置条件、测试数据、测试步骤和预期结果的可执行性，其他流程不变。"),
                    "H2": ("DeepSeek H2：在 H1 基础上强化真实可执行性、环境数据核实、可判定预期和需求事实边界；不添加业务规则。"
                           if _deepseek_prompt_options else
                           "GLM H2：在 H1 基础上校准可复现测试数据、前置准备和可观察判定；不新增业务规则，其他流程不变。"
                           if _glm_prompt_options else
                           "HY4 H2：强化需求依据，避免未经确认的规则假设，其他流程不变。"),
                    "H3": ("GLM H3：继承 H2，增强可观察判定、环境数据核实和需求证据边界；适用于各类银行业务，其他流程不变。"
                           if _glm_prompt_options else
                           "HY4 H3：强化可观察的预期结果，并减少无依据的测试场景，其他流程不变。"),
                    "H4": "HY4 H4：优先生成有直接需求依据的可执行核心场景，减少过度 Gap 与不必要的推断，其他流程不变。",
                }
                st.caption(_prompt_explanation[generator_prompt_version])
            elif generator_prompt_version == "H0":
                st.caption(ui_t("当前 Generator：H0 - Original Baseline（原始 Prompt，未修改）。"))
            elif generator_prompt_version == "H1" and _glm_prompt_options:
                st.caption("GLM H1: Former GLM H4 verifiable and atomic UAT optimization. Other pipeline stages unchanged.")
            elif generator_prompt_version == "H1" and _deepseek_prompt_options:
                st.caption("DeepSeek H1: Former DeepSeek H2 observable results and execution verification. Other pipeline stages unchanged.")
            elif generator_prompt_version == "H1":
                st.caption(ui_t("当前 Generator：H1 - Execution Quality Optimized。"
                                "仅优化 Generator Prompt；其他 Pipeline 逻辑保持不变。"))
            elif generator_prompt_version == "H2" and _deepseek_prompt_options:
                st.caption("DeepSeek H2: Evidence-grounded, executable and falsifiable UAT cases on top of H1; other stages unchanged.")
            elif generator_prompt_version == "H2" and _glm_prompt_options:
                st.caption("GLM H2: Fixture and executability calibration on top of GLM H1; other pipeline stages unchanged.")
            elif generator_prompt_version == "H2":
                st.caption(ui_t("当前 Generator：H2 - Evidence-Constrained Execution Optimized。"
                                "在 H1 执行质量优化基础上加强 Requirement Evidence 约束；"
                                "其他 Pipeline 逻辑保持不变。"))
            elif generator_prompt_version == "H3" and _glm_prompt_options:
                st.caption("GLM H3: Adds rule-specific observable verification, fixture validation and stricter source-evidence controls on top of GLM H2; all other stages unchanged.")
            elif generator_prompt_version == "H3":
                st.caption(ui_t("当前 Generator：H3 - Observable Evidence & Scenario Restraint。"
                                "在 H2 Evidence Guard 基础上增加 source-supported observation step，"
                                "并减少无依据的 inverse / partial scenario variation；"
                                "其他 Pipeline 逻辑保持不变。"))
            elif generator_prompt_version == "H4":
                st.caption("HY4 H4: Evidence-First Executable Core. Prioritizes directly testable conditions "
                           "and avoids unsupported assumptions or inflated requirement gaps; other stages unchanged.")

        if uploaded_file is not None:
            st.caption(ui_t("本次将自动执行 AI Requirement 语义增强，无需上传 Enhanced 文件。"))


# =========================================================
# 开始运行
# =========================================================

_uat_launch_guard_job = _uat_read_active_job(PROJECT_ROOT)
# 只有“真的在跑”的后台任务才锁住生成按钮；
# 已完成/失败的历史任务指针不应永久禁用按钮。
_uat_launch_guard_busy = bool(
    _uat_launch_guard_job
    and _uat_launch_guard_job.get('status') in ('starting', 'running')
    and not _uat_job_is_stale(_uat_launch_guard_job))

# This value is read BEFORE buttons are instantiated. A fresh click only
# schedules generation, giving Streamlit one completed blank-page pass to
# remove the last Run's stale metrics and editor before the blocking API call.
_uat_execute_pending = st.session_state.pop('_uat_pending_pipeline_execute', '')
start_pipeline_clicked = _uat_execute_pending == 'new'
resume_pipeline_clicked = _uat_execute_pending == 'resume'

# 生成/检测进行中：按钮保持灰色不可点，直到本次生成结束。
def _uat_preflight_wait_active() -> bool:
    """只有真实存在、且未超时的 preflight job 才算“检查中”。

    否则浏览器里遗留的 session_state 会让按钮永久变灰、页面每秒刷新。
    """
    key = st.session_state.get('_uat_preflight_wait')
    if not key:
        return False
    jobs = st.session_state.get('_uat_preflight_jobs')
    job = (jobs or {}).get(key) if isinstance(jobs, dict) else None
    if not isinstance(job, dict) or job.get('status') == 'done':
        return False
    started = st.session_state.get('_uat_preflight_started_at') or ''
    try:
        age = (datetime.now().astimezone() - datetime.fromisoformat(started)).total_seconds()
    except (TypeError, ValueError):
        age = 0.0
    return age < 900


# 生成状态自愈：会话里残留 running/starting，但后台既没有任务、也没有在跑
# 需求检查时，不能把“开始分析并生成”永久锁死。
_uat_active_job_now = _uat_read_active_job(PROJECT_ROOT)
if (st.session_state.get('last_run_status') in ('running', 'starting', 'checking_requirement')
        and not (_uat_active_job_now
                 and _uat_active_job_now.get('status') in ('starting', 'running'))
        and not _uat_preflight_wait_active()
        and not st.session_state.get('_uat_pending_pipeline_execute')):
    st.session_state['last_run_status'] = 'failed'
    st.session_state['last_run_error'] = '上次生成任务已结束或中断（后台没有正在运行的任务）。'

_uat_generation_in_progress = bool(
    st.session_state.get('last_run_status') in ('running', 'starting', 'checking_requirement')
    or _uat_preflight_wait_active())
_current_summary_for_confirm = st.session_state.get('last_run_summary') or {}
_uat_has_current_result = bool(
    _current_summary_for_confirm.get('run_id')
    and _current_summary_for_confirm.get('pipeline_completed')
    and not _current_summary_for_confirm.get('_uat_history_selection'))

if uploaded_file is not None:
    if _uat_has_current_result and not _uat_generation_in_progress:
        # 已有结果且尚未进入历史：先确认，不直接覆盖。
        if st.button(
            ui_t("开始分析并生成 UAT"),
            type="primary", width="stretch",
            key="uat_start_generate",
        ):
            st.session_state['_uat_confirm_regenerate'] = True
    else:
        if st.button(
            ui_t("开始分析并生成 UAT"),
            type="primary", width="stretch",
            on_click=_uat_prepare_for_new_generation_click,
            key="uat_start_generate",
            disabled=(_uat_launch_guard_busy or _uat_generation_in_progress),
        ):
            st.session_state['_uat_pending_pipeline_execute'] = 'new'
            st.caption(ui_t('正在准备新的独立 Run；上一轮结果已从当前工作台隐藏。'))

    if st.session_state.get('_uat_confirm_regenerate') and not _uat_generation_in_progress:
        st.warning(ui_t('⚠️ 已有生成结果，要重新生成吗？'
                        '重新生成不会删除已有的 Run 文件、历史记录或已保存的审核内容。'))
        _confirm_left, _confirm_right = st.columns(2)
        if _confirm_left.button(ui_t('✅ 是，重新生成'), type='primary',
                                key='uat_confirm_regenerate_yes',
                                use_container_width=True):
            st.session_state['_uat_confirm_regenerate'] = False
            _uat_prepare_for_new_generation_click()
            st.session_state['_uat_pending_pipeline_execute'] = 'new'
        if _confirm_right.button(ui_t('取消，保留当前结果'), key='uat_confirm_regenerate_no',
                                 use_container_width=True):
            st.session_state['_uat_confirm_regenerate'] = False
            st.rerun()

resume_candidate_path = Path(
    st.session_state.last_failed_input_path
) if st.session_state.last_failed_input_path else None

resume_available = bool(
    st.session_state.last_failed_run_id
    and resume_candidate_path is not None
    and resume_candidate_path.is_file()
)
if resume_available:
    # Resolve the Run through the SAME immutable identity the production
    # pipeline writes; never a CWD-relative path and never the folder name.
    _resume_run_id = str(st.session_state.last_failed_run_id).strip()
    try:
        _resume_run_dir = _uat_resolve_run_folder(RUNS_DIR, _resume_run_id)
    except (OSError, ValueError, TypeError):
        _resume_run_dir = None
    if _resume_run_dir is None:
        resume_available = False
    else:
        _resume_status_file = _resume_run_dir / "final_pipeline_status.json"
        _resume_status_text = ''
        if _resume_status_file.is_file():
            try:
                _resume_status = json.loads(
                    _resume_status_file.read_text(encoding="utf-8-sig"))
                if isinstance(_resume_status, dict):
                    _resume_status_text = str(
                        _resume_status.get("pipeline_status") or "").upper()
                else:
                    _resume_status_text = 'UNREADABLE'
            except (OSError, ValueError, TypeError):
                _resume_status_text = 'UNREADABLE'
        # ai_main.py refuses to resume a Run that already has an immutable
        # Excel baseline.  A missing status file means the Run was interrupted
        # before the Final Gate and is still resumable by the production flow.
        resume_available = bool(
            (_resume_run_dir / "experiment_config.json").is_file()
            and not (_resume_run_dir / "UAT_Final.xlsx").is_file()
            and not (_resume_run_dir / "UAT_Initial.xlsx").is_file()
            and _resume_status_text in (
                '', 'TECHNICAL_FAILURE', 'EXECUTION_FAILED'))

if resume_available:
    if st.button(
        ui_t("继续上次失败 Run（跳过已成功 Batch）"),
        type="secondary",
        on_click=_uat_prepare_for_new_generation_click,
        disabled=(_uat_launch_guard_busy
                  or bool(st.session_state.get('_uat_preflight_wait'))),
        help=ui_t(
            "复用同一个 run_id。Generator / "
            "Reviewer 的成功 checkpoint 可按原机制复用；语义增强仍会执行。"
        ),
    ):
        st.session_state['_uat_pending_pipeline_execute'] = 'resume'
        st.caption(ui_t('正在准备恢复失败 Run；上一轮页面结果已隐藏。'))

_UAT_RUN_CONTEXT = PROJECT_ROOT / "data" / "output" / "_uat_run_context.json"


def _uat_task_run_id(*, resume_run_id="", force_new=False):
    """One Run identity per task, created before Preflight and reused.

    Stored in the task's Streamlit state so a rerun/refresh keeps it, and a
    resumed task keeps its original Run ID. ``force_new`` starts a brand-new
    task (new Run ID, no inherited Clarification/Claim). Never process-global.
    """
    resumed = str(resume_run_id or "").strip()
    if resumed:
        st.session_state["_uat_run_id"] = resumed
        return resumed
    if force_new:
        st.session_state.pop("_uat_run_id", None)
    current = str(st.session_state.get("_uat_run_id") or "").strip()
    if not current:
        current = os.urandom(16).hex()
        st.session_state["_uat_run_id"] = current
    return current


_UAT_TASK_CONTEXT_DIR = PROJECT_ROOT / "data" / "output" / "_uat_task_context"


def _uat_task_context_path(run_id):
    """Per-Run context file: task A and task B never overwrite each other."""
    return _UAT_TASK_CONTEXT_DIR / (str(run_id or "").strip() + ".json")


def _uat_write_json_atomic(path, data):
    """Write JSON via a temp file + atomic replace (no half-written file)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)


def _uat_save_task_context(run_id, *, input_sha256="", input_name="",
                           stage="PREFLIGHT", payload=None, drafts=None,
                           clarification_path="", preflight_confirmed=False,
                           input_path="", pipeline_status="",
                           preflight_payload=None):
    """Persist one unfinished task (questions + user drafts) per Run ID."""
    base_payload = payload if isinstance(payload, dict) else {}
    full_payload = (preflight_payload if isinstance(preflight_payload, dict)
                    else {})
    record = {
        "run_id": str(run_id or "").strip(),
        "input_sha256": str(input_sha256 or "").strip(),
        "input_name": str(input_name or ""),
        "input_path": str(input_path or ""),
        "stage": str(stage or "PREFLIGHT"),
        "pipeline_status": str(pipeline_status or "").upper(),
        "saved_at": datetime.now().astimezone().isoformat(),
        "questions": list(base_payload.get("questions") or []),
        "optional_suggestions": list(
            base_payload.get("optional_suggestions") or []),
        # The full Preflight payload is needed to restore a clarification task
        # into the SAME execution channel (requirements/all_questions), not a
        # reduced display-only question list.
        "preflight_payload": {
            key: full_payload.get(key)
            for key in ("requirements", "all_questions", "blocking",
                        "model_used", "model_error", "classification_status",
                        "counts")
            if key in full_payload
        },
        "drafts": {str(k): str(v) for k, v in (drafts or {}).items()
                   if str(v).strip()},
        "clarification_path": str(clarification_path or ""),
        "preflight_confirmed": bool(preflight_confirmed),
    }
    if not record["run_id"]:
        return {}
    try:
        _uat_write_json_atomic(_uat_task_context_path(record["run_id"]), record)
        _uat_write_json_atomic(_UAT_RUN_CONTEXT, record)  # legacy mirror
    except OSError:
        return {}
    return record


def _uat_save_run_context(run_id, *, input_sha256="", input_name="",
                          stage="PREFLIGHT", input_path=""):
    return _uat_save_task_context(
        run_id, input_sha256=input_sha256, input_name=input_name, stage=stage,
        input_path=input_path)


def _uat_load_task_context(run_id):
    path = _uat_task_context_path(run_id)
    try:
        if not path.is_file():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _uat_load_run_context():
    return _uat_load_task_context(str(st.session_state.get("_uat_run_id") or ""))


def _uat_list_resumable_tasks():
    """Unfinished task contexts, newest first. COMPLETED is never resumable."""
    items = []
    try:
        paths = sorted(_UAT_TASK_CONTEXT_DIR.glob("*.json"))
    except OSError:
        return items
    for path in paths:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            continue
        if not isinstance(data, dict):
            continue
        run_id = str(data.get("run_id") or "").strip()
        if not run_id or str(data.get("stage") or "") == "COMPLETED":
            continue
        items.append(data)
    items.sort(key=lambda item: str(item.get("saved_at") or ""), reverse=True)
    return items


def _uat_restore_task_context(context):
    """Restore a persisted task: Run ID, Preflight questions and drafts."""
    data = context if isinstance(context, dict) else {}
    run_id = str(data.get("run_id") or "").strip()
    if not run_id:
        return ""
    st.session_state["_uat_run_id"] = run_id
    st.session_state["_uat_resumed_context"] = data
    input_path = str(data.get("input_path") or "").strip()
    if input_path:
        st.session_state["_uat_task_input_path"] = input_path
    questions = list(data.get("questions") or [])
    if questions:
        restored = (data.get("preflight_payload")
                    if isinstance(data.get("preflight_payload"), dict) else {})
        st.session_state["uat_preflight_questions"] = {
            "questions": questions,
            "optional_suggestions": list(
                data.get("optional_suggestions") or []),
            "all_questions": list(restored.get("all_questions") or []),
            "requirements": list(restored.get("requirements") or []),
            "counts": restored.get("counts") or {},
            "model_used": bool(restored.get("model_used")),
            "model_error": str(restored.get("model_error") or ""),
            "classification_status": str(
                restored.get("classification_status") or ""),
            "blocking": True,
        }
    for qid, text in (data.get("drafts") or {}).items():
        st.session_state["uat_pre_ans_" + str(qid)] = str(text)
    # An interrupted/failed pipeline Run can be resumed ONLY through the same
    # production `--resume-run` entry.  Never offer it as a "new" Run.
    stage = str(data.get("stage") or "").upper()
    if (stage in ("FAILED", "RUNNING") and input_path
            and Path(input_path).is_file()):
        usable = True
        resolver = globals().get("_uat_resolve_run_folder")
        runs_dir = globals().get("RUNS_DIR")
        if callable(resolver) and runs_dir is not None:
            try:
                folder = resolver(runs_dir, run_id)
            except (OSError, ValueError, TypeError):
                folder = None
            if folder is not None:
                usable = not ((folder / "UAT_Initial.xlsx").is_file()
                              or (folder / "UAT_Final.xlsx").is_file())
        if usable:
            st.session_state["last_failed_run_id"] = run_id
            st.session_state["last_failed_input_path"] = input_path
    if data.get("preflight_confirmed") and str(data.get("clarification_path") or ""):
        _payload_path = Path(str(data.get("clarification_path")))
        try:
            _approved = json.loads(_payload_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            _approved = {}
        if (isinstance(_approved, dict)
                and str(_approved.get("run_id") or "") == run_id
                and str(_approved.get("input_sha256") or "")
                == str(data.get("input_sha256") or "")):
            st.session_state["_uat_clarifications_path"] = str(_payload_path)
            st.session_state["_uat_preflight_confirmed"] = True
    return run_id



def _uat_clarification_text(zh, en):
    """Clarification UI text for the current language (business data untouched)."""
    return en if st.session_state.get('ui_language') == 'English' else zh

# 继续未完成任务：从磁盘恢复 Preflight 问题与草稿；用户确认后才启动 Pipeline。
_uat_resumable_tasks = _uat_list_resumable_tasks()
if _uat_resumable_tasks:
    with st.expander(_uat_clarification_text(
            '继续未完成任务', 'Resume Unfinished Task'), expanded=False):
        _uat_task_labels = {
            (str(item.get('input_name') or '—') + ' · '
             + str(item.get('run_id') or '') + ' · '
             + str(item.get('stage') or '') + ' · '
             + str(item.get('saved_at') or '')[:19]): str(item.get('run_id'))
            for item in _uat_resumable_tasks}
        _uat_task_pick = st.selectbox(
            _uat_clarification_text('选择要恢复的未完成任务',
                                    'Choose an unfinished task'),
            options=list(_uat_task_labels))
        if st.button(_uat_clarification_text('恢复该任务', 'Restore this task'),
                     disabled=_uat_launch_guard_busy):
            _uat_restored = _uat_restore_task_context(
                _uat_load_task_context(_uat_task_labels[_uat_task_pick]))
            if _uat_restored:
                st.session_state['_uat_pending_pipeline_execute'] = ''
                st.rerun()


# A detached supervisor already exists (pipeline_job.py); use it without
# blocking Streamlit for the whole model request.  A script that spends several
# minutes inside _iter_process_output() greys the ENTIRE app and prevents the
# history fragment/robot from being used.  The original long-running handler is
# retained below, but is not entered for normal launches.
class _UatNeedsClarification(RuntimeError):
    """生成前发现需求缺口：先停下来问用户，不启动流水线。"""

    def __init__(self, payload):
        super().__init__('需求存在缺口，需要先补充再生成。')
        self.payload = payload


class _UatPreflightPending(RuntimeError):
    """缺口检测在后台进行：本次不阻塞页面，也不启动流水线。"""


# 后台缺口检测任务：必须存在 session_state 里，Streamlit 每次重跑都会重置模块变量。
def _uat_preflight_jobs():
    jobs = st.session_state.get('_uat_preflight_jobs')
    if not isinstance(jobs, dict):
        jobs = {}
        st.session_state['_uat_preflight_jobs'] = jobs
    return jobs


def _uat_preflight_job_key(path):
    try:
        stat = Path(path).stat()
        return f'{Path(path).name}|{stat.st_size}|{stat.st_mtime_ns}'
    except OSError:
        return str(path)


def _uat_preflight_start(path, *, backend=None, model=None):
    """Launch preflight in a killable project-scoped child process.

    Domain logic remains identical to _uat_preflight_gaps, copied verbatim to
    preflight_worker.py. This is necessary because a blocked model API call in
    a Streamlit thread cannot be safely force-terminated from the Stop button.
    """
    from uuid import uuid4

    key = _uat_preflight_job_key(path)
    jobs = _uat_preflight_jobs()
    job = jobs.get(key)
    if isinstance(job, dict) and str(job.get('error') or '').startswith('CANCELLED'):
        jobs.pop(key, None)
        job = None
    if job is None:
        job_id = uuid4().hex
        folder = PROJECT_ROOT / 'data' / 'output' / 'preflight_jobs' / job_id
        folder.mkdir(parents=True, exist_ok=False)
        status_path = folder / 'status.json'
        config_path = folder / 'config.json'
        log_path = folder / 'worker.log'
        config = {
            'job_id': job_id,
            'status_path': str(status_path),
            'input_path': str(Path(path).resolve()),
            'backend': backend,
            'model': model,
        }
        config_path.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
        status_path.write_text(json.dumps({
            'job_id': job_id, 'status': 'running', 'stage': '准备检查需求…',
        }, ensure_ascii=False), encoding='utf-8')
        worker_path = PROJECT_ROOT / 'src' / 'uat_chat' / 'preflight_worker.py'
        kwargs = {}
        if os.name == 'nt':
            kwargs['creationflags'] = (
                getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0)
            )
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            kwargs['startupinfo'] = startupinfo
        else:
            kwargs['start_new_session'] = True
        with log_path.open('ab') as output:
            process = subprocess.Popen(
                [sys.executable, '-u', str(worker_path), str(config_path)],
                cwd=str(PROJECT_ROOT), env=os.environ.copy(),
                stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT,
                close_fds=True, **kwargs,
            )
        job = {'status': 'running', 'payload': None, 'error': '',
               'stage': '准备检查需求…', 'pid': process.pid,
               'job_id': job_id, 'status_path': str(status_path)}
        jobs[key] = job
    return key


def _uat_preflight_poll(key):
    job = _uat_preflight_jobs().get(key)
    if not isinstance(job, dict):
        return {'status': 'done', 'payload': None, 'error': ''}
    if job.get('cancel'):
        return job
    status_path = job.get('status_path')
    if status_path:
        try:
            payload = json.loads(Path(status_path).read_text(encoding='utf-8'))
            if (isinstance(payload, dict)
                    and payload.get('job_id') == job.get('job_id')
                    and payload.get('status') in ('running', 'done')):
                for field in ('status', 'stage', 'payload', 'error'):
                    if field in payload:
                        job[field] = payload[field]
        except (OSError, ValueError, TypeError):
            pass
    return job


def _uat_requirement_to_dict(requirement):
    """把 Requirement 对象转成 gap_analyzer 需要的字典（只读）。"""
    def read(name, fallback=None):
        value = getattr(requirement, name, fallback)
        return fallback if value is None else value

    return {
        'requirement_id': str(read('requirement_id', '') or ''),
        'title': str(read('title', '') or ''),
        'description': str(read('description', '') or ''),
        'acceptance_criteria': list(read('acceptance_criteria', []) or []),
    }


def _uat_matching_approved_clarifications(path, run_id=""):
    """Return the previously approved answers ONLY for this exact document.

    Reusing them prevents asking the same business question twice; a different
    file (sha256 mismatch) or another Run is rejected and never merged into
    this Run.  ai_main.py re-checks the same identity with UAT_APP_RUN_ID.
    """
    try:
        import hashlib as _hashlib
        import json as _json
        target = PROJECT_ROOT / 'data' / 'output' / '_uat_clarifications_pending.json'
        if not target.is_file() or target.is_symlink():
            return None
        payload = _json.loads(target.read_text(encoding='utf-8'))
        if not isinstance(payload, dict) or payload.get('approved') is False:
            return None
        expected_run = str(
            run_id or st.session_state.get('_uat_run_id') or '').strip()
        declared_run = str(payload.get('run_id') or '').strip()
        if expected_run and declared_run and declared_run != expected_run:
            return None
        current_sha = _hashlib.sha256(Path(path).read_bytes()).hexdigest()
        if str(payload.get('input_sha256') or '').strip().lower() != current_sha:
            return None
        by_requirement = payload.get('by_requirement')
        if not isinstance(by_requirement, dict):
            return None
        # Only answers that passed the semantic gate may be reused. Legacy
        # payloads (no validation) must not be treated as answered.
        from bank_uat.clarifications import ANSWERED_VALID
        valid = any(
            str((answer.get('validation') or {}).get('status') or '').upper()
            == ANSWERED_VALID
            for answers in by_requirement.values() if isinstance(answers, list)
            for answer in answers if isinstance(answer, dict))
        if not valid:
            return None
        return payload
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _uat_preflight_gaps(path, *, backend=None, model=None, progress=None):
    """生成前判断“能否写出确定的 Expected Result”。

    两层：Python 确定性规则 + 一次轻量模型语义复核（强制）。模型失败时降级为
    规则版并如实标记，绝不编造答案；两条路径都不会修改上传原文。

    ``progress(text)`` 用于把当前步骤回传给页面（进度条上方的说明）。
    """
    def report_stage(text):
        if callable(progress):
            try:
                progress(text)
            except Exception:
                pass

    report_stage('读取文档并解析需求')
    try:
        from src.document.document_parser import DocumentParser
        from src.requirements.requirement_extractor import RequirementExtractor
        from bank_uat.gap_analyzer import (
            analyze_requirements, analyze_with_model, merge_reports,
        )
    except ImportError:
        return None
    try:
        text = DocumentParser().parse(Path(path))
        # 预检提取只用本地规则，绝不触发 AI Requirement Discovery Fallback。
        requirements = RequirementExtractor.extract(text, allow_ai_fallback=False)
    except (OSError, ValueError, RuntimeError, TypeError):
        return None
    if not requirements:
        return None
    report_stage('本地规则：检查每条需求能否写出确定的预期结果')
    payload = [_uat_requirement_to_dict(item) for item in requirements]
    python_report = analyze_requirements({'requirements': payload})

    model_report, model_error = None, ''
    if backend and model:
        report_stage('模型语义复核：判断还有哪些隐性缺口（只提问）')
        try:
            from src.llm.client_factory import create_llm_client
            client = create_llm_client(backend=backend, model=model,
                                       setting_sources='user')
            model_report = analyze_with_model(payload, client=client)
        except Exception as exc:  # 网络/额度/格式问题不阻断生成
            model_error = f'{type(exc).__name__}: {exc}'[:300]

    report_stage('合并两层结果并整理澄清问题')

    report = merge_reports(python_report, model_report) if model_report else python_report
    all_questions = [
        {'requirement_id': req['requirement_id'], **gap}
        for req in report.get('requirements', [])
        for gap in req.get('gaps', [])
    ]
    if not all_questions:
        return None
    # 模型已在同一次 Preflight 调用中给出语义分类（ANSWERED_BY_AC /
    # PARTIALLY_ANSWERED / OPTIONAL_RISK_SUGGESTION / BLOCKING_GAP / DEFERRED）。
    # Python 只负责校验、合并已批准回答并组装展示结构，不再用关键词重新猜测。
    try:
        from bank_uat.clarifications import classify_questions
        try:
            approved = _uat_matching_approved_clarifications(path)
        except NameError:       # 单独抽取函数做离线测试时该辅助函数可能未被加载
            approved = None
        classified = classify_questions(all_questions, requirements=payload,
                                        approved_answers=approved or {},
                                        decision='answered')
        classified_questions = classified['questions']
        blocking = [item for item in classified_questions
                    if item.get('blocking')
                    and item.get('status') in ('PENDING', 'PARTIALLY_ANSWERED')]
        optional = [item for item in classified_questions
                    if not item.get('blocking')
                    and item.get('status') in ('OPTIONAL_RISK_SUGGESTION',
                                               'PARTIALLY_ANSWERED', 'DEFERRED')]
        common = {'report': report, 'counts': classified['counts'],
                  'supplements': classified['supplements'],
                  'requirements': payload,
                  'all_questions': classified_questions,
                  'optional_suggestions': optional,
                  'classification_status': ('UNVERIFIED' if model_error else 'COMPLETED'),
                  'model_used': bool(model_report), 'model_error': model_error}
        if not blocking:
            # Python-only advisory hints must not create a clarification payload;
            # model classifications (optional/AC-answered) still get archived.
            # A failed semantic call is recorded as UNVERIFIED instead of being
            # silently presented as a completed classification.
            if not model_report and not model_error:
                return None
            return {**common, 'questions': classified_questions, 'blocking': False}
        return {**common, 'questions': blocking[:10], 'blocking': True}
    except (ImportError, TypeError, ValueError, KeyError, AttributeError):
        blocking = [item for item in all_questions if item.get('blocking')]
        if not blocking:
            return {'report': report, 'questions': all_questions,
                    'blocking': False, 'requirements': payload,
                    'model_used': bool(model_report), 'model_error': model_error}
        return {'report': report, 'questions': blocking[:10], 'blocking': True,
                'requirements': payload,
                'model_used': bool(model_report), 'model_error': model_error}


def _uat_save_preflight_draft():
    """Persist what the user has typed so far as DRAFTs (no LLM, no approval).

    Runs on the widget's ``on_change`` so a page closed before submit still
    restores the typed answers. Only this Run's own question IDs are read.
    """
    payload = st.session_state.get("uat_preflight_questions") or {}
    ids = [str(item.get("gap_id") or "")
           for item in (payload.get("questions") or [])]
    ids += [str(item.get("gap_id") or "")
            for item in (payload.get("optional_suggestions") or [])]
    drafts = {}
    for qid in ids:
        if not qid:
            continue
        value = st.session_state.get("uat_pre_ans_" + qid)
        if value is None:
            value = st.session_state.get("uat_opt_ans_" + qid)
        if value is not None and str(value).strip():
            drafts[qid] = str(value)
    try:
        saved = _uat_save_task_context(
            _uat_task_run_id(), stage="WAITING_FOR_HUMAN",
            payload=payload, drafts=drafts)
    except Exception as exc:  # noqa: BLE001
        saved = {}
        st.session_state["_uat_draft_save_error"] = (
            f"{type(exc).__name__}: {exc}")
        return {}
    if not saved:
        st.session_state["_uat_draft_save_error"] = (
            "草稿保存失败：未写入任务上下文。")
        return {}
    st.session_state.pop("_uat_draft_save_error", None)
    return drafts


def _uat_apply_preflight_answers(answers):
    # DRAFT only: persists what the user typed; never an approval.
    if "_uat_save_task_context" in globals() and "_uat_task_run_id" in globals():
        _uat_save_task_context(
            _uat_task_run_id(),
            stage="WAITING_FOR_HUMAN",
            payload=st.session_state.get("uat_preflight_questions") or {},
            drafts={str(k): str(v) for k, v in (answers or {}).items()
                    if str(v).strip()})
    """Semantically validate human answers BEFORE they can reach generation.

    A click on "确认补充" records user intent only. One batched model call
    judges relevance/sufficiency; Python enforces the gate. Invalid answers
    stay in the audit file but never enter the Generator's requirement context.
    """
    from bank_uat.clarifications import (
        ANSWERED_VALID, build_validated_clarification_payload, validate_answers,
    )

    payload = st.session_state.get('uat_preflight_questions') or {}
    mandatory_questions = [item for item in (payload.get('questions') or [])
                           if isinstance(item, dict)]
    optional_questions = [item for item in (payload.get('optional_suggestions') or [])
                          if isinstance(item, dict)]
    optional_ids = {str(item.get('gap_id') or '') for item in optional_questions}
    optional_ids.discard('')
    display_questions = [item for item in
                         (payload.get('all_questions') or mandatory_questions)
                         if isinstance(item, dict)]
    normalized = {}
    for question in list(mandatory_questions) + list(optional_questions):
        qid = str(question.get('gap_id') or '')
        if qid:
            normalized[qid] = str(answers.get(qid) or '').strip()
    answered_questions = []
    seen_ids = set()
    for question in mandatory_questions:
        qid = str(question.get('gap_id') or '')
        text = normalized.get(qid, '')
        if not qid or not text or qid in seen_ids:
            continue
        seen_ids.add(qid)
        row = dict(question)
        row['answer'] = text
        row['origin'] = ('OPTIONAL_SUGGESTION' if qid in optional_ids
                         else 'MANDATORY_GAP')
        answered_questions.append(row)
    for question in optional_questions:
        qid = str(question.get('gap_id') or '')
        text = normalized.get(qid, '')
        if not qid or not text or qid in seen_ids:
            continue
        seen_ids.add(qid)
        row = dict(question)
        row['answer'] = text
        row['origin'] = 'OPTIONAL_SUGGESTION'
        answered_questions.append(row)

    backend = str(st.session_state.get('uat_llm_backend') or 'codebuddy_cli')
    model = str(st.session_state.get('uat_generation_model') or 'hy4-preview')
    client = None
    client_error = ''
    if answered_questions:
        try:
            from src.llm.client_factory import create_llm_client
            client = create_llm_client(backend=backend, model=model,
                                       setting_sources='user')
        except Exception as exc:  # noqa: BLE001 - degrade, never auto-approve
            client_error = f'{type(exc).__name__}: {exc}'[:300]
    validation = validate_answers(
        answered_questions, payload.get('requirements') or [], client=client)
    if client_error and not validation.get('model_error'):
        validation['model_error'] = client_error

    pending_payload = build_validated_clarification_payload(
        validation,
        input_sha256=str(st.session_state.get('_uat_clarifications_doc_sha') or ''),
        input_file_name=str(st.session_state.get('_uat_clarifications_doc_name') or ''),
        backend=backend, model=model,
        requirements=payload.get('requirements') or [],
        run_id=(_uat_task_run_id()
                if '_uat_task_run_id' in globals() else ''))
    target = PROJECT_ROOT / 'data' / 'output' / '_uat_clarifications_pending.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(pending_payload, ensure_ascii=False, indent=2),
                      encoding='utf-8')
    if '_uat_save_task_context' in globals() and '_uat_task_run_id' in globals():
        _uat_save_task_context(
            _uat_task_run_id(), stage="CLARIFICATION_REVIEW_PENDING",
            payload=payload, clarification_path=str(target),
            preflight_confirmed=False)
    rows_by_id = {str(item.get('question_id') or ''): item
                  for item in (validation.get('items') or []) if isinstance(item, dict)}
    st.session_state['_uat_answer_validation'] = rows_by_id

    record_questions = []
    for question in display_questions:
        qid = str(question.get('gap_id') or '')
        row = dict(question)
        row['answer'] = normalized.get(qid, '')
        item = rows_by_id.get(qid)
        if item:
            row['validation_status'] = item.get('status') or ''
            row['validation_reason'] = item.get('reason') or ''
        record_questions.append(row)

    def _uat_confirm_task_context(clarification_path=""):
        """Persist the approved task so a refresh resumes the SAME Run."""
        saver = globals().get('_uat_save_task_context')
        task_id = globals().get('_uat_task_run_id')
        if not callable(saver) or not callable(task_id):
            return
        try:
            saver(task_id(), stage="CLARIFICATION_APPROVED",
                  payload=payload,
                  clarification_path=str(clarification_path or ""),
                  preflight_confirmed=True,
                  input_path=str(
                      st.session_state.get('_uat_task_input_path') or ''))
        except (OSError, TypeError, ValueError):
            pass

    if not answered_questions:
        # No answer was typed: keep the original "continue without clarification".
        _uat_write_preflight_record('answered', record_questions, {})
        st.session_state['_uat_preflight_confirmed'] = True
        st.session_state.pop('_uat_clarifications_path', None)
        st.session_state.pop('uat_preflight_questions', None)
        st.session_state['last_run_status'] = 'starting'
        _uat_confirm_task_context('')
        return True

    if validation.get('status') != 'COMPLETED':
        mandatory_answered = any(
            str(q.get('origin')) == 'MANDATORY_GAP' for q in answered_questions)
        if mandatory_answered:
            st.error(_uat_clarification_text(
                '回答暂不能应用：业务相关性校验未完成。',
                'Answers cannot be applied yet: business-relevance validation did not complete.')
                + ((' ' + str(validation.get('model_error') or '')[:200])
                   if validation.get('model_error') else ''))
            st.info(_uat_clarification_text(
                '所有回答已保留在审计记录中；请重试，或点击“暂不补充，先按原文生成”。',
                'All answers are kept in the audit record. Retry, or click '
                '“Skip Optional Suggestions and Generate”.'))
            _uat_write_preflight_record('answer_validation_failed',
                                        record_questions, normalized)
            return False
        # Only optional answers were submitted: never block generation.
        st.warning(_uat_clarification_text(
            '可选补充暂不能应用（业务相关性校验未完成），已按原需求继续；回答仍保留在审计记录中。',
            'Optional clarifications cannot be applied yet (validation did not complete); '
            'generation continues from the source. Answers stay in the audit record.'))
        _uat_write_preflight_record('optional_validation_failed',
                                    record_questions, normalized)
        st.session_state['_uat_preflight_confirmed'] = True
        st.session_state.pop('_uat_clarifications_path', None)
        st.session_state.pop('uat_preflight_questions', None)
        st.session_state['last_run_status'] = 'starting'
        _uat_confirm_task_context('')
        return True

    rejected = [item for item in (validation.get('items') or [])
                if str(item.get('status') or '') != ANSWERED_VALID]
    rejected_mandatory = [item for item in rejected
                          if str(item.get('origin') or 'MANDATORY_GAP')
                          != 'OPTIONAL_SUGGESTION']
    rejected_optional = [item for item in rejected
                         if str(item.get('origin') or '') == 'OPTIONAL_SUGGESTION']
    labels = {
        'ANSWER_INSUFFICIENT': ('回答不充分', 'Insufficient answer'),
        'ANSWER_IRRELEVANT': ('与当前问题无关', 'Unrelated to the current question'),
        'DEFERRED': ('无法判断', 'Could not be determined'),
    }
    if rejected_mandatory:
        for item in rejected_mandatory[:8]:
            status = str(item.get('status') or '')
            zh, en = labels.get(status, (status, status))
            st.warning('⚠️ ' + str(item.get('question') or '') + ' —— '
                       + _uat_clarification_text(zh, en) + '：'
                       + str(item.get('reason') or ''))
        st.info(_uat_clarification_text(
            '以上必填回答不会进入正式需求（仍保留在审计记录）；请修改后重新确认，'
            '或点击“暂不补充，先按原文生成”。',
            'The required answers above will not enter the formal requirement '
            '(they stay in the audit record). Fix them and confirm again, or click '
            '“Skip Optional Suggestions and Generate”.'))
        _uat_write_preflight_record('answer_validation_failed',
                                    record_questions, normalized)
        return False
    if rejected_optional:
        for item in rejected_optional[:8]:
            status = str(item.get('status') or '')
            zh, en = labels.get(status, (status, status))
            st.warning('⚠️ ' + str(item.get('question') or '') + ' —— '
                       + _uat_clarification_text(zh, en) + '：'
                       + str(item.get('reason') or ''))
        st.info(_uat_clarification_text(
            '以上可选补充不会进入正式需求；其他已通过校验的补充继续生效。',
            'The optional clarifications above will not enter the formal requirement; '
            'other validated clarifications still apply.'))

    _uat_write_preflight_record('answered', record_questions, normalized)
    st.session_state['_uat_preflight_confirmed'] = True
    st.session_state['_uat_clarifications_path'] = str(target)
    st.session_state.pop('uat_preflight_questions', None)
    st.session_state['last_run_status'] = 'starting'
    _uat_confirm_task_context(str(target))
    return True


def _uat_write_preflight_record(decision, questions, answers):
    """把“问了什么/答了什么/选了什么”写成一份记录，随 Run 归档。

    必须保留 gap_id 等身份字段：02 页面用它与 answers / 已提交澄清逐条对齐。
    早期记录漏掉 gap_id，导致四条真实回答全部显示成“没回答”。
    """
    target = PROJECT_ROOT / 'data' / 'output' / '_uat_preflight_record.json'
    target.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for question in (questions or []):
        if not isinstance(question, dict):
            continue
        row = {'requirement_id': str(question.get('requirement_id') or ''),
               'gap_type': str(question.get('gap_type') or ''),
               'question': str(question.get('question') or ''),
               'source_quote': str(question.get('source_quote') or '')}
        for key in ('gap_id', 'question_id', 'status', 'reason', 'answer',
                    'ac_marker', 'ac_text', 'blocking',
                    'validation_status', 'validation_reason',
                    'classification', 'classification_reason',
                    'answered_facts', 'unanswered_facts', 'ac_ref', 'fact_key'):
            value = question.get(key)
            if value not in (None, ''):
                row[key] = value
        rows.append(row)
    target.write_text(json.dumps({
        'decision': str(decision),
        'questions': rows,
        'answers': {str(k): str(v) for k, v in (answers or {}).items()},
        'source_requirement_modified': False,
    }, ensure_ascii=False, indent=2), encoding='utf-8')
    st.session_state['_uat_preflight_record_path'] = str(target)
    return target


@st.fragment(run_every=5)
def _uat_preflight_poll_fragment():
    """需求检测进行中：显示进度条 + 计时器，并每秒轮询一次。"""
    key = st.session_state.get('_uat_preflight_wait')
    if not key:
        return
    jobs = st.session_state.get('_uat_preflight_jobs')
    known = isinstance(jobs, dict) and key in jobs
    job = _uat_preflight_poll(key)
    # _uat_preflight_wait_active() 对“已完成”的 job 也返回 False。必须先看完成
    # 状态：否则语义复核一结束就会被当成“中断”，结果被丢弃、生成永远不启动，
    # 页面停在 checking_requirement（按钮变灰、02 区域空白）。
    if not known or (job['status'] != 'done' and not _uat_preflight_wait_active()):
        st.session_state.pop('_uat_preflight_wait', None)
        st.session_state.pop('_uat_preflight_started_at', None)
        st.warning(ui_t('需求检查已中断（后台任务丢失或超时），已恢复可操作状态；'
                        '可以重新点击“开始分析并生成 UAT”。'))
        return
    if job['status'] != 'done':
        _started_raw = st.session_state.get('_uat_preflight_started_at') or ''
        _elapsed = 0.0
        try:
            _elapsed = max(0.0, (datetime.now().astimezone()
                                 - datetime.fromisoformat(_started_raw)).total_seconds())
        except (TypeError, ValueError):
            _elapsed = 0.0
        _stage = str(job.get('stage') or '正在启动需求检查…')
        # 进度条上方先说明“现在在做什么”，再给出进度与计时。
        st.markdown(
            ('**In progress:** '
             if st.session_state.get('ui_language') == 'English'
             else '**正在进行：** ') + ui_t(_stage))
        st.progress(min(0.95, max(0.05, _elapsed / 45.0)))
        st.caption(
            ui_t('⏳ 已用时 ' f'{int(_elapsed) // 60:02d}:{int(_elapsed) % 60:02d}'
            '　·　历史记录可继续查看，完成后自动继续。'))
        return
    st.session_state.pop('_uat_preflight_wait', None)
    st.session_state.pop('_uat_preflight_started_at', None)
    if job.get('cancel') or str(job.get('error') or '').startswith('CANCELLED'):
        st.info(ui_t('已终止需求检查，本次不会自动开始生成。'))
        return
    if job.get('error'):
        st.caption('模型语义复核不可用，已降级为本地规则：' + str(job['error']))
    payload = job.get('payload')
    if payload and not payload.get('blocking', True):
        # 检查已完成，但所有问题都已被本 Run 澄清/AC/可选建议解决：
        # 不再向用户索要，复用同一份文档的已批准回答并自动开始生成。
        _reused_answers = PROJECT_ROOT / 'data' / 'output' / '_uat_clarifications_pending.json'
        if _reused_answers.is_file():
            st.session_state['_uat_clarifications_path'] = str(_reused_answers)
        _uat_write_preflight_record('auto_answered', payload.get('questions') or [], {})
        st.session_state['_uat_pending_pipeline_execute'] = 'new'
    elif payload:
        st.session_state['uat_preflight_questions'] = payload
        st.session_state['last_run_status'] = 'needs_clarification'
    else:
        # 无需补充：记录并自动开始生成，避免用户再点一次。
        _uat_write_preflight_record('not_needed', [], {})
        st.session_state['_uat_pending_pipeline_execute'] = 'new'
    st.rerun()



def _uat_render_preflight_panel():
    """先问后生成：展示缺口问题，用户补充后才启动。"""
    # While the real generation job is running, the old clarification form
    # must not remain interactive or be drawn again by a fragment rerun.
    if st.session_state.get('last_run_status') in (
            'running', 'starting', 'checking_requirement'):
        return
    if _uat_preflight_wait_active():
        return
    payload = st.session_state.get('uat_preflight_questions')
    if not payload:
        return
    english = st.session_state.get('ui_language') == 'English'
    st.warning('⚠️ 生成前发现需求缺口：请先补充下面的信息，确认后才会开始生成。'
               if not english else
               '⚠️ Requirement gaps found. Answer them first; generation starts after you confirm.')
    if payload.get('model_used'):
        st.caption(ui_t('检测方式：Python 规则 + 一次模型语义复核（只提问，不代填答案）。'))
    elif payload.get('model_error'):
        st.caption(ui_t('模型语义复核不可用，已降级为本地规则：') + str(payload['model_error']))
    answered = {}
    validation_rows = st.session_state.get('_uat_answer_validation') or {}
    suggestions = [item for item in (payload.get('optional_suggestions') or [])
                   if isinstance(item, dict)]
    optional_ids = {str(item.get('gap_id') or '') for item in suggestions}
    optional_ids.discard('')

    st.markdown(_uat_clarification_text(
        '#### 必须补充的需求缺口（Required Clarifications）',
        '#### Required Clarifications'))
    for question in payload.get('questions', []):
        qid = str(question.get('gap_id') or '')
        if qid and qid in optional_ids:
            continue
        st.markdown('**' + str(question.get('requirement_id') or '—') + '** · '
                    + str(question.get('gap_type') or ''))
        st.write(str(question.get('question') or ''))
        if question.get('source_quote'):
            st.caption(ui_t('原文：') + str(question['source_quote'])[:240])
        if question.get('answered_facts'):
            st.caption(ui_t('已由 Requirement/AC 回答：')
                       + str(question['answered_facts'])[:300])
        if question.get('unanswered_facts'):
            st.caption(ui_t('仍需补充：') + str(question['unanswered_facts'])[:300])
        answered[qid] = st.text_area(ui_t('补充说明（按原文保存）'),
                                     key='uat_pre_ans_' + qid,
                                     height=70,
                                     on_change=_uat_save_preflight_draft,
                                     placeholder=ui_t('直接写业务答复；会随需求一起交给模型，意思不会被改动'))
        _validation = validation_rows.get(qid) if isinstance(validation_rows, dict) else None
        if isinstance(_validation, dict):
            _status = str(_validation.get('status') or '')
            if _status == 'ANSWERED_VALID':
                st.caption(ui_t('✅ 已通过业务相关性校验。'))
            elif _status == 'ANSWER_INSUFFICIENT':
                st.caption(ui_t('⚠️ 回答不充分：') + str(_validation.get('reason') or ''))
            elif _status == 'ANSWER_IRRELEVANT':
                st.caption(ui_t('⛔ 回答与当前问题无关，不会进入正式需求：')
                           + str(_validation.get('reason') or ''))
            else:
                st.caption(ui_t('⏳ 该回答暂未通过校验：')
                           + str(_validation.get('reason') or ''))
    if suggestions:
        with st.expander(ui_t('💡 可选风险建议（不阻断生成，仅供参考）'), expanded=False):
            st.caption(_uat_clarification_text(
                '#### 可选风险建议（Optional Risk Suggestions）',
                '#### Optional Risk Suggestions'))
            st.caption(ui_t('这些不是缺失的业务事实：现有 Requirement/AC 已能生成客观测试，'
                           '以下只是银行风险或实现细节建议，不会被自动写入正式需求。'))
            st.caption(_uat_clarification_text(
                '可选建议默认不选中；勾选并填写才会提交。未填写或未勾选的建议不会进入正式需求，也不阻断生成。',
                'Optional suggestions are unselected by default. Only checked items with text '
                'are submitted; unselected or empty ones never enter the formal requirement '
                'and never block generation.'))
            for item in suggestions:
                oid = str(item.get('gap_id') or '')
                st.markdown('**' + str(item.get('requirement_id') or '—') + '** · '
                            + str(item.get('gap_type') or ''))
                st.write(str(item.get('question') or ''))
                if item.get('answered_facts'):
                    st.caption(ui_t('AC 已回答：') + str(item['answered_facts'])[:300])
                if item.get('unanswered_facts'):
                    st.caption(ui_t('题干提到但原文未规定：')
                               + str(item['unanswered_facts'])[:300])
                if item.get('classification_reason'):
                    st.caption(ui_t('为何不阻断：') + str(item['classification_reason'])[:300])
                selected = st.checkbox(
                    _uat_clarification_text('补充此项', 'Add Clarification'),
                    key='uat_opt_sel_' + oid)
                if selected:
                    answered[oid] = st.text_area(
                        _uat_clarification_text('可选补充说明（按原文保存）',
                                                'Optional clarification details (stored verbatim)'),
                        key='uat_opt_ans_' + oid, height=70,
                        on_change=_uat_save_preflight_draft,
                        placeholder=ui_t('直接写业务答复；会随需求一起交给模型，意思不会被改动'))
                    _validation = validation_rows.get(oid) if isinstance(validation_rows, dict) else None
                    if isinstance(_validation, dict):
                        _status = str(_validation.get('status') or '')
                        if _status == 'ANSWERED_VALID':
                            st.caption(ui_t('✅ 已通过业务相关性校验。'))
                        elif _status == 'ANSWER_INSUFFICIENT':
                            st.caption(ui_t('⚠️ 回答不充分：') + str(_validation.get('reason') or ''))
                        elif _status == 'ANSWER_IRRELEVANT':
                            st.caption(ui_t('⛔ 回答与当前问题无关，不会进入正式需求：')
                                       + str(_validation.get('reason') or ''))
                        else:
                            st.caption(ui_t('⏳ 该回答暂未通过校验：')
                                       + str(_validation.get('reason') or ''))
                else:
                    st.caption(_uat_clarification_text(
                        '此项为可选建议，不影响生成。',
                        'This suggestion is optional and does not block generation.'))
    left, right = st.columns([1, 1])
    if left.button(ui_t('✅ 确认补充并开始生成'), type='primary', use_container_width=True):
        if _uat_apply_preflight_answers(answered):
            # 不整页刷新：面板立即隐藏，启动交给已有的“干净画面”分片，
            # 正在查看的历史记录保持不变。
            st.session_state['_uat_pending_pipeline_execute'] = 'new'
        # 校验未通过时面板保留，逐条原因已显示；回答仍在审计文件中。
    if right.button(ui_t('暂不补充，先按原文生成'), use_container_width=True):
        # 跳过也要保留用户已填内容，并把每条标为 SKIPPED（不进入正式需求）。
        record_questions = []
        for question in (payload.get('all_questions') or payload.get('questions') or []):
            if not isinstance(question, dict):
                continue
            row = dict(question)
            qid = str(question.get('gap_id') or '')
            row['answer'] = str(answered.get(qid) or '')
            if row['answer']:
                row['validation_status'] = 'SKIPPED'
                row['validation_reason'] = '用户主动跳过，按原始需求生成。'
            record_questions.append(row)
        _uat_write_preflight_record('skipped', record_questions, answered)
        st.session_state['_uat_preflight_confirmed'] = True
        st.session_state['_uat_clarifications_path'] = ''
        st.session_state.pop('_uat_answer_validation', None)
        st.session_state.pop('uat_preflight_questions', None)
        st.session_state['_uat_pending_pipeline_execute'] = 'new'
        # Keep the approved (skipped) task resumable under the SAME Run ID.
        try:
            _uat_save_task_context(
                _uat_task_run_id(), stage="CLARIFICATION_APPROVED",
                clarification_path='', preflight_confirmed=True,
                input_path=str(
                    st.session_state.get('_uat_task_input_path') or ''))
        except (OSError, TypeError, ValueError, NameError):
            pass


def _uat_launch_nonblocking_generation(*, resume=False):
    # Only a genuinely live worker blocks a new launch. A terminal/stale job
    # pointer must never lock generation forever; Run files are never touched.
    active = _uat_read_active_job(PROJECT_ROOT)
    if active and active.get('status') in ('starting', 'running'):
        stale_check = globals().get('_uat_job_is_stale')
        if not (callable(stale_check) and stale_check(active)):
            raise RuntimeError('还有一项后台生成正在运行；不能覆盖当前任务指针。')
        clear_job = globals().get('_uat_clear_active_job')
        if callable(clear_job):
            clear_job(PROJECT_ROOT)
        active = None

    run_id = ''
    fixed_id = ''
    expected_sha = ''
    resolved_backend = str(selected_backend)
    resolved_model = str(selected_generation_model)
    resolved_prompt = str(generator_prompt_version)
    resolved_bank_v1 = bool(bank_v1_enabled)
    resolved_react = bool(bank_v1_enabled and bank_v1_react_enabled)

    def _remember_task(stage, payload=None):
        saver = globals().get('_uat_save_task_context')
        if not callable(saver) or not run_id:
            return
        try:
            saver(run_id, stage=stage, payload=payload,
                  preflight_payload=payload, input_path=str(saved),
                  input_sha256=str(st.session_state.get(
                      '_uat_clarifications_doc_sha') or ''),
                  input_name=saved.name)
        except (OSError, TypeError, ValueError):
            pass

    # Resume MUST inherit the original task configuration; the current page
    # selectors may be defaulted and must never overwrite the original Run.
    if resume:
        fixed_id = str(st.session_state.get('last_failed_run_id') or '').strip()
        if not fixed_id:
            raise ValueError('没有可以继续的失败 Run ID。')
        resolver = globals().get('_uat_resolve_run_folder')
        fixed_folder = None
        if callable(resolver):
            try:
                fixed_folder = resolver(RUNS_DIR, fixed_id)
            except (OSError, ValueError, TypeError):
                fixed_folder = None
        if fixed_folder is None:
            fixed_folder = RUNS_DIR / fixed_id
        if (not fixed_folder.is_dir()
                or fixed_folder.parent.resolve() != Path(RUNS_DIR).resolve()):
            raise ValueError('续跑 Run 不存在或身份校验未通过：' + fixed_id)
        config_file = fixed_folder / 'experiment_config.json'
        if not config_file.is_file() or config_file.is_symlink():
            raise ValueError('续跑 Run 缺少 experiment_config.json，无法继承原任务配置。')
        try:
            old = json.loads(config_file.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, UnicodeError) as exc:
            raise ValueError('续跑 Run 的 experiment_config.json 无法读取。') from exc
        if not isinstance(old, dict):
            raise RuntimeError('续跑 Run 的 experiment_config.json 格式无效。')
        if str(old.get('run_id') or '') != fixed_id:
            raise RuntimeError('续跑 Run ID 与 experiment_config 的固定 Run ID 不一致，已拒绝恢复。')
        if ((fixed_folder / 'UAT_Initial.xlsx').is_file()
                or (fixed_folder / 'UAT_Final.xlsx').is_file()):
            raise RuntimeError('该 Run 已生成 Initial/Final Excel 基线；不能覆盖或重复启动。')
        status_path = fixed_folder / 'final_pipeline_status.json'
        if status_path.is_file():
            try:
                status_data = json.loads(status_path.read_text(encoding='utf-8-sig'))
            except (OSError, ValueError, UnicodeError) as exc:
                raise RuntimeError('续跑 Run 的 final_pipeline_status.json 无法读取。') from exc
            if not isinstance(status_data, dict):
                raise RuntimeError('续跑 Run 的 final_pipeline_status.json 格式无效。')
            status_text = str(status_data.get('pipeline_status') or '').upper()
            if status_text not in ('TECHNICAL_FAILURE', 'EXECUTION_FAILED'):
                raise RuntimeError(f'该 Run 的最终状态为 {status_text or "UNKNOWN"}，不是可恢复的技术失败。')
        resolved_backend = str(old.get('llm_backend') or 'codebuddy_cli')
        resolved_model = (str(old.get('model') or '').strip().lower()
                          or str(selected_generation_model))
        resolved_prompt = (str(old.get('generator_prompt_version') or 'H0').strip().upper()
                           or 'H0')
        resolved_bank_v1 = bool(old.get('bank_v1_enabled', False))
        resolved_react = bool(old.get('bank_v1_react_enabled', False)) and resolved_bank_v1
        expected_sha = str(old.get('input_sha256') or '').strip().lower()
        saved = Path(st.session_state.get('last_failed_input_path') or '')
        if not saved.is_file():
            snapshot = str(old.get('input_document_snapshot') or '').strip()
            if snapshot and Path(snapshot).is_file():
                saved = Path(snapshot)
            else:
                candidate = UPLOAD_DIR / Path(str(old.get('input_file_name') or '')).name
                if candidate.is_file():
                    saved = candidate
        if not saved.is_file():
            raise ValueError(
                '续跑需求原文件已不存在；请在 01 区重新上传与原 Run 相同的需求文件。')
        if expected_sha:
            actual_sha = hashlib.sha256(saved.read_bytes()).hexdigest()
            if actual_sha != expected_sha:
                raise RuntimeError('续跑输入文件与原 Run 的 input_sha256 不一致；拒绝复用 Batch checkpoint。')
        # The resumed task keeps the ORIGINAL document identity, never the
        # last file selected earlier in this browser session.
        st.session_state['_uat_clarifications_doc_sha'] = expected_sha
        st.session_state['_uat_clarifications_doc_name'] = saved.name
        st.session_state['_uat_task_input_path'] = str(saved)
        run_id = _uat_task_run_id(resume_run_id=fixed_id)
    else:
        fixed_id = ''
        if uploaded_file is None:
            raise ValueError('请先选择业务需求文件。')
        saved = UPLOAD_DIR / Path(uploaded_file.name).name
        # Same original input-saving behavior. Never change old Run outputs.
        saved.write_bytes(uploaded_file.getbuffer())
        # 澄清文件必须绑定本份需求的指纹，避免不同文档/不同银行互相污染。
        try:
            st.session_state['_uat_clarifications_doc_sha'] = hashlib.sha256(
                saved.read_bytes()).hexdigest()
            st.session_state['_uat_clarifications_doc_name'] = saved.name
            # One production Run ID per task, created before Preflight. It is
            # forwarded as UAT_APP_RUN_ID, so Preflight, Clarification, the
            # ai_main.py Run folder and Resume all use the SAME ID.
            # A previous pipeline Run for this task is never silently reused;
            # it must be continued through the explicit Resume entry.
            _uat_task_sha = st.session_state.get(
                '_uat_clarifications_doc_sha', '')
            _uat_prev_ctx = _uat_load_run_context()
            _uat_prev_id = str(_uat_prev_ctx.get('run_id') or '').strip()
            _uat_prev_folder = None
            if _uat_prev_id:
                _resolver = globals().get('_uat_resolve_run_folder')
                if callable(_resolver):
                    try:
                        _uat_prev_folder = _resolver(RUNS_DIR, _uat_prev_id)
                    except (OSError, ValueError, TypeError):
                        _uat_prev_folder = None
            _uat_same_task = bool(
                str(_uat_prev_ctx.get('input_sha256') or '') == str(_uat_task_sha)
                and _uat_prev_id and _uat_prev_folder is None)
            run_id = _uat_task_run_id(force_new=not _uat_same_task)
            _uat_save_run_context(
                run_id, input_sha256=_uat_task_sha,
                input_name=saved.name, input_path=str(saved))
        except OSError:
            st.session_state['_uat_clarifications_doc_sha'] = ''
            st.session_state['_uat_clarifications_doc_name'] = ''
            run_id = run_id or _uat_task_run_id()
        st.session_state['_uat_task_input_path'] = str(saved)

        # 先问后生成：后台检测需求缺口，避免点击后整页卡住变灰。
        if not st.session_state.get('_uat_preflight_confirmed'):
            _preflight_key = _uat_preflight_start(
                saved, backend=resolved_backend, model=resolved_model)
            _preflight_job = _uat_preflight_poll(_preflight_key)
            if _preflight_job['status'] != 'done':
                st.session_state['_uat_preflight_wait'] = _preflight_key
                st.session_state['_uat_preflight_started_at'] = (
                    datetime.now().astimezone().isoformat())
                raise _UatPreflightPending()
            st.session_state.pop('_uat_preflight_wait', None)
            _preflight = _preflight_job.get('payload')
            if _preflight and _preflight.get('blocking', True):
                st.session_state['uat_preflight_questions'] = _preflight
                # Persist the real questions + requirement context under the
                # SAME Run ID so a refresh can restore this unfinished task.
                _remember_task('WAITING_FOR_HUMAN', _preflight)
                raise _UatNeedsClarification(_preflight)
            if _preflight and not _preflight.get('blocking', True):
                # 全部问题已被本 Run 已回答/AC/可选建议解决：不再向用户索要，
                # 复用同一份文档此前批准的回答继续生成，并归档分类记录。
                _reused = PROJECT_ROOT / 'data' / 'output' / '_uat_clarifications_pending.json'
                if _reused.is_file() and _uat_matching_approved_clarifications(saved):
                    st.session_state['_uat_clarifications_path'] = str(_reused)
                _uat_write_preflight_record(
                    'auto_answered', _preflight.get('questions') or [], {})
                _remember_task('WAITING_FOR_HUMAN', _preflight)
            else:
                # 没有缺口：记一条“无需补充”，用于 02 页面说明。
                _uat_write_preflight_record('not_needed', [], {})
                _remember_task('PREFLIGHT_CONFIRMED')

    # Same route sanity checks as the original pipeline starter, using the
    # ORIGINAL Run configuration on Resume.
    if resolved_model == 'glm-5.3' and resolved_prompt == 'H2':
        _verify_glm_h2_connection()
    elif resolved_model == 'glm-5.3' and resolved_prompt == 'H3':
        _verify_glm_h3_connection()
    elif resolved_model == 'deepseek-v4.1-flash' and resolved_prompt == 'H2':
        _verify_deepseek_h2_connection()

    # Single production environment contract, shared with the FastAPI layer.
    # The Run ID, backend, model, Prompt, BANK_V1/ReAct and Issue flags must be
    # produced by exactly one function so both web UIs launch the same command.
    from uat_services.pipeline_launch import (
        build_command as _shared_build_pipeline_command,
        build_env as _shared_build_pipeline_env,
    )
    env = _shared_build_pipeline_env(
        run_id=str(run_id or ''),
        backend=resolved_backend,
        model=resolved_model,
        prompt_version=resolved_prompt,
        bank_v1=resolved_bank_v1,
        react=resolved_react,
        issue_agent=bool(issue_agent_enabled),
        ui_language=("en" if st.session_state.get('ui_language') == 'English'
                     else "zh"),
    )
    # 用户补充的业务澄清（若有）与本次问答记录随生成一起交给流水线。
    _clarifications_path = str(st.session_state.get('_uat_clarifications_path') or '')
    if resume and _clarifications_path:
        # A resumed Run must carry the SAME approved clarifications; never
        # borrow another Run's payload and never accept a changed document.
        try:
            _clar_payload = json.loads(
                Path(_clarifications_path).read_text(encoding='utf-8'))
        except (OSError, ValueError, TypeError, UnicodeError):
            _clar_payload = {}
        if (not isinstance(_clar_payload, dict)
                or str(_clar_payload.get('run_id') or '') not in ('', fixed_id)
                or (expected_sha and str(
                    _clar_payload.get('input_sha256') or '').strip().lower()
                    != expected_sha)):
            _clarifications_path = ''
    if resume and not _clarifications_path:
        run_local_clar = fixed_folder / 'bank_v1' / 'clarifications_applied.json'
        if run_local_clar.is_file() and not run_local_clar.is_symlink():
            try:
                _local_payload = json.loads(
                    run_local_clar.read_text(encoding='utf-8'))
            except (OSError, ValueError, TypeError, UnicodeError):
                _local_payload = {}
            if (isinstance(_local_payload, dict)
                    and str(_local_payload.get('run_id') or '') in ('', fixed_id)
                    and (not expected_sha or str(
                        _local_payload.get('input_sha256') or '').strip().lower()
                        == expected_sha)):
                _clarifications_path = str(run_local_clar)
    if _clarifications_path and Path(_clarifications_path).is_file():
        env['UAT_CLARIFICATIONS_PATH'] = _clarifications_path
        if resume:
            st.session_state['_uat_clarifications_path'] = _clarifications_path
    _preflight_record_path = str(st.session_state.get('_uat_preflight_record_path') or '')
    if _preflight_record_path and Path(_preflight_record_path).is_file():
        env['UAT_PREFLIGHT_RECORD_PATH'] = _preflight_record_path
    command = _shared_build_pipeline_command(saved, resolved_prompt, fixed_id)

    _uat_launch_job(PROJECT_ROOT, command, env, input_name=saved.name)
    st.session_state['last_run_summary'] = None
    st.session_state['last_run_logs'] = []
    st.session_state['last_run_status'] = 'running'
    st.session_state['_uat_workspace_suspended'] = True
    st.session_state['_uat_live_generation_started_at'] = datetime.now().astimezone().isoformat()
    st.session_state.pop('_uat_live_estimate_key', None)
    st.session_state.pop('_uat_live_estimate_range', None)
    st.session_state['_uat_live_generation_config'] = {
        'model': resolved_model,
        'prompt': resolved_prompt,
        'backend': resolved_backend,
        'file': saved.name,
        'run_id': str(run_id),
    }
    _remember_task('RUNNING')
    if not resume:
        st.session_state['last_failed_run_id'] = ''
        st.session_state['last_failed_input_path'] = ''
        st.session_state['last_failed_enhanced_path'] = ''
    return saved


# Launch is quick and returns: Section 02, history picker and floating robot
# render in this SAME full pass. A self-refreshing fragment polls the log.
# 先问后生成：定义完成后再渲染，问题会显示在启动按钮下方。
if st.session_state.get('_uat_preflight_wait'):
    _uat_preflight_poll_fragment()
_uat_render_preflight_panel()

if start_pipeline_clicked or resume_pipeline_clicked:
    try:
        _uat_launch_nonblocking_generation(resume=resume_pipeline_clicked)
    except _UatPreflightPending:
        # 后台检测进行中：页面保持可用，历史记录仍可查看。
        st.session_state['last_run_status'] = 'checking_requirement'
        # 立即重跑一次，让“检测中”提示与轮询分片在本轮就挂上。
        st.rerun()
    except _UatNeedsClarification as _uat_clarification:
        # 先问后生成：不启动流水线，问题在下方面板呈现。
        st.session_state['last_run_status'] = 'needs_clarification'
        st.session_state['uat_preflight_questions'] = _uat_clarification.payload
        # 重跑一次，让刚写入的问题在面板里立即显示。
        st.rerun()
    except (OSError, RuntimeError, ValueError, TypeError) as _uat_launch_error:
        st.session_state['last_run_status'] = 'failed'
        st.error('❌ 无法启动后台 UAT 生成：' + str(_uat_launch_error))
    # The old blocking runner is intentionally not invoked. It is left intact
    # to avoid changing downstream generation / Reviewer / Repair algorithms.
    start_pipeline_clicked = False
    resume_pipeline_clicked = False


if start_pipeline_clicked or resume_pipeline_clicked:

    resume_run_id = (
        str(
            st.session_state.last_failed_run_id
        ).strip()
        if resume_pipeline_clicked
        else ""
    )

    # A genuinely new Run replaces the active workbench, but leaves the
    # previous Run's chat history and workspace snapshot intact.
    _uat_clear_active_workspace(_UAT_PROJECT_ROOT)
    _uat_clear_active_job(_UAT_PROJECT_ROOT)
    st.session_state["_uat_workspace_suspended"] = True
    st.session_state["_uat_review_initialized"] = False
    st.session_state["_uat_workspace_restored"] = ""
    # 新任务开始时清空“上一轮摘要”，
    # 避免用户误以为旧结果属于当前文件。
    st.session_state.demo_mode = False
    st.session_state.last_run_summary = None
    st.session_state.last_run_logs = []
    st.session_state['_uat_original_log_is_complete'] = False
    st.session_state['_uat_original_log_source'] = ''
    st.session_state.last_run_status = "running"
    st.session_state.last_uat_rows = []
    st.session_state.last_uat_headers = []
    st.session_state.review_uat_rows = []
    st.session_state.review_editor_version += 1
    st.session_state.last_saved_review_version = ""
    st.session_state.last_saved_review_hash = ""
    st.session_state.last_saved_review_run_id = ""
    st.session_state.review_baseline_rows = []
    st.session_state.review_baseline_run_id = ""
    st.session_state.confirmed_excel_path = ""
    st.session_state.review_requirement_ids = []
    st.session_state.last_regenerated_case_id = ""
    st.session_state.last_review_status_reset_case_id = ""

    # =====================================================
    # 保存上传文件
    # =====================================================


    if resume_pipeline_clicked:
        saved_path = Path(
            st.session_state.last_failed_input_path
        )
        safe_name = saved_path.name

        st.info(
            ui_t("继续已有 Run："
            f"{resume_run_id}；成功 Batch 将读取 checkpoint 并跳过。")
        )
    else:
        safe_name = (
            Path(
                uploaded_file.name
            ).name
        )

        saved_path = (
            UPLOAD_DIR
            / safe_name
        )

        saved_path.write_bytes(
            uploaded_file.getbuffer()
        )

        # 新任务不继承旧失败 Run。
        st.session_state.last_failed_run_id = ""
        st.session_state.last_failed_input_path = ""
        st.session_state.last_failed_enhanced_path = ""

    st.info(
        f"{ui_t('文件已保存到：')}{saved_path}"
    )



    # =====================================================
    # 页面实时状态组件
    # =====================================================

    st.subheader(
        ui_t("处理进度")
    )

    # Display-only runtime context: configured request model and selected prompt.
    # Neither value alters model selection, CLI calls, or prompt execution.
    _progress_model = selected_generation_model
    _progress_model_label = (_progress_model or (
        "CodeBuddy 默认模型（未核验）"
        if st.session_state.get("ui_language") == "中文"
        else "CodeBuddy default (unverified)"
    ))
    _model_col, _prompt_col = st.columns(2)
    _model_col.metric(
        "当前配置模型" if st.session_state.get("ui_language") == "中文"
        else "Configured AI Model",
        _progress_model_label,
    )
    _prompt_col.metric(
        "生成提示词版本" if st.session_state.get("ui_language") == "中文"
        else "Generator Prompt Version",
        generator_prompt_version,
    )

    progress_bar = st.progress(
        0
    )

    status_placeholder = st.empty()

    detail_placeholder = st.empty()

    # ONE full live log viewer: no redundant compact view. Bounded height scrolls.
    _uat_live_log_rendered_this_pass = True
    with st.expander(
        "📜 完整生成日志（模型、Prompt、各阶段及修复原因）"
        if st.session_state.get("ui_language") == "中文"
        else "📜 Complete Generation Log (Model, Prompt, Stages, Review & Repair)",
        expanded=False,
    ):
        full_log_placeholder = st.empty()

    # -----------------------------------------------------
    # 实时耗时 / 预计耗时
    # -----------------------------------------------------

    timing_col1, timing_col2 = (
        st.columns(2)
    )

    elapsed_placeholder = (
        timing_col1.empty()
    )

    estimated_placeholder = (
        timing_col2.empty()
    )

    estimate_note_placeholder = (
        st.empty()
    )


    # =====================================================
    # UTF-8 环境
    # =====================================================

    env = os.environ.copy()
    # Excel export must follow the UI language (review status labels).
    env["UAT_UI_LANG"] = (
        "en" if st.session_state.get('ui_language') == 'English'
        else "zh")

    # Task-scoped Run identity created before Preflight; never process-global.
    env["UAT_APP_RUN_ID"] = _uat_task_run_id(
        resume_run_id=(fixed_id if resume else ""))

    # Bind this run to the model selected on the Streamlit page.
    env["UAT_CODEBUDDY_MODEL"] = selected_generation_model
    env["UAT_LLM_BACKEND"] = selected_backend
    env["UAT_MODEL_FAMILY"] = selected_generation_model
    env["UAT_BANK_V1_ENABLED"] = "1" if bank_v1_enabled else "0"
    env["UAT_BANK_V1_REACT_ENABLED"] = "1" if (bank_v1_enabled and bank_v1_react_enabled) else "0"
    env["UAT_ISSUE_REACT_ENABLED"] = "1" if issue_agent_enabled else "0"
    env["UAT_ISSUE_REPAIR_EXECUTION_ENABLED"] = "1" if issue_agent_enabled else "0"
    env["UAT_ISSUE_MODEL_BUDGET"] = "8" if issue_agent_enabled else "0"

    env["PYTHONUTF8"] = "1"

    env["PYTHONIOENCODING"] = (
        "utf-8"
    )

    env["PYTHONUNBUFFERED"] = "1"


    # =====================================================
    # 当前运行状态
    # =====================================================

    log_lines = []

    total_requirements = 0

    processing_requirements = 0

    generated_test_cases = 0

    current_progress = 0

    semantic_review_count = 0

    reviewer_effective_workload_total = 0

    selective_repair_round = 0

    selective_repair_started = False

    rewrite_targets = []

    delete_targets = []

    manual_review_targets = []

    # Runtime estimation only: Adaptive Generation workload signals.
    generation_complexity_units = 0
    generation_complexity_level = ""
    planned_generation_batches = 0
    generation_batch_attempts = 0
    generation_split_count = 0
    generator_timeout_retry_count = 0

    # -----------------------------------------------------
    # Stage Timing
    #
    # 不再只记录总耗时。新运行会分别记录：
    # Requirement Extraction / Generator / Reviewer /
    # Selective Repair，供后续按实际工作量估算。
    # -----------------------------------------------------
    stage_timing = {
        "requirement_extraction": {
            "started_at": None,
            "elapsed_seconds": 0.0,
        },
        "generator": {
            "started_at": None,
            "elapsed_seconds": 0.0,
        },
        "reviewer": {
            "started_at": None,
            "elapsed_seconds": 0.0,
        },
        "selective_repair": {
            "started_at": None,
            "elapsed_seconds": 0.0,
        },
    }

    def _start_stage_timing(stage_name):
        stage = stage_timing.get(stage_name)
        if stage is None:
            return

        if stage["started_at"] is None:
            stage["started_at"] = time.monotonic()

    def _stop_stage_timing(stage_name):
        stage = stage_timing.get(stage_name)
        if stage is None:
            return

        started_at = stage.get("started_at")
        if started_at is None:
            return

        stage["elapsed_seconds"] += max(
            0.0,
            time.monotonic() - started_at
        )
        stage["started_at"] = None

    def _stage_timing_snapshot(total_elapsed_seconds=None):
        now = time.monotonic()
        snapshot = {}

        for stage_name, stage in stage_timing.items():
            elapsed = float(
                stage.get("elapsed_seconds", 0.0)
                or 0.0
            )

            if stage.get("started_at") is not None:
                elapsed += max(
                    0.0,
                    now - stage["started_at"]
                )

            snapshot[stage_name] = round(elapsed, 2)

        if total_elapsed_seconds is not None:
            measured_stage_seconds = sum(snapshot.values())
            snapshot["other"] = round(
                max(
                    0.0,
                    float(total_elapsed_seconds)
                    - measured_stage_seconds
                ),
                2
            )

        return snapshot

    def _current_rewrite_target_count():
        if isinstance(rewrite_targets, list):
            return len(rewrite_targets)

        parsed = _parse_list_value(
            str(rewrite_targets or "")
        )
        return len(parsed)

    def _refresh_runtime_estimate():
        global estimated_total_seconds, estimated_total_lower_seconds
        global estimated_total_upper_seconds, estimate_basis_text, estimate_mode_text

        active_requirement_count = (
            processing_requirements
            or total_requirements
        )

        if not active_requirement_count:
            return

        (
            estimated_total_seconds,
            estimate_basis_text,
            estimate_mode_text
        ) = _estimate_total_runtime(
            requirement_count=active_requirement_count,
            test_case_count=(
                generated_test_cases
                if generated_test_cases > 0
                else None
            ),
            review_attempts=(
                semantic_review_count
                if semantic_review_count > 0
                else None
            ),
            rewrite_count=(
                _current_rewrite_target_count()
                if selective_repair_started
                else None
            ),
            repair_batch_count=(
                (
                    _current_rewrite_target_count()
                    + SELECTIVE_REPAIR_BATCH_SIZE
                    - 1
                )
                // SELECTIVE_REPAIR_BATCH_SIZE
                if (
                    selective_repair_started
                    and _current_rewrite_target_count() > 0
                )
                else None
            ),
            complexity_units=(
                generation_complexity_units
                or None
            ),
            complexity_level=(
                generation_complexity_level
                or None
            ),
            initial_batch_count=(
                planned_generation_batches
                or None
            ),
            generation_batch_attempts=(
                generation_batch_attempts
                or None
            ),
            generation_split_count=(
                generation_split_count
            ),
            generator_timeout_retry_count=(
                generator_timeout_retry_count
            ),
        )

        (
            estimated_total_lower_seconds,
            estimated_total_upper_seconds
        ) = _build_runtime_range(
            estimate_seconds=(
                estimated_total_seconds
            ),
            estimate_mode=(
                estimate_mode_text
            )
        )

        elapsed_now = max(
            0.0,
            time.monotonic()
            - run_started_monotonic
        )

        if estimated_total_lower_seconds is not None:
            estimated_total_lower_seconds = max(
                estimated_total_lower_seconds,
                _round_duration_up(
                    elapsed_now
                )
            )

        if estimated_total_upper_seconds is not None:
            estimated_total_upper_seconds = max(
                estimated_total_upper_seconds,
                _round_duration_up(
                    elapsed_now + 120
                )
            )

        # 如果运行时间已经把 lower bound 推高到原预测中心值之上，
        # 同步调整页面展示的中心值，避免出现：
        # Range = 01:07:30 - 01:22:30，但 Center = 46:58。
        if (
            estimated_total_seconds is not None
            and estimated_total_lower_seconds is not None
            and estimated_total_upper_seconds is not None
            and not (
                estimated_total_lower_seconds
                <= estimated_total_seconds
                <= estimated_total_upper_seconds
            )
        ):
            estimated_total_seconds = (
                estimated_total_lower_seconds
                + estimated_total_upper_seconds
            ) / 2.0

            if (
                "运行中范围校正"
                not in str(
                    estimate_basis_text
                    or ""
                )
            ):
                estimate_basis_text = (
                    str(
                        estimate_basis_text
                        or ""
                    ).strip()
                    + "；运行中范围校正：实际已耗时超过原预测中心值，"
                    "页面中心值改用当前预测范围中点"
                ).strip("；")

        refresh_timing_display()

    # 本次网页运行的真实 Wall-clock 时间。
    run_started_monotonic = (
        time.monotonic()
    )

    estimated_total_seconds = None
    estimated_total_lower_seconds = None
    estimated_total_upper_seconds = None
    estimate_basis_text = ""
    estimate_mode_text = ""

    def refresh_timing_display():
        """
        每 0.5 秒刷新：
        - 已进行时间
        - 动态预计总耗时范围

        预计时间来自历史成功运行。
        """

        elapsed_seconds = (
            time.monotonic()
            - run_started_monotonic
        )

        elapsed_placeholder.metric(
            ui_t("已进行时间"),
            _format_duration(
                elapsed_seconds
            )
        )

        if (
            estimated_total_seconds
            is None
        ):

            estimated_placeholder.metric(
                ui_t("动态预计总耗时"),
                ui_t("等待 Requirement 数量...")
            )

        else:

            estimated_placeholder.metric(
                ui_t("动态预计总耗时"),
                _format_duration_range(
                    estimated_total_lower_seconds,
                    estimated_total_upper_seconds
                )
            )

        if estimate_basis_text:

            estimate_note_placeholder.caption(
                ("⏱️ "
                 + _ui_timing_basis(estimate_basis_text, estimate_mode_text)
                 + " The displayed time range updates with requirement complexity, adaptive batching, "
                   "actual test-case count, review attempts and repairs. Model response times may vary."
                 if st.session_state.get("ui_language") == "English" else
                 "⏱️ " + estimate_basis_text
                 + "。当前显示为时间范围；"
                   "范围会随 Requirement Complexity、Adaptive Batch / Split、"
                   "实际 Test Case 数、Reviewer 次数和 Rewrite 数动态更新。"
                   "AI 模型响应时间仍可能因输出规模和服务状态波动。")
            )

    refresh_timing_display()


    def clear_live_timing_display():
        """
        Pipeline 结束后清除顶部实时计时区域。

        运行过程中显示：
        - 已进行时间
        - 动态预计总耗时范围

        执行结束后只保留下方“最近一次任务完成摘要”里的
        本次实际耗时 / 最终预计总耗时范围，避免页面重复。
        """

        elapsed_placeholder.empty()
        estimated_placeholder.empty()
        estimate_note_placeholder.empty()


    def update_progress(
        percent,
        status,
        detail=""
    ):


        # 进度只允许前进，不允许因为日志顺序而倒退
        percent = max(
            current_progress,
            max(
                0,
                min(
                    100,
                    int(percent)
                )
            )
        )

        return percent, status, detail


    def render_progress(
        percent,
        status,
        detail=""
    ):


        progress_bar.progress(
            percent
        )

        status_placeholder.info(
            _ui_progress_text(status)
        )

        if detail:

            detail_placeholder.write(
                _ui_progress_text(detail)
            )


    # =====================================================
    # 启动 Pipeline
    # =====================================================

    current_progress = 2

    render_progress(
        current_progress,
        "正在启动 UAT Pipeline..."
    )

    try:

        if selected_generation_model == "glm-5.3" and generator_prompt_version == "H2":
            _verify_glm_h2_connection()
        elif selected_generation_model == "glm-5.3" and generator_prompt_version == "H3":
            _verify_glm_h3_connection()
        elif selected_generation_model == "deepseek-v4.1-flash" and generator_prompt_version == "H2":
            _verify_deepseek_h2_connection()

        if resume_run_id:
            resume_manifest_file = RUNS_DIR / resume_run_id / "experiment_config.json"
            if resume_manifest_file.is_file():
                resume_config = json.loads(resume_manifest_file.read_text(encoding="utf-8-sig"))
                previous_backend = str(resume_config.get("llm_backend") or "codebuddy_cli")
                if previous_backend != selected_backend:
                    raise RuntimeError(
                        f"不能使用 {selected_backend} 继续 {previous_backend} 的 Run；"
                        "请切回原调用方式，避免不同 Backend 混用 Batch Checkpoint。"
                    )
                if (str(resume_config.get("model") or "").lower() != selected_generation_model or
                    str(resume_config.get("generator_prompt_version") or "").upper() != generator_prompt_version):
                    raise RuntimeError("不能以不同模型 / Generator Prompt 版本继续同一 Run；避免复用不兼容的 Batch Checkpoint。")
                if bool(resume_config.get("bank_v1_enabled", False)) != bool(bank_v1_enabled):
                    raise RuntimeError("不能跨 BANK_V1 开/关模式恢复同一个 Run；请保持原设置以避免混用 Batch Checkpoint。")
                if bool(resume_config.get("bank_v1_react_enabled", False)) != bool(bank_v1_react_enabled):
                    raise RuntimeError("不能跨 ReAct 开/关模式恢复同一个 Run；请保持原设置以避免实验混用。")

        pipeline_command = [
            sys.executable,
            "-u",
            str(AI_MAIN_FILE),
            str(saved_path),
            "--generator-version",
            generator_prompt_version,
        ]

        if resume_run_id:
            pipeline_command.extend([
                "--resume-run",
                resume_run_id,
            ])

        detected_run_id = resume_run_id

        # Detached job survives browser close, lock screen and WebSocket loss.
        # Model/env/prompt arguments stay identical to the original command.
        process = _uat_launch_job(
            PROJECT_ROOT, pipeline_command, env, input_name=safe_name
        )


        # =================================================
        # 实时读取 ai_main.py 输出
        # =================================================

        # Detached supervisor intentionally uses stdout=DEVNULL. In that mode,
        # _iter_process_output() reads the real pipeline.log by _uat_job_log_path.
        # Do not skip the entire progress/log processing block.
        if process.stdout is not None or getattr(process, "_uat_job_log_path", None) is not None:

            for line in _iter_process_output(
                process,
                on_wait=refresh_timing_display,
                poll_interval=0.5
            ):

                line = (
                    line.rstrip()
                )

                if not line:
                    continue

                log_lines.append(
                    line
                )

                if "本次运行 ID：" in line:
                    try:
                        detected_run_id = (
                            line.split(
                                "本次运行 ID：",
                                1,
                            )[1].strip()
                        )
                    except Exception:
                        pass

                # Include every line; keep the authentic archived source untouched.
                full_log_placeholder.code(
                    _uat_format_stage_spaced_log(_ui_render_log(
                        _uat_current_selection_log_header(
                            selected_generation_model, generator_prompt_version, selected_backend
                        ) + "\n".join(log_lines)
                    )),
                    language='text', height=340,
                )


                # =========================================
                # 根据新版三 AI Agent 架构 + Selective Repair
                # 日志判断当前处理阶段
                #
                # 进度说明：
                # - Generator Agent：首次生成完整 UAT
                # - Python Quality：确定性检查
                # - Reviewer Agent：独立语义审查
                # - Selective Repair：
                #   rewrite / delete / manual_review
                #
                # 这里显示的是“工作流阶段进度”，
                # 不是模型内部 token 生成百分比。
                # =========================================

                if (
                    "LangGraph Batch AI UAT Generation Pipeline"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        5
                    )

                    render_progress(
                        current_progress,
                        "正在启动 LangGraph UAT Pipeline...",
                        (
                            "准备执行：Python Requirement 初步提取 → "
                            "Requirement Extraction Agent → "
                            "Python Requirement 校验 → "
                            "Generator Agent → Python Quality → "
                            "Reviewer Agent → Selective Repair。"
                        )
                    )


                elif (
                    "文档解析成功"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        10
                    )

                    render_progress(
                        current_progress,
                        "文档解析完成",
                        line
                    )


                elif (
                    "Python 初步提取 Requirement 数量"
                    in line
                    or
                    (
                        "提取 Requirement 数量"
                        in line
                        and
                        "AI 语义增强后"
                        not in line
                    )
                ):

                    match = re.search(
                        r"(\d+)",
                        line
                    )

                    if match:

                        total_requirements = (
                            int(
                                match.group(1)
                            )
                        )

                        _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        14
                    )

                    next_requirement_step = "下一步自动调用 AI Requirement Enhancement。"

                    render_progress(
                        current_progress,
                        "Python Requirement 初步提取完成",
                        (
                            f"Python 已初步识别 "
                            f"{total_requirements} "
                            f"条 Requirement；"
                            + next_requirement_step
                        )
                    )


                elif (
                    "===== External Enhanced Requirement Reference ====="
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        16
                    )

                    render_progress(
                        current_progress,
                        "正在读取上传的 Enhanced Requirement...",
                        "仅把语义增强字段作为生成参考；Base Requirement 保持业务事实权威。"
                    )


                elif (
                    "External Enhanced Requirement 参考完成"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        19
                    )

                    render_progress(
                        current_progress,
                        "Enhanced Requirement 参考完成",
                        line
                    )


                elif (
                    "===== Base Requirement Direct Generation ====="
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        19
                    )

                    render_progress(
                        current_progress,
                        "使用 Base Requirement 直接生成",
                        "本次未执行 AI Requirement Enhancement。"
                    )


                elif (
                    "===== AI Requirement Extraction ====="
                    in line
                ):

                    _start_stage_timing(
                        "requirement_extraction"
                    )

                    current_progress = max(
                        current_progress,
                        16
                    )

                    render_progress(
                        current_progress,
                        "Requirement Extraction Agent 正在进行语义增强...",
                        (
                            "正在识别 User Roles、Preconditions、"
                            "Business Process、Business Rules、Inputs/Outputs、"
                            "Normal/Exception Scenarios 与 Acceptance Criteria。"
                        )
                    )


                elif (
                    "[CodeBuddy Usage] Source: Requirement Extraction Agent"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        17
                    )

                    render_progress(
                        current_progress,
                        "Requirement Extraction Agent 已调用 CodeBuddy LLM",
                        "正在等待结构化 Requirement 语义结果。"
                    )


                elif (
                    "AI 语义增强后 Requirement 数量"
                    in line
                ):

                    match = re.search(
                        r"(\d+)",
                        line
                    )

                    if match:

                        total_requirements = (
                            int(
                                match.group(1)
                            )
                        )

                    current_progress = max(
                        current_progress,
                        18
                    )

                    render_progress(
                        current_progress,
                        "AI Requirement 语义增强完成",
                        (
                            f"AI 增强后仍保持 "
                            f"{total_requirements} "
                            f"条 Requirement。"
                        )
                    )


                elif (
                    "AI Requirement Extraction 完成"
                    in line
                ):

                    _stop_stage_timing(
                        "requirement_extraction"
                    )
                    _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        19
                    )

                    render_progress(
                        current_progress,
                        "Requirement Extraction Agent 完成",
                        "Requirement 数量和 ID 已通过一致性保护检查。"
                    )


                elif (
                    "有效 Requirement 数量"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        20
                    )

                    render_progress(
                        current_progress,
                        "Python Requirement 校验完成",
                        line
                    )


                elif (
                    "本次处理 Requirement 数量"
                    in line
                ):

                    match = re.search(
                        r"(\d+)",
                        line
                    )

                    if match:

                        processing_requirements = (
                            int(
                                match.group(1)
                            )
                        )

                        _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        23
                    )

                    render_progress(
                        current_progress,
                        "已确定本次处理范围",
                        (
                            f"本次将一次处理 "
                            f"{processing_requirements} "
                            f"条 Requirement。"
                        )
                    )


                elif (
                    "[Adaptive Timeout] Generator:"
                    in line
                ):

                    complexity_match = re.search(
                        r"Total Complexity Units:\s*(\d+)",
                        line
                    )

                    if complexity_match:
                        generation_complexity_units = int(
                            complexity_match.group(1)
                        )

                    level_match = re.search(
                        r"Complexity Level:\s*([A-Z_]+)",
                        line
                    )

                    if level_match:
                        generation_complexity_level = (
                            level_match.group(1)
                        )

                    batch_match = re.search(
                        r"Estimated Initial Batches:\s*(\d+)",
                        line
                    )

                    if batch_match:
                        planned_generation_batches = int(
                            batch_match.group(1)
                        )

                    _refresh_runtime_estimate()


                elif (
                    "LangGraph Workflow 构建成功"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        26
                    )

                    render_progress(
                        current_progress,
                        "LangGraph Workflow 已构建",
                        (
                            "Requirement Extraction Agent 已在 LangGraph 前完成语义增强；"
                            "Generator Agent 与 Reviewer Agent 已接入 LangGraph 工作流。"
                        )
                    )


                elif (
                    "LangGraph Batch UAT Processing"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        28
                    )

                    render_progress(
                        current_progress,
                        "准备开始完整 UAT 生成..."
                    )


                # =========================================
                # Agent 1：Generator Agent
                # =========================================

                elif (
                    "[Adaptive Generation Planner]"
                    in line
                ):

                    complexity_match = re.search(
                        r"Complexity Units:\s*(\d+)",
                        line
                    )

                    if complexity_match:
                        generation_complexity_units = int(
                            complexity_match.group(1)
                        )

                    level_match = re.search(
                        r"Complexity Level:\s*([A-Z_]+)",
                        line
                    )

                    if level_match:
                        generation_complexity_level = (
                            level_match.group(1)
                        )

                    batch_match = re.search(
                        r"Initial Batch Count:\s*(\d+)",
                        line
                    )

                    if batch_match:
                        planned_generation_batches = int(
                            batch_match.group(1)
                        )

                    _refresh_runtime_estimate()


                elif (
                    "[LangGraph] Batch Generate"
                    in line
                ):

                    _start_stage_timing(
                        "generator"
                    )

                    current_progress = max(
                        current_progress,
                        32
                    )

                    render_progress(
                        current_progress,
                        "Generator Agent 正在生成完整 UAT Test Case 集合...",
                        (
                            f"输入："
                            f"{processing_requirements or total_requirements} "
                            f"条 Requirement。"
                            "当前正在等待 AI Generator 返回完整测试集。"
                        )
                    )


                elif (
                    "[Adaptive Timeout Recovery]"
                    in line
                    or
                    "TIMEOUT -> AUTO RETRY"
                    in line
                ):

                    if (
                        stage_timing[
                            "generator"
                        ]["started_at"]
                        is not None
                    ):
                        generator_timeout_retry_count += 1
                        _refresh_runtime_estimate()

                    render_progress(
                        current_progress,
                        "AI 调用首次超时，正在执行自动恢复重试...",
                        line
                    )


                elif (
                    "LONG TIMEOUT -> DIRECT SPLIT"
                    in line
                    or
                    "Reviewer LONG TIMEOUT -> SKIP SAME-SIZE RETRY"
                    in line
                ):

                    render_progress(
                        current_progress,
                        "AI 长调用已达到拆分阈值，不再继续扩大 Timeout，正在处理更小批次...",
                        line
                    )


                elif (
                    "[LangGraph] Batch Generate Failed:"
                    in line
                    or
                    "[LangGraph] Route: GENERATION FAILED -> END"
                    in line
                ):

                    _stop_stage_timing(
                        "generator"
                    )
                    _refresh_runtime_estimate()

                    status_placeholder.error(
                        ui_t("Generator Agent 未完成")
                    )

                    detail_placeholder.error(
                        ui_t("Generator 已达到本次允许的 Timeout Recovery 上限，"
                        "Pipeline 已停止；Requirement Extraction 已完成，"
                        "但尚未生成完整 Initial UAT，因此不会进入后续 "
                        "Python Quality / Reviewer / Repair。")
                    )


                elif (
                    line.startswith(
                        "[Adaptive Generation]"
                    )
                ):

                    if (
                        " SUCCESS " in f" {line} "
                        or " FAILED " in f" {line} "
                    ):
                        generation_batch_attempts += 1

                    if "FAILED -> RECURSIVE SPLIT" in line:
                        generation_split_count += 1

                    _refresh_runtime_estimate()


                elif (
                    "[Adaptive Generation Summary]"
                    in line
                ):

                    attempts_match = re.search(
                        r"Batch Attempts:\s*(\d+)",
                        line
                    )

                    if attempts_match:
                        generation_batch_attempts = max(
                            generation_batch_attempts,
                            int(
                                attempts_match.group(1)
                            )
                        )

                    _refresh_runtime_estimate()


                elif (
                    "[LangGraph] Generated Test Case Count:"
                    in line
                ):

                    _stop_stage_timing(
                        "generator"
                    )

                    match = re.search(
                        r"(\d+)",
                        line
                    )

                    if match:

                        generated_test_cases = (
                            int(
                                match.group(1)
                            )
                        )

                    _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        50
                    )

                    render_progress(
                        current_progress,
                        "Generator Agent 已完成首次生成",
                        (
                            f"已生成 "
                            f"{generated_test_cases} "
                            f"条 Test Case。"
                        )
                    )


                # =========================================
                # Python Quality
                # =========================================

                elif (
                    "[LangGraph] Python Quality Check"
                    in line
                ):

                    if selective_repair_started:

                        current_progress = max(
                            current_progress,
                            83
                        )

                        render_progress(
                            current_progress,
                            "正在对 Selective Repair 后的测试集重新执行 Python Quality...",
                            (
                                f"当前测试集约 "
                                f"{generated_test_cases} "
                                f"条；正在重新检查结构与确定性质量规则。"
                            )
                        )

                    else:

                        current_progress = max(
                            current_progress,
                            56
                        )

                        render_progress(
                            current_progress,
                            "正在执行 Python 确定性质量检查...",
                            (
                                f"正在检查 "
                                f"{generated_test_cases} "
                                f"条 Test Case 的结构和基础质量。"
                            )
                        )


                elif (
                    "[LangGraph] Python Quality PASS:"
                    in line
                ):

                    if selective_repair_started:

                        current_progress = max(
                            current_progress,
                            86
                        )

                        render_progress(
                            current_progress,
                            "Repair 后 Python Quality 检查完成",
                            line
                        )

                    else:

                        current_progress = max(
                            current_progress,
                            60
                        )

                        render_progress(
                            current_progress,
                            "首次 Python Quality 检查完成",
                            line
                        )


                # =========================================
                # Agent 2：Reviewer Agent
                # =========================================

                elif (
                    "[LangGraph] Batch AI Semantic Review"
                    in line
                ):

                    _start_stage_timing(
                        "reviewer"
                    )

                    semantic_review_count += 1
                    _refresh_runtime_estimate()

                    if semantic_review_count >= 2:

                        current_progress = max(
                            current_progress,
                            88
                        )

                        render_progress(
                            current_progress,
                            "Reviewer Agent 正在进行 Repair 后语义复审...",
                            (
                                "当前版本优先使用 Delta Review："
                                "完整复审本轮修改案例，并用未修改案例精简索引"
                                "检查 Coverage、Traceability 与重复关系。"
                            )
                        )

                    else:

                        current_progress = max(
                            current_progress,
                            65
                        )

                        render_progress(
                            current_progress,
                            "Reviewer Agent 正在独立审查 Generator 输出...",
                            (
                                "正在从完整测试集角度检查："
                                "Coverage、Traceability、重复案例、"
                                "需求偏离、Unsupported Assumption、"
                                "Cross Requirement 和业务幻觉。"
                            )
                        )


                elif (
                    "[LangGraph] Reviewer Mode: DELTA"
                    in line
                ):

                    workload_match = re.search(
                        r"Effective Workload:\s*(\d+)",
                        line
                    )

                    if workload_match:
                        reviewer_effective_workload_total += int(
                            workload_match.group(1)
                        )

                    current_progress = max(
                        current_progress,
                        87
                    )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 已切换为 Delta Review",
                        (
                            "只对本轮修改 Case 发送完整内容；"
                            "未修改 Case 仅发送精简索引用于 Coverage / "
                            "Traceability / Duplicate 对照。"
                        )
                    )


                elif (
                    "[LangGraph] Reviewer Mode: FULL"
                    in line
                ):

                    workload_match = re.search(
                        r"Cases:\s*(\d+)",
                        line
                    )

                    if workload_match:
                        reviewer_effective_workload_total += int(
                            workload_match.group(1)
                        )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 使用 Full Review",
                        "首次审查仍检查完整 Test Case 集。"
                    )


                elif (
                    "[LangGraph] Semantic Review Passed:"
                    in line
                ):

                    _stop_stage_timing(
                        "reviewer"
                    )
                    _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        (
                            89
                            if semantic_review_count >= 2
                            else 70
                        )
                    )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 本轮语义审查完成",
                        line
                    )


                elif (
                    "[LangGraph] Review Issue:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        (
                            89
                            if semantic_review_count >= 2
                            else 69
                        )
                    )

                    render_progress(
                        current_progress,
                        (
                            "Reviewer Agent 正在记录语义问题..."
                        ),
                        line
                    )


                # =========================================
                # Selective Repair 路由
                # =========================================

                elif (
                    "[LangGraph] Route: FAIL -> SELECTIVE REPAIR"
                    in line
                ):

                    _stop_stage_timing(
                        "reviewer"
                    )
                    _start_stage_timing(
                        "selective_repair"
                    )

                    selective_repair_started = True

                    current_progress = max(
                        current_progress,
                        72
                    )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 发现实质问题，进入 Selective Repair...",
                        (
                            "系统不会重新生成全部测试集。"
                            "Rewrite 每 5 条组成一个 Batch 调用一次大模型；"
                            "Delete 由 Python 直接执行；"
                            "Manual Review / Requirement Gap 只记录。"
                        )
                    )


                elif (
                    "[LangGraph] Selective Repair (Round"
                    in line
                ):

                    selective_repair_started = True

                    match = re.search(
                        r"Round\s+(\d+)",
                        line
                    )

                    if match:

                        selective_repair_round = (
                            int(
                                match.group(1)
                            )
                        )

                    current_progress = max(
                        current_progress,
                        74
                    )

                    render_progress(
                        current_progress,
                        (
                            f"正在执行 Selective Repair "
                            f"第 {selective_repair_round or 1} 轮..."
                        ),
                        (
                            "正在读取 Reviewer Agent "
                            "给出的 recommended_action。"
                        )
                    )


                elif (
                    "[LangGraph] Rewrite Targets:"
                    in line
                ):

                    target_match = re.search(
                        r"\[(.*)\]",
                        line.split(
                            "Rewrite Targets:",
                            1
                        )[-1]
                    )

                    rewrite_targets = (
                        target_match.group(0)
                        if target_match
                        else "[]"
                    )

                    _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        75
                    )

                    render_progress(
                        current_progress,
                        "已确定需要 Rewrite 的 Test Case",
                        (
                            f"Rewrite Targets: "
                            f"{rewrite_targets}"
                        )
                    )


                elif (
                    "[LangGraph] Delete Targets:"
                    in line
                ):

                    target_match = re.search(
                        r"\[(.*)\]",
                        line.split(
                            "Delete Targets:",
                            1
                        )[-1]
                    )

                    delete_targets = (
                        target_match.group(0)
                        if target_match
                        else "[]"
                    )

                    current_progress = max(
                        current_progress,
                        76
                    )

                    render_progress(
                        current_progress,
                        "已确定需要删除的重复 Test Case",
                        (
                            f"Delete Targets: "
                            f"{delete_targets}"
                        )
                    )


                elif (
                    "[LangGraph] Manual Review Targets:"
                    in line
                ):

                    target_match = re.search(
                        r"\[(.*)\]",
                        line.split(
                            "Manual Review Targets:",
                            1
                        )[-1]
                    )

                    manual_review_targets = (
                        target_match.group(0)
                        if target_match
                        else "[]"
                    )

                    current_progress = max(
                        current_progress,
                        77
                    )

                    render_progress(
                        current_progress,
                        "已识别需要人工确认的 Test Case",
                        (
                            f"Manual Review Targets: "
                            f"{manual_review_targets}"
                        )
                    )


                elif (
                    "[LangGraph] Selective Repair Batch Plan:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        78
                    )

                    render_progress(
                        current_progress,
                        "已生成 Batch Selective Repair 计划",
                        line
                    )


                elif (
                    "[LangGraph] Repair Batch "
                    in line
                    and "| Targets:" in line
                ):

                    current_progress = max(
                        current_progress,
                        79
                    )

                    render_progress(
                        current_progress,
                        "AI 正在执行一批 Selective Repair",
                        (
                            line
                            + "｜同一 Batch 只触发 1 次大模型调用。"
                        )
                    )


                elif (
                    "[LangGraph] Rewriting:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        78
                    )

                    test_case_id = (
                        line.split(
                            "Rewriting:",
                            1
                        )[-1]
                        .strip()
                    )

                    render_progress(
                        current_progress,
                        (
                            f"AI 正在定向 Rewrite："
                            f"{test_case_id}"
                        ),
                        (
                            "只修正这一条问题案例；"
                            "其他已通过 Test Case 保持不变。"
                        )
                    )


                elif (
                    "[LangGraph] Deleting:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        80
                    )

                    test_case_id = (
                        line.split(
                            "Deleting:",
                            1
                        )[-1]
                        .strip()
                    )

                    render_progress(
                        current_progress,
                        (
                            f"正在删除重复案例："
                            f"{test_case_id}"
                        ),
                        (
                            "Reviewer Agent 判定该案例没有新增有效测试价值。"
                        )
                    )


                elif (
                    "[LangGraph] Manual Review Requirement-Level Issue:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        80
                    )

                    render_progress(
                        current_progress,
                        "发现 Requirement-Level 人工确认事项",
                        line
                    )


                elif (
                    "[LangGraph] Selective Repair Completed"
                    in line
                ):

                    _stop_stage_timing(
                        "selective_repair"
                    )
                    _refresh_runtime_estimate()

                    current_progress = max(
                        current_progress,
                        82
                    )

                    render_progress(
                        current_progress,
                        "Selective Repair 已完成",
                        (
                            "自动修改已完成；"
                            "如果发生 rewrite/delete，"
                            "接下来会重新执行 Python Quality "
                            "和 Reviewer Agent Delta Review。"
                        )
                    )


                elif (
                    "[LangGraph] Rewritten Count:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        82
                    )

                    render_progress(
                        current_progress,
                        "Selective Repair：Rewrite 统计",
                        line
                    )


                elif (
                    "[LangGraph] Deleted Count:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        82
                    )

                    render_progress(
                        current_progress,
                        "Selective Repair：Delete 统计",
                        line
                    )


                elif (
                    "[LangGraph] Manual Review Count:"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        82
                    )

                    render_progress(
                        current_progress,
                        "Selective Repair：Manual Review 统计",
                        line
                    )


                elif (
                    "[LangGraph] Route: SELECTIVE REPAIR CHANGED -> QUALITY"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        83
                    )

                    render_progress(
                        current_progress,
                        "Selective Repair 已修改测试集，准备重新质量检查..."
                    )


                elif (
                    "[LangGraph] Route: SELECTIVE REPAIR NO AUTO CHANGE -> END"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        90
                    )

                    render_progress(
                        current_progress,
                        "本轮只有 Manual Review 项，没有自动修改",
                        (
                            "不会重复调用 Reviewer；"
                            "流程直接进入 Coverage、Traceability "
                            "和结果汇总。"
                        )
                    )


                elif (
                    "[LangGraph] Route: SELECTIVE REPAIR FAILED -> END"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        90
                    )

                    render_progress(
                        current_progress,
                        "Selective Repair 执行失败",
                        (
                            "原测试集已保留，"
                            "流程将进入结果汇总。"
                        )
                    )


                # =========================================
                # Graph 结束路由
                # =========================================

                elif (
                    "[LangGraph] Route: PASS -> END"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        91
                    )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 审查通过，质量门 PASS",
                        "准备进入 Coverage、Traceability 与结果导出。"
                    )


                elif (
                    "[LangGraph] Route: FAIL -> STOP"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        91
                    )

                    if (
                        "Selective Repair Limit Reached"
                        in line
                    ):

                        detail = (
                            "已达到 Selective Repair 最大轮次；"
                            "保留当前测试集和剩余问题，"
                            "进入结果汇总。"
                        )

                    elif (
                        "No Repair Action"
                        in line
                    ):

                        detail = (
                            "Reviewer 未给出可自动处理动作；"
                            "保留当前结果进入汇总。"
                        )

                    else:

                        detail = (
                            "当前仍有待修正或人工确认问题；"
                            "流程进入结果汇总。"
                        )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 最终仍发现问题",
                        detail
                    )


                elif (
                    "[LangGraph] Route: REVIEW ERROR -> STOP"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        91
                    )

                    render_progress(
                        current_progress,
                        "Reviewer Agent 调用出现错误",
                        "不会继续自动 Repair，正在保留已有结果。"
                    )


                # =========================================
                # 分析与导出
                # =========================================

                elif (
                    "AI Coverage Analysis"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        93
                    )

                    render_progress(
                        current_progress,
                        "正在计算 Requirement Coverage..."
                    )


                elif (
                    "AI Traceability Matrix"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        95
                    )

                    render_progress(
                        current_progress,
                        "正在建立 Requirement ↔ Test Case Traceability..."
                    )


                elif (
                    "Python Quality Summary"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        96
                    )

                    render_progress(
                        current_progress,
                        "正在汇总 Python Quality 结果..."
                    )


                elif (
                    "AI Reviewer Agent Semantic Review Summary"
                    in line
                    or
                    "AI Semantic Review Summary"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        97
                    )

                    render_progress(
                        current_progress,
                        "正在汇总 Reviewer Agent 审查结果..."
                    )


                elif (
                    "Review History Summary"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        98
                    )

                    render_progress(
                        current_progress,
                        "正在整理 Review History 与 Repair 记录..."
                    )


                elif (
                    "AI Excel Export"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        99
                    )

                    render_progress(
                        current_progress,
                        "正在生成 UAT Excel..."
                    )


                elif (
                    "Initial Excel 导出成功"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        99
                    )

                    render_progress(
                        current_progress,
                        "Initial UAT Excel 已生成",
                        (
                            "已保存 Generator Agent "
                            "首次生成的原始测试集。"
                        )
                    )


                elif (
                    "Final Excel 导出成功"
                    in line
                ):

                    current_progress = max(
                        current_progress,
                        99
                    )

                    render_progress(
                        current_progress,
                        "Final UAT Excel 已生成",
                        (
                            "已保存 Reviewer Agent + "
                            "Selective Repair 后的最终测试集。"
                        )
                    )


        # =================================================
        # 等待进程结束
        # =================================================

        return_code = (
            process.wait()
        )

        for stage_name in stage_timing:
            _stop_stage_timing(stage_name)


        # =================================================
        # 最终结果
        # =================================================

        # The detached supervisor has no stdout pipe. Read its saved *full*
        # pipeline log/status so the completion page and archive receive the
        # actual generated metrics rather than an empty summary.
        if process.stdout is None:
            _active_job = _uat_read_active_job(PROJECT_ROOT)
            if _active_job and _active_job.get("id") == getattr(
                    process, "_uat_job_log_path", Path("")).parent.name:
                log_lines = _uat_read_job_lines(_active_job)
                if "return_code" in _active_job:
                    return_code = int(_active_job["return_code"])
            elif getattr(process, "_uat_job_log_path", None):
                _log_path = Path(process._uat_job_log_path)
                if _log_path.is_file():
                    log_lines = _log_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if not detected_run_id:
                _run_line = next((item.split("本次运行 ID：", 1)[1].strip()
                                  for item in log_lines if "本次运行 ID：" in item), "")
                if _run_line and (RUNS_DIR / _run_line).is_dir():
                    detected_run_id = _run_line

        # Save the exact subprocess output for this Run; display and routing stay untouched.
        if detected_run_id:
            try:
                _exp_record_ui_run(
                    run_id=str(detected_run_id), lines=log_lines,
                    elapsed_seconds=time.monotonic() - run_started_monotonic,
                    status="COMPLETED" if return_code == 0 else "FAILED",
                    input_file_name=safe_name,
                )
            except Exception as _exp_exc:
                print("[Experiment Logging] UI log unavailable:", _exp_exc)

        if return_code == 0:

            current_progress = 100

            render_progress(
                current_progress,
                "UAT Pipeline 执行完成",
                (
                    "Requirement Extraction Agent、Generator Agent、"
                    "Python Quality、Reviewer Agent、Batch Selective Repair / Delta Review、"
                    "Coverage、Traceability 与 Excel 流程已结束。"
                )
            )

            st.info(
                ui_t("✅ UAT Pipeline 执行完成")
            )

            actual_elapsed_seconds = (
                time.monotonic()
                - run_started_monotonic
            )

            clear_live_timing_display()

            completed_summary = (
                build_run_summary(
                    lines=log_lines,
                    input_file_name=safe_name,
                    return_code=return_code
                )
            )

            completed_summary[
                "elapsed_seconds"
            ] = round(
                actual_elapsed_seconds,
                2
            )

            completed_summary[
                "estimated_total_seconds"
            ] = (
                round(
                    estimated_total_seconds,
                    2
                )
                if estimated_total_seconds
                is not None
                else None
            )

            completed_summary[
                "estimated_total_lower_seconds"
            ] = (
                round(
                    estimated_total_lower_seconds,
                    2
                )
                if estimated_total_lower_seconds
                is not None
                else None
            )

            completed_summary[
                "estimated_total_upper_seconds"
            ] = (
                round(
                    estimated_total_upper_seconds,
                    2
                )
                if estimated_total_upper_seconds
                is not None
                else None
            )

            completed_summary[
                "estimate_mode"
            ] = (
                estimate_mode_text
            )

            completed_summary[
                "estimate_basis"
            ] = (
                estimate_basis_text
            )

            st.session_state.last_run_summary = (
                completed_summary
            )

            timing_requirement_count = (
                completed_summary.get(
                    "requirement_count",
                    0
                )
                or
                processing_requirements
                or
                total_requirements
            )

            _append_timing_history({
                "run_id": (
                    Path(
                        completed_summary.get(
                            "run_output_dir",
                            ""
                        )
                    ).name
                    or
                    datetime.now().strftime(
                        "%Y%m%d_%H%M%S"
                    )
                ),
                "requirement_count": (
                    timing_requirement_count
                ),
                "elapsed_seconds": round(
                    actual_elapsed_seconds,
                    2
                ),
                "initial_test_case_count": (
                    completed_summary.get(
                        "initial_test_case_count",
                        0
                    )
                ),
                "review_attempts": (
                    completed_summary.get(
                        "review_attempts",
                        0
                    )
                    or semantic_review_count
                ),
                "rewrite_count": (
                    completed_summary.get(
                        "executed_rewrite_count",
                        0
                    )
                ),
                "repair_batch_count": (
                    completed_summary.get(
                        "repair_batch_count",
                        0
                    )
                ),
                "reviewer_workload_count": (
                    reviewer_effective_workload_total
                    or None
                ),
                "stage_seconds": (
                    _stage_timing_snapshot(
                        total_elapsed_seconds=(
                            actual_elapsed_seconds
                        )
                    )
                ),
                "complexity_units": (
                    generation_complexity_units
                    or None
                ),
                "complexity_level": (
                    generation_complexity_level
                ),
                "initial_batch_count": (
                    planned_generation_batches
                    or None
                ),
                "generation_batch_attempts": (
                    generation_batch_attempts
                    or None
                ),
                "generation_split_count": (
                    generation_split_count
                ),
                "generator_timeout_retry_count": (
                    generator_timeout_retry_count
                ),
                "success": True,
                "source": "live",
                "timing_profile_version": (
                    RUNTIME_ESTIMATION_PROFILE_VERSION
                ),
                "estimated_total_seconds": (
                    round(
                        estimated_total_seconds,
                        2
                    )
                    if estimated_total_seconds
                    is not None
                    else None
                ),
                "estimated_total_lower_seconds": (
                    round(
                        estimated_total_lower_seconds,
                        2
                    )
                    if estimated_total_lower_seconds
                    is not None
                    else None
                ),
                "estimated_total_upper_seconds": (
                    round(
                        estimated_total_upper_seconds,
                        2
                    )
                    if estimated_total_upper_seconds
                    is not None
                    else None
                ),
                "estimate_mode": estimate_mode_text,
                "recorded_at": (
                    datetime.now()
                    .astimezone()
                    .isoformat()
                ),
            })

            # One immutable original generation report per Run, including ALL
            # stdout lines. This is distinct from editable workspace_state.json.
            if detected_run_id and (RUNS_DIR / detected_run_id).is_dir():
                completed_summary.setdefault('run_id', detected_run_id)
                if not completed_summary.get('run_output_dir'):
                    completed_summary['run_output_dir'] = str(
                        (RUNS_DIR / detected_run_id).relative_to(PROJECT_ROOT))
            _uat_capture_generation_safely(completed_summary, log_lines)
            st.session_state['_uat_original_log_is_complete'] = bool(log_lines)
            st.session_state['_uat_original_log_source'] = '生成时保存的完整后台日志'
            st.session_state.last_run_logs = (
                log_lines[-150:]
            )

            st.session_state.last_run_status = (
                "success"
            )
            st.session_state.last_failed_run_id = ""
            st.session_state.last_failed_input_path = ""
            st.session_state.last_failed_enhanced_path = ""

            refresh_last_uat_cache()
            st.session_state["_uat_review_initialized"] = True
            st.session_state["_uat_workspace_suspended"] = False
            _uat_checkpoint()

        else:

            status_placeholder.error(
                ui_t("Pipeline 执行失败")
            )

            if any(
                "[LangGraph] Batch Generate Failed:" in item
                or
                "[LangGraph] Route: GENERATION FAILED -> END" in item
                for item in log_lines
            ):
                detail_placeholder.error(
                    ui_t("Generator 未完成：自动 Timeout Recovery 后仍未在允许时间内返回。"
                    "已完成的 Requirement Extraction 结果会保留，但本次没有完整 "
                    "Initial UAT Test Cases，后续 Reviewer / Repair / Coverage 不会继续。")
                )
            else:
                detail_placeholder.empty()

            st.error(
                ui_t("❌ Pipeline 执行过程中出现错误，"
                "请查看上方实时日志。")
            )

            actual_elapsed_seconds = (
                time.monotonic()
                - run_started_monotonic
            )

            clear_live_timing_display()

            failed_summary = (
                build_run_summary(
                    lines=log_lines,
                    input_file_name=safe_name,
                    return_code=return_code
                )
            )

            failed_summary[
                "elapsed_seconds"
            ] = round(
                actual_elapsed_seconds,
                2
            )

            failed_summary[
                "estimated_total_seconds"
            ] = (
                round(
                    estimated_total_seconds,
                    2
                )
                if estimated_total_seconds
                is not None
                else None
            )

            failed_summary[
                "estimated_total_lower_seconds"
            ] = (
                round(
                    estimated_total_lower_seconds,
                    2
                )
                if estimated_total_lower_seconds
                is not None
                else None
            )

            failed_summary[
                "estimated_total_upper_seconds"
            ] = (
                round(
                    estimated_total_upper_seconds,
                    2
                )
                if estimated_total_upper_seconds
                is not None
                else None
            )

            failed_summary[
                "estimate_mode"
            ] = (
                estimate_mode_text
            )

            failed_summary[
                "estimate_basis"
            ] = (
                estimate_basis_text
            )

            st.session_state.last_run_summary = (
                failed_summary
            )

            _append_timing_history({
                "run_id": (
                    Path(
                        failed_summary.get(
                            "run_output_dir",
                            ""
                        )
                    ).name
                    or
                    datetime.now().strftime(
                        "%Y%m%d_%H%M%S"
                    )
                ),
                "requirement_count": (
                    failed_summary.get(
                        "requirement_count",
                        0
                    )
                    or
                    processing_requirements
                    or
                    total_requirements
                ),
                "elapsed_seconds": round(
                    actual_elapsed_seconds,
                    2
                ),
                "initial_test_case_count": (
                    failed_summary.get(
                        "initial_test_case_count",
                        generated_test_cases
                    )
                ),
                "review_attempts": (
                    failed_summary.get(
                        "review_attempts",
                        0
                    )
                    or semantic_review_count
                ),
                "rewrite_count": (
                    failed_summary.get(
                        "executed_rewrite_count",
                        0
                    )
                ),
                "repair_batch_count": (
                    failed_summary.get(
                        "repair_batch_count",
                        0
                    )
                ),
                "reviewer_workload_count": (
                    reviewer_effective_workload_total
                    or None
                ),
                "stage_seconds": (
                    _stage_timing_snapshot(
                        total_elapsed_seconds=(
                            actual_elapsed_seconds
                        )
                    )
                ),
                "complexity_units": (
                    generation_complexity_units
                    or None
                ),
                "complexity_level": (
                    generation_complexity_level
                ),
                "initial_batch_count": (
                    planned_generation_batches
                    or None
                ),
                "generation_batch_attempts": (
                    generation_batch_attempts
                    or None
                ),
                "generation_split_count": (
                    generation_split_count
                ),
                "generator_timeout_retry_count": (
                    generator_timeout_retry_count
                ),
                "success": False,
                "source": "live",
                "timing_profile_version": (
                    RUNTIME_ESTIMATION_PROFILE_VERSION
                ),
                "estimated_total_seconds": (
                    round(
                        estimated_total_seconds,
                        2
                    )
                    if estimated_total_seconds
                    is not None
                    else None
                ),
                "estimated_total_lower_seconds": (
                    round(
                        estimated_total_lower_seconds,
                        2
                    )
                    if estimated_total_lower_seconds
                    is not None
                    else None
                ),
                "estimated_total_upper_seconds": (
                    round(
                        estimated_total_upper_seconds,
                        2
                    )
                    if estimated_total_upper_seconds
                    is not None
                    else None
                ),
                "estimate_mode": estimate_mode_text,
                "recorded_at": (
                    datetime.now()
                    .astimezone()
                    .isoformat()
                ),
            })

            st.session_state.last_run_logs = (
                log_lines[-150:]
            )

            st.session_state.last_run_status = (
                "failed"
            )

            if detected_run_id:
                st.session_state.last_failed_run_id = detected_run_id
                st.session_state.last_failed_input_path = str(saved_path)
                st.session_state.last_failed_enhanced_path = (
                    ""
                )


    except Exception as exc:

        clear_live_timing_display()

        status_placeholder.error(
            ui_t("启动失败")
        )

        st.error(
            ui_t(f"启动 UAT Pipeline 失败：{exc}")
        )

        st.session_state.last_run_logs = (
            log_lines[-150:]
        )

        st.session_state.last_run_status = (
            "failed"
        )

        try:
            if detected_run_id:
                st.session_state.last_failed_run_id = detected_run_id
                st.session_state.last_failed_input_path = str(saved_path)
                st.session_state.last_failed_enhanced_path = (
                    ""
                )
        except Exception:
            pass

        st.session_state.last_run_summary = {
            "pipeline_completed": False,
            "input_file": safe_name,
            "requirement_count": 0,
            "requirement_ids": [],
            "initial_test_case_count": 0,
            "final_test_case_count": 0,
            "graph_status": "ERROR",
            "graph_execution_status": "FAILED",
            "final_pipeline_status": "EXECUTION_FAILED",
            "initial_coverage_rate": 0.0,
            "final_coverage_rate": 0.0,
            "python_quality_pass": 0,
            "python_quality_fail": 0,
            "reviewer_status": "ERROR",
            "review_attempts": 0,
            "repair_count": 0,
            "repair_batch_count": 0,
            "deleted_count": 0,
            "deleted_ids": [],
            "manual_review_ids": [],
            "semantic_issue_count": 0,
            "executed_rewrite_count": 0,
            "ai_call_total": 0,
            "ai_call_source_counts": {},
            "requirement_gaps": [],
            "duplicate_findings": [],
            "rewrite_targets": [],
            "delete_targets": [],
            "manual_targets": [],
            "run_output_dir": "",
            "initial_excel_file": "",
            "final_excel_file": "",
            "document_parsed": False,
            "python_requirement_extraction_completed": False,
            "ai_requirement_extraction_completed": False,
            "requirement_validation_completed": False,
            "generator_completed": False,
            "python_quality_completed": False,
            "reviewer_completed": False,
            "coverage_completed": False,
            "traceability_completed": False,
            "initial_excel_completed": False,
            "final_excel_completed": False,
            "elapsed_seconds": round(
                (
                    time.monotonic()
                    - run_started_monotonic
                ),
                2
            ),
            "estimated_total_seconds": (
                round(
                    estimated_total_seconds,
                    2
                )
                if estimated_total_seconds
                is not None
                else None
            ),
            "estimated_total_lower_seconds": (
                round(
                    estimated_total_lower_seconds,
                    2
                )
                if estimated_total_lower_seconds
                is not None
                else None
            ),
            "estimated_total_upper_seconds": (
                round(
                    estimated_total_upper_seconds,
                    2
                )
                if estimated_total_upper_seconds
                is not None
                else None
            ),
            "estimate_mode": (
                estimate_mode_text
            ),
            "estimate_basis": (
                estimate_basis_text
            )
        }



# =========================================================
# 最近一次任务摘要
#
# 放在 button if 块外面，
# 因此 Streamlit rerun 后不会消失。
# =========================================================

def _uat_record_failed_resume(job, run_id, lines):
    """Persist one interrupted/failed production Run as the resume target.

    It only writes web task state (task context + session pointers); the Run
    folder, checkpoints and logs are never modified.  Resume afterwards calls
    ai_main.py with the ORIGINAL Run ID and the original configuration.
    """
    run_id = _uat_valid_run_id(run_id)
    if not run_id:
        st.caption(ui_t(
            '日志中未找到可核验的 Run ID，本次无法自动建立 Resume 记录；'
            '原有 Run 文件与日志均未被修改。'))
        return ''
    input_name = str((job or {}).get('input_name') or '')
    input_path = (UPLOAD_DIR / input_name) if input_name else None
    folder = None
    resolver = globals().get('_uat_resolve_run_folder')
    if callable(resolver):
        try:
            folder = resolver(RUNS_DIR, run_id)
        except (OSError, ValueError, TypeError):
            folder = None
    if not (input_path and input_path.is_file()) and folder is not None:
        try:
            meta = json.loads(
                (folder / 'experiment_config.json').read_text(encoding='utf-8-sig'))
            candidate = UPLOAD_DIR / Path(str(
                (meta or {}).get('input_file_name') or '')).name
            if candidate.is_file() and candidate.name:
                input_path = candidate
        except (OSError, ValueError, TypeError):
            pass
    pipeline_status = ''
    if folder is not None:
        try:
            status_data = json.loads(
                (folder / 'final_pipeline_status.json').read_text(encoding='utf-8-sig'))
            pipeline_status = (
                str(status_data.get('pipeline_status') or '')
                if isinstance(status_data, dict) else '')
        except (OSError, ValueError, TypeError):
            pipeline_status = ''
        if (folder / 'UAT_Final.xlsx').is_file():
            st.caption(ui_t(
                '该 Run 已产出 Final Excel，不能作为续跑目标；请从历史记录查看。'))
            return ''
    usable_input = str(input_path) if input_path and input_path.is_file() else ''
    st.session_state['_uat_run_id'] = run_id
    st.session_state['last_failed_run_id'] = run_id
    st.session_state['last_failed_input_path'] = usable_input
    if usable_input:
        st.session_state['_uat_task_input_path'] = usable_input
    saver = globals().get('_uat_save_task_context')
    if callable(saver):
        try:
            saver(run_id, stage='FAILED', input_name=input_name,
                  input_path=usable_input, pipeline_status=pipeline_status)
        except (OSError, TypeError, ValueError):
            pass
    if not usable_input:
        st.caption(ui_t(
            '原需求文件已不在上传目录；续跑前请在 01 区重新上传同名文件。'))
    return run_id


def _uat_recover_detached_job():
    if st.session_state.get("demo_mode"):
        return
    job = _uat_read_active_job(PROJECT_ROOT)
    if not job:
        return
    _active_run_id = _uat_valid_run_id(job.get('run_id'))
    _shown_run_id = str((st.session_state.get("last_run_summary") or {}).get(
        "run_id") or "")
    if (st.session_state.get("last_run_status") == "success"
            and (st.session_state.get("last_run_summary") or {}
                 ).get("pipeline_completed")
            and (not _active_run_id or not _shown_run_id
                 or _active_run_id == _shown_run_id)):
        # The current browser already saw THIS job's result, and the workspace
        # was checkpointed. No need to re-parse logs or call the model.
        # A different Run in the same browser must still be recovered.
        _uat_clear_active_job(PROJECT_ROOT)
        return

    job_status = job.get("status", "starting")
    if job_status in ("starting", "running"):
        stale_check = globals().get('_uat_job_is_stale')
        if callable(stale_check) and stale_check(job):
            # The worker/ai_main process is verifiably gone but never wrote a
            # terminal status. Release the task pointer and offer Resume.
            st.session_state['last_run_status'] = 'failed'
            st.session_state['last_run_error'] = (
                '后台生成进程已退出但未写入完成状态（任务中断）。')
            lines = _uat_read_job_lines(job)
            run_id = (_uat_run_id_from_log_lines(lines)
                      or _uat_valid_run_id(job.get('run_id')))
            _uat_record_failed_resume(job, run_id, lines)
            st.error(ui_t('❌ 上次后台生成进程已异常退出，任务已中断；Run 输出文件与日志均已保留。'))
            _uat_clear_active_job(PROJECT_ROOT)
            return
        # A newly opened browser session must also recognise the in-flight job
        # as running, without restoring an old editable Run or old case rows.
        st.session_state['last_run_status'] = 'running'
        st.session_state['_uat_workspace_suspended'] = True
        running_id = _uat_valid_run_id(job.get('run_id'))
        if running_id:
            st.session_state['_uat_run_id'] = running_id
        # A live fragment below renders the ONE complete scrollable log.
        # Returning immediately keeps the page/history/chat responsive.
        return
    if job_status not in ("completed", "failed"):
        return
    lines = _uat_read_job_lines(job)
    if not lines:
        st.warning(ui_t("后台任务已结束，但无法读取日志；原有 Run 文件夹仍保留。"))
        # Release the task pointer: the Run files remain untouched, and the
        # user must be able to start a new generation.
        _uat_clear_active_job(PROJECT_ROOT)
        return
    try:
        code = int(job.get("return_code", 1))
    except (TypeError, ValueError):
        code = 1
    recovered = build_run_summary(lines, str(job.get("input_name", "")), code)
    # The Run ID is whatever ai_main.py itself printed (any safe format).
    run_id = (_uat_run_id_from_log_lines(lines)
              or _uat_valid_run_id(job.get('run_id')))
    folder = None
    if run_id:
        resolver = globals().get('_uat_resolve_run_folder')
        try:
            folder = (resolver(RUNS_DIR, run_id) if callable(resolver)
                      else (RUNS_DIR / run_id if (RUNS_DIR / run_id).is_dir() else None))
        except (OSError, ValueError, TypeError):
            folder = None
    if run_id:
        st.session_state['_uat_run_id'] = run_id
        recovered['run_id'] = run_id
    st.session_state.last_run_logs = lines[-150:]
    st.session_state.last_run_status = "success" if code == 0 else "failed"
    if code == 0 and folder is not None:
        # Web result management reads the SAME directory ai_main.py wrote.
        recovered['run_id'] = run_id
        recovered['run_output_dir'] = str(folder.relative_to(PROJECT_ROOT))
        final_excel = folder / 'UAT_Final.xlsx'
        if final_excel.is_file():
            recovered['final_excel_file'] = str(final_excel.relative_to(PROJECT_ROOT))
        initial_excel = folder / 'UAT_Initial.xlsx'
        if initial_excel.is_file():
            recovered['initial_excel_file'] = str(initial_excel.relative_to(PROJECT_ROOT))
        st.session_state.last_run_summary = recovered
        _done_input = str(job.get('input_name') or '').strip()
        _done_input_path = (UPLOAD_DIR / _done_input) if _done_input else None
        try:
            _uat_save_task_context(
                run_id, stage='COMPLETED', input_name=_done_input,
                input_path=(str(_done_input_path)
                            if _done_input_path and _done_input_path.is_file()
                            else ''),
                pipeline_status=str(recovered.get('final_pipeline_status') or ''))
        except (OSError, TypeError, ValueError):
            pass
        _uat_capture_generation_safely(recovered, lines)
        st.session_state['_uat_original_log_is_complete'] = bool(lines)
        st.session_state['_uat_original_log_source'] = '后台生成完整日志'
        refresh_last_uat_cache()
        st.session_state["_uat_review_initialized"] = True
        st.session_state["_uat_workspace_suspended"] = False
        persisted = _uat_checkpoint()
        if persisted:
            st.success(ui_t("✅ 已自动恢复关闭网页期间完成的 UAT 生成结果。"))
        else:
            st.warning(ui_t("后台生成结束，但该 Run 的结果尚不满足完整恢复条件；请检查输出文件与运行配置。"))
    elif code == 0:
        # Never guess/attach another Run folder. Release the pointer instead of
        # locking generation forever.
        st.session_state.last_run_summary = None
        st.error(ui_t('生成进程返回成功，但无法在 production runs 目录中核验本次 Run ID，'
                      '因此未自动登记结果；Run 文件与日志均已保留。'))
        _uat_clear_active_job(PROJECT_ROOT)
        return
    else:
        st.session_state.last_run_summary = recovered
        st.error(ui_t("❌ 后台 UAT 生成失败，已保留日志及 Run 输出文件。"))
        # 让业务人员就地展开查看“哪个环节失败、原始错误是什么”，纯本地读取。
        _failed_summary = dict(recovered)
        _failed_summary['job_id'] = str(job.get('id') or '')
        _failed_summary['job_started_at'] = str(job.get('started_at') or '')
        _failed_summary['job_finished_at'] = str(job.get('finished_at') or '')
        _uat_record_failed_resume(job, run_id, lines)
        _uat_render_failure_reason(_failed_summary)
    _uat_clear_active_job(PROJECT_ROOT)


_uat_recover_detached_job()
# Avoid a startup scan of every older Run and every detached-worker log.
# Completed active jobs are recovered above; historical Runs are independently
# verified/read on selection, and full workbench restoration backfills that Run.

def _uat_background_stage_progress(lines):
    """UI-only approximate STAGE bar, never claimed as model completion %.

    Values are display milestones from actually observed log text. Pipeline
    output, timing/experiment history, Prompt, and case data are unchanged.
    """
    text = "\n".join(str(line) for line in lines)
    milestones = (
        ("Final Excel 导出成功", 99, "Excel Output"),
        ("===== AI Traceability Matrix", 95, "Traceability"),
        ("===== AI Coverage Analysis", 92, "Coverage"),
        ("[LangGraph] Selective Repair", 84, "Selective Repair"),
        ("[LangGraph] Batch AI Semantic Review", 74, "Reviewer"),
        ("[LangGraph] Python Quality", 65, "Python Quality"),
        ("[LangGraph] Route: GENERATION", 60, "Generator"),
        ("[BANK_V1][Planner] COMPLETED", 44, "BANK_V1 Planner"),
        ("有效 Requirement 数量", 30, "Requirement Extraction"),
        ("文档解析成功", 12, "Document Parsing"),
    )
    for marker, percent, stage in milestones:
        if marker in text:
            return percent, stage
    return 3, "Background job starting"


@st.fragment(run_every="5s")
def _uat_monitor_background_generation():
    job = _uat_read_active_job(PROJECT_ROOT)
    if not job:
        return
    if job.get('status') in ('completed', 'failed'):
        # Recovery of this exact job stays in the normal top-level handler.
        st.rerun()
    if job.get('status') not in ('starting', 'running'):
        return
    cfg = st.session_state.get('_uat_live_generation_config') or {}
    # This is a background job: other fragment buttons remain interactive.
    st.subheader('处理进度' if st.session_state.get('ui_language') == '中文'
                 else 'Processing progress')
    col_model, col_prompt = st.columns(2)
    _mon_zh = st.session_state.get('ui_language') == '中文'
    col_model.metric(
        '本次任务配置模型' if _mon_zh else 'Configured model',
        str(cfg.get('model') or ('待从 Run 日志核验' if _mon_zh
                                 else 'To be verified from the Run log')))
    col_prompt.metric(
        '本次任务 Prompt' if _mon_zh else 'Task Prompt',
        str(cfg.get('prompt') or ('待从 Run 日志核验' if _mon_zh
                                  else 'To be verified from the Run log')))
    lines = _uat_read_job_lines(job)
    percentage, stage = _uat_background_stage_progress(lines)
    st.progress(percentage, text=(
        f'当前已观察阶段：{ui_t(stage)}（阶段指示，不代表模型 Token 百分比）'
        if _mon_zh else
        f'Observed stage: {ui_t(stage)} (stage indicator, not a model token %)'))
    with st.expander(ui_t('📜 完整生成日志（模型、Prompt、各阶段及修复原因）'), expanded=False):
        log_header = _uat_current_selection_log_header(
            cfg.get('model') or 'UNVERIFIED',
            cfg.get('prompt') or 'UNVERIFIED',
            cfg.get('backend') or 'UNVERIFIED',
        )
        # st.code is READABLE and selectable, unlike a disabled text_area
        # with greyed content and the browser's forbidden cursor.
        st.code(_uat_format_stage_spaced_log(_ui_render_log(
            log_header + "\n".join(lines))) or '等待后台 Pipeline 日志...',
            language='text', height=340)
    # Retain the original live timing cards. Estimates still use the SAME
    # historical estimator; compute them only when observed workload changes.
    elapsed = None
    # The persisted Job timestamp is authoritative: a page refresh or a new
    # session must not reset the clock. The session key is only a fast path.
    if _ui_state is not None:
        elapsed = _ui_state.generation_elapsed_seconds(
            st.session_state.get('_uat_live_generation_started_at'),
            job.get('started_at'))
        if (elapsed is not None
                and not st.session_state.get(
                    '_uat_live_generation_started_at')
                and job.get('started_at')):
            st.session_state['_uat_live_generation_started_at'] = str(
                job.get('started_at'))
    raw_log = "\n".join(lines)
    requirement_counts = re.findall(
        r'(?:有效 Requirement 数量|本次处理 Requirement 数量|Python 初步提取 Requirement 数量)\s*[：:]\s*(\d+)',
        raw_log)
    req_count = int(requirement_counts[-1]) if requirement_counts else None
    cases_found = re.findall(r'\[LangGraph\] Python Quality PASS:\s*(\d+)', raw_log)
    case_count = int(cases_found[-1]) if cases_found else None
    review_attempts = raw_log.count('[LangGraph] Batch AI Semantic Review') or None
    timing_key = (job.get('id'), req_count, case_count, review_attempts)
    if st.session_state.get('_uat_live_estimate_key') != timing_key:
        st.session_state['_uat_live_estimate_key'] = timing_key
        try:
            estimate, basis, mode = (_estimate_total_runtime(
                requirement_count=req_count,
                test_case_count=case_count,
                review_attempts=review_attempts)
                if req_count else (None, '', ''))
            lower, upper = (_build_runtime_range(estimate, mode)
                            if estimate else (None, None))
            st.session_state['_uat_live_estimate_range'] = (lower, upper)
        except (OSError, ValueError, TypeError, ArithmeticError):
            st.session_state['_uat_live_estimate_range'] = (None, None)
    lower, upper = st.session_state.get('_uat_live_estimate_range') or (None, None)
    t1, t2 = st.columns(2)
    t1.metric('已进行时间' if _mon_zh else 'Elapsed time',
              _format_duration(elapsed))
    t2.metric('动态预计总耗时' if _mon_zh else 'Estimated total time',
              _format_duration_range(lower, upper) if lower is not None
              else ('等待 Requirement 数量...' if _mon_zh
                    else 'Waiting for requirement count...'))
    st.caption(ui_t('阶段进度和预计时间来自已输出的日志及本地时间历史；生成期间可直接查看下方历史记录。'))

_uat_monitor_background_generation()

# The history picker is rendered below, before the restored Run's result
# summary and editable workspace.  Keep all render calls outside button blocks.


# =========================================================
# Run-scoped conversational UAT assistant (no LangGraph).
# Its floating chat is available only after a real successful
# generation. Prompts/models follow the UI's chosen compatible
# H0-H4 route; chat memory remains isolated to this Run.
# =========================================================
def _uat_chat_callbacks(run_path, rows_getter, rows_setter, fallback_columns,
                        requirement_ids):
    """Save/undo ONLY a Run workspace; Excel export is deliberately separate."""
    from src.uat_chat.actions import (apply_independent_proposal,
        undo_independent_proposal, make_pending, pending_for_persistent_proposal)
    from src.uat_chat import memory as _chat_memory
    from src.uat_chat.assistant import run_manifest
    from pathlib import Path
    import os
    import uuid

    run_path = Path(run_path).resolve()
    locked = run_manifest(run_path)

    def _guard():
        # A previous chat callback must not commit after the user has switched
        # editable Run scope. This prevents a pending old popover action from
        # modifying cases in the newly opened history workbench.
        active_summary = st.session_state.get('last_run_summary') or {}
        if (str(active_summary.get('run_id') or '') != str(locked.get('run_id') or '')
                or st.session_state.get('last_run_status') == 'running'):
            raise RuntimeError('AI Chat 目标 Run 已切换或正在生成；旧会话的修改已阻止。')
        # Re-read immutable Run identity before EVERY write or export, not just
        # before the first chat message. Model selection in the sidebar cannot
        # silently switch an older Run's assistant to a new model.
        latest = run_manifest(run_path)
        for key in ('run_id','model','generator_prompt_version','generator_prompt_sha256','demo_mode'):
            if latest.get(key) != locked.get(key):
                raise RuntimeError('当前 Run 的生成身份已改变；为防止历史串用，已拒绝修改。')
        return _chat_memory.assert_requested_scope(
            run_path, latest.get('model'), latest.get('generator_prompt_version'))

    def _set_rows(rows):
        rows_setter(rows)
        _chat_memory.save_case_workspace(run_path, rows)

    def on_save(p):
        _guard()
        current = list(rows_getter())
        columns = _get_review_column_names(current) if current else fallback_columns
        new_id = _next_manual_case_id(current, columns['case_id'])
        new_rows, case_id, saved_row = apply_independent_proposal(
            p,current,columns,new_id,run_dir=run_path)
        _set_rows(new_rows)
        _chat_memory.record_revision(run_path,case_id,p['action'],p.get('before'),
                                     saved_row,run_path/'uat_chat'/'case_workspace.json')
        return case_id, saved_row

    def on_undo(p):
        _guard()
        current = list(rows_getter())
        columns = _get_review_column_names(current) if current else fallback_columns
        updated,case_id = undo_independent_proposal(p,current,columns,run_dir=run_path)
        _set_rows(updated)
        return case_id

    def on_export():
        _guard()
        current = list(rows_getter())
        destination = run_path/'UAT_Final_Regenerated.xlsx'
        # This is an EXPLICIT export, never triggered merely by clicking 保存.
        binary = _rows_to_excel_bytes(current,sheet_title='Final Regenerated')
        tmp = run_path / ('.UAT_Final_Regenerated_'+uuid.uuid4().hex+'.tmp')
        try:
            tmp.write_bytes(binary)
            os.replace(tmp,destination)
        finally:
            tmp.unlink(missing_ok=True)
        return destination

    def prepare_reuse(old):
        _guard()
        current = list(rows_getter())
        columns = _get_review_column_names(current) if current else fallback_columns
        if old['action']=='delete':
            fresh = make_pending({'action':'delete',
                'target_case_id':old.get('target_case_id') or ''},
                current,columns,requirement_ids)
        else:
            fresh = make_pending({'action':old['action'],
                  'target_case_id':old.get('target_case_id') or '',
                  'case':old['case']},current,columns,requirement_ids)
        if not fresh:
            raise RuntimeError('历史版本不包含可恢复的修改草稿。')
        return pending_for_persistent_proposal(fresh)

    on_save.prepare_reuse = prepare_reuse
    return on_save,on_undo,on_export


def _render_run_scoped_chat_assistant():
    from src.uat_chat.ui import render_assistant, _case_table, _assistant_css

    def _unavailable(message):
        # Entry remains visible even before a successful generation. No
        # cross-Run memory or AI request is allowed without a verified Run.
        _assistant_css()
        with st.popover('🤖', help=ui_t('UAT AI 案例助手')):
            st.markdown('### 🤖 ' + ui_t('UAT AI 案例助手'))
            st.info(message)
    from src.uat_chat.assistant import run_manifest, run_requirements
    from src.uat_chat import memory as _chat_memory

    # Generation has priority over any earlier Run snapshot. Keep the floating
    # assistant visible but inactive, without accessing old chat/case memory.
    _chat_active_job = _uat_read_active_job(PROJECT_ROOT)
    if (st.session_state.get('last_run_status') == 'running'
            or st.session_state.get('_uat_pending_pipeline_execute')
            or (_chat_active_job and _chat_active_job.get('status') in ('starting', 'running'))):
        _unavailable(ui_t('⏳ 新 UAT 正在生成，AI Chat 暂不可操作。历史 Run 与聊天记录均已保留；生成完成后可使用本次 Run 的 AI Chat。'))
        return
    run_summary = st.session_state.get('last_run_summary') or {}
    if not run_summary.get('pipeline_completed'):
        _unavailable(ui_t('当前没有完成的 UAT 测试集。请先成功生成案例，或在页面最下方的历史记录中打开保留的 Run，之后即可使用该 Run 的聊天和案例修改功能。'))
        return
    final_file = _resolve_project_file(run_summary.get('final_excel_file',''))
    if not final_file or not final_file.is_file():
        _unavailable(ui_t('当前 Run 缺少可验证的 Final Excel，AI Chat 暂不可用。请检查生成结果或从历史记录打开有效 Run。'))
        return
    run_path = final_file.parent.resolve()
    try:
        run_path.relative_to(RUNS_DIR.resolve())
        config = run_manifest(run_path)
    except (ValueError,OSError,RuntimeError) as exc:
        _unavailable('当前 Run 的身份校验未通过，聊天已被安全隔离：' + str(exc))
        return
    if str(run_summary.get('run_id') or '') != _uat_verified_folder_id(RUNS_DIR, run_path):
        _unavailable('当前 Run ID 与生成目录不符。为避免读取其他 Run 的数据，AI Chat 已停用。')
        return
    demo_mode = bool(config.get('demo_mode'))
    if demo_mode != bool(st.session_state.get('demo_mode')):
        _unavailable('当前 Run 的 Demo/真实模式与工作台不一致，聊天已被隔离。')
        return
    if not demo_mode:
        # Only the Run's verifiable model+Generator route can drive real AI.
        # Old manual-only Runs must never fall back to the NEW page's model.
        from src.uat_chat.assistant import ROUTES
        archived_model = str(config.get('model') or '').strip().lower()
        archived_version = str(config.get('generator_prompt_version') or '').strip().upper()
        if archived_version not in ROUTES.get(archived_model, {}):
            _unavailable('该 Run 的原始模型或 Prompt 版本无法核验。为保护实验记录，暂不启用 AI Chat。')
            return
    active_rows = st.session_state.get('review_uat_rows')
    if active_rows is None:
        refresh_last_uat_cache()
        active_rows = st.session_state.get('review_uat_rows') or []
    fallback = _get_review_column_names(active_rows or st.session_state.get('last_uat_rows') or [])
    if not fallback.get('case_id') or not fallback.get('requirement_id'):
        _unavailable('当前案例缺少 Case ID 或 Requirement ID 列，暂无法安全使用 AI Chat。')
        return
    if demo_mode:
        known_ids = st.session_state.get('review_requirement_ids') or run_summary.get('requirement_ids') or []
    else:
        try:
            known_ids = [str(r.get('requirement_id','')) for r in run_requirements(run_path)]
        except (OSError,RuntimeError,ValueError):
            known_ids = st.session_state.get('review_requirement_ids') or []
    if not known_ids:
        _unavailable('该 Run 未保存可验证的 Requirement ID，聊天修改暂不可用。')
        return

    def get_rows():
        return st.session_state.get('review_uat_rows') or []

    def set_rows(rows):
        _set_review_rows(rows)

    callbacks = _uat_chat_callbacks(run_path,get_rows,set_rows,fallback,known_ids)
    # Always use the immutable model and Generator version recorded at Run
    # creation. Changing the current site's selectors cannot access other
    # model conversations under this Run.
    if (not demo_mode and
        (str(selected_generation_model).strip().lower()!=str(config.get('model','')).strip().lower()
         or str(st.session_state.get('generator_prompt_version_selector','H0')).upper()
         != str(config.get('generator_prompt_version','')).upper())):
        st.caption(ui_t('🔒 本次 Run 的 AI 助手使用生成时锁定的模型/Prompt；不会跟随后来更改的选择器串用历史。'))
    render_assistant(run_dir=run_path,current_rows=active_rows,columns=fallback,
        known_requirement_ids=known_ids,model=config.get('model',''),
        version=config.get('generator_prompt_version',''),on_save=callbacks[0],
        on_undo=callbacks[1],on_export=callbacks[2],demo_mode=demo_mode,
        demo_reference_rows=(_case_table(st.session_state.get('last_uat_rows') or [],fallback)
                             if demo_mode else None),
        widget_key='uat_chat_live_'+str(config.get('run_id')),floating=True,
        ui_language=st.session_state.get('ui_language','中文'))


def _restore_selected_history_run(record):
    """Switch the complete main workbench to this EXACT archived Run.

    This restores the original review/edit/download UI, NOT a second read-only
    imitation of it.  Old Runs without a manifest get the manual workbench only.
    The original Final Excel is never overwritten by this loader.
    """
    from src.uat_chat.archive import _final_excel
    from src.uat_chat.workspace import read_run_workspace
    from src.uat_chat.generation_archive import (
        read_original_generation as _uat_read_original_generation,
        read_legacy_generation_log as _uat_read_legacy_generation_log,
    )

    run_path = record.run_dir.resolve()
    if run_path.parent != RUNS_DIR.resolve() or run_path.is_symlink():
        raise RuntimeError('Run 路径不属于当前项目的历史生成目录。')
    if not record.final_excel.is_file():
        raise RuntimeError('历史 Run 缺少原始 Final Excel。')
    # Recheck: no historical AI output may be substituted for original Final.
    source = _final_excel(run_path)
    if source is None or source.resolve() != record.final_excel.resolve():
        raise RuntimeError('原始 Final 文件发生变化，请重新选择历史 Run。')

    # Don't switch away from an ongoing background job and accidentally lose
    # its active job reference.  The job can be reopened after completion.
    job = _uat_read_active_job(PROJECT_ROOT)
    if job and job.get('status') in ('starting', 'running'):
        raise RuntimeError('当前还有后台生成任务，结束后才能切换历史工作台。')

    # The manifest identity belongs to this folder, regardless of its Windows
    # name. Do not silently substitute another Run's model or conversation.
    fixed_run_id = record.run_id
    if _uat_verified_folder_id(RUNS_DIR, run_path) != fixed_run_id:
        raise RuntimeError('历史 Run ID 重复或文件夹身份发生变化；不会加载其他 Run。')
    manifest = None
    manifest_path = run_path / 'experiment_config.json'
    if manifest_path.is_file() and not manifest_path.is_symlink():
        try:
            manifest = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError('历史 Run 实验记录无法读取。') from exc
        if (not isinstance(manifest, dict)
                or str(manifest.get('run_id') or '') not in ('', fixed_run_id)):
            raise RuntimeError('历史 Run 实验记录的固定 Run ID 不一致。')
    is_demo = bool(manifest.get('demo_mode')) if manifest else fixed_run_id.startswith('demo_')
    headers, original_rows = load_uat_excel_for_display(source)
    if not original_rows:
        raise RuntimeError('历史 Final Excel 没有可展示的 Test Case。')
    saved_state = read_run_workspace(PROJECT_ROOT, fixed_run_id)
    # These keys belong to selectbox/checkbox widgets already displayed on
    # this page, so NEVER set them in this function. They are applied at the
    # beginning of the next rerun before the controls are constructed.
    pending_sidebar = {
        key: value for key, value in (saved_state or {}).items()
        if key in _UAT_HISTORY_SIDEBAR_KEYS
    }

    # Prefer the newest real edited-case snapshot; never fabricate/merge chats.
    rows = None
    snapshot_file = run_path / 'uat_chat' / 'workspace_state.json'
    case_file = run_path / 'uat_chat' / 'case_workspace.json'
    if saved_state is not None and isinstance(saved_state.get('review_uat_rows'), list):
        rows = saved_state['review_uat_rows']  # [] is a valid all-deleted state.
    if manifest is not None and case_file.is_file() and (
            rows is None or not snapshot_file.is_file()
            or case_file.stat().st_mtime >= snapshot_file.stat().st_mtime):
        from src.uat_chat.memory import load_case_workspace
        # This checks the locked Run/model/prompt identity of the Case snapshot.
        try:
            candidate = load_case_workspace(run_path)
        except (OSError, ValueError, TypeError, RuntimeError):
            # Older chat code may still require folder.name == Run ID. That
            # must not prevent viewing this Run's verified saved Test Cases.
            candidate = None
        if candidate is not None:
            rows = candidate
    if rows is None:
        rows = _ensure_review_fields(original_rows)

    # On-demand backfill also covers older Runs which were not among the
    # first 30 scanned at startup, without writing to another Run folder.
    _uat_backfill_generation_for_run(run_path)
    # An original completion snapshot has priority over subsequent review
    # checkpoints. If absent, use the best available older evidence.
    original_report = _uat_read_saved_generation(run_path)
    try:
        older_log = None if original_report else _uat_read_legacy_generation_log(PROJECT_ROOT, run_path)
    except (OSError, ValueError, TypeError, RuntimeError):
        older_log = None
    if not original_report and not older_log:
        log_only = run_path / 'uat_chat' / 'verified_completion_log_only.log'
        if log_only.is_file():
            older_log = {'log_lines': log_only.read_text(
                encoding='utf-8', errors='replace').splitlines()}
    saved_summary = (saved_state or {}).get('last_run_summary')
    if original_report:
        summary = dict(original_report['summary'])
    elif isinstance(saved_summary, dict) and not saved_summary.get('_uat_history_reconstructed'):
        summary = dict(saved_summary)
    elif older_log and all(
            any(marker in line for line in older_log['log_lines'])
            for marker in ('Final UAT 数量：', 'Initial UAT 数量：',
                           'Final Requirement Coverage：', '处理 Requirement 数量：')):
        # Only render the full legacy metrics page when its REQUIRED metrics
        # are recorded; otherwise display the authentic log without claiming
        # unknown counters were zero.
        summary = build_run_summary(older_log['log_lines'],
                                    str(manifest.get('input_file_name') or '') if manifest else '', 0)
        summary['_uat_history_log_recovered'] = True
    else:
        # For pre-chat/pre-workspace generations, only claim what survives on disk.
        # Archived performance/coverage metrics without logs are NOT invented.
        ids_col = _get_review_column_names(original_rows).get('requirement_id')
        ids = list(dict.fromkeys(str(r.get(ids_col) or '').strip()
                   for r in original_rows if ids_col and str(r.get(ids_col) or '').strip()))
        initial = run_path / 'UAT_Initial.xlsx'
        source_name = str(manifest.get('input_file_name') or '') if manifest else ''
        summary = {
            'pipeline_completed': True,
            '_uat_history_reconstructed': True,
            'run_id': fixed_run_id,
            'input_file': source_name or '历史生成（原输入文件名未保存）',
            'requirement_count': len(ids),
            'requirement_ids': ids,
            'final_test_case_count': len(original_rows),
            'initial_test_case_count': 0,
            'run_output_dir': str(run_path.relative_to(PROJECT_ROOT)),
            'final_excel_file': str(source.relative_to(PROJECT_ROOT)),
            'initial_excel_file': str(initial.relative_to(PROJECT_ROOT)) if initial.is_file() else '',
            'demo_mode': is_demo,
            'final_excel_completed': True,
        }

    # Never let a damaged/stale older snapshot silently bind another Run.
    if (summary.get('run_id') and str(summary['run_id']) != fixed_run_id):
        raise RuntimeError('历史工作台摘要的 Run ID 不匹配。')
    summary['run_id'] = fixed_run_id
    summary['pipeline_completed'] = True
    # Distinguish an explicitly reopened historical workbench from a freshly
    # generated Run.  This flag is saved inside this Run's workspace snapshot,
    # so the original preview also survives closing/reopening the browser.
    summary['_uat_history_selection'] = True
    summary['run_output_dir'] = str(run_path.relative_to(PROJECT_ROOT))
    summary['final_excel_file'] = str(source.relative_to(PROJECT_ROOT))
    summary['demo_mode'] = is_demo

    # Checkpoint the workbench we are leaving BEFORE switching. Different
    # Run histories stay under their own folders, never a global memory pool.
    _uat_checkpoint()
    for k in list(st.session_state.keys()):
        if (k.startswith('uat_review_editor_') or k.startswith('uat_chat_archive_')
                or k.startswith('uat_readonly_')):
            del st.session_state[k]
    if saved_state:
        for k, v in saved_state.items():
            if k not in ('last_run_summary', 'review_uat_rows', 'last_uat_rows', 'last_uat_headers',
                         *_UAT_HISTORY_SIDEBAR_KEYS):
                st.session_state[k] = v
    st.session_state['last_run_summary'] = summary
    st.session_state['last_run_status'] = 'success'
    # The log belongs ONLY to the chosen folder, not the previous browser Run.
    # Checkpoints retain only a short display cache. Complete logs are read
    # directly from this Run on demand, avoiding huge workspace_state.json files.
    st.session_state['last_run_logs'] = (
        original_report['log_lines'][-150:] if original_report else
        older_log['log_lines'][-150:] if older_log else
        (saved_state or {}).get('last_run_logs', [])[-150:]
    )
    st.session_state['_uat_original_log_is_complete'] = bool(original_report or older_log)
    st.session_state['_uat_original_log_source'] = (
        '原始生成归档' if original_report else
        '旧 Run 的原始日志文件' if older_log else
        '旧网页仅保存的部分日志' if (saved_state or {}).get('last_run_logs') else ''
    )
    st.session_state['last_uat_rows'] = original_rows
    st.session_state['last_uat_headers'] = headers
    st.session_state['review_uat_rows'] = rows
    st.session_state['demo_mode'] = is_demo
    st.session_state['review_requirement_ids'] = (
        (saved_state or {}).get('review_requirement_ids')
        or summary.get('requirement_ids', [])
        or list(dict.fromkeys(str(r.get(_get_review_column_names(original_rows).get('requirement_id')) or '')
                              for r in original_rows))
    )
    st.session_state['review_editor_version'] = int(st.session_state.get('review_editor_version', 0)) + 1
    st.session_state['_uat_review_initialized'] = True
    st.session_state['_uat_workspace_suspended'] = False
    st.session_state['_uat_workspace_restored'] = fixed_run_id
    st.session_state['_uat_history_loaded_run'] = fixed_run_id
    st.session_state['last_regenerated_case_id'] = ''
    st.session_state['last_review_status_reset_case_id'] = ''
    st.session_state['show_manual_case_form'] = False
    st.session_state['show_regeneration_panel'] = False
    if manifest:
        actual_model = str(manifest.get('model') or '').strip().lower()
        if actual_model in ('hy4-preview', 'glm-5.3', 'deepseek-v4.1-flash'):
            # The manifest is authoritative; never reuse the new page's model.
            pending_sidebar['uat_generation_model'] = actual_model
            pending_sidebar['uat_llm_backend'] = str(manifest.get('llm_backend') or 'codebuddy_cli')
            actual_version = str(manifest.get('generator_prompt_version') or '').strip().upper()
            if actual_version in ('H0','H1','H2','H3','H4'):
                st.session_state['generator_prompt_version_selector'] = actual_version

    # Persist the selected Run as active so closing/reopening restores THIS one.
    # Original UAT_Final.xlsx remains untouched.
    # Store widget values in a transient handoff, not on instantiated widgets.
    # Persist the target Run's intended state now (without changing UI keys);
    # on rerun the sidebar will display the archived values and save normally.
    if pending_sidebar:
        st.session_state['_uat_history_pending_sidebar'] = pending_sidebar
    state_to_persist = dict(st.session_state)
    state_to_persist.update(pending_sidebar)
    if not _uat_save_workspace(_UAT_PROJECT_ROOT, state_to_persist):
        raise RuntimeError('历史工作台已经读取，但未能保存恢复状态；请检查文件权限。')



def _uat_cancel_for_explicit_history_edit():
    """Stop all UAT generation processes before editing an archived Run.

    This is invoked ONLY by the user's explicit edit-history button, NEVER
    by read-only history selection. Reuse the existing Windows project-scoped
    process killer, which checks the exact ai_main.py / pipeline_worker.py
    command paths, waits for their exit, marks unfinished jobs cancelled, and
    removes only the ACTIVE job pointer (not any historical Run files).

    Never claim that an edit switch succeeded while a generator may still be
    writing to the previous Run. A failed cancellation aborts navigation.
    """
    # It is important to stop the real worker/process tree, NOT merely clear
    # active_pipeline.json; the latter would leave a model writing in the back.
    stopped = _uat_stop_all_generation_tasks(PROJECT_ROOT)
    remaining = _uat_read_active_job(PROJECT_ROOT)
    if remaining and remaining.get('status') in ('starting', 'running'):
        raise RuntimeError('生成进程尚未确认停止，已拒绝切换历史工作台。')
    # Stop any not-yet-launched clean-frame task as well.  This is navigation
    # intent, not a deletion of the preceding Run's Excel, checkpoints or logs.
    for key in ('_uat_pending_pipeline_execute', '_uat_clean_generation_view_ready',
                '_uat_live_generation_config', '_uat_live_generation_started_at',
                '_uat_live_estimate_key', '_uat_live_estimate_range'):
        st.session_state.pop(key, None)
    return stopped


# History mode is a temporary *view/workbench switch*, not a permanent page
# mode.  Store only the return Run ID (never case data or chat memory), under
# the selected historical Run so closing and reopening the browser preserves
# the user's way back.  All case edits remain in their own Run snapshots.
def _uat_history_navigation_file(history_run_id):
    run_id = str(history_run_id or '').strip()
    run_folder = _uat_resolve_run_folder(RUNS_DIR, run_id)
    if run_folder is None:
        return None
    return run_folder / 'uat_chat' / 'history_view_navigation.json'


def _uat_history_return_id(history_run_id):
    """Read the previous Run ID only when this exact history folder owns it."""
    file = _uat_history_navigation_file(history_run_id)
    if file is None or not file.is_file() or file.is_symlink():
        return ''
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
        if (isinstance(data, dict) and data.get('history_run_id') == history_run_id
                and isinstance(data.get('return_run_id'), str)):
            return data['return_run_id']
    except (OSError, ValueError, TypeError):
        pass
    return ''


def _uat_history_record_return_id(history_run_id, return_run_id):
    """Durably store ONLY navigation metadata; no model/chat/case information."""
    file = _uat_history_navigation_file(history_run_id)
    if file is None:
        return
    file.parent.mkdir(parents=True, exist_ok=True)
    from uuid import uuid4
    temp = file.with_name(file.name + '.' + uuid4().hex + '.tmp')
    try:
        temp.write_text(json.dumps({
            'history_run_id': history_run_id,
            'return_run_id': str(return_run_id or ''),
        }, ensure_ascii=False), encoding='utf-8')
        os.replace(temp, file)
    finally:
        temp.unlink(missing_ok=True)


def _uat_exit_history_view():
    """Exit history without deleting its Excel, review edits, chats or logs.

    Restore the workbench that was active before entering history, if its own
    verified Run snapshot still exists; otherwise go back to the upload page.
    Called only by an explicit history exit/dropdown selection, not by F5 or
    collapsing the history expander.
    """
    current_summary = st.session_state.get('last_run_summary') or {}
    if not current_summary.get('_uat_history_selection'):
        return
    history_run_id = str(current_summary.get('run_id') or '')
    # Save all current history edits to THIS Run before changing active scope.
    _uat_checkpoint()
    return_run_id = _uat_history_return_id(history_run_id)
    from src.uat_chat.workspace import read_run_workspace

    prior = None
    if return_run_id == history_run_id:
        # User opened the history view for the already-active original Run.
        # Reuse its current review state, but stop displaying history panels.
        prior = dict(st.session_state)
    elif return_run_id:
        # Enforces verified directory/Run identity and never loads chat history.
        prior = read_run_workspace(PROJECT_ROOT, return_run_id)

    # Clear stale review-widget state so cases cannot leak across workbenches.
    for key in list(st.session_state.keys()):
        if key.startswith(('uat_review_editor_', 'uat_chat_archive_',
                           'uat_readonly_', 'uat_history_original_case_')):
            st.session_state.pop(key, None)

    if prior and isinstance(prior.get('last_run_summary'), dict):
        # Remove the previous Run's data fields before restoring another Run;
        # absent keys in older snapshots must not inherit history values.
        from src.uat_chat.workspace import _FIELDS as workbench_keys
        for key in workbench_keys:
            if key not in _UAT_HISTORY_SIDEBAR_KEYS:
                st.session_state.pop(key, None)
        st.session_state['_uat_original_log_is_complete'] = False
        st.session_state['_uat_original_log_source'] = ''
        # Returning to the original workbench is not another history view.
        original_summary = dict(prior['last_run_summary'])
        original_summary.pop('_uat_history_selection', None)
        original_summary.pop('_uat_history_log_recovered', None)
        pending_sidebar = {k: prior[k] for k in _UAT_HISTORY_SIDEBAR_KEYS
                           if k in prior}
        for key, val in prior.items():
            # Sidebar controls already exist in this rerun, so defer them.
            if key not in _UAT_HISTORY_SIDEBAR_KEYS and key != 'last_run_summary':
                st.session_state[key] = val
        st.session_state['last_run_summary'] = original_summary
        st.session_state['_uat_review_initialized'] = True
        st.session_state['_uat_workspace_suspended'] = False
        st.session_state['_uat_workspace_restored'] = str(original_summary.get('run_id') or '')
        st.session_state['review_editor_version'] = (
            int(st.session_state.get('review_editor_version', 0)) + 1)
        if pending_sidebar:
            st.session_state['_uat_history_pending_sidebar'] = pending_sidebar
        # Write back ONLY into the restored previous Run, re-point active run.
        if pending_sidebar:
            state_for_save = dict(st.session_state)
            state_for_save.update(pending_sidebar)
            _uat_save_workspace(PROJECT_ROOT, state_for_save)
        else:
            _uat_checkpoint()
    else:
        # The previous page had no successfully saved Run, or the previous
        # Run is no longer valid. Do not leave history data visible below.
        from src.uat_chat.workspace import _FIELDS as workbench_keys
        for key in workbench_keys:
            if key not in _UAT_HISTORY_SIDEBAR_KEYS:
                st.session_state.pop(key, None)
        st.session_state.update({
            'demo_mode': False,
            'last_run_summary': None,
            'last_run_logs': [],
            'last_run_status': None,
            'last_uat_rows': [],
            'last_uat_headers': [],
            'review_uat_rows': [],
            'review_requirement_ids': [],
            'review_editor_version': 0,
            '_uat_review_initialized': False,
            '_uat_workspace_suspended': False,
            '_uat_workspace_restored': '',
            '_uat_original_log_is_complete': False,
            '_uat_original_log_source': '',
        })
        _uat_clear_active_workspace(PROJECT_ROOT)

    st.session_state['_uat_history_panel_open'] = False
    st.session_state.pop('_uat_history_selected_changed', None)
    st.session_state.pop('_uat_history_loaded_run', None)
    navigation_file = _uat_history_navigation_file(history_run_id)
    if navigation_file is not None:
        try:
            navigation_file.unlink(missing_ok=True)
        except OSError:
            # A stale exit-navigation hint must not block leaving history.
            pass



def _uat_history_completion_signature(folder):
    """Track immutable completion evidence, including edits outside Streamlit."""
    folder = Path(folder)
    candidates = []
    archive = folder / 'uat_chat'
    if archive.is_dir():
        try:
            candidates.extend(item for item in archive.iterdir()
                              if item.is_file() and not item.is_symlink()
                              and (item.name.startswith('original')
                                   or item.name.startswith('verified_completion')))
        except OSError:
            pass
    for name in ('generation.log', 'pipeline.log', 'pipeline_stdout.log'):
        candidates.append(folder / name)
    signature = []
    for item in candidates:
        try:
            stat = item.stat()
            signature.append((item.name, stat.st_size, stat.st_mtime_ns))
        except OSError:
            continue
    return tuple(sorted(signature))


@st.cache_data(show_spinner=False, max_entries=16)
def _uat_cached_history_completion(folder_name, evidence_signature):
    """Reuse a verified original summary/log; no edit or cross-Run reuse."""
    return _uat_read_saved_generation(Path(folder_name))


def _uat_history_completion(folder):
    return _uat_cached_history_completion(
        str(Path(folder).resolve()), _uat_history_completion_signature(folder))


def _uat_history_preview_payload(record):
    """Read a selected history's ORIGINAL summary, never activate its workspace."""
    run_dir = Path(record.run_dir).resolve()
    if (run_dir.parent != RUNS_DIR.resolve() or run_dir.is_symlink()
            or _uat_verified_folder_id(RUNS_DIR, run_dir) != record.run_id
            or not record.final_excel.is_file()):
        raise RuntimeError('所选历史文件夹或原始 Final Excel 未通过 Run 身份校验。')
    original = _uat_history_completion(run_dir)
    try:
        older_log = (None if original else
                     _uat_read_legacy_generation_log(PROJECT_ROOT, run_dir))
    except (OSError, ValueError, TypeError, RuntimeError):
        older_log = None
    try:
        saved = _uat_read_run_workspace(PROJECT_ROOT, record.run_id)
    except (OSError, ValueError, TypeError, RuntimeError):
        # Old history may lack a saved editable workspace. Its original
        # generation summary and Final Excel remain inspectable.
        saved = None
    if saved is not None and not isinstance(saved, dict):
        saved = None
    saved_summary = (saved or {}).get('last_run_summary')
    if original:
        summary = dict(original['summary'])
    elif (isinstance(saved_summary, dict)
          and not saved_summary.get('_uat_history_reconstructed')
          and saved_summary.get('pipeline_completed')
          and str(saved_summary.get('run_id') or '') == record.run_id):
        summary = dict(saved_summary)
    elif older_log and all(
            any(marker in line for line in older_log['log_lines'])
            for marker in ('Final UAT 数量：', 'Initial UAT 数量：',
                           'Final Requirement Coverage：', '处理 Requirement 数量：')):
        manifest_file = run_dir / 'experiment_config.json'
        input_name = ''
        if manifest_file.is_file():
            try:
                config = json.loads(manifest_file.read_text(encoding='utf-8-sig'))
                if isinstance(config, dict) and str(config.get('run_id') or '') == record.run_id:
                    input_name = str(config.get('input_file_name') or '')
            except (OSError, ValueError, TypeError):
                pass
        summary = build_run_summary(older_log['log_lines'], input_name, 0)
        summary['_uat_history_log_recovered'] = True
    else:
        # Original case count is verifiable even without a saved completion
        # page. Missing historical quality metrics remain UNKNOWN, not zero.
        _, rows = _uat_original_excel_from_verified_path(record.final_excel)
        req_key = _get_review_column_names(rows).get('requirement_id')
        req_ids = list(dict.fromkeys(str(row.get(req_key) or '').strip()
                       for row in rows if req_key and str(row.get(req_key) or '').strip()))
        summary = {
            'pipeline_completed': True, '_uat_history_reconstructed': True,
            'run_id': record.run_id, 'input_file': '历史生成（原文件名未保存）',
            'requirement_count': len(req_ids), 'requirement_ids': req_ids,
            'final_test_case_count': len(rows),
            'run_output_dir': str(run_dir.relative_to(PROJECT_ROOT)),
            'final_excel_file': str(record.final_excel.relative_to(PROJECT_ROOT)),
        }
    if str(summary.get('run_id') or '') not in ('', record.run_id):
        raise RuntimeError('原始生成摘要的 Run ID 与选择项不一致，已阻止跨 Run 读取。')
    summary['run_id'] = record.run_id
    summary['pipeline_completed'] = True
    summary['_uat_history_selection'] = True
    summary['run_output_dir'] = str(run_dir.relative_to(PROJECT_ROOT))
    summary['final_excel_file'] = str(record.final_excel.relative_to(PROJECT_ROOT))
    original_initial = run_dir / 'UAT_Initial.xlsx'
    summary['initial_excel_file'] = (str(original_initial.relative_to(PROJECT_ROOT))
                                     if original_initial.is_file() else '')
    return summary


def _uat_render_failed_history_details(record):
    """失败/未生成 Final 的 Run：只读展示错误与已保存产物，绝不调用模型。"""
    run_dir = Path(record.run_dir)
    st.markdown(ui_t('### ❌ 这次 Run 未生成 Final（失败记录 · 只读）'))
    st.caption(ui_t(f'Run ID：{record.run_id}　·　文件夹：{run_dir.name}　·　'
               f'时间：{record.generated_at:%Y-%m-%d %H:%M:%S}'))
    _uat_render_failure_reason({'run_id': record.run_id})

    artifacts = [
        ('需求提取', 'Requirements_Base.json'),
        ('语义增强', 'Requirements_Enhanced.json'),
        ('生成计划', 'generation_plan.json'),
        ('银行场景规划', 'bank_v1/scenario_plan.json'),
        ('需求缺口分析', 'bank_v1/requirement_gaps_v2.json'),
        ('AC 归属', 'bank_v1/ac_ref.json'),
        ('生成指标', 'generation_metrics.json'),
    ]
    present = [(label, name) for label, name in artifacts
               if (run_dir / name).is_file()]
    with st.expander(ui_t(f'📁 这次 Run 已保存的产物（{len(present)} 项，只读）'), expanded=False):
        if present:
            for label, name in present:
                st.write('✅ ' + label + '：' + name)
        else:
            st.info(ui_t('该 Run 目录中没有可展示的中间产物。'))
        batch_dir = run_dir / 'generation_batches'
        if batch_dir.is_dir() and not batch_dir.is_symlink():
            st.markdown(ui_t('##### 生成批次'))
            for path in sorted(batch_dir.glob('*.json')):
                st.caption(f'{path.name}')
                try:
                    payload = json.loads(path.read_text(encoding='utf-8'))
                except (OSError, ValueError, UnicodeError):
                    st.caption(ui_t('（无法解析，原文件未修改）'))
                    continue
                if isinstance(payload, dict):
                    st.write(ui_t('状态：'), payload.get('status', ''),
                             ui_t('　需求：'), '、'.join(payload.get('requirement_ids') or []))


def _uat_render_readonly_history_details(record):
    """Place an independently selected historical Run immediately under picker."""
    try:
        if not getattr(record, 'has_final_excel', True):
            # 失败/未生成 Final 的 Run：只回看本地文件，不调用任何模型。
            _uat_render_failed_history_details(record)
            return
        summary = _uat_history_preview_payload(record)
        render_last_run_summary(summary_override=summary)
        _render_selected_history_original_cases(selected_record=record)
        # Read the chosen Run's own dialogue and operation audit without
        # switching the currently active Run or invoking any model.
        chat_db = Path(record.run_dir) / 'uat_chat' / 'chat_history.db'
        if chat_db.is_file() and not chat_db.is_symlink():
            with st.expander(ui_t('📜 本次历史 Run 的 AI 问答和操作记录（只读）'), expanded=False):
                try:
                    db_info = chat_db.stat()
                    messages, events = _uat_cached_readonly_chat(
                        str(record.run_dir), db_info.st_size, db_info.st_mtime_ns)
                    st.caption(ui_t(f'固定 Run ID：{record.run_id} · 不读取当前生成中的其他 Run'))
                    if messages:
                        st.write(ui_t('**历史问答（最近 100 条）**'))
                        for item in messages[-100:]:
                            st.write(('🧑 ' if item.get('role') == 'user' else '🤖 ')
                                     + str(item.get('content') or ''))
                            st.caption(str(item.get('created_at') or ''))
                    else:
                        st.info(ui_t('这次 Run 还没有历史问答。'))
                    if events:
                        st.write(ui_t('**操作记录（最近 100 条）**'))
                        _uat_ui_wrapped_readonly_table(events, height=320)
                    st.download_button(
                        ui_t('⬇️ 下载这次 Run 的历史问答与操作记录 JSON'),
                        data=json.dumps({'run_id': record.run_id, 'messages': messages,
                                         'events': events}, ensure_ascii=False, indent=2).encode('utf-8'),
                        file_name=f'{record.run_id}_chat_readonly_history.json',
                        mime='application/json', key='uat_history_chat_archive_' + record.run_id,
                        on_click='ignore')
                except (OSError, ValueError, TypeError, RuntimeError) as chat_error:
                    st.warning(('Historical chat cannot pass identity verification yet; the original chat database was not modified: '
                                if st.session_state.get("ui_language") == "English" else
                                '本次历史对话尚不能通过身份校验，原有聊天数据库未被修改：') + str(chat_error))
        with st.expander(ui_t('⬇️ 这次历史 Run 的原始 Excel 下载'), expanded=False):
            initial_file = Path(record.run_dir) / 'UAT_Initial.xlsx'
            _en_dl = st.session_state.get("ui_language") == "English"
            for path, label, widget_suffix in (
                    (initial_file, ('Download original Initial UAT Excel' if _en_dl
                                    else '下载原始 Initial UAT Excel'), 'initial'),
                    (record.final_excel, ('Download original Final UAT Excel' if _en_dl
                                          else '下载原始 Final UAT Excel'), 'final')):
                if path is not None and path.is_file() and not path.is_symlink():
                    if widget_suffix == 'final':
                        _final_ok, _final_reason = (
                            _uat_final_download_eligibility(
                                record.run_dir, path))
                        if not _final_ok:
                            st.warning(
                                ('Final Excel is not offered as a normal deliverable: '
                                 if st.session_state.get("ui_language") == "English" else
                                 'Final Excel 不作为正常交付提供：')
                                + _final_reason
                                + ('. You can still view this Run’s logs, error status and audit information.'
                                   if st.session_state.get("ui_language") == "English" else
                                   '。仍可查看该 Run 的日志、错误状态和审计信息。'))
                            continue
                    st.download_button(
                        label, data=_uat_cached_original_download(
                            str(path), path.stat().st_size, path.stat().st_mtime_ns),
                        file_name=path.name,
                        mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        key=f'uat_history_raw_{widget_suffix}_{record.run_id}',
                        on_click='ignore')
    except (OSError, ValueError, TypeError, RuntimeError, KeyError) as exc:
        st.error(('Failed to read the selected historical Run details: '
                  if st.session_state.get("ui_language") == "English" else
                  '读取所选历史 Run 详情失败：') + str(exc))


def _uat_cached_history_index():
    """Cache read-only Run indexing; directory renames invalidate immediately.

    This caches neither editable cases nor chat state. Every selected Run still
    undergoes the existing immutable Run-ID and original-Excel validations.
    """
    from src.uat_chat.archive import list_all_runs, list_duplicate_run_ids
    try:
        folder_names = tuple(sorted(
            item.name for item in RUNS_DIR.iterdir()
            if item.is_dir() and not item.is_symlink()
        ))
    except OSError:
        folder_names = ()
    cache = st.session_state.get('_uat_history_index_cache')
    current_time = time.monotonic()
    if (isinstance(cache, dict)
            and cache.get('folder_names') == folder_names
            and current_time - cache.get('checked_at', 0) < 60):
        return cache['records'], cache['duplicates']
    # 下拉框列出全部生成记录（含失败/未生成 Final 的 Run），便于回看错误；
    # 纯本地读取，不调用任何模型。
    records = list_all_runs(RUNS_DIR, limit=40)
    duplicates = list_duplicate_run_ids(RUNS_DIR)
    st.session_state['_uat_history_index_cache'] = {
        'folder_names': folder_names,
        'checked_at': current_time,
        'records': records,
        'duplicates': duplicates,
    }
    return records, duplicates


@st.cache_data(show_spinner=False, max_entries=24)
def _uat_final_download_eligibility(run_dir, final_path):
    """Return (eligible, reason) for normal Final Excel download.

    File existence alone is never sufficient.  This is a delivery-integrity
    gate, not a new business or Final Gate rule.
    """
    try:
        run_dir = Path(run_dir).resolve(strict=True)
        final_path = Path(final_path)
        if final_path.is_symlink():
            return False, "FINAL_PATH_IS_SYMLINK"
        final_path = final_path.resolve(strict=True)
    except (OSError, ValueError, TypeError):
        return False, "FINAL_PATH_INVALID"
    if final_path.parent != run_dir:
        return False, "FINAL_PATH_OUTSIDE_RUN"
    if final_path.name != "UAT_Final.xlsx":
        return False, "FINAL_FILENAME_NOT_CANONICAL"

    # The immutable manifest Run ID is authoritative; the Windows folder name
    # may legitimately differ after a user rename.  Never compare to dir name.
    verified_run_id = _uat_verified_folder_id(RUNS_DIR, run_dir)
    if not verified_run_id:
        return False, "FINAL_RUN_IDENTITY_UNVERIFIED"

    status_path = run_dir / "final_pipeline_status.json"
    if status_path.is_symlink() or not status_path.is_file():
        return False, "FINAL_STATUS_MISSING"
    try:
        status = json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError, TypeError):
        return False, "FINAL_STATUS_UNREADABLE"
    if not isinstance(status, dict):
        return False, "FINAL_STATUS_INVALID"
    if str(status.get("run_id") or "") != verified_run_id:
        return False, "FINAL_STATUS_RUN_ID_MISMATCH"
    if status.get("pipeline_completed") is not True:
        return False, "PIPELINE_NOT_COMPLETED"
    pipeline_status = str(
        status.get("pipeline_status") or status.get("gate_status") or "").upper()
    if pipeline_status in {"EXECUTION_FAILED", "TECHNICAL_FAILURE"}:
        return False, "PIPELINE_TECHNICAL_FAILURE"

    manifest_path = run_dir / "excel_baseline_manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        return False, "BASELINE_MANIFEST_MISSING"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError, TypeError):
        return False, "BASELINE_MANIFEST_UNREADABLE"
    if not isinstance(manifest, dict):
        return False, "BASELINE_MANIFEST_INVALID"
    if str(manifest.get("run_id") or "") != verified_run_id:
        return False, "BASELINE_MANIFEST_RUN_ID_MISMATCH"
    final_meta = manifest.get("final")
    if not isinstance(final_meta, dict):
        return False, "BASELINE_MANIFEST_FINAL_MISSING"
    if str(final_meta.get("file") or "") != final_path.name:
        return False, "BASELINE_MANIFEST_FILE_MISMATCH"
    expected_sha = str(final_meta.get("sha256") or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
        return False, "BASELINE_MANIFEST_SHA_INVALID"
    try:
        actual_sha = hashlib.sha256(final_path.read_bytes()).hexdigest()
    except OSError:
        return False, "FINAL_EXCEL_UNREADABLE"
    if actual_sha != expected_sha:
        return False, "BASELINE_MANIFEST_SHA_MISMATCH"
    return True, "ELIGIBLE"


@st.cache_data(show_spinner=False, max_entries=24)
def _uat_cached_original_excel(excel_file, file_size, modified_ns):
    """Read an original Excel only once per exact file version and path.

    Cached by (path, size, mtime) so an unchanged historical Excel is parsed
    once, while any file change or a different Run invalidates it.
    """
    return load_uat_excel_for_display(Path(excel_file))


def _uat_original_excel_from_verified_path(excel_file):
    file_info = Path(excel_file).stat()
    return _uat_cached_original_excel(
        str(excel_file), file_info.st_size, file_info.st_mtime_ns)


@st.cache_data(show_spinner=False, max_entries=24)
def _uat_cached_original_download(file_name, file_size, modified_ns):
    """Cache immutable download payloads without changing the source file."""
    return Path(file_name).read_bytes()


@st.cache_data(show_spinner=False, max_entries=24)
def _uat_cached_readonly_chat(run_folder, db_size, db_modified_ns):
    """The history pane only reads, never replays or mutates chat memory."""
    from src.uat_chat import memory as history_memory
    return (history_memory.list_messages(Path(run_folder)),
            history_memory.list_events(Path(run_folder), limit=100))


def _uat_running_run_id(job):
    """从后台任务日志/任务配置里取出正在生成的 Run ID；取不到就返回空。"""
    if not isinstance(job, dict) or job.get('status') not in ('starting', 'running'):
        return ''
    declared = _uat_valid_run_id(job.get('run_id'))
    if declared:
        return declared
    try:
        lines = _uat_read_job_lines(job)
    except (OSError, ValueError, TypeError):
        return ''
    return _uat_run_id_from_log_lines(lines, limit=300)


def _render_historical_uat_cases_and_chats():
    """One persistent picker: preview history below it without leaving the live Run.

    An explicit button can still open the selected Run's editable workbench.
    Duplicate-ID entries remain diagnostic-only and never load another Run.
    """
    current_summary = st.session_state.get('last_run_summary') or {}
    has_historical_workbench = bool(current_summary.get('_uat_history_selection'))
    # Keep the history selector visible after choosing a Run, including a
    # duplicate-ID diagnostic entry. A rerun or restored session must not
    # collapse the selector while its choice is still active.
    picker_value = st.session_state.get('uat_chat_history_run_picker', '不查看历史 Run')
    has_picker_selection = (isinstance(picker_value, str)
                            and picker_value != '不查看历史 Run')
    # Only two user actions may collapse this section:
    #   1) choosing “不查看历史 Run” in the picker;
    #   2) clicking “收起历史记录”.
    # Everything else (upload, save, start generation, ordinary reruns) keeps
    # the panel exactly as the user left it. Both actions are fragment-local:
    # no st.rerun() and no full-page refresh.
    _picker_changed = bool(st.session_state.pop('_uat_history_selected_changed', False))
    _user_collapsed = bool(st.session_state.get('_uat_history_user_collapsed', False))
    # Selection keeps the picker visible, unless the user explicitly collapsed it.
    keep_picker_open = has_historical_workbench or has_picker_selection
    if _user_collapsed:
        keep_picker_open = False
    if '_uat_history_panel_open' not in st.session_state:
        st.session_state['_uat_history_panel_open'] = keep_picker_open
    if has_historical_workbench:
        # The editable historical workbench lives in this section; never hide it.
        st.session_state['_uat_history_panel_open'] = True
        st.session_state['_uat_history_user_collapsed'] = False
    elif _picker_changed:
        if has_picker_selection:
            st.session_state['_uat_history_panel_open'] = True
            st.session_state['_uat_history_user_collapsed'] = False
        else:
            st.session_state['_uat_history_panel_open'] = False
            st.session_state['_uat_history_user_collapsed'] = True
            # “不查看历史 Run” is an explicit deselection: do not restore the
            # previous Run automatically the next time the panel is expanded.
            st.session_state.pop('_uat_history_last_selection', None)
    elif keep_picker_open:
        st.session_state['_uat_history_panel_open'] = True

    _history_is_open = bool(st.session_state.get('_uat_history_panel_open', False))
    if _history_is_open:
        if has_historical_workbench or has_picker_selection:
            # A selected Run keeps the original heading; the explicit
            # “收起历史记录” control collapses only this fragment, never the page.
            st.markdown(ui_t('#### 📚 历史生成案例、AI 问答与操作记录（可继续交流）'))
            if not has_historical_workbench and st.button(
                ui_t('▾ 收起历史记录'),
                key='uat_history_collapse_button',
                help=ui_t('只收起本区块；不刷新页面、不删除任何 Run、案例或 AI 对话。'),
            ):
                st.session_state['_uat_history_panel_open'] = False
                st.session_state['_uat_history_user_collapsed'] = True
        else:
            # Original manual control when no history Run is selected.
            if st.button(
                ui_t('▾ 📚 历史 Run｜原始案例、AI 聊天与操作记录'),
                key='uat_history_panel_collapse', use_container_width=True,
                help=ui_t('单击展开或收起历史记录；不删除任何 Run、案例或 AI 对话。'),
            ):
                st.session_state['_uat_history_panel_open'] = False
                st.session_state['_uat_history_user_collapsed'] = True
    else:
        if st.button(
            ui_t('▸ 📚 历史 Run｜原始案例、AI 聊天与操作记录'),
            key='uat_history_panel_expand', use_container_width=True,
            help=ui_t('单击展开历史记录；不删除任何 Run、案例或 AI 对话。'),
        ):
            st.session_state['_uat_history_panel_open'] = True
            st.session_state['_uat_history_user_collapsed'] = False
        return
    with st.container(border=True):
        records, duplicates = _uat_cached_history_index()
        if not records and not duplicates:
            # A stale/empty index cache must never hide a real history list.
            # Re-scan once by folder set before showing the empty state.
            st.session_state.pop('_uat_history_index_cache', None)
            records, duplicates = _uat_cached_history_index()
        # 正在生成的那个 Run 还不是“历史”：从下拉框排除，避免默认选中它
        # 把历史预览挤掉，看起来像“生成期间看不了历史”。
        _running_run_id = _uat_running_run_id(_uat_read_active_job(PROJECT_ROOT))
        _picker_now = st.session_state.get('uat_chat_history_run_picker')
        if _running_run_id and _picker_now != _running_run_id:
            # 未选中它时从列表隐藏；已选中则保留，绝不打断用户正在看的历史。
            records = [item for item in records if item.run_id != _running_run_id]
        # Canonical runs stay unique. A copied folder with a duplicate Run ID
        # appears ONLY as a selectable diagnostic row, never as another history
        # Run or a source for AI/Review/workbench restoration.
        lookup = {record.run_id: record for record in records}
        duplicate_lookup = {
            '__uat_duplicate__:' + item.run_id + ':' + item.duplicate_folder.name: item
            for item in duplicates
        }
        if not records and not duplicates:
            # Use a visible notice, not a caption: compact mode hides captions.
            st.info(ui_t('暂未找到已成功生成并保留 Final Excel 的历史 Run。')
                    if st.session_state.get('ui_language') == '中文' else
                    'No history records available.')
            return
        current = st.session_state.get('last_run_summary') or {}
        current_id = str(current.get('run_id') or '') if current.get('pipeline_completed') else ''

        # Put diagnostic-only copies next to their retained original, so it is
        # obvious which folder was renamed and which folder remains canonical.
        diagnostic_by_id = {}
        for token, item in duplicate_lookup.items():
            diagnostic_by_id.setdefault(item.run_id, []).append(token)
        picker_options = ['不查看历史 Run']
        for rid in lookup:
            picker_options.append(rid)
            picker_options.extend(diagnostic_by_id.pop(rid, []))
        for tokens in diagnostic_by_id.values():
            picker_options.extend(tokens)

        def _history_picker_label(option):
            _en = st.session_state.get("ui_language", "中文") == "English"
            if option == '不查看历史 Run':
                return 'Not viewing history' if _en else option
            if option in duplicate_lookup:
                conflict = duplicate_lookup[option]
                # Use the immutable ID's generation time, NOT the Windows
                # directory's last-modified time (which changes after copying).
                match = re.search(r'(?<!\d)(20\d{6}_\d{6})(?!\d)', conflict.run_id)
                try:
                    created = (datetime.strptime(match.group(1), '%Y%m%d_%H%M%S')
                               if match else datetime.fromtimestamp(conflict.duplicate_folder.stat().st_mtime))
                except (OSError, ValueError):
                    created = datetime.fromtimestamp(0)
                _dup_suffix = ('  ·  ⚠️ Duplicate ID (view conflict only)' if _en
                               else '  ·  ⚠️ 重复ID（仅查看冲突）')
                return (f'{created:%Y-%m-%d %H:%M}  ·  '
                        f'{conflict.duplicate_folder.name}  ·  Run ID: {conflict.run_id}'
                        + _dup_suffix)
            record = lookup[option]
            _suffix = '' if getattr(record, 'has_final_excel', True) else (
                '  ·  ❌ Failed (no Final generated)' if _en else '  ·  ❌ 失败（未生成 Final）')
            _chat_suffix = ('  ·  Has AI history' if record.has_chat_history
                            else '  ·  No AI history') if _en else (
                '  ·  有 AI 历史' if record.has_chat_history else '  ·  无 AI 历史')
            return (f'{record.generated_at:%Y-%m-%d %H:%M}  ·  '
                    f'{record.run_dir.name}  ·  Run ID: {record.run_id}'
                    + _chat_suffix + _suffix)

        # 历史选择是“粘性”的：普通操作（上传/保存/删除/开始生成）都不清空它。
        _last_selection = str(st.session_state.get('_uat_history_last_selection') or '')
        if (st.session_state.get('uat_chat_history_run_picker') in (None, '不查看历史 Run')
                and _last_selection in lookup
                and bool(st.session_state.get('_uat_history_panel_open', False))):
            st.session_state['uat_chat_history_run_picker'] = _last_selection

        # A browser session can still hold an older widget value (a translated
        # display label, or a Run no longer in this list). Streamlit would then
        # fail to resolve the selectbox index and the whole History panel would
        # not open. Repair the stored value BEFORE the widget is created.
        _picker_state = st.session_state.get('uat_chat_history_run_picker')
        if _picker_state is not None and _picker_state not in picker_options:
            _state_fixed = None
            for _option in picker_options:
                try:
                    if _history_picker_label(_option) == _picker_state:
                        _state_fixed = _option
                        break
                except (KeyError, ValueError, TypeError):
                    continue
            st.session_state['uat_chat_history_run_picker'] = (
                _state_fixed if _state_fixed is not None
                else '不查看历史 Run')
        # Preserve the original Run identity in the selectbox value. Only its
        # display changes when the directory is renamed in Windows or the UI.
        default_run = current_id if has_historical_workbench and current_id in lookup else '不查看历史 Run'
        selected = st.selectbox(
            '选择一次历史生成（最近20次；重复文件夹仅供查看冲突）'
            if st.session_state.get('ui_language') == '中文' else
            'Select a historical run (latest 20; duplicate folders are conflict-only)',
            picker_options,
            index=picker_options.index(default_run),
            format_func=_history_picker_label,
            key='uat_chat_history_run_picker',
            on_change=lambda: st.session_state.__setitem__('_uat_history_selected_changed', True),
        )
        if selected != '不查看历史 Run':
            st.session_state['_uat_history_last_selection'] = str(selected)
        st.caption(ui_t('选中历史 Run 后，下方立即展示其原始生成摘要和案例；只有点击“切换到完整可编辑工作台”才会改变当前工作台。重复 ID 只显示冲突信息。'))
        st.session_state.pop('_uat_history_selected_changed', None)
        if selected == '不查看历史 Run':
            if has_historical_workbench:
                _uat_exit_history_view()
                st.rerun()
            # Always show a readable state instead of leaving the box empty:
            # compact mode hides captions, so a plain hint would disappear.
            st.info('请选择一个历史 Run 以查看详情。'
                    if st.session_state.get('ui_language') == '中文' else
                    'Select a historical run to view its details.')
            return
        if selected in duplicate_lookup:
            conflict = duplicate_lookup[selected]
            st.warning(
                ui_t(f'⚠️ 当前选中的是重复文件夹「{conflict.duplicate_folder.name}」。'
                f'它与已保留的历史文件夹「{conflict.original_folder.name}」'
                f'共用原始 Run ID「{conflict.run_id}」。'
                f'保留为历史记录的是「{conflict.original_folder.name}」；'
                f'「{conflict.duplicate_folder.name}」没有生成第二条历史记录。'
                '两份 Windows 文件夹均未被删除或修改。')
            )
            st.info(ui_t('这只是重复 ID 检查项，不能作为独立 Run 打开或修改；为避免显示其他 Run 的数据，下方历史详情已隐藏。请选择保留的历史 Run 查看完整内容。'))
            return 'duplicate'
        if has_historical_workbench and st.button(
            ui_t('🚪 退出历史查看 / 返回之前的工作台'),
            key='uat_history_exit_button',
            help=ui_t('保留历史 Run 的所有修改、聊天与文件，只隐藏历史页面并恢复进入前的工作台。'),
        ):
            _uat_exit_history_view()
            st.rerun()
        record = lookup[selected]
        with st.expander(ui_t("✏️ 文件夹重命名及管理 / Folder management"), expanded=False):
        # Rename the REAL Windows folder. Run ID, experiment manifest, chats,
            # Excel and evaluation results retain their original identity/data.
            rename_key = 'uat_history_folder_rename_' + selected
            synced_key = '_uat_history_folder_synced_' + selected
            if st.session_state.get(synced_key) != record.run_dir.name:
                st.session_state[rename_key] = record.run_dir.name
                st.session_state[synced_key] = record.run_dir.name
            new_folder_name = st.text_input(
                ui_t('重命名历史文件夹（保存后 Windows 文件夹会同步改名，原始 Run ID 不变）'),
                key=rename_key,
                help=ui_t(f'固定 Run ID：{selected}。不要通过复制文件夹制造新 Run ID。')
            )
            if st.button(ui_t('💾 保存 Windows 文件夹名称'),
                         key='uat_history_save_folder_name_' + selected):
                job = _uat_read_active_job(PROJECT_ROOT)
                if job and job.get('status') in ('starting', 'running'):
                    st.error(ui_t('后台生成正在运行，为避免文件占用或写入失败，暂不允许重命名。'))
                else:
                    try:
                        changed = _uat_rename_history_run_folder(
                            PROJECT_ROOT, selected, new_folder_name)
                        _uat_refresh_workbench_paths(PROJECT_ROOT, st.session_state)
                        # The text_input has already been instantiated this
                        # rerun: schedule its updated value for the NEXT rerun.
                        st.session_state[synced_key] = None
                        st.session_state['_uat_history_folder_notice'] = (
                            f'✅ Windows 文件夹已重命名为「{changed.name}」。'
                            f'原始 Run ID 仍为「{selected}」，历史结果没有改变。')
                        # Folder names are part of the index cache signature.
                        # Preserve the currently selected immutable Run ID.
                        st.session_state.pop('_uat_history_index_cache', None)
                        if has_historical_workbench:
                            st.rerun()
                        else:
                            st.rerun(scope='fragment')
                    except (OSError, ValueError) as exc:
                        st.error(('Unable to rename the folder: '
                                  if st.session_state.get("ui_language") == "English" else
                                  '无法重命名文件夹：') + str(exc))
            folder_notice = st.session_state.pop('_uat_history_folder_notice', None)
            if folder_notice:
                st.success(folder_notice)
        # Selecting a history entry is a READ-ONLY preview. It must NOT
        # overwrite/hide any current generation's progress or success/failure
        # summary, and must work while a background generation is running.
        selected_is_active_history = (has_historical_workbench
                                      and str(current_id) == str(selected))
        if not selected_is_active_history:
            st.caption(ui_t('选择后直接在下方展开该 Run 的原始生成详情；上方正在生成或已结束的结果不受影响。'))
            _uat_render_readonly_history_details(record)
            # Preview is always read-only and fragment-local.  Editing is an
            # EXPLICIT irreversible navigation action: cancel every previous
            # project-owned generation, then restore exactly this Run and
            # rebind the floating assistant to its verified manifest.
            job = _uat_read_active_job(PROJECT_ROOT)
            is_generating = bool(job and job.get('status') in ('starting', 'running'))
            _edit_help = (
                'Generation is in progress; history is read-only until the task finishes.'
                if is_generating else
                ('End this project’s current generation task and its child processes, keep existing history files, '
                 'and open the selected Run’s full workbench and dedicated AI Chat.'))
            _edit_help = _edit_help if st.session_state.get("ui_language") == "English" else (
                '生成任务正在运行，历史记录仅可查看，暂不可修改。'
                if is_generating else
                '立即结束本项目当前生成任务及其子进程，保留已有历史文件，'
                '打开选中 Run 的完整工作台和专属 AI Chat。')
            if st.button(ui_t('✏️ 修改历史｜切换到此 Run 的完整可编辑工作台'),
                         key='uat_history_open_'+selected,
                         disabled=is_generating,
                         help=_edit_help):
                previous_run_id = (str(current_id or '')
                                   if not has_historical_workbench else
                                   _uat_history_return_id(current_id))
                try:
                    # Validate target identity BEFORE stopping any job; a
                    # damaged/duplicated Run must not trigger cancellation.
                    if (_uat_verified_folder_id(RUNS_DIR, record.run_dir.resolve())
                            != record.run_id or not record.final_excel.is_file()):
                        raise RuntimeError('目标历史 Run 的身份或 Final Excel 无法核实。')
                    _uat_cancel_for_explicit_history_edit()
                    _restore_selected_history_run(record)
                    _uat_history_record_return_id(selected, previous_run_id)
                    st.session_state['_uat_history_panel_open'] = True
                    st.session_state['_uat_history_user_collapsed'] = False
                except (OSError, RuntimeError, ValueError, TypeError) as exc:
                    st.error(('Unable to switch to the historical workbench (no other Run will be misused): '
                              if st.session_state.get("ui_language") == "English" else
                              '无法切换历史工作台（不会误用其他 Run）：') + str(exc))
                else:
                    # One necessary FULL rerun to rebind sidebar and editor;
                    # ordinary history preview still reruns only its fragment.
                    st.rerun()
            if is_generating:
                st.caption(
                    'Generation is in progress. History is read-only until the task finishes.'
                    if st.session_state.get("ui_language") == "English" else
                    '生成任务正在运行，历史记录仅可查看，暂不可修改。')
            return 'preview'
        # If the user explicitly opened this Run for full editing, render
        # the complete editable results/workbench/chat BELOW the selector.
        st.success(ui_t(f'✅ 当前完整可编辑工作台：Run {selected}。历史选择框会持续保留在本摘要上方。'))
        from src.uat_chat.workspace import is_legacy_manual_run
        if not record.has_manifest or is_legacy_manual_run(record.run_dir):
            st.warning(ui_t('旧版历史 Run：仅能恢复本目录内可验证的 Test Case 和人工审核内容；不能借用其他 Run 的 AI 记忆。'))
        elif record.has_chat_history:
            st.caption(ui_t('这次 Run 的独立聊天记录保留在其自己的 uat_chat/chat_history.db 中。'))
        _uat_render_current_run_results()
        return 'active_history'


def _render_selected_history_original_cases(selected_record=None):
    """Always show the original, unedited cases of a selected historical Run.

    Unlike the history picker, this preview is NOT inside an expander: a
    Streamlit rerun or a collapsed picker cannot hide the original result.
    The Excel is read afresh from the selected Run only. No writes, AI, or
    shared/global case memory are involved.
    """
    if selected_record is None:
        summary = st.session_state.get('last_run_summary') or {}
        if not summary.get('_uat_history_selection'):
            return
        run_id = str(summary.get('run_id') or '').strip()
    else:
        run_id = str(selected_record.run_id or '').strip()
    if not run_id:
        return
    from src.uat_chat.archive import _final_excel
    run_dir = _uat_resolve_run_folder(RUNS_DIR, run_id)
    if (selected_record is not None and run_dir is not None
            and run_dir.resolve() != selected_record.run_dir.resolve()):
        st.warning(ui_t('所选历史 Run 的保留文件夹已变化，已拒绝读取其他 Run。'))
        return
    if (run_dir is None or run_dir.parent != RUNS_DIR.resolve()
            or not run_dir.is_dir() or run_dir.is_symlink()
            or _uat_verified_folder_id(RUNS_DIR, run_dir) != run_id):
        st.warning(ui_t('历史 Run 的路径校验未通过或已被移走，已停止展示原始案例。'))
        return
    try:
        source = _final_excel(run_dir)
        if not source or not source.is_file() or source.is_symlink():
            st.warning(ui_t('这次历史 Run 的原始 Final Excel 已不存在。'))
            return
        _, cases = _uat_original_excel_from_verified_path(source)
        if not cases:
            st.info(ui_t('原始 Final Excel 中没有可展示的 Test Case。'))
            return
        # 只保留一份完整预览：直接读原始 UAT_Final.xlsx。
        # 旧的“已保存的审核 Case”预览内容可能不全，已按业务要求移除。
        st.markdown(ui_t('### 本次原始成功生成的 Test Case（完整字段预览）'))
        st.caption(ui_t(f'来自 Run：{run_id} · 原始 UAT_Final.xlsx（只读；人工修改不会改变这里的内容）'
                   '　·　关联需求原文与验收条件来自本 Run 的归属记录，仅用于查看，不写入 Excel'))
        try:
            _preview_rows = _uat_bank_enrich_cases_with_ac(run_dir, run_id, cases)
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            _preview_rows = cases
        _uat_ui_wrapped_readonly_table(_preview_rows, height=460)

        # 原始预览之后，单独一个框列出“人工审核通过”的案例：
        # 审核状态=已确认，或该案例至少有一条 AC 被人工点过“确认关联”。
        # 只读：读取本 Run 的 workspace 快照与 AC 审核记录，不回写任何原始文件。
        if selected_record is not None:
            try:
                saved_rows = _uat_history_saved_review_rows(run_dir, run_id)
                saved_error = ''
            except (OSError, ValueError, TypeError, RuntimeError) as saved_exc:
                saved_rows, saved_error = [], str(saved_exc)
            ac_decisions = _uat_history_ac_decisions(run_dir)
            names = _get_review_column_names(saved_rows) if saved_rows else {}
            case_key = names.get('case_id') or 'Test Case ID'
            status_key = names.get('review_status') or '审核状态'
            reviewed_rows = []
            for row in saved_rows:
                case_id = str(row.get(case_key) or row.get('test_case_id') or '').strip()
                decision = ac_decisions.get(case_id) or {}
                status = str(row.get(status_key) or row.get('Review Status') or '').strip()
                if status != '已确认' and not decision.get('confirmed'):
                    continue
                enriched = dict(row)
                enriched['已确认 AC'] = '、'.join(decision.get('confirmed') or []) or '—'
                if decision.get('rejected'):
                    enriched['已否决 AC'] = '、'.join(decision['rejected'])
                reviewed_rows.append(enriched)
            with st.expander(
                    ui_t(f'✅ 已保存的审核案例（人工审核通过 {len(reviewed_rows)} 条）'),
                    expanded=False):
                if saved_error:
                    st.warning('已保存的审核工作台暂不可用：' + saved_error)
                elif reviewed_rows:
                    st.caption(ui_t(f'来自 Run：{run_id} · 审核状态为「已确认」，'
                               '或该案例有 AC 被人工点过「确认关联」；'
                               '原始 Final Excel 未被修改。红字 = 相比原始生成内容被人工改过的地方。'))
                    _uat_ui_review_diff_table(reviewed_rows, cases, height=320)
                else:
                    st.info(ui_t('这次 Run 还没有人工审核通过的案例。'))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        st.warning('原始 Test Case 预览暂不可用：' + str(exc))


def _uat_history_ac_decisions(run_dir):
    """case_id -> {'confirmed': [...], 'rejected': [...]}，来自 AC 审核记录。"""
    path = Path(run_dir) / 'bank_v1' / 'human_evidence_review.json'
    result: dict[str, dict] = {}
    if not path.is_file() or path.is_symlink():
        return result
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return result
    for entry in (payload.get('decisions') or []):
        if not isinstance(entry, dict):
            continue
        case_id = str(entry.get('case_id') or '').strip()
        if not case_id:
            continue
        bucket = result.setdefault(case_id, {'confirmed': [], 'rejected': []})
        label = str(entry.get('ac_source_label') or '').strip()
        decision = str(entry.get('decision') or '')
        if decision == 'CONFIRMED' and label:
            bucket['confirmed'].append(label)
        elif decision == 'REJECTED' and label:
            bucket['rejected'].append(label)
    return result


def _uat_history_saved_review_rows(run_dir, run_id):
    """只读取本 Run 已保存的审核工作台行（workspace 快照），不写任何文件。"""
    folder = Path(run_dir)
    path = folder / 'uat_chat' / 'workspace_state.json'
    if not path.is_file() or path.is_symlink():
        return []
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError) as exc:
        raise ValueError('已保存的审核工作台无法解析。') from exc
    from src.uat_chat import workspace as _uat_workspace
    if (not isinstance(payload, dict)
            or payload.get('schema') != _uat_workspace._SCHEMA
            or str(payload.get('run_id')) != str(run_id)):
        raise ValueError('已保存的审核工作台不属于这条 Run，已拒绝读取。')
    state = payload.get('state') or {}
    rows = state.get('review_uat_rows') or []
    if not isinstance(rows, list):
        return []
    return [dict(row) for row in rows if isinstance(row, dict)]


def _uat_detach_previous_run_for_new_upload():
    """A NEW upload prepares a clean page; it never deletes old Run data.

    The previous implementation only exited history if the Run carried the
    _uat_history_selection flag. A restored *normal* workbench has no such
    flag, so its cases/summary incorrectly remained below the new uploader.
    Checkpoint any currently displayed Run, then detach ALL old result fields.
    Only called by the uploader's on_change event for a non-empty upload.
    """
    # Keep the history panel's visible state across a new Requirement upload:
    # an explicitly collapsed panel stays collapsed, an open one stays open.
    if '_uat_history_panel_open' in st.session_state:
        history_panel_was_open = bool(st.session_state.get('_uat_history_panel_open'))
    else:
        history_panel_was_open = bool(
            st.session_state.get('uat_chat_history_run_picker') not in (None, '不查看历史 Run'))
    previous_summary = st.session_state.get('last_run_summary') or {}
    previous_history_id = (
        str(previous_summary.get('run_id') or '').strip()
        if previous_summary.get('_uat_history_selection') else ''
    )
    # Preserve saved manual edits and AI case workbench under the old Run.
    # The original Final Excel and chat_history.db are never touched.
    _uat_checkpoint()

    # Do not allow a previous "return from history" hint to reactivate an old
    # Run after the user has explicitly started a fresh document workflow.
    if previous_history_id:
        nav_file = _uat_history_navigation_file(previous_history_id)
        if nav_file is not None:
            try:
                nav_file.unlink(missing_ok=True)
            except OSError:
                pass

    # The active pointer is just a Run-ID reference. Removing it does NOT
    # remove any per-Run snapshot, chat database, review version or Excel.
    _uat_clear_active_workspace(_UAT_PROJECT_ROOT)

    # Keep already-instantiated language/model sidebar widget keys unchanged:
    # writing/deleting them midway through a Streamlit rerun would raise an
    # exception. Everything used to render the OLD results is reset.
    from src.uat_chat.workspace import _FIELDS as _uat_workspace_fields
    for key in _uat_workspace_fields:
        if key not in (*_UAT_HISTORY_SIDEBAR_KEYS,
                       'generator_prompt_version_selector'):
            st.session_state.pop(key, None)

    st.session_state.update({
        'demo_mode': False,
        'last_run_summary': None,
        'last_run_logs': [],
        'last_run_status': None,
        'last_uat_rows': [],
        'last_uat_headers': [],
        'review_uat_rows': [],
        'review_requirement_ids': [],
        'review_editor_version': 0,
        '_uat_review_initialized': False,
        '_uat_workspace_suspended': False,
        '_uat_workspace_restored': '',
        '_uat_original_log_is_complete': False,
        '_uat_original_log_source': '',
        # 上传新文件/任何普通操作都不再重置历史下拉框：
        # 只有用户显式点击“退出历史查看”才会收起历史面板。
        '_uat_history_panel_open': history_panel_was_open,
        '_uat_workspace_checked': True,
    })
    for key in ('_uat_history_pending_sidebar', '_uat_history_pending_model',
                '_uat_history_selected_changed', '_uat_history_loaded_run',
                '_uat_workspace_last_written'):
        st.session_state.pop(key, None)
    # Previous review and chat widget keys are Run-specific; let Streamlit
    # garbage-collect them rather than mutate instantiated controls here.


# The uploader callback fires before this rerun, so this also handles
# browser sessions which have restored an old non-history Run automatically.
if st.session_state.pop('_uat_new_business_document_selected', False):
    if uploaded_file is not None:
        # 只清理旧 Run 数据；不再追加一次整页 rerun。
        # 追加 rerun 会让历史面板被卸载再挂载，看起来像“先消失再出现”。
        _uat_detach_previous_run_for_new_upload()

# BANK_V1 post-hoc evidence audit is intentionally NOT part of the Generator,
# Reviewer, human review table, scoring rubric, or original Excel files.
# This code only reads authoritative Base requirements + archived UAT workbooks
# for a VERIFIED Run and writes independent bank_v1/*.json sidecar reports.

def _uat_bank_verified_folder(run_id):
    run_id = str(run_id or "").strip()
    if not run_id:
        return None
    folder = _uat_resolve_run_folder(RUNS_DIR, run_id)
    if folder is None:
        return None
    folder = Path(folder)
    if (folder.parent.resolve() != RUNS_DIR.resolve() or not folder.is_dir()
            or folder.is_symlink()
            or _uat_verified_folder_id(RUNS_DIR, folder) != run_id):
        return None
    return folder


def _uat_bank_excel_case_rows(path):
    """Read-only UAT workbook extraction; never save or edit the workbook."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            iterator = sheet.iter_rows(values_only=True)
            header = next(iterator, None)
            if not header:
                continue
            titles = [str(v).strip() if v is not None else "" for v in header]
            normalized = {title.lower() for title in titles}
            if (not normalized.intersection({"test case id", "test_case_id", "测试案例编号"})
                    or not normalized.intersection({"requirement id", "requirement_id", "关联需求"})):
                continue
            rows = []
            for values in iterator:
                if not any(v is not None and str(v).strip() for v in values):
                    continue
                item = {titles[i]: (v if v is not None else "")
                        for i, v in enumerate(values) if i < len(titles) and titles[i]}
                rows.append(item)
            return rows
    finally:
        workbook.close()
    raise ValueError("UAT Excel 未找到 Test Case ID 和 Requirement ID 表头，已停止独立证据审计。")


def _uat_bank_load_or_build_audit(run_dir, stage):
    """Stable Run-local sidecar keyed by source/Excel mtimes, never cross-Run."""
    if stage not in ("Initial", "Final"):
        raise ValueError("Unsupported audit stage")
    source = run_dir / "Requirements_Base.json"
    excel = run_dir / ("UAT_" + stage + ".xlsx")
    plan = run_dir / "bank_v1" / "scenario_plan.json"
    if not (source.is_file() and excel.is_file() and plan.is_file()):
        return None
    import hashlib as _uat_bank_hashlib
    # AC 归属（生成时同一次模型调用写出）也是输入：它变化时审计必须重建。
    _ac_ref_path = run_dir / "bank_v1" / "ac_ref.json"
    _ac_ref_stat = ([_ac_ref_path.stat().st_size, _ac_ref_path.stat().st_mtime_ns]
                    if _ac_ref_path.is_file() and not _ac_ref_path.is_symlink() else [0, 0])
    _semantics_path = run_dir / "bank_v1" / "reviewer_semantics.json"
    _semantics_stat = ([_semantics_path.stat().st_size, _semantics_path.stat().st_mtime_ns]
                       if _semantics_path.is_file() and not _semantics_path.is_symlink() else [0, 0])
    signature = _uat_bank_hashlib.sha256(json.dumps({
        "version": "BANK_V1_EVIDENCE_AUDIT_V8",
        "source": [source.stat().st_size, source.stat().st_mtime_ns],
        "excel": [excel.stat().st_size, excel.stat().st_mtime_ns],
        "ac_ref": _ac_ref_stat,
        "reviewer_semantics": _semantics_stat,
    }, sort_keys=True).encode("utf-8")).hexdigest()
    output = run_dir / "bank_v1" / (stage.lower() + "_evidence_audit.json")
    if output.is_file():
        try:
            cached = json.loads(output.read_text(encoding="utf-8"))
            if (isinstance(cached, dict) and cached.get("input_signature") == signature
                    and cached.get("schema_version") == "BANK_V1_EVIDENCE_AUDIT_V8"):
                return cached
        except (ValueError, UnicodeError, OSError):
            pass
    from bank_uat.validation import audit_case_evidence
    requirements = json.loads(source.read_text(encoding="utf-8-sig"))
    test_cases = _uat_bank_excel_case_rows(excel)
    # 读本 Run 的模型 AC 归属，交给三维度判定（业务语义 / 来源可信 / 人工）。
    _ac_attribution = {}
    if _ac_ref_path.is_file() and not _ac_ref_path.is_symlink():
        try:
            _ac_payload = json.loads(_ac_ref_path.read_text(encoding="utf-8"))
            _ac_attribution = (_ac_payload.get("cases") or {}
                               if isinstance(_ac_payload, dict) else {})
        except (OSError, ValueError, UnicodeError, AttributeError):
            _ac_attribution = {}
    _semantic_verdicts = {}
    if _semantics_path.is_file() and not _semantics_path.is_symlink():
        try:
            _sem_payload = json.loads(_semantics_path.read_text(encoding="utf-8"))
            from bank_uat.semantic_cache import active_verdicts as _active_verdicts
            from bank_uat.validation import semantic_verdicts_current as _semantic_current
            # 只复用与“当前 Case 内容”对应的 Reviewer 结果：
            # 优先精确内容指纹；旧版指纹无法从 Excel 复算时，要求该 Case
            # 声称覆盖的每条 AC 的 Reviewer evidence 引文仍能在当前案例中找到。
            _stored = _active_verdicts(_sem_payload)
            _rows_by_id = {}
            for _row in test_cases or []:
                if isinstance(_row, dict):
                    _rid = str(_row.get("Test Case ID") or _row.get("test_case_id") or "")
                    if _rid:
                        _rows_by_id[_rid] = _row
            _stale = 0
            for _case_id, _entry in _stored.items():
                _row = _rows_by_id.get(_case_id)
                if _row is None:
                    _stale += 1
                    continue
                _ac_ref = str((_ac_attribution.get(_case_id) or {}).get("ac_ref") or "")
                _match = _semantic_current(_entry, _row, _ac_ref)
                if _match == "MISMATCH":
                    _stale += 1
                    continue        # 内容已变 / 逐 AC 证据不再匹配 → 旧语义作废
                _entry = dict(_entry)
                _entry["fingerprint_check"] = _match
                _semantic_verdicts[_case_id] = _entry
            if _stale:
                print('[UAT audit] reviewer semantics skipped as stale:', _stale, flush=True)
        except (OSError, ValueError, UnicodeError, AttributeError, ImportError):
            _semantic_verdicts = {}
    report = audit_case_evidence(requirements, {"test_cases": test_cases},
                                 ac_attribution=_ac_attribution,
                                 semantic_verdicts=_semantic_verdicts)
    report["audit_stage"] = stage.upper()
    report["input_signature"] = signature
    report["audit_mode"] = "POST_HOC_INDEPENDENT_REVIEW"
    report["input_files"] = ["Requirements_Base.json", "UAT_" + stage + ".xlsx"]
    report["run_id"] = _uat_verified_folder_id(RUNS_DIR, run_dir)
    # The sidecar may be recreated from prior runs. No prior score is rewritten.
    temp = output.with_name("." + output.name + ".tmp")
    try:
        temp.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temp, output)
    finally:
        temp.unlink(missing_ok=True)
    return report


def _uat_bank_ac_paths(folder, run_id):
    """Verified Run-local paths for the Generator's AC attribution sidecars."""
    verified = _uat_bank_verified_folder(run_id)
    if verified is None or verified.resolve() != Path(folder).resolve():
        raise ValueError("AC 归属的 Run ID 与目录不一致；拒绝读写。")
    bank_folder = verified / 'bank_v1'
    if not bank_folder.is_dir() or bank_folder.is_symlink():
        raise ValueError('本 Run 没有可信的 bank_v1 目录。')
    ref = bank_folder / 'ac_ref.json'
    review = bank_folder / 'ac_review.json'
    if ref.is_symlink() or review.is_symlink():
        raise ValueError('AC 归属文件是符号链接，拒绝跨目录读取。')
    return ref, review


def _uat_bank_load_requirement_index(folder):
    """requirement_id -> {text, acs, ac_paths} from the Base Requirement JSON.

    ``acs`` maps the ORIGINAL document numbering to the AC text; ``ac_paths``
    maps the same number to the exact Base-JSON location, so an attribution
    like 原文第5条 can be traced back to one verifiable list item.
    """
    index = {}
    if folder is None:
        return index
    # 用户补充过需求时以合并版为准；否则回退原始 Base。
    merged = Path(folder) / 'Requirements_With_Clarifications.json'
    path = merged if (merged.is_file() and not merged.is_symlink()) else (
        Path(folder) / 'Requirements_Base.json')
    if not path.is_file() or path.is_symlink():
        return index
    try:
        payload = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError, UnicodeError):
        return index
    items = payload.get('requirements') if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        return index
    prefix = 'requirements' if isinstance(payload, dict) and isinstance(
        payload.get('requirements'), list) else 'requirement'
    for req_position, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        rid = str(item.get('requirement_id') or '').strip()
        if not rid:
            continue
        text = str(item.get('description') or '').strip()
        if not text:
            text = str(item.get('title') or '').strip()
        acs = {}
        ac_paths = {}
        raw = item.get('acceptance_criteria')
        if isinstance(raw, list):
            for ac_position, entry in enumerate(raw, start=1):
                content = (str(entry.get('text') or '') if isinstance(entry, dict)
                           else str(entry or '')).strip()
                if not content:
                    continue
                marker = re.match(r'^\s*(\d{1,4})[.、)．]\s+', content)
                if marker:
                    content = content[marker.end():].strip()
                    number = marker.group(1)
                else:
                    number = str(ac_position)
                acs[number] = content
                ac_paths[number] = (
                    prefix + '[' + str(req_position) + '].acceptance_criteria['
                    + str(ac_position - 1) + ']')
        index[rid] = {'text': text, 'acs': acs, 'ac_paths': ac_paths}
    return index


def _uat_run_saved_summary(folder):
    """读取本 Run 保存的完成摘要（不含任何模型调用）。"""
    if folder is None:
        return {}
    path = Path(folder) / 'generation_history' / 'completion_summary.json'
    if not path.is_file() or path.is_symlink():
        return {}
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return {}
    saved = payload.get('summary') if isinstance(payload, dict) else None
    return saved if isinstance(saved, dict) else {}


def _uat_run_post_generation_gaps(folder):
    """读取本 Run 的生成后缺口复检结果；文件缺失返回 None（区别于 0）。"""
    if folder is None:
        return None
    path = Path(folder) / 'bank_v1' / 'requirement_gaps_v2.json'
    if not path.is_file() or path.is_symlink():
        return None
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return None
    report = payload.get('gap_report') if isinstance(payload, dict) else None
    requirements = (report or {}).get('requirements') if isinstance(report, dict) else None
    rows = []
    for requirement in requirements or []:
        if not isinstance(requirement, dict):
            continue
        rid = str(requirement.get('requirement_id') or '')
        for gap in requirement.get('gaps') or []:
            if not isinstance(gap, dict):
                continue
            rows.append({
                'requirement_id': rid,
                'gap_type': str(gap.get('gap_type') or ''),
                'question': str(gap.get('question') or ''),
                'source_quote': str(gap.get('source_quote') or ''),
                'blocking': bool(gap.get('blocking')),
            })
    return rows


def _uat_load_design_advisories(folder):
    """Read-only structural design advisories for historical Run display."""
    if folder is None:
        return []
    folder = Path(folder)
    excel = folder / "UAT_Final.xlsx"
    if not excel.is_file() or excel.is_symlink():
        return []
    try:
        _headers, rows = load_uat_excel_for_display(excel)
    except (OSError, ValueError, KeyError, TypeError):
        return []
    notes = {}
    sem_path = folder / "bank_v1" / "reviewer_semantics.json"
    if sem_path.is_file() and not sem_path.is_symlink():
        try:
            payload = json.loads(sem_path.read_text(encoding="utf-8"))
            for cid, item in (payload.get("cases") or {}).items():
                if isinstance(item, dict):
                    notes[str(cid)] = str(item.get("evidence_references") or "")
        except (OSError, ValueError, TypeError):
            notes = {}
    advisories = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        cid = str(row.get("Test Case ID") or row.get("test_case_id") or "")
        pre = str(row.get("Preconditions") or row.get("preconditions") or "")
        steps = str(row.get("Test Steps") or row.get("test_steps") or "")
        if (re.search(r"\b(?:has been|already)\s+initiated\b|已发起|已提交",
                      pre, re.I)
                and re.search(r"\binitiate\b|发起|提交", steps, re.I)):
            advisories.append({
                "category": "STEP_PRECONDITION_INCONSISTENCY",
                "severity": "WARNING",
                "status": "OPEN_ADVISORY",
                "blocking": False,
                "case_id": cid,
                "requirement_id": str(
                    row.get("Requirement ID") or row.get("requirement_id") or ""),
                "reviewer_note": notes.get(cid, ""),
                "repair_action": "NONE",
                "source": "STRUCTURAL_DESIGN_CHECK",
            })
    return advisories


def _uat_quality_summary_rows(summary, folder, run_id):
    """统一质量摘要：把每个检查维度的结果和业务含义并排说清楚。

    只汇总已有指标，不新增任何检查、不改变原有数值。
    关键：Reviewer 语义审查（AI）与独立证据审计（Validator）是两个维度，
    前者 PASS 不代表后者通过；AC 覆盖率与 AC 归属有效也不是证据核验。
    """
    rows = []
    audit = None
    summary = summary if isinstance(summary, dict) else {}

    _pass = int(summary.get('python_quality_pass') or 0)
    _fail = int(summary.get('python_quality_fail') or 0)
    _total = _pass + _fail
    if _total:
        rows.append({
            'name': 'Python 质量检查',
            'result': f"PASS {_pass} / FAIL {_fail}（共 {_total} 条）",
            'meaning': '只检查格式、必填字段、ID/引用等确定性规则；'
                       '不判断银行业务语义是否正确。',
        })

    _graph_execution = str(summary.get('graph_execution_status') or '').upper()
    if _graph_execution:
        rows.append({
            'name': 'Graph 执行 / 内部质量',
            'result': _graph_execution,
            'meaning': '这是 Graph 执行与内部质量检查状态，不等同于 Final Delivery Gate，'
                       '也不自动构成 Official Pass。',
        })

    _reviewer = str(summary.get('reviewer_status') or '').upper()
    if _reviewer:
        rows.append({
            'name': 'Reviewer 语义审查（AI）',
            'result': _reviewer
                      + _uat_clarification_text('（审查轮次 ', ' (Review Attempt ')
                      + str(summary.get('review_attempts') or 0)
                      + _uat_clarification_text('）', ')'),
            'meaning': '模型对 Requirement 覆盖、幻觉、重复等做语义判断；'
                       '这是“语义审查”结论，不等于逐条证据核验通过。',
        })

    audit = None
    if folder is not None:
        # Historical pages must show the Run's stored evidence snapshot, not a
        # freshly recomputed audit that may differ after a Validator upgrade.
        _stored_case_evidence = Path(folder) / 'bank_v1' / 'case_evidence.json'
        if _stored_case_evidence.is_file() and not _stored_case_evidence.is_symlink():
            try:
                _stored_payload = json.loads(
                    _stored_case_evidence.read_text(encoding='utf-8'))
                _stored_final = (_stored_payload.get('final')
                                 if isinstance(_stored_payload, dict) else None)
                if isinstance(_stored_final, dict):
                    audit = _stored_final
            except (OSError, ValueError, TypeError):
                audit = None
        if not isinstance(audit, dict):
            try:
                audit = _uat_bank_load_or_build_audit(Path(folder), 'Final')
            except (OSError, ValueError, TypeError, KeyError, ImportError):
                audit = None
        if not isinstance(audit, dict):
            for name in ('final_evidence_audit.json', 'case_evidence.json'):
                candidate = Path(folder) / 'bank_v1' / name
                if not candidate.is_file() or candidate.is_symlink():
                    continue
                try:
                    payload = json.loads(candidate.read_text(encoding='utf-8'))
                except (OSError, ValueError, UnicodeError):
                    continue
                if name == 'case_evidence.json' and isinstance(payload, dict):
                    audit = payload.get('final') if isinstance(payload.get('final'), dict) else None
                elif isinstance(payload, dict):
                    audit = payload
                if audit:
                    break
    if isinstance(audit, dict):
        counts = audit.get('counts') or {}
        dims = audit.get('dimension_counts') or {}
        rows.append({
            'name': '原始来源引用审计（Validator counts）',
            'result': 'PASS ' + str(counts.get('PASS', 0))
                      + ' / FAIL ' + str(counts.get('FAIL', 0))
                      + ' / NEEDS_EVIDENCE ' + str(counts.get('NEEDS_EVIDENCE', 0)),
            'meaning': '只有案例自己提供“逐字原文引用”并通过确定性检查才算 PASS；'
                       '没有引用一律 NEEDS_EVIDENCE（需人工补证），'
                       '不能把 Reviewer PASS 当作证据审计通过。',
        })
        ac_ver = (dims.get('ac_verification') or {}) if isinstance(dims, dict) else {}
        if ac_ver:
            rows.append({
                'name': 'AC 逐条证据核验（存储快照）',
                'result': 'VERIFIED ' + str(ac_ver.get('VERIFIED', 0))
                          + ' / BLOCKED ' + str(ac_ver.get('BLOCKED', 0))
                          + ' / NOT_EVALUATED ' + str(ac_ver.get('NOT_EVALUATED', 0))
                          + ' / NOT_APPLICABLE ' + str(ac_ver.get('NOT_APPLICABLE', 0)),
                'meaning': '只核验案例通过 Generator ac_ref 声称覆盖、且 Python 已确认'
                           '真实存在的 AC；Reviewer 没有逐 AC 判断时为 NOT_EVALUATED，'
                           '不会用总体 CONFORMS 补造。',
            })
        design = audit.get('counts_v2') or {}
        rows.append({
            'name': '独立 AC 语义及证据审计（counts_v2）',
            'result': 'PASS ' + str(design.get('PASS', 0))
                      + ' / FAIL ' + str(design.get('FAIL', 0))
                      + ' / NEEDS_EVIDENCE ' + str(design.get('NEEDS_EVIDENCE', 0)),
            'meaning': '设计层面的核验：真实 AC + Reviewer 逐 AC VERIFIED + 无硬规则冲突。'
                       '这是测试案例设计审计，不是真实银行系统执行测试通过。',
        })

    if folder is not None:
        # Native Generator AC claims are source identity only, never semantic PASS.
        _claims_path = Path(folder) / 'bank_v1' / 'generator_ac_claims.json'
        if _claims_path.is_file() and not _claims_path.is_symlink():
            try:
                _claims = json.loads(_claims_path.read_text(encoding='utf-8'))
                _claim_records = _claims.get('records') or []
                _claim_items = [claim for record in _claim_records
                                for claim in (record.get('claims') or [])]
                _verified = sum(1 for claim in _claim_items
                                if claim.get('validation_status')
                                == 'SOURCE_IDENTITY_VERIFIED')
                _missing = sum(1 for claim in _claim_items
                               if claim.get('validation_status')
                               == 'GENERATOR_AC_MISSING')
                _invalid = sum(1 for claim in _claim_items
                               if claim.get('validation_status')
                               == 'INVALID_AC_REFERENCE')
                rows.append({
                    'name': 'Generator 原生 AC 声明',
                    'result': (f"案例 {len(_claim_records)} | 声明 {len(_claim_items)}"
                               f" | Source verified {_verified}"
                               f" | missing {_missing} | invalid {_invalid}"),
                    'meaning': 'Generator 同一调用声明的 AC 身份；只完成正式来源身份校验，'
                               '语义仍为 PENDING_INDEPENDENT_REVIEW，不代表证据核验通过。',
                })
            except (OSError, ValueError, TypeError):
                rows.append({'name': 'Generator 原生 AC 声明', 'result': '读取失败',
                             'meaning': '文件损坏或无法读取；不推断为通过。'})
        else:
            rows.append({'name': 'Generator 原生 AC 声明', 'result': '未记录',
                         'meaning': '本 Run 没有 generator_ac_claims.json；'
                                    '这是历史兼容状态，不是身份验证失败。'})

        coverage = _uat_bank_ac_coverage(folder, run_id)
        if coverage:
            rows.append({
                'name': 'AC 候选覆盖率（ac_ref 触达口径）',
                'result': f"{coverage['covered']} / {coverage['total']} 条（"
                          f"{coverage['ratio'] * 100:.1f}%）",
                'meaning': '只要有一条案例的 ac_ref 指向该 AC 就算“候选触达”；'
                           '属于模型归属的覆盖统计，不是逐条证据核验；'
                           '覆盖率 100% 不等于证据审计通过。',
            })
            rows.append({
                'name': 'AC 覆盖缺口',
                'result': str(coverage['total'] - coverage['covered']) + ' 条',
                'meaning': '本 Run 的验收条件里没有任何案例 ac_ref 指向的数量；'
                           '与证据是否充分无关。',
            })
            rows.append({
                'name': 'AC 已验证覆盖',
                'result': 'NOT_AVAILABLE',
                'meaning': '当前 Run 没有可信的 AC 级 Verified Coverage 聚合；'
                           '不能用候选覆盖率或 Generator 声明推算为已验证覆盖。',
            })
        else:
            rows.append({'name': 'AC 覆盖缺口', 'result': '未计算',
                         'meaning': '缺少 Requirements_Base.json 或 ac_ref.json，无法计算。'})
        try:
            post_gaps = _uat_run_post_generation_gaps(Path(folder))
        except (OSError, ValueError, TypeError, KeyError):
            post_gaps = None
        if post_gaps is None:
            rows.append({'name': '需求缺口（生成后复检）', 'result': '未计算',
                         'meaning': '本 Run 没有 requirement_gaps_v2.json 或无法读取。'})
        else:
            blocking = sum(1 for gap in post_gaps if gap.get('blocking'))
            rows.append({
                'name': '需求缺口（生成后复检）',
                'result': str(len(post_gaps)) + ' 条（阻断 ' + str(blocking) + '）',
                'meaning': '生成后按同一套 Gap 规则复检出的需求缺口；'
                           '这里的“阻断”是生成后缺口口径，不等于 Preflight 待确认问题数。',
            })
        auto = _uat_bank_auto_metrics(folder, run_id)
        if auto and auto.get('total_cases'):
            invalid_ids = _uat_ac_invalid_case_ids(folder)
            result = (str(auto.get('cited_cases', 0)) + ' / '
                      + str(auto.get('total_cases', 0)))
            if invalid_ids:
                result += '（无效归属：' + '、'.join(invalid_ids[:8]) + '）'
            rows.append({
                'name': 'AC 归属有效',
                'result': result,
                'meaning': 'ac_ref 必须能定位到该 Requirement 真实存在的 AC 条目；'
                           '写成业务规则描述或凭空编号的案例属于“归属无效”，'
                           '不算 AC 覆盖率，也不改 Excel。',
            })
    else:
        rows.append({'name': 'AC 覆盖缺口', 'result': '未计算',
                     'meaning': '缺少本 Run 目录，无法计算。'})
        rows.append({'name': '需求缺口（生成后复检）', 'result': '未计算',
                     'meaning': '缺少本 Run 目录，无法计算。'})

    if folder is not None:
        rows.extend(_uat_preflight_quality_rows(folder))

    if folder is not None:
        _issue_path = Path(folder) / 'bank_v1' / 'issue_controller.json'
        if _issue_path.is_file() and not _issue_path.is_symlink():
            try:
                _issue_payload = json.loads(_issue_path.read_text(encoding='utf-8'))
                _issue_rows = _issue_payload.get('issues') or []
                _open = sum(1 for issue in _issue_rows
                            if str(issue.get('status') or '').upper() == 'OPEN')
                rows.append({
                    'name': 'IssueController OPEN（Gap/风险待确认）',
                    'result': f"{_open} 条 OPEN",
                    'meaning': '这些是 Gap/风险调查或待人工确认事项，'
                               '不是 Reviewer 发现但未修复的 Test Case 质量 Issue。',
                })
            except (OSError, ValueError, TypeError):
                rows.append({'name': 'IssueController OPEN（Gap/风险待确认）',
                             'result': '读取失败', 'meaning': '不推断为 0。'})

        _gate = _load_backend_final_gate(Path(folder))
        if _gate:
            _gate_status = str(_gate.get('pipeline_status') or 'UNKNOWN')
            rows.append({
                'name': '最终交付门禁',
                'result': _gate_status + ('（Official Pass）' if _gate_status == 'PASS'
                                          else '（非 Official Pass）'),
                'meaning': 'Final Gate 决定候选结果是否具备正式发布资格；'
                           'Graph 执行通过或 Reviewer 语义通过都不等于 Official Pass。',
            })
        else:
            rows.append({'name': '最终交付门禁', 'result': 'NOT_AVAILABLE',
                         'meaning': '没有 final_pipeline_status.json；不推断为 PASS。'})

    if isinstance(audit, dict):
        _advisories = list(audit.get('design_advisories') or [])
        if not _advisories and folder is not None:
            try:
                _advisories = _uat_load_design_advisories(Path(folder))
            except (OSError, ValueError, TypeError):
                _advisories = []
        if _advisories:
            rows.append({
                'name': '测试设计提醒（非阻断 WARNING）',
                'result': f"{len(_advisories)} 条 OPEN_ADVISORY："
                          + '、'.join(str(item.get('case_id') or '')
                                     for item in _advisories[:8]),
                'meaning': 'Reviewer 已识别的测试设计提醒；不改变语义 PASS、'
                           '不触发 Repair、不改变 Final Gate。',
            })

    if summary.get('pipeline_completed') and 'reviewer_final_issue_count' in summary:
        rows.append({
            'name': 'Reviewer 未解决 Issue',
            'result': str(int(summary.get('reviewer_final_issue_count') or 0)) + ' 条',
            'meaning': 'Reviewer 语义审查最终仍未解决的问题数量；'
                       '不包含“缺逐字证据”的 Validator 提示。',
        })
    else:
        rows.append({'name': 'Reviewer 未解决 Issue', 'result': '未计算',
                     'meaning': '本 Run 没有完成的 Reviewer 结论，不能记为 0。'})
    return rows


def _uat_ac_invalid_case_ids(folder):
    """案例的 ac_ref 无法定位到本 Requirement 真实 AC 的 Case ID 列表。"""
    if folder is None:
        return []
    ref_path = Path(folder) / 'bank_v1' / 'ac_ref.json'
    if not ref_path.is_file() or ref_path.is_symlink():
        return []
    index = _uat_bank_load_requirement_index(folder)
    if not index:
        return []
    try:
        payload = json.loads(ref_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return []
    cases = payload.get('cases') if isinstance(payload, dict) else None
    invalid = []
    for case_id, entry in (cases or {}).items():
        if not isinstance(entry, dict):
            continue
        requirement_id = str(entry.get('requirement_id') or '').strip()
        acs = (index.get(requirement_id) or {}).get('acs') or {}
        markers = [marker for marker in _uat_parse_ac_markers(entry.get('ac_ref'))
                   if marker in acs]
        if not markers:
            invalid.append(str(case_id))
    return sorted(invalid)


def _uat_bank_auto_metrics(folder, run_id):
    """无需人工判断就能算出来的指标（全部只读本 Run 文件）。"""
    if folder is None:
        return None
    coverage = _uat_bank_ac_coverage(folder, run_id)
    excel = Path(folder) / 'UAT_Final.xlsx'
    cases = []
    if excel.is_file() and not excel.is_symlink():
        try:
            _headers, cases = load_uat_excel_for_display(excel)
        except (OSError, ValueError, KeyError, TypeError):
            cases = []
    rows = [row for row in (cases or []) if isinstance(row, dict)]
    total = len(rows)

    def text(row, *names):
        for name in names:
            value = row.get(name)
            if value is not None and str(value).strip():
                return str(value).strip()
        return ''

    executable = sum(
        1 for row in rows
        if all(text(row, name) for name in ('Test Data', 'Test Steps', 'Expected Result')))
    per_requirement = {}
    for row in rows:
        rid = text(row, 'Requirement ID')
        if rid:
            per_requirement[rid] = per_requirement.get(rid, 0) + 1

    return {
        'total_cases': total,
        'executable_cases': executable,
        'executable_ratio': (executable / total) if total else None,
        'uncited_cases': (coverage or {}).get('uncited_cases', 0),
        'cited_cases': max(0, total - (coverage or {}).get('uncited_cases', 0)),
        'uncovered_acs': ((coverage or {}).get('total', 0) -
                          (coverage or {}).get('covered', 0)) if coverage else None,
        'requirements_covered': len(per_requirement),
        'avg_cases_per_requirement': (
            total / len(per_requirement) if per_requirement else None),
    }


def _uat_bank_ac_coverage(folder, run_id):
    """AC 覆盖率：被案例覆盖的验收条件 / 需求中全部验收条件。

    只读本 Run 的两份文件：Requirements_Base.json 的 AC 列表，
    以及 ac_ref.json 中模型为每条案例标注的「原文第N条」。不写任何文件。
    """
    index = _uat_bank_load_requirement_index(folder)
    if not index:
        return None
    coverage = {rid: {'total': len(info.get('acs') or {}), 'covered': set()}
                for rid, info in index.items()}
    uncited = 0
    if folder is not None:
        ref_path = Path(folder) / 'bank_v1' / 'ac_ref.json'
        if ref_path.is_file() and not ref_path.is_symlink():
            try:
                payload = json.loads(ref_path.read_text(encoding='utf-8'))
            except (OSError, ValueError, UnicodeError):
                payload = {}
            cases = payload.get('cases') if isinstance(payload, dict) else None
            for _case_id, entry in (cases or {}).items():
                if not isinstance(entry, dict):
                    continue
                rid = str(entry.get('requirement_id') or '').strip()
                bucket = coverage.get(rid)
                if bucket is None:
                    continue
                acs = index[rid].get('acs') or {}
                markers = [marker for marker in _uat_parse_ac_markers(entry.get('ac_ref'))
                           if marker in acs]
                if not markers:
                    # 没有任何一条能定位到真实 AC：这条案例的归属无效。
                    uncited += 1
                    continue
                for marker in markers:
                    bucket['covered'].add(marker)
    total = sum(item['total'] for item in coverage.values())
    if total <= 0:
        return None
    covered = sum(len(item['covered']) for item in coverage.values())
    return {
        'total': total,
        'covered': covered,
        'ratio': covered / total,
        'uncited_cases': uncited,
        'by_requirement': {rid: {'total': item['total'],
                                 'covered': len(item['covered'])}
                           for rid, item in coverage.items()},
    }


def _uat_bank_attribution_items(folder, run_id, case_id, requirement_id):
    """Cards for the ACs the Generator actually attributed to this case.

    The attribution (ac_ref.json) is the single source of truth on screen: the
    older keyword candidate list could disagree with it, which showed 第3条 in
    the cards while the header said 第1条、第5条.
    """
    if folder is None or not case_id:
        return []
    info = _uat_bank_read_ac_attribution(folder, run_id, case_id)
    ac_ref = str(info.get('ac_ref') or '').strip()
    if not ac_ref:
        return []
    requirement = (_uat_bank_load_requirement_index(folder)
                   .get(str(requirement_id or '')) or {})
    acs = requirement.get('acs') or {}
    paths = requirement.get('ac_paths') or {}
    items = []
    for marker in _uat_parse_ac_markers(ac_ref):
        content = acs.get(marker)
        if not content:
            continue
        items.append({
            'label': '原文第' + marker + '条',
            'text': content,
            'source_path': paths.get(marker, ''),
            'original_list_marker': marker,
            'match_type': 'GENERATOR_ATTRIBUTION',
        })
    return items


def _uat_parse_ac_markers(ac_ref):
    """把 "原文第2条、第7条" 解析成 ['2', '7']。

    模型有时写「原文第2条、原文第7条」，有时写「原文第2条、第7条」，
    两种都必须能取到编号，否则详情里只会显示第一条 AC。
    """
    markers = []
    for label in re.split(r'[、,，;；]', str(ac_ref or '')):
        match = re.search(r'(\d{1,4})', label)
        if match:
            marker = match.group(1)
            if marker not in markers:
                markers.append(marker)
    return markers


def _uat_bank_enrich_cases_with_ac(folder, run_id, cases):
    """Add requirement text + AC attribution + verbatim AC text to each case.

    Presentation only: the returned dicts are copies used by the preview table,
    so the original Excel rows and the saved review records stay untouched.
    Requirement-related prose is shown VERBATIM: machine-translating long
    banking sentences produced degenerate loops, so only the closed enums
    (Test Type / Priority) are localised.
    """
    requirement_key_columns = {'requirement id', 'requirement_id', '关联需求'}
    enum_columns = {'test type', 'test_type', 'priority'}
    requirements = _uat_bank_load_requirement_index(folder)
    attribution = {}
    if folder is not None:
        ref_path = Path(folder) / 'bank_v1' / 'ac_ref.json'
        if ref_path.is_file() and not ref_path.is_symlink():
            try:
                payload = json.loads(ref_path.read_text(encoding='utf-8'))
                attribution = payload.get('cases') or {}
            except (OSError, ValueError, UnicodeError, AttributeError):
                attribution = {}
    rows = []
    for case in cases or []:
        if not isinstance(case, dict):
            continue
        row = dict(case)
        rid = str(row.get('Requirement ID') or row.get('requirement_id') or '').strip()
        cid = str(row.get('Test Case ID') or row.get('test_case_id') or '').strip()
        info = requirements.get(rid) or {}
        entry = attribution.get(cid) or {}
        ac_ref = str(entry.get('ac_ref') or '').strip()
        quotes = []
        for marker in _uat_parse_ac_markers(ac_ref):
            content = (info.get('acs') or {}).get(marker)
            if content:
                quotes.append('[' + marker + '] ' + content)

        def _with_ac(target):
            target['关联需求原文'] = info.get('text') or '—'
            target['对应 AC'] = ac_ref or '—'
            target['AC 原文'] = '\n'.join(quotes) if quotes else '—'
            target['AC 理由'] = str(entry.get('ac_reason') or '—')

        ordered = {}
        for key, value in row.items():
            normalized = str(key).strip().casefold()
            ordered[key] = _uat_field_label(value) if normalized in enum_columns else value
            if normalized in requirement_key_columns:
                _with_ac(ordered)
        if '对应 AC' not in ordered:
            _with_ac(ordered)
        rows.append(ordered)
    return rows


def _uat_ac_decision_callback(run_id, case_id, requirement_id, candidate, decision, note_key):
    """Persist one AC decision from an on_click callback.

    Callbacks run BEFORE the fragment reruns, so the card is rendered with the
    new state in that same single rerun. That removes the extra explicit
    ``st.rerun()`` and halves the work per click.
    """
    try:
        _uat_bank_write_human_decision(
            run_id, case_id, requirement_id, candidate, decision,
            st.session_state.get(note_key, ''))
        st.session_state.pop('_uat_ac_decision_error', None)
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        st.session_state['_uat_ac_decision_error'] = str(exc)


def _uat_bank_case_ac_review_in_form(run_id, case_id, requirement_id, editable):
    """Card-style AC review rendered INSIDE the case form.

    Uses ``st.form_submit_button`` because a plain button cannot fire inside
    ``st.form``; each decision persists through an ``on_click`` callback, so a
    click needs exactly one fragment rerun and no manual ``st.rerun()``.
    Undecided candidates read 暂不判断 until the reviewer changes them.
    """
    folder = _uat_bank_verified_folder(run_id)
    if folder is None or not case_id:
        return
    # Cards mirror the attribution shown above, so both always agree.
    candidates = _uat_bank_attribution_items(folder, run_id, case_id, requirement_id)
    if not candidates:
        return
    try:
        human = _uat_bank_read_human_review(folder, run_id)
    except (OSError, ValueError, TypeError, UnicodeError):
        human = {'decisions': [], 'events': []}
    decisions = {str(entry.get('candidate_key')): entry
                 for entry in human.get('decisions', []) if isinstance(entry, dict)}
    _save_error = st.session_state.pop('_uat_ac_decision_error', '')
    if _save_error:
        st.error('无法保存审核记录：' + _save_error)

    for item in candidates:
        try:
            key = _uat_bank_human_candidate_key(case_id, requirement_id, item)
        except ValueError:
            st.caption(ui_t('某条候选 AC 缺少可靠的原文位置或内容，未纳入审核。'))
            continue
        decision = decisions.get(key) or {}
        # Undecided candidates read and look like 暂不判断 until the reviewer
        # changes them; nothing is written until a button is actually clicked.
        state = str(decision.get('decision') or 'PENDING')
        with st.container(border=True):
            st.markdown('**' + str(item.get('label') or '候选') + '**')
            st.write(str(item.get('text') or ''))
            note_key = 'uat_form_ac_note_' + str(run_id) + '_' + key[:16]
            note = st.text_input(ui_t('审核备注（可选）'),
                                 value=str(decision.get('review_note') or ''),
                                 key=note_key, max_chars=3000,
                                 placeholder=ui_t('说明为什么确认或否决这条 AC 关联'))
            if not editable:
                if decision.get('review_note'):
                    st.caption('人工备注：' + str(decision['review_note']))
                continue
            col1, col2, col3 = st.columns(3)
            _ac_css = []
            # Unselected: only the glyph is coloured. Selected: the whole button
            # is filled with that colour and the label turns white.
            for column, label, value, glyph, colour in (
                    (col1, '确认关联', 'CONFIRMED', '✓', '#16a34a'),
                    (col2, '否决关联', 'REJECTED', '✕', '#dc2626'),
                    (col3, '暂不判断', 'PENDING', '○', '#6b7280')):
                # Every card repeats the same labels, so the submit key MUST be
                # unique per candidate; otherwise Streamlit raises a duplicate
                # element key for the second card.
                _button_key = ('uat_form_ac_' + value.lower() + '_'
                               + str(run_id) + '_' + key[:16])
                _selector = '.st-key-' + _button_key
                if state == value:
                    _ac_css.append(
                        _selector + ' button{background:' + colour
                        + '!important;border-color:' + colour + '!important;}'
                        + _selector + ' button p,' + _selector + ' button div,'
                        + _selector + ' button span{color:#fff!important;}'
                        + _selector + ' button::before{content:"' + glyph
                        + '";color:#fff!important;margin-right:6px;font-weight:700;}')
                else:
                    _ac_css.append(
                        _selector + ' button::before{content:"' + glyph
                        + '";color:' + colour + '!important;margin-right:6px;font-weight:700;}')
                if column.form_submit_button(
                        label,
                        key=_button_key,
                        on_click=_uat_ac_decision_callback,
                        args=(run_id, case_id, requirement_id, item, value, note_key),
                        use_container_width=True):
                    pass  # handled by the callback before this rerun
            if _ac_css:
                st.markdown('<style>' + ''.join(_ac_css) + '</style>',
                            unsafe_allow_html=True)


def _uat_bank_read_ac_attribution(folder, run_id, case_id):
    """What the GENERATOR claimed for this case; never a verified verdict."""
    if not run_id or not case_id:
        return {}
    try:
        ref_path, review_path = _uat_bank_ac_paths(folder, run_id)
    except ValueError:
        return {}
    record = {'ac_ref': '', 'ac_reason': '', 'review': '', 'reviewed_at': '',
              'review_note': '', 'generated': False,
              # Effective attribution: a human "disagree" removes the link from
              # every later saved artifact. The generated case and the Final
              # Excel are never altered by this.
              'effective_ac_ref': '', 'effective': False}
    if ref_path.is_file():
        try:
            payload = json.loads(ref_path.read_text(encoding='utf-8'))
            entry = (payload.get('cases') or {}).get(str(case_id)) or {}
            if isinstance(entry, dict):
                record['ac_ref'] = str(entry.get('ac_ref') or '').strip()
                record['ac_reason'] = str(entry.get('ac_reason') or '').strip()
                record['generated'] = True
        except (OSError, ValueError, UnicodeError, AttributeError):
            pass
    if review_path.is_file():
        try:
            payload = json.loads(review_path.read_text(encoding='utf-8'))
            entry = (payload.get('cases') or {}).get(str(case_id)) or {}
            if isinstance(entry, dict):
                record['review'] = str(entry.get('decision') or '')
                record['reviewed_at'] = str(entry.get('reviewed_at') or '')
                record['review_note'] = str(entry.get('review_note') or '')
        except (OSError, ValueError, UnicodeError, AttributeError):
            pass
    if not record['generated'] and not record['review']:
        # No generator attribution and no human decision: nothing to show.
        return {}
    # A rejected link is dropped from the effective mapping; a pending one is
    # kept (it is still the model's claim, just not yet confirmed).
    if record['review'] == 'DISAGREE':
        record['effective_ac_ref'] = ''
        record['effective'] = False
    else:
        record['effective_ac_ref'] = record['ac_ref']
        record['effective'] = bool(record['ac_ref'])
    return record


def _uat_bank_write_ac_review(folder, run_id, case_id, decision, note=''):
    """Store only this workspace's agree/disagree; never touches the Excel."""
    if decision not in ('AGREE', 'DISAGREE', 'PENDING'):
        raise ValueError('不支持的 AC 归属决定。')
    summary = st.session_state.get('last_run_summary') or {}
    if str(summary.get('run_id') or '') != str(run_id):
        raise RuntimeError('当前工作台不是这条 Run；历史预览不能写入 AC 归属决定。')
    if st.session_state.get('last_run_status') == 'running':
        raise RuntimeError('生成中不能修改审核结果。')
    ref_path, dest = _uat_bank_ac_paths(folder, run_id)
    if not ref_path.is_file():
        raise RuntimeError('本 Run 没有生成器留下的 AC 归属记录，无法确认。')
    record = {'schema_version': 'BANK_V1_AC_REVIEW_V1', 'run_id': str(run_id),
              'cases': {}, 'events': []}
    if dest.is_file():
        try:
            loaded = json.loads(dest.read_text(encoding='utf-8'))
            if isinstance(loaded, dict) and str(loaded.get('run_id')) == str(run_id):
                record = loaded
                record.setdefault('cases', {})
                record.setdefault('events', [])
        except (OSError, ValueError, UnicodeError):
            pass
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    item = {'case_id': str(case_id), 'decision': decision,
            'review_note': str(note or '').strip()[:1000], 'reviewed_at': now}
    record['cases'][str(case_id)] = item
    record['events'].append({**item, 'event': 'AC_ATTRIBUTION_DECISION'})
    record['updated_at'] = now
    temp = dest.with_name('.' + dest.name + '.' + str(os.getpid()) + '.tmp')
    try:
        temp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)
    # Refresh the EFFECTIVE attribution: a rejected link is dropped here so that
    # every later saved artifact (reports, exports, cross-Run comparison) no
    # longer carries it. The generated cases and the Final Excel stay untouched.
    _uat_bank_write_ac_effective(folder, run_id, ref_path, record)
    return item


def _uat_bank_write_ac_effective(folder, run_id, ref_path, review_record):
    """Derive bank_v1/ac_effective.json = generator claims minus rejected links."""
    try:
        claims = json.loads(ref_path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return
    if not isinstance(claims, dict):
        return
    rejected = {
        str(cid) for cid, entry in (review_record.get('cases') or {}).items()
        if isinstance(entry, dict) and entry.get('decision') == 'DISAGREE'
    }
    accepted = {
        str(cid) for cid, entry in (review_record.get('cases') or {}).items()
        if isinstance(entry, dict) and entry.get('decision') == 'AGREE'
    }
    effective = {}
    for cid, entry in (claims.get('cases') or {}).items():
        if str(cid) in rejected or not isinstance(entry, dict):
            continue
        if not str(entry.get('ac_ref') or '').strip():
            continue
        effective[str(cid)] = {
            'requirement_id': str(entry.get('requirement_id') or ''),
            'ac_ref': str(entry.get('ac_ref') or '').strip(),
            'ac_reason': str(entry.get('ac_reason') or '').strip(),
            'confirmed': str(cid) in accepted,
        }
    payload = {
        'schema_version': 'BANK_V1_AC_EFFECTIVE_V1',
        'run_id': str(run_id),
        'source': 'ac_ref.json MINUS human DISAGREE',
        'original_uat_modified': False,
        'counts': {
            'generated': sum(1 for e in (claims.get('cases') or {}).values()
                             if isinstance(e, dict) and str(e.get('ac_ref') or '').strip()),
            'rejected': len(rejected),
            'confirmed': len(accepted),
            'effective': len(effective),
        },
        'cases': effective,
    }
    dest = Path(folder) / 'bank_v1' / 'ac_effective.json'
    temp = dest.with_name('.' + dest.name + '.' + str(os.getpid()) + '.tmp')
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)


def _uat_bank_human_review_paths(folder, run_id):
    """Verified Run-local human audit path; never use a folder display name as ID."""
    verified = _uat_bank_verified_folder(run_id)
    if verified is None or verified.resolve() != Path(folder).resolve():
        raise ValueError("人工 AC 审核的 Run ID 与目录不一致；拒绝读写。")
    bank_folder = verified / "bank_v1"
    if not bank_folder.is_dir() or bank_folder.is_symlink():
        raise ValueError("本 Run 没有可信的 bank_v1 目录。")
    dest = bank_folder / "human_evidence_review.json"
    if dest.is_symlink():
        raise ValueError("人工 AC 审核文件是符号链接，拒绝跨目录读取。")
    original = verified / "Requirements_Base.json"
    cases = verified / "UAT_Final.xlsx"
    if not original.is_file() or not cases.is_file() or original.is_symlink() or cases.is_symlink():
        raise ValueError("缺少可信的原始 Requirement 或 Final UAT。")
    def sha256_file(path):
        digest = hashlib.sha256()
        with path.open('rb') as stream:
            for data in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(data)
        return digest.hexdigest()
    return dest, {
        "requirements_base_sha256": sha256_file(original),
        "uat_final_sha256": sha256_file(cases),
    }


def _uat_bank_read_human_review(folder, run_id):
    """Read verified decisions independently of Validator PASS/FAIL and original Excel."""
    dest, signatures = _uat_bank_human_review_paths(folder, run_id)
    if not dest.is_file():
        return {
            "schema_version": "BANK_V1_HUMAN_EVIDENCE_REVIEW_V1",
            "run_id": str(run_id), **signatures,
            "decisions": [], "events": [],
        }
    record = json.loads(dest.read_text(encoding='utf-8-sig'))
    if (not isinstance(record, dict)
            or record.get('schema_version') != 'BANK_V1_HUMAN_EVIDENCE_REVIEW_V1'
            or str(record.get('run_id')) != str(run_id)
            or any(record.get(key) != value for key, value in signatures.items())
            or not isinstance(record.get('decisions'), list)
            or not isinstance(record.get('events'), list)):
        raise ValueError('人工核验记录版本、Run ID 或源文件指纹不一致；已拒绝复用旧结论。')
    return record


def _uat_bank_human_candidate_key(case_id, requirement_id, candidate):
    """Stable identification based on actual Case/Requirement and Base JSON AC text."""
    source_path = str(candidate.get('source_path') or '').strip()
    ac_text = str(candidate.get('text') or '').strip()
    if not case_id or not requirement_id or not source_path or not ac_text:
        raise ValueError('没有可信的案例身份或 AC 原文位置，不能人工确认。')
    return hashlib.sha256(json.dumps(
        [str(case_id), str(requirement_id), source_path, ac_text],
        ensure_ascii=False, separators=(',', ':')).encode('utf-8')).hexdigest()


def _uat_bank_write_human_decision(run_id, case_id, requirement_id, candidate, decision, note=''):
    """Only the explicitly EDITABLE Run may store human decisions. Never change Excel."""
    if decision not in ('CONFIRMED', 'REJECTED', 'PENDING'):
        raise ValueError('不支持的人工审核决定。')
    active_summary = st.session_state.get('last_run_summary') or {}
    if str(active_summary.get('run_id') or '') != str(run_id):
        raise RuntimeError('当前工作台不是这条 Run；历史预览不能写入人工审核记录。')
    if st.session_state.get('last_run_status') == 'running':
        raise RuntimeError('生成中不能修改审核结果。')
    live_job = _uat_read_active_job(PROJECT_ROOT)
    if live_job and live_job.get('status') in ('running', 'starting'):
        raise RuntimeError('后台生成仍在运行，请先结束生成后再审核。')
    folder = _uat_bank_verified_folder(run_id)
    if folder is None:
        raise RuntimeError('目标 Run 无法验证；已阻止写入。')
    # Re-read the authoritative cached-or-rebuilt audit on EVERY write, so a
    # stale client widget cannot approve an AC for the wrong Case/Requirement.
    report = _uat_bank_load_or_build_audit(folder, 'Final')
    evidence_case = next((item for item in (report or {}).get('case_results', [])
                          if str(item.get('case_id')) == str(case_id)
                          and str(item.get('requirement_id')) == str(requirement_id)), None)
    key = _uat_bank_human_candidate_key(case_id, requirement_id, candidate)
    in_audit = evidence_case is not None and any(
        _uat_bank_human_candidate_key(case_id, requirement_id, ac) == key
        for ac in (evidence_case.get('candidate_acceptance_criteria') or [])
    )
    # An attribution card points at a real acceptance_criteria item of the SAME
    # requirement, which the keyword candidate list may not contain. Accept it
    # only when the referenced item exists AND the stored text matches exactly.
    requirement = (_uat_bank_load_requirement_index(folder)
                   .get(str(requirement_id or '')) or {})
    marker = str(candidate.get('original_list_marker') or '').strip()
    expected_text = (requirement.get('acs') or {}).get(marker, '')
    known_attribution = bool(
        marker and expected_text
        and str(candidate.get('text') or '').strip() == expected_text.strip()
    )
    if not (in_audit or known_attribution):
        raise RuntimeError('这条 Case/AC 已不在本 Run 的当前需求或审计候选中，拒绝保存过期选择。')
    record = _uat_bank_read_human_review(folder, run_id)
    note = str(note or '').strip()[:3000]
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    item = {
        'candidate_key': key,
        'case_id': str(case_id), 'requirement_id': str(requirement_id),
        'ac_source_path': str(candidate.get('source_path')),
        'ac_source_label': str(candidate.get('label') or ''),
        'ac_text_sha256': hashlib.sha256(str(candidate.get('text')).strip().encode('utf-8')).hexdigest(),
        'decision': decision, 'review_note': note, 'reviewed_at': now,
    }
    decisions = [entry for entry in record['decisions']
                 if isinstance(entry, dict) and entry.get('candidate_key') != key]
    decisions.append(item)
    record['decisions'] = decisions
    # Append-only event trail includes the previous decision, when present.
    record['events'].append({**item, 'event': 'HUMAN_AC_DECISION'})
    record['updated_at'] = now
    dest, _ = _uat_bank_human_review_paths(folder, run_id)
    temp = dest.with_name('.' + dest.name + '.' + str(os.getpid())
                          + '.' + str(time.time_ns()) + '.tmp')
    try:
        with temp.open('x', encoding='utf-8') as output:
            json.dump(record, output, ensure_ascii=False, indent=2)
        os.replace(temp, dest)
    finally:
        temp.unlink(missing_ok=True)
    return item


def _uat_ui_review_diff_table(rows, originals, *, height=320):
    """已保存审核案例的只读表格：人工改过的内容标红，Case ID 后加红字「已修改」。

    与原始 UAT_Final.xlsx 逐字段比较；仅展示层着色，不修改任何文件。
    """
    from html import escape as _escape

    rows = [row for row in (rows or []) if isinstance(row, dict)]
    if not rows:
        st.caption(ui_t('暂无明细。'))
        return

    def norm(value):
        return re.sub(r'\s+', ' ', str(value if value is not None else '')).strip()

    originals_by_id = {}
    for item in originals or []:
        if not isinstance(item, dict):
            continue
        cid = str(item.get('Test Case ID') or item.get('test_case_id') or '').strip()
        if cid:
            originals_by_id[cid] = item

    case_keys = ('Test Case ID', 'test_case_id', '案例编号')
    derived_keys = ('已确认 AC', '已否决 AC')
    headings = list(dict.fromkeys(str(key) for row in rows for key in row))
    widths = {}
    for col in headings:
        longest = len(col) * 8
        for row in rows[:200]:
            value = row.get(col)
            if value is not None:
                longest = max(longest, min(len(str(value)), 320) * 8)
        widths[col] = int(min(520, max(150, longest)))

    red = 'color:#dc2626;'
    parts = ['<div style="max-height:' + str(int(height)) + 'px;overflow:auto;'
             'border:1px solid rgba(125,139,160,.23);border-radius:10px">',
             '<table style="border-collapse:collapse;table-layout:fixed;'
             'font-size:.86rem;line-height:1.6">',
             '<colgroup>' + ''.join('<col style="width:' + str(widths[col]) + 'px">'
                                    for col in headings) + '</colgroup>',
             '<thead><tr>']
    for col in headings:
        parts.append('<th style="position:sticky;top:0;z-index:1;'
                     'background:var(--secondary-background-color);text-align:left;'
                     'padding:9px 11px;border-bottom:1px solid #ccc;white-space:normal;'
                     'overflow-wrap:anywhere">' + _escape(col) + '</th>')
    parts.append('</tr></thead><tbody>')
    for row in rows:
        case_id = ''
        for key in case_keys:
            if row.get(key):
                case_id = str(row.get(key)).strip()
                break
        original = originals_by_id.get(case_id) or {}
        changed = any(
            col in original and norm(row.get(col)) != norm(original.get(col))
            for col in headings if col not in derived_keys)
        for col in headings:
            value = row.get(col)
            text = '' if value is None else str(value)
            cell = _escape(text)
            if col in case_keys and changed:
                cell = (cell + ' <span style="' + red
                        + 'font-weight:700">已修改</span>')
            elif (col not in derived_keys and col in original
                  and norm(value) != norm(original.get(col))):
                cell = '<span style="' + red + 'font-weight:600">' + _escape(text) + '</span>'
            parts.append('<td style="vertical-align:top;padding:9px 11px;'
                         'border-bottom:1px solid rgba(128,142,161,.15);'
                         'white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word">'
                         + cell + '</td>')
        parts.append('</tr>')
    parts.append('</tbody></table></div>')
    st.markdown(''.join(parts), unsafe_allow_html=True)


def _uat_ui_wrapped_readonly_table(rows, *, height=420, scroll=True):
    """Presentation only: render every cell in full with wrapping.

    The native ``st.dataframe`` uses a virtualised grid that truncates long
    cells and forces horizontal scrolling; business reviewers cannot read a
    full Test Case there. This renders a real HTML table instead, with a fixed
    layout proportional to each column's content so text wraps inside the page
    width instead of being cut off. Source data is never altered.
    """
    from html import escape as _escape

    original = rows
    was_frame = hasattr(rows, 'to_dict')
    if was_frame:
        rows = rows.to_dict(orient='records')
    rows = [r for r in (rows or []) if isinstance(r, dict)]
    if not rows:
        if (not was_frame and original
                and not isinstance(original, (str, bytes))):
            # Unknown row shape: fall back to the native viewer rather than
            # silently showing nothing.
            st.dataframe(original, use_container_width=True, hide_index=True)
            return
        st.caption(ui_t('暂无明细。'))
        return

    headings = list(dict.fromkeys(str(k) for row in rows for k in row.keys()))
    # Content-driven column widths in pixels. Long business fields get a wide
    # cell so the text reads in a few lines instead of one tall narrow column.
    # The table is allowed to be wider than the page: the wrapper then offers a
    # horizontal scrollbar, which is strictly better than truncating a field.
    widths = {}
    for col in headings:
        longest = len(col) * 8
        for row in rows[:200]:
            value = row.get(col)
            if value is not None:
                longest = max(longest, min(len(str(value)), 320) * 8)
        widths[col] = int(min(520, max(150, longest)))

    container = ('<div style="border:1px solid rgba(125,139,160,.23);border-radius:10px;'
                 + ('max-height:' + str(int(height)) + 'px;overflow:auto'
                    if scroll else 'overflow:visible')
                 + '">')
    html_parts = [
        container,
        '<table style="border-collapse:collapse;table-layout:fixed;'
        'font-size:.86rem;line-height:1.6">',
        '<colgroup>' + ''.join(
            '<col style="width:' + str(widths[col]) + 'px">'
            for col in headings) + '</colgroup>',
        '<thead><tr>',
    ]
    for col in headings:
        html_parts.append(
            '<th style="position:sticky;top:0;z-index:1;'
            'background:var(--secondary-background-color);text-align:left;'
            'padding:9px 11px;border-bottom:1px solid #ccc;'
            'white-space:normal;overflow-wrap:anywhere;vertical-align:bottom">'
            + _escape(col) + '</th>')
    html_parts.append('</tr></thead><tbody>')
    for row in rows:
        html_parts.append('<tr>')
        for col in headings:
            value = row.get(col)
            displayed = '' if value is None else str(value)
            html_parts.append(
                '<td style="vertical-align:top;padding:9px 11px;'
                'border-bottom:1px solid rgba(128,142,161,.15);'
                'white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word">'
                + _escape(displayed) + '</td>')
        html_parts.append('</tr>')
    html_parts.append('</tbody></table></div>')
    st.markdown(''.join(html_parts), unsafe_allow_html=True)


def _uat_bank_show_evidence_audit(run_id, *, small=False):
    """Compact banking evidence viewer. Explicit writes only in active Run."""
    folder = _uat_bank_verified_folder(run_id)
    if folder is None or not (folder / 'bank_v1' / 'scenario_plan.json').is_file():
        return
    english = st.session_state.get('ui_language') == 'English'
    suffix = '_history_readonly' if small else '_active'
    try:
        report = _uat_bank_load_or_build_audit(folder, 'Final')
    except (OSError, ValueError, TypeError, ImportError, KeyError) as exc:
        st.warning(('银行证据审计未完成，未擅自标记 PASS：' if not english else
                    'Evidence audit unavailable: ') + str(exc))
        return
    if not isinstance(report, dict):
        return
    # Preserve the previously existing Initial-side audit, not its score.
    if (folder / 'UAT_Initial.xlsx').is_file():
        try:
            _uat_bank_load_or_build_audit(folder, 'Initial')
        except (OSError, ValueError, TypeError, ImportError, KeyError) as exc:
            st.caption('Initial 独立证据审计尚不可用：' + str(exc))
    try:
        human = _uat_bank_read_human_review(folder, run_id)
        human_error = ''
    except (OSError, ValueError, TypeError, UnicodeError) as exc:
        human = {'decisions': [], 'events': []}
        human_error = str(exc)
        st.warning('人工确认记录暂不可用，已禁用写入：' + human_error)
    # Only the actual editable workspace may confirm/reject. A history preview
    # NEVER gains this permission, even if the selected ID matches its picker.
    summary = st.session_state.get('last_run_summary') or {}
    editable = (not small and not human_error and
                str(summary.get('run_id') or '') == str(run_id)
                and st.session_state.get('last_run_status') != 'running')

    results = report.get('case_results') or []
    if results:
        with st.expander('📋 查看全部案例 AC 映射明细（完整表格）' if not english
                         else 'Full Case-to-AC Mapping Table', expanded=False):
            table_rows = []
            for entry in results:
                info = entry.get('evidence') or {}
                acs = entry.get('candidate_acceptance_criteria') or []
                table_rows.append({
                    'Case ID': entry.get('case_id', ''),
                    'Requirement ID': entry.get('requirement_id', ''),
                    '明确 AC ID': entry.get('acceptance_criterion_id') or '未提供',
                    'AC 候选数': len(acs),
                    '候选原文序号': '、'.join(str(c.get('label') or '') for c in acs),
                    'Base AC 位置': '、'.join(str(c.get('source_path') or '') for c in acs),
                    '状态': entry.get('status', ''),
                    'AC 逐条核验': (entry.get('ac_verification') or {}).get('status', ''),
                    '设计核验': entry.get('status_v2', ''),
                    '证据来源': info.get('provenance') or '未注明',
                    'Base 结构化文本行': info.get('source_line') or '—',
                    '检查原因': entry.get('validation_reason', ''),
                })
            _uat_ui_wrapped_readonly_table(table_rows,
                                         height=min(380, 80 + len(table_rows) * 80))
        with st.expander('🧾 查看人工确认/否决完整记录' if not english
                         else 'Human AC Review History', expanded=False):
            st.caption(ui_t('记录独立于原始评分和原始 UAT；确认 AC 不会把 Validator NEEDS_EVIDENCE 自动改为 PASS。'))
            if human.get('events'):
                _uat_ui_wrapped_readonly_table(list(reversed(human['events']))[:300],
                                             height=300)
            else:
                st.info(ui_t('尚无人工确认或否决记录。'))
    else:
        st.info(ui_t('该 Run 没有可核验的原始 Test Case。'))

    report_path = folder / 'bank_v1' / 'final_evidence_audit.json'
    if report_path.is_file() and not report_path.is_symlink():
        st.download_button('下载本 Run 的独立证据审计 JSON' if not english
                           else 'Download independent evidence JSON',
                           data=report_path.read_bytes(),
                           file_name=str(run_id) + '_bank_evidence_audit.json',
                           mime='application/json', on_click='ignore',
                           key='uat_bank_audit_download_' + str(run_id) + suffix)

    with st.expander('🧭 Planner 全部场景与 Pending 原因' if not english
                     else '🧭 Planner Scenarios & Pending Reasons', expanded=False):
        try:
            plan = json.loads((folder / 'bank_v1' / 'scenario_plan.json').read_text(encoding='utf-8'))
            plan_rows = []
            for req in plan.get('requirements', []):
                for item in req.get('scenario_candidates', []):
                    plan_rows.append({
                        'Requirement': item.get('requirement_id', req.get('requirement_id', '')),
                        'Risk ID': item.get('risk_id', ''),
                        '状态': item.get('status', ''),
                        'AC（原文编号）': item.get('acceptance_criterion_id')
                                         or item.get('source_criterion_label') or '未明确编号',
                        'AC 来源位置': item.get('source_criterion_path') or '—',
                        '原始 AC 内容': item.get('source_criterion_text') or '',
                        '原文证据': item.get('evidence_quote') or '',
                        '判断理由': item.get('status_reason') or
                                    '旧 Run 未记录逐场景判断原因；不自动认定通过。',
                    })
            if plan_rows:
                supported = sum(str(r['状态']) == 'SUPPORTED' for r in plan_rows)
                st.caption(ui_t(f'场景总数：{len(plan_rows)} · SUPPORTED：{supported} · 待确认/其他：{len(plan_rows)-supported}'))
                chosen = st.selectbox(ui_t('选择风险场景查看简要结论'), range(len(plan_rows)),
                                      format_func=lambda i: str(plan_rows[i]['Requirement'])
                                          + ' · ' + str(plan_rows[i]['Risk ID'])
                                          + ' · ' + str(plan_rows[i]['状态']),
                                      key='uat_bank_planner_choice_' + str(run_id) + suffix)
                chosen_row = plan_rows[chosen]
                st.write(ui_t('**原始 AC：**'), chosen_row['AC（原文编号）'], ' · ',
                         chosen_row['原始 AC 内容'] or ui_t('无直接关联 AC'))
                st.write(ui_t('**判断依据：**'), chosen_row['判断理由'])
                with st.expander(ui_t('查看所有场景、原文及详细证据'), expanded=False):
                    _uat_ui_wrapped_readonly_table(plan_rows,
                                                 height=min(380, 80 + len(plan_rows) * 80))
            else:
                st.info(ui_t('此 Run 的 Planner 没有记录风险候选场景。'))
        except (OSError, ValueError, TypeError, KeyError) as exc:
            st.warning('无法读取 Planner 审计文件：' + str(exc))


@st.fragment
def _uat_bank_evidence_active_fragment(run_id):
    """Case selection and human buttons rerun ONLY this bank-audit fragment."""
    _uat_bank_show_evidence_audit(run_id, small=False)


def _uat_render_post_generation_gaps(run_folder, run_id):
    """生成后需求缺口复检（只读展示，默认折叠）。"""
    rows = _uat_run_post_generation_gaps(run_folder)
    if not rows:
        return
    # 与生成前已回答的问题去重（按问题文本归一化比对）。
    answered = set()
    record_path = (Path(run_folder) / 'bank_v1' / 'preflight_clarifications.json'
                   if run_folder else None)
    if record_path is not None and record_path.is_file():
        try:
            record = json.loads(record_path.read_text(encoding='utf-8'))
        except (OSError, ValueError, UnicodeError):
            record = {}
        for question in (record.get('questions') or []):
            answer = str((record.get('answers') or {}).get(
                str(question.get('gap_id') or '')) or '').strip()
            if answer:
                answered.add(re.sub(r'\s+', '', str(question.get('question') or '')))
    unique = [gap for gap in rows
              if re.sub(r'\s+', '', gap['question']) not in answered]
    if not unique:
        return
    english = st.session_state.get('ui_language') == 'English'
    table = [{
        'Requirement': gap['requirement_id'],
        ('Gap type' if english else '缺口类型'): gap['gap_type'],
        ('Question' if english else '问题'): gap['question'],
        ('Source (verbatim)' if english else '依据（原文）'): gap['source_quote'] or '—',
        ('Status' if english else '处理状态'): (
            ('Pending confirmation (blocking)' if gap['blocking']
             else 'Pending confirmation (hint)') if english
            else ('待确认（阻塞）' if gap['blocking'] else '待确认（提示）')),
    } for gap in unique]
    with st.expander(
            ('🔎 生成后需求缺口复检（' + str(len(table)) + ' 条）' if not english
             else '🔎 Post-generation requirement gaps (' + str(len(table)) + ')'),
            expanded=False):
        st.caption('由本 Run 的 bank_v1/requirement_gaps_v2.json 读取；只展示，不调用模型、'
                   '不改 Final Excel。与生成前已回答的问题已去重。'
                   if not english else
                   'Read from this Run\'s requirement_gaps_v2.json. Display only.')
        _uat_ui_wrapped_readonly_table(table, height=min(360, 90 + len(table) * 70))


_PREFLIGHT_PRIMARY_STATUSES = (
    'ANSWERED', 'ANSWERED_BY_AC', 'PARTIALLY_ANSWERED',
    'OPTIONAL_RISK_SUGGESTION', 'DEFERRED', 'PENDING', 'SKIPPED',
)


def _uat_preflight_snapshot(run_folder):
    """One Run-local snapshot for the 02 title, question list and quality rows.

    Historical records written before the classification schema have no
    ``classification`` field. They are shown from their original statuses and
    explicitly marked "历史分类未计算"; no new model inference is implied.
    """
    if run_folder is None:
        return None
    folder = Path(run_folder)
    path = folder / 'bank_v1' / 'preflight_clarifications.json'
    if not path.is_file() or path.is_symlink():
        return None
    try:
        record = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError, UnicodeError):
        return None
    if not isinstance(record, dict):
        return None
    decision = str(record.get('decision') or '')
    questions = [item for item in (record.get('questions') or [])
                 if isinstance(item, dict)]
    answers = record.get('answers') if isinstance(record.get('answers'), dict) else {}
    empty_counts = {name: 0 for name in _PREFLIGHT_PRIMARY_STATUSES}
    if decision == 'not_needed':
        return {
            'record': record, 'decision': decision, 'questions': [],
            'rows': [], 'supplements': [], 'counts': empty_counts,
            'total': 0, 'status_sum': 0, 'consistent': True,
            'blocking_count': 0, 'classification_status': 'NOT_NEEDED',
            'historical_unclassified': False,
            'labels': {}, 'answers': answers,
        }
    if decision not in ('answered', 'skipped', 'auto_answered', 'reused_answers'):
        return None

    approved = {}
    applied_path = folder / 'bank_v1' / 'clarifications_applied.json'
    if applied_path.is_file() and not applied_path.is_symlink():
        try:
            loaded = json.loads(applied_path.read_text(encoding='utf-8'))
            if isinstance(loaded, dict):
                approved = loaded
        except (OSError, ValueError, UnicodeError):
            approved = {}
    if not approved:
        approved = {'by_requirement': {}}
        for question in questions:
            identity = str(question.get('gap_id') or question.get('question_id') or '')
            answer = str(answers.get(identity) or '').strip()
            if identity and answer:
                approved['by_requirement'].setdefault(
                    str(question.get('requirement_id') or ''), []).append({
                        'question': question.get('question') or '',
                        'answer': answer,
                        'source_quote': question.get('source_quote') or '',
                    })

    requirements = []
    base_path = folder / 'Requirements_Base.json'
    if base_path.is_file() and not base_path.is_symlink():
        try:
            base = json.loads(base_path.read_text(encoding='utf-8'))
            requirements = (base.get('requirements') or []) if isinstance(base, dict) else []
        except (OSError, ValueError, UnicodeError):
            requirements = []

    labels = {}
    supplements = []
    historical = bool(questions) and not any(
        str(item.get('classification') or '').strip() for item in questions)
    if historical:
        # Do not re-classify an old record with the new schema. Keep the
        # original status; only an already-validated answer is shown as answered.
        rows = []
        for question in questions:
            row = dict(question)
            status = str(question.get('status') or 'PENDING').upper()
            embedded = str(question.get('validation_status') or '').upper()
            qid = str(question.get('gap_id') or question.get('question_id') or '')
            if not str(row.get('answer') or '').strip() and qid:
                row['answer'] = str(answers.get(qid) or '')
            if embedded == 'ANSWERED_VALID':
                status = 'ANSWERED'
            elif embedded == 'SKIPPED':
                status = 'SKIPPED'
            elif str(row.get('answer') or '').strip():
                status = 'ANSWERED'
            elif status not in _PREFLIGHT_PRIMARY_STATUSES:
                status = 'PENDING'
            row['status'] = status
            rows.append(row)
        counts = {name: sum(1 for item in rows if item['status'] == name)
                  for name in _PREFLIGHT_PRIMARY_STATUSES}
        classification_status = 'NOT_COMPUTED_LEGACY'
        blocking_count = None
    else:
        try:
            from bank_uat.clarifications import STATUS_LABELS, classify_questions
            classified = classify_questions(questions, requirements=requirements,
                                            approved_answers=approved, decision=decision)
        except (ImportError, TypeError, ValueError, AttributeError, KeyError):
            return None
        rows = classified['questions']
        supplements = classified['supplements']
        counts = {name: int((classified.get('counts') or {}).get(name) or 0)
                  for name in _PREFLIGHT_PRIMARY_STATUSES}
        labels = STATUS_LABELS
        classification_status = 'COMPUTED'
        blocking_count = sum(
            1 for item in rows
            if item.get('blocking')
            and str(item.get('classification') or '').upper()
            in ('BLOCKING_GAP', 'PARTIALLY_ANSWERED')
            and item.get('status') not in ('ANSWERED', 'SKIPPED'))
    total = len(rows)
    status_sum = sum(counts.values())
    return {
        'record': record, 'decision': decision, 'questions': questions,
        'rows': rows, 'supplements': supplements, 'counts': counts,
        'total': total, 'status_sum': status_sum,
        'consistent': total == status_sum,
        'blocking_count': blocking_count,
        'classification_status': classification_status,
        'historical_unclassified': historical,
        'labels': labels, 'answers': answers,
    }


def _uat_preflight_title(snapshot):
    """Title text derived exclusively from one snapshot (ZH / EN)."""
    if not snapshot:
        return ''
    english = st.session_state.get("ui_language") == "English"
    counts = snapshot['counts']
    total = snapshot['total']
    if snapshot['classification_status'] == 'NOT_NEEDED':
        return ('🧩 Requirement clarifications · 0 questions (nothing to add)'
                if english else
                '🧩 需求澄清记录 · 共 0 个问题（无需补充）')
    parts = []
    labels = (
        ('ANSWERED', '已回答 ', 'Answered '),
        ('ANSWERED_BY_AC', '已由 AC 回答 ', 'Answered by AC '),
        ('PARTIALLY_ANSWERED', '部分已回答 ', 'Partially answered '),
        ('OPTIONAL_RISK_SUGGESTION', '可选建议 ', 'Optional suggestions '),
        ('DEFERRED', '暂缓确认 ', 'Deferred '),
        ('PENDING', '待确认 ', 'Pending '),
        ('SKIPPED', '已跳过 ', 'Skipped '),
    )
    for key, zh_label, en_label in labels:
        if counts.get(key):
            parts.append((en_label if english else zh_label) + str(counts[key]))
    detail = (' · '.join(parts) if parts
              else ('No issues' if english else '无问题'))
    if snapshot['consistent']:
        consistency = (('Status total ' if english else '状态合计 ')
                       + str(snapshot['status_sum']))
    else:
        consistency = (
            ('Count mismatch: total ' + str(total) + ' ≠ status sum '
             + str(snapshot['status_sum']))
            if english else
            ('统计异常：总数 ' + str(total) + ' ≠ 状态合计 '
             + str(snapshot['status_sum'])))
    if snapshot['historical_unclassified']:
        prefix = ('🧩 Requirement clarifications · legacy schema · raw records '
                  if english else
                  '🧩 需求澄清记录 · 历史分类未计算（旧 Schema） · 原始记录 ')
    else:
        prefix = ('🧩 Requirement clarifications · ' if english
                  else '🧩 需求澄清记录 · ')
    decision_label = (
        {'answered': 'Answered', 'reused_answers': 'Answered',
         'skipped': 'Skipped', 'auto_answered': 'Auto-continued'}
        if english else
        {'answered': '已补充', 'reused_answers': '已补充',
         'skipped': '已跳过', 'auto_answered': '自动继续'}
    ).get(str(snapshot.get('decision') or ''), '')
    decision_part = (' · ' + decision_label) if decision_label else ''
    return (prefix + ('Total ' if english else '共 ') + str(total)
            + (' questions' if english else ' 个问题')
            + decision_part + ' · ' + consistency + ' · ' + detail)


def _uat_preflight_quality_rows(run_folder):
    """Quality-summary rows; same snapshot as the 02 title and list."""
    snapshot = _uat_preflight_snapshot(run_folder)
    if not snapshot:
        return []
    counts = snapshot['counts']
    total = snapshot['total']
    if snapshot['classification_status'] == 'NOT_NEEDED':
        return [{
            'name': 'Preflight 澄清问题',
            'result': '0 条（需求信息足够，无需补充）',
            'meaning': '本次生成前没有向用户索取补充信息。',
        }]
    if snapshot['historical_unclassified']:
        return [{
            'name': 'Preflight 澄清问题',
            'result': ('共 ' + str(total) + ' 条（历史原始记录；历史分类未计算）'
                       + ' · 已回答 ' + str(counts.get('ANSWERED', 0))
                       + ' / 待确认 ' + str(counts.get('PENDING', 0))),
            'meaning': '旧 Schema 没有 classification 字段；这里只展示原始记录，'
                       '不把新模型的只读推断冒充历史结论。',
        }, {
            'name': 'Preflight 阻断性 Gap',
            'result': '未计算（旧 Schema 无分类字段）',
            'meaning': '阻断性 Gap 需要 classification=BLOCKING_GAP 才能统计；'
                       '不能用待确认问题数代替。',
        }]
    summary = ('共 ' + str(total) + ' 条'
               + '（状态合计 ' + str(snapshot['status_sum']) + '）'
               + '：已回答 ' + str(counts.get('ANSWERED', 0))
               + ' / 已由 AC 回答 ' + str(counts.get('ANSWERED_BY_AC', 0))
               + ' / 部分已回答 ' + str(counts.get('PARTIALLY_ANSWERED', 0))
               + ' / 可选建议 ' + str(counts.get('OPTIONAL_RISK_SUGGESTION', 0))
               + ' / 暂缓确认 ' + str(counts.get('DEFERRED', 0))
               + ' / 待确认 ' + str(counts.get('PENDING', 0))
               + ' / 已跳过 ' + str(counts.get('SKIPPED', 0)))
    if not snapshot['consistent']:
        summary += '（统计异常）'
    return [{
        'name': 'Preflight 澄清问题',
        'result': summary,
        'meaning': '标题、逐条问题列表和本行来自同一份当前 Run 的 Preflight 记录；'
                   '问题总数等于所有互斥主要状态之和。',
    }, {
        'name': 'Preflight 阻断性 Gap',
        'result': str(snapshot['blocking_count'] or 0) + ' 条',
        'meaning': '阻断性 Gap 只统计真正缺少可测事实、仍未解决的问题；'
                   '它不等于待确认问题数（待确认还包含部分回答、暂缓等其他状态）。',
    }]


def _uat_render_preflight_record(run_folder):
    """在 02 展示本次 Run 的需求澄清记录（问了什么 / 答了什么 / 选了什么）。

    身份对齐顺序：gap_id → 问题原文 → 原文引用，再与 Run 内
    clarifications_applied.json 的已提交回答逐条核对；不伪造任何匹配。
    """
    # 当前没有可信 Run 目录时，展示层不能把 None 传入 Path()。
    # 仅跳过不存在的只读记录；不改变生成结果、审核状态或任何 Gate。
    if run_folder is None:
        return
    folder = Path(run_folder)
    snapshot = _uat_preflight_snapshot(folder)
    if not snapshot:
        return
    decision = str(snapshot.get('decision') or '')
    english = st.session_state.get('ui_language') == 'English'
    if decision == 'not_needed':
        st.caption('✅ 需求信息足够：本次没有向用户索取补充信息。'
                   if not english else
                   '✅ Requirement was sufficient; no clarification was requested.')
        return
    rows_all = snapshot['rows']
    supplements = snapshot['supplements']
    counts = snapshot['counts']
    record = snapshot['record']
    labels = snapshot['labels'] or {
        'ANSWERED': '已回答', 'PENDING': '待确认', 'SKIPPED': '已跳过',
        'ANSWERED_BY_AC': '已由 AC 回答',
        'PARTIALLY_ANSWERED': '部分已回答',
        'DEFERRED': '暂缓确认',
        'OPTIONAL_RISK_SUGGESTION': '可选风险建议',
    }
    with st.expander(_uat_preflight_title(snapshot), expanded=False):
        st.caption('选择：' + ('已补充并生成' if decision in ('answered', 'reused_answers')
                               else '自动继续（无需补充）' if decision == 'auto_answered'
                               else '跳过，按原文生成')
                   + ('　·　合并版需求已进入增强' if record.get('applied_to_requirement')
                      else '　·　本次未合并，使用原始需求'))
        if snapshot['historical_unclassified']:
            st.caption(ui_t('⚠️ 历史分类未计算：旧 Schema 没有 classification 字段；'
                       '下面只显示原始记录状态，不把新模型的只读推断冒充历史结论。'))
        else:
            st.caption('阻断性 Gap：' + str(snapshot['blocking_count'] or 0)
                       + ' 条　·　待确认问题：' + str(counts.get('PENDING', 0))
                       + ' 条。二者口径不同：阻断性 Gap 只统计真正缺少可测事实、'
                         '仍未解决的问题，不等于待确认问题数。')
        _has_answer_validation = any(
            str(question.get('validation_status')
                or (question.get('validation') or {}).get('status') or '')
            for question in rows_all)
        if not _has_answer_validation and any(
                str(question.get('answer') or '').strip() for question in rows_all):
            st.caption(ui_t('⚠️ 历史记录：本 Run 的澄清回答产生于业务相关性校验之前，'
                       '未经过新校验；不能视为已验证的业务事实。'))
        if not rows_all:
            st.info(ui_t('本次没有记录到问题。'))
            return
        for index, question in enumerate(rows_all, start=1):
            status = str(question.get('status') or 'PENDING')
            st.markdown(f'**{index}. {question.get("requirement_id") or "—"}　'
                        f'{question.get("gap_type") or ""}　·　'
                        f'{labels.get(status, status)}**')
            st.write(str(question.get('question') or ''))
            if question.get('source_quote'):
                st.caption('原文：' + str(question['source_quote'])[:240])
            answer = str(question.get('answer') or '').strip()
            if answer:
                st.markdown('**业务回答：** ' + answer)
            elif status == 'ANSWERED_BY_AC':
                st.markdown('**已由 AC 回答：** 原文第'
                            + str(question.get('ac_marker') or '—') + '条　'
                            + str(question.get('ac_text') or '')[:300])
                if question.get('answered_facts'):
                    st.caption('已回答事实：' + str(question['answered_facts'])[:300])
            elif status == 'PARTIALLY_ANSWERED':
                if question.get('answered_facts'):
                    st.markdown('**已回答：** ' + str(question['answered_facts'])[:400])
                if question.get('unanswered_facts'):
                    st.markdown('**仍需补充：** ' + str(question['unanswered_facts'])[:400])
                if question.get('ac_marker'):
                    st.caption('AC 原文：原文第' + str(question.get('ac_marker'))
                               + '条　' + str(question.get('ac_text') or '')[:240])
            elif status == 'DEFERRED':
                st.markdown('**状态：** 暂缓确认（未验证）。'
                            + str(question.get('reason') or ''))
            elif status == 'OPTIONAL_RISK_SUGGESTION':
                st.markdown('**状态：** 可选风险建议（非阻断）。'
                            + str(question.get('reason') or ''))
                if question.get('ac_marker'):
                    st.caption('AC 原文：原文第' + str(question.get('ac_marker'))
                               + '条　' + str(question.get('ac_text') or '')[:240])
                if question.get('unanswered_facts'):
                    st.caption('原文未规定（仅建议）：'
                               + str(question['unanswered_facts'])[:300])
            elif status == 'SKIPPED':
                st.markdown(ui_t('**业务回答：** 已跳过（按原文生成）'))
            else:
                st.markdown(ui_t('**业务回答：** 没回答 · 待确认'))
            if status in ('ANSWERED', 'PENDING') and question.get('reason'):
                st.caption(str(question.get('reason')))
        if supplements:
            with st.expander('🧾 已回答、但不属于当前问题列表的补充记录（'
                             + str(len(supplements)) + ' 条）', expanded=False):
                st.caption(ui_t('这些回答来自本 Run 已提交的澄清文件；当前问题列表里没有'
                           '同身份的问题，因此只作为补充记录展示，不强行归并。'))
                for index, item in enumerate(supplements, start=1):
                    st.markdown(f'**{index}. {item.get("requirement_id") or "—"}**')
                    if item.get('question'):
                        st.write(str(item['question']))
                    st.markdown('**业务回答：** ' + str(item.get('answer') or ''))


def _uat_render_clarification_panel(run_id):
    """Optional Requirement-clarification panel: questions only.

    Never invents answers, never rewrites the uploaded requirement, never
    blocks the other requirements. Unanswered items expire to
    NEEDS_CLARIFICATION through the store's timeout. No model call happens
    here: typing an answer only writes the Run-local clarification file.
    """
    if not run_id:
        return
    folder = _uat_bank_verified_folder(run_id)
    if folder is None:
        return
    try:
        from bank_uat.clarifications import ClarificationStore

        store = ClarificationStore(folder, run_id)
        store.expire_unanswered()
        data = store.load()
    except (OSError, ValueError, TypeError, ImportError, RuntimeError):
        return
    items = [item for item in data.get('items', [])
             if isinstance(item, dict) and item.get('status') != 'ANSWERED']
    if not items:
        return
    english = st.session_state.get('ui_language') == 'English'
    requirement_text = {}
    try:
        payload = json.loads(
            (folder / 'Requirements_Base.json').read_text(encoding='utf-8-sig'))
        requirements = (payload.get('requirements')
                        if isinstance(payload, dict) else payload) or []
        for item in requirements:
            if isinstance(item, dict):
                rid = str(item.get('requirement_id') or '')
                requirement_text[rid] = str(
                    item.get('description') or item.get('title') or '')
    except (OSError, ValueError, TypeError, UnicodeError):
        requirement_text = {}

    with st.expander(
            ('🧩 需求澄清（' + str(len(items)) + ' 条待确认，可选）' if not english
             else '🧩 Requirement clarifications (' + str(len(items)) + ' pending, optional)'),
            expanded=False):
        st.caption('只提问、不代填答案；未回答不会阻断其他需求，也不修改上传原文。'
                   '5 分钟未回答会标记为 NEEDS_CLARIFICATION。'
                   if not english else
                   'Questions only. No answer is invented; unanswered items never block '
                   'other requirements and never modify the upload.')
        for item in items[:20]:
            question_id = str(item.get('question_id') or '')
            status = str(item.get('status') or '')
            st.markdown('**' + str(item.get('requirement_id') or '—') + ' · '
                        + str(item.get('gap_type') or '') + '**'
                        + ('　`' + status + '`' if status else ''))
            st.write(str(item.get('question') or ''))
            if item.get('source_quote'):
                st.caption('原文：' + str(item['source_quote'])[:240])
            answer_key = 'uat_clar_' + str(run_id) + '_' + question_id[:12]
            st.text_area(ui_t('业务回答（按原文保存）'), key=answer_key, height=70,
                         placeholder=ui_t('直接写业务答复；保存后按原文进入增强上下文'))
            left, right = st.columns(2)
            if left.button('✓ 保存并确认', key=answer_key + '_ok',
                           use_container_width=True):
                try:
                    store.answer(question_id, st.session_state.get(answer_key, ''),
                                 confirmed=True)
                    store.mark_conflicts(requirement_text)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    st.error('保存失败：' + str(exc))
                else:
                    st.rerun()
            if right.button('○ 暂不判断', key=answer_key + '_skip',
                            use_container_width=True):
                try:
                    store.skip(question_id)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    st.error('保存失败：' + str(exc))
                else:
                    st.rerun()


def _uat_render_current_run_results():
    """Draw this active Run's result once, with no history/other-Run substitution."""
    _view_summary = st.session_state.get('last_run_summary') or {}
    # The numbered Section 02 heading is rendered once by the caller.
    # A history detail must not create a second heading with the same name.
    if not _view_summary:
        if st.session_state.get('last_run_status') == 'running':
            st.info('⏳ 本次 UAT 正在后台生成。新结果完成后会出现在本区域；旧结果已隐藏，可在下方历史记录只读查看。'
                    if st.session_state.get('ui_language') == '中文' else
                    '⏳ New UAT is generating. Previous results are hidden but available in history below.')
        else:
            st.caption('尚未生成 UAT 测试案例。完成上方生成流程后，结果、银行专项核验与人工审核将在这里显示。'
                       if st.session_state.get('ui_language') == '中文'
                       else 'No UAT results yet. Generated cases, banking checks, and manual review will appear here.')
    if _view_summary.get('run_id'):
        _scope_label = ('历史可编辑工作台' if _view_summary.get('_uat_history_selection') else '当前工作台')
        _scope_label = (_scope_label if st.session_state.get('ui_language') == '中文' else
                        ('Editable historical workspace' if _view_summary.get('_uat_history_selection') else 'Active workspace'))
        st.markdown(
            '<div class="uat-run-scope">'
            + ('🤖 <b>AI 助手当前操作：</b>' if st.session_state.get('ui_language') == '中文'
               else '🤖 <b>Assistant writes to:</b> ')
            + _scope_label + ' · <code>' + str(_view_summary['run_id']) + '</code>'
            + ('<span>　|　历史列表仅查看，不会自动切换编辑对象。</span>'
               if st.session_state.get('ui_language') == '中文' else
               '<span>　|　History previews do not switch the editable Run.</span>')
            + '</div>', unsafe_allow_html=True,
        )
    render_last_run_summary()
    # 需求澄清记录（只读）：显示前面问过的全部问题与用户的回答。
    _uat_render_preflight_record(_uat_bank_verified_folder(
        str((st.session_state.get('last_run_summary') or {}).get('run_id') or '')))
    # 生成后缺口复检：只读面板，默认折叠，与生成前问答去重。
    _uat_render_post_generation_gaps(
        _uat_bank_verified_folder(
            str((st.session_state.get('last_run_summary') or {}).get('run_id') or '')),
        str((st.session_state.get('last_run_summary') or {}).get('run_id') or ''))
    # The original historical cases are rendered once by Section 03.
    # Rendering them here as well duplicated the historical workspace.

    # =========================================================
    # Excel 下载
    #
    # 下载最近一次运行生成的两份文件：
    # - UAT_Initial.xlsx
    # - UAT_Final.xlsx
    #
    # 文件路径来自 ai_main.py 本次运行日志，
    # 因此不会误下载旧版本固定文件。
    # =========================================================

    summary = (
        st.session_state
        .last_run_summary
    )

    if summary:

        initial_excel_path = (
            _resolve_project_file(
                summary.get(
                    "initial_excel_file",
                    ""
                )
            )
        )

        final_excel_path = (
            _resolve_project_file(
                summary.get(
                    "final_excel_file",
                    ""
                )
            )
        )

        if (
            initial_excel_path is not None
            and
            initial_excel_path.exists()
        ) or (
            final_excel_path is not None
            and
            final_excel_path.exists()
        ):

            st.divider()

            st.subheader(
                ui_t("本次运行 Excel 结果")
            )

            st.write(
                ui_t("Initial = Generator Agent 首次生成结果；"
                "Final = Reviewer Agent + Selective Repair 后结果。")
            )

            download_col1, download_col2 = (
                st.columns(2)
            )

            if (
                initial_excel_path is not None
                and
                initial_excel_path.exists()
            ):

                with download_col1:

                    st.markdown(
                        ui_t("#### Initial UAT")
                    )

                    st.caption(
                        ui_t("未经 Reviewer Agent 修改的原始生成结果")
                    )

                    st.download_button(
                        label=ui_t("下载 Initial UAT Excel"),
                        data=(
                            initial_excel_path
                            .read_bytes()
                        ),
                        file_name=(
                            "UAT_Initial.xlsx"
                        ),
                        mime=(
                            "application/"
                            "vnd.openxmlformats-officedocument."
                            "spreadsheetml.sheet"
                        ),
                        key="download_initial_uat",
                        on_click="ignore"
                    )

            else:

                download_col1.warning(
                    ui_t("未找到本次 Initial Excel 文件。")
                )

            _final_download_ok = False
            _final_download_reason = "FINAL_PATH_INVALID"
            if (final_excel_path is not None
                    and final_excel_path.exists()):
                _final_download_ok, _final_download_reason = (
                    _uat_final_download_eligibility(
                        final_excel_path.parent, final_excel_path))

            if (
                final_excel_path is not None
                and
                final_excel_path.exists()
                and
                _final_download_ok
            ):

                with download_col2:

                    st.markdown(
                        ui_t("#### Final UAT")
                    )

                    st.caption(
                        "Demo 模拟最终案例（未调用真实 Generator / Reviewer）"
                        if st.session_state.get("demo_mode") else
                        ui_t("Reviewer Agent + Selective Repair 后的最终结果")
                    )

                    st.download_button(
                        label=ui_t("下载 Final UAT Excel"),
                        data=(
                            final_excel_path
                            .read_bytes()
                        ),
                        file_name=(
                            "UAT_Final.xlsx"
                        ),
                        mime=(
                            "application/"
                            "vnd.openxmlformats-officedocument."
                            "spreadsheetml.sheet"
                        ),
                        key="download_final_uat",
                        on_click="ignore"
                    )

            else:

                if (final_excel_path is not None
                        and final_excel_path.exists()):
                    download_col2.warning(
                        ui_t("Final Excel 不作为正常交付提供：")
                        + str(_final_download_reason)
                        + ui_t("。请查看该 Run 的最终状态和审计信息。")
                    )
                else:
                    download_col2.warning(
                        ui_t("未找到本次 Final Excel 文件。")
                    )


    render_persistent_uat_table()
    # 助手浮动入口本身不应因任何内部异常而在页面上显示错误角标；
    # 出错时退化为不可用提示，其余页面照常工作。
    try:
        _render_run_scoped_chat_assistant()
    except Exception as _assistant_exc:  # noqa: BLE001 - UI must never crash here
        st.session_state['_uat_assistant_last_error'] = (
            type(_assistant_exc).__name__ + ': ' + str(_assistant_exc)[:200])
        with st.popover('🤖', help=ui_t('UAT AI 案例助手')):
            st.info(ui_t('助手暂时不可用；页面其余功能不受影响。'))




# Normal generation and even its FAILURE summary must remain visible when a
# history is selected. Only a deliberately opened historical editable Run has
# its full workbench moved immediately beneath the persistent history picker.
# Keep the Section 02 target in its normal position, even when editing a
# historical Run. Navigation never scrolls to a duplicate heading in history.
st.divider()
st.markdown('<div id="uat-results" class="uat-section-anchor"></div>', unsafe_allow_html=True)
st.markdown(ui_t('### 02 · 生成结果、AC 核验与人工审核'))
if not (st.session_state.get('last_run_summary') or {}).get('_uat_history_selection'):
    _uat_render_current_run_results()
else:
    st.caption('正在查看历史可编辑工作台；该 Run 的完整结果与审核内容显示在下方历史记录区域。'
               if st.session_state.get('ui_language') == '中文' else
               'An archived Run is open for editing; its detailed results and reviews appear below in History.')

# Persist the currently selected run after edits. The original Final Excel and
# all separate Run/chat archives remain unchanged by page reruns.
_uat_checkpoint()

# Normal generator progress/results (success OR failure) appear first.
# The always-available history selection is BELOW them; its chosen Run's
# original summary/cases/logs appear IMMEDIATELY AFTER that same selector.
# Ordinary history selection is read-only: let Streamlit rerun ONLY this
# fragment, not the uploader, sidebar, timing estimator or live Run workspace.
# Keep an explicitly opened editable historical workbench on the original
# full-script path: it invokes its own review fragment and restores sidebar
# state across full reruns. Do not nest its review fragment in another fragment.
@st.fragment
def _uat_render_history_preview_only():
    _render_historical_uat_cases_and_chats()

st.divider()
st.markdown('<div id="uat-history" class="uat-section-anchor"></div>', unsafe_allow_html=True)
st.markdown(ui_t('### 03 · 历史 Run、AI 助手与文件管理'))
st.caption('历史记录仅预览时不会改变当前 AI 助手操作的 Run；需显式切换才可编辑。'
           if st.session_state.get('ui_language') == '中文' else
           'Previewing a previous Run does not change the AI assistant’s target. Switch workspaces explicitly to edit.')
st.divider()
if (st.session_state.get('last_run_summary') or {}).get('_uat_history_selection'):
    _render_historical_uat_cases_and_chats()
else:
    _uat_render_history_preview_only()
# Also checkpoint edits made to an explicitly opened historical workbench.
_uat_checkpoint()

# Finish an ENTIRE blank-workbench Streamlit pass before launching AI.
# An immediate st.rerun() here would abort cleanup and could leave the last
# Run's widgets grey/stale throughout the next long model call. The 1-second
# one-shot fragment lets the clean UI (with inactive AI Chat) reach the browser
# first, then triggers a regular full rerun to start the selected pipeline.
@st.fragment(run_every="1s")
def _uat_launch_pending_after_clean_frame():
    if st.session_state.get('_uat_pending_pipeline_execute') not in ('new', 'resume'):
        return
    if st.session_state.pop('_uat_clean_generation_view_ready', False):
        st.rerun()
    st.session_state['_uat_clean_generation_view_ready'] = True


if st.session_state.get('_uat_pending_pipeline_execute') in ('new', 'resume'):
    _uat_launch_pending_after_clean_frame()
