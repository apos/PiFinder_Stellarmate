#!/usr/bin/env python3
"""PiFinder LX200 keeps RA and DEC apart when PiFinder answers late (RA and DEC reported swapped, 2026-11-29).

    python3 test_tools/lx200_stale_reply_test.py [path/to/indi_pifinder_lx200]

Runs its own indiserver (port 7688, its own HOME) with the driver and a stand-in for PiFinder's LX200 server on 127.0.0.1:4199.
The stand-in works one command after the other, as PiFinder's pos_server.py does. Three runs:

  steady    every answer comes at once                     -> RA and DEC are right
  slow      the 4th ":GR#" (in the middle of the run) is answered after 2.6 s, longer than the driver waits for one attempt
            (it then asks again); the late answer to the first and the answer to the retry both arrive
                                                             -> RA and DEC stay right, not swapped
  stray     one extra, unasked answer arrives in the stream -> RA and DEC stay right

A driver that leaves the second answer in the socket reads every later answer one request too late: RA shows the
declination and DEC shows the right ascension, for as long as the connection lives (this is what a running UTM showed).
The running system, PiFinder and its port 4030 are not touched. Pass the OLD binary as the argument to see the test fail.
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
import indi_client  # noqa: E402

PORT = 7688
STANDIN_PORT = 4199
DEVICE = "PiFinder LX200"
RA_H, DEC_D = 8.1692, 51.0469   # M-type position well away from the pole, RA and DEC clearly different numbers


def hms(hours):
    s = round(hours * 3600) % 86400
    return "%02d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)


def dms(degrees):
    s = round(abs(degrees) * 3600)
    return "%s%02d*%02d'%02d" % ("-" if degrees < 0 else "+", s // 3600, s // 60 % 60, s % 60)


class StandIn(threading.Thread):
    """PiFinder's LX200 server as far as the driver is concerned: one command at a time, one answer per command."""

    def __init__(self, delay=0.0, delay_at=4, stray_after=0):
        super().__init__(daemon=True)
        self.delay, self.delay_at, self.stray_after = delay, delay_at, stray_after
        self.asked, self.stopped, self.traffic = 0, False, []
        self.t0 = time.time()
        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("127.0.0.1", STANDIN_PORT))
        self.server.listen(2)

    def run(self):
        while not self.stopped:
            try:
                client, _ = self.server.accept()
            except OSError:
                return
            self.serve(client)

    def serve(self, client):
        buf, delayed = b"", False
        client.settimeout(1)
        while not self.stopped:
            try:
                data = client.recv(256)
            except socket.timeout:
                continue
            except OSError:
                return
            if not data:
                return
            buf += data
            while b"#" in buf:
                command, buf = buf.split(b"#", 1)
                command = command.decode(errors="replace") + "#"
                if not command.startswith(":"):
                    continue     # the driver sends "#:GR#": the leading "#" is no command
                self.traffic.append("%6.2f s  asked %s" % (time.time() - self.t0, command))
                if command == ":GR#":
                    self.asked += 1
                    if self.delay and self.asked == self.delay_at:
                        time.sleep(self.delay)     # a busy PiFinder: the poll in the middle of the run is answered late
                    client.sendall((hms(RA_H) + "#").encode())
                elif command == ":GD#":
                    client.sendall((dms(DEC_D) + "#").encode())
                    if self.stray_after and self.asked == self.stray_after:
                        client.sendall(b"+00*00'00#")    # an answer nobody asked for
                else:
                    client.sendall(b"1")

    def stop(self):
        self.stopped = True
        self.server.close()


def run_scenario(name, binary, standin, seconds):
    """Returns (samples, problems): the reported (RA, DEC) once a second, and what is wrong with them."""
    standin.start()
    with tempfile.TemporaryDirectory(prefix="lx200-stale-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        log = open(os.path.join(tmp, "indiserver.log"), "w")
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=log, stderr=log)
        pipe = os.open(fifo, os.O_RDWR)
        samples = []
        standin.keep_traffic = True
        try:
            os.write(pipe, ('start %s -n "%s"\n' % (binary, DEVICE)).encode())

            def props(stop_after=None):
                try:
                    return indi_client.get_properties(device=DEVICE, port=PORT, timeout=4, stop_after=stop_after).get(DEVICE, {})
                except indi_client.INDIClientError:
                    return {}
            end = time.time() + 20
            while time.time() < end and "CONNECTION_MODE" not in props({"CONNECTION_MODE"}):
                time.sleep(0.5)
            indi_client.set_switch(DEVICE, "CONNECTION_MODE", "CONNECTION_TCP", port=PORT)
            end = time.time() + 10
            while time.time() < end and "DEVICE_ADDRESS" not in props({"DEVICE_ADDRESS"}):
                time.sleep(0.3)
            indi_client.set_text(DEVICE, "DEVICE_ADDRESS", {"ADDRESS": "127.0.0.1", "PORT": str(STANDIN_PORT)}, port=PORT)
            indi_client.set_switch(DEVICE, "CONNECTION", "CONNECT", port=PORT)
            start = time.time()
            while time.time() - start < seconds:
                values = props({"EQUATORIAL_EOD_COORD"}).get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
                if "RA" in values and "DEC" in values:
                    samples.append((round(time.time() - start, 1), float(values["RA"]), float(values["DEC"])))
                time.sleep(1)
        finally:
            server.terminate()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.kill()
            os.close(pipe)
            standin.stop()
    return samples, standin.traffic


def verdict(samples):
    """The last ten reports must all be the position the stand-in holds."""
    if len(samples) < 10:
        return ["only %d reports arrived (the driver did not connect or did not report)" % len(samples)]
    problems = []
    for t, ra, dec in samples[-10:]:
        if abs(ra - RA_H) > 0.01 or abs(dec - DEC_D) > 0.01:
            problems.append("at %.1f s: RA %.4f DEC %.4f, expected RA %.4f DEC %.4f%s" % (
                t, ra, dec, RA_H, DEC_D, "  (RA and DEC swapped)" if abs(ra - DEC_D) < 0.01 and abs(dec - RA_H) < 0.01 else ""))
    return problems[:3]


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder", "build", "indi_pifinder_lx200"))
    if not os.path.exists(binary):
        raise SystemExit("no driver binary at %s (build it: cmake -S indi_pifinder -B indi_pifinder/build && cmake --build indi_pifinder/build)" % binary)
    if any(socket.socket().connect_ex(("127.0.0.1", p)) == 0 for p in (PORT, STANDIN_PORT)):
        raise SystemExit("port %d or %d is in use" % (PORT, STANDIN_PORT))
    failed = 0
    runs = [("steady: every answer at once", {}, 14),
            ("slow: the 4th :GR# is answered after 2.6 s", {"delay": 2.6, "delay_at": 4}, 30),
            ("stray: one unasked answer in the stream", {"stray_after": 3}, 30)]
    for name, options, seconds in runs:
        samples, traffic = run_scenario(name, binary, StandIn(**options), seconds)
        problems = verdict(samples)
        print("%s %s" % ("ok  " if not problems else "FAIL", name), flush=True)
        for line in problems:
            print("      " + line, flush=True)
        if samples:
            print("      reports (s, RA, DEC), every 5th: %s" % samples[::5], flush=True)
        if problems:
            print("      the stand-in saw the first 14 requests:", flush=True)
            for line in traffic[:14]:
                print("        " + line, flush=True)
        failed += bool(problems)
        time.sleep(2)    # the port of the stand-in is free again
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
