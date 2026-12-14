#!/usr/bin/env python3
"""Control host: PiFinder position from the PiFinder Client when the local indiserver gives none (#834). Offline.

    python3 test_tools/sky_from_client_test.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import indi_client as ic  # noqa: E402

POS = {"alt": 40.0, "az": 100.0, "below": False, "stale": False}
CLIENT = {"location_known": True, "lat": 48.0, "lon": 14.0, "mount": None, "mount_state": None, "mount_configured": False,
          "pifinder": POS, "goto": POS, "held": None}


class Merge(unittest.TestCase):
    def test_a_local_position_always_wins(self):
        local = dict(CLIENT, pifinder=dict(POS, alt=10.0))
        self.assertIs(ic.sky_with_client_position(local, CLIENT), local)

    def test_local_picture_keeps_its_mount_and_gets_the_position(self):
        local = dict(CLIENT, mount={"alt": 5.0}, mount_configured=True, pifinder=None, goto=None)
        merged = ic.sky_with_client_position(local, CLIENT)
        self.assertEqual(merged["mount"], {"alt": 5.0})
        self.assertIsNone(merged["goto"])
        self.assertTrue(merged["pifinder"]["from_client"])

    def test_no_local_picture_at_all(self):
        merged = ic.sky_with_client_position(None, CLIENT)
        self.assertTrue(merged["pifinder"]["from_client"])
        self.assertIsNone(merged["mount"])

    def test_nothing_to_add(self):
        for client in (None, dict(CLIENT, pifinder=None)):
            self.assertIsNone(ic.sky_with_client_position(None, client))


if __name__ == "__main__":
    unittest.main()
