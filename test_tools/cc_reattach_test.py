#!/usr/bin/env python3
"""Offline test: the Control Center restarts in the middle of a run and picks the run up again (2026-12-07, Axel: after the
self-update the Control Center must load the new version right away, and the running install must show again by itself).

Checks, all with temporary files and a fake setup script (no systemctl, no real setup):
  1. server._start_run: the run writes into the log file (not a pipe), RUN_STATE_FILE names it, the wrapper writes the exit
     code into RUN_RC_FILE; phases, log lines, critical warnings and the exit code arrive as before; the state file is gone
     at the end; every successful run restarts the Control Center and writes the result file for the "finished
     successfully" banner (as before 3.6.3 - 3.6.3 dropped that when the code was unchanged, Axel 2026-12-07)
  2. server._reattach_run: a run started by "another" Control Center process is shown again - the log so far, the phase
     reached - and followed to its end; a CC_RESTART marker already in the log is ignored, a new one sets restart_reason
     "mid_run"; a leftover state file of a dead run without exit code is removed
  3. bin/cc_restart.sh pfsm_restart_cc_if_code_changed: restarts (marker + systemctl) only for a Control Center that can
     reattach, when the checkout moved away from its code and gui_installer/ changed, and only once
  4. status_page.html passes restart_reason to the restart overlay
    python3 test_tools/cc_reattach_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
import server  # noqa: E402

failed = 0


def ok(cond, msg):
    global failed
    print(("ok:   " if cond else "FAIL: ") + msg)
    if not cond:
        failed += 1


def wait_until(cond, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


restarts = []
server._restart_control_center = lambda: restarts.append(time.time())

with tempfile.TemporaryDirectory() as tmp:
    t = Path(tmp)
    server.LOG_FILE = t / "gui_setup.log"
    server.RUN_RC_FILE = t / "gui_setup.rc"
    server.RUN_STATE_FILE = t / "gui_setup.run.json"
    server.RESULT_FILE = t / "gui_setup.result"
    phases = server.PHASES
    fake = t / "fake_setup.sh"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "{server.PHASE_MARKER}{phases[0]}"\n'
        'echo "step one $*"\n'
        "sleep 1\n"
        'echo "CRITICAL WARNINGS - ACTION REQUIRED"\n'
        f'echo "{server.PHASE_MARKER}{phases[2]}"\n'
        "exit 3\n"
    )
    server.SETUP_SCRIPT = fake

    # 1. a run started by this process
    started, err = server._start_run("update")
    ok(started and err is None, "run started")
    state = json.loads(server.RUN_STATE_FILE.read_text())
    ok(state["action"] == "update" and state["pid"] == server._process.pid, "RUN_STATE_FILE names the run")
    fd1 = os.readlink(f"/proc/{server._process.pid}/fd/1")
    ok(fd1 == str(server.LOG_FILE), "run writes into the log file, not a pipe")
    ok(wait_until(lambda: not server._running), "run ended")
    ok(server._exit_code == 3, f"exit code from the run (got {server._exit_code})")
    ok(server.RUN_RC_FILE.read_text().strip() == "3", "wrapper wrote the exit code file")
    ok("step one --action=update" in server._lines, "log lines arrive")
    ok(not any(l.startswith(server.PHASE_MARKER) for l in server._lines), "phase markers stay out of the log panel")
    ok(server._phase_index == 2, "phase reached")
    ok(server._had_critical_warnings, "critical warnings detected")
    ok(not server.RUN_STATE_FILE.exists(), "state file removed at the end")
    ok(not restarts and not server._cc_restart_pending, "failed run: no restart")

    fake.write_text("#!/usr/bin/env bash\necho done\nexit 0\n")
    server._start_run("update")
    ok(wait_until(lambda: not server._running) and wait_until(lambda: restarts), "successful run, code unchanged: restart after the run")
    ok(server._cc_restart_reason == "after_run" and server.RESULT_FILE.exists(), "reason after_run, result file written (banner)")
    # the page reloads while this (old) process still runs: it must not take the banner away from the new one
    early = server._consume_result_file()
    ok(not early["available"] and server.RESULT_FILE.exists(), "restart pending: old process keeps the banner data")
    restarts.clear()
    server._cc_restart_pending = False   # = the new process
    server._cc_restart_reason = None
    summary = server._consume_result_file()
    ok(summary["available"] and "done" in summary["log_tail"], "banner data: available, log tail")
    ok(not server._consume_result_file()["available"] and not server.RESULT_FILE.exists(), "banner data is read once")

    # 2. a run that "another" Control Center process started
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f'echo "{server.PHASE_MARKER}{phases[1]}"\n'
        'echo "before the restart"\n'
        f'echo "{server.CC_RESTART_MARKER}"\n'
        "sleep 2\n"
        'echo "after the restart"\n'
        f'echo "{server.CC_RESTART_MARKER}"\n'
        "sleep 1\n"
        "exit 0\n"
    )
    server.RUN_RC_FILE.unlink(missing_ok=True)
    log_out = open(server.LOG_FILE, "w")
    other = subprocess.Popen(
        ["bash", "-c", 'rc_file="$1"; shift; "$@"; rc=$?; echo "$rc" > "$rc_file.tmp" && mv -f "$rc_file.tmp" "$rc_file"; exit "$rc"',
         server.RUN_WRAPPER_NAME, str(server.RUN_RC_FILE), "bash", str(fake)],
        stdout=log_out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    log_out.close()
    server.RUN_STATE_FILE.write_text(json.dumps({"pid": other.pid, "action": "restore", "mode": "full"}))
    time.sleep(0.8)
    server._lines = ["stale line of an earlier run"]
    server._running = False
    ok(server._reattach_run(), "running run picked up")
    ok(server._running and server._last_action == "restore", "shown as running, action from the state file")
    ok(wait_until(lambda: "before the restart" in server._lines), "log so far shown again")
    ok("stale line of an earlier run" not in server._lines, "old log of this process dropped")
    ok(server._phase_index == 1, "phase reached so far restored")
    ok(not server._cc_restart_pending, "restart marker already in the log is ignored")
    ok(wait_until(lambda: "after the restart" in server._lines), "new lines followed")
    ok(wait_until(lambda: server._cc_restart_pending) and server._cc_restart_reason == "mid_run", "new restart marker: mid_run")
    ok(wait_until(lambda: not server._running), "reattached run ended")
    ok(server._exit_code == 0, f"exit code from the exit code file (got {server._exit_code})")
    ok(wait_until(lambda: restarts) and server.RESULT_FILE.exists(), "after a mid-run restart too: restart after the run, banner data")
    ok(any("restarted with the new version" in l for l in server._lines), "log says the Control Center was restarted")
    other.wait()
    server._cc_restart_pending = False
    server._cc_restart_reason = None

    server.RUN_RC_FILE.unlink(missing_ok=True)
    dead = subprocess.Popen(["true"])
    dead.wait()
    server.RUN_STATE_FILE.write_text(json.dumps({"pid": dead.pid, "action": "update", "mode": "full"}))
    ok(not server._reattach_run() and not server.RUN_STATE_FILE.exists(), "dead run without exit code: nothing, state file removed")
    ok(not server._reattach_run(), "no state file: nothing to pick up")

    # 3. bin/cc_restart.sh
    repo = t / "repo"
    stub = t / "stub"
    stub.mkdir()
    (stub / "sudo").write_text(f'#!/bin/sh\necho "$@" >> {t}/sudo.calls\n')
    (stub / "sleep").write_text("#!/bin/sh\nexit 0\n")
    for f in ("sudo", "sleep"):
        (stub / f).chmod(0o755)
    g = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "gui_installer").mkdir()
    (repo / "gui_installer" / "server.py").write_text("v1\n")
    (repo / "README.md").write_text("a\n")
    subprocess.run(g + ["add", "-A"], check=True)
    subprocess.run(g + ["commit", "-qm", "c1"], check=True)
    c1 = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / "README.md").write_text("b\n")
    subprocess.run(g + ["commit", "-qam", "c2"], check=True)
    c2 = subprocess.run(g + ["rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    (repo / "gui_installer" / "server.py").write_text("v2\n")
    subprocess.run(g + ["commit", "-qam", "c3"], check=True)

    def cc_restart(env_extra):
        (t / "sudo.calls").unlink(missing_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("PFSM_CC_")}
        env.update(env_extra, PATH=f"{stub}:{os.environ['PATH']}")
        out = subprocess.run(["bash", "-c", f'source {REPO}/bin/cc_restart.sh; pfsm_restart_cc_if_code_changed "$1"; '
                              f'pfsm_restart_cc_if_code_changed "$1"', "x", str(repo)],
                             capture_output=True, text=True, env=env).stdout
        calls = (t / "sudo.calls").read_text() if (t / "sudo.calls").exists() else ""
        return out, calls

    out, calls = cc_restart({"PFSM_CC_REATTACH": "1", "PFSM_CC_CODE_HEAD": c1})
    ok("###CC_RESTART###" in out and calls.count("restart --no-block pifinder-control-center.service") == 1,
       "gui_installer changed: marker and one restart (called twice)")
    out, calls = cc_restart({"PFSM_CC_CODE_HEAD": c1})
    ok(not out and not calls, "Control Center that cannot reattach (pipe): no restart")
    subprocess.run(g + ["checkout", "-q", c2], check=True)
    out, calls = cc_restart({"PFSM_CC_REATTACH": "1", "PFSM_CC_CODE_HEAD": c1})
    ok(not out and not calls, "only files outside gui_installer/ changed: no restart")
    out, calls = cc_restart({"PFSM_CC_REATTACH": "1", "PFSM_CC_CODE_HEAD": c2})
    ok(not out and not calls, "checkout is the loaded code: no restart")
    out, calls = cc_restart({"PFSM_CC_REATTACH": "1", "PFSM_CC_CODE_HEAD": c1, "PFSM_CC_RESTARTED": "1"})
    ok(not out and not calls, "already restarted in this run: no second restart")

# 4. page
page = (REPO / "gui_installer" / "status_page.html").read_text()
ok(page.count("enterCcRestartingState(data.restart_reason)") == 2, "page passes restart_reason from /state and /log")
ok("reason === 'mid_run'" in page and 'id="cc-restart-text"' in page, "overlay text for a restart in the middle of a run")

print("\nFAILED: %d" % failed if failed else "\nALL OK")
sys.exit(1 if failed else 0)
