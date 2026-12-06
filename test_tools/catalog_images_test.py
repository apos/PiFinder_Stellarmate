#!/usr/bin/env python3
"""Offline test of gui_installer/catalog_images.py (download of PiFinder's object images from the Control Center).

No network, no systemd, no PiFinder: every path points into a temporary directory, systemctl/systemd-run are replaced by a fake
runner, the image server check by a stub. Checks:
  1. counting: total from the object database, present = POSS pictures on disk, size of all pictures
  2. cut-off pictures (no JPEG end marker) written since the run began are removed, older and complete ones stay
  3. start refuses without PiFinder, with too little free space, and without the image server; otherwise it starts the unit
  4. stop stops the unit and removes cut-off pictures
  5. status settles a run that ended on its own (RC from the log) and removes its cut-off pictures
  6. "Don't ask again" is remembered
  7. the Control Center serves the four routes
    python3 test_tools/catalog_images_test.py
"""
import os
import sqlite3
import sys
import tempfile
import time
import types
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
import catalog_images as ci  # noqa: E402

failed = 0


def ok(cond, msg):
    global failed
    print(("ok:   " if cond else "FAIL: ") + msg)
    if not cond:
        failed += 1


JPEG = b"\xff\xd8" + b"x" * 100 + b"\xff\xd9"
CUT = b"\xff\xd8" + b"x" * 50


class FakeRun:
    def __init__(self):
        self.calls = []
        self.active = False

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        out = ""
        if cmd[:3] == ["systemctl", "--user", "is-active"]:
            out = "active\n" if self.active else "inactive\n"
        elif cmd[:3] == ["systemctl", "--user", "stop"]:
            self.active = False
        elif cmd[0] == "systemd-run":
            self.active = True
        return types.SimpleNamespace(returncode=0, stdout=out, stderr="")


def setup(tmp):
    tmp = Path(tmp)
    ci.PF_PYTHON_DIR = tmp / "PiFinder" / "python"
    ci.PF_PYTHON = ci.PF_PYTHON_DIR / ".venv" / "bin" / "python"
    ci.PF_PYTHON.parent.mkdir(parents=True)
    ci.PF_PYTHON.write_text("")
    ci.PF_OBJECTS_DB = tmp / "objects.db"
    conn = sqlite3.connect(ci.PF_OBJECTS_DB)
    conn.execute("CREATE TABLE object_images (object_id INTEGER, image_name TEXT)")
    conn.executemany("INSERT INTO object_images VALUES (?, ?)",
                     [(i, f"img_{i}") for i in range(10)] + [(99, ""), (100, "img_3")])
    conn.commit()
    conn.close()
    ci.IMAGE_DIR = tmp / "catalog_images"
    for d in range(10):
        (ci.IMAGE_DIR / str(d)).mkdir(parents=True)
    ci.STATE_PATH = tmp / ".pfsm" / "catalog_images.json"
    ci.LOG_PATH = tmp / ".pfsm" / "catalog_images.log"
    ci._cache.update(count_at=0.0, count=None, size_at=0.0, size=None, total=None)


def put(name, data, age=0.0):
    p = ci.IMAGE_DIR / name.rsplit("_", 1)[0][-1] / name
    p.write_bytes(data)
    if age:
        t = time.time() - age
        os.utime(p, (t, t))
    return p


with tempfile.TemporaryDirectory() as tmp:
    setup(tmp)
    print("-- 1. counting")
    ok(ci.total_images() == 10, "total: 10 distinct, non-empty image names")
    put("img_0_POSS.jpg", JPEG); put("img_0_SDSS.jpg", JPEG); put("img_1_POSS.jpg", JPEG)
    ok(ci.present_images(max_age=0) == 2, "present: 2 POSS pictures (the SDSS one is not counted)")
    ok(ci.images_size(max_age=0) == 3 * len(JPEG), "size: all three pictures")

    print("-- 2. cut-off pictures")
    old_cut = put("img_2_POSS.jpg", CUT, age=3600)
    new_cut = put("img_3_POSS.jpg", CUT)
    new_good = put("img_4_POSS.jpg", JPEG)
    empty = put("img_5_SDSS.jpg", b"")
    removed = ci.remove_cut_off_files(time.time() - 60)
    ok(sorted(Path(p).name for p in removed) == ["img_3_POSS.jpg", "img_5_SDSS.jpg"], "removes the new cut-off and the empty picture")
    ok(old_cut.exists(), "keeps a picture older than the run (not written by it)")
    ok(new_good.exists(), "keeps a new complete picture")

    print("-- 3. start")
    run = FakeRun()
    ci.PF_PYTHON.unlink()
    r = ci.start(run=run, reachable=lambda: True)
    ok(not r["success"] and "Python environment" in r["error"], "refuses without PiFinder's Python environment")
    ci.PF_PYTHON.write_text("")
    real_usage = ci.shutil.disk_usage
    ci.shutil.disk_usage = lambda p: types.SimpleNamespace(total=10, used=0, free=2 * 1024 ** 3)
    r = ci.start(run=run, reachable=lambda: True)
    ok(not r["success"] and "2.0 GB free" in r["error"], "refuses with too little free space, says how much is free")
    need = ci.needed_free_bytes(10, 0, 0)
    ok(need == 10 * ci.EST_BYTES_PER_IMAGE + ci.FREE_RESERVE_BYTES, "needed space without a sample: the default estimate plus the reserve")
    ok(ci.estimate_total_bytes(1000, 500, 500 * 300_000) == 1000 * 300_000, "with enough pictures on disk their own average is used")
    ok(ci.estimate_total_bytes(1000, 10, 10 * 300_000) == 1000 * ci.EST_BYTES_PER_IMAGE, "too few pictures: the default estimate")
    ci.shutil.disk_usage = lambda p: types.SimpleNamespace(total=10, used=0, free=50 * 1024 ** 3)
    r = ci.start(run=run, reachable=lambda: False)
    ok(not r["success"] and "image server" in r["error"], "refuses when the image server cannot be reached")
    ok(not any(c[0] == "systemd-run" for c in run.calls), "no unit started by a refused start")
    r = ci.start(run=run, reachable=lambda: True)
    sr = [c for c in run.calls if c[0] == "systemd-run"]
    ok(r["success"] and len(sr) == 1, "starts one unit")
    ok(f"--unit={ci.UNIT}" in sr[0] and "-m PiFinder.get_images" in sr[0][-1] and "RC=$?" in sr[0][-1],
       "the unit runs PiFinder's get_images and appends its RC to the log")
    ok(ci._load_state().get("phase") == "running", "state: running")
    r = ci.start(run=run, reachable=lambda: True)
    ok(r.get("already_running") and len([c for c in run.calls if c[0] == "systemd-run"]) == 1, "a second start does not start a second unit")
    s = ci.status(run=run)
    ok(s["running"] and s["phase"] == "running" and s["total"] == 10, "status while running")

    print("-- 4. stop")
    cut = put("img_6_POSS.jpg", CUT)
    r = ci.stop(run=run)
    ok(r["success"] and r["cut_off_removed"] == 1 and not cut.exists(), "stop removes the picture it cut off")
    ok(["systemctl", "--user", "stop", ci.UNIT] in run.calls, "stop stops the unit")
    s = ci.status(run=run)
    ok(not s["running"] and s["phase"] == "paused", "status after stop: paused")

    print("-- 5. a run ending on its own")
    ci.start(run=run, reachable=lambda: True)
    cut = put("img_7_POSS.jpg", CUT)
    ci.LOG_PATH.write_text("Downloading images: 100%\nRC=0\n")
    run.active = False
    s = ci.status(run=run)
    ok(s["phase"] == "finished" and s["rc"] == 0, "finished with RC 0 read from the log")
    ok(not cut.exists(), "its cut-off picture is removed")
    ci.start(run=run, reachable=lambda: True)
    ci.LOG_PATH.write_text("RC=0\nTraceback ...\nRC=1\n")
    run.active = False
    s = ci.status(run=run)
    ok(s["phase"] == "finished" and s["rc"] == 1, "a failed run reports the last RC (1)")
    ci.start(run=run, reachable=lambda: True)
    st = ci._load_state(); st["started_at"] = time.time() + 5; ci._save_state(st)   # the log is older than this run
    run.active = False
    s = ci.status(run=run)
    ok(s["phase"] == "interrupted" and s["rc"] is None, "killed with its wrapper (no RC since the start): interrupted, the old RC is not taken")

    print("-- 6. don't ask again")
    ok(not ci.status(run=run)["dont_ask"], "not set at first")
    ci.set_dont_ask(True)
    ok(ci.status(run=run)["dont_ask"], "remembered")
    ci.shutil.disk_usage = real_usage

print("-- 7. Control Center routes")
server = (REPO / "gui_installer" / "server.py").read_text()
for route in ("catalog_images_status", "catalog_images_start", "catalog_images_stop", "catalog_images_dont_ask"):
    ok(f'"/api/{route}"' in server, f"server.py serves /api/{route}")

print(f"\n{'FAILED' if failed else 'PASSED'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
