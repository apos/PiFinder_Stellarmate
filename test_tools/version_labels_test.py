#!/usr/bin/env python3
"""The version the Control Center shows comes from the changelog (gui_installer/server.py, _pfsm_version).

    python3 test_tools/version_labels_test.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gui_installer"))
import server  # noqa: E402


def version_of(text):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "CHANGELOG.md"
        path.write_text(text, encoding="utf-8")
        return server._pfsm_version(path)


class PfsmVersion(unittest.TestCase):
    def test_a_release(self):
        self.assertEqual(version_of("# Changelog\n\n## [Unreleased]\n\n## [3.2.0] - 2026-11-28\n- x\n"), ("3.2.0", False))

    def test_changes_after_the_release(self):
        self.assertEqual(version_of("## [Unreleased]\n\n### Added\n\n- new\n\n## [3.2.0] - 2026-11-28\n"), ("3.2.0", True))

    def test_no_release_and_no_file(self):
        self.assertEqual(version_of("## [Unreleased]\n- x\n"), (None, False))
        self.assertEqual(server._pfsm_version(Path("/nonexistent/CHANGELOG.md")), (None, False))

    def test_this_checkout_has_one(self):
        self.assertRegex(server._pfsm_version()[0], r"^\d+\.\d+\.\d+$")


if __name__ == "__main__":
    unittest.main()
