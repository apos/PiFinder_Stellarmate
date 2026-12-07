"""Is a restore or setup run going on right now - also one started outside the Control Center?

Used by the Control Center (server.py) and the post-update notice (bin/smos_update_guard.py) so that neither starts a second
restore_after_smos_update.sh next to a running one (2026-12-06, Axel: it must not be possible to start it "by accident"; on a
Pi 4 the restore had been started from the shell while the Control Center still offered its button). Only /proc is read.
"""
import os
import time
from pathlib import Path

RESTORE = "restore_after_smos_update.sh"
SETUP = "pifinder_stellarmate_setup.sh"
POST_UPDATE = "smos-post-update.sh"
BEFORE_REBOOT = "smos_before_reboot.sh"
SCRIPTS = (RESTORE, SETUP, POST_UPDATE, BEFORE_REBOOT)
_WHAT = {RESTORE: "Restore", SETUP: "Setup/update", POST_UPDATE: "Post-update", BEFORE_REBOOT: "Post-update before the reboot"}


def _boot_time(proc: Path):
    try:
        for line in (proc / "stat").read_text().splitlines():
            if line.startswith("btime "):
                return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return None


def _started_at(proc: Path, pid_dir: Path, btime):
    """Start time of a process (epoch seconds) from field 22 of /proc/<pid>/stat."""
    if btime is None:
        return None
    try:
        stat = (pid_dir / "stat").read_text()
        fields = stat[stat.rindex(")") + 2:].split()
        if fields[0] == "Z":
            return None
        return btime + int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def _log_of(pid_dir: Path):
    """Where the run writes its output, when that is a regular file (shell redirect / systemd-run)."""
    try:
        target = os.readlink(pid_dir / "fd" / "1")
    except OSError:
        return None
    return target if target.startswith("/") and not target.startswith(("/dev/", "/proc/")) and os.path.isfile(target) else None


def running_runs(proc_root="/proc", own_pids=()):
    """[{pid, script, started_at, log}] of running restore/setup scripts, restore first, oldest first."""
    proc = Path(proc_root)
    btime = _boot_time(proc)
    found = []
    try:
        entries = list(proc.iterdir())
    except OSError:
        return found
    for pid_dir in entries:
        if not pid_dir.name.isdigit():
            continue
        pid = int(pid_dir.name)
        if pid == os.getpid() or pid in own_pids:
            continue
        try:
            argv = (pid_dir / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        args = [a.decode(errors="replace") for a in argv[:4] if a]
        if not args or os.path.basename(args[0]) not in ("bash", "sh"):
            continue
        # only a script file counts: "bash -c '... restore_after_smos_update.sh'" is a command string, and the script it
        # starts shows up as its own process (2026-12-07, Pi 5: an ssh check that only read the script looked like a run)
        script = None
        for a in args[1:]:
            if a == "-c":
                break
            if not any(ch.isspace() for ch in a) and os.path.basename(a) in SCRIPTS:
                script = os.path.basename(a)
                break
        if script is None:
            continue
        started = _started_at(proc, pid_dir, btime)
        if started is None:
            continue
        found.append({"pid": pid, "script": script, "started_at": started, "log": _log_of(pid_dir)})
    # the wrapper first (it names both steps), then the restore, oldest first
    found.sort(key=lambda r: (r["script"] != BEFORE_REBOOT, r["script"] != RESTORE, r["started_at"]))
    return found


def describe(run, managed_pid=None):
    """One line for a page: what runs, since when, started where."""
    when = time.strftime("%H:%M", time.localtime(run["started_at"]))
    where = "from the Control Center" if managed_pid and run["pid"] == managed_pid else "outside the Control Center"
    what = _WHAT.get(run["script"], "Setup/update")
    return f"{what} is running (started {when}, {where})"
