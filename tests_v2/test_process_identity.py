# -*- coding: utf-8 -*-
"""Process identity must not report an exited zombie as alive on Linux."""
from __future__ import annotations

import unittest
from unittest import mock

from uat_services import process_identity


class ProcessIdentityTests(unittest.TestCase):
    def test_linux_zombie_is_not_alive(self):
        stat = "123 (worker) Z 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19"
        with mock.patch.object(process_identity.os, "name", "posix"), \
                mock.patch.object(process_identity.Path, "read_text",
                                  return_value=stat), \
                mock.patch.object(process_identity.os, "kill") as kill:
            self.assertFalse(process_identity.process_alive(123))
            kill.assert_not_called()

    def test_linux_running_process_is_alive(self):
        stat = "123 (worker) S 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19"
        with mock.patch.object(process_identity.os, "name", "posix"), \
                mock.patch.object(process_identity.Path, "read_text",
                                  return_value=stat), \
                mock.patch.object(process_identity.os, "kill"):
            self.assertTrue(process_identity.process_alive(123))


if __name__ == "__main__":
    unittest.main(verbosity=2)
