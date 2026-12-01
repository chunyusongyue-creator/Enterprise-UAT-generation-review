/**
 * Display-only localization for fixed pipeline log templates.
 *
 * Raw logs remain untouched (audit/download).  Only known fixed system labels
 * are translated; Requirement/AC/case/reviewer business text, paths, IDs,
 * numbers, hashes and model names are preserved.
 */
type Language = "zh" | "en";

function translateValueLine(
  line: string,
  language: Language,
  pairs: Array<[string, string]>,
): string {
  for (const [zh, en] of pairs) {
    if (language === "en" && line.startsWith(zh)) {
      const tail = line.slice(zh.length);
      return en + (tail.startsWith(" ") ? "" : " ") + tail;
    }
    if (language === "zh" && line.startsWith(en)) {
      const tail = line.slice(en.length);
      return zh + (tail.startsWith(" ") ? "" : " ") + tail;
    }
  }
  return line;
}

const VALUE_LABEL_PAIRS: Array<[string, string]> = [
  ["本次输入文件：", "Input file:"],
  ["本次运行 ID：", "Run ID:"],
  ["本次结果目录：", "Result directory:"],
  ["文档解析成功：", "Document parsed:"],
  ["Python 初步提取 Requirement 数量：", "Python requirement extraction count:"],
  ["✅ Requirement 快照已保存：", "Requirement snapshot saved:"],
  ["AI 语义增强后 Requirement 数量：", "Requirement count after AI enhancement:"],
  ["有效 Requirement 数量：", "Effective requirement count:"],
  ["本次处理 Requirement 数量：", "Requirements processed:"],
  ["本次 Requirement：", "Requirements in this run:"],
  ["处理 Requirement 数量：", "Requirements processed:"],
  ["Generator Agent Initial Test Case 数量：", "Generator initial test case count:"],
  ["Selective Repair 后 Final Test Case 数量：", "Final test case count after selective repair:"],
  ["未覆盖 Requirement：", "Uncovered requirements:"],
  ["正式 Test Case 总数：", "Formal test case total:"],
  ["质量检查通过：", "Quality checks passed:"],
  ["质量检查失败：", "Quality checks failed:"],
  ["平均质量分数：", "Average quality score:"],
  ["Semantic Review Attempt 数量：", "Semantic review attempts:"],
  ["最终语义审查：", "Final semantic review:"],
  ["Semantic Review Uncovered Requirement 数量：", "Semantic review uncovered requirements:"],
  ["Semantic Review Issue 数量：", "Semantic review issues:"],
  ["总 Review Attempt 数量：", "Total review attempts:"],
  ["Selective Repair 次数：", "Selective repair count:"],
  ["自动删除 Test Case 数量：", "Auto-deleted test case count:"],
  ["Manual Review Test Case 数量：", "Manual review test case count:"],
  ["需要 Manual Review 的 Test Case：", "Test cases needing manual review:"],
  ["需要 Requirement-level Manual Review：", "Requirements needing manual review:"],
  ["运行结果目录：", "Result directory:"],
  ["Initial Excel 文件：", "Initial Excel file:"],
  ["Final Excel 文件：", "Final Excel file:"],
  ["Base Requirement 文件：", "Base requirement file:"],
  ["Enhanced Requirement 文件：", "Enhanced requirement file:"],
  ["Generation Plan 文件：", "Generation plan file:"],
  ["Generation Batch Checkpoint 目录：", "Generation batch checkpoint directory:"],
  ["Graph 最终状态：", "Graph final status:"],
  ["Initial UAT 数量：", "Initial UAT count:"],
  ["Final UAT 数量：", "Final UAT count:"],
  ["Initial Requirement Coverage：", "Initial requirement coverage:"],
  ["Final Requirement Coverage：", "Final requirement coverage:"],
  ["Python Quality PASS：", "Python quality PASS:"],
  ["Python Quality FAIL：", "Python quality FAIL:"],
  ["Final Reviewer Agent Semantic Review：", "Final reviewer semantic review:"],
  ["总 Review Attempt：", "Total review attempts:"],
  ["Adaptive Generation Batch Attempt：", "Adaptive generation batch attempts:"],
  ["Adaptive Generation Technical Failure：", "Adaptive generation technical failures:"],
  ["Requirement Source Mode：", "Requirement source mode:"],
  ["Generator Prompt Version：", "Generator prompt version:"],
  ["✅ Initial Excel 导出成功：", "Initial Excel exported:"],
  ["✅ Final Excel 导出成功：", "Final Excel exported:"],
  ["[Clarification] 记录已归档：", "[Clarification] Record archived:"],
];

const EXACT_PAIRS: Array<[string, string]> = [
  ["✅ AI Requirement Extraction 完成，Requirement 数量和 ID 均保持不变。",
   "AI Requirement Extraction completed; Requirement count and IDs are unchanged."],
  ["✅ Batch UAT 已通过全部质量检查，当前测试集状态为已通过。",
   "Batch UAT passed all quality checks; the current test set is PASSED."],
  ["LangGraph Workflow 构建成功", "LangGraph workflow built successfully."],
  ["LangGraph Workflow 构建成功。", "LangGraph workflow built successfully."],
];

const SUMMARY_PATTERNS: Array<[RegExp, string]> = [
  [/^\[BANK_V1\]\s+Mode:\s*(.*)$/i, "[BANK_V1] Mode: $1"],
  [/^\[BANK_V1\]\s+Bounded ReAct:\s*(.*)$/i, "[BANK_V1] Bounded ReAct: $1"],
  [/^\[Pipeline Model Route\]\s*(.*)$/i, "[Pipeline Model Route] $1"],
  [/^\[Pipeline Files\]\s*(.*)$/i, "[Pipeline Files] $1"],
  [/^\[Pipeline Prompts\]\s*(.*)$/i, "[Pipeline Prompts] $1"],
  [/^\[Adaptive Timeout\]\s*(.*)$/i, "[Adaptive Timeout] $1"],
  [/^\[Requirement Enhancement\]\s*(.*)$/i, "[Requirement Enhancement] $1"],
];

export function localizeLogLine(line: string, language: Language): string {
  const raw = String(line ?? "");
  if (!raw) return raw;

  for (const [zh, en] of EXACT_PAIRS) {
    if (language === "en" && raw.trim() === zh) return en;
    if (language === "zh" && raw.trim() === en) return zh;
  }

  const gap = raw.match(
    /^\[GAP\]\s*可测需求:\s*(\d+)\s*\|\s*需澄清:\s*(\d+)\s*\|\s*问题:\s*(\d+)(.*)$/);
  if (language === "en" && gap) {
    return `[GAP] Testable requirements: ${gap[1]} | needs clarification: ${gap[2]}`
      + ` | questions: ${gap[3]}${gap[4]}`;
  }
  const gapEn = raw.match(
    /^\[GAP\]\s*Testable requirements:\s*(\d+)\s*\|\s*needs clarification:\s*(\d+)\s*\|\s*questions:\s*(\d+)(.*)$/);
  if (language === "zh" && gapEn) {
    return `[GAP] 可测需求: ${gapEn[1]} | 需澄清: ${gapEn[2]} | 问题: ${gapEn[3]}${gapEn[4]}`;
  }

  const labels = translateValueLine(raw, language, VALUE_LABEL_PAIRS);
  if (labels !== raw) return labels;

  if (language === "en") {
    // Fixed Chinese suffixes that carry values/paths only.
    if (raw.startsWith("[Adaptive Timeout]") || raw.startsWith("[Requirement Enhancement]")) {
      return raw.replace(/\s+秒(?=\s*\||\s*$)/g, " seconds");
    }
    if (raw.startsWith("[DirectAPI Skip]")) {
      return raw.replace(
        "GINKA_API_KEY 未配置；不会复用主端点 Key 冒充备选凭据。",
        "GINKA_API_KEY is not configured; the primary endpoint key is not reused as a fallback credential.",
      );
    }
    if (raw.startsWith("[BANK_V1][Planner][Scenario]")) {
      // Fixed status labels are already English; reason/source_quote are business evidence.
      return raw;
    }
    if (raw.startsWith("[BANK_V1][Evidence][Case]")) {
      return raw;
    }
  } else {
    if (raw.startsWith("[Adaptive Timeout]") || raw.startsWith("[Requirement Enhancement]")) {
      return raw.replace(/\s+seconds(?=\s*\||\s*$)/g, " 秒");
    }
    if (raw.startsWith("[DirectAPI Skip]")) {
      return raw.replace(
        "GINKA_API_KEY is not configured; the primary endpoint key is not reused as a fallback credential.",
        "GINKA_API_KEY 未配置；不会复用主端点 Key 冒充备选凭据。",
      );
    }
  }

  for (const [pattern, replacement] of SUMMARY_PATTERNS) {
    if (pattern.test(raw)) return raw;
  }
  return raw;
}

export function localizeLogLines(lines: string[], language: Language): string[] {
  return (lines ?? []).map((line) => localizeLogLine(line, language));
}
