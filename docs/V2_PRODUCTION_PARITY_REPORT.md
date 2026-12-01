# Bank AI UAT V2 代码冻结前验收报告（Round 6）

日期：2026-11-27（Asia/Shanghai）  
基线：`docs/V2_PRODUCTION_PARITY_REPORT.md`（03:30）与当前实际源码。  
本轮未真实调用 DeepSeek/Kimi/CodeBuddy；未修改真实 Run 的业务文件。

## 1. 结论摘要

| 项目 | 状态 | 说明 |
|---|---|---|
| 初始 NEEDS_EVIDENCE→PASS 根因 | PASS（已查明） | V1 evidence=NEEDS8，V2 counts= PASS8，Final Gate 只取 counts_v2 |
| Final Gate 正式依据修复 | PASS | 新 Run 同时消费 evidence V1 与 counts_v2；历史 Run 只展示不重写 |
| 必须澄清可跳过 | PASS（修复） | 实际 aa3 的 3 个问题为 Optional；新增 Blocking 保护 |
| ReAct 固定 3 工具上限 | PASS（代码） | 改为 8 model turns/40 action 安全预算，保留总结轮 |
| AI Chat 固定三轮 | PASS（代码） | 首轮+两轮重新生成；PASS/NEED HUMAN/WRONG 分类与回退 |
| PASS 与 NEED HUMAN 均 Draft | PASS | 人工保存前不改正式工作区 |
| NEED HUMAN 风险确认保存 | PASS | 独立路径，要求可信审核记录 |
| Quality Artifacts | PARTIAL | 扩展真实文件清单/下载；未逐项做浏览器验收 |
| Workspace 入口 | PARTIAL | 删除案例/恢复、版本/撤回、来源/审核入口；非全部字段列 |
| Monitoring | PARTIAL | 补 ReAct、Token 层；部分 Provider 指标缺失为 N/A |
| 两组真实 Worker 并发 | NOT_TESTED | 未启动两个真实 ai_main Worker；不使用旧 Fake Worker 冒充 |
| 真实浏览器 E2E | NOT_TESTED | 环境未执行 |
| 真实外部模型/CLI | NOT_TESTED | 禁止真实调用 |

## 2. P0-1：8 条 NEEDS_EVIDENCE 为何最终成为 8 条 PASS

### 2.1 实际产物证据

Run `748dbd6c19094fdc35536db319b90aa3`（文件夹 aa4）：

- `bank_v1/case_evidence.json`：`initial.counts = PASS 0 / FAIL 0 / NEEDS_EVIDENCE 8`；
  `final.counts` 同样为 `NEEDS_EVIDENCE 8`。
- 但同一 `case_evidence.final` 的 `counts_v2 = PASS 8 / FAIL 0 / NEEDS_EVIDENCE 0`。
- `bank_v1/initial_validation.json` 与 `final_validation.json` 的 `counts` 也为 PASS 8；
  这是 `validate_cases()` 的 V1 结构/绑定检查结果。
- `final_validation.counts_v2` 被写成 PASS 8，来源
  `bank_v1/case_evidence.json::ac_audit`。
- `final_pipeline_status.json`：`gate_status=PASS`、`pipeline_status=PASS`、
  `official_pass=true`、`blocking_reasons=[]`。
- 8 条案例的 `status` 均为 NEEDS_EVIDENCE，而每条 `status_v2` 均为 PASS；
  `source_trust` 为 `AC_ATTRIBUTION:8`、`EXACT_QUOTE:0`。

### 2.2 真实代码原因

1. `bank_uat/validation.py::audit_case_evidence()` 同时维护两套状态：
   - `status`（严格 evidence V1）：要求案例自身提供可追溯来源引用；8 条均为
     `POST_HOC_CANDIDATE` / `AC_ATTRIBUTION_SOURCE`，故 NEEDS_EVIDENCE。
   - `status_v2`（语义 + AC 归因层）：`_source_ok = bool(exact or resolved_ac)`，
     只要 Generator 的 `ac_ref` 能解析出正式 AC，并且 Reviewer 语义为
     `REVIEWER_CONFORMS`、逐 AC verdict 为 `VERIFIED`，就进入 PASS 分支
     （`SEMANTICS_AND_SOURCE_VERIFIED`）。
2. `ai_main.py` 在写完 `case_evidence` 后，把 `_final_report['counts_v2'] =
   _ac_final['counts_v2']`；没有把 `status`/`counts` 作为 Final Gate 的独立
   必过层传入。
3. `bank_uat/final_gate.py` 的 Validator 检查使用：
   `counts = validator.get("counts_v2") or validator.get("counts")`，
   因此优先读取 V2 PASS 8，忽略 V1 NEEDS_EVIDENCE 8，最终 PASS。
4. `validate_cases()` 的 `counts` PASS 8 来自 `_bind_formal_case_evidence()`
   对案例文本中的 AC 原文绑定；它不是 `case_evidence` 的严格来源引用审计。
   两套 V1 结果的口径也不同，不能混为一个 PASS。

**结论**：不是证据真的从 8 条改善为 8 条；而是 **V2 语义/AC 归因层覆盖了
V1 严格证据层，Final Gate 又优先采用了 V2**。事后 AC 引用 + Reviewer
CONFORMS 没有被当作“事实改善”，但被 Final Gate 当成了正式 PASS 依据。

### 2.3 修复

- `ai_main.py` 新增写入 `final_validation.evidence_counts`（来自
  `case_evidence.final.counts`）及来源标记。
- `bank_uat/final_gate.py` 的 Validator 检查同时读取：
  - `counts_v2`（语义/AC 层）
  - `evidence_counts`（严格 evidence V1）
  - FAIL 任一为 FAIL；NEEDS_EVIDENCE 任一 >0 → `VALIDATOR_NEEDS_EVIDENCE`
    （severity REVIEW，`COMPLETED_WITH_REVIEW`，`official_pass=false`）。
- 新增 `tests/test_final_gate.py::test_04b`：V2 PASS + V1 NEEDS_EVIDENCE
  必须得到 `COMPLETED_WITH_REVIEW`，不得 PASS。
- 真实 Run aa3 的旧 `final_pipeline_status.json` **不重写**；Quality 页面
  现在显示 `evidence V1` 的 PASS/FAIL/NEEDS_EVIDENCE 与警告，历史 PASS
  不再被页面解释为“全部正式证据已通过”。

### 2.4 逐案例证据状态

- 8/8：`status=NEEDS_EVIDENCE`，`status_v2=PASS`，`source_trust=AC_ATTRIBUTION`。
- 没有任何一条在本轮被新正式证据提升；未伪造 PASS。
- 真实业务错误未被改为 NEEDS_EVIDENCE；V1/V2 的 FAIL 仍保持 FAIL。

## 3. P0-2：必须澄清的 Requirement 为什么可跳过

### 3.1 真实 aa3 数据

- `requirement_gaps_v2.json` 的 `gap_report.counts`：
  `requirements 2 / testable 2 / needs_clarification 0 / questions 3 / blocking 0`。
- 3 个问题均为 `OPTIONAL_RISK_SUGGESTION`、`severity=advisory`、
  `blocking=false`：通知渠道、通知时限、通知内容未定义。
- `preflight_clarifications.json`：`decision=skipped`，`questions=[]`。
- `issue_controller.json` 3 个 OPEN Issue：`NEEDS_CLARIFICATION`，`severity=low`，
  `route=NEEDS_HUMAN`，target 为上述 3 个 gap；均在生成前就已记录。
- 因此本 Run 的 skip **不是绕过 Blocking**；是现有分类器把它们判为 Optional。
  最终 `Final Pending Manual Review IDs` 为空是旧设计没有把 Optional OPEN
  Issue 放进 pending，不代表它们不存在；网页现在从 issue_controller 显示 3 个 OPEN。

### 3.2 发现的真实绕过缺陷

`uat_services/clarification.py::skip_clarification()` 原实现**无条件**写入
`CLARIFICATION_APPROVED` 并清空问题；`apply_answers()` 在“未填写任何回答”时也直接
按原文继续。它不检查 payload 中是否存在真正 `blocking/MANDATORY_GAP` 项。
FastAPI start/resume 也只检查 stage/questions 字段，不检查问题分类。

### 3.3 修复

新增 `required_questions()` / `has_required_unresolved()`：

- 仅 `blocking=true`、`origin=MANDATORY_GAP`、`classification=BLOCKING_GAP`/
  `REQUIRED`/`MANDATORY`、或 `severity=blocking` 才算阻断；
- Optional 风险建议永不阻断；
- `skip_clarification` 遇到 Blocking 返回 `ok:false`，不写 APPROVED 上下文；
- `apply_answers` 无有效回答且有 Blocking 时返回 `blocking_unanswered`；
- `tasks.start`、`tasks.resume`、`pipeline_launch.launch_pipeline` 三次权威检查；
  直接调用 FastAPI/Worker 不能绕过；
- 空白、纯空格按空回答处理；未通过答案校验的 mandatory 仍不允许继续；
- UI 在 `ok:false` 时显示本地化错误，不只依赖按钮禁用。

真实 aa3 保持原历史 skip 结果（因为其 3 个问题实际是 Optional）；新 Run 的
真正 Blocking 会被阻止。未把历史 Optional 自动改成 Blocking。

### 3.4 3 个 OPEN Issue 的最终分类

1. `NOTIFICATION_CHANNEL_UNDEFINED`：Optional/低风险，保留 OPEN，不阻断。
2. `NOTIFICATION_TIMING_UNDEFINED`：Optional/低风险，保留 OPEN，不阻断。
3. `NOTIFICATION_CONTENT_UNDEFINED`：Optional/低风险，保留 OPEN，不阻断。

`Final Gate` 的 `blocking_reasons` 不含它们是正确的（非硬阻断），但 Quality
页面必须显示它们；本轮已接入 `issue_controller` 展示。

## 4. ReAct 固定工具上限

- 原 `BoundedBankReAct`：`max_tool_rounds=3`、硬编码 `max_tools=3`；
  第 3 个工具执行后立即 `break`，最后无机会返回模型做总结，真实
  `react_status.json` 为 `VERIFIED_TOOLS_EXECUTED_INCOMPLETE` /
  `TOOL_BUDGET_REACHED`（model_turns=1、tool_actions=3）。
- 现在：
  - 默认 `max_tool_rounds=8`（允许 1–12），安全预算
    `BANK_V1_REACT_MAX_TOOL_ACTIONS` 默认 40，不再有固定 3 次上限；
  - 工具执行后**继续下一模型轮**，保留总结；
  - 工具 Allowlist、参数校验、整体超时、模型请求超时、request_gate/Stop All、
    重复“工具+参数”两次无进展保护继续保留；
  - 同一工具不同 Requirement/参数可合法重复；
  - 达到安全预算返回 `TOOL_ACTION_SAFETY_BUDGET_EXHAUSTED` 观察，模型仍可总结；
  - 未完成/停止/技术异常保留真实工具观察，状态不伪造 COMPLETED。
- 历史 aa3 的 `react_status.json` 不重写；新 Run 才使用新逻辑。
- 专项单测：`tests/test_bank_v1.py` 的 ReAct read-only/协议测试通过；
  未新增真实外部调用。

## 5. AI Chat 固定三轮

`src/uat_chat/assistant.py` 已改为最多 3 轮（首轮 + 2 次重新生成）：

1. 每轮真实执行 Generator（或既有 repair controller）→ Python Validator →
   Local Reviewer；每轮保存候选内容、hash、validator/reviewer 结果、原因。
2. 分类：`PASS`、`NEED_HUMAN`、`WRONG`、`TECHNICAL`。
3. 选择规则：
   - 任意轮 PASS 立即停止并选择该轮；
   - 第三轮 PASS → 第三轮；
   - 第三轮 NEED HUMAN → 第三轮；
   - 第三轮 WRONG → 最近一次合格 NEED HUMAN（第二轮优先，其次第一轮）；
   - 三轮均无 PASS/NEED HUMAN → 抛错，不创建可保存 Draft，保留各轮诊断。
4. PASS Draft 与 NEED HUMAN Draft 都只是 Proposal，等待人工 Save/Discard；
   未保存前不改变正式工作区/质量。
5. NEED HUMAN 风险确认保存：
   - `POST /chat/proposals/{id}/save?human_review=true`；
   - 后端校验 `_review_trusted`、`candidate_class=NEED_HUMAN`、非 WRONG/技术失败、
     无 Validator FAIL；
   - 保存后 metadata 记录 `risk_acceptance`，AI 结果保留 NEEDS_EVIDENCE，
     人工状态仍待审核，不计入 AI PASS。
6. Draft Restore 保持原 Draft ID 与审核绑定；不调用模型。

共享审核标准：Local Reviewer 复用真实 `review_chat_draft()`、正式 Requirement/
Formal AC/证据上下文和现有 Reviewer Client；不降低审核要求，不把局部 Reviewer
冒充 Final Gate。主 Pipeline 的其他 Repair/ReAct 未删除。

专项测试：
- `tests/test_chat_repair_save_e2e.py`：真实生成+Reviewer 修复流程；NEEDS_EVIDENCE
  不再可普通保存（新契约）。
- `tests_v2` R/S/T/U/W/Y：Draft 同 ID、来源/审核隔离、可信 PASS 保存、
  NEED HUMAN 风险保存、三轮选择逻辑。
- 未完成场景 A–H 的完整模型参数化测试（外部模型不允许）；选择逻辑和保存契约有
  直接单测。

## 6. 质量、案例、版本、AC

- 双层：Original Generation Quality 永久只读；Current Workspace Quality 依据
  当前案例 + 当前有效审核记录；新增 `/quality/workspace`。
- AI 修改后保存：AI 来源累积、审核结果更新，人工状态不自动 Confirmed；
- 人工修改：Human Modified、内容版本增加、旧 AI 审核变 Not Re-reviewed、
  人工状态回待审；仅人工确认不产生 Human Modified、不改 AI；
- Human Added：后端四入口（Chat task loop、regenerate、ai-edit、_run_ai_draft）
  权威拒绝，前端禁用并解释；人工编辑/审核/删除/恢复仍可；
- 删除保存快照，恢复原 Case ID；新增已删除案例入口；AC 按唯一集合计；
- `uat_services/case_meta.py` 记录 original_origin/provenance/content_version/
  AI/human review/risk_acceptance；
- 工作区 Excel 导出追加来源/AI/人工状态列；原始 UAT_Final.xlsx 不变。

Quality Artifacts 扩展：Manifest、Requirements Base/Enhanced/Verified、
Enhancement、Preflight/Approved Clarification、Gap Analysis、Scenario Plan、
Generator AC Claims、Generator Context、Validation V1/V2、Reviewer、Repair、
AC Identity/Coverage/Evidence Registry/Case Evidence/Human Review、ReAct、
Issue Controller、Execution Readiness、Metrics/Plan、Usage/Timing、XLSX、日志。
新增安全下载端点 `/quality/artifact/{key}/download`，只允许固定白名单路径。
缺失文件显示 missing，不伪造空文件。

## 7. 日志、监控、评分、Comparison

- 日志：现有字节增量读取、Run 归属、持久化与下载保留；Task/History/Scoring 分开；
  原始日志不翻译，固定状态由 UI i18n 展示；本 Run 历史日志未被重写。
- Monitoring：新增 reasoning/total token 与 ReAct model turns/tool actions/
  verified observations/status；无 usage 时显示 N/A，不把未知当 0；
  Provider 限额/费用无可靠数据时继续 N/A。
- 评分：保留 Kimi 优先、DeepSeek 显式选择；metadata 增加 scoring_input
  （source Run、生成 backend/model/prompt、UAT/Requirement SHA256、样本数）、
  evaluator backend/model、prompt hash、rubric、scored_at、fallback、AC stats；
  旧评分不覆盖，未自动重评。
- Comparison：仍纯 Python，无 LLM；不同 evaluator/rubric 显示公平性提示；
  缺失指标 N/A；不改变原评分权重。

## 8. 生产路径验证

已实际执行（本轮）：

| 测试 | 结果 |
|---|---|
| `tests/test_ai_main_offline_e2e.py` | PASS（真实 ai_main + Fake LLM 边界） |
| `tests/test_dual_path_pipeline_e2e.py` | PASS 4/4 |
| `tests/test_ai_main_direct_client_e2e.py` | PASS |
| `tests/test_ai_main_codebuddy_client_e2e.py` | PASS（真实 CodeBuddyClient + Fake CLI） |
| `tests/test_final_gate.py`（含 V1/V2 层测试） | PASS 23/23 |
| `tests/test_governed_repair_real_worker.py`（统一三轮 Agent，Direct+CodeBuddy） | PASS 12/12 |
| `tests/test_governed_repair_bank_worker.py`（BANK_V1 Formal AC 三轮） | PASS 1/1 |
| `tests/test_governed_repair_core.py`（Gate/分类/回退） | PASS 11/11 |
| `tests/test_governed_repair_api.py`（API 读取模型） | PASS 4/4 |
| `tests/test_governed_repair_api_http.py`（FastAPI 下载契约） | PASS 2/2 |
| `tests_v2/test_run_isolation.py` | PASS 19/19 |

构建/静态检查：FastAPI **99 条路由**；`tsc --noEmit` PASS；Vite build PASS
（`frontend/dist/assets/index-Dffbi45y.js`，2026-11-27 21:40）；Python compile/import PASS。

当前工作区接口核对（aa3，只读）：

- `/quality/workspace`：8 个有效审核样本，0 个 PASS 样本，通过率 0%，
  内容审核覆盖率 100%；因为严格 evidence V1 仍是 NEEDS_EVIDENCE 8。
- 历史 `final_pipeline_status.json` 仍为旧的 PASS，未重写；Quality 显示
  evidence V1 警告与 3 个 OPEN Optional issue。

未完成/未验证：

- 两个真实 Scheduler/Worker/ai_main 进程的**时间重叠**并发：NOT_TESTED。
  旧 Fake Worker 测试不冒充。
- 真实浏览器 Playwright：NOT_TESTED。
- 真实 DeepSeek/Kimi/CodeBuddy 外部服务：NOT_TESTED；无外部账号/额度。
- 真实 CodeBuddy CLI 认证、服务端 Skill 遵循：NOT_TESTED。

因此本报告不宣称“完整真实生产链全部通过”。

## 9. 真实历史保护

只读检查，未写入真实业务文件。检查：

- Run aa3 → 文件夹 aa4 身份解析正常；
- 无 `uat_chat/case_metadata.json`（只读接口未生成真实 metadata）；
- `UAT_Final.xlsx`：12,652 bytes，mtime 2026-11-26 23:25:32；
- `chat_history.db`：102,400 bytes，mtime 2026-11-27 03:37:02；event 8 是
  500ff852 的 discarded（03:37 本地时间，网页用户操作；DSH 未调用 Discard）；
  没有 DSH 测试写入该真实 DB。
- Runs 226，scoring_jobs 0；无真实 API Key/CodeBuddy 配置/银行知识库修改；
- 未改写 aa3 的 final gate、case_evidence、react_status 或历史 Proposal。

## 10. 修改文件（本轮）

- `ai_main.py`（evidence_counts、三轮/质量相关接线）
- `bank_uat/validation.py`（本轮未改算法；已查明 V1/V2 双状态根因）
- `bank_uat/final_gate.py`（同时消费 evidence V1 + counts_v2）
- `bank_uat/react.py`（取消固定 3 工具上限，保留预算/总结/Stop）
- `uat_services/clarification.py`、`api/routers/tasks.py`、
  `uat_services/pipeline_launch.py`（Blocking 澄清保护）
- `src/uat_chat/assistant.py`（三轮候选/回退）
- `src/uat_chat/actions.py`、`chat_service.py`、`memory.py`、
  `api/routers/chat.py`（PASS/NEED HUMAN 保存、Restore）
- `api/routers/cases.py`、`uat_services/case_meta.py`、
  `uat_services/workspace_quality.py`（来源/审核/删除恢复/质量）
- `api/routers/quality.py`、`uat_services/quality_read.py`（Artifacts/下载/警告）
- `uat_services/monitor.py`、`uat_services/scoring_worker.py`
- 前端 `Cases.tsx`、`Quality.tsx`、`Monitor.tsx`、`ChatPanel.tsx`、`i18n.tsx`
- 测试：`tests_v2/test_run_isolation.py`（19）、`tests/test_final_gate.py`、
  `tests/test_chat_repair_save_e2e.py`（新契约）

## 11. 冻结建议

- P0 代码缺陷（证据层被 V2 覆盖、Blocking 澄清可跳过、WRONG/不可信候选保存、
  NEED HUMAN 误入 PASS、Draft 身份）已做最小修复并有本地证据。
- 但**两个真实 Worker 并发、真实浏览器、真实外部模型**仍为 NOT_TESTED；
  因此建议冻结“功能候选版本”，由用户进行少量真实网页/外部模型验收后再宣布
  生产可用；不建议直接宣称生产验收完成。
