# BANK AI-UAT V1 — UI 工程规范（UI Engineering Standard）

适用范围：`app.py`、`src/uat_chat/ui.py` 及所有被它们调用的生产 UI Renderer。
违反本规范的修改不得视为可交付。

## 1. 唯一 i18n 入口

- 所有系统文案必须经 `src/ui/i18n.py` 解析：`i18n.t(key, lang)` / `ui_t()`（`ui_t` 已委托给 `i18n.lookup`）。
- 语言内部值统一为 `zh` / `en`；与会话状态的映射用 `normalize_lang()`（兼容 `中文` / `English`）。
- 翻译表为确定性数据：`src/ui/locales/zh.json` + `en.json`。
- **禁止**依赖 Argos / 网络 / 语言包来决定系统按钮、状态、操作文案能否显示英文。
- 缺英文 Key 时：开发/测试环境必须失败（`tools/check_ui_i18n` 非零退出；`tests/test_ui_i18n_contract.py` 失败）；正式运行记录到 `i18n.missing()`，不得静默把中文当英文。

## 2. 新 UI 系统文案必须同时提供 zh/en

- 新增 `ui_t("中文…")` 时，必须同时在 `_UI_EN`（或 `locales/en.json`）提供英文。
- 禁止硬编码系统中文/英文直接进入 `st.button/st.warning/st.markdown/...`。
- 允许例外（豁免）：用户上传的 Requirement、Formal AC、Clarification 原文、模型 Scenario/Steps/Expected、历史 Chat/审计原文、原始 Excel、技术错误码。

## 3. 禁止用翻译显示值作为业务 ID

- Run ID、Case ID、Requirement ID、sentinel（`不查看历史 Run`）必须是稳定内部值。
- 只允许 `format_func` 改变显示标签；不得把英文标签写回 `session_state` / Excel / SQLite。

## 4. Widget Key 必须稳定且命名清晰

- 一个逻辑控件 = 一个稳定 Key；互斥按钮不得共用 Key（历史展开/收起曾因此失效）。
- 规范：`<area>.<control>`（如 `history.expand` / `history.collapse` / `history.run_selector` / `chat.send`）。
- 代码常量集中在 `src/ui/state.py`。
- 标签/语言变化不得改变内部值；动态列表必须用稳定业务 ID 作为 Key 后缀。

## 5. 业务状态与 UI 状态分离

- 业务状态：Run ID / Job ID / Requirement / Case / Proposal / Review Execution / Workspace Revision / Approved Clarification / Final Gate —— 来自可信存储。
- UI 状态：语言 / 历史展开 / 选中历史 Run / Chat Dialog / 选中 Case / 可选 Clarification / Compact Demo / Tab —— 放 `st.session_state`，用 `src/ui/state.py` 的常量与 `ensure_defaults()` 初始化。
- **UI 状态不得作为业务授权依据**；只读/编辑权限仍由后端 Run Guard 与 Read-only 检查决定。

## 6. Worker 使用稳定状态码，UI 负责翻译

- Worker/Job 可继续写中文 `stage`（保持旧契约），但 UI 通过 `i18n.progress_label()` / `PROGRESS_CODES` 映射为本地化文案。
- 新增阶段：在 `PROGRESS_CODES` 加码，并同时补 zh/en 词条。
- 禁止为英文单独启动另一套 Worker/Pipeline。

## 7. Compact Demo 不得隐藏关键操作信息

- 禁止全局 `display:none` 隐藏 Warning / Error / 审核状态 / Clarification / History 空状态 / Save-Undo / 导出限制 / 生成进度。
- Compact 只允许收紧间距（`row-gap`）；如需隐藏装饰性文本，必须使用**明确作用域**的选择器，并分别测试开启/关闭。

## 8. 昂贵 I/O 必须有合理缓存与失效

- 保留现有 History Index / 历史 Excel / Chat / Download / 完成摘要缓存。
- 新增目录扫描、Excel 解析、SQLite 读取、配置加载、模型客户端、DataFrame 构建必须说明失效条件，且不得跨 Run / 用户 / Workspace 泄露。
- 禁止为性能删除 Run Guard / Evidence Validator / Reviewer / Final Gate / 审计 / Workspace 冲突检查。

## 9. 新 UI 必须增加状态回归

- 新增/修改 UI 控件：必须在 `tests/test_ui_state_contract.py` 或 `tests/test_history_panel_state.py` 增加状态测试。
- 覆盖：展开/收起、rerun 后保持、语言切换保持、输入不丢失、Key 唯一、Job 不重复创建、生成期间只读。

## 10. 发布前必须通过真实浏览器 E2E

- `tests/browser/` 下的 Playwright 测试必须在本机（Edge）实际运行并保存截图/Console 证据。
- 未执行浏览器测试时，只能标记 `NOT VERIFIED`，不得以 AppTest / 静态检查代替。

## 11. 自动化拦截面

| 违规 | 拦截点 |
|---|---|
| 新增中文 `ui_t` 缺英文 | `tools/check_ui_i18n`（非零退出）+ `test_ui_i18n_contract` |
| locale JSON 与代码漂移 | `test_ui_i18n_contract::test_locale_json_has_no_drift` |
| 英文值残留 CJK | `test_ui_i18n_contract::test_no_cjk_in_english_values` |
| 新增阶段缺翻译 | `check_ui_i18n` 的 `REQUIRED_PROGRESS` + `test_ui_i18n_full_audit` |
| Widget Key 冲突 | `test_ui_state_contract::test_no_shared_toggle_key_remains` |
| 历史展开/收起回归 | `test_history_panel_state` |
| CSS 全局隐藏回归 | `test_ui_state_contract::test_compact_demo_does_not_hide_captions_globally` |
| 浏览器行为回归 | `tests/browser/`（独立 CI Job） |

## 12. CI

`.github/workflows/ui-quality.yml` 运行：i18n contract、UI state contract、相关 AppTest、历史/Clarification 测试；
Playwright 为独立 Browser E2E Job（需浏览器环境）。不自动 push。
