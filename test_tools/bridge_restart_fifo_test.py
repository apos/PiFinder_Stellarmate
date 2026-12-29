#!/usr/bin/env python3
"""The Mount Bridge is restarted through the FIFO of the indiserver it runs on, not blindly through /tmp/indiFIFO.

    python3 test_tools/bridge_restart_fifo_test.py
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import indi_client  # noqa: E402


class FifoTest(unittest.TestCase):
    def fake_proc(self, parent_cmdline, pid="100", parent="50"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        os.makedirs(os.path.join(tmp.name, pid))
        os.makedirs(os.path.join(tmp.name, parent))
        with open(os.path.join(tmp.name, pid, "status"), "w") as f:
            f.write("Name:\tindi_pifinder_m\nPPid:\t%s\n" % parent)
        with open(os.path.join(tmp.name, parent, "cmdline"), "wb") as f:
            f.write(parent_cmdline)
        return tmp.name

    def test_the_second_server_of_a_mixed_profile(self):
        proc = self.fake_proc(b"indiserver\0-p\x0020001\0-f\0/tmp/indiFIFO_system\0")
        self.assertEqual(indi_client.mount_bridge_fifo_path([100], proc), "/tmp/indiFIFO_system")

    def test_default_without_a_running_bridge_or_server(self):
        self.assertEqual(indi_client.mount_bridge_fifo_path([], "/proc", sibling_pids=[], server_pids=[]), "/tmp/indiFIFO")
        proc = self.fake_proc(b"bash\0-f\0/tmp/other\0")
        self.assertEqual(indi_client.mount_bridge_fifo_path([100], proc, sibling_pids=[], server_pids=[]), "/tmp/indiFIFO")

    def test_no_bridge_running_takes_the_server_of_pifinder_lx200(self):
        """stellarmate-lk 2026-12-05: the Bridge had crashed, /tmp/indiFIFO is the Flatpak server that cannot start it."""
        proc = self.fake_proc(b"indiserver\0-p\x0020001\0-f\0/tmp/indiFIFO_system\0", pid="200")
        self.assertEqual(indi_client.mount_bridge_fifo_path([], proc, sibling_pids=[200]), "/tmp/indiFIFO_system")

    def test_a_running_bridge_wins_over_pifinder_lx200(self):
        proc = self.fake_proc(b"indiserver\0-p\x007624\0-f\0/tmp/indiFIFO\0")
        self.assertEqual(indi_client.mount_bridge_fifo_path([100], proc, sibling_pids=[999]), "/tmp/indiFIFO")

    def servers(self):
        """The two indiservers of a mixed profile: 60 is Flatpak (own file system without the driver), 50 is the system one."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for pid, port, fifo in (("60", "7624", "/tmp/indiFIFO"), ("50", "20001", "/tmp/indiFIFO_system")):
            os.makedirs(os.path.join(tmp.name, pid, "root", "usr", "bin"))
            with open(os.path.join(tmp.name, pid, "cmdline"), "wb") as f:
                f.write(b"\0".join(a.encode() for a in ("indiserver", "-p", port, "-f", fifo)) + b"\0")
        open(os.path.join(tmp.name, "50", "root", "usr", "bin", "indi_pifinder_mount_bridge"), "w").close()
        return tmp.name

    def test_neither_bridge_nor_lx200_takes_the_server_that_has_the_program(self):
        """A Control Host: PiFinder LX200 runs on the PiFinder Client, so nothing here tells the server but its file system."""
        for order in (["60", "50"], ["50", "60"]):
            self.assertEqual(indi_client.mount_bridge_fifo_path([], self.servers(), sibling_pids=[], server_pids=order),
                             "/tmp/indiFIFO_system")

    def test_no_server_has_the_program_or_can_be_read(self):
        self.assertEqual(indi_client.mount_bridge_fifo_path([], self.servers(), sibling_pids=[], server_pids=["60", "999"]),
                         "/tmp/indiFIFO")

    def test_a_restart_without_a_reading_indiserver_fails_at_once(self):
        """A waiting open() would stop the Bridge that the next indiserver has just started."""
        with tempfile.TemporaryDirectory() as tmp:
            fifo = os.path.join(tmp, "indiFIFO")
            with self.assertRaises(OSError):
                indi_client._write_fifo(fifo, "stop x")
            self.assertFalse(os.path.exists(fifo))
            os.mkfifo(fifo)
            with self.assertRaises(OSError):
                indi_client._write_fifo(fifo, "stop x")
            reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
            self.addCleanup(os.close, reader)
            indi_client._write_fifo(fifo, "stop x")
            self.assertEqual(os.read(reader, 100), b"stop x\n")


if __name__ == "__main__":
    unittest.main()
