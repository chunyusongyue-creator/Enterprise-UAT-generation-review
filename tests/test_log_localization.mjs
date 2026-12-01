import assert from "node:assert/strict";
import { localizeLogLine } from "../frontend/src/utils/logLocalization.ts";
import { formatLogBytes } from "../frontend/src/utils/logMetrics.ts";
import { estimateDescriptionKey, estimateModeKey, formatEstimateDuration, parseEstimate } from "../frontend/src/utils/estimateLocalization.ts";

assert.equal(
  localizeLogLine("本次输入文件： C:\\runs\\a.docx", "en"),
  "Input file: C:\\runs\\a.docx",
);
assert.equal(
  localizeLogLine("本次运行 ID： 748dbd6c19094fdc35536db319b90aa3", "en"),
  "Run ID: 748dbd6c19094fdc35536db319b90aa3",
);
assert.equal(
  localizeLogLine("本次输入文件： C:\\runs\\a.docx", "zh"),
  "本次输入文件： C:\\runs\\a.docx",
);
assert.equal(
  localizeLogLine("Input file: C:\\runs\\a.docx", "zh"),
  "本次输入文件： C:\\runs\\a.docx",
);
assert.equal(
  localizeLogLine("[GAP] 可测需求: 2 | 需澄清: 0 | 问题: 3 | output=bank_v1/gaps.json", "en"),
  "[GAP] Testable requirements: 2 | needs clarification: 0 | questions: 3 | output=bank_v1/gaps.json",
);
assert.equal(
  localizeLogLine("质量检查通过： 8", "en"),
  "Quality checks passed: 8",
);
assert.equal(
  localizeLogLine("质量检查通过： 8", "zh"),
  "质量检查通过： 8",
);
// Business text and identifiers must not be translated.
const business = "Requirement REQ-001：Given transfer succeeds, then notification must be sent";
assert.equal(localizeLogLine(business, "en"), business);
assert.equal(localizeLogLine(business, "zh"), business);
const reviewer = "[BANK_V1][Planner][Scenario] REQ-001::T | reason=原始 Requirement 没有明确阈值 | source_quote=NONE";
assert.equal(localizeLogLine(reviewer, "en"), reviewer);
assert.equal(localizeLogLine("[Adaptive Timeout] Generator: 600 秒 | Retry: 0", "en"),
  "[Adaptive Timeout] Generator: 600 seconds | Retry: 0");
assert.equal(localizeLogLine("[Adaptive Timeout] Generator: 600 seconds | Retry: 0", "zh"),
  "[Adaptive Timeout] Generator: 600 秒 | Retry: 0");

assert.equal(formatLogBytes(35353), "35353 bytes");
assert.equal(formatLogBytes(undefined, 35353), "35353 bytes");
assert.equal(formatLogBytes(undefined, undefined), "N/A");
assert.equal(formatLogBytes(0), "0 bytes");

// Workbench Estimated duration card: parse values, localize labels/duration.
const estimate = {
  requirement_count: 5,
  test_case_count: null,
  estimate_seconds: 3725,
  estimate_mode: "profile_total_history",
  estimate_basis: "Timing Profile=2026-10-prompt-aware-resilient-v5；当前 Profile 的 Stage 样本不足 (Extraction=1, Generator=1, Reviewer=0；启用阈值=2)，暂按最近 3 次同 Profile、同为 5 条 Requirement 的成功总耗时中位数估算",
  lower_seconds: 0,
  upper_seconds: 0,
  range_low: "52:00",
  range_high: "01:33:00",
  source: "test",
};
const view = parseEstimate(estimate);
assert.equal(view.profile, "2026-10-prompt-aware-resilient-v5");
assert.equal(view.extractionSamples, 1);
assert.equal(view.generatorSamples, 1);
assert.equal(view.reviewerSamples, 0);
assert.equal(view.threshold, 2);
assert.equal(view.historySamples, 3);
assert.equal(estimateModeKey(view.mode), "workbench.estimateMode.profile_total_history");
assert.equal(estimateDescriptionKey(view.mode), "workbench.estimateProfileDescription");
assert.equal(formatEstimateDuration(3725, "en"), "1h 2m");
assert.equal(formatEstimateDuration(3725, "zh"), "1 小时 2 分");
assert.equal(formatEstimateDuration(45, "en"), "45s");
assert.equal(formatEstimateDuration(45, "zh"), "45 秒");
console.log("logLocalization tests: PASS (logs, bytes, estimate card)");
