#!/usr/bin/env python3
"""Connecting the Mount Bridge before a mount is set must not crash the driver.

    python3 test_tools/bridge_connect_without_mount_test.py [path/to/indi_pifinder_mount_bridge]

Runs its own indiserver (port 7698, its own HOME) with the Bridge and a Telescope Simulator standing in for PiFinder. The running
system and PiFinder are not touched (the Bridge is given an unreachable PiFinder host).

Why: ACTIVE_MOUNT starts empty, and an IText filled with "" holds nullptr. Connect() copied it into a std::string, which throws
std::logic_error ("basic_string: construction from null is not valid") and aborts the driver. Seen 2026-12-05 on stellarmate-lk
(SMOS 2.5.0): no saved Bridge config, the Control Center connects before it sets a mount, the Bridge died on every start.
Counter-check: with the Bridge of v3.4.0 as argument check 1 and 2 fail.
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
import indi_client  # noqa: E402

PORT = 7698
BRIDGE, MOUNT, PIFINDER = "PiFinder Mount Bridge", "Telescope Simulator", "PiFinder LX200"


def write_config(home):
    """Server settings only - no ACTIVE_DEVICES, like a device on which nobody ever set a mount (no config written yet)."""
    lines = ["<INDIDriver>", '<newTextVector device="PiFinder Mount Bridge" name="BRIDGE_SETTINGS">']
    lines += ['<oneText name="%s">%s</oneText>' % item for item in
              (("INDISERVER_HOST", "localhost"), ("INDISERVER_PORT", str(PORT)), ("PIFINDER_HTTP_HOST", "pifinder.invalid"))]
    lines += ["</newTextVector>", "</INDIDriver>"]
    os.mkdir(os.path.join(home, ".indi"))
    with open(os.path.join(home, ".indi", "PiFinder Mount Bridge_config.xml"), "w") as f:
        f.write("\n".join(lines))


def collect_messages(messages):
    deadline = time.time() + 20
    while True:
        try:
            sock = socket.create_connection(("127.0.0.1", PORT), timeout=2)
            break
        except OSError:
            if time.time() > deadline:
                return
            time.sleep(0.5)
    sock.sendall(b'<getProperties version="1.7"/>\n')
    sock.settimeout(None)
    buf = ""
    while True:
        try:
            data = sock.recv(65536)
        except OSError:
            return
        if not data:
            return
        buf += data.decode(errors="replace")
        found = list(re.finditer(r'(?:<message |<set\w+Vector )[^>]*device="PiFinder Mount Bridge"[^>]*message="([^"]*)"', buf))
        messages.extend("%s %s" % (time.strftime("%H:%M:%S"), m.group(1)) for m in found)
        buf = buf[found[-1].end():] if found else buf[-4000:]


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder_bridge", "build",
                                                               "indi_pifinder_mount_bridge"))
    print("Bridge under test: %s" % binary)
    with tempfile.TemporaryDirectory(prefix="bridge-no-mount-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        write_config(tmp)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        log_path = os.path.join(tmp, "indiserver.log")
        log = open(log_path, "w")
        server = subprocess.Popen(["indiserver", "-v", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=log, stderr=log)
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
                time.sleep(1)
            return False

        def crashed():
            with open(log_path, errors="replace") as f:
                text = f.read()
            return "logic_error" in text or "Terminated after" in text

        results, messages = [], []
        threading.Thread(target=collect_messages, args=(messages,), daemon=True).start()
        try:
            command('start %s -n "%s"' % (binary, BRIDGE))
            command('start indi_simulator_telescope -n "%s"' % PIFINDER)
            if not until(lambda: read(BRIDGE, "BRIDGE_SETTINGS"), 20):
                raise SystemExit("the Bridge did not start")
            used = read(BRIDGE, "BRIDGE_SETTINGS")["elements"]["INDISERVER_PORT"]
            if used != str(PORT):
                raise SystemExit("refused: the test Bridge would connect to port %s" % used)
            active = (read(BRIDGE, "ACTIVE_DEVICES") or {}).get("elements", {})
            print("   ACTIVE_DEVICES before connecting: %s" % active)

            indi_client.set_switch(BRIDGE, "CONNECTION", "CONNECT", port=PORT)
            time.sleep(6)
            results.append(("1 Connect without a mount: the driver keeps running (no logic_error, not terminated)",
                            not crashed() and read(BRIDGE, "CONNECTION") is not None))
            results.append(("2 it says why it did not connect ('No mount device configured')",
                            any("No mount device configured" in m for m in messages)))
            connection = (read(BRIDGE, "CONNECTION") or {}).get("elements", {})
            results.append(("3 it stays disconnected", connection.get("CONNECT") == "Off"))

            command('start indi_simulator_telescope -n "%s"' % MOUNT)
            indi_client.set_text(BRIDGE, "ACTIVE_DEVICES", {"ACTIVE_PIFINDER": PIFINDER, "ACTIVE_MOUNT": MOUNT}, port=PORT)
            time.sleep(2)
            indi_client.set_switch(BRIDGE, "CONNECTION", "CONNECT", port=PORT)
            ok = until(lambda: ((read(BRIDGE, "CONNECTION") or {}).get("elements", {}).get("CONNECT") == "On"), 20)
            results.append(("4 once a mount is set the same driver connects", ok and not crashed()))
        finally:
            os.close(pipe)
            server.terminate()
            try:
                server.wait(10)
            except subprocess.TimeoutExpired:
                server.kill()
            log.close()
            if crashed():
                with open(log_path, errors="replace") as f:
                    print("".join(line for line in f if "mount_bridge" in line)[-1500:])
        if not all(ok for _, ok in results):
            print("\n".join(messages[-12:]) or "(no messages from the Bridge)")
        for name, ok in results:
            print("%s %s" % ("ok  " if ok else "FAIL", name))
        return 0 if results and all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
