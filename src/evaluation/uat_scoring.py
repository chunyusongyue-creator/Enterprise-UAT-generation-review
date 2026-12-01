from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Callable

from src.evaluation.scoring_models import (
    DEFAULT_EVALUATION_RULES,
    build_uat_scoring_schema,
    build_batch_uat_scoring_schema,
)
from src.llm.codebuddy_client import CodeBuddyClient


class UATScoringService:
    """
    Score generated UAT cases with the existing CodeBuddyClient.

    当前版本：
    - 正常评分：Prompt-aware，自适应装入最多 10 个 UAT Case；
    - 调用失败先提高 timeout 重试当前失败组；
    - 仍失败自动递归拆半，成功 Case 永远不重复评分；
    - 单 Case 最终失败才标记 error；
    - AI 负责语义评分
    - Python 负责 rubric 校验、分数边界和总分计算
    """

    # Prompt-aware Evaluation Batch。
    # 输入使用实际 Batch Prompt 字符数；输出按每 Case 的评分 JSON 预估。
    MAX_CASES_PER_BATCH = 10
    TARGET_PROMPT_CHARS = 48000
    HARD_PROMPT_CHARS = 65000
    ESTIMATED_OUTPUT_CHARS_PER_CASE = 2400
    TARGET_TOTAL_WORKLOAD_CHARS = 72000

    def __init__(
        self,
        timeout: int = 600,
        rules_path: str | Path = "src/evaluation/evaluation_rules.json",
        setting_sources: str = "project",
        model: str | None = None,
        batch_size: int = 10,
        backend: str = "codebuddy_cli",
        client=None,
    ) -> None:
        self.rules_path = Path(rules_path)
        self.rules = self._load_rules()

        self.batch_size = max(
            1,
            min(
                int(batch_size),
                self.MAX_CASES_PER_BATCH,
            ),
        )

        evaluator_prompt = (
            "You are a senior banking UAT quality evaluator. "
            "Evaluate every supplied UAT case independently against "
            "the supplied rubric. Be strict, evidence-based, concise, "
            "and do not invent missing facts."
        )
        if client is not None:
            self.client = client
        else:
            # Reuse the existing Client Factory so CodeBuddy (Kimi K3) and
            # Direct API (DeepSeek fallback) share this exact scoring algorithm.
            from src.llm.client_factory import create_llm_client
            self.client = create_llm_client(
                backend=backend,
                model=model,
                timeout=timeout,
                setting_sources=setting_sources,
                system_prompt=evaluator_prompt,
            )
        self.backend = str(backend)
        self.evaluator_prompt = evaluator_prompt

        # 保留单条 Schema，方便未来单条调试或扩展
        self.schema = build_uat_scoring_schema(
            self.rules
        )

        # 批量评分 Schema
        self.batch_schema = (
            build_batch_uat_scoring_schema(
                self.rules
            )
        )

    # =========================================================
    # Rules
    # =========================================================

    def _load_rules(self) -> dict[str, Any]:
        if not self.rules_path.exists():
            self.rules_path.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            with self.rules_path.open(
                "w",
                encoding="utf-8",
            ) as file:
                json.dump(
                    DEFAULT_EVALUATION_RULES,
                    file,
                    ensure_ascii=False,
                    indent=2,
                )

            return DEFAULT_EVALUATION_RULES.copy()

        with self.rules_path.open(
            "r",
            encoding="utf-8",
        ) as file:
            rules = json.load(file)

        dimensions = rules.get(
            "dimensions"
        )

        if not isinstance(
            dimensions,
            list,
        ) or not dimensions:
            raise ValueError(
                "evaluation_rules.json 中缺少有效的 dimensions。"
            )

        for index, dimension in enumerate(
            dimensions,
            start=1,
        ):
            if not isinstance(
                dimension,
                dict,
            ):
                raise ValueError(
                    f"dimensions[{index}] 必须是 object。"
                )

            if not dimension.get(
                "name"
            ):
                raise ValueError(
                    f"dimensions[{index}] 缺少 name。"
                )

            try:
                max_score = float(
                    dimension.get(
                        "max_score"
                    )
                )
            except (
                TypeError,
                ValueError,
            ) as exc:
                raise ValueError(
                    f"dimensions[{index}] 的 max_score 无效。"
                ) from exc

            if max_score <= 0:
                raise ValueError(
                    f"dimensions[{index}] 的 max_score 必须 > 0。"
                )

        return rules

    # =========================================================
    # Helpers
    # =========================================================

    @staticmethod
    def _first_value(
        data: dict[str, Any],
        keys: tuple[str, ...],
        default: Any = "",
    ) -> Any:
        for key in keys:
            value = data.get(
                key
            )

            if value not in (
                None,
                "",
                [],
                {},
            ):
                return value

        return default

    def _case_id(
        self,
        test_case: dict[str, Any],
        fallback: str = "UNKNOWN",
    ) -> str:
        return str(
            self._first_value(
                test_case,
                (
                    "case_id",
                    "test_case_id",
                    "testcase_id",
                    "test_case_no",
                    "test_case_number",
                    "id",
                    "Case ID",
                    "Test Case ID",
                    "TC_ID",
                ),
                fallback,
            )
        ).strip()

    def _case_requirement_ids(
        self,
        test_case: dict[str, Any],
    ) -> list[str]:
        internal_ids = test_case.get(
            "_evaluation_requirement_ids"
        )

        if isinstance(
            internal_ids,
            list,
        ):
            result = []

            for item in internal_ids:
                text = str(
                    item
                ).strip().upper()

                if (
                    text
                    and text not in result
                ):
                    result.append(text)

            return result

        raw_value = self._first_value(
            test_case,
            (
                "requirement_ids",
                "requirement_id",
                "requirement_no",
                "req_id",
                "Requirement IDs",
                "Requirement ID",
                "REQ_ID",
                "Related Requirement ID",
            ),
            "",
        )

        if isinstance(
            raw_value,
            (list, tuple, set),
        ):
            raw_items = [
                str(item)
                for item in raw_value
            ]
        else:
            raw_items = [
                str(raw_value)
            ]

        result: list[str] = []

        for raw in raw_items:
            matches = re.findall(
                r"\bREQ-\d+\b",
                raw,
                flags=re.IGNORECASE,
            )

            candidates = (
                matches
                if matches
                else re.split(
                    r"[,;|/，；、\s]+",
                    raw,
                )
            )

            for candidate in candidates:
                normalized = (
                    candidate
                    .strip()
                    .upper()
                )

                if (
                    normalized
                    and normalized not in result
                ):
                    result.append(
                        normalized
                    )

        return result

    def _structured_requirements(
        self,
        test_case: dict[str, Any],
    ) -> list[dict[str, Any]]:
        value = test_case.get(
            "_evaluation_requirements",
            [],
        )

        if not isinstance(
            value,
            list,
        ):
            return []

        return [
            item
            for item in value
            if isinstance(
                item,
                dict,
            )
        ]

    def _supporting_requirements(
        self,
        test_case: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """Only app-verified, explicitly linked non-Full-Gap support."""
        value = test_case.get("_evaluation_supporting_requirements", [])
        if not isinstance(value, list):
            return []
        return [r for r in value if isinstance(r, dict)]

    def _requirement_context(
        self,
        test_case: dict[str, Any],
    ) -> str:
        structured = (
            self._structured_requirements(
                test_case
            )
        )

        if structured:
            support = self._supporting_requirements(test_case)
            return json.dumps(
                {"primary_requirements": structured,
                 "explicitly_linked_supporting_requirements": support},
                ensure_ascii=False,
                indent=2,
                default=str,
            )

        requirement_ids = (
            self._case_requirement_ids(
                test_case
            )
        )

        requirement_text = self._first_value(
            test_case,
            (
                "requirement",
                "requirement_text",
                "source_requirement",
                "business_requirement",
                "Requirement",
                "Requirement Text",
            ),
            "",
        )

        parts = []

        if requirement_ids:
            parts.append(
                "Requirement IDs: "
                + ", ".join(
                    requirement_ids
                )
            )

        if requirement_text:
            parts.append(
                f"Requirement Text: {requirement_text}"
            )

        if not parts:
            return (
                "No matched source Requirement is available for this case. "
                "Do not invent requirement details."
            )

        return "\n".join(parts)

    def _clean_case_for_prompt(
        self,
        test_case: dict[str, Any],
    ) -> dict[str, Any]:
        """
        构造来源无关的 canonical scoring payload。

        只发送评分真正需要的 UAT 业务字段，避免 AI/Human 文件中额外的
        作者、来源、工作表名称、Reviewer 元数据等字段影响评分。
        原始 Case 本身不会被修改。
        """
        aliases: dict[str, tuple[str, ...]] = {
            "title": (
                "title", "test_case_title", "name",
                "Test Case Title", "Title", "测试用例标题", "测试案例标题",
            ),
            "scenario": (
                "scenario", "test_scenario", "test_case_scenario",
                "Scenario", "Test Scenario", "测试场景",
            ),
            "preconditions": (
                "preconditions", "precondition", "Preconditions",
                "Precondition", "前置条件", "前提条件",
            ),
            "test_data": (
                "test_data", "testdata", "data",
                "Test Data", "Data", "测试数据",
            ),
            "test_steps": (
                "test_steps", "steps", "step",
                "Test Steps", "Steps", "测试步骤", "操作步骤", "执行步骤",
            ),
            "expected_result": (
                "expected_result", "expected_results", "expected",
                "Expected Result", "Expected Results", "预期结果", "期望结果",
            ),
            "test_type": (
                "test_type", "case_type", "Test Type", "Case Type",
                "测试类型", "用例类型", "案例类型",
            ),
            "priority": (
                "priority", "Priority", "优先级",
            ),
            "evaluation_scoring_scope": (
                "evaluation_scoring_scope",
            ),
        }

        cleaned: dict[str, Any] = {
            "case_id": self._case_id(test_case),
            "requirement_ids": self._case_requirement_ids(test_case),
        }

        for field, field_aliases in aliases.items():
            value = self._first_value(
                test_case,
                field_aliases,
                None,
            )

            if value not in (None, "", [], {}):
                cleaned[field] = value

        return cleaned

    @staticmethod
    def _blind_case_for_scoring(
        test_case: dict[str, Any],
        blind_id: str,
    ) -> dict[str, Any]:
        """
        仅对发送给评分模型的临时副本做匿名化。

        - 原始 Case 不修改；
        - Case ID 替换为 EVAL-xxx，避免 AI-TC / Human 命名泄露来源；
        - 去掉常见 provenance / author 字段，减少评分模型对来源风格的偏好；
        - Requirement、Scenario、Steps、Expected Result 等业务内容保持不变。
        """
        blinded = dict(test_case)

        for key in (
            "case_id",
            "test_case_id",
            "testcase_id",
            "test_case_no",
            "test_case_number",
            "id",
            "Case ID",
            "Test Case ID",
            "TC_ID",
            "案例编号",
            "用例编号",
            "测试用例编号",
        ):
            blinded.pop(key, None)

        for key in (
            "created_by",
            "created by",
            "Created by",
            "author",
            "Author",
            "case_source",
            "Case Source",
            "source",
            "Source",
            "generator",
            "Generated By",
            "generated_by",
        ):
            blinded.pop(key, None)

        blinded["case_id"] = str(blind_id).strip()
        return blinded

    def _prepare_batch_payload(
        self,
        test_cases: list[dict[str, Any]],
    ) -> tuple[
        list[dict[str, Any]],
        list[dict[str, Any]],
    ]:
        """
        Requirement Context 在一个 Batch 中按 requirement_id 去重。

        例如 10 个 Case 都属于 REQ-004：
        - Requirement REQ-004 只发送 1 次
        - 每个 Case 只保留 requirement_ids 引用
        """
        requirement_by_id: dict[
            str,
            dict[str, Any],
        ] = {}

        prepared_cases = []

        for index, test_case in enumerate(
            test_cases,
            start=1,
        ):
            case_id = self._case_id(
                test_case,
                fallback=f"CASE-{index}",
            )

            requirement_ids = (
                self._case_requirement_ids(
                    test_case
                )
            )

            structured_requirements = (
                self._structured_requirements(
                    test_case
                )
            )

            supporting_requirements = self._supporting_requirements(test_case)

            for requirement in (
                structured_requirements + supporting_requirements
            ):
                requirement_id = str(
                    requirement.get(
                        "requirement_id",
                        "",
                    )
                ).strip().upper()

                if (
                    requirement_id
                    and requirement_id
                    not in requirement_by_id
                ):
                    requirement_by_id[
                        requirement_id
                    ] = requirement

            supporting_ids = [
                str(req.get("requirement_id", "")).strip().upper()
                for req in supporting_requirements
                if str(req.get("requirement_id", "")).strip()
            ]
            prepared_case = {
                "case_id": case_id,
                "requirement_ids": (
                    requirement_ids
                ),
                "supporting_requirement_ids": supporting_ids,
                "uat_case": (
                    self._clean_case_for_prompt(
                        test_case
                    )
                ),
            }

            if (
                not structured_requirements
            ):
                prepared_case[
                    "fallback_requirement_context"
                ] = (
                    self._requirement_context(
                        test_case
                    )
                )

            prepared_cases.append(
                prepared_case
            )

        return (
            list(
                requirement_by_id.values()
            ),
            prepared_cases,
        )

    @staticmethod
    def _chunked(
        items: list[Any],
        size: int,
    ) -> list[list[Any]]:
        return [
            items[
                start:
                start + size
            ]
            for start in range(
                0,
                len(items),
                size,
            )
        ]

    def estimate_batch_workload(
        self,
        test_cases: list[dict[str, Any]],
        *,
        is_retry: bool = False,
    ) -> dict[str, int | bool]:
        cases = list(test_cases or [])
        prompt = self._build_batch_prompt(
            cases,
            is_retry=is_retry,
        )
        prompt_chars = len(prompt)
        estimated_output_chars = (
            len(cases)
            * int(self.ESTIMATED_OUTPUT_CHARS_PER_CASE)
        )
        estimated_total_chars = (
            prompt_chars
            + estimated_output_chars
        )
        return {
            "case_count": len(cases),
            "prompt_chars": prompt_chars,
            "estimated_output_chars": estimated_output_chars,
            "estimated_total_chars": estimated_total_chars,
            "over_target": bool(
                len(cases) > self.MAX_CASES_PER_BATCH
                or prompt_chars > self.TARGET_PROMPT_CHARS
                or estimated_total_chars > self.TARGET_TOTAL_WORKLOAD_CHARS
            ),
            "over_hard_prompt": bool(
                prompt_chars > self.HARD_PROMPT_CHARS
            ),
        }

    def _plan_prompt_aware_batches(
        self,
        test_cases: list[dict[str, Any]],
        max_batch_size: int,
    ) -> list[list[dict[str, Any]]]:
        items = list(test_cases or [])
        if not items:
            return []

        max_batch_size = max(
            1,
            min(
                int(max_batch_size or 1),
                self.MAX_CASES_PER_BATCH,
            ),
        )

        batches: list[list[dict[str, Any]]] = []
        current: list[dict[str, Any]] = []

        for case in items:
            candidate = current + [case]
            metrics = self.estimate_batch_workload(
                candidate,
                is_retry=False,
            )
            exceeds = bool(
                len(candidate) > max_batch_size
                or metrics.get("over_target", False)
            )

            if current and exceeds:
                batches.append(current)
                current = [case]
            else:
                current = candidate

        if current:
            batches.append(current)

        return batches

    # =========================================================
    # Prompt
    # =========================================================

    def _build_prompt(
        self,
        test_case: dict[str, Any],
    ) -> str:
        """
        单条 Prompt，保留用于调试/未来扩展。
        正常 score_cases() 不再逐条调用它。
        """
        case_text = json.dumps(
            test_case,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

        rules_text = json.dumps(
            self.rules,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

        requirement_context = (
            self._requirement_context(
                test_case
            )
        )

        return f"""
Evaluate ONE banking UAT test case according to the exact rubric below.

============================================================
SOURCE REQUIREMENT CONTEXT
============================================================
{requirement_context}

============================================================
UAT TEST CASE
============================================================
{case_text}

============================================================
EVALUATION RUBRIC
============================================================
{rules_text}

============================================================
MANDATORY SCORING RULES
============================================================
1. Evaluate every rubric dimension independently.
2. Return every rubric dimension exactly once.
3. Use the exact rubric dimension name.
4. The dimension score must be between 0 and its rubric max_score.
5. Do not award full marks unless the case clearly satisfies the criterion.
6. Do not use external banking knowledge, industry best practices,
   common system behavior, or unstated assumptions as scoring requirements.
7. Score only explicit evidence in this Case, its primary matched Requirements,
   its separately listed explicitly linked supporting Requirements, and the rubric.
8. Supporting Requirements may clarify a documented, applicable prerequisite or
   behavior. They must not create extra Case objectives, mandatory assertions,
   traceability credit, or acceptance criteria outside this Case's primary scope.
   Confirm applicability from the cited text; never assume a link proves it.
   Never import rules from unrelated or unlisted Requirements.
9. Do not require one UAT case to cover every sibling scenario or every independent
   acceptance point in a broader Requirement unless that evidence is necessary for
   the specific scenario and expected result that THIS case claims to verify.
10. If something would be considered good practice but is not required
    by the matched Requirement or the Evaluation Rubric,
    do not deduct points for it.
11. Preserve qualification language in the Requirement. Words such as
    "原则上", "通常", "一般", "可能", "may", "generally", "normally", and
    similar qualifiers must NOT be silently converted into absolute rules.
    If the UAT Case converts a qualified or unresolved statement into a definite
    business rule, that is a valid weakness; otherwise do not score it as absolute.
12. TBD / 待确认 / 未明确 evidence that has been excluded from the normalized
    Requirement context must not be treated as a missing mandatory assertion.
13. Requirement Alignment and Scenario Coverage is a CASE-LEVEL measure. Judge whether
    THIS case sufficiently covers the specific scenario it claims to test. Do NOT
    deduct because other valid sibling scenarios, boundary values, equivalence classes,
    positive cases, negative cases, or independent test objectives are handled by
    separate UAT cases.
14. Do not require exact screen paths, exact UI wording, production-like account
    numbers, or other implementation details unless they are explicitly required by
    the matched Requirement or genuinely necessary to execute or judge THIS scenario.
15. Concrete illustrative test data must not be penalized merely because the source
    Requirement does not prescribe that exact value, provided the value does not
    contradict the Requirement and is not asserted as a mandatory business rule or
    expected system behavior.
16. Do not reward verbosity by itself and do not penalize concise cases merely for
    being concise. Score the presence, correctness, executability, and observability of
    the information needed for THIS scenario.
17. If a normalized Requirement contains a base_requirement_authority object, treat
    that object as the authoritative original Requirement evidence. Enhanced fields may
    organize or clarify context but must NOT introduce mandatory acceptance criteria
    beyond the base Requirement. If they conflict, the base Requirement wins.
18. Reasons must point to concrete evidence or a concrete omission in this case.
19. If information required for THIS case's stated scenario is missing, reduce the
    score; do not invent it.
20. Strengths, weaknesses and recommendations must be specific to this case.
21. Only the primary matched Requirement IDs define traceability/coverage.
    You may cite an explicitly listed supporting Requirement for a relevant
    corroborating fact, but never treat it as a primary scored objective.
22. Recommendations must be actionable.
23. Do NOT calculate or return a final total score. Python will calculate it.
24. Return only the object required by the JSON Schema.

============================================================
MANDATORY DIMENSION OWNERSHIP AND NON-DUPLICATIVE DEDUCTIONS
============================================================
A. Independently judge each dimension. For any identified weakness, first
   identify the primary dimension whose criterion it violates.
B. Alignment: judge the correctness of the source-backed business objective;
   an unverified exact error-message STRING by itself belongs to Expected
   Result Quality, not Alignment, if the underlying condition is aligned.
C. Steps: Tab-out, focus changes and Submit may be tester actions. Do NOT
   deduct solely because the Requirement does not prescribe those actions.
   Deduct if the described steps do not actually exercise the claimed rule,
   omit essential data/action, or fail to yield a testable observation.
D. Expected Result: evaluate whether the core observable outcome is supported;
   distinguish that from exact UI wording or invented postconditions.
E. Preconditions & Test Data: judge necessary reproducible setup, fixtures
   and condition isolation; do not transfer these deductions to Traceability.
F. Traceability: judge correct PRIMARY Requirement ID(s) and objective linkage
   alone. Full marks are possible for correct mapping regardless of an
   unrelated steps/wording defect. No habitual 9/10 or fixed score template.
G. Clarity & Consistency: judge separate internal contradictions, unresolved
   placeholders and ambiguity; unsupported exact wording alone is not an
   additional clarity deduction when the text is otherwise coherent.
H. A single issue may lower multiple dimensions ONLY when it independently
   impairs each of their distinct criteria. In each affected dimension, state
   the additional concrete impact. Do not cite one isolated issue as the sole
   deduction rationale across several dimensions.
I. Do not force any score upward or downward to match a preferred Human/AI
   ranking, previous mean, target distribution, or score consistency pattern.

""".strip()

    def _build_batch_prompt(
        self,
        test_cases: list[dict[str, Any]],
        is_retry: bool = False,
    ) -> str:
        (
            relevant_requirements,
            prepared_cases,
        ) = self._prepare_batch_payload(
            test_cases
        )

        requirements_text = json.dumps(
            relevant_requirements,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

        cases_text = json.dumps(
            prepared_cases,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

        rules_text = json.dumps(
            self.rules,
            ensure_ascii=False,
            indent=2,
            default=str,
        )

        retry_instruction = (
            """
This is a RETRY batch containing cases that were missing from earlier
batch output. You MUST return one evaluation result for EVERY case in
this batch. Do not omit any case_id.
""".strip()
            if is_retry
            else
            """
This is a normal batch evaluation. You MUST return one evaluation result
for EVERY case in this batch. Do not omit any case_id.
""".strip()
        )

        return f"""
You are evaluating a batch of banking UAT test cases.

Evaluate EACH UAT case independently according to the exact rubric.

{retry_instruction}

============================================================
RELEVANT SOURCE REQUIREMENTS FOR THIS BATCH
============================================================
{requirements_text}

============================================================
UAT TEST CASE BATCH
============================================================
{cases_text}

============================================================
EVALUATION RUBRIC
============================================================
{rules_text}

============================================================
MANDATORY BATCH SCORING RULES
============================================================
1. Evaluate every input UAT case independently.
2. Return exactly one result for every input case_id.
3. Preserve each input case_id exactly.
4. For EACH case, 'requirement_ids' are its PRIMARY scoring, alignment and
   traceability scope. 'supporting_requirement_ids' are an explicit per-case
   whitelist of candidate CORROBORATING evidence, not extra objectives.
5. Other Requirements shown in this batch are transport data only. Use only
   primary IDs and the separately listed supporting IDs for the current case;
   never leak evidence between cases in the same batch.
6. A supporting Requirement can clarify an explicitly relevant prerequisite or
   expected behavior ONLY if the text confirms applicability. Its presence alone
   does not justify a new business rule, full-process expectation, or extra credit.
   Never cite unlisted Requirement IDs.
7. Do not use external banking knowledge, industry best practices,
   common system behavior, or unstated assumptions as scoring requirements.
8. Score only evidence explicitly present in THAT Case, its primary matched
   Requirement(s), its explicitly linked supporting Requirement(s), and the Rubric.
   Support cannot extend the primary test objective or override authoritative Base.
9. Do not require one UAT case to cover every sibling scenario or every independent
   acceptance point in a broader Requirement unless that evidence is necessary for
   the specific scenario and expected result that THAT case claims to verify.
10. If something would be considered good practice but is not required
    by the matched Requirement or the Evaluation Rubric,
    do not deduct points for it.
11. Preserve qualification language in the Requirement. Words such as
    "原则上", "通常", "一般", "可能", "may", "generally", "normally", and
    similar qualifiers must NOT be silently converted into absolute rules.
    If a case converts a qualified or unresolved statement into a definite business
    rule, that is a valid weakness; otherwise do not score it as absolute.
12. TBD / 待确认 / 未明确 evidence excluded from the normalized Requirement context
    must not be treated as a missing mandatory assertion.
13. Requirement Alignment and Scenario Coverage is a CASE-LEVEL measure. For each case,
    judge whether THAT case sufficiently covers the specific scenario it claims to test.
    Do NOT deduct because other sibling scenarios, boundary values, equivalence classes,
    positive cases, negative cases, or independent objectives are handled elsewhere.
14. Do not require exact screen paths, exact UI wording, production-like account
    numbers, or other implementation details unless explicitly required by THAT case's
    matched Requirement or genuinely necessary to execute or judge THAT scenario.
15. Concrete illustrative test data must not be penalized merely because the source
    Requirement does not prescribe that exact value, provided it does not contradict
    the Requirement and is not asserted as a mandatory business rule or expected
    system behavior.
16. Do not reward verbosity by itself and do not penalize concise cases merely for
    being concise. Score the presence, correctness, executability, and observability of
    information needed for THAT scenario.
17. If a normalized Requirement contains a base_requirement_authority object, treat it
    as the authoritative original Requirement evidence. Enhanced fields may organize or
    clarify context but must NOT add mandatory acceptance criteria beyond the base
    Requirement. If they conflict, the base Requirement wins.
18. Never merge two cases into one result.
19. Never omit a case because it looks similar to another case.
20. Evaluate every rubric dimension exactly once for every case.
21. Use the exact rubric dimension names.
22. Each dimension score must be between 0 and its rubric max_score.
23. Do not award full marks unless clearly justified by the case content
    AND its own matched source Requirement(s).
24. Reasons must point to concrete evidence or a concrete omission in THAT case.
25. If information required for THAT case's stated scenario is missing, reduce the
    score; do not invent information.
26. Strengths, weaknesses and recommendations must be specific to THAT case.
27. Recommendations must be actionable.
28. Do NOT calculate or return final total scores. Python will calculate totals.
29. The "results" array must contain one object per input case.
30. Return only the JSON object required by the JSON Schema.

============================================================
MANDATORY DIMENSION OWNERSHIP AND NON-DUPLICATIVE DEDUCTIONS
============================================================
A. Independently judge each dimension. For any identified weakness, first
   identify the primary dimension whose criterion it violates.
B. Alignment: judge the correctness of the source-backed business objective;
   an unverified exact error-message STRING by itself belongs to Expected
   Result Quality, not Alignment, if the underlying condition is aligned.
C. Steps: Tab-out, focus changes and Submit may be tester actions. Do NOT
   deduct solely because the Requirement does not prescribe those actions.
   Deduct if the described steps do not actually exercise the claimed rule,
   omit essential data/action, or fail to yield a testable observation.
D. Expected Result: evaluate whether the core observable outcome is supported;
   distinguish that from exact UI wording or invented postconditions.
E. Preconditions & Test Data: judge necessary reproducible setup, fixtures
   and condition isolation; do not transfer these deductions to Traceability.
F. Traceability: judge correct PRIMARY Requirement ID(s) and objective linkage
   alone. Full marks are possible for correct mapping regardless of an
   unrelated steps/wording defect. No habitual 9/10 or fixed score template.
G. Clarity & Consistency: judge separate internal contradictions, unresolved
   placeholders and ambiguity; unsupported exact wording alone is not an
   additional clarity deduction when the text is otherwise coherent.
H. A single issue may lower multiple dimensions ONLY when it independently
   impairs each of their distinct criteria. In each affected dimension, state
   the additional concrete impact. Do not cite one isolated issue as the sole
   deduction rationale across several dimensions.
I. Do not force any score upward or downward to match a preferred Human/AI
   ranking, previous mean, target distribution, or score consistency pattern.

""".strip()

    # =========================================================
    # Python-side validation
    # =========================================================

    def _validate_result(
        self,
        result: dict[str, Any],
        test_case: dict[str, Any],
    ) -> dict[str, Any]:
        raw_dimensions = result.get(
            "dimensions",
            [],
        )

        if not isinstance(
            raw_dimensions,
            list,
        ):
            raw_dimensions = []

        raw_by_name: dict[
            str,
            dict[str, Any],
        ] = {}

        for item in raw_dimensions:
            if not isinstance(
                item,
                dict,
            ):
                continue

            name = str(
                item.get(
                    "name",
                    "",
                )
            ).strip()

            if (
                name
                and name not in raw_by_name
            ):
                raw_by_name[
                    name
                ] = item

        validated_dimensions = []
        total_score = 0.0
        max_total = 0.0

        for rubric in self.rules[
            "dimensions"
        ]:
            name = str(
                rubric[
                    "name"
                ]
            ).strip()

            max_score = float(
                rubric[
                    "max_score"
                ]
            )

            max_total += max_score

            raw = raw_by_name.get(
                name,
                {},
            )

            try:
                score = float(
                    raw.get(
                        "score",
                        0,
                    )
                )
            except (
                TypeError,
                ValueError,
            ):
                score = 0.0

            score = max(
                0.0,
                min(
                    score,
                    max_score,
                ),
            )

            reason = str(
                raw.get(
                    "reason",
                    "CodeBuddy did not return a reason for this dimension.",
                )
            ).strip()

            validated_dimensions.append({
                "name": name,
                "score": round(
                    score,
                    2,
                ),
                "max_score": round(
                    max_score,
                    2,
                ),
                "reason": reason,
            })

            total_score += score

        configured_total = self.rules.get(
            "total_score"
        )

        if configured_total is not None:
            try:
                configured_total = float(
                    configured_total
                )
            except (
                TypeError,
                ValueError,
            ):
                configured_total = None

        total_scale = (
            configured_total
            if (
                configured_total
                and configured_total > 0
            )
            else max_total
        )

        if max_total > 0:
            percentage = (
                total_score
                / max_total
                * 100
            )
        else:
            percentage = 0.0

        normalized_total = (
            percentage
            / 100
            * total_scale
        )

        final_result = {
            "case_id": self._case_id(
                test_case
            ),
            "requirement_ids": (
                self._case_requirement_ids(
                    test_case
                )
            ),
            "requirement_match": (
                str(
                    test_case.get(
                        "_evaluation_requirement_match",
                        "unknown",
                    )
                ).lower()
            ),
            "total_score": round(
                normalized_total,
                2,
            ),
            "max_score": round(
                total_scale,
                2,
            ),
            "percentage": round(
                percentage,
                2,
            ),
            "dimensions": (
                validated_dimensions
            ),
            "strengths": self._clean_string_list(
                result.get(
                    "strengths"
                )
            ),
            "weaknesses": self._clean_string_list(
                result.get(
                    "weaknesses"
                )
            ),
            "recommendations": self._validate_recommendations(
                result.get(
                    "recommendations"
                )
            ),
            "evaluation_rubric_name": str(
                self.rules.get(
                    "name",
                    "",
                )
                or ""
            ),
            "evaluation_rubric_version": str(
                self.rules.get(
                    "version",
                    "",
                )
                or ""
            ),
        }

        return final_result

    @staticmethod
    def _clean_string_list(
        value: Any,
    ) -> list[str]:
        if not isinstance(
            value,
            list,
        ):
            return []

        cleaned = []

        for item in value:
            text = str(
                item
            ).strip()

            if text:
                cleaned.append(
                    text
                )

        return cleaned

    @classmethod
    def _validate_recommendations(cls, value: Any) -> list[str]:
        """Remove demonstrably no-op text corrections; never modify scores."""
        recommendations = cls._clean_string_list(value)
        valid: list[str] = []
        quoted = r"['\"‘’“”`]"

        for recommendation in recommendations:
            # E.g. "Correct the '留空' typo to '留空'."
            # Restrict filtering to explicit correction/replacement instructions;
            # ordinary recommendations may legitimately quote a word twice.
            correction = re.search(
                rf"\b(?:correct|replace|change|fix)\b[^\n]{{0,120}}?"
                rf"{quoted}([^'\"‘’“”`\n]+){quoted}"
                rf"[^\n]{{0,60}}?\s+(?:to|with|into)\s+"
                rf"{quoted}([^'\"‘’“”`\n]+){quoted}",
                recommendation,
                flags=re.IGNORECASE,
            )
            chinese_correction = re.search(
                r"(?:将|把)[‘'\"“]([^‘’'\"“”\n]+)[’'\"”]"
                r"\s*(?:修改为|改为|替换为|更正为|改成)\s*"
                r"[‘'\"“]([^‘’'\"“”\n]+)[’'\"”]",
                recommendation,
            )
            arrow_correction = re.search(
                rf"{quoted}([^'\"‘’“”`\n]+){quoted}\s*(?:->|→|⇒)\s*"
                rf"{quoted}([^'\"‘’“”`\n]+){quoted}",
                recommendation,
            )
            match = correction or chinese_correction or arrow_correction
            if match and match.group(1).strip() == match.group(2).strip():
                continue
            valid.append(recommendation)

        return valid

    def _missing_or_invalid_dimensions(self, raw_result: dict[str, Any] | None) -> list[str]:
        """Missing/invalid fields warrant one single-case retry, not an immediate zero."""
        expected = self.rules["dimensions"]
        if not isinstance(raw_result, dict):
            return [str(d["name"]) for d in expected]
        raw_dims = raw_result.get("dimensions")
        if not isinstance(raw_dims, list):
            return [str(d["name"]) for d in expected]
        counts: dict[str, list[dict[str, Any]]] = {}
        for item in raw_dims:
            if isinstance(item, dict):
                counts.setdefault(str(item.get("name", "")).strip(), []).append(item)
        missing = []
        for d in expected:
            name = str(d["name"]).strip()
            entries = counts.get(name, [])
            if len(entries) != 1:
                missing.append(name)
                continue
            item = entries[0]
            value = item.get("score")
            reason = item.get("reason")
            try:
                valid = (not isinstance(value, bool) and value is not None
                         and math.isfinite(float(value))
                         and 0 <= float(value) <= float(d["max_score"]))
            except (ValueError, TypeError):
                valid = False
            if not valid or not isinstance(reason, str) or not reason.strip():
                missing.append(name)
        return missing

    def _merge_scoring_after_retry(
        self, initial: dict[str, Any] | None, retry: dict[str, Any] | None
    ) -> tuple[dict[str, Any], list[str]]:
        """Prefer valid retry scores; otherwise retain valid initial scores; zero unresolved only."""
        def usable_map(obj: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
            if not isinstance(obj, dict):
                return {}
            items = obj.get("dimensions", [])
            if not isinstance(items, list):
                return {}
            out: dict[str, dict[str, Any]] = {}
            for item in items:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name", "")).strip()
                if name not in out:
                    out[name] = item
            return out

        initial_map, retry_map = usable_map(initial), usable_map(retry)
        dims = []
        zeroed = []
        for rubric in self.rules["dimensions"]:
            name = str(rubric["name"]).strip()
            chosen = None
            for candidate in (retry_map.get(name), initial_map.get(name)):
                if candidate is None:
                    continue
                value, reason = candidate.get("score"), candidate.get("reason")
                try:
                    valid = (not isinstance(value, bool) and value is not None
                             and math.isfinite(float(value))
                             and 0 <= float(value) <= float(rubric["max_score"]))
                except (TypeError, ValueError):
                    valid = False
                if valid and isinstance(reason, str) and reason.strip():
                    chosen = candidate
                    break
            if chosen is None:
                zeroed.append(name)
                chosen = {
                    "name": name, "score": 0,
                    "max_score": rubric["max_score"],
                    "reason": "CodeBuddy did not return a valid score and reason for this dimension after one single-case retry; assigned 0 by fallback policy (not a quality judgement).",
                }
            dims.append(chosen)
        merged = dict(initial or retry or {})
        merged["dimensions"] = dims
        for field in ("strengths", "weaknesses", "recommendations"):
            if not isinstance(merged.get(field), list):
                merged[field] = (retry or {}).get(field, []) if isinstance((retry or {}).get(field), list) else []
        return merged, zeroed

    # =========================================================
    # Single-case API
    # =========================================================

    def score_case(
        self,
        test_case: dict[str, Any],
    ) -> dict[str, Any]:
        """
        单条评分接口仍然保留。
        score_cases() 默认不会逐条调用，而是走批量评分。
        """
        case_id = self._case_id(
            test_case
        )

        print(
            "[UAT Scoring] "
            f"Single-case scoring: {case_id}"
        )

        blinded_case = (
            self._blind_case_for_scoring(
                test_case,
                "EVAL-001",
            )
        )

        prompt = self._build_prompt(
            blinded_case
        )

        raw_result = (
            self.client.generate_structured(
                prompt=prompt,
                schema=self.schema,
            )
        )

        return self._validate_result(
            result=raw_result,
            test_case=test_case,
        )

    # =========================================================
    # Batch API
    # =========================================================

    def _score_batch_raw(
        self,
        test_cases: list[dict[str, Any]],
        *,
        is_retry: bool = False,
    ) -> list[dict[str, Any]]:
        """
        调用一次 CodeBuddy 对一批 Case 评分。

        注意：
        这里不为漏掉的 case 创建 error。
        因为 score_cases() 会在所有正常批次完成后统一找漏评，
        然后再统一补评。
        """
        if not test_cases:
            return []

        mode = (
            "RETRY"
            if is_retry
            else "NORMAL"
        )

        case_ids = [
            self._case_id(
                case,
                fallback=f"CASE-{index}",
            )
            for index, case in enumerate(
                test_cases,
                start=1,
            )
        ]

        blind_ids = [
            f"EVAL-{index:03d}"
            for index in range(
                1,
                len(test_cases) + 1,
            )
        ]

        blinded_cases = [
            self._blind_case_for_scoring(
                case,
                blind_id,
            )
            for case, blind_id in zip(
                test_cases,
                blind_ids,
            )
        ]

        print(
            "[UAT Scoring] "
            f"{mode} batch call: "
            f"{len(test_cases)} cases -> "
            f"{case_ids}"
        )

        raw_response = (
            self.client.generate_structured(
                prompt=self._build_batch_prompt(
                    blinded_cases,
                    is_retry=is_retry,
                ),
                schema=self.batch_schema,
            )
        )

        raw_results = raw_response.get(
            "results",
            []
        )

        if not isinstance(
            raw_results,
            list,
        ):
            raise RuntimeError(
                "CodeBuddy batch response 中的 results 不是 list。"
            )

        # 评分模型只看到临时 EVAL-xxx ID；这里再映射回原始 Case。
        expected_ids = set(
            blind_ids
        )

        result_by_id: dict[
            str,
            dict[str, Any],
        ] = {}

        for item in raw_results:
            if not isinstance(
                item,
                dict,
            ):
                continue

            returned_case_id = str(
                item.get(
                    "case_id",
                    "",
                )
            ).strip()

            if (
                returned_case_id
                and returned_case_id in expected_ids
                and returned_case_id not in result_by_id
            ):
                result_by_id[
                    returned_case_id
                ] = item

        validated_results = []

        for index, (
            test_case,
            blind_id,
        ) in enumerate(
            zip(
                test_cases,
                blind_ids,
            ),
            start=1,
        ):
            raw_item = result_by_id.get(
                blind_id
            )

            missing = self._missing_or_invalid_dimensions(raw_item)
            retry_raw = None
            if missing:
                print(f"[UAT Scoring] Incomplete {self._case_id(test_case)}: "
                      f"{missing}; retrying this case ONCE")
                try:
                    retry_raw = self.client.generate_structured(
                        prompt=self._build_prompt(blinded_cases[index - 1]),
                        schema=self.schema,
                    )
                except Exception as exc:
                    print(f"[UAT Scoring] Single-case retry failed "
                          f"{self._case_id(test_case)}: {exc}")
                raw_item, zeroed = self._merge_scoring_after_retry(raw_item, retry_raw)
            else:
                zeroed = []
            validated = self._validate_result(result=raw_item, test_case=test_case)
            if missing:
                validated["score_retry_attempted"] = True
                validated["score_fallback_zero_dimensions"] = zeroed
            if zeroed:
                # Missing AI scores are a technical failure, NOT a zero-quality
                # judgement. Let the existing retry/split/error path handle it.
                validated["error"] = (
                    "评分维度经单 Case 重试仍缺失或无效："
                    + ", ".join(zeroed)
                )
                validated["total_score"] = None
                validated["percentage"] = None
            validated_results.append(validated)

        print(
            "[UAT Scoring] "
            f"{mode} batch returned "
            f"{len(validated_results)}/{len(test_cases)} cases"
        )

        return validated_results

    # =========================================================
    # All cases: normal batches -> global missing retry
    # =========================================================

    def score_cases(
        self,
        test_cases: list[dict[str, Any]],
        progress_callback: (
            Callable[
                [int, int, str],
                None,
            ]
            | None
        ) = None,
        batch_size: int | None = None,
    ) -> list[dict[str, Any]]:
        """
        Resilient scoring：
        - Prompt-aware，自适应 <=10 Case / Batch；
        - 成功结果立即保留；
        - 失败组先增加 timeout 同组重试 1 次；
        - 仍失败递归拆半；
        - 单 Case 最终失败才生成 error result；
        - 已成功 Case 不会因为其他 Case 失败而重新评分。
        """
        test_cases = list(
            test_cases
            or []
        )

        if not test_cases:
            return []

        effective_batch_size = max(
            1,
            min(
                int(
                    self.batch_size
                    if batch_size is None
                    else batch_size
                ),
                self.MAX_CASES_PER_BATCH,
            ),
        )

        ordered_case_ids: list[str] = []
        case_by_id: dict[str, dict[str, Any]] = {}
        duplicate_ids: set[str] = set()

        for index, test_case in enumerate(
            test_cases,
            start=1,
        ):
            case_id = self._case_id(
                test_case,
                fallback=f"CASE-{index}",
            )
            if case_id in case_by_id:
                duplicate_ids.add(case_id)
            ordered_case_ids.append(case_id)
            case_by_id[case_id] = test_case

        if duplicate_ids:
            raise ValueError(
                "UAT Case 中存在重复 case_id，无法可靠合并评分："
                + ", ".join(
                    sorted(duplicate_ids)
                )
            )

        result_by_id: dict[str, dict[str, Any]] = {}
        last_error_by_id: dict[str, str] = {}
        total_cases = len(test_cases)
        original_timeout = max(
            1,
            int(
                getattr(
                    self.client,
                    "timeout",
                    600,
                )
            ),
        )

        def notify(label: str) -> None:
            if progress_callback is None:
                return
            try:
                progress_callback(
                    len(result_by_id),
                    total_cases,
                    label,
                )
            except Exception:
                pass

        def make_error_result(
            case_id: str,
            message: str,
        ) -> dict[str, Any]:
            failed_case = case_by_id[case_id]
            return {
                "case_id": case_id,
                "requirement_ids": (
                    self._case_requirement_ids(
                        failed_case
                    )
                ),
                "requirement_match": str(
                    failed_case.get(
                        "_evaluation_requirement_match",
                        "unknown",
                    )
                ).lower(),
                "total_score": None,
                "max_score": self.rules.get(
                    "total_score",
                    100,
                ),
                "percentage": None,
                "dimensions": [],
                "strengths": [],
                "weaknesses": [],
                "recommendations": [],
                "error": message,
            }

        def process_group(
            group: list[dict[str, Any]],
            *,
            depth: int = 0,
        ) -> None:
            group = [
                case
                for case in group
                if self._case_id(case)
                not in result_by_id
            ]

            if not group:
                return

            group_ids = [
                self._case_id(case)
                for case in group
            ]

            prompt_metrics = self.estimate_batch_workload(
                group,
                is_retry=(depth > 0),
            )

            if (
                len(group) > 1
                and bool(
                    prompt_metrics.get(
                        "over_target",
                        False,
                    )
                )
            ):
                middle = max(
                    1,
                    len(group) // 2,
                )
                print(
                    "[UAT Scoring] PROMPT BUDGET PRE-SPLIT",
                    "| Prompt chars:",
                    prompt_metrics.get("prompt_chars"),
                    "| Workload chars:",
                    prompt_metrics.get("estimated_total_chars"),
                    "| Left:",
                    [self._case_id(case) for case in group[:middle]],
                    "| Right:",
                    [self._case_id(case) for case in group[middle:]],
                )
                process_group(
                    group[:middle],
                    depth=depth + 1,
                )
                process_group(
                    group[middle:],
                    depth=depth + 1,
                )
                return

            # Small batch 从较合理的 timeout 开始，失败后再增加。
            current_timeout = min(
                original_timeout,
                600,
            )
            same_group_retry = 0
            last_exception: Exception | None = None

            while True:
                self.client.timeout = current_timeout

                notify(
                    "Scoring Batch "
                    + ", ".join(group_ids)
                    + f" | Depth={depth} | Retry={same_group_retry}"
                )

                try:
                    batch_results = self._score_batch_raw(
                        group,
                        is_retry=(
                            depth > 0
                            or same_group_retry > 0
                        ),
                    )
                except Exception as exc:
                    last_exception = exc
                    batch_results = []

                returned_by_id = {
                    str(
                        result.get(
                            "case_id",
                            "",
                        )
                        or ""
                    ).strip(): result
                    for result in batch_results
                    if isinstance(result, dict)
                    and str(
                        result.get(
                            "case_id",
                            "",
                        )
                        or ""
                    ).strip()
                }

                unresolved: list[dict[str, Any]] = []

                for case in group:
                    case_id = self._case_id(case)
                    result = returned_by_id.get(
                        case_id
                    )

                    if (
                        isinstance(result, dict)
                        and not result.get("error")
                        and isinstance(
                            result.get("percentage"),
                            (int, float),
                        )
                    ):
                        result_by_id[case_id] = result
                    else:
                        if isinstance(result, dict):
                            last_error_by_id[
                                case_id
                            ] = str(
                                result.get(
                                    "error",
                                    "",
                                )
                                or ""
                            )
                        unresolved.append(case)

                if not unresolved:
                    self.client.timeout = original_timeout
                    return

                # 用户要求：失败先增加时间重跑失败数据，成功数据不重跑。
                if same_group_retry < 1:
                    same_group_retry += 1
                    current_timeout = max(
                        current_timeout + 60,
                        int(current_timeout * 1.5),
                    )
                    group = unresolved
                    group_ids = [
                        self._case_id(case)
                        for case in group
                    ]
                    print(
                        "[UAT Scoring] CALL FAILED/MISSING -> "
                        "INCREASE TIMEOUT RETRY",
                        "| Cases:",
                        group_ids,
                        "| New Timeout:",
                        current_timeout,
                    )
                    continue

                self.client.timeout = original_timeout

                if len(unresolved) > 1:
                    middle = max(
                        1,
                        len(unresolved) // 2,
                    )
                    print(
                        "[UAT Scoring] FAILED -> RECURSIVE SPLIT",
                        "| Left:",
                        [
                            self._case_id(case)
                            for case in unresolved[:middle]
                        ],
                        "| Right:",
                        [
                            self._case_id(case)
                            for case in unresolved[middle:]
                        ],
                    )
                    process_group(
                        unresolved[:middle],
                        depth=depth + 1,
                    )
                    process_group(
                        unresolved[middle:],
                        depth=depth + 1,
                    )
                    return

                case = unresolved[0]
                case_id = self._case_id(case)
                message = (
                    last_error_by_id.get(case_id)
                    or (
                        str(last_exception)
                        if last_exception is not None
                        else (
                            "CodeBuddy 在加时重试并缩小到单 Case 后"
                            "仍未返回有效评分结果。"
                        )
                    )
                )
                result_by_id[case_id] = (
                    make_error_result(
                        case_id,
                        message,
                    )
                )
                notify(
                    f"{case_id} 最终未评分，其他成功 Case 已保留。"
                )
                return

        initial_batches = self._plan_prompt_aware_batches(
            test_cases,
            effective_batch_size,
        )

        print(
            "[UAT Scoring] Prompt-aware plan:",
            len(initial_batches),
            "batch(es)",
            "| Max Cases/Batch:",
            effective_batch_size,
            "| Prompt Target:",
            self.TARGET_PROMPT_CHARS,
            "| Workload Target:",
            self.TARGET_TOTAL_WORKLOAD_CHARS,
        )

        for initial_batch in initial_batches:
            process_group(
                initial_batch
            )

        self.client.timeout = original_timeout

        final_results = [
            result_by_id[case_id]
            for case_id in ordered_case_ids
        ]

        unresolved_count = sum(
            1
            for result in final_results
            if result.get("error")
        )

        print(
            "[UAT Scoring] Evaluation complete:",
            len(final_results),
            "cases | unresolved errors:",
            unresolved_count,
        )

        return final_results

