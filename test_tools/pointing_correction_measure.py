#!/usr/bin/env python3
"""Which landing correction keeps the telescope on target over a session: Sync, or a shifted GoTo without Sync? (#744, #747 §8 step 0)

    python3 test_tools/pointing_correction_measure.py --all [--out DIR]            every combination, in parallel, ~20 min
    python3 test_tools/pointing_correction_measure.py --strategy sync --errors landing [--port 7741] [--rounds 2]

A measurement, not a pass/fail test, and not part of run_regression.sh. Each run has its own indiserver (own port, own HOME) with one
Telescope Simulator, alignment subsystem on (SVD, as the simulator profile). The running system is not touched. Stand-ins:

- **Where the telescope really points** = the simulator's EQUATORIAL_PE ("True Pointing": the axes through its mechanical error
  model MOUNT_MODEL), plus the landing error below. PiFinder is taken as a perfect solve of that position.
- **Error kinds** (--errors):
  model    position-dependent, like a real mount: MOUNT_MODEL IH 6', ID -4', CH 3', NP 2', MA 10', ME -8'.
  landing  slew-dependent, as gui_installer/gsc_sim.py "typical" with test_tools/pifinder_sky_follow.py landing_error(): a GoTo
           of 45 deg lands 8' east and 5' south, other slews in proportion, at least 5 % and at most 1.5 times of that (what the
           simulator profile uses, and where #744 was seen).
  both     both together.
- **Strategies** (--strategy), the Bridge's arrival refinement, up to 3 corrections while the telescope is more than 1' off:
  sync     today: Sync the mount to PiFinder's position, then the same GoTo again (handleGotoForward).
  shift    interim rule #747 §6: no Sync; GoTo again to the target shifted by (target - PiFinder).
  none     no correction (reference).

A session: 10 targets spread over the sky (altitude 25 to 75 deg), visited twice (round 2 sees the model round 1 built).
Output: one "row" line per visit (true miss after the first GoTo and after the corrections, what the mount reports, model points)
and a "summary" line per run. Raw lines only; the comparison is read from them.
"""
import argparse
import math
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
import indi_client  # noqa: E402

DEV = "Telescope Simulator"
LAT, LON = 50.0, 8.0
MODEL_ERRORS = {"MM_IH": 6.0, "MM_ID": -4.0, "MM_CH": 3.0, "MM_NP": 2.0, "MM_MA": 10.0, "MM_ME": -8.0}  # arcmin
LANDING_EAST, LANDING_NORTH, LANDING_REF_DEG = 8.0, -5.0, 45.0  # gsc_sim "typical"
# As test_tools/pifinder_sky_follow.py landing_error(): never below 5 % of that error, never above 1.5 times it.
LANDING_FLOOR, LANDING_CAP = 0.05, 1.5
DONE_ARCMIN, MAX_CORRECTIONS = 1.0, 3
# (altitude, azimuth) in degrees: spread over the sky, both sides of the meridian.
SPOTS = [(40, 100), (65, 160), (30, 220), (55, 280), (75, 20), (25, 60), (45, 200), (60, 120), (35, 320), (50, 250)]


def lst_hours():
    jd = time.time() / 86400 + 2440587.5
    return ((18.697374558 + 24.06570982441908 * (jd - 2451545.0)) + LON / 15) % 24


def altaz_to_radec(alt, az):
    a, z, la = math.radians(alt), math.radians(az), math.radians(LAT)
    dec = math.asin(math.sin(a) * math.sin(la) + math.cos(a) * math.cos(la) * math.cos(z))
    ha = math.atan2(-math.sin(z) * math.cos(a), math.cos(la) * math.sin(a) - math.sin(la) * math.cos(a) * math.cos(z))
    return (lst_hours() - math.degrees(ha) / 15) % 24, math.degrees(dec)


def sep_arcmin(a, b):
    r1, d1, r2, d2 = math.radians(a[0] * 15), math.radians(a[1]), math.radians(b[0] * 15), math.radians(b[1])
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(r1 - r2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c)))) * 60


def ra_diff(a, b):
    """a - b in hours, wrapped to -12..12."""
    return (a - b + 12) % 24 - 12


class Session:
    def __init__(self, port, home, errors):
        self.port, self.errors = port, errors
        self.landing = (0.0, 0.0)  # east, north arcmin of the last finished GoTo
        self.server = subprocess.Popen(["indiserver", "-p", str(port), "-u", os.path.join(home, "sock"), "indi_simulator_telescope"],
                                       env=dict(os.environ, HOME=home), stdout=open(os.path.join(home, "server.log"), "w"),
                                       stderr=subprocess.STDOUT)

    def read(self, name):
        for _ in range(5):
            try:
                prop = indi_client.get_properties(device=DEV, port=self.port, timeout=8, stop_after={name}).get(DEV, {}).get(name)
                if prop:
                    return prop
            except indi_client.INDIClientError:
                pass
            time.sleep(1)
        raise SystemExit("cannot read %s" % name)

    def switch(self, name, element):
        indi_client.set_switch(DEV, name, element, port=self.port)

    def number(self, name, values):
        indi_client.set_number(DEV, name, values, port=self.port)

    def setup(self, plugin):
        end = time.time() + 30
        while time.time() < end:
            try:
                if indi_client.get_properties(device=DEV, port=self.port, timeout=4, stop_after={"CONNECTION"}).get(DEV):
                    break
            except indi_client.INDIClientError:
                pass
            time.sleep(1)
        self.switch("CONNECTION", "CONNECT")
        time.sleep(3)
        self.number("GEOGRAPHIC_COORD", {"LAT": LAT, "LONG": LON, "ELEV": 100})
        indi_client.set_text(DEV, "TIME_UTC", {"UTC": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()), "OFFSET": "0"}, port=self.port)
        self.switch("TELESCOPE_PARK", "UNPARK")
        self.switch("TELESCOPE_TRACK_STATE", "TRACK_ON")
        self.switch("TELESCOPE_SLEW_RATE", "4x")
        if self.errors in ("model", "both"):
            self.number("MOUNT_MODEL", MODEL_ERRORS)
        self.switch("ALIGNMENT_SUBSYSTEM_MATH_PLUGINS", plugin)
        self.switch("ALIGNMENT_SUBSYSTEM_MATH_PLUGIN_INITIALISE", "ALIGNMENT_SUBSYSTEM_MATH_PLUGIN_INITIALISE")
        self.switch("ALIGNMENT_SUBSYSTEM_ACTIVE", "ALIGNMENT SUBSYSTEM ACTIVE")
        time.sleep(2)

    def reported(self):
        e = self.read("EQUATORIAL_EOD_COORD")
        return float(e["elements"]["RA"]), float(e["elements"]["DEC"]), e.get("state")

    def truth(self):
        """Where the telescope really points: True Pointing plus the landing error of the last GoTo."""
        e = self.read("EQUATORIAL_PE")["elements"]
        ra, dec = float(e["RA_PE"]), float(e["DEC_PE"])
        east, north = self.landing
        return (ra + east / 60 / 15 / max(0.05, math.cos(math.radians(dec)))) % 24, dec + north / 60

    def goto(self, target):
        start = self.reported()
        slew = sep_arcmin(start[:2], target) / 60
        self.switch("ON_COORD_SET", "TRACK")
        self.number("EQUATORIAL_EOD_COORD", {"RA": target[0], "DEC": target[1]})
        time.sleep(1.5)
        end = time.time() + 180
        while self.reported()[2] == "Busy":
            if time.time() > end:
                raise SystemExit("GoTo did not finish")
            time.sleep(0.5)
        time.sleep(1.5)
        if self.errors in ("landing", "both"):
            f = max(LANDING_FLOOR, min(slew / LANDING_REF_DEG, LANDING_CAP))
            self.landing = (LANDING_EAST * f, LANDING_NORTH * f)

    def sync(self, position):
        self.switch("ON_COORD_SET", "SYNC")
        self.number("EQUATORIAL_EOD_COORD", {"RA": position[0], "DEC": position[1]})
        time.sleep(2)

    def points(self):
        return int(float(self.read("ALIGNMENT_POINTSET_SIZE")["elements"]["ALIGNMENT_POINTSET_SIZE"]))

    def stop(self):
        self.server.terminate()
        try:
            self.server.wait(10)
        except subprocess.TimeoutExpired:
            self.server.kill()


def run(strategy, errors, port, rounds, plugin):
    tag = "%s/%s" % (strategy, errors)
    finals = {}
    with tempfile.TemporaryDirectory(prefix="pcm-%s-%s-" % (strategy, errors)) as home:
        s = Session(port, home, errors)
        try:
            s.setup(plugin)
            print("start %s port %d plugin %s errors %s" % (tag, port, plugin, MODEL_ERRORS if errors != "landing" else "-"), flush=True)
            for rnd in range(1, rounds + 1):
                for i, (alt, az) in enumerate(SPOTS, 1):
                    target = altaz_to_radec(alt, az)
                    s.goto(target)
                    first = sep_arcmin(s.truth(), target)
                    command, n = target, 0
                    while strategy != "none" and n < MAX_CORRECTIONS and sep_arcmin(s.truth(), target) > DONE_ARCMIN:
                        seen = s.truth()  # PiFinder
                        if strategy == "sync":
                            s.sync(seen)
                            s.goto(target)
                        else:
                            command = ((command[0] + ra_diff(target[0], seen[0])) % 24, command[1] + (target[1] - seen[1]))
                            s.goto(command)
                        n += 1
                    final = sep_arcmin(s.truth(), target)
                    shown = sep_arcmin(s.reported()[:2], s.truth())
                    finals.setdefault(rnd, []).append((first, final, n))
                    print("row %s round %d target %2d alt %2d az %3d  first %6.1f'  final %6.1f'  corrections %d  "
                          "mount shows %5.1f' beside the telescope  points %d" % (tag, rnd, i, alt, az, first, final, n, shown, s.points()),
                          flush=True)
            for rnd, values in sorted(finals.items()):
                firsts, ends, ns = [v[0] for v in values], [v[1] for v in values], [v[2] for v in values]
                print("summary %s round %d  first GoTo mean %.1f' max %.1f'  after corrections mean %.1f' max %.1f'  corrections %d" %
                      (tag, rnd, sum(firsts) / len(firsts), max(firsts), sum(ends) / len(ends), max(ends), sum(ns)), flush=True)
        finally:
            s.stop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--strategy", choices=("sync", "shift", "none"), default="sync")
    ap.add_argument("--errors", choices=("model", "landing", "both"), default="landing")
    ap.add_argument("--port", type=int, default=7741)
    ap.add_argument("--rounds", type=int, default=2)
    ap.add_argument("--plugin", default="SVD Math Plugin")
    ap.add_argument("--out", default=os.path.expanduser("~/pfsm_test_logs/pointing-correction-%s" % time.strftime("%Y%m%d-%H%M%S")))
    a = ap.parse_args()
    if not a.all:
        run(a.strategy, a.errors, a.port, a.rounds, a.plugin)
        return 0
    os.makedirs(a.out, exist_ok=True)
    procs = []
    port = a.port
    for errors in ("model", "landing", "both"):
        for strategy in ("none", "sync", "shift"):
            log = os.path.join(a.out, "%s_%s.log" % (strategy, errors))
            cmd = [sys.executable, os.path.abspath(__file__), "--strategy", strategy, "--errors", errors, "--port", str(port),
                   "--rounds", str(a.rounds), "--plugin", a.plugin]
            procs.append((log, subprocess.Popen(cmd, stdout=open(log, "w"), stderr=subprocess.STDOUT)))
            port += 1
    print("9 runs, logs in %s" % a.out, flush=True)
    failed = 0
    for log, p in procs:
        failed += p.wait() != 0
    for log, _ in procs:
        with open(log) as f:
            for line in f:
                if line.startswith("summary") or "Traceback" in line or "SystemExit" in line:
                    print(line.rstrip())
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
