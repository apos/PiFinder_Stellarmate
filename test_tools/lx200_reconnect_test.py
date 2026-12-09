#!/usr/bin/env python3
"""The Control Center reconnects "PiFinder LX200" after a PiFinder restart - also when it was restarted together with PiFinder,
and also on a device without a Mount Bridge (#826).

    python3 test_tools/lx200_reconnect_test.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


class ReconnectTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.failing, self.start = [], False, 100
        self.saved = (server._pifinder_service_start_monotonic, server._pifinder_lx200_link_failing,
                      server._pifinder_lx200_reconnect_retrier, server._mb_log)
        calls = self.calls

        class Now:
            def trigger(self, fn):
                calls.append("reconnect")
                return True
        server._pifinder_service_start_monotonic = lambda: self.start
        server._pifinder_lx200_link_failing = lambda: self.failing
        server._pifinder_lx200_reconnect_retrier = Now()
        server._mb_log = lambda line: None
        server._maintenance_mode_since = None
        server._pifinder_lx200_healed_for_start = None
        self.status = {"active_pifinder": "PiFinder LX200", "pifinder_connected": True}

    def tearDown(self):
        (server._pifinder_service_start_monotonic, server._pifinder_lx200_link_failing,
         server._pifinder_lx200_reconnect_retrier, server._mb_log) = self.saved

    def tick(self):
        server._pifinder_lx200_auto_reconnect(self.status)

    def test_healthy_at_start_is_left_alone(self):
        self.tick()
        self.tick()
        self.assertEqual(self.calls, [])

    def test_dead_link_at_start_is_reconnected(self):
        self.failing = True
        self.tick()
        self.assertEqual(self.calls, ["reconnect"])

    def test_a_later_restart_is_reconnected(self):
        self.tick()
        self.start = 200
        self.tick()
        self.assertEqual(self.calls, ["reconnect"])


class WatchdogWithoutBridgeTest(unittest.TestCase):
    """One watchdog pass, with the INDI client replaced by a stand-in (#826)."""

    def setUp(self):
        self.calls, self.start, self.bridge, self.lx200 = [], 100, {"running": False}, None
        self.saved = (server.indi_client, server._pifinder_service_start_monotonic, server._pifinder_lx200_link_failing,
                      server._pifinder_lx200_reconnect_retrier, server._mb_log)
        test = self

        class FakeIndi:
            INDIClientError = server.indi_client.INDIClientError

            def mount_bridge_status(self):
                if isinstance(test.bridge, Exception):
                    raise test.bridge
                return test.bridge

            def get_properties(self, device=None, **kw):
                if isinstance(test.lx200, Exception):
                    raise test.lx200
                return {"PiFinder LX200": test.lx200} if test.lx200 is not None else {}

        class Now:
            def trigger(self, fn):
                test.calls.append("reconnect")
                return True
        server.indi_client = FakeIndi()
        server._pifinder_service_start_monotonic = lambda: self.start
        server._pifinder_lx200_link_failing = lambda: False
        server._pifinder_lx200_reconnect_retrier = Now()
        server._mb_log = lambda line: None
        server._maintenance_mode_since = None
        server._pifinder_lx200_healed_for_start = None

    def tearDown(self):
        (server.indi_client, server._pifinder_service_start_monotonic, server._pifinder_lx200_link_failing,
         server._pifinder_lx200_reconnect_retrier, server._mb_log) = self.saved

    @staticmethod
    def connection(state):
        return {"CONNECTION": {"type": "switch", "state": "Ok", "elements": {"CONNECT": state, "DISCONNECT": "Off"}}}

    def test_restart_without_bridge_is_reconnected(self):
        self.lx200 = self.connection("On")
        server._pifinder_lx200_watchdog_tick()
        self.assertEqual(self.calls, [])
        self.start = 200
        server._pifinder_lx200_watchdog_tick()
        self.assertEqual(self.calls, ["reconnect"])

    def test_status_is_read_from_the_driver_without_bridge(self):
        self.lx200 = self.connection("Off")
        self.assertEqual(server._pifinder_lx200_status_without_bridge(),
                         {"running": False, "active_pifinder": "PiFinder LX200", "pifinder_connected": False})
        self.lx200 = self.connection("On")
        self.assertTrue(server._pifinder_lx200_status_without_bridge()["pifinder_connected"])

    def test_no_driver_no_bridge_stays_quiet(self):
        self.lx200 = None
        server._pifinder_lx200_watchdog_tick()
        self.start = 200
        server._pifinder_lx200_watchdog_tick()
        self.assertEqual(self.calls, [])

    def test_indiserver_unreachable_stays_quiet(self):
        self.bridge = server.indi_client.INDIClientError("down")
        server._pifinder_lx200_watchdog_tick()
        self.bridge = {"running": False}
        self.lx200 = server.indi_client.INDIClientError("down")
        server._pifinder_lx200_watchdog_tick()
        self.assertEqual(self.calls, [])

    def test_with_bridge_the_status_still_comes_from_the_bridge(self):
        self.bridge = {"running": True, "active_pifinder": "PiFinder Simulator", "pifinder_connected": True}
        self.lx200 = self.connection("On")
        server._pifinder_lx200_watchdog_tick()
        self.start = 200
        server._pifinder_lx200_watchdog_tick()
        self.assertEqual(self.calls, [], "bridge points at the simulator, so LX200 is not this watchdog's business")
        self.bridge["active_pifinder"] = "PiFinder LX200"
        server._pifinder_lx200_healed_for_start = None
        server._pifinder_lx200_watchdog_tick()
        self.start = 300
        server._pifinder_lx200_watchdog_tick()
        self.assertEqual(self.calls, ["reconnect"])


if __name__ == "__main__":
    unittest.main()
