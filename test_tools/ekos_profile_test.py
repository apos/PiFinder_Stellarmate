#!/usr/bin/env python3
"""Offline test for #819: the PiFinder client's address in Ekos' own profile. No KStars, no Web Manager.

KStars is replaced by a stand-in that behaves like ProfileEditor::setSettings of KStars 3.8.6 where it matters: a port sent
as a number falls back to the default, and a missing driver list empties the profile.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "gui_installer"))

import ekos_profile  # noqa: E402
import server  # noqa: E402

FAILED = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  " + str(detail)))
    if not ok:
        FAILED.append(name)


class Result:
    def __init__(self, returncode, stdout=""):
        self.returncode, self.stdout = returncode, stdout


class FakeKStars:
    def __init__(self, profiles, running=True, loses=None):
        self.profiles, self.running, self.loses = profiles, running, loses
        self.calls = []

    def run(self, cmd, **_kwargs):
        member, args = cmd[3].rsplit(".", 1)[1], cmd[4:]
        self.calls.append((member, args))
        if not self.running:
            return Result(2)
        if member == "getProfile":
            return Result(0, json.dumps(self.profiles.get(args[0], {})))
        if member == "editProfile":
            sent = json.loads(args[0])
            stored = dict(sent)
            for key, default in (("remote_port", 7624), ("remote_guiding_port", 4400)):
                stored[key] = int(sent[key]) if isinstance(sent.get(key), str) else default
            stored["drivers"] = dict(sent.get("drivers") or {})
            if self.loses:
                stored["drivers"].pop(self.loses, None)
            self.profiles[sent["name"]] = stored
        return Result(0)


def profile(name, remote="", web_manager=True):
    return {"name": name, "remote": remote, "use_web_manager": web_manager, "remote_host": "localhost",
            "remote_port": 7625, "remote_guiding_port": -1, "driver_source": "flatpak-stable",
            "drivers": {"CCDs": ["CCD Simulator"], "Telescopes": ["Telescope Simulator"]}}


# --- the field itself
merge = ekos_profile.merge_remote
check("an empty field gets the entry", merge("", "pf:7624") == "@pf:7624", merge("", "pf:7624"))
check("the entry is not doubled", merge("@pf:7624", "pf:7624") == "@pf:7624", merge("@pf:7624", "pf:7624"))
check("an entry without port counts as port 7624", merge("@pf", "pf:7624") == "@pf:7624", merge("@pf", "pf:7624"))
check("a changed address replaces the old one", merge("@old:7624", "new:7624", ["old:7624"]) == "@new:7624")
check("removing takes only the PiFinder entry",
      merge("driver@cam:7624,@pf:7624,@other:7624", None, ["pf:7624"]) == "driver@cam:7624,@other:7624")
check("the old label form is recognised", merge("PiFinder LX200@pf:7624", None, ["pf:7624"]) == "")

# --- writing it
k = FakeKStars({"full": profile("full"), "other": profile("other")})
before = dict(k.profiles["full"])
status, detail = ekos_profile.set_remote("full", "pf:7624", reselect="other", run=k.run, sleep=lambda _s: None)
check("address written", (status, detail) == (ekos_profile.WRITTEN, "@pf:7624"), (status, detail))
check("nothing else in the profile changed", dict(k.profiles["full"], remote="") == before, k.profiles["full"])
check("the profile selected before is selected again", ("setProfile", ["other"]) in k.calls, k.calls)
k.calls.clear()
status, _ = ekos_profile.set_remote("full", "pf:7624", run=k.run, sleep=lambda _s: None)
check("a second time nothing is written",
      status == ekos_profile.UNCHANGED and all(m == "getProfile" for m, _a in k.calls), (status, k.calls))
check("no such profile", ekos_profile.set_remote("nope", "pf:7624", run=k.run)[0] == ekos_profile.NO_PROFILE)
k = FakeKStars({"local": profile("local", web_manager=False)})
check("a profile without Web Manager stays as it is",
      ekos_profile.set_remote("local", "pf:7624", run=k.run)[0] == ekos_profile.NOT_NEEDED
      and k.profiles["local"]["remote"] == "")
k = FakeKStars({}, running=False)
check("KStars not running", ekos_profile.set_remote("full", "pf:7624", run=k.run)[0] == ekos_profile.NO_KSTARS)
k = FakeKStars({"full": profile("full")}, loses="CCDs")
status, detail = ekos_profile.set_remote("full", "pf:7624", run=k.run, sleep=lambda _s: None)
check("a lost driver is reported", status == ekos_profile.FAILED and "drivers" in detail, (status, detail))

# --- what the Control Center does with it
saved, logged = [], []
server._save_mount_bridge_desired_state = lambda: saved.append(dict(server._ekos_remote_pending))
server._mb_log = logged.append
k = FakeKStars({"full": profile("full")}, running=False)
real = ekos_profile.set_remote
ekos_profile.set_remote = lambda *a, **kw: real(*a, run=k.run, sleep=lambda _s: None, **kw)
server._queue_ekos_remote("full", "pf:7624")
server._apply_ekos_remote("full")
server._apply_ekos_remote("full")
check("while KStars is off the change stays pending, said once",
      "full" in server._ekos_remote_pending and len(logged) == 1, (server._ekos_remote_pending, logged))
check("the waiting change is not saved again on every tick", len(saved) == 1, saved)
k.running = True
server._apply_ekos_remote("full")
check("it is written as soon as KStars runs",
      k.profiles["full"]["remote"] == "@pf:7624" and not server._ekos_remote_pending, k.profiles["full"]["remote"])
server._queue_ekos_remote("full", None, "pf:7624")  # the address is removed in the Control Center
server._apply_ekos_remote("full")
check("removing the address removes it in Ekos too", k.profiles["full"]["remote"] == "", k.profiles["full"]["remote"])
k.running = False
server._queue_ekos_remote("full", "a:7624")
server._queue_ekos_remote("full", "b:7624", "a:7624")  # changed again before KStars came up
check("only the latest address is kept, the earlier one is to be removed",
      server._ekos_remote_pending["full"] == {"add": "b:7624", "drop": ["a:7624"]}, server._ekos_remote_pending)

print()
print("FAILED: %d" % len(FAILED) if FAILED else "all passed")
sys.exit(1 if FAILED else 0)
