"""GSC sky simulation for the Control Center (docs/concepts/pifinder_realmode_sky_simulation.md, #344).

The mode "Real hardware + GSC simulation": a star field rendered from the GSC catalogue replaces the camera picture, PiFinder's real
solver (Cedar / tetra3) solves it, the mount is any INDI mount (the Telescope Simulator, or the real one). The work is done by
test_tools/pifinder_sky_follow.py, which watches the mount over INDI and rewrites PiFinder's Test Mode picture. This module starts and
stops it as a background process, switches PiFinder's Test Mode with it and keeps the old "PiFinder Simulator" INDI device out of the
way while the simulation runs (it would show a stale second PiFinder in KStars).

On a Control host the mount is here and PiFinder runs elsewhere: the follower still runs here and sends the picture over PiFinder's
/api/test_image; Test Mode and status are asked there (target()).

Everything that touches the system takes its paths from the module constants, so the tests can point them at a temporary directory.
"""
import json
import contextlib
import fcntl
import threading
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import solve_health

HOME = Path(os.path.expanduser("~"))
STATE_PATH = HOME / ".pfsm" / "gsc_sim.json"
LOG_PATH = HOME / ".pfsm" / "gsc_sim.log"
ORIGINAL_IMAGE_BACKUP = HOME / ".pfsm" / "gsc_sim_original_test_image.png"
REPO = Path(__file__).resolve().parent.parent
FOLLOW_SCRIPT = REPO / "test_tools" / "pifinder_sky_follow.py"
PF_PYTHON = HOME / "PiFinder" / "python" / ".venv" / "bin" / "python"
PF_REPO = HOME / "PiFinder"
PF_TEST_IMAGE = PF_REPO / "test_images" / "pifinder_debug_02.png"
GSC_BINARY = "gsc"
GSC_DATA = "/usr/share/GSC"
PF_URL = "http://127.0.0.1:8080"
OLD_SIMULATOR_DEVICE = "PiFinder Simulator"
DEFAULT_MOUNT = "Telescope Simulator"

# The error a finished GoTo of 45 degrees lands the scope off its target (east, north arcminutes); shorter slews land closer.
LANDING = {"off": None, "typical": (8.0, -5.0), "large": (16.0, -10.0)}
LANDING_LABELS = {
    "off": "none (a perfect mount)",
    "typical": "typical (8′ E / 5′ S)",
    "large": "large (16′ E / 10′ S)",
}
FOLLOWER_MARK = "pifinder_sky_follow.py"
NUDGE_PATH = Path(os.path.expanduser("~/.pfsm/gsc_sim_nudge.json"))   # the follower's NUDGE_FILE
# The landing error the running follower uses, read by it on every look (--goto-error-file): changing it needs no restart. A restart
# would put PiFinder's original test picture back for a moment, and PiFinder would solve that other sky (2026-11-30, bm 00237).
LANDING_PATH = HOME / ".pfsm" / "gsc_sim_landing.json"
LANDING_FILE_OPTION = "--goto-error-file"
_switch_lock = threading.RLock()
_switch_depth = 0


# Set by the Control Center: () -> the host PiFinder runs on when that is another computer (a Control host), else None.
PIFINDER_ELSEWHERE = None
_NOT_PINNED = object()
_pinned_target = _NOT_PINNED
_remote_base = {}


def target():
    """The computer PiFinder runs on, None for this one. A simulation that exists keeps the one it was started for."""
    if _pinned_target is not _NOT_PINNED:
        return _pinned_target
    state = read_state()
    if state.get("pid"):
        return state.get("pifinder_host")
    return PIFINDER_ELSEWHERE() if PIFINDER_ELSEWHERE else None


@contextlib.contextmanager
def _keeping_target(host):
    """A restart removes the state file before it starts anew: keep the PiFinder it was started for."""
    global _pinned_target
    before, _pinned_target = _pinned_target, host
    try:
        yield
    finally:
        _pinned_target = before


def _base_url():
    """PiFinder's web address. Elsewhere: 8080 (StellarMate) first, 80 for a PiFinder on its own OS."""
    host = target()
    if host is None:
        return PF_URL
    if host not in _remote_base:
        for port in (8080, 80):
            base = "http://%s:%d" % (host, port)
            try:
                with urllib.request.urlopen(base + "/api/status", timeout=3) as response:
                    json.loads(response.read().decode())
            except Exception:
                continue
            _remote_base[host] = base
            break
    return _remote_base.get(host, "http://%s:8080" % host)


def _follower_python():
    """PiFinder's Python where PiFinder is installed, else the Control Center's own (a Control host without PiFinder)."""
    return PF_PYTHON if PF_PYTHON.exists() else Path(sys.executable)


_renderers = set()   # Pythons known to have numpy and pillow: asked once, the mode tile polls


def _can_render():
    python = str(_follower_python())
    if python not in _renderers:
        try:
            if subprocess.run([python, "-c", "import numpy, PIL"], capture_output=True, timeout=20).returncode == 0:
                _renderers.add(python)
        except (OSError, subprocess.SubprocessError):
            pass
    return python in _renderers


def availability():
    """(ok, reason): whether this device can run the simulation at all."""
    if not FOLLOW_SCRIPT.exists():
        return False, "The sky follower script is missing (test_tools/pifinder_sky_follow.py)."
    host = target()
    if host is None:
        if not PF_PYTHON.exists():
            return False, "PiFinder is not installed on this device: the simulation needs its Python environment."
        if not PF_TEST_IMAGE.parent.exists():
            return False, "PiFinder's test picture folder is missing: the simulation needs PiFinder on this device."
    elif not _alive(read_state().get("pid")):
        # only before a start: while it runs, a restarting PiFinder must not lock the tile (it could not be stopped then)
        if not _can_render():
            return False, "The Python packages numpy and pillow are missing on this device: run the PiFinder Stellarmate update here."
        try:
            _http_json("/api/test_image")
        except Exception:
            return False, "PiFinder on %s does not answer, or needs the PiFinder Stellarmate update first." % host
    if shutil.which(GSC_BINARY) is None and not (Path("/usr/local/bin") / GSC_BINARY).exists():
        return False, "The GSC star catalogue tool (gsc) is not installed."
    if not Path(GSC_DATA).exists():
        return False, "The GSC star catalogue data is missing (%s)." % GSC_DATA
    return True, ""


def build_command(landing="typical", device=DEFAULT_MOUNT, restore=None, pifinder_url=None):
    """The command line that starts the follower."""
    if landing not in LANDING:
        raise ValueError("unknown landing error '%s'" % landing)
    cmd = [str(_follower_python() if pifinder_url else PF_PYTHON), str(FOLLOW_SCRIPT), "--device", device]
    if pifinder_url:
        cmd += ["--pifinder-url", pifinder_url]
    error = LANDING[landing]
    if error is not None:
        cmd += ["--goto-error-east", str(error[0]), "--goto-error-north", str(error[1])]
    if restore:
        cmd += ["--restore", str(restore)]
    cmd += [LANDING_FILE_OPTION, str(LANDING_PATH)]
    return cmd


def write_landing_file(landing):
    """The landing error for the running follower: {"east": arcmin, "north": arcmin}, both 0 for a perfect mount."""
    error = LANDING[landing] or (0.0, 0.0)
    LANDING_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = LANDING_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps({"landing": landing, "east": error[0], "north": error[1]}))
    os.replace(tmp, LANDING_PATH)


def last_landing():
    """The landing error chosen last (kept in LANDING_PATH after a stop), else "typical". The selection is only shown while the
    simulation runs (2026-12-01), so a new start takes this value."""
    try:
        landing = json.loads(LANDING_PATH.read_text()).get("landing")
    except (OSError, ValueError, AttributeError):
        return "typical"
    return landing if landing in LANDING else "typical"


def _reads_landing_file(pid):
    """Whether the running follower was started with --goto-error-file (one from before 2026-11-30 was not)."""
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            return LANDING_FILE_OPTION.encode() in handle.read().split(b"\0")
    except OSError:
        return False


def _alive(pid):
    """Whether pid is a running sky follower (not just any process that reuses the number)."""
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            return FOLLOWER_MARK.encode() in handle.read()
    except (OSError, ValueError):
        return False


def _wait_until_alive(pid, timeout=1.0, pause=0.005):
    """Wait until a just started follower is seen by _alive(). Popen returns as soon as exec() has closed the error pipe, but the
    kernel fills /proc/<pid>/cmdline a little later (measured on stellarmate-vm 2026-12-01: up to 0.9 ms), and in that window
    _alive() says False. Returns whether it was seen in time; a follower that dies at once is simply reported as not running."""
    deadline = time.monotonic() + timeout
    while not _alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(pause)
    return True


def read_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except (OSError, ValueError):
        return {}


def write_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state))
    os.replace(tmp, STATE_PATH)


def _http_json(path, method="GET", timeout=4):
    request = urllib.request.Request(_base_url() + path, method=method, data=b"{}" if method == "POST" else None,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())
    except OSError:
        _remote_base.clear()   # look for the port again next time
        raise


def pifinder_status():
    """PiFinder's /api/status, or None when it does not answer."""
    try:
        return _http_json("/api/status")
    except Exception:
        return None


def set_test_mode(want):
    """Switch PiFinder's Test Mode to `want` (the API only toggles). Returns the state afterwards, or None when PiFinder is unreachable."""
    status = pifinder_status()
    if status is None:
        return None
    if bool(status.get("debug_solve")) != bool(want):
        try:
            _http_json("/api/debug_solve", method="POST")
        except Exception:
            return None
    return bool(want)


def _back_up_original_image():
    """Keep PiFinder's original test picture to put back when the simulation ends.

    The original is the one in PiFinder's git checkout (HEAD): the file on disk may be a leftover simulated frame from a
    follower that was killed. Without git (or outside the checkout) the picture on disk is used once.
    """
    ORIGINAL_IMAGE_BACKUP.parent.mkdir(parents=True, exist_ok=True)
    try:
        rel = PF_TEST_IMAGE.relative_to(PF_REPO)
        shown = subprocess.run(["git", "-C", str(PF_REPO), "show", "HEAD:" + rel.as_posix()], capture_output=True, timeout=10)
        if shown.returncode == 0 and shown.stdout:
            ORIGINAL_IMAGE_BACKUP.write_bytes(shown.stdout)
            return
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    if not ORIGINAL_IMAGE_BACKUP.exists() and PF_TEST_IMAGE.exists():
        shutil.copyfile(PF_TEST_IMAGE, ORIGINAL_IMAGE_BACKUP)


SIMULATOR_MODEL_SWITCHES = (
    # (property, element): with the default "Nearest" calculation one Sync far from the current model made later GoTos land 180 degrees
    # away (reproduced 2026-11-27); "SVD" lands exactly after the same Sync. Old alignment points are cleared.
    ("ALIGNMENT_SUBSYSTEM_MATH_PLUGINS", "SVD Math Plugin"),
    ("ALIGNMENT_POINTSET_ACTION", "CLEAR"),
    ("ALIGNMENT_POINTSET_COMMIT", "ALIGNMENT_POINTSET_COMMIT"),
    ("ALIGNMENT_SUBSYSTEM_MATH_PLUGIN_INITIALISE", "ALIGNMENT_SUBSYSTEM_MATH_PLUGIN_INITIALISE"),
)


def recentre():
    """Render the sky where the mount points again (drops the follower's offset). False if no simulation is running."""
    if not _alive(read_state().get("pid")):
        return False
    NUDGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    NUDGE_PATH.write_text('{"recentre": true}')
    return True


@contextlib.contextmanager
def switching(blocking=True):
    """Held while the simulation is started, stopped or restarted - across processes. Without it the watchdog saw the follower gone in
    the middle of a stop/start and started a second one; the two painted over each other (found 2026-11-27). Re-entrant.
    Yields False (only with blocking=False) if somebody else is switching."""
    global _switch_depth
    if not _switch_lock.acquire(blocking=blocking):
        yield False
        return
    handle = None
    try:
        if _switch_depth == 0:
            STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
            handle = open(str(STATE_PATH) + ".lock", "a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
            except BlockingIOError:
                yield False
                return
        _switch_depth += 1
        try:
            yield True
        finally:
            _switch_depth -= 1
    finally:
        if handle is not None:
            handle.close()   # closing drops the file lock
        _switch_lock.release()


NO_MOUNT_ERROR = ("The Mount Bridge knows no mount yet, so the simulation would not know which mount to follow. "
                  "Connect the Mount Bridge to the mount first (INDI Mount Bridge tile), then start the simulation again.")


def choose_mount(bridge_active=None, remembered=None, profile_mounts=None, answers=None):
    """The mount the sky simulation follows: the Bridge's active mount; else the mount the Control Center remembers for the Bridge;
    else the one connected mount of the running profile (the same search the Bridge's self-heal uses); else the Telescope Simulator,
    but only if it is there. `profile_mounts` and `answers` are callables (asked only when needed). Returns (mount, error): mount is
    None when no mount is known - before, the Telescope Simulator was taken blindly and the follower waited for a device the profile
    did not have (found on a Pi 4 with an OnStep mount, 2026-12-03)."""
    if bridge_active:
        return bridge_active, None
    if remembered:
        return remembered, None
    try:
        found = list(profile_mounts()) if profile_mounts else []
    except Exception:
        found = []
    if len(found) == 1:
        return found[0], None
    if len(found) > 1:
        return None, ("The profile has more than one connected mount (%s) and the Mount Bridge is linked to none of them. "
                      "Link the Mount Bridge to the mount first, then start the simulation again." % ", ".join(found))
    if answers is not None and answers(DEFAULT_MOUNT):
        return DEFAULT_MOUNT, None
    return None, NO_MOUNT_ERROR


def prepare_simulator_mount(device, indi):
    """Give the Telescope Simulator a sound mount model. Only for the simulator - a real mount's alignment is never touched.
    Returns a warning text or None."""
    set_switch = getattr(indi, "set_switch", None)
    if device != "Telescope Simulator" or set_switch is None:
        return None
    try:
        for prop, element in SIMULATOR_MODEL_SWITCHES:
            set_switch(device, prop, element)
    except Exception as exc:  # an older simulator without the alignment subsystem
        return "The simulator's alignment model could not be reset: %s" % exc
    return None


def start(landing="typical", device=DEFAULT_MOUNT, indi=None, popen=subprocess.Popen):
    with switching():
        return _start(landing, device, indi, popen)


def _start(landing, device, indi, popen):
    """Start the simulation: the follower, Test Mode, and the old PiFinder Simulator device disconnected.

    `indi` is the indi_client module (or a stand-in): only disconnect_device() is used. Returns the status dict, with a "warnings"
    list for the parts that did not work (PiFinder not answering, the old device not there).
    """
    ok, reason = availability()
    if not ok:
        return dict(status(), ok=False, error=reason)
    if _alive(read_state().get("pid")):
        return dict(status(), ok=True, warnings=["The simulation was already running."])
    warnings = []
    warning = prepare_simulator_mount(device, indi)
    if warning:
        warnings.append(warning)
    host = target()
    if host is None:
        _back_up_original_image()   # elsewhere PiFinder restores its own picture
    pf = pifinder_status()
    test_mode_was_on = bool(pf.get("debug_solve")) if pf else False
    env = dict(os.environ, GSCDAT=GSC_DATA)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_landing_file(landing)   # before the follower starts: it must not pick up the value of an earlier run
    log = open(LOG_PATH, "ab")
    try:
        command = (build_command(landing, device, ORIGINAL_IMAGE_BACKUP) if host is None
                   else build_command(landing, device, pifinder_url=_base_url()))
        proc = popen(command, stdout=log, stderr=subprocess.STDOUT, env=env,
                     start_new_session=True, cwd=str(REPO))
    finally:
        log.close()  # the child has its own copy of the descriptor
    state = {"pid": proc.pid, "started": time.time(), "landing": landing, "device": device,
             "test_mode_was_on": test_mode_was_on, "old_simulator_disconnected": False}
    if host is not None:
        state["pifinder_host"] = host
    if set_test_mode(True) is None:
        warnings.append("PiFinder does not answer: Test Mode could not be switched on.")
    if indi is not None:
        try:
            indi.disconnect_device(OLD_SIMULATOR_DEVICE)
            state["old_simulator_disconnected"] = True
        except Exception as exc:  # the device may simply not be in this profile
            warnings.append("The old PiFinder Simulator device was left alone: %s" % exc)
    write_state(state)
    _wait_until_alive(proc.pid)   # else status() may read an empty /proc/<pid>/cmdline and say "not running"
    warning = _wait_until_pifinder_follows(device, indi)
    if warning:
        warnings.append(warning)
    return dict(status(), ok=True, warnings=warnings)


FOLLOW_WAIT_SEC = 30.0       # how long start() waits for PiFinder to solve where the mount is
FOLLOW_MATCH_DEG = 1.5       # PiFinder's J2000 solve against the mount's JNow position: under a degree apart even without the sky simulation
FOLLOW_FRESH_SEC = 20.0      # a solve older than this says nothing about where PiFinder looks now


def _angular_separation_deg(ra1_h, dec1, ra2_h, dec2):
    import math
    a1, d1, a2, d2 = math.radians(ra1_h * 15.0), math.radians(dec1), math.radians(ra2_h * 15.0), math.radians(dec2)
    c = math.sin(d1) * math.sin(d2) + math.cos(d1) * math.cos(d2) * math.cos(a1 - a2)
    return math.degrees(math.acos(max(-1.0, min(1.0, c))))


def _mount_position(device, indi):
    """The mount's (RA hours, Dec degrees) over INDI, or None when `indi` cannot tell (a stand-in) or the mount does not answer."""
    get = getattr(indi, "get_properties", None)
    if get is None:
        return None
    try:
        elements = get(device=device, timeout=5, stop_after={"EQUATORIAL_EOD_COORD"}).get(device, {})["EQUATORIAL_EOD_COORD"]["elements"]
        return float(elements["RA"]), float(elements["DEC"])
    except Exception:
        return None


def _wait_until_pifinder_follows(device, indi, timeout=None, sleep=time.sleep, now=time.time):
    """Wait until PiFinder solves where the simulated mount is. Returns a warning text, or None when it does (or when this cannot be judged).

    Right after the simulation starts PiFinder still solves the unchanged test picture: a fixed place of the sky, not where the mount
    points. The Mount Bridge in the GoTo coupling Syncs the mount to PiFinder's position as soon as it is on; with the picture's place
    that is a wrong first point in the mount's alignment model, and every later Sync (also the one after a stop) then moves the mount's
    report by more than the offset it was given (2026-12-02: `stop` of the regression run, 3 of 3 evening runs). With a solve that matches
    the mount the first point is the true one."""
    deadline = now() + (FOLLOW_WAIT_SEC if timeout is None else timeout)
    seen = "PiFinder does not answer"
    while True:
        status = pifinder_status() or {}
        solution = status.get("solution") or {}
        mount = _mount_position(device, indi)
        if mount is None or solution.get("RA") is None or solution.get("Dec") is None:
            if mount is None:
                return None          # no way to compare (a stand-in for INDI, or a mount that does not answer): nothing to wait for
            seen = "PiFinder has no solve yet"
        else:
            age = now() - float(solution.get("last_solve_success") or 0)
            apart = _angular_separation_deg(solution["RA"] / 15.0, solution["Dec"], *mount)
            if age <= FOLLOW_FRESH_SEC and apart <= FOLLOW_MATCH_DEG:
                return None
            seen = "PiFinder's last solve is %.0f s old and %.1f deg from the mount" % (age, apart)
        if now() >= deadline:
            return ("PiFinder does not follow the mount yet (%s): the Mount Bridge's first Sync after this would put a wrong point into "
                    "the mount's alignment model." % seen)
        sleep(1.0)


def _stop_follower(pid, wait=8.0):
    """Stop the follower process (it puts PiFinder's original test picture back on Ctrl-C). Returns a list of warnings."""
    warnings = []
    if _alive(pid):
        try:
            os.kill(pid, signal.SIGINT)  # the follower restores the original picture on Ctrl-C
        except OSError:
            pass
        deadline = time.time() + wait
        while time.time() < deadline and _alive(pid):
            time.sleep(0.1)
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass
            time.sleep(1.0)
        if _alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
            warnings.append("The follower had to be killed; PiFinder's test picture may not be restored.")
            if target() is not None:
                try:
                    _http_json("/api/test_image", method="DELETE")
                except Exception:
                    pass
            elif ORIGINAL_IMAGE_BACKUP.exists():
                try:
                    _copy_atomically(ORIGINAL_IMAGE_BACKUP, PF_TEST_IMAGE)
                except OSError:
                    pass
    return warnings


def _copy_atomically(src, dst):
    """Copy `src` to `dst` so that a reader never sees a half picture: PiFinder's camera reads `dst` at every capture and its process
    ends for good on a truncated PNG (see test_tools/pifinder_sky_follow.py copy_atomically())."""
    import tempfile
    fd, tmp = tempfile.mkstemp(suffix=".png", dir=os.path.dirname(os.path.abspath(dst)))
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        os.chmod(tmp, 0o644)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def stop(indi=None, wait=8.0):
    with switching():
        return _stop(indi, wait)


def _stop(indi, wait):
    """Stop the simulation: the follower (it puts PiFinder's original test picture back), Test Mode if the simulation switched it on,
    and the old PiFinder Simulator device back on if the simulation disconnected it."""
    state = read_state()
    pid = state.get("pid")
    warnings = _stop_follower(pid, wait)
    if not state.get("test_mode_was_on", False):
        if set_test_mode(False) is None:
            warnings.append("PiFinder does not answer: Test Mode could not be switched off.")
    if indi is not None and state.get("old_simulator_disconnected"):
        try:
            indi.connect_device(OLD_SIMULATOR_DEVICE)
        except Exception as exc:
            warnings.append("The old PiFinder Simulator device could not be connected again: %s" % exc)
    try:
        STATE_PATH.unlink()
    except OSError:
        pass
    return dict(status(), ok=True, warnings=warnings)


def set_landing(landing, popen=subprocess.Popen):
    with switching():
        return _set_landing(landing, popen)


def _set_landing(landing, popen):
    """Change the landing error of the running simulation (bm 00237). The follower reads it from LANDING_PATH, so it changes
    without a restart: Test Mode, the solving source, the followed mount and the Bridge's coupling are not touched, and the sky in
    the picture does not move - the new error applies to the next GoTo that finishes. The state file keeps it, so the watchdog
    starts a dead follower with it. A follower from before this change does not read the file: it is restarted with the new
    value (its picture is the original for a moment). Returns the status dict with "restarted"."""
    if landing not in LANDING:
        raise ValueError("unknown landing error '%s'" % landing)
    state = read_state()
    pid = state.get("pid")
    if not _alive(pid):
        return dict(status(), ok=False, error="The simulation is not running.")
    if state.get("landing") == landing:
        return dict(status(), ok=True, restarted=False, warnings=[])
    write_landing_file(landing)
    state["landing"] = landing
    write_state(state)
    if _reads_landing_file(pid):
        return dict(status(), ok=True, restarted=False, warnings=[])
    warnings = _stop_follower(pid)
    try:
        STATE_PATH.unlink()
    except OSError:
        pass
    with _keeping_target(state.get("pifinder_host")):
        result = _start(landing, state.get("device", DEFAULT_MOUNT), None, popen)
    fresh = read_state() if result.get("ok") else dict(state)
    fresh["test_mode_was_on"] = state.get("test_mode_was_on", False)
    fresh["old_simulator_disconnected"] = state.get("old_simulator_disconnected", False)
    write_state(fresh)
    return dict(status(), ok=bool(result.get("ok")), restarted=True, error=result.get("error"),
                warnings=warnings + result.get("warnings", []))


HEAL_COOLDOWN_SEC = 40.0   # PiFinder's camera takes up to ~30 s to act on the Test Mode command: do not toggle it twice
_last_heal = 0.0

# After this long without a solve the tile no longer says "solving" (#386); the same limit as the no-solve card (solve_health.py).
SOLVE_STALLED_SEC = solve_health.STALL_SEC


def is_running():
    """Is the sky simulation (the follower) running? Light enough for a status poll."""
    return bool(_alive(read_state().get("pid")))


def simulates(host, host_is_local):
    """Whether the PiFinder at `host` is the one the running simulation feeds."""
    if not is_running():
        return False
    fed = read_state().get("pifinder_host")
    return host_is_local if fed is None else host == fed


def simulation_state(running, test_mode, solve_source, solve_age=None, problem=None):
    """The one truth the mode tile shows. The simulation is ON only when it actually works: the follower runs, PiFinder is in Test
    Mode and solves the simulated picture. Everything in between is named, never shown as "on":
      off        nothing runs
      waiting    the follower runs but PiFinder does not answer (restarting)
      restoring  the follower runs but Test Mode is off (PiFinder was restarted): it is switched on again
      starting   follower and Test Mode are there, the first solve is not (yet)
      stalled    it solved, but the last solve is older than SOLVE_STALLED_SEC (solve_age in seconds; PiFinder keeps reporting
                 "CAM" when no new picture gets solved at all), or solve_health.judge() names a problem
      on         solving the simulated sky
    """
    if not running:
        return "off"
    if test_mode is None:
        return "waiting"
    if not test_mode:
        return "restoring"
    if problem:
        return "stalled"
    if solve_source != "CAM":
        return "starting"
    return "stalled" if solve_age is not None and solve_age > SOLVE_STALLED_SEC else "on"


def status(include_pifinder=True, heal=False):
    """What the settings tile shows. With heal=True a running simulation whose Test Mode has gone off (PiFinder restarted, e.g. by an
    update) gets it switched on again, at most once per HEAL_COOLDOWN_SEC."""
    global _last_heal
    available, reason = availability()
    state = read_state()
    running = _alive(state.get("pid"))
    out = {"available": available, "reason": reason, "running": running, "landing": state.get("landing") if running else None,
           "device": state.get("device") if running else None, "started": state.get("started") if running else None,
           "test_mode": None, "solve_source": None, "solve_age": None, "solve_problem": None, "healed": False,
           "landings": [{"id": k, "label": v} for k, v in LANDING_LABELS.items()], "last_landing": last_landing()}
    if include_pifinder and running:
        pf = pifinder_status()
        if pf:
            out["test_mode"] = bool(pf.get("debug_solve"))
            solution = pf.get("solution") or {}
            out["solve_source"] = solution.get("solve_source")
            if solution.get("last_solve_success"):
                out["solve_age"] = max(0.0, time.time() - float(solution["last_solve_success"]))
            # not while the simulation is just starting: until the first simulated picture the ages are from before it
            if time.time() - float(state.get("started") or 0) > solve_health.STALL_SEC:
                out["solve_problem"] = solve_health.judge(pf.get("solve_health"), simulation=True)[0]
            if heal and not out["test_mode"] and time.time() - _last_heal >= HEAL_COOLDOWN_SEC:
                _last_heal = time.time()
                out["healed"] = set_test_mode(True) is not None
    out["state"] = simulation_state(running, out["test_mode"], out["solve_source"], out["solve_age"], out["solve_problem"]) if (include_pifinder or not running) else ("on" if running else "off")
    return out


RESTORE_MIN_GAP_SEC = 30.0     # between two restarts of a dead follower
RESTORE_MAX_PER_WINDOW = 3     # a follower that keeps dying (mount missing, ...) is not restarted forever
RESTORE_WINDOW_SEC = 600.0
_restore_times = []


def indi_device_answers(device, host="localhost", port=7624, wait=3.0):
    """Whether the INDI server answers for `device` (it is there and defines properties). Right after a boot indiserver and the mount driver
    come up well after the Control Center: a follower started before that only dies with "no position" and would use up its restarts."""
    import socket
    try:
        with socket.create_connection((host, port), timeout=2) as sock:
            sock.sendall(('<getProperties version="1.7" device="%s"/>\n' % device).encode())
            sock.settimeout(wait)
            return b'device="%s"' % device.encode() in sock.recv(4096)
    except (OSError, ValueError):
        return False


def _follow_changed_mount(state, indi, popen, now, mount_answers, active_mount, dead=False):
    """The follower (running, or dead with `dead`) names a mount that is gone while the mount the simulation should follow
    (`active_mount()`, see choose_mount) is another one that answers: start it there. Bounded by the same window as a dead follower.
    Returns "followed-mount-changed" or None."""
    if active_mount is None:
        return None
    try:
        wanted = active_mount()
    except Exception:
        return None
    followed = state.get("device", DEFAULT_MOUNT)
    if not wanted or wanted == followed or mount_answers(followed) or not mount_answers(wanted):
        return None
    t = now()
    _restore_times[:] = [x for x in _restore_times if t - x < RESTORE_WINDOW_SEC]
    if len(_restore_times) >= RESTORE_MAX_PER_WINDOW:
        return None
    if _restore_times and t - _restore_times[-1] < RESTORE_MIN_GAP_SEC:
        return None
    _restore_times.append(t)
    if not dead:
        _stop_follower(state["pid"])
    try:
        STATE_PATH.unlink()
    except OSError:
        pass
    with _keeping_target(state.get("pifinder_host")):
        result = start(state.get("landing", "typical"), wanted, indi=None, popen=popen)
    fresh = read_state() if result.get("ok") else dict(state)
    fresh["test_mode_was_on"] = state.get("test_mode_was_on", False)
    fresh["old_simulator_disconnected"] = state.get("old_simulator_disconnected", False)
    write_state(fresh)
    return "followed-mount-changed" if result.get("ok") else None


def restore(indi=None, popen=subprocess.Popen, now=time.time, mount_answers=indi_device_answers, active_mount=None):
    with switching(blocking=False) as free:
        if not free:
            return "busy"   # somebody is switching the simulation right now
        return _restore(indi, popen, now, mount_answers, active_mount)


def _restore(indi, popen, now, mount_answers, active_mount):
    """Keep the simulation the way it was last chosen, across updates, crashes and reboots.

    The state file exists from "start" until "stop" - it is the memory of what the user wants. So:
      * state file, follower running -> PiFinder's Test Mode is switched on again if an update/restart put it off (status(heal=True))
      * state file, follower dead    -> the follower is started again (at most RESTORE_MAX_PER_WINDOW times per RESTORE_WINDOW_SEC,
                                        at least RESTORE_MIN_GAP_SEC apart), keeping what the first start recorded about Test Mode
                                        and the old PiFinder Simulator device
      * no state file                -> the user did not want it: nothing happens.
      * follower running, but the mount it follows is gone and the Bridge's active mount is another one that answers (the profile was
        switched, e.g. from a real mount to the Telescope Simulator) -> the follower is restarted on the active mount. Without this it
        follows a device that no longer exists and the picture never moves, while the tile says "on".
      * follower dead and the mount it follows does not answer, but the mount it should follow now is another one that answers
        -> started there (before, it waited for the old device for ever: "waiting-for-indi").
    `active_mount` is a callable returning the mount the simulation should follow now (or None); the Control Center passes
    choose_mount() over the Bridge's active mount, the remembered mount and the running profile.
    Returns a short word for logging: "none", "healthy", "healed", "restarted", "waiting", "waiting-for-indi", "gave-up", "unavailable",
    "followed-mount-changed".
    """
    state = read_state()
    if not state.get("pid"):
        return "none"
    if _alive(state["pid"]):
        moved = _follow_changed_mount(state, indi, popen, now, mount_answers, active_mount)
        if moved:
            return moved
        return "healed" if status(heal=True).get("healed") else "healthy"
    ok, _reason = availability()
    if not ok:
        return "unavailable"
    if not mount_answers(state.get("device", DEFAULT_MOUNT)):
        # The mount it followed does not answer. If the mount the simulation should follow now is another one that answers (the
        # profile has a different mount), start the follower there instead of waiting for a device that will not come.
        moved = _follow_changed_mount(state, indi, popen, now, mount_answers, active_mount, dead=True)
        if moved:
            return moved
        return "waiting-for-indi"    # not counted as an attempt: INDI or the mount driver is not up yet (boot, profile switch)
    t = now()
    _restore_times[:] = [x for x in _restore_times if t - x < RESTORE_WINDOW_SEC]
    if len(_restore_times) >= RESTORE_MAX_PER_WINDOW:
        return "gave-up"
    if _restore_times and t - _restore_times[-1] < RESTORE_MIN_GAP_SEC:
        return "waiting"
    _restore_times.append(t)
    try:
        STATE_PATH.unlink()          # start() refuses to start while the old state names a living follower; it is dead, so write anew
    except OSError:
        pass
    with _keeping_target(state.get("pifinder_host")):
        result = start(state.get("landing", "typical"), state.get("device", DEFAULT_MOUNT), indi=None, popen=popen)
    if not result.get("ok"):
        write_state(state)           # keep the wish, try again later
        return "unavailable"
    fresh = read_state()
    fresh["test_mode_was_on"] = state.get("test_mode_was_on", False)
    fresh["old_simulator_disconnected"] = state.get("old_simulator_disconnected", False)
    write_state(fresh)
    if indi is not None and fresh["old_simulator_disconnected"]:
        try:
            indi.disconnect_device(OLD_SIMULATOR_DEVICE)   # a restart of the INDI drivers may have brought it back
        except Exception:
            pass
    return "restarted"
