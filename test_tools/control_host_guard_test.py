#!/usr/bin/env python3
"""Control host guard (#834): when it lets go of a PiFinder that became a PiFinder host, and when it must not. Offline."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import control_host_guard as g  # noqa: E402

PF = "192.0.2.5"


class Fake:
    """A Control host with the PiFinder at PF connected."""

    def __init__(self, fifo):
        self.role_choice, self.peer, self.configured, self.fifo = None, "client", PF, fifo
        self.linked, self.bridge, self.ekos = True, True, True
        self.sent, self.connects = [], 0
        self.guard = g.Guard(
            role_choice=lambda: self.role_choice, bridge_host=lambda: self.configured if self.bridge else None,
            peer_role=lambda host: self.peer, bridge_fifo=lambda: fifo, bridge_running=lambda: self.bridge,
            ekos_connected=lambda: self.ekos, ekos_connect=self.connect, save=lambda: None, log=lambda line: None,
            links=self.links, send=self.send, is_local=lambda host: host == "127.0.0.1", sleep=lambda s: None)

    def links(self):
        return ([{"host": PF, "port": 7624, "fifo": self.fifo}] if self.linked else []), []

    def send(self, fifo, command):
        self.sent.append(command)
        if "Mount Bridge" in command:
            self.bridge = command.startswith("start")
        else:
            self.linked = command.startswith("start")
            self.ekos = False if command.startswith("stop") else self.ekos

    def connect(self):
        self.connects += 1
        self.ekos = True


class GuardTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile()
        self.fake = Fake(self.tmp.name)

    def tearDown(self):
        self.tmp.close()

    def test_nothing_happens_while_the_pifinder_is_a_client_or_unreachable_or_says_nothing(self):
        for answer in ("client", None, ""):
            self.fake.peer = answer
            self.fake.guard.tick()
        self.assertEqual(self.fake.sent, [])

    def test_a_device_with_its_own_pifinder_is_never_touched(self):
        self.fake.peer = "host"
        for mine in ("host", "client"):
            self.fake.role_choice = mine
            self.fake.guard.tick()
        self.assertEqual(self.fake.sent, [])

    def test_a_pifinder_on_this_computer_is_never_touched(self):
        self.fake.peer, self.fake.linked, self.fake.configured = "host", False, "127.0.0.1"
        self.fake.guard.tick()
        self.assertEqual(self.fake.sent, [])

    def test_pifinder_becomes_host_and_client_again(self):
        self.fake.peer = "host"
        self.fake.guard.tick()
        self.assertEqual(self.fake.sent, ["stop " + g.BRIDGE_DRIVER, f'stop "@{PF}:7624"'])
        self.assertTrue(self.fake.guard.active())
        self.assertEqual(self.fake.connects, 1, "Ekos was connected and is again")
        self.fake.guard.tick()
        self.assertEqual(len(self.fake.sent), 2, "nothing more while it stays a host")
        self.fake.peer = None   # it restarts
        self.fake.guard.tick()
        self.assertTrue(self.fake.guard.active())
        self.fake.peer, self.fake.sent = "client", []
        self.fake.guard.tick()
        self.assertEqual(self.fake.sent, [f'start "@{PF}:7624"', "start " + g.BRIDGE_DRIVER])
        self.assertFalse(self.fake.guard.active())

    def test_ekos_restart_brings_link_and_bridge_back_and_both_are_taken_away_again(self):
        self.fake.peer = "host"
        self.fake.guard.tick()
        self.fake.linked, self.fake.bridge, self.fake.sent = True, True, []
        self.fake.guard.tick()
        self.assertEqual(self.fake.sent, ["stop " + g.BRIDGE_DRIVER, f'stop "@{PF}:7624"'])

    def test_without_a_connection_only_the_bridge_is_stopped(self):
        self.fake.peer, self.fake.linked = "host", False
        self.fake.guard.tick()
        self.assertEqual(self.fake.sent, ["stop " + g.BRIDGE_DRIVER])
        self.fake.peer, self.fake.sent = "client", []
        self.fake.guard.tick()
        self.assertEqual(self.fake.sent, ["start " + g.BRIDGE_DRIVER])

    def test_another_pifinder_address_ends_the_hold(self):
        self.fake.peer = "host"
        self.fake.guard.tick()
        self.fake.bridge, self.fake.configured = True, "192.0.2.9"
        self.fake.guard.tick()
        self.assertFalse(self.fake.guard.active())


class LinksTest(unittest.TestCase):
    SS = ('0 0 192.0.2.1:42098 192.0.2.5:7624 users:(("indiserver",pid=10,fd=9))\n'
          '0 0 192.0.2.1:7624 192.0.2.7:55000 users:(("indiserver",pid=10,fd=10))\n'
          '0 0 [::ffff:192.0.2.1]:7624 [::ffff:192.0.2.8]:55001 users:(("indiserver",pid=10,fd=11))\n'
          '0 0 192.0.2.1:50000 192.0.2.5:7624 users:(("kstars",pid=11,fd=3))\n')

    def test_outgoing_and_incoming_connections_of_indiserver(self):
        out, inc = g.parse_links(self.SS, server_args=lambda pid: {"port": 7624, "fifo": "/tmp/f"})
        self.assertEqual(out, [{"host": "192.0.2.5", "port": 7624, "fifo": "/tmp/f"}])
        self.assertEqual([c["host"] for c in inc], ["192.0.2.7", "192.0.2.8"])

    def test_is_local(self):
        self.assertTrue(g.is_local("127.0.0.1"))
        self.assertFalse(g.is_local("192.0.2.5"))


if __name__ == "__main__":
    unittest.main()
