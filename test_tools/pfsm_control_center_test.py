#!/usr/bin/env python3
"""PiFinder's Tools > Control Center (On / Off), 2026-11-30: the module diffs/pfsm_control_center_py.diff adds to PiFinder and the
menu entry in diffs/menu_structure_py.diff. Runs the module as the diff creates it, with stand-ins for systemctl and for the
Control Center's /state; touches no service.

    python3 test_tools/pfsm_control_center_test.py
"""
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
DIFFS = ROOT / "diffs"
PIFINDER = Path.home() / "PiFinder"


def module_source():
    """The file the create-diff makes: every '+' line after the hunk header."""
    lines = (DIFFS / "pfsm_control_center_py.diff").read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith("@@ -0,0 "))
    return "\n".join(line[1:] for line in lines[start + 1:]) + "\n"


def load_module():
    tmp = Path(tempfile.mkdtemp())
    path = tmp / "pfsm_control_center.py"
    path.write_text(module_source(), encoding="utf-8")
    spec = importlib.util.spec_from_file_location("pfsm_control_center", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shutil.rmtree(tmp)
    return module


cc = load_module()


def done(code):
    return subprocess.CompletedProcess([], code, "", "")


class FakeUi:
    def __init__(self):
        self._selected_values = []
        self.messages = []

    def message(self, text, timeout=2, size=None):
        self.messages.append(text)


def state(running):
    return io.BytesIO(json.dumps({"running": running}).encode())


class Module(unittest.TestCase):
    def test_on_enables_and_starts_the_unit_without_waiting_for_a_password(self):
        with mock.patch.object(cc.subprocess, "run", return_value=done(0)) as run:
            self.assertTrue(cc.turn_on())
        self.assertEqual(run.call_args[0][0], ["sudo", "-n", "systemctl", "enable", "--now", "pifinder-control-center.service"])

    def test_off_disables_and_stops_it(self):
        with mock.patch.object(cc.urllib.request, "urlopen", return_value=state(False)), \
                mock.patch.object(cc.subprocess, "run", return_value=done(0)) as run:
            self.assertEqual(cc.turn_off(), "off")
        self.assertEqual(run.call_args[0][0], ["sudo", "-n", "systemctl", "disable", "--now", "pifinder-control-center.service"])

    def test_off_is_refused_during_an_install_or_update(self):
        with mock.patch.object(cc.urllib.request, "urlopen", return_value=state(True)), \
                mock.patch.object(cc.subprocess, "run") as run:
            self.assertEqual(cc.turn_off(), "busy")
        run.assert_not_called()

    def test_a_control_center_that_does_not_answer_is_no_reason_to_refuse(self):
        with mock.patch.object(cc.urllib.request, "urlopen", side_effect=OSError("refused")), \
                mock.patch.object(cc.subprocess, "run", return_value=done(0)):
            self.assertEqual(cc.turn_off(), "off")

    def test_failures(self):
        with mock.patch.object(cc.subprocess, "run", return_value=done(1)):
            self.assertFalse(cc.turn_on())
        with mock.patch.object(cc.subprocess, "run", side_effect=OSError("no sudo")):
            self.assertFalse(cc.turn_on())
        with mock.patch.object(cc.urllib.request, "urlopen", return_value=state(False)), \
                mock.patch.object(cc.subprocess, "run", return_value=done(1)):
            self.assertEqual(cc.turn_off(), "failed")

    def test_is_running_asks_systemctl(self):
        with mock.patch.object(cc.subprocess, "run", return_value=done(0)) as run:
            self.assertTrue(cc.is_running())
        self.assertEqual(run.call_args[0][0], ["systemctl", "is-active", "--quiet", "pifinder-control-center.service"])
        with mock.patch.object(cc.subprocess, "run", return_value=done(3)):
            self.assertFalse(cc.is_running())


class MenuCallbacks(unittest.TestCase):
    def test_check_mark_follows_the_service(self):
        with mock.patch.object(cc, "is_running", return_value=True):
            self.assertEqual(cc.menu_state(FakeUi()), ["On"])
        with mock.patch.object(cc, "is_running", return_value=False):
            self.assertEqual(cc.menu_state(FakeUi()), ["Off"])

    def test_on(self):
        ui = FakeUi()
        with mock.patch.object(cc, "turn_on", return_value=True):
            cc.menu_on(ui)
        self.assertEqual((ui._selected_values, ui.messages), (["On"], ["Control Center\non"]))

    def test_off(self):
        ui = FakeUi()
        with mock.patch.object(cc, "turn_off", return_value="off"):
            cc.menu_off(ui)
        self.assertEqual((ui._selected_values, ui.messages), (["Off"], ["Control Center\noff"]))

    def test_off_while_busy_keeps_the_check_mark(self):
        ui = FakeUi()
        ui._selected_values = ["On"]
        with mock.patch.object(cc, "turn_off", return_value="busy"):
            cc.menu_off(ui)
        self.assertEqual((ui._selected_values, ui.messages), (["On"], ["CC busy,\ntry later"]))

    def test_a_failure_shows_the_real_state(self):
        ui = FakeUi()
        with mock.patch.object(cc, "turn_on", return_value=False), mock.patch.object(cc, "is_running", return_value=False):
            cc.menu_on(ui)
        self.assertEqual((ui._selected_values, ui.messages), (["Off"], ["CC start\nfailed"]))

    def test_messages_fit_the_oled_popup(self):
        texts = re.findall(r'ui_module\.message\("([^"]+)"', module_source())
        self.assertTrue(texts)
        for text in texts:
            for line in text.split("\\n"):
                self.assertLessEqual(len(line), 15, text)


class Patches(unittest.TestCase):
    def test_the_menu_entry(self):
        diff = (DIFFS / "menu_structure_py.diff").read_text(encoding="utf-8")
        self.assertIn("+import PiFinder.pfsm_control_center as pfsm_control_center", diff)
        for part in ('"name": _("Control Center")', '"value_callback": pfsm_control_center.menu_state',
                     '"callback": pfsm_control_center.menu_on', '"callback": pfsm_control_center.menu_off'):
            self.assertIn(part, diff)

    def test_the_module_is_patched_before_the_menu_that_imports_it(self):
        script = (ROOT / "bin" / "patch_PiFinder_installation_files.sh").read_text(encoding="utf-8")
        module_at = script.index('diffs/pfsm_control_center_py.diff"')
        menu_at = script.index('diffs/menu_structure_py.diff"')
        self.assertLess(module_at, menu_at)
        self.assertIn('pfsm_control_center_py="${pifinder_dir}/python/PiFinder/pfsm_control_center.py"',
                      (ROOT / "bin" / "functions.sh").read_text(encoding="utf-8"))

    @unittest.skipUnless((PIFINDER / ".git").is_dir() and shutil.which("patch"), "no PiFinder checkout with git here")
    def test_the_menu_diff_applies_to_the_pinned_pifinder(self):
        setup = (DIFFS.parent / "pifinder_stellarmate_setup.sh").read_text(encoding="utf-8")
        pinned = "v" + re.search(r'^pifinder_stellarmate_version_stable="([^"]+)"', setup, re.M).group(1)
        original = subprocess.run(["git", "-C", str(PIFINDER), "show", f"{pinned}:python/PiFinder/ui/menu_structure.py"],
                                  capture_output=True, text=True)
        if original.returncode != 0:
            self.skipTest(f"{pinned} is not in {PIFINDER}")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "menu_structure.py"
            target.write_text(original.stdout, encoding="utf-8")
            result = subprocess.run(["patch", "-N", str(target), str(DIFFS / "menu_structure_py.diff")], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(os.path.exists(str(target) + ".rej"))
            compile(target.read_text(encoding="utf-8"), str(target), "exec")


if __name__ == "__main__":
    unittest.main()
