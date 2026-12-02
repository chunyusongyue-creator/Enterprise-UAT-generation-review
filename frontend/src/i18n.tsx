import { createContext, useCallback, useContext, useMemo, type ReactNode } from "react";
import type { Language, LocalizedLabel } from "./api/types";

interface Entry {
  zh: string;
  en: string;
}

const MESSAGES: Record<string, Entry> = {
  "common.loading": { zh: "加载中…", en: "Loading…" },
  "common.refresh": { zh: "刷新", en: "Refresh" },
  "common.save": { zh: "保存", en: "Save" },
  "common.cancel": { zh: "取消", en: "Cancel" },
  "common.close": { zh: "关闭", en: "Close" },
  "common.confirm": { zh: "确认", en: "Confirm" },
  "common.search": { zh: "搜索", en: "Search" },
  "common.filter": { zh: "筛选", en: "Filter" },
  "common.reset": { zh: "重置", en: "Reset" },
  "common.actions": { zh: "操作", en: "Actions" },
  "common.status": { zh: "状态", en: "Status" },
  "common.details": { zh: "详情", en: "Details" },
  "common.all": { zh: "全部", en: "All" },
  "common.total": { zh: "共 {total} 条", en: "{total} total" },
  "common.none": { zh: "无", en: "None" },
  "common.error": { zh: "错误", en: "Error" },
  "common.success": { zh: "成功", en: "Success" },
  "common.warning": { zh: "注意", en: "Warning" },
  "common.copy": { zh: "复制", en: "Copy" },
  "common.open": { zh: "打开", en: "Open" },
  "common.download": { zh: "下载", en: "Download" },
  "common.required": { zh: "必填", en: "Required" },
  "common.optional": { zh: "可选", en: "Optional" },
  "common.rows": { zh: "行", en: "rows" },
  "common.language": { zh: "语言", en: "Language" },
  "common.unknown": { zh: "未知", en: "Unknown" },

  "nav.workbench": { zh: "工作台", en: "Workbench" },
  "nav.tasks": { zh: "任务中心", en: "Task Centre" },
  "nav.history": { zh: "历史记录", en: "History" },
  "nav.cases": { zh: "案例管理", en: "Case Management" },
  "nav.assistant": { zh: "AI 助手", en: "AI Assistant" },
  "nav.quality": { zh: "质量评估", en: "Quality" },
  "nav.settings": { zh: "系统配置", en: "Settings" },
  "nav.groupWorkspace": { zh: "生产工作区", en: "Production" },
  "nav.groupGovernance": { zh: "治理与配置", en: "Governance" },

  "app.title": { zh: "Bank AI UAT V2", en: "Bank AI UAT V2" },
  "app.subtitle": { zh: "企业级 UAT 生成与审核平台", en: "Enterprise UAT generation & review" },
  "app.localOnly": { zh: "本地部署 · 仅监听 localhost", en: "Local deployment · localhost only" },
  "app.streamlitFallback": { zh: "原 Streamlit 版本仍在 8501 端口保留，作为备用入口。", en: "The original Streamlit app is kept on port 8501 as a fallback." },

  "header.workspace": { zh: "工作区", en: "Workspace" },
  "header.run": { zh: "当前 Run", en: "Current Run" },
  "header.backend": { zh: "Backend", en: "Backend" },
  "header.model": { zh: "Model", en: "Model" },
  "header.task": { zh: "后台任务", en: "Background" },
  "header.noWorkspace": { zh: "未选择", en: "Not selected" },
  "header.idle": { zh: "空闲", en: "Idle" },
  "header.running": { zh: "运行中", en: "Running" },
  "header.collapse": { zh: "收起导航", en: "Collapse navigation" },

  "status.completed": { zh: "已完成", en: "Completed" },
  "status.failed": { zh: "失败", en: "Failed" },
  "status.incomplete": { zh: "未完成", en: "Incomplete" },
  "status.waiting": { zh: "待处理", en: "Waiting" },
  "status.running": { zh: "运行中", en: "Running" },
  "status.stopped": { zh: "已停止", en: "Stopped" },
  "status.draft": { zh: "草稿", en: "Draft" },
  "status.saved": { zh: "已保存", en: "Saved" },
  "status.discarded": { zh: "已放弃", en: "Discarded" },
  "status.reverted": { zh: "已撤回", en: "Reverted" },
  "status.stopping": { zh: "正在安全停止", en: "Stopping Gracefully" },
  "status.paused": { zh: "已暂停，可恢复", en: "Paused — Resumable" },
  "status.resuming": { zh: "正在恢复", en: "Resuming" },
  "status.queued": { zh: "排队中", en: "Queued" },
  "header.queue": { zh: "排队", en: "Queued" },
  "header.limit": { zh: "并发上限", en: "Concurrency" },
  "header.stopAll": { zh: "立即停止所有任务", en: "Stop all tasks" },
  "header.stopAllResult": {
    zh: "正在安全停止：{stopping} 个运行任务，{paused} 个排队任务已暂停。",
    en: "Stopping gracefully: {stopping} running and {paused} queued task(s) paused.",
  },
  "header.blockModels": { zh: "禁止模型请求", en: "Block model requests" },
  "header.allowModels": { zh: "重新允许模型请求", en: "Allow model requests" },
  "header.modelsBlocked": { zh: "模型请求已禁止", en: "Model requests blocked" },
  "header.control": { zh: "全局任务控制", en: "Global task control" },
  "header.stopConfirm": {
    zh: "安全停止所有本系统生成任务？每个任务会完成当前执行组、保存结果与断点后停止；排队任务暂停且不会自动启动。",
    en: "Gracefully stop all system-managed generation tasks? Each finishes its current execution group, saves results and a checkpoint, then stops; queued tasks pause and do not auto-start.",
  },
  "nav.monitor": { zh: "系统监控", en: "Monitoring" },
  "monitor.title": { zh: "系统监控", en: "Monitoring" },
  "monitor.desc": {
    zh: "显示真实可获得的健康、Worker、队列、模型调用、Token、阶段与接口耗时；不可获得的统计明确标注不可用。",
    en: "Real health, workers, queue, model usage, tokens, stages and API latency. Unavailable metrics are labelled, never fabricated.",
  },
  "monitor.health": { zh: "服务健康", en: "Service health" },
  "monitor.tasks": { zh: "任务与队列", en: "Tasks & queue" },
  "monitor.workers": { zh: "Worker 进程", en: "Worker processes" },
  "monitor.usage": { zh: "模型调用与 Token", en: "Model usage & tokens" },
  "monitor.stages": { zh: "Agent 阶段", en: "Agent stages" },
  "monitor.timings": { zh: "接口耗时", en: "API timing" },
  "monitor.exceptions": { zh: "异常记录", en: "Exceptions" },
  "monitor.limits": { zh: "预算与并发限制", en: "Limits" },
  "monitor.unavailable": { zh: "不可获得的统计", en: "Unavailable metrics" },
  "monitor.running": { zh: "运行任务", en: "Running" },
  "monitor.queued": { zh: "排队任务", en: "Queued" },
  "monitor.setLimit": { zh: "保存限制", en: "Save limits" },
  "monitor.timeLimit": { zh: "任务时间上限（分钟，0=不限）", en: "Task time limit (minutes, 0=off)" },
  "tasks.downloadLog": { zh: "下载生成日志", en: "Download execution log" },
  "tasks.scoringJob": { zh: "独立评分任务", en: "Independent scoring job" },
  "workbench.liveLog": { zh: "实时运行日志", en: "Live execution log" },
  "workbench.openLogs": { zh: "查看实时日志", en: "Open live log" },
  "history.executionLogs": { zh: "运行日志", en: "Execution Logs" },
  "history.logUnavailable": { zh: "该 Run 没有可读取的生成日志。", en: "No execution log is available for this Run." },
  "history.downloadLog": { zh: "下载运行日志", en: "Download execution log" },
  "history.logSource": { zh: "日志来源", en: "Log source" },
  "history.chatLogNote": { zh: "聊天记录、操作记录、运行日志与评分日志分别独立。", en: "Chat, operations, execution logs and scoring logs are separate." },
  "tasks.cancelQueue": { zh: "取消排队", en: "Cancel queued" },
  "tasks.queuePosition": { zh: "队列位置 {position}", en: "Queue #{position}" },
  "tasks.queuedNotice": {
    zh: "任务已进入 FIFO 等待队列；有空闲 Worker 时自动开始。",
    en: "Task is waiting in the FIFO queue and starts when a worker slot is free.",
  },
  "workbench.estimateMode.stage_history": { zh: "阶段历史估算", en: "Stage history" },
  "workbench.estimateMode.complexity_stage_history": { zh: "复杂度+阶段历史", en: "Complexity + stage history" },
  "workbench.estimateMode.profile_total_history": { zh: "同 Profile 总耗时历史", en: "Profile total history" },
  "workbench.estimateMode.complexity_adjusted_fallback": { zh: "复杂度调整兜底", en: "Complexity-adjusted fallback" },
  "workbench.estimateMode.legacy_total_history": { zh: "旧历史兜底", en: "Legacy history fallback" },
  "workbench.estimateMode.unknown": { zh: "未知估算模式", en: "Unknown estimate mode" },
  "workbench.estimateModeHint.stage_history": {
    zh: "当前 Timing Profile 已有足够的 Extraction / Generator / Reviewer 阶段样本，按阶段历史估算。",
    en: "The current Timing Profile has enough Extraction / Generator / Reviewer stage samples; estimate uses stage history.",
  },
  "workbench.estimateModeHint.complexity_stage_history": {
    zh: "阶段样本充足，并叠加 Adaptive Generator 的复杂度调整。",
    en: "Stage samples are sufficient, with an Adaptive Generator complexity adjustment.",
  },
  "workbench.estimateModeHint.profile_total_history": {
    zh: "当前 Profile 阶段样本不足，改用同 Profile、同 Requirement 数量的最近成功总耗时中位数。",
    en: "Stage samples are insufficient; uses median total elapsed of recent successful runs with the same Profile and requirement count.",
  },
  "workbench.estimateModeHint.complexity_adjusted_fallback": {
    zh: "阶段样本不足，使用旧历史总耗时并叠加复杂度调整作为保守兜底。",
    en: "Stage samples are insufficient; uses legacy total history with a complexity adjustment as a conservative fallback.",
  },
  "workbench.estimateModeHint.legacy_total_history": {
    zh: "当前 Profile 历史不足，使用旧历史总耗时作为保守兜底。",
    en: "Current Profile history is insufficient; uses legacy total history as a conservative fallback.",
  },
  "workbench.estimateModeHint.unknown": {
    zh: "估算器返回了未知模式；保留原始估算依据。",
    en: "The estimator returned an unknown mode; the original basis is retained.",
  },
  "workbench.estimateProfile": { zh: "Timing Profile", en: "Timing Profile" },
  "workbench.estimateSamples": { zh: "阶段样本", en: "Stage samples" },
  "workbench.estimateThreshold": { zh: "启用阈值", en: "Activation threshold" },
  "workbench.estimateHistorySamples": { zh: "历史样本", en: "History samples" },
  "workbench.estimateStageDescription": {
    zh: "按当前 Timing Profile 的阶段历史估算；实际耗时可能受复杂度、Batch 和 Reviewer 次数影响。",
    en: "Estimated from current Timing Profile stage history; actual duration may vary with complexity, batches and review attempts.",
  },
  "workbench.estimateProfileDescription": {
    zh: "当前阶段样本不足（阈值见上方）；按最近 {history} 次同 Profile、{requirements} 条 Requirement 的成功总耗时中位数估算。",
    en: "Stage samples are below the threshold above; estimated from median total elapsed of the latest {history} successful same-profile run(s) with {requirements} requirements.",
  },
  "workbench.estimateLegacyDescription": {
    zh: "当前 Profile 历史不足，使用旧历史总耗时作为保守兜底；原始估算依据见 Tooltip。",
    en: "Current Profile history is insufficient; legacy total runtime is used as a conservative fallback. Original basis is in the Tooltip.",
  },
  "workbench.estimateComplexityDescription": {
    zh: "阶段样本不足，使用旧历史并叠加 Adaptive Generator 复杂度调整；原始估算依据见 Tooltip。",
    en: "Stage samples are insufficient; legacy history with Adaptive Generator complexity adjustment is used. Original basis is in the Tooltip.",
  },
  "workbench.estimate": { zh: "预计耗时（原估算器）", en: "Estimated duration (original estimator)" },
  "workbench.estimateHint": {
    zh: "使用原 app.py 的耗时估算函数与本地 Timing History；实际耗时随模型与需求复杂度变化。",
    en: "Uses the original app.py estimator and local timing history; actual time varies.",
  },
  "workbench.estimateRange": { zh: "预计耗时范围", en: "Estimated duration range" },
  "workbench.estimateDetails": { zh: "估算详情", en: "Estimate details" },
  "workbench.estimateUnavailable": { zh: "暂无估算", en: "No estimate available" },
  "workbench.estimateBasis": { zh: "估算依据", en: "Estimate basis" },
  "workbench.estimateReliability": {
    zh: "可靠性取决于历史样本与当前需求复杂度；并非承诺或精确预测。",
    en: "Reliability depends on historical samples and current complexity; this is not a promise or exact prediction.",
  },
  "workbench.requirementCount": { zh: "预计 Requirement 数量", en: "Expected requirement count" },
  "history.rename": { zh: "修改显示名称", en: "Edit display name" },
  "history.renameTitle": { zh: "修改历史任务显示名称", en: "Edit Run display name" },
  "history.renameHint": {
    zh: "只修改网页显示名称；原始 Run ID、物理文件夹、Manifest、案例、聊天、日志与评分目标均不变。",
    en: "Changes the UI label only. The original Run ID, physical folder, manifest, cases, chat, logs and scoring target stay unchanged.",
  },
  "history.displayName": { zh: "显示名称", en: "Display name" },
  "history.originalRunId": { zh: "原始 Run ID", en: "Original Run ID" },
  "history.back": { zh: "返回上一 Run", en: "Back to previous Run" },
  "history.demoCreate": { zh: "创建 Demo Run", en: "Create Demo Run" },
  "history.demoHint": {
    zh: "Demo Run 使用原演示数据，明确标记 demo_mode；不调用任何模型，也不代表真实 UAT 结果。",
    en: "Demo Runs use the original synthetic fixture, are marked demo_mode and call no model.",
  },
  "history.liveSummary": { zh: "由原 Summary 逻辑按日志实时生成（只读）", en: "Built live from logs by the original summary logic (read-only)" },
  "history.summarySource": { zh: "摘要来源", en: "Summary source" },
  "quality.humanCandidates": { zh: "人工 AC 审核", en: "Human AC review" },
  "quality.confirmAc": { zh: "确认", en: "Confirm" },
  "quality.rejectAc": { zh: "否决", en: "Reject" },
  "quality.deferAc": { zh: "暂不判断", en: "Defer" },
  "quality.humanNote": { zh: "备注", en: "Note" },
  "quality.acAttribution": { zh: "AC 归属人工复核", en: "AC attribution review" },
  "quality.agree": { zh: "同意归属", en: "Agree" },
  "quality.disagree": { zh: "否决归属", en: "Disagree" },
  "quality.reviewAnalysis": { zh: "审核后 Coverage / Traceability", en: "Post-review coverage & traceability" },
  "quality.confirmedCoverage": { zh: "已确认覆盖", en: "Confirmed coverage" },
  "quality.traceability": { zh: "Requirement ↔ Case 追溯", en: "Requirement ↔ Case traceability" },
  "quality.scoringUploads": { zh: "上传式双模型对比", en: "Uploaded two-model comparison" },
  "quality.groupA": { zh: "模型 A", en: "Model A" },
  "quality.groupB": { zh: "模型 B", en: "Model B" },
  "quality.groupC": { zh: "模型 C", en: "Model C" },
  "quality.addThirdGroup": { zh: "添加第三组", en: "Add third group" },
  "quality.removeThirdGroup": { zh: "删除第三组", en: "Remove third group" },
  "quality.displayName": { zh: "显示名称", en: "Display name" },
  "quality.evaluationFile": { zh: "evaluation_results.json", en: "evaluation_results.json" },
  "quality.uatFile": { zh: "UAT Final（xlsx/json）", en: "UAT final (xlsx/json)" },
  "quality.optionalFiles": { zh: "可选：usage / timing / generation_plan", en: "Optional: usage / timing / generation_plan" },
  "quality.compareUploads": { zh: "计算 2–3 组评分", en: "Calculate 2–3 group scores" },
  "quality.humanNoCandidates": { zh: "该 Run 没有可审核的候选 AC。", en: "No reviewable AC candidates for this Run." },
  "quality.enterEditHint": { zh: "写入人工审核前，请先在历史记录中进入该 Run 的编辑工作区。", en: "Enter this Run's editing workspace before writing review decisions." },
  "assistant.manifestMissing": {
    zh: "该 Run 缺少 experiment_config.json，AI 修改不可用。",
    en: "This Run has no experiment_config.json; AI edits are unavailable.",
  },
  "assistant.generationInProgress": {
    zh: "该 Run 正在生成，Manifest 尚未写入；完成后再使用 AI Chat。",
    en: "This Run is still generating; its manifest is not written yet. Use AI Chat after it completes.",
  },
  "assistant.lockedRunConfig": {
    zh: "AI Chat 锁定该 Run 实际生成配置（只读）",
    en: "AI Chat is locked to this Run's generation configuration (read-only)",
  },
  "assistant.replyLanguageNote": {
    zh: "自然语言回复跟随你本次输入的语言；业务案例内容始终跟随目标 Run 的 Requirement 语言。",
    en: "Natural-language replies follow this message's language; case content always follows the target Run's requirement language.",
  },
  "quality.originalScope": { zh: "原始生成质量", en: "Original Generation Quality" },
  "quality.originalScopeShort": {
    zh: "基于原始 UAT_Final.xlsx 与原始生成产物，后续编辑不覆盖。",
    en: "Based on the original UAT_Final.xlsx and generation artifacts; later edits never overwrite it.",
  },
  "quality.originalScopeHint": {
    zh: "这一区域永久绑定原始生成版本；人工新增/修改/审核、AI 修改、删除、恢复和撤回均不会改写这里的指标或原始 Final Gate。",
    en: "This area is permanently bound to the original generation version. Human or AI edits, reviews, deletes, restores and rollbacks never rewrite these metrics or the original Final Gate.",
  },
  "quality.workspaceScope": { zh: "当前工作区质量", en: "Current Workspace Quality" },
  "quality.workspaceScopeTag": { zh: "当前有效版本", en: "Current effective version" },
  "quality.workspaceScopeHint": {
    zh: "只统计当前工作区中的有效案例及当前内容版本对应的有效审核记录；不改写原始生成质量。",
    en: "Counts only effective cases in the current workspace and audit records for their current content versions; original generation quality is unchanged.",
  },
  "quality.workspaceCases": { zh: "当前案例数", en: "Current cases" },
  "quality.workspaceCasesHint": {
    zh: "当前工作区中实际存在的案例数量；不包含已删除或未保存的 Draft。",
    en: "Cases currently present in the workspace; deleted cases and unsaved drafts are excluded.",
  },
  "quality.validSamples": { zh: "有效审核样本", en: "Valid audit samples" },
  "quality.validSamplesHint": {
    zh: "当前内容具有真实、匹配且未失效的 AI 审核记录的案例数；不含未审核和未重新审核案例。",
    en: "Cases whose current content has a real, matching and still-valid AI audit record; unreviewed and not-re-reviewed cases are excluded.",
  },
  "quality.validPassRate": { zh: "有效样本通过率", en: "Valid-sample pass rate" },
  "quality.validPassRateHint": {
    zh: "真实 PASS 的有效审核样本 ÷ 当前有效审核样本；没有有效样本时显示 N/A，不伪造 100%。",
    en: "Real PASS samples divided by current valid audit samples; N/A when no valid sample exists, never a fabricated 100%.",
  },
  "quality.reviewCoverage": { zh: "内容审核覆盖率", en: "Content audit coverage" },
  "quality.reviewCoverageHint": {
    zh: "具有有效 AI 审核记录的当前案例数 ÷ 当前有效案例总数。低覆盖率下即使通过率 100%，也不代表整个工作区已审核通过。",
    en: "Current cases with a valid AI audit record divided by all current effective cases. A 100% pass rate with low coverage does not mean the whole workspace passed.",
  },
  "quality.unreviewed": { zh: "未审核", en: "Unreviewed" },
  "quality.unreviewedHint": {
    zh: "当前案例尚未经过对应 AI 业务审核，例如人工新增案例；不进入 AI 通过率分子或分母。",
    en: "The current case has no applicable AI business audit, e.g. Human Added; it is not included in the AI pass numerator or denominator.",
  },
  "quality.notRereviewed": { zh: "未重新审核", en: "Not Re-reviewed" },
  "quality.notRereviewedHint": {
    zh: "曾经有 AI 审核，但之后内容被人工修改，当前内容没有对应的新审核记录；旧记录仅保留为历史。",
    en: "The case was audited before, but human content changes mean the current content has no matching new audit; the old record remains historical only.",
  },
  "quality.humanConfirmed": { zh: "人工确认", en: "Human confirmed" },
  "quality.humanConfirmedHint": {
    zh: "独立人工确认数量；不等于 AI PASS，也不增加 AI 已验证 Coverage。",
    en: "Independent human confirmations; not an AI PASS and does not increase verified AI coverage.",
  },
  "quality.humanRejected": { zh: "人工否决", en: "Human rejected" },
  "quality.humanRejectedHint": {
    zh: "独立人工否决数量；不修改 AI FAIL 数量或 AI 通过率。",
    en: "Independent human rejections; the AI FAIL count and AI pass rate are unchanged.",
  },
  "quality.humanPending": { zh: "待人工审核", en: "Pending human review" },
  "quality.acReference": { zh: "实际 AC 引用", en: "Actual AC references" },
  "quality.acReferenceHint": {
    zh: "当前案例实际填写并可解析的 AC 引用去重数量；不代表已经通过 AI 语义审核。",
    en: "Distinct AC references actually present and parseable in current cases; not proof of AI semantic verification.",
  },
  "quality.acVerified": { zh: "AI 已验证 AC", en: "Verified AC" },
  "quality.acVerifiedHint": {
    zh: "仅由当前有效 AI 审核支持的实际 AC 引用去重数量；分母仍为原始 Formal AC 总数，人工确认不增加此数。",
    en: "Distinct actual AC references supported by valid current AI audits; the denominator remains the original formal AC count, and human confirmation does not add to it.",
  },
  "quality.finalGateScope": { zh: "Final Gate 范围", en: "Final Gate scope" },
  "quality.openIssues": {
    zh: "仍有 {count} 个 OPEN Issue（需保留/人工确认）",
    en: "{count} OPEN issue(s) remain (retained for human review)",
  },
  "quality.evidenceV1Warning": {
    zh: "证据 V1 与语义 V2 结果不一致", en: "Evidence V1 and semantic V2 differ",
  },
  "quality.evidenceV1Detail": {
    zh: "BANK_V1 严格证据 V1：PASS {pass} / FAIL {fail} / NEEDS_EVIDENCE {needs}。该层要求案例自身提供可追溯来源引用；若 Final Gate 仍显示 PASS，可能沿用了 counts_v2/历史契约，不能据此宣称全部正式证据已通过。",
    en: "BANK_V1 strict evidence V1: PASS {pass} / FAIL {fail} / NEEDS_EVIDENCE {needs}. This layer requires case-supplied traceable source quotes. A PASS Final Gate may use counts_v2 or a legacy contract and must not be read as all formal evidence passing.",
  },
  "quality.validatorLayersHint": {
    zh: "Validator V1（严格证据）与 counts_v2（语义/AC 归因层）独立展示，不能互相替代。",
    en: "Validator V1 (strict evidence) and counts_v2 (semantic/AC attribution layer) are independent and must not be substituted for each other.",
  },
  "quality.artifactAvailable": { zh: "可用", en: "available" },
  "quality.artifactMissing": { zh: "缺失", en: "missing" },
  "quality.workspaceNote": { zh: "统计范围说明", en: "Scope note" },
  "quality.workspaceNoteText": {
    zh: "只统计当前工作区案例及当前内容版本的有效审核记录；原始生成质量、原始 UAT_Final.xlsx 和原始 Final Gate 不被改写。",
    en: "Counts only current workspace cases and audit records for their current content versions. Original generation quality, the original UAT_Final.xlsx and the original Final Gate are not rewritten.",
  },
  "quality.originalOnly": { zh: "仅原始生成版本", en: "Original generation only" },
  "quality.humanReviewRecord": {
    zh: "人工审核记录（原始文件）",
    en: "Human review record (raw file)",
  },
  "quality.humanStats": {
    zh: "人工 AC：确认 {confirmed} / 否决 {rejected} / 待定 {pending}",
    en: "Human AC: confirmed {confirmed} / rejected {rejected} / pending {pending}",
  },
  "nav.groupComparison": { zh: "评分与对比", en: "COMPARISON" },
  "nav.caseScoring": { zh: "测试案例评分", en: "Case Scoring" },
  "nav.modelComparison": { zh: "模型结果对比", en: "Model Comparison" },
  "status.pending": { zh: "待审核", en: "Pending review" },
  "status.confirmed": { zh: "已确认", en: "Confirmed" },
  "status.needsFix": { zh: "需修改", en: "Needs changes" },

  "workbench.title": { zh: "工作台 · 需求上传与生成", en: "Workbench · Upload & Generate" },
  "workbench.desc": {
    zh: "上传业务需求，完成 Preflight 与人工澄清后启动原生产 Pipeline。生成在后台运行，切换页面不会中断。",
    en: "Upload requirements, complete preflight and clarification, then start the production pipeline. Generation runs in the background and survives page switches.",
  },
  "workbench.uploadTitle": { zh: "01 · 业务需求文件", en: "01 · Requirement document" },
  "workbench.uploadHint": { zh: "支持 DOCX / PDF / MD，单文件不超过 {size}MB。", en: "DOCX / PDF / MD up to {size}MB." },
  "workbench.uploadDone": { zh: "已上传：{name}", en: "Uploaded: {name}" },
  "workbench.replace": { zh: "重新上传", en: "Replace" },
  "workbench.uploadRequired": { zh: "请先上传业务需求文件。", en: "Upload a requirement document first." },
  "workbench.configTitle": { zh: "02 · 模型与实验配置", en: "02 · Model & experiment configuration" },
  "workbench.backend": { zh: "执行通道", en: "Execution channel" },
  "workbench.model": { zh: "模型", en: "Model" },
  "workbench.prompt": { zh: "Generator Prompt", en: "Generator Prompt" },
  "workbench.bankV1": { zh: "BANK_V1 银行增强（虚构知识库，Requirement 优先）", en: "BANK_V1 banking enhancement (synthetic; requirements win)" },
  "workbench.react": { zh: "BANK_V1 有界 ReAct", en: "BANK_V1 bounded ReAct" },
  "workbench.issueAgent": { zh: "Global Issue Controller（Issue Agent）", en: "Global Issue Controller (Issue Agent)" },
  "workbench.directApiOnly": { zh: "仅 Direct API 支持 BANK_V1 / ReAct。", en: "BANK_V1 / ReAct require Direct API." },
  "workbench.codebuddyNoBank": { zh: "CodeBuddy 执行原有银行能力，不使用 BANK_V1。", en: "CodeBuddy keeps its original capabilities; BANK_V1 is not used." },
  "workbench.experimentTitle": { zh: "实验说明", en: "Experiment notes" },
  "workbench.experimentBody": {
    zh: "当前链路：文档解析 → Python 需求提取 → Preflight 与批准澄清 → AI Enhancement 与完整性检验 → Formal AC 与 BANK 证据治理（BANK 模式）→ Generator → Python Quality / AI Reviewer / BANK Evidence → 三轮 Governed Repair Agent（按需）→ 最终独立复核与 Final Gate → Coverage / Traceability / Excel。实际节点以生产 Graph 为准。",
    en: "Current chain: document parsing → Python requirement extraction → preflight and approved clarifications → AI enhancement and integrity checks → Formal AC and BANK evidence governance (BANK mode) → Generator → Python Quality / AI Reviewer / BANK Evidence → three-round Governed Repair Agent when needed → final independent review and Final Gate → coverage / traceability / Excel. Actual nodes follow the production graph.",
  },
  "workbench.realMode": { zh: "真实模式", en: "Real" },
  "workbench.demoMode": { zh: "演示模式", en: "Demo" },
  "workbench.demoRunCreated": {
    zh: "已创建演示 Run；演示数据不调用模型，也不代表真实实验结果。",
    en: "Demo Run created; it calls no model and is not a real experimental result.",
  },
  "workbench.aiEnhanceTitle": { zh: "AI Enhancement 提示", en: "AI enhancement" },
  "workbench.aiEnhanceBody": {
    zh: "生成前会自动执行 AI Requirement Enhancement，无需上传 Enhanced 文件；Requirement 原文始终是权威证据。",
    en: "AI requirement enhancement runs automatically; no enhanced file is needed. The source requirement remains authoritative.",
  },
  "workbench.preflightTitle": { zh: "03 · Preflight 需求检测", en: "03 · Requirement preflight" },
  "workbench.preflightDesc": {
    zh: "先检测需求缺口，再决定是否带澄清进入生成。Preflight 在独立子进程运行，可随时停止。",
    en: "Detect requirement gaps before generation. Preflight runs in a separate child process and can be stopped.",
  },
  "workbench.startPreflight": { zh: "开始 Preflight", en: "Start preflight" },
  "workbench.stopPreflight": { zh: "停止 Preflight", en: "Stop preflight" },
  "workbench.preflightRunning": { zh: "需求检测中：{stage}", en: "Preflight running: {stage}" },
  "workbench.preflightSubmitting": {
    zh: "正在提交需求检测任务…",
    en: "Submitting the preflight job…",
  },
  "workbench.preflightValidating": {
    zh: "正在校验澄清回答；请稍候，输入框会保留。",
    en: "Validating clarification answers; your input stays in place.",
  },
  "workbench.preflightStage": { zh: "检测阶段", en: "Stage" },
  "workbench.preflightStages.read": {
    zh: "读取文档并解析需求",
    en: "Reading and parsing requirements",
  },
  "workbench.preflightStages.localRules": {
    zh: "本地规则：检查每条需求能否写出确定的预期结果",
    en: "Local rules: checking whether each requirement has a deterministic expected result",
  },
  "workbench.preflightStages.modelReview": {
    zh: "模型语义复核：判断还有哪些隐性缺口（只提问）",
    en: "Model semantic review: identifying remaining implicit gaps (questions only)",
  },
  "workbench.preflightStages.merge": {
    zh: "合并两层结果并整理澄清问题",
    en: "Merging both layers and preparing clarification questions",
  },
  "workbench.preflightStages.prepare": {
    zh: "准备检查需求…",
    en: "Preparing requirement checks…",
  },
  "workbench.preflightStages.done": { zh: "完成", en: "Complete" },
  "workbench.preflightStages.failed": { zh: "失败", en: "Failed" },
  "workbench.preflightGaps.NOTIFICATION_CHANNEL_UNDEFINED": {
    zh: "原始需求要求发送交易通知，但没有规定通知渠道（短信/邮件/推送等）。该缺失不影响已有通知 AC 的用例生成，但会影响实际执行与观察方式。",
    en: "The source requirement requires transaction notifications but does not define the channel (SMS, email, push, etc.). This does not block existing notification-AC case generation, but it affects execution and observation.",
  },
  "workbench.preflightGaps.NOTIFICATION_TIMING_UNDEFINED": {
    zh: "原始需求要求发送交易通知，但没有规定发送或到达时限。该缺失不应被 AI 自行补造为具体秒数/分钟数，需由业务补充或作为执行准备事项。",
    en: "The source requirement requires transaction notifications but does not define the sending or delivery deadline. AI must not invent seconds/minutes; business input or an execution-readiness note is required.",
  },
  "workbench.preflightGaps.NOTIFICATION_CONTENT_UNDEFINED": {
    zh: "原始需求要求发送交易通知，但没有规定通知内容或格式。该缺失不应由 AI 自行编造，需记录为 Requirement Gap。",
    en: "The source requirement requires transaction notifications but does not define the content or format. AI must not invent it; it is recorded as a Requirement Gap.",
  },
  "workbench.questions": { zh: "待澄清问题", en: "Clarification questions" },
  "workbench.mandatory": { zh: "必填", en: "Mandatory" },
  "workbench.optional": { zh: "可选", en: "Optional" },
  "workbench.noQuestions": { zh: "没有需求缺口，可直接生成。", en: "No requirement gaps; generation can start." },
  "workbench.answerPlaceholder": { zh: "请填写业务事实或确认口径…", en: "Enter the business fact or agreed definition…" },
  "workbench.submitAnswers": { zh: "提交澄清并校验", en: "Submit answers for validation" },
  "workbench.skipClarification": { zh: "暂不补充，按原文生成", en: "Skip and generate from source" },
  "workbench.requiredClarificationShort": {
    zh: "仍有必须补充的澄清未填写，不能开始生成。",
    en: "Required clarification is still missing; generation cannot start.",
  },
  "workbench.answersApplied": { zh: "澄清已通过校验并记录到本 Run。", en: "Clarifications validated and recorded for this Run." },
  "workbench.clarificationBlocking": {
    zh: "仍有必填澄清未填写，不能开始正式生成。",
    en: "Required clarification is missing; complete it before generation.",
  },
  "workbench.clarificationValidationFailed": {
    zh: "回答暂不能应用：业务相关性校验未完成。",
    en: "Answers cannot be applied yet: business relevance validation did not complete.",
  },
  "workbench.clarificationMandatoryRejected": {
    zh: "部分必填回答未通过校验，不会进入正式需求；请修改后重试或选择先按原文生成。",
    en: "Some required answers were rejected and will not enter the formal requirement. Fix them or skip clarification.",
  },
  "workbench.clarificationSkipped": {
    zh: "未填写任何回答，已按原始需求继续。",
    en: "No answer was entered; generation continues from the source document.",
  },
  "workbench.clarificationOptionalUnvalidated": {
    zh: "仅提交了可选补充且校验未完成，已按原需求继续。",
    en: "Only optional clarifications were submitted and could not be validated; generation continues from the source document.",
  },
  "workbench.answerRejectedSummary": {
    zh: "回答未通过业务相关性校验。",
    en: "The answer did not pass business-relevance validation.",
  },
  "workbench.optionalRejected": {
    zh: "部分选填补充未通过校验，已忽略并允许继续生成；可修改后重新提交。",
    en: "Some optional clarifications were rejected and ignored; you may edit and resubmit.",
  },
  "workbench.answersRejected": { zh: "部分回答未通过校验：{message}", en: "Some answers were rejected: {message}" },
  "workbench.generationTitle": { zh: "04 · 启动生成", en: "04 · Start generation" },
  "workbench.startGeneration": { zh: "启动生成（后台运行）", en: "Start generation (background)" },
  "workbench.generationRunning": { zh: "生成任务已启动，请前往任务中心查看实时进度。", en: "Generation started. Open the Task Centre for live progress." },
  "workbench.taskOverview": { zh: "当前任务概览", en: "Current task overview" },
  "workbench.currentStage": { zh: "当前阶段", en: "Current stage" },
  "workbench.progress": { zh: "进度", en: "Progress" },
  "workbench.openTaskCenter": { zh: "打开任务中心", en: "Open Task Centre" },
  "workbench.demoTitle": { zh: "Demo 模式", en: "Demo mode" },
  "workbench.demoBody": {
    zh: "Demo 仅使用模拟数据验证界面，不调用模型；真实业务请使用 Direct API / CodeBuddy 生产 Run。",
    en: "Demo uses simulated data only and calls no model; use Direct API / CodeBuddy for real work.",
  },
  "workbench.pendingConfirmation": { zh: "还有 {count} 个必填问题待确认。", en: "{count} mandatory questions are still unanswered." },
  "workbench.preflightDone": { zh: "Preflight 已完成，可启动生成。", en: "Preflight complete; generation can start." },
  "workbench.uploadFailed": { zh: "上传失败。", en: "Upload failed." },

  "tasks.title": { zh: "任务中心", en: "Task Centre" },
  "tasks.desc": {
    zh: "查看后台生成进度、阶段与日志；刷新页面不会重启 Generator，Stop 只终止当前 Run 的进程。",
    en: "Monitor background generation, stages and logs. Refreshing never restarts the generator; Stop only terminates this Run's process.",
  },
  "tasks.allStatus": { zh: "全部状态", en: "All statuses" },
  "tasks.searchPlaceholder": { zh: "Run ID / 文件名 / 模型", en: "Run ID / file / model" },
  "tasks.tableRun": { zh: "Run", en: "Run" },
  "tasks.tableTiming": { zh: "预计/有效耗时", en: "Estimate / Active time" },
  "tasks.activeElapsed": { zh: "已运行时间", en: "Elapsed time" },
  "tasks.estimatedTotal": { zh: "预计总耗时", en: "Estimated total" },
  "tasks.estimatedRemaining": { zh: "预计剩余耗时", en: "Estimated remaining" },
  "tasks.estimatedRange": { zh: "预计耗时范围", en: "Estimated duration range" },
  "tasks.initialEstimate": { zh: "初始估算", en: "Initial estimate" },
  "tasks.tableStage": { zh: "阶段", en: "Stage" },
  "tasks.tableModel": { zh: "模型 / Prompt", en: "Model / Prompt" },
  "tasks.tableUpdated": { zh: "更新时间", en: "Updated" },
  "tasks.empty": { zh: "暂无任务。", en: "No tasks yet." },
  "tasks.view": { zh: "查看", en: "View" },
  "tasks.stop": { zh: "停止", en: "Stop" },
  "tasks.stopping": { zh: "正在停止…", en: "Stopping…" },
  "tasks.stopped": { zh: "已停止", en: "Stopped" },
  "tasks.stopFailed": { zh: "停止请求失败，请重试。", en: "Stop request failed. Please retry." },
  "tasks.resume": { zh: "Resume", en: "Resume" },
  "tasks.start": { zh: "启动", en: "Start" },
  "tasks.logs": { zh: "运行日志", en: "Run logs" },
  "tasks.failure": { zh: "失败原因", en: "Failure reason" },
  "tasks.noFailure": { zh: "无失败记录。", en: "No failure recorded." },
  "tasks.stopConfirm": { zh: "确认停止该 Run 的后台生成进程？该操作只影响本任务。", en: "Stop this Run's background process? Only this task is affected." },
  "tasks.resumeConfirm": { zh: "确认通过原生产入口 Resume 并继承原配置？", en: "Resume through the production entry with the original configuration?" },
  "tasks.liveLog": { zh: "实时日志", en: "Live log" },
  "tasks.autoRefresh": { zh: "任务运行时自动刷新；空闲时停止轮询。", en: "Auto-refreshes while running; polling stops when idle." },
  "tasks.clarificationPending": { zh: "等待人工澄清确认", en: "Waiting for clarification" },
  "tasks.noLogs": { zh: "暂无日志。", en: "No log lines yet." },
  "tasks.restored": { zh: "已恢复上次任务视图。", en: "Restored the previous task view." },
  "tasks.detailTitle": { zh: "任务详情", en: "Task detail" },
  "tasks.percent": { zh: "展示进度", en: "Display progress" },
  "tasks.percentHint": { zh: "阶段里程碑仅用于展示，不代表模型完成度。", en: "Stage milestones are display-only, not model completion." },
  "tasks.result": { zh: "生成结果", en: "Result" },
  "tasks.openCases": { zh: "打开案例工作台", en: "Open case workbench" },
  "tasks.openHistory": { zh: "查看历史详情", en: "Open history detail" },

  "history.title": { zh: "历史记录", en: "History" },
  "history.desc": {
    zh: "列表按需加载轻量元数据；点击某条 Run 才读取案例、日志、聊天与评分。预览不会改变 AI Chat 的操作目标。",
    en: "The list loads lightweight metadata only; case, log, chat and quality data are read after selecting a Run. Previewing never changes the AI Chat target.",
  },
  "history.searchPlaceholder": { zh: "显示名称 / 原始 Run ID / 文件夹 / 输入文件 / 模型", en: "Display name / original Run ID / folder / input file / model" },
  "history.tableRun": { zh: "Run", en: "Run" },
  "history.tableInput": { zh: "需求文件", en: "Input document" },
  "history.tableModel": { zh: "模型 / Prompt", en: "Model / Prompt" },
  "history.tableStatus": { zh: "状态", en: "Status" },
  "history.tableDate": { zh: "时间", en: "Date" },
  "history.tableCases": { zh: "Final", en: "Final" },
  "history.preview": { zh: "预览详情", en: "Preview" },
  "history.editWorkspace": { zh: "进入编辑工作区", en: "Enter editing workspace" },
  "history.previewNotice": { zh: "当前为只读预览，未改变 AI Chat / 编辑目标。", en: "Read-only preview; the AI Chat / edit target is unchanged." },
  "history.summary": { zh: "生成摘要", en: "Generation summary" },
  "history.requirements": { zh: "需求与 AC", en: "Requirements & AC" },
  "history.files": { zh: "Run 文件", en: "Run files" },
  "history.reviewVersions": { zh: "人工修订版本", en: "Manual review versions" },
  "history.originalCases": { zh: "原始案例", en: "Original cases" },
  "history.chat": { zh: "聊天记录", en: "Chat history" },
  "history.quality": { zh: "质量评估", en: "Quality" },
  "history.export": { zh: "导出 Excel", en: "Export Excel" },
  "history.delete": { zh: "删除历史 Run", en: "Delete Run" },
  "history.deleteTitle": { zh: "删除历史 Run（可恢复）", en: "Delete Run (recoverable)" },
  "history.deleteWarning": {
    zh: "该操作会把 Run 目录移动到 data/output/_deleted_runs 隔离目录，不会立即物理删除；运行中的任务禁止删除。请输入 Run ID 确认。",
    en: "The Run folder is moved to data/output/_deleted_runs for recovery, not permanently deleted. Running tasks cannot be deleted. Type the Run ID to confirm.",
  },
  "history.deleteConfirmLabel": { zh: "请输入 Run ID 确认", en: "Type the Run ID to confirm" },
  "history.deleted": { zh: "已移动到隔离目录：{path}", en: "Moved to quarantine: {path}" },
  "history.resume": { zh: "恢复未完成任务", en: "Resume unfinished task" },
  "history.noSummary": { zh: "该 Run 没有可用的摘要快照；以下内容直接来自 Run 目录产物。", en: "No summary snapshot; data below comes directly from Run artifacts." },
  "history.failureReason": { zh: "失败/阻塞原因", en: "Failure / blocking reasons" },
  "history.resumable": { zh: "可 Resume", en: "Resumable" },
  "history.demoTag": { zh: "Demo", en: "Demo" },
  "history.detailTitle": { zh: "历史 Run 详情", en: "History Run detail" },
  "history.enterEditHint": { zh: "只有进入编辑工作区后，案例管理与 AI Chat 才作用于该 Run。", en: "Only after entering the editing workspace do Case Management and AI Chat operate on this Run." },
  "history.loadChat": { zh: "读取聊天记录", en: "Load chat history" },

  "cases.title": { zh: "案例管理", en: "Case Management" },
  "cases.desc": {
    zh: "表格分页读取；手工编辑先写入 Run 工作区，确认保存后生成独立审核版本，绝不覆盖 UAT_Final.xlsx。",
    en: "Paged table. Manual edits go to the Run workspace; confirming save writes an independent review version and never overwrites UAT_Final.xlsx.",
  },
  "cases.selectRun": { zh: "选择要编辑的 Run", en: "Select a Run to edit" },
  "cases.enterEdit": { zh: "进入编辑工作区", en: "Enter editing workspace" },
  "cases.currentRun": { zh: "当前编辑 Run", en: "Editing Run" },
  "cases.requirementFilter": { zh: "Requirement", en: "Requirement" },
  "cases.statusFilter": { zh: "审核状态", en: "Review status" },
  "cases.addCase": { zh: "新增案例", en: "Add case" },
  "cases.saveVersion": { zh: "确认保存版本", en: "Confirm save version" },
  "cases.export": { zh: "导出 Excel", en: "Export Excel" },
  "cases.versions": { zh: "审核版本", en: "Review versions" },
  "cases.tableCase": { zh: "Case ID", en: "Case ID" },
  "cases.tableRequirement": { zh: "Requirement", en: "Requirement" },
  "cases.tableScenario": { zh: "场景", en: "Scenario" },
  "cases.tableExpected": { zh: "预期结果", en: "Expected result" },
  "cases.tableType": { zh: "类型", en: "Type" },
  "cases.tablePriority": { zh: "优先级", en: "Priority" },
  "cases.tableStatus": { zh: "审核状态", en: "Review status" },
  "cases.aiEdit": { zh: "AI 修改", en: "AI edit" },
  "cases.aiRegenerate": { zh: "AI 重新生成", en: "AI regenerate" },
  "cases.deleteCase": { zh: "删除", en: "Delete" },
  "cases.editCase": { zh: "编辑", en: "Edit" },
  "cases.editTitle": { zh: "编辑案例 {caseId}", en: "Edit case {caseId}" },
  "cases.addTitle": { zh: "新增人工案例", en: "Add manual case" },
  "cases.scenario": { zh: "测试场景", en: "Scenario" },
  "cases.preconditions": { zh: "前置条件（每行一条）", en: "Preconditions (one per line)" },
  "cases.testData": { zh: "测试数据", en: "Test data" },
  "cases.steps": { zh: "操作步骤（每行一步）", en: "Test steps (one per line)" },
  "cases.expected": { zh: "预期结果", en: "Expected result" },
  "cases.testType": { zh: "案例类型", en: "Test type" },
  "cases.priority": { zh: "优先级", en: "Priority" },
  "cases.review_status": { zh: "审核状态", en: "Review status" },
  "cases.requirement": { zh: "关联 Requirement", en: "Requirement" },
  "cases.requirementLocked": { zh: "Requirement ID 与 Case ID 保持不变，保护可追溯性。", en: "Requirement ID and Case ID stay immutable to preserve traceability." },
  "cases.saveCase": { zh: "保存到工作区", en: "Save to workspace" },
  "cases.caseSaved": { zh: "案例已写入工作区；请“确认保存版本”后形成审核文件。", en: "Saved to the workspace; confirm save version to create a review file." },
  "cases.caseDeleted": { zh: "案例已从工作区移除。", en: "Case removed from the workspace." },
  "cases.confirmDelete": { zh: "确认删除案例 {caseId}？删除只作用于工作区，可重新进入编辑前从 Final 恢复。", en: "Delete case {caseId}? This affects the workspace only." },
  "cases.draftReview": { zh: "Local Reviewer 结果", en: "Local Reviewer" },
  "cases.localReview": { zh: "Local Reviewer（确定性检查）", en: "Local Reviewer (deterministic)" },
  "cases.confirmSaveDraft": { zh: "确认保存草稿", en: "Confirm save draft" },
  "cases.discardDraft": { zh: "放弃草稿", en: "Discard draft" },
  "cases.undoDraft": { zh: "撤回保存", en: "Undo saved" },
  "cases.aiDraftTitle": { zh: "AI 修改草稿（待人工确认）", en: "AI draft (human confirmation required)" },
  "cases.instruction": { zh: "修改要求 / 重新生成说明", en: "Instruction" },
  "cases.instructionPlaceholder": { zh: "例如：补充边界值测试数据，保持判定不变。", en: "e.g. add boundary test data without changing the expected result." },
  "cases.runRegenerate": { zh: "生成草稿", en: "Generate draft" },
  "cases.runAiEdit": { zh: "提交 AI 修改", en: "Submit AI edit" },
  "cases.reviewDecision": { zh: "决策", en: "Decision" },
  "cases.deletedCases": { zh: "已删除案例", en: "Deleted cases" },
  "cases.restoreCase": { zh: "恢复原 Case ID", en: "Restore original Case ID" },
  "cases.restoreDone": { zh: "案例已恢复，Case ID 不变", en: "Case restored with the same Case ID" },
  "cases.versionHistory": { zh: "案例版本历史", en: "Case version history" },
  "cases.rollback": { zh: "撤回此版本", en: "Roll back" },
  "cases.rollbackConfirm": {
    zh: "将该案例撤回到此版本？Case ID 不变，历史记录保留，不调用模型。",
    en: "Roll this case back to this version? The Case ID stays the same, history is retained and no model is called.",
  },
  "cases.rollbackDone": { zh: "已撤回案例版本", en: "Case version rolled back" },
  "cases.sourceAndAudit": { zh: "来源 / 审核", en: "Source / audit" },
  "cases.originalOrigin": { zh: "原始来源", en: "Original origin" },
  "cases.originalOriginHint": {
    zh: "原始来源不可变；后续 AI 或人工修改只累积到来源历史，不覆盖原始来源。",
    en: "Original origin is immutable; later AI or human edits accumulate in provenance history.",
  },
  "cases.aiStatusHint": {
    zh: "AI 审核状态：Verified 表示当前内容有可信审核记录，不等于 PASS；人工修改后为 Not Re-reviewed。",
    en: "AI audit status: Verified means a trusted record exists for this content, not necessarily PASS; after human content edits it becomes Not Re-reviewed.",
  },
  "cases.humanStatusHint": {
    zh: "人工审核状态独立于 AI 审核；确认/否决/备注不会产生 Human Modified，也不代表 AI PASS。",
    en: "Human audit is independent of AI review; confirming/rejecting/notes do not create Human Modified or AI PASS.",
  },
  "cases.human": { zh: "人工", en: "Human" },
  "cases.humanAddedAiBlocked": {
    zh: "人工新增案例禁止 AI 修改或重新生成；可人工编辑、审核、删除和恢复。",
    en: "Human Added cases cannot be AI-edited or regenerated; manual edit/review/delete/restore remain available.",
  },
  "cases.draftPreview": { zh: "草稿预览", en: "Draft preview" },
  "cases.saveVersionTitle": { zh: "确认保存审核版本", en: "Confirm review version" },
  "cases.versionSaved": { zh: "已保存审核版本 {file}。", en: "Saved review version {file}." },
  "cases.noWorkspace": { zh: "尚未进入编辑工作区。", en: "No editing workspace yet." },
  "cases.readOnlyRun": { zh: "该 Run 为只读（缺少可验证记录）。", en: "This Run is read-only (no verifiable record)." },
  "cases.workspaceSource": { zh: "数据来源：工作区草稿", en: "Source: workspace draft" },
  "cases.finalSource": { zh: "数据来源：UAT_Final.xlsx", en: "Source: UAT_Final.xlsx" },
  "cases.aiPanel": { zh: "AI Chat 面板", en: "AI Chat panel" },
  "cases.collapse": { zh: "收起", en: "Collapse" },
  "cases.changedCases": { zh: "变更案例", en: "Changed cases" },
  "cases.changeTypes": { zh: "变更类型", en: "Change types" },

  "assistant.title": { zh: "AI 助手", en: "AI Assistant" },
  "assistant.desc": {
    zh: "AI Chat 使用当前 Run 的原始模型与 Prompt，新增 / 修改 / 重新生成都会先生成草稿并通过 Local Reviewer，确认后才写入工作区。",
    en: "AI Chat uses the Run's original model and prompt. Add / edit / regenerate creates a draft, runs the Local Reviewer, and writes only after confirmation.",
  },
  "assistant.targetRun": { zh: "操作目标 Run", en: "Target Run" },
  "assistant.targetCase": { zh: "当前选中案例", en: "Selected case" },
  "assistant.selectRun": { zh: "选择 Run", en: "Select a Run" },
  "assistant.readonly": { zh: "只读：进入编辑工作区后才能对话修改。", en: "Read-only: enter the editing workspace to chat." },
  "assistant.messages": { zh: "历史聊天", en: "Chat history" },
  "assistant.inputPlaceholder": { zh: "描述要新增、修改或重新生成哪个案例…", en: "Describe which case to add, edit or regenerate…" },
  "assistant.send": { zh: "发送", en: "Send" },
  "assistant.empty": { zh: "暂无聊天记录。", en: "No chat history yet." },
  "assistant.confirmIntent": { zh: "确认目标并生成草稿", en: "Confirm targets and generate" },
  "assistant.cancelIntent": { zh: "取消，重新输入", en: "Cancel and re-enter" },
  "assistant.pendingIntent": { zh: "以下目标需要确认", en: "Targets that need confirmation" },
  "assistant.proposals": { zh: "待确认草稿与历史版本", en: "Drafts & versions" },
  "assistant.save": { zh: "保存", en: "Save" },
  "assistant.discard": { zh: "放弃", en: "Discard" },
  "assistant.undo": { zh: "撤回", en: "Undo" },
  "assistant.repairAttempts": { zh: "Repair {count} 次", en: "Repair attempts: {count}" },
  "assistant.saveBlockedReason": {
    zh: "当前内容没有可信的 PASS 审核记录，不能普通保存；请继续修复或重新审核。",
    en: "This content has no trusted PASS audit and cannot be saved; continue repair or re-review.",
  },
  "assistant.pendingHumanReview": { zh: "待人工审核", en: "Pending Human Review" },
  "assistant.changedFields": { zh: "实际修改字段", en: "Changed fields" },
  "assistant.originalVersion": { zh: "原始版本", en: "Original version" },
  "assistant.saveWithHumanReview": {
    zh: "保存并保留待人工审核", en: "Save with human review required",
  },
  "assistant.needHumanRiskWarning": {
    zh: "该候选尚未完全通过 AI 业务审核，存在需要人工确认的证据/业务问题。保存不会将其标记为 AI PASS，也不会自动完成人工审核；是否采用由你确认。",
    en: "This candidate has not fully passed AI business review and has evidence/business questions requiring human confirmation. Saving does not make it AI PASS and does not complete human review; you are choosing to accept the risk.",
  },
  "assistant.restore": { zh: "恢复原草稿", en: "Restore draft" },
  "assistant.restoreHint": {
    zh: "恢复原 Draft ID 与可信审核记录；不调用模型，不生成新副本。",
    en: "Restores the same Draft ID and audit binding; no model call, no duplicate copy.",
  },
  "assistant.reuse": { zh: "作为新草稿", en: "Reuse as draft" },
  "assistant.noProposals": { zh: "暂无草稿。", en: "No drafts." },
  "assistant.scope": { zh: "Run 锁定配置", en: "Locked Run configuration" },
  "assistant.demoMode": { zh: "Demo 模式：只使用本地模拟回复。", en: "Demo mode: local simulated replies only." },
  "assistant.events": { zh: "操作记录", en: "Operation log" },
  "assistant.historyExport": { zh: "导出聊天与操作记录", en: "Export chat & operations" },
  "assistant.noChat": { zh: "该 Run 没有聊天记录。", en: "This Run has no chat history." },
  "assistant.enterEditToChat": { zh: "进入编辑工作区后才能发送消息。", en: "Enter the editing workspace to send messages." },
  "assistant.selectedCaseHint": { zh: "在案例管理中选择一行后，AI 助手会显示该案例目标。", en: "Select a row in Case Management to show its chat target." },
  "assistant.selectCase": { zh: "选择目标 Case", en: "Select target Case" },
  "assistant.allCases": { zh: "全部 Case（整个 Run）", en: "All Cases (whole Run)" },
  "assistant.caseDetails": { zh: "Case 完整详情", en: "Full Case details" },
  "assistant.caseId": { zh: "Case ID", en: "Case ID" },
  "assistant.requirementId": { zh: "Requirement ID", en: "Requirement ID" },
  "assistant.formalAc": { zh: "Formal AC", en: "Formal AC" },
  "assistant.scenario": { zh: "测试场景", en: "Scenario" },
  "assistant.preconditions": { zh: "前置条件", en: "Preconditions" },
  "assistant.testData": { zh: "测试数据", en: "Test Data" },
  "assistant.testSteps": { zh: "测试步骤", en: "Test Steps" },
  "assistant.expectedResult": { zh: "预期结果", en: "Expected Result" },
  "assistant.testType": { zh: "案例类型", en: "Type" },
  "assistant.priority": { zh: "优先级", en: "Priority" },
  "assistant.reviewStatus": { zh: "审核状态", en: "Review Status" },
  "assistant.version": { zh: "版本", en: "Version" },
  "assistant.sourceStatus": { zh: "来源状态", en: "Source status" },
  "assistant.addSupplement": { zh: "补充业务事实", en: "Add business fact" },
  "assistant.supplementSaved": { zh: "补充业务事实已保存到当前 Run。", en: "Business fact saved for this Run." },
  "assistant.supplementHint": {
    zh: "仅当该事实与当前 Requirement/Case 直接相关且已由你确认时保存；不会改写原始 Requirement 或 Excel。",
    en: "Saved only when the fact is relevant to the current Requirement/Case and you confirm it; original Requirements and Excel are unchanged.",
  },
  "assistant.supplementPlaceholder": {
    zh: "例如：The maximum transfer amount is HKD 50,000.",
    en: "e.g. The maximum transfer amount is HKD 50,000.",
  },
  "assistant.operationLog": { zh: "操作审计日志", en: "Operation log" },
  "assistant.operationFilter": { zh: "按 Case 筛选（默认整个 Run）", en: "Filter by Case (default: whole Run)" },
  "assistant.operationUndone": { zh: "已撤销该操作", en: "Operation undone" },
  "assistant.undoOperation": { zh: "撤销该操作", en: "Undo this operation" },
  "assistant.undoConfirm": { zh: "只撤销这一次操作；后续其他字段修改会保留。继续？", en: "Undo only this operation; later changes to other fields are kept. Continue?" },
  "assistant.undoneTag": { zh: "已撤销", en: "Undone" },
  "assistant.unavailableTag": { zh: "无法撤销", en: "Unavailable" },
  "assistant.before": { zh: "修改前", en: "Before" },
  "assistant.after": { zh: "修改后", en: "After" },
  "assistant.noOperations": { zh: "当前 Run 暂无操作审计记录。", en: "No operation audit records for this Run." },
  "assistant.operationOf": { zh: "撤销操作", en: "Undo of" },
  "assistant.noFieldDiff": { zh: "该记录没有可用的字段级 Before/After。", en: "No field-level Before/After is available for this record." },
  "assistant.readonlyNoManifest": { zh: "该 Run 无 experiment_config.json，禁止 AI 修改。", en: "No experiment_config.json; AI edits are blocked." },

  "quality.title": { zh: "质量评估", en: "Quality" },
  "quality.desc": {
    zh: "只读取已经生成的 Validator、Reviewer、Coverage、Evidence、Repair 与 Final Gate 产物，不因打开页面重新调用模型。",
    en: "Reads existing Validator / Reviewer / Coverage / Evidence / Repair / Final Gate artifacts; opening the page never re-calls a model.",
  },
  "quality.selectRun": { zh: "选择 Run", en: "Select a Run" },
  "quality.overview": { zh: "质量总览", en: "Overview" },
  "quality.validator": { zh: "Validator", en: "Validator" },
  "quality.reviewer": { zh: "Reviewer", en: "Reviewer" },
  "quality.coverage": { zh: "AC Coverage", en: "AC coverage" },
  "quality.evidence": { zh: "Evidence", en: "Evidence" },
  "quality.repair": { zh: "Repair", en: "Repair" },
  "quality.gaps": { zh: "Requirement Gaps", en: "Requirement gaps" },
  "quality.gate": { zh: "Final Gate", en: "Final gate" },
  "quality.artifacts": { zh: "质量产物", en: "Quality artifacts" },
  "quality.humanReview": { zh: "人工审核", en: "Human review" },
  "quality.scoring": { zh: "独立评分", en: "Independent scoring" },
  "quality.summary": { zh: "Quality Summary", en: "Quality summary" },
  "quality.countsV2": { zh: "counts_v2", en: "counts_v2" },
  "quality.pipelineStatus": { zh: "Pipeline 状态", en: "Pipeline status" },
  "quality.gateStatus": { zh: "Gate 状态", en: "Gate status" },
  "quality.coverageTotal": { zh: "Formal AC 总数", en: "Total formal ACs" },
  "quality.coverageCandidate": { zh: "候选覆盖", en: "Candidate covered" },
  "quality.coverageUncovered": { zh: "未覆盖", en: "Uncovered" },
  "quality.repairRecords": { zh: "Repair 记录", en: "Repair records" },
  "quality.evidenceAvailable": { zh: "Evidence Registry", en: "Evidence registry" },
  "quality.humanAvailable": { zh: "人工审核记录", en: "Human review record" },
  "quality.rawJson": { zh: "原始 JSON", en: "Raw JSON" },
  "quality.blockingReasons": { zh: "阻塞原因", en: "Blocking reasons" },
  "quality.validatorCases": { zh: "Validator 案例结果", en: "Validator case results" },
  "quality.noData": { zh: "该 Run 没有此产物。", en: "This artifact is not available for the Run." },
  "quality.independentScoring": { zh: "独立评分系统", en: "Independent scoring" },
  "quality.scoringNote": {
    zh: "独立评分读取已生成的 evaluation_results.json 与 UAT 文件，使用独立权重，不调用主 Pipeline 的 Backend。",
    en: "Independent scoring reads existing evaluation_results.json and UAT files with its own weights; it does not use the pipeline backend.",
  },
  "quality.scoringArtifacts": { zh: "评分结果文件", en: "Evaluation result files" },
  "quality.scoringRuns": { zh: "可评分 Run（含 evaluation_results.json）", en: "Scorable Runs" },
  "quality.compare": { zh: "计算评分", en: "Calculate score" },
  "quality.compareHint": { zh: "最多选择 3 个 Run；使用各自的原生产产物，不修改任何 Run 数据。", en: "Select up to 3 Runs; artifacts are read-only." },
  "quality.requirementCount": { zh: "共同 Requirement 数量（分母）", en: "Shared requirement count" },
  "quality.compareResult": { zh: "评分结果", en: "Score result" },
  "quality.finalScore": { zh: "总分 / 100", en: "Final score / 100" },
  "quality.modelCallsZero": { zh: "本次未调用任何模型。", en: "No model was called." },
  "quality.sourceReadOnly": { zh: "只读产物 · 不重跑审查", en: "Read-only artifacts · no re-run" },
  "quality.countsSource": { zh: "计数来源", en: "Count source" },
  "quality.reviewerSummary": { zh: "Reviewer 摘要", en: "Reviewer summary" },
  "quality.coverageStatus": { zh: "候选覆盖状态", en: "Candidate status" },
  "quality.issues": { zh: "问题", en: "Issues" },
  "quality.noBlocking": { zh: "无阻塞原因。", en: "No blocking reasons." },
  "quality.gateReason.UNCOVERED_FORMAL_AC_WITHOUT_GAP": {
    zh: "存在未被最终 Case 覆盖且没有明确 Gap 的正式 AC。",
    en: "Some formal ACs are neither covered by final cases nor explicitly recorded as gaps.",
  },
  "quality.gateReason.REVIEWER_NOT_PASS": {
    zh: "AI Reviewer 未通过。",
    en: "The AI Reviewer did not pass.",
  },
  "quality.gateReason.VALIDATOR_NOT_PASS": {
    zh: "Python Validator 未通过。",
    en: "The Python Validator did not pass.",
  },
  "quality.gateReason.PIPELINE_NOT_SUCCESS": {
    zh: "Pipeline 未成功完成。",
    en: "The pipeline did not complete successfully.",
  },

  "settings.title": { zh: "系统配置", en: "Settings" },
  "settings.desc": {
    zh: "查看原始 Backend / 模型 / Prompt、API Key 配置状态（只显示是否配置）、Demo 模式、实验设置与维护入口。",
    en: "Backend / model / prompt overview, API key configuration status (booleans only), demo mode, experiments and maintenance.",
  },
  "settings.language": { zh: "界面语言", en: "Interface language" },
  "settings.languageHint": {
    zh: "语言只影响固定软件文案；业务案例语言始终跟随原始 Requirement。",
    en: "Language affects software text only; business case language always follows the source requirement.",
  },
  "settings.defaults": { zh: "默认执行配置", en: "Default execution configuration" },
  "settings.apiKeys": { zh: "API Key 配置状态", en: "API key configuration" },
  "settings.configured": { zh: "已配置", en: "Configured" },
  "settings.notConfigured": { zh: "未配置", en: "Not configured" },
  "settings.keyNotice": {
    zh: "API Key 只由 Python 后端从 .env / 环境变量读取；网页不显示、不保存、不写入日志。",
    en: "API keys are read by the Python backend from .env / environment only. The web UI never displays, stores or logs them.",
  },
  "settings.demo": { zh: "Demo 模式说明", en: "Demo mode" },
  "settings.demoDesc": {
    zh: "Demo 使用现有合成数据路径，不调用真实模型、不消耗真实 Token；Workbench 的 Real/Demo 开关只切换演示入口，不改变已提交 Run 的配置。",
    en: "Demo uses the existing synthetic-data path, calls no model and consumes no real tokens; the Workbench Real/Demo control only opens the demo entry and never changes a submitted Run.",
  },
  "settings.experiments": { zh: "实验设置", en: "Experiments" },
  "settings.maintenance": { zh: "维护与安全", en: "Maintenance & security" },
  "settings.health": { zh: "服务健康检查", en: "Service health" },
  "settings.help": { zh: "帮助与功能说明", en: "Help" },
  "settings.helpDesc": {
    zh: "当前 V2 菜单及职责说明；原 Streamlit 版本仍可从 8501 端口启动。",
    en: "Current V2 menu and responsibilities; the original Streamlit app remains on port 8501.",
  },
  "settings.helpWorkbench": {
    zh: "工作台：上传文档、模型与 Prompt、BANK_V1/ReAct、Preflight、澄清及启动生成。",
    en: "Workbench: upload, model and prompt, BANK_V1/ReAct, preflight, clarification and generation start.",
  },
  "settings.helpTasks": {
    zh: "任务中心：实时进度、日志、单任务 Stop/Resume、Stop All 与 Checkpoint 恢复。",
    en: "Task Centre: live progress, logs, per-task Stop/Resume, Stop All and checkpoint recovery.",
  },
  "settings.helpHistory": {
    zh: "历史记录：按需加载、预览、导出、编辑工作区及隔离删除。",
    en: "History: lazy loading, preview, export, workspace editing and quarantine deletion.",
  },
  "settings.helpCases": {
    zh: "案例管理：分页、人工编辑、AI 草稿、Local Reviewer、版本保存与版本回滚。",
    en: "Case Management: pagination, manual edits, AI drafts, Local Reviewer, version save and rollback.",
  },
  "settings.helpAssistant": {
    zh: "AI 助手：Target Run/Case、全量或单 Case 对话、提案确认、Operation Log 与单次撤销。",
    en: "AI Assistant: Target Run/Case, whole-run or single-case chat, proposal confirmation, operation log and per-operation undo.",
  },
  "settings.helpQuality": {
    zh: "质量评估：Python Quality、AI Reviewer、BANK Evidence、Coverage、Governed Repair、Gate 与独立评分。",
    en: "Quality: Python Quality, AI Reviewer, BANK Evidence, coverage, Governed Repair, gates and independent scoring.",
  },
  "settings.helpMonitoring": {
    zh: "监控：运行状态、资源与执行轨迹；不修改生成结果。",
    en: "Monitoring: runtime status, resources and execution traces; it does not alter generation results.",
  },
  "settings.helpScoring": {
    zh: "案例评分：独立评分模型读取上传结果，按固定 Rubric 评分，不重新生成 Case。",
    en: "Case Scoring: independent scoring models read uploaded results and apply the fixed rubric without regenerating cases.",
  },
  "settings.helpComparison": {
    zh: "模型比较：上传 2–3 份 evaluation_results 与 UAT Final 文件；仅做确定性比较，不调用 LLM。",
    en: "Model Comparison: upload 2–3 evaluation_results and UAT Final files; deterministic comparison only, no LLM.",
  },
  "settings.helpSettings": {
    zh: "系统配置：Backend、模型、密钥状态、Demo 说明与帮助；不显示真实密钥。",
    en: "Settings: backend, model, key status, demo notes and help; real keys are never displayed.",
  },
  "settings.streamlit": { zh: "原 Streamlit 备用入口", en: "Original Streamlit fallback" },
  "settings.streamlitDesc": { zh: "运行 python -m streamlit run app.py（默认 8501）。", en: "Run python -m streamlit run app.py (default 8501)." },
  "settings.timing": { zh: "接口耗时记录", en: "API timing log" },
  "settings.timingDesc": { zh: "接口耗时写入 data/output/_web_api_timing.jsonl，用于定位历史切换慢的问题。", en: "Timings are appended to data/output/_web_api_timing.jsonl for future diagnosis." },
  "settings.version": { zh: "版本信息", en: "Version" },
  "settings.aboutBody": {
    zh: "本页为 V2 企业级前端；后端复用原 ai_main.py / Client Factory / Validator / Reviewer / Repair / BANK_V1 与独立评分架构。",
    en: "V2 enterprise frontend; the backend reuses ai_main.py, the client factory, validators, reviewer, repair, BANK_V1 and the independent scoring architecture.",
  },
  "settings.frontendBuilt": { zh: "前端构建", en: "Frontend build" },
  "settings.built": { zh: "已构建", en: "Built" },
  "settings.notBuilt": { zh: "开发模式（Vite）", en: "Dev mode (Vite)" },
  "settings.permissions": { zh: "权限与安全边界", en: "Permissions & security boundary" },
  "settings.localOnly": { zh: "服务默认仅监听 127.0.0.1。", en: "The service listens on 127.0.0.1 only." },
  "settings.workspaceIsolation": { zh: "每个浏览器的查看 / 编辑目标独立保存，不会相互覆盖。", en: "Each browser keeps its own viewing/editing target." },
  "settings.runDeletion": { zh: "历史 Run 删除采用隔离目录，可人工恢复。", en: "Run deletion moves data to a recoverable quarantine." },

  "error.loadFailed": { zh: "加载失败：{message}", en: "Failed to load: {message}" },
  "error.actionFailed": { zh: "操作失败：{message}", en: "Action failed: {message}" },
  "error.apiOffline": { zh: "无法连接本地 API，请运行 start_v2.ps1 或检查 8765 端口。", en: "Cannot reach the local API. Run start_v2.ps1 or check port 8765." },
  "scoring.title": { zh: "测试案例评分", en: "Case Scoring" },
  "scoring.desc": {
    zh: "使用原独立评分服务（Kimi K3 / CodeBuddy CLI；可选 DeepSeek V4.1 Flash Direct API 备用）对本 Run 的 UAT 案例逐条语义评分；不改变主 Pipeline 的 Backend。",
    en: "Uses the original independent scoring service (Kimi K3 / CodeBuddy CLI; optional DeepSeek V4.1 Flash Direct API fallback) to score this Run's UAT cases; the pipeline backend is not used.",
  },
  "scoring.source": { zh: "评分数据来源", en: "Scoring input" },
  "scoring.sourceRun": { zh: "已有 Run", en: "Existing Run" },
  "scoring.sourceUpload": { zh: "上传文件", en: "Upload files" },
  "scoring.model": { zh: "独立评分模型", en: "Scoring model" },
  "scoring.run": { zh: "选择 Run", en: "Select Run" },
  "scoring.uatFile": { zh: "UAT Final（xlsx/json）", en: "UAT final (xlsx/json)" },
  "scoring.requirementsFile": { zh: "Requirements JSON", en: "Requirements JSON" },
  "scoring.start": { zh: "开始独立评分", en: "Start independent scoring" },
  "scoring.stop": { zh: "停止评分", en: "Stop scoring" },
  "scoring.running": { zh: "评分进行中", en: "Scoring" },
  "scoring.progress": { zh: "评分进度", en: "Scoring progress" },
  "scoring.log": { zh: "评分日志", en: "Scoring log" },
  "scoring.result": { zh: "评分结果", en: "Scoring results" },
  "scoring.total": { zh: "案例数", en: "Cases" },
  "scoring.scored": { zh: "已评分", en: "Scored" },
  "scoring.blocked": { zh: "未评分 / N/A", en: "Blocked / N/A" },
  "scoring.failed": { zh: "失败原因", en: "Failure reason" },
  "scoring.download": { zh: "下载 evaluation_results.json", en: "Download evaluation_results.json" },
  "scoring.acStats": { zh: "AC 独立统计（不计入评分权重）", en: "AC statistics (not added to score weights)" },
  "scoring.available": { zh: "可用", en: "Available" },
  "scoring.unavailable": { zh: "不可用", en: "Unavailable" },
  "scoring.confirmKimi": {
    zh: "将使用所选评分模型实际调用大模型评分；该过程会产生调用费用。继续？",
    en: "The selected evaluator model will be called to score cases; this incurs model usage. Continue?",
  },
  "scoring.noRun": { zh: "请选择 Run 或上传文件。", en: "Select a Run or upload files." },
  "scoring.noResults": { zh: "暂无评分结果。", en: "No scoring results yet." },
  "scoring.dimensions": { zh: "维度得分", en: "Dimension scores" },
  "scoring.requirement": { zh: "Requirement", en: "Requirement" },
  "scoring.statusColumn": { zh: "评分状态", en: "Score status" },
  "scoring.caseColumn": { zh: "Case", en: "Case" },
  "scoring.scoreColumn": { zh: "得分", en: "Score" },
  "scoring.fallbackUsing": {
    zh: "使用 DeepSeek V4.1 Flash Direct API 备用评分",
    en: "Using DeepSeek V4.1 Flash Direct API fallback",
  },
  "comparison.title": { zh: "模型结果对比", en: "Model Comparison" },
  "comparison.desc": {
    zh: "仅用 Python 对 2–3 份已完成的独立评分结果与 UAT 数据做对比；不调用任何大模型。",
    en: "Compares 2–3 completed independent scoring results and UAT data using Python only. No model calls.",
  },
  "comparison.pleaseUpload": { zh: "请上传文件", en: "Please upload files" },
  "comparison.uploadRange": {
    zh: "最少上传 2 组；可添加第 3 组。每组需提供 evaluation_results.json 与 UAT Final 文件。",
    en: "Upload at least 2 groups; a third group is optional. Each group needs evaluation_results.json and its UAT Final file.",
  },
  "comparison.purePython": { zh: "Python-based comparison — No LLM calls", en: "Python-based comparison — No LLM calls" },
  "comparison.byRun": { zh: "按 Run 对比", en: "Compare by Run" },
  "comparison.runA": { zh: "生成结果 A", en: "Run A" },
  "comparison.runB": { zh: "生成结果 B", en: "Run B" },
  "comparison.requirementCount": { zh: "共同 Requirement 数量（分母）", en: "Shared requirement count" },
  "comparison.calculate": { zh: "计算对比", en: "Calculate comparison" },
  "comparison.result": { zh: "对比结果", en: "Comparison result" },
  "comparison.noEvaluation": {
    zh: "该 Run 尚无 evaluation_results.json；请先到“测试案例评分”完成独立评分。",
    en: "This Run has no evaluation_results.json yet. Complete Case Scoring first.",
  },
  "comparison.scoringModelNote": {
    zh: "对比的是被评分的 UAT 生成结果；Kimi K3 / DeepSeek Flash 只是独立评分器，不是被对比的生成模型。",
    en: "The comparison is between scored UAT generation results; Kimi K3 / DeepSeek Flash are evaluators, not compared generation models.",
  },
  "comparison.fairnessNote": {
    zh: "若两组结果使用不同评分模型或评分规则，语义分数不可视为完全可比；确定性 Coverage、Traceability、AC 统计仍按实际数据展示。",
    en: "If the two result sets use different evaluator models/rules, semantic scores are not strictly comparable. Deterministic coverage, traceability and AC statistics remain valid.",
  },
  "comparison.upload": { zh: "上传两份评分结果对比", en: "Compare two uploaded scoring results" },
};

interface I18nContextValue {
  language: Language;
  t: (key: string, vars?: Record<string, string | number>) => string;
  pick: (label: LocalizedLabel | undefined, fallback?: string) => string;
}

const I18nContext = createContext<I18nContextValue>({
  language: "zh",
  t: (key) => key,
  pick: (label, fallback) => (label ? label.zh : fallback ?? ""),
});

export function I18nProvider({ language, children }: { language: Language; children: ReactNode }) {
  const t = useCallback(
    (key: string, vars?: Record<string, string | number>) => {
      const entry = MESSAGES[key];
      let text = entry ? entry[language] : key;
      if (vars) {
        Object.entries(vars).forEach(([name, value]) => {
          text = text.replace(new RegExp(`\\{${name}\\}`, "g"), String(value));
        });
      }
      return text;
    },
    [language],
  );
  const pick = useCallback(
    (label: LocalizedLabel | undefined, fallback = "") => {
      if (!label) return fallback;
      return language === "en" ? label.en : label.zh;
    },
    [language],
  );
  const value = useMemo<I18nContextValue>(() => ({ language, t, pick }), [language, t, pick]);
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}

export function localeDate(value: string | undefined, language: Language): string {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString(language === "en" ? "en-GB" : "zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}


/** Translate ONLY generated display labels such as 原文第3条 (never source text). */
export function formatAcRef(value: string | undefined | null, language: Language): string {
  if (!value) return "";
  if (language !== "en") return value;
  return value.replace(/原文第\s*([0-9]+(?:\s*[、,，和]\s*[0-9]+)*)\s*条/g, (_match, numbers: string) => {
    const items = numbers.split(/[、,，和]/).map((item) => item.trim()).filter(Boolean);
    return items.map((item) => `Source item ${item}`).join(", ");
  });
}


const CASE_SOURCE_LABELS: Record<string, { zh: string; en: string }> = {
  "AI Generated": { zh: "AI 生成", en: "AI Generated" },
  "AI Added": { zh: "AI 新增", en: "AI Added" },
  "Human Added": { zh: "人工新增", en: "Human Added" },
  "AI Modified": { zh: "AI 修改", en: "AI Modified" },
  "AI Regenerated": { zh: "AI 重新生成", en: "AI Regenerated" },
  "Human Modified": { zh: "人工修改", en: "Human Modified" },
};

export function caseSourceLabel(value: string | undefined, language: Language): string {
  const label = CASE_SOURCE_LABELS[String(value ?? "")];
  if (!label) return String(value ?? "");
  return language === "en" ? label.en : label.zh;
}

const AI_STATUS_LABELS: Record<string, { zh: string; en: string }> = {
  Verified: { zh: "已验证", en: "Verified" },
  "Not Re-reviewed": { zh: "未重新审核", en: "Not Re-reviewed" },
  Unreviewed: { zh: "未审核", en: "Unreviewed" },
  Stale: { zh: "审核失效", en: "Stale" },
};

export function aiStatusLabel(value: string | undefined, language: Language): string {
  const label = AI_STATUS_LABELS[String(value ?? "")];
  if (!label) return String(value ?? "");
  return language === "en" ? label.en : label.zh;
}

const REVIEW_DECISION_LABELS: Record<string, { zh: string; en: string }> = {
  LOCAL_REVIEW_PASSED: { zh: "审核通过", en: "Review passed" },
  LOCAL_REVIEW_NEEDS_EVIDENCE: { zh: "需补充证据", en: "Needs evidence" },
  LOCAL_REVIEW_REJECTED: { zh: "审核拒绝", en: "Review rejected" },
  LOCAL_REVIEW_TECHNICAL_FAILURE: { zh: "审核技术失败", en: "Review technical failure" },
  LOCAL_VALIDATION_FAILED_AFTER_RETRY: { zh: "复审后仍未通过", en: "Failed after re-review" },
};

export function reviewDecisionLabel(value: string | undefined, language: Language): string {
  const label = REVIEW_DECISION_LABELS[String(value ?? "")];
  if (!label) return String(value ?? "unreviewed");
  return language === "en" ? label.en : label.zh;
}

const REVIEW_REASON_LABELS: Array<[string, { zh: string; en: string }]> = [
  ["GOVERNANCE_DUPLICATE_CASE",
   { zh: "草稿与当前工作区中的已有 Case 实质重复，禁止保存。",
     en: "The draft duplicates an existing Case in the current Workspace; saving is blocked." }],
  ["GOVERNANCE_TEST_TYPE_COVERAGE_LOSS",
   { zh: "修改会移除该 Requirement 原有测试类型的必要覆盖，禁止直接覆盖保存。",
     en: "This change would remove the Requirement's original test-type coverage; overwrite is blocked." }],
  ["GOVERNANCE_TEST_TYPE_CONTENT_MISMATCH",
   { zh: "草稿只改了测试类型标签，实际 Scenario/Test Data/Steps/Expected Result 没有对应内容。",
     en: "The draft changes only the test-type label; its scenario, data, steps and expected result do not support that type." }],
  ["GOVERNANCE_BUSINESS_LIMIT_UNSUPPORTED",
   { zh: "草稿声称的业务上限没有 Requirement、批准澄清或 Workspace 补充事实依据。",
     en: "The draft's business limit is not supported by the Requirement, approved clarification or Workspace supplement." }],
  ["GOVERNANCE_BUSINESS_LIMIT_CONFLICT",
   { zh: "草稿中的业务上限与已有权威业务边界冲突。",
     en: "The draft's business limit conflicts with an existing authoritative boundary." }],
  ["GOVERNANCE_SIMILAR_CASE_REVIEW",
   { zh: "草稿与已有 Case 高度相似，需人工确认是否重复。",
     en: "The draft is highly similar to an existing Case; human review is required." }],
  ["来源仍待确认；Reviewer 语义意见已保留，需人工核验",
   { zh: "来源仍待确认；Reviewer 语义意见已保留，需人工核验",
     en: "Source is still unconfirmed; reviewer semantics are preserved for human verification." }],
  ["Python Validator 需要补充证据",
   { zh: "Python Validator 需要补充证据", en: "Python Validator requires additional evidence." }],
  ["Python Validator 发现 FAIL",
   { zh: "Python Validator 发现 FAIL", en: "Python Validator found FAIL." }],
  ["Reviewer 未确认 CONFORMS",
   { zh: "Reviewer 未确认 CONFORMS", en: "Reviewer did not confirm CONFORMS." }],
  ["Reviewer 判定 DEVIATES；保留问题与证据，需人工确认",
   { zh: "Reviewer 判定 DEVIATES；保留问题与证据，需人工确认",
     en: "Reviewer marked DEVIATES; issues and evidence are preserved for human confirmation." }],
];

export function reviewReasonLabel(value: string | undefined, language: Language): string {
  const text = String(value ?? "");
  const exact = REVIEW_REASON_LABELS.find(([source]) => text.startsWith(source));
  if (exact) return language === "en" ? exact[1].en : exact[1].zh;
  if (language === "en" && text.startsWith("Reviewer 状态 ")) {
    return `Reviewer status ${text.slice("Reviewer 状态 ".length)} needs human confirmation.`;
  }
  if (language === "en" && text.startsWith("Repair 技术失败：")) {
    return "Repair technical failure: " + text.slice("Repair 技术失败：".length);
  }
  return text;
}


const PROPOSAL_ACTION_LABELS: Record<string, { zh: string; en: string }> = {
  edit: { zh: "修改", en: "Edit" },
  add: { zh: "新增", en: "Add" },
  delete: { zh: "删除", en: "Delete" },
};

export function proposalActionLabel(value: string | undefined, language: Language): string {
  const label = PROPOSAL_ACTION_LABELS[String(value ?? "")];
  if (!label) return String(value ?? "");
  return language === "en" ? label.en : label.zh;
}
