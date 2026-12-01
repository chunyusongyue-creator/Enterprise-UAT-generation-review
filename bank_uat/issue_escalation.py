# -*- coding: utf-8 -*-
"""Early Issue ReAct escalation orchestration (Gate 1/2 only).

No Repair is executed here.  The function is called from ai_main before
Coverage Feedback so later authoritative audits never see a stale Case set.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

from bank_uat.issue_controller import (
    evaluate_escalation_eligibility,
    evaluate_second_repair_eligibility,
)
from bank_uat.formal_evidence import (
    refs_from_tool_trace,
    verify_formal_evidence_refs,
)
from bank_uat.repair_loop import (
    RepairLoopController,
)


def _action_store_path(run_dir) -> Path:
    return Path(run_dir) / "issue_repair_actions.json"


def _load_actions(run_dir) -> dict:
    path = _action_store_path(run_dir)
    if not path.is_file():
        return {"schema_version": "BANK_V1_ISSUE_REPAIR_ACTIONS_V1",
                "actions": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return {"schema_version": "BANK_V1_ISSUE_REPAIR_ACTIONS_V1",
                "actions": {}}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("schema_version", "BANK_V1_ISSUE_REPAIR_ACTIONS_V1")
    data.setdefault("actions", {})
    return data


def _save_actions(run_dir, data: dict) -> None:
    path = _action_store_path(run_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name("." + path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2,
                               default=str), encoding="utf-8")
    os.replace(temp, path)


def _action_key(key_prefix: str, gate2: dict) -> str:
    return "|".join([
        str(key_prefix),
        str(gate2.get("issue_id") or ""),
        str(gate2.get("case_id") or ""),
        str(gate2.get("case_version") or ""),
        str(gate2.get("action_fingerprint") or ""),
    ])


def run_early_issue_escalation(
    *,
    issue_controller,
    final_cases,
    review_result,
    repair_history,
    formal_registry,
    run_id,
    enabled,
    investigate,
    repairer=None,
    validator=None,
    quality=None,
    run_dir=None,
    repair_execution_enabled=False,
    request_budget=None,
    repair_budget_guard=None,
    reviewer_budget_guard=None,
    request_budget_enforceable=False,
    controlled_candidates=None,
):
    """Submit semantic Issues, run Gate 1/2, investigate only when eligible."""
    current_cases = {
        str(getattr(case, "test_case_id", "") or ""): case
        for case in (final_cases or [])}
    action_map = {
        "rewrite": "STEP_EXPECT_CONTRADICTION",
        "delete": "SCENARIO_GAP",
        "manual_review": "MISSING_BUSINESS_FACT",
    }
    submitted = 0
    investigated = 0
    records = []
    committed_case_ids = []
    committed_issue_ids = []
    repair_loop = None
    if run_dir is not None:
        from src.graph.uat_workflow import _check_graceful_stop as _stop_check
        repair_loop = RepairLoopController(
            run_dir, str(run_id or ""), stop_check=_stop_check)
    actions_data = _load_actions(run_dir) if run_dir is not None else None

    def _budget_used() -> int:
        if request_budget is not None:
            return int(request_budget.used())
        return int(
            (issue_controller.load().get("budget") or {}).get(
                "used_model_calls", 0))

    def _budget_max() -> int:
        if request_budget is not None:
            return int(request_budget.max_calls)
        return int(
            (issue_controller.load().get("budget") or {}).get(
                "max_model_calls", 0))

    def _budget_remaining() -> int:
        if request_budget is not None and hasattr(
                request_budget, "remaining"):
            return int(request_budget.remaining())
        return max(0, _budget_max() - _budget_used())
    issues_to_process = list(
        (review_result or {}).get("issues") or [])
    if controlled_candidates:
        from bank_uat.repair_history import case_fingerprint
        history_events = list(
            (repair_history or {}).get("events") or [])
        for candidate in controlled_candidates:
            if not isinstance(candidate, dict):
                continue
            source = str(candidate.get("source") or "")
            handle = str(candidate.get("handle") or "")
            issue = candidate.get("issue")
            case_id = str(candidate.get("case_id") or "")
            version = str(candidate.get("case_version") or "")
            case = current_cases.get(case_id)
            if (source != "ORDINARY_REPAIR_EXHAUSTED"
                    or not handle
                    or not isinstance(issue, dict)
                    or case is None
                    or not version
                    or case_fingerprint(case) != version):
                continue
            if (str(issue.get("recommended_action") or "").lower()
                    != "rewrite"
                    or str(issue.get("issue_type") or "").upper()
                    == "MISSING_BUSINESS_FACT"):
                continue
            event = next(
                (item for item in history_events
                 if str(item.get("case_id") or "") == case_id
                 and str(item.get("after_fingerprint") or "") == version
                 and item.get("repair_executed") is True
                 and item.get("reviewer_rechecked") is True
                 and item.get("changed_fields")),
                None)
            if event is None:
                continue
            from bank_uat.controlled_candidate_registry import claim
            if not claim(str(run_id or ""), handle, case_id, version, issue):
                continue
            candidate_issue = dict(issue)
            candidate_issue["test_case_id"] = case_id
            candidate_issue["requirement_id"] = str(
                candidate.get("requirement_id") or "")
            candidate_issue["_controlled_escalation"] = True
            issues_to_process.append(candidate_issue)
    for issue in issues_to_process:
        if not isinstance(issue, dict):
            continue
        action = str(
            issue.get("recommended_action") or "manual_review").lower()
        # Early escalation is only for semantic Issues; Python/Technical/Human
        # routing remains in the late Issue Controller audit.
        if action not in {"rewrite", "delete"}:
            continue
        issue_type = action_map.get(action, "MISSING_BUSINESS_FACT")
        target = str(
            issue.get("test_case_id") or issue.get("requirement_id") or "")
        record = issue_controller.submit(
            stage="reviewer",
            issue_type=issue_type,
            target_id=target,
            requirement_id=str(issue.get("requirement_id") or ""),
            evidence=str(
                issue.get("description") or issue.get("reason") or "")[:600],
            severity="medium",
            detail={
                "recommended_action": action,
                "target_fields": list(
                    issue.get("target_fields")
                    or issue.get("change_fields")
                    or issue.get("fields") or []),
                "repair_objective": str(
                    issue.get("suggestion")
                    or issue.get("description") or "")[:500],
            })
        submitted += 1
        records.append(record)
        if record.get("route") != "REACT":
            continue
        case = current_cases.get(target)
        from bank_uat.repair_history import case_fingerprint
        version = case_fingerprint(case) if case is not None else ""
        budget = issue_controller.load().get("budget") or {}
        gate_issue = dict(record)
        gate_issue["test_case_id"] = target
        gate_issue["case_version"] = version
        for field in (
                "uncertainty", "evidence_conflict", "escalation_reason",
                "source_refs", "formal_evidence_refs"):
            if field in issue:
                gate_issue[field] = issue[field]
        kind = str(issue.get("uncertainty_kind") or "").strip().upper()
        if kind and kind != "NONE":
            gate_issue["uncertainty"] = {
                "kind": kind,
                "hint": str(
                    issue.get("unresolved_constraint_hint") or "")[:500],
            }
        if issue.get("evidence_lookup_needed") is True:
            gate_issue["formal_evidence_lookup_needed"] = True
        prior_versions = (
            [version] if int(record.get("attempt_count", 0)) > 0 and version
            else [])
        gate1 = evaluate_escalation_eligibility(
            gate_issue,
            repair_history=repair_history,
            current_cases=current_cases,
            review_result=review_result,
            enabled=bool(enabled),
            budget_used=_budget_used(),
            budget_max=_budget_max(),
            attempt_count=int(record.get("attempt_count", 0)),
            max_attempts=int(budget.get("max_react_attempts", 2)),
            already_investigated_versions=prior_versions,
        )
        issue_controller.record_escalation_gate(record["issue_id"], gate1)
        if not (enabled and gate1.get("eligible")):
            continue
        handled = issue_controller.handle(
            record, investigator=investigate)
        investigated += 1
        history_event = next(
            (event for event in (
                (repair_history or {}).get("events") or [])
             if event.get("case_id") == target
             and event.get("after_fingerprint") == gate1.get("case_version")),
            None)
        investigation = dict(handled.get("last_investigation") or {})
        refs = refs_from_tool_trace(
            investigation.get("tool_trace") or [],
            registry=formal_registry,
            run_id=run_id,
            requirement_id=str(record.get("requirement_id") or ""),
            issue_id=str(record.get("issue_id") or ""))
        verification = verify_formal_evidence_refs(
            refs,
            registry=formal_registry,
            run_id=run_id,
            requirement_id=str(record.get("requirement_id") or ""),
            issue_id=str(record.get("issue_id") or ""))
        investigation["new_evidence_refs"] = (
            verification.get("verified_refs") or []
            if verification.get("valid") else [])
        budget_after = issue_controller.load().get("budget") or {}
        gate2_issue = dict(record)
        gate2_issue["test_case_id"] = target
        gate2_issue["case_version"] = version
        gate2 = evaluate_second_repair_eligibility(
            gate2_issue,
            gate1=gate1,
            investigation=investigation,
            current_case=case,
            previous_repair=history_event,
            remaining_budget=_budget_remaining(),
            extra_repair_count=0,
            executed_action_fingerprints=[],
            evidence_verification=verification,
        )
        issue_controller.record_second_repair_gate(
            record["issue_id"], gate2)

        # 8C-3C-1: execute the existing Bridge only in an explicitly enabled
        # controlled environment.  Candidate is NOT committed to final cases.
        _commit_actions_saved = False
        if (repair_execution_enabled
                and gate2.get("eligible")
                and repairer is not None
                and run_dir is not None):
            budget_now = issue_controller.load().get("budget") or {}
            remaining = max(0, _budget_max() - _budget_used())
            action_key = _action_key(issue_controller.run_id, gate2)
            action_entry = (
                (actions_data or {}).get("actions", {}).get(action_key))
            if not request_budget_enforceable:
                issue_controller.record_repair_failure(
                    record["issue_id"],
                    action_fingerprint=gate2.get(
                        "action_fingerprint", ""),
                    reason="ISSUE_REQUEST_BUDGET_NOT_ENFORCEABLE",
                    before_version=version,
                    human_review=True)
            elif not callable(repair_budget_guard):
                issue_controller.record_repair_failure(
                    record["issue_id"],
                    action_fingerprint=gate2.get(
                        "action_fingerprint", ""),
                    reason="ISSUE_REQUEST_BUDGET_NOT_ENFORCEABLE",
                    before_version=version,
                    human_review=True)
            elif not callable(reviewer_budget_guard):
                issue_controller.record_repair_failure(
                    record["issue_id"],
                    action_fingerprint=gate2.get(
                        "action_fingerprint", ""),
                    reason="REVIEWER_BUDGET_GUARD_NOT_ENFORCEABLE",
                    before_version=version,
                    human_review=True)
            elif action_entry and action_entry.get("status") in {
                    "IN_PROGRESS", "VERIFIED_PENDING_COMMIT", "FAILED",
                    "UNKNOWN"}:
                issue_controller.record_repair_failure(
                    record["issue_id"],
                    action_fingerprint=gate2.get(
                        "action_fingerprint", ""),
                    reason="DUPLICATE_OR_UNSAFE_ACTION_STATE",
                    before_version=version,
                    human_review=True)
            else:
                protected = True
                if (request_budget is not None
                        and hasattr(request_budget, "protect_reviewer")):
                    protected = bool(
                        request_budget.protect_reviewer(
                            1, reserve_repair=1).get("allowed"))
                remaining = _budget_remaining()
                if not protected or remaining < 1:
                    issue_controller.record_repair_failure(
                        record["issue_id"],
                        action_fingerprint=gate2.get(
                            "action_fingerprint", ""),
                        reason="INSUFFICIENT_REPAIR_AND_REVIEW_BUDGET",
                        before_version=version)
                    continue
                actions_data["actions"][action_key] = {
                    "status": "IN_PROGRESS",
                    "issue_id": record["issue_id"],
                    "case_id": target,
                    "before_version": version,
                    "action_fingerprint": gate2.get(
                        "action_fingerprint", ""),
                    "started_at": datetime.now(timezone.utc).isoformat(
                        timespec="seconds"),
                }
                _save_actions(run_dir, actions_data)
                # Client-level guards consume each actual request. One
                # reviewer request is atomically protected above; Repair
                # can consume only the non-reserved remainder.
                try:
                    repair_issue = dict(record)
                    repair_issue["test_case_id"] = target
                    repair_issue["requirement_id"] = str(
                        record.get("requirement_id") or "")
                    repair_issue["recommended_action"] = str(
                        (record.get("detail") or {}).get(
                            "recommended_action") or "rewrite")
                    repaired = repairer(repair_issue, investigation)
                except Exception as exc:  # noqa: BLE001
                    repaired = {"action_status": "REPAIR_ERROR",
                                "error": f"{type(exc).__name__}: {exc}"}
                candidate = (
                    repaired.get("case")
                    if isinstance(repaired, dict) else None)
                reviewer = (
                    repaired.get("reviewer")
                    if isinstance(repaired, dict) else None)
                after_version = str(
                    (repaired or {}).get("after_version") or "") \
                    if isinstance(repaired, dict) else ""
                validation = (
                    validator(candidate) if validator is not None
                    and candidate is not None else None)
                quality_result = (
                    quality(candidate) if quality is not None
                    and candidate is not None else None)
                ac_status = str(getattr(
                    candidate, "ac_reference_status", "") or "")
                reviewer_ok = (
                    isinstance(reviewer, dict)
                    and reviewer.get("passed") is True)
                validator_ok = (
                    isinstance(validation, dict)
                    and validation.get("passed") is True)
                quality_ok = (
                    isinstance(quality_result, dict)
                    and quality_result.get("passed") is True)
                from src.graph.uat_workflow import field_scope_check
                _scope = field_scope_check(case, candidate, repair_issue)
                _scope_ok = not (
                    _scope.get("scope_error")
                    or _scope.get("unauthorized_fields"))
                candidate_ok = bool(
                    isinstance(repaired, dict)
                    and repaired.get("action_status") == "OBSERVED_PASS"
                    and candidate is not None
                    and after_version
                    and after_version != version
                    and reviewer_ok and validator_ok and quality_ok
                    and ac_status in {"MAPPED", "NO_FORMAL_AC"}
                    and _scope_ok)
                if repair_loop is not None:
                    repair_loop.record_round(
                        record["issue_id"], round_number=1,
                        stage="first_round_review",
                        validator=validation, reviewer=reviewer,
                        case_version=after_version or version,
                        action=str((record.get("detail") or {}).get(
                            "recommended_action") or "rewrite"),
                        passed=candidate_ok,
                        reason="" if candidate_ok else "FIRST_ROUND_NOT_PASSED")
                if candidate_ok:
                    issue_controller.record_candidate(
                        record["issue_id"],
                        action_fingerprint=gate2.get(
                            "action_fingerprint", ""),
                        before_version=version,
                        after_version=after_version,
                        candidate_case_id=str(getattr(
                            candidate, "test_case_id", "") or ""),
                        reviewer=reviewer,
                        validator=validation,
                        quality=quality_result,
                        ac_ref_status=ac_status,
                        model_calls=2,
                    )
                    _controller_committed = False
                    _commit_actions_saved = False
                    try:
                        candidate_index = next(
                            index for index, existing in enumerate(
                                final_cases)
                            if str(getattr(
                                existing, "test_case_id", "") or "")
                            == target
                            and case_fingerprint(existing) == version)
                        _commit_scope = field_scope_check(
                            final_cases[candidate_index], candidate, repair_issue)
                        if (_commit_scope.get("scope_error")
                                or _commit_scope.get("unauthorized_fields")):
                            issue_controller.record_repair_failure(
                                record["issue_id"],
                                action_fingerprint=gate2.get(
                                    "action_fingerprint", ""),
                                reason="FIELD_SCOPE_VIOLATION",
                                before_version=version,
                                after_version=after_version,
                                model_calls=2,
                                human_review=True)
                            actions_data["actions"][action_key].update({
                                "status": "FAILED",
                                "failure_reason": "FIELD_SCOPE_VIOLATION",
                            })
                            continue
                        # Persist a pre-commit audit state first.  The
                        # Candidate must not be visible if this write fails.
                        actions_data["actions"][action_key].update({
                            "status": "VERIFIED_PENDING_COMMIT",
                            "after_version": after_version,
                            "candidate_case_id": str(getattr(
                                candidate, "test_case_id", "") or ""),
                        })
                        _save_actions(run_dir, actions_data)
                        issue_controller.record_committed(
                            record["issue_id"],
                            committed_case_fingerprint=after_version,
                            candidate_case_id=str(getattr(
                                candidate, "test_case_id", "") or ""),
                        )
                        _controller_committed = True
                        actions_data["actions"][action_key].update({
                            "status": "COMMITTED",
                            "after_version": after_version,
                            "candidate_case_id": str(getattr(
                                candidate, "test_case_id", "") or ""),
                            "committed_case_fingerprint": after_version,
                        })
                        _save_actions(run_dir, actions_data)
                        _commit_actions_saved = True
                        # Expose the Candidate only after Controller and
                        # Actions audit both persisted successfully.
                        final_cases[candidate_index] = candidate
                        committed_case_ids.append(target)
                        committed_issue_ids.append(record["issue_id"])
                        if repair_loop is not None:
                            repair_loop.mark_committed_pass(
                                record["issue_id"], after_version)
                    except (StopIteration, OSError, ValueError) as exc:
                        if _controller_committed:
                            # Controller is authoritative and already says
                            # COMMITTED.  Do NOT overwrite it with FAILED.
                            # The pre-commit action state remains on disk as
                            # explicit recovery evidence; no Candidate is
                            # exposed in final_cases.
                            print(
                                "[Issue Escalation] COMMIT_AUDIT_INCOMPLETE:",
                                type(exc).__name__,
                                str(exc)[:300],
                                "| controller_committed=True",
                                "| final_cases_unchanged=True",
                                flush=True)
                            raise RuntimeError(
                                "COMMIT_AUDIT_INCOMPLETE: Controller is "
                                "COMMITTED but Actions audit was not "
                                "persisted; Candidate not exposed.") from exc
                        issue_controller.record_repair_failure(
                            record["issue_id"],
                            action_fingerprint=gate2.get(
                                "action_fingerprint", ""),
                            reason=(
                                "COMMIT_VERSION_CONFLICT"
                                if isinstance(exc, StopIteration)
                                else "COMMIT_PERSISTENCE_ERROR"),
                            before_version=version,
                            after_version=after_version,
                            model_calls=2,
                            human_review=True)
                        actions_data["actions"][action_key].update({
                            "status": "FAILED",
                            "failure_reason": "COMMIT_FAILED",
                        })
                else:
                    reason = (
                        "REPAIR_NOT_EXECUTED"
                        if not isinstance(repaired, dict)
                        or repaired.get("action_status")
                        != "OBSERVED_PASS"
                        else "REVIEWER_NOT_PASSED" if not reviewer_ok
                        else "VALIDATOR_NOT_PASSED" if not validator_ok
                        else "QUALITY_NOT_PASSED" if not quality_ok
                        else "FIELD_SCOPE_VIOLATION" if not _scope_ok
                        else "AC_ATTRIBUTION_INVALID")
                    issue_controller.record_repair_failure(
                        record["issue_id"],
                        action_fingerprint=gate2.get(
                            "action_fingerprint", ""),
                        reason=reason,
                        before_version=version,
                        after_version=after_version,
                        model_calls=2,
                        human_review=True)
                    actions_data["actions"][action_key].update({
                        "status": "FAILED",
                        "failure_reason": reason,
                    })
                if not _commit_actions_saved:
                    _save_actions(run_dir, actions_data)
    if repair_loop is not None:
        # Batch-level two-round repair remains the existing graph loop
        # (max_selective_repair_rounds=3).  The governed escalation path is
        # a single post-batch repair; it must never add a third/fourth
        # business repair round.  Unresolved issues are classified NEED
        # HUMAN here (no invented second-round FAIL).
        committed_set = set(committed_issue_ids)
        for record in records:
            issue_id = str(record.get("issue_id") or "")
            if not issue_id or issue_id in committed_set:
                continue
            state = repair_loop.issue_state(issue_id)
            repair_loop.classify(
                issue_id,
                rounds_completed=int(state.get("rounds_used", 0)),
                legal_version=str(state.get("legal_version") or ""),
                gate_refused=True,
                refused_reason="BATCH_REPAIR_LIMIT_OR_GATE_REFUSED")
        repair_loop.finalize()
    return {
        "submitted": submitted,
        "investigated": investigated,
        "records": records,
        "committed_case_ids": committed_case_ids,
        "committed_issue_ids": committed_issue_ids,
        "final_cases": final_cases,
        "repair_loop": (repair_loop.data if repair_loop is not None else {}),
    }



