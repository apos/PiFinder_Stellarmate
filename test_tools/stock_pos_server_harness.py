#!/usr/bin/env python3
"""Runs PiFinder's own, unmodified pos_server.py (the LX200 server of the stock PiFinder, port 4030) with a made-up solution.

    <PiFinder venv python> stock_pos_server_harness.py <dir with python/PiFinder of the stock release> nosolve|solved|nopointing <port>

Used by stock_pos_server_test.py. Nothing of PiFinder is patched: only the solution it is asked for is made up.
  nosolve    the PiFinder has no solve                      (shared_state.solution() is None)
  solved     a solve: J2000 RA 122.5384 deg (8.1692 h), Dec +51.0469 deg
  nopointing a solve object whose coordinates are None      (the rare branch that answers 00:00:00 / +00*00'00)
"""
import datetime
import multiprocessing
import sys
import types

stock, state, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
sys.path.insert(0, stock + "/python")
from PiFinder import pos_server  # noqa: E402


class Solution:
    def __init__(self, ra, dec):
        self.pointing = types.SimpleNamespace(aligned=types.SimpleNamespace(estimate=types.SimpleNamespace(RA=ra, Dec=dec)))

    def has_pointing(self):
        return True


class Shared:
    def solution(self):
        return {"nosolve": None, "solved": Solution(122.5384, 51.0469), "nopointing": Solution(None, None)}[state]

    def datetime(self):
        return datetime.datetime.now(datetime.timezone.utc)

    def location(self):
        return None


def listen_on_test_port():
    """pos_server.py binds port 4030, where a running PiFinder may sit: the same socket set-up on the test's port. Nothing else changes."""
    import socket
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_socket.bind(("127.0.0.1", port))
    server_socket.listen(1)
    return server_socket


if __name__ == "__main__":
    pos_server.setup_server_socket = listen_on_test_port
    pos_server.MultiprocLogging = types.SimpleNamespace(configurer=lambda queue: None)   # PiFinder's log set-up needs its own config file
    pos_server.run_server(Shared(), multiprocessing.Queue(), multiprocessing.Queue())
