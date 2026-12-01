# -*- coding: utf-8 -*-
"""Governed three-round Repair Loop Controller (control-layer tests)."""
from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from bank_uat.repair_loop import (
    FALSE,
    MAX_REPAIR_ROUNDS,
    NEED_HUMAN,
    PASS,
    RepairCheckpointError,
    RepairLoopController,
    RepairStopRequested,
)

ROOT = Path(__file__).resolve().parents[1]


class RepairLoopControllerTests(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / "test_artifacts/offline" / (
            "repair_loop_" + uuid.uuid4().hex[:8])
        self.folder.mkdir(parents=True, exist_ok=True)
        self.addCleanup(lambda: shutil.rmtree(self.folder, ignore_errors=True))

    def _controller(self, run_id="runA", **kwargs):
        return RepairLoopController(self.folder, run_id, **kwargs)

    def test_maximum_three_rounds_and_no_fourth(self):
        controller = self._controller()
        self.assertEqual(controller.begin_round("I1")["round"], 1)
        controller.record_round("I1", round_number=1, stage="review",
                                validator={"passed": False},
                                reviewer={"passed": False}, passed=False)
        self.assertEqual(controller.begin_round("I1")["round"], 2)
        controller.record_round("I1", round_number=2, stage="review",
                                validator={"passed": False},
                                reviewer={"passed": False}, passed=False)
        self.assertEqual(controller.begin_round("I1")["round"], 3)
        controller.record_round("I1", round_number=3, stage="review",
                                validator={"passed": False},
                                reviewer={"passed": False}, passed=False)
        decision = controller.begin_round("I1")
        self.assertFalse(decision["allowed"])
        self.assertEqual(decision["reason"], "MAX_REPAIR_ROUNDS_REACHED")
        self.assertEqual(controller.data["issues"]["I1"]["rounds_used"], 3)
        self.assertEqual(MAX_REPAIR_ROUNDS, 3)
        # A forged larger round never creates a fourth business round.
        self.assertFalse(self._controller().begin_round("I1")["allowed"])

    def test_same_version_dual_review_pass_locks_and_stops(self):
        controller = self._controller()
        state = controller.record_round(
            "I1", round_number=1, stage="review",
            validator={"passed": True}, reviewer={"passed": True},
            case_version="v-after", passed=True)
        self.assertEqual(state["classification"], PASS)
        self.assertEqual(state["locked_pass_version"], "v-after")
        self.assertFalse(controller.begin_round("I1")["allowed"])

    def test_false_only_when_three_validator_failures_have_no_legal_version(self):
        controller = self._controller()
        for round_number in (1, 2, 3):
            controller.record_round(
                "I1", round_number=round_number, stage="review",
                validator={"passed": False}, reviewer={"passed": False},
                passed=False)
        state = controller.classify("I1", rounds_completed=3)
        self.assertEqual(state["classification"], FALSE)

        (self.folder / "repair_loop" / "state.json").unlink(missing_ok=True)
        controller2 = self._controller("runB")
        for round_number in (1, 2, 3):
            controller2.record_round(
                "I2", round_number=round_number, stage="review",
                validator={"passed": False}, reviewer={"passed": False},
                passed=False)
        state = controller2.classify("I2", rounds_completed=3,
                                     legal_version="v-legal")
        self.assertEqual(state["classification"], NEED_HUMAN)

    def test_reviewer_failure_or_gate_refusal_is_need_human(self):
        controller = self._controller()
        controller.record_round("I1", round_number=1, stage="review",
                                validator={"passed": True},
                                reviewer={"passed": False},
                                case_version="v1", passed=False)
        state = controller.classify("I1", rounds_completed=1)
        self.assertEqual(state["classification"], NEED_HUMAN)
        state = controller.classify("I1", rounds_completed=1,
                                    gate_refused=True,
                                    refused_reason="GATE2_REFUSED")
        self.assertEqual(state["classification"], NEED_HUMAN)
        self.assertEqual(state["classification_reason"], "GATE2_REFUSED")

    def test_checkpoint_write_failure_does_not_advance_round(self):
        controller = self._controller()
        with patch.object(Path, "replace", side_effect=OSError("disk full")):
            with self.assertRaisesRegex(RepairCheckpointError,
                                        "CHECKPOINT_WRITE_FAILED"):
                controller.record_round("I1", round_number=1,
                                        stage="review",
                                        validator={"passed": False},
                                        reviewer={"passed": False},
                                        passed=False)
        reloaded = self._controller()
        self.assertEqual(reloaded.data["issues"], {})

    def test_stop_request_blocks_new_round(self):
        def _stop():
            raise RuntimeError("UAT_GRACEFUL_STOP_REQUESTED")

        controller = self._controller(stop_check=_stop)
        with self.assertRaises(RepairStopRequested):
            controller.begin_round("I1")

    def test_state_is_run_scoped_and_resumable(self):
        controller = self._controller("runA")
        controller.record_round("I1", round_number=1, stage="gate1",
                                validator={"passed": False},
                                reviewer={"passed": False},
                                case_version="v1", passed=False)
        resumed = self._controller("runA")
        self.assertEqual(resumed.data["issues"]["I1"]["rounds_used"], 1)
        self.assertEqual(resumed.begin_round("I1")["round"], 2)
        with self.assertRaisesRegex(RepairCheckpointError,
                                    "Run mismatch|CHECKPOINT_WRITE_FAILED"):
            self._controller("runB")

    def test_final_classification_artifact_is_written_per_case(self):
        controller = self._controller()
        controller.issue_state("I1", case_id="TC-1")
        controller.record_round("I1", round_number=1, stage="review",
                                validator={"passed": True},
                                reviewer={"passed": True},
                                case_version="v-pass", passed=True)
        artifact = controller.finalize()
        path = self.folder / "repair_loop" / "final_classification.json"
        self.assertTrue(path.is_file())
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["run_id"], "runA")
        self.assertEqual(artifact["cases"]["TC-1"]["classification"], PASS)


if __name__ == "__main__":
    unittest.main(verbosity=2)



