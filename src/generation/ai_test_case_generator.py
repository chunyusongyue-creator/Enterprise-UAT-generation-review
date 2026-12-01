import copy
import json
from collections import Counter

from src.models.requirement import Requirement
from src.models.test_case import TestCase
from src.llm.codebuddy_client import CodeBuddyClient


class UnrepairableTestCaseError(RuntimeError):
    """修复后仍缺乏关键业务依据：调用方必须按 Gap/人工复核处理。"""

    def __init__(
        self,
        test_case_id: str,
        requirement_id: str,
        reason: str,
        missing_information: list[str],
    ) -> None:
        self.test_case_id = test_case_id
        self.requirement_id = requirement_id
        self.reason = reason
        self.missing_information = missing_information
        super().__init__(f"无法修复 Test Case {test_case_id}: {reason}")


class AITestCaseGenerator:
    """
    Document-level adaptive UAT generator.

    The outer workflow may split target Requirements into adaptive batches.
    Every batch still receives the complete document Requirement context for
    cross-Requirement support checks, while Python owns deterministic validation,
    global ordering, and final Test Case numbering.

    If Semantic Review identifies a specific problematic Test Case,
    selective regeneration repairs only that Test Case while preserving
    its original test_case_id and leaving all other Test Cases unchanged.
    """

    # 用于 CodeBuddy CLI --system-prompt。
    # 目标：替换通用 Coding Agent 的庞大系统提示，
    # 只保留 UAT 生成真正需要的职责与事实边界。
    SYSTEM_PROMPT = (
        "You are a UAT test-case generation engine. "
        "Use only the Requirements explicitly supplied in the user prompt "
        "as business truth. Never invent unstated business rules, thresholds, "
        "field definitions, state transitions, interfaces, pages, APIs, "
        "databases, or implementation details. "
        "If information is missing, do not invent it. Before declaring any Full Requirement Gap, "
        "search the complete supplied Requirements set for an explicit source-supported rule that "
        "unambiguously applies to the same business object, field, condition, role, or process. "
        "A rule does not need to be repeated inside the current Requirement to remain valid source truth. "
        "If another Requirement supplies an applicable PASS/FAIL rule, use that rule and do not classify "
        "the supported objective as a Gap. If only part of the current Requirement remains blocked, use "
        "Partial Gap rather than Full Gap. Treat information as a Requirement Gap only when the missing "
        "business decision blocks an objective PASS/FAIL judgement after this document-level check; "
        "otherwise omit the unsupported detail and test the stated business behavior. "
        "Treat acceptance_criteria as source-backed verification objectives within their "
        "parent Requirement. Examine every criterion; cover distinct, objectively testable "
        "criteria with the minimum sufficient non-duplicate cases, without a fixed per-Requirement "
        "case-count cap. One case may verify multiple compatible criteria if each outcome is "
        "observable. Never invent missing rules or treat a merely ungenerated case as a Gap. "
        "Do not read project files or use external tools. "
        "Return only structured JSON that matches the supplied JSON Schema."
    )

    # 不对单个 Requirement 设置固定 Test Case 数量上限。
    # 按源 Requirements / Acceptance Criteria 中独立且可判定的测试目标生成最小充分集。
    # 整个 Batch 仍受 OUTPUT_SCHEMA.test_cases.maxItems 技术保护（见下文）。

    # Prompt-aware Batch Guard。Generator 仍以 complexity 为主，
    # Prompt/预计输出大小作为第二层保护，避免“小 Batch + 超大 Context”。
    MAX_REQUIREMENTS_PER_CALL = 12
    TARGET_PROMPT_CHARS = 52000
    HARD_PROMPT_CHARS = 70000
    ESTIMATED_OUTPUT_CHARS_PER_REQUIREMENT = 6200
    ESTIMATED_OUTPUT_CHARS_PER_ACCEPTANCE_CRITERION = 1800
    TARGET_TOTAL_WORKLOAD_CHARS = 90000
    STATIC_PROMPT_OVERHEAD_CHARS = 9000

    OUTPUT_SCHEMA = {
        "type": "object",
        "properties": {
            "test_cases": {
                "type": "array",
                "minItems": 0,
                "maxItems": 300,
                "items": {
                    "type": "object",
                    "properties": {
                        "requirement_id": {"type": "string"},
                        "test_type": {
                            "type": "string",
                            "enum": ["Positive", "Negative", "Boundary"],
                        },
                        "scenario": {"type": "string"},
                        "preconditions": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "test_data": {
                            "type": "object",
                            "additionalProperties": {"type": "string"},
                        },
                        "test_steps": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                        "expected_result": {"type": "string"},
                        "priority": {
                            "type": "string",
                            "enum": ["High", "Medium", "Low"],
                        },
                        # Optional so a model that omits them cannot fail an
                        # otherwise valid batch. Filled in the same call.
                        "ac_ref": {"type": "string"},
                        "ac_reason": {"type": "string"},
                    },
                    "required": [
                        "requirement_id",
                        "test_type",
                        "scenario",
                        "preconditions",
                        "test_data",
                        "test_steps",
                        "expected_result",
                        "priority",
                    ],
                },
            },
            "requirement_gaps": {
                "type": "array",
                "minItems": 0,
                "maxItems": 300,
                "items": {
                    "type": "object",
                    "properties": {
                        "requirement_id": {
                            "type": "string"
                        },
                        "gap_scope": {
                            "type": "string",
                            "enum": [
                                "Full",
                                "Partial"
                            ]
                        },
                        "reason": {
                            "type": "string"
                        },
                        "missing_information": {
                            "type": "array",
                            "items": {
                                "type": "string"
                            }
                        }
                    },
                    "required": [
                        "requirement_id",
                        "gap_scope",
                        "reason",
                        "missing_information"
                    ]
                }
            }
        },
        "required": [
            "test_cases",
            "requirement_gaps"
        ],
    }

    # =====================================================
    # Selective Regeneration 单案例输出 Schema
    #
    # 不要求模型返回 test_case_id：
    # Python 会保留原 test_case_id，保证 Traceability 稳定。
    # =====================================================

    SELECTIVE_OUTPUT_SCHEMA = {
        "type": "object",
        "properties": {
            "repair_status": {
                "type": "string",
                "enum": ["repaired", "unrepairable"],
            },
            "unrepairable_reason": {"type": "string"},
            "missing_information": {
                "type": "array",
                "items": {"type": "string"},
            },
            "test_case": {
                "type": "object",
                "properties": {
                    "requirement_id": {"type": "string"},
                    "test_type": {
                        "type": "string",
                        "enum": ["Positive", "Negative", "Boundary"],
                    },
                    "scenario": {"type": "string"},
                    "preconditions": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "test_data": {
                        "type": "object",
                        "additionalProperties": {"type": "string"},
                    },
                    "test_steps": {
                        "type": "array",
                        "items": {"type": "string"},
                    },
                    "expected_result": {"type": "string"},
                    "priority": {
                        "type": "string",
                        "enum": ["High", "Medium", "Low"],
                    },
                    "ac_ref": {"type": "string"},
                    "ac_reason": {"type": "string"},
                },
                "required": [
                    "requirement_id",
                    "test_type",
                    "scenario",
                    "preconditions",
                    "test_data",
                    "test_steps",
                    "expected_result",
                    "priority",
                ],
            }
        },
        "required": ["repair_status"],
    }

    def __init__(self, client: CodeBuddyClient) -> None:
        self.client = client

        # 最近一次批量生成识别出的 Requirement Gap。
        #
        # 不把 Gap 伪装成 Test Case：
        # - Test Case 只保存真正可执行/可判定的 UAT；
        # - Gap 单独记录，交给 Coverage / Reviewer / Human Review。
        self.last_requirement_gaps: list[dict] = []

    @staticmethod
    def _build_requirements_payload(
        requirements: list[Requirement],
    ) -> list[dict]:
        """
        Convert all Requirement objects to a compact JSON payload.

        保留全部业务语义字段，但：
        - 不传 source_section（它是来源定位信息，不是 UAT 业务事实）
        - 空字符串 / 空列表不写入 JSON
        - 不删除任何非空业务事实
        """

        payload: list[dict] = []

        for requirement in requirements:

            raw_item = {
                "requirement_id": requirement.requirement_id,
                "title": requirement.title,
                "description": requirement.description,
                "requirement_type": requirement.requirement_type,
                "user_roles": requirement.user_roles,
                "preconditions": requirement.preconditions,
                "business_process": requirement.business_process,
                "business_rules": requirement.business_rules,
                "inputs": requirement.inputs,
                "outputs": requirement.outputs,
                "normal_scenarios": requirement.normal_scenarios,
                "exception_scenarios": requirement.exception_scenarios,
                "acceptance_criteria": requirement.acceptance_criteria,
            }

            compact_item = {
                key: value
                for key, value in raw_item.items()
                if value not in ("", None, [])
            }

            payload.append(
                compact_item
            )

        return payload

    @classmethod
    def _build_document_support_payload(
        cls,
        all_requirements: list[Requirement],
        target_requirement_ids: set[str],
        *,
        target_requirements: list[Requirement] | None = None,
        review_feedback: dict | None = None,
    ) -> list[dict]:
        """
        优先提供完整的跨 Requirement 业务证据，仅在 Prompt 预算不足时压缩。

        TARGET 的完整内容已位于 TARGET_REQUIREMENTS；在此仅保留 ID 引用，
        避免重复。非 TARGET 的完整内容若在现有 Prompt 和预计输出预算内，
        即使文档超过 12 条也全部保留；否则沿用原有相关度压缩策略。
        估算阶段与真正调用阶段使用同一选择逻辑。
        """
        requirements = list(all_requirements or [])
        targets = list(
            target_requirements
            if target_requirements is not None
            else [
                requirement for requirement in requirements
                if str(requirement.requirement_id) in target_requirement_ids
            ]
        )

        full_document_items = cls._build_requirements_payload(requirements)
        full_support_payload = [
            {
                "requirement_id": str(item["requirement_id"]),
                "context": "TARGET_REQUIREMENT_FULL_CONTENT_IS_PROVIDED_ABOVE",
            }
            if str(item["requirement_id"]) in target_requirement_ids
            else item
            for item in full_document_items
        ]

        full_prompt_chars = (
            len(cls._compact_json(cls._build_requirements_payload(targets)))
            + len(cls._compact_json(full_support_payload))
            + len(cls._compact_json([item.requirement_id for item in targets]))
            + (len(cls._compact_json(review_feedback)) if review_feedback else 0)
            + int(cls.STATIC_PROMPT_OVERHEAD_CHARS)
        )
        estimated_total_chars = (
            full_prompt_chars
            + cls._estimate_output_chars_for_requirements(targets)
        )

        if (
            full_prompt_chars <= cls.TARGET_PROMPT_CHARS
            and estimated_total_chars <= cls.TARGET_TOTAL_WORKLOAD_CHARS
            and full_prompt_chars <= cls.HARD_PROMPT_CHARS
        ):
            return full_support_payload

        def compact_list(value, max_items=5, max_chars=220):
            if not isinstance(value, list):
                return []
            result = []
            for item in value[:max_items]:
                text = str(item or "").strip()
                if text:
                    result.append(text[:max_chars])
            return result

        def normalized_text(requirement: Requirement) -> str:
            values = [
                requirement.title,
                requirement.description,
                requirement.requirement_type,
                *(requirement.business_rules or []),
                *(requirement.outputs or []),
                *(requirement.exception_scenarios or []),
                *(requirement.acceptance_criteria or []),
            ]
            text = " ".join(
                str(value or "").lower()
                for value in values
            )
            # 只保留字母、数字和中文，二元字符片段对中英文都能工作。
            return "".join(
                ch
                for ch in text
                if ch.isalnum()
                or "\u4e00" <= ch <= "\u9fff"
            )[:12000]

        def bigrams(text: str) -> set[str]:
            if len(text) < 2:
                return {text} if text else set()
            return {
                text[index:index + 2]
                for index in range(
                    0,
                    min(len(text) - 1, 6000),
                )
            }

        target_text = "".join(
            normalized_text(requirement)
            for requirement in targets
        )
        target_bigrams = bigrams(target_text)

        scored_candidates: list[tuple[int, int, Requirement]] = []

        for index, requirement in enumerate(requirements):
            requirement_id = str(requirement.requirement_id)
            if requirement_id in target_requirement_ids:
                continue

            candidate_bigrams = bigrams(
                normalized_text(requirement)
            )
            overlap = len(
                target_bigrams
                & candidate_bigrams
            )
            scored_candidates.append(
                (overlap, -index, requirement)
            )

        scored_candidates.sort(
            key=lambda item: (item[0], item[1]),
            reverse=True,
        )

        relevant_ids = {
            str(item[2].requirement_id)
            for item in scored_candidates[:12]
            if item[0] > 0
        }

        payload: list[dict] = []

        for requirement in requirements:
            requirement_id = str(
                requirement.requirement_id
            )

            if requirement_id in target_requirement_ids:
                payload.append({
                    "requirement_id": requirement_id,
                    "context": "TARGET_REQUIREMENT_FULL_CONTENT_IS_PROVIDED_ABOVE",
                })
                continue

            if requirement_id in relevant_ids:
                item = {
                    "requirement_id": requirement_id,
                    "title": str(requirement.title or "")[:160],
                    "description": str(requirement.description or "")[:320],
                    "requirement_type": requirement.requirement_type,
                    "business_rules": compact_list(
                        requirement.business_rules
                    ),
                    "outputs": compact_list(
                        requirement.outputs,
                        max_items=4,
                    ),
                    "exception_scenarios": compact_list(
                        requirement.exception_scenarios,
                        max_items=4,
                    ),
                    "acceptance_criteria": compact_list(
                        requirement.acceptance_criteria
                    ),
                }
            else:
                # 全局索引：让模型知道其他 Requirement 的存在和主题，
                # 但不把其长文本重复塞入每个 Generator Batch。
                item = {
                    "requirement_id": requirement_id,
                    "title": str(requirement.title or "")[:120],
                    "requirement_type": requirement.requirement_type,
                    # 其他候选也保留简要的显式业务判定依据，避免只有标题
                    # 时遗漏跨 Requirement 的支持规则。Prompt 预算仍由
                    # 原有 prompt-aware planner 控制。
                    "business_rules": compact_list(
                        requirement.business_rules, max_items=2, max_chars=160
                    ),
                    "acceptance_criteria": compact_list(
                        requirement.acceptance_criteria, max_items=2, max_chars=160
                    ),
                }

            payload.append({
                key: value
                for key, value in item.items()
                if value not in ("", None, [])
            })

        return payload

    @staticmethod
    def _compact_json(
        value,
    ) -> str:
        """Compact JSON without pretty-print whitespace."""

        return json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
        )

    @classmethod
    def _estimate_output_chars_for_requirements(
        cls, requirements: list[Requirement],
    ) -> int:
        """AC 越多，预计生成输出越大；不将 AC 数量作为硬性生成案例数。"""
        total = 0
        for requirement in requirements:
            criteria = getattr(requirement, "acceptance_criteria", None) or []
            ac_count = len(criteria) if isinstance(criteria, list) else 0
            total += max(
                int(cls.ESTIMATED_OUTPUT_CHARS_PER_REQUIREMENT),
                ac_count * int(cls.ESTIMATED_OUTPUT_CHARS_PER_ACCEPTANCE_CRITERION),
            )
        return total

    def estimate_batch_workload(
        self,
        requirements: list[Requirement],
        *,
        document_requirements: list[Requirement] | None = None,
        review_feedback: dict | None = None,
    ) -> dict[str, int | bool]:
        """
        在真正调用 CodeBuddy 前估算 Generator Batch 工作量。

        使用实际会发送的 Target payload、Document Support payload 与
        Review Feedback 字符数，再加固定 Prompt 规则开销和预计输出量。
        """
        target_requirements = list(requirements or [])
        all_document_requirements = list(
            document_requirements
            if document_requirements is not None
            else target_requirements
        )

        target_ids = [
            requirement.requirement_id
            for requirement in target_requirements
        ]

        target_payload = self._build_requirements_payload(
            target_requirements
        )
        document_payload = self._build_document_support_payload(
            all_document_requirements,
            set(target_ids),
            target_requirements=target_requirements,
            review_feedback=review_feedback,
        )

        target_json = self._compact_json(target_payload)
        document_json = self._compact_json(document_payload)
        ids_json = self._compact_json(target_ids)
        feedback_json = (
            self._compact_json(review_feedback)
            if review_feedback
            else ""
        )

        prompt_chars = (
            len(target_json)
            + len(document_json)
            + len(ids_json)
            + len(feedback_json)
            + int(self.STATIC_PROMPT_OVERHEAD_CHARS)
        )

        estimated_output_chars = (
            self._estimate_output_chars_for_requirements(target_requirements)
        )
        estimated_total_chars = (
            prompt_chars
            + estimated_output_chars
        )

        return {
            "requirement_count": len(target_requirements),
            "target_payload_chars": len(target_json),
            "document_support_chars": len(document_json),
            "prompt_chars": prompt_chars,
            "estimated_output_chars": estimated_output_chars,
            "estimated_total_chars": estimated_total_chars,
            "over_target": bool(
                len(target_requirements) > self.MAX_REQUIREMENTS_PER_CALL
                or prompt_chars > self.TARGET_PROMPT_CHARS
                or estimated_total_chars > self.TARGET_TOTAL_WORKLOAD_CHARS
            ),
            "over_hard_prompt": bool(
                prompt_chars > self.HARD_PROMPT_CHARS
            ),
        }

    @classmethod
    def _build_batch_output_schema(
        cls,
        requirement_count: int,
    ) -> dict:
        """
        Build a request-specific schema for the current target batch.

        The schema preserves the per-call technical output guard only.
        There is no fixed number-of-cases limit per Requirement: the cases
        needed depend on independent, supported Acceptance Criteria and rules.
        """

        schema = copy.deepcopy(
            cls.OUTPUT_SCHEMA
        )

        test_cases_schema = (
            schema["properties"]["test_cases"]
        )

        # 总 Test Case 数量不再强制 >= Requirement 数量。
        #
        # 原因：
        # 如果某条 Requirement 完全缺乏可判定的 Expected Result，
        # 系统应允许它暂时生成 0 条可执行 Test Case，
        # 并通过 requirement_gaps 明确记录原因，
        # 而不是为了 100% Coverage 硬造不可执行案例。
        test_cases_schema["minItems"] = 0

        # 不再通过 requirement_count * 5 对单个 Requirement 的覆盖施加上限。
        # 保留 OUTPUT_SCHEMA 原有的 Batch 总量安全上限，防止无限输出。
        test_cases_schema["maxItems"] = cls.OUTPUT_SCHEMA["properties"]["test_cases"]["maxItems"]

        requirement_gaps_schema = (
            schema["properties"]["requirement_gaps"]
        )

        requirement_gaps_schema["maxItems"] = max(
            1,
            requirement_count,
        )

        return schema

    def generate(
        self,
        requirements: list[Requirement],
        review_feedback: dict | None = None,
        document_requirements: list[Requirement] | None = None,
    ) -> list[dict]:
        """
        Generate UAT cases for the target Requirements in one LLM call.

        Adaptive orchestration 兼容模式：
        - requirements：
          本次真正需要生成 Test Case 的 target Requirements；
        - document_requirements：
          同一文档中的完整 Requirements，上下文只用于
          document-level cross-Requirement support check；
        - 模型只能为 target Requirements 返回 Test Case / Gap；
        - 即使外层把生成任务拆成多个 batch，每个 batch 仍然能看到
          完整文档业务事实，不会因为拆批而失去跨 Requirement 规则。
        """

        if not requirements:
            raise RuntimeError(
                "Batch Generator 收到的 Requirements 为空"
            )

        target_requirements = list(
            requirements
        )

        all_document_requirements = list(
            document_requirements
            if document_requirements is not None
            else target_requirements
        )

        if not all_document_requirements:
            raise RuntimeError(
                "Batch Generator 收到的 document_requirements 为空"
            )

        target_requirement_ids = [
            requirement.requirement_id
            for requirement in target_requirements
        ]

        document_requirement_ids = {
            requirement.requirement_id
            for requirement in all_document_requirements
        }

        missing_target_ids = [
            requirement_id
            for requirement_id in target_requirement_ids
            if requirement_id not in document_requirement_ids
        ]

        if missing_target_ids:
            raise RuntimeError(
                "Target Requirement 不在完整文档 Requirement 集中："
                f"{missing_target_ids}"
            )

        target_requirements_payload = (
            self._build_requirements_payload(
                target_requirements
            )
        )

        document_requirements_payload = (
            self._build_document_support_payload(
                all_document_requirements,
                set(target_requirement_ids),
                target_requirements=target_requirements,
                review_feedback=review_feedback,
            )
        )

        target_requirements_json = (
            self._compact_json(
                target_requirements_payload
            )
        )

        document_requirements_json = (
            self._compact_json(
                document_requirements_payload
            )
        )

        target_requirement_ids_json = (
            self._compact_json(
                target_requirement_ids
            )
        )

        feedback_text = ""

        if review_feedback:

            feedback_json = (
                self._compact_json(
                    review_feedback
                )
            )

            feedback_text = f"""
REVIEW_FEEDBACK={feedback_json}

Regeneration rules:
- Return the complete UAT suite for ALL TARGET_REQUIREMENTS again.
- Fix only source-supported issues identified by Reviewer.
- Never invent facts merely to obtain PASS.
- Missing essential business rules must follow the existing Full/Partial Requirement Gap policy after document-level support checks.
- Do NOT return conditional, deferred, or non-executable cases for blocked objectives; keep source-supported executable objectives.
"""

        prompt = f"""
TASK: Generate one complete UAT test suite for TARGET_REQUIREMENTS.

TARGET_REQUIREMENT_IDS={target_requirement_ids_json}

TARGET_REQUIREMENTS={target_requirements_json}

ALL_DOCUMENT_REQUIREMENTS={document_requirements_json}

Important scope rule:
- Generate Test Cases and Requirement Gaps ONLY for TARGET_REQUIREMENT_IDS.
- ALL_DOCUMENT_REQUIREMENTS is read-only supporting context.
- A non-target Requirement may supply an explicit cross-Requirement business rule,
  but must never receive a new Test Case or Requirement Gap in this call.

Rules:
1. Process ALL TARGET_REQUIREMENTS together in this request.
2. For each TARGET Requirement, first judge whether an executable UAT can have a source-supported PASS/FAIL Expected Result. Generate the MINIMUM SUFFICIENT set of distinct, source-supported cases needed to verify ALL independently testable business objectives; do NOT impose a fixed number-of-cases limit per Requirement. Avoid padding, duplicates, and scenarios based on unsupported assumptions.
2a. ACCEPTANCE CRITERIA (AC): Treat every item in the target's acceptance_criteria list as a candidate verification objective belonging to THAT parent Requirement, NOT as an additional Requirement. Before writing cases, silently inspect each AC's supported condition, action/trigger, observable expected result, and applicable cross-Requirement evidence.
2b. COVERAGE: Cover every distinct AC whose condition and objective PASS/FAIL can be established from supplied Requirements. Do not silently skip a supported AC merely to keep the case count small. One Test Case MAY cover several compatible AC when its steps and Expected Result actually make each criterion independently checkable; use separate cases when conditions or outcomes require distinct executions. An AC does not automatically require one separate Test Case.
2c. FACT BOUNDARY: Never invent a field, threshold, rule, role, interface, or outcome to fill AC coverage. When a business-critical AC is genuinely undecidable after document-level support checks, use the existing Full/Partial Requirement Gap policy for that blocked objective; an AC lacking its own dedicated Test Case is NOT, by itself, a Requirement Gap.
2d. REQUIREMENTS WITHOUT AC: Apply the same minimum-sufficient, evidence-based design to explicit business rules and normal/exception scenarios. Do not infer acceptance criteria merely because none were provided.
3. BEFORE deciding Full or Partial Gap for any TARGET Requirement, perform a DOCUMENT-LEVEL SUPPORT CHECK across ALL_DOCUMENT_REQUIREMENTS. For each important test objective in the current TARGET Requirement, look for an explicit business rule elsewhere in ALL_DOCUMENT_REQUIREMENTS that unambiguously governs the same business object, field, condition, role, process, or acceptance outcome. A supporting rule does NOT need to be repeated inside the TARGET Requirement.
4. Cross-Requirement support is source-supported when the other Requirement clearly refers to the same business concept and scope, and there is no conflicting role/state/product/process condition.
5. Cross-Requirement support must NOT be inferred from merely similar wording, a different product/role/state, implementation conventions, domain knowledge, or an unstated relationship. When applicability is ambiguous, do not propagate the rule.
6. Full Requirement Gap is allowed only when, AFTER the document-level support check, every important test objective of the TARGET Requirement still lacks a source-supported way to determine an objective PASS/FAIL Expected Result. In that case the Requirement may have 0 Test Cases and exactly one requirement_gaps item with gap_scope="Full". Do NOT create a dummy, conditional, or non-executable Test Case merely to force coverage.
7. If at least one important objective is testable from either the current TARGET Requirement or valid cross-Requirement support, the Requirement MUST NOT be classified as Full Gap. Generate real Test Cases for all supported objectives. If other independent important objectives remain blocked, return exactly one gap_scope="Partial" item describing only those blocked objectives.
8. Partial Requirement Gap is allowed only when the TARGET Requirement contains an explicit, independent, important business test objective that remains blocked because a key business decision needed for objective PASS/FAIL judgement is missing after checking ALL_DOCUMENT_REQUIREMENTS.
9. Missing detail alone is NOT a Requirement Gap. Do not create a Partial Gap merely because the document omits UI location, button/control names, display format, message wording, page layout, API/database/storage/job/queue implementation details, logging storage method, non-required field length/regex/format details, numbering prefix/format, third-party integration details, or other implementation/design details, unless the Requirement explicitly makes that detail part of the business acceptance rule.
10. If missing information does not prevent objective validation of the Requirement's stated main business behavior, do NOT create a Requirement Gap for it. Simply test the stated behavior and omit unsupported details.
11. requirement_id must be one of TARGET_REQUIREMENT_IDS and each Test Case has exactly one primary Requirement.
12. Positive = source-supported normal/success behavior. Negative = source-supported invalid/prohibited/error/permission/required-field behavior. Boundary = only explicit numeric/length/time/count boundaries.
13. Do not create semantic duplicates by merely changing data values.
14. Expected Result must be traceable to supplied business facts from the current Requirement or valid document-level cross-Requirement support; never invent rules for completeness, coverage, or Reviewer PASS.
15. If a missing rule blocks only one independent test objective, use Partial Gap for that blocked objective only. If it blocks all important objectives even after the document-level support check, use Full Gap. If it blocks neither, create no Gap.
16. For composite exception Requirements, evaluate each exception objective separately. Do not let one unsupported exception force the entire Requirement to Full Gap when other exceptions are already testable from supplied Requirements.
17. Undefined “required fields / related fields / basic format validation” must not be expanded into guessed field membership, regex, length, prefix, checksum, or other unstated rules.
18. State names do not imply state-transition rules. “包括…等” is not a closed state set.
19. Numeric Boundary cases may use MIN-1/MIN/MAX/MAX+1 only when MIN/MAX are explicitly supplied anywhere in ALL_DOCUMENT_REQUIREMENTS and unambiguously apply to the current business field/scope.
20. Do not assume pages, buttons, controls, APIs, databases, jobs, queues, or other implementation details.
21. Scenario, Test Data, Test Steps, and Expected Result must verify the same stated business objective. Use neutral business-action wording.
22. Return JSON only and strictly match the supplied JSON Schema.

{feedback_text}
"""

        output_schema = (
            self._build_batch_output_schema(
                len(
                    target_requirements
                )
            )
        )

        print(
            "[Generator] Target Requirement Count:",
            len(
                target_requirements
            )
        )

        print(
            "[Generator] Full Document Requirement Count:",
            len(
                all_document_requirements
            )
        )

        print(
            "[Generator] Target payload chars:",
            len(
                target_requirements_json
            )
        )

        print(
            "[Generator] Document support payload chars:",
            len(
                document_requirements_json
            )
        )

        print(
            "[Generator] Prompt chars:",
            len(prompt)
        )

        print(
            "[Generator] Estimated total workload chars:",
            len(prompt)
            + self._estimate_output_chars_for_requirements(target_requirements)
        )

        print(
            "[Generator] Case count policy: AC-aware minimum sufficient set;"
            " no fixed cap per Requirement"
        )

        print(
            "[Generator] Output schema batch max test cases:",
            output_schema["properties"]["test_cases"]["maxItems"]
        )

        result = self.client.generate_structured(
            prompt=prompt,
            schema=output_schema,
        )

        test_cases = result.get(
            "test_cases"
        )

        if not isinstance(
            test_cases,
            list
        ):
            raise RuntimeError(
                "CodeBuddy 返回结果中缺少 test_cases 数组"
            )

        requirement_gaps = result.get(
            "requirement_gaps"
        )

        if not isinstance(
            requirement_gaps,
            list
        ):
            raise RuntimeError(
                "CodeBuddy 返回结果中缺少 requirement_gaps 数组"
            )

        valid_requirement_ids = set(
            target_requirement_ids
        )

        allowed_types = {
            "Positive",
            "Negative",
            "Boundary",
        }

        for case in test_cases:

            if not isinstance(
                case,
                dict
            ):
                raise RuntimeError(
                    "CodeBuddy 返回的测试案例不是 JSON 对象"
                )

            requirement_id = (
                case.get(
                    "requirement_id"
                )
            )

            if (
                requirement_id
                not in valid_requirement_ids
            ):
                raise RuntimeError(
                    "CodeBuddy 返回了非本 Batch 的 requirement_id："
                    f"{requirement_id}"
                )

            test_type = (
                case.get(
                    "test_type"
                )
            )

            if (
                test_type
                not in allowed_types
            ):
                raise RuntimeError(
                    "CodeBuddy 返回了非法测试类型："
                    f"{test_type}"
                )

        allowed_gap_scopes = {
            "Full",
            "Partial",
        }

        normalized_requirement_gaps: list[dict] = []

        for gap in requirement_gaps:

            if not isinstance(
                gap,
                dict
            ):
                raise RuntimeError(
                    "CodeBuddy 返回的 Requirement Gap 不是 JSON 对象"
                )

            gap_requirement_id = gap.get(
                "requirement_id"
            )

            if (
                gap_requirement_id
                not in valid_requirement_ids
            ):
                raise RuntimeError(
                    "CodeBuddy 返回了非本 Batch 的 Requirement Gap requirement_id："
                    f"{gap_requirement_id}"
                )

            gap_scope = gap.get(
                "gap_scope"
            )

            if (
                gap_scope
                not in allowed_gap_scopes
            ):
                raise RuntimeError(
                    "CodeBuddy 返回了非法 Requirement Gap scope："
                    f"{gap_scope}"
                )

            reason = str(
                gap.get(
                    "reason",
                    ""
                )
                or ""
            ).strip()

            missing_information = gap.get(
                "missing_information"
            )

            if not reason:
                raise RuntimeError(
                    "Requirement Gap 缺少 reason："
                    f"{gap_requirement_id}"
                )

            if not isinstance(
                missing_information,
                list
            ):
                raise RuntimeError(
                    "Requirement Gap 的 missing_information 必须是数组："
                    f"{gap_requirement_id}"
                )

            normalized_requirement_gaps.append({
                "requirement_id": gap_requirement_id,
                "gap_scope": gap_scope,
                "reason": reason,
                "missing_information": [
                    str(item).strip()
                    for item in missing_information
                    if str(item).strip()
                ],
            })

        case_counts = Counter(
            case["requirement_id"]
            for case in test_cases
        )

        full_gap_requirement_ids = {
            gap["requirement_id"]
            for gap in normalized_requirement_gaps
            if gap["gap_scope"] == "Full"
        }

        partial_gap_requirement_ids = {
            gap["requirement_id"]
            for gap in normalized_requirement_gaps
            if gap["gap_scope"] == "Partial"
        }

        missing_without_full_gap = [
            requirement_id
            for requirement_id in target_requirement_ids
            if (
                case_counts[
                    requirement_id
                ] == 0
                and
                requirement_id
                not in full_gap_requirement_ids
            )
        ]

        if missing_without_full_gap:
            raise RuntimeError(
                "以下 Target Requirement 没有 Test Case，"
                "也没有返回 Full Requirement Gap："
                f"{missing_without_full_gap}"
            )

        invalid_full_gaps = [
            requirement_id
            for requirement_id in full_gap_requirement_ids
            if case_counts[
                requirement_id
            ] > 0
        ]

        if invalid_full_gaps:
            raise RuntimeError(
                "以下 Requirement 同时返回了 Test Case "
                "和 Full Requirement Gap，语义矛盾："
                f"{invalid_full_gaps}"
            )

        invalid_partial_gaps = [
            requirement_id
            for requirement_id in partial_gap_requirement_ids
            if case_counts[
                requirement_id
            ] == 0
        ]

        if invalid_partial_gaps:
            raise RuntimeError(
                "以下 Requirement 返回 Partial Requirement Gap "
                "但没有任何可执行 Test Case；"
                "如果整条 Requirement 都不可测试，应使用 Full："
                f"{invalid_partial_gaps}"
            )

        if len(test_cases) > output_schema["properties"]["test_cases"]["maxItems"]:
            raise RuntimeError(
                "当前 Batch 返回 Test Case 数量超过 JSON Schema 技术上限："
                f"{len(test_cases)}"
            )

        self.last_requirement_gaps = (
            normalized_requirement_gaps
        )

        print(
            "[Generator] Requirement Gap Count:",
            len(
                self.last_requirement_gaps
            )
        )

        for gap in self.last_requirement_gaps:

            missing_text = ", ".join(
                gap[
                    "missing_information"
                ]
            )

            print(
                "[Generator] Requirement Gap:",
                gap[
                    "requirement_id"
                ],
                "|",
                gap[
                    "gap_scope"
                ],
                "|",
                gap[
                    "reason"
                ],
                "| Missing:",
                missing_text
            )

        return test_cases

    @staticmethod
    def convert_raw_cases_to_test_cases(
        raw_cases: list[dict],
        requirements: list[Requirement],
    ) -> list[TestCase]:
        """
        将一个或多个 Adaptive Batch 返回的 raw cases
        统一排序并一次性编号。

        Python 在所有 Batch 合并完成后拥有最终 Test Case ID，
        因此不会出现每个 Batch 都从 AI-TC-001 开始的重复 ID。
        """

        requirement_order = {
            requirement.requirement_id: index
            for index, requirement in enumerate(
                requirements
            )
        }

        type_order = {
            "Positive": 1,
            "Negative": 2,
            "Boundary": 3,
        }

        normalized_cases = list(
            raw_cases
            or []
        )

        normalized_cases.sort(
            key=lambda case: (
                requirement_order.get(
                    case.get(
                        "requirement_id",
                        ""
                    ),
                    len(
                        requirement_order
                    ),
                ),
                type_order.get(
                    case.get(
                        "test_type",
                        ""
                    ),
                    99,
                ),
            )
        )

        test_cases: list[TestCase] = []

        for case_number, case in enumerate(
            normalized_cases,
            start=1,
        ):

            requirement_id = (
                case.get(
                    "requirement_id"
                )
            )

            if requirement_id not in requirement_order:
                raise RuntimeError(
                    "合并 Batch 后发现非法 requirement_id："
                    f"{requirement_id}"
                )

            test_cases.append(
                TestCase(
                    test_case_id=(
                        f"AI-TC-{case_number:03d}"
                    ),
                    requirement_id=(
                        requirement_id
                    ),
                    scenario=(
                        case["scenario"]
                    ),
                    preconditions=(
                        case["preconditions"]
                    ),
                    test_data=(
                        case["test_data"]
                    ),
                    test_steps=(
                        case["test_steps"]
                    ),
                    expected_result=(
                        case["expected_result"]
                    ),
                    test_type=(
                        case["test_type"]
                    ),
                    priority=(
                        case["priority"]
                    ),
                    # Same model call; missing/blank is acceptable and must not
                    # fail an otherwise valid batch.
                    ac_ref=(
                        str(case.get("ac_ref") or "").strip()
                    ),
                    ac_reason=(
                        str(case.get("ac_reason") or "").strip()
                    ),
                )
            )

        return test_cases

    @staticmethod
    def _build_test_case_payload(
        test_case: TestCase,
    ) -> dict:
        """
        Convert one TestCase object to a JSON-serializable dictionary.
        """

        return {
            "test_case_id": test_case.test_case_id,
            "requirement_id": test_case.requirement_id,
            "scenario": test_case.scenario,
            "preconditions": test_case.preconditions,
            "test_data": test_case.test_data,
            "test_steps": test_case.test_steps,
            "expected_result": test_case.expected_result,
            "test_type": test_case.test_type,
            "priority": test_case.priority,
            "ac_ref": getattr(test_case, "ac_ref", ""),
            "ac_reason": getattr(test_case, "ac_reason", ""),
        }

    def regenerate_selected_test_case(
        self,
        requirements: list[Requirement],
        test_case: TestCase,
        review_issues: list[dict],
    ) -> TestCase:
        """
        只重新生成一个被 Reviewer 明确指出问题的 Test Case。

        规则：
        - 只修当前 Test Case；
        - 保留原 test_case_id；
        - 保留原 requirement_id；
        - 其他 Test Cases 不重新生成、不修改；
        - Reviewer Feedback 只能用于修正，不能覆盖源 Requirement。
        """

        if not requirements:
            raise RuntimeError(
                "Selective Regeneration 收到的 Requirements 为空"
            )

        if not review_issues:
            raise RuntimeError(
                "Selective Regeneration 收到的 Review Issues 为空"
            )

        requirement_map = {
            requirement.requirement_id: requirement
            for requirement in requirements
        }

        primary_requirement = requirement_map.get(
            test_case.requirement_id
        )

        if primary_requirement is None:
            raise RuntimeError(
                "Selective Regeneration 找不到 Test Case 对应的 Requirement："
                f"{test_case.requirement_id}"
            )

        normalized_issues: list[dict] = []

        allowed_issue_types = {
            "Coverage Gap",
            "Traceability Error",
            "Requirement Drift",
            "Unsupported Assumption",
            "Business Rule Hallucination",
            "Cross Requirement",
            "Vague Test Design",
            "Duplicate Scenario",
            "Other",
        }

        for issue in review_issues:

            if not isinstance(issue, dict):
                raise RuntimeError(
                    "Selective Regeneration 的 Review Issue 不是 JSON 对象"
                )

            issue_test_case_id = issue.get(
                "test_case_id",
                ""
            )

            if (
                issue_test_case_id
                and
                issue_test_case_id
                != test_case.test_case_id
            ):
                raise RuntimeError(
                    "Review Issue 的 test_case_id 与目标 Test Case 不一致："
                    f"{issue_test_case_id}"
                )

            issue_requirement_id = issue.get(
                "requirement_id",
                ""
            )

            if (
                issue_requirement_id
                and
                issue_requirement_id
                not in requirement_map
            ):
                raise RuntimeError(
                    "Review Issue 包含非法 requirement_id："
                    f"{issue_requirement_id}"
                )

            issue_type = issue.get(
                "issue_type",
                "Other"
            )

            if issue_type not in allowed_issue_types:
                raise RuntimeError(
                    "Review Issue 包含非法 issue_type："
                    f"{issue_type}"
                )

            normalized_issues.append(
                issue
            )

        requirements_payload = (
            self._build_requirements_payload(
                requirements
            )
        )

        primary_requirement_payload = (
            self._build_requirements_payload(
                [primary_requirement]
            )[0]
        )

        original_test_case_payload = (
            self._build_test_case_payload(
                test_case
            )
        )

        prompt = f"""
请只修正下面这一条有问题的 UAT Test Case。

这是 Selective Regeneration，不是整批重新生成：
- 对可修复问题，只返回 1 条修正后的 Test Case。
- 对无法基于源 Requirements 修复的不可判定目标，不得伪造 Case；返回 repair_status=unrepairable 及原因。
- 不得生成其他 Test Case。
- 不得修改其他已有 Test Case。
- 原 test_case_id 由 Python 保留，你不需要返回 test_case_id。
- requirement_id 必须保持为 {test_case.requirement_id}。
- 只修正 Reviewer 指出的实质问题。
- 不得为了获得 PASS 创造源 Requirements 中不存在的业务事实。

请遵循已加载的 Project Skills：
- uat-test-generation：UAT 设计、Positive/Negative/Boundary 判断、Requirement Gap 识别。
- banking-requirement-guard：仅作为防幻觉与事实边界约束使用。

如果当前文档不是银行业务，不得因为 banking-requirement-guard
而引入任何银行概念或规则；只能使用本次 Requirements 实际提供的业务事实。

目标 Test Case：
{json.dumps(original_test_case_payload, ensure_ascii=False, indent=2)}

该 Test Case 的主要 Requirement：
{json.dumps(primary_requirement_payload, ensure_ascii=False, indent=2)}

Reviewer 指出的问题：
{json.dumps(normalized_issues, ensure_ascii=False, indent=2)}

同一文档中的全部 Requirements：
{json.dumps(requirements_payload, ensure_ascii=False, indent=2)}

修正规则：
1. 只修正 Reviewer 指出的具体问题，不无理由改变原测试目标。
2. requirement_id 必须保持不变。
3. Test Type 只能是 Positive、Negative、Boundary。
4. Expected Result 可以来自主要 Requirement，也可以来自同一文档中其他 Requirement 已明确给出的业务规则；后者必须与当前测试目标属于同一业务对象/字段/条件/角色/流程范围，且不存在冲突。
5. 当前 Requirement 没有重复写某条规则，不代表该规则不可使用。若其他 Requirement 已明确给出并且适用，应使用该源事实修正 Test Case。
6. 不得因为措辞相似、行业常识、不同产品/角色/状态或实现惯例，就把其他 Requirement 的规则传播到当前 Test Case；适用关系不明确时不得引用。
7. 如果缺失的仅是测试环境数据、非必要 UI 细节或可验证的准备条件，保留有业务依据、可判定 PASS/FAIL 的 Test Case，并将准备条件写在 Preconditions；不要误判为 Requirement Gap。
7a. 如果检查完整 Requirements 后，当前 Test Case 的核心业务条件或预期结果仍无法被支持，且无法在不改变测试目标、不编造规则的情况下修复，返回 unrepairable 结果和缺失的业务判定信息；严禁把“待业务确认 / 暂缓执行”写成可执行 Test Case 的 Expected Result。
7b. unrepairable 不等于判定整条 Requirement 是 Full Gap；须由工作流结合该 Requirement 其余 Test Cases 按原有 Full/Partial Gap 标准处理。
8. Requirement Gap 不等于失败，不得为了 Reviewer PASS 补造业务事实。
9. 如果状态列表包含“等”，不得将已列状态解释为封闭、完整集合。
10. 如果只给出状态名称而没有状态转换矩阵，不得自行认定具体状态转换合法或非法。
11. 如果只说“基本格式校验”但没有格式定义，不得创造长度、正则、号码段、前缀或校验位。
12. 如果出现“必填字段”等未定义成员集合，不得猜测具体字段归属。
13. 不得自行假设页面、按钮、输入框、API、数据库等实现细节。
14. 输出必须严格符合 JSON Schema，不要返回解释性正文。
15. 可修复时返回 repair_status="repaired" 和 test_case；不可修复时返回 repair_status="unrepairable"、unrepairable_reason、missing_information，不返回伪造的测试案例。
"""

        result = self.client.generate_structured(
            prompt=prompt,
            schema=self.SELECTIVE_OUTPUT_SCHEMA,
        )

        repair_status = result.get("repair_status")
        if repair_status == "unrepairable":
            reason = str(result.get("unrepairable_reason") or "").strip()
            missing = result.get("missing_information") or []
            if not reason or not isinstance(missing, list) or not any(str(x).strip() for x in missing):
                raise RuntimeError(
                    "Selective Regeneration 的 unrepairable 结果缺少有效业务原因"
                )
            raise UnrepairableTestCaseError(
                test_case_id=test_case.test_case_id,
                requirement_id=test_case.requirement_id,
                reason=reason,
                missing_information=[str(item).strip() for item in missing if str(item).strip()],
            )
        if repair_status != "repaired":
            raise RuntimeError("Selective Regeneration 返回非法 repair_status")

        raw_case = result.get(
            "test_case"
        )

        if not isinstance(raw_case, dict):
            raise RuntimeError(
                "CodeBuddy Selective Regeneration "
                "返回结果中缺少 test_case 对象"
            )

        requirement_id = raw_case.get(
            "requirement_id"
        )

        if requirement_id != test_case.requirement_id:
            raise RuntimeError(
                "Selective Regeneration 改变了 requirement_id："
                f"{requirement_id}"
            )

        allowed_types = {
            "Positive",
            "Negative",
            "Boundary",
        }

        test_type = raw_case.get(
            "test_type"
        )

        if test_type not in allowed_types:
            raise RuntimeError(
                "Selective Regeneration 返回了非法测试类型："
                f"{test_type}"
            )

        return TestCase(
            test_case_id=(
                test_case.test_case_id
            ),
            requirement_id=(
                test_case.requirement_id
            ),
            scenario=(
                raw_case["scenario"]
            ),
            preconditions=(
                raw_case["preconditions"]
            ),
            test_data=(
                raw_case["test_data"]
            ),
            test_steps=(
                raw_case["test_steps"]
            ),
            expected_result=(
                raw_case["expected_result"]
            ),
            test_type=(
                raw_case["test_type"]
            ),
            priority=(
                raw_case["priority"]
            ),
            # A repair may omit them; keep the original attribution rather than
            # silently dropping the acceptance-criterion link.
            ac_ref=(
                str(raw_case.get("ac_ref") or test_case.ac_ref or "").strip()
            ),
            ac_reason=(
                str(raw_case.get("ac_reason") or test_case.ac_reason or "").strip()
            ),
        )

    def generate_test_cases(
        self,
        requirements: list[Requirement],
        review_feedback: dict | None = None,
        document_requirements: list[Requirement] | None = None,
    ) -> list[TestCase]:
        """
        Generate one target batch and convert it to TestCase objects.

        旧调用保持兼容：
        document_requirements=None 时，行为等同于以前的整批生成。
        Adaptive Workflow 会优先调用 generate() 获取 raw cases，
        在多个 batch 全部合并后再统一编号。
        """

        raw_cases = self.generate(
            requirements=requirements,
            review_feedback=review_feedback,
            document_requirements=(
                document_requirements
            ),
        )

        return (
            self.convert_raw_cases_to_test_cases(
                raw_cases=raw_cases,
                requirements=requirements,
            )
        )
