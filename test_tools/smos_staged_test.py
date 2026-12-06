#!/usr/bin/env python3
"""Offline test: a SMOS update installed but not booted yet (2026-12-07, Axel: the Control Center asks for post-update and
restore right after the update, before the reboot).

Checks, all against temporary files (no /boot, no root, no reboot):
  1. server._smos_staged_info: nothing on x86 (no cmdline.txt) and when the next boot is the running system; staged when
     rootflags=subvol= names another @system-*; boot_ok from root= (LABEL/UUID present or not); steps from the markers;
     ready only with both steps rc=0 and a resolvable root
  2. bin/functions.sh pfsm_smos_next_subvol / pfsm_mark_smos_step: reads the subvolume, writes a marker only while a
     new system is staged
  3. run_detect knows smos-post-update.sh and smos_before_reboot.sh; the Control Center serves /api/smos_before_reboot
  4. the card (status_page.html, smosStagedCard under node): yellow with one button, two-step confirm, red when the boot
     would fail, no button while running, blue "Ready to reboot" when both steps are done
    python3 test_tools/smos_staged_test.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
import server  # noqa: E402
import run_detect  # noqa: E402

failed = 0


def ok(cond, msg):
    global failed
    print(("ok:   " if cond else "FAIL: ") + msg)
    if not cond:
        failed += 1


UUID = "3c378938-6308-46c3-ad1c-d38bf43b99c8"

with tempfile.TemporaryDirectory() as tmp:
    t = Path(tmp)
    dev = t / "dev"
    (dev / "disk" / "by-uuid").mkdir(parents=True)
    (dev / "disk" / "by-label").mkdir(parents=True)
    (dev / "disk" / "by-uuid" / UUID).touch()
    (dev / "disk" / "by-label" / "SM_ROOT_NVM").touch()
    steps = t / "steps"
    steps.mkdir()
    mountinfo = t / "mountinfo"
    mountinfo.write_text("22 1 0:20 /@home /home rw - btrfs /dev/sda2 rw\n21 1 0:20 /@system-2.4.0 / rw - btrfs /dev/sda2 rw\n")
    cmd = t / "cmdline.txt"

    def info(text):
        cmd.write_text(text)
        return server._smos_staged_info(cmdline=cmd, mountinfo=mountinfo, dev=dev, steps_dir=steps)

    # 1. detection
    ok(server._smos_staged_info(cmdline=t / "none.txt", mountinfo=mountinfo, dev=dev, steps_dir=steps) is None, "x86 (no cmdline.txt): nothing")
    ok(server._running_subvol(mountinfo) == "@system-2.4.0", "running subvolume from mountinfo")
    ok(info(f"console=tty1 root=UUID={UUID} rootflags=subvol=@system-2.4.0 rw\n") is None, "next boot = running system: nothing")
    s = info(f"console=tty1 root=UUID={UUID} rootflags=subvol=@system-2.5.0,compress=zstd rw\n")
    ok(s and s["next"] == "@system-2.5.0" and s["next_version"] == "2.5.0" and s["running_version"] == "2.4.0", "staged: versions from the subvolume names")
    ok(s["boot_ok"] and not s["ready"] and s["steps"] == {"post_update": None}, "staged, UUID present: boot ok, no step done")
    s = info("console=tty1 root=LABEL=SM_ROOT rootflags=subvol=/@system-2.5.0 rw\n")
    ok(s and not s["boot_ok"] and "SM_ROOT" in s["boot_problem"] and "no disk" in s["boot_problem"], "LABEL=SM_ROOT on an _NVM disk: boot would fail")
    s = info("root=LABEL=SM_ROOT_NVM rootflags=subvol=@system-2.5.0\n")
    ok(s["boot_ok"], "a label that exists: boot ok")
    ok(set(info(f"root=UUID={UUID} rootflags=subvol=@system-2.5.0\n")["steps"]) == {"post_update"},
       "only the post-update is a step before the reboot (the restore writes into the old system)")
    (steps / "@system-2.5.0.post_update").write_text("rc=1 at=1765000000\n")
    s = info(f"root=UUID={UUID} rootflags=subvol=@system-2.5.0\n")
    ok(s["steps"]["post_update"] == {"rc": 1, "at": 1765000000} and not s["ready"], "failed post-update: not ready")
    (steps / "@system-2.5.0.post_update").write_text("rc=0 at=1765000000\n")
    ok(info(f"root=UUID={UUID} rootflags=subvol=@system-2.5.0\n")["ready"], "post-update rc=0 and root resolvable: ready to reboot")
    ok(not info("root=LABEL=SM_ROOT rootflags=subvol=@system-2.5.0\n")["ready"], "post-update done but root not resolvable: not ready")
    ok(info(f"root=UUID={UUID} rootflags=subvol=snapshot-x\n") is None, "a non-@system subvolume is not an update")

    # 2. shell markers
    home = t / "home"
    (home / "PiFinder_Stellarmate").mkdir(parents=True)
    cmd.write_text(f"root=UUID={UUID} rootflags=subvol=@system-2.6.0\n")

    def sh(body, running="@system-2.5.0"):
        script = f'source "{REPO}/bin/functions.sh"; pifinder_home="{home}"; {body}'
        env = dict(os.environ, PFSM_CMDLINE=str(cmd), PFSM_RUNNING_SUBVOL=running)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)

    ok(sh("pfsm_smos_next_subvol").stdout.strip() == "@system-2.6.0", "shell: next boot subvolume from cmdline.txt")
    sh("pfsm_mark_smos_step post_update 0")
    marker = home / ".local" / "state" / "pifinder_stellarmate" / "smos_steps" / "@system-2.6.0.post_update"
    ok(marker.is_file() and marker.read_text().startswith("rc=0 at="), "shell: marker written while a new system is staged")
    shutil.rmtree(home / ".local")
    sh("pfsm_mark_smos_step post_update 0", running="@system-2.6.0")
    ok(not (home / ".local").exists(), "shell: no marker when the next boot is the running system")
    ok(sh("PFSM_CMDLINE=/nonexistent pfsm_mark_smos_step restore 0; echo rc=$?").stdout.strip() == "rc=0", "shell: no cmdline.txt (x86): nothing, no error")

# 3. run detection and route
ok({"smos-post-update.sh", "smos_before_reboot.sh"} <= set(run_detect.SCRIPTS), "run_detect knows post-update and the wrapper")
ok(run_detect.describe({"script": "smos_before_reboot.sh", "started_at": 0, "pid": 1}).startswith("Post-update before the reboot is running"), "run_detect describes the wrapper")
src = (REPO / "gui_installer" / "server.py").read_text()
ok('"/api/smos_before_reboot"' in src and 'action == "before_reboot"' in src, "the Control Center serves /api/smos_before_reboot")
wrapper = (REPO / "bin" / "smos_before_reboot.sh").read_text()
ok("smos-post-update.sh" in wrapper and not re.search(r"^[^#\n]*bash[^#\n]*restore_after_smos_update", wrapper, re.M),
   "wrapper: runs the post-update only, never the restore (that writes into the old system)")
restore = (REPO / "bin" / "restore_after_smos_update.sh").read_text()
ok("pfsm_extra_packages" in restore.split("restore_x86()")[1] or restore.count("pfsm_extra_packages") >= 2,
   "restore installs the extra packages on a Pi too (into the new system)")
post = (REPO / "bin" / "smos-post-update.sh").read_text()
ok("Extra packages: after the reboot" in post, "post-update leaves the extra packages to the restore while a new system is staged")
unit = (REPO / "pi_config_files" / "smos-pre-reboot-fix.service").read_text()
ok("TimeoutStopSec=300" in unit and "[timing]" in post, "hook: TimeoutStopSec=300, timing in the journal")

# 4. the card under node
r = subprocess.run(["node", str(REPO / "test_tools" / "smos_staged_card_test.js")], capture_output=True, text=True)
print(r.stdout + r.stderr, end="")
ok(r.returncode == 0, "card test (smos_staged_card_test.js)")

print(f"\n{'FAILED' if failed else 'PASSED'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
