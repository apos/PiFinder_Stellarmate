#!/usr/bin/env python3
"""#909: the remote PiFinder driver counts as there while indiserver holds a connection to the client.

    python3 test_tools/remote_connection_test.py

The property read that was used before missed a connected client's driver more often than not, and it was started again each time.
"""
import os
import socket
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


def ss(*lines):
    return mock.patch.object(server.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout="\n".join(lines)))


def line(peer, process):
    return '0      0      192.0.2.1:40000   %s   users:(("%s",pid=1,fd=9))' % (peer, process)


class RemoteConnectionTest(unittest.TestCase):
    def test_indiserver_is_connected(self):
        with ss(line("192.0.2.7:7624", "indiserver")):
            self.assertTrue(server._indiserver_connected_to("192.0.2.7", 7624))

    def test_a_connection_of_someone_else_does_not_count(self):
        with ss(line("192.0.2.7:7624", "python3")):
            self.assertFalse(server._indiserver_connected_to("192.0.2.7", 7624))

    def test_another_client_or_port_does_not_count(self):
        with ss(line("192.0.2.8:7624", "indiserver"), line("192.0.2.7:8080", "indiserver")):
            self.assertFalse(server._indiserver_connected_to("192.0.2.7", 7624))

    def test_when_it_cannot_be_told_nothing_is_started(self):
        with mock.patch.object(server.subprocess, "run", side_effect=OSError("no ss")):
            self.assertTrue(server._indiserver_connected_to("192.0.2.7", 7624))
        with mock.patch.object(server.socket, "getaddrinfo", side_effect=socket.gaierror("unknown")):
            self.assertTrue(server._indiserver_connected_to("pifinder.invalid", 7624))


if __name__ == "__main__":
    unittest.main()
