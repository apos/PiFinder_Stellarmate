#!/usr/bin/env python3
"""A Mount Bridge without a mount gets the remembered mount before the Control Center connects it.

    python3 test_tools/bridge_link_before_connect_test.py

Why: the Bridge refuses to connect without a mount (before 2026-12-05 it crashed), and the self-heal's re-link only runs once the
Bridge is connected. On a device without a saved Bridge config (stellarmate-lk, SMOS 2.5.0) the Bridge was therefore never connected.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402

BRIDGE = "PiFinder Mount Bridge"


class _Now:
    def trigger(self, action_fn):
        action_fn()
        return True


class LinkBeforeConnect(unittest.TestCase):
    def setUp(self):
        self.calls, self.logged = [], []
        names = ("_mb_readiness_retrier", "_mb_log", "_mb_desired_mount", "_mb_desired_coupling_mode", "_mb_desired_connected",
                 "_maintenance_mode_since", "_pifinder_role_choice", "_adopt_external_off",
                 "_profile_has_nothing_for_a_bridge")
        self.originals = {n: getattr(server, n) for n in names}
        self.indi = (server.indi_client.set_mount_bridge_active_devices, server.indi_client.connect_device)
        server._mb_readiness_retrier = _Now()
        server._mb_log = self.logged.append
        server._mb_desired_connected = None
        server._maintenance_mode_since = None
        server._pifinder_role_choice = "host"
        server._mb_desired_coupling_mode = None
        server._adopt_external_off = lambda status: False
        server._profile_has_nothing_for_a_bridge = lambda: False  # not the profile that runs on this device
        server.indi_client.set_mount_bridge_active_devices = lambda pifinder, mount: self.calls.append(("link", pifinder, mount))
        server.indi_client.connect_device = lambda device: self.calls.append(("connect", device))

    def tearDown(self):
        for name, value in self.originals.items():
            setattr(server, name, value)
        server.indi_client.set_mount_bridge_active_devices, server.indi_client.connect_device = self.indi

    def heal(self, active_mount):
        server._mount_bridge_readiness_self_heal({"running": True, "bridge_connected": False, "active_mount": active_mount})

    def test_no_mount_set_links_the_remembered_one_first(self):
        server._mb_desired_mount = "Telescope Simulator"
        self.heal(None)
        self.assertEqual(self.calls, [("link", "PiFinder LX200", "Telescope Simulator"), ("connect", BRIDGE)])

    def test_a_set_mount_is_left_alone(self):
        server._mb_desired_mount = "Telescope Simulator"
        self.heal("LX200 OnStep")
        self.assertEqual(self.calls, [("connect", BRIDGE)])

    def test_nothing_remembered_only_connects(self):
        server._mb_desired_mount = None
        server._mb_desired_coupling_mode = "MODE_VERIFY_ALERT"
        self.heal(None)
        self.assertEqual(self.calls, [("connect", BRIDGE)])


if __name__ == "__main__":
    unittest.main(verbosity=1)
