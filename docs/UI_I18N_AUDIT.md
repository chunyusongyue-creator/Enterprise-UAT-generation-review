# BANK AI-UAT V1 — 全站 UI 中英文文案盘点（UI I18N Audit）

审计时间：2026-11-23（Asia/Shanghai）
适用代码：当前工作目录最新 `app.py` / `src/uat_chat/ui.py`。

## 0. 机制

- 统一语言状态：`st.session_state["ui_language"]`（`"中文"` / `"English"`），全站唯一；内部规范语言为 `zh` / `en`（`src/ui/i18n.normalize_lang`）。
- **唯一入口**：`src/ui/i18n.py` 的 `t(key, lang)` / `lookup(key, lang)`；`app.py::ui_t` 已委托给它。
- 确定性翻译表：`src/ui/locales/zh.json` + `en.json`（`python -m tools.gen_ui_locales` 生成，与代码字典做漂移检查）。
- 缺英文 Key：`i18n.lookup` 记录到 `i18n.missing()`；`python -m tools.check_ui_i18n` 非零退出；`tests/test_ui_i18n_contract.py` 失败。
- 仅动态字符串保留兜底 `_ui_dynamic_text` / `_ui_display_only`；系统文案一律来自固定表，不依赖 Argos/网络。
- AI Chat：`src/uat_chat/ui.py` 内统一用 `en = str(ui_language).lower().startswith('en')` 三元式；`app.py::_render_run_scoped_chat_assistant` 传入同一 `ui_language`。
- 系统枚举（Test Type / Priority / Review Status）：**存储稳定值，展示时按语言映射**，不回写数据。
- 不翻译：上传的 Requirement 原文、Formal AC、用户 Clarification、模型 Scenario/Steps/Expected、历史 Chat/审计原文、技术 ID 与错误码。

## 1. 覆盖率结论（静态盘点）

| 指标 | 数值 |
|---|---|
| `ui_t(...)` 调用总数（app.py 字符串字面量） | 358 |
| 其中含中文字面量 | 317 |
| `_UI_EN` 键数量（补丁后） | 406 |
| 中文 `ui_t` 字面量缺少 `_UI_EN`（补丁前） | **94** |
| 中文 `ui_t` 字面量缺少 `_UI_EN`（补丁后） | **0** |

> 补丁前，这 94 条在 English 模式下因 Argos 语言包缺失而回退为**原始中文**。补丁后全部命中固定字典，English 模式不再依赖机器翻译。

## 2. 区域盘点表

| UI 区域 | 源码文件 / 函数 | 代表文案（中） | 英文 | 状态 |
|---|---|---|---|---|
| Sidebar 语言/模型/后端 | `app.py` 侧栏 | 语言 / 生成模型 / 模型调用方式 | Language / Generation Model / LLM Backend | 已国际化（显式三元式） |
| Coverage Dashboard | `app.py::render_last_run_summary` 及覆盖率高亮 | 人工审核阶段实时覆盖率、全部需求、当前测试集已覆盖、已确认覆盖率、测试类型分布 | Real-time manual-review coverage, All Requirements, Requirements Covered, Confirmed Coverage, Test Type Distribution | 已国际化（`_UI_EN` 补丁） |
| Coverage 说明/警告 | 同上 | 当前测试集已为全部可执行 Requirement 配置至少1条 Test Case、按“已确认”案例计算… | … | 已国际化（`_UI_EN`） |
| Case Table 枚举 | `app.py` 审核工作台表格 | 正向测试 / 负向测试 / 边界测试；高 / 中 / 低 | Positive / Negative / Boundary；High / Medium / Low | 已国际化（`_UAT_VALUE_LABELS` + 表格映射） |
| Review Status | `app.py::_REVIEW_STATUS_EN` + 表格映射 | 待审核 / 已确认 / 需修改 | Pending Review / Confirmed / Needs Revision | 已国际化（`_REVIEW_STATUS_EN`，仅 English 映射） |
| 表头 / 列名 | `app.py` 列配置 | 需求编号 / 审核状态 / 测试案例编号 | Requirement ID / Review Status / Test Case ID | 已国际化（`ui_t` + `_UI_EN`） |
| Excel 导出区域 | `app.py` 下载区 | 下载 Final UAT Excel / Final Excel 不作为正常交付提供： | Download Final UAT Excel / Final Excel is not offered as a normal deliverable: | 已国际化（`_UI_EN` 补丁） |
| AI Chat 标题/历史/草稿 | `src/uat_chat/ui.py::render_assistant`、`_history_left`、`_proposal_widget` | UAT AI 案例助手、本次 Run 的历史问答、分任务草稿、保存和撤回、最近30条、还没有案例草稿… | UAT AI Case Assistant, Conversation history for this Run, Task drafts, save and undo, Last 30, No case drafts yet… | 已国际化（`en` 三元式） |
| AI Chat 发送/导出 | 同上 | 发送给选中的 AI / 手动导出当前已保存案例为 Excel / 导出全部问答和操作历史 | Send to selected AI / Export the currently saved cases to Excel / Export all Q&A and operation history | 已国际化（`en` 三元式） |
| Clarification 必填/可选 | `app.py::_uat_render_preflight_panel`、`_uat_apply_preflight_answers` | 必须补充的需求缺口、可选风险建议、补充此项、提交补充并开始生成 | Required Clarifications, Optional Risk Suggestions, Add Clarification, Confirm Clarifications and Generate | 已国际化（`_uat_clarification_text` + `_UI_EN`） |
| History 面板 | `app.py::_render_historical_uat_cases_and_chats` | 选择一次历史生成、收起历史记录、请选择一个历史 Run… | Select a historical run…, Collapse history, Select a historical run to view its details. | 已国际化（显式双语 + `st.info`） |
| 错误/警告/成功提示 | `app.py` 各处 `st.error/warning/info` | 后台 UAT 生成失败、需求检查已中断、已自动恢复… | Background UAT generation failed, Requirement check was interrupted… | 已国际化（`_UI_EN` 补丁） |
| 空状态 | 同上 | 暂无明细。 / 这次 Run 还没有历史问答。 | No details available. / This Run has no Q&A history yet. | 已国际化（`_UI_EN` 补丁） |
| Compact Demo View | `app.py` 第 1722 行 CSS | 隐藏所有 `stCaptionContainer` | — | 设计限制：仅隐藏 caption；本轮已把历史空状态/未选择提示改为 `st.info`，关键提示不再被隐藏 |

## 3. 本轮新增的英文映射（`_UI_EN` 补丁，93 条）

补丁位于 `app.py` 的 `CJK_I18N_SUPPLEMENT_V1` 块（`_UI_EN.update({...})`，93 条），覆盖：

- Coverage / Final Gate 状态与警告（PASS 语义、阻断原因、Candidate Coverage 说明）。
- 历史面板（重命名、原始 Excel 下载、AI 问答只读、重复 ID 提示、退出历史查看）。
- 失败/恢复/日志（后台生成失败、恢复结果、完整日志、生成批次）。
- 澄清记录（业务回答、审核备注、AC 明细、暂无明细）。
- Excel 交付提示（Final Excel 不作为正常交付提供）。

验证：`tests/test_ui_i18n_full_audit.py` 断言 317 条中文 `ui_t` 字面量全部命中 `_UI_EN`，且补丁样本译为英文（不含 CJK）。

## 4. 尚存限制与未覆盖项

1. **真实浏览器验收：NOT VERIFIED**。当前环境无法安装 Playwright/Selenium（pip 受沙箱临时目录权限限制），CSS/浏览器呈现无法自动化验证；已提供人工步骤（见 `docs/V1_FINAL_ACCEPTANCE_REPORT.md` §3.1）。
2. **AppTest `Selectbox.index` 限制**：Streamlit AppTest 对带 `format_func` 的 selectbox，`index` 会用“格式化标签”去 `options`（原始值）里查找，触发 `ValueError`。这是测试基础设施限制，不是生产 Bug；已在 `test_ui_language_parity.py` 中隔离 active workspace 规避。
3. **Compact Demo View 仍隐藏所有 caption**（全局 CSS）。历史空状态/未选择提示已改为 `st.info`；其他区域若仅依赖 caption 展示关键警告，在 compact 模式下可能不可见（未逐一改造）。
4. **`_UI_EN` 之外的非 `ui_t` 硬编码**：本审计聚焦 `ui_t` 调用；AI Chat 走 `en` 三元式覆盖。仍有少量动态拼接提示依赖 `_ui_dynamic_text` / `_ui_display_only`，在无 Argos 包时可能保留中文（未全部静态枚举）。
5. **真实模型语义质量**：Fake LLM 下为 ENGINEERING_VERIFIED，不代表真实模型质量。

## 5. 复跑命令

```powershell
$env:PYTHONPATH = (Get-Location).Path
.\.venv\Scripts\python.exe tests\test_ui_i18n_full_audit.py -v
.\.venv\Scripts\python.exe tests\test_ui_language_parity.py -v
.\.venv\Scripts\python.exe tests\test_ui_history_visibility.py -v
.\.venv\Scripts\python.exe tests\test_clarification_language_parity.py -v
```
