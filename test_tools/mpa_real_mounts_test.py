#!/usr/bin/env python3
"""live_alignment refuses only for a mount that is not a simulator (no INDI, no hardware)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mpa_hold_target_test as m  # noqa: E402


def device(exec_name, park=True):
    props = {"ON_COORD_SET": {}, "DRIVER_INFO": {"elements": {"DRIVER_EXEC": exec_name}}}
    if park:
        props["TELESCOPE_PARK"] = {}
    return props


class RealMounts(unittest.TestCase):
    def test_the_simulators_alone_are_fine(self):
        drivers = {"Telescope Simulator": device("indi_simulator_telescope"), "PiFinder Simulator": device("indi_pifinder_simulator"),
                   "PiFinder LX200": device("indi_pifinder_lx200", park=False), "CCD Simulator": {"CONNECTION": {}}}
        self.assertEqual(m.real_mounts(drivers, "PiFinder LX200"), [])

    def test_a_connected_old_pifinder_simulator_does_not_make_it_refuse(self):
        drivers = {"Telescope Simulator": device("indi_simulator_telescope"), "PiFinder Simulator": device("indi_pifinder_simulator")}
        self.assertEqual(m.real_mounts(drivers, "PiFinder LX200"), [])

    def test_a_real_mount_makes_it_refuse(self):
        for exec_name in ("indi_lx200_OnStep", "indi_eqmod_telescope", "indi_skywatcherAltAzMount"):
            drivers = {"Telescope Simulator": device("indi_simulator_telescope"), "Real Mount": device(exec_name)}
            self.assertEqual(m.real_mounts(drivers, "PiFinder LX200"), ["Real Mount"], exec_name)

    def test_a_mount_without_driver_information_is_not_trusted(self):
        drivers = {"Mystery": {"TELESCOPE_PARK": {}, "ON_COORD_SET": {}}}
        self.assertEqual(m.real_mounts(drivers, "PiFinder LX200"), ["Mystery"])


if __name__ == "__main__":
    unittest.main()
