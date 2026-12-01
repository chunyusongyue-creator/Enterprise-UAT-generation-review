# V2 迁移状态（V2 第二阶段：隔离 / 并发 / 缺口补齐）

- 日期：2026-11-26
- 阶段：Run 级隔离、三类状态分离、双任务并发、全局停止、功能缺口补齐、监控
- 结论：基础构建与专项隔离测试通过；**未宣布生产发布**，由用户进行真实网页验收
- 测试政策：未调用真实 LLM/CodeBuddy，未跑原银行 Agent 回归与浏览器 E2E

## 1. 本轮实际修改

### A. Run 级隔离与三类状态
- 新增 `uat_services/run_lock.py`：跨进程 Run 写锁 + 过期回收；409 `RUN_WRITE_BUSY`。
- FastAPI 中间件对所有 `/api/runs/{id}`、`/api/tasks/{id}` 写方法持有该 Run 的锁；
  不同 Run 互不阻塞，同一 Run 不允许两个无保护写操作。
- 运行中的 Run 禁止编辑/删除（原有 `ensure_not_running` 保持）；
  已完成 Run B 在 Run A 生成期间可正常查看/编辑/保存/删除。
- 三类状态：
  1. 任务配置：提交时写入 task context `run_config`，启动/Resume 只读该快照；
  2. Active Workspace：每浏览器会话 `viewing_run_id` / `editing_run_id`，预览不改变编辑目标；
  3. 下次默认配置：会话 preferences，只影响新任务。
- 提交后冻结 Run ID/Backend/Model/Prompt/BANK_V1/ReAct/Requirement/语言映射/环境/Checkpoint；
  网页模型切换不修改已提交任务与已运行 Worker。
- Preflight 完成后把 `requirement_languages` 写入任务上下文；Resume 合并原配置，不被网页默认值覆盖。

### B. 双任务并发与 FIFO 队列
- 新增 `uat_services/scheduler.py`：持久化队列 `_web_scheduler.json`，默认 2 并发，可设 1/2。
- 第三个任务排队；有空位自动启动；排队可取消；同一 Run 不允许重复启动。
- CodeBuddy 并发限制为 1（CLI 隔离无法证明）；Direct API 可 2 并发，也可与 1 个 CodeBuddy 组合。
- 每个任务独立 Worker/Run 目录/日志/env/语言映射/Checkpoint/Excel；BANK_V1 与 Skills 只读。
- 等待 Clarification 的任务不占用运行名额（确认后才入队）。
- 服务重启：调度器按真实 Job 状态对账；不自动重发失败/在途模型请求。

### C. 全局停止与准入
- 新增 `uat_services/control.py` + `docs` 控制文件 `_web_control.json`：
  `models_blocked`、并发上限、CodeBuddy 上限、可选任务时间上限。
- `src/llm/request_gate.py` 在每次 `generate_structured` 前检查准入；
  V2 启动的 ai_main/preflight 与 API 内 Chat/澄清/评分共享同一控制文件。
- `POST /api/system/stop-all`：先禁止模型请求，再终止 V2 Worker/Preflight 进程树、取消排队；
  不终止无关进程；`POST /api/system/block-models` 仅暂停新请求；
  `POST /api/system/allow-models` 重新允许（不自动恢复已取消队列）。
- 顶栏新增运行数、排队数、并发上限、Stop All、禁止/允许模型请求。
- 可选任务时间上限由调度器执行；未伪造“模型调用预算”。

### D. 功能缺口补齐
- AC 人工审核写接口：确认/否决/暂不判断 + 备注，原 `human_evidence_review.json` 格式与指纹校验。
- AC 归属复核：`ac_review.json` + `ac_effective.json`，否决后从有效归属移除。
- 审核后 Coverage/Traceability：`/quality/review-analysis`（工作区行 + 有效 AC + 人工决定计数）。
- 新 Run summary 快照：原 `build_run_summary` 原样抽取；任务完成自动写
  `generation_history/completion_summary.json`（只写一次）；旧 Run 缺失时按日志实时只读生成。
- 独立评分上传式双模型对比：`/api/scoring/uploads` + `/api/scoring/compare-uploads`，
  复用原 `ModelEvaluationEngine`，不新增评分规则。
- AI 单条重生成：统一走原 AI 编辑通道（Generator + Local Reviewer + 人工确认）。
- 预计耗时：原 `_estimate_total_runtime` 原样抽取，`/api/tools/estimate` + 工作台展示。
- 历史重命名、返回上一 Run、Demo Run 创建（原 demo fixture，明确 demo_mode，无模型）。
- 案例手工编辑使用原 `_parse_list_cell` / `_format_list_for_editor` 等单元格解析/格式化。
- 新增系统监控页面与 `/api/system/monitor`：健康、Worker、队列、模型调用/Token、阶段、
  接口耗时、异常、限制；不可得项明确标注。
- 任务中心支持运行/排队状态、队列位置、取消排队；全局停止后不再自动启动。

### E. 新增/修改文件
```
uat_services/run_lock.py scheduler.py control.py monitor.py
              run_summary.py runtime_estimate.py demo_fixture.py case_text.py
              run_summary_service.py human_review.py scoring_uploads.py
src/llm/request_gate.py
api/routers/system.py extras.py
frontend/src/pages/Monitor.tsx
frontend/src/components/QualityHumanReview.tsx QualityScoringUploads.tsx
tests_v2/test_run_isolation.py fake_pipeline_worker.py
```
修改：`api/main.py`（中间件/生命周期/路由）、`api/routers/{tasks,runs,cases,chat,quality,scoring,workspaces}.py`、
`api/schemas.py`、`api/deps.py`、`src/llm/client_factory.py`、`uat_services/{pipeline_launch,task_manager,case_store,run_index}.py`、
前端 `AppLayout/Tasks/Workbench/History/Cases/Quality/i18n/types/client`。
原 `app.py`、`ai_main.py`、`bank_uat/` 的业务规则、四个 Skill、Validator/Reviewer/Repair/Final Gate/评分架构未改。

## 2. 本轮检查

| 检查 | 结果 |
|---|---|
| Python 语法/导入（api、uat_services、新增 extracted 模块） | 通过 |
| FastAPI OpenAPI | **81 条路由** |
| `tests_v2/test_run_isolation.py` | **9/9 通过**（A–I + CodeBuddy 限制、人工审核格式、summary、Demo、单写者、单元格解析） |
| 只读新接口烟测 | **12/12 通过** |
| `tsc --noEmit` | 通过 |
| `vite build` | 通过（3106 modules） |
| `uvicorn` 启动 | `/api/health`、`/api/system/status`、`/api/system/monitor`、`/api/tools/estimate`、`/monitor` SPA 正常 |

**未执行**：真实 LLM/CodeBuddy、原离线回归、E2E、长时间并发压测、真实业务验收。

## 2.1 本轮截图问题修复（2026-11-27）

- AI Chat 凭据：`api/main.py` 启动时加载项目 `.env`（与 app.py/ai_main.py 一致），
  进程内 Chat/澄清校验/评分与 Worker 使用同一凭据来源；旧“启动 Streamlit”错误文案已改为
  provider/环境变量说明。
- experiment_config：报告 Run `748dbd…aa3` 实际解析到文件夹 `…aa4`（Manifest Run ID 被保留），
  `/chat` 可正常读取；英文页面“No experiment_config”来自 Assistant 侧无条件提示，已改为仅在
  真实缺失/生成中显示，并返回 `manifest_error`。
- AI Chat 锁定：Assistant/Cases 面板只读展示目标 Run 的 Backend/Model/Prompt；
  Chat client 由 manifest 的 `llm_backend/model/generator_prompt_version` 决定，不接受网页默认覆盖。
- 语言：新增字段级 Chat 语言规则（回复跟随本次输入语言；Case 业务字段跟随 Requirement 语言）；
  `原文第N条` 在英文 UI 显示为 `Source item N`（仅显示层）。
- 人工审核：Quality 两个原同名标签改为“人工 AC 审核 / 人工审核记录（原始文件）”；
  Cases 人工统计改为计数而非 JSON。
- Comparison 导航分组：新增 Case Scoring（Kimi K3）与 Model Comparison（纯 Python）；
  Quality 移除评分模块。
- Case Scoring：新增 `uat_services/case_scoring.py` + `scoring_worker.py`，实际调用原
  `UATScoringService`（CodeBuddy CLI / model `kimi-k3`），纳入任务列表、停止与模型准入门。
- 日志：字节偏移增量读取；任务结束复制到 `Run/logs/execution.log`；Workbench 实时日志、
  History “Execution Logs”、Task Centre 日志与下载入口。
- 检查：91 条路由；`tests_v2` 10/10；tsc 通过；vite build 通过（3109 modules）；
  uvicorn `/scoring`、`/comparison`、`/monitor`、`/quality`、`/assistant` 正常。
- 未验证：真实 DeepSeek AI Chat、真实 Kimi K3 评分、Kimi 双结果真实对比。

## 2.2 本轮补充（显示名称 / 评分备用模型）

- History 重命名只写 `Run/uat_chat/run_display_name.json` 显示标签，不再移动物理目录；
  Run ID、Manifest、Case/日志/Checkpoint/Chat/评分/导出目标均不变；搜索同时匹配显示名称与 Run ID。
- 已有手动重命名目录（Run `…aa3` / 文件夹 `…aa4`）继续由 Manifest 身份解析；不自动回改。
- Case Scoring 增加 Kimi K3（首选，CodeBuddy CLI）与 DeepSeek V4.1 Flash（Direct API 备用）；
  复用 `UATScoringService` + Client Factory，同一 Prompt/Schema/指标/权重/产物；显式选择，失败不静默切换。
- metadata 增加 `evaluator_backend`、`evaluator_model_id`、`evaluation_prompt_sha256`、
  `rubric_version`、`scored_at`、`fallback_evaluator`；保留 `ac_statistics`。
- Model Comparison 仍纯 Python；上传评分 metadata 时对评分器/规则差异显示公平性提示。
- 检查：92 条路由；`tests_v2` 11/11；tsc 通过；vite build 通过。
- 未验证：真实 Kimi / DeepSeek 评分调用。

## 2.3 本轮 AI Chat 审核闭环 / 案例版本 / 双层质量（2026-11-27）

- Draft Restore 改为同一 Draft ID reactivate；不再调用 reuse 创建新 ID；保留审核绑定。
- 普通 Save 仅接受 `_review_trusted=True` 且 `decision=LOCAL_REVIEW_PASSED`；
  NEEDS_EVIDENCE/REJECTED/TECHNICAL 均阻止并显示原因。
- AI Chat 编辑/新增最多 3 次 Repair，每次 Repair 后重新审核；失败候选保留。
- 新增 `case_metadata.json`：original_origin、provenance、content_version、AI audit、
  human audit；人工修改与人工确认分离；Human Added 前后端禁止 AI 改写。
- 新增案例版本历史/撤回 API + Case Management 入口；删除保留快照，恢复原 Case ID。
- 新增 `/quality/workspace` 与 Quality 双层展示；原始质量只读，AC 引用按原子去重。
- Tooltip/中英文标签覆盖 Case/Quality/AI Chat 核心指标；AI Chat 空失败头已修复。
- 检查：99 路由；tests_v2 19/19；tsc/build；ai_main/direct/CodeBuddy/dual-path 离线 E2E PASS。
- 未完成：真实双 Worker 并发、真实浏览器、真实外部模型；详见 V2_PRODUCTION_PARITY_REPORT.md。

## 2.4 代码冻结前修复（2026-11-27 Round 6）

- 查明 aa3：evidence V1 = NEEDS_EVIDENCE 8，V2 counts = PASS 8；Final Gate 仅取
  counts_v2，导致历史 PASS。新 Run 同时要求 evidence V1，不能再用 V2 覆盖。
  历史 Run 只读展示，不重写。
- 澄清：aa3 的 3 个问题实际为 Optional（blocking=0）；新增 Blocking 分类保护，
  skip/answer/start/resume/worker 均拒绝真正必须澄清的跳过。
- ReAct 取消固定 3 工具上限，8 model turns / 40 action 安全预算，保留总结轮、
  allowlist、重复无进展保护、Stop All/request_gate。
- AI Chat 固定三轮（首轮+2 次重生成），PASS/NEED HUMAN/WRONG 分类与回退；
  NEED HUMAN 单独风险确认保存，不计 PASS。
- Quality Artifacts/下载、Workspace 删除恢复/来源审核/版本、Monitoring ReAct/Token、
  Scoring 输入版本与 hash 元数据补齐。
- 检查：99 路由；tests_v2 19/19；Final Gate 专项、ai_main/direct/CodeBuddy/dual-path 离线 E2E 通过；tsc/build。
- 未完成：两个真实 Worker 重叠并发、真实浏览器、真实外部模型。

## 3. 已知限制 / 仍需验证

1. CodeBuddy 仅允许 1 个并发（CLI 隔离无法证明）；两 CodeBuddy 并行需后续验证 CLI 的会话/授权隔离。
2. 在途外部请求无法撤回；全局停止只保证不再发起新请求，费用可能已产生。
3. 无按任务的模型调用预算；仅可选时间上限。监控中供应商限流/缓存 Token 等不可得项明确标注。
4. 旧 Run 无日志时实时 summary 较稀疏（只填可核实产物字段）。
5. 原 Streamlit 的全局保护未改；Run 级隔离只覆盖 V2 API。
6. 未做前端代码分包；bundle 约 1.39MB（gzip 430KB）。

## 4. 下一步

1. 用户用 `.\start_v2.ps1` 进行真实业务验收：A/B 并发、排队、单任务/全局停止、Resume、AC 人工审核、
   评分配对、Demo Run。
2. 若验收双 CodeBuddy 并发，需要先在 CLI 层验证会话/授权隔离，再调整 `codebuddy_limit`。
3. 如需模型调用预算，需先让 `ai_main`/Client 暴露按任务的调用计数与拒绝逻辑，不能在网页层伪造。
4. 更新清单/状态文件；不重建正式 ZIP。
