"""Original app.py runtime estimator (no Streamlit).

Extracted verbatim so the V2 workbench can show the same estimate as the
Streamlit page.  The timing history file is the existing one.
"""
from __future__ import annotations

import json
import statistics
from datetime import datetime
from pathlib import Path

from . import paths

PROJECT_ROOT = paths.PROJECT_ROOT
RUNS_DIR = paths.RUNS_DIR
RUN_TIMING_HISTORY_FILE = paths.OUTPUT_DIR / "run_timing_history.jsonl"
RUNTIME_ESTIMATION_PROFILE_VERSION = "2026-10-prompt-aware-resilient-v5"
RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES = 2
SELECTIVE_REPAIR_BATCH_SIZE = 5
RUNTIME_RANGE_FACTORS = {
    "stage_history": (0.85, 1.35),
    "complexity_stage_history": (0.85, 1.45),
    "profile_total_history": (0.85, 1.50),
    "complexity_adjusted_fallback": (0.80, 1.75),
    "legacy_total_history": (0.80, 1.70),
}


def _format_duration(
    seconds
):
    """
    把秒数格式化为：
    - 45 秒
    - 03:12
    - 01:05:20
    """

    if seconds is None:
        return "—"

    try:
        total_seconds = max(
            0,
            int(round(float(seconds)))
        )
    except (TypeError, ValueError):
        return "—"

    hours, remainder = divmod(
        total_seconds,
        3600
    )

    minutes, secs = divmod(
        remainder,
        60
    )

    if hours > 0:
        return (
            f"{hours:02d}:"
            f"{minutes:02d}:"
            f"{secs:02d}"
        )

    return (
        f"{minutes:02d}:"
        f"{secs:02d}"
    )


def _load_timing_history():
    """
    读取历史运行时间。

    每行格式：
    {
        "run_id": "...",
        "requirement_count": 8,
        "elapsed_seconds": 420.5,
        "success": true,
        "source": "live" | "existing_run"
    }
    """

    if not RUN_TIMING_HISTORY_FILE.exists():
        return []

    records = []

    try:
        with RUN_TIMING_HISTORY_FILE.open(
            "r",
            encoding="utf-8"
        ) as file:

            for line in file:

                line = line.strip()

                if not line:
                    continue

                try:
                    item = json.loads(
                        line
                    )
                except json.JSONDecodeError:
                    continue

                if not isinstance(
                    item,
                    dict
                ):
                    continue

                records.append(
                    item
                )

    except OSError:
        return []

    return records


def _infer_requirement_count_from_final_excel(
    excel_path
):
    """
    从已有 UAT_Final.xlsx 中统计唯一 Requirement ID。

    用于把之前已经完成的运行自动变成时间估算基线，
    不要求用户手工输入“8 条用了几分钟”。
    """

    excel_path = Path(
        excel_path
    )

    if not excel_path.exists():
        return 0

    workbook = load_workbook(
        excel_path,
        read_only=True,
        data_only=True
    )

    try:

        for worksheet in workbook.worksheets:

            if worksheet.max_row < 2:
                continue

            rows = worksheet.iter_rows(
                values_only=True
            )

            try:
                headers = next(
                    rows
                )
            except StopIteration:
                continue

            normalized_headers = [
                (
                    str(value).strip().lower()
                    if value is not None
                    else ""
                )
                for value in headers
            ]

            aliases = {
                "requirement id",
                "requirement_id",
                "关联需求",
                "related requirement",
            }

            requirement_column_index = None

            for index, header in enumerate(
                normalized_headers
            ):

                if header in aliases:
                    requirement_column_index = index
                    break

            if requirement_column_index is None:
                continue

            requirement_ids = set()

            for row in rows:

                if (
                    requirement_column_index
                    >= len(row)
                ):
                    continue

                value = row[
                    requirement_column_index
                ]

                requirement_id = (
                    str(value).strip()
                    if value is not None
                    else ""
                )

                if requirement_id:
                    requirement_ids.add(
                        requirement_id
                    )

            if requirement_ids:
                return len(
                    requirement_ids
                )

    finally:
        workbook.close()

    return 0


def _positive_float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None

    return number if number > 0 else None


def _positive_int(value):
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None

    return number if number > 0 else None


def _median_or_none(values):
    cleaned = [
        float(value)
        for value in values
        if _positive_float(value) is not None
    ]

    if not cleaned:
        return None

    return float(statistics.median(cleaned))


def _format_duration_range(
    lower_seconds,
    upper_seconds
):
    """格式化为 08:30 - 14:00。"""

    if (
        _positive_float(lower_seconds) is None
        or
        _positive_float(upper_seconds) is None
    ):
        return "—"

    lower = min(
        float(lower_seconds),
        float(upper_seconds)
    )

    upper = max(
        float(lower_seconds),
        float(upper_seconds)
    )

    return (
        f"{_format_duration(lower)}"
        " - "
        f"{_format_duration(upper)}"
    )


def _estimate_total_runtime_legacy(
    requirement_count,
    successful_records
):
    """旧版总耗时估算，作为没有 Stage 历史时的兼容兜底。"""

    same_count_records = [
        record
        for record in successful_records
        if record["requirement_count"] == requirement_count
    ]

    if same_count_records:
        recent_same_count = same_count_records[-5:]
        estimate = statistics.median([
            record["elapsed_seconds"]
            for record in recent_same_count
        ])

        return (
            float(estimate),
            (
                f"按最近 {len(recent_same_count)} 次 "
                f"{requirement_count} 条 Requirement "
                "成功运行的总耗时中位数估算"
            )
        )

    nearest = min(
        successful_records,
        key=lambda record: abs(
            record["requirement_count"] - requirement_count
        )
    )

    estimate = (
        nearest["elapsed_seconds"]
        * requirement_count
        / nearest["requirement_count"]
    )

    return (
        float(estimate),
        (
            "按最近邻总耗时估算："
            f"{nearest['requirement_count']} 条 Requirement "
            f"实际 {_format_duration(nearest['elapsed_seconds'])}"
        )
    )


def _runtime_complexity_adjustment(
    requirement_count,
    complexity_units=None,
    initial_batch_count=None,
    generation_batch_attempts=None,
    generation_split_count=None,
    generator_timeout_retry_count=None,
    baseline_complexity_density=1.0,
    baseline_batch_count=1.0,
):
    """
    把新版 Adaptive Generation 的真实工作量加入总耗时估算。

    只影响网页时间预测，不改变 Pipeline、Timeout、Batch、Reviewer
    或任何生成逻辑。

    调整依据：
    - complexity_units / Requirement 数量；
    - 初始 Batch 数；
    - 运行中实际 Batch Attempt；
    - Recursive Split 次数；
    - Generator Timeout Recovery 次数。

    历史样本已有 complexity / batch 信息时，使用相对历史基线，
    避免重复放大；旧历史没有这些字段时，以 1.0 作为保守基线。
    """

    try:
        req_count = max(
            1,
            int(requirement_count or 1)
        )
    except (TypeError, ValueError):
        req_count = 1

    complexity_value = _positive_int(
        complexity_units
    )

    batch_count = _positive_int(
        initial_batch_count
    ) or 1

    batch_attempts = _positive_int(
        generation_batch_attempts
    ) or batch_count

    split_count = max(
        0,
        int(generation_split_count or 0)
    )

    timeout_retries = max(
        0,
        int(generator_timeout_retry_count or 0)
    )

    if complexity_value is not None:
        complexity_density = max(
            1.0,
            complexity_value / req_count
        )
    else:
        complexity_density = 1.0

    baseline_density = max(
        1.0,
        float(
            baseline_complexity_density
            or 1.0
        )
    )

    relative_density = max(
        1.0,
        complexity_density
        / baseline_density
    )

    baseline_batches = max(
        1.0,
        float(
            baseline_batch_count
            or 1.0
        )
    )

    relative_batches = max(
        1.0,
        batch_count
        / baseline_batches
    )

    # Complexity 主要增加 Generator 工作量；Batch 增加顺序调用开销。
    complexity_factor = 1.0 + min(
        1.40,
        max(
            0.0,
            relative_density - 1.0
        ) * 0.35
    )

    batch_factor = 1.0 + min(
        0.45,
        max(
            0.0,
            relative_batches - 1.0
        ) * 0.10
    )

    extra_batch_attempts = max(
        0,
        batch_attempts - batch_count
    )

    recovery_factor = 1.0 + min(
        0.75,
        (
            extra_batch_attempts * 0.07
            + split_count * 0.10
            + timeout_retries * 0.12
        )
    )

    generator_factor = min(
        2.75,
        complexity_factor
        * batch_factor
        * recovery_factor
    )

    # 总耗时不全部由 Generator 构成，因此只把 Generator 增量的
    # 一部分传播到总耗时中心值。
    total_factor = 1.0 + (
        generator_factor - 1.0
    ) * 0.55

    has_adaptive_signal = bool(
        complexity_value is not None
        or batch_count > 1
        or batch_attempts > batch_count
        or split_count > 0
        or timeout_retries > 0
    )

    detail = (
        f"Complexity Units={complexity_value or req_count}"
        f"（density={complexity_density:.2f}）"
        f"，Initial Batches={batch_count}"
        f"，Batch Attempts={batch_attempts}"
        f"，Recursive Splits={split_count}"
        f"，Generator Timeout Recovery={timeout_retries}"
    )

    return {
        "generator_factor": float(generator_factor),
        "total_factor": float(total_factor),
        "has_adaptive_signal": has_adaptive_signal,
        "detail": detail,
    }


def _estimate_total_runtime(
    requirement_count,
    test_case_count=None,
    review_attempts=None,
    rewrite_count=None,
    repair_batch_count=None,
    complexity_units=None,
    complexity_level=None,
    initial_batch_count=None,
    generation_batch_attempts=None,
    generation_split_count=None,
    generator_timeout_retry_count=None,
):
    """
    返回：
        estimate_seconds,
        estimate_basis,
        estimate_mode

    预测模式：
    - stage_history:
        当前 Timing Profile 已有足够 Stage 样本。
    - profile_total_history:
        当前 Profile Stage 样本不足，但已有同 Profile 总耗时历史。
    - legacy_total_history:
        当前 Profile 历史不足，使用旧历史总耗时保守兜底。

    Stage 模型：
    - Requirement Extraction：按 Requirement Count
    - Generator：Requirement Count + Complexity Units + Adaptive Batch / Split
    - Reviewer：按 Test Case Count × Review Attempt
    - Selective Repair：优先按 Repair Batch Count（每批最多 5 条 Rewrite）
    - Other：Python Quality / Coverage / Traceability / Excel 等固定开销
    """

    try:
        requirement_count = int(
            requirement_count
        )
    except (TypeError, ValueError):
        return None, "", "legacy_total_history"

    if requirement_count <= 0:
        return None, "", "legacy_total_history"

    pass  # UI timing bootstrap omitted in headless service
    successful_records = []

    for record in _load_timing_history():
        if not bool(
            record.get(
                "success",
                False
            )
        ):
            continue

        count = _positive_int(
            record.get(
                "requirement_count"
            )
        )

        elapsed = _positive_float(
            record.get(
                "elapsed_seconds"
            )
        )

        if (
            count is None
            or elapsed is None
        ):
            continue

        successful_records.append({
            **record,
            "requirement_count": count,
            "elapsed_seconds": elapsed,
        })

    if not successful_records:
        return None, "", "legacy_total_history"

    current_profile_records = [
        record
        for record in successful_records
        if str(
            record.get(
                "timing_profile_version",
                ""
            )
        ).strip()
        == RUNTIME_ESTIMATION_PROFILE_VERSION
    ]

    current_profile_same_count = [
        record
        for record in current_profile_records
        if record["requirement_count"] == requirement_count
    ]

    stage_records = [
        record
        for record in current_profile_records
        if isinstance(
            record.get(
                "stage_seconds"
            ),
            dict
        )
        and any(
            _positive_float(value) is not None
            for value in record.get(
                "stage_seconds",
                {}
            ).values()
        )
    ]

    recent_stage_records = (
        stage_records[-12:]
    )

    extraction_rates = []
    generator_rates = []
    case_per_requirement = []
    reviewer_rates = []
    repair_rates = []
    repair_batch_rates = []
    other_seconds_samples = []
    review_attempt_samples = []
    rewrite_rate_samples = []

    for record in recent_stage_records:
        req_count = _positive_int(
            record.get(
                "requirement_count"
            )
        )

        stages = record.get(
            "stage_seconds",
            {}
        )

        if req_count is None:
            continue

        extraction_seconds = (
            _positive_float(
                stages.get(
                    "requirement_extraction"
                )
            )
        )

        generator_seconds = (
            _positive_float(
                stages.get(
                    "generator"
                )
            )
        )

        if extraction_seconds is not None:
            extraction_rates.append(
                extraction_seconds
                / req_count
            )

        if generator_seconds is not None:
            generator_rates.append(
                generator_seconds
                / req_count
            )

        historical_case_count = (
            _positive_int(
                record.get(
                    "initial_test_case_count"
                )
            )
        )

        if historical_case_count is not None:
            case_per_requirement.append(
                historical_case_count
                / req_count
            )

        historical_review_attempts = (
            _positive_int(
                record.get(
                    "review_attempts"
                )
            )
            or 1
        )

        review_attempt_samples.append(
            historical_review_attempts
        )

        reviewer_seconds = (
            _positive_float(
                stages.get(
                    "reviewer"
                )
            )
        )

        if (
            reviewer_seconds is not None
            and historical_case_count is not None
        ):
            historical_reviewer_workload = (
                _positive_int(
                    record.get(
                        "reviewer_workload_count"
                    )
                )
                or (
                    historical_case_count
                    * historical_review_attempts
                )
            )

            reviewer_rates.append(
                reviewer_seconds
                / historical_reviewer_workload
            )

        historical_rewrite_count = max(
            0,
            int(
                record.get(
                    "rewrite_count",
                    0
                )
                or 0
            )
        )

        if historical_case_count is not None:
            rewrite_rate_samples.append(
                historical_rewrite_count
                / historical_case_count
            )

        repair_seconds = (
            _positive_float(
                stages.get(
                    "selective_repair"
                )
            )
        )

        if (
            repair_seconds is not None
            and historical_rewrite_count > 0
        ):
            # 兼容旧历史：仍保留 per-rewrite rate。
            repair_rates.append(
                repair_seconds
                / historical_rewrite_count
            )

            historical_repair_batch_count = max(
                1,
                int(
                    record.get(
                        "repair_batch_count",
                        0
                    )
                    or (
                        historical_rewrite_count
                        + SELECTIVE_REPAIR_BATCH_SIZE
                        - 1
                    )
                    // SELECTIVE_REPAIR_BATCH_SIZE
                )
            )

            repair_batch_rates.append(
                repair_seconds
                / historical_repair_batch_count
            )

        other_seconds = (
            _positive_float(
                stages.get(
                    "other"
                )
            )
        )

        if other_seconds is not None:
            other_seconds_samples.append(
                other_seconds
            )

    extraction_rate = (
        _median_or_none(
            extraction_rates
        )
    )

    generator_rate = (
        _median_or_none(
            generator_rates
        )
    )

    reviewer_rate = (
        _median_or_none(
            reviewer_rates
        )
    )

    repair_rate = (
        _median_or_none(
            repair_rates
        )
    )

    repair_batch_rate = (
        _median_or_none(
            repair_batch_rates
        )
    )

    other_estimate = (
        _median_or_none(
            other_seconds_samples
        )
        or 0.0
    )

    # -----------------------------------------------------
    # 当前 Profile 的关键 Stage 样本不足时：
    # 1) 优先使用同 Profile、同 Requirement 数的总耗时；
    # 2) 否则才使用旧历史 / 最近邻总耗时。
    # -----------------------------------------------------
    enough_stage_samples = (
        len(extraction_rates)
        >= RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES
        and
        len(generator_rates)
        >= RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES
        and
        len(reviewer_rates)
        >= RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES
    )

    if not enough_stage_samples:
        if current_profile_same_count:
            recent_same_count = (
                current_profile_same_count[-5:]
            )

            estimate = statistics.median([
                record[
                    "elapsed_seconds"
                ]
                for record
                in recent_same_count
            ])

            basis = (
                f"Timing Profile={RUNTIME_ESTIMATION_PROFILE_VERSION}；"
                f"当前 Profile 的 Stage 样本不足 "
                f"(Extraction={len(extraction_rates)}, "
                f"Generator={len(generator_rates)}, "
                f"Reviewer={len(reviewer_rates)}；"
                f"启用阈值={RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES})，"
                f"暂按最近 {len(recent_same_count)} 次同 Profile、"
                f"同为 {requirement_count} 条 Requirement 的"
                "成功总耗时中位数估算"
            )

            historical_densities = [
                (
                    float(record.get("complexity_units"))
                    / max(
                        1,
                        int(record["requirement_count"])
                    )
                )
                for record in recent_same_count
                if _positive_float(
                    record.get("complexity_units")
                ) is not None
            ]

            historical_batches = [
                int(record.get("initial_batch_count"))
                for record in recent_same_count
                if _positive_int(
                    record.get("initial_batch_count")
                ) is not None
            ]

            adaptive = _runtime_complexity_adjustment(
                requirement_count=requirement_count,
                complexity_units=complexity_units,
                initial_batch_count=initial_batch_count,
                generation_batch_attempts=(
                    generation_batch_attempts
                ),
                generation_split_count=(
                    generation_split_count
                ),
                generator_timeout_retry_count=(
                    generator_timeout_retry_count
                ),
                baseline_complexity_density=(
                    _median_or_none(
                        historical_densities
                    )
                    or 1.0
                ),
                baseline_batch_count=(
                    _median_or_none(
                        historical_batches
                    )
                    or 1.0
                ),
            )

            estimate = (
                float(estimate)
                * adaptive["total_factor"]
            )

            if adaptive["has_adaptive_signal"]:
                basis += (
                    "；再按当前 Complexity-aware Adaptive Generation "
                    + adaptive["detail"]
                    + f" 调整总耗时中心值×{adaptive['total_factor']:.2f}"
                )

            return (
                float(estimate),
                basis,
                (
                    "complexity_adjusted_fallback"
                    if adaptive["has_adaptive_signal"]
                    else "profile_total_history"
                )
            )

        legacy_estimate, legacy_basis = (
            _estimate_total_runtime_legacy(
                requirement_count=(
                    requirement_count
                ),
                successful_records=(
                    successful_records
                )
            )
        )

        basis = (
            f"Timing Profile={RUNTIME_ESTIMATION_PROFILE_VERSION}；"
            f"当前 Profile 的 Stage 样本不足 "
            f"(Extraction={len(extraction_rates)}, "
            f"Generator={len(generator_rates)}, "
            f"Reviewer={len(reviewer_rates)}；"
            f"启用阈值={RUNTIME_ESTIMATION_MIN_STAGE_SAMPLES})，"
            "暂使用旧历史作为保守总耗时基线："
            + legacy_basis
        )

        adaptive = _runtime_complexity_adjustment(
            requirement_count=requirement_count,
            complexity_units=complexity_units,
            initial_batch_count=initial_batch_count,
            generation_batch_attempts=(
                generation_batch_attempts
            ),
            generation_split_count=(
                generation_split_count
            ),
            generator_timeout_retry_count=(
                generator_timeout_retry_count
            ),
            baseline_complexity_density=1.0,
            baseline_batch_count=1.0,
        )

        adjusted_legacy_estimate = (
            float(legacy_estimate)
            * adaptive["total_factor"]
        )

        if adaptive["has_adaptive_signal"]:
            basis += (
                "；旧历史只作为基础耗时，当前再按 "
                "Complexity-aware Adaptive Generation "
                + adaptive["detail"]
                + f" 调整总耗时中心值×{adaptive['total_factor']:.2f}"
            )

        return (
            adjusted_legacy_estimate,
            basis,
            (
                "complexity_adjusted_fallback"
                if adaptive["has_adaptive_signal"]
                else "legacy_total_history"
            )
        )

    if (
        test_case_count is None
        or int(
            test_case_count
            or 0
        ) <= 0
    ):
        cases_per_req = (
            _median_or_none(
                case_per_requirement
            )
        )

        if cases_per_req is not None:
            estimated_case_count = max(
                1,
                int(
                    round(
                        cases_per_req
                        * requirement_count
                    )
                )
            )
        else:
            estimated_case_count = (
                requirement_count
            )
    else:
        estimated_case_count = int(
            test_case_count
        )

    if (
        review_attempts is None
        or int(
            review_attempts
            or 0
        ) <= 0
    ):
        estimated_review_attempts = max(
            1,
            int(
                round(
                    _median_or_none(
                        review_attempt_samples
                    )
                    or 1
                )
            )
        )
    else:
        estimated_review_attempts = int(
            review_attempts
        )

    if rewrite_count is None:
        rewrite_rate = (
            _median_or_none(
                rewrite_rate_samples
            )
            or 0.0
        )

        estimated_rewrite_count = max(
            0,
            int(
                round(
                    rewrite_rate
                    * estimated_case_count
                )
            )
        )
    else:
        estimated_rewrite_count = max(
            0,
            int(
                rewrite_count
                or 0
            )
        )

    if repair_batch_count is None:
        estimated_repair_batch_count = (
            (
                estimated_rewrite_count
                + SELECTIVE_REPAIR_BATCH_SIZE
                - 1
            )
            // SELECTIVE_REPAIR_BATCH_SIZE
            if estimated_rewrite_count > 0
            else 0
        )
    else:
        estimated_repair_batch_count = max(
            0,
            int(
                repair_batch_count
                or 0
            )
        )

    extraction_estimate = (
        extraction_rate
        * requirement_count
    )

    historical_complexity_densities = [
        (
            float(record.get("complexity_units"))
            / max(
                1,
                int(record["requirement_count"])
            )
        )
        for record in recent_stage_records
        if (
            _positive_float(
                record.get("complexity_units")
            ) is not None
            and _positive_int(
                record.get("requirement_count")
            ) is not None
        )
    ]

    historical_initial_batches = [
        int(record.get("initial_batch_count"))
        for record in recent_stage_records
        if _positive_int(
            record.get("initial_batch_count")
        ) is not None
    ]

    adaptive = _runtime_complexity_adjustment(
        requirement_count=requirement_count,
        complexity_units=complexity_units,
        initial_batch_count=initial_batch_count,
        generation_batch_attempts=(
            generation_batch_attempts
        ),
        generation_split_count=(
            generation_split_count
        ),
        generator_timeout_retry_count=(
            generator_timeout_retry_count
        ),
        baseline_complexity_density=(
            _median_or_none(
                historical_complexity_densities
            )
            or 1.0
        ),
        baseline_batch_count=(
            _median_or_none(
                historical_initial_batches
            )
            or 1.0
        ),
    )

    generator_estimate = (
        generator_rate
        * requirement_count
        * adaptive["generator_factor"]
    )

    estimated_delta_changed_count = min(
        estimated_case_count,
        max(
            1,
            estimated_rewrite_count
        )
    )

    estimated_delta_workload = max(
        1,
        estimated_delta_changed_count
        + (
            max(
                0,
                estimated_case_count
                - estimated_delta_changed_count
            )
            + 4
        )
        // 5
    )

    estimated_reviewer_workload = (
        estimated_case_count
        + max(
            0,
            estimated_review_attempts - 1
        )
        * estimated_delta_workload
    )

    reviewer_estimate = (
        reviewer_rate
        * estimated_reviewer_workload
    )

    repair_estimate = 0.0

    if (
        repair_batch_rate is not None
        and estimated_repair_batch_count > 0
    ):
        repair_estimate = (
            repair_batch_rate
            * estimated_repair_batch_count
        )
    elif (
        repair_rate is not None
        and estimated_rewrite_count > 0
    ):
        # 兼容还没有 Batch Repair 历史的情况。
        repair_estimate = (
            repair_rate
            * estimated_rewrite_count
        )

    estimate = (
        extraction_estimate
        + generator_estimate
        + reviewer_estimate
        + repair_estimate
        + other_estimate
    )

    basis = (
        f"Timing Profile={RUNTIME_ESTIMATION_PROFILE_VERSION}；"
        "按当前 Profile Stage 历史估算："
        f"Requirement Extraction≈{_format_duration(extraction_estimate)}，"
        f"Generator≈{_format_duration(generator_estimate)}，"
        f"Reviewer≈{_format_duration(reviewer_estimate)} "
        f"(Full={estimated_case_count} workload，"
        f"Review Attempts={estimated_review_attempts}，"
        f"Delta≈{estimated_delta_workload} workload/attempt)，"
        f"Selective Repair≈{_format_duration(repair_estimate)} "
        f"({estimated_rewrite_count} Rewrite / "
        f"{estimated_repair_batch_count} Batch)，"
        f"Other≈{_format_duration(other_estimate)}；"
        f"Stage 样本：Extraction={len(extraction_rates)}，"
        f"Generator={len(generator_rates)}，"
        f"Reviewer={len(reviewer_rates)}"
    )

    if adaptive["has_adaptive_signal"]:
        complexity_label = str(
            complexity_level
            or "UNKNOWN"
        ).strip()

        basis += (
            "；当前 Adaptive Generator："
            f"Complexity={complexity_label}，"
            + adaptive["detail"]
            + f"，Generator Stage 调整×{adaptive['generator_factor']:.2f}"
        )

    return (
        float(estimate),
        basis,
        (
            "complexity_stage_history"
            if adaptive["has_adaptive_signal"]
            else "stage_history"
        )
    )


__all__ = ['_estimate_total_runtime', '_estimate_total_runtime_legacy', '_format_duration_range', '_load_timing_history', '_infer_requirement_count_from_final_excel']
__extracted_helpers__ = ['_format_duration', '_load_timing_history', '_infer_requirement_count_from_final_excel', '_positive_float', '_positive_int', '_median_or_none', '_format_duration_range', '_estimate_total_runtime_legacy', '_runtime_complexity_adjustment', '_estimate_total_runtime']
