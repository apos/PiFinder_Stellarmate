#!/usr/bin/env python3
"""Ekos' connection to INDI around a restart of the INDI profile (used by the setup scripts).

    ekos_session.py connected    exit 0 when Ekos is connected to INDI right now
    ekos_session.py reconnect    Stop, then Start in Ekos, and wait until it is connected; exit 0 when it is

Rebuilding the INDI drivers stops and starts the Web Manager profile. Ekos loses its connection then and does not come back on its
own (found 2026-11-28 after two updates): KStars' INDI panel showed devices nobody could reach. Only KStars' own D-Bus interface
(org.kde.kstars.Ekos) is used - the same two buttons the user would press.
"""
import os
import subprocess
import sys
import time

CONNECTED = 2          # Ekos::CommunicationStatus: Idle 0, Pending 1, Success 2, Error 3
SETTLE_SEC = 5         # between Stop and Start
WAIT_SEC = 45          # for the connection after Start
ATTEMPTS = 2


def _ask(member, run):
    """The answer of one org.kde.kstars.Ekos call ("" for a call without one); None when KStars does not answer."""
    env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/%d/bus" % os.getuid())
    try:
        out = run(["qdbus6", "org.kde.kstars", "/KStars/Ekos", "org.kde.kstars.Ekos." + member], env=env, capture_output=True,
                  text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def indi_status(run=subprocess.run):
    try:
        return int(_ask("indiStatus", run))
    except (TypeError, ValueError):
        return None


def reconnect(run=subprocess.run, sleep=time.sleep):
    """(True, message) once Ekos is connected again."""
    for _ in range(ATTEMPTS):
        if _ask("stop", run) is None:
            return False, "KStars does not answer"
        sleep(SETTLE_SEC)
        if _ask("start", run) is None:
            return False, "KStars does not answer"
        for _second in range(WAIT_SEC):
            sleep(1)
            if indi_status(run) == CONNECTED:
                return True, "Ekos is connected to INDI again"
    return False, "Ekos did not connect again"


def main(argv):
    if argv == ["connected"]:
        return 0 if indi_status() == CONNECTED else 1
    if argv == ["reconnect"]:
        ok, message = reconnect()
        print(message)
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
