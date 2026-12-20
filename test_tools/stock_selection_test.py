#!/usr/bin/env python3
"""An object chosen on a stock PiFinder reaches the PiFinder LX200 driver as the target (#834, concept step 8).

    python3 test_tools/stock_selection_test.py [path/to/indi_pifinder_lx200]

A stock PiFinder (no PFSM patch) has no /api/current_target (404). It does have /api/current-selection behind a login. The stand-in
below behaves like PiFinder's web server of v2.6.4 in exactly these points: POST /login with the right password sets a session
cookie, /api/current-selection without it redirects (302) to /login, with it the answer is the state of the screen; while the screen
shows an object (ui_type UIObjectDetails) that object with J2000 RA/Dec in degrees. The LX200 side is the stand-in of
lx200_stale_reply_test.py. Own indiserver on port 7786, own HOME; PiFinder's ports 8080 and 4199 must be free.

  1  the screen shows a list           -> no target
  2  the screen shows the object M81    -> TARGET_EOD_COORD is M81 (JNow)
  3  the screen goes back to a menu     -> the target stays
  4  PiFinder forgets the session (restart), another object is chosen -> the driver logs in again, target is the new object
  5  a PFSM-patched PiFinder (answers /api/current_target) is read the old way; /api/current-selection is not asked
"""
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
sys.path.insert(0, HERE)
import indi_client  # noqa: E402
import lx200_stale_reply_test as lx  # noqa: E402

PORT = 7786
DEVICE = "PiFinder LX200"
M81 = (148.888, 69.065)     # J2000 degrees
M101 = (210.802, 54.349)


class Web(http.server.BaseHTTPRequestHandler):
    state = {}

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", headers=()):
        self.send_response(code)
        for k, v in headers:
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        st = Web.state
        st["asked"].append("POST " + self.path)
        data = urllib.parse.parse_qs(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode())
        if self.path == "/login" and data.get("password") == ["solveit"]:
            self._send(302, headers=[("Set-Cookie", "session=%s; HttpOnly; Path=/" % st["session"]), ("Location", "/")])
        else:
            self._send(200, b"Invalid Password")

    def do_GET(self):
        st = Web.state
        st["asked"].append("GET " + self.path)
        if self.path == "/api/current_target":
            if st["patched"]:
                self._send(200, json.dumps({"target": {"ra": M101[0], "dec": M101[1], "name": "M101"}}).encode(),
                           [("Content-Type", "application/json")])
            else:
                self._send(404, b"Not Found")
        elif self.path == "/api/current-selection":
            if "session=%s" % st["session"] not in (self.headers.get("Cookie") or ""):
                self._send(302, headers=[("Location", "/login?next=x")])
            else:
                self._send(200, json.dumps(st["screen"]).encode(), [("Content-Type", "application/json")])
        else:
            self._send(404, b"Not Found")


def details(ra_dec, name):
    return {"ui_type": "UIObjectDetails", "title": name, "marking_menu_active": False,
            "object": {"display_name": name, "ra": ra_dec[0], "dec": ra_dec[1], "object_type": "Gx"}, "display_mode": "locate"}


LIST = {"ui_type": "UIObjectList", "title": "Objects", "current_index": 0, "current_item": "M 81", "total_items": 5}
MENU = {"ui_type": "UITextMenu", "title": "PiFinder", "current_index": 1, "current_item": "Objects", "total_items": 8}


def stop_standin(standin):
    """stop() alone leaves the stand-in's thread blocked in accept(), which keeps the port: one throw-away connection wakes it."""
    standin.stop()
    try:
        import socket
        socket.create_connection(("127.0.0.1", lx.STANDIN_PORT), timeout=2).close()
    except OSError:
        pass
    time.sleep(1)


def new_standin():
    """The stand-in's port may still be held for a moment by the run before: try again for up to 20 s."""
    for _ in range(20):
        try:
            return lx.StandIn()
        except OSError:
            time.sleep(1)
    return lx.StandIn()


def main(argv):
    import shutil
    import socket
    probe = socket.socket()
    busy = probe.connect_ex(("127.0.0.1", 8080)) == 0
    probe.close()
    if busy:
        if os.environ.get("PFSM_IN_NAMESPACE") or not shutil.which("unshare"):
            print("skip  port 8080 is in use here and no private network namespace is available")
            return 0
        env = dict(os.environ, PFSM_IN_NAMESPACE="1")
        return subprocess.call(["unshare", "-rn", "sh", "-c", "ip link set lo up && exec \"$0\" \"$@\"", sys.executable, __file__] + argv, env=env)
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder", "build", "indi_pifinder_lx200"))
    if not os.path.exists(binary):
        raise SystemExit("no driver binary at %s" % binary)
    Web.state = {"asked": [], "session": "s1", "screen": LIST, "patched": False}
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 8080), Web)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    standin = new_standin()
    standin.start()
    results = []
    with tempfile.TemporaryDirectory(prefix="stock-selection-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pipe = os.open(fifo, os.O_RDWR)

        def target():
            try:
                d = indi_client.get_properties(device=DEVICE, port=PORT, timeout=4, stop_after={"TARGET_EOD_COORD"}).get(DEVICE, {})
                e = d.get("TARGET_EOD_COORD", {}).get("elements", {})
                return float(e.get("RA", "nan")), float(e.get("DEC", "nan"))
            except (indi_client.INDIClientError, ValueError):
                return float("nan"), float("nan")

        def wait_for(expected, seconds=25):
            end = time.time() + seconds
            got = target()
            while time.time() < end:
                got = target()
                if abs(got[0] - expected[0] / 15) < 0.1 and abs(got[1] - expected[1]) < 0.5:
                    return True, got
                time.sleep(1)
            return False, got

        try:
            os.write(pipe, ('start %s -n "%s"\n' % (binary, DEVICE)).encode())

            def have(name):
                try:
                    return name in indi_client.get_properties(device=DEVICE, port=PORT, timeout=4, stop_after={name}).get(DEVICE, {})
                except indi_client.INDIClientError:
                    return False
            end = time.time() + 20
            while time.time() < end and not have("CONNECTION_MODE"):
                time.sleep(0.5)
            indi_client.set_switch(DEVICE, "CONNECTION_MODE", "CONNECTION_TCP", port=PORT)
            end = time.time() + 10
            while time.time() < end and not have("DEVICE_ADDRESS"):
                time.sleep(0.3)
            indi_client.set_text(DEVICE, "DEVICE_ADDRESS", {"ADDRESS": "127.0.0.1", "PORT": str(lx.STANDIN_PORT)}, port=PORT)
            indi_client.set_switch(DEVICE, "CONNECTION", "CONNECT", port=PORT)
            time.sleep(6)

            results.append(("1 a list on the screen: no target", abs(target()[0]) < 1e-6 and abs(target()[1]) < 1e-6))
            Web.state["screen"] = details(M81, "M 81")
            ok, got = wait_for(M81)
            results.append(("2 the screen shows M 81: the target is M 81 (JNow %.3f h, %.2f deg)" % got, ok))
            Web.state["screen"] = MENU
            time.sleep(4)
            ok, got = wait_for(M81, 5)
            results.append(("3 back in a menu: the target stays", ok))
            logins_before = sum(1 for a in Web.state["asked"] if a == "POST /login")
            Web.state["session"] = "s2"          # PiFinder restarted: the old cookie is no longer valid
            Web.state["screen"] = details(M101, "M 101")
            ok, got = wait_for(M101)
            logins = sum(1 for a in Web.state["asked"] if a == "POST /login")
            results.append(("4 session lost: logged in again (%d logins in all), target is M 101" % logins, ok and logins == logins_before + 1))
            results.append(("  one login per session, not one per poll", logins <= 3))
        finally:
            server.terminate()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.kill()
            os.close(pipe)
            stop_standin(standin)
    # patched PiFinder: the old way, no /api/current-selection
    time.sleep(2)
    Web.state.update({"asked": [], "patched": True, "screen": details(M81, "M 81")})
    standin = new_standin()
    standin.start()
    with tempfile.TemporaryDirectory(prefix="stock-selection-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pipe = os.open(fifo, os.O_RDWR)
        try:
            os.write(pipe, ('start %s -n "%s"\n' % (binary, DEVICE)).encode())
            time.sleep(5)
            indi_client.set_switch(DEVICE, "CONNECTION_MODE", "CONNECTION_TCP", port=PORT)
            time.sleep(2)
            indi_client.set_text(DEVICE, "DEVICE_ADDRESS", {"ADDRESS": "127.0.0.1", "PORT": str(lx.STANDIN_PORT)}, port=PORT)
            indi_client.set_switch(DEVICE, "CONNECTION", "CONNECT", port=PORT)
            time.sleep(10)
            asked = Web.state["asked"]
            results.append(("5 patched PiFinder: /api/current_target used, current-selection and login never asked",
                            "GET /api/current_target" in asked and "GET /api/current-selection" not in asked and "POST /login" not in asked))
        finally:
            server.terminate()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.kill()
            os.close(pipe)
            stop_standin(standin)
            web.shutdown()
    for name, ok in results:
        print("%s %s" % ("ok  " if ok else "FAIL", name))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
