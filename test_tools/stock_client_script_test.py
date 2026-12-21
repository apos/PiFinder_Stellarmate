#!/usr/bin/env python3
"""The script for a stock PiFinder as client (bin/install_stock_pifinder_client.sh, concept step 7) - run for real, then removed.

    python3 test_tools/stock_client_script_test.py

In a temporary HOME: the script builds the PiFinder LX200 driver, writes its setting (TCP to the position server, connect at start)
and, with --no-service, prints how to start it. The test starts indiserver with that driver and PiFinder's own unmodified position server
(release v2.6.4, stock_pos_server_harness.py, made-up solution) on a test port. After the one connect the service does itself (ExecStartPost),
with no further setting the driver must report the position. Then `remove` must take away exactly what was installed and leave a setting of someone else alone.
Needs the PiFinder checkout with the tag (PFSM_STOCK_PIFINDER, default ~/PiFinder) and its venv; without them: skip.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(REPO, "gui_installer"))
import indi_client  # noqa: E402

PORT, POS_PORT = 7685 + 100, 4394     # 7785: not one of the ports of the other driver tests
DEVICE = "PiFinder LX200"
TAG = "v2.6.4"


def main():
    stock_repo = pathlib.Path(os.environ.get("PFSM_STOCK_PIFINDER", os.path.expanduser("~/PiFinder")))
    python = str(stock_repo / "python" / ".venv" / "bin" / "python")
    if not os.path.exists(python) or subprocess.run(["git", "-C", str(stock_repo), "rev-parse", "--verify", "-q", TAG],
                                                    capture_output=True).returncode != 0:
        print("skip  needs a PiFinder checkout with the tag %s and its venv (%s)" % (TAG, stock_repo))
        return 0
    results = []
    home = tempfile.mkdtemp(prefix="stock-client-home-")
    stock = tempfile.mkdtemp(prefix="stock-pifinder-")
    prefix = os.path.join(home, "client")
    env = dict(os.environ, HOME=home)
    env.pop("INDICONFIG", None)
    script = os.path.join(REPO, "bin", "install_stock_pifinder_client.sh")
    harness = server = None
    try:
        out = subprocess.run(["bash", script, "install", "--skip-packages", "--no-service", "--prefix", prefix, "--pos-port", str(POS_PORT)],
                             env=env, capture_output=True, text=True, timeout=900)
        driver = os.path.join(prefix, "bin", "indi_pifinder_lx200")
        config = os.path.join(home, ".indi", "PiFinder LX200_config.xml")
        results.append(("install: the driver is built and the setting written (no service with --no-service)",
                        out.returncode == 0 and os.access(driver, os.X_OK) and os.path.exists(config) and "service not installed" in out.stdout))
        if not results[-1][1]:
            print(out.stdout[-800:], out.stderr[-800:])
        archive = subprocess.Popen(["git", "-C", str(stock_repo), "archive", TAG, "python/PiFinder"], stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", stock], stdin=archive.stdout, check=True)
        os.symlink(str(stock_repo / "astro_data"), os.path.join(stock, "astro_data"))
        harness = subprocess.Popen([python, os.path.join(HERE, "stock_pos_server_harness.py"), stock, "solved", str(POS_PORT)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=stock)
        time.sleep(6)
        server = subprocess.Popen(["indiserver", "-p", str(PORT), "-u", os.path.join(home, "sock"), driver], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(4)
        indi_client.set_switch(DEVICE, "CONNECTION", "CONNECT", port=PORT)   # what the service's ExecStartPost does (indi_setprop)
        seen = None
        end = time.time() + 40
        while time.time() < end and not seen:
            time.sleep(2)
            try:
                prop = indi_client.get_properties(device=DEVICE, port=PORT, timeout=4, stop_after={"EQUATORIAL_EOD_COORD"}).get(DEVICE, {})
                values = prop.get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
                if prop.get("EQUATORIAL_EOD_COORD", {}).get("state") != "Alert" and abs(float(values.get("RA", 0)) - 8.2033) < 0.05:
                    seen = values
            except (indi_client.INDIClientError, ValueError):
                pass
        results.append(("once connected the driver reports the stock PiFinder's position (RA 8.20 h): %s" % (seen,), bool(seen)))
    finally:
        for proc in (server, harness):
            if proc:
                proc.terminate()
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()
    removal = subprocess.run(["bash", script, "remove", "--prefix", prefix], env=env, capture_output=True, text=True, timeout=60)
    results.append(("remove: driver, setting and folder are gone",
                    removal.returncode == 0 and not os.path.exists(prefix) and not os.path.exists(os.path.join(home, ".indi", "PiFinder LX200_config.xml"))))
    # a setting of someone else is left alone
    os.makedirs(os.path.join(home, ".indi"), exist_ok=True)
    foreign = os.path.join(home, ".indi", "PiFinder LX200_config.xml")
    with open(foreign, "w") as f:
        f.write("<INDIDriver/>")
    again = subprocess.run(["bash", script, "install", "--skip-packages", "--no-service", "--prefix", prefix, "--pos-port", str(POS_PORT)],
                           env=env, capture_output=True, text=True, timeout=900)
    subprocess.run(["bash", script, "remove", "--prefix", prefix], env=env, capture_output=True, text=True, timeout=60)
    with open(foreign) as f:
        results.append(("a setting that was there before is kept, also by remove", again.returncode == 0 and f.read() == "<INDIDriver/>"))
    shutil.rmtree(home, ignore_errors=True)
    shutil.rmtree(stock, ignore_errors=True)
    for name, ok in results:
        print("%s %s" % ("ok  " if ok else "FAIL", name))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
