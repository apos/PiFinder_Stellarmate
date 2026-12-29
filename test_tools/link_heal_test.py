#!/usr/bin/env python3
"""When the Control Center repairs Ekos or the remote driver on its own (gui_installer/link_heal.py, #891, #892).

    python3 test_tools/link_heal_test.py
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import link_heal  # noqa: E402


def run(heal, states, step=5):
    """The seconds at which the heal acts; states: (seconds, arguments of tick without "now")."""
    acted, now = [], 0
    for seconds, args in states:
        for _ in range(seconds // step):
            if heal.tick(*args, now):
                acted.append(now)
            now += step
    return acted


OK = (2, 2, True, False)


class Ekos(unittest.TestCase):
    def test_error_after_a_connected_session_is_repaired(self):
        self.assertEqual(run(link_heal.EkosHeal(), [(10, OK), (60, (3, 0, True, False))]), [40])

    def test_idle_with_a_stale_indi_status_is_repaired(self):
        self.assertEqual(len(run(link_heal.EkosHeal(), [(10, OK), (60, (0, 2, True, False))])), 1)

    def test_idle_after_the_server_ended_itself_is_repaired_once_it_is_back(self):
        states = [(10, OK), (10, (0, 0, False, True)), (60, (0, 0, True, False))]
        self.assertEqual(len(run(link_heal.EkosHeal(), states)), 1)

    def test_nothing_without_an_earlier_connection(self):
        self.assertEqual(run(link_heal.EkosHeal(), [(300, (3, 0, True, False))]), [])

    def test_stop_by_the_user_is_respected(self):
        self.assertEqual(run(link_heal.EkosHeal(), [(10, OK), (10, (0, 0, True, False)), (300, (3, 0, True, False))]), [])

    def test_nothing_while_the_server_does_not_answer(self):
        self.assertEqual(run(link_heal.EkosHeal(), [(10, OK), (300, (3, 0, False, False))]), [])

    def test_a_short_error_is_left_alone(self):
        self.assertEqual(run(link_heal.EkosHeal(), [(10, OK), (25, (3, 0, True, False)), (10, OK)]), [])

    def test_gives_up_after_three_attempts_and_starts_over_when_healthy(self):
        heal = link_heal.EkosHeal()
        self.assertEqual(len(run(heal, [(10, OK), (900, (3, 0, True, False))])), 3)
        self.assertEqual(len(run(heal, [(10, OK), (60, (3, 0, True, False))])), 1)


class Remote(unittest.TestCase):
    def test_client_back_without_the_driver(self):
        self.assertEqual(len(run(link_heal.RemoteHeal(), [(60, (True, False, True, True))])), 1)

    def test_nothing_while_the_client_does_not_answer_or_without_a_remote_entry(self):
        for args in ((True, False, False, True), (False, False, True, True), (True, False, True, False), (True, True, True, True)):
            self.assertEqual(run(link_heal.RemoteHeal(), [(300, args)]), [], args)


if __name__ == "__main__":
    unittest.main()
