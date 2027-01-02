#!/usr/bin/env python3
"""Offline test of the one judgement "why does nothing solve" (gui_installer/solve_health.py) and of what the server hands to the page.
    python3 test_tools/solve_health_test.py
"""
import io
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
import gsc_sim  # noqa: E402
import server  # noqa: E402
import solve_health  # noqa: E402

failed = 0


def ok(cond, msg):
    global failed
    print(("ok:   " if cond else "FAIL: ") + msg)
    if not cond:
        failed += 1


def health(**kw):
    h = {"image_age": 0.3, "attempt_age": 0.3, "stars_age": 0.3, "centroids": 40, "camera_fallback": False}
    h.update(kw)
    return h


def problem(**kw):
    return solve_health.judge(health(**kw))[0]


ok(solve_health.judge(None) == (None, None), "a PiFinder without the report: no judgement")
ok(problem() is None, "solving: no problem")
ok(problem(image_age=35, attempt_age=35, stars_age=35) is None, "asleep (a picture every 30 s): no problem")
ok(problem(image_age=20, attempt_age=20, stars_age=20, centroids=0) is None, "a short gap: no problem")
ok(problem(centroids=0, stars_age=44) is None, "no stars for 44 s: not yet")
ok(problem(centroids=0, stars_age=46) == "no_stars", "not a single star for 45 s: no_stars")
ok(problem(centroids=3, stars_age=0.3) is None, "stars but no match: the solver at work, no problem")
ok(problem(image_age=46, attempt_age=46) == "no_picture", "no picture for 45 s: no_picture (before solver_stuck)")
ok(problem(attempt_age=46, stars_age=46) == "solver_stuck", "pictures arrive, the solver takes none: solver_stuck")
ok(problem(camera_fallback=True) == "no_camera", "test pictures instead of a camera: no_camera")
ok(solve_health.judge(health(camera_fallback=True), simulation=True)[0] is None, "a simulated sky is no missing camera")
ok(solve_health.judge(health(camera_fallback=True, image_age=60), simulation=True)[0] == "no_picture",
   "but a simulated sky without pictures is a problem")


# the server passes it on to the page
class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


status = {"debug_solve": False, "solution": {"solve_source": "CAM_FAILED"}, "solve_health": health(centroids=0, stars_age=60)}
real_urlopen, real_running = server.urllib.request.urlopen, gsc_sim.is_running
server.urllib.request.urlopen = lambda url, timeout=0: Reply(json.dumps(status if url.endswith("/api/status") else {}).encode())
gsc_sim.is_running = lambda: True
gsc_sim.read_state = lambda: {}   # the running follower of this device must not decide the test: here it feeds the local PiFinder
try:
    out = server._pifinder_solve_status("8080")
    ok(out["solve_health_supported"] and out["solve_problem"] == "no_stars" and out["stars_in_picture"] == 0, "server: cause and star count")
    status["solve_health"] = health(camera_fallback=True)
    ok(server._pifinder_solve_status("8080", "localhost")["solve_problem"] is None, "server: local simulation running, no 'no camera'")
    gsc_sim.is_running = lambda: False
    ok(server._pifinder_solve_status("8080", "localhost")["solve_problem"] == "no_camera", "server: no simulation, camera replaced")
    del status["solve_health"]
    out = server._pifinder_solve_status("8080")
    ok(out["solve_health_supported"] is False and out["solve_problem"] is None, "server: an older PiFinder is marked as such")
    # the PiFinder software's own version, as PiFinder's /api/status reports it
    ok(out["pifinder_version"] is None, "server: a PiFinder that does not report its version: None")
    status["software_version"] = "2.6.4"
    ok(server._pifinder_solve_status("8080", "192.168.0.105")["pifinder_version"] == "2.6.4", "server: the version of the PiFinder asked, remote host included")
finally:
    server.urllib.request.urlopen, gsc_sim.is_running = real_urlopen, real_running

# the patch script applies what PiFinder needs for the report
diffs = {n: (REPO / "diffs" / n).read_text() for n in ("state_py.diff", "solver_health_py.diff", "camera_pi_py.diff", "api_extensions_py.diff")}
ok("def solve_health" in diffs["state_py.diff"] and "note_star_extraction" in diffs["solver_health_py.diff"]
   and "set_camera_fallback(fell_back)" in diffs["camera_pi_py.diff"] and '"solve_health": _field("solve_health", ss.solve_health)' in diffs["api_extensions_py.diff"],
   "the four diffs carry the report")
ok("diffs/solver_health_py.diff" in (REPO / "bin" / "patch_PiFinder_installation_files.sh").read_text(), "the new diff is applied by the patch script")

print("\nFAILED: %d" % failed if failed else "\nALL OK")
sys.exit(1 if failed else 0)
