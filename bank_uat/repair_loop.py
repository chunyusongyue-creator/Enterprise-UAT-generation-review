# -*- coding: utf-8 -*-
"""Governed three-round Repair Loop Controller (evidence-driven, default-deny).

The unified Governed Repair Agent runs at most THREE complete business rounds of
Gate 1 -> (on-demand ReAct) -> Gate 2 -> Batch Repair -> Validator + Reviewer.
This module is the single run-level authority for the business-round limit and
the durable audit/classification state used by the graph.

It intentionally reuses the existing production pieces:
- ``evaluate_escalation_eligibility`` (Gate 1)
- ``GlobalIssueController`` (issue/budget persistence)
- ``evaluate_second_repair_eligibility`` (Gate 2)
- ``field_scope_check`` and the existing commit audit.

No extra LLM gate is introduced.  Engineering failures (network/timeout/
checkpoint write/stop) stay engineering failures and never become FALSE.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

MAX_REPAIR_ROUNDS = 3

PASS = "PASS"
FALSE = "FALSE"
NEED_HUMAN = "NEED_HUMAN"


class RepairLoopError(RuntimeError):
    code = "REPAIR_LOOP_ERROR"


class RepairCheckpointError(RepairLoopError):
    code = "CHECKPOINT_WRITE_FAILED"


class RepairStopRequested(RepairLoopError):
    code = "REPAIR_STOP_REQUESTED"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _version(case) -> str:
    from bank_uat.repair_history import case_fingerprint
    return case_fingerprint(case) if case is not None else ""


def _case_id(case) -> str:
    return str(getattr(case, "test_case_id", "") or "")


class RepairLoopController:
    """Durable per-Run controller: round limit, gates, versions, classification."""

    def __init__(self, run_dir, run_id: str, *, stop_check=None,
                 max_rounds: int = MAX_REPAIR_ROUNDS):
        self.folder = Path(run_dir) if run_dir is not None else None
        self.run_id = str(run_id or "")
        self.stop_check = stop_check
        self.max_rounds = min(int(max_rounds or MAX_REPAIR_ROUNDS),
                              MAX_REPAIR_ROUNDS)
        self.path = (self.folder / "repair_loop" / "state.json"
                     if self.folder is not None else None)
        self.data = self._load()

    # ------------------------------------------------------------ storage
    def _empty(self) -> dict:
        return {
            "schema_version": "BANK_V1_GOVERNED_REPAIR_LOOP_V1",
            "run_id": self.run_id,
            "max_rounds": self.max_rounds,
            "updated_at": "",
            "issues": {},
        }

    def _load(self) -> dict:
        if self.path is None or not self.path.is_file():
            return self._empty()
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise RepairCheckpointError(
                "CHECKPOINT_WRITE_FAILED: repair_loop/state.json unreadable")
        if not isinstance(data, dict) or data.get(
                "schema_version") != "BANK_V1_GOVERNED_REPAIR_LOOP_V1":
            return self._empty()
        if str(data.get("run_id") or "") != self.run_id:
            raise RepairCheckpointError(
                "CHECKPOINT_WRITE_FAILED: repair_loop state Run mismatch")
        data.setdefault("issues", {})
        return data

    def save(self) -> None:
        if self.path is None:
            return
        self.data["updated_at"] = _now()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_name("." + self.path.name + "." + str(
            os.getpid()) + ".tmp")
        try:
            temp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2),
                            encoding="utf-8")
            temp.replace(self.path)
        except OSError as exc:
            # Critical checkpoint: never mark the group complete on failure.
            raise RepairCheckpointError(
                "CHECKPOINT_WRITE_FAILED: repair_loop/state.json: %s" % exc
            ) from exc
        finally:
            temp.unlink(missing_ok=True)

    # ----------------------------------------------------------- lifecycle
    def issue_state(self, issue_id: str, *, case_id: str = "",
                    requirement_id: str = "") -> dict:
        issues = self.data.setdefault("issues", {})
        state = issues.get(issue_id)
        if state is None:
            state = {
                "issue_id": issue_id, "case_id": case_id,
                "requirement_id": requirement_id,
                "rounds": [], "rounds_used": 0,
                "max_rounds": self.max_rounds,
                "classification": "", "classification_reason": "",
                "final_case_version": "", "legal_version": "",
                "locked_pass_version": "", "last_reviewer": {},
                "last_validator": {}, "evidence_refs": [],
                "investigation_history": [], "budget_used": 0,
                "gate1": {}, "gate2": {},
            }
            issues[issue_id] = state
        return state

    def authorize_run_round(self, round_number: int) -> bool:
        """Run-level business round authority (all batches share it)."""
        try:
            round_number = int(round_number)
        except (TypeError, ValueError):
            return False
        if round_number < 1 or round_number > self.max_rounds:
            return False
        self.data["rounds_authorized"] = sorted(set(
            list(self.data.get("rounds_authorized") or []) + [round_number]))
        self.save()
        return True

    def record_batch_plan(self, round_number: int,
                          batches: list[list[str]]) -> None:
        batches = [[str(case_id) for case_id in batch]
                   for batch in (batches or []) if batch]
        self.data["batch_plans"] = list(self.data.get("batch_plans") or []) + [{
            "round": int(round_number),
            "batch_size": max((len(batch) for batch in batches), default=0),
            "batch_count": len(batches),
            "batches": batches,
            "at": _now(),
        }]
        self.save()

    def record_batch_executed(self, round_number: int,
                              batch_ids: list[str],
                              status: str = "EXECUTED") -> None:
        self.data["batch_executions"] = list(
            self.data.get("batch_executions") or []) + [{
                "round": int(round_number),
                "case_ids": [str(item) for item in (batch_ids or [])],
                "case_count": len(batch_ids or []),
                "status": str(status),
                "at": _now(),
            }]
        self.save()

    def check_stop(self) -> None:
        if self.stop_check is None:
            return
        try:
            self.stop_check()
        except Exception as exc:  # noqa: BLE001 - propagate as engineering stop
            raise RepairStopRequested(str(exc)) from exc

    def begin_round(self, issue_id: str, *, case_id: str = "",
                    requirement_id: str = "") -> dict:
        self.check_stop()
        state = self.issue_state(issue_id, case_id=case_id,
                                 requirement_id=requirement_id)
        if state.get("classification") in (PASS, FALSE):
            return {"allowed": False, "reason": "ALREADY_TERMINAL"}
        if state.get("rounds_used", 0) >= self.max_rounds:
            return {"allowed": False, "reason": "MAX_REPAIR_ROUNDS_REACHED"}
        return {"allowed": True, "round": int(state["rounds_used"]) + 1}

    def record_round(self, issue_id: str, *, round_number: int, stage: str,
                     validator: dict | None = None, reviewer: dict | None = None,
                     gate1: dict | None = None, gate2: dict | None = None,
                     case_version: str = "", action: str = "",
                     passed: bool = False, reason: str = "") -> dict:
        state = self.issue_state(issue_id)
        validator = validator if isinstance(validator, dict) else {}
        reviewer = reviewer if isinstance(reviewer, dict) else {}
        state["rounds"].append({
            "round": int(round_number), "stage": str(stage),
            "validator_passed": validator.get("passed") is True,
            "reviewer_passed": reviewer.get("passed") is True,
            "case_version": str(case_version or ""),
            "action": str(action or ""), "passed": bool(passed),
            "reason": str(reason or ""), "at": _now(),
        })
        state["rounds_used"] = max(int(state.get("rounds_used", 0)),
                                   int(round_number))
        state["last_validator"] = validator
        state["last_reviewer"] = reviewer
        if gate1:
            state["gate1"] = gate1
        if gate2:
            state["gate2"] = gate2
        if case_version:
            state["final_case_version"] = str(case_version)
        if validator.get("passed") is True:
            state["legal_version"] = str(case_version or state.get("legal_version") or "")
        if passed and validator.get("passed") is True and reviewer.get(
                "passed") is True:
            state["classification"] = PASS
            state["classification_reason"] = "SAME_VERSION_DUAL_REVIEW_PASS"
            state["locked_pass_version"] = str(case_version or "")
        self.save()
        return state

    # -------------------------------------------------------- classification
    def classify(self, issue_id: str, *, rounds_completed: int,
                 legal_version: str = "", gate_refused: bool = False,
                 refused_reason: str = "") -> dict:
        state = self.issue_state(issue_id)
        rounds = state.get("rounds") or []
        validators = [row.get("validator_passed") is True for row in rounds]
        if state.get("locked_pass_version"):
            return self._set(state, PASS, "SAME_VERSION_DUAL_REVIEW_PASS")
        if (rounds_completed >= self.max_rounds
                and len(validators) >= self.max_rounds
                and not any(validators[:self.max_rounds])
                and not legal_version):
            return self._set(
                state, FALSE,
                "THREE_ROUNDS_VALIDATOR_FAILED_NO_LEGAL_VERSION")
        if gate_refused or rounds_completed < self.max_rounds:
            return self._set(state, NEED_HUMAN,
                             refused_reason or "REPAIR_NOT_COMPLETED")
        return self._set(state, NEED_HUMAN,
                         "BUSINESS_UNRESOLVED_AFTER_THREE_ROUNDS")

    @staticmethod
    def _set(state: dict, classification: str, reason: str) -> dict:
        state["classification"] = classification
        state["classification_reason"] = reason
        state["classified_at"] = _now()
        return state

    def mark_committed_pass(self, issue_id: str, case_version: str) -> dict:
        """First-round commit already required Validator+Reviewer+quality+scope."""
        state = self.issue_state(issue_id)
        state["classification"] = PASS
        state["classification_reason"] = "FIRST_ROUND_COMMIT_DUAL_REVIEW_PASS"
        state["locked_pass_version"] = str(case_version or "")
        state["final_case_version"] = str(case_version or "")
        self.save()
        return state

    def finalize(self, *, path=None) -> dict:
        """Persist the per-Case final classification (History/audit readable)."""
        target = Path(path) if path is not None else (
            self.folder / "repair_loop" / "final_classification.json"
            if self.folder is not None else None)
        if target is None:
            return {}
        payload = {
            "schema_version": "BANK_V1_REPAIR_CASE_CLASSIFICATION_V1",
            "run_id": self.run_id,
            "max_rounds": self.max_rounds,
            "updated_at": _now(),
            "cases": {},
        }
        seen = set()
        for issue_id, state in (self.data.get("issues") or {}).items():
            case_id = str(state.get("case_id") or "")
            row = {
                "issue_id": issue_id, "case_id": case_id,
                "requirement_id": str(state.get("requirement_id") or ""),
                "rounds_used": int(state.get("rounds_used", 0)),
                "rounds": state.get("rounds") or [],
                "final_case_version": str(
                    state.get("final_case_version") or ""),
                "legal_version": str(state.get("legal_version") or ""),
                "locked_pass_version": str(
                    state.get("locked_pass_version") or ""),
                "classification": state.get("classification") or NEED_HUMAN,
                "classification_reason": state.get(
                    "classification_reason") or "NOT_CLASSIFIED",
            }
            if case_id and case_id not in seen:
                payload["cases"][case_id] = row
                seen.add(case_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name("." + target.name + ".tmp")
        try:
            temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                            encoding="utf-8")
            temp.replace(target)
        except OSError as exc:
            raise RepairCheckpointError(
                "CHECKPOINT_WRITE_FAILED: repair_loop/final_classification.json: %s"
                % exc) from exc
        finally:
            temp.unlink(missing_ok=True)
        return payload
