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
