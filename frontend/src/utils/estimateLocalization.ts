/** Display-only localization helpers for the original runtime estimator card. */
import type { EstimateResponse } from "../api/types";

export interface EstimateView {
  profile: string;
  extractionSamples: number | null;
  generatorSamples: number | null;
  reviewerSamples: number | null;
  threshold: number | null;
  historySamples: number | null;
  mode: string;
}

function numberMatch(value: string, pattern: RegExp): number | null {
  const match = value.match(pattern);
  return match ? Number(match[1]) : null;
}

export function parseEstimate(data: EstimateResponse): EstimateView {
  const basis = String(data.estimate_basis ?? "");
  const profile = (basis.match(/Timing Profile=([^；;]+)/) ?? [])[1] ?? "";
  const samples = basis.match(
    /Extraction=(\d+)[，,]\s*Generator=(\d+)[，,]\s*Reviewer=(\d+)/);
  const tail = basis.match(/Extraction=(\d+),\s*Generator=(\d+),\s*Reviewer=(\d+)/);
  const values = samples ?? tail;
  return {
    profile: profile.trim(),
    extractionSamples: values ? Number(values[1]) : null,
    generatorSamples: values ? Number(values[2]) : null,
    reviewerSamples: values ? Number(values[3]) : null,
    threshold: numberMatch(basis, /启用阈值=(\d+)/),
    historySamples: numberMatch(basis, /最近\s*(\d+)\s*次/),
    mode: String(data.estimate_mode ?? ""),
  };
}

const KNOWN_MODES = new Set([
  "stage_history", "complexity_stage_history", "profile_total_history",
  "complexity_adjusted_fallback", "legacy_total_history",
]);

export function estimateModeKey(mode: string): string {
  return `workbench.estimateMode.${KNOWN_MODES.has(mode) ? mode : "unknown"}`;
}

export function estimateModeHintKey(mode: string): string {
  return `workbench.estimateModeHint.${KNOWN_MODES.has(mode) ? mode : "unknown"}`;
}

export function estimateDescriptionKey(mode: string): string {
  if (mode === "stage_history" || mode === "complexity_stage_history") {
    return "workbench.estimateStageDescription";
  }
  if (mode === "profile_total_history") {
    return "workbench.estimateProfileDescription";
  }
  if (mode === "complexity_adjusted_fallback") {
    return "workbench.estimateComplexityDescription";
  }
  return "workbench.estimateLegacyDescription";
}

export function formatEstimateDuration(seconds: number | null, language: "zh" | "en"): string {
  if (seconds === null || seconds === undefined) return "N/A";
  const total = Math.round(seconds);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (language === "zh") {
    if (hours) return `${hours} 小时 ${minutes} 分`;
    if (minutes) return `${minutes} 分 ${secs} 秒`;
    return `${secs} 秒`;
  }
  if (hours) return `${hours}h ${minutes}m`;
  if (minutes) return `${minutes}m ${secs}s`;
  return `${secs}s`;
}
