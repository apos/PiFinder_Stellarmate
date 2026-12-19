#!/usr/bin/env python3
"""#834 step 7, driver part: the Mount Bridge follows a PiFinder Client in Fake Mode (port 8081) - and only then.

    python3 test_tools/bridge_client_fake_port_test.py [path/to/indi_pifinder_mount_bridge]

Own indiserver (port 7683, own HOME), the Bridge with a Telescope Simulator as mount and a stand-in PiFinder web server that listens on
port 8081 only (8080 and 80 refuse or are nginx, like on a PiFinder Client in Fake Mode). Nothing real is touched.

1. PiFinder host = another computer (this computer's LAN address): the Bridge asks the stand-in on 8081.
2. PiFinder host = 127.0.0.1 (a PiFinder Host or a PiFinder Client alone): the stand-in on 8081 is never asked.
3. Another computer, but 8080 answers: 8081 is never asked (the real service always wins).
"""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
import indi_client  # noqa: E402

PORT = 7683
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"


def lan_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    finally:
        s.close()


def stand_in(port, address, hits):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self):
            if "Python" not in str(self.headers.get("User-Agent")):     # the Control Center's own probe of 8081 is not the Bridge
                hits.append(self.path)
            data = json.dumps({"solution": {"solve_source": "CAM", "last_solve_success": time.time() - 0.3, "RA": 10.0, "Dec": 40.0}}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.reply()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            self.reply()

    server = ThreadingHTTPServer((address, port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def run_bridge(binary, host, seconds=14):
    with tempfile.TemporaryDirectory(prefix="bridge-fakeport-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        os.mkdir(os.path.join(tmp, ".indi"))
        lines = ["<INDIDriver>", '<newTextVector device="%s" name="BRIDGE_SETTINGS">' % BRIDGE]
        lines += ['<oneText name="%s">%s</oneText>' % i for i in
                  (("INDISERVER_HOST", "localhost"), ("INDISERVER_PORT", str(PORT)), ("PIFINDER_HTTP_HOST", host))]
        lines += ["</newTextVector>", "</INDIDriver>"]
        with open(os.path.join(tmp, ".indi", BRIDGE + "_config.xml"), "w") as f:
            f.write("\n".join(lines))
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pipe = os.open(fifo, os.O_RDWR)
        try:
            for line in ('start %s -n "%s"' % (binary, BRIDGE), 'start indi_simulator_telescope -n "%s"' % PIFINDER,
                         'start indi_simulator_telescope -n "%s"' % MOUNT):
                os.write(pipe, (line + "\n").encode())
            time.sleep(6)
            indi_client.set_text(BRIDGE, "ACTIVE_DEVICES", {"ACTIVE_PIFINDER": PIFINDER, "ACTIVE_MOUNT": MOUNT}, port=PORT)
            time.sleep(1)
            indi_client.set_switch(BRIDGE, "CONNECTION", "CONNECT", port=PORT)
            time.sleep(seconds)
        finally:
            os.close(pipe)
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
            time.sleep(4)       # the driver processes end a moment after their indiserver


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build", "indi_pifinder_mount_bridge"))
    print("Bridge under test: %s" % binary)
    lan = lan_address()
    results = []

    h81 = []
    s81 = stand_in(8081, "0.0.0.0", h81)
    run_bridge(binary, lan)
    results.append(("1 another computer, 8080 refused: the Bridge asks port 8081 (%d requests)" % len(h81), len(h81) > 0))

    h81.clear()
    run_bridge(binary, "127.0.0.1")
    print("   requests seen on 8081 in run 2:", h81)
    results.append(("2 this computer (127.0.0.1): port 8081 is never asked (%d requests)" % len(h81), len(h81) == 0))

    h80 = []
    s80 = stand_in(8080, "0.0.0.0", h80)
    h81.clear()
    run_bridge(binary, lan)
    print("   run 3: 8080 saw", h80[:3], "8081 saw", h81)
    results.append(("3 another computer, 8080 answers: 8080 is asked (%d), 8081 never (%d)" % (len(h80), len(h81)), len(h80) > 0 and not h81))
    s80.shutdown()
    s81.shutdown()
    for name, ok in results:
        print("%s %s" % ("ok  " if ok else "FAIL", name))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
