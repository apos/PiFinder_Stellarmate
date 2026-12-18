#!/usr/bin/env python3
"""#834 step 6, Control Center side: "Sync mount from PiFinder" below the horizon is only possible on a Control Host.

    python3 test_tools/control_host_sync_below_horizon_test.py

The real HTTP handler on a local port; PAM, the page lease, the INDI calls and the mount check are stand-ins. The driver's own switch is
tested in bridge_sync_below_horizon_test.py.
"""
import base64
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import indi_client  # noqa: E402
import server  # noqa: E402

AUTH = "Basic " + base64.b64encode(b"stellarmate:pw").decode()


class Route(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.patches = [
            mock.patch.object(server.pam_auth, "verify_password", return_value=True),
            mock.patch.object(server, "_host_status", return_value={"is_host": True}),
            mock.patch.object(server, "_mb_log"),
            mock.patch.object(indi_client, "active_mount_name", return_value=None),
            mock.patch.object(indi_client, "sync_mount_to_pifinder_visible_position",
                              side_effect=lambda **kw: self.calls.append(kw) or (1.0, 2.0)),
            mock.patch.object(indi_client, "verify_mount_position", return_value={"verified": True}),
        ]
        for p in self.patches:
            p.start()
        server._auth_cache.clear()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        for p in self.patches:
            p.stop()

    def post(self, query=""):
        req = urllib.request.Request("http://127.0.0.1:%d/api/mount_bridge_sync_to_pifinder_visible%s" % (self.httpd.server_address[1], query),
                                     data=b"", method="POST")
        req.add_header("Authorization", AUTH)
        req.add_header("X-CC-Client-Id", "t")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_normal_sync_is_unchanged(self):
        status, body = self.post()
        self.assertEqual((status, body["success"]), (200, True))
        self.assertEqual(self.calls, [{"allow_below_horizon": False}])

    def test_below_the_horizon_is_refused_when_this_is_no_control_host(self):
        with mock.patch.object(server, "_control_host_pifinder", return_value=None):
            status, body = self.post("?below_horizon=1")
        self.assertEqual(status, 409)
        self.assertFalse(body["success"])
        self.assertEqual(self.calls, [], "nothing may reach the Mount Bridge")

    def test_a_control_host_may_sync_below_the_horizon(self):
        with mock.patch.object(server, "_control_host_pifinder", return_value="192.168.0.105"):
            status, body = self.post("?below_horizon=1")
        self.assertEqual((status, body["success"]), (200, True))
        self.assertEqual(self.calls, [{"allow_below_horizon": True}])


class Client(unittest.TestCase):
    def test_the_switch_is_set_only_when_asked_for(self):
        for allow, expected in ((False, 0), (True, 1)):
            switched = []
            with mock.patch.object(indi_client, "get_properties", return_value={
                    "PiFinder LX200": {"EQUATORIAL_EOD_COORD": {"elements": {"RA": "5.0", "DEC": "-12.0"}}}}), \
                    mock.patch.object(indi_client, "set_number"), \
                    mock.patch.object(indi_client, "set_switch", side_effect=lambda *a, **k: switched.append(a[1])), \
                    mock.patch.object(indi_client, "_send_switch_and_confirm"):
                indi_client.sync_mount_to_pifinder_visible_position(allow_below_horizon=allow)
            self.assertEqual(switched.count("ARM_SYNC_BELOW_HORIZON_P"), expected, allow)


if __name__ == "__main__":
    unittest.main(verbosity=2)
