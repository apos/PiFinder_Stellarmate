#!/usr/bin/env python3
"""#834 step 4: the write path from a Control Host's Control Center to its PiFinder Client's (control_host_link.py,
server._cc_proxy_post, Handler._control_host_write). The real HTTP handler runs on a local port, PAM is a stand-in.

    python3 test_tools/control_host_write_path_test.py

Checks: the client takes the call under /api/control_host/ without holding the page lease, only as role "client", only listed
actions, only with the login; the old rule (_require_host) still refuses every other POST; failures are told apart (not reachable,
other password, older version, not a client).
"""
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import control_host_link as link  # noqa: E402
import server  # noqa: E402

PASSWORD = "right-password"


class Client:
    """The client's Control Center: the real Handler on a free port."""

    def __enter__(self):
        self.patches = [
            mock.patch.object(server.pam_auth, "verify_password", side_effect=lambda user, pw: pw == PASSWORD),
            mock.patch.object(server, "_valid_pifinder_host", return_value=True),
        ]
        for p in self.patches:
            p.start()
        server._auth_cache.clear()
        server._auth_failures.clear()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        self.port_patch = mock.patch.object(server, "PORT", self.port)
        self.legacy_patch = mock.patch.object(server, "LEGACY_PORT", self.port)
        self.port_patch.start()
        self.legacy_patch.start()
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.port_patch.stop()
        self.legacy_patch.stop()
        for p in self.patches:
            p.stop()
        server._auth_cache.clear()


def basic(password):
    import base64
    return "Basic " + base64.b64encode(f"stellarmate:{password}".encode()).decode()


class WritePath(unittest.TestCase):
    def setUp(self):
        self.role = mock.patch.object(server, "_pifinder_role_choice", "client")
        self.role.start()

    def tearDown(self):
        self.role.stop()

    def post(self, c, path, password=PASSWORD):
        req = urllib.request.Request(f"http://127.0.0.1:{c.port}{path}", data=b"{}", method="POST")
        req.add_header("Authorization", basic(password))
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    def test_client_takes_ping_without_holding_the_page_lease(self):
        with Client() as c:
            answer, problem, _ = server._cc_proxy_post("127.0.0.1", link.PREFIX + "ping", basic(PASSWORD))
        self.assertIsNone(problem)
        self.assertEqual(answer["role"], "client")
        self.assertTrue(answer["success"])

    def test_the_old_rule_is_unchanged_for_every_other_post(self):
        # no X-CC-Client-Id: _require_host answers 428, as before this change
        with Client() as c:
            self.assertEqual(self.post(c, "/api/clock_fix"), 428)
            self.assertEqual(self.post(c, "/api/host/claim"), 200)

    def test_wrong_password_is_reported_as_password(self):
        with Client() as c:
            answer, problem, _ = server._cc_proxy_post("127.0.0.1", link.PREFIX + "ping", basic("other"))
        self.assertIsNone(answer)
        self.assertEqual(problem, link.PASSWORD)

    def test_fleet_default_password_is_tried_after_a_401(self):
        with Client() as c, mock.patch.object(server, "_PIFINDER_REMOTE_PASSWORD", PASSWORD):
            answer, problem, _ = server._cc_proxy_post("127.0.0.1", link.PREFIX + "ping", basic("other"))
        self.assertIsNone(problem)

    def test_not_a_client_is_refused_and_named(self):
        for role in (None, "host"):
            with mock.patch.object(server, "_pifinder_role_choice", role), Client() as c:
                answer, problem, _ = server._cc_proxy_post("127.0.0.1", link.PREFIX + "ping", basic(PASSWORD))
            self.assertEqual(problem, link.NOT_CLIENT, role)

    def test_unknown_action_is_refused_but_not_called_old_version(self):
        with Client() as c:
            answer, problem, _ = server._cc_proxy_post("127.0.0.1", link.PREFIX + "format_disk", basic(PASSWORD))
        self.assertEqual(problem, link.REFUSED)

    def test_nothing_listening_is_unreachable(self):
        with Client() as c:
            port = c.port
        with mock.patch.object(server, "PORT", port), mock.patch.object(server, "LEGACY_PORT", port), \
                mock.patch.object(server, "_valid_pifinder_host", return_value=True):
            answer, problem, _ = server._cc_proxy_post("127.0.0.1", link.PREFIX + "ping", basic(PASSWORD), timeout=2)
        self.assertEqual(problem, link.UNREACHABLE)

    def test_a_path_outside_the_prefix_is_never_sent(self):
        _, problem, _ = server._cc_proxy_post("127.0.0.1", "/api/clock_fix", basic(PASSWORD))
        self.assertEqual(problem, link.FAILED)


class ClientLocation(unittest.TestCase):
    """#834 step 5: the Control Host puts the PiFinder Client's KStars at its own location."""

    HOME = (49.4776, 8.4508)

    def setUp(self):
        self.kstars = {"location": self.HOME, "offset": 1.0, "tz0": 1.0, "elevation": 100.0, "realtime": True}
        self.client_kstars = {"location": (47.0, 8.0), "offset": 1.0, "tz0": 1.0, "elevation": 0.0, "realtime": True}
        self.ran = []

        def fake_run(cmd, **kw):
            self.ran.append(cmd)
            if self.take:
                self.client_kstars["location"] = (float(cmd[5]), float(cmd[4]))
            return mock.Mock(returncode=0, stdout="true", stderr="")
        self.take = True
        self.patches = [mock.patch.object(server.subprocess, "run", side_effect=fake_run),
                        mock.patch.object(server.clock_status, "read_kstars", side_effect=lambda *a, **k: dict(self.client_kstars)),
                        mock.patch.object(server, "_mb_log"),
                        mock.patch.object(server, "_pifinder_role_choice", "client")]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_client_sets_kstars_and_reads_it_back(self):
        r = server._control_host_action_kstars_location({"latitude": 49.4776, "longitude": 8.4508, "elevation": 100, "tz0": 1})
        self.assertTrue(r["success"], r)
        self.assertEqual(self.ran[0][:4], ["qdbus6", "org.kde.kstars", "/KStars", "org.kde.kstars.setGPSLocation"])
        self.assertEqual(self.ran[0][4:], ["8.4508", "49.4776", "100.0", "1.0"])   # D-Bus order: longitude, latitude, elevation, tz0

    def test_kstars_that_does_not_take_it_is_reported(self):
        self.take = False
        r = server._control_host_action_kstars_location({"latitude": 49.4776, "longitude": 8.4508})
        self.assertFalse(r["success"])
        self.assertIn("did not take", r["error"])

    def test_nothing_is_sent_without_kstars_or_with_nonsense(self):
        for body in ({}, {"latitude": 95, "longitude": 8}, {"latitude": "x", "longitude": 8}, {"latitude": 49, "longitude": 8, "tz0": 40}):
            self.assertFalse(server._control_host_action_kstars_location(body)["success"], body)
        self.assertEqual(self.ran, [])
        server.clock_status.read_kstars.side_effect = lambda *a, **k: None
        r = server._control_host_action_kstars_location({"latitude": 49.4776, "longitude": 8.4508})
        self.assertEqual((r["success"], r["code"]), (False, "no_kstars"))
        self.assertEqual(self.ran, [])

    def test_whole_way_host_to_client_over_http(self):
        # The Control Host's side (_clock_fix_client) against the real handler as the client.
        with Client() as c, mock.patch.object(server, "_control_host_pifinder", return_value="127.0.0.1"):
            host_kstars = dict(self.kstars)
            with mock.patch.object(server.clock_status, "read_kstars", side_effect=[host_kstars, dict(self.client_kstars), dict(self.client_kstars)]):
                # first call: the host's own KStars; the client's side then reads before and after
                self.client_kstars["location"] = (47.0, 8.0)
                result = server._clock_fix_client(basic(PASSWORD))
        self.assertEqual([s["ok"] for s in result["steps"]][:2], [True, True], result)

    def test_host_refuses_when_it_is_not_a_control_host(self):
        with mock.patch.object(server, "_control_host_pifinder", return_value=None):
            r = server._clock_fix_client(basic(PASSWORD))
        self.assertFalse(r["success"])
        self.assertEqual(self.ran, [])

    def test_older_client_is_told_to_update(self):
        with mock.patch.object(server, "_control_host_pifinder", return_value="127.0.0.1"), \
                mock.patch.object(server.clock_status, "read_kstars", return_value=dict(self.kstars)), \
                mock.patch.object(server, "_cc_proxy_post", return_value=(None, link.OLD_VERSION, "")):
            r = server._clock_fix_client(basic(PASSWORD))
        self.assertFalse(r["success"])
        self.assertIn("older version", r["steps"][-1]["text"])


class Describe(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(link.classify(None, None)[0], link.UNREACHABLE)
        self.assertEqual(link.classify(401, {})[0], link.PASSWORD)
        self.assertEqual(link.classify(404, {})[0], link.OLD_VERSION)   # a client without the route: its 404 has no code
        self.assertEqual(link.classify(428, {"success": False, "error": "missing client id - reload the page"})[0], link.OLD_VERSION)
        self.assertEqual(link.classify(409, {"success": False, "error": "controlled by another client"})[0], link.OLD_VERSION)
        self.assertEqual(link.classify(409, {"code": link.NOT_CLIENT})[0], link.NOT_CLIENT)
        self.assertEqual(link.classify(200, {"success": True}), (None, ""))
        self.assertEqual(link.classify(200, {"success": False, "error": "x"}), (link.REFUSED, "x"))

    def test_every_problem_has_words_with_the_address(self):
        for problem in (link.UNREACHABLE, link.PASSWORD, link.OLD_VERSION, link.NOT_CLIENT, link.REFUSED):
            self.assertIn("10.0.0.5", link.describe(problem, "10.0.0.5", "why"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
