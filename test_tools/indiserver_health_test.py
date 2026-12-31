#!/usr/bin/env python3
"""Hung indiserver detection (#834). Offline, against stand-in servers on this computer.

    python3 test_tools/indiserver_health_test.py
"""
import os
import socket
import sys
import threading
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import indiserver_health as h  # noqa: E402


class Probe(unittest.TestCase):
    def server(self, answer):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        if answer:
            def serve():
                conn = listener.accept()[0]
                conn.recv(100)
                conn.sendall(b"<defTextVector/>")
                conn.close()
            threading.Thread(target=serve, daemon=True).start()
        return listener.getsockname()[1]

    def test_answering(self):
        self.assertEqual(h.probe("127.0.0.1", self.server(True), timeout=1), "ok")

    def test_asks_the_server_only_not_its_drivers(self):
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)
        asked = []

        def serve():
            conn = listener.accept()[0]
            asked.append(conn.recv(200))
            conn.sendall(b'<pingReply uid="pfsm-health"/>\n')
            conn.close()
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        self.assertEqual(h.probe("127.0.0.1", listener.getsockname()[1], timeout=1), "ok")
        thread.join(1)
        self.assertEqual(asked, [b'<pingRequest uid="pfsm-health"/>\n'])

    def test_accepts_but_says_nothing(self):
        self.assertEqual(h.probe("127.0.0.1", self.server(False), timeout=0.3), "silent")

    def test_nothing_there(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertEqual(h.probe("127.0.0.1", port, timeout=0.3), "down")


class NoNewConnections(unittest.TestCase):
    """The connect itself times out: a hung server, unless its computer is off."""

    def answer(self, up):
        def connect(address, timeout):
            raise socket.timeout()
        return h.probe("192.0.2.5", 7624, machine_is_up=lambda host: up, connect=connect)

    def test_hung_when_the_computer_answers_else_down(self):
        self.assertEqual(self.answer(True), "silent")
        self.assertEqual(self.answer(False), "down")


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.answer, self.servers, self.lines = "silent", [("local", "127.0.0.1", 7624)], []
        self.monitor = h.Monitor(lambda: self.servers, self.lines.append, probe=lambda host, port: self.answer)

    def check(self, times):
        for _ in range(times):
            self.monitor.check()

    def test_hung_only_after_several_silent_checks_in_a_row(self):
        self.check(2)
        self.assertEqual(self.monitor.hung(), [])
        self.answer = "ok"
        self.check(1)
        self.answer = "silent"
        self.check(2)
        self.assertEqual(self.monitor.hung(), [])
        self.check(1)
        self.assertEqual(self.monitor.hung(), [{"where": "local", "host": "127.0.0.1", "port": 7624}])
        self.check(5)
        self.assertEqual(len(self.lines), 1, "said once")

    def test_a_stopped_server_is_not_hung(self):
        self.answer = "down"
        self.check(10)
        self.assertEqual(self.monitor.hung(), [])

    def test_recovery_and_a_server_that_is_no_longer_watched(self):
        self.check(3)
        self.answer = "ok"
        self.check(1)
        self.assertEqual(self.monitor.hung(), [])
        self.answer = "silent"
        self.check(3)
        self.servers = []
        self.check(1)
        self.assertEqual(self.monitor.hung(), [])


if __name__ == "__main__":
    unittest.main()
