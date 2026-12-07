#!/usr/bin/env python3
"""bin/smos_update_guard.py frees the Control Center port by itself (2026-12-06).

After the SMOS update 2.4.0 -> 2.5.0 on a Pi 4 the restore was run from the shell (as the README says). It reinstalled the
Control Center, which then failed with "Address already in use": the guard's notice kept port 8777 and only let go when its
own button was pressed. The guard now leaves as soon as the Control Center unit is back or nothing is pending any more.

    python3 test_tools/smos_update_guard_test.py
"""
import importlib.util
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("smos_update_guard", REPO / "bin" / "smos_update_guard.py")
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

failed = 0


def ok(cond, msg):
    global failed
    if not cond:
        failed += 1
    print(("ok:   " if cond else "FAIL: ") + msg, flush=True)


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def start(port):
    box = {}
    t = threading.Thread(target=lambda: box.update(rc=guard.main(port=port, interval=0.1)), daemon=True)
    t.start()
    for _ in range(50):
        if listening(port):
            break
        time.sleep(0.05)
    return t, box


with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    guard.VERSION_FILE = tmp / "version"
    guard.RECORD_FILE = tmp / "recorded"
    guard.CC_UNIT_FILE = tmp / "pifinder-control-center.service"
    guard.LOG_FILE = tmp / "restore.log"
    marker = tmp / "restore_ran"
    guard.RESTORE_SCRIPT = tmp / "restore.sh"
    guard.RESTORE_SCRIPT.write_text(f"touch {marker}\nexit 0\n")

    def reset():
        guard.VERSION_FILE.write_text("2.5.0\n")
        guard.RECORD_FILE.write_text("2.4.0\n")
        guard.CC_UNIT_FILE.unlink(missing_ok=True)
        marker.unlink(missing_ok=True)

    print("-- 1. nothing pending, or the Control Center still installed: no notice")
    reset()
    guard.RECORD_FILE.write_text("2.5.0\n")
    port = free_port()
    ok(guard.main(port=port, interval=0.1) == 0 and not listening(port), "same version recorded: returns at once, port untouched")
    reset()
    guard.CC_UNIT_FILE.write_text("[Unit]\n")
    ok(guard.main(port=port, interval=0.1) == 0 and not listening(port), "Control Center unit present: returns at once")

    print("-- 2. restore run from the shell: the Control Center unit comes back")
    reset()
    port = free_port()
    t, box = start(port)
    ok(listening(port), "notice served while the restore is pending")
    body = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read().decode()
    ok("SMOS was updated (2.4.0 &rarr; 2.5.0)" in body, "notice names the versions")
    guard.CC_UNIT_FILE.write_text("[Unit]\n")
    t.join(3)
    ok(not t.is_alive() and box.get("rc") == 0, "guard leaves within 3 s after the unit file is back, exit 0")
    ok(not listening(port), "port is free for the Control Center")
    ok(not marker.exists(), "no restore started by the guard")

    print("-- 3. restore recorded some other way (versions equal again)")
    reset()
    port = free_port()
    t, box = start(port)
    guard.RECORD_FILE.write_text("2.5.0\n")
    t.join(3)
    ok(not t.is_alive() and not listening(port) and not marker.exists(), "guard leaves, port free, no restore")

    print("-- 4. the button: the guard runs the restore itself (unchanged)")
    reset()
    port = free_port()
    guard.Handler._authorized = lambda self: True
    t, box = start(port)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/restore", method="POST", data=b"")
    ok(b'"started": true' in urllib.request.urlopen(req, timeout=2).read(), "POST /restore accepted")
    t.join(5)
    ok(not t.is_alive() and box.get("rc") == 0 and marker.exists(), "restore script ran, its exit code returned")
    ok(not listening(port), "port freed before the restore")

print("-- 5. a restore already runs (e.g. started from the shell): no button, a second start refused")
sys.path.insert(0, str(REPO / "gui_installer"))
import run_detect  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    proc = Path(tmp)
    (proc / "stat").write_text("cpu 1 2 3\nbtime 1796590000\n")

    def fake(pid, argv, state="S", start_ticks=100):
        d = proc / str(pid)
        (d / "fd").mkdir(parents=True)
        (d / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        fields = [state] + ["0"] * 18 + [str(start_ticks)] + ["0"] * 10
        (d / "stat").write_text(f"{pid} (bash) " + " ".join(fields))
    fake(4711, ["bash", "/home/stellarmate/PiFinder_Stellarmate/bin/restore_after_smos_update.sh"])
    fake(4712, ["bash", "pifinder_stellarmate_setup.sh", "--action=update", "--mode=full"], start_ticks=300)
    fake(4713, ["vim", "restore_after_smos_update.sh"])                       # editing it is not running it
    fake(4714, ["bash", "/x/restore_after_smos_update.sh"], state="Z")          # a zombie is not running
    fake(4715, ["bash", "-c", "grep -n x ~/PiFinder_Stellarmate/bin/restore_after_smos_update.sh"])  # a command string (ssh check, Pi 5 2026-12-07)
    fake(4716, ["bash", "-c", "cd ~/PiFinder_Stellarmate && bash bin/restore_after_smos_update.sh"])  # its child counts, not the -c
    runs = run_detect.running_runs(proc_root=proc)
    ok([(r["pid"], r["script"]) for r in runs] == [(4711, "restore_after_smos_update.sh"), (4712, "pifinder_stellarmate_setup.sh")],
       "fake /proc: restore and setup found (restore first), an editor and a zombie not")
    fake(4717, ["bash", "-x", "/x/smos-post-update.sh"], start_ticks=400)
    ok(any(r["pid"] == 4717 and r["script"] == "smos-post-update.sh" for r in run_detect.running_runs(proc_root=proc)),
       "a shell option before the script still counts")
    ok(runs[0]["started_at"] == 1796590000 + 100 / __import__("os").sysconf("SC_CLK_TCK"), "start time from btime + field 22")
    ok([r["pid"] for r in run_detect.running_runs(proc_root=proc, own_pids=(4711, 4712))] == [4717], "the Control Center's own run can be left out")
    ok(run_detect.describe(runs[0], managed_pid=4711).startswith("Restore is running (started ")
       and run_detect.describe(runs[0], managed_pid=4711).endswith("from the Control Center)")
       and run_detect.describe(runs[1]).startswith("Setup/update is running") and run_detect.describe(runs[1]).endswith("outside the Control Center)"),
       "describe(): what, since when, where")

running = [{"pid": 4711, "script": "restore_after_smos_update.sh", "started_at": time.time(), "log": "/home/x/restore2.log"}]
with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    guard.VERSION_FILE = tmp / "version"; guard.RECORD_FILE = tmp / "recorded"
    guard.CC_UNIT_FILE = tmp / "cc.service"; guard.LOG_FILE = tmp / "restore.log"
    marker = tmp / "restore_ran"
    guard.RESTORE_SCRIPT = tmp / "restore.sh"; guard.RESTORE_SCRIPT.write_text(f"touch {marker}\n")
    guard.VERSION_FILE.write_text("2.5.0\n"); guard.RECORD_FILE.write_text("2.4.0\n")
    real = guard.run_detect.running_runs
    guard.run_detect.running_runs = lambda *a, **k: running
    port = free_port()
    t, box = start(port)
    page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read().decode()
    ok("Restore is running (started" in page and "PID 4711" in page and "restore2.log" in page and 'id="ask"' not in page and 'id="go"' not in page,
       "guard page: shows the running restore, PID and log, no button")
    state = __import__("json").loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/state", timeout=2).read())
    ok(state["running"].startswith("Restore is running"), "/state reports the running restore")
    req = urllib.request.Request(f"http://127.0.0.1:{port}/restore", method="POST", data=b"")
    try:
        urllib.request.urlopen(req, timeout=2)
        code, body = 200, ""
    except urllib.error.HTTPError as e:
        code, body = e.code, e.read().decode()
    ok(code == 409 and "PID 4711" in body, "POST /restore refused with 409 while it runs")
    guard.run_detect.running_runs = lambda *a, **k: []
    page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read().decode()
    ok('id="ask"' in page and "Start restore&hellip;" in page and 'id="confirm"' in page and "Yes, run restore" in page,
       "nothing running: two steps, Start restore... then Yes, run restore")
    ok("restore_after_smos_update.sh" in page and "smos-post-update.sh" in page, "the page names both scripts and what each is for")
    guard.CC_UNIT_FILE.write_text("[Unit]\n")
    t.join(3)
    ok(not marker.exists(), "no restore was started")
    guard.run_detect.running_runs = real

print("-- 6. Control Center: no second start next to a run from outside")
import server  # noqa: E402
real = server.run_detect.running_runs
server.run_detect.running_runs = lambda *a, **k: running
started, error = server._start_run("restore")
ok(not started and "Restore is running" in error and "PID 4711" in error and "restore2.log" in error, "_start_run('restore') refused, names PID and log")
started, error = server._start_run("update")
ok(not started and "PID 4711" in error, "_start_run('update') refused too")
info = server._running_run_info()
ok(info and info["pid"] == 4711 and info["managed"] is False and "outside the Control Center" in info["text"], "SMOS status reports the run")
server.run_detect.running_runs = lambda *a, **k: []
ok(server._running_run_info() is None, "nothing running: no run reported")
server.run_detect.running_runs = real

print(f"\n{'FAILED: ' + str(failed) if failed else 'PASSED'}")
sys.exit(1 if failed else 0)
