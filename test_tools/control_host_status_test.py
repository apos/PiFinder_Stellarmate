#!/usr/bin/env python3
"""#834 step 7: one status answer from the PiFinder Client's Control Center for the Control Host.

    python3 test_tools/control_host_status_test.py

Client side: the action "status" says mode and the port its PiFinder really answers on (8080, 80 or Fake Mode 8081), location,
solve and position. Control Host side: /api/client_status only on a Control Host; the clock check takes the client's answer
instead of probing ports; without an answer (PiFinder Host, Client alone, older client) the old probing stays exactly as it was.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402

STATUS = {"solve_state": True, "camera_type": "imx296", "fake_solve_active": False,
          "location": {"lat": 49.4, "lon": 8.6, "lock": True},
          "solution": {"RA": 1.5, "Dec": 89.8, "Alt": 49.4, "Az": 0.1, "last_solve_success": 1.0, "solve_source": "CAM"},
          "datetime": {"utc": "2026-12-17T21:17:22+00:00"}}
SNAPSHOT = {"mode": "fake", "transitioning": False, "error": None, "real_service_state": "inactive"}



class ClientSide(unittest.TestCase):
    def run_action(self, ports_up):
        def snapshot(ports=(), host="127.0.0.1"):
            return STATUS if any(p in ports_up for p in ports) else None
        with mock.patch.object(server, "_current_pifinder_mode_snapshot", return_value=SNAPSHOT), \
                mock.patch.object(server, "_pifinder_status_snapshot", side_effect=snapshot), \
                mock.patch.object(server, "_pifinder_role_choice", "client"):
            return server._control_host_action_status({})

    def test_it_is_a_listed_action(self):
        self.assertIn("status", server._CONTROL_HOST_ACTIONS)

    def test_fake_mode_answers_on_8081(self):
        a = self.run_action({"8081"})
        self.assertEqual((a["success"], a["reachable"], a["port"], a["mode"], a["role"]), (True, True, "8081", "fake", "client"))
        self.assertEqual(a["location"], {"lat": 49.4, "lon": 8.6, "lock": True})
        self.assertEqual(a["position"]["alt"], 49.4)
        self.assertEqual(a["solve"]["source"], "CAM")

    def test_the_first_port_that_answers_wins(self):
        self.assertEqual(self.run_action({"8080", "8081"})["port"], "8080")
        self.assertEqual(self.run_action({"80"})["port"], "80")

    def test_nothing_answers(self):
        a = self.run_action(set())
        self.assertEqual((a["success"], a["reachable"], a["port"]), (True, False, None))


class ControlHostSide(unittest.TestCase):
    def client_answer(self, port="8081"):
        return {"success": True, "reachable": True, "port": port, "location": {"lat": 49.4, "lon": 8.6, "lock": True},
                "utc": "2026-12-17T21:17:22+00:00"}, None, ""

    def test_clock_check_uses_the_client_status(self):
        with mock.patch.object(server, "_clock_is_local", return_value=False), \
                mock.patch.object(server, "_control_host_pifinder", return_value="192.168.0.105"), \
                mock.patch.object(server, "_cc_proxy_post", return_value=self.client_answer("8081")) as post, \
                mock.patch.object(server, "_pifinder_status_snapshot") as probe:
            inputs = server._clock_pifinder_inputs("192.168.0.105", "Basic x")
        probe.assert_not_called()
        self.assertTrue(post.call_args[0][1].endswith("/status"))
        self.assertIsNotNone(inputs["location"])
        self.assertIsNotNone(inputs["utc"])

    def test_old_probing_stays_when_this_is_no_control_host(self):
        with mock.patch.object(server, "_clock_is_local", return_value=False), \
                mock.patch.object(server, "_control_host_pifinder", return_value=None), \
                mock.patch.object(server, "_cc_proxy_post") as post, \
                mock.patch.object(server, "_pifinder_status_snapshot", return_value=STATUS) as probe:
            server._clock_pifinder_inputs("192.168.0.105", "Basic x")
        post.assert_not_called()
        probe.assert_called_once()
        self.assertEqual(probe.call_args.kwargs["ports"], ("8080", "80"))

    def test_old_probing_stays_when_the_client_does_not_know_status(self):
        with mock.patch.object(server, "_clock_is_local", return_value=False), \
                mock.patch.object(server, "_control_host_pifinder", return_value="192.168.0.105"), \
                mock.patch.object(server, "_cc_proxy_post", return_value=(None, "OLD_VERSION", "old")), \
                mock.patch.object(server, "_pifinder_status_snapshot", return_value=STATUS) as probe:
            server._clock_pifinder_inputs("192.168.0.105", "Basic x")
        probe.assert_called_once()

    def test_local_pifinder_is_untouched(self):
        with mock.patch.object(server, "_clock_is_local", return_value=True), \
                mock.patch.object(server, "_cc_proxy_post") as post, \
                mock.patch.object(server, "_pifinder_status_snapshot", return_value=STATUS) as probe:
            server._clock_pifinder_inputs("127.0.0.1", None)
        post.assert_not_called()
        probe.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
