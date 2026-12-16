#!/usr/bin/env python3
"""The GSC sky simulation on a Control host: mount here, PiFinder elsewhere.

Offline: a stand-in PiFinder on 127.0.0.1, no INDI, no gsc. The PiFinder module (/api/test_image) is taken from
diffs/pfsm_test_image_py.diff, i.e. exactly what an update puts on the PiFinder client.

    ~/PiFinder/python/.venv/bin/python test_tools/gsc_sim_control_host_test.py
"""
import argparse
import hashlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
sys.path.insert(0, str(REPO / "test_tools"))
import numpy as np  # noqa: E402
from PIL import Image  # noqa: E402

import gsc_sim as g  # noqa: E402
import pifinder_sky_follow as follower  # noqa: E402


def load_picture_module(directory):
    lines = (REPO / "diffs" / "pfsm_test_image_py.diff").read_text().splitlines()[3:]
    path = directory / "pfsm_test_image.py"
    path.write_text("\n".join(line[1:] for line in lines) + "\n")
    spec = importlib.util.spec_from_file_location("pfsm_test_image", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def png(value=0, size=(512, 512), mode="L"):
    buffer = io.BytesIO()
    Image.new(mode, size, value).save(buffer, "PNG")
    return buffer.getvalue()


class ControlHostTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pic = load_picture_module(self.tmp)
        client = self.tmp / "client"
        (client / "test_images").mkdir(parents=True)
        self.original = png(7)
        (client / self.pic.IMAGE_NAME).write_bytes(self.original)
        for cmd in (["init", "-q"], ["add", "."], ["-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "x"]):
            subprocess.run(["git", "-C", str(client)] + cmd, check=True)
        self.pic.REPO, self.pic.CONFIG = client, self.tmp / "config.json"
        self.pic.CONFIG.write_text(json.dumps({"target_pixel": [200, 300]}))
        self.test_mode, self.awake = False, 0
        test, pic = self, self.pic

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, data, code=200):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == "/api/status":
                    return self.answer({"debug_solve": test.test_mode, "solution": {"solve_source": "CAM"}})
                if self.path.startswith("/api/test_image"):
                    test.awake += "keep_awake=1" in self.path
                    return self.answer(pic.info())
                self.answer({}, 404)

            def do_POST(self):
                test.test_mode = not test.test_mode
                self.answer({"success": True})

            def do_PUT(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                if pic.check_picture(data):
                    return self.answer({"error": "bad"}, 400)
                pic.write_picture(data)
                self.answer({"success": True, "sha256": hashlib.sha256(data).hexdigest()})

            def do_DELETE(self):
                self.answer({"success": pic.restore_picture()})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_port

        saved = {k: getattr(g, k) for k in ("STATE_PATH", "LOG_PATH", "LANDING_PATH", "PF_PYTHON", "PF_TEST_IMAGE", "GSC_DATA",
                                            "GSC_BINARY", "FOLLOWER_MARK", "PIFINDER_ELSEWHERE", "_wait_until_pifinder_follows")}
        self.addCleanup(lambda: [setattr(g, k, v) for k, v in saved.items()])
        self.addCleanup(g._remote_base.clear)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        g.STATE_PATH, g.LOG_PATH, g.LANDING_PATH = self.tmp / "state.json", self.tmp / "log", self.tmp / "landing.json"
        g.PF_PYTHON, g.PF_TEST_IMAGE = self.tmp / "no-pifinder" / "python", self.tmp / "no-pifinder" / "x.png"
        g.GSC_DATA, g.GSC_BINARY = str(self.tmp), "true"
        g.PIFINDER_ELSEWHERE = lambda: "client.lan"
        g._remote_base["client.lan"] = self.url
        g._wait_until_pifinder_follows = lambda device, indi: None

    def test_picture_module_takes_only_the_test_picture_format(self):
        self.assertIsNone(self.pic.check_picture(png()))
        for bad in (b"", b"no png", png(size=(10, 10)), png(mode="RGB", value=(0, 0, 0))):
            self.assertIsNotNone(self.pic.check_picture(bad))

    def test_routes(self):
        try:
            from flask import Flask
        except ImportError:
            self.skipTest("no flask here")
        app = Flask("t")
        woken = []
        self.pic.register(app, argparse.Namespace(register_external_activity=lambda: woken.append(1)))
        client = app.test_client()
        self.assertEqual(client.put("/api/test_image", data=b"junk").status_code, 400)
        self.assertEqual(client.put("/api/test_image", data=png(3)).status_code, 200)
        self.assertEqual((self.pic.REPO / self.pic.IMAGE_NAME).read_bytes(), png(3))
        self.assertEqual(client.get("/api/test_image?keep_awake=1").get_json()["target_pixel"], [200, 300])
        self.assertEqual(woken, [1])
        self.assertEqual(client.delete("/api/test_image").status_code, 200)
        self.assertEqual((self.pic.REPO / self.pic.IMAGE_NAME).read_bytes(), self.original)

    def test_follower_delivers_notices_a_replaced_picture_and_restores(self):
        args = argparse.Namespace(pifinder_url=self.url, no_keep_awake=False)
        picture = follower.RemotePicture(args)
        self.assertEqual(picture.target_pixel(), (200.0, 300.0))
        self.assertTrue(picture.write(np.zeros((512, 512), dtype=np.uint8)))
        self.assertTrue(picture.tick())
        self.assertFalse(picture.replaced())
        self.pic.restore_picture()          # an update on the client puts its own picture back
        picture.tick()
        self.assertTrue(picture.replaced())
        picture.write(np.zeros((512, 512), dtype=np.uint8))
        picture.restore()
        self.assertEqual((self.pic.REPO / self.pic.IMAGE_NAME).read_bytes(), self.original)
        self.assertGreater(self.awake, 0)

    def test_start_runs_here_and_sends_to_the_client(self):
        self.assertEqual(g.availability(), (True, ""))
        commands = []

        def popen(cmd, **kwargs):
            commands.append(cmd)
            return argparse.Namespace(pid=999999)

        result = g.start("off", "Telescope Simulator", indi=None, popen=popen)
        self.assertTrue(result["ok"], result)
        self.assertEqual(commands[0][0], sys.executable)
        self.assertEqual(commands[0][commands[0].index("--pifinder-url") + 1], self.url)
        self.assertNotIn("--restore", commands[0])
        self.assertEqual(g.read_state()["pifinder_host"], "client.lan")
        self.assertTrue(self.test_mode, "Test Mode goes on at the client")
        g.PIFINDER_ELSEWHERE = lambda: None
        self.assertEqual(g.target(), "client.lan", "a simulation keeps the PiFinder it was started for")
        g.stop(indi=None, wait=0.1)
        self.assertFalse(self.test_mode)

    def test_without_the_update_on_the_client_it_says_so(self):
        g.PIFINDER_ELSEWHERE = lambda: "old.lan"
        g._remote_base["old.lan"] = "http://127.0.0.1:1"
        ok, reason = g.availability()
        self.assertFalse(ok)
        self.assertIn("old.lan", reason)

    def test_this_device_is_unchanged(self):
        g.PIFINDER_ELSEWHERE = None
        self.assertIsNone(g.target())
        self.assertNotIn("--pifinder-url", g.build_command("off"))
        self.assertFalse(g.availability()[0])   # no PiFinder installed in this stand-in

    def test_simulates_names_the_fed_pifinder(self):
        g.FOLLOWER_MARK = "python"          # this process stands in for the follower
        import os
        g.write_state({"pid": os.getpid(), "pifinder_host": "client.lan"})
        self.assertTrue(g.simulates("client.lan", False))
        self.assertFalse(g.simulates("127.0.0.1", True))
        g.write_state({"pid": os.getpid()})
        self.assertTrue(g.simulates("127.0.0.1", True))
        self.assertFalse(g.simulates("client.lan", False))


if __name__ == "__main__":
    unittest.main()
