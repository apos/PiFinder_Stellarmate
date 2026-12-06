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
  7. the Control Center serves the routes
  8. folders to copy from: USB drives and the SMB share "Pictures" are found, this device's own folder is not
  9. copy here (import) and copy to a stick (export) with a real rsync; FAT32 refused; one job at a time; temporary files
     of a stopped rsync removed; eject unmounts the right device and refuses during a copy to that stick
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
                     [(i, f"img_{i}") for i in range(10)] + [(99, ""), (100, "img_3"), (101, "WDS12345"), (102, "WDS99")])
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
    ok(ci.total_images() == 10, "total: 10 distinct, non-empty image names; WDS double stars (no pictures on the server) not counted")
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
    ok(f"--unit={ci.UNIT}" in sr[0] and "from PiFinder import get_images" in sr[0][-1] and "download_images_concurrent" in sr[0][-1]
       and "'WDS'" in sr[0][-1] and "RC=$?" in sr[0][-1], "the unit runs PiFinder's own download functions without WDS and appends its RC")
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
for route in ("catalog_images_status", "catalog_images_start", "catalog_images_stop", "catalog_images_dont_ask",
              "catalog_images_import", "catalog_images_export", "catalog_images_eject"):
    ok(f'"/api/{route}"' in server, f"server.py serves /api/{route}")



class ExecRun(FakeRun):
    """Like FakeRun, but runs what systemd-run would run, right away: the real rsync."""
    def __call__(self, cmd, **kw):
        if cmd[0] == "systemd-run":
            self.calls.append(cmd)
            import subprocess
            subprocess.run(["bash", "-c", cmd[-1]], timeout=60)
            self.active = False
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if cmd[0] in ("sync", "lsblk", "udisksctl"):
            self.calls.append(cmd)
            out = "sdz\n" if cmd[0] == "lsblk" else ""
            return types.SimpleNamespace(returncode=0, stdout=out, stderr="")
        return super().__call__(cmd, **kw)


with tempfile.TemporaryDirectory() as tmp:
    setup(tmp)
    tmp = Path(tmp)
    media = tmp / "media"
    stick = media / "PFSM_IMG"
    fat = media / "OLDSTICK"
    sdcard = media / "bb76c316-sd"                 # built-in SD card slot (smate-lk 2026-12-06): never a USB drive
    ci.MOUNT_ROOTS = (str(media) + "/",)
    ci.SMB_PICTURES = tmp / "Pictures"
    mounts = tmp / "mounts"
    for m in (stick, fat, sdcard):
        m.mkdir(parents=True)
    mounts.write_text(f"/dev/sdz1 {stick} exfat rw 0 0\n/dev/sdy1 {fat} vfat rw 0 0\n/dev/vda2 / ext4 rw 0 0\n"
                      f"tmpfs {media}/tmp tmpfs rw 0 0\n/dev/mmcblk0p2 {sdcard} ext4 rw 0 0\n")
    ci.MOUNTS_PATH = str(mounts)

    print("-- 8. folders to copy from")
    def fill(root, names):
        for n in names:
            d = root / n[-1]
            d.mkdir(parents=True, exist_ok=True)
            (d / f"{n}_POSS.jpg").write_bytes(JPEG)
            (d / f"{n}_SDSS.jpg").write_bytes(JPEG)
    fill(stick / "PiFinder_catalog_images", [f"img_{i}" for i in range(8)])
    fill(ci.SMB_PICTURES / "catalog_images", [f"img_{i}" for i in range(3)])
    fill(ci.IMAGE_DIR, ["img_0"])
    drives = ci.mounted_drives()
    ok(sorted(d["label"] for d in drives) == ["OLDSTICK", "PFSM_IMG"], "USB drives: the two under /media, not /, tmpfs or the built-in SD card")
    ok(all(not t["path"].startswith(str(sdcard)) for t in ci.find_targets()), "the built-in SD card is no target (no Eject)")
    src = ci.find_sources(force=True)
    ok([(s["kind"], s["count"]) for s in src] == [("usb", 8), ("smb", 3)], "sources: the stick (8) before the SMB share (3)")
    ok(src[0]["label"] == "USB drive PFSM_IMG (exfat)" and src[0]["path"].endswith("PFSM_IMG/PiFinder_catalog_images"), "source label and folder")
    ci.SMB_PICTURES = ci.IMAGE_DIR.parent          # a share that is this device's own data folder must not be offered
    (ci.IMAGE_DIR.parent / "catalog_images").exists()
    ok(all(not ci._is_own_image_dir(s["path"]) for s in ci.find_sources(force=True)), "this device's own folder is never a source")
    ci.SMB_PICTURES = tmp / "Pictures"
    sticks = {s["label"]: s for s in ci.find_sticks()}
    ok(sticks["PFSM_IMG"]["ok"] and sticks["PFSM_IMG"]["count"] == 8, "stick PFSM_IMG usable, 8 images already on it")
    ok(not sticks["OLDSTICK"]["ok"] and "FAT32" in sticks["OLDSTICK"]["reason"], "FAT32 stick refused with the reason")

    print("-- 9. copy here, copy to a stick, eject")
    run = ExecRun()
    r = ci.start_import(str(tmp / "nowhere"), run=run)
    ok(not r["success"] and "not found" in r["error"], "import: a missing folder is refused")
    (tmp / "empty").mkdir()
    r = ci.start_import(str(tmp / "empty"), run=run)
    ok(not r["success"] and "No object images" in r["error"], "import: a folder without images is refused, says what is expected")
    r = ci.start_import(str(stick), run=run)          # the drive's root: its PiFinder_catalog_images is found
    ok(r["success"], "import from the stick's root starts")
    ok(ci.present_images(max_age=0) == 8, "after the real rsync: 8 images here (1 was already there)")
    ok(not any(p.name.startswith(".") for p in ci.IMAGE_DIR.rglob("*")), "no temporary files left")
    s = ci.status(run=run)
    print("   status:", {k: s[k] for k in ("job", "phase", "rc", "job_label")})
    ok(s["job"] == "import" and s["phase"] == "finished" and s["rc"] == 0 and s["job_label"].startswith("USB drive PFSM_IMG"),
       "status: import finished, RC 0, labelled with the stick")
    fill(ci.IMAGE_DIR, ["img_8", "img_9"])
    r = ci.start_export(str(fat), run=run)
    ok(not r["success"] and "FAT32" in r["error"], "export to FAT32 refused")
    r = ci.start_export(str(stick), run=run)
    ok(r["success"] and ci.present_images(stick / "PiFinder_catalog_images", max_age=0) == 10, "export: the stick now has all 10")
    s = ci.status(run=run)
    ok(s["job"] == "export" and s["job_count"] == 10 and s["job_goal"] == 10, "status: export counts the stick against this device")

    print("-- 10. copy to the SMB share or any folder (Axel 2026-12-06)")
    tg = {x["kind"]: x for x in ci.find_targets()}
    ok(tg["smb"]["ok"] and tg["smb"]["path"] == str(ci.SMB_PICTURES), 'targets: the SMB share "Pictures" is offered')
    order = [x["kind"] for x in ci.find_targets()]
    ok(order == ["usb", "usb", "smb"], "targets: the USB drives first, then the SMB share")
    r = ci.start_export(str(tmp / "does_not_exist"), run=run)
    ok(not r["success"] and r["error"] == f"{tmp / 'does_not_exist'}: the folder does not exist", "a folder that does not exist is refused, path named once")
    r = ci.start_export(str(fat / "sub") if (fat / "sub").mkdir() is None else "", run=run)
    ok(not r["success"] and "FAT32" in r["error"], "a folder on a FAT32 drive is refused")
    r = ci.start_export(str(ci.IMAGE_DIR.parent), run=run)
    ok(not r["success"] and "own image folder" in r["error"], "the folder that holds this device's own images is refused")
    r = ci.start_export(str(ci.SMB_PICTURES), run=run)
    ok(r["success"] and ci.present_images(ci.SMB_PICTURES / "PiFinder_catalog_images", max_age=0) == 10, 'copy to the SMB share: all 10 there')
    other = tmp / "elsewhere"
    other.mkdir()
    r = ci.start_export(str(other), run=run)
    ok(r["success"] and ci.present_images(other / "PiFinder_catalog_images", max_age=0) == 10 and ci.status(run=run)["job_label"] == str(other),
       "copy to any existing folder: all 10 there, labelled with the path")
    ci.SMB_PICTURES = tmp / "no_pictures"
    tg = {x["kind"]: x for x in ci.find_targets()}
    ok(not tg["smb"]["ok"] and "does not exist" in tg["smb"]["reason"], "no ~/Pictures: the SMB share is listed as not possible")
    ci.SMB_PICTURES = tmp / "Pictures"

    run2 = FakeRun()
    ci.start_import(str(stick), run=run2)
    run2.active = True
    r = ci.start_import(str(stick), run=run2)
    ok(r.get("already_running"), "the same job again: already running")
    r = ci.start_export(str(stick), run=run2)
    ok(not r["success"] and "Another copy is running (folder)" in r["error"], "another job while one runs: refused")
    r = ci.start(run=run2, reachable=lambda: True)
    ok(not r["success"] and "Pause it first" in r["error"], "the download while a copy runs: refused")
    tmpfile = ci.IMAGE_DIR / "3" / ".img_3_POSS.jpg.AbC123"
    tmpfile.write_bytes(CUT)
    r = ci.stop(run=run2)
    ok(r["success"] and not tmpfile.exists(), "stop removes rsync's temporary file")

    run3 = ExecRun()
    st = ci._load_state(); st.update(job="export", mount=str(stick), target=str(stick / "PiFinder_catalog_images")); ci._save_state(st)
    run3.active = True
    r = ci.eject(str(stick), run=run3)
    ok(not r["success"] and "still running" in r["error"], "eject refused while copying to that stick")
    run3.active = False
    r = ci.eject(str(sdcard), run=run3)
    ok(not r["success"] and "No USB drive" in r["error"], "eject refuses the built-in SD card")
    r = ci.eject(str(stick), run=run3)
    um = [c for c in run3.calls if c[:2] == ["udisksctl", "unmount"]]
    po = [c for c in run3.calls if c[:2] == ["udisksctl", "power-off"]]
    ok(r["success"] and um and um[0][-1] == "/dev/sdz1" and po and po[0][-1] == "/dev/sdz", "eject: unmounts /dev/sdz1, powers off /dev/sdz")

print(f"\n{'FAILED' if failed else 'PASSED'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
