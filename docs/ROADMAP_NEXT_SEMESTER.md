# BANK AI-UAT V1 — 下学期开发路线（Next-Semester Roadmap）

> 状态：V1 阶段性验收结束（2026-11-22）。当前最新代码即正式 BANK AI-UAT V1。
> 本文记录尚未验证/未完成项，作为下学期重启入口。只列事实，不重复历史。

## 一、尚未验证的 V1 功能（优先级从高到低）

### P0 — 阻断继续正式验收
1. 真实浏览器端到端（E2E）操作：Add / Delete 全 UI 流程、多 Case 批量 Save/Undo 与冲突弹窗。
2. 真实浏览器 Excel 下载：下载载荷字节一致性（byte equality）、跨 Run 导出隔离。
3. AI 新增（AI Add）的完整「已评审 Save 路径」——当前为设计限制。
4. **真实模型端到端生成**：当前离线工程环境已验证中英文完整生产链（Fake LLM），但真实模型 API 环境与账户差异尚未验收。

### P1 — 需要真实模型才能完成的验收
5. 真实付费模型业务质量评估（H0–H4 全模型对比）。
6. 真实模型 Reviewer 准确率评估。

### P2 — 工程化与运行
7. Skill Registry 运行时效果验证（当前 4 个 Skills 仅静态存在）。
8. 部署 / 并发 / 负载测试。
9. Discarded Draft 导出、导出文件锁失败与重试注入。

## 二、已确认完成项（2026-11-22）

- **中英文 UI 文案修复**：历史选择框 / 历史详情 / 枚举标签 / 隔离提示随语言切换；业务原文不变。
- **生成期间历史只读**：「修改历史」按钮在生成运行中禁用，后端 `_restore_selected_history_run` 守卫拒绝切换；生成结束恢复权限。
- **Issue Repair Bridge / Gate 1 / Gate 2** 35 项定向测试通过（含 `field_scope_check` 默认拒绝与越权字段拒绝）。
- **AI Chat / Excel 回归** 13 项通过。
- **中英文文案及历史只读专项** 11 项通过。
- **中英文真实 Worker/Pipeline 离线 E2E** 2 项通过（app.py 入口 → Job → Worker → ai_main.py → Fake LLM → Excel 持久化）。
- 生产代码仅在语言/只读修复处改动；Prompt、Formal AC、Gate 授权边界、原始 Excel、历史 Run 均未修改。

## 三、下学期重启方法

1. 解压 `V1_FINAL_BACKUP_20261122/bank_ai_uat_v1_source_20261122.zip` 到新目录。
2. 按 `V1_FINAL_BACKUP_20261122/RECOVERY_INSTRUCTIONS.md` 恢复环境与依赖。
3. 对照 `docs/V1_FINAL_ACCEPTANCE_REPORT.md` 的「未验证清单」从上表 P0 开始。
4. 不调用真实付费 LLM、不修改历史 Run 的前提下，先跑离线回归再进入真实模型阶段。

## 四、红线（延续 V1 既有约束）

- 不修改主 Generator H0–H4 Prompt、主 Reviewer Prompt、Formal Requirement/AC、RISK_HINT_ONLY、Run Guard、Candidate Validator、Gate 1/Gate 2 授权边界。
- `field_scope_check` 默认拒绝：allowed_fields 为空时禁止放行。
- 真实 LLM 调用与外部 HTTP 在离线回归阶段保持 0。
