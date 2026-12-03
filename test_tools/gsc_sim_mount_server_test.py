#!/usr/bin/env python3
"""The Control Center tells the sky simulation which mount to follow (server._gsc_sim_mount), and refuses a start without one.

    python3 test_tools/gsc_sim_mount_server_test.py

Found on a Pi 4 with an OnStep mount (2026-12-03): after a reconnect of the mount driver the Mount Bridge did not run for 40 minutes; three
starts of the simulation in that time followed the "Telescope Simulator", which the profile did not have ("The simulator's alignment model
could not be reset ... 'ALIGNMENT_SUBSYSTEM_MATH_PLUGINS' not currently defined"), and PiFinder never got a picture to solve.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


class GscSimMount(unittest.TestCase):
    def setUp(self):
        wm, ic, g = server.webmanager_client, server.indi_client, server.gsc_sim
        self.saved = (wm.server_status, wm.other_profile_drivers, ic.bridge_active_mount, ic.get_properties, g.indi_device_answers,
                      server._mb_desired_mount)
        self.connected = {"LX200 OnStep"}
        wm.server_status = lambda *a, **k: {"active_profile": "Pi4 OnStep"}
        wm.other_profile_drivers = lambda profile, *a, **k: [
            {"label": "LX200 OnStep", "is_telescope": True}, {"label": "CCD Simulator", "is_telescope": False}]
        ic.bridge_active_mount = lambda *a, **k: None          # the Mount Bridge is not running
        ic.get_properties = lambda device=None, **k: {device: {"CONNECTION": {"elements": {
            "CONNECT": "On" if device in self.connected else "Off"}}}}
        g.indi_device_answers = lambda device, **k: False       # no Telescope Simulator in this profile
        server._mb_desired_mount = None

    def tearDown(self):
        wm, ic, g = server.webmanager_client, server.indi_client, server.gsc_sim
        (wm.server_status, wm.other_profile_drivers, ic.bridge_active_mount, ic.get_properties, g.indi_device_answers,
         server._mb_desired_mount) = self.saved

    def test_without_a_running_bridge_the_profiles_mount_is_followed(self):
        self.assertEqual(server._gsc_sim_mount(), ("LX200 OnStep", None))

    def test_the_mount_remembered_for_the_bridge_comes_before_the_profile(self):
        server._mb_desired_mount = "EQMod Mount"
        self.assertEqual(server._gsc_sim_mount(), ("EQMod Mount", None))

    def test_the_bridges_active_mount_comes_first(self):
        server.indi_client.bridge_active_mount = lambda *a, **k: "Telescope Simulator"
        self.assertEqual(server._gsc_sim_mount(), ("Telescope Simulator", None))

    def test_no_mount_at_all_is_refused_with_a_reason(self):
        self.connected = set()
        mount, error = server._gsc_sim_mount()
        self.assertIsNone(mount)
        self.assertIn("Mount Bridge", error)

    def test_the_bridges_self_heal_still_takes_the_first_connected_mount(self):
        self.connected = {"LX200 OnStep", "EQMod Mount"}
        server.webmanager_client.other_profile_drivers = lambda profile, *a, **k: [
            {"label": "LX200 OnStep", "is_telescope": True}, {"label": "EQMod Mount", "is_telescope": True}]
        self.assertEqual(server._profile_connected_mounts("Pi4 OnStep", first_only=True), ["LX200 OnStep"])
        self.assertEqual(server._profile_connected_mounts("Pi4 OnStep"), ["LX200 OnStep", "EQMod Mount"])


if __name__ == "__main__":
    unittest.main()
