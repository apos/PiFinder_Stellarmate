#!/usr/bin/env python3
"""The Control Center remembers a successful password check for a short time instead of running PAM (unix_chkpwd) for every
request (gui_installer/server.py, _require_auth and _auth_cache_*; 2026-11-30). PAM is replaced by a stand-in; nothing is sent.

    python3 test_tools/cc_auth_cache_test.py
"""
import base64
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402

RIGHT = "right-password"


def handler(password, ip="192.168.64.1"):
    h = server.Handler.__new__(server.Handler)
    h.headers = {"Authorization": "Basic " + base64.b64encode(f"stellarmate:{password}".encode()).decode()} if password is not None else {}
    h.client_address = (ip, 50000)
    h.sent_401 = 0

    def send_401():
        h.sent_401 += 1
    h._send_401 = send_401
    return h


class AuthCache(unittest.TestCase):
    def setUp(self):
        server._auth_cache.clear()
        server._auth_failures.clear()
        self.clock = [1000.0]
        self.pam = mock.patch.object(server.pam_auth, "verify_password", side_effect=lambda user, pw: pw == RIGHT)
        self.time = mock.patch.object(server.time, "monotonic", side_effect=lambda: self.clock[0])
        self.verify = self.pam.start()
        self.time.start()

    def tearDown(self):
        self.pam.stop()
        self.time.stop()
        server._auth_cache.clear()
        server._auth_failures.clear()

    def test_the_right_password_runs_pam_once_then_comes_from_memory(self):
        for _ in range(20):
            self.assertTrue(handler(RIGHT)._require_auth())
        self.assertEqual(self.verify.call_count, 1)

    def test_after_the_time_pam_is_asked_again(self):
        self.assertTrue(handler(RIGHT)._require_auth())
        self.clock[0] += server._AUTH_CACHE_SEC - 1
        self.assertTrue(handler(RIGHT)._require_auth())
        self.assertEqual(self.verify.call_count, 1)
        self.clock[0] += 2
        self.assertTrue(handler(RIGHT)._require_auth())
        self.assertEqual(self.verify.call_count, 2)

    def test_a_wrong_password_always_goes_to_pam_and_is_never_remembered(self):
        self.assertTrue(handler(RIGHT)._require_auth())
        for n in range(3):
            h = handler("wrong")
            self.assertFalse(h._require_auth())
            self.assertEqual(h.sent_401, 1)
        self.assertEqual(self.verify.call_count, 4)
        self.assertEqual(len(server._auth_cache), 1)

    def test_no_password_no_pam(self):
        h = handler(None)
        self.assertFalse(h._require_auth())
        self.assertEqual((h.sent_401, self.verify.call_count), (1, 0))

    def test_the_lockout_still_comes_first(self):
        self.assertTrue(handler(RIGHT, ip="10.0.0.9")._require_auth())
        for _ in range(server._AUTH_LOCKOUT_THRESHOLD):
            handler("wrong", ip="10.0.0.9")._require_auth()
        calls = self.verify.call_count
        self.assertFalse(handler(RIGHT, ip="10.0.0.9")._require_auth())
        self.assertEqual(self.verify.call_count, calls)

    def test_wrong_requests_in_between_do_not_lock_out_the_remembered_password(self):
        self.assertTrue(handler(RIGHT)._require_auth())
        for _ in range(server._AUTH_LOCKOUT_THRESHOLD * 3):
            self.clock[0] += 2
            self.assertFalse(handler("wrong")._require_auth())
            self.assertTrue(handler(RIGHT)._require_auth())

    def test_the_password_itself_is_not_kept(self):
        self.assertTrue(handler(RIGHT)._require_auth())
        (digest,) = server._auth_cache.keys()
        self.assertNotIn(RIGHT.encode(), digest)
        self.assertEqual(len(digest), 32)
        self.assertNotEqual(digest, server._auth_cache_digest("stellarmate", "other"))

    def test_the_memory_stays_small(self):
        with mock.patch.object(server.pam_auth, "verify_password", return_value=True):
            for n in range(server._AUTH_CACHE_MAX * 3):
                self.assertTrue(handler(f"pw{n}")._require_auth())
        self.assertLessEqual(len(server._auth_cache), server._AUTH_CACHE_MAX)


if __name__ == "__main__":
    unittest.main()
