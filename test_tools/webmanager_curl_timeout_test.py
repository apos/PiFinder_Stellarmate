#!/usr/bin/env python3
"""Update and setup never wait forever for the StellarMate Web Manager.

    python3 test_tools/webmanager_curl_timeout_test.py

Why: 2026-12-05 on stellarmate-lk (SMOS 2.5.0) an update hung 1 h 52 min in bin/build_and_install_indi_drivers.sh at
`curl -X POST .../api/server/start/<profile>` - no time limit, the Web Manager had just been restarted and never answered,
although the profile was running.

1. Every curl in the shell scripts that talks to the Web Manager (port 8624) has --max-time.
2. The profile restart block, run against a server that accepts the connection and never answers, ends on its own and says so.
"""
import glob
import os
import re
import socket
import subprocess
import threading
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SCRIPTS = ["pifinder_stellarmate_setup.sh"] + sorted(os.path.relpath(p, ROOT) for p in glob.glob(os.path.join(ROOT, "bin", "*.sh")))
RESTARTERS = ("bin/build_and_install_indi_drivers.sh", "bin/build_indi_onstep_fix.sh")


def curl_lines(text):
    return [line for line in text.splitlines() if re.search(r"\bcurl\b", line) and not line.lstrip().startswith("#")]


class EveryWebManagerCallHasATimeLimit(unittest.TestCase):
    def test_port_8624(self):
        missing = []
        for rel in SCRIPTS:
            with open(os.path.join(ROOT, rel)) as f:
                missing += ["%s: %s" % (rel, l.strip()) for l in curl_lines(f.read()) if ":8624" in l and "--max-time" not in l]
        self.assertEqual(missing, [])

    def test_restart_scripts_were_checked(self):
        for rel in RESTARTERS:
            self.assertIn(rel, SCRIPTS)


class ProfileStartGivesUp(unittest.TestCase):
    def setUp(self):
        self.server = socket.socket()
        self.server.bind(("127.0.0.1", 0))
        self.server.listen(4)
        self.port = self.server.getsockname()[1]
        self.held = []
        threading.Thread(target=self._accept_and_say_nothing, daemon=True).start()

    def _accept_and_say_nothing(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.held.append(conn)

    def tearDown(self):
        self.server.close()
        for conn in self.held:
            conn.close()

    def test_restore_function(self):
        # since 3.4.2 both scripts call restore_webmanager_profile (bin/functions.sh) instead of their own curl block
        for rel in RESTARTERS:
            with open(os.path.join(ROOT, rel)) as f:
                self.assertIn("restore_webmanager_profile ", f.read(), rel)
        with open(os.path.join(ROOT, "bin", "functions.sh")) as f:
            text = f.read()
        block = re.search(r"^restore_webmanager_profile\(\) \{\n.*?^\}$", text, re.M | re.S)
        self.assertIsNotNone(block, "restore_webmanager_profile not found")
        helpers = "\n".join(m.group(0) for m in re.finditer(r"^webmanager_profile_\w+\(\) \{\n.*?^\}$", text, re.M | re.S))
        script = ("webmanager_url=http://127.0.0.1:%d\n" % self.port + helpers + "\n" + block.group(0)
                  + "\nrestore_webmanager_profile 'PFSM full Simulation' 0\n").replace("--max-time 120", "--max-time 2").replace("--max-time 15", "--max-time 2")
        start = time.monotonic()
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30).stdout
        self.assertLess(time.monotonic() - start, 10)
        self.assertIn("did not confirm the start of profile 'PFSM full Simulation'", out)

if __name__ == "__main__":
    unittest.main(verbosity=1)
