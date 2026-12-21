#!/usr/bin/env python3
"""The Mount Bridge (Control Host side) with a stock PiFinder as client: no solve means no position, a solve is read (#834, concept step 6).

    python3 test_tools/bridge_stock_client_test.py [path/to/indi_pifinder_mount_bridge]

The stand-in PiFinder web server (port 8080) answers /api/status with two REAL captures of a stock PiFinder v2.6.4 (unmodified, run with
fake hardware on the Raspberry Pi 5; test_tools/fixtures/stock_pifinder_v264_status_*.json). In the solved capture only the solve time is
set to "now". Own indiserver (port 7787, own HOME), the Bridge, a Telescope Simulator as mount, a second one as "PiFinder LX200".

  1  stock reports no solve (solve_source null, RA/Dec null)  -> the Bridge takes no PiFinder position: DRIFT_STATUS not computed,
                                                                 PIFINDER_HORIZON_STATUS not set, the mount stays where it is
  2  stock reports a solve (CAM, fresh)                       -> the Bridge reads it: PIFINDER_HORIZON_STATUS and DRIFT_STATUS are set
  3  the same solve, 30 s old                                  -> not taken as a fresh position (DRIFT_STATUS is not updated any more)
  4  RA 0 h / Dec 0 deg with a fresh CAM solve                 -> refused as untrustworthy (the Bridge's RA0/Dec0 guard)

What this does not show: GoTo, sync and alignment through the Bridge with a stock client (they are not part of this test).
PiFinder's port 8080 may be in use on this computer: the test then runs in its own network namespace (unshare -rn), as it has no
other way to be alone on that port; without unshare it ends with "skip", said out loud.
"""
import copy
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
import indi_client  # noqa: E402

PORT = 7787
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"
SOLVED = json.load(open(os.path.join(HERE, "fixtures", "stock_pifinder_v264_status_solved.json")))
NOSOLVE = json.load(open(os.path.join(HERE, "fixtures", "stock_pifinder_v264_status_nosolve.json")))
state = {"mode": "nosolve", "age": 0.3}


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/api/status":
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = copy.deepcopy(NOSOLVE if state["mode"] == "nosolve" else SOLVED)
        if state["mode"] != "nosolve":
            t = time.time() - state["age"]
            for key in ("solve_time", "cam_solve_time", "last_solve_attempt", "last_solve_success"):
                data["solution"][key] = t
            if state["mode"] == "zero":
                data["solution"]["RA"], data["solution"]["Dec"] = 0.0, 0.0
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def port_busy(port):
    s = socket.socket()
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def props(device, names=None):
    try:
        return indi_client.get_properties(device=device, port=PORT, timeout=4, stop_after=names).get(device, {})
    except indi_client.INDIClientError:
        return {}


def numbers(prop):
    return {k: float(v) for k, v in prop.get("elements", {}).items()}


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build", "indi_pifinder_mount_bridge"))
    if not os.path.exists(binary):
        raise SystemExit("no Bridge binary at %s" % binary)
    if port_busy(8080):
        if os.environ.get("PFSM_IN_NAMESPACE") or not shutil.which("unshare"):
            print("skip  port 8080 is in use here and no private network namespace is available")
            return 0
        env = dict(os.environ, PFSM_IN_NAMESPACE="1")
        return subprocess.call(["unshare", "-rn", "sh", "-c", "ip link set lo up && exec \"$0\" \"$@\"", sys.executable, __file__] + argv, env=env)
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 8080), Handler)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    results = []
    with tempfile.TemporaryDirectory(prefix="bridge-stock-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        os.mkdir(os.path.join(tmp, ".indi"))
        lines = ["<INDIDriver>", '<newTextVector device="%s" name="BRIDGE_SETTINGS">' % BRIDGE]
        lines += ['<oneText name="%s">%s</oneText>' % i for i in
                  (("INDISERVER_HOST", "localhost"), ("INDISERVER_PORT", str(PORT)), ("PIFINDER_HTTP_HOST", "127.0.0.1"))]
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
            indi_client.set_switch(MOUNT, "CONNECTION", "CONNECT", port=PORT)
            indi_client.set_switch(PIFINDER, "CONNECTION", "CONNECT", port=PORT)
            time.sleep(4)

            def mount_pos():
                return numbers(props(MOUNT, {"EQUATORIAL_EOD_COORD"}).get("EQUATORIAL_EOD_COORD", {}))

            def bridge():
                p = props(BRIDGE)
                return numbers(p.get("DRIFT_STATUS", {})), p.get("DRIFT_STATUS", {}).get("state"), \
                    numbers(p.get("PIFINDER_HORIZON_STATUS", {})), p.get("PIFINDER_HORIZON_STATUS", {}).get("state")

            def near(a, b, tolerance):
                return all(abs(a.get(k, 1e9) - b.get(k, -1e9)) <= tolerance for k in ("RA", "DEC"))

            before = mount_pos()
            state.update(mode="nosolve")
            time.sleep(10)
            drift, dstate, hor, hstate = bridge()
            results.append(("1 stock without a solve: no PiFinder position taken (horizon state %s %s, drift state %s %s)" % (hstate, hor, dstate, drift),
                            hstate == "Idle" and dstate == "Idle" and hor.get("ALTITUDE_DEG") == 0.0 and drift.get("DRIFT_ARCMIN") == 0.0))
            state.update(mode="solved", age=0.3)
            time.sleep(10)
            drift, dstate, hor, hstate = bridge()
            # The altitude is the Bridge's own: from the position in the solve and the site of THIS computer, so it is not the altitude the stock
            # PiFinder printed (that one is for the fake location of the capture). Later steps are compared with this first reading.
            expected_alt = hor.get("ALTITUDE_DEG", 0.0)
            results.append(("2 stock with a fresh solve: the position is read (altitude %.1f, azimuth %.1f, horizon state %s: Ok above / Alert below the horizon of this computer, depends on the time of day; drift %.0f arcmin, state %s)" % (
                expected_alt, hor.get("AZIMUTH_DEG", 0), hstate, drift.get("DRIFT_ARCMIN", 0), dstate),
                            hstate in ("Ok", "Alert") and expected_alt != 0.0 and drift.get("DRIFT_ARCMIN", 0) > 100))
            state.update(mode="solved", age=30.0)
            time.sleep(8)
            drift3, dstate3, hor3, hstate3 = bridge()
            results.append(("3 the same solve 30 s old: not fresh any more (drift state %s, horizon state %s = last known position)" % (dstate3, hstate3),
                            dstate3 == "Idle" and hstate3 == "Busy" and abs(hor3.get("ALTITUDE_DEG", 99) - expected_alt) < 1.5))
            state.update(mode="zero", age=0.3)
            time.sleep(8)
            drift4, dstate4, hor4, hstate4 = bridge()
            results.append(("4 fresh CAM solve at exactly RA 0 / Dec 0: refused, the last known position stays (altitude %.1f, state %s)" % (
                hor4.get("ALTITUDE_DEG", 0), hstate4),
                            dstate4 == "Idle" and hstate4 == "Busy" and abs(hor4.get("ALTITUDE_DEG", 99) - expected_alt) < 1.5))
            results.append(("  the mount stayed where it was through all four (it only follows the sky: %s -> %s)" % (before, mount_pos()),
                            near(mount_pos(), before, 0.05)))
        finally:
            os.close(pipe)
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
            time.sleep(3)
            web.shutdown()
    for name, ok in results:
        print("%s %s" % ("ok  " if ok else "FAIL", name))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
