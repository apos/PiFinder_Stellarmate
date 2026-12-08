"""The PiFinder client's address in Ekos' own profile (field "Remote:") - #819.

A Control host reaches the PiFinder client through the remote entry "@host:port" of the Web Manager profile. Ekos keeps its own
copy of that profile and writes the Web Manager profile again from it when it starts the INDI server. An address that was only
entered in the Control Center is lost at that moment. So the same entry is written into Ekos' profile as well, over KStars'
D-Bus interface (editProfile), which also updates the copy the running KStars holds in memory.

editProfile takes a whole profile (KStars 3.8.6, ProfileEditor::setSettings): what is not sent falls back to a default. So the
profile is read, only "remote" is changed, the whole thing is sent back and read again. The two port numbers must be sent as
text - KStars reads them with QJsonValue::toString() and would otherwise put its defaults there.
"""
import json
import os
import subprocess
import time

import webmanager_client

WRITTEN = "written"          # the entry was changed and read back
UNCHANGED = "unchanged"      # it was already as wanted
NOT_NEEDED = "not_needed"    # this Ekos profile does not use the Web Manager, so it never overwrites it
NO_PROFILE = "no_profile"    # KStars answers but has no profile of that name
NO_KSTARS = "no_kstars"      # KStars does not answer - try again later
FAILED = "failed"            # sent, but the profile did not read back as expected


def _target(entry: str) -> str:
    """ "host:port" of a remote entry, with INDI's default port filled in."""
    target = webmanager_client.pifinder_remote_target(entry)
    return target if ":" in target else target + ":7624"


def merge_remote(current: str, add=None, drop=()) -> str:
    """The new "Remote:" field. `add` and `drop` are "host:port". Only the PiFinder entries for these addresses are touched;
    a driver or another INDI server the user chained there stays."""
    gone = set(drop)
    if add:
        gone.add(add)
    kept = [part.strip() for part in (current or "").split(",") if part.strip()]
    kept = [part for part in kept
            if not (webmanager_client.is_pifinder_remote_spec(part) and _target(part) in gone)]
    if add:
        kept.append("@" + add)
    return ",".join(kept)


def _call(run, member: str, *args):
    env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/%d/bus" % os.getuid())
    try:
        out = run(["qdbus6", "org.kde.kstars", "/KStars/Ekos", "org.kde.kstars.Ekos." + member, *args],
                  env=env, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.stdout if out.returncode == 0 else None


def read_profile(name: str, run=subprocess.run):
    """Ekos' profile as a dict, {} when there is none of that name, None when KStars does not answer."""
    text = _call(run, "getProfile", name)
    if text is None:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def set_remote(name: str, add=None, drop=(), reselect=None, run=subprocess.run, sleep=time.sleep):
    """Writes the PiFinder entry into Ekos' profile `name`. Returns (status, detail).

    editProfile selects the edited profile in Ekos; `reselect` names the one to select again afterwards."""
    before = read_profile(name, run)
    if before is None:
        return NO_KSTARS, ""
    if not before:
        return NO_PROFILE, ""
    if not before.get("use_web_manager"):
        return NOT_NEEDED, ""
    wanted = merge_remote(before.get("remote", ""), add, drop)
    if wanted == before.get("remote", ""):
        return UNCHANGED, wanted
    payload = dict(before, remote=wanted)
    for key in ("remote_port", "remote_guiding_port"):
        if key in payload:
            payload[key] = str(payload[key])
    if _call(run, "editProfile", json.dumps(payload)) is None:
        return NO_KSTARS, ""
    after = None
    for _ in range(10):  # editProfile does not wait for KStars to finish
        after = read_profile(name, run)
        if after and after.get("remote", "") == wanted:
            break
        sleep(0.3)
    if reselect and reselect != name:
        _call(run, "setProfile", reselect)
    if not after or after.get("remote", "") != wanted:
        return FAILED, "the field still reads '%s'" % (after or {}).get("remote", "?")
    changed = sorted(key for key in set(before) | set(after) if key != "remote" and before.get(key) != after.get(key))
    if changed:
        return FAILED, "written, but KStars also changed: " + "; ".join(
            "%s was %s" % (key, json.dumps(before.get(key))) for key in changed)
    return WRITTEN, wanted
