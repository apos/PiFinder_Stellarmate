"""Why does PiFinder solve nothing? One judgement for the no-solve card, the Solve badge, the drift badge and the GSC simulation tile
(2026-12-07, Axel: the card came far too early and checked neither stars nor camera; the four displays each had their own limit).

PiFinder reports the facts in /api/status "solve_health" (diffs/state_py.diff): ages in seconds on its own clock, the number of stars
the solver found in the last picture, and whether test pictures stand in for a camera that could not be opened. A PiFinder without
that report (not updated yet) gets no judgement here, and the page behaves as before.
"""

# Nothing is a fault before this. Not shorter: a sleeping PiFinder takes one picture every 30 s only (camera_interface.py, sleep_delay).
STALL_SEC = 45.0


def judge(health, simulation=False):
    """(problem, seconds). problem is None (nothing to warn about) or
      no_camera     no real camera could be opened, PiFinder shows test pictures (not while a simulated sky is meant to be shown)
      no_picture    no picture for STALL_SEC
      solver_stuck  pictures arrive, the solver has not taken one for STALL_SEC
      no_stars      the solver looks at the pictures and has found not a single star for STALL_SEC
    "Stars, but no match" is not in the list: that is the solver at work."""
    if not health:
        return None, None
    if health.get("camera_fallback") and not simulation:
        return "no_camera", None
    for key, problem in (("image_age", "no_picture"), ("attempt_age", "solver_stuck")):
        age = health.get(key)
        if age is not None and age > STALL_SEC:
            return problem, age
    stars_age = health.get("stars_age")
    if health.get("centroids") == 0 and stars_age is not None and stars_age > STALL_SEC:
        return "no_stars", stars_age
    return None, None
