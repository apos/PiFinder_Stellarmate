#!/usr/bin/env python3
"""The Control host's remote entry for the PiFinder LX200 is written as "@host:port" and read in both forms.

    python3 test_tools/webmanager_remote_entry_test.py

Why: 2026-12-08, Control-host test on stellarmate-lk (Web Manager 2.4.3) and stellarmate-vm (2.4.2). The driver watcher of the
Web Manager knows a remote entry only as "@host:port". "PiFinder LX200@host:port" (written since 2026-07-28) it takes for a local
driver, finds no process, restarts it three times and gives up; every restart opens another connection to the client until the
indiserver of the host hangs. With "@host:port" the entry runs stably (VM, 90 s: 0 restarts, 1 connection; with the label: 3
restarts, 4 connections).

An in-memory Web Manager plays the profile API (labels, the remote field, profile delete and create).
"""
import json
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
import webmanager_client as wm  # noqa: E402

LX200, BRIDGE, SIM = wm.PIFINDER_LX200_LABEL, wm.PIFINDER_BRIDGE_LABEL, wm.PIFINDER_SIMULATOR_LABEL


class FakeWebManager:
    """labels_include_remote: the Web Manager of July 2026 listed remote entries among the labels too (see get_remote_drivers());
    the one of December 2026 (2.4.2, 2.4.3) does not."""

    def __init__(self, labels, remote="", labels_include_remote=False):
        self.labels, self.remote, self.labels_include_remote = list(labels), remote, labels_include_remote
        self.calls = []

    def request(self, method, path, host, port, timeout, body=None):
        self.calls.append((method, path))
        if method == "GET" and path.endswith("/labels"):
            shown = list(self.labels)
            if self.labels_include_remote:
                shown += [s.split("@", 1)[0] for s in self.remote.split(",") if s and s.split("@", 1)[0]]
            return [{"label": label} for label in shown]
        if method == "GET" and path.endswith("/remote"):
            return self.remote
        if method == "GET" and path == "/api/profiles/":
            return [{"name": "P", "port": 7624, "autostart": True, "autoconnect": True, "driver_source": "system"}]
        if method == "POST" and path.endswith("/drivers"):
            self.labels = [d["label"] for d in body if "label" in d]
            self.remote = ",".join(d["remote"] for d in body if "remote" in d)
            return None
        if method == "DELETE":
            self.labels, self.remote = [], ""
            return None
        return None  # profile create / meta update


class RemoteEntryTest(unittest.TestCase):
    def setUp(self):
        self.real_request = wm._request

    def tearDown(self):
        wm._request = self.real_request

    def fake(self, *a, **kw):
        fw = FakeWebManager(*a, **kw)
        wm._request = fw.request
        return fw

    def test_remote_is_written_as_bare_host_port(self):
        fw = self.fake([BRIDGE, "Telescope Simulator"])
        wm.set_pifinder_lx200_state("P", "remote", remote="192.168.0.105:7624")
        self.assertEqual(fw.remote, "@192.168.0.105:7624")
        self.assertEqual(sorted(fw.labels), sorted([BRIDGE, "Telescope Simulator"]), "the other drivers stay")

    def test_status_reads_the_new_form(self):
        self.fake([BRIDGE], remote="@192.168.0.105:7624")
        st = wm.pifinder_driver_status("P")
        self.assertEqual((st["has_lx200"], st["lx200_remote"], st["has_bridge"]), (True, "192.168.0.105:7624", True))

    def test_status_still_reads_the_old_form(self):
        self.fake([BRIDGE], remote=f"{LX200}@192.168.0.105:7624")
        st = wm.pifinder_driver_status("P")
        self.assertEqual((st["has_lx200"], st["lx200_remote"]), (True, "192.168.0.105:7624"))

    def test_old_form_is_replaced_by_the_new_one_when_saved_again(self):
        fw = self.fake([BRIDGE], remote=f"{LX200}@192.168.0.105:7624")
        wm.set_pifinder_lx200_state("P", "remote", remote="192.168.0.106:7624")
        self.assertEqual(fw.remote, "@192.168.0.106:7624", "one PiFinder entry, the new form, the new target")

    def test_old_web_manager_listing_the_remote_among_labels_is_not_taken_for_a_local_driver(self):
        fw = self.fake([BRIDGE], remote=f"{LX200}@192.168.0.105:7624", labels_include_remote=True)
        wm.set_pifinder_lx200_state("P", "remote", remote="192.168.0.105:7624")
        self.assertEqual(fw.labels, [BRIDGE], "no local PiFinder LX200 next to the remote one")
        self.assertEqual(fw.remote, "@192.168.0.105:7624")

    def test_local_replaces_remote_and_absent_clears_it(self):
        fw = self.fake([BRIDGE], remote="@192.168.0.105:7624")
        wm.set_pifinder_lx200_state("P", "local")
        self.assertEqual((sorted(fw.labels), fw.remote), (sorted([BRIDGE, LX200]), ""))
        wm.set_pifinder_lx200_state("P", "remote", remote="10.0.0.2:7624")
        wm.set_pifinder_lx200_state("P", "absent")
        self.assertEqual((fw.labels, fw.remote), ([BRIDGE], ""))

    def test_a_remote_entry_of_another_driver_stays(self):
        fw = self.fake([BRIDGE], remote="OnStep@10.0.0.9:7624")
        wm.set_pifinder_lx200_state("P", "remote", remote="192.168.0.105:7624")
        self.assertEqual(sorted(fw.remote.split(",")), ["@192.168.0.105:7624", "OnStep@10.0.0.9:7624"])
        st = wm.pifinder_driver_status("P")
        self.assertEqual(st["lx200_remote"], "192.168.0.105:7624", "the other driver's entry is not the PiFinder's")

    def test_adding_a_driver_keeps_the_remote_entry(self):
        fw = self.fake([], remote="@192.168.0.105:7624")
        wm.set_pifinder_bridge("P", True)
        self.assertEqual((fw.labels, fw.remote), ([BRIDGE], "@192.168.0.105:7624"))

    def test_no_remote_entry_means_local_or_absent(self):
        self.fake([LX200, BRIDGE])
        self.assertEqual(wm.pifinder_driver_status("P")["lx200_remote"], None)
        self.fake([BRIDGE])
        st = wm.pifinder_driver_status("P")
        self.assertEqual((st["has_lx200"], st["lx200_remote"]), (False, None))

    def test_helpers(self):
        self.assertTrue(wm.is_pifinder_remote_spec("@h:7624") and wm.is_pifinder_remote_spec(f"{LX200}@h:7624"))
        self.assertFalse(wm.is_pifinder_remote_spec("OnStep@h:7624"))
        self.assertEqual((wm.pifinder_remote_target("@h:7624"), wm.pifinder_remote_target(f"{LX200}@h:7624")), ("h:7624", "h:7624"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
