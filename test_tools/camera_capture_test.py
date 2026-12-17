#!/usr/bin/env python3
"""The real camera takes a frame at a short and at a long exposure, through PiFinder's own camera code (#855).

Runs only where a camera is attached: on x86, in a VM or on a Control Host without a camera it says so in a "note"
line and passes. Works in a dark room - it asks for frames and the exposure the camera really used, not for stars.

It stops pifinder.service (the camera belongs to it) and starts it again, also when a check fails.
"""

import os
import shutil
import subprocess
import sys
import time

PIFINDER_PYTHON = os.path.expanduser("~/PiFinder/python")
EXPOSURES_US = (1000, 400000)


def camera_attached():
    if not shutil.which("rpicam-hello"):
        return False
    listed = subprocess.run(["rpicam-hello", "--list-cameras"], capture_output=True, text=True, timeout=30)
    return any(line.startswith("0 :") for line in listed.stdout.splitlines())


def service(action):
    subprocess.run(["sudo", "-n", "systemctl", action, "pifinder"], check=True, timeout=90)


def take_frames():
    """Runs in its own process: a libcamera crash must not keep this test from restarting PiFinder."""
    sys.path.insert(0, PIFINDER_PYTHON)
    import numpy as np
    from PiFinder.camera_pi import CameraPI

    camera = CameraPI(EXPOSURES_US[0])
    failed = 0
    for exposure in EXPOSURES_US:
        # Stop/configure/start, never set_controls() on the running camera: that crashes libcamera's IPA
        # ("requires a ControlInfoMap", see PiFinder/camera_pi.py).
        camera.exposure_time = exposure
        camera.initialize()
        time.sleep(2)
        image = camera.capture()
        raw = camera.camera.capture_array("raw")
        raw = raw.view(np.uint16) if raw.dtype == np.uint8 else raw
        used = camera.camera.capture_metadata()["ExposureTime"]
        # std > 0: a sensor that delivers data has at least read noise, a dead readout is one value everywhere
        ok = image.size[0] > 0 and abs(used - exposure) <= exposure * 0.1 and (exposure > EXPOSURES_US[0] or raw.std() > 0)
        failed += not ok
        print(
            "%s exposure %d us: used %d us, mean %.1f, std %.1f, max %d"
            % ("ok  " if ok else "FAIL", exposure, used, raw.mean(), raw.std(), raw.max()),
            flush=True,
        )
    camera.stop_camera()
    return 1 if failed else 0


def main():
    if not camera_attached():
        print("note camera_capture: no camera on this device, nothing checked")
        return 0
    service("stop")
    try:
        time.sleep(3)
        return subprocess.run([sys.executable, os.path.abspath(__file__), "--frames"], timeout=90).returncode
    finally:
        service("start")


if __name__ == "__main__":
    sys.exit(take_frames() if "--frames" in sys.argv else main())
