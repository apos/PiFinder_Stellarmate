#!/usr/bin/env python3
"""Findings A and C of the Control-host test (2026-12-08, smate-lk as Control host, smate-pi5 as PiFinder client).

    python3 test_tools/control_host_findings_test.py

A. On a device without pifinder.service (an INDI-only Control host) the Control Center never told the Mount Bridge where the
   PiFinder is: the sync returned before it. The Bridge asked 127.0.0.1 instead of the client.
C. Activating the PiFinder Client role took a remembered profile as it was, also one without "PiFinder LX200" - the driver a Control
   host takes from the client, so the host could not couple. And a remembered profile with a REMOTE PiFinder LX200 is a Control
   host's profile, not a client's.

The Web Manager, INDI and systemd are stand-ins; nothing is sent.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


def status(has_lx200=True, remote=None, has_bridge=False):
    return {"has_lx200": has_lx200 or remote is not None, "lx200_remote": remote, "has_bridge": has_bridge, "has_simulator": False}


class BridgeHost(unittest.TestCase):
    """Finding A."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pushed = []
        self.stops = []
        patches = [
            mock.patch.object(server.webmanager_client, "server_status", return_value={"running": True, "active_profile": "P"}),
            mock.patch.object(server, "_note_active_profile"),
            mock.patch.object(server, "_save_mount_bridge_desired_state"),
            mock.patch.object(server, "_mb_log"),
            mock.patch.object(server.indi_client, "set_text", side_effect=lambda dev, prop, vals: self.pushed.append((dev, prop, vals))),
            mock.patch.object(server, "_real_service_active", return_value=True),
            mock.patch.object(server, "_stop_pifinder_service_for_remote", side_effect=lambda remote: self.stops.append(remote)),
            mock.patch.object(server.subprocess, "run", side_effect=AssertionError("no systemctl without the service")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.last_known = mock.patch.object(server, "_last_known_lx200_remote", None)
        self.last_known.start()
        self.addCleanup(self.last_known.stop)

    def run_sync(self, driver_status, unit_exists):
        unit = self.tmp / "pifinder.service"
        if unit_exists:
            unit.write_text("")
        with mock.patch.object(server, "PIFINDER_SERVICE_UNIT", unit), \
                mock.patch.object(server.webmanager_client, "pifinder_driver_status", return_value=driver_status):
            if unit_exists:
                with mock.patch.object(server.subprocess, "run", return_value=mock.Mock(returncode=0)):
                    server._pifinder_service_sync_with_lx200_target()
            else:
                server._pifinder_service_sync_with_lx200_target()

    def test_control_host_without_the_service_tells_the_bridge_where_the_pifinder_is(self):
        self.run_sync(status(remote="192.168.0.105:7624"), unit_exists=False)
        self.assertEqual(self.pushed, [("PiFinder Mount Bridge", "BRIDGE_SETTINGS", {"PIFINDER_HTTP_HOST": "192.168.0.105"})])
        self.assertEqual(self.stops, [], "no service here, nothing to stop")

    def test_a_pifinder_client_sends_nothing_to_a_mount_bridge_it_does_not_run(self):
        """Issue #824."""
        with mock.patch.object(server, "_pifinder_role_choice", "client"):
            self.run_sync(status(), unit_exists=True)
        self.assertEqual(self.pushed, [])

    def test_a_pifinder_host_still_tells_its_bridge(self):
        with mock.patch.object(server, "_pifinder_role_choice", "host"):
            self.run_sync(status(), unit_exists=True)
        self.assertEqual(self.pushed, [("PiFinder Mount Bridge", "BRIDGE_SETTINGS", {"PIFINDER_HTTP_HOST": "127.0.0.1"})])

    def test_a_local_pifinder_without_the_service_stays_on_loopback(self):
        self.run_sync(status(), unit_exists=False)
        self.assertEqual(self.pushed, [("PiFinder Mount Bridge", "BRIDGE_SETTINGS", {"PIFINDER_HTTP_HOST": "127.0.0.1"})])

    def test_with_the_service_the_remote_still_stops_it_as_before(self):
        self.run_sync(status(remote="192.168.0.105:7624"), unit_exists=True)
        self.assertEqual(self.pushed[0][2], {"PIFINDER_HTTP_HOST": "192.168.0.105"})
        self.assertEqual(self.stops, ["192.168.0.105:7624"])


class ClientProfile(unittest.TestCase):
    """Finding C."""

    def post(self, remembered, statuses):
        """Activates the Client role with `remembered` as the remembered profile; returns (response, calls)."""
        calls = []
        wm = server.webmanager_client

        def fake_status(profile, *a, **kw):
            if profile not in statuses:
                raise wm.WebManagerError("no such profile")
            return statuses[profile]

        patches = [
            mock.patch.object(wm, "pifinder_driver_status", side_effect=fake_status),
            mock.patch.object(wm, "set_pifinder_lx200", side_effect=lambda p, present, **kw: calls.append(("set_lx200", p, present))),
            mock.patch.object(wm, "ensure_pifinder_client_profile", side_effect=lambda: calls.append(("ensure",)) or False),
            mock.patch.object(wm, "reset_client_profile_drivers", side_effect=lambda p: calls.append(("reset", p)) or True),
            mock.patch.object(wm, "server_status", return_value={"running": True, "active_profile": "Other"}),
            mock.patch.object(wm, "stop_server", side_effect=lambda: calls.append(("stop",))),
            mock.patch.object(wm, "start_server", side_effect=lambda p: calls.append(("start", p))),
            mock.patch.object(server, "_wait_for_profile_running"),
            mock.patch.object(server, "_mb_log"),
            mock.patch.object(server, "_save_mount_bridge_desired_state"),
            mock.patch.object(server, "_last_known_client_profile", remembered),
        ]
        for p in patches:
            p.start()
        try:
            h = server.Handler.__new__(server.Handler)
            h.path = "/api/pifinder_client_profile"
            h.headers = {}
            h.client_address = ("127.0.0.1", 50000)
            h._require_auth = lambda: True
            h._require_host = lambda: True
            sent = []
            h._send_json = lambda body, status=200: sent.append((body, status))
            h.do_POST()
        finally:
            for p in reversed(patches):
                p.stop()
        return sent[0], calls

    def test_remembered_profile_without_lx200_gets_it(self):
        (body, code), calls = self.post("My Client", {"My Client": status(has_lx200=False)})
        self.assertEqual((code, body["success"], body["profile"]), (200, True, "My Client"))
        self.assertIn(("set_lx200", "My Client", True), calls)
        self.assertEqual(calls.index(("stop",)) < calls.index(("start", "My Client")), True, "the restart applies it")

    def test_remembered_profile_with_lx200_is_left_alone(self):
        (body, code), calls = self.post("My Client", {"My Client": status()})
        self.assertEqual((code, body["profile"]), (200, "My Client"))
        self.assertNotIn(("set_lx200", "My Client", True), calls)

    def test_remembered_profile_with_a_remote_lx200_is_a_control_host_profile(self):
        default = server.webmanager_client.PIFINDER_CLIENT_PROFILE_NAME
        (body, code), calls = self.post("Control", {"Control": status(remote="192.168.0.105:7624"), default: status()})
        self.assertEqual((code, body["profile"]), (200, default))
        self.assertNotIn(("set_lx200", "Control", True), calls, "the Control host's profile is not touched")

    def test_remembered_profile_with_a_bridge_still_falls_back_to_the_default(self):
        default = server.webmanager_client.PIFINDER_CLIENT_PROFILE_NAME
        (body, code), _ = self.post("Aio", {"Aio": status(has_bridge=True), default: status()})
        self.assertEqual(body["profile"], default)


if __name__ == "__main__":
    unittest.main(verbosity=2)
