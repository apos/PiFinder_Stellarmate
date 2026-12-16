#!/usr/bin/env python3
"""The one criterion for "this computer is the Control host" (#834), server side. Offline.

    python3 test_tools/control_host_criterion_test.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


class Criterion(unittest.TestCase):
    def setUp(self):
        self.saved = (server._clock_pifinder_host, server._pifinder_role_choice)

    def tearDown(self):
        server._clock_pifinder_host, server._pifinder_role_choice = self.saved

    def answer(self, role, host):
        server._pifinder_role_choice, server._clock_pifinder_host = role, lambda: host
        server._control_host_seen.update(at=0.0, host=None)
        return server._control_host_pifinder()

    def test_control_host_only_with_a_pifinder_on_another_computer(self):
        for role in (None, ""):
            self.assertEqual(self.answer(role, "192.0.2.5"), "192.0.2.5")
            self.assertIsNone(self.answer(role, "127.0.0.1"))

    def test_pifinder_host_and_client_are_never_a_control_host(self):
        for role in ("host", "client"):
            for host in ("192.0.2.5", "127.0.0.1"):
                self.assertIsNone(self.answer(role, host))


if __name__ == "__main__":
    unittest.main()
