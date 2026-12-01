import hashlib
import json
import os
import re
from pathlib import Path

from src.models.requirement import Requirement
from src.models.test_case import TestCase
from src.llm.codebuddy_client import CodeBuddyClient
from src.llm.runtime_timeout_manager import RuntimeTimeoutManager


def _bind_structured_issue_identity(result: dict, test_cases) -> dict:
    """Bind Reviewer structured fields to the real Case and normalize types.

    Old Reviewer responses without the new fields remain valid; missing
    evidence/investigation flags are treated conservatively (never as proof
    that evidence is sufficient).
    """
    if not isinstance(result, dict):
        return result
    case_map = {
        str(getattr(case, "test_case_id", "") or ""): case
        for case in (test_cases or [])}
    issues = result.get("issues")
    if not isinstance(issues, list):
        return result
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        case_id = str(issue.get("test_case_id") or "").strip()
        case = case_map.get(case_id)
        if case is not None:
            issue["case_version"] = _case_version(case)
            existing_ac_refs = issue.get("ac_refs")
            ac_refs = [
                str(item).strip() for item in (
                    existing_ac_refs if isinstance(existing_ac_refs, list)
                    else [])
                if str(item).strip()]
            own_ac = str(getattr(case, "ac_ref", "") or "").strip()
            if own_ac and not ac_refs:
                ac_refs = [own_ac]
            issue["ac_refs"] = ac_refs

        def _string_list(value) -> list[str]:
            if value is None:
                return []
            if isinstance(value, (list, tuple, set)):
                return [str(item).strip() for item in value if str(item).strip()]
            if isinstance(value, dict):
                return [
                    str(value.get(key) or "").strip()
                    for key in ("ref", "id", "text")
                    if str(value.get(key) or "").strip()]
            return [str(value).strip()] if str(value).strip() else []

        issue["evidence_refs"] = _string_list(issue.get("evidence_refs"))
        issue["evidence_sources"] = _string_list(issue.get("evidence_sources"))
        issue["missing_business_information"] = _string_list(
            issue.get("missing_business_information"))
        issue["concrete_error"] = str(
            issue.get("concrete_error") or issue.get("description") or "").strip()
        issue["repair_basis"] = str(issue.get("repair_basis") or "").strip()
        issue["repair_direction"] = str(
            issue.get("repair_direction") or issue.get("suggestion") or "").strip()
        kind = str(issue.get("uncertainty_kind") or "NONE").strip().upper()
        issue["uncertainty_kind"] = kind or "NONE"
        issue["requires_investigation"] = bool(
            issue.get("requires_investigation") is True
            or issue.get("evidence_lookup_needed") is True
            or (kind and kind != "NONE"))
        issue["requires_human_confirmation"] = bool(
            issue.get("requires_human_confirmation") is True
            or str(issue.get("recommended_action") or "").strip().lower()
            == "manual_review")
    return result


def _case_version(case) -> str:
    try:
        from bank_uat.repair_history import case_fingerprint
        return case_fingerprint(case)
    except Exception:  # noqa: BLE001 - identity is re-bound by the Gate
        return ""


class AITestCaseReviewer:
    """
    Document-Level Batch Semantic Reviewer.

    当前版本不再逐条 Requirement 审查，并支持：
    - Full Review：首次审查完整 Test Case 集；
    - Delta Review：Selective Repair 后完整审查修改案例，
      未修改案例只发送精简索引用于全局对照。

    一次性检查：
    - Requirement Coverage
    - Requirement ↔ Test Case Traceability
    - Requirement Drift
    - Unsupported Assumption
    - Business Rule Hallucination
    - Cross Requirement
    - Duplicate Scenario
    - Test Type 合理性
    - Expected Result 事实依据
    - Requirement Gap / TBD 处理
    """

    OUTPUT_SCHEMA = {
        "type": "object",
        "properties": {
            "passed": {
                "type": "boolean"
            },
            "uncovered_requirement_ids": {
                "type": "array",
                "items": {
                    "type": "string"
                }
            },
            "issues": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "requirement_id": {
                            "type": "string"
                        },
                        "test_case_id": {
                            "type": "string"
                        },
                        "issue_type": {
                            "type": "string",
                            "enum": [
                                "Coverage Gap",
                                "Traceability Error",
                                "Requirement Drift",
                                "Unsupported Assumption",
                                "Business Rule Hallucination",
                                "Cross Requirement",
                                "Vague Test Design",
                                "Duplicate Scenario",
                                "Other"
                            ]
                        },
                        "description": {
                            "type": "string"
                        },
                        "suggestion": {
                            "type": "string"
                        },
                        "recommended_action": {
                            "type": "string",
                            "enum": [
                                "rewrite",
                                "delete",
                                "manual_review"
                            ]
                        },
                        "target_fields": {
                            "type": "array",
                            "items": {
                                "type": "string",
                                "enum": [
                                    "scenario", "preconditions",
                                    "test_data", "test_steps",
                                    "expected_result", "test_type",
                                    "priority", "ac_ref"
                                ]
                            }
                        },
                        "uncertainty_kind": {
                            "type": "string",
                            "enum": [
                                "NONE",
                                "SOURCE_INTERPRETATION_CONFLICT",
                                "FORMAL_CONSTRAINT_INTERPRETATION",
                                "APPLICABILITY_UNCERTAIN",
                                "FORMAL_SOURCE_LOOKUP_NEEDED"
                            ]
                        },
                        "unresolved_constraint_hint": {
                            "type": "string"
                        },
                        "evidence_lookup_needed": {
                            "type": "boolean"
                        },
                        "case_version": {
                            "type": "string"
                        },
                        "concrete_error": {
                            "type": "string"
                        },
                        "ac_refs": {
                            "type": "array",
                            "items": {
                                "type": "string"
                            }
                        },
                        "evidence_refs": {
                            "type": "array",
                            "items": {
                                "type": "string"
                            }
                        },
                        "evidence_sources": {
                            "type": "array",
                            "items": {
                                "type": "string"
                            }
                        },
                        "missing_business_information": {
                            "type": "array",
                            "items": {
                                "type": "string"
                            }
                        },
                        "requires_investigation": {
                            "type": "boolean"
                        },
                        "requires_human_confirmation": {
                            "type": "boolean"
                        },
                        "repair_basis": {
                            "type": "string"
                        },
                        "repair_direction": {
                            "type": "string"
                        }
                    },
                    "required": [
                        "requirement_id",
                        "test_case_id",
                        "issue_type",
                        "description",
                        "suggestion",
                        "recommended_action"
                    ]
                }
            },
            "case_semantics": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "requirement_id": {"type": "string"},
                        "test_case_id": {"type": "string"},
                        "semantic_alignment": {
                            "type": "string",
                            "enum": ["CONFORMS", "DEVIATES", "UNCERTAIN"]
                        },
                        "ac_matches": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "ac_marker": {"type": "string"},
                                    "verdict": {
                                        "type": "string",
                                        "enum": ["VERIFIED", "PARTIAL",
                                                 "NOT_TESTED", "UNCERTAIN"]
                                    },
                                    "reason": {"type": "string"},
                                    "evidence": {"type": "string"}
                                },
                                "required": ["ac_marker", "verdict",
                                             "reason", "evidence"],
                                "additionalProperties": False
                            }
                        },
                        "notes": {"type": "string"}
                    },
                    "required": ["requirement_id", "test_case_id",
                                 "semantic_alignment", "ac_matches", "notes"],
                    "additionalProperties": False
                }
            },
            "summary": {
                "type": "string"
            }
        },
        "required": [
            "passed",
            "uncovered_requirement_ids",
            "issues",
            "summary"
        ]
    }

    # Reviewer Prompt-aware 预算：Case 数是硬上限，Prompt/预计输出是软容量。
    MAX_CASES_PER_BATCH = 10
    TARGET_PROMPT_CHARS = 50000
    HARD_PROMPT_CHARS = 68000
    ESTIMATED_OUTPUT_CHARS_PER_CASE = 1900
    TARGET_TOTAL_WORKLOAD_CHARS = 70000
    STATIC_PROMPT_OVERHEAD_CHARS = 13500

    def __init__(
        self,
        client: CodeBuddyClient,
        batch_size: int = 10,
        max_batch_retries: int = 1,
        run_id: str = "",
    ) -> None:

        self.client = client
        self.batch_size = max(
            1,
            min(
                int(batch_size or 10),
                self.MAX_CASES_PER_BATCH,
            ),
        )
        self.max_batch_retries = max(
            0,
            min(
                int(max_batch_retries or 0),
                3,
            ),
        )
        self.run_id = str(run_id or "").strip()

    # =====================================================
    # Requirement -> JSON-safe payload
    # =====================================================

    @staticmethod
    def _build_requirements_data(
        requirements: list[Requirement]
    ) -> list[dict]:

        requirements_data: list[dict] = []

        for requirement in requirements:

            requirements_data.append({
                "requirement_id": (
                    requirement.requirement_id
                ),
                "title": (
                    requirement.title
                ),
                "description": (
                    requirement.description
                ),
                "requirement_type": (
                    requirement.requirement_type
                ),
                "user_roles": (
                    requirement.user_roles
                ),
                "preconditions": (
                    requirement.preconditions
                ),
                "business_process": (
                    requirement.business_process
                ),
                "business_rules": (
                    requirement.business_rules
                ),
                "inputs": (
                    requirement.inputs
                ),
                "outputs": (
                    requirement.outputs
                ),
                "normal_scenarios": (
                    requirement.normal_scenarios
                ),
                "exception_scenarios": (
                    requirement.exception_scenarios
                ),
                "acceptance_criteria": (
                    requirement.acceptance_criteria
                ),
                "source_section": (
                    requirement.source_section
                )
            })

        return requirements_data

    # =====================================================
    # TestCase -> JSON-safe payload
    # =====================================================

    @staticmethod
    def _build_test_cases_data(
        test_cases: list[TestCase]
    ) -> list[dict]:

        cases_data: list[dict] = []

        for test_case in test_cases:

            cases_data.append({
                "test_case_id": (
                    test_case.test_case_id
                ),
                "requirement_id": (
                    test_case.requirement_id
                ),
                "test_type": (
                    test_case.test_type
                ),
                "scenario": (
                    test_case.scenario
                ),
                "preconditions": (
                    test_case.preconditions
                ),
                "test_data": (
                    test_case.test_data
                ),
                "test_steps": (
                    test_case.test_steps
                ),
                "expected_result": (
                    test_case.expected_result
                ),
                "priority": (
                    test_case.priority
                ),
                "ac_ref": str(
                    getattr(test_case, "ac_ref", "") or ""
                ),
                "ac_reason": str(
                    getattr(test_case, "ac_reason", "") or ""
                ),
                "ac_reference_status": str(
                    getattr(test_case, "ac_reference_status", "") or ""
                ),
                "coverage_eligible": bool(
                    getattr(test_case, "coverage_eligible", False)
                ),
                "ac_reference_audit": (
                    getattr(test_case, "ac_reference_audit", {}) or {}
                ),
                "review_status": str(
                    getattr(test_case, "review_status", "") or ""
                ),
                # Authoritative content version.  Reviewer echoes it, but the
                # parser re-binds it from the real Case before any Gate use.
                "case_version": _case_version(test_case),
            })

        return cases_data

    @staticmethod
    def _enforce_case_evidence_boundary(
        result: dict, requirements: list[Requirement],
        test_cases: list[TestCase], global_requirements=None,
    ) -> dict:
        """Reject CONFORMS that cite status values or other Requirements
        without support from the Case's own formal ACs.

        This is a narrow boundary check, not a general business-rule engine.
        """
        if not isinstance(result, dict):
            return result
        case_map = {
            str(getattr(case, "test_case_id", "") or ""): case
            for case in (test_cases or [])}
        requirement_map = {
            str(getattr(req, "requirement_id", "") or ""): req
            for req in (requirements or [])}
        all_requirements = list(global_requirements or requirements or [])
        status_vocabulary = set()
        for req in all_requirements:
            for ac in (getattr(req, "acceptance_criteria", []) or []):
                status_vocabulary.update(
                    re.findall(r"`([A-Z][A-Z0-9_]{2,})`", str(ac)))
        ac_text_by_requirement = {
            str(getattr(req, "requirement_id", "") or ""):
            " ".join(str(x) for x in (
                getattr(req, "acceptance_criteria", []) or []))
            for req in all_requirements}
        semantics = result.get("case_semantics")
        if not isinstance(semantics, list):
            semantics = []
        semantics_by_case = {
            str(item.get("test_case_id") or ""): item
            for item in semantics if isinstance(item, dict)}
        issues = result.get("issues")
        if not isinstance(issues, list):
            issues = []
        issues = list(issues)
        added = 0
        for case_id, case in case_map.items():
            semantic = semantics_by_case.get(case_id) or {}
            if str(semantic.get("semantic_alignment") or "") not in {
                    "", "CONFORMS"}:
                continue
            expected = str(getattr(case, "expected_result", "") or "")
            current_rid = str(
                getattr(case, "requirement_id", "") or "")
            current_text = ac_text_by_requirement.get(current_rid, "")
            present_tokens = set(re.findall(
                r"\b[A-Z][A-Z0-9_]{2,}\b", expected))
            unsupported = sorted(
                token for token in present_tokens
                if token in status_vocabulary and token not in current_text)
            cross_references = []
            # Cross-requirement authority must come from the CASE itself, never
            # from the Reviewer's diagnostic prose (which may name other cases
            # or requirements when explaining a duplicate).
            case_own_text = " ".join(str(x) for x in (
                getattr(case, "requirement_id", ""),
                getattr(case, "scenario", ""),
                getattr(case, "expected_result", ""),
                getattr(case, "ac_ref", ""),
                getattr(case, "ac_reason", ""),
                " ".join(str(x) for x in (
                    getattr(case, "test_steps", []) or [])),
                json.dumps(getattr(case, "test_data", {}) or {},
                           ensure_ascii=False, default=str),
            ))
            for other_rid in re.findall(r"REQ-\d{3,}", case_own_text):
                if other_rid != current_rid and other_rid not in cross_references:
                    cross_references.append(other_rid)
            if not unsupported and not cross_references:
                continue
            if semantic:
                semantic["semantic_alignment"] = "UNCERTAIN"
                semantic["notes"] = (
                    str(semantic.get("notes") or "")
                    + " [Python evidence-boundary: " + "; ".join(filter(None, [
                        ("unsupported status=" + ",".join(unsupported))
                        if unsupported else "",
                        ("cross-requirement=" + ",".join(cross_references))
                        if cross_references else "",
                    ])) + "]")
                for match in semantic.get("ac_matches") or []:
                    if isinstance(match, dict) and match.get(
                            "verdict") == "VERIFIED":
                        match["verdict"] = "UNCERTAIN"
            issue_type = ("Cross Requirement" if cross_references
                          else "Unsupported Assumption")
            description_parts = []
            if unsupported:
                description_parts.append(
                    "expected_result uses status value(s) "
                    + ", ".join(unsupported)
                    + f" not present in {current_rid} formal ACs")
            if cross_references:
                description_parts.append(
                    "Reviewer cited other Requirement(s) "
                    + ", ".join(cross_references)
                    + f" without a formal dependency for {current_rid}")
            issues.append({
                "requirement_id": current_rid,
                "test_case_id": case_id,
                "issue_type": issue_type,
                "description": "; ".join(description_parts) + ".",
                "suggestion": (
                    "Remove the unsupported assertion or obtain an approved "
                    "Requirement-specific / formal cross-Requirement rule; "
                    "do not use a same-batch neighbour as authorization."),
                "recommended_action": "manual_review",
            })
            added += 1
        if added:
            result["issues"] = issues
            result["passed"] = False
        return result


    @staticmethod
    def _build_test_case_index_data(
        test_cases: list[TestCase]
    ) -> list[dict]:
        """Delta Review 使用的精简案例索引。

        未修改案例不再重复发送 Preconditions / Test Data / Steps，
        只保留足够进行 Coverage / Traceability / Duplicate 对照的信息。
        """

        return [
            {
                "test_case_id": test_case.test_case_id,
                "requirement_id": test_case.requirement_id,
                "test_type": test_case.test_type,
                "scenario": test_case.scenario,
                "expected_result_summary": (
                    str(
                        test_case.expected_result
                        or ""
                    )[:300]
                ),
                "ac_ref": str(
                    getattr(test_case, "ac_ref", "") or ""
                ),
                "ac_reason": str(
                    getattr(test_case, "ac_reason", "") or ""
                ),
            }
            for test_case in test_cases
        ]

    # =====================================================
    # Prompt-aware workload estimation
    # =====================================================

    def estimate_batch_workload(
        self,
        requirements: list[Requirement],
        test_cases: list[TestCase],
    ) -> dict[str, int | bool]:
        requirements_text = json.dumps(
            self._build_requirements_data(requirements),
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        cases_text = json.dumps(
            self._build_test_cases_data(test_cases),
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )

        prompt_chars = (
            len(requirements_text)
            + len(cases_text)
            + int(self.STATIC_PROMPT_OVERHEAD_CHARS)
        )
        estimated_output_chars = (
            len(test_cases)
            * int(self.ESTIMATED_OUTPUT_CHARS_PER_CASE)
        )
        estimated_total_chars = (
            prompt_chars
            + estimated_output_chars
        )

        return {
            "case_count": len(test_cases),
            "requirement_count": len(requirements),
            "prompt_chars": prompt_chars,
            "estimated_output_chars": estimated_output_chars,
            "estimated_total_chars": estimated_total_chars,
            "over_target": bool(
                len(test_cases) > self.MAX_CASES_PER_BATCH
                or prompt_chars > self.TARGET_PROMPT_CHARS
                or estimated_total_chars > self.TARGET_TOTAL_WORKLOAD_CHARS
            ),
            "over_hard_prompt": bool(
                prompt_chars > self.HARD_PROMPT_CHARS
            ),
        }

    # =====================================================
    # 批量语义审查
    # =====================================================

    @staticmethod
    def _review_issue_key(
        issue: dict,
    ) -> tuple[str, str, str, str]:
        return (
            str(issue.get("requirement_id", "")).strip(),
            str(issue.get("test_case_id", "")).strip(),
            str(issue.get("issue_type", "")).strip(),
            str(issue.get("recommended_action", "")).strip(),
        )

    def _review_checkpoint_dir(self) -> Path | None:
        run_id = str(
            getattr(self, "run_id", "")
            or ""
        ).strip()

        if not run_id:
            return None

        path = (
            Path("data")
            / "output"
            / "runs"
            / run_id
            / "reviewer_batches"
        )
        path.mkdir(
            parents=True,
            exist_ok=True,
        )
        return path

    @staticmethod
    def _group_cases_by_requirement(
        test_cases: list[TestCase],
        max_batch_size: int,
    ) -> list[list[TestCase]]:
        """
        尽量让同一 Requirement 的 Case 留在同一 Review Batch，
        避免一个 Requirement 的兄弟场景被拆散后产生假 Coverage Gap。
        """
        grouped: dict[str, list[TestCase]] = {}
        order: list[str] = []

        for case in test_cases:
            requirement_id = str(
                getattr(
                    case,
                    "requirement_id",
                    "",
                )
                or ""
            ).strip()

            if requirement_id not in grouped:
                grouped[requirement_id] = []
                order.append(requirement_id)

            grouped[requirement_id].append(case)

        batches: list[list[TestCase]] = []
        current: list[TestCase] = []

        for requirement_id in order:
            group = grouped[requirement_id]

            # 单 Requirement 自身就超过上限时，只能继续切小；
            # 仍保持连续顺序。
            while len(group) > max_batch_size:
                if current:
                    batches.append(current)
                    current = []
                batches.append(
                    group[:max_batch_size]
                )
                group = group[max_batch_size:]

            if not group:
                continue

            if (
                current
                and len(current) + len(group)
                > max_batch_size
            ):
                batches.append(current)
                current = []

            current.extend(group)

        if current:
            batches.append(current)

        return batches

    def review(
        self,
        requirements: list[Requirement],
        test_cases: list[TestCase],
        changed_test_case_ids: list[str] | None = None,
        previous_issues: list[dict] | None = None,
        full_gap_requirement_ids: list[str] | set[str] | None = None,
    ) -> dict:
        """
        Resilient Batch Reviewer。

        - Full Review / Delta Review 都按 Case 分块；
        - 短 TIMEOUT 先增加 timeout 原批重试；
        - 长 TIMEOUT 达到拆分阈值后不再继续加时，直接递归拆半；
        - 其他失败保持原有 Retry / Split 逻辑；
        - 单 Case 仍失败只转 manual_review，不抛出异常；
        - 同一个 run_id 的成功 Review Batch 会保存 checkpoint，
          再次进入时直接复用，不重复调用 CodeBuddy。
        """
        full_gap_requirement_id_set = {
            str(requirement_id).strip()
            for requirement_id in (
                full_gap_requirement_ids
                or []
            )
            if str(requirement_id).strip()
        }

        if not requirements:
            return {
                "passed": False,
                "uncovered_requirement_ids": [],
                "issues": [],
                "summary": "Reviewer 收到的 Requirements 为空。",
            }

        if not test_cases:
            executable_requirement_ids = [
                str(requirement.requirement_id).strip()
                for requirement in requirements
                if (
                    str(requirement.requirement_id).strip()
                    and str(requirement.requirement_id).strip()
                    not in full_gap_requirement_id_set
                )
            ]

            if not executable_requirement_ids:
                return {
                    "passed": True,
                    "uncovered_requirement_ids": [],
                    "issues": [],
                    "summary": (
                        "没有可执行 Test Case；当前 Requirements 均为 "
                        "Full Gap，Coverage 按 N/A 处理。"
                    ),
                }

            return {
                "passed": False,
                "uncovered_requirement_ids": (
                    executable_requirement_ids
                ),
                "issues": [],
                "summary": "没有可供语义审查的 Test Case。",
            }

        requirement_by_id = {
            requirement.requirement_id: requirement
            for requirement in requirements
        }

        all_case_ids = {
            case.test_case_id
            for case in test_cases
        }

        requested_changed_ids = {
            str(item).strip()
            for item in (
                changed_test_case_ids
                or []
            )
            if str(item).strip()
        }

        delta_mode = bool(
            requested_changed_ids
        )

        if delta_mode:
            target_cases = [
                case
                for case in test_cases
                if case.test_case_id
                in requested_changed_ids
            ]
        else:
            target_cases = list(test_cases)

        if delta_mode and not target_cases:
            # Delete-only repair: there is no rewritten case to review, but
            # remaining coverage and duplicates still need verification.
            # Never interpret an empty delta as an automatic PASS.
            delta_mode = False
            target_cases = list(test_cases)
            print("[Reviewer Batch] DELETE-ONLY DELTA -> FULL REVIEW")

        batches = self._group_cases_by_requirement(
            target_cases,
            self.batch_size,
        )

        checkpoint_dir = self._review_checkpoint_dir()
        merged_issues: list[dict] = []
        merged_case_semantics: list[dict] = []
        merged_uncovered: list[str] = []
        batch_summaries: list[str] = []
        issue_keys: set[tuple[str, str, str, str]] = set()
        failed_leaf_ids: list[str] = []

        def relevant_requirements_for(
            cases: list[TestCase],
        ) -> list[Requirement]:
            ids = {
                case.requirement_id
                for case in cases
            }
            return [
                requirement for requirement in requirements
                if requirement.requirement_id in ids
            ]

        def checkpoint_path(
            cases: list[TestCase],
        ) -> Path | None:
            if checkpoint_dir is None:
                return None

            case_ids = [
                case.test_case_id
                for case in cases
            ]
            mode = (
                "delta"
                if delta_mode
                else "full"
            )
            current_ids = {case.test_case_id for case in cases}
            comparison_cases = [
                case for case in test_cases
                if case.test_case_id not in current_ids
            ]
            context = {
                "cases": self._build_test_cases_data(cases),
                "requirements": self._build_requirements_data(
                    relevant_requirements_for(cases)
                ),
                "comparison_index": self._build_test_case_index_data(
                    comparison_cases
                ),
                "previous_issues": [
                    issue for issue in (previous_issues or [])
                    if isinstance(issue, dict)
                    and (
                        str(issue.get("test_case_id", "")).strip() in current_ids
                        or not str(issue.get("test_case_id", "")).strip()
                    )
                ] if delta_mode else [],
                "full_gap_ids": sorted(full_gap_requirement_id_set),
            }
            case_fingerprint = json.dumps(
                context,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                default=str,
            )
            digest = hashlib.sha1(
                (
                    mode
                    + "|"
                    + "|".join(case_ids)
                    + "|"
                    + case_fingerprint
                ).encode("utf-8")
            ).hexdigest()[:12]
            return checkpoint_dir / (
                f"{mode}_{digest}_success.json"
            )

        def load_checkpoint(
            cases: list[TestCase],
        ) -> dict | None:
            path = checkpoint_path(cases)
            if path is None or not path.exists():
                return None
            try:
                payload = json.loads(
                    path.read_text(
                        encoding="utf-8"
                    )
                )
                if payload.get("case_ids") != [
                    case.test_case_id
                    for case in cases
                ]:
                    return None
                result = payload.get("review_result")
                return (
                    result
                    if isinstance(result, dict)
                    else None
                )
            except Exception:
                return None

        def save_checkpoint(
            cases: list[TestCase],
            result: dict,
            timeout_seconds: int,
            retry_count: int,
        ) -> None:
            path = checkpoint_path(cases)
            if path is None:
                return
            try:
                path.write_text(
                    json.dumps(
                        {
                            "case_ids": [
                                case.test_case_id
                                for case in cases
                            ],
                            "timeout_seconds": timeout_seconds,
                            "retry_count": retry_count,
                            "review_result": result,
                        },
                        ensure_ascii=False,
                        indent=2,
                        default=str,
                    ),
                    encoding="utf-8",
                )
            except Exception as exc:
                print(
                    "[Reviewer Batch] checkpoint 写入失败：",
                    exc,
                )

        def merge_result(
            result: dict,
        ) -> None:
            for requirement_id in result.get(
                "uncovered_requirement_ids",
                [],
            ) or []:
                requirement_id = str(
                    requirement_id
                ).strip()
                if (
                    requirement_id
                    and requirement_id
                    not in full_gap_requirement_id_set
                    and requirement_id
                    not in merged_uncovered
                ):
                    merged_uncovered.append(
                        requirement_id
                    )

            for _semantic in result.get("case_semantics", []) or []:
                if isinstance(_semantic, dict):
                    merged_case_semantics.append(dict(_semantic))

            for issue in result.get(
                "issues",
                [],
            ) or []:
                if not isinstance(issue, dict):
                    continue

                issue_requirement_id = str(
                    issue.get(
                        "requirement_id",
                        "",
                    )
                    or ""
                ).strip()
                issue_test_case_id = str(
                    issue.get(
                        "test_case_id",
                        "",
                    )
                    or ""
                ).strip()

                # Full Gap 是 Coverage N/A 元数据，不应仅因为 0 Case
                # 被保留成 Requirement-level Reviewer Failure。
                if (
                    issue_requirement_id
                    in full_gap_requirement_id_set
                    and not issue_test_case_id
                ):
                    continue

                key = self._review_issue_key(
                    issue
                )
                if key in issue_keys:
                    continue
                issue_keys.add(key)
                merged_issues.append(issue)

            summary = str(
                result.get(
                    "summary",
                    "",
                )
                or ""
            ).strip()
            if summary:
                batch_summaries.append(summary)

        def process_batch(
            cases: list[TestCase],
            depth: int = 0,
        ) -> None:
            if not cases:
                return

            batch_requirements = relevant_requirements_for(cases)
            resumed = load_checkpoint(cases)
            if resumed is not None:
                print(
                    "[Reviewer Batch] RESUME SUCCESS -> SKIP AI",
                    [case.test_case_id for case in cases],
                )
                resumed = self._enforce_case_evidence_boundary(
                    resumed, batch_requirements, cases, requirements)
                merge_result(resumed)
                return

            if not batch_requirements:
                for case in cases:
                    issue = {
                        "requirement_id": str(
                            case.requirement_id
                        ),
                        "test_case_id": str(
                            case.test_case_id
                        ),
                        "issue_type": "Traceability Error",
                        "description": (
                            "Reviewer Batch 找不到该 Case 对应的 Requirement。"
                        ),
                        "suggestion": (
                            "检查 Requirement ID 与生成结果的 Traceability。"
                        ),
                        "recommended_action": "manual_review",
                    }
                    merge_result({
                        "issues": [issue],
                        "uncovered_requirement_ids": [],
                        "summary": "Reviewer Batch 缺少 Requirement Context。",
                    })
                return

            current_ids = {case.test_case_id for case in cases}
            comparison_cases = [
                case for case in test_cases
                if case.test_case_id not in current_ids
            ]
            batch_previous_issues = [
                issue for issue in (previous_issues or [])
                if isinstance(issue, dict)
                and (
                    str(issue.get("test_case_id", "")).strip() in current_ids
                    or not str(issue.get("test_case_id", "")).strip()
                )
            ] if delta_mode else []
            prompt_metrics = self.estimate_batch_workload(
                batch_requirements,
                cases,
            )
            comparison_chars = len(json.dumps(
                self._build_test_case_index_data(comparison_cases),
                ensure_ascii=False, default=str,
            ))
            prompt_metrics["prompt_chars"] += comparison_chars
            prompt_metrics["estimated_total_chars"] += comparison_chars
            prompt_metrics["over_target"] = bool(
                prompt_metrics["over_target"]
                or prompt_metrics["prompt_chars"] > self.TARGET_PROMPT_CHARS
                or prompt_metrics["estimated_total_chars"]
                > self.TARGET_TOTAL_WORKLOAD_CHARS
            )

            if (
                len(cases) > 1
                and bool(
                    prompt_metrics.get(
                        "over_target",
                        False,
                    )
                )
            ):
                middle = max(
                    1,
                    len(cases) // 2,
                )
                print(
                    "[Reviewer Batch] PROMPT BUDGET PRE-SPLIT",
                    "| Prompt chars:",
                    prompt_metrics.get("prompt_chars"),
                    "| Workload chars:",
                    prompt_metrics.get("estimated_total_chars"),
                    "| Left:",
                    [case.test_case_id for case in cases[:middle]],
                    "| Right:",
                    [case.test_case_id for case in cases[middle:]],
                )
                process_batch(
                    cases[:middle],
                    depth + 1,
                )
                process_batch(
                    cases[middle:],
                    depth + 1,
                )
                return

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
            # 外层 Workflow 可能按整份文档 Case 数把 Reviewer timeout
            # 提得很高；Local Batch 不应继承数十分钟起步值。
            # 先以适合 10 Case 左右的上限运行，失败后再逐级加时。
            current_timeout = min(
                original_timeout,
                600,
            )
            retry_count = 0
            last_exc: Exception | None = None

            while True:
                self.client.timeout = current_timeout

                try:
                    # 每个 Local Batch 独立做完整语义审查。
                    # 同一 Requirement 的 Cases 会尽量被放在同一 Batch。
                    result = self._review_once(
                        requirements=batch_requirements,
                        test_cases=cases,
                        changed_test_case_ids=(
                            [case.test_case_id for case in cases]
                            if delta_mode else None
                        ),
                        previous_issues=batch_previous_issues,
                        full_gap_requirement_ids=(
                            full_gap_requirement_id_set
                        ),
                        comparison_test_cases=comparison_cases,
                        global_requirements=requirements,
                    )

                    if not isinstance(result, dict):
                        raise RuntimeError(
                            "Reviewer Batch 未返回 object。"
                        )

                    save_checkpoint(
                        cases,
                        result,
                        current_timeout,
                        retry_count,
                    )
                    merge_result(result)
                    self.client.timeout = original_timeout
                    print(
                        "[Reviewer Batch] SUCCESS",
                        [case.test_case_id for case in cases],
                        "| Depth:",
                        depth,
                        "| Retry:",
                        retry_count,
                    )
                    return

                except Exception as exc:
                    last_exc = exc

                    error_text = str(
                        exc
                    ).lower()
                    is_timeout = bool(
                        "timeout" in error_text
                        or "timed out" in error_text
                        or "超时" in error_text
                    )

                    direct_split_long_timeout = bool(
                        is_timeout
                        and RuntimeTimeoutManager
                        .should_direct_split_after_timeout(
                            current_timeout=current_timeout,
                            batch_item_count=len(cases),
                        )
                    )

                    if direct_split_long_timeout:
                        print(
                            "[Reviewer Batch] LONG TIMEOUT -> "
                            "DIRECT SPLIT",
                            "| Current Timeout:",
                            current_timeout,
                            "秒",
                            "| Cases:",
                            [
                                case.test_case_id
                                for case in cases
                            ],
                        )
                        break

                    if retry_count < self.max_batch_retries:
                        retry_count += 1
                        current_timeout = max(
                            current_timeout + 60,
                            int(current_timeout * 1.5),
                        )
                        print(
                            "[Reviewer Batch] CALL FAILED -> "
                            "INCREASE TIMEOUT RETRY",
                            f"({retry_count}/{self.max_batch_retries})",
                            "| New Timeout:",
                            current_timeout,
                            "秒",
                            "| Cases:",
                            [case.test_case_id for case in cases],
                            "| Error:",
                            str(exc),
                        )
                        continue

                    break

            self.client.timeout = original_timeout

            if len(cases) > 1:
                middle = max(
                    1,
                    len(cases) // 2,
                )
                print(
                    "[Reviewer Batch] FAILED -> RECURSIVE SPLIT",
                    "| Left:",
                    [case.test_case_id for case in cases[:middle]],
                    "| Right:",
                    [case.test_case_id for case in cases[middle:]],
                )
                process_batch(
                    cases[:middle],
                    depth + 1,
                )
                process_batch(
                    cases[middle:],
                    depth + 1,
                )
                return

            case = cases[0]
            failed_leaf_ids.append(
                case.test_case_id
            )
            merge_result({
                "passed": False,
                "uncovered_requirement_ids": [],
                "issues": [
                    {
                        "requirement_id": str(
                            case.requirement_id
                        ),
                        "test_case_id": str(
                            case.test_case_id
                        ),
                        "issue_type": "Other",
                        "description": (
                            "Reviewer 已增加 Timeout、重试并缩小到单 Case，"
                            "仍未获得有效 Structured Output。原始错误："
                            + str(last_exc or "unknown error")
                        ),
                        "suggestion": (
                            "保留当前 Test Case，不删除；该 Case 转人工 Review，"
                            "其他已成功 Reviewer Batch 不重新执行。"
                        ),
                        "recommended_action": "manual_review",
                    }
                ],
                "summary": (
                    "Reviewer 单 Case 技术失败，已降级为 Manual Review。"
                ),
            })

        print(
            "[Reviewer Batch] Plan:",
            len(batches),
            "batch(es)",
            "| Mode:",
            "DELTA" if delta_mode else "FULL",
            "| Target Cases:",
            len(target_cases),
            "| Max Batch Size:",
            self.batch_size,
            "| Prompt Target:",
            self.TARGET_PROMPT_CHARS,
            "| Workload Target:",
            self.TARGET_TOTAL_WORKLOAD_CHARS,
        )

        for batch in batches:
            process_batch(batch)
            graceful_file = str(os.getenv("UAT_TASK_GRACEFUL_STOP_FILE", "")).strip()
            if graceful_file and Path(graceful_file).exists():
                raise RuntimeError("UAT_GRACEFUL_STOP_REQUESTED")

        # Coverage is a whole-suite property in BOTH full and delta modes.
        # Check it deterministically against the entire current Test Case set.
        if test_cases:
            covered_requirement_ids = {
                str(case.requirement_id).strip()
                for case in test_cases
            }
            for requirement in requirements:
                requirement_id = str(
                    requirement.requirement_id
                ).strip()
                if (
                    requirement_id
                    and requirement_id
                    not in full_gap_requirement_id_set
                    and requirement_id
                    not in covered_requirement_ids
                    and requirement_id
                    not in merged_uncovered
                ):
                    merged_uncovered.append(
                        requirement_id
                    )

        passed = not merged_issues and not merged_uncovered

        summary_parts = [
            (
                "Resilient Reviewer 完成："
                f"{len(target_cases)} Cases / {len(batches)} initial batches。"
            )
        ]

        if full_gap_requirement_id_set:
            summary_parts.append(
                "Full Gap Coverage N/A："
                + ", ".join(
                    sorted(
                        full_gap_requirement_id_set
                    )
                )
                + "。"
            )

        if failed_leaf_ids:
            summary_parts.append(
                "技术失败已降级 Manual Review："
                + ", ".join(failed_leaf_ids)
                + "。"
            )

        if batch_summaries:
            # 避免汇总再次变成超长文本。
            summary_parts.append(
                "Batch summaries: "
                + " | ".join(batch_summaries[:6])[:1200]
            )

        return {
            "passed": passed,
            "uncovered_requirement_ids": merged_uncovered,
            "issues": merged_issues,
            "case_semantics": merged_case_semantics,
            "summary": " ".join(summary_parts),
        }

    def _review_once(
        self,
        requirements: list[Requirement],
        test_cases: list[TestCase],
        changed_test_case_ids: list[str] | None = None,
        previous_issues: list[dict] | None = None,
        full_gap_requirement_ids: list[str] | set[str] | None = None,
        comparison_test_cases: list[TestCase] | None = None,
        global_requirements: list[Requirement] | None = None,
    ) -> dict:

        if not requirements:

            raise RuntimeError(
                "Batch Reviewer 收到的 Requirements 为空"
            )

        if not test_cases:

            raise RuntimeError(
                "Batch Reviewer 收到的 Test Cases 为空"
            )

        # =================================================
        # 1. Python 侧先做最基本的 Traceability 校验
        # =================================================

        valid_requirement_ids = {
            requirement.requirement_id
            for requirement in requirements
        }

        test_case_ids = set()

        for test_case in test_cases:

            if (
                test_case.requirement_id
                not in valid_requirement_ids
            ):

                raise RuntimeError(
                    "Test Case 引用了不存在的 requirement_id："
                    f"{test_case.test_case_id} -> "
                    f"{test_case.requirement_id}"
                )

            if (
                test_case.test_case_id
                in test_case_ids
            ):

                raise RuntimeError(
                    "发现重复 Test Case ID："
                    f"{test_case.test_case_id}"
                )

            test_case_ids.add(
                test_case.test_case_id
            )

        # =================================================
        # 2. 转换为适合发送给 CodeBuddy 的数据
        # =================================================

        requirements_data = (
            self._build_requirements_data(
                requirements
            )
        )

        requested_changed_id_set = {
            str(test_case_id).strip()
            for test_case_id in (
                changed_test_case_ids
                or []
            )
            if str(test_case_id).strip()
        }

        # 只把当前仍存在的 changed Case 作为 Delta Review 完整输入。
        # 被 Python delete 的 Case 已不在 test_cases 中，但仍可通过
        # previous_issues + 当前精简索引确认删除是否生效。
        changed_id_set = (
            requested_changed_id_set
            & test_case_ids
        )

        delta_mode = bool(
            requested_changed_id_set
        )

        if delta_mode:

            changed_cases = [
                test_case
                for test_case in test_cases
                if test_case.test_case_id
                in changed_id_set
            ]

            unchanged_cases = [
                test_case
                for test_case in test_cases
                if test_case.test_case_id
                not in changed_id_set
            ]

            cases_data = (
                self._build_test_cases_data(
                    changed_cases
                )
            )

            unaffected_case_index = (
                self._build_test_case_index_data(
                    unchanged_cases + list(comparison_test_cases or [])
                )
            )

        else:

            cases_data = (
                self._build_test_cases_data(
                    test_cases
                )
            )

            unaffected_case_index = self._build_test_case_index_data(
                list(comparison_test_cases or [])
            )

        requirements_text = json.dumps(
            requirements_data,
            ensure_ascii=False,
            indent=2
        )

        cases_text = json.dumps(
            cases_data,
            ensure_ascii=False,
            indent=2
        )

        unaffected_case_index_text = json.dumps(
            unaffected_case_index,
            ensure_ascii=False,
            indent=2
        )

        previous_issues_text = json.dumps(
            list(previous_issues or []),
            ensure_ascii=False,
            indent=2
        )

        full_gap_requirement_id_set = {
            str(requirement_id).strip()
            for requirement_id in (
                full_gap_requirement_ids
                or []
            )
            if str(requirement_id).strip()
        }

        visible_requirement_ids = {
            str(
                requirement.requirement_id
            ).strip()
            for requirement in requirements
        }

        visible_full_gap_ids = sorted(
            full_gap_requirement_id_set
            & visible_requirement_ids
        )

        full_gap_context_text = (
            ", ".join(visible_full_gap_ids)
            if visible_full_gap_ids
            else "None"
        )

        if delta_mode:
            review_scope_intro = """
请执行一次 Delta Semantic Review。

本轮发生在 Selective Repair 之后。
不要重新完整审查所有未修改案例。

你的主要任务是：
1. 检查本轮被 rewrite 的案例是否解决上一轮问题；
2. 检查这些修改是否引入新的 Unsupported Assumption / Drift / Cross Requirement；
3. 使用“未修改案例精简索引”检查修改案例是否与现有案例重复；
4. 检查修改后 Traceability 与 Requirement Coverage 是否仍然成立。

未修改案例只提供精简索引，不需要重新评价其 Steps / Test Data 等细节。
上一轮 manual_review / Requirement-level Gap 会由 Python 工作流确定性保留，
因此不要为了重复报告这些未改变问题而扩大审查范围。
"""
            cases_section_title = (
                "本轮修改后的 Test Cases（完整内容）"
            )
            delta_context_text = f"""
# =================================================
# 未修改 Test Cases 精简索引
# =================================================

{unaffected_case_index_text}

# =================================================
# 上一轮 Reviewer Issues（用于确认修复目标）
# =================================================

{previous_issues_text}
"""
        else:
            review_scope_intro = """
请审查本批完整 UAT Test Cases，并用全局案例精简索引作跨批对照。
本批 Requirement 是当前案例的直接业务依据；不能凭索引推造其他需求规则。
只对本批完整案例报告 Case-level Issue；跨批重复可以用索引识别。
Requirement 覆盖率另由 Python 对整份测试集做确定性检查。
"""
            cases_section_title = "本批完整 Test Cases"
            delta_context_text = f"""
# =================================================
# 其他 Batch 的 Test Cases 精简索引（全局重复对照）
# =================================================
{unaffected_case_index_text}
"""

        # =================================================
        # 3. Batch Semantic Review Prompt
        # =================================================

        prompt = f"""
{review_scope_intro}

请遵循当前项目已加载的 Project Skill：

- uat-quality-review

同时参考：

- banking-requirement-guard

注意：

如果当前需求文档不是银行业务，
不得因为加载了 banking-requirement-guard
而主动加入任何银行业务概念、规则或参数。

banking-requirement-guard
在非银行文档中只能作为
“不要创造源需求不存在业务事实”
这一类防幻觉约束参考。

本次任务只负责 Review。

不要重新生成 Test Case。

# =================================================
# 本批 Test Cases 所对应的 Requirements
# =================================================

{requirements_text}

# =================================================
# Per-Case Formal Evidence Boundary
# =================================================

每个 Case 只能使用其自身 requirement_id 下的正式 AC、
现有机制明确批准的 Clarification，或明确批准的跨 Requirement 依赖。

同一 Batch 中出现的其他 Requirement 只是上下文，
不得因为它们出现在本批中，就自动成为当前 Case 的业务证据。

必须严格区分：
A. 业务操作发生（例如 debit is reversed）；
B. 交易状态发生变化（例如 customer sees updated status）；
C. 交易状态具有指定枚举值（例如 status = REVERSED）。

A 不自动证明 B，B 不自动证明 C。
状态枚举值必须能由当前 Requirement 的正式 AC 或已批准来源直接支持。

# =================================================
# {cases_section_title}
# =================================================

{cases_text}

{delta_context_text}

# =================================================
# Generator 已确认的 Full Gap / Coverage N/A
# =================================================

{full_gap_context_text}

如果某 Requirement ID 出现在上面的 Full Gap 列表中：
- 允许该 Requirement 当前为 0 Test Case；
- 不得仅因为 0 Test Case 将其加入 uncovered_requirement_ids；
- 不得仅因为 Full Gap 本身输出 Requirement-level Coverage Gap / manual_review Issue；
- Full Gap 继续作为 Requirement Gap 元数据保留，等待业务确认；
- Full Gap 不影响其他可执行 Requirement 的 Reviewer PASS / FAIL。

# =================================================
# 全局审查目标
# =================================================

请重点检查以下问题：

1. Requirement Coverage

   检查每条“可执行 Requirement”
   是否至少存在一条真正相关的 Test Case。

   已明确列入 Full Gap / Coverage N/A 的 Requirement
   不要求存在 Test Case，也不得计为 uncovered。

   对非 Full Gap Requirement，
   如果完全没有覆盖，
   将 Requirement ID
   放入 uncovered_requirement_ids。

2. Requirement ↔ Test Case Traceability

   每个 Test Case 的 requirement_id
   是否与其实际验证目标一致。

   不得仅仅因为 requirement_id 字段写对了
   就认为 Traceability 正确。

3. Requirement Drift

   Test Case 是否偏离
   对应 Requirement 的实际业务含义。

4. Unsupported Assumption

   是否把 Requirement 没有说明的内容
   当成确定事实。

5. Business Rule Hallucination

   是否自行创造：
   - 数值阈值
   - 业务公式
   - 审批规则
   - 状态顺序
   - 用户角色
   - 权限
   - 通知方式
   - UI 行为
   - API
   - 数据库行为
   - 后台任务
   - 其他未经源 Requirements 支持的事实。

6. Cross Requirement

   本批案例的关联 Requirements 可见；其余案例仅提供精简索引用于对照。
   不得依据其他案例索引臆造跨 Requirement 的业务规则。

   允许理解“源 Requirements 明确建立”的关联关系。

   但不得把 Requirement A
   的业务规则无依据地传播到 Requirement B。

7. Duplicate Scenario

   从整份测试集角度检查：
   - 完全重复案例
   - 高度相似案例
   - 仅修改测试数据但测试目标相同的案例
   - 不同 Requirement 下实际上重复验证同一目标的案例

   只有真正影响测试集质量的重复
   才判定为问题。

8. Positive / Negative / Boundary

   不要求每条 Requirement
   固定同时拥有三种 Test Type。

   可以存在：
   - Positive
   - Negative
   - Boundary
   - Positive + Negative
   - Positive + Negative + Negative
   - Negative + Negative + Negative
   等合理组合。

9. Positive

   只有源 Requirement
   明确提供正常、允许或成功行为时，
   Positive 才有依据。

10. Negative

    对明确禁止、非法、异常、
    权限限制、格式错误、必填缺失、
    范围外、失败等场景，
    Negative 可以成立。

11. Boundary

    只有存在真正明确的临界条件时
    才应该使用 Boundary。

    “必填为空”
    不属于 Boundary，
    应属于 Negative。

12. 数值边界

    如果源 Requirement
    明确给出 MIN / MAX，

    MIN-1、MIN、MAX、MAX+1
    可以作为测试设计推导。

    这不属于业务规则幻觉。

13. 离散枚举

    如果 Requirement
    给出离散允许值集合，

    不得错误解释成连续范围。

14. Requirement Gap / TBD

    如果源 Requirement
    本身缺少：
    - 阈值
    - 公式
    - 字段集合
    - 格式定义
    - 状态转换矩阵
    - 通知方式
    - 操作入口
    等信息，

    正确标记：
    - 待业务确认
    - 执行前由业务方确认
    - 规则确认前暂缓执行

    可以视为正确处理。

    Requirement Gap
    不等于 Semantic Review FAIL。

15. 不得为了“立即可执行”
    强迫 Generator
    补充源 Requirements
    未提供的事实。

16. 状态名称 ≠ 状态转换矩阵

    如果 Requirements
    只列出状态名称，
    并说明“不能随意跳转”，
    但没有转换矩阵，

    不得自行推导：
    - 合法状态对
    - 非法状态对
    - 状态先后顺序
    - 必经状态
    - 终止状态

17. 如果状态列表中存在“等”，
    不得把已列状态
    当作封闭完整集合。

18. 对缺失状态矩阵的场景，

    使用：
    “业务方确认的合法状态对”
    或
    “业务方确认的禁止状态对”

    并明确待确认，
    可以视为合理测试设计。

19. Expected Result

    必须能够由源 Requirements
    直接支持。

    不得为了让案例更具体
    而创造：
    - 必须弹窗
    - 必须报某文案
    - 必须保存数据库
    - 必须调用某接口
    - 必须记录日志
    - 必须自动重试
    等未定义行为。

20. 字段集合

    如果只写“必填信息”
    但没有列出具体成员，

    不得自行认定某个字段
    一定属于或不属于该集合。

21. 格式规则

    如果只写“基本格式校验”
    但没有给出具体格式，

    不得自行创造：
    - 位数
    - 字符组成
    - 正则
    - 前缀
    - 校验位
    等规则。

22. 校验优先级

    如果多个规则并存，
    但没有说明先后关系，

    不得创造：
    - 校验优先级
    - 提示优先级
    - 唯一失败原因
    - 规则叠加顺序

23. Vague Test Design

    只有当案例因为描述过于模糊，
    已经无法判断：
    - 验证什么
    - 怎么执行
    - 预期什么

    并且这种模糊不是由
    Requirement Gap 合理造成时，
    才判为 Vague Test Design。

24. Requirement Gap
    如果被明确识别并保守处理，
    不要为了“可执行性”
    错误判失败。

# =================================================
# Issue 输出要求
# =================================================

如果发现问题：

- requirement_id：
  填主要受影响的 Requirement ID。

- test_case_id：
  如果问题对应具体 Test Case，
  填对应 ID。

  如果是 Requirement-Level 的 Coverage Gap，
  可以填空字符串 ""。

- issue_type：
  只能使用 Schema 提供的类型。

- description：
  说明实际问题，
  不要只写泛泛评价。

- suggestion：
  给出修正方向，
  但不得建议补造源 Requirements
  不存在的业务事实。

- recommended_action：
  只能使用以下三个值之一：

  1. rewrite

     适用于：
     - Unsupported Assumption
     - Cross Requirement
     - Requirement Drift
     - Traceability Error
     - Vague Test Design
     - 可通过收敛 Expected Result、
       Test Steps、Scenario、Test Type
       等方式修正的问题。

     rewrite 表示：
     保留该 Test Case，
     但只重写这一条案例，
     不影响其他 Test Case。

  2. delete

     适用于：
     - Duplicate Scenario
     - 当前案例没有新增有效验证目标
     - 仅修改测试数据但测试目标相同
     - 已被其他 Test Case 完整覆盖

     delete 表示：
     删除该 Test Case，
     不要求为了维持案例数量而补造新案例。

  3. manual_review

     适用于：
     - Requirement Gap / TBD
     - 源 Requirement 信息不足，
       无法依据现有事实自动修复
     - 继续自动改写容易造成业务规则幻觉
     - 问题需要业务方确认后才能决定如何测试

     manual_review 表示：
     不自动重写、不自动删除，
     保留该问题供人工确认。

  人工确认只能来自用户在 Workbench/AI Chat 中的真实操作及有效记录。
  不得在 summary、notes 或 issue 中声称“已通过人工复核解决”“人工已批准”，
  Reviewer 不是人工审核人，也没有人工审批权限。

结构化元数据（rewrite / manual_review Issue 必须尽量完整；旧格式可以缺省，
Python 会按保守规则处理，缺失字段绝不等于证据充分）：

- case_version：
  原样回填输入 Test Case 的 case_version。它是内容身份，不是业务证据。
  Python 会用真实当前 Case 重新绑定，模型回填错误不会获得任何权限。

- target_fields：
  仅填写该问题直接涉及的 Case 字段，可取值：
  scenario、preconditions、test_data、test_steps、
  expected_result、test_type、priority、ac_ref。
  rewrite 必须给出至少一个具体字段；无法确定时返回空数组，
  Python 将按问题类型使用保守默认范围并要求正式证据。

- concrete_error：
  用一句话说明当前 Case 的具体错误（不是泛泛评价）；
  可以与 description 相同，但必须能定位到字段或语句。

- ac_refs：
  该 Issue 直接涉及的 AC 引用（例如“原文第2条”）。只允许引用该 Case
  自身 requirement_id 下真实存在的 AC；没有正式 AC 时返回空数组。

- evidence_refs：
  仅填写你能从本次输入的 Requirements / 已批准 Clarification 原文中
  精确定位到的证据标识或原文短句；不得填写推测、常识或模型自造规则。
  这些引用会由 Python 对照 Run 的正式证据库逐条校验，失败即不授权。

- evidence_sources：
  evidence_refs 的来源说明，例如 UPLOADED_REQUIREMENT / FORMAL_AC /
  APPROVED_CLARIFICATION。Reviewer 自己的分析不是业务证据来源。

- missing_business_information：
  当前无法从正式来源确定的业务事实列表。非空且没有正式证据时，
  Python 会把该 Issue 转人工，而不是自动修复。

- requires_investigation：
  仅当确实需要读取正式来源（Requirement / Formal AC）才能确定修复依据时
  返回 true。不能为了触发调查而猜测，也不能因为普通措辞问题返回 true。

- requires_human_confirmation：
  问题涉及业务规则冲突、缺失权威依据、超出允许修改范围或必须由业务方
  决定时返回 true。true 时 Python 不自动修复。

- repair_basis：
  当前修复所依据的正式来源要点（只引用输入中的原文，不得创造规则）。

- repair_direction：
  最小必要修改方向。不得建议补造 Requirements 中不存在的业务事实。

- uncertainty_kind：
  NONE（默认）、
  SOURCE_INTERPRETATION_CONFLICT（正式来源解释冲突）、
  FORMAL_CONSTRAINT_INTERPRETATION（正式条件落实存在待核对问题）、
  APPLICABILITY_UNCERTAIN（适用范围不确定）、
  FORMAL_SOURCE_LOOKUP_NEEDED（需要核对正式来源）。
  只有确实存在具体、值得调查的正式证据或语义问题时才使用非 NONE。

- unresolved_constraint_hint：
  用一句话描述仍需核对的正式条件；这是候选判断，不是已验证业务事实。

- evidence_lookup_needed：
  仅表示存在具体正式来源核对需求；不能单独作为升级调查依据。

普通格式错误、明显 Expected Result 错误、简单 Rewrite、
Requirement 本身缺少正式业务事实，不得标记为疑难升级问题。

Reviewer 的 description / suggestion / repair_direction 只是问题识别与
修复方向，不是权威银行业务证据；Python Gate 不会仅凭这些文本授权修改。

推荐动作必须根据问题本质选择，
不能为了自动修复而一律返回 rewrite。

特别规则：

- Duplicate Scenario
  如果没有独立测试价值，
  通常优先 recommended_action = "delete"。

- Last Case / Coverage Protection

  在推荐 delete 之前，
  必须先判断该 Test Case 是否是其 Requirement
  当前唯一剩余的 Test Case。

  如果删除该案例会让该 Requirement
  变成 0 Test Case：

  1. 不得仅为了去重而直接推荐 delete。

  2. 如果该 Requirement 还存在
     源 Requirements 明确支持的、
     独立且有新增验证价值的测试目标，
     优先 recommended_action = "rewrite"。

  3. 如果无法从源 Requirements
     安全得到可替代的独立测试目标，
     recommended_action = "manual_review"。

  4. 不得为了维持 Requirement Coverage
     而补造新的业务规则、阈值、状态转换、
     权限、字段规则或其他 Unsupported Assumption。

  5. Coverage 不能凌驾于业务真实性。
     无法安全自动替代时，
     宁可进入 manual_review，
     也不要创造虚假的新 Test Case。

- Requirement Gap / TBD
  如果无法依据源 Requirements
  自动形成可判定的测试标准，
  优先 recommended_action = "manual_review"。

- Coverage Gap
  如果 test_case_id 为空，
  recommended_action = "manual_review"。
  当前 Reviewer 不负责自动补生成缺失案例。

# =================================================
# case_semantics：同一次调用内完成 Case→AC 语义核验
# =================================================

对这批里的**每一条** Test Case 都输出一个 case_semantics 元素：

- semantic_alignment：
  - CONFORMS：Case 的测试条件、操作与预期结果在业务语义上符合该 Requirement；
  - DEVIATES：存在明确的业务冲突（如需求要求“失败则不扣款”，Case 却期望扣款）；
  - UNCERTAIN：仅凭原文无法判定，必须交人工。
- ac_matches：针对这条 Case 关联的每条 AC 各给一条，逐条说明：
  - ac_marker：只填编号（如 "原文第2条" / "AC-2"），**不得复写或改写 AC 原文**；
  - verdict：VERIFIED / PARTIAL / NOT_TESTED / UNCERTAIN；
  - reason：必须说明 Case 的哪一步、哪个预期结果支撑该判断，不能只写“符合”；
  - evidence：引用 Case 自身的关键句（用于人工复核），不要编造原文。
- notes：需要人工确认或后续修复的要点，可为空字符串。

严格约束：
1. AC 原文一律以本次输入的 Requirements / 已批准澄清为准，模型不得重新生成；
2. 允许同义表达，不得因为 Case 没有逐字复述 AC 就判 DEVIATES；
3. 不同业务条件（如“延迟保持 PENDING”与“失败不扣款”）不得互相覆盖；
4. 不能确定的给 UNCERTAIN，不要为了通过而写成 CONFORMS。

# =================================================
# passed 判定规则
# =================================================

passed = true 的含义是：

这批测试案例在：
- Requirement Coverage
- Traceability
- 需求一致性
- 防业务幻觉
- 重复控制
- Test Type 合理性
- Requirement Gap 处理

方面没有发现实质性问题。

passed = true
不代表被测业务系统已经通过 UAT。

passed = true
也不要求所有案例当前都能立即执行。

如果某案例因为 Requirement Gap
而正确标记待确认 / 暂缓执行，
仍然可以 passed = true。

如果：

- uncovered_requirement_ids 非空
或
- issues 非空

则：

passed 必须为 false。

如果：

passed = true

则必须：

uncovered_requirement_ids = []
issues = []

只审查会影响：
- UAT 正确性
- Requirement Coverage
- Traceability
- 业务真实性
- 测试集有效性

的实质性问题。

不要因为单纯措辞风格不同
或个人偏好的测试写法
而判失败。

输出必须严格符合 JSON Schema。
"""

        # =================================================
        # 4. 调用 CodeBuddy
        # =================================================

        result = self.client.generate_structured(
            prompt=prompt,
            schema=self.OUTPUT_SCHEMA
        )

        # =================================================
        # 5. 基础结构校验
        # =================================================

        if not isinstance(
            result,
            dict
        ):

            raise RuntimeError(
                "AI Review 返回结果不是 JSON 对象"
            )

        passed = result.get(
            "passed"
        )

        uncovered_requirement_ids = (
            result.get(
                "uncovered_requirement_ids"
            )
        )

        issues = result.get(
            "issues"
        )

        summary = result.get(
            "summary"
        )

        if not isinstance(
            passed,
            bool
        ):

            raise RuntimeError(
                "AI Review 缺少合法的 passed"
            )

        if not isinstance(
            uncovered_requirement_ids,
            list
        ):

            raise RuntimeError(
                "AI Review 缺少合法的 "
                "uncovered_requirement_ids"
            )

        if not isinstance(
            issues,
            list
        ):

            raise RuntimeError(
                "AI Review 缺少合法的 issues"
            )

        if not isinstance(
            summary,
            str
        ):

            raise RuntimeError(
                "AI Review 缺少合法的 summary"
            )

        # =================================================
        # 6. Full Gap / Coverage N/A 归一化
        # =================================================

        original_uncovered_count = len(
            uncovered_requirement_ids
        )
        original_issue_count = len(
            issues
        )

        uncovered_requirement_ids = [
            requirement_id
            for requirement_id in (
                uncovered_requirement_ids
            )
            if str(
                requirement_id
            ).strip()
            not in full_gap_requirement_id_set
        ]

        issues = [
            issue
            for issue in issues
            if not (
                isinstance(issue, dict)
                and str(
                    issue.get(
                        "requirement_id",
                        "",
                    )
                    or ""
                ).strip()
                in full_gap_requirement_id_set
                and not str(
                    issue.get(
                        "test_case_id",
                        "",
                    )
                    or ""
                ).strip()
            )
        ]

        removed_full_gap_artifact = bool(
            len(uncovered_requirement_ids)
            != original_uncovered_count
            or len(issues)
            != original_issue_count
        )

        if (
            removed_full_gap_artifact
            and not uncovered_requirement_ids
            and not issues
        ):
            passed = True

        result[
            "uncovered_requirement_ids"
        ] = uncovered_requirement_ids
        result[
            "issues"
        ] = issues
        result[
            "passed"
        ] = passed

        # =================================================
        # 7. 校验 uncovered Requirement ID
        # =================================================

        for requirement_id in (
            uncovered_requirement_ids
        ):

            if (
                requirement_id
                not in valid_requirement_ids
            ):

                raise RuntimeError(
                    "AI Review 返回了不存在的 "
                    "uncovered requirement_id："
                    f"{requirement_id}"
                )

        # =================================================
        # 8. 校验 Issues
        # =================================================

        allowed_issue_types = {
            "Coverage Gap",
            "Traceability Error",
            "Requirement Drift",
            "Unsupported Assumption",
            "Business Rule Hallucination",
            "Cross Requirement",
            "Vague Test Design",
            "Duplicate Scenario",
            "Other"
        }

        allowed_recommended_actions = {
            "rewrite",
            "delete",
            "manual_review"
        }

        for issue in issues:

            if not isinstance(
                issue,
                dict
            ):

                raise RuntimeError(
                    "AI Review issue 不是 JSON 对象"
                )

            issue_requirement_id = (
                issue.get(
                    "requirement_id"
                )
            )

            issue_test_case_id = (
                issue.get(
                    "test_case_id"
                )
            )

            issue_type = (
                issue.get(
                    "issue_type"
                )
            )

            recommended_action = (
                issue.get(
                    "recommended_action"
                )
            )

            if (
                issue_requirement_id
                not in valid_requirement_ids
            ):

                raise RuntimeError(
                    "AI Review issue 引用了不存在的 "
                    "requirement_id："
                    f"{issue_requirement_id}"
                )

            if (
                issue_test_case_id
                and
                issue_test_case_id
                not in test_case_ids
            ):

                raise RuntimeError(
                    "AI Review issue 引用了不存在的 "
                    "test_case_id："
                    f"{issue_test_case_id}"
                )

            if (
                issue_type
                not in allowed_issue_types
            ):

                raise RuntimeError(
                    "AI Review 返回了非法 issue_type："
                    f"{issue_type}"
                )

            if (
                recommended_action
                not in allowed_recommended_actions
            ):

                raise RuntimeError(
                    "AI Review 返回了非法 recommended_action："
                    f"{recommended_action}"
                )

            if (
                issue_type == "Coverage Gap"
                and
                not issue_test_case_id
                and
                recommended_action != "manual_review"
            ):

                raise RuntimeError(
                    "Coverage Gap 且 test_case_id 为空时，"
                    "recommended_action 必须为 manual_review"
                )

        # =================================================
        # 9. 结果一致性校验
        # =================================================

        if (
            passed
            and
            (
                issues
                or
                uncovered_requirement_ids
            )
        ):

            raise RuntimeError(
                "AI Review 返回结果矛盾："
                "passed=True，"
                "但 issues 或 "
                "uncovered_requirement_ids 不为空"
            )

        if (
            not passed
            and
            not issues
            and
            not uncovered_requirement_ids
        ):

            raise RuntimeError(
                "AI Review 返回结果矛盾："
                "passed=False，"
                "但没有 issues，"
                "也没有 uncovered_requirement_ids"
            )

        return self._enforce_case_evidence_boundary(
            _bind_structured_issue_identity(result, test_cases),
            requirements, test_cases, global_requirements)
