#!/usr/bin/env python3
"""A Sync through the Mount Bridge replaces the mount's alignment points nearby instead of adding one more (#747, #744).

    python3 test_tools/bridge_sync_replaces_points_test.py [path/to/indi_pifinder_mount_bridge]

Own indiserver (port 7697, own HOME) with the Bridge and two Telescope Simulators (one stands in for the PiFinder device).
The running system and PiFinder are not touched. The active mount runs the INDI alignment subsystem with the SVD plugin, as
the simulator profile does. Spread points are seeded on the mount directly; then the Bridge syncs five times within 2 deg of
one target, at places the simulator itself would not treat as the same point (see CORRECTIONS).

Checks: the point count stays at seed + 1 (each Sync replaces the one before), the far points stay, the Bridge says so.
Gegenprobe: with the old binary (e.g. /usr/bin/indi_pifinder_mount_bridge) the count grows by one per Sync and the test fails.
"""
import math
import os
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
sys.path.insert(0, HERE)
import indi_client  # noqa: E402
import bridge_late_mount_test as late  # noqa: E402

PORT = 7697
BRIDGE, PIFINDER, MOUNT = "PiFinder Mount Bridge", "PiFinder LX200", "Telescope Simulator"
LAT, LON = 50.0, 8.0
# Sync positions near the target (hours, degrees): all within 2 deg of it, each at least 0.3 deg in Dec from every other one.
# The simulator itself (INDI 2.2.5 InMemoryDatabase::RemoveSyncPoint, tolerance 0.1 %) replaces a point only when RA differs by
# less than 0.024 h AND Dec by less than 0.18 deg, or the mount direction by less than about 3.4'; these Syncs are outside that.
CORRECTIONS = [(0.010, 0.40), (-0.030, -0.50), (0.050, 1.00), (-0.060, -1.20), (0.020, 1.60)]


def lst_hours():
    jd = time.time() / 86400 + 2440587.5
    return ((18.697374558 + 24.06570982441908 * (jd - 2451545.0)) + LON / 15) % 24


def at_altitude(alt, dec, side):
    """RA of a point at this altitude and declination, east (side -1) or west (+1) of the meridian."""
    ch = (math.sin(math.radians(alt)) - math.sin(math.radians(LAT)) * math.sin(math.radians(dec))) / (
        math.cos(math.radians(LAT)) * math.cos(math.radians(dec)))
    ha = math.degrees(math.acos(max(-1.0, min(1.0, ch)))) / 15
    return (lst_hours() + side * ha) % 24, dec


def sep_arcmin(a, b):
    r1, d1, r2, d2 = math.radians(a[0] * 15), math.radians(a[1]), math.radians(b[0] * 15), math.radians(b[1])
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) * 60


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build",
                                                               "indi_pifinder_mount_bridge"))
    print("Bridge binary:", binary, flush=True)
    late.PORT = PORT
    with tempfile.TemporaryDirectory(prefix="bridge-replace-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        late.write_config(tmp)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")],
                                  env=dict(os.environ, HOME=tmp), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pipe = os.open(fifo, os.O_RDWR)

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
                time.sleep(0.5)
            return False

        def connect(device):
            if not until(lambda: read(device, "CONNECTION"), 20):
                raise SystemExit("driver %s did not appear" % device)
            indi_client.set_switch(device, "CONNECTION", "CONNECT", port=PORT)
            time.sleep(2)

        def points():
            prop = read(MOUNT, "ALIGNMENT_POINTSET_SIZE")
            return int(float(prop["elements"]["ALIGNMENT_POINTSET_SIZE"])) if prop else -1

        def position():
            prop = read(MOUNT, "EQUATORIAL_EOD_COORD")
            return float(prop["elements"]["RA"]), float(prop["elements"]["DEC"]), prop.get("state")

        def goto(target):
            indi_client.set_switch(MOUNT, "ON_COORD_SET", "TRACK", port=PORT)
            indi_client.set_number(MOUNT, "EQUATORIAL_EOD_COORD", {"RA": target[0], "DEC": target[1]}, port=PORT)
            time.sleep(1.5)
            if not until(lambda: position()[2] != "Busy", 120):
                raise SystemExit("GoTo did not finish")
            time.sleep(1.5)
            return position()[:2]

        def mount_sync(coords):
            indi_client.set_switch(MOUNT, "ON_COORD_SET", "SYNC", port=PORT)
            indi_client.set_number(MOUNT, "EQUATORIAL_EOD_COORD", {"RA": coords[0], "DEC": coords[1]}, port=PORT)
            time.sleep(2)

        def bridge_sync(coords):
            indi_client.set_number(BRIDGE, "SYNC_TO_COORDS", {"RA": coords[0], "DEC": coords[1]}, port=PORT)
            indi_client.set_switch(BRIDGE, "MANUAL_TRIGGER", "TRIGGER_SYNC_TO_COORDS", port=PORT)
            time.sleep(4)

        results, messages = [], []
        threading.Thread(target=late.collect_messages, args=(messages,), daemon=True).start()

        def check(name, ok):
            results.append(ok)
            print("%s %s" % ("ok  " if ok else "FAIL", name), flush=True)

        try:
            command('start %s -n "%s"' % (binary, BRIDGE))
            for device in (PIFINDER, MOUNT):
                command('start indi_simulator_telescope -n "%s"' % device)
            for device in (PIFINDER, MOUNT):
                connect(device)
                indi_client.set_number(device, "GEOGRAPHIC_COORD", {"LAT": LAT, "LONG": LON, "ELEV": 100}, port=PORT)
                indi_client.set_text(device, "TIME_UTC", {"UTC": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), "OFFSET": "0"},
                                     port=PORT)
                indi_client.set_switch(device, "TELESCOPE_PARK", "UNPARK", port=PORT)
                indi_client.set_switch(device, "TELESCOPE_TRACK_STATE", "TRACK_ON", port=PORT)
            indi_client.set_switch(MOUNT, "TELESCOPE_SLEW_RATE", "4x", port=PORT)
            indi_client.set_switch(MOUNT, "ALIGNMENT_SUBSYSTEM_MATH_PLUGINS", "SVD Math Plugin", port=PORT)
            indi_client.set_switch(MOUNT, "ALIGNMENT_SUBSYSTEM_MATH_PLUGIN_INITIALISE",
                                   "ALIGNMENT_SUBSYSTEM_MATH_PLUGIN_INITIALISE", port=PORT)
            indi_client.set_switch(MOUNT, "ALIGNMENT_SUBSYSTEM_ACTIVE", "ALIGNMENT SUBSYSTEM ACTIVE", port=PORT)
            if not until(lambda: read(BRIDGE, "BRIDGE_SETTINGS"), 20):
                raise SystemExit("the Bridge has no settings")
            if read(BRIDGE, "BRIDGE_SETTINGS")["elements"]["INDISERVER_PORT"] != str(PORT):
                raise SystemExit("refused: the test Bridge would connect to the running indiserver")
            connect(BRIDGE)
            time.sleep(5)

            # Points spread over the sky, all far (> 20 deg) from the target below, as they pile up over a session.
            for alt, dec, side, (dra, ddec) in ((30, 10, 1, (0.012, 0.10)), (65, 30, 1, (0.016, -0.05)),
                                                (35, 75, 1, (-0.008, 0.18)), (40, -5, 1, (0.020, 0.06))):
                spot = at_altitude(alt, dec, side)
                goto(spot)
                mount_sync((spot[0] + dra, spot[1] + ddec))
            seeded = points()
            print("seeded points: %d" % seeded, flush=True)
            check("the mount stores the seeded points", seeded == 4)

            target = at_altitude(50, 45, -1)
            counts, misses = [], []
            for n, (dra, ddec) in enumerate(CORRECTIONS, 1):
                goto(target)
                bridge_sync((target[0] + dra, target[1] + ddec))
                counts.append(points())
                landed = goto(target)
                misses.append(sep_arcmin(landed, target))
                print("Sync %d: points %d, next GoTo lands %.1f' from the target" % (n, counts[-1], misses[-1]), flush=True)
            check("each Sync replaces the one before: points stay at seed + 1 (%s)" % counts,
                  all(c == seeded + 1 for c in counts))
            replaced = [m for m in messages if "Pointing model: replaced" in m]
            check("the Bridge reports the replacement (%d of %d Syncs)" % (len(replaced), len(CORRECTIONS) - 1),
                  len(replaced) >= len(CORRECTIONS) - 1)
            check("no point set read or delete failed", not any("Pointing model: could not" in m for m in messages))
            print("note GoTo misses after each Sync ('): %s" % " ".join("%.1f" % m for m in misses), flush=True)
        finally:
            os.close(pipe)
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
        if not all(results):
            print("\n".join(messages[-30:]))
        return 0 if results and all(results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
