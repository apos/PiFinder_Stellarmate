#!/usr/bin/env python3
"""A landing correction adds no point to the mount's alignment model (#744, #747 §6).

    python3 test_tools/bridge_landing_correction_test.py [path/to/indi_pifinder_mount_bridge]

Own indiserver (port 7686, own HOME) with the Bridge in the GoTo coupling, a Telescope Simulator as the mount (alignment subsystem on,
"SVD Math Plugin", as the simulator profile), a second one standing in for the PiFinder device, and a stand-in PiFinder web server
(port 7685). The stand-in camera sees the scope where the mount reports itself plus the landing error of the simulated sky
("typical": a GoTo of 45 deg lands 8' east and 5' north, other slews in proportion, at least 5 % and at most 1.5 times of that;
test_tools/pifinder_sky_follow.py landing_error()). Nothing real is touched.

Four GoTos to targets spread over the sky. Expected with the Bridge of #747 §6: every GoTo ends on its target, the corrections are
shifted GoTos, and the model has as many points at the end as at the start. The Bridge before it synced at every target and the
model grew by one point per target (the cause of #744): checks 2 and 3 fail there. Check 5: the Target the Bridge shows
(TARGET_STATUS) stays the one that was sent - the shifted GoTo it sends to the mount is not a Target (it showed the shifted point
before, up to the landing error beside the target).

Then the same with the simulator copied under another executable name, standing in for a real mount driver that publishes the
same point set (SkyWatcher Alt-Az, AstroTrac, Digital Setting Circle): the Bridge must keep the Sync there (check 4), because the
shifted GoTo was measured only on the Telescope Simulator.
"""
import json
import shutil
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
import gsc_sim  # noqa: E402
import indi_client  # noqa: E402
import bridge_late_mount_test as late  # noqa: E402
from mount_model_check import lst_hours  # noqa: E402
import pifinder_sky_follow as follow  # noqa: E402
from pifinder_sky_follow import jnow_to_j2000  # noqa: E402

PORT, WEB = 7686, 7685
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"
LAT, LON = 49.5, 8.45
TYPICAL = (8.0, -5.0)                  # gsc_sim "typical": arcmin east, north for a 45 deg GoTo
PLACES = ((-1.0, 55.0), (1.2, 40.0), (0.3, 70.0), (-0.6, 30.0))   # hours from the meridian, Dec
SEEN = {"ra": 0.0, "dec": 50.0}        # what the camera sees, JNow hours / degrees
SHIFT, SYNCED = "sent a shifted Goto, no Sync", "synced and re-issued Goto"
SAME_TARGET = 0.1                      # arcmin: the shown Target is the sent one (the last shifted GoTo of a target lies only 0.6' beside it)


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


def goto(device, ra, dec):
    """A GoTo on a Telescope Simulator: ON_COORD_SET and the coordinates over ONE connection (otherwise it can run as a Sync)."""
    msg = ('<newSwitchVector device="%s" name="ON_COORD_SET"><oneSwitch name="TRACK">On</oneSwitch><oneSwitch name="SLEW">Off</oneSwitch>'
           '<oneSwitch name="SYNC">Off</oneSwitch></newSwitchVector><newNumberVector device="%s" name="EQUATORIAL_EOD_COORD">'
           '<oneNumber name="RA">%f</oneNumber><oneNumber name="DEC">%f</oneNumber></newNumberVector>') % (device, device, ra, dec)
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(msg.encode())
    time.sleep(0.5)
    s.close()


def session(binary, mount_exec, places, expect_shift, results):
    """One indiserver with the Bridge, the mount `mount_exec` and the PiFinder stand-in; GoTos to `places`."""
    messages = []
    with tempfile.TemporaryDirectory(prefix="bridge-landing-") as tmp:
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

        def position():
            e = (read(MOUNT, "EQUATORIAL_EOD_COORD") or {}).get("elements", {})
            return float(e.get("RA", "nan")), float(e.get("DEC", "nan"))

        def points():
            e = (read(MOUNT, "ALIGNMENT_POINTSET_SIZE") or {}).get("elements", {})
            return int(float(e.get("ALIGNMENT_POINTSET_SIZE", "-1")))

        def count(part, since=0):
            return sum(part in m for m in messages[since:])

        def check(name, ok, text=""):
            results.append(ok)
            print("%s %s %s" % ("ok  " if ok else "FAIL", name, text), flush=True)

        def camera():
            """Where the scope really points, as the simulated sky computes it (pifinder_sky_follow.follow()): the mount's report
            plus an offset; every finished slew sets the offset to its landing error, a Sync (a jump of the report) leaves the real
            position where it is."""
            watcher = follow.MountWatcher(MOUNT, "127.0.0.1", PORT)
            watcher.start()
            until(lambda: watcher.position is not None, 20)
            offset, seen_slews, prev_look = (0.0, 0.0), watcher.slew_count, None
            while not stop.is_set() and watcher.is_alive():
                ra_h, dec, state = watcher.position
                look = (ra_h * 15.0, dec, state)
                offset, _jump = follow.absorb_sync(prev_look, look, offset)
                prev_look = look
                if watcher.slew_count > seen_slews and state != "Busy":
                    seen_slews = watcher.slew_count
                    frm = watcher.slew_from
                    slew = follow.angular_sep_deg(frm[0] * 15.0, frm[1], ra_h * 15.0, dec) if frm else None
                    offset = follow.landing_error(TYPICAL, slew)
                ra, dec_seen = follow.offset_position(ra_h * 15.0, dec, *offset)
                SEEN.update(ra=ra / 15.0, dec=dec_seen)
                time.sleep(0.25)

        threading.Thread(target=late.collect_messages, args=(messages,), daemon=True).start()
        try:
            command('start %s -n "%s"' % (binary, BRIDGE))
            command('start indi_simulator_telescope -n "%s"' % PIFINDER)
            command('start %s -n "%s"' % (mount_exec, MOUNT))
            if not until(lambda: read(MOUNT, "CONNECTION"), 20) or not until(lambda: read(BRIDGE, "BRIDGE_SETTINGS"), 20):
                raise SystemExit("drivers did not appear")
            if read(BRIDGE, "BRIDGE_SETTINGS")["elements"]["INDISERVER_PORT"] != str(PORT):
                raise SystemExit("refused: the test Bridge would connect to the running indiserver")
            switch(PIFINDER, "CONNECTION", "CONNECT")
            switch(MOUNT, "CONNECTION", "CONNECT")
            time.sleep(3)
            indi_client.set_number(MOUNT, "GEOGRAPHIC_COORD", {"LAT": LAT, "LONG": LON, "ELEV": 100}, port=PORT)
            indi_client.set_text(MOUNT, "TIME_UTC", {"UTC": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), "OFFSET": "0"},
                                 port=PORT)
            time.sleep(1)
            for prop, element in gsc_sim.SIMULATOR_MODEL_SWITCHES:
                switch(MOUNT, prop, element)
                time.sleep(1)
            goto(MOUNT, (lst_hours(LON) - 0.2) % 24, 50.0)
            time.sleep(2)
            until(lambda: (read(MOUNT, "EQUATORIAL_EOD_COORD") or {}).get("state") != "Busy", 90)
            SEEN.update(ra=position()[0], dec=position()[1])
            threading.Thread(target=camera, daemon=True).start()
            switch(BRIDGE, "CONNECTION", "CONNECT")
            until(lambda: read(BRIDGE, "BRIDGE_MODE"), 20)
            time.sleep(3)
            switch(BRIDGE, "BRIDGE_MODE", "MODE_GOTO_FORWARD")
            time.sleep(8)
            threshold = float((read(BRIDGE, "DRIFT_THRESHOLD") or {}).get("elements", {}).get("THRESHOLD_ARCMIN", "5"))
            before, start = points(), len(messages)
            misses, shown = [], []
            for index, (hours, dec) in enumerate(places):
                target = ((lst_hours(LON) + hours) % 24, dec)
                # Every second target goes to the mount, as KStars sends it: the mount's own target is then the newest one the
                # Bridge knows, and a shifted GoTo of its own would replace it (the others go to the PiFinder device).
                goto(MOUNT if expect_shift and index % 2 else PIFINDER, *target)
                time.sleep(5)

                def settled():
                    return (sep_arcmin((SEEN["ra"], SEEN["dec"]), target) <= threshold and
                            (read(MOUNT, "EQUATORIAL_EOD_COORD") or {}).get("state") != "Busy" and
                            count("Arrival verified", start) > len(misses))
                until(settled, 150)
                time.sleep(4)
                misses.append(sep_arcmin((SEEN["ra"], SEEN["dec"]), target))
                status = (read(BRIDGE, "TARGET_STATUS") or {}).get("elements", {})
                try:
                    shown.append(sep_arcmin((float(status["RA"]), float(status["DEC"])), target))
                except (KeyError, ValueError):
                    shown.append(math.inf)   # no Target shown: never a pass
                print("      target RA %.3fh Dec %.0f: camera %.1f' beside it, model points %d" % (target[0], dec, misses[-1], points()),
                      flush=True)
            after = points()
            if expect_shift:
                check("1 every GoTo ends on its target", all(m <= threshold for m in misses),
                      "(%s, threshold %.1f')" % (", ".join("%.1f'" % m for m in misses), threshold))
                check("2 the corrections were shifted GoTos, no Sync", count(SHIFT, start) >= 1 and count(SYNCED, start) == 0,
                      "(shifted %d, synced %d)" % (count(SHIFT, start), count(SYNCED, start)))
                check("3 the model has as many points as before", before >= 0 and after == before, "(%d -> %d)" % (before, after))
                check("5 the Target stays the one that was sent, not the shifted point", all(s <= SAME_TARGET for s in shown),
                      "(TARGET_STATUS %s beside it, %d shifted GoTos)" % (", ".join("%.1f'" % s for s in shown), count(SHIFT, start)))
            else:
                check("4 another driver with an alignment model (the simulator under another name) keeps the Sync",
                      count(SYNCED, start) >= 1 and count(SHIFT, start) == 0 and all(m <= threshold for m in misses),
                      "(shifted %d, synced %d, %s)" % (count(SHIFT, start), count(SYNCED, start),
                                                       ", ".join("%.1f'" % m for m in misses)))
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


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build",
                                                               "indi_pifinder_mount_bridge"))
    web = ThreadingHTTPServer(("127.0.0.1", WEB), PiFinder)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    late.PORT = PORT
    results = []
    try:
        session(binary, "indi_simulator_telescope", PLACES, True, results)
        # A real mount driver with an alignment model (SkyWatcher Alt-Az, AstroTrac, ...) cannot run here: the simulator under
        # another executable name stands in for it - same point set, other DRIVER_EXEC.
        with tempfile.TemporaryDirectory(prefix="bridge-landing-other-") as other:
            exec_path = os.path.join(other, "indi_other_alignment_mount")
            shutil.copy(shutil.which("indi_simulator_telescope"), exec_path)
            session(binary, exec_path, PLACES[:2], False, results)
    finally:
        web.shutdown()
    return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
