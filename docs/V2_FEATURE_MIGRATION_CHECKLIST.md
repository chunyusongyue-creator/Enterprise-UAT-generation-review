# V2 功能迁移清单（Streamlit → React + FastAPI）

> 依据 `app.py` 的真实函数入口、`src/uat_chat/` 公共模块与生产 Pipeline 契约整理。
> 状态说明：✅ 已接入真实生产函数；🟡 部分完成/入口不同；⛔ 本轮未迁移。
>
> 所有「生产函数」均为原项目已有实现，新代码未重写银行规则、Validator、Repair 或 Prompt。

## A. 工作台

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| A1 | 业务需求文档上传（docx/pdf/md） | `app.py` `st.file_uploader` + `UPLOAD_DIR` | 工作台 | `POST /api/uploads`、`GET /api/uploads/{id}` | ✅ |
| A2 | Direct API / CodeBuddy 选择 | `selected_backend`（`uat_llm_backend`） | 工作台/系统配置 | `GET /api/config`、`PATCH /api/workspaces/preferences` | ✅ |
| A3 | 模型选择 | `selected_generation_model` + `src/llm/model_registry.py` | 工作台/系统配置 | 同上 | ✅ |
| A4 | Generator Prompt 版本（H0–H4 按模型） | `get_generator_prompt_versions` + `src/uat_chat/assistant.ROUTES` | 工作台/系统配置 | `GET /api/config`、`POST /api/tasks` 校验 | ✅ |
| A5 | BANK_V1 开关（仅 Direct API） | `bank_v1_enabled` → `UAT_BANK_V1_ENABLED` | 工作台/系统配置 | `POST /api/tasks` | ✅ |
| A6 | BANK_V1 有界 ReAct 开关 | `bank_v1_react_enabled` → `UAT_BANK_V1_REACT_ENABLED` | 工作台/系统配置 | `POST /api/tasks` | ✅ |
| A7 | Global Issue Controller / Issue Agent | `issue_agent_enabled` → `UAT_ISSUE_*` | 工作台/系统配置 | `POST /api/tasks` | ✅ |
| A8 | 原有实验说明 / AI Enhancement 提示 | app.py 文案 | 工作台 | —（前端 i18n） | ✅ |
| A9 | Preflight 需求检测（后台子进程） | `app._uat_preflight_start/poll`、`src/uat_chat/preflight_worker.py` | 工作台 | `POST /api/tasks`、`GET /api/tasks/{id}/preflight`、`POST .../preflight/stop` | ✅ |
| A10 | Mandatory / Optional Clarification 展示 | `app._uat_render_preflight_panel`、`bank_uat.clarifications` | 工作台 | 同上 | ✅ |
| A11 | 澄清草稿 / 回答 / 业务相关性校验 | `app._uat_apply_preflight_answers`、`bank_uat.clarifications.validate_answers` + `build_validated_clarification_payload` | 工作台 | `POST /api/tasks/{id}/clarification/answers` | ✅ |
| A12 | 跳过澄清按原文生成 | 同上（无回答分支） | 工作台 | `POST /api/tasks/{id}/clarification/skip` | ✅ |
| A13 | Preflight 审计记录（问了什么/答了什么） | `app._uat_write_preflight_record`（原全局文件） | 工作台/任务中心 | 服务端逐 Run 写 `data/output/preflight_records/<run_id>.json` | ✅（改为 Run 隔离） |
| A14 | 启动生成（非阻塞） | `app._uat_launch_nonblocking_generation` + `pipeline_job.launch_job` | 工作台/任务中心 | `POST /api/tasks/{id}/start` | ✅ |
| A15 | 当前任务概览 / 进度 | `app._uat_monitor_background_generation`、`_uat_background_stage_progress` | 工作台/任务中心 | `GET /api/tasks/{id}` | ✅（里程碑展示） |
| A16 | 生成任务非阻塞、切页不中断 | `pipeline_job` + `pipeline_worker` | 全部 | 后台进程 | ✅ |
| A17 | 预计总耗时 / 运行时间区间 | `app._estimate_total_runtime` 等 | — | — | ✅（原估算函数原样抽取；/api/tools/estimate + 工作台） |

## B. 任务中心

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| B1 | 任务列表 / 已完成 / 未完成 | `pipeline_jobs` + task context | 任务中心 | `GET /api/tasks` | ✅ |
| B2 | 实时生成进度、阶段 | `_uat_background_stage_progress` 里程碑 | 任务中心 | `GET /api/tasks/{id}/logs` | ✅ |
| B3 | 运行日志（增量） | `pipeline_job.read_job_lines` | 任务中心 | `GET /api/tasks/{id}/logs?after=` | ✅ |
| B4 | 任务失败原因 | `app._uat_render_failure_reason`、`final_pipeline_status.json` | 任务中心/历史 | `GET /api/tasks/{id}`、`GET /api/runs/{id}/failure` | ✅ |
| B5 | 停止任务（仅本项目进程） | `app._uat_stop_all_generation_tasks`（项目级扫描） | 任务中心 | `POST /api/tasks/{id}/stop` | ✅（更严格：仅当前 Run） |
| B6 | Resume 失败 Run（继承原配置） | `app._uat_launch_nonblocking_generation(resume=True)` | 任务中心/历史 | `POST /api/tasks/{id}/resume` | ✅（`uat_services/pipeline_launch.resolve_resume_plan`） |
| B7 | 页面刷新任务恢复 | `st.session_state` 恢复 | 任务中心 | `GET /api/workspaces` + URL `?run=` | ✅ |
| B8 | 任务上下文 / 未完成任务列表 | `_uat_list_resumable_tasks`、`_uat_save_task_context` | 任务中心 | `GET /api/tasks`、`GET /api/tasks/{id}` | ✅（同一磁盘格式） |
| B9 | 清理未完成任务 | —（原无） | 任务中心 | `DELETE /api/tasks/{id}` | ✅（仅无 Run 数据时） |

## C. 历史记录

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| C1 | 历史 Run 列表（轻量） | `app.refresh_last_uat_cache`、`src/uat_chat/archive.list_all_runs` | 历史记录 | `GET /api/runs` | ✅（元数据分页） |
| C2 | 搜索 / 状态筛选 | 原历史缓存过滤 | 历史记录 | `GET /api/runs?search&status&demo` | ✅ |
| C3 | 查看 Run 摘要 / Manifest / 文件 | `app.build_run_summary`、`generation_archive` | 历史记录 | `GET /api/runs/{id}` | ✅（原 build_run_summary 抽取；快照缺失时按日志实时只读生成） |
| C4 | 查看原始案例 | `app.load_uat_excel_for_display` | 历史记录→案例管理 | `GET /api/runs/{id}/cases` | ✅ |
| C5 | 查看修改后案例 / 审核版本 | `review/UAT_Reviewed_*.xlsx` + sidecar | 历史记录/案例管理 | `GET .../cases`、`GET .../cases/versions` | ✅ |
| C6 | 查看聊天记录 | `app._uat_cached_readonly_chat`、`chat_history.db` | 历史记录/助手 | `GET /api/runs/{id}/chat` | ✅（只读 sqlite，无写入） |
| C7 | 查看操作记录 | `memory.list_events` / `revisions` | 历史记录/助手 | `GET /api/runs/{id}/chat/events` | ✅ |
| C8 | 查看质量评估 | `app._uat_quality_summary_rows` 等 | 质量评估 | `GET /api/runs/{id}/quality` | ✅（读取已有产物） |
| C9 | 显式进入历史编辑工作区 | `app._restore_selected_history_run` | 历史记录→案例管理 | `POST /api/workspaces/switch`（mode=edit） | ✅ |
| C10 | 只预览不改变操作目标 | 原历史预览规则 | 历史记录 | 仅读 `GET`，不切换工作区 | ✅ |
| C11 | Excel 导出 | `app._rows_to_excel_bytes` 等价导出 | 历史/案例 | `GET /api/runs/{id}/export` | ✅（使用 Final/工作区行） |
| C12 | 删除历史 Run | 原 Streamlit 无此入口 | 历史记录 | `DELETE /api/runs/{id}`（确认 + 隔离） | ✅（新增、可恢复） |
| C13 | 历史 Run 重命名 / 显示名 | `app._uat_rename_history_run_folder` | — | — | ✅（原 rename_history_run_folder + 页面入口） |
| C14 | 历史返回上一 Run / 导航状态 | `_uat_history_return_id` 等 | — | — | ✅（历史详情“返回上一 Run”） |
| C15 | 未完成任务恢复入口 | `_uat_list_resumable_tasks` | 历史/任务 | `GET /api/tasks` + `POST resume` | ✅ |

## D. 案例管理

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| D1 | 案例表格 / 分页 / 筛选 | `render_persistent_uat_table` | 案例管理 | `GET /api/runs/{id}/cases` | ✅（服务端分页） |
| D2 | Requirement / AC 关联展示 | `app._uat_bank_enrich_cases_with_ac` | 案例管理 | 同上（含 Requirement 与 ac_ref） | ✅ |
| D3 | 保存 / 删除 / 手工新增 / 修改 | `review_uat_rows` + `_next_manual_case_id` | 案例管理 | `POST/PATCH/DELETE .../cases` | ✅（工作区 + 事件） |
| D4 | 人工确认保存为审核版本 | `_uat_commit_review_download`、`_write_manual_review_audit` | 案例管理 | `POST .../cases/save` | ✅（同文件格式 + sidecar） |
| D5 | 操作记录 / 版本记录 | memory events / revisions、sidecar | 案例管理/助手 | 事件接口、版本接口 | ✅ |
| D6 | Local Reviewer（手动草稿） | `src/uat_chat/local_review.review_chat_draft` | 案例管理 | `POST .../cases/drafts/review` | ✅（确定性检查，无模型调用） |
| D7 | AI 重新生成单条案例 | `app._regenerate_selected_review_case` | 案例管理 | `POST .../cases/{id}/regenerate` | ✅（统一 AI 编辑通道 + Generator + Local Reviewer + 人工确认） |
| D8 | AI 辅助修改 | AI Chat（`assistant.generate_reply`） | 案例管理/助手 | `POST .../cases/{id}/ai-edit` | ✅ |
| D9 | 草稿预览 / 确认保存 / 放弃 | `_proposal_widget` + `_uat_chat_callbacks` | 案例管理/助手 | `POST .../chat/proposals/{id}/save|discard` | ✅ |
| D10 | Excel 导出（工作区/最新版本） | `_rows_to_excel_bytes` | 案例管理/历史 | `GET .../export`、`GET .../export/review/{file}` | ✅ |
| D11 | 审核状态（待审核/已确认/需修改） | `REVIEW_STATUS_OPTIONS` | 案例管理 | `PATCH .../cases/{id}` | ✅ |
| D12 | 人工审核阶段实时 Coverage / Traceability | `_calculate_review_coverage`、`_build_review_traceability` | — | — | ✅（人工审核后 Coverage / Traceability 分析 API + 页面） |
| D13 | 选中案例完整内容编辑器 | 原完整表单 | 案例管理（展开行 + 弹窗） | 同上 | ✅（原 _parse_list_cell / _format_* 原样复用） |

## E. AI Chat / 助手

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| E1 | 当前工作区 / 选中案例显示 | `_render_run_scoped_chat_assistant` | 助手/案例管理 | `GET /api/runs/{id}/chat`、`GET /api/workspaces` | ✅ |
| E2 | 消息发送 / 历史聊天 | `chat_service.send_message`（原 `ui.py` 抽取） | 助手/案例管理 | `POST .../chat`、`GET .../chat` | ✅ |
| E3 | AI 新增 / 修改 / 重新生成 | `assistant.generate_reply` + `actions.make_pending` | 助手/案例管理 | `POST .../chat`、`POST .../cases/{id}/ai-edit` | ✅ |
| E4 | 意图多任务分解 / 歧义确认 / 取消 | `intent.interpret_real_request`、`memory.intent_confirmation` | 助手/案例管理 | `POST .../chat/confirm-intent|cancel-intent` | ✅ |
| E5 | 草稿预览 / Local Reviewer | `local_review.review_chat_draft` | 助手/案例管理 | 提案数据 + `POST .../cases/drafts/review` | ✅ |
| E6 | 确认保存 / 放弃 / 撤回 / 复用历史版本 | `actions.apply_independent_proposal`、`undo_independent_proposal`、`memory.set_proposal_status` | 助手/案例管理 | `POST .../proposals/{id}/save|discard|undo|reuse` | ✅ |
| E7 | 权限 / Run 身份 / 模型-Prompt 锁定 | `assistant.run_manifest`、`memory.assert_requested_scope` | 助手/案例管理 | 所有 Chat 写接口校验 | ✅ |
| E8 | AI Chat 交互说明跟随网页语言 | `ui_language` 分支 | 助手/案例管理 | `language` 参数 | ✅ |
| E9 | 业务内容跟随 Requirement 语言 | `LanguageConstrainedClient` / prompts | 生产 Pipeline | 未改动 | ✅（复用） |
| E10 | 导出全部问答与操作历史 | `_history_left` 下载 | 助手/历史 | `GET .../export/chat` | ✅ |
| E11 | 演示模式聊天（本地模拟） | `demo.generate_demo_reply` | Chat 后端 | `chat_service` 按 manifest demo 分支 | ✅（后端保留；前端无 Demo 启动按钮） |

## F. 质量评估 / 独立评分

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| F1 | Validator 结果 / counts / counts_v2 | `bank_v1/final_validation.json`、`initial_validation.json` | 质量评估 | `GET /api/runs/{id}/quality` | ✅ |
| F2 | Reviewer 结果 | `bank_v1/reviewer_semantics.json` | 质量评估 | 同上 | ✅ |
| F3 | Quality Summary | `app._uat_quality_summary_rows` 的数据源 | 质量评估 | `GET .../quality/summary` | ✅ |
| F4 | AC Coverage | `bank_v1/final_ac_coverage.json` | 质量评估 | 同上 | ✅ |
| F5 | BANK_V1 检查结果 | `bank_v1/ac_identity_check.json`、`enhancement_integrity_report.json` | 质量评估 | 同上 | ✅ |
| F6 | Evidence 状态 | `formal_evidence_registry.json`、`case_evidence.json` | 质量评估 | 同上 | ✅ |
| F7 | Repair 记录 | `bank_v1/repair_history.json` | 质量评估 | 同上 | ✅ |
| F8 | Final Gate | `final_pipeline_status.json` | 质量评估 | 同上 | ✅ |
| F9 | 人工审核记录（AC 人工判断） | `bank_v1/human_evidence_review.json`、`app._uat_bank_write_human_decision` | 质量评估（只读） | `GET .../quality/human-review` | ✅（确认 / 否决 / 暂不判断 + 备注，持久化） |
| F10 | 独立评分网页 | `evaluation_app.py`、`model_evaluation.py`、`ModelEvaluationEngine` | 质量评估→独立评分 | `GET /api/scoring/*`、`POST /api/scoring/compare` | ✅（按 Run 产物 + 上传式双模型对比，原 ModelEvaluationEngine） |
| F11 | 不因打开页面重跑模型/评分 | 原活动页要求 | 质量评估 | 只读产物，`model_calls_performed: 0` | ✅ |
| F12 | 评分结果文件 / 维度明细 | `data/evaluation/**/evaluation_results.json` | 质量评估 | `GET /api/scoring/artifacts` | ✅ |

## G. 系统配置 / 语言 / 安全

| # | 原 UI 功能 | 原生产函数 / 模块 | 新页面 | 新 API | 状态 |
|---|---|---|---|---|---|
| G1 | 中英文切换（同一套组件/回调） | `src/ui/i18n.py`、`ui_t` | 全部页面 | `PATCH /api/workspaces/preferences` | ✅ |
| G2 | Backend / 模型 / Prompt 配置 | 原侧边栏 | 系统配置/工作台 | `GET /api/config`、`PATCH preferences` | ✅ |
| G3 | API Key 配置机制 | `.env` / `client_factory` | 系统配置（布尔状态） | `GET /api/config`（secrets 仅布尔） | ✅ |
| G4 | Demo 模式 | `src/uat_chat/demo.py`、`app._start_demo_mode` | 系统配置说明 | 后端保留 | ✅（Demo Run 创建；明确 demo_mode，不调用模型） |
| G5 | 实验设置（BANK_V1/ReAct/Issue） | env flags | 系统配置 | 同上 | ✅ |
| G6 | 权限 / 本地监听 / 工作区隔离 | 原安全边界 | 全部 | Session + Run 校验 | ✅（更严格） |
| G7 | 帮助与功能说明 | app.py 帮助文案 | 系统配置 | — | ✅ |
| G8 | 健康检查 / 启动状态 | —（原无） | 系统配置 | `GET /api/config/health` | ✅（新增） |
| G9 | 原 Streamlit 入口保留 | `app.py` | — | `start_v2.ps1 -WithStreamlit` | ✅ |
| G10 | Windows 一键启动 | —（原手动） | — | `start_v2.ps1` | ✅ |
| G11 | 接口耗时记录 | —（原无） | — | 中间件写 `_web_api_timing.jsonl` | ✅（新增） |

## H. 原缺口补齐情况

| # | 功能 | 原因 / 后续 |
|---|---|---|
| H1 | AC 人工确认写接口（确认/否决/暂不判断/备注） | ✅（人工 AC 审核写接口已补齐） |
| H2 | 预计耗时估算与自适应校准 | ✅（原耗时估算函数已抽取） |
| H3 | 历史 Run 重命名 / 显示名 / 返回导航 | ✅（重命名与返回导航已补齐） |
| H4 | 人工审核阶段实时 Coverage / Test Type 分布 / Traceability | ✅（审核后 Coverage / Traceability 已补齐） |
| H5 | 原 Demo 数据生成入口 | ✅（Demo Run 已补齐） |
| H6 | 上传式双模型评分对比 UI | ✅（上传式双模型对比已补齐） |
| H7 | API 启动 Run 自动写 summary 快照 | ✅（新 Run 完成后自动写原格式 summary 快照） |
| H8 | 原 Streamlit 全部离线回归 / 真实 LLM 验收 | 按要求暂停，由用户亲自验收 |

## 统计

- 共 **95 项**功能条目（H8 为测试政策，不计入功能）。
- 已接入真实生产函数：**95 项 ✅**。
- 仍为部分完成 / 入口不同：**0 项 🟡**。
- 仍标记未迁移：**0 项 ⛔**。

> 原 Streamlit 页面、银行 Pipeline、独立评分架构与历史数据均保留；本轮未宣布生产发布。

## V2 新增并发与治理能力（非原 Streamlit 迁移项）

| # | 能力 | 实现位置 | 状态 |
|---|---|---|---|
| V1 | Run 级写锁（同一 Run 仅一个写操作，跨进程） | `uat_services/run_lock.py` + FastAPI 中间件 | ✅ |
| V2 | 三类状态分离（运行/排队配置、Active Workspace、下次默认配置） | `task_context` + `api/session.py` + `control.py` | ✅ |
| V3 | 双任务并发（默认 2，可设 1/2）与 FIFO 队列 | `uat_services/scheduler.py` | ✅ |
| V4 | CodeBuddy 并发明确限制为 1（CLI 隔离无法证明） | `scheduler` + `/api/system/limits` | ✅ |
| V5 | 全局停止 / 暂停模型请求 / 重新允许 | `control.py` + `/api/system/*` + 顶栏 | ✅ |
| V6 | 模型请求准入门（覆盖重试与实际调用边界） | `src/llm/request_gate.py` + `client_factory` | ✅ |
| V7 | 系统监控页面（真实可得数据，不可得明确标注） | `api/routers/system.py` + `Monitor.tsx` | ✅ |
| V8 | 新 Run 完成自动写原格式 summary 快照 | `run_summary_service.capture_if_needed` | ✅ |
| V9 | 任务时间上限（可选）与并发上限持久化 | `control.py` + `scheduler.sync` | ✅ |
| V10 | 服务重启后按真实 Job 状态恢复队列，不自动重发模型请求 | `scheduler.start_worker` | ✅ |

## 本轮专项测试（临时目录 + Fake CLI/Worker）

`tests_v2/test_run_isolation.py` 共 **9 项全部通过**：

A. Run A 运行时仍可编辑已完成 Run B；B. 禁止修改运行中的 Run A；
C. Run B 修改不影响 Run A；D. 两个不同 Run 实际同时运行；
E. 第三个任务正确排队并在空位后启动；F. 停止一个任务不影响另一个；
G. 全局停止后不再产生新模型请求；H. 两个 Run 的配置/语言/日志/Checkpoint 无交叉污染；
I. 不重复启动同一 Run。附加 N（同一 Run 单写者）、J（CodeBuddy 并发限制与 Direct API 组合）、
K（人工 AC 审核文件格式）、L（summary 快照只写一次）、M（Demo Run 不调用模型）、
O（原案例单元格解析）。
