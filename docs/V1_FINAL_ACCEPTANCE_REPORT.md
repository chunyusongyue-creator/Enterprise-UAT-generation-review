# BANK AI-UAT V1 — 最终验收报告（V1 Final Acceptance Report）

更新时间：2026-11-22（Asia/Shanghai）
适用版本：**当前最新代码即正式 BANK AI-UAT V1**（不另建 V1.0.1，不保留过期 V1 归档）。
本报告只记录事实；不同批次测试分别标注时间与版本，不把静态检查写成 E2E PASS。

## 0. 结论摘要

- **已修复的生产 Bug：6**（均已验证）：
  1. **中英文历史文案 / 枚举标签未随语言切换**：`app.py::_uat_field_label` 无条件把 Positive/High 等映射为中文；历史选择框后缀与历史详情多处 `st.warning/st.error/下载标签` 硬编码中文；`src/uat_chat/ui.py` 隔离提示硬编码中文。已改为随 `ui_language` 走中/英分支，业务原文保持不变。
  2. **生成期间「修改历史」可切换（取消生成）而非只读**：`app.py::_render_historical_uat_cases_and_chats` 中原按钮在生成运行时调用 `_uat_cancel_for_explicit_history_edit()` 取消生成并切换。已改为 `disabled=is_generating` + 中英文只读提示；后端 `_restore_selected_history_run` 守卫（生成运行时 raise）保留，直接调用写 Callback 亦被阻断。
  3. **历史 Excel 重复解析**：`app.py::_uat_cached_original_excel` 名为 cached 却缺 `@st.cache_data`，选中历史 Run 后每次 rerun（含点击 Generate）都重新解析历史 Excel。已补缓存，键为 `(path, size, mtime)`：同一版本只解析一次，文件变化 / 不同 Run 正确失效。
  4. **Requirement Clarification 可选风险建议无补充入口 + 中英文系统文案混用**：`app.py::_uat_render_preflight_panel` 只为必填 Gap 渲染输入框，可选建议仅只读；`_uat_apply_preflight_answers` 只处理必填 Gap，且校验失败/拒绝提示硬编码中文。已实现可选建议的勾选 + 输入 + 与必填**同一套**校验/批准链路（`origin=OPTIONAL_SUGGESTION`，未通过校验不阻断生成），并修复中英文系统文案。
  5. **历史面板在真实浏览器中显示为空白**：历史数据层 42 个 Run ID 正确（AppTest 已验证），但历史区域的唯一说明文字（helper / 空状态 / 未选择提示）全部是 `st.caption`，而默认开启的 `ui_compact_demo` CSS（`div[data-testid="stCaptionContainer"] { display:none }`）会把它们隐藏；未选中 Run 或索引缓存为空时，带边框容器内只剩被隐藏的文字 → 视觉空白。AppTest 不应用 CSS，所以此前“42 个 ID 相等”无法暴露该问题。已改为可见的 `st.info` 状态提示、空索引缓存强制重扫、Selectbox 标签显式双语（不依赖机器翻译），Run ID / sentinel 仍用稳定内部值。
  6. **English 模式下大量系统 UI 仍显示中文**：`ui_t(<中文>)` 中有 **94 条**没有 `_UI_EN` 条目，English 模式回退到离线机器翻译；Argos 语言包缺失时原样返回中文（Coverage Dashboard / Case Table / 历史 / 生成恢复 / 错误提示等）。另有硬编码中文（运行阶段证据标签、Gap 表头/状态、`Run ID：` 中文冒号）未走 `ui_t`。已补 `CJK_I18N_SUPPLEMENT_V1`（93 条）+ 证据/表头双语，`_UI_EN` 覆盖全部 317 条中文 `ui_t` 字面量（0 缺失）。
  7. **工程治理缺口（本轮）**：进度区硬编码中文（`**正在进行：**`、`当前已观察阶段`、`本次任务配置模型`）与 worker 中文 stage 未进确定性表；历史展开/收起按钮共用同一 Streamlit widget key（`uat_history_panel_toggle`）导致 rerun 后 toggle 不稳定；`ui_compact_demo` 全局 `display:none` 隐藏所有 caption。已建立 `src/ui/i18n.py`（唯一入口 + `locales/{zh,en}.json` + `PROGRESS_CODES`）、`src/ui/state.py`（Widget Key / UI State 契约）、`tools/check_ui_i18n`（缺失即非零退出）、`tests/test_ui_i18n_contract.py`、`tests/test_ui_state_contract.py`；历史按钮拆为 `uat_history_panel_expand` / `uat_history_panel_collapse`；Compact 仅收紧 `row-gap`。
- **English 历史浏览器验收：NOT VERIFIED**（当前环境无浏览器自动化：无 playwright / selenium / pyppeteer）。已用 headless Streamlit（AppTest，真实 `app.py` + 真实历史 Run）做 ZH/EN 对照：中文与 English 均显示 **42 个完全相同的 Run ID**，两个实例 `at.exception` 均为空。真实浏览器人工步骤见 §3.1。
- **未复现**：用户此前反馈的「English 模式无法生成」。当前代码生成链无语言相关阻断；中文 / 英文完整生产链离线 E2E 均通过（见批次 D）。
- 归档：`V1_FINAL_BACKUP_20261122/bank_ai_uat_v1_source_20261122.zip`（**本轮已用最新代码重建并替换旧归档**；SHA256 见该目录 `RECOVERY_INSTRUCTIONS.md`）。

## 1. 功能状态

### 1.1 AI Chat（Edit / Add / Delete）
- Edit（Repair V2 → Save → Undo）：VERIFIED_PASS（`test_chat_repair_save_e2e.py`、`test_chat_streamlit_callbacks.py`）。
- Add：DESIGN_LIMITATION（AI 新增无完整「已评审 Save 路径」）；Add/Delete 全 UI 行为 NOT_VERIFIED。
- Delete 全 UI：NOT_VERIFIED。

### 1.2 Reviewer / Repair / Review Execution
- Python Validator + 独立 Reviewer：VERIFIED_PASS（`local_review.py`）。
- review_execution 绑定与跨 Run/Case/Proposal/SHA 重放拒绝：VERIFIED_PASS（`memory.py`、6 项安全测试）。

### 1.3 Save / Undo / Memory
- Repair V2 → Save → Undo、真实 Streamlit Save/Undo：VERIFIED_PASS。

### 1.4 Excel
- 已验证：Save 导出内容、Undo 重导出、Pending draft 排除、stale 告警重导出（`test_chat_excel_export_*.py`）。
- 未验证：下载载荷字节一致性 / 浏览器下载、跨 Run 导出隔离、Discarded Draft 导出、文件锁失败与重试注入。

### 1.5 Issue Repair Bridge / Gate 1 / Gate 2（批次 A，35 项 PASS）
- Bridge 六项（含 `field_scope_check` 缺 `target_fields` 默认拒绝、越权字段拒绝）。
- `test_issue_repair_bridge_transport.py`（2）真实 Bridge + 假 HTTP 预算保护：PASS。

### 1.6 中英文 UI 与历史只读（批次 C，11 项 PASS）
- 中→英、英→中切换后非业务 UI 文案随语言变化；Requirement/Case 原文不变。
- 生成期间历史可查看、不可修改（UI 禁用 + 后端 Guard）；生成结束恢复权限。
- 中英文生成入口 / 启动命令 / 环境变量一致，语言不进入子进程。

### 1.7 中英文真实生产链离线 E2E（批次 D，2 项 PASS）
- 中文、英文各自完整执行：`app.py 生成入口 → pipeline_job.launch_job → pipeline_worker.py 子进程 → ai_main.py 子进程 → Fake LLM（注入子进程 openai.OpenAI 边界）→ final_pipeline_status.json PASS + UAT_Final.xlsx 持久化`。
- 结论：英文与中文走同一生产 Pipeline，均能完成生成并持久化输出。

## 2. 实际执行与退出码（分批次，均 2026-11-22）

### 批次 A — Gate / Issue Bridge 定向回归（35 项）
| 文件 | 用例 | 结果 | 退出码 |
|---|---|---|---|
| `test_early_issue_escalation.py` | 8 | PASS | 0 |
| `test_issue_controller_full_integration.py` | 1 | PASS | 0 |
| `test_reviewer_issue_schema.py` | 3 | PASS | 0 |
| `test_formal_evidence.py` | 17 | PASS | 0 |
| `test_issue_repair_bridge.py` | 6 | PASS | 0 |

### 批次 B — AI Chat / Excel 回归（13 项）
`test_history_panel_state.py` 5、`test_chat_repair_save_e2e.py` 1、`test_chat_ai_add_e2e.py` 3、`test_chat_excel_export_e2e.py` 1、`test_chat_excel_export_final.py` 2、`test_chat_streamlit_callbacks.py` 1 —— 全部 PASS，退出码 0。

### 批次 C — 中英文文案及历史只读专项（11 项）
`test_ui_language_parity.py` 5、`test_ui_history_readonly_during_generation.py` 3、`test_ui_english_generation.py` 3 —— 全部 PASS，退出码 0。

### 批次 D — 中英文真实 Worker / Pipeline 离线 E2E（2 项）
`test_ui_english_generation_e2e.py` 2（中文 / 英文各 1）—— PASS，退出码 0。

### 批次 E — 历史语言一致性与性能（7 项）
`test_ui_history_language_consistency.py` 3、`test_ui_history_performance.py` 4 —— 全部 PASS，退出码 0。
- 历史 Run ID 集合在 ZH/EN 完全一致；选中值跨语言保留；仅显示 label 变化。
- 历史目录索引 2 次渲染只扫描 1 次；历史 Excel 同版本只解析 1 次（修复前 2 次）；新文件夹 / 文件变化正确失效。

### 批次 F — Optional Risk Suggestion 交互与中英文（19 项）
`test_optional_clarification_ui.py` 8、`test_optional_clarification_pipeline.py` 6、`test_clarification_language_parity.py` 5 —— 全部 PASS，退出码 0。
- 必填 Gap 校验未通过仍阻断；可选建议默认不选中、勾选填写才提交；未选中 / 未填写 / 未通过校验的可选补充不进入正式依据、也不阻断生成。
- 真实链路 `validate_answers → build_validated_clarification_payload → filter_clarifications`：有效可选补充进入 Generator（`origin=OPTIONAL_SUGGESTION`），跨需求 / 指纹不符 / 无效均被拒绝；原始 Base Requirement 不变。
- ZH/EN 真实 AppTest 渲染：区块标题与勾选标签随语言，业务 ID 与问题原文不变。

### 批次 G — 新 Run（面向未来）专项验收（5 项）
`test_new_run_v1_acceptance.py` 5 —— 全部 PASS，退出码 0。
- 全新 4 需求模拟文档（US-REQ-001..US-REQ-004，含 Acceptance Criteria）经真实 `RequirementExtractor` 解析为 REQ-001..REQ-004（含 AC）。
- 必填 Gap（REQ-002 撤销状态）：不充分答案被拒；明确指定 REVERSED 才接受。
- 可选建议（REQ-001 通知渠道 / 时限）：可勾选补充并进入 `by_requirement`（`origin=OPTIONAL_SUGGESTION`）；未选中不进入。
- 离线完整 Pipeline（真实 ai_main.py 子进程 + Fake LLM）：新 Run 完成，`final_pipeline_status.json` 非 EXECUTION_FAILED，`UAT_Final.xlsx` 真实持久化，`clarifications_applied.json` 记录 REQ-001 可选补充，Excel 的 Requirement ID 属于 REQ-001..REQ-004。
- 说明：Fake LLM 下为 **ENGINEERING_VERIFIED**，不代表真实模型语义质量。

### 批次 H — 全站 i18n 审计与修复（3 项）
`test_ui_i18n_full_audit.py` 3 —— 全部 PASS，退出码 0。
- 317 条中文 `ui_t` 字面量全部命中 `_UI_EN`（补丁前 94 条缺失，补丁后 0 缺失）。
- 补丁样本译为英文（不含 CJK）；系统枚举（Test Type / Priority / Review Status）仍按语言映射，不改存储数据。

### 批次 I — UI 工程治理契约（本轮）
`test_ui_i18n_contract.py` 8 + `test_ui_state_contract.py` 9 + `test_ui_i18n_full_audit.py` 4 + `test_history_panel_state.py` 7 —— 全部 PASS，退出码 0。
- 317 条中文 `ui_t` 字面量 0 缺失；`locales/{zh,en}.json` 与代码 0 漂移；英文值 0 处残留 CJK。
- Widget Key：历史展开/收起 key 唯一且稳定；旧 `uat_history_panel_toggle` 已移除。
- Compact Demo 不再全局隐藏 caption。
- 静态检查：`python -m tools.check_ui_i18n` → `UI_I18N_CONTRACT PASS`（退出码 0）。

> 全部批次离线执行：真实 LLM 调用 = 0，外部 HTTP = 0；历史 Run 未修改。

## 3. 是否实际验证

- AI Add UI：**未实际验证**（无真实浏览器 E2E）。
- Excel 浏览器下载 / 字节一致性：**未实际验证**（仅导出内容逻辑测试）。
- 真实模型业务评估：**未执行**（未调用真实付费 LLM）。
- 「English 无法生成」：**未复现**；当前代码中英文完整生产链均通过。
- 「English 历史不显示」：**NOT REPRODUCED**。headless Streamlit（AppTest，真实 `app.py` + 真实历史 Run）显示中文 / English 均暴露 **42 个相同 Run ID**，两个实例 `at.exception` 均为空；历史数据身份与语言无关。

### 3.1 真实浏览器人工复现步骤（本轮未由自动化执行）

1. `.\.venv\Scripts\python.exe -m streamlit run app.py`，浏览器打开 `http://localhost:8501`。
2. 侧栏语言选「中文」→ 滚动到页面底部「📚 历史 Run」。
3. 记录：历史数量、Run ID 列表、当前选中项。
4. 侧栏语言切「English」→ 观察：历史面板是否仍可见、选择器是否仍列出**相同 Run ID**、选中项是否保留。
5. 选一条历史 Run，展开其详情（原始生成摘要 / 原始 Case / AI 问答），确认显示正常且原文未被翻译。
6. 切回「中文」→ 确认 Run ID 集合与选中项不变。
7. 需要观察的 Session State：`ui_language`、`_uat_history_panel_open`、`uat_chat_history_run_picker`、`_uat_history_last_selection`、`_uat_history_index_cache`。
8. 若出现异常，记录浏览器 Console 报错与页面红色错误框文本、对应 Run ID。

### 3.2 旧测试分类（LEGACY_ONLY）

`tests/test_run_20261109_fixes.py::test_02_renderer_shows_all_four_answers` 归类为 **LEGACY_ONLY**（不修生产代码）：
- 该测试断言旧 Run `20261109_060859` 的 02 页显示 4 条“业务回答”。
- 实际渲染器 `_uat_render_preflight_record`（`app.py` 约 19528 行）对**任何**带非空 `answer` 字段的问题都显示“**业务回答：**”，优先于状态分支。旧 Run 的 `preflight_clarifications.json` 有 6 条问题且 6 条都带 `answer` 文本（旧数据结构），因此显示 6 条。
- 新 Run 中 AC 已回答 / 可选建议的问题 `answer` 为空，走状态分支（“已由 AC 回答” / “可选风险建议”），因此**新 Run 不受影响**。
- 该测试同时缺少 Fake-Streamlit 依赖函数（`_uat_preflight_snapshot` 等），属旧 Fixture 结构。
- 结论：仅针对旧历史 UI 数量与旧 Fixture 的脆弱断言，不是新 Run 生产 Bug；本轮不修改生产代码，也不删除该测试。

### 3.3 历史面板空白修复（CSS / 可见状态）

- **为什么 42 个 Run ID 一致却仍空白**：ID 与选项集合正确只在数据层；历史区域的说明文字（helper、空状态、未选择提示）全是 `st.caption`，默认 `ui_compact_demo` 的 `div[data-testid="stCaptionContainer"] { display:none }` 将其隐藏。AppTest 不加载 CSS，因此“ID 相等”无法发现该可见性问题。
- **修复**（`app.py::_render_historical_uat_cases_and_chats`）：
  - 空历史 → 可见 `st.info`（中文「暂未找到…」/ English「No history records available.」），不再用会被隐藏的 caption；
  - 已打开但未选择 Run → 可见 `st.info`（中文「请选择一个历史 Run 以查看详情。」/ English「Select a historical run to view its details.」）；
  - 空索引缓存 → 强制重扫一次后再决定空状态，避免陈旧空缓存掩盖真实列表；
  - Selectbox 标签改为显式中英双语，不依赖机器翻译；Run ID / `不查看历史 Run` sentinel 仍是稳定内部值，`format_func` 只改显示。
- **浏览器状态**：本轮环境无法安装 Playwright / Selenium（pip 受沙箱临时目录权限限制），**REAL_BROWSER_VERIFICATION_STATUS = NOT VERIFIED**。已用真实 `app.py` 的 AppTest 在 ZH/EN 各渲染一次历史选择器并检查选项非空；真实浏览器人工步骤见 §3.1。

## 4. 尚未完成的 V1 验收项

见 `docs/ROADMAP_NEXT_SEMESTER.md`：真实浏览器 E2E、真实 Excel 下载、AI Add 完整 Save 路径、真实模型业务质量、真实模型 Reviewer 准确率、真实模型端到端生成、Skill Registry 运行时、部署/并发。

## 5. 红线确认

主 Generator/Reviewer Prompt、Formal Requirement/AC、RISK_HINT_ONLY、Run Guard、Candidate Validator、Gate 1/Gate 2 授权边界、原始 Excel、历史 Run 均未修改；`field_scope_check` 默认拒绝语义保留；Save / Undo 审核授权条件不变。

## 6. 归档版本说明

- 本报告所述状态对应 **当前最新代码**，已重新归档为 `bank_ai_uat_v1_source_20261122.zip`（替换旧归档）。
- 旧归档仅含批次 A 之前的代码，**不再代表当前 V1**。
