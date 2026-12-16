#!/usr/bin/env python3
"""A Control host and its PiFinder client do not offer the same INDI device twice.

    python3 test_tools/control_host_client_duplicates_test.py

Why: 2026-12-08, stellarmate-lk (Control host) with smate-pi5 (PiFinder Client). The chain carried "PiFinder Simulator" and
"PiFinder Mount Bridge" twice, and the indiserver of the host stopped answering.
- #817: the host kept its own PiFinder Simulator although the client does the solving.
- The client started a Mount Bridge: a mount remembered from an earlier role made the readiness watchdog "repair" it.

No Web Manager, INDI server or hardware is needed.
"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
sys.path.insert(0, str(REPO / "test_tools"))
import server  # noqa: E402
import webmanager_client as wm  # noqa: E402
from webmanager_remote_entry_test import FakeWebManager  # noqa: E402

LX200, BRIDGE, SIM = wm.PIFINDER_LX200_LABEL, wm.PIFINDER_BRIDGE_LABEL, wm.PIFINDER_SIMULATOR_LABEL
ADDRESS = "192.168.0.105:7624"


class SimulatorFollowsTheAddress(unittest.TestCase):
    """The requests the page sends, through the real handler, against an in-memory Web Manager."""

    def setUp(self):
        self.real_request = wm._request
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(server, "MOUNT_BRIDGE_DESIRED_STATE_FILE", Path(self.tmp.name) / "state.json"),
            mock.patch.object(wm, "server_status", return_value={"running": False, "active_profile": None}),
            mock.patch.object(server, "_mb_log"),
        ]
        for p in self.patches:
            p.start()
        server._profiles_simulator_removed_for_remote[:] = []

    def tearDown(self):
        for p in self.patches:
            p.stop()
        wm._request = self.real_request
        server._profiles_simulator_removed_for_remote[:] = []
        self.tmp.cleanup()

    def profile(self, *a, **kw):
        fw = FakeWebManager(*a, **kw)
        wm._request = fw.request
        return fw

    def post(self, query):
        handler = server.Handler.__new__(server.Handler)
        handler.path = "/api/webmanager/pifinder_drivers?profile=P&" + query
        handler.headers = {}
        sent = []
        handler._require_auth = lambda: True
        handler._require_host = lambda *a, **k: True
        handler._send_json = lambda body, status=200: sent.append((status, body))
        handler.do_POST()
        self.assertEqual(sent, [(200, {"success": True})])

    def use_address(self):
        self.post(f"driver=lx200&action=add_remote&remote={quote(ADDRESS)}")

    def test_entering_the_address_takes_the_local_simulator_out(self):
        fw = self.profile([BRIDGE, SIM, "Telescope Simulator"])
        self.use_address()
        self.assertEqual((sorted(fw.labels), fw.remote), (sorted([BRIDGE, "Telescope Simulator"]), "@" + ADDRESS))

    def test_removing_the_address_brings_it_back(self):
        fw = self.profile([BRIDGE, SIM])
        self.use_address()
        self.post("driver=lx200&action=remove")
        self.assertEqual((sorted(fw.labels), fw.remote), (sorted([BRIDGE, SIM]), ""))

    def test_going_back_to_a_local_pifinder_brings_it_back(self):
        fw = self.profile([BRIDGE, SIM])
        self.use_address()
        self.post("changes=" + quote("lx200|add"))
        self.assertEqual((sorted(fw.labels), fw.remote), (sorted([BRIDGE, LX200, SIM]), ""))

    def test_a_profile_that_never_had_one_does_not_get_one(self):
        fw = self.profile([BRIDGE])
        self.use_address()
        self.post("driver=lx200&action=remove")
        self.assertEqual(fw.labels, [BRIDGE])

    def test_the_memory_survives_a_restart_of_the_control_center(self):
        fw = self.profile([BRIDGE, SIM])
        self.use_address()
        server._profiles_simulator_removed_for_remote[:] = []
        server._load_mount_bridge_desired_state()
        self.assertEqual(server._profiles_simulator_removed_for_remote, ["P"])
        self.post("driver=lx200&action=remove")
        self.assertEqual(sorted(fw.labels), sorted([BRIDGE, SIM]))

    def test_full_simulation_does_not_add_a_second_one(self):
        fw = self.profile([BRIDGE], remote="@" + ADDRESS)
        self.post("driver=simulator&action=add")
        self.assertEqual((fw.labels, fw.remote), ([BRIDGE], "@" + ADDRESS))
        self.assertFalse([c for c in fw.calls if c[0] != "GET"], "nothing written, so no restart is needed")

    def test_an_existing_setup_is_corrected_by_using_the_address_again(self):
        fw = self.profile([BRIDGE, SIM], remote="@" + ADDRESS)
        self.use_address()
        self.assertEqual((fw.labels, fw.remote), ([BRIDGE], "@" + ADDRESS))

    def test_without_a_client_the_simulator_stays_available(self):
        fw = self.profile([BRIDGE])
        self.post("driver=simulator&action=add")
        self.assertEqual(sorted(fw.labels), sorted([BRIDGE, SIM]))


class ClientStartsNoBridge(unittest.TestCase):
    """The readiness watchdog with a mount remembered from an earlier role and no Bridge running."""

    def ticks(self, role):
        started = []
        with mock.patch.multiple(server, _pifinder_role_choice=role, _mb_desired_mount="Telescope Simulator",
                                 _mb_desired_coupling_mode="MODE_GOTO_FORWARD", _maintenance_mode_since=None,
                                 _mb_readiness_consecutive_fails=0, _mb_readiness_gave_up=False,
                                 _mb_readiness_restart_times=[], _guiding_hold_active=False), \
                mock.patch.object(server, "_adopt_external_off"), mock.patch.object(server, "_mb_log"), \
                mock.patch.object(server, "_profile_has_nothing_for_a_bridge", return_value=False), \
                mock.patch.object(server._mb_readiness_retrier, "trigger", side_effect=lambda f: started.append(f)):
            for _ in range(server._MB_READINESS_CONSECUTIVE_FAILS_BEFORE_RESTART + 2):
                server._mount_bridge_readiness_self_heal({"running": False})
        return len(started)

    def test_client(self):
        self.assertEqual(self.ticks("client"), 0)

    def test_host_still_repairs_its_bridge(self):
        self.assertGreater(self.ticks("host"), 0)

    def test_a_device_without_a_stored_role_still_repairs_its_bridge(self):
        self.assertGreater(self.ticks(None), 0)


if __name__ == "__main__":
    unittest.main()
