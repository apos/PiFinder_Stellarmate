#!/usr/bin/env python3
"""A stock PiFinder's position server and the PiFinder LX200 driver (#834, concept single_install_and_standard_pifinder_client, step 6).

    python3 test_tools/stock_pos_server_test.py [path/to/indi_pifinder_lx200]

PiFinder's own pos_server.py of the release v2.6.4, unmodified (exported from the git tag of ~/PiFinder, run with PiFinder's venv),
answers on a test port with a made-up solution (stock_pos_server_harness.py). The driver connects to it by TCP, in its own
indiserver (port 7684, its own HOME). Nothing running is touched, nothing of PiFinder is patched.

  no solve     stock answers the made-up value +00*00'01 for RA and DEC  -> EQUATORIAL_EOD_COORD is Alert: the Mount Bridge gets no position
  solved       a real position                                          -> the position as reported (state Idle or Ok, not Alert)
  no pointing  stock answers 00:00:00 / +00*00'00 (its TypeError branch: a solve object whose RA/Dec are None)
                                                                        -> refused: EQUATORIAL_EOD_COORD is Alert (a position of exactly 0/0 is none). How often a real stock PiFinder gets there is NOT
                                                                           established: 300 s of a real stock v2.6.4 (fake hardware) answered only real positions
                                                                           and, before the first solve, +00*00'01. The Mount Bridge does not use this position at
                                                                           all (it reads /api/status): bridge_stock_client_test.py covers that side

Needs the PiFinder checkout with the tag (PFSM_STOCK_PIFINDER, default ~/PiFinder) and its venv; without them it says so and ends with skip.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "gui_installer"))
import indi_client  # noqa: E402

PORT, POS_PORT = 7684, 4392
DEVICE = "PiFinder LX200"
TAG = "v2.6.4"
SOLVED = (8.2033, 50.967)    # what stock reports for J2000 RA 8.1692 h / Dec +51.0469 deg (JNow): 08:12:12 / +50*58'02


def read(port_state):
    values = indi_client.get_properties(device=DEVICE, port=PORT, timeout=4, stop_after={"EQUATORIAL_EOD_COORD"}).get(DEVICE, {})
    prop = values.get("EQUATORIAL_EOD_COORD", {})
    return prop.get("state"), prop.get("elements", {})


def run(state, binary, stock_dir, python):
    harness = subprocess.Popen([python, os.path.join(HERE, "stock_pos_server_harness.py"), stock_dir, state, str(POS_PORT)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=stock_dir)
    time.sleep(6)
    with tempfile.TemporaryDirectory(prefix="stock-pos-") as tmp:
        fifo = os.path.join(tmp, "fifo")
        os.mkfifo(fifo)
        env = dict(os.environ, HOME=tmp)
        env.pop("INDICONFIG", None)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-f", fifo, "-u", os.path.join(tmp, "sock")], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        pipe = os.open(fifo, os.O_RDWR)
        seen = []
        try:
            os.write(pipe, ('start %s -n "%s"\n' % (binary, DEVICE)).encode())

            def have(name):
                try:
                    return name in indi_client.get_properties(device=DEVICE, port=PORT, timeout=4, stop_after={name}).get(DEVICE, {})
                except indi_client.INDIClientError:
                    return False
            end = time.time() + 20
            while time.time() < end and not have("CONNECTION_MODE"):
                time.sleep(0.5)
            indi_client.set_switch(DEVICE, "CONNECTION_MODE", "CONNECTION_TCP", port=PORT)
            end = time.time() + 10
            while time.time() < end and not have("DEVICE_ADDRESS"):
                time.sleep(0.3)
            indi_client.set_text(DEVICE, "DEVICE_ADDRESS", {"ADDRESS": "127.0.0.1", "PORT": str(POS_PORT)}, port=PORT)
            indi_client.set_switch(DEVICE, "CONNECTION", "CONNECT", port=PORT)
            for _ in range(10):
                time.sleep(1.5)
                try:
                    seen.append(read(None))
                except indi_client.INDIClientError:
                    pass
        finally:
            server.terminate()
            try:
                server.wait(5)
            except subprocess.TimeoutExpired:
                server.kill()
            os.close(pipe)
            harness.terminate()
            harness.wait(5)
    return seen


def main(argv):
    binary = os.path.abspath(argv[0] if argv else os.path.join(HERE, "..", "indi_pifinder", "build", "indi_pifinder_lx200"))
    repo = pathlib.Path(os.environ.get("PFSM_STOCK_PIFINDER", os.path.expanduser("~/PiFinder")))
    python = str(repo / "python" / ".venv" / "bin" / "python")
    if not os.path.exists(binary) or not os.path.exists(python) or subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", TAG],
                                                                            capture_output=True).returncode != 0:
        print("skip  needs the driver (%s), a PiFinder checkout with the tag %s and its venv (%s)" % (binary, TAG, repo))
        return 0
    stock = tempfile.mkdtemp(prefix="stock-pifinder-")
    try:
        archive = subprocess.Popen(["git", "-C", str(repo), "archive", TAG, "python/PiFinder"], stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", stock], stdin=archive.stdout, check=True)
        os.symlink(str(repo / "astro_data"), os.path.join(stock, "astro_data"))   # data of the same release, not code
        results = []
        for state in ("nosolve", "solved", "nopointing"):
            seen = run(state, binary, stock, python)
            last = seen[-1] if seen else (None, {})
            ra, dec = float(last[1].get("RA", "nan")), float(last[1].get("DEC", "nan"))
            states = {s for s, _ in seen}
            print("      %s: states %s, last RA %s DEC %s" % (state, sorted(str(s) for s in states), ra, dec), flush=True)
            if state == "nosolve":
                ok = bool(seen) and "Alert" in states and not states & {"Ok", "Idle"}
                results.append(("no solve: the made-up value is refused (state Alert, no position)", ok))
            elif state == "solved":
                ok = last[0] in ("Ok", "Idle") and abs(ra - SOLVED[0]) < 0.05 and abs(dec - SOLVED[1]) < 0.2
                results.append(("solved: the position as reported (RA %.3f h, Dec %.2f deg), not Alert" % SOLVED, ok))
            else:
                ok = bool(seen) and "Alert" in states and not states & {"Ok", "Idle"}
                results.append(("no pointing (00:00:00 / +00*00'00): refused like the made-up value (state Alert); the Bridge side: bridge_stock_client_test.py", ok))
        for name, ok in results:
            print("%s %s" % ("ok  " if ok else "FAIL", name))
        return 0 if all(ok for _, ok in results) else 1
    finally:
        shutil.rmtree(stock, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
