#!/usr/bin/env python3
"""After a driver rebuild the setup sends no start request for a profile the Web Manager starts by itself.

    python3 test_tools/webmanager_profile_restore_test.py

Why: 2026-12-05, update to 3.4.1 on Pi 4, Pi 5 and stellarmate-vm. bin/build_and_install_indi_drivers.sh restarts the Web Manager
service; the restarted Web Manager starts an autostart profile by itself (3 s later on the Pi 5, 38 s on the Pi 4), and the
setup's own `POST /api/server/start/<profile>` sent meanwhile was never answered: 120 s wait, then Ekos did not connect again
(both Pis). restore_webmanager_profile (bin/functions.sh) waits for the autostart and only sends a start when it is needed.

A small HTTP server plays the Web Manager. Its start request never answers, like the real one in that moment.
1. Autostart profile that comes up 3 s after the restart: no start request, done well before the 120 s limit.
2. Profile already running: no start request.
3. Profile without autostart, not running: exactly one start request.
4. Autostart profile that never comes up: one start request after the wait.
5. Web Manager not answering for the first 5 s after its restart (found live 2026-12-06 on the Pi 5: 8 s), then it starts the
   autostart profile: no start request.
"""
import http.server
import json
import os
import socket
import subprocess
import threading
import time
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PROFILE = "PFSM Pi5"


class FakeWebManager(http.server.BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *args):
        pass

    def _json(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        st = self.state
        if self.path == "/api/server/status":
            up = st["up_at"] is not None and time.monotonic() >= st["up_at"]
            self._json([{"status": "True" if up else "False", "active_profile": PROFILE if up else ""}])
        elif self.path.startswith("/api/profiles/"):
            self._json({"name": PROFILE, "autostart": 1 if st["autostart"] else 0})
        else:
            self.send_error(404)

    def do_POST(self):
        self.state["posts"].append(self.path)
        if self.path.startswith("/api/server/start/") and self.state["start_hangs"]:
            time.sleep(30)  # never answered within the test's limit, like the restarted Web Manager
            return
        self._json({"message": "ok"})


class Harness(unittest.TestCase):
    server_delay = 0

    def setUp(self):
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.url = "http://127.0.0.1:%d" % self.port
        self.httpd = None
        self.ready = threading.Event()
        threading.Thread(target=self._serve, daemon=True).start()
        if not self.server_delay:
            self.ready.wait(5)

    def _serve(self):
        time.sleep(self.server_delay)
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), FakeWebManager)
        self.httpd.daemon_threads = True
        self.ready.set()
        self.httpd.serve_forever()

    def tearDown(self):
        self.ready.wait(15)
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()

    def run_restore(self, up_after, autostart, wait_s, start_hangs=True):
        FakeWebManager.state = {"up_at": None if up_after is None else time.monotonic() + up_after, "autostart": autostart,
                                "posts": [], "start_hangs": start_hangs}
        script = 'source "%s/bin/functions.sh"\nrestore_webmanager_profile "%s" %d\n' % (ROOT, PROFILE, wait_s)
        env = dict(os.environ, PFSM_WEBMANAGER_URL=self.url)
        start = time.monotonic()
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=60).stdout
        return out, FakeWebManager.state["posts"], time.monotonic() - start

    def starts(self, posts):
        return [p for p in posts if p.startswith("/api/server/start/")]

class RestoreProfile(Harness):
    def test_1_autostart_comes_up_by_itself(self):
        out, posts, took = self.run_restore(up_after=3, autostart=True, wait_s=90)
        self.assertEqual(self.starts(posts), [], out)
        self.assertIn("started profile 'PFSM Pi5' itself", out)
        self.assertLess(took, 15)

    def test_2_already_running(self):
        out, posts, _ = self.run_restore(up_after=0, autostart=False, wait_s=0)
        self.assertEqual(self.starts(posts), [], out)
        self.assertIn("is running - no start request sent", out)

    def test_3_no_autostart_not_running(self):
        out, posts, _ = self.run_restore(up_after=None, autostart=False, wait_s=90, start_hangs=False)
        self.assertEqual(self.starts(posts), ["/api/server/start/PFSM%20Pi5"], out)

    def test_4_autostart_never_comes(self):
        out, posts, _ = self.run_restore(up_after=None, autostart=True, wait_s=4, start_hangs=False)
        self.assertEqual(self.starts(posts), ["/api/server/start/PFSM%20Pi5"], out)
        self.assertIn("Waiting up to 4 s", out)



class RestoreProfileWebManagerLate(Harness):
    server_delay = 5

    def test_5_web_manager_answers_late(self):
        out, posts, took = self.run_restore(up_after=8, autostart=True, wait_s=90)
        self.assertEqual(self.starts(posts), [], out)
        self.assertIn("started profile 'PFSM Pi5' itself", out)


if __name__ == "__main__":
    unittest.main(verbosity=1)
