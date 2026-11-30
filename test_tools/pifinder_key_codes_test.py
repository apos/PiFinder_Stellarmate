#!/usr/bin/env python3
"""Which keys the Control Center passes on to PiFinder's /key_callback (gui_installer/server.py, _ALLOWED_PIFINDER_KEY_CODES).

The number field next to the Quick keys (2026-11-30) sends the digits 0-9; everything else stays as it was. Touches no network:
a refused key returns before any request is built.

    python3 test_tools/pifinder_key_codes_test.py
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


class PifinderKeyCodes(unittest.TestCase):
    def test_the_ten_digits_pass(self):
        for digit in "0123456789":
            self.assertIn(digit, server._ALLOWED_PIFINDER_KEY_CODES)

    def test_the_quick_keys_still_pass(self):
        for code in ("LEFT", "UP", "DOWN", "RIGHT", "SQUARE", "PLUS", "MINUS", "LNG_SQUARE"):
            self.assertIn(code, server._ALLOWED_PIFINDER_KEY_CODES)

    def test_no_number_strings_or_long_digits(self):
        # PiFinder would turn these into int() and either fail (LNG_3) or press a key that does not exist (31)
        for code in ("31", "10", "-1", "LNG_3", " 3", "3 ", "", "LNG_PLUS"):
            self.assertNotIn(code, server._ALLOWED_PIFINDER_KEY_CODES)

    def test_a_refused_key_sends_nothing(self):
        with mock.patch.object(server, "_pifinder_login") as login, mock.patch.object(server.urllib.request, "urlopen") as urlopen:
            self.assertFalse(server._pifinder_send_key("80", "31", "127.0.0.1"))
            self.assertFalse(server._pifinder_send_key("80", "LNG_3", "127.0.0.1"))
            login.assert_not_called()
            urlopen.assert_not_called()

    def test_a_digit_is_sent_as_its_button(self):
        opener = mock.MagicMock()
        reply = mock.MagicMock(status=200, url="http://127.0.0.1:80/key_callback")
        opener.open.return_value.__enter__.return_value = reply
        server._pifinder_key_openers.clear()
        with mock.patch.object(server, "_pifinder_login", return_value=opener):
            self.assertTrue(server._pifinder_send_key("80", "3", "127.0.0.1"))
        request = opener.open.call_args[0][0]
        self.assertEqual(request.full_url, "http://127.0.0.1:80/key_callback")
        self.assertEqual(request.data, b'{"button": "3"}')
        server._pifinder_key_openers.clear()


if __name__ == "__main__":
    unittest.main()
