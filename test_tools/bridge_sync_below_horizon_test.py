#!/usr/bin/env python3
"""#834 step 6: "Sync anyway" below the horizon - the Mount Bridge's one-time switch ARM_SYNC_BELOW_HORIZON.

    python3 test_tools/bridge_sync_below_horizon_test.py [path/to/indi_pifinder_mount_bridge]

Same setup as bridge_set_position_test.py (own indiserver on port 7682, the Bridge in the GoTo coupling, a Telescope Simulator as the
mount, a stand-in PiFinder web server). Nothing real is touched. The mount starts 40 degrees high.

1. Without the switch, a Sync to explicit coordinates 20 degrees below the horizon is refused: the mount keeps its position.
2. With the switch on, the same Sync is sent: the mount reports the position below the horizon and never slews.
3. The switch is used up: the next such Sync is refused again, and the switch is off.
4. A switch that is older than 60 s does nothing: refused.
5. The switch only covers the Sync to explicit coordinates: with the switch on, "The telescope points here" (TRIGGER_SET_POSITION)
   below the horizon is still refused.
6. A Sync to explicit coordinates above the horizon works as before, with and without the switch.
"""
import json
import math
import os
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
from pifinder_sky_follow import jnow_to_j2000  # noqa: E402

PORT, WEB = 7682, 7681
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"
LAT, LON = 49.5, 8.45
SEEN = {"ra": 0.0, "dec": 50.0}   # what the stand-in camera sees, JNow hours / degrees
NEAR = 3.0                        # arcmin


def sep_arcmin(a, b):
    ra1, d1, ra2, d2 = math.radians(a[0] * 15), math.radians(a[1]), math.radians(b[0] * 15), math.radians(b[1])
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(ra1 - ra2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) * 60


def goto_lines(lines):
    """Lines in which the Bridge sends (or tries to send) a GoTo - not warnings that only mention the word."""
    return [m for m in lines if "(TRACK)" in m or "re-issue Goto" in m or ("Goto" in m and "sent to mount" in m) or "Manual TRACK" in m]


def j2000_hours(ra_h, dec):
    ra, d = jnow_to_j2000(ra_h * 15.0, dec)
    return ra / 15.0, d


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


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build", "indi_pifinder_mount_bridge"))
    web = ThreadingHTTPServer(("127.0.0.1", WEB), PiFinder)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    late.PORT = PORT
    results, messages, states = [], [], []
    with tempfile.TemporaryDirectory(prefix="bridge-syncbelow-") as tmp:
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

        def altaz(p):
            return indi_client.equatorial_to_horizontal(p[0], p[1], LAT, LON, time.time())

        def count(part, since=0):
            return sum(part in m for m in messages[since:])

        def check(name, ok, text=""):
            results.append(ok)
            print("%s %s %s" % ("ok  " if ok else "FAIL", name, text), flush=True)

        def camera():
            while not stop.is_set():
                prop = read(MOUNT, "EQUATORIAL_EOD_COORD") or {}
                e = prop.get("elements", {})
                if "RA" in e:
                    SEEN.update(ra=float(e["RA"]), dec=float(e["DEC"]))
                    states.append(prop.get("state"))
                time.sleep(0.3)

        def armed():
            return (read(BRIDGE, "ARM_SYNC_BELOW_HORIZON_P") or {}).get("elements", {}).get("ARM_SYNC_BELOW_HORIZON") == "On"

        def sync_to(alt, az, trigger="TRIGGER_SYNC_TO_COORDS"):
            ra, dec = indi_client.horizontal_to_equatorial(alt, az, LAT, LON, time.time())
            indi_client.set_number(BRIDGE, "SYNC_TO_COORDS", {"RA": ra, "DEC": dec}, port=PORT)
            switch(BRIDGE, "MANUAL_TRIGGER", trigger)
            return ra, dec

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
            high = indi_client.horizontal_to_equatorial(40.0, 180.0, LAT, LON, time.time())
            switch(MOUNT, "ON_COORD_SET", "SYNC")
            indi_client.set_number(MOUNT, "EQUATORIAL_EOD_COORD", {"RA": high[0], "DEC": high[1]}, port=PORT)
            switch(MOUNT, "ON_COORD_SET", "TRACK")
            time.sleep(2)
            threading.Thread(target=camera, daemon=True).start()
            switch(BRIDGE, "CONNECTION", "CONNECT")
            until(lambda: read(BRIDGE, "BRIDGE_MODE"), 20)
            time.sleep(3)
            switch(BRIDGE, "BRIDGE_MODE", "MODE_GOTO_FORWARD")
            until(lambda: (read(BRIDGE, "OBSERVER_LOCATION") or {}).get("state") in ("Ok", "Busy"), 30)
            time.sleep(8)
            if read(BRIDGE, "ARM_SYNC_BELOW_HORIZON_P") is None:
                check("0 the Bridge has the switch ARM_SYNC_BELOW_HORIZON", False, "(property missing: an old binary)")
                return 1
            start_pos = position()

            # 1. refused without the switch
            since = len(messages)
            sync_to(-20.0, 90.0)
            until(lambda: count("Refusing to send", since), 10)
            time.sleep(3)
            check("1 without the switch a Sync 20 deg below the horizon is refused, the mount stays",
                  count("Refusing to send", since) >= 1 and sep_arcmin(position(), start_pos) <= NEAR,
                  "(refused %d, mount %.1f' from where it was)" % (count("Refusing to send", since), sep_arcmin(position(), start_pos)))

            # 2. with the switch it is sent, nothing moves
            since, first_state = len(messages), len(states)
            switch(BRIDGE, "ARM_SYNC_BELOW_HORIZON_P", "ARM_SYNC_BELOW_HORIZON")
            time.sleep(1)
            was_armed = armed()
            want = sync_to(-20.0, 90.0)
            ok = until(lambda: sep_arcmin(position(), want) <= NEAR, 15)
            alt = altaz(position())[0]
            check("2 with the switch the Sync is sent: the mount reports Alt %.1f and never slewed" % alt,
                  was_armed and ok and alt < -15 and "Busy" not in states[first_state:] and count("confirmed this one Sync", since) == 1,
                  "(armed %s, taken %s, states %s, logged %d)" % (was_armed, ok, sorted(set(states[first_state:])),
                                                                  count("confirmed this one Sync", since)))

            # 3. used up
            time.sleep(2)
            before = position()
            since = len(messages)
            sync_to(-25.0, 270.0)
            until(lambda: count("Refusing to send", since), 10)
            time.sleep(3)
            check("3 the switch is used up: the next Sync below the horizon is refused and the switch is off",
                  count("Refusing to send", since) >= 1 and not armed() and sep_arcmin(position(), before) <= NEAR,
                  "(refused %d, armed %s)" % (count("Refusing to send", since), armed()))

            # 4. expired
            switch(BRIDGE, "ARM_SYNC_BELOW_HORIZON_P", "ARM_SYNC_BELOW_HORIZON")
            time.sleep(63)
            before = position()
            since = len(messages)
            sync_to(-25.0, 270.0)
            until(lambda: count("Refusing to send", since), 10)
            time.sleep(3)
            check("4 a switch older than 60 s does nothing", count("Refusing to send", since) >= 1 and sep_arcmin(position(), before) <= NEAR,
                  "(refused %d, switch still on: %s)" % (count("Refusing to send", since), armed()))

            # 5. only the explicit-coordinates Sync is covered
            switch(BRIDGE, "ARM_SYNC_BELOW_HORIZON_P", "ARM_SYNC_BELOW_HORIZON")
            time.sleep(1)
            before = position()
            since = len(messages)
            sync_to(-30.0, 0.0, "TRIGGER_SET_POSITION")
            until(lambda: count("Refusing to send", since) or count("refused the Sync", since), 10)
            time.sleep(3)
            check("5 with the switch on, 'The telescope points here' below the horizon is still refused",
                  count("Refusing to send", since) >= 1 and sep_arcmin(position(), before) <= NEAR,
                  "(refused %d)" % count("Refusing to send", since))
            switch(BRIDGE, "ARM_SYNC_BELOW_HORIZON_P", "ARM_SYNC_BELOW_HORIZON")  # whatever is left of it

            # 6. above the horizon as before
            since = len(messages)
            want = sync_to(35.0, 200.0)
            ok = until(lambda: sep_arcmin(position(), want) <= NEAR, 15)
            check("6 a Sync above the horizon works as before", ok and count("confirmed this one Sync", since) == 0,
                  "(taken %s)" % ok)
        finally:
            stop.set()
            if not results or not all(results):
                print("\n".join(messages[-60:]))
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
