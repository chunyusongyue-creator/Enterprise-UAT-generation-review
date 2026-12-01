from __future__ import annotations

import json
import math
import re
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any


class RuntimeTimeoutManager:
    """
    基于历史运行记录的自适应 Timeout 管理器。

    设计目标：
    1. 有足够相似规模的成功历史时：
       使用最近成功耗时中位数的 1.3 倍估算下一次 timeout。

    2. 历史不足时：
       使用按任务规模定义的安全 fallback。

    3. 历史 TIMEOUT 保存用于可观测性与实验统计，
       但不直接抬高下一次新 Pipeline 的基础 timeout。

    4. 当前调用如果真正 TIMEOUT：
       Recovery 不只使用 current timeout × 1.5，
       还至少参考当前规模 fallback × 1.5，避免历史 baseline
       过低时唯一一次 Retry 仍然给得太小。

    5. Retry 仍受当前规模 Dynamic Max 封顶；
       Dynamic Max 随任务规模增长，并受 absolute max 最终保护。
       当一个仍可拆分的 Batch 已经达到长调用阈值后再次 TIMEOUT，
       上层应直接 Recursive Split，不再继续扩大同一 Batch 的 timeout。

    6. Timing History 带 timing_profile_version；
       新版本只学习同 profile 的 SUCCESS 历史，旧版本记录继续保留
       作为审计/实验数据，但不压低新版本 baseline。

    7. Selective Repair 使用 Batch 模式：
       - 每次真实模型调用最多重写 5 条 Case；
       - rewrite_count 记录当前 Batch 的真实 Case 数；
       - workload 同时考虑 requirement_count 与 rewrite batch size；
       - delete / manual_review 不调用模型，不进入 Selective Repair timing。

    推荐记录文件：
        data/output/agent_timing_history.jsonl
    """

    STAGE_REQUIREMENT_EXTRACTION = "requirement_extraction"
    STAGE_GENERATOR = "generator"
    STAGE_REVIEWER = "reviewer"
    STAGE_SELECTIVE_REPAIR = "selective_repair"

    VALID_STAGES = {
        STAGE_REQUIREMENT_EXTRACTION,
        STAGE_GENERATOR,
        STAGE_REVIEWER,
        STAGE_SELECTIVE_REPAIR,
    }

    VALID_STATUSES = {
        "SUCCESS",
        "TIMEOUT",
        "ERROR",
    }

    RECENT_SUCCESS_LIMIT = 5
    MIN_SUCCESS_HISTORY = 2

    SUCCESS_SAFETY_FACTOR = 1.4
    SUCCESS_FIXED_BUFFER_SECONDS = 60

    TIMEOUT_ESCALATION_FACTOR = 1.5

    # 长时间 Batch 已经等待到该阈值后再次 TIMEOUT 时，
    # 若当前 Batch 仍可拆分，则不再继续扩大同一 Batch 的 timeout，
    # 直接交给上层 Recursive Split。
    LONG_TIMEOUT_DIRECT_SPLIT_SECONDS = 900

    # 当前 Prompt / Skills / Workflow 的 Timing Profile。
    # 只学习相同 profile 的历史，避免旧版本耗时把新版本 timeout 压低。
    DEFAULT_TIMING_PROFILE_VERSION = "2026-10-prompt-aware-resilient-v5"

    SIMILAR_SCALE_RATIO = 0.25
    MIN_SIMILAR_SCALE_WINDOW = 2

    ROUND_TO_SECONDS = 30

    # -----------------------------------------------------
    # Requirement complexity / adaptive generation planning
    # -----------------------------------------------------

    GENERATOR_TARGET_WORKLOAD_UNITS = 24

    COMPLEXITY_TEXT_FIELDS = (
        "title",
        "description",
        "requirement_type",
        "source_section",
    )

    COMPLEXITY_LIST_FIELDS = (
        "user_roles",
        "preconditions",
        "business_process",
        "business_rules",
        "inputs",
        "outputs",
        "normal_scenarios",
        "exception_scenarios",
        "acceptance_criteria",
    )

    GAP_SIGNAL_PATTERNS = (
        "待确认",
        "待定",
        "未定",
        "尚未",
        "还没定",
        "沒有定",
        "没有定",
        "后面再定",
        "後面再定",
        "需要确认",
        "需要確認",
        "未明确",
        "未明確",
        "tbd",
        "to be confirmed",
        "to be determined",
    )

    # -----------------------------------------------------
    # Stage-specific timeout boundaries
    #
    # max_timeout 不再是固定 1800 秒。
    # 当工作量超过一个 scale_unit 时，Hard Max 按整数倍增长：
    #
    #   multiplier = ceil(scale / scale_unit)
    #   dynamic_max = base_max_timeout * multiplier
    #
    # 并受 absolute_max_timeout 最终封顶。
    # -----------------------------------------------------

    STAGE_LIMITS = {
        STAGE_REQUIREMENT_EXTRACTION: {
            "min_timeout": 300,
            "base_max_timeout": 1800,
            "scale_unit": 32,
            "absolute_max_timeout": 7200,
        },
        STAGE_GENERATOR: {
            "min_timeout": 300,
            "base_max_timeout": 1800,
            "scale_unit": 32,
            "absolute_max_timeout": 7200,
        },
        STAGE_REVIEWER: {
            # 小批量 Reviewer / Evaluation 允许更早拆分，
            # 大规模 Document-Level Review 仍由 fallback / dynamic max 抬高。
            "min_timeout": 300,
            "base_max_timeout": 1800,
            "scale_unit": 80,
            "absolute_max_timeout": 7200,
        },
        STAGE_SELECTIVE_REPAIR: {
            "min_timeout": 300,
            "base_max_timeout": 1200,
            "scale_unit": 32,
            "absolute_max_timeout": 3600,
        },
    }

    def __init__(
        self,
        history_file: str | Path = (
            "data/output/agent_timing_history.jsonl"
        ),
        timing_profile_version: str | None = None,
    ) -> None:

        self.history_file = Path(
            history_file
        )

        normalized_profile = str(
            timing_profile_version
            or self.DEFAULT_TIMING_PROFILE_VERSION
        ).strip()

        self.timing_profile_version = (
            normalized_profile
            or self.DEFAULT_TIMING_PROFILE_VERSION
        )

        self.history_file.parent.mkdir(
            parents=True,
            exist_ok=True,
        )

    # =====================================================
    # Requirement Complexity Analysis
    # =====================================================

    @staticmethod
    def _safe_list_length(
        value: Any,
    ) -> int:

        if isinstance(
            value,
            (list, tuple, set)
        ):
            return len(value)

        if value in (
            None,
            "",
        ):
            return 0

        return 1

    @classmethod
    def _requirement_complexity_record(
        cls,
        requirement: Any,
    ) -> dict[str, Any]:
        """
        将单条 Requirement 转换为可解释的 workload units。

        workload unit 不是业务完整度分数或质量分数。
        它只用于估算模型调用负载。
        """

        requirement_id = str(
            getattr(
                requirement,
                "requirement_id",
                "",
            )
            or ""
        ).strip()

        text_parts: list[str] = []

        for field in cls.COMPLEXITY_TEXT_FIELDS:

            value = getattr(
                requirement,
                field,
                "",
            )

            if value not in (
                None,
                "",
            ):
                text_parts.append(
                    str(value)
                )

        semantic_item_count = 0

        for field in cls.COMPLEXITY_LIST_FIELDS:

            value = getattr(
                requirement,
                field,
                [],
            )

            semantic_item_count += (
                cls._safe_list_length(
                    value
                )
            )

            if isinstance(
                value,
                (list, tuple, set)
            ):

                for item in value:

                    if item not in (
                        None,
                        "",
                    ):
                        text_parts.append(
                            str(item)
                        )

            elif value not in (
                None,
                "",
            ):
                text_parts.append(
                    str(value)
                )

        text_blob = "\n".join(
            text_parts
        )

        text_chars = len(
            text_blob
        )

        business_rule_count = (
            cls._safe_list_length(
                getattr(
                    requirement,
                    "business_rules",
                    [],
                )
            )
        )

        exception_scenario_count = (
            cls._safe_list_length(
                getattr(
                    requirement,
                    "exception_scenarios",
                    [],
                )
            )
        )

        acceptance_criteria_count = (
            cls._safe_list_length(
                getattr(
                    requirement,
                    "acceptance_criteria",
                    [],
                )
            )
        )

        cross_reference_count = len(
            set(
                re.findall(
                    r"\bREQ[-_ ]?\d+\b",
                    text_blob,
                    flags=re.IGNORECASE,
                )
            )
        )

        lowered = text_blob.lower()

        gap_signal_count = sum(
            lowered.count(
                pattern.lower()
            )
            for pattern in cls.GAP_SIGNAL_PATTERNS
        )

        # “等效 Requirement 数”：
        # 简单 Requirement 通常约 1 unit；
        # 中等复杂度约 2~3 units；
        # 极复杂单条 Requirement 会更高。
        extra_units = (
            text_chars / 1800.0
            + semantic_item_count / 16.0
            + business_rule_count * 0.12
            + exception_scenario_count * 0.18
            + acceptance_criteria_count * 0.10
            + cross_reference_count * 0.40
            + min(
                gap_signal_count,
                6,
            ) * 0.20
        )

        workload_units = (
            1
            + int(
                math.floor(
                    max(
                        0.0,
                        extra_units,
                    )
                )
            )
        )

        workload_units = max(
            1,
            min(
                12,
                workload_units,
            ),
        )

        return {
            "requirement_id": requirement_id,
            "text_chars": text_chars,
            "semantic_item_count": semantic_item_count,
            "business_rule_count": business_rule_count,
            "exception_scenario_count": (
                exception_scenario_count
            ),
            "acceptance_criteria_count": (
                acceptance_criteria_count
            ),
            "cross_reference_count": (
                cross_reference_count
            ),
            "gap_signal_count": gap_signal_count,
            "workload_units": workload_units,
        }

    @classmethod
    def analyze_requirement_complexity(
        cls,
        requirements: list[Any] | tuple[Any, ...] | None,
    ) -> dict[str, Any]:
        """
        返回 Requirement 集合的 Complexity Profile。

        用于：
        - Generator / Requirement Extraction timeout；
        - Adaptive Generation Planner 初始 batch 大小；
        - timing history 的 workload 匹配。
        """

        normalized_requirements = list(
            requirements
            or []
        )

        per_requirement = [
            cls._requirement_complexity_record(
                requirement
            )
            for requirement in normalized_requirements
        ]

        requirement_count = len(
            per_requirement
        )

        complexity_units = sum(
            int(
                item.get(
                    "workload_units",
                    1,
                )
                or 1
            )
            for item in per_requirement
        )

        def total(field: str) -> int:
            return sum(
                int(
                    item.get(
                        field,
                        0,
                    )
                    or 0
                )
                for item in per_requirement
            )

        average_units = (
            (
                complexity_units
                / requirement_count
            )
            if requirement_count
            else 0.0
        )

        if average_units <= 1.5:
            complexity_level = "LOW"
        elif average_units <= 2.5:
            complexity_level = "MEDIUM"
        elif average_units <= 4.0:
            complexity_level = "HIGH"
        else:
            complexity_level = "VERY_HIGH"

        target_batch_workload_units = (
            cls.GENERATOR_TARGET_WORKLOAD_UNITS
        )

        estimated_initial_batch_count = (
            int(
                math.ceil(
                    complexity_units
                    / target_batch_workload_units
                )
            )
            if complexity_units
            else 0
        )

        return {
            "requirement_count": requirement_count,
            "complexity_units": complexity_units,
            "average_units_per_requirement": round(
                average_units,
                2,
            ),
            "complexity_level": complexity_level,
            "total_chars": total(
                "text_chars"
            ),
            "semantic_item_count": total(
                "semantic_item_count"
            ),
            "business_rule_count": total(
                "business_rule_count"
            ),
            "exception_scenario_count": total(
                "exception_scenario_count"
            ),
            "acceptance_criteria_count": total(
                "acceptance_criteria_count"
            ),
            "cross_reference_count": total(
                "cross_reference_count"
            ),
            "gap_signal_count": total(
                "gap_signal_count"
            ),
            "target_batch_workload_units": (
                target_batch_workload_units
            ),
            "estimated_initial_batch_count": (
                estimated_initial_batch_count
            ),
            "per_requirement": per_requirement,
        }

    # =====================================================
    # Public API
    # =====================================================

    def calculate_timeout(
        self,
        stage: str,
        requirement_count: int = 0,
        test_case_count: int = 0,
        rewrite_count: int = 0,
        complexity_units: int | None = None,
    ) -> int:

        self._validate_stage(
            stage
        )

        scale = self._get_scale(
            stage=stage,
            requirement_count=requirement_count,
            test_case_count=test_case_count,
            rewrite_count=rewrite_count,
            complexity_units=complexity_units,
        )

        fallback_timeout = (
            self._fallback_timeout(
                stage=stage,
                scale=scale,
            )
        )

        history = self.load_history()

        similar_records = [
            record
            for record in history
            if (
                record.get(
                    "stage"
                )
                == stage
                and
                self._record_matches_profile(
                    record
                )
                and
                self._is_similar_scale(
                    current_scale=scale,
                    historical_scale=self._record_scale(
                        stage=stage,
                        record=record,
                    ),
                )
            )
        ]

        successful_records = [
            record
            for record in similar_records
            if (
                str(
                    record.get(
                        "status",
                        ""
                    )
                ).upper()
                == "SUCCESS"
                and
                self._positive_number(
                    record.get(
                        "duration_seconds"
                    )
                )
            )
        ]

        successful_records = (
            successful_records[
                -self.RECENT_SUCCESS_LIMIT:
            ]
        )

        if (
            len(
                successful_records
            )
            >= self.MIN_SUCCESS_HISTORY
        ):

            durations = [
                float(
                    record[
                        "duration_seconds"
                    ]
                )
                for record in successful_records
            ]

            median_duration = (
                statistics.median(
                    durations
                )
            )

            calculated_timeout = (
                median_duration
                * self.SUCCESS_SAFETY_FACTOR
                +
                self.SUCCESS_FIXED_BUFFER_SECONDS
            )

        else:

            calculated_timeout = float(
                fallback_timeout
            )

        # Complexity-aware 模式下，历史只能把 timeout 抬高，
        # 不能把当前复杂度 fallback 压低。
        if complexity_units is not None:
            calculated_timeout = max(
                calculated_timeout,
                float(
                    fallback_timeout
                ),
            )

        limits = self.STAGE_LIMITS[
            stage
        ]

        dynamic_max_timeout = (
            self._dynamic_max_timeout(
                stage=stage,
                scale=scale,
            )
        )

        calculated_timeout = max(
            float(
                limits[
                    "min_timeout"
                ]
            ),
            calculated_timeout,
        )

        calculated_timeout = min(
            float(
                dynamic_max_timeout
            ),
            calculated_timeout,
        )

        return self._round_timeout(
            calculated_timeout
        )

    @classmethod
    def should_direct_split_after_timeout(
        cls,
        current_timeout: int,
        batch_item_count: int = 0,
    ) -> bool:
        """
        判断一个 TIMEOUT 是否应该跳过“同尺寸 Batch 加时重试”，
        直接交给上层 Recursive Split。

        只在以下条件同时成立时返回 True：
        - 当前 Batch 仍有至少 2 个可拆分对象；
        - 本次调用的 Hard Timeout 已达到长调用阈值。

        单 Requirement / 单 Case 无法再拆，因此仍允许沿用原来的
        Retry / 最终兜底逻辑。
        """

        try:
            timeout_seconds = int(
                current_timeout
            )
        except (
            TypeError,
            ValueError,
        ):
            return False

        try:
            item_count = int(
                batch_item_count
                or 0
            )
        except (
            TypeError,
            ValueError,
        ):
            item_count = 0

        return bool(
            item_count > 1
            and timeout_seconds
            >= int(
                cls.LONG_TIMEOUT_DIRECT_SPLIT_SECONDS
            )
        )

    def calculate_retry_timeout(
        self,
        stage: str,
        current_timeout: int,
        requirement_count: int = 0,
        test_case_count: int = 0,
        rewrite_count: int = 0,
        complexity_units: int | None = None,
    ) -> int:
        """
        当前调用发生 TIMEOUT 后计算临时 Retry timeout。

        - current timeout × 1.5；
        - 当前 workload fallback timeout × 1.5；
        - 两者取较大值；
        - 根据当前 workload 计算 dynamic hard max。
        """

        self._validate_stage(stage)

        try:
            current_timeout_value = float(
                current_timeout
            )
        except (
            TypeError,
            ValueError
        ) as exc:
            raise ValueError(
                "current_timeout 必须是正数"
            ) from exc

        if current_timeout_value <= 0:
            raise ValueError(
                "current_timeout 必须大于 0"
            )

        scale = self._get_scale(
            stage=stage,
            requirement_count=requirement_count,
            test_case_count=test_case_count,
            rewrite_count=rewrite_count,
            complexity_units=complexity_units,
        )

        fallback_timeout = self._fallback_timeout(
            stage=stage,
            scale=scale,
        )

        retry_from_current = (
            current_timeout_value
            * self.TIMEOUT_ESCALATION_FACTOR
        )

        retry_from_fallback = (
            float(fallback_timeout)
            * self.TIMEOUT_ESCALATION_FACTOR
        )

        retry_timeout = max(
            retry_from_current,
            retry_from_fallback,
        )

        limits = self.STAGE_LIMITS[
            stage
        ]

        dynamic_max_timeout = (
            self._dynamic_max_timeout(
                stage=stage,
                scale=scale,
            )
        )

        retry_timeout = max(
            float(
                limits[
                    "min_timeout"
                ]
            ),
            retry_timeout,
        )

        retry_timeout = min(
            float(
                dynamic_max_timeout
            ),
            retry_timeout,
        )

        return self._round_timeout(
            retry_timeout
        )

    def explain_retry_timeout(
        self,
        stage: str,
        current_timeout: int,
        requirement_count: int = 0,
        test_case_count: int = 0,
        rewrite_count: int = 0,
        complexity_units: int | None = None,
    ) -> dict[str, Any]:
        """
        返回一次 TIMEOUT Recovery 的完整计算依据。
        """

        self._validate_stage(stage)

        scale = self._get_scale(
            stage=stage,
            requirement_count=requirement_count,
            test_case_count=test_case_count,
            rewrite_count=rewrite_count,
            complexity_units=complexity_units,
        )

        fallback_timeout = self._fallback_timeout(
            stage=stage,
            scale=scale,
        )

        retry_from_current = (
            float(current_timeout)
            * self.TIMEOUT_ESCALATION_FACTOR
        )

        retry_from_fallback = (
            float(fallback_timeout)
            * self.TIMEOUT_ESCALATION_FACTOR
        )

        dynamic_max_timeout = self._dynamic_max_timeout(
            stage=stage,
            scale=scale,
        )

        retry_timeout = self.calculate_retry_timeout(
            stage=stage,
            current_timeout=current_timeout,
            requirement_count=requirement_count,
            test_case_count=test_case_count,
            rewrite_count=rewrite_count,
            complexity_units=complexity_units,
        )

        return {
            "stage": stage,
            "scale": scale,
            "scale_name": self._scale_name(
                stage,
                use_complexity=(
                    complexity_units is not None
                ),
            ),
            "timing_profile_version": self.timing_profile_version,
            "current_timeout_seconds": int(current_timeout),
            "fallback_timeout_seconds": int(fallback_timeout),
            "retry_from_current_seconds": self._round_timeout(
                retry_from_current
            ),
            "retry_from_fallback_seconds": self._round_timeout(
                retry_from_fallback
            ),
            "dynamic_max_timeout_seconds": int(dynamic_max_timeout),
            "retry_timeout_seconds": int(retry_timeout),
            "complexity_units": (
                int(complexity_units)
                if complexity_units is not None
                else None
            ),
        }

    def explain_timeout(
        self,
        stage: str,
        requirement_count: int = 0,
        test_case_count: int = 0,
        rewrite_count: int = 0,
        complexity_units: int | None = None,
    ) -> dict[str, Any]:

        self._validate_stage(
            stage
        )

        scale = self._get_scale(
            stage=stage,
            requirement_count=requirement_count,
            test_case_count=test_case_count,
            rewrite_count=rewrite_count,
            complexity_units=complexity_units,
        )

        fallback_timeout = (
            self._fallback_timeout(
                stage=stage,
                scale=scale,
            )
        )

        history = self.load_history()

        similar_records = [
            record
            for record in history
            if (
                record.get(
                    "stage"
                )
                == stage
                and
                self._record_matches_profile(
                    record
                )
                and
                self._is_similar_scale(
                    current_scale=scale,
                    historical_scale=self._record_scale(
                        stage=stage,
                        record=record,
                    ),
                )
            )
        ]

        successful_records = [
            record
            for record in similar_records
            if (
                str(
                    record.get(
                        "status",
                        ""
                    )
                ).upper()
                == "SUCCESS"
                and
                self._positive_number(
                    record.get(
                        "duration_seconds"
                    )
                )
            )
        ][
            -self.RECENT_SUCCESS_LIMIT:
        ]

        timeout_records = [
            record
            for record in similar_records
            if (
                str(
                    record.get(
                        "status",
                        ""
                    )
                ).upper()
                == "TIMEOUT"
                and
                self._positive_number(
                    record.get(
                        "timeout_seconds"
                    )
                )
            )
        ]

        timeout_seconds = (
            self.calculate_timeout(
                stage=stage,
                requirement_count=requirement_count,
                test_case_count=test_case_count,
                rewrite_count=rewrite_count,
                complexity_units=complexity_units,
            )
        )

        if (
            len(
                successful_records
            )
            >= self.MIN_SUCCESS_HISTORY
        ):

            durations = [
                float(
                    record[
                        "duration_seconds"
                    ]
                )
                for record in successful_records
            ]

            source = (
                "history+complexity_floor"
                if complexity_units is not None
                else "history"
            )

            median_success_seconds = (
                statistics.median(
                    durations
                )
            )

        else:

            source = (
                "complexity_fallback"
                if complexity_units is not None
                else "fallback"
            )

            median_success_seconds = None

        return {
            "stage": stage,
            "timing_profile_version": (
                self.timing_profile_version
            ),
            "scale": scale,
            "scale_name": (
                self._scale_name(
                    stage,
                    use_complexity=(
                        complexity_units is not None
                    ),
                )
            ),
            "timeout_seconds": timeout_seconds,
            "timeout_minutes": round(
                timeout_seconds / 60,
                2,
            ),
            "source": source,
            "fallback_timeout_seconds": (
                fallback_timeout
            ),
            "similar_success_count": len(
                successful_records
            ),
            "similar_timeout_count": len(
                timeout_records
            ),
            "median_success_seconds": (
                median_success_seconds
            ),
            "complexity_units": (
                int(complexity_units)
                if complexity_units is not None
                else None
            ),
            "min_timeout_seconds": (
                self.STAGE_LIMITS[
                    stage
                ][
                    "min_timeout"
                ]
            ),
            "max_timeout_seconds": (
                self._dynamic_max_timeout(
                    stage=stage,
                    scale=scale,
                )
            ),
            "base_max_timeout_seconds": (
                self.STAGE_LIMITS[
                    stage
                ][
                    "base_max_timeout"
                ]
            ),
            "absolute_max_timeout_seconds": (
                self.STAGE_LIMITS[
                    stage
                ][
                    "absolute_max_timeout"
                ]
            ),
            "max_timeout_scale_unit": (
                self.STAGE_LIMITS[
                    stage
                ][
                    "scale_unit"
                ]
            ),
            "max_timeout_multiplier": (
                self._max_timeout_multiplier(
                    stage=stage,
                    scale=scale,
                )
            ),
        }

    def record_timing(
        self,
        stage: str,
        duration_seconds: float,
        timeout_seconds: int,
        status: str,
        requirement_count: int = 0,
        test_case_count: int = 0,
        rewrite_count: int = 0,
        run_id: str = "",
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:

        self._validate_stage(
            stage
        )

        normalized_status = str(
            status
        ).strip().upper()

        if (
            normalized_status
            not in self.VALID_STATUSES
        ):

            raise ValueError(
                "非法 status："
                f"{status}。"
                "必须是 SUCCESS / TIMEOUT / ERROR。"
            )

        record = {
            "timestamp": (
                datetime.now()
                .isoformat(
                    timespec="seconds"
                )
            ),
            "run_id": str(
                run_id
                or ""
            ),
            "stage": stage,
            "timing_profile_version": (
                self.timing_profile_version
            ),
            "requirement_count": max(
                0,
                int(
                    requirement_count
                    or 0
                ),
            ),
            "test_case_count": max(
                0,
                int(
                    test_case_count
                    or 0
                ),
            ),
            "rewrite_count": max(
                0,
                int(
                    rewrite_count
                    or 0
                ),
            ),
            "duration_seconds": max(
                0.0,
                float(
                    duration_seconds
                    or 0
                ),
            ),
            "timeout_seconds": max(
                1,
                int(
                    timeout_seconds
                    or 1
                ),
            ),
            "status": (
                normalized_status
            ),
        }

        if extra:

            record[
                "extra"
            ] = extra

        with self.history_file.open(
            "a",
            encoding="utf-8",
        ) as file:

            file.write(
                json.dumps(
                    record,
                    ensure_ascii=False,
                )
                + "\n"
            )

        return record

    def load_history(
        self,
    ) -> list[dict[str, Any]]:

        if not self.history_file.exists():

            return []

        records: list[
            dict[str, Any]
        ] = []

        try:

            with self.history_file.open(
                "r",
                encoding="utf-8",
            ) as file:

                for line in file:

                    line = line.strip()

                    if not line:
                        continue

                    try:

                        record = json.loads(
                            line
                        )

                    except json.JSONDecodeError:

                        continue

                    if not isinstance(
                        record,
                        dict,
                    ):
                        continue

                    if (
                        record.get(
                            "stage"
                        )
                        not in self.VALID_STAGES
                    ):
                        continue

                    records.append(
                        record
                    )

        except OSError:

            return []

        return records

    # =====================================================
    # Stage-specific fallback
    # =====================================================

    def _fallback_timeout(
        self,
        stage: str,
        scale: int,
    ) -> int:
        """
        没有足够相似 SUCCESS 历史时使用的安全 fallback。

        小/中规模任务保持原来的分档；
        超过基准规模后，fallback 也按工作量倍数增长，
        避免第一次遇到 50 / 100+ Requirement 时
        仍从过小 timeout 开始。
        """

        scale = max(
            0,
            int(
                scale
            ),
        )

        if (
            stage
            == self.STAGE_REVIEWER
        ):

            # 适配更小的 Reviewer / Evaluation Batch。
            # 小批次无需一开始就等待 10 分钟；
            # 失败后更适合拆小批次，而不是单纯延长等待。
            if scale <= 5:
                return 360

            if scale <= 10:
                return 480

            if scale <= 20:
                return 600

            if scale <= 40:
                return 900

            if scale <= 60:
                return 1200

            if scale <= 80:
                return 1500

            multiplier = (
                self._max_timeout_multiplier(
                    stage=stage,
                    scale=scale,
                )
            )

            return min(
                1800 * multiplier,
                self._dynamic_max_timeout(
                    stage=stage,
                    scale=scale,
                ),
            )

        if (
            stage
            == self.STAGE_GENERATOR
        ):

            if scale <= 8:
                return 600

            if scale <= 16:
                return 600

            if scale <= 24:
                return 900

            if scale <= 32:
                return 1200

            multiplier = (
                self._max_timeout_multiplier(
                    stage=stage,
                    scale=scale,
                )
            )

            return min(
                1500 * multiplier,
                self._dynamic_max_timeout(
                    stage=stage,
                    scale=scale,
                ),
            )

        if (
            stage
            == self.STAGE_REQUIREMENT_EXTRACTION
        ):

            if scale <= 8:
                return 300

            if scale <= 16:
                return 450

            if scale <= 24:
                return 600

            if scale <= 32:
                return 900

            multiplier = (
                self._max_timeout_multiplier(
                    stage=stage,
                    scale=scale,
                )
            )

            return min(
                1200 * multiplier,
                self._dynamic_max_timeout(
                    stage=stage,
                    scale=scale,
                ),
            )

        if (
            stage
            == self.STAGE_SELECTIVE_REPAIR
        ):

            # Batch Repair 同时携带完整 Requirements 与最多 5 条 Case。
            # scale = requirement_count + rewrite_count，
            # 因此 Batch 越大，fallback 会适度增加。
            if scale <= 8:
                return 300

            if scale <= 16:
                return 450

            if scale <= 24:
                return 600

            if scale <= 32:
                return 750

            multiplier = (
                self._max_timeout_multiplier(
                    stage=stage,
                    scale=scale,
                )
            )

            return min(
                900 * multiplier,
                self._dynamic_max_timeout(
                    stage=stage,
                    scale=scale,
                ),
            )

        raise ValueError(
            f"不支持的 stage：{stage}"
        )

    def _max_timeout_multiplier(
        self,
        stage: str,
        scale: int,
    ) -> int:
        """
        根据任务规模返回 Hard Max 倍数。

        例如 Generator / Extraction：
        - 1~32   -> 1 倍
        - 33~64  -> 2 倍
        - 65~96  -> 3 倍
        - 97~128 -> 4 倍

        超过绝对上限后不再继续增长。
        """

        self._validate_stage(
            stage
        )

        limits = self.STAGE_LIMITS[
            stage
        ]

        scale = max(
            1,
            int(
                scale
                or 1
            ),
        )

        scale_unit = max(
            1,
            int(
                limits[
                    "scale_unit"
                ]
            ),
        )

        raw_multiplier = max(
            1,
            int(
                math.ceil(
                    scale
                    / scale_unit
                )
            ),
        )

        base_max = max(
            1,
            int(
                limits[
                    "base_max_timeout"
                ]
            ),
        )

        absolute_max = max(
            base_max,
            int(
                limits[
                    "absolute_max_timeout"
                ]
            ),
        )

        max_multiplier = max(
            1,
            int(
                math.floor(
                    absolute_max
                    / base_max
                )
            ),
        )

        return min(
            raw_multiplier,
            max_multiplier,
        )

    def _dynamic_max_timeout(
        self,
        stage: str,
        scale: int,
    ) -> int:
        """
        计算当前任务规模允许的最大单次 AI 调用时间。
        """

        self._validate_stage(
            stage
        )

        limits = self.STAGE_LIMITS[
            stage
        ]

        multiplier = (
            self._max_timeout_multiplier(
                stage=stage,
                scale=scale,
            )
        )

        dynamic_max = (
            int(
                limits[
                    "base_max_timeout"
                ]
            )
            * multiplier
        )

        return min(
            dynamic_max,
            int(
                limits[
                    "absolute_max_timeout"
                ]
            ),
        )

    # =====================================================
    # Scale helpers
    # =====================================================

    def _get_scale(
        self,
        stage: str,
        requirement_count: int,
        test_case_count: int,
        rewrite_count: int,
        complexity_units: int | None = None,
    ) -> int:

        if (
            stage
            == self.STAGE_REVIEWER
        ):

            return max(
                0,
                int(
                    test_case_count
                    or 0
                ),
            )

        if complexity_units is not None:

            return max(
                0,
                int(
                    complexity_units
                    or 0
                ),
            )

        if (
            stage
            == self.STAGE_SELECTIVE_REPAIR
        ):

            return max(
                0,
                int(
                    requirement_count
                    or 0
                )
                + int(
                    rewrite_count
                    or 0
                ),
            )

        return max(
            0,
            int(
                requirement_count
                or 0
            ),
        )

    def _record_scale(
        self,
        stage: str,
        record: dict[str, Any],
    ) -> int:

        if (
            stage
            == self.STAGE_REVIEWER
        ):

            return max(
                0,
                int(
                    record.get(
                        "test_case_count",
                        0
                    )
                    or 0
                ),
            )

        if (
            stage
            == self.STAGE_SELECTIVE_REPAIR
        ):

            return max(
                0,
                int(
                    record.get(
                        "requirement_count",
                        0
                    )
                    or 0
                )
                + int(
                    record.get(
                        "rewrite_count",
                        0
                    )
                    or 0
                ),
            )

        extra = record.get(
            "extra"
        )

        if isinstance(
            extra,
            dict
        ):

            complexity_units = (
                extra.get(
                    "complexity_units"
                )
            )

            if self._positive_number(
                complexity_units
            ):

                return max(
                    0,
                    int(
                        complexity_units
                    ),
                )

        return max(
            0,
            int(
                record.get(
                    "requirement_count",
                    0
                )
                or 0
            ),
        )

    def _scale_name(
        self,
        stage: str,
        use_complexity: bool = False,
    ) -> str:

        if (
            stage
            == self.STAGE_REVIEWER
        ):

            return "test_case_count"

        if use_complexity:
            return "complexity_units"

        if (
            stage
            == self.STAGE_SELECTIVE_REPAIR
        ):
            return "requirement_count+rewrite_batch_size"

        return "requirement_count"

    def _record_matches_profile(
        self,
        record: dict[str, Any],
    ) -> bool:
        """
        只让当前 Timing Profile 学习自己的历史。

        旧 JSONL 记录若没有 timing_profile_version，仍保留用于
        审计与实验统计，但不会参与新版本 baseline。
        """

        return (
            str(
                record.get(
                    "timing_profile_version",
                    ""
                )
                or ""
            ).strip()
            == self.timing_profile_version
        )


    def _is_similar_scale(
        self,
        current_scale: int,
        historical_scale: int,
    ) -> bool:

        current_scale = max(
            0,
            int(
                current_scale
            ),
        )

        historical_scale = max(
            0,
            int(
                historical_scale
            ),
        )

        if current_scale == 0:

            return (
                historical_scale
                == 0
            )

        allowed_difference = max(
            self.MIN_SIMILAR_SCALE_WINDOW,
            int(
                math.ceil(
                    current_scale
                    * self.SIMILAR_SCALE_RATIO
                )
            ),
        )

        return (
            abs(
                current_scale
                -
                historical_scale
            )
            <= allowed_difference
        )

    # =====================================================
    # Validation / utility
    # =====================================================

    def _validate_stage(
        self,
        stage: str,
    ) -> None:

        if (
            stage
            not in self.VALID_STAGES
        ):

            raise ValueError(
                "非法 stage："
                f"{stage}。"
                "支持："
                f"{sorted(self.VALID_STAGES)}"
            )

    @staticmethod
    def _positive_number(
        value: Any,
    ) -> bool:

        try:

            return (
                float(
                    value
                )
                > 0
            )

        except (
            TypeError,
            ValueError,
        ):

            return False

    def _round_timeout(
        self,
        value: float,
    ) -> int:

        unit = max(
            1,
            int(
                self.ROUND_TO_SECONDS
            ),
        )

        rounded = (
            math.ceil(
                value
                /
                unit
            )
            *
            unit
        )

        return int(
            rounded
        )
