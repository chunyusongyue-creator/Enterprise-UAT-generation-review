"""Active-execution timing regression (no real pipeline or wall-clock wait).

The task context is the authority; browser/queue/clarification/pause gaps must
not add to active time.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from uat_services import active_timing


def at(seconds: int) -> datetime:
    return datetime(2026, 11, 27, 0, 0, tzinfo=timezone.utc) + timedelta(seconds=seconds)


class ActiveTimingTests(unittest.TestCase):
    def test_queued_wait_clarification_and_pause_are_excluded(self):
        record = {"created_at": at(0).isoformat()}
        self.assertIsNone(active_timing.active_elapsed(record))
        # Queued until t=30: no active segment yet.
        self.assertIsNone(active_timing.active_elapsed(record, at(30)))
        active_timing.start_active(record, at(30))
        self.assertEqual(active_timing.active_elapsed(record, at(90)), 60)
        # User clarification wait begins; waiting is not active.
        active_timing.mark_clarification_wait(record, at(90))
        self.assertEqual(active_timing.active_elapsed(record, at(690)), 60)
        # Resume after 600s wait; only the new segment is added.
        active_timing.mark_running(record, at(690))
        self.assertEqual(active_timing.active_elapsed(record, at(810)), 180)
        # Pause after 180s active; 600s paused is excluded.
        active_timing.mark_paused(record, at(810))
        self.assertEqual(active_timing.active_elapsed(record, at(1410)), 180)
        # Resume and finish: total active = 60 + 120 + 120.
        active_timing.mark_running(record, at(1410))
        active_timing.mark_finished(record, at(1530))
        self.assertEqual(active_timing.active_elapsed(record, at(9999)), 300)
        self.assertEqual(record["execution_attempt"], 3)
        self.assertGreaterEqual(active_timing.wall_clock(record), 1530)

    def test_legacy_record_without_timing_fields_is_na(self):
        self.assertIsNone(active_timing.active_elapsed({"run_id": "old"}))
        self.assertIsNone(active_timing.wall_clock({"run_id": "old"}))

    def test_start_is_idempotent_and_does_not_double_count(self):
        record = {}
        active_timing.start_active(record, at(0))
        active_timing.start_active(record, at(10))
        self.assertEqual(active_timing.active_elapsed(record, at(20)), 20)
        active_timing.stop_active(record, at(20))
        active_timing.stop_active(record, at(30))
        self.assertEqual(active_timing.active_elapsed(record, at(40)), 20)


if __name__ == "__main__":
    unittest.main(verbosity=2)
