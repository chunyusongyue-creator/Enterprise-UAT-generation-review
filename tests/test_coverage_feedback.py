# -*- coding: utf-8 -*-
"""Bounded coverage feedback loop tests; no real model calls."""
from __future__ import annotations

import unittest

from bank_uat.coverage_feedback import (
    run_coverage_feedback,
    select_coverage_targets,
)


_select_targets_impl = select_coverage_targets


def _select_targets(*args, **kwargs):
    # Unit fixtures below do not model Base evidence separately.
    kwargs.setdefault("require_evidence", False)
    return _select_targets_impl(*args, **kwargs)


def _coverage(
    *, total=60, missing=5, status="NO_CASE", technical=False,
    gap=False, zero=False, identity_valid=True, invalid_refs=None,
    requirement_id="R-1",
):
    acs = []
    for index in range(1, total + 1):
        present = index <= total - missing
        acs.append({
            "original_ac_index": index,
            "original_ac_text": f"AC {index}",
            "formal_source": "BASE",
            "candidate_case_present": present,
            "coverage_status": (
                "CANDIDATE_CASE_PRESENT" if present else status),
            "technical_failure": bool(technical and not present),
            "linked_gaps": ([{"gap_scope": "Full"}]
                            if gap and not present else []),
        })
    return {
        "requirements": [{
            "requirement_id": requirement_id,
            "formal_identity_valid": identity_valid,
            "zero_formal_ac": zero,
            "invalid_case_references": invalid_refs or [],
            "acs": acs,
        }],
        "candidate_covered_ac_count": total - missing,
        "candidate_coverage_status": "CANDIDATE_COVERAGE_PARTIAL",
    }


class TargetSelectionTests(unittest.TestCase):
    def test_55_of_60_selects_only_five_no_case_acs(self):
        targets = _select_targets(
            _coverage(), guard_status="PASS")
        self.assertEqual(
            [item["original_ac_index"] for item in targets],
            [56, 57, 58, 59, 60])

    def test_full_gap_is_not_selected(self):
        self.assertEqual(_select_targets(
            _coverage(gap=True), guard_status="PASS"), [])

    def test_partial_gap_is_not_selected(self):
        coverage = _coverage()
        coverage["requirements"][0]["acs"][55]["linked_gaps"] = [
            {"gap_scope": "Partial"}]
        targets = _select_targets(coverage, guard_status="PASS")
        self.assertNotIn(56, [t["original_ac_index"] for t in targets])

    def test_technical_failure_is_not_selected(self):
        self.assertEqual(_select_targets(
            _coverage(technical=True), guard_status="PASS"), [])

    def test_zero_formal_ac_is_not_selected(self):
        self.assertEqual(_select_targets(
            _coverage(zero=True), guard_status="PASS"), [])

    def test_identity_invalid_is_not_selected(self):
        self.assertEqual(_select_targets(
            _coverage(identity_valid=False), guard_status="PASS"), [])

    def test_invalid_reference_blocks_requirement(self):
        self.assertEqual(_select_targets(
            _coverage(invalid_refs=[{"ac_ref": "AC99"}]),
            guard_status="PASS"), [])

    def test_guard_failure_blocks_all(self):
        self.assertEqual(_select_targets(
            _coverage(), guard_status="FAIL"), [])

    def test_approved_clarification_is_not_a_new_formal_ac(self):
        coverage = _coverage()
        coverage["requirements"][0]["acs"][55]["formal_source"] = (
            "APPROVED_CLARIFICATION")
        targets = _select_targets(coverage, guard_status="PASS")
        self.assertNotIn(56, [t["original_ac_index"] for t in targets])

    def test_missing_evidence_blocks_target(self):
        targets = _select_targets(
            _coverage(),
            guard_status="PASS",
            evidence_by_requirement={"R-1": ["different fact"]})
        self.assertEqual(targets, [])

    def test_default_requires_evidence(self):
        self.assertEqual(
            _select_targets_impl(
                _coverage(), guard_status="PASS"),
            [])

    def test_evidence_matching_is_whitespace_normalized(self):
        targets = _select_targets(
            _coverage(missing=1),
            guard_status="PASS",
            evidence_by_requirement={"R-1": ["  ac   60 "]})
        self.assertEqual(len(targets), 1)

    def test_multiple_requirements_keep_ac1_separate(self):
        first = _coverage(missing=1, requirement_id="R-1")
        second = _coverage(missing=1, requirement_id="R-2")
        second["requirements"][0]["acs"][0]["original_ac_text"] = "R2 AC1"
        combined = {
            "requirements": first["requirements"] + second["requirements"],
            "candidate_covered_ac_count": 118,
            "candidate_coverage_status": "CANDIDATE_COVERAGE_PARTIAL",
        }
        targets = _select_targets(combined, guard_status="PASS")
        self.assertEqual(
            [(t["requirement_id"], t["original_ac_index"]) for t in targets],
            [("R-1", 60), ("R-2", 60)])

    def test_original_ac_25_to_48_numbers_are_preserved(self):
        coverage = _coverage(total=48, missing=24)
        targets = _select_targets(
            coverage, guard_status="PASS", max_targets=100)
        self.assertEqual(
            [t["original_ac_index"] for t in targets],
            list(range(25, 49)))


class FeedbackLoopTests(unittest.TestCase):
    def _run(self, *, review_passed=True, validator_fail=False,
             improve=True, enabled=True, max_calls=2):
        calls = {"generate": 0, "review": 0}
        cases = [{"test_case_id": f"C-{i}"} for i in range(1, 6)]

        def generate(targets):
            calls["generate"] += 1
            return cases

        def review(generated, targets):
            calls["review"] += 1
            return {"passed": review_passed, "issues": []}

        def validate(generated):
            return {"counts": {
                "PASS": 0 if validator_fail else 5,
                "FAIL": 5 if validator_fail else 0,
                "NEEDS_EVIDENCE": 0}}

        def quality(generated):
            return [{"passed": True} for _ in generated]

        def rebuild(candidate):
            return _coverage(missing=0 if improve else 5)

        report = run_coverage_feedback(
            enabled=enabled,
            initial_cases=[],
            coverage=_coverage(),
            requirements=[object()],
            evidence_by_requirement=None,
            guard_status="PASS",
            generate_cases=generate,
            review_cases=review,
            validate_cases=validate,
            quality_cases=quality,
            rebuild_coverage=rebuild,
            max_rounds=1,
            max_model_calls=max_calls,
            require_evidence=False,
            run_id="RUN-T",
        )
        return report, calls

    def test_disabled_does_not_call_generator(self):
        report, calls = self._run(enabled=False)
        self.assertEqual(report["status"], "DISABLED")
        self.assertEqual(calls, {"generate": 0, "review": 0})

    def test_complete_chain_accepts_and_improves(self):
        report, calls = self._run()
        self.assertEqual(report["status"], "COMPLETED_WITH_IMPROVEMENT")
        self.assertEqual(len(report["accepted_cases"]), 5)
        self.assertEqual(report["before"]["candidate_covered"], 55)
        self.assertEqual(report["after"]["candidate_covered"], 60)
        self.assertEqual(calls, {"generate": 1, "review": 1})

    def test_reviewer_failure_does_not_merge_cases(self):
        report, _ = self._run(review_passed=False)
        self.assertEqual(report["stop_reason"], "REVIEW_NOT_PASSED")
        self.assertEqual(report["accepted_cases"], [])

    def test_validator_failure_does_not_merge_cases(self):
        report, _ = self._run(validator_fail=True)
        self.assertEqual(report["stop_reason"], "VALIDATOR_NOT_PASSED")
        self.assertEqual(report["accepted_cases"], [])

    def test_no_coverage_improvement_stops(self):
        report, _ = self._run(improve=False)
        self.assertEqual(report["stop_reason"], "NO_COVERAGE_IMPROVEMENT")
        self.assertEqual(report["accepted_cases"], [])

    def test_model_budget_exhausted(self):
        report, calls = self._run(max_calls=1)
        self.assertEqual(report["stop_reason"], "MODEL_BUDGET_EXHAUSTED")
        self.assertEqual(report["accepted_cases"], [])
        self.assertEqual(calls["review"], 0)


if __name__ == "__main__":
    unittest.main()
