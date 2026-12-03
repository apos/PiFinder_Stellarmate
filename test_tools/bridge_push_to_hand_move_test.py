#!/usr/bin/env python3
"""After a move by hand the Push-To stays the target chosen before; the three Push-To buttons lead back to it (2026-12-03).

    python3 test_tools/bridge_push_to_hand_move_test.py [path/to/indi_pifinder_mount_bridge]

Found by Axel on smate-pi4: after a move with the direction buttons the Bridge holds the new position and syncs the mount (good), but it
also made that position the Push-To, so "Send Push-To to PiFinder", "Goto Push-To" and "Revert to Push-To" went to where the scope
already was.

Own indiserver (port 7697, own HOME) with the Bridge in the GoTo coupling, a Telescope Simulator as the mount, a second one standing in
for the PiFinder device, and a stand-in PiFinder web server (port 7689) whose camera sees exactly where the mount reports itself.
Nothing real is touched.

1. Push-to A on the PiFinder device: the mount goes to A.
2. Direction button north for a few seconds: the Bridge takes the move ("External reposition confirmed") and holds the new place B -
   the mount stays at B (the Bridge does not pull it back on its own).
3. "Send Push-To to PiFinder": the PiFinder device gets A, not B; the mount stays at B.
4. "Goto Push-To": the mount returns to A.
5. Again by hand to C, then "Revert to Push-To" (the Control Center button, REPOSITION_CONFIRM_NO without a pending question): the
   mount returns to A. Before 2026-12-03 the Bridge refused it ("No reposition confirmation is currently pending").
6. The blue cross (HELD_TARGET_HORIZON_STATUS) and PUSH_TO_TARGET stay on A after a hand move.

Pass the OLD binary as the argument to see checks 3 to 6 fail (the Push-To became B, then C).
"""
import json
import math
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
sys.path.insert(0, HERE)
import indi_client  # noqa: E402
import bridge_late_mount_test as late  # noqa: E402
from mount_model_check import lst_hours  # noqa: E402
from pifinder_sky_follow import jnow_to_j2000  # noqa: E402

PORT, WEB = 7697, 7689
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"
LAT, LON = 49.5, 8.45
SEEN = {"ra": 0.0, "dec": 50.0}   # what the stand-in camera sees, JNow hours / degrees
NEAR = 3.0                        # arcmin: "at the place"
MOVED = 30.0                      # arcmin: a hand move at least this far


def sep_arcmin(a, b):
    ra1, d1, ra2, d2 = math.radians(a[0] * 15), math.radians(a[1]), math.radians(b[0] * 15), math.radians(b[1])
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(ra1 - ra2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) * 60


class PiFinder(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def answer(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        ra, dec = jnow_to_j2000(SEEN["ra"] * 15.0, SEEN["dec"])
        now = time.time() - 0.3
        self.answer({"solution": {"solve_source": "CAM", "last_solve_success": now, "last_solve_attempt": now, "RA": ra, "Dec": dec,
                                  "Matches": 108, "Prob": 2e-148}, "location": {}})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.answer({})


def send(xml):
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(xml.encode())
    time.sleep(0.5)
    s.close()


def goto(device, ra, dec):
    """A GoTo on a Telescope Simulator: ON_COORD_SET and the coordinates over ONE connection (otherwise it can run as a Sync)."""
    send(('<newSwitchVector device="%s" name="ON_COORD_SET"><oneSwitch name="TRACK">On</oneSwitch><oneSwitch name="SLEW">Off</oneSwitch>'
          '<oneSwitch name="SYNC">Off</oneSwitch></newSwitchVector><newNumberVector device="%s" name="EQUATORIAL_EOD_COORD">'
          '<oneNumber name="RA">%f</oneNumber><oneNumber name="DEC">%f</oneNumber></newNumberVector>') % (device, device, ra, dec))


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build", "indi_pifinder_mount_bridge"))
    web = ThreadingHTTPServer(("127.0.0.1", WEB), PiFinder)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    late.PORT = PORT
    results, messages = [], []
    with tempfile.TemporaryDirectory(prefix="bridge-pushto-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        late.write_config(tmp)
        config = os.path.join(tmp, ".indi", "PiFinder Mount Bridge_config.xml")
        with open(config) as f:
            text = f.read().replace(">pifinder.invalid<", ">127.0.0.1:%d/x<" % WEB)
        with open(config, "w") as f:
            f.write(text)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pipe = os.open(fifo, os.O_RDWR)
        stop = threading.Event()

        def command(line):
            os.write(pipe, (line + "\n").encode())

        def read(device, name):
            try:
                return indi_client.get_properties(device=device, port=PORT, timeout=6, stop_after={name}).get(device, {}).get(name)
            except indi_client.INDIClientError:
                return None

        def until(what, seconds):
            end = time.time() + seconds
            while time.time() < end:
                if what():
                    return True
                time.sleep(1)
            return False

        def switch(device, name, element):
            indi_client.set_switch(device, name, element, port=PORT)

        def position(device=MOUNT):
            e = (read(device, "EQUATORIAL_EOD_COORD") or {}).get("elements", {})
            return float(e.get("RA", "nan")), float(e.get("DEC", "nan"))

        def resting():
            return (read(MOUNT, "EQUATORIAL_EOD_COORD") or {}).get("state") != "Busy"

        def count(part, since=0):
            return sum(part in m for m in messages[since:])

        def check(name, ok, text=""):
            results.append(ok)
            print("%s %s %s" % ("ok  " if ok else "FAIL", name, text), flush=True)

        def camera():
            while not stop.is_set():
                ra, dec = position()
                if not math.isnan(ra):
                    SEEN.update(ra=ra, dec=dec)
                time.sleep(0.5)

        def hand_move(seconds=4):
            switch(MOUNT, "TELESCOPE_SLEW_RATE", "3x")
            switch(MOUNT, "TELESCOPE_MOTION_NS", "MOTION_NORTH")
            time.sleep(seconds)
            send(('<newSwitchVector device="%s" name="TELESCOPE_MOTION_NS"><oneSwitch name="MOTION_NORTH">Off</oneSwitch>'
                  '<oneSwitch name="MOTION_SOUTH">Off</oneSwitch></newSwitchVector>\n') % MOUNT)

        def horizon_cross():
            e = (read(BRIDGE, "HELD_TARGET_HORIZON_STATUS") or {}).get("elements", {})
            return float(e.get("ALTITUDE_DEG", "nan")), float(e.get("AZIMUTH_DEG", "nan"))

        def wait_reposition(start):
            return until(lambda: count("External reposition confirmed", start) >= 1 and resting(), 90)

        threading.Thread(target=late.collect_messages, args=(messages,), daemon=True).start()
        try:
            command('start %s -n "%s"' % (binary, BRIDGE))
            command('start indi_simulator_telescope -n "%s"' % PIFINDER)
            command('start indi_simulator_telescope -n "%s"' % MOUNT)
            if not until(lambda: read(MOUNT, "CONNECTION"), 20) or not until(lambda: read(BRIDGE, "BRIDGE_SETTINGS"), 20):
                raise SystemExit("drivers did not appear")
            if read(BRIDGE, "BRIDGE_SETTINGS")["elements"]["INDISERVER_PORT"] != str(PORT):
                raise SystemExit("refused: the test Bridge would connect to the running indiserver")
            switch(PIFINDER, "CONNECTION", "CONNECT")
            switch(MOUNT, "CONNECTION", "CONNECT")
            time.sleep(3)
            for device in (MOUNT, PIFINDER):
                indi_client.set_number(device, "GEOGRAPHIC_COORD", {"LAT": LAT, "LONG": LON, "ELEV": 100}, port=PORT)
                indi_client.set_text(device, "TIME_UTC", {"UTC": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), "OFFSET": "0"},
                                     port=PORT)
            time.sleep(1)
            goto(MOUNT, (lst_hours(LON) - 1.5) % 24, 45.0)
            time.sleep(2)
            until(resting, 90)
            threading.Thread(target=camera, daemon=True).start()
            switch(BRIDGE, "CONNECTION", "CONNECT")
            until(lambda: read(BRIDGE, "BRIDGE_MODE"), 20)
            time.sleep(3)
            switch(BRIDGE, "BRIDGE_MODE", "MODE_GOTO_FORWARD")
            time.sleep(8)

            # 1. Push-to A on PiFinder
            a = ((lst_hours(LON) + 0.5) % 24, 60.0)
            start = len(messages)
            goto(PIFINDER, *a)
            ok = until(lambda: sep_arcmin(position(), a) <= NEAR and resting(), 150)
            time.sleep(8)
            check("1 a push-to on PiFinder brings the mount to A", ok and sep_arcmin(position(), a) <= NEAR,
                  "(%.1f' from A)" % sep_arcmin(position(), a))
            cross_a = horizon_cross()

            # 2. by hand to B: held, not pulled back
            start = len(messages)
            hand_move()
            confirmed = wait_reposition(start)
            b = position()
            time.sleep(20)
            check("2 a hand move is taken and held, the mount stays there", confirmed and sep_arcmin(b, a) >= MOVED and
                  sep_arcmin(position(), b) <= NEAR,
                  "(confirmed %s, B %.1f' from A, 20 s later %.1f' from B)" % (confirmed, sep_arcmin(b, a), sep_arcmin(position(), b)))
            push = (read(BRIDGE, "PUSH_TO_TARGET") or {}).get("elements", {})
            cross = horizon_cross()
            check("6 after the hand move PUSH_TO_TARGET and the blue cross stay on A",
                  "RA" in push and abs(cross[0] - cross_a[0]) < 1.0 and abs(cross[1] - cross_a[1]) < 1.0,   # B is 10 deg away; A moves on in the sky
                  "(PUSH_TO_TARGET %s, cross alt/az %.2f/%.2f, at A %.2f/%.2f)" %
                  ("present" if "RA" in push else "missing", cross[0], cross[1], cross_a[0], cross_a[1]))

            # 3. Send Push-To to PiFinder: the PiFinder device gets A, the mount stays at B
            switch(BRIDGE, "MANUAL_TRIGGER", "TRIGGER_ALIGN_HELD")
            until(lambda: sep_arcmin(position(PIFINDER), a) <= NEAR, 90)
            time.sleep(5)
            check("3 Send Push-To to PiFinder sends A, the mount stays at B",
                  sep_arcmin(position(PIFINDER), a) <= NEAR and sep_arcmin(position(), b) <= NEAR,
                  "(PiFinder device %.1f' from A, mount %.1f' from B)" % (sep_arcmin(position(PIFINDER), a), sep_arcmin(position(), b)))

            # 4. Goto Push-To: back to A
            switch(BRIDGE, "MANUAL_TRIGGER", "TRIGGER_GOTO_HELD")
            ok = until(lambda: sep_arcmin(position(), a) <= NEAR and resting(), 150)
            time.sleep(5)
            check("4 Goto Push-To brings the mount back to A", ok and sep_arcmin(position(), a) <= NEAR,
                  "(%.1f' from A, %.1f' from B)" % (sep_arcmin(position(), a), sep_arcmin(position(), b)))

            # 5. by hand to C, then Revert to Push-To: back to A
            start = len(messages)
            hand_move()
            wait_reposition(start)
            c = position()
            time.sleep(5)
            switch(BRIDGE, "REPOSITION_CONFIRM", "REPOSITION_CONFIRM_NO")
            ok = until(lambda: sep_arcmin(position(), a) <= NEAR and resting(), 150)
            time.sleep(5)
            check("5 Revert to Push-To after another hand move brings the mount back to A",
                  ok and sep_arcmin(c, a) >= MOVED and sep_arcmin(position(), a) <= NEAR,
                  "(C %.1f' from A, now %.1f' from A)" % (sep_arcmin(c, a), sep_arcmin(position(), a)))
        finally:
            stop.set()
            if not results or not all(results):
                print("\n".join(messages[-50:]))
            os.close(pipe)
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
            web.shutdown()
    return 0 if len(results) == 6 and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
