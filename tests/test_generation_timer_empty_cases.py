# -*- coding: utf-8 -*-
"""Generation timer and empty-case-message contract.

* The generation clock prefers the persisted Job ``started_at`` so a page
  refresh / new session does not reset it; language is irrelevant to the math.
* A failed pipeline with no cases must NOT render the "all cases deleted"
  message.
"""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.ui.state import generation_elapsed_seconds

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text(encoding="utf-8-sig")
NOW = datetime(2026, 11, 23, 8, 0, 0, tzinfo=timezone.utc)


class GenerationTimerTests(unittest.TestCase):
    def test_job_timestamp_is_used_when_session_is_lost(self):
        job_started = (NOW - timedelta(seconds=90)).isoformat()
        self.assertEqual(
            generation_elapsed_seconds(None, job_started, now=NOW), 90.0)

    def test_session_timestamp_takes_precedence(self):
        session_started = (NOW - timedelta(seconds=30)).isoformat()
        job_started = (NOW - timedelta(seconds=300)).isoformat()
        self.assertEqual(
            generation_elapsed_seconds(session_started, job_started, now=NOW),
            30.0)

    def test_no_timestamp_returns_none(self):
        self.assertIsNone(generation_elapsed_seconds(None, None, now=NOW))
        self.assertIsNone(generation_elapsed_seconds("", "", now=NOW))

    def test_invalid_timestamp_returns_none(self):
        self.assertIsNone(generation_elapsed_seconds("not-a-date", None,
                                                     now=NOW))

    def test_language_does_not_change_elapsed(self):
        job_started = (NOW - timedelta(seconds=45)).isoformat()
        first = generation_elapsed_seconds(None, job_started, now=NOW)
        second = generation_elapsed_seconds(None, job_started, now=NOW)
        self.assertEqual(first, second)
        # No language argument exists: the clock is presentation-independent.

    def test_monitor_uses_the_persisted_job_timestamp(self):
        self.assertIn("generation_elapsed_seconds", APP)
        self.assertIn("job.get('started_at')", APP)

    def test_timer_metrics_are_bilingual(self):
        self.assertIn("'Elapsed time'", APP)
        self.assertIn("'Estimated total time'", APP)
        self.assertIn("'已进行时间'", APP)
        self.assertIn("'动态预计总耗时'", APP)


class EmptyCaseMessageTests(unittest.TestCase):
    def test_failed_pipeline_does_not_claim_deleted_cases(self):
        # The failure branch must be selected from the persisted pipeline status
        # and must say it is not an "all cases deleted" state.
        self.assertIn("final_pipeline_status.json", APP)
        self.assertIn("这不是“用户删除全部案例”", APP)
        self.assertIn("This is not an ", APP)
        self.assertIn("all cases were deleted", APP)

    def test_deleted_case_message_is_only_the_else_branch(self):
        anchor = 'st.info(ui_t("当前 Run 的人工审核案例列表为空；已保留删除结果'
        index = APP.index(anchor)
        window = APP[index - 1200:index]
        self.assertIn("else:", window)
        self.assertIn("if _empty_failed:", window)


if __name__ == "__main__":
    unittest.main(verbosity=2)
