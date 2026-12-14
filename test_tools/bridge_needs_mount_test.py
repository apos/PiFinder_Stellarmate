#!/usr/bin/env python3
"""The Mount Bridge's self-healing leaves a profile without a mount alone (#839), and works as before everywhere else.

    python3 test_tools/bridge_needs_mount_test.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402

WM = server.webmanager_client


class NeedsAMount(unittest.TestCase):
    def setUp(self):
        names = ("server_status", "pifinder_driver_status", "get_remote_drivers", "other_profile_drivers", "driver_families")
        self.originals = {n: getattr(WM, n) for n in names}
        self.has_bridge, self.drivers, self.remote, self.families = False, [], [], {"Telescope Simulator": "Telescopes"}
        WM.server_status = lambda *a, **k: {"active_profile": "P"}
        WM.pifinder_driver_status = lambda *a, **k: {"has_bridge": self.has_bridge}
        WM.get_remote_drivers = lambda *a, **k: self.remote
        WM.other_profile_drivers = lambda *a, **k: self.drivers
        WM.driver_families = lambda *a, **k: self.families

    def tearDown(self):
        for name, function in self.originals.items():
            setattr(WM, name, function)

    def test_no_mount_and_no_bridge(self):
        self.assertTrue(server._profile_has_nothing_for_a_bridge())
        self.drivers = [{"label": "CCD Simulator", "is_telescope": False}]
        self.assertTrue(server._profile_has_nothing_for_a_bridge())

    def test_a_profile_with_a_mount_is_healed_as_before(self):
        self.drivers = [{"label": "Telescope Simulator", "is_telescope": True}]
        self.assertFalse(server._profile_has_nothing_for_a_bridge())

    def test_a_bridge_already_in_the_profile_is_healed_as_before(self):
        self.has_bridge = True
        self.assertFalse(server._profile_has_nothing_for_a_bridge())

    def test_a_driver_on_another_computer_may_be_the_mount(self):
        self.remote = ["Telescope Simulator@10.0.0.2:7624"]
        self.assertFalse(server._profile_has_nothing_for_a_bridge())

    def test_without_an_answer_nothing_changes(self):
        def fail(*a, **k):
            raise WM.WebManagerError("down")
        WM.other_profile_drivers = fail
        self.assertFalse(server._profile_has_nothing_for_a_bridge())
        WM.other_profile_drivers = lambda *a, **k: []
        self.families = {}
        self.assertFalse(server._profile_has_nothing_for_a_bridge())

    def test_the_repair_asks_before_it_starts_or_adds_anything(self):
        source = open(server.__file__).read()
        body = source[source.index("def _mount_bridge_readiness_self_heal("):]
        asked = body.index("if _profile_has_nothing_for_a_bridge():")
        self.assertLess(asked, body.index("restart_mount_bridge_driver()"))
        self.assertLess(asked, body.index("set_pifinder_bridge(active_profile, True)"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
