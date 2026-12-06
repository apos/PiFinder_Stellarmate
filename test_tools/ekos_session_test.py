#!/usr/bin/env python3
"""Reconnecting Ekos after the INDI profile was restarted (gui_installer/ekos_session.py), against a stand-in for qdbus6.

    python3 test_tools/ekos_session_test.py
"""
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import ekos_session  # noqa: E402


class Ekos:
    """Connects `after` status questions after a Start; `failing_starts` Starts lead nowhere."""

    def __init__(self, status=3, after=3, failing_starts=0, running=True):
        self.status, self.after, self.failing_starts, self.running = status, after, failing_starts, running
        self.calls, self.pending = [], None

    def __call__(self, command, **kwargs):
        member = command[-1].rsplit(".", 1)[-1]
        self.calls.append(member)
        if not self.running:
            return subprocess.CompletedProcess(command, 1, "", "no such service")
        if member == "stop":
            self.status, self.pending = 0, None
        elif member == "start":
            if self.failing_starts:
                self.failing_starts -= 1
                self.status = 3
            else:
                self.status, self.pending = 1, self.after
        elif member == "indiStatus" and self.pending is not None:
            self.pending -= 1
            if self.pending <= 0:
                self.status, self.pending = 2, None
        return subprocess.CompletedProcess(command, 0, "%d\n" % self.status if member == "indiStatus" else "", "")


def reconnect(ekos):
    return ekos_session.reconnect(run=ekos, sleep=lambda seconds: None)


class EkosSession(unittest.TestCase):
    def test_status(self):
        self.assertEqual(ekos_session.indi_status(Ekos(status=2)), 2)
        self.assertIsNone(ekos_session.indi_status(Ekos(running=False)))

    def test_stop_then_start_then_connected(self):
        ekos = Ekos()
        self.assertEqual(reconnect(ekos), (True, "Ekos is connected to INDI again"))
        self.assertEqual(ekos.calls[:2], ["stop", "start"])
        self.assertEqual(ekos.calls.count("start"), 1)

    def test_a_second_try(self):
        ekos = Ekos(failing_starts=1)
        self.assertTrue(reconnect(ekos)[0])
        self.assertEqual(ekos.calls.count("start"), 2)

    def test_gives_up_and_says_so(self):
        ekos = Ekos(failing_starts=9)
        self.assertEqual(reconnect(ekos), (False, "Ekos did not connect again"))
        self.assertEqual(ekos.calls.count("start"), ekos_session.ATTEMPTS)

    def test_no_kstars(self):
        ekos = Ekos(running=False)
        self.assertEqual(reconnect(ekos), (False, "KStars does not answer"))
        self.assertEqual(ekos.calls, ["stop"])


class SetupScripts(unittest.TestCase):
    """Both scripts that restart the profile ask before and reconnect after."""

    def test_ask_before_reconnect_after(self):
        root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "bin")
        for script in ("build_and_install_indi_drivers.sh", "build_indi_onstep_fix.sh"):
            with open(os.path.join(root, script), encoding="utf-8") as f:
                text = f.read()
            asked, stopped = text.find("ekos_session_was_connected && "), text.find("api/server/stop")
            # since 3.4.2 the start goes through restore_webmanager_profile (bin/functions.sh)
            started, again = text.find("restore_webmanager_profile "), text.find("reconnect_ekos_session")
            self.assertTrue(0 <= asked < stopped < started < again, script)


if __name__ == "__main__":
    unittest.main()
