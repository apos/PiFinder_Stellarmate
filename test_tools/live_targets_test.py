#!/usr/bin/env python3
"""The places of the sky the live tests aim at stand high at any site and at any time (no INDI, no hardware).

A simulator has no night: the tests must not depend on the time of day or on the site, and must never take an object that is below the
horizon (Axel, 2026-12-02)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mount_goto_refine_test as t  # noqa: E402

LATITUDES = (-80, -60, -49.5, -23, 0, 23, 40, 49.5, 52, 60, 70, 80)


class TargetsStandHigh(unittest.TestCase):
    def test_every_target_is_above_the_limit_at_every_site_and_time(self):
        for lat in LATITUDES:
            for lst in [h * 0.5 for h in range(48)]:
                for ra, dec in t.choose_targets(lst, lat):
                    alt = t.altitude_deg(lst, lat, ra, dec)
                    self.assertGreaterEqual(alt, t.MIN_TARGET_ALTITUDE_DEG, "lat %s lst %s: RA %.2f Dec %.1f stands %.1f deg" % (lat, lst, ra, dec, alt))

    def test_the_far_places_of_the_stop_scenario_are_above_the_limit_too(self):
        for lat in LATITUDES:
            for lst in [h * 0.5 for h in range(48)]:
                for ra, dec in t.choose_far_places(lst, lat):
                    alt = t.altitude_deg(lst, lat, ra, dec)
                    self.assertGreaterEqual(alt, t.MIN_TARGET_ALTITUDE_DEG, "lat %s lst %s: RA %.2f Dec %.1f stands %.1f deg" % (lat, lst, ra, dec, alt))

    def test_at_the_site_of_the_simulator_the_places_are_the_ones_of_before(self):
        self.assertEqual([round(d, 1) for _, d in t.choose_targets(10.0, 49.5)], [45.0, 30.0, 60.0, 20.0])
        self.assertEqual([round(d, 1) for _, d in t.choose_far_places(10.0, 49.5)], [15.0, 15.0])

    def test_the_old_fixed_declinations_failed_in_the_south(self):
        # the check has teeth: Dec +45 at hour angle 1 h, seen from 49 deg south, never rises
        self.assertLess(t.altitude_deg(10.0, -49.5, 9.0, 45.0), 0.0)


if __name__ == "__main__":
    unittest.main()
