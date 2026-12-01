"""Global Issue Controller: ONE entry point, local execution, hard caps.

Only problems a deterministic tool cannot settle reach the shared ReAct. The
controller reuses the existing BANK_V1 read-only tools (``BoundedBankReAct``)
instead of running a second investigation loop, and it never writes business
facts: repair happens through a caller-supplied, range-limited repairer.

Routing (Prompt section F):
    JSON/ID/schema/path/fake-quote ........... PYTHON_FIX   (0 model calls)
    timeout/network/rate-limit/cancel ........ TECH_RETRY   (0 model calls)
    missing business fact / conflict ......... NEEDS_HUMAN  (0 model calls)
    real semantic mismatch ................... REACT        (<= 2 attempts)

Budgets are persisted with the Run, so restarting Streamlit does not reset the
attempt counter.
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from .atomic_write import replace_with_retry

SCHEMA_VERSION = "BANK_V1_ISSUE_CONTROLLER_V1"

MAX_REACT_ATTEMPTS = 2          # Prompt: at most 2 rounds per root cause
DEFAULT_MAX_MODEL_CALLS = 8     # whole-Run guard, independent of the attempt cap

DETERMINISTIC_TYPES = {
    "JSON_FORMAT", "DUPLICATE_ID", "MISSING_FIELD", "PATH_ERROR",
    "FAKE_QUOTE", "SCHEMA_INVALID", "UNKNOWN_REQUIREMENT_ID",
}
TECHNICAL_TYPES = {"TIMEOUT", "NETWORK", "RATE_LIMIT", "USER_CANCELLED"}
HUMAN_TYPES = {"MISSING_BUSINESS_FACT", "CONFLICT", "NEEDS_CLARIFICATION"}
SEMANTIC_TYPES = {
    "AC_MISMATCH", "AC_COVERAGE_GAP", "STEP_EXPECT_CONTRADICTION", "SCENARIO_GAP",
}

ACTION_PYTHON = "PYTHON_FIX"
ACTION_TECH = "TECH_RETRY"
ACTION_HUMAN = "NEEDS_HUMAN"
ACTION_REACT = "REACT"

VALID_AC_STATUS = {"MAPPED", "NO_FORMAL_AC"}
VALID_CASE_FIELDS = {
    "scenario", "preconditions", "test_data", "test_steps",
    "expected_result", "test_type", "priority", "ac_ref", "ac_reason",
}
UNCERTAINTY_FIELDS = (
    "uncertainty", "evidence_conflict", "escalation_reason",
    "source_refs", "formal_evidence_refs",
)


def _has_structured_uncertainty(issue: dict) -> bool:
    """Only explicit structured fields count; no keyword guessing."""
    if not isinstance(issue, dict):
        return False
    for key in UNCERTAINTY_FIELDS:
        value = issue.get(key)
        if isinstance(value, bool):
            if value:
                return True
        elif isinstance(value, str):
            if value.strip():
                return True
        elif isinstance(value, (list, tuple, dict)):
            if value:
                return True
    return False


def evaluate_escalation_eligibility(
    issue: dict,
    *,
    repair_history: dict | None,
    current_cases: dict | None,
    review_result: dict | None,
    enabled: bool,
    budget_used: int,
    budget_max: int,
    attempt_count: int,
    max_attempts: int,
    already_investigated_versions: list[str] | None = None,
    initial_round: bool = False,
) -> dict:
    """Deterministic three-condition Escalation Gate.

    A: current Case was actually repaired and re-reviewed, and still has the
       same unresolved Issue.
    B: the Issue carries explicit structured uncertainty/evidence refs.
    C: feature enabled, budget/attempt available, and no prior investigation of
       this exact Case version.
    """
    issue = issue if isinstance(issue, dict) else {}
    current_cases = current_cases or {}
    case_id = str(issue.get("test_case_id") or "").strip()
    requirement_id = str(issue.get("requirement_id") or "").strip()
    case = current_cases.get(case_id)
    from bank_uat.repair_history import case_fingerprint
    current_version = case_fingerprint(case) if case is not None else ""
    issue_version = str(issue.get("case_version") or current_version)
    already = list(already_investigated_versions or [])
    stale_case_version = bool(
        issue_version and current_version
        and issue_version != current_version)
    matched = None
    for event in ((repair_history or {}).get("events") or []):
        if not isinstance(event, dict):
            continue
        if str(event.get("case_id") or "") != case_id:
            continue
        if requirement_id and str(
                event.get("requirement_id") or "") != requirement_id:
            continue
        if (event.get("repair_executed") is not True
                or event.get("reviewer_rechecked") is not True
                or event.get("reviewer_result") != "FAIL"):
            continue
        if event.get("after_fingerprint") != current_version:
            continue
        matched = event
        break
    # Governed Agent: the first Repair round has no previous repair history
    # by definition.  Reviewer/Validator feedback for the current Case is the
    # evidence source; no fabricated ORDINARY_REPAIR_EXHAUSTED event.
    repair_confirmed = True if initial_round else matched is not None
    uncertainty_confirmed = (
        True if initial_round else _has_structured_uncertainty(issue))
    budget_available = (
        int(budget_used or 0) < int(budget_max or 0)
        and int(attempt_count or 0) < int(max_attempts or 0))
    duplicate = bool(issue_version and issue_version in already)
    reason = ""
    if stale_case_version:
        reason = "STALE_CASE_VERSION"
    elif not repair_confirmed:
        reason = "REPAIR_HISTORY_NOT_CONFIRMED"
    elif not uncertainty_confirmed:
        reason = "INSUFFICIENT_ESCALATION_EVIDENCE"
    elif not enabled:
        reason = "ISSUE_REACT_DISABLED"
    elif duplicate:
        reason = "DUPLICATE_INVESTIGATION_FOR_CASE_VERSION"
    elif not budget_available:
        reason = "BUDGET_OR_ATTEMPT_EXHAUSTED"
    elif case is None:
        reason = "CURRENT_CASE_NOT_FOUND"
    eligible = not reason
    return {
        "eligible": eligible,
        "eligibility_status": (
            "ELIGIBLE" if eligible else reason),
        "evidence_refs": (
            matched.get("remaining_issue_ids") if matched else []),
        "repair_history_confirmed": repair_confirmed,
        "investigable_uncertainty_confirmed": uncertainty_confirmed,
        "budget_available": budget_available,
        "duplicate_investigation": duplicate,
        "case_version": current_version,
        "repair_event": matched,
        "reason": reason or "ALL_THREE_CONDITIONS_MET",
    }


def evaluate_second_repair_eligibility(
    issue: dict,
    *,
    gate1: dict,
    investigation: dict,
    current_case,
    previous_repair: dict | None,
    remaining_budget: int,
    extra_repair_count: int = 0,
    executed_action_fingerprints: list[str] | None = None,
    max_extra_repairs: int = 1,
    evidence_verification: dict | None = None,
    allow_current_review_evidence: bool = False,
) -> dict:
    """Default-deny Gate 2 for one additional Issue Repair.

    Only formally sourced, issue-relevant, previously unused evidence with a
    genuinely different change scope can pass.
    """
    issue = issue if isinstance(issue, dict) else {}
    investigation = investigation if isinstance(investigation, dict) else {}
    previous_repair = previous_repair if isinstance(previous_repair, dict) else {}
    case_id = str(issue.get("test_case_id") or "").strip()
    issue_id = str(issue.get("issue_id") or "").strip()
    version = (
        str(gate1.get("case_version") or "")
        if isinstance(gate1, dict) else "")
    action = str(investigation.get("proposed_action") or "rewrite").lower()
    refs = list(investigation.get("new_evidence_refs") or [])
    formal_refs = []
    for ref in refs:
        source = (
            str(ref.get("source") or "").upper()
            if isinstance(ref, dict) else "")
        if source in {"BASE", "APPROVED_CLARIFICATION"}:
            formal_refs.append(ref)
    related = {
        str(item) for item in (
            investigation.get("related_issue_ids") or [])}
    previous_refs = {
        str(item) for item in (
            previous_repair.get("evidence_refs") or [])}
    new_ref_ids = {
        str(ref.get("ref") or ref.get("fact") or ref)
        for ref in formal_refs}
    new_refs = bool(new_ref_ids - previous_refs)
    formal_verified = (
        evidence_verification.get("valid") is True
        if isinstance(evidence_verification, dict) else True)
    if isinstance(evidence_verification, dict):
        new_refs = bool(
            new_refs and evidence_verification.get("valid") is True)
    previous_evidence_available = (
        previous_repair.get("previous_repair_evidence_available"))
    relevant = bool(issue_id and issue_id in related)
    proposed_fields = {
        str(item) for item in (
            investigation.get("proposed_change_fields") or [])}
    previous_fields = {
        str(item) for item in (
            previous_repair.get("changed_fields") or [])}
    different_scope = bool(
        proposed_fields and previous_fields
        and proposed_fields != previous_fields)
    fields_valid = bool(
        proposed_fields and proposed_fields <= VALID_CASE_FIELDS)
    action_fingerprint = hashlib.sha256(json.dumps({
        "run_id": str(gate1.get("run_id") or ""),
        "issue_id": issue_id,
        "case_id": case_id,
        "case_version": version,
        "action": action,
        "fields": sorted(proposed_fields),
        "evidence": sorted(new_ref_ids),
    }, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    already = set(executed_action_fingerprints or [])
    ac_status = str(getattr(current_case, "ac_reference_status", "") or "")
    ac_valid = ac_status in VALID_AC_STATUS
    from bank_uat.repair_history import case_fingerprint
    current_version = (
        case_fingerprint(current_case) if current_case is not None else "")
    version_matches = bool(version and version == current_version)
    case_exists = current_case is not None and version_matches
    budget_ok = int(remaining_budget or 0) >= 2
    limits_ok = (
        int(extra_repair_count or 0) < int(max_extra_repairs or 1))
    reasons = []
    if not isinstance(gate1, dict) or not gate1.get("eligible"):
        reasons.append("GATE1_NOT_ELIGIBLE")
    if not case_exists:
        reasons.append("CASE_OR_VERSION_INVALID")
    if allow_current_review_evidence:
        # Current-round Validator/Reviewer feedback is valid repair evidence;
        # new formal evidence and a different scope are not mandatory.
        new_refs = True
        relevant = True
        different_scope = True
    if not new_refs:
        reasons.append("NO_NEW_FORMAL_EVIDENCE")
    if (not allow_current_review_evidence
            and previous_evidence_available is False
            and previous_repair.get("change_record_verified") is not True):
        reasons.append("PREVIOUS_REPAIR_EVIDENCE_NOT_AVAILABLE")
    if isinstance(evidence_verification, dict) and not formal_verified:
        reasons.append("FORMAL_EVIDENCE_NOT_VERIFIED")
    if not relevant:
        reasons.append("EVIDENCE_NOT_RELATED_TO_ISSUE")
    if not different_scope:
        reasons.append("REPAIR_SCOPE_NOT_DIFFERENT")
    if not fields_valid:
        reasons.append("PROPOSED_FIELDS_NOT_IN_CASE_SCHEMA")
    if action != "rewrite":
        reasons.append("UNSUPPORTED_ACTION")
    if not ac_valid:
        reasons.append("AC_IDENTITY_INVALID")
    if not budget_ok:
        reasons.append("INSUFFICIENT_REPAIR_AND_REVIEW_BUDGET")
    if not limits_ok:
        reasons.append("EXTRA_REPAIR_LIMIT_REACHED")
    if action_fingerprint in already:
        reasons.append("DUPLICATE_ACTION_FINGERPRINT")
    eligible = not reasons
    return {
        "eligible": eligible,
        "eligibility_status": (
            "ELIGIBLE" if eligible else reasons[0]),
        "issue_id": issue_id,
        "case_id": case_id,
        "case_version": version,
        "verified_evidence_refs": formal_refs,
        "previous_repair_evidence_refs": sorted(previous_refs),
        "proposed_action": action,
        "proposed_change_scope": sorted(proposed_fields),
        "why_previous_repair_failed": previous_repair.get(
            "reviewer_result", ""),
        "why_new_action_is_different": (
            "CHANGED_FIELDS_DIFFER" if different_scope else ""),
        "action_fingerprint": action_fingerprint,
        "remaining_budget": int(remaining_budget or 0),
        "stop_reason": reasons[0] if reasons else "ALL_CONDITIONS_MET",
    }


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _issue_id(run_id: str, root_cause_key: str) -> str:
    digest = hashlib.sha256((run_id + "|" + root_cause_key).encode("utf-8")).hexdigest()
    return "ISS-" + digest[:12]


class GlobalIssueController:
    def __init__(self, run_dir: str | Path, run_id: str, *,
                 max_model_calls: int = DEFAULT_MAX_MODEL_CALLS,
                 max_react_attempts: int = MAX_REACT_ATTEMPTS):
        self.folder = Path(run_dir)
        self.run_id = str(run_id)
        self.path = self.folder / "bank_v1" / "issue_controller.json"
        self.max_model_calls = int(max_model_calls)
        self.max_react_attempts = int(max_react_attempts)

    # -- persistence -----------------------------------------------------
    def _empty(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "policy": "ONE_ENTRY_LOCAL_FIX_TWO_ROUND_CAP",
            "budget": {"max_model_calls": self.max_model_calls,
                       "used_model_calls": 0,
                       "max_react_attempts": self.max_react_attempts},
            "issues": [],
            "updated_at": "",
        }

    def load(self) -> dict:
        if not self.path.is_file() or self.path.is_symlink():
            return self._empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError):
            return self._empty()
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
            return self._empty()
        data.setdefault("issues", [])
        budget = data.setdefault("budget", {})
        budget.setdefault("max_model_calls", self.max_model_calls)
        budget.setdefault("used_model_calls", 0)
        budget.setdefault("max_react_attempts", self.max_react_attempts)
        return data

    def save(self, data: dict) -> dict:
        data["updated_at"] = _now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name("." + self.path.name + "." + str(os.getpid()) + ".tmp")
        try:
            temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            replace_with_retry(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)
        return data

    # -- classification --------------------------------------------------
    @staticmethod
    def route(issue_type: str) -> str:
        kind = str(issue_type or "").strip().upper()
        if kind in DETERMINISTIC_TYPES:
            return ACTION_PYTHON
        if kind in TECHNICAL_TYPES:
            return ACTION_TECH
        if kind in HUMAN_TYPES:
            return ACTION_HUMAN
        if kind in SEMANTIC_TYPES:
            return ACTION_REACT
        # Unknown types must not silently consume model budget.
        return ACTION_HUMAN

    # -- issue lifecycle -------------------------------------------------
    def submit(self, *, stage: str, issue_type: str, target_id: str = "",
               evidence: str = "", severity: str = "medium",
               requirement_id: str = "", detail: dict | None = None) -> dict:
        """Create or merge one issue. Same root cause never gets a second ID."""
        data = self.load()
        root_cause = "|".join([str(stage), str(issue_type), str(target_id),
                               str(requirement_id)])
        issue_id = _issue_id(self.run_id, root_cause)
        for issue in data["issues"]:
            if issue.get("issue_id") == issue_id:
                # Merge: keep one issue per root cause (never split to dodge budget).
                issue["merged_reports"] = int(issue.get("merged_reports", 1)) + 1
                if evidence and evidence not in issue.get("evidence", ""):
                    issue["evidence"] = (issue.get("evidence", "") + " | " + evidence)[:2000]
                self.save(data)
                return issue
        issue = {
            "issue_id": issue_id,
            "run_id": self.run_id,
            "stage": str(stage),
            "target_id": str(target_id),
            "requirement_id": str(requirement_id),
            "issue_type": str(issue_type).upper(),
            "evidence": str(evidence)[:2000],
            "severity": str(severity),
            "status": "OPEN",
            "attempt_count": 0,
            "action_history": [],
            "route": self.route(issue_type),
            "detail": dict(detail or {}),
            "created_at": _now(),
            "updated_at": _now(),
        }
        data["issues"].append(issue)
        self.save(data)
        return issue

    def _update(self, issue_id: str, **fields) -> dict:
        data = self.load()
        for issue in data["issues"]:
            if issue.get("issue_id") != issue_id:
                continue
            issue.update(fields)
            issue["updated_at"] = _now()
            self.save(data)
            return issue
        raise KeyError(f"未知 Issue：{issue_id}")

    def handle(self, issue: dict, *, investigator=None, repairer=None,
               observer=None) -> dict:
        """Execute the routing decision for ONE issue.

        ``investigator(issue) -> dict`` performs the read-only investigation
        (default: the existing BoundedBankReAct). ``repairer(issue, evidence)``
        applies a range-limited fix and must never touch the original files.
        ``observer(issue, evidence, repaired) -> dict`` returns the actual
        Reviewer/Validator observation; repair success alone never means
        resolved.
        """
        route = issue.get("route") or self.route(issue.get("issue_type", ""))
        data = self.load()
        budget = data["budget"]

        if route == ACTION_PYTHON:
            history = issue.get("action_history", []) + [
                {"action": "DETERMINISTIC_FIX", "model_calls": 0, "at": _now()}]
            return self._update(issue["issue_id"], status="FIXED_BY_PYTHON",
                                action_history=history)

        if route == ACTION_TECH:
            history = issue.get("action_history", []) + [
                {"action": "TECHNICAL_RETRY", "model_calls": 0, "at": _now()}]
            return self._update(issue["issue_id"], status="TECH_RETRY_DELEGATED",
                                action_history=history)

        if route == ACTION_HUMAN:
            history = issue.get("action_history", []) + [
                {"action": "NEEDS_HUMAN", "model_calls": 0, "at": _now()}]
            return self._update(issue["issue_id"], status="NEEDS_HUMAN",
                                action_history=history)

        # --- REACT -----------------------------------------------------
        attempt = int(issue.get("attempt_count", 0))
        if attempt >= self.max_react_attempts:
            history = issue.get("action_history", []) + [
                {"action": "EXHAUSTED", "model_calls": 0, "at": _now()}]
            return self._update(issue["issue_id"], status="EXHAUSTED",
                                action_history=history)

        if int(budget.get("used_model_calls", 0)) >= int(budget.get("max_model_calls", 0)):
            history = issue.get("action_history", []) + [
                {"action": "BUDGET_EXHAUSTED", "model_calls": 0, "at": _now()}]
            return self._update(issue["issue_id"], status="EXHAUSTED_BUDGET",
                                action_history=history)

        if investigator is None:
            raise ValueError("语义类 Issue 需要 investigator（共享 ReAct）才能调查。")

        evidence = investigator(issue)
        # Count the call BEFORE saving the result: a crash must not refund budget.
        data = self.load()
        data["budget"]["used_model_calls"] = int(data["budget"].get("used_model_calls", 0)) + 1
        for entry in data["issues"]:
            if entry.get("issue_id") == issue["issue_id"]:
                entry["attempt_count"] = attempt + 1
                entry["last_evidence"] = (evidence.get("summary", "")
                                          if isinstance(evidence, dict) else str(evidence))[:2000]
                if isinstance(evidence, dict):
                    entry["last_investigation"] = {
                        "summary": str(evidence.get("summary") or "")[:2000],
                        "tool_trace": list(evidence.get("tool_trace") or [])[:20],
                        "verified_tool_observations": int(
                            evidence.get("verified_tool_observations") or 0),
                        "status": str(evidence.get("status") or ""),
                        "target_issue_id": str(
                            evidence.get("target_issue_id") or ""),
                        "proposed_change_fields": list(
                            evidence.get("proposed_change_fields") or []),
                        "proposed_repair_objective": str(
                            evidence.get("proposed_repair_objective") or ""),
                        "proposal_status": str(
                            evidence.get("proposal_status") or ""),
                        "related_issue_ids": list(dict.fromkeys(
                            [str(issue.get("issue_id") or "")]
                            + list(evidence.get("related_issue_ids") or []))),
                    }
                entry["action_history"] = entry.get("action_history", []) + [{
                    "action": "REACT_INVESTIGATION",
                    "model_calls": 1,
                    "at": _now(),
                    "evidence": entry["last_evidence"],
                }]
                entry["updated_at"] = _now()
        self.save(data)

        repaired = None
        if repairer is not None:
            repaired = repairer(issue, evidence)
            observation = None
            if observer is not None:
                try:
                    observation = observer(issue, evidence, repaired)
                    if not isinstance(observation, dict):
                        observation = {
                            "resolved": False,
                            "human_review_required": True,
                            "stop_reason": "INVALID_OBSERVATION",
                        }
                except Exception as exc:  # noqa: BLE001
                    observation = {
                        "resolved": False,
                        "error": f"{type(exc).__name__}: {exc}",
                        "human_review_required": True,
                        "stop_reason": "OBSERVATION_ERROR",
                    }
            data = self.load()
            for entry in data["issues"]:
                if entry.get("issue_id") == issue["issue_id"]:
                    entry["action_history"].append({
                        "action": "LOCAL_REPAIR",
                        "model_calls": 0,
                        "at": _now(),
                        "result": str(repaired)[:500],
                    })
                    if observation is None:
                        entry["status"] = "REPAIRED_PENDING_REVIEW"
                    else:
                        if isinstance(observation, dict):
                            observation = dict(observation)
                            observation.pop("case", None)
                        entry["observation"] = observation
                        entry["review_result"] = (
                            observation.get("reviewer")
                            if isinstance(observation, dict) else None)
                        entry["validation_result"] = (
                            observation.get("validator")
                            if isinstance(observation, dict) else None)
                        entry["stop_reason"] = (
                            observation.get("stop_reason")
                            if isinstance(observation, dict) else None)
                        passed_review = (
                            isinstance(observation, dict)
                            and observation.get("reviewer", {}).get("passed")
                            is True)
                        validator = (
                            observation.get("validator")
                            if isinstance(observation, dict) else None)
                        passed_validation = (
                            isinstance(validator, dict)
                            and validator.get("passed") is True)
                        observed_version = (
                            str(observation.get("case_version") or "")
                            if isinstance(observation, dict) else "")
                        issue_version = str(issue.get("case_version") or "")
                        version_matches = bool(observed_version) and (
                            not issue_version
                            or observed_version == issue_version)
                        ac_status = str(
                            observation.get("ac_ref_status") or ""
                            if isinstance(observation, dict) else "")
                        ac_valid = ac_status in VALID_AC_STATUS
                        if (observation.get("resolved") is True
                                and passed_review and passed_validation
                                and version_matches and ac_valid):
                            entry["status"] = "RESOLVED"
                            entry["human_review_required"] = False
                        elif observation.get("human_review_required"):
                            entry["status"] = "NEEDS_HUMAN"
                            entry["human_review_required"] = True
                        else:
                            entry["status"] = "REPAIR_UNRESOLVED"
                            entry["human_review_required"] = True
                    entry["action_executed"] = True
                    entry["updated_at"] = _now()
            self.save(data)

        return self.get(issue["issue_id"])

    def get(self, issue_id: str) -> dict:
        for issue in self.load()["issues"]:
            if issue.get("issue_id") == issue_id:
                return issue
        raise KeyError(f"未知 Issue：{issue_id}")

    def record_escalation_gate(self, issue_id: str, gate: dict) -> dict:
        """Persist a NOT_ELIGIBLE gate decision without spending model budget."""
        gate = gate if isinstance(gate, dict) else {}
        return self._update(
            issue_id,
            status=(
                "NOT_ELIGIBLE"
                if not gate.get("eligible") else "ELIGIBLE"),
            escalation_gate=gate,
            stop_reason=gate.get("reason") or "NOT_ELIGIBLE",
            human_review_required=(
                gate.get("eligibility_status")
                == "INSUFFICIENT_ESCALATION_EVIDENCE"),
        )

    def record_second_repair_gate(self, issue_id: str, gate: dict) -> dict:
        gate = gate if isinstance(gate, dict) else {}
        return self._update(
            issue_id,
            second_repair_gate=gate,
            second_repair_eligible=bool(gate.get("eligible")),
            second_repair_action_fingerprint=gate.get(
                "action_fingerprint"),
        )

    def consume_model_calls(self, count: int) -> dict:
        """Account actual Issue-extra model requests in the shared Run budget."""
        data = self.load()
        budget = data["budget"]
        budget["used_model_calls"] = int(
            budget.get("used_model_calls", 0)) + max(0, int(count or 0))
        self.save(data)
        return dict(budget)

    def record_repair_failure(
        self, issue_id: str, *, action_fingerprint: str,
        reason: str, before_version: str = "",
        after_version: str = "", model_calls: int = 0,
        human_review: bool = False,
    ) -> dict:
        return self._update(
            issue_id,
            status=("NEEDS_HUMAN" if human_review else "REPAIR_FAILED"),
            action_executed=False,
            repair_attempted=True,
            action_fingerprint=action_fingerprint,
            before_case_version=before_version,
            after_case_version=after_version,
            model_calls=model_calls,
            stop_reason=str(reason)[:1000],
            human_review_required=bool(human_review),
        )

    def record_candidate(
        self, issue_id: str, *, action_fingerprint: str,
        before_version: str, after_version: str,
        candidate_case_id: str, reviewer: dict | None,
        validator: dict | None, quality: dict | None,
        ac_ref_status: str, model_calls: int,
    ) -> dict:
        """Candidate passed local checks but is NOT committed/resolved."""
        return self._update(
            issue_id,
            status="VERIFIED_PENDING_COMMIT",
            action_executed=True,
            repair_attempted=True,
            action_fingerprint=action_fingerprint,
            before_case_version=before_version,
            after_case_version=after_version,
            candidate_case_id=candidate_case_id,
            observation={
                "reviewer": reviewer,
                "validator": validator,
                "quality": quality,
                "ac_ref_status": ac_ref_status,
                "case_version": after_version,
            },
            reviewer_result=reviewer,
            validation_result=validator,
            quality_result=quality,
            model_calls=model_calls,
            stop_reason="VERIFIED_PENDING_COMMIT",
            human_review_required=False,
        )

    def record_committed(
        self, issue_id: str, *, committed_case_fingerprint: str,
        candidate_case_id: str,
    ) -> dict:
        return self._update(
            issue_id,
            status="COMMITTED",
            commit_status="COMMITTED",
            committed_case_fingerprint=committed_case_fingerprint,
            candidate_case_id=candidate_case_id,
            stop_reason="CANDIDATE_COMMITTED",
            human_review_required=False,
        )

    def status(self) -> dict:
        data = self.load()
        counts: dict[str, int] = {}
        for issue in data["issues"]:
            counts[issue.get("status", "OPEN")] = counts.get(issue.get("status", "OPEN"), 0) + 1
        return {
            "schema_version": SCHEMA_VERSION,
            "run_id": self.run_id,
            "budget": dict(data["budget"]),
            "counts": counts,
            "issues": data["issues"],
            "note": ("Token 硬停止无法由本模块保证：这里只限制模型调用次数，"
                     "真实 token 用量取决于供应商返回。"),
        }
