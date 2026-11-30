#!/usr/bin/env python3
"""The Mount Bridge says "PiFinder's target is suspiciously close to RA0/Dec0" once, not on every tick (2026-11-29).

    python3 test_tools/bridge_origin_target_warning_test.py [path/to/indi_pifinder_mount_bridge]

Runs its own indiserver (port 7687, its own HOME) with the Bridge in GoTo mode and two Telescope Simulators, one of them standing
in for "PiFinder LX200". The stand-in has no push-to target, so its TARGET_EOD_COORD stays at 0/0 - what a real PiFinder LX200
shows until somebody pushes a target. The running system and PiFinder are not touched (the Bridge is given an unreachable
PiFinder host). Pass the OLD binary as the argument to see the test fail (the warning then repeats every tick).
"""
import os
import socket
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

PORT = 7687
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"
WARNING = "suspiciously close to RA0/Dec0"
WATCH_S = 40


def goto(device, ra, dec):
    """A GoTo on a Telescope Simulator: ON_COORD_SET and the coordinates over ONE connection (otherwise it can run as a Sync)."""
    msg = ('<newSwitchVector device="%s" name="ON_COORD_SET"><oneSwitch name="TRACK">On</oneSwitch><oneSwitch name="SLEW">Off</oneSwitch>'
           '<oneSwitch name="SYNC">Off</oneSwitch></newSwitchVector><newNumberVector device="%s" name="EQUATORIAL_EOD_COORD">'
           '<oneNumber name="RA">%f</oneNumber><oneNumber name="DEC">%f</oneNumber></newNumberVector>') % (device, device, ra, dec)
    s = socket.create_connection(("127.0.0.1", PORT), timeout=5)
    s.sendall(msg.encode())
    time.sleep(0.5)
    s.close()


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build", "indi_pifinder_mount_bridge"))
    late.PORT = PORT
    with tempfile.TemporaryDirectory(prefix="bridge-origin-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        late.write_config(tmp)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        log = open(os.path.join(tmp, "indiserver.log"), "w")
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=log, stderr=log)
        pipe = os.open(fifo, os.O_RDWR)
        messages = []
        try:
            def read(device, name):
                try:
                    return indi_client.get_properties(device=device, port=PORT, timeout=5, stop_after={name}).get(device, {}).get(name)
                except indi_client.INDIClientError:
                    return None

            def until(what, seconds):
                end = time.time() + seconds
                while time.time() < end:
                    if what():
                        return True
                    time.sleep(1)
                return False

            def connect(device):
                if not until(lambda: read(device, "CONNECTION"), 20):
                    raise SystemExit("driver %s did not appear" % device)
                indi_client.set_switch(device, "CONNECTION", "CONNECT", port=PORT)

            threading.Thread(target=late.collect_messages, args=(messages,), daemon=True).start()
            os.write(pipe, ('start %s -n "%s"\n' % (binary, BRIDGE)).encode())
            os.write(pipe, ('start indi_simulator_telescope -n "%s"\n' % PIFINDER).encode())
            os.write(pipe, b"start indi_simulator_telescope\n")
            connect(PIFINDER)
            connect(MOUNT)
            if not until(lambda: read(BRIDGE, "BRIDGE_SETTINGS"), 20):
                raise SystemExit("the Bridge has no settings")
            if (read(BRIDGE, "BRIDGE_SETTINGS") or {}).get("elements", {}).get("INDISERVER_PORT") != str(PORT):
                raise SystemExit("refused: the test Bridge would connect to the running indiserver")
            connect(BRIDGE)
            target = (read(PIFINDER, "TARGET_EOD_COORD") or {}).get("elements", {})
            print("stand-in target at start: %s, mount at %s" % (target, (read(MOUNT, "EQUATORIAL_EOD_COORD") or {}).get("elements", {})), flush=True)
            until(lambda: read(BRIDGE, "BRIDGE_MODE"), 20)
            start = len(messages)
            indi_client.set_switch(BRIDGE, "BRIDGE_MODE", "MODE_GOTO_FORWARD", port=PORT)
            time.sleep(10)
            # A push-to target of exactly 0/0 arrives afresh (as a client's GoTo would set it); with the target already at 0/0 since
            # the start this is the same stretch: one warning in total for both.
            goto(PIFINDER, 0.0, 0.0)
            time.sleep(WATCH_S)
            first = [m for m in messages[start:] if WARNING in m]
            # The target leaves 0/0 and comes back: the warning may come once more.
            goto(PIFINDER, 5.0, 20.0)
            time.sleep(8)
            middle = len(messages)
            goto(PIFINDER, 0.0, 0.0)
            time.sleep(15)
            again = [m for m in messages[middle:] if WARNING in m]
            mode = (read(BRIDGE, "BRIDGE_MODE") or {}).get("elements", {})
            target = (read(PIFINDER, "TARGET_EOD_COORD") or {}).get("elements", {})
            mount = (read(MOUNT, "EQUATORIAL_EOD_COORD") or {}).get("elements", {})
            pifinder = (read(PIFINDER, "EQUATORIAL_EOD_COORD") or {}).get("elements", {})
        finally:
            server.terminate()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.kill()
            os.close(pipe)
            log.close()
            with open(os.path.join(tmp, "indiserver.log"), errors="replace") as f:
                server_log = f.read().splitlines()
    print("the warning came %d time(s) in %d s at a 0/0 target, %d time(s) after it came back" % (len(first), WATCH_S + 10, len(again)), flush=True)
    for m in (first[:3] + again[:2]):
        print("      " + m[:200], flush=True)
    results = [("the RA0/Dec0 target is noticed", len(first) >= 1), ("and said once, not on every tick", len(first) == 1),
               ("said again once after the target left 0/0 and came back", len(again) == 1)]
    for name, ok in results:
        print("%s %s" % ("ok  " if ok else "FAIL", name), flush=True)
    if not all(ok for _, ok in results):
        print("      the Bridge said (first 25 messages):", flush=True)
        for m in messages[:25]:
            print("        " + m[:170], flush=True)
        print("      at the end: Bridge mode %s, stand-in target %s, stand-in at %s, mount at %s" % (mode, target, pifinder, mount), flush=True)
        print("      indiserver log (last 30 lines):", flush=True)
        for line in server_log[-30:]:
            print("        " + line[:200], flush=True)
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
