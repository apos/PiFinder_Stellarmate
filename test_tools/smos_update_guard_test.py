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

print(f"\n{'FAILED: ' + str(failed) if failed else 'PASSED'}")
sys.exit(1 if failed else 0)
