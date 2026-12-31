#!/usr/bin/env python3
"""The Control Center card on PiFinder's INDI Drivers page (#895): the routes diffs/server_py.diff adds, and the page.
Offline: the routes are taken from the diff and run in a small Flask app; systemctl is replaced. With --serve PORT the app
stays up (for a look in a browser).

    python3 test_tools/smos_card_test.py
"""
import os
import re
import sys
import textwrap
import types
import unittest

from flask import Flask, jsonify, render_template_string, request, session

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
STATE = {"running": True, "result": "off", "calls": []}


def added_routes():
    """The two /api/control_center routes, exactly as the patch writes them into PiFinder's server.py."""
    lines = [l[1:] for l in open(os.path.join(ROOT, "diffs", "server_py.diff"), encoding="utf-8") if l.startswith(("+", " "))]
    text = "".join(lines)
    start = text.index('        @app.route("/api/control_center")')
    end = text.index('        @app.route("/login"', start)
    return textwrap.dedent(text[start:end])


def fake_control_center():
    mod = types.ModuleType("PiFinder.pfsm_control_center")
    mod.is_running = lambda: STATE["running"]

    def turn_off():
        STATE["calls"].append("off")
        if STATE["result"] == "off":
            STATE["running"] = False
        return STATE["result"]
    mod.turn_off = turn_off
    pkg = types.ModuleType("PiFinder")
    pkg.pfsm_control_center = mod
    sys.modules["PiFinder"], sys.modules["PiFinder.pfsm_control_center"] = pkg, mod


def build_app():
    fake_control_center()
    app = Flask(__name__)
    app.secret_key = "test"
    exec(compile(added_routes(), "server_py.diff", "exec"), {"app": app, "jsonify": jsonify, "request": request, "session": session})
    page = open(os.path.join(ROOT, "src_pifinder", "python", "views", "smos.html"), encoding="utf-8").read()
    page = page.replace('{% extends "base.html" %}', "<!DOCTYPE html><meta charset=utf-8><style>body{background:#111;color:#ddd;font-family:sans-serif}"
                        ".card{background:#616161;padding:20px;max-width:640px}.card-title{font-size:1.5rem;display:block}.btn{background:#757575;color:#fff;border:0;padding:8px 16px;text-transform:uppercase}"
                        ".btn:disabled{background:#2e7d32}#wm-setup-details{display:none}</style>")

    @app.route("/smos")
    def smos():
        return render_template_string(page, ips=["192.168.0.105"])

    @app.route("/api/setup_gui/start", methods=["POST"])
    def start():
        STATE["calls"].append("on")
        STATE["running"] = True
        return jsonify({"ok": True})

    @app.route("/test/login")
    def login():
        session["authenticated"] = True
        return "ok"
    app.jinja_env.globals["_"] = lambda s: s
    return app


class Routes(unittest.TestCase):
    def setUp(self):
        STATE.update(running=True, result="off", calls=[])
        self.client = build_app().test_client()

    def test_state_needs_no_login(self):
        self.assertEqual(self.client.get("/api/control_center").get_json(), {"running": True, "logged_in": False})

    def test_off_needs_a_login_and_json(self):
        self.assertEqual(self.client.post("/api/control_center/off", json={}).status_code, 401)
        self.client.get("/test/login")
        self.assertEqual(self.client.post("/api/control_center/off", data="x=1", content_type="application/x-www-form-urlencoded").status_code, 415)
        self.assertEqual(STATE["calls"], [], "nothing was switched")
        self.assertEqual(self.client.post("/api/control_center/off", json={}).get_json(), {"result": "off"})
        self.assertFalse(self.client.get("/api/control_center").get_json()["running"])

    def test_off_during_an_update_is_refused(self):
        self.client.get("/test/login")
        STATE["result"] = "busy"
        self.assertEqual(self.client.post("/api/control_center/off", json={}).get_json(), {"result": "busy"})
        self.assertTrue(STATE["running"])

    def test_page_has_the_switch_and_no_stale_text(self):
        html = self.client.get("/smos").get_data(as_text=True)
        self.assertIn('id="cc-on-btn"', html)
        self.assertIn('id="cc-off-btn"', html)
        self.assertNotIn("Start Setup Wizard", html)
        self.assertNotIn("control-center-optional", html)
        heading = open(os.path.join(ROOT, "README.md"), encoding="utf-8").read()
        self.assertRegex(heading, re.compile(r"^#+ Setup GUI / Control Center \(recommended\)", re.M))


if __name__ == "__main__":
    if "--serve" in sys.argv:
        build_app().run("127.0.0.1", int(sys.argv[-1]))
    else:
        unittest.main()
