# -*- coding: utf-8 -*-
"""Atomic replace helper: bounded retry and no partial destination."""
from __future__ import annotations

import os
import shutil
import unittest
import uuid
from pathlib import Path
from unittest import mock

from bank_uat.atomic_write import replace_with_retry

ROOT = Path(__file__).resolve().parents[1]


class AtomicReplaceTests(unittest.TestCase):
    def setUp(self):
        self.folder = ROOT / ("__atomic_" + uuid.uuid4().hex[:8])
        self.folder.mkdir()
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.source = self.folder / ".target.json.tmp"
        self.destination = self.folder / "target.json"
        self.destination.write_text('{"old": true}', encoding="utf-8")

    def test_transient_permission_error_is_retried(self):
        self.source.write_text('{"new": true}', encoding="utf-8")
        real_replace = os.replace
        calls = {"count": 0}

        def flaky(source, destination):
            calls["count"] += 1
            if calls["count"] < 3:
                raise PermissionError("transient sharing violation")
            return real_replace(source, destination)

        with mock.patch("bank_uat.atomic_write.os.replace",
                        side_effect=flaky):
            replace_with_retry(self.source, self.destination,
                               attempts=5, delay=0)
        self.assertEqual(calls["count"], 3)
        self.assertEqual(self.destination.read_text(encoding="utf-8"),
                         '{"new": true}')
        self.assertFalse(self.source.exists())

    def test_permanent_permission_error_is_bounded_and_propagated(self):
        self.source.write_text('{"new": true}', encoding="utf-8")
        with mock.patch("bank_uat.atomic_write.os.replace",
                        side_effect=PermissionError("locked")):
            with self.assertRaises(PermissionError):
                replace_with_retry(self.source, self.destination,
                                   attempts=4, delay=0)
        self.assertEqual(self.destination.read_text(encoding="utf-8"),
                         '{"old": true}')
        self.assertTrue(self.source.exists())


if __name__ == "__main__":
    unittest.main()
