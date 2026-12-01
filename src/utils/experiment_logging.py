"""Passive per-run experiment snapshots. No LLM requests or scoring changes.

Only observed values are stored. Unknown cost/tokens/Skill calls remain unknown.
This module is intentionally standard-library-only and safe to call after failures.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
OUTPUT_ROOT = PROJECT_ROOT / "data" / "output"
INDEX_PATH = OUTPUT_ROOT / "experiment_index.csv"

LOGS = {
    "codebuddy_usage.jsonl": OUTPUT_ROOT / "codebuddy_usage.jsonl",
    "agent_timing_history.jsonl": OUTPUT_ROOT / "agent_timing_history.jsonl",
    "skill_usage.jsonl": OUTPUT_ROOT / "skill_usage.jsonl",
}


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def save_json(path: str | Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with temp.open("w", encoding="utf-8") as file:
        json.dump(value, file, ensure_ascii=False, indent=2, default=str)
    os.replace(temp, path)


def read_json(path: str | Path, fallback: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, TypeError):
        return fallback


def digest_file(path: str | Path) -> str | None:
    path = Path(path)
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    try:
        with path.open("rb") as file:
            for chunk in iter(lambda: file.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def code_fingerprints() -> dict[str, str]:
    """Stable fingerprints; no Skill contents or private prompt text copied."""
    patterns = (
        "ai_main.py", "app.py", "evaluation_app.py", "src/llm/codebuddy_client.py",
        "src/requirements/ai_requirement_extractor.py", "src/generation/ai_test_case_generator*.py",
        "src/review/ai_test_case_reviewer.py", "src/graph/uat_workflow.py",
        "src/evaluation/uat_scoring.py", "src/evaluation/scoring_models.py",
        "src/evaluation/evaluation_rules.json", ".codebuddy/skills/**/SKILL.md",
    )
    files: dict[str, str] = {}
    for pattern in patterns:
        for path in PROJECT_ROOT.glob(pattern):
            fingerprint = digest_file(path)
            if fingerprint:
                files[path.relative_to(PROJECT_ROOT).as_posix()] = fingerprint
    return dict(sorted(files.items()))


def log_offsets() -> dict[str, int]:
    offsets = {}
    for name, path in LOGS.items():
        try:
            offsets[name] = path.stat().st_size
        except OSError:
            offsets[name] = 0
    return offsets


def _after_offset(path: Path, offset: int) -> tuple[list[dict], str]:
    if not path.exists():
        return [], "SOURCE_MISSING"
    try:
        with path.open("rb") as file:
            file.seek(0, 2)
            size = file.tell()
            if size < offset:
                return [], "SOURCE_ROTATED"
            file.seek(offset)
            raw = file.read()
        # Discard an incomplete trailing line, if another process is writing.
        if raw and not raw.endswith(b"\n"):
            raw = raw.rsplit(b"\n", 1)[0] + b"\n" if b"\n" in raw else b""
        records = []
        for line in raw.splitlines():
            try:
                value = json.loads(line.decode("utf-8-sig"))
                if isinstance(value, dict):
                    records.append(value)
            except (UnicodeError, ValueError):
                continue
        return records, "OFFSET_CAPTURED"
    except OSError:
        return [], "READ_ERROR"


def _ts(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.astimezone()
    except (TypeError, ValueError):
        return None


def capture_run_logs(run_dir: Path, offsets: dict[str, int], started_at: str, run_id: str | None = None,
                     require_exact_run_id: bool = False) -> dict[str, Any]:
    """Archive observed logs. Evaluation requires an exact call-level Run ID.

    Legacy generation capture keeps its original behavior. Untagged/concurrent
    calls are excluded from strictly attributed evaluation usage and cost.
    """
    result = {}
    start_dt = _ts(started_at)
    end_dt = datetime.now().astimezone()
    for name, source in LOGS.items():
        records, state = _after_offset(source, int(offsets.get(name, 0) or 0))
        eligible = []
        excluded_unattributed = 0
        for record in records:
            if require_exact_run_id and (
                not run_id or str(record.get("run_id") or "").strip() != str(run_id)
            ):
                excluded_unattributed += 1
                continue
            stamp = _ts(record.get("timestamp") or record.get("recorded_at"))
            if stamp and start_dt and not (start_dt <= stamp <= end_dt):
                continue
            if name == "agent_timing_history.jsonl" and run_id and str(record.get("run_id", "")) != str(run_id):
                continue
            if name == "skill_usage.jsonl" and run_id and record.get("run_id") and str(record["run_id"]) != str(run_id):
                continue
            eligible.append(record)
        dest = run_dir / ({
            "codebuddy_usage.jsonl": "codebuddy_usage_run.jsonl",
            "agent_timing_history.jsonl": "agent_timing_run.jsonl",
            "skill_usage.jsonl": "skill_usage_run.jsonl",
        }[name])
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Retain previous attempts for a resumed run, or a failed-case score retry.
        # Never discard audit evidence already archived for this Run.
        existing = _read_jsonl(dest)
        if require_exact_run_id:
            # Also cleanse old time-window contamination when updating an archive.
            existing = [item for item in existing
                        if str(item.get("run_id") or "").strip() == str(run_id)]
        seen = {json.dumps(x, ensure_ascii=False, sort_keys=True, default=str) for x in existing}
        new_rows = []
        for item in eligible:
            encoded = json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)
            if encoded not in seen:
                new_rows.append(item)
                seen.add(encoded)
        combined = existing + new_rows
        dest.write_text("".join(json.dumps(item, ensure_ascii=False, default=str) + "\n" for item in combined), encoding="utf-8")
        result[name] = {
            "status": state,
            "records": len(combined),
            "new_records": len(new_rows),
            "excluded_unattributed_records": excluded_unattributed,
            "path": dest.name,
            "attribution": (
                "exact_run_id" if require_exact_run_id and run_id
                else "exact_run_id" if name == "agent_timing_history.jsonl" and run_id
                else "time_window_only_not_strict_run_attribution"
            ),
        }
    return result


def _read_jsonl(path: Path) -> list[dict]:
    try:
        result = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    result.append(item)
            except ValueError:
                continue
        return result
    except OSError:
        return []


def _numeric(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
        return number if number == number and abs(number) != float("inf") else None
    except (TypeError, ValueError):
        return None


# Read-only API list-price estimates. This is NOT the CodeBuddy plan/invoice price.
# Frozen reference snapshot: Tencent Cloud TokenHub Guangzhou, 2026-10-11.
# Yuan per 1,000,000 tokens: (uncached input, output, cached-read input).
_API_PRICE_CNY_PER_MILLION = {
    "hy4-preview": (("6", "18", "0.3"), None),
    "glm-5.3": (("8", "28", "2"), None),
    "deepseek-v4.1-flash": (("1", "4", "0.02"), ("2", "8", "0.04")),
}
_PRICE_SNAPSHOT_DATE = "2026-10-11"
_PRICE_SOURCE = "https://cloud.tencent.com/product/tokenhub"
_PRICE_DESCRIPTION = "Tencent Cloud TokenHub Guangzhou on-demand API list price; NOT actual CodeBuddy billing"
_MODEL_CANONICAL = {
    "hy4-preview": "hy4-preview",
    "glm-5.3": "glm-5.3",
    "glm-5-3": "glm-5.3",
    "deepseek-v4.1-flash": "deepseek-v4.1-flash",
    "deepseek-flash": "deepseek-v4.1-flash",
}


def _nonnegative_token_count(value: Any) -> int | None:
    """Token counts must be nonnegative integers; never invent missing usage."""
    if isinstance(value, bool):
        return None
    try:
        if value is None or str(value).strip() == "":
            return None
        parsed = int(value)
        if parsed >= 0 and Decimal(str(value)) == parsed:
            return parsed
    except (ValueError, TypeError, ArithmeticError):
        pass
    return None


def _usage_tokens(usage: dict[str, Any], keys: tuple[str, ...]) -> int | None:
    for key in keys:
        if key in usage:
            return _nonnegative_token_count(usage[key])
    return None


def estimate_api_cost_cny(records: list[dict[str, Any]], default_model: str | None = None) -> dict[str, Any]:
    """Estimate the API reference cost for this Run's *archived* CLI usage only.

    Distinct models are priced per record. Peak models show a full off-peak/peak
    range without time-of-day inference. Missing or ambiguous data is marked,
    never silently considered zero cost. No network or model calls.
    """
    low_total = Decimal("0")
    high_total = Decimal("0")
    priced = 0
    cache_observed = 0
    incomplete_reasons: list[str] = []
    models: set[str] = set()
    peak_models: set[str] = set()
    per_million = Decimal("1000000")

    for index, record in enumerate(records, 1):
        name = str(record.get("model_argument") or record.get("model") or default_model or "").strip().lower()
        # Only explicitly matched model identifiers are priced; no fuzzy estimates.
        canonical = _MODEL_CANONICAL.get(name)
        if not canonical:
            incomplete_reasons.append(f"call {index}: unknown model '{name or 'missing'}'")
            continue
        usage = record.get("usage")
        if not isinstance(usage, dict):
            incomplete_reasons.append(f"call {index}: missing usage")
            continue
        input_tokens = _usage_tokens(usage, ("input_tokens", "prompt_tokens", "inputTokens"))
        output_tokens = _usage_tokens(usage, ("output_tokens", "completion_tokens", "outputTokens"))
        if input_tokens is None or output_tokens is None:
            incomplete_reasons.append(f"call {index}: missing/invalid input or output tokens")
            continue

        read_value = next((usage[k] for k in ("cache_read_input_tokens", "cache_read_tokens", "cached_tokens") if k in usage), None)
        cache_read = _nonnegative_token_count(read_value) if read_value is not None else 0
        if cache_read is None or cache_read > input_tokens:
            incomplete_reasons.append(f"call {index}: invalid cache-read token breakdown")
            continue
        # Cache-creation tokens are treated as normal input. When cache-read
        # data is absent, the entire input is conservatively priced at miss rate.
        cache_observed += int(read_value is not None)
        uncached = input_tokens - cache_read
        low, high = _API_PRICE_CNY_PER_MILLION[canonical]

        def compute(rate: tuple[str, str, str]) -> Decimal:
            miss_price, output_price, hit_price = map(Decimal, rate)
            return (uncached * miss_price + cache_read * hit_price + output_tokens * output_price) / per_million

        low_total += compute(low)
        high_total += compute(high or low)
        models.add(canonical)
        if high:
            peak_models.add(canonical)
        priced += 1

    complete = bool(records) and priced == len(records)
    status = "ESTIMATED" if complete else "PARTIAL" if priced else "UNAVAILABLE"
    has_range = bool(peak_models)

    rounded_low = low_total.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    rounded_high = high_total.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP)
    low_value = float(rounded_low) if priced else None
    high_value = float(rounded_high) if priced else None
    if not priced:
        display = None
    elif has_range:
        display = f"¥{rounded_low:.6f}–¥{rounded_high:.6f}"
    else:
        display = f"¥{rounded_low:.6f}"
    if display and not complete:
        display += f" (partial: {priced}/{len(records)} calls)"
    return {
        "status": status,
        "currency": "CNY",
        "estimated_min_cny": low_value,
        "estimated_max_cny": high_value,
        "display": display,
        "price_type": "PEAK_OFFPEAK_RANGE" if has_range else "FIXED" if priced else "UNKNOWN",
        "priced_calls": priced,
        "total_logged_calls": len(records),
        "models_priced": sorted(models),
        "pricing_source": _PRICE_SOURCE,
        "pricing_as_of": _PRICE_SNAPSHOT_DATE,
        "pricing_basis": _PRICE_DESCRIPTION,
        "rate_snapshot_cny_per_million_tokens": {
            name: {
                "off_peak_or_fixed": {
                    "input_uncached": float(_API_PRICE_CNY_PER_MILLION[name][0][0]),
                    "output": float(_API_PRICE_CNY_PER_MILLION[name][0][1]),
                    "cache_hit": float(_API_PRICE_CNY_PER_MILLION[name][0][2]),
                },
                **({"peak": {
                    "input_uncached": float(_API_PRICE_CNY_PER_MILLION[name][1][0]),
                    "output": float(_API_PRICE_CNY_PER_MILLION[name][1][1]),
                    "cache_hit": float(_API_PRICE_CNY_PER_MILLION[name][1][2]),
                }} if _API_PRICE_CNY_PER_MILLION[name][1] is not None else {}),
            }
            for name in sorted(models)
        },
        "cache_read_records_observed": cache_observed,
        "cache_note": "Use CLI cache_read_input_tokens as cached hits where available; otherwise assume all input is uncached. Cache creation is not a cache hit.",
        "coverage_note": "Only logged successful calls with model and token data; failed/unlogged calls are excluded. Peak models span both tariffs; not a clock-time charge.",
        "unpriced_reasons": incomplete_reasons,
    }


def summarize_usage(run_dir: Path, default_model: str | None = None) -> dict[str, Any]:
    records = _read_jsonl(run_dir / "codebuddy_usage_run.jsonl")
    costs = [_numeric(r.get("total_cost_usd")) for r in records]
    known_costs = [x for x in costs if x is not None]
    source_counts = dict(Counter(str(item.get("source") or "Unknown") for item in records))
    tokens = {}
    for key, aliases in {
        "input_tokens": ("input_tokens", "prompt_tokens", "inputTokens"),
        "output_tokens": ("output_tokens", "completion_tokens", "outputTokens"),
    }.items():
        values = []
        for item in records:
            usage = item.get("usage")
            if isinstance(usage, dict):
                value = next((_numeric(usage.get(k)) for k in aliases if _numeric(usage.get(k)) is not None), None)
                if value is not None:
                    values.append(value)
        tokens[key] = int(sum(values)) if values else None
        tokens[key + "_known_records"] = len(values)
    return {
        "recorded_successful_calls": len(records),
        "recorded_calls_by_source": source_counts,
        "cost_usd_known_subtotal": round(sum(known_costs), 8) if known_costs else None,
        "cost_records_known": len(known_costs),
        "cost_is_complete": bool(records) and len(known_costs) == len(records),
        **tokens,
        "estimated_api_cost_cny": estimate_api_cost_cny(records, default_model),
        "note": "Only successfully recorded CLI usage from the attributed Run is counted; failed calls may lack usage.",
    }


def summarize_skill_usage(run_dir: Path) -> dict[str, Any]:
    records = _read_jsonl(run_dir / "skill_usage_run.jsonl")
    confirmed = []
    for item in records:
        if str(item.get("status", "")).upper() == "CONFIRMED":
            name = item.get("skill_name") or item.get("skill")
            if name:
                confirmed.append(str(name))
            for field in ("skill_names", "skills"):
                for name in item.get(field, []) if isinstance(item.get(field), list) else []:
                    confirmed.append(str(name))
    return {"audit_records": len(records), "confirmed_skill_names": sorted(set(confirmed)),
            "status": "CONFIRMED" if confirmed else "UNVERIFIED",
            "note": "Only explicit Skill invocation evidence confirms usage; unverified does not mean unused."}


def summarize_timing(run_dir: Path) -> dict[str, Any]:
    records = _read_jsonl(run_dir / "agent_timing_run.jsonl")
    grouped = defaultdict(lambda: {"attempts": 0, "success": 0, "timeout": 0, "error": 0, "total_attempt_seconds": 0.0})
    for item in records:
        stage = str(item.get("stage") or "Unknown")
        entry = grouped[stage]
        entry["attempts"] += 1
        status = str(item.get("status") or "").upper()
        if status in {"SUCCESS", "TIMEOUT", "ERROR"}:
            entry[status.lower()] += 1
        seconds = _numeric(item.get("duration_seconds"))
        if seconds is not None:
            entry["total_attempt_seconds"] += seconds
    return {"by_stage": {k: {**v, "total_attempt_seconds": round(v["total_attempt_seconds"], 2)} for k, v in grouped.items()},
            "note": "Stage seconds are the sum of logged attempts (including retries), not separate wall-clock phase timings."}


_INDEX_COLS = (
    "record_type", "record_id", "generation_run_id", "evaluation_run_id", "model",
    "generator_prompt_version", "status", "case_source", "requirement_count",
    "initial_case_count", "final_case_count", "initial_coverage_pct", "final_coverage_pct",
    "full_gap_count", "partial_gap_count", "reviewer_final_pass", "repair_rounds",
    "mean_score", "scored_cases", "evaluation_errors", "elapsed_seconds", "known_cost_usd",
    "record_dir", "updated_at",
)


def upsert_index(row: dict[str, Any]) -> None:
    INDEX_PATH.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    if INDEX_PATH.exists():
        try:
            with INDEX_PATH.open("r", encoding="utf-8-sig", newline="") as file:
                rows = list(csv.DictReader(file))
        except (OSError, csv.Error):
            rows = []
    row = {field: row.get(field) for field in _INDEX_COLS}
    row["updated_at"] = now()
    key = (str(row.get("record_type")), str(row.get("record_id")))
    rows = [item for item in rows if (str(item.get("record_type")), str(item.get("record_id"))) != key]
    rows.append(row)
    tmp = INDEX_PATH.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=_INDEX_COLS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(tmp, INDEX_PATH)


def _count_types(cases: list) -> dict[str, int]:
    return dict(Counter(str(getattr(case, "test_type", "") or "Unknown") for case in cases))


def _as_obj(case: Any) -> Any:
    if hasattr(case, "__dict__"):
        return vars(case)
    return str(case)


def save_generation_metrics(run_dir: Path, *, status: str, started_at: str, offsets: dict[str, int],
                            model: str, prompt_version: str, input_file: str, error: str = "",
                            requirement_count: int | None = None, initial_cases: list | None = None,
                            final_cases: list | None = None, generation_plan: dict | None = None,
                            initial_coverage: Any = None, final_coverage: Any = None,
                            review_history: list | None = None, review_result: dict | None = None,
                            repair_rounds: int | None = None, deleted_case_ids: list | None = None,
                            manual_case_ids: list | None = None,
                            quality_reports: list | None = None) -> dict[str, Any]:
    run_dir = Path(run_dir)
    run_id = run_dir.name
    logs = capture_run_logs(run_dir, offsets, started_at, run_id=run_id,
                            require_exact_run_id=True)
    initial_cases = list(initial_cases or [])
    final_cases = list(final_cases or [])
    plan = generation_plan or read_json(run_dir / "generation_plan.json", {}) or {}
    gaps = plan.get("requirement_gaps", [])
    if not isinstance(gaps, list):
        gaps = []
    full_gap = len({str(x.get("requirement_id")) for x in gaps if isinstance(x, dict) and str(x.get("gap_scope", "")).lower() == "full"})
    partial_gap = len({str(x.get("requirement_id")) for x in gaps if isinstance(x, dict) and str(x.get("gap_scope", "")).lower() == "partial"})
    orig = {str(getattr(c, "test_case_id", "")): _as_obj(c) for c in initial_cases}
    fin = {str(getattr(c, "test_case_id", "")): _as_obj(c) for c in final_cases}
    changed = sum(1 for case_id in orig.keys() & fin.keys() if orig[case_id] != fin[case_id])
    review_history = list(review_history or [])
    review_result = review_result or {}
    usage = summarize_usage(run_dir, default_model=model)
    t_start = _ts(started_at)
    elapsed = (datetime.now().astimezone() - t_start).total_seconds() if t_start else None
    metrics = {
        "record_type": "generation", "run_id": run_id, "saved_at": now(),
        "status": status, "error": error or None,
        "model": model or None, "generator_prompt_version": prompt_version,
        "input_file_name": Path(input_file).name, "input_sha256": digest_file(input_file),
        "requirement_count": requirement_count,
        "initial_case_count": len(initial_cases) if status == "COMPLETED" else (len(initial_cases) or None),
        "final_case_count": len(final_cases) if status == "COMPLETED" else (len(final_cases) or None),
        "initial_type_distribution": _count_types(initial_cases),
        "final_type_distribution": _count_types(final_cases),
        "initial_coverage_pct": initial_coverage,
        "final_coverage_pct": final_coverage,
        "coverage_note": "Existing CoverageAnalyzer coverage_rate; may include Full Gaps in denominator.",
        "full_gap_count": full_gap, "partial_gap_count": partial_gap,
        "gap_classification_source": "generation_plan.requirement_gaps.gap_scope",
        "review_attempts": len(review_history),
        "reviewer_first_pass": review_history[0].get("final_passed") if review_history else None,
        "reviewer_final_pass": review_result.get("passed") if review_result else None,
        "reviewer_final_issue_count": len(review_result.get("issues", [])) if isinstance(review_result.get("issues"), list) else None,
        "repair_rounds": repair_rounds, "observed_changed_case_count": changed,
        "deleted_case_count": len(deleted_case_ids or []), "manual_review_case_count": len(manual_case_ids or []),
        "python_quality_fail_count": sum(1 for r in quality_reports or [] if isinstance(r, dict) and not r.get("passed", False)),
        "generation_failed_leaf_count": plan.get("failed_leaf_count"),
        "generation_batch_attempts": plan.get("generation_batch_attempt_count") or plan.get("batch_attempt_count"),
        "wall_elapsed_seconds": round(elapsed, 2) if elapsed is not None else None,
        "usage": usage, "skills": summarize_skill_usage(run_dir),
        "stage_timings": summarize_timing(run_dir), "log_capture": logs,
        "evaluation_status": "PENDING_SEPARATE_EVALUATION",
    }
    previous = read_json(run_dir / "generation_metrics.json", {}) or {}
    if "ui_elapsed_seconds" in previous:
        metrics["ui_elapsed_seconds"] = previous["ui_elapsed_seconds"]
    save_json(run_dir / "generation_metrics.json", metrics)
    upsert_index({
        "record_type": "generation", "record_id": run_id, "generation_run_id": run_id,
        "model": model, "generator_prompt_version": prompt_version, "status": status,
        "requirement_count": requirement_count,
        "initial_case_count": metrics["initial_case_count"], "final_case_count": metrics["final_case_count"],
        "initial_coverage_pct": initial_coverage, "final_coverage_pct": final_coverage,
        "full_gap_count": full_gap, "partial_gap_count": partial_gap,
        "reviewer_final_pass": metrics["reviewer_final_pass"], "repair_rounds": repair_rounds,
        "elapsed_seconds": metrics.get("ui_elapsed_seconds") or metrics["wall_elapsed_seconds"],
        "known_cost_usd": usage["cost_usd_known_subtotal"], "record_dir": str(run_dir),
    })
    return metrics


def save_evaluation_metrics(run_dir: Path, *, status: str, started_at: str, offsets: dict[str, int],
                            model: str, generation_run_id: str | None, case_source: str,
                            gap_status_map: dict | None, results: list | None = None,
                            error: str = "", rules_path: str | Path = "src/evaluation/evaluation_rules.json",
                            source_provenance: dict | None = None) -> dict[str, Any]:
    run_dir = Path(run_dir)
    logs = capture_run_logs(run_dir, offsets, started_at,
                            run_id=run_dir.name, require_exact_run_id=True)
    records = results
    if records is None:
        records = read_json(run_dir / "evaluation_results.json", []) or []
    records = records if isinstance(records, list) else []
    scored = [r for r in records if isinstance(r, dict) and str(r.get("score_status", "")).upper() == "SCORED"
              and not r.get("error") and _numeric(r.get("total_score")) is not None]
    # Legacy scored entries can omit score_status, but only with a valid percentage.
    scored.extend(r for r in records if isinstance(r, dict) and not r.get("score_status") and not r.get("error")
                  and _numeric(r.get("percentage")) is not None and r not in scored)
    scored_scores = [_numeric(r.get("total_score")) for r in scored]
    means = {}
    dimensions = defaultdict(list)
    by_req = defaultdict(list)
    for entry in scored:
        score = _numeric(entry.get("total_score"))
        if score is None:
            continue
        for req in entry.get("requirement_ids", []) if isinstance(entry.get("requirement_ids"), list) else []:
            by_req[str(req)].append(score)
        for d in entry.get("dimensions", []) if isinstance(entry.get("dimensions"), list) else []:
            if isinstance(d, dict):
                value = _numeric(d.get("score"))
                if value is not None:
                    dimensions[str(d.get("name") or "")].append(value)
    for name, vals in dimensions.items():
        if name:
            means[name] = round(sum(vals) / len(vals), 3)
    usage = summarize_usage(run_dir, default_model=model)
    source_run_id = str(generation_run_id or "").strip() or None
    provenance = dict(source_provenance or {})
    source_verified = bool(
        provenance.get("source_run_id_verified")
        and source_run_id
        and provenance.get("generation_run_id") == source_run_id
    )
    config = (read_json(PROJECT_ROOT / "data/output/runs" / str(source_run_id) / "experiment_config.json", {})
              if source_verified else {}) or {}
    source_verified = bool(source_verified and config)
    elapsed = (datetime.now().astimezone() - _ts(started_at)).total_seconds() if _ts(started_at) else None
    gaps = {str(k): str(v).upper() for k, v in (gap_status_map or {}).items()}
    meta = read_json(run_dir / "evaluation_run_metadata.json", {}) or {}
    source_rules = Path(rules_path)
    if not source_rules.is_absolute():
        source_rules = PROJECT_ROOT / source_rules
    rubric_file = run_dir / "evaluation_rules_snapshot.json"
    if source_rules.exists() and not rubric_file.exists():
        # Preserve the effective rubric input for this particular scoring Run.
        try:
            rubric_file.write_bytes(source_rules.read_bytes())
        except OSError:
            pass
    rubric_versions = sorted({str(r.get("evaluation_rubric_version")) for r in scored if r.get("evaluation_rubric_version")})
    metrics = {
        "record_type": "evaluation", "evaluation_run_id": run_dir.name,
        "generation_run_id": source_run_id, "source_run_id_verified": source_verified,
        "source_verification_method": provenance.get("verification_method", "NOT_VERIFIED"),
        "source_case_variant": provenance.get("source_case_variant"),
        "source_input_sha256": provenance.get("input_sha256"),
        "source_provenance_status": provenance.get("status", "NOT_VERIFIED"),
        "saved_at": now(), "status": status, "error": error or None,
        "model": model, "generation_model": config.get("model"),
        "generator_prompt_version": config.get("generator_prompt_version"),
        "case_source": case_source, "total_cases": len(records) if records else meta.get("total_cases"),
        "scored_cases": len(scored),
        "na_full_gap_cases": sum(1 for r in records if isinstance(r, dict) and str(r.get("gap_type", "")).upper() == "FULL"),
        "evaluation_errors": sum(1 for r in records if isinstance(r, dict) and r.get("error")),
        "mean_score": round(sum(scored_scores) / len(scored_scores), 3) if scored_scores else None,
        "requirement_macro_average": round(sum(sum(v)/len(v) for v in by_req.values()) / len(by_req), 3) if by_req else None,
        "dimension_means": means, "rubric_versions": rubric_versions,
        "rubric_snapshot_sha256": digest_file(rubric_file),
        "scoring_code_fingerprints": {name: digest_file(PROJECT_ROOT / name) for name in (
            "src/evaluation/uat_scoring.py", "src/evaluation/scoring_models.py", "evaluation_app.py")},
        "gap_status_counts": dict(Counter(gaps.values())),
        "wall_elapsed_seconds": round(elapsed, 2) if elapsed is not None else None,
        "usage": usage, "skills": summarize_skill_usage(run_dir), "log_capture": logs,
        "usage_attribution": "exact_evaluation_run_id_only",
        "scope_note": "Quality mean includes only SCORED cases. Full Gap N/A, unscored and ERROR are excluded.",
    }
    save_json(run_dir / "evaluation_metrics.json", metrics)
    upsert_index({
        "record_type": "evaluation", "record_id": run_dir.name,
        "generation_run_id": source_run_id, "evaluation_run_id": run_dir.name,
        "model": model, "generator_prompt_version": metrics["generator_prompt_version"],
        "status": status, "case_source": case_source,
        "full_gap_count": sum(1 for v in gaps.values() if v == "FULL"),
        "partial_gap_count": sum(1 for v in gaps.values() if v == "PARTIAL"),
        "mean_score": metrics["mean_score"], "scored_cases": len(scored),
        "evaluation_errors": metrics["evaluation_errors"],
        "elapsed_seconds": metrics["wall_elapsed_seconds"],
        "known_cost_usd": usage["cost_usd_known_subtotal"], "record_dir": str(run_dir),
    })
    return metrics


def record_ui_run(*, run_id: str, lines: list[str], elapsed_seconds: float, status: str, input_file_name: str) -> None:
    run_dir = PROJECT_ROOT / "data/output/runs" / str(run_id)
    if not run_dir.is_dir():
        return
    (run_dir / "pipeline_stdout.log").write_text("\n".join(str(line) for line in lines) + "\n", encoding="utf-8")
    save_json(run_dir / "run_ui_metadata.json", {
        "run_id": run_id, "saved_at": now(), "status": status,
        "input_file_name": input_file_name,
        "ui_elapsed_seconds": round(elapsed_seconds, 2),
    })
    metrics_path = run_dir / "generation_metrics.json"
    metrics = read_json(metrics_path, {}) or {}
    if metrics:
        metrics["ui_elapsed_seconds"] = round(elapsed_seconds, 2)
        save_json(metrics_path, metrics)
        upsert_index({
            "record_type": "generation", "record_id": run_id, "generation_run_id": run_id,
            "model": metrics.get("model"), "generator_prompt_version": metrics.get("generator_prompt_version"),
            "status": metrics.get("status"), "requirement_count": metrics.get("requirement_count"),
            "initial_case_count": metrics.get("initial_case_count"), "final_case_count": metrics.get("final_case_count"),
            "initial_coverage_pct": metrics.get("initial_coverage_pct"), "final_coverage_pct": metrics.get("final_coverage_pct"),
            "full_gap_count": metrics.get("full_gap_count"), "partial_gap_count": metrics.get("partial_gap_count"),
            "reviewer_final_pass": metrics.get("reviewer_final_pass"), "repair_rounds": metrics.get("repair_rounds"),
            "elapsed_seconds": round(elapsed_seconds, 2),
            "known_cost_usd": (metrics.get("usage") or {}).get("cost_usd_known_subtotal"),
            "record_dir": str(run_dir),
        })
