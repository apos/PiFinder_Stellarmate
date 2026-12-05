#!/usr/bin/env python3
"""The Control Center's Mount Bridge readiness watchdog survives an indiserver that resets the connection.

    python3 test_tools/readiness_watchdog_survives_reset_test.py

Why: 2026-12-05 on stellarmate-lk a profile restart reset the watchdog's connection right after connect(). sendall() raised
ConnectionResetError, which get_properties() did not turn into INDIClientError; the watchdog thread died and the Mount Bridge stayed
disconnected until the Control Center was restarted.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import indi_client  # noqa: E402
import server  # noqa: E402


class _ResetSocket:
    def sendall(self, data):
        raise ConnectionResetError(104, "Connection reset by peer")

    def recv(self, n):
        raise ConnectionResetError(104, "Connection reset by peer")

    def settimeout(self, t):
        pass

    def close(self):
        pass


class _Stop(BaseException):
    pass


class ResetDuringRequest(unittest.TestCase):
    def setUp(self):
        self.original = indi_client.socket.create_connection
        indi_client.socket.create_connection = lambda *a, **k: _ResetSocket()

    def tearDown(self):
        indi_client.socket.create_connection = self.original

    def test_get_properties_reports_it_as_indi_client_error(self):
        with self.assertRaises(indi_client.INDIClientError):
            indi_client.get_properties(device="PiFinder Mount Bridge", timeout=1)

    def test_mount_bridge_status_reports_it_as_indi_client_error(self):
        with self.assertRaises(indi_client.INDIClientError):
            indi_client.mount_bridge_status(timeout=1, device_timeout=1)


class WatchdogRestarts(unittest.TestCase):
    def setUp(self):
        self.originals = (server._mount_bridge_readiness_loop, server._mb_log, server.time.sleep)
        self.logged, self.runs = [], []

        def loop(interval):
            self.runs.append(interval)
            if len(self.runs) == 1:
                raise ConnectionResetError(104, "Connection reset by peer")
            raise _Stop()

        server._mount_bridge_readiness_loop = loop
        server._mb_log = self.logged.append
        server.time.sleep = lambda s: None

    def tearDown(self):
        server._mount_bridge_readiness_loop, server._mb_log, server.time.sleep = self.originals

    def test_an_unexpected_error_restarts_the_loop(self):
        with self.assertRaises(_Stop):
            server._mount_bridge_readiness_watchdog(interval=0)
        self.assertEqual(len(self.runs), 2)
        self.assertTrue(any("restarting the loop" in m for m in self.logged), self.logged)


if __name__ == "__main__":
    unittest.main(verbosity=1)
