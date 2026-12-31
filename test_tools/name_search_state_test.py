#!/usr/bin/env python3
"""Reading PiFinder's screen state for the name field (#883): login once, again after a restart, and not over and over when
the password is refused. Offline: the functions are taken from gui_installer/server.py, PiFinder is replaced.

    python3 test_tools/name_search_state_test.py
"""
import ast
import io
import json
import os
import threading
import time
import unittest

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer", "server.py")
WANT = {"_pifinder_ui_state", "_UI_STATE_LOGIN_RETRY", "_ui_state_login_refused"}


def load(login):
    tree = ast.parse(open(SRC, encoding="utf-8").read())
    name = lambda n: getattr(n, "name", None) or getattr(getattr(n, "target", None) or (getattr(n, "targets", None) or [None])[0], "id", None)
    ns = {"json": json, "time": time, "_ALLOWED_PIFINDER_PORTS": {"8080"}, "_pifinder_key_openers": {},
          "_pifinder_key_openers_lock": threading.Lock(), "_pifinder_login": login}
    exec(compile(ast.Module(body=[n for n in tree.body if name(n) in WANT], type_ignores=[]), "server.py", "exec"), ns)
    return ns


class Answer(io.BytesIO):
    def __init__(self, url, body):
        super().__init__(body)
        self.url = url


class Opener:
    def __init__(self, expired=False):
        self.expired = expired

    def open(self, url, timeout):
        return Answer("http://x/login?next=y" if self.expired else url, b"<html>" if self.expired else b'{"ui_type": "UITextEntry"}')


class State(unittest.TestCase):
    def test_logs_in_once(self):
        logins = []
        ns = load(lambda port, host: logins.append(1) or Opener())
        for _ in range(5):
            self.assertEqual(ns["_pifinder_ui_state"]("8080", "h")["ui_type"], "UITextEntry")
        self.assertEqual(len(logins), 1)

    def test_logs_in_again_when_the_session_is_gone(self):
        ns = load(lambda port, host: Opener())
        ns["_pifinder_key_openers"][("h", "8080")] = Opener(expired=True)
        self.assertEqual(ns["_pifinder_ui_state"]("8080", "h")["ui_type"], "UITextEntry")

    def test_a_refused_password_is_not_tried_every_few_seconds(self):
        logins = []
        ns = load(lambda port, host: logins.append(1))  # returns None: refused
        for _ in range(20):
            self.assertIsNone(ns["_pifinder_ui_state"]("8080", "h"))
        self.assertEqual(len(logins), 1)
        ns["_ui_state_login_refused"][("h", "8080")] = time.monotonic() - 1
        ns["_pifinder_ui_state"]("8080", "h")
        self.assertEqual(len(logins), 2, "tried again after the pause")

    def test_other_ports_are_not_asked(self):
        ns = load(lambda port, host: self.fail("no login"))
        self.assertIsNone(ns["_pifinder_ui_state"]("22", "h"))


if __name__ == "__main__":
    unittest.main()
