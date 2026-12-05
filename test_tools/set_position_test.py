#!/usr/bin/env python3
""""The telescope points at ..." (2026-12-05): the spots the below-horizon cards offer, and what the Control Center sends for them.

    python3 -I test_tools/set_position_test.py

The user says where the telescope points - the visible celestial pole, or 45 degrees high / the horizon (0.1 degrees) in N, E, S or
W - and the Mount Bridge syncs the mount there (TRIGGER_SET_POSITION, nothing moves, never a GoTo). Checked here without any INDI
server: the altitude/azimuth -> RA/Dec maths against libnova, the spots themselves, and the properties written for them.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import indi_client as ic  # noqa: E402

T = 1795609000.0
# libnova's ln_get_hrz_from_equ() (the Mount Bridge driver's maths), from test_tools/sky_math_test.py:
# (RA h, Dec deg, lat, lon east, unix time) -> (altitude, azimuth from north)
LIBNOVA = {
    (5.5, 20.0, 49.405, 8.64, 1795600000.0): (-10.8749, 319.4121),
    (17.64, 24.9, 49.405, 8.64, 1795600000.0): (47.5189, 108.4352),
    (12.0, -30.0, -33.9, 151.2, 1795609000.0): (-15.8539, 144.7909),
    (18.6, 24.46, 49.4847, 8.3828, 1795609000.0): (59.6656, 137.5491),
}


def ra_apart_h(a, b):
    d = abs(a - b) % 24.0
    return min(d, 24.0 - d)


class Maths(unittest.TestCase):
    def test_altaz_to_radec_agrees_with_libnova(self):
        for (ra, dec, lat, lon, t), (alt, az) in LIBNOVA.items():
            r, d = ic.horizontal_to_equatorial(alt, az, lat, lon, t)
            self.assertLess(ra_apart_h(r, ra) * 15.0, 0.03, (ra, dec))
            self.assertLess(abs(d - dec), 0.03, (ra, dec))

    def test_round_trip_with_the_page_maths(self):
        for lat in (-60.0, -10.0, 0.5, 49.5, 70.0):
            for az in (0.0, 37.0, 90.0, 180.0, 270.0, 333.0):
                for alt in (0.1, 20.0, 45.0, 80.0):
                    ra, dec = ic.horizontal_to_equatorial(alt, az, lat, 8.45, T)
                    a, z = ic.equatorial_to_horizontal(ra, dec, lat, 8.45, T)
                    self.assertAlmostEqual(a, alt, places=6)
                    self.assertLess(min(abs(z - az), 360.0 - abs(z - az)), 1e-5)


class Spots(unittest.TestCase):
    def test_the_pole_north_of_the_equator_is_the_ncp_at_the_latitude(self):
        ra, dec, alt, az, name = ic.telescope_spot_position("pole", "", 49.5, 8.45, T)
        self.assertEqual((dec, alt, az), (90.0, 49.5, 0.0))
        self.assertIn("NCP", name)
        a, z = ic.equatorial_to_horizontal(ra, dec, 49.5, 8.45, T)
        self.assertAlmostEqual(a, 49.5, places=6)

    def test_the_pole_south_of_the_equator_is_the_scp(self):
        ra, dec, alt, az, name = ic.telescope_spot_position("pole", "", -33.9, 18.4, T)
        self.assertEqual((dec, alt, az), (-90.0, 33.9, 180.0))
        self.assertIn("SCP", name)

    def test_45_degrees_and_the_horizon_in_each_direction(self):
        for direction, azimuth in (("N", 0.0), ("E", 90.0), ("S", 180.0), ("W", 270.0)):
            for spot, altitude in (("high", 45.0), ("horizon", 0.1)):
                ra, dec, alt, az, name = ic.telescope_spot_position(spot, direction, 49.5, 8.45, T)
                self.assertEqual((alt, az), (altitude, azimuth))
                a, z = ic.equatorial_to_horizontal(ra, dec, 49.5, 8.45, T)
                self.assertAlmostEqual(a, altitude, places=6)
                self.assertLess(min(abs(z - azimuth), 360.0 - abs(z - azimuth)), 1e-5, (spot, direction))
                self.assertIn({"N": "north", "E": "east", "S": "south", "W": "west"}[direction], name)

    def test_the_horizon_is_just_above_it(self):
        # Axel 2026-12-05: "take something like 0,1 degree (it is just a rough manual alignment anyway)"
        self.assertEqual(ic.telescope_spot_altaz("horizon", "W", 49.5)[0], 0.1)

    def test_anything_else_is_refused(self):
        for spot, direction in (("zenith", ""), ("high", ""), ("horizon", "NE"), ("", "N")):
            with self.assertRaises(ValueError):
                ic.telescope_spot_altaz(spot, direction, 49.5)


class Sent(unittest.TestCase):
    def setUp(self):
        self.saved = (ic.get_properties, ic.set_number, ic._send_switch_and_confirm, ic.active_mount_name, ic.sync_pifinder_simulator_to)
        self.sent = []
        self.location = {"state": "Ok", "elements": {"LAT": "49.5", "LONG": "8.45"}}
        ic.get_properties = lambda **k: {"PiFinder Mount Bridge": {"OBSERVER_LOCATION": self.location}}
        ic.set_number = lambda device, prop, values, *a, **k: self.sent.append(("number", device, prop, values))
        ic._send_switch_and_confirm = lambda device, vector, element, watch_devices, **k: self.sent.append(
            ("switch", device, vector, element, sorted(watch_devices)))
        ic.active_mount_name = lambda *a, **k: "Telescope Simulator"
        ic.sync_pifinder_simulator_to = lambda ra_deg, dec, *a, **k: self.sent.append(("simulator", ra_deg, dec))

    def tearDown(self):
        (ic.get_properties, ic.set_number, ic._send_switch_and_confirm, ic.active_mount_name, ic.sync_pifinder_simulator_to) = self.saved

    def test_coordinates_then_the_set_position_trigger_never_a_goto(self):
        r = ic.set_telescope_position("horizon", "E", _now=lambda: T)
        number, switch, simulator = self.sent
        self.assertEqual(number[:3], ("number", "PiFinder Mount Bridge", "SYNC_TO_COORDS"))
        self.assertAlmostEqual(number[3]["RA"], r["ra"])
        self.assertAlmostEqual(number[3]["DEC"], r["dec"])
        self.assertEqual(switch, ("switch", "PiFinder Mount Bridge", "MANUAL_TRIGGER", "TRIGGER_SET_POSITION",
                                  ["PiFinder Mount Bridge", "Telescope Simulator"]))
        self.assertAlmostEqual(simulator[1], r["ra"] * 15.0)
        self.assertEqual((r["alt"], r["az"]), (0.1, 90.0))
        self.assertFalse(any("GOTO" in str(s).upper() for s in self.sent))

    def test_a_longitude_in_0_to_360_is_the_same_place(self):
        a = ic.set_telescope_position("high", "S", _now=lambda: T)
        self.location = {"state": "Ok", "elements": {"LAT": "49.5", "LONG": str(8.45 + 360.0)}}
        b = ic.set_telescope_position("high", "S", _now=lambda: T)
        self.location = {"state": "Ok", "elements": {"LAT": "40.0", "LONG": str(360.0 - 74.0)}}
        c = ic.set_telescope_position("high", "S", _now=lambda: T)
        self.assertAlmostEqual(a["ra"], b["ra"], places=9)
        ra_west, _ = ic.horizontal_to_equatorial(45.0, 180.0, 40.0, -74.0, T)
        self.assertAlmostEqual(c["ra"], ra_west, places=9)

    def test_without_a_location_nothing_is_sent(self):
        for location in ({"state": "Idle", "elements": {"LAT": "0", "LONG": "0"}}, {"state": "Ok", "elements": {}}, {}):
            self.location = location
            with self.assertRaises(ic.INDIClientError):
                ic.set_telescope_position("pole", "", _now=lambda: T)
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
