#!/usr/bin/env python3
"""gui_installer/gsc_sim.py: start/stop of the GSC sky simulation, against a temporary directory and a harmless child process.

    python3 test_tools/gsc_sim_test.py
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import gsc_sim as g  # noqa: E402

CHILD = """import signal, sys, time
signal.signal(signal.SIGINT, lambda *a: (print('restored', flush=True), sys.exit(0)))
time.sleep(60)
"""


class FakeIndi:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def disconnect_device(self, device):
        if self.fail:
            raise RuntimeError("no such device")
        self.calls.append(("disconnect", device))

    def connect_device(self, device):
        self.calls.append(("connect", device))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = {k: getattr(g, k) for k in ("STATE_PATH", "LOG_PATH", "ORIGINAL_IMAGE_BACKUP", "FOLLOW_SCRIPT", "PF_PYTHON",
                                                 "PF_TEST_IMAGE", "PF_REPO", "GSC_DATA", "set_test_mode", "pifinder_status", "FOLLOWER_MARK",
                                                 "LANDING_PATH")}
        g.STATE_PATH, g.LOG_PATH = self.tmp / "state.json", self.tmp / "log"
        g.ORIGINAL_IMAGE_BACKUP = self.tmp / "orig.png"
        g.LANDING_PATH = self.tmp / "landing.json"
        (self.tmp / "images").mkdir()
        g.PF_REPO = self.tmp / "repo"   # not a git checkout: the picture on disk is the fallback
        g.PF_TEST_IMAGE = self.tmp / "images" / "pifinder_debug_02.png"
        g.PF_TEST_IMAGE.write_bytes(b"original")
        g.FOLLOW_SCRIPT = self.tmp / "child_sky_follow.py"   # the name carries the mark the liveness check looks for
        g.FOLLOW_SCRIPT.write_text(CHILD)
        g.PF_PYTHON = Path(sys.executable)
        g.GSC_DATA = str(self.tmp)
        g.FOLLOWER_MARK = "child_sky_follow.py"
        self.test_mode = {"on": False}
        g.pifinder_status = lambda: {"debug_solve": self.test_mode["on"], "solution": {"solve_source": "CAM"}}

        def set_mode(want):
            self.test_mode["on"] = want
            return want
        g.set_test_mode = set_mode
        self.have_gsc = g.shutil.which(g.GSC_BINARY) or Path("/usr/local/bin/gsc").exists()

    def tearDown(self):
        try:
            g.stop()
        except Exception:
            pass
        for k, v in self.saved.items():
            setattr(g, k, v)


class MountStandIn:
    """INDI as far as the wait needs it: the mount's position."""
    def __init__(self, ra=3.0, dec=60.0):
        self.position = (ra, dec)

    def get_properties(self, device=None, timeout=5, stop_after=None):
        return {device: {"EQUATORIAL_EOD_COORD": {"elements": {"RA": str(self.position[0]), "DEC": str(self.position[1])}}}}


class WaitUntilPiFinderFollows(Base):
    """The simulation start returns when PiFinder solves where the mount is (see _wait_until_pifinder_follows)."""

    def setUp(self):
        super().setUp()
        self.clock = {"t": 1000.0}
        self.sleeps = []

    def now(self):
        return self.clock["t"]

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.clock["t"] += seconds

    def status_with(self, ra_h, dec, age=1.0):
        return {"debug_solve": True, "solution": {"solve_source": "CAM", "RA": ra_h * 15.0, "Dec": dec,
                                                   "last_solve_success": self.clock["t"] - age}}

    def wait(self, **kw):
        return g._wait_until_pifinder_follows("Telescope Simulator", kw.pop("indi", MountStandIn()), sleep=self.sleep, now=self.now, **kw)

    def test_it_returns_at_once_when_the_solve_is_where_the_mount_is(self):
        g.pifinder_status = lambda: self.status_with(3.0, 60.0)
        self.assertIsNone(self.wait())
        self.assertEqual(self.sleeps, [])

    def test_it_waits_while_pifinder_still_solves_the_test_picture(self):
        picture = (18.9632, 33.62)   # the fixed place of the unchanged test picture
        answers = iter([picture, picture, picture, (3.0, 60.0)])
        g.pifinder_status = lambda: self.status_with(*next(answers))
        self.assertIsNone(self.wait())
        self.assertEqual(len(self.sleeps), 3, "three looks at the picture's place, then the mount's")

    def test_an_old_solve_is_no_proof_even_where_it_matches(self):
        stale = {"t": True}

        def status():
            s = self.status_with(3.0, 60.0, age=60.0 if stale["t"] else 1.0)
            if len(self.sleeps) >= 2:
                stale["t"] = False
            return s
        g.pifinder_status = status
        self.assertIsNone(self.wait())
        self.assertEqual(len(self.sleeps), 3, "three looks at the old solve, then a fresh one")

    def test_it_gives_up_with_a_warning_and_never_raises(self):
        g.pifinder_status = lambda: self.status_with(18.9632, 33.62)
        warning = self.wait(timeout=5.0)
        self.assertIn("does not follow the mount", warning)
        self.assertIn("alignment model", warning)
        self.assertEqual(len(self.sleeps), 5)

    def test_without_a_way_to_compare_it_does_not_wait(self):
        g.pifinder_status = lambda: self.status_with(18.9632, 33.62)
        self.assertIsNone(g._wait_until_pifinder_follows("Telescope Simulator", FakeIndi(), sleep=self.sleep, now=self.now))
        self.assertEqual(self.sleeps, [])

    def test_a_mount_that_does_not_answer_is_not_waited_for(self):
        class Silent:
            def get_properties(self, **kw):
                raise OSError("no indiserver")
        g.pifinder_status = lambda: self.status_with(18.9632, 33.62)
        self.assertIsNone(self.wait(indi=Silent()))


class StartWaitsForPiFinder(Base):
    """start() returns only after PiFinder follows the mount, and says so when it does not."""

    def run_start(self, answer):
        real, asked, real_availability = g._wait_until_pifinder_follows, [], g.availability
        g._wait_until_pifinder_follows = lambda device, indi: asked.append(device) or answer
        g.availability = lambda: (True, "")  # these tests are about the waiting, not about the star catalogue tool being installed
        try:
            started = g.start("off", "Telescope Simulator", indi=FakeIndi(),
                              popen=lambda cmd, **kw: subprocess.Popen([sys.executable, str(g.FOLLOW_SCRIPT)], **kw))
        finally:
            g._wait_until_pifinder_follows = real
            g.availability = real_availability
        return started, asked

    def test_start_asks_for_the_mount_it_follows(self):
        started, asked = self.run_start(None)
        self.assertEqual(asked, ["Telescope Simulator"])
        self.assertTrue(started["running"], started)
        self.assertEqual(started["warnings"], [])

    def test_start_reports_a_pifinder_that_does_not_follow(self):
        started, _ = self.run_start("PiFinder does not follow the mount yet (x)")
        self.assertTrue(started["ok"])
        self.assertIn("PiFinder does not follow the mount yet (x)", started["warnings"])


class BuildCommand(Base):
    def test_typical_landing_error(self):
        cmd = g.build_command("typical", "Telescope Simulator", "/x/orig.png")
        self.assertIn("--goto-error-east", cmd)
        self.assertEqual(cmd[cmd.index("--goto-error-east") + 1], "8.0")
        self.assertEqual(cmd[cmd.index("--goto-error-north") + 1], "-5.0")
        self.assertEqual(cmd[cmd.index("--device") + 1], "Telescope Simulator")
        self.assertEqual(cmd[cmd.index("--restore") + 1], "/x/orig.png")

    def test_a_perfect_mount_has_no_landing_error(self):
        self.assertNotIn("--goto-error-east", g.build_command("off"))

    def test_unknown_landing_is_refused(self):
        with self.assertRaises(ValueError):
            g.build_command("huge")

    def test_the_follower_reads_the_landing_error_from_a_file(self):
        cmd = g.build_command("typical")
        self.assertEqual(cmd[cmd.index("--goto-error-file") + 1], str(g.LANDING_PATH))


class Availability(Base):
    def test_missing_pieces_are_named(self):
        g.FOLLOW_SCRIPT = self.tmp / "nope.py"
        self.assertIn("follower script", g.availability()[1])
        g.FOLLOW_SCRIPT = self.tmp / "child_sky_follow.py"
        g.PF_PYTHON = self.tmp / "nopython"
        self.assertIn("PiFinder is not installed", g.availability()[1])

    def test_a_missing_picture_folder_is_named(self):
        g.PF_TEST_IMAGE = self.tmp / "nodir" / "x.png"
        self.assertIn("test picture folder", g.availability()[1])


class LastLanding(Base):
    def test_without_a_file_it_is_typical(self):
        self.assertEqual(g.last_landing(), "typical")

    def test_the_value_chosen_last_is_kept_after_a_stop(self):
        g.write_landing_file("large")
        self.assertEqual(g.last_landing(), "large")
        self.assertEqual(g.status(include_pifinder=False)["last_landing"], "large")

    def test_a_broken_or_unknown_value_falls_back_to_typical(self):
        g.LANDING_PATH.write_text("not json")
        self.assertEqual(g.last_landing(), "typical")
        g.LANDING_PATH.write_text('{"landing": "huge"}')
        self.assertEqual(g.last_landing(), "typical")


class StartStop(Base):
    def setUp(self):
        super().setUp()
        if not self.have_gsc:
            self.skipTest("gsc is not installed here")

    def test_start_then_stop_cleans_up(self):
        indi = FakeIndi()
        started = g.start("typical", "Telescope Simulator", indi=indi, popen=lambda cmd, **kw: subprocess.Popen(
            [sys.executable, str(g.FOLLOW_SCRIPT)], **kw))
        self.assertTrue(started["ok"], started)
        self.assertTrue(started["running"])
        self.assertTrue(self.test_mode["on"], "Test Mode is switched on")
        self.assertEqual(indi.calls, [("disconnect", "PiFinder Simulator")])
        self.assertEqual(g.status()["landing"], "typical")
        self.assertEqual(g.ORIGINAL_IMAGE_BACKUP.read_bytes(), b"original", "the original picture is backed up")
        stopped = g.stop(indi=indi, wait=5)
        self.assertFalse(stopped["running"])
        self.assertFalse(self.test_mode["on"], "Test Mode was off before, so it is switched off again")
        self.assertEqual(indi.calls[-1], ("connect", "PiFinder Simulator"), "the old device is connected again")
        self.assertFalse(g.STATE_PATH.exists())

    def test_test_mode_that_was_already_on_stays_on(self):
        self.test_mode["on"] = True
        g.start("off", indi=None, popen=lambda cmd, **kw: subprocess.Popen([sys.executable, str(g.FOLLOW_SCRIPT)], **kw))
        g.stop(wait=5)
        self.assertTrue(self.test_mode["on"])

    def test_a_second_start_does_not_start_a_second_follower(self):
        popen = lambda cmd, **kw: subprocess.Popen([sys.executable, str(g.FOLLOW_SCRIPT)], **kw)  # noqa: E731
        first = g.start("off", popen=popen)
        pid = g.read_state()["pid"]
        second = g.start("off", popen=popen)
        self.assertEqual(g.read_state()["pid"], pid)
        self.assertTrue(second["warnings"])
        self.assertTrue(first["running"])

    def test_start_waits_until_the_new_follower_is_seen(self):
        # Right after Popen the kernel may not have filled /proc/<pid>/cmdline yet, so _alive() says False for a moment
        # (seen in the v3.3.3 regression run on stellarmate-vm). start() must wait for it instead of reporting "not running".
        real_alive, calls = g._alive, []

        def not_seen_yet(pid):   # the first calls see no follower, as in the kernel window
            calls.append(pid)
            return False if len(calls) <= 4 else real_alive(pid)

        g._alive = not_seen_yet
        try:
            started = g.start("off", popen=lambda cmd, **kw: subprocess.Popen([sys.executable, str(g.FOLLOW_SCRIPT)], **kw))
        finally:
            g._alive = real_alive
        self.assertTrue(started["running"], started)

    def test_a_missing_old_device_is_only_a_warning(self):
        started = g.start("off", indi=FakeIndi(fail=True), popen=lambda cmd, **kw: subprocess.Popen(
            [sys.executable, str(g.FOLLOW_SCRIPT)], **kw))
        self.assertTrue(started["ok"])
        self.assertTrue(any("left alone" in w for w in started["warnings"]))
        self.assertFalse(g.read_state()["old_simulator_disconnected"])

    def test_the_original_comes_from_git_not_from_a_leftover_frame(self):
        repo = self.tmp / "gitrepo"
        (repo / "test_images").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        (repo / "test_images" / "pifinder_debug_02.png").write_bytes(b"the real original")
        subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"], check=True)
        (repo / "test_images" / "pifinder_debug_02.png").write_bytes(b"a simulated frame left behind")
        g.PF_REPO = repo
        g.PF_TEST_IMAGE = repo / "test_images" / "pifinder_debug_02.png"
        g.ORIGINAL_IMAGE_BACKUP.write_bytes(b"stale backup")
        g._back_up_original_image()
        self.assertEqual(g.ORIGINAL_IMAGE_BACKUP.read_bytes(), b"the real original")

    def test_stop_without_a_running_simulation_is_harmless(self):
        out = g.stop()
        self.assertFalse(out["running"])

    def test_a_stale_state_file_is_not_running(self):
        g.write_state({"pid": 2 ** 22 + 12345})
        self.assertFalse(g.status()["running"])


class SimulationState(Base):
    def test_off_when_nothing_runs(self):
        self.assertEqual(g.simulation_state(False, True, "CAM"), "off")

    def test_on_only_when_it_really_works(self):
        self.assertEqual(g.simulation_state(True, True, "CAM"), "on")

    def test_follower_without_test_mode_is_not_on(self):
        """The inconsistent state seen after an update restarted PiFinder: the follower lives, Test Mode is off."""
        self.assertEqual(g.simulation_state(True, False, "CAM_FAILED"), "restoring")

    def test_no_solve_yet_is_starting(self):
        self.assertEqual(g.simulation_state(True, True, "CAM_FAILED"), "starting")
        self.assertEqual(g.simulation_state(True, True, None), "starting")

    def test_pifinder_not_answering_is_waiting(self):
        self.assertEqual(g.simulation_state(True, None, None), "waiting")

    def test_old_solve_is_not_on(self):
        """#386: PiFinder keeps saying "CAM" when nothing gets solved any more."""
        self.assertEqual(g.simulation_state(True, True, "CAM", g.SOLVE_STALLED_SEC + 2), "stalled")
        self.assertEqual(g.simulation_state(True, True, "CAM", 1.0), "on")

    def test_a_sleeping_pifinder_is_not_stalled(self):
        """Asleep it takes a picture every 30 s only (plus exposure and solve)."""
        self.assertEqual(g.simulation_state(True, True, "CAM", 35.0), "on")

    def test_a_named_problem_is_stalled_also_without_a_solve(self):
        self.assertEqual(g.simulation_state(True, True, "CAM_FAILED", None, "no_stars"), "stalled")
        self.assertEqual(g.simulation_state(True, True, "CAM", 1.0, "solver_stuck"), "stalled")
        self.assertEqual(g.simulation_state(True, False, "CAM_FAILED", None, "no_stars"), "restoring")

    def test_status_ignores_causes_while_the_simulation_starts(self):
        mark, g.FOLLOWER_MARK = g.FOLLOWER_MARK, "python"
        real = g.pifinder_status
        health = {"image_age": 0, "attempt_age": 0, "stars_age": 500, "centroids": 0, "camera_fallback": True}
        g.pifinder_status = lambda: {"debug_solve": True, "solution": {"solve_source": "CAM_FAILED"}, "solve_health": health}
        try:
            for started, state, problem in ((time.time(), "starting", None), (time.time() - 100, "stalled", "no_stars")):
                g.write_state({"pid": os.getpid(), "started": started})
                out = g.status()
                self.assertEqual((out["state"], out["solve_problem"]), (state, problem))
        finally:
            g.pifinder_status = real
            g.FOLLOWER_MARK = mark
            g.write_state({})

    def test_status_takes_the_age_from_the_last_solve(self):
        g.write_state({"pid": os.getpid()})
        mark, g.FOLLOWER_MARK = g.FOLLOWER_MARK, "python"   # this process stands in for the follower
        real = g.pifinder_status
        try:
            for age, state in ((120, "stalled"), (2, "on")):
                g.pifinder_status = lambda: {"debug_solve": True, "solution": {"solve_source": "CAM", "last_solve_success": time.time() - age}}
                out = g.status()
                self.assertEqual(out["state"], state)
                self.assertAlmostEqual(out["solve_age"], age, delta=5)
        finally:
            g.pifinder_status = real
            g.FOLLOWER_MARK = mark
            g.write_state({})   # before the base class calls stop(), which would signal this process


class Heal(Base):
    def setUp(self):
        super().setUp()
        g.write_state({"pid": os.getpid()})
        g.FOLLOWER_MARK = "python"   # this very process stands in for the follower
        g._last_heal = 0.0
        self.sets = []
        g.set_test_mode = lambda want: (self.sets.append(want), want)[1]

    def tearDown(self):
        # this process stands in for the follower: forget it BEFORE the base class calls stop(), which would send it a SIGINT
        try:
            g.STATE_PATH.unlink()
        except OSError:
            pass
        super().tearDown()

    def test_test_mode_that_went_off_is_switched_on_again(self):
        self.test_mode["on"] = False
        s = g.status(heal=True)
        self.assertEqual(self.sets, [True])
        self.assertTrue(s["healed"])

    def test_it_does_not_toggle_twice_within_the_cooldown(self):
        self.test_mode["on"] = False
        g.status(heal=True)
        g.status(heal=True)
        self.assertEqual(self.sets, [True])

    def test_nothing_to_heal_when_test_mode_is_on(self):
        self.test_mode["on"] = True
        g.status(heal=True)
        self.assertEqual(self.sets, [])

    def test_a_plain_status_never_changes_anything(self):
        self.test_mode["on"] = False
        g.status()
        self.assertEqual(self.sets, [])

    def test_status_carries_the_state(self):
        self.test_mode["on"] = False
        self.assertEqual(g.status()["state"], "restoring")
        self.test_mode["on"] = True
        self.assertEqual(g.status()["state"], "on")   # the stub PiFinder reports CAM


class Restore(Base):
    """The simulation stays the way it was last chosen: across an update, a crash and a reboot."""

    def setUp(self):
        super().setUp()
        self._saved = (g.start, g.availability)
        g._restore_times[:] = []
        self.started = []
        g.availability = lambda: (True, "")

        def fake_start(landing="typical", device=g.DEFAULT_MOUNT, indi=None, popen=None):
            self.started.append((landing, device))
            g.write_state({"pid": os.getpid(), "landing": landing, "device": device, "test_mode_was_on": True,
                           "old_simulator_disconnected": False})
            return {"ok": True}
        g.start = fake_start
        self.dead = {"pid": 2 ** 22 + 12345, "landing": "large", "device": "Telescope Simulator", "test_mode_was_on": False,
                     "old_simulator_disconnected": True}

    def tearDown(self):
        g.start, g.availability = self._saved
        try:
            g.STATE_PATH.unlink()   # the stand-in pid is this very process: do not let stop() signal it
        except OSError:
            pass
        super().tearDown()

    def test_no_state_means_the_user_did_not_want_it(self):
        self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: True), "none")
        self.assertEqual(self.started, [])

    def test_a_dead_follower_is_started_again_with_its_old_settings(self):
        g.write_state(self.dead)
        self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: True), "restarted")
        self.assertEqual(self.started, [("large", "Telescope Simulator")])
        state = g.read_state()
        self.assertFalse(state["test_mode_was_on"], "what the first start recorded is kept, not overwritten")
        self.assertTrue(state["old_simulator_disconnected"])

    def test_the_old_simulator_device_is_kept_out_of_the_way_again(self):
        g.write_state(self.dead)
        indi = FakeIndi()
        g.restore(indi=indi, now=lambda: 1000.0, mount_answers=lambda d: True)
        self.assertEqual(indi.calls, [("disconnect", "PiFinder Simulator")])

    def test_two_restarts_are_not_closer_than_the_gap(self):
        g.write_state(self.dead)
        g.restore(now=lambda: 1000.0, mount_answers=lambda d: True)
        g.write_state(self.dead)
        self.assertEqual(g.restore(now=lambda: 1000.0 + g.RESTORE_MIN_GAP_SEC - 1, mount_answers=lambda d: True), "waiting")
        self.assertEqual(len(self.started), 1)

    def test_a_follower_that_keeps_dying_is_given_up_on(self):
        t = 1000.0
        for _ in range(g.RESTORE_MAX_PER_WINDOW):
            g.write_state(self.dead)
            self.assertEqual(g.restore(now=lambda: t, mount_answers=lambda d: True), "restarted")
            t += g.RESTORE_MIN_GAP_SEC + 1
        g.write_state(self.dead)
        self.assertEqual(g.restore(now=lambda: t, mount_answers=lambda d: True), "gave-up")
        self.assertEqual(g.read_state()["pid"], self.dead["pid"], "the wish stays on file")

    def test_after_the_window_it_tries_again(self):
        t = 1000.0
        for _ in range(g.RESTORE_MAX_PER_WINDOW):
            g.write_state(self.dead)
            g.restore(now=lambda: t, mount_answers=lambda d: True)
            t += g.RESTORE_MIN_GAP_SEC + 1
        g.write_state(self.dead)
        self.assertEqual(g.restore(now=lambda: t + g.RESTORE_WINDOW_SEC, mount_answers=lambda d: True), "restarted")

    def test_unavailable_keeps_the_wish(self):
        g.availability = lambda: (False, "no gsc")
        g.write_state(self.dead)
        self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: True), "unavailable")
        self.assertEqual(g.read_state()["pid"], self.dead["pid"])

    def test_no_restart_while_the_mount_does_not_answer_and_it_is_not_counted(self):
        g.write_state(self.dead)
        for _ in range(g.RESTORE_MAX_PER_WINDOW + 2):
            self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: False), "waiting-for-indi")
        self.assertEqual(self.started, [], "a follower started before INDI is up only dies with 'no position'")
        self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: True), "restarted", "the attempts were not used up")

    def test_the_mount_that_has_to_answer_is_the_one_the_simulation_follows(self):
        g.write_state(self.dead)
        asked = []
        g.restore(now=lambda: 1000.0, mount_answers=lambda d: asked.append(d) or True)
        self.assertEqual(asked, ["Telescope Simulator"])

    def test_a_running_follower_gets_its_test_mode_back(self):
        g.write_state({"pid": os.getpid()})
        g.FOLLOWER_MARK = "python"
        g._last_heal = 0.0
        sets = []
        g.set_test_mode = lambda want: (sets.append(want), want)[1]
        self.test_mode["on"] = False
        self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: True), "healed")
        self.assertEqual(sets, [True])
        self.assertEqual(self.started, [])


class FollowChangedMount(Base):
    """The profile was switched to another mount: the running follower must not keep following a device that is gone."""

    def setUp(self):
        super().setUp()
        self._saved = (g.start, g.availability)
        g._restore_times[:] = []
        self.started = []
        g.availability = lambda: (True, "")

        def fake_start(landing="typical", device=g.DEFAULT_MOUNT, indi=None, popen=None):
            self.started.append((landing, device))
            g.write_state({"pid": os.getpid(), "landing": landing, "device": device, "test_mode_was_on": True,
                           "old_simulator_disconnected": False})
            return {"ok": True}
        g.start = fake_start
        g.FOLLOWER_MARK = "python"          # this very process stands in for the follower
        self.stopped = []
        self._saved_stop = g._stop_follower
        g._stop_follower = lambda pid, wait=8.0: self.stopped.append(pid) or []
        g.write_state({"pid": os.getpid(), "landing": "large", "device": "LX200 OnStep", "test_mode_was_on": False,
                       "old_simulator_disconnected": True})
        g.set_test_mode = lambda want: want

    def tearDown(self):
        g._stop_follower = self._saved_stop
        g.start, g.availability = self._saved
        try:
            g.STATE_PATH.unlink()   # the stand-in pid is this very process: do not let stop() signal it
        except OSError:
            pass
        super().tearDown()

    def _answers(self, up):
        return lambda d: d in up

    def test_the_follower_moves_to_the_active_mount_when_the_old_one_is_gone(self):
        what = g.restore(now=lambda: 1000.0, mount_answers=self._answers({"Telescope Simulator"}), active_mount=lambda: "Telescope Simulator")
        self.assertEqual(what, "followed-mount-changed")
        self.assertEqual(self.started, [("large", "Telescope Simulator")], "same landing, new mount")
        self.assertEqual(self.stopped, [os.getpid()])

    def test_what_the_first_start_recorded_is_kept(self):
        g.restore(now=lambda: 1000.0, mount_answers=self._answers({"Telescope Simulator"}), active_mount=lambda: "Telescope Simulator")
        st = g.read_state()
        self.assertTrue(st["old_simulator_disconnected"])
        self.assertFalse(st["test_mode_was_on"])

    def test_nothing_happens_while_the_followed_mount_still_answers(self):
        what = g.restore(now=lambda: 1000.0, mount_answers=self._answers({"LX200 OnStep", "Telescope Simulator"}),
                         active_mount=lambda: "Telescope Simulator")
        self.assertNotEqual(what, "followed-mount-changed")
        self.assertEqual(self.started, [])

    def test_nothing_happens_when_the_new_mount_does_not_answer_yet(self):
        what = g.restore(now=lambda: 1000.0, mount_answers=self._answers(set()), active_mount=lambda: "Telescope Simulator")
        self.assertNotEqual(what, "followed-mount-changed")
        self.assertEqual(self.started, [])

    def test_nothing_happens_when_the_active_mount_is_unknown_or_the_same(self):
        for active in (lambda: None, lambda: "LX200 OnStep"):
            g.restore(now=lambda: 1000.0, mount_answers=self._answers({"Telescope Simulator"}), active_mount=active)
        self.assertEqual(self.started, [])
        g.restore(now=lambda: 1000.0, mount_answers=self._answers({"Telescope Simulator"}), active_mount=None)
        self.assertEqual(self.started, [])

    def test_a_failing_lookup_never_breaks_the_watchdog(self):
        def boom():
            raise RuntimeError("indiserver not answering")
        g.restore(now=lambda: 1000.0, mount_answers=self._answers({"Telescope Simulator"}), active_mount=boom)
        self.assertEqual(self.started, [])

    def test_a_follower_that_keeps_being_switched_is_bounded(self):
        t = 1000.0
        results = []
        for i in range(g.RESTORE_MAX_PER_WINDOW + 2):
            g.write_state({"pid": os.getpid(), "landing": "large", "device": "LX200 OnStep", "test_mode_was_on": False,
                           "old_simulator_disconnected": True})
            results.append(g.restore(now=lambda t=t: t, mount_answers=self._answers({"Telescope Simulator"}),
                                     active_mount=lambda: "Telescope Simulator"))
            t += g.RESTORE_MIN_GAP_SEC + 1
        self.assertEqual(results.count("followed-mount-changed"), g.RESTORE_MAX_PER_WINDOW)


class StatusShape(Base):
    def test_status_lists_the_landing_choices(self):
        ids = [x["id"] for x in g.status()["landings"]]
        self.assertEqual(ids, ["off", "typical", "large"])

    def test_not_running_has_no_details(self):
        s = g.status()
        self.assertFalse(s["running"])
        self.assertIsNone(s["landing"])
        self.assertIsNone(s["solve_source"])


class SimulatorModelTest(unittest.TestCase):
    class Indi:
        def __init__(self):
            self.calls = []

        def set_switch(self, device, prop, element):
            self.calls.append((device, prop, element))

    def test_the_simulator_gets_a_sound_model(self):
        indi = self.Indi()
        self.assertIsNone(g.prepare_simulator_mount("Telescope Simulator", indi))
        self.assertIn(("Telescope Simulator", "ALIGNMENT_SUBSYSTEM_MATH_PLUGINS", "SVD Math Plugin"), indi.calls)
        self.assertIn(("Telescope Simulator", "ALIGNMENT_POINTSET_ACTION", "CLEAR"), indi.calls)

    def test_a_real_mount_is_never_touched(self):
        indi = self.Indi()
        self.assertIsNone(g.prepare_simulator_mount("LX200 OnStep", indi))
        self.assertEqual(indi.calls, [])


class SwitchingAndRecentreTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.saved = g.STATE_PATH, g.NUDGE_PATH, g._alive
        g.STATE_PATH = Path(self.dir) / "gsc_sim.json"
        g.NUDGE_PATH = Path(self.dir) / "nudge.json"

    def tearDown(self):
        g.STATE_PATH, g.NUDGE_PATH, g._alive = self.saved

    def test_the_watchdog_stays_out_while_somebody_switches(self):
        import threading
        answers = []
        with g.switching():
            other = threading.Thread(target=lambda: answers.append(g.restore()))
            other.start()
            other.join(5)
        self.assertEqual(answers, ["busy"])
        self.assertNotEqual(g.restore(), "busy")

    def test_another_process_holds_it_off_too(self):
        code = ("import sys, time; sys.path.insert(0, %r); import gsc_sim as g; from pathlib import Path; "
                "g.STATE_PATH = Path(%r); ctx = g.switching(); ctx.__enter__(); print('held', flush=True); time.sleep(20)"
                % (os.path.dirname(g.__file__), str(g.STATE_PATH)))
        child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), "held")
            self.assertEqual(g.restore(), "busy")
        finally:
            child.kill()
            child.wait()
            child.stdout.close()

    def test_start_and_stop_can_be_nested(self):
        with g.switching():
            with g.switching() as free:
                self.assertTrue(free)

    def test_recentre_only_while_a_simulation_runs(self):
        g._alive = lambda pid: False
        self.assertFalse(g.recentre())
        self.assertFalse(g.NUDGE_PATH.exists())
        g._alive = lambda pid: True
        self.assertTrue(g.recentre())
        self.assertIn("recentre", g.NUDGE_PATH.read_text())


class SetLanding(Base):
    """The landing error is a runtime setting (bm 00237): typical -> large while the simulation runs."""

    def setUp(self):
        super().setUp()
        if not self.have_gsc:
            self.skipTest("gsc is not installed here")
        self.commands = []

    def popen(self, cmd, **kw):
        """The harmless child, with the real arguments on its command line (the follower's own check reads them there)."""
        self.commands.append(cmd)
        return subprocess.Popen([sys.executable, str(g.FOLLOW_SCRIPT)] + cmd[2:], **kw)

    def landing_file(self):
        return json.loads(g.LANDING_PATH.read_text())

    def start(self, landing, popen=None, **kw):
        """g.start(), then wait until the child really is the follower: right after Popen /proc/<pid>/cmdline can still show the
        parent for a moment, and set_landing() would then find "not running" (failed once in a regression run, 2026-11-30)."""
        result = g.start(landing, popen=popen or self.popen, **kw)
        end = time.time() + 5
        while time.time() < end and not g._alive(g.read_state().get("pid")):
            time.sleep(0.02)
        return result

    def test_typical_to_large_while_running(self):
        indi = FakeIndi()
        self.assertTrue(self.start("typical", device="Telescope Simulator", indi=indi)["ok"])
        self.assertEqual(self.landing_file(), {"landing": "typical", "east": 8.0, "north": -5.0}, "the start writes the file")
        before = g.read_state()
        result = g.set_landing("large", popen=self.popen)
        after = g.read_state()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["state"], "on")
        self.assertEqual(result["landing"], "large")
        self.assertFalse(result["restarted"], "the follower reads the file: no restart")
        self.assertEqual(after["pid"], before["pid"], "the same follower runs on")
        self.assertEqual(len(self.commands), 1, "nothing was started a second time")
        self.assertEqual(self.landing_file(), {"landing": "large", "east": 16.0, "north": -10.0})
        self.assertTrue(self.test_mode["on"], "Test Mode stays on")
        self.assertEqual(after["device"], "Telescope Simulator", "the followed mount is the same")
        self.assertEqual(indi.calls, [("disconnect", "PiFinder Simulator")], "no INDI device was touched by the change")
        for key in ("test_mode_was_on", "old_simulator_disconnected", "started"):
            self.assertEqual(after[key], before[key], key)

    def test_the_same_value_changes_nothing(self):
        self.start("large")
        mtime = g.LANDING_PATH.stat().st_mtime_ns
        result = g.set_landing("large", popen=self.popen)
        self.assertTrue(result["ok"])
        self.assertEqual(g.LANDING_PATH.stat().st_mtime_ns, mtime)

    def test_a_follower_from_before_the_change_is_restarted_with_the_new_value(self):
        old = lambda cmd, **kw: subprocess.Popen([sys.executable, str(g.FOLLOW_SCRIPT)], **kw)  # noqa: E731  (no --goto-error-file)
        self.test_mode["on"] = False
        self.start("typical", popen=old)
        before = g.read_state()
        result = g.set_landing("large", popen=self.popen)
        after = g.read_state()
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["restarted"])
        self.assertNotEqual(after["pid"], before["pid"])
        self.assertEqual(after["landing"], "large")
        self.assertIn("16.0", self.commands[-1], "the new follower starts with the large error")
        self.assertFalse(after["test_mode_was_on"], "what the first start recorded about Test Mode is kept")
        self.assertTrue(self.test_mode["on"])

    def test_the_watchdog_restarts_with_the_changed_value(self):
        self.start("typical")
        g.set_landing("large", popen=self.popen)
        pid = g.read_state()["pid"]
        os.kill(pid, 9)
        os.waitpid(pid, 0)
        g._restore_times.clear()
        self.assertEqual(g.restore(popen=self.popen, mount_answers=lambda d: True), "restarted")
        self.assertEqual(g.read_state()["landing"], "large")
        self.assertIn("16.0", self.commands[-1])

    def test_not_running_is_refused_and_an_unknown_value_too(self):
        self.assertFalse(g.set_landing("large", popen=self.popen)["ok"])
        with self.assertRaises(ValueError):
            g.set_landing("huge", popen=self.popen)



class ChooseMount(unittest.TestCase):
    """Which mount the sky simulation follows (found on a Pi 4 with an OnStep mount, 2026-12-03: the Bridge was not running, the
    simulation took the Telescope Simulator blindly, which the profile did not have, and waited for it for ever)."""

    def test_the_bridges_active_mount_comes_first(self):
        self.assertEqual(g.choose_mount("LX200 OnStep", "Other", lambda: ["Third"], lambda d: True), ("LX200 OnStep", None))

    def test_then_the_mount_remembered_for_the_bridge(self):
        self.assertEqual(g.choose_mount(None, "LX200 OnStep", lambda: ["Third"], lambda d: True), ("LX200 OnStep", None))

    def test_then_the_one_connected_mount_of_the_profile_not_the_simulator(self):
        self.assertEqual(g.choose_mount(None, None, lambda: ["LX200 OnStep"], lambda d: False), ("LX200 OnStep", None))

    def test_several_connected_mounts_are_refused_with_their_names(self):
        mount, error = g.choose_mount(None, None, lambda: ["LX200 OnStep", "EQMod Mount"], lambda d: True)
        self.assertIsNone(mount)
        self.assertIn("LX200 OnStep, EQMod Mount", error)

    def test_the_telescope_simulator_only_when_it_is_there(self):
        self.assertEqual(g.choose_mount(None, None, lambda: [], lambda d: d == g.DEFAULT_MOUNT), (g.DEFAULT_MOUNT, None))
        self.assertEqual(g.choose_mount(None, None, lambda: [], lambda d: False), (None, g.NO_MOUNT_ERROR))

    def test_a_failing_profile_lookup_counts_as_no_mount(self):
        def boom():
            raise RuntimeError("web manager down")
        self.assertEqual(g.choose_mount(None, None, boom, lambda d: False), (None, g.NO_MOUNT_ERROR))


class DeadFollowerMovesToTheMountThatIsThere(Restore):
    """A dead follower whose mount does not answer is started on the mount the simulation should follow now, instead of
    'waiting-for-indi' for ever (with 3.3.3 it waited for the Telescope Simulator in a profile with only an OnStep mount)."""

    def test_it_is_started_on_the_mount_that_answers(self):
        g.write_state(self.dead)   # followed: Telescope Simulator, follower dead
        what = g.restore(now=lambda: 1000.0, mount_answers=lambda d: d == "LX200 OnStep", active_mount=lambda: "LX200 OnStep")
        self.assertEqual(what, "followed-mount-changed")
        self.assertEqual(self.started, [("large", "LX200 OnStep")], "same landing, the mount that is there")
        st = g.read_state()
        self.assertFalse(st["test_mode_was_on"], "what the first start recorded is kept")
        self.assertTrue(st["old_simulator_disconnected"])

    def test_it_still_waits_when_no_other_mount_answers(self):
        g.write_state(self.dead)
        for active in (None, lambda: None, lambda: "Telescope Simulator", lambda: "LX200 OnStep"):
            self.assertEqual(g.restore(now=lambda: 1000.0, mount_answers=lambda d: False, active_mount=active), "waiting-for-indi")
        self.assertEqual(self.started, [])


if __name__ == "__main__":
    unittest.main()
