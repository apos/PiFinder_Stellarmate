#!/usr/bin/env python3
"""
Local web GUI for pifinder_stellarmate_setup.sh: shows live install progress
in a browser instead of a bare terminal, and drives the script's
--action=reinstall|update|cancel flag so no one has to sit at a keyboard
answering prompts (including the venv-bootstrap two-pass restart).

Stdlib only (http.server + subprocess) on purpose: this tool's job is to run
pifinder_stellarmate_setup.sh, which is what creates the PiFinder venv and
installs its pip requirements in the first place — it must work with nothing
but the bare system python3.
"""

import base64
import datetime
import hashlib
import hmac
import json
import os
import re
import shutil
import socket
import sqlite3
import platform
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import http.cookiejar
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode

import pam_auth
import clock_status
import control_host_guard
import control_host_link
import ekos_profile
import catalog_images
import extra_packages
import run_detect
import gsc_sim
import indiserver_health
import name_entry
import ekos_session
import link_heal
import solve_health
import indi_client
import webmanager_client

# Moved off 8765 (issue #481): KStars/Ekos's native MCP server (and its AI
# assistant) default to 8765 too, so the two collided on any device running
# both. LEGACY_PORT is only still used to reach a peer Control Center that has
# not been updated yet (see _cc_proxy_get()).
PORT = 8777
LEGACY_PORT = 8765
# Same account + mechanism PiFinder's own Remote login checks
# (sys_utils.verify_password("stellarmate", password)) - one password to
# remember for both. Only the page and state-changing actions require it;
# /state and /log stay open so PiFinder's PFSM page can cross-origin
# poll status and show "Setup Wizard is running" without a login prompt.
AUTH_USER = "stellarmate"
AUTH_REALM = "PiFinder Setup"
GUI_DIR = Path(__file__).resolve().parent
REPO_ROOT = GUI_DIR.parent
SETUP_SCRIPT = REPO_ROOT / "pifinder_stellarmate_setup.sh"
RESTORE_SCRIPT = REPO_ROOT / "bin" / "restore_after_smos_update.sh"
BEFORE_REBOOT_SCRIPT = REPO_ROOT / "bin" / "smos_before_reboot.sh"
_compat_cache = None  # (time, report) of /api/compat_check
# SMOS version at the last completed setup/restore (written by
# bin/functions.sh's record_smos_version()); lives in /home, so it survives a
# SMOS root reset. A different /etc/stellarmate/version means the update
# wiped the root filesystem - see bin/smos_update_guard.py for the case where
# this Control Center itself is gone.
SMOS_VERSION_FILE = Path("/etc/stellarmate/version")
SMOS_VERSION_RECORD_FILE = REPO_ROOT / ".smos_version_restored"
PIFINDER_DIR = Path.home() / "PiFinder"
PIFINDER_VENV_PY = PIFINDER_DIR / "python" / ".venv" / "bin" / "python3"
# Installed by pifinder_stellarmate_setup.sh's "Configuring hardware &
# services" phase - existing is a sharper "was setup ever completed far
# enough to run PiFinder" signal than PIFINDER_DIR alone (see
# _startup_hardware_test()'s own comment: the checkout can exist while a
# run still died before ever reaching this phase).
PIFINDER_SERVICE_UNIT = Path("/etc/systemd/system/pifinder.service")
GPSD_PORT = 2947
# Thumbnails, not the full-resolution originals used elsewhere (e.g. the
# README) - these are only ever shown small on this page (128px/78px tall),
# so serving the originals wasted a lot of load time for nothing (the
# HeyApos one alone was ~2MB at 1920x1080 for a 78px-tall footer logo).
PIFINDER_IMAGE = REPO_ROOT / "docs" / "images" / "readme" / "PiFinder_thumb.jpg"
AVVP_LOGO = REPO_ROOT / "docs" / "images" / "readme" / "avvp_2019_logo_wortmarke_neg_thumb.png"
HEYAPOS_LOGO = REPO_ROOT / "docs" / "images" / "readme" / "HeyApos_Wortmarke_logo_thumb.png"
# Negative/for-dark-background variant - matches this page's own #111 body background.
PROJECT_LOGO = REPO_ROOT / "docs" / "images" / "logo" / "PiFinder-Stellarmate_Wortmarke_Negativ_fuer-dunklen-hg.png"
# Just the round penguin mark, cropped from PROJECT_LOGO and pre-shrunk to
# 96x96 (#268: sticky header icon, shown at ~22px - only needs enough
# resolution for retina, not the full wordmark's 950x179).
PROJECT_ICON = REPO_ROOT / "docs" / "images" / "logo" / "PiFinder-Stellarmate_icon_negativ_fuer-dunklen-hg.png"
# OLED-mirror placeholder images (2026-09-12, direct feedback: "Das ist nicht
# vom Device abhängig!") - bundled directly with this checkout, not read from
# ~/PiFinder/images/welcome.png the way this used to work. That file only
# ever exists once PiFinder itself has been cloned, and the red-tinted
# version used to be generated on the fly via PiFinder's own venv (Pillow) -
# meaning a device with no PiFinder installed yet (or no venv built yet) had
# no placeholder to show at all, just a blank black tile. Both are now static
# assets: blue is PiFinder's own upstream splash exactly as cloned; red is
# the same image pre-converted to red-channel-only, matching the real OLED's
# actual rendering (see displays.py's RED_RGB color mask) - see
# status_page.html's updatePiFinderStatusAndWizardLink() for which one shows
# when, driven by the same live state the wait-overlay text already uses.
PIFINDER_WELCOME_IMAGE_BLUE = GUI_DIR / "pifinder_welcome_blue.png"
PIFINDER_WELCOME_IMAGE_RED = GUI_DIR / "pifinder_welcome_red.png"
LOG_FILE = REPO_ROOT / ".gui_setup.log"
# Written just before a successful run's self-restart (see
# _restart_control_center()) so the fresh process can tell the reloaded page
# "the run you were watching actually finished OK" - otherwise that whole
# result (and the log content, even though LOG_FILE itself survives) is
# invisible to a brand-new process with empty in-memory state. Deliberately
# consumed (read once, then deleted - see /last_run_summary below) rather
# than relying only on an age check, so a write that's somehow interrupted
# or never cleaned up can't linger and get misattributed to some later,
# unrelated restart - found live 2026-08-01.
RESULT_FILE = REPO_ROOT / ".gui_setup.result"
# A run's exit code and what the run is, so a restarted Control Center can pick up a run that is still going (2026-12-07, Axel:
# the Control Center must load the new version right after the self-update, and the run must show again by itself). The run
# writes its output to LOG_FILE (not a pipe to this process), the wrapper of _start_run() writes RUN_RC_FILE when it ends.
RUN_RC_FILE = REPO_ROOT / ".gui_setup.rc"
RUN_STATE_FILE = REPO_ROOT / ".gui_setup.run.json"
RUN_WRAPPER_NAME = "pfsm-cc-run"  # $0 of the wrapper's "bash -c", identifies it in /proc
# (Live-tested 2026-12-07 on stellarmate-vm: an update that changes this file restarts the Control Center mid-run.)
STATUS_PAGE = GUI_DIR / "status_page.html"
HELP_PAGE = GUI_DIR / "help.html"
# 2026-09-01, basic-memory pifinder-stellarmate/00106, issue #240: unlike
# RESULT_FILE (deliberately NOT meant to survive - see its own comment) or
# the Truth Injector's own "always starts back OFF" guarantee (main(), the
# pkill next to _truth_injector_watchdog's start), Mount Bridge's desired
# state (link, coupling mode, connect-intent - see _mb_desired_mount's own
# comment block) has no such "must reset" reason behind it: it's just
# in-memory bookkeeping for the readiness watchdog that happened to not
# survive a restart. Found live: a Control Center restart (this project's
# own redeploy workflow, but equally a StellarMate reboot or a future OTA
# update) silently discarded it, so the very watchdog meant to catch
# "doesn't match what was asked for" had nothing left to compare against.
MOUNT_BRIDGE_DESIRED_STATE_FILE = REPO_ROOT / ".mount_bridge_desired_state.json"


def _page_version() -> str:
    """Short content hash of status_page.html - lets an already-open browser
    tab notice its HTML/JS has changed on disk (e.g. this file was edited, or
    the whole service was restarted with newer code) even though it has no
    other way to find out short of the user manually reloading. Cheap enough
    to read+hash on every /page_version request - this file is a few hundred
    KB at most, polled at most every few seconds by any one client."""
    return hashlib.sha256(STATUS_PAGE.read_bytes()).hexdigest()[:12]
# Deliberately decoupled from PiFinder's own web server/codebase: this just
# shells out to test_tools/fake_mode.sh (see its own header comment for the
# full rationale), which itself toggles between the real systemd service and
# a fake-hardware instance via the pifinder-remote skill's pf_remote.py.
FAKE_MODE_SCRIPT = REPO_ROOT / "test_tools" / "fake_mode.sh"
FAKE_MODE_PORT = 8081

# Waveshare 3.5" LCD dev/test setup (basic-memory/pifinder-stellarmate/00024,
# 00030) - the overlay that drives it (waveshare35b-v2) claims GPIO lines a
# real HAT's OLED/keypad also need, so it can only be on OR the real HAT,
# never both. Pi firmware overlays only apply at boot, so toggling it always
# means editing /boot/config.txt and rebooting - see _set_lcd_overlay(). Once
# active, pifinder-fake-mode-autostart.service (see pi_config_files/) starts
# Fake Mode plus the screen mirror automatically at boot - nothing left to
# start manually here.
CONFIG_TXT = Path("/boot/config.txt")
WAVESHARE_OVERLAY = "dtoverlay=waveshare35b-v2"
LCD_FRAMEBUFFER = Path("/dev/fb1")  # exists iff the overlay is currently active

# A plain USB/2.4GHz-dongle numpad bridged to PiFinder's /api/key (evdev,
# see test_tools/fb_keyboard_bridge.py's own header) - unlike the LCD above,
# this needs no GPIO or overlay at all, works against either Real or Fake
# Mode (auto-probed, and self-heals across a mode switch on its own - see
# the script's send()), and has nothing to do with the physical display - it
# was wrongly bundled with the LCD's autostart at first (see 00031). Managed
# as its own systemd unit (pifinder-numpad-bridge.service, see
# pi_config_files/) rather than a tracked Popen, so "on" persists across
# reboots the same way pifinder-control-center.service's own enabled-state
# does - see 00035.
KEYBOARD_BRIDGE_SERVICE = "pifinder-numpad-bridge.service"

# Must match the phase() call sites (and their order) in pifinder_stellarmate_setup.sh.
PHASES = [
    "Checking versions",
    "Setting up hardware access",
    "Cloning or updating PiFinder",
    "Installing system packages",
    "Creating Python venv",
    "Installing Python requirements",
    "Downloading star catalog",
    "Configuring hardware & services",
    "Building INDI drivers",
    "Setup complete",
]
# --mode=indi_only's own, much shorter phase() call sequence - a completely
# separate list, not a subset of PHASES, since "Building INDI drivers" also
# appears there: matching by name against the full list (see _ingest_run_line()
# below) would otherwise land on that entry's position in PHASES (index 8 of
# 10) and mark everything before it - hardware access, cloning, venv, star
# catalog, none of which indi_only mode ever runs - as falsely "done". Found
# live (2026-07-28) via the Control Center's own checklist showing exactly
# that.
PHASES_INDI_ONLY = [
    "Installing INDI build dependencies",
    "Building INDI drivers",
    "Setup complete",
]
PHASE_MARKER = "###PHASE### "
REBOOT_MARKER = "###REBOOT_NEEDED### "
# Printed by the setup (bin/cc_restart.sh) right before it restarts this Control Center in the middle of a run, because the run
# updated the Control Center's own code. The page then shows the restart overlay and reloads; the new process picks the run up.
CC_RESTART_MARKER = "###CC_RESTART###"

_lock = threading.Lock()

# Single-host lock (2026-09-11, direct feedback): the Control Center has no
# concept of "who is currently in control" - PAM Basic Auth is one shared
# credential for everyone, ThreadingHTTPServer genuinely runs concurrent
# requests from different clients in parallel, and mbActionInFlight
# (status_page.html) is a per-tab JS variable that protects nothing against
# a second, independent browser session. Concretely risky on a Control host:
# the same CC is commonly open both locally on that device and remotely
# (e.g. a Mac browser over the LAN) - two clients issuing driver/profile
# mutations around the same time is exactly the kind of unnecessary,
# self-inflicted load/race this project has already been chasing (see the
# pollMbLog() duplicate-render race, and the #238 investigation this
# followed). Model: one client at a time holds a lease ("host") and may
# mutate; every other client is read-only. A lease-based single-writer lock
# (not a hard, permanent claim) so a crashed/closed tab doesn't lock
# everyone out forever - see HOST_LEASE_TIMEOUT_SEC below.
_host_lock = threading.Lock()
_host_client_id = None       # str, or None if no one currently holds the lease
_host_last_heartbeat = 0.0   # time.monotonic() of the last claim/heartbeat
HOST_LEASE_TIMEOUT_SEC = 15.0  # a client heartbeats every 5s (status_page.html) - 15s tolerates a couple of missed beats (a slow poll, a brief network blip) without prematurely freeing the lease


def _host_lease_active_locked():
    """Caller must hold _host_lock. True if a (non-expired) lease exists."""
    return _host_client_id is not None and (time.monotonic() - _host_last_heartbeat) < HOST_LEASE_TIMEOUT_SEC


def _host_status(client_id):
    with _host_lock:
        active = _host_lease_active_locked()
        return {
            "host_active": active,
            "is_host": active and client_id is not None and client_id == _host_client_id,
        }


def _host_claim(client_id):
    """True if `client_id` now holds the lease - either no one else held it,
    the previous lease expired, or it's the same client re-claiming (a page
    reload keeps its stored id, so this is idempotent for that case)."""
    global _host_client_id, _host_last_heartbeat
    with _host_lock:
        if _host_lease_active_locked() and _host_client_id != client_id:
            return False
        _host_client_id = client_id
        _host_last_heartbeat = time.monotonic()
        return True


def _host_heartbeat(client_id):
    global _host_last_heartbeat
    with _host_lock:
        if _host_client_id != client_id:
            return False
        _host_last_heartbeat = time.monotonic()
        return True


def _host_release(client_id):
    global _host_client_id
    with _host_lock:
        if _host_client_id == client_id:
            _host_client_id = None
            return True
        return False


def _host_take_control(client_id):
    """The emergency override ("Take control" button) - unconditionally
    hands the lease to `client_id`, even if another client's lease is still
    live. For the case the lease-expiry alone doesn't cover: the previous
    host's tab is still open (so its own heartbeat would otherwise keep
    renewing) but that session is gone/stuck/unreachable - a human decides
    this, not a timeout."""
    global _host_client_id, _host_last_heartbeat
    with _host_lock:
        _host_client_id = client_id
        _host_last_heartbeat = time.monotonic()

# Failed-auth rate limiting - see _require_auth(). Found live (2026-07-25): a
# browser tab with stale/wrong cached Basic Auth credentials, combined with
# several independent polling loops on this page, retried a wrong password
# on every single poll - well over a hundred failed attempts in a few
# minutes, briefly bursting past 10/second. Each failed attempt calls into
# PAM, which does real password-hashing work (deliberately slow, e.g.
# sha512crypt) - expensive enough, repeated fast enough, to visibly starve
# the GIL and make unrelated background threads (the startup hardware test,
# in this case) look hung even though nothing was actually deadlocked. Also
# a real, if mild, brute-force exposure on its own regardless of that
# incident - this call site had no limit on repeated attempts at all before.
_auth_failures = {}  # client_ip -> (failure_count, first_failure_monotonic)
_AUTH_LOCKOUT_THRESHOLD = 5
_AUTH_LOCKOUT_WINDOW = 30.0  # seconds
# Caps how many PAM calls can run *at once*, regardless of whether they'll
# turn out right or wrong. Found live: this page fires ~15 independent
# polling loops - once the credentials are actually correct, enough of them
# can still land inside pam_authenticate() (real wall-clock work, not
# instant) at the same moment that a naive "count every attempt, clear on
# success" scheme false-locks out the *correct* password purely from
# concurrency (reproduced live: entering the right password worked, then a
# few seconds later - the next round of concurrent polls - got locked out
# again, repeatedly). A concurrency cap sidesteps that entirely: it doesn't
# need to know in advance whether an attempt will succeed, it just makes
# the rest queue briefly (blocking on the semaphore costs no CPU/GIL time)
# instead of all hitting PAM's expensive hashing at once.
_auth_semaphore = threading.Semaphore(2)
# Successful password checks are remembered for a short time (2026-11-30, measured live on the UTM: every request ran PAM, that
# is one unix_chkpwd process hashing the password, ~15 per second with one open page; with the open pages of a screen
# recording two to three cores, and PiFinder's solver - a lower CPUWeight than this service - stopped delivering solves).
# Only successes are remembered, only in this process's memory, keyed by an HMAC of user and password under a random key made
# at start - the password itself is never kept. A wrong password always goes to PAM and never touches the cache; the lockout
# above is checked first, as before. A password changed on the system is noticed within _AUTH_CACHE_SEC.
_AUTH_CACHE_SEC = 60.0
_AUTH_CACHE_MAX = 16
_auth_cache_key = os.urandom(32)
_auth_cache = {}  # HMAC digest -> monotonic expiry


def _auth_cache_digest(user, password):
    return hmac.new(_auth_cache_key, f"{user}\0{password}".encode("utf-8"), hashlib.sha256).digest()


def _auth_cache_hit(digest, now):
    with _lock:
        expiry = _auth_cache.get(digest)
        if expiry is None:
            return False
        if expiry <= now:
            del _auth_cache[digest]
            return False
        return True


def _auth_cache_store(digest, now):
    with _lock:
        for old in [d for d, e in _auth_cache.items() if e <= now]:
            del _auth_cache[old]
        if len(_auth_cache) >= _AUTH_CACHE_MAX:
            _auth_cache.clear()
        _auth_cache[digest] = now + _AUTH_CACHE_SEC

_lines = []
_running = False
_exit_code = None
_process = None
_phase_index = -1  # furthest phase reached so far, -1 = none yet
_reboot_needed = None  # None = unknown yet, True/False once the run reports it
# Found live (2026-09-15): the setup script's own exit code stays 0 even when
# it printed a "CRITICAL WARNINGS - ACTION REQUIRED" block (e.g. an INDI
# driver build killed by the OOM killer) - individual driver
# build/install failures are deliberately non-fatal so the rest of the run
# can still complete. But that meant this GUI reported plain "Success" (and
# the post-restart banner said "finished successfully") for a run that
# actually needs the user's attention. functions.sh's own $warnings_file is
# deleted by the script itself before this process's proc.wait() ever
# returns, so it can't be read afterward - detected instead by watching the
# log stream itself for the same header line the script already prints, the
# same technique PHASE_MARKER/REBOOT_MARKER above use.
_had_critical_warnings = False
CRITICAL_WARNINGS_MARKER = "CRITICAL WARNINGS"
_last_action = None  # "fresh" | "reinstall" | "update" | "restore"
_last_mode = "full"  # "full" | "indi_only" - selects PHASES vs PHASES_INDI_ONLY
# True from the moment a successful setup-script run finishes until this
# process itself gets killed by _restart_control_center() below - exposed via
# /state and /log so the frontend can show a "restarting..." lock overlay
# instead of the normal success screen. A successful run may have landed on
# different PiFinder_Stellarmate code (branch switch/self-update always run
# first, any action/mode) - this process is a long-lived import of that code,
# so it stays stale until the systemd service itself restarts, unlike the
# setup script subprocess, which already gets fresh code via self_update.sh's
# own re-exec. Found live (2026-07-29): editing the code on disk did nothing
# for the still-running Control Center until it was manually restarted.
_cc_restart_pending = False
# "after_run" (a run finished, this process restarts to load the new code) or "mid_run" (the setup restarts this process while
# the run goes on) - only selects the text of the page's restart overlay.
_cc_restart_reason = None


def _git_head():
    try:
        r = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        return r.stdout.strip() if r.returncode == 0 else None
    except Exception:
        return None


# The PiFinder_Stellarmate commit whose code this process loaded. A run gets it (PFSM_CC_CODE_HEAD), so the setup can tell
# whether its self-update or branch switch changed the Control Center.
_CC_CODE_HEAD = _git_head()

_mode_action_running = False  # True while fake_mode.sh start/stop is in flight
_mode_lines = []  # fake_mode.sh's own stdout/stderr, shown in the shared Terminal tile
_mode_exit_code = None
_mode_error = None  # short human reason the last mode switch failed, None if last one succeeded
_mode_target = None  # "fake" | "real" - which mode the in-flight/last switch was aiming for

# How long to wait, after fake_mode.sh itself exits, for the target mode to
# actually be reachable. `systemctl start` (and `pf_remote.py launch`) return
# as soon as the process is spawned, not once it's actually up - trusting
# that exit code alone would report "success" even when the target crashes
# a moment later (e.g. the real service with no HAT attached). Settle-check
# instead of trusting the exit code.
_MODE_SETTLE_TIMEOUT = 8
_MODE_SETTLE_INTERVAL = 1

# Ports PiFinder itself might be listening on (real service on 80, its
# historical port-80-busy fallback 8080, or the fake-hardware instance on
# FAKE_MODE_PORT) - used to validate the ?port= the frontend passes when
# proxying to PiFinder's own /api/debug_solve, so this never becomes an
# open proxy to an arbitrary host/port. Dials 127.0.0.1 by default - see
# _valid_pifinder_host() below for the Control host case (a remote PiFinder,
# not on this same device).
_ALLOWED_PIFINDER_PORTS = {"80", "8080", str(FAKE_MODE_PORT)}

# Shared by every route that accepts an optional ?host= for a remote
# PiFinder (Control host role - docs/concepts/
# control_host_hardware_badges_mirroring.md, category 2a: Solve/GPS/Quick
# keys/OLED mirror all reuse this exact hostname/IP shape, first validated
# for #419). Same regex everywhere rather than trusting each route handler
# to remember to check it - an unchecked host would make this an open proxy
# to an arbitrary host.
_PIFINDER_HOST_RE = re.compile(r"[A-Za-z0-9._-]+")


def _valid_pifinder_host(host: str) -> bool:
    return bool(_PIFINDER_HOST_RE.fullmatch(host))


def _fake_mode_up() -> bool:
    """Whether the fake-hardware PiFinder instance is currently answering."""
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{FAKE_MODE_PORT}/api/status", timeout=2)
        return True
    except Exception:
        return False


def _real_service_active() -> bool:
    return subprocess.run(
        ["systemctl", "is-active", "--quiet", "pifinder.service"]
    ).returncode == 0


def _real_service_failed() -> bool:
    return subprocess.run(
        ["systemctl", "is-failed", "--quiet", "pifinder.service"]
    ).returncode == 0


def _stop_pifinder_service_for_remote(remote: str) -> None:
    """Shared by _pifinder_service_sync_with_lx200_target() (automatic,
    watchdog-driven) and /api/pifinder_service_stop_for_remote (manual,
    applyCtrlRemoteAddress()'s own confirm() flow) - a single place that
    stops the service AND records why, so the header notice and the later
    auto-restart-once-LX200-goes-local-again logic work the same regardless
    of which path triggered the stop. Raises on a systemctl failure - each
    caller decides how to report that in its own context (an _mb_log() line
    for the background watchdog, a JSON error response for the manual
    endpoint)."""
    global _pifinder_service_auto_stopped_for_remote, _pifinder_service_notice_dismissed
    subprocess.run(["sudo", "systemctl", "daemon-reload"], capture_output=True, text=True, timeout=10)
    result = subprocess.run(
        ["sudo", "systemctl", "stop", "pifinder.service"], capture_output=True, text=True, timeout=15,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "systemctl stop failed")
    _pifinder_service_auto_stopped_for_remote = remote
    _pifinder_service_notice_dismissed = False
    _save_mount_bridge_desired_state()


def _sync_pifinder_service_from_cache():
    """Fallback for _pifinder_service_sync_with_lx200_target() for exactly
    the gap found live (2026-09-13): right after a Control host reboots,
    stellarmatewebmanager.service is already up and answering, but hasn't
    started an Ekos profile yet - server_status() reports no active
    profile for however long that takes, and the caller correctly can't
    determine the real LX200 target during that window. Rather than
    leaving a stray local pifinder.service running the whole time, this
    acts on _last_known_lx200_remote - the last value this same logic
    itself actually confirmed, persisted across restarts (see that
    variable's own comment).

    Deliberately STOP-only, mirroring the caller's own asymmetry: a cached
    remote target stopping an already-known-pointless local service is the
    safe direction to be wrong in if the cache has gone stale (e.g. a
    manual switch back to local since the last confirmed check that
    hasn't been re-confirmed yet) - restarting the service from cached
    data would risk the opposite mistake (waking up a service the user
    just deliberately silenced), so that direction still waits for a real,
    live confirmation via the caller's own normal path."""
    if _last_known_lx200_remote and _real_service_active():
        try:
            _stop_pifinder_service_for_remote(_last_known_lx200_remote)
            _mb_log(
                f"pifinder.service stopped automatically from the last confirmed state - "
                f"PiFinder LX200 was last seen pointing at remote "
                f"'{_last_known_lx200_remote}', and the Web Manager can't confirm the "
                f"current target yet."
            )
        except Exception as e:
            _mb_log(f"pifinder.service auto-stop (from cached state) failed: {e}")


def _pifinder_service_sync_with_lx200_target():
    """Enforces the rule from direct feedback (2026-09-12): a local
    pifinder.service is pointless once PiFinder LX200 points at a remote
    device instead of this one (nothing here needs it, and on a camera-less
    x86 Control Host it may just be error-looping) - and should come back
    once LX200 goes local again. Called once per
    _mount_bridge_readiness_watchdog() tick, same cadence as the other
    self-heal checks.

    Deliberately conservative in the "start" direction: only ever restarts
    pifinder.service as the reverse of a stop THIS function itself
    performed (tracked via _pifinder_service_auto_stopped_for_remote) -
    never a general "must be running whenever LX200 is local" rule, which
    would fight the separate, pre-existing Real/Fake Mode toggle (Fake Mode
    deliberately stops this same service for an unrelated reason). When the
    Web Manager can't confirm the real target at all right now, falls back
    to _sync_pifinder_service_from_cache() below - same conservative
    "stop only" direction, from the last value this function itself
    confirmed."""
    global _pifinder_service_auto_stopped_for_remote, _pifinder_service_notice_dismissed
    global _wm_unreachable_for_pifinder_sync_warned, _last_known_lx200_remote
    global _pifinder_role_choice
    # No `return` when the unit is missing (a pure INDI-only Control Host, finding A of the Control-host test, 2026-12-08): the
    # Mount Bridge on that host still has to be told where the PiFinder is (PIFINDER_HTTP_HOST below). It asked 127.0.0.1 there,
    # i.e. a PiFinder that does not exist on that device, instead of the client. Only the pifinder.service part is skipped.
    service_present = PIFINDER_SERVICE_UNIT.exists()
    try:
        wm_status = webmanager_client.server_status()
        if not wm_status.get("running") or not wm_status.get("active_profile"):
            # Found live (2026-09-13): this used to return silently here,
            # every tick, for as long as the Web Manager itself happened to
            # be unreachable/not yet reporting a profile - same underlying
            # flakiness as issue #385, just a different symptom (this check
            # simply never runs, rather than running slowly). A stray local
            # pifinder.service on an actual Control host could then sit
            # there the entire time with zero trace of why nothing was
            # fixing it. Log once per unreachable spell (not every 5s tick)
            # ONLY when there's actually something to fix right now - no
            # point warning about an unrelated, transient WM hiccup on a
            # device where the local service is already stopped anyway.
            _sync_pifinder_service_from_cache()
            if _real_service_active() and not _wm_unreachable_for_pifinder_sync_warned:
                _wm_unreachable_for_pifinder_sync_warned = True
                _mb_log(
                    "pifinder.service/LX200-target sync: Web Manager not reachable/no active "
                    "profile right now - can't check whether this local service should be "
                    "stopped for a remote PiFinder LX200 until it answers again."
                )
            return
        _wm_unreachable_for_pifinder_sync_warned = False
        # Found live (2026-09-13): this tick already has a confirmed-
        # running profile name in hand for a completely different reason -
        # feed it to _note_active_profile() too (memory + the Web
        # Manager's own native autostart flag), so every existing device
        # converges on the very first ordinary tick after upgrading rather
        # than waiting on a coincidental first hit inside
        # _autostart_cold_profile() alone.
        _note_active_profile(wm_status["active_profile"])
        driver_status = webmanager_client.pifinder_driver_status(wm_status["active_profile"])
        # Direct feedback (2026-09-13), superseding the previous version of
        # this comment: "Ich ändere im Client mode die Profilauswahl -> BANG
        # -> es springt zurück auf PiFinder Host. Das darf nicht passieren...
        # weil wir mittlerweile den Control Host mode umgesetzt haben und
        # damit in Folge komplett neue Anforderungen [entstanden sind]." -
        # this used to auto-clear the "client" choice back to None the
        # moment Mount Bridge showed up in the profile. That made sense
        # BEFORE "Control host" existed as a real, separate role with its
        # own remote-coupling flow - back then, local LX200 + Mount Bridge
        # together had no other explanation than "the Client choice is
        # simply stale". Now that Host/Client/Control host each have their
        # own remembered-profile mechanism (_last_known_host_profile/
        # _last_known_client_profile) and a profile can legitimately end up
        # bridge-having for reasons unrelated to the Client choice (shared
        # test profiles, deliberate experimentation), silently discarding
        # that choice is no longer a safe inference - it's exactly the
        # "derived shape silently overrules the user's explicit choice" bug
        # the frontend side of this same fix removes today. An explicit
        # choice persists (Grundsatz: "hat er einmal etwas eingestellt, soll
        # es bestehen bleiben") until the user changes it themselves; the
        # mismatch is surfaced via the 'client-has-bridge' showstopper card
        # instead, never silently auto-resolved in either direction.
    except webmanager_client.WebManagerError:
        _sync_pifinder_service_from_cache()
        if _real_service_active() and not _wm_unreachable_for_pifinder_sync_warned:
            _wm_unreachable_for_pifinder_sync_warned = True
            _mb_log(
                "pifinder.service/LX200-target sync: Web Manager unreachable right now - can't "
                "check whether this local service should be stopped for a remote PiFinder "
                "LX200 until it answers again."
            )
        return  # Web Manager unreachable this tick - next tick re-checks, no guessing
    lx200_remote = driver_status.get("lx200_remote")
    if lx200_remote != _last_known_lx200_remote:
        _last_known_lx200_remote = lx200_remote
        _save_mount_bridge_desired_state()
    try:
        if lx200_remote and (wm_status["active_profile"], lx200_remote) not in _ekos_remote_checked:
            _queue_ekos_remote(wm_status["active_profile"], lx200_remote)
        _apply_ekos_remote(wm_status["active_profile"])
    except Exception as e:  # must not stop the rest of this tick
        _mb_log(f"Could not update Ekos' profile: {e}")
    # Control Host topology (2026-09-14): the Mount Bridge driver's own HTTP
    # calls to PiFinder's REST API (solve freshness/orientation/mount-type/
    # etc.) default to 127.0.0.1 - correct only when PiFinder is local.
    # Whenever this Control Center detects the profile's PiFinder LX200
    # driver is REMOTE (Control Host role), push that same host to the
    # Mount Bridge driver's PIFINDER_HTTP_HOST setting too - otherwise the
    # driver can never reach a remote PiFinder's HTTP API at all, and things
    # like the drift display stay permanently stale. Reset back to
    # "127.0.0.1" when lx200_remote is absent (local/all-in-one).
    #
    # Deliberately pushed every tick here, NOT gated on the lx200_remote-
    # changed check above (found live, 2026-09-14): the Mount Bridge DRIVER
    # PROCESS itself can restart independently of this Python-side value
    # ever changing (indiserver's own self-heal after issue #385 slowness,
    # or a plain profile bounce) - a fresh process always starts back at the
    # C++ default (127.0.0.1), with no way for this side to know that
    # happened without re-sending every tick. The XML round-trip is cheap
    # (one one-line INDI text vector, same cost as ALIGN_CONFIG's own
    # every-relevant-tick pattern) - negligible next to #385's existing
    # multi-second indiserver query overhead. Best-effort: a failure here
    # isn't worth blocking the pifinder.service sync below over - the very
    # next tick retries regardless.
    if _pifinder_role_choice != "client":   # a PiFinder client runs no Mount Bridge: nothing to tell (#824)
        try:
            pifinder_http_host = lx200_remote.rsplit(":", 1)[0] if lx200_remote else "127.0.0.1"
            indi_client.set_text(
                "PiFinder Mount Bridge", "BRIDGE_SETTINGS", {"PIFINDER_HTTP_HOST": pifinder_http_host}
            )
        except Exception as e:
            _mb_log(f"Could not push PIFINDER_HTTP_HOST ('{pifinder_http_host}') to Mount Bridge: {e}")
    if not service_present:
        return  # no pifinder.service here: nothing to stop or start
    if lx200_remote:
        if _real_service_active():
            try:
                _stop_pifinder_service_for_remote(lx200_remote)
                _mb_log(
                    f"pifinder.service stopped automatically - PiFinder LX200 now points at "
                    f"remote '{lx200_remote}', a local PiFinder isn't needed."
                )
            except Exception as e:
                _mb_log(f"pifinder.service auto-stop failed: {e}")
    elif _pifinder_service_auto_stopped_for_remote is not None:
        try:
            subprocess.run(["sudo", "systemctl", "start", "pifinder.service"], capture_output=True, text=True, timeout=15)
            _mb_log(
                f"pifinder.service restarted automatically - PiFinder LX200 is local again "
                f"(was stopped for remote '{_pifinder_service_auto_stopped_for_remote}')."
            )
        except Exception as e:
            _mb_log(f"pifinder.service auto-start failed: {e}")
        _pifinder_service_auto_stopped_for_remote = None
        _save_mount_bridge_desired_state()


def _real_service_state() -> str:
    """pifinder.service's raw systemd ActiveState string (active,
    activating, inactive, failed, deactivating, ...) - added 2026-08-09
    (#192) so the frontend's OLED-mirror wait overlay can say something
    concrete about *why* it's still waiting instead of a generic message
    the whole time. Deliberately not --quiet: without it, `systemctl
    is-active` prints the state to stdout regardless of exit code (a
    non-0 exit just means "not active", the printed state still tells you
    which of inactive/failed/activating/deactivating it actually is)."""
    result = subprocess.run(
        ["systemctl", "is-active", "pifinder.service"],
        capture_output=True,
        text=True,
    )
    return (result.stdout or "").strip() or "unknown"


def _lcd_overlay_active() -> bool:
    """Whether the Waveshare LCD dev overlay is active right now - checked
    against the actual framebuffer device, not /boot/config.txt (overlays
    only apply at boot, so config.txt can say one thing while a pending
    reboot hasn't happened yet - /dev/fb1 is always the current truth)."""
    return LCD_FRAMEBUFFER.exists()


def _set_lcd_overlay(enable: bool):
    """Comments/uncomments the waveshare35b-v2 overlay line in
    /boot/config.txt (backing it up first) and triggers a reboot - Pi
    firmware overlays only apply at boot, so there's no live-toggle path.
    Once the reboot completes: if enabled, pifinder-fake-mode-autostart.
    service brings up Fake Mode + the screen/keyboard bridges automatically
    (pifinder.service itself skips cleanly, see its own
    ConditionPathExists); if disabled, pifinder.service starts normally like
    any other boot. Returns (ok, error)."""
    if not CONFIG_TXT.exists():
        return False, f"{CONFIG_TXT} not found."
    backup = CONFIG_TXT.with_name(f"config.txt.bak_before_lcd_toggle_{time.strftime('%Y%m%d_%H%M%S')}")
    if subprocess.run(["sudo", "cp", str(CONFIG_TXT), str(backup)]).returncode != 0:
        return False, f"Could not back up {CONFIG_TXT} - aborting rather than editing it unbacked-up."
    if enable:
        # Uncomment if present-but-commented; append if missing entirely
        # (shouldn't normally happen once set up once, but don't assume).
        sed_result = subprocess.run(
            ["sudo", "sed", "-i", f"s/^#{re.escape(WAVESHARE_OVERLAY)}/{WAVESHARE_OVERLAY}/", str(CONFIG_TXT)]
        )
        if sed_result.returncode != 0:
            return False, f"Could not edit {CONFIG_TXT}."
        grep_result = subprocess.run(["grep", "-qxF", WAVESHARE_OVERLAY, str(CONFIG_TXT)])
        if grep_result.returncode != 0:
            append_result = subprocess.run(
                ["sudo", "tee", "-a", str(CONFIG_TXT)], input=f"{WAVESHARE_OVERLAY}\n", text=True,
                stdout=subprocess.DEVNULL,
            )
            if append_result.returncode != 0:
                return False, f"Could not append the overlay line to {CONFIG_TXT}."
    else:
        sed_result = subprocess.run(
            ["sudo", "sed", "-i", f"s/^{re.escape(WAVESHARE_OVERLAY)}/#{WAVESHARE_OVERLAY}/", str(CONFIG_TXT)]
        )
        if sed_result.returncode != 0:
            return False, f"Could not edit {CONFIG_TXT}."
    threading.Thread(target=_do_reboot, daemon=True).start()
    return True, None


def _keyboard_bridge_running() -> bool:
    return subprocess.run(
        ["systemctl", "is-active", "--quiet", KEYBOARD_BRIDGE_SERVICE]
    ).returncode == 0


def _stop_keyboard_bridge():
    """Disables + stops pifinder-numpad-bridge.service - systemd's own
    enabled-state is the persistence mechanism (same as
    pifinder-control-center.service), so this is what makes "off" survive
    a reboot too, not just the current session."""
    subprocess.run(["sudo", "systemctl", "disable", "--now", KEYBOARD_BRIDGE_SERVICE])


def _start_keyboard_bridge():
    """Enables + starts pifinder-numpad-bridge.service. Returns (ok, error)."""
    if not (_fake_mode_up() or _real_service_active()):
        return False, "PiFinder is not running (neither Fake nor Real Mode) - start one first."
    result = subprocess.run(["sudo", "systemctl", "enable", "--now", KEYBOARD_BRIDGE_SERVICE])
    if result.returncode != 0:
        return False, f"systemctl enable --now {KEYBOARD_BRIDGE_SERVICE} failed (exit {result.returncode})."
    return True, None


def _camera_hardware_present():
    """True/False if rpicam-hello can tell us whether a camera is physically
    attached, None if that tool isn't available (inconclusive either way).

    Deliberately independent of PiFinder's own process/software: a real-mode
    switch can settle as "systemd active" even with no camera at all (the
    camera subprocess crashes but the rest of the app - web server, GPS, IMU -
    keeps running, a known upstream issue - see
    basic-memory/pifinder-stellarmate/00001, "Test Mode kann abgestürzten
    Kamera-Prozess nicht retten"). Checking the raw hardware directly, the
    same way test_tools/keypad_gpio_matrix_test.py checks the keypad below
    PiFinder's own software layer, is the only way to catch that case.
    """
    try:
        # 25s, not the original 10s: found live 2026-08-03 with a genuinely
        # present, working camera still showing "unconfirmed" (grey, not
        # red) right after an install/update run - rpicam-hello enumerating
        # under a heavily loaded Pi (compiling INDI drivers etc., load >8 on
        # 4 cores) took longer than 10s, so this call's own timeout fired
        # and got caught below, returning None ("inconclusive") instead of
        # True. This is a background poll (every 20s, see
        # refreshHardwareStatusAndDependents() in status_page.html), so a
        # slower worst case here doesn't block the UI - it just delays that
        # one badge's next update.
        result = subprocess.run(
            ["rpicam-hello", "--list-cameras"],
            capture_output=True, text=True, timeout=25,
        )
    except Exception:
        return None
    return "No cameras available" not in result.stdout


# BNO055 (the IMU PiFinder uses) answers on I2C address 0x28, or 0x29 if its
# ADR pin is pulled high.
_BNO055_I2C_ADDRESSES = ("0x28", "0x29")

_IMU_SCAN_SCRIPT = (
    "import board\n"
    "i2c = board.I2C()\n"
    "if not i2c.try_lock():\n"
    "    print('LOCK_FAILED')\n"
    "else:\n"
    "    try:\n"
    "        print(','.join(hex(a) for a in i2c.scan()))\n"
    "    finally:\n"
    "        i2c.unlock()\n"
)


def _imu_hardware_present():
    """True/False via a raw I2C bus scan for the IMU's address, None if the
    check itself couldn't run (no venv, board/blinka missing, bus busy).

    Runs through PiFinder's own venv (board.I2C()/adafruit_bno055 aren't
    installed system-wide) so bus resolution matches whatever PiFinder itself
    would use on this particular Pi - but the scan itself is independent of
    whether PiFinder is currently running: I2C bus scanning is a shared,
    non-exclusive operation (unlike the keypad's GPIO lines), so this is safe
    to run alongside a live pifinder.service.

    Retries a couple of times before concluding "not present" - found live
    2026-08-04 that a single miss can happen even with a genuinely present,
    working IMU: try_lock() only serializes within this one process, not
    bus-wide against PiFinder's own IMU reader polling the same device at
    ~30Hz, so an unlucky scan can occasionally race a concurrent transaction
    and come back empty. A momentary miss isn't a "not detected" verdict on
    its own; only every attempt missing is.
    """
    if not PIFINDER_VENV_PY.exists():
        return None
    for attempt in range(3):
        try:
            result = subprocess.run(
                [str(PIFINDER_VENV_PY), "-c", _IMU_SCAN_SCRIPT],
                capture_output=True, text=True, timeout=10,
            )
        except Exception:
            return None
        if result.returncode != 0 or "LOCK_FAILED" in result.stdout:
            return None
        if any(addr in result.stdout for addr in _BNO055_I2C_ADDRESSES):
            return True
        if attempt < 2:
            time.sleep(0.3)
    return False


def _gps_hardware_present():
    """True/False via a direct query to gpsd's own DEVICES report, None if
    gpsd itself couldn't be reached.

    gpsd is a shared daemon designed for concurrent clients, so this is safe
    to run alongside PiFinder's own gpsd connection - and it reports whatever
    serial/USB GPS receiver gpsd has actually opened, independent of whether
    a fix has been acquired yet (a "not locked" GPS is still present hardware,
    unlike a genuinely absent one).
    """
    try:
        s = socket.create_connection(("127.0.0.1", GPSD_PORT), timeout=2)
        s.settimeout(2)
        s.recv(4096)  # version banner
        s.sendall(b'?WATCH={"enable":true}\n')
        data = b""
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and b'"class":"DEVICES"' not in data:
            chunk = s.recv(4096)
            if not chunk:
                break
            data += chunk
        s.close()
    except Exception:
        return None
    m = re.search(rb'"class":"DEVICES","devices":(\[.*?\])', data)
    if not m:
        return None
    try:
        return len(json.loads(m.group(1))) > 0
    except Exception:
        return None


def _pifinder_status_snapshot(ports=("8080", "80", str(FAKE_MODE_PORT)), host: str = "127.0.0.1"):
    """GETs PiFinder's own /api/status from whichever of `ports` answers
    first (real service on 80/8080, or the fake-hardware instance). Returns
    the parsed dict, or None if none of them are reachable. Shared by the
    camera functional test (reading PiFinder's own CAM_FAILED signal instead
    of fighting it for the camera device) and the GPS status snapshot.

    `host` - see _pifinder_solve_status()'s own comment. Only meaningful for
    the GPS caller (a remote PiFinder's own /api/status) - the camera
    functional test always calls this locally, its own hardware can't be
    anywhere else."""
    for port in ports:
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=3) as resp:
                return json.loads(resp.read())
        except Exception:
            continue
    return None


def _journal_grep_since_boot(unit: str, patterns, max_lines=3):
    """Greps `journalctl -u unit -b` for any of `patterns`, returns the last
    matching line(s) joined, or None if the check itself failed or nothing
    matched. Good enough resolution for classifying a failure that's usually
    still fresh in the log right after it happens - not trying to scope this
    to the exact current service invocation."""
    try:
        result = subprocess.run(
            ["journalctl", "-u", unit, "-b", "--no-pager", "-o", "cat"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    lines = [ln for ln in result.stdout.splitlines() if any(p in ln for p in patterns)]
    if not lines:
        return None
    return " | ".join(lines[-max_lines:])


def _as_text(x):
    if isinstance(x, bytes):
        return x.decode(errors="replace")
    return x or ""


def _journal_process_crash_detail(unit: str, process_name: str, max_block_lines=25):
    """Looks for the most recent `Process <process_name>:` crash block (the
    header Python's multiprocessing prints for an uncaught exception in a
    named subprocess - see main.py's Process(..., name="Camera"/"IMU", ...))
    in `journalctl -u unit -b`, and returns its final exception line (e.g.
    "IndexError: list index out of range"), or None if no such crash block
    is present.

    Scoped to the named subprocess specifically - a blanket "any Traceback in
    the whole service journal" search would misattribute an unrelated
    subprocess's crash (this is exactly how a stale IMU crash got reported as
    a camera failure during development - the IMU and Camera subprocesses
    share one journal).
    """
    try:
        result = subprocess.run(
            ["journalctl", "-u", unit, "-b", "--no-pager", "-o", "cat"],
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return None
    lines = result.stdout.splitlines()
    header = f"Process {process_name}:"
    last_start = None
    for i, ln in enumerate(lines):
        if ln.strip() == header:
            last_start = i
    if last_start is None:
        return None
    block = lines[last_start:last_start + max_block_lines]
    if len(block) < 2 or "Traceback (most recent call last)" not in block[1]:
        return None
    # The traceback's final line (the first non-indented line after the
    # header) is the actual exception, e.g. "IndexError: list index out of
    # range" - more useful in a one-line status than the full stack.
    for ln in block[2:]:
        if ln and not ln.startswith((" ", "\t", "~", "^")):
            return ln.strip()
    return None


# --- Deeper "functional" hardware tests (the "Test Hardware" button) ------
#
# The passive checks above (_camera_hardware_present/_imu_hardware_present)
# only prove *presence* - a camera that answers "yes I exist" to
# rpicam-hello can still fail to actually deliver frames (a loose ribbon
# cable did exactly this - see basic-memory pifinder-stellarmate/00047).
# These go one step further and try to actually use the hardware, then
# classify any failure as hardware/driver/python so it's clear at a glance
# whether this is a cable problem or a PiFinder bug - both in the tile and
# in the shared Terminal output (see _run_hardware_test() below).

# Substrings from libcamera's own C++-level log output (not a Python
# exception - picamera2 keeps running after logging these) that specifically
# indicate a sensor/cable problem rather than a software bug. Seen live after
# a loose ribbon cable: "Camera frontend has timed out!" - see 00047.
_CAMERA_DRIVER_ERROR_PATTERNS = (
    "Camera frontend has timed out",
    "Timed out waiting for reconfiguration",
)

_CAMERA_CAPTURE_SCRIPT = (
    "import json, sys\n"
    "try:\n"
    "    from picamera2 import Picamera2\n"
    "    picam2 = Picamera2()\n"
    "    picam2.configure(picam2.create_still_configuration())\n"
    "    picam2.start()\n"
    "    arr = picam2.capture_array()\n"
    "    picam2.stop()\n"
    "    picam2.close()\n"
    "    print(json.dumps({'ok': True, 'shape': list(arr.shape)}))\n"
    "except Exception as e:\n"
    "    print(json.dumps({'ok': False, 'exc_type': type(e).__name__, 'exc_msg': str(e)}))\n"
    "    sys.exit(1)\n"
)

_IMU_READ_SCRIPT = (
    "import json, sys\n"
    "try:\n"
    "    import board\n"
    "    import adafruit_bno055\n"
    "    i2c = board.I2C()\n"
    "    sensor = adafruit_bno055.BNO055_I2C(i2c)\n"
    "    temp = sensor.temperature\n"
    "    calib = sensor.calibration_status\n"
    "    print(json.dumps({'ok': True, 'temperature': temp,"
    " 'calibration_status': list(calib) if calib else None}))\n"
    "except Exception as e:\n"
    "    print(json.dumps({'ok': False, 'exc_type': type(e).__name__, 'exc_msg': str(e)}))\n"
    "    sys.exit(1)\n"
)


def _classify_capture_failure(stdout, stderr, timed_out):
    """Turns a capture/read subprocess's raw result into (error_type,
    detail). error_type is "hardware"/"driver"/"python"/"unknown"/None
    (None = success) - the three buckets the user asked to tell apart at a
    glance, plus "unknown" for whatever doesn't fit."""
    combined = _as_text(stdout) + "\n" + _as_text(stderr)
    if timed_out:
        return "driver", (
            "Capture timed out - matches a known sensor/cable connection "
            "issue (see 'Camera frontend has timed out' in the driver log)."
        )
    for pattern in _CAMERA_DRIVER_ERROR_PATTERNS:
        if pattern in combined:
            return "driver", f"{pattern} (libcamera) - check the sensor cable/connector."
    try:
        data = json.loads(_as_text(stdout).strip().splitlines()[-1])
    except Exception:
        return "unknown", (combined.strip()[-500:] or "No output from the test script.")
    if data.get("ok"):
        return None, None
    return "python", f"{data.get('exc_type', 'Exception')}: {data.get('exc_msg', '')}"


def _camera_functional_test(log):
    """Runs the camera functional test, logging progress via log(line).
    Returns {"status": "functional"|"error"|"absent"|"unknown",
             "error_type": "hardware"|"driver"|"python"|"unknown"|None,
             "detail": str|None}."""
    log("Camera: checking hardware presence (rpicam-hello --list-cameras) ...")
    present = _camera_hardware_present()
    if present is None:
        log("Camera: rpicam-hello unavailable - can't determine presence.")
        return {"status": "unknown", "error_type": None, "detail": "rpicam-hello unavailable"}
    if present is False:
        log("Camera: NOT detected.")
        return {"status": "absent", "error_type": "hardware", "detail": "No camera detected by rpicam-hello."}
    log("Camera: hardware present.")

    if _real_service_active():
        log(
            "Camera: pifinder.service is running in Real Mode - reading its own live "
            "status instead of a separate capture test (avoids fighting it for exclusive "
            "access to the same camera device)."
        )
        status = _pifinder_status_snapshot(ports=("80", "8080"))
        if status is None:
            log("Camera: PiFinder's own API isn't reachable right now - can't confirm functional status.")
            return {"status": "unknown", "error_type": None, "detail": "PiFinder API unreachable"}
        # Deliberately NOT using solution.solve_source ("CAM"/"CAM_FAILED") as
        # the signal here: that only reflects whether the most recent
        # plate-solve attempt matched stars, which fails constantly and
        # completely normally indoors/no-sky-view - it says nothing about
        # whether the camera itself is working. The two signals that
        # actually mean "the camera is broken" are (a) PiFinder having
        # silently fallen back to the simulated camera, and (b) a real
        # driver/Python error in the journal.
        camera_type = status.get("camera_type")
        log(f"Camera: PiFinder reports camera_type={camera_type!r} - checking the journal for driver/Python errors ...")
        crash_detail = _journal_process_crash_detail("pifinder.service", "Camera")
        if crash_detail:
            log(f"Camera: FAILED (python) - {crash_detail}")
            return {"status": "error", "error_type": "python", "detail": crash_detail}
        driver_detail = _journal_grep_since_boot("pifinder.service", _CAMERA_DRIVER_ERROR_PATTERNS, max_lines=3)
        if driver_detail:
            log(f"Camera: FAILED (driver) - {driver_detail}")
            return {"status": "error", "error_type": "driver", "detail": driver_detail}
        if camera_type == "debug":
            detail = (
                "PiFinder fell back to the simulated/debug camera - the real camera failed "
                "to initialize (check the pifinder.service journal around its last startup)."
            )
            log(f"Camera: FAILED (hardware) - {detail}")
            return {"status": "error", "error_type": "hardware", "detail": detail}
        log("Camera: no driver/Python errors in the journal, real camera_type reported - functional.")
        return {"status": "functional", "error_type": None, "detail": None}

    log("Camera: PiFinder isn't running in Real Mode - running an isolated capture test via its own camera stack ...")
    if not PIFINDER_VENV_PY.exists():
        log("PiFinder venv not found - can't run the test.")
        return {"status": "unknown", "error_type": None, "detail": "PiFinder venv not found"}
    try:
        result = subprocess.run(
            [str(PIFINDER_VENV_PY), "-c", _CAMERA_CAPTURE_SCRIPT],
            capture_output=True, text=True, timeout=15,
        )
        error_type, detail = _classify_capture_failure(result.stdout, result.stderr, False)
    except subprocess.TimeoutExpired as e:
        error_type, detail = _classify_capture_failure(e.stdout, e.stderr, True)
    except Exception as e:
        error_type, detail = "python", f"{type(e).__name__}: {e}"

    if error_type is None:
        log("Camera: capture succeeded - functional.")
        return {"status": "functional", "error_type": None, "detail": None}
    log(f"Camera: capture FAILED ({error_type}) - {detail}")
    return {"status": "error", "error_type": error_type, "detail": detail}


def _imu_functional_test(log):
    """Runs the IMU functional test, logging progress via log(line). Same
    result shape as _camera_functional_test()."""
    log("IMU: scanning I2C bus for the BNO055 (address 0x28/0x29) ...")
    present = _imu_hardware_present()
    if present is None:
        log("IMU: I2C scan unavailable - can't determine presence.")
        return {"status": "unknown", "error_type": None, "detail": "I2C scan unavailable"}
    if present is False:
        log("IMU: NOT detected.")
        return {"status": "absent", "error_type": "hardware", "detail": "No BNO055 found on the I2C bus."}
    log("IMU: address found on the bus.")

    if _real_service_active():
        # Unlike the plain bus scan above, a full register read here would
        # run concurrently with PiFinder's own IMU process polling the same
        # sensor at ~30Hz (see imu_pi.py) - contention on that read is
        # exactly what produced a spurious IMU crash during development of
        # this feature. Check PiFinder's own journal instead of racing it.
        log("IMU: pifinder.service is running - checking its journal for a crashed IMU process instead of a concurrent read.")
        crash_detail = _journal_process_crash_detail("pifinder.service", "IMU")
        if crash_detail:
            log(f"IMU: FAILED (python) - {crash_detail}")
            return {"status": "error", "error_type": "python", "detail": crash_detail}
        log("IMU: no crashed IMU process in the journal - functional.")
        return {"status": "functional", "error_type": None, "detail": None}

    log("IMU: PiFinder isn't running - reading a live sensor value to confirm it actually responds ...")
    if not PIFINDER_VENV_PY.exists():
        log("PiFinder venv not found - can't run the test.")
        return {"status": "unknown", "error_type": None, "detail": "PiFinder venv not found"}
    try:
        result = subprocess.run(
            [str(PIFINDER_VENV_PY), "-c", _IMU_READ_SCRIPT],
            capture_output=True, text=True, timeout=10,
        )
    except subprocess.TimeoutExpired:
        log("IMU: read timed out.")
        return {"status": "error", "error_type": "driver", "detail": "I2C read timed out."}
    except Exception as e:
        detail = f"{type(e).__name__}: {e}"
        log(f"IMU: read FAILED (python) - {detail}")
        return {"status": "error", "error_type": "python", "detail": detail}
    try:
        data = json.loads(result.stdout.strip().splitlines()[-1])
    except Exception:
        detail = (result.stdout + result.stderr).strip()[-500:] or "No output from the read test."
        log(f"IMU: read FAILED (unknown) - {detail}")
        return {"status": "error", "error_type": "unknown", "detail": detail}
    if data.get("ok"):
        log(f"IMU: read succeeded (temperature={data.get('temperature')}) - functional.")
        return {"status": "functional", "error_type": None, "detail": None}
    detail = f"{data.get('exc_type', 'Exception')}: {data.get('exc_msg', '')}"
    log(f"IMU: read FAILED (python) - {detail}")
    return {"status": "error", "error_type": "python", "detail": detail}


def _gps_status_snapshot(log, host: str = "127.0.0.1"):
    """Reads PiFinder's own already-existing GPS/location handling via its
    /api/status endpoint - deliberately not re-implemented here (the user's
    own framing: StellarMate/PiFinder already do this, we just want to see
    the result). Returns the `location` dict PiFinder reports (lat/lon/
    altitude/timezone/lock/...), or None if PiFinder isn't reachable.

    `host` - see _pifinder_solve_status()'s own comment (docs/concepts/
    control_host_hardware_badges_mirroring.md, category 2a)."""
    log(
        "GPS: reading location/time status from PiFinder's own /api/status "
        "(reuses PiFinder's existing GPS handling, not re-implemented here) ..."
    )
    status = _pifinder_status_snapshot(host=host)
    if status is None:
        log("GPS: PiFinder's API isn't reachable right now (Real or Fake Mode must be running).")
        return None
    location = status.get("location") or {}
    log(
        "GPS: lock={lock} lat={lat} lon={lon} alt={altitude}m tz={timezone} "
        "source={source} last_lock={last_gps_lock}".format(
            lock=location.get("lock"),
            lat=location.get("lat"),
            lon=location.get("lon"),
            altitude=location.get("altitude"),
            timezone=location.get("timezone"),
            source=location.get("source"),
            last_gps_lock=location.get("last_gps_lock"),
        )
    )
    return location


_hwtest_running = False  # True while a Test Hardware run is in flight
_hwtest_lines = []  # progress log, shown in the shared Terminal tile
_hwtest_result = {"camera": None, "imu": None, "gps": None}
# Set at the start of every run (manual click, page-load pickup, and the
# startup auto-run) so /api/hardware_test_log can report elapsed_seconds -
# found live 2026-09-04: with no timing feedback at all, a run stuck behind
# the camera/IMU probes' own worst-case timeouts (each up to ~25-40s
# sequentially - see _camera_hardware_present()/_imu_hardware_present()'s own
# comments) just shows a static "Running…" with no way to tell it apart from
# being stuck, especially confusing right after the startup auto-run fires
# on its own following a post-install Control Center restart (see main()).
_hwtest_started_at = None

_reset_running = False  # True while a Reset run is in flight
_reset_lines = []  # progress log, shown in the shared Terminal tile
_reset_exit_code = None


def _hwtest_log(line: str):
    with _lock:
        _hwtest_lines.append(line)


# KStars stores its own Equipment Profiles (separate from the Web Manager
# profiles this feature manages) in a local SQLite DB, including whether
# "INDI Web Manager" is ticked for a given profile (indiwebmanagerport
# column - NULL if unticked, the Web Manager port if ticked - confirmed live
# 2026-07-25 by comparing two real rows, one with/one without the checkbox
# set in KStars' own Profile Editor). Read-only: this file can be open by a
# live KStars process, and writing to it risks corruption/lost updates -
# see the wizard's "Step 3" check, which only ever reads this and guides the
# user to fix it themselves in KStars if needed, never writes to it.
_KSTARS_USERDB_CANDIDATES = [
    Path.home() / ".var/app/org.kde.kstars/data/kstars/userdb.sqlite",  # Flatpak (StellarMate default)
    Path.home() / ".local/share/kstars/userdb.sqlite",  # native package install
]


def _kstars_webmanager_link_status(profile: str) -> dict:
    """{"checked": bool, "kstars_profile_found": bool, "linked": bool,
    "host": str|None, "indiwebmanagerport": int|None}. "checked" is False if
    no KStars user database could be found at all (nothing to report)."""
    existing = [p for p in _KSTARS_USERDB_CANDIDATES if p.exists()]
    db_path = existing[0] if existing else None
    # No silent fallback (Axel 2026-12-09, #830): the first existing file wins, but the result always says which
    # file was read, and warns when a second KStars database exists (e.g. a left-over native one next to the Flatpak
    # one) or when the Flatpak path was not the one used.
    warning = None
    if len(existing) > 1:
        warning = "Two KStars databases exist (%s). Using %s, ignoring the others." % (", ".join(str(p) for p in existing), db_path)
    elif db_path and db_path != _KSTARS_USERDB_CANDIDATES[0]:
        warning = "Flatpak KStars database not found, using %s." % db_path
    if warning:
        print("[kstars_userdb] " + warning, file=sys.stderr, flush=True)
    if not db_path:
        return {"checked": False, "kstars_profile_found": False, "linked": False,
                "host": None, "indiwebmanagerport": None, "db_path": None, "db_warning": None}
    try:
        # Open read-only via URI mode - never creates/locks the file for
        # writing even if KStars has it open at the same time.
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        try:
            row = con.execute(
                "SELECT host, port, indiwebmanagerport FROM profile WHERE name = ?", (profile,)
            ).fetchone()
        finally:
            con.close()
    except sqlite3.Error as e:
        return {"checked": False, "kstars_profile_found": False, "linked": False,
                "host": None, "indiwebmanagerport": None, "error": str(e),
                "db_path": str(db_path), "db_warning": warning}
    if not row:
        return {"checked": True, "kstars_profile_found": False, "linked": False,
                "host": None, "indiwebmanagerport": None,
                "db_path": str(db_path), "db_warning": warning}
    host, _port, iwm_port = row
    linked = iwm_port is not None and str(host).lower() in ("localhost", "127.0.0.1")
    return {"checked": True, "kstars_profile_found": True, "linked": linked,
            "host": host, "indiwebmanagerport": iwm_port,
            "db_path": str(db_path), "db_warning": warning}


# While Ekos starts a profile it reports Pending, then "Ekos loaded, INDI not yet connected" (ekosStatus 2, indiStatus 0), and
# connected only when the devices answer (traced on a Raspberry Pi 5, 2026-12-13, #823). The same values also stay for good after
# the session was stopped from outside, or with one device disconnected. So they count as "connecting" only for this long.
EKOS_CONNECT_GRACE_S = 60.0
_ekos_unconnected_since = None


def _ekos_connecting(ekos_status, indi_status) -> bool:
    """Whether a start may still be under way, from ekosStatus and indiStatus (None: unknown)."""
    global _ekos_unconnected_since
    if ekos_status not in (1, 2) or indi_status not in (0, 1):   # idle, error, connected or unknown
        _ekos_unconnected_since = None
        return False
    now = time.monotonic()
    if _ekos_unconnected_since is None:
        _ekos_unconnected_since = now
    return now - _ekos_unconnected_since < EKOS_CONNECT_GRACE_S


def _ekos_indi_status() -> dict:
    """Reads KStars/Ekos's *own* INDI connection status via its D-Bus
    interface (org.kde.kstars.Ekos.indiStatus). This is a different thing
    from indiserver simply running with drivers connected - it reflects
    whether Ekos itself has its own client session connected, which is
    what the StellarMate App is understood to piggyback on. A Coupling
    preset writing to Mount Bridge while indiserver is up but Ekos was
    never connected wouldn't be visible in the session the user is
    actually looking at - found live 2026-07-26: indiStatus read 0 (Idle)
    even with several devices already connected via this tile's own
    Web-Manager/INDI-client path.

    Ekos::CommunicationStatus (KStars' own enum): Idle=0, Pending=1,
    Success=2, Error=3 - verified live via `qdbus6 org.kde.kstars
    /KStars/Ekos org.kde.kstars.Ekos.indiStatus`.

    Returns {"kstars_running": bool, "connected": bool|None, "pending": bool}. "pending"
    is True while a start is under way (_ekos_connecting()). "connected"
    is None when KStars isn't running at all (D-Bus name not registered) -
    nothing to report, not an error. Only ever reads this property - never
    calls Ekos's own connectDevices()/disconnectDevices() D-Bus methods,
    even though they exist, since that would drive a GUI the user may be
    actively looking at without them having asked for it here."""
    env = dict(os.environ)
    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    try:
        result = subprocess.run(
            ["qdbus6", "org.kde.kstars", "/KStars/Ekos", "org.kde.kstars.Ekos.indiStatus"],
            env=env, capture_output=True, text=True, timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired):
        return {"kstars_running": False, "connected": None}
    if result.returncode != 0:
        return {"kstars_running": False, "connected": None}
    try:
        status = int(result.stdout.strip())
    except ValueError:
        return {"kstars_running": True, "connected": None}
    try:
        ekos_status = int(_ekos_qdbus("org.kde.kstars.Ekos.ekosStatus").stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        ekos_status = None
    pending = _ekos_connecting(ekos_status, status)
    return {"kstars_running": True, "connected": status == 2, "pending": pending}


def _ekos_qdbus(*args):
    env = dict(os.environ)
    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    return subprocess.run(
        ["qdbus6", "org.kde.kstars", "/KStars/Ekos", *args],
        env=env, capture_output=True, text=True, timeout=5,
    )


def _ekos_guide_status():
    """Ekos::GuideState as an int, or None if the Guide module isn't up /
    Ekos isn't running / the call fails - callers must treat None as "don't
    know, don't touch anything", never as "not guiding".

    WARNING - version-specific, do not extend this set from memory: KStars
    has renumbered this enum across releases. Values below are live-
    confirmed on THIS device's installed KStars version - re-verify on any
    KStars upgrade or a different device.
      12 = guiding (actively guiding). Confirmed 2026-09-18/19 by actually
           running guiding and polling through each phase. CORRECTED
           2026-09-19: first believed to be "calibrating" - that first
           observation happened to start just after "Calibration completed"/
           "Autoguiding running" had already fired (11s gap in the log), so
           what actually got measured the whole time was the guiding phase,
           not calibration. Caught and fixed live by cross-checking a
           screenshot of an active guide graph (real RMS values) against a
           fresh, repeated poll - still read 12, same value that had briefly
           looked like "calibrating".
       1 = idle/aborted (NOT held) - confirmed 2026-09-18/19, observed
           exactly at "Autoguiding aborted" in the Guide log.
       0 = idle, the Guide module's ordinary resting state when simply
           loaded and not actively guiding (NOT held) - confirmed live
           2026-10-03 on the real Pi5: returned repeatedly with KStars/Ekos
           running normally and no guide sequence active. Found the hard
           way - absent from _GUIDE_SAFE_STATES originally, this value's
           fail-safe default (hold) kept Mount Bridge's EXTERNAL_HOLD
           permanently engaged for days whenever Ekos simply wasn't guiding,
           which is most of a session's actual time. See _GUIDE_SAFE_STATES'
           own comment.
    Calibrating's own distinct value still NOT captured (both 2026-09-18/19
    live sessions reused a prior calibration on restart, never triggering a
    fresh one while being watched) - do not guess it if guiding is ever seen
    stuck in an actual calibration phase; poll and confirm first. Dithering/
    suspended/reacquire likewise unconfirmed. _GUIDE_SAFE_STATES below is
    therefore an incomplete SAFE list, not a complete HELD list - exactly
    why it's a deny-list of confirmed-safe values, not an allow-list of
    confirmed-held ones."""
    env = dict(os.environ)
    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    try:
        r = subprocess.run(
            ["qdbus6", "org.kde.kstars", "/KStars/Ekos/Guide", "org.kde.kstars.Ekos.Guide.status"],
            env=env, capture_output=True, text=True, timeout=5,
        )
    except subprocess.TimeoutExpired:
        return None
    if r.returncode != 0:
        return None
    try:
        return int(r.stdout.strip())
    except ValueError:
        return None


def _ekos_align_status():
    """Ekos::AlignState as an int, or None if the Align module isn't reachable. KStars 3.8.5 (kstars/ekos/ekos.h): 0 idle,
    1 complete, 2 failed, 3 aborted, 4 in progress, 5 successful, 6 syncing, 7 slewing, 8 rotating, 9 suspended. The numbers
    come from the position in that enum - re-check after a KStars upgrade. Polar alignment and the mount model tool work through
    the same module: their captures, solves and slews show here (Ekos exposes no separate state for them on D-Bus)."""
    env = dict(os.environ)
    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    try:
        r = subprocess.run(
            ["qdbus6", "org.kde.kstars", "/KStars/Ekos/Align", "org.kde.kstars.Ekos.Align.status"],
            env=env, capture_output=True, text=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0:
        return None
    try:
        return int(r.stdout.strip())
    except ValueError:
        return None


_ALIGN_BUSY_STATES = {4, 6, 7, 8, 9}
_ALIGN_SOLVED_STATES = {1, 5}


def _ekos_align_log_head():
    """The newest line of Ekos' alignment log (it is delivered newest first), or None. A new line means Ekos is at work."""
    env = dict(os.environ)
    env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path=/run/user/{os.getuid()}/bus"
    try:
        r = subprocess.run(
            ["qdbus6", "org.kde.kstars", "/KStars/Ekos/Align", "org.kde.kstars.Ekos.Align.logText"],
            env=env, capture_output=True, text=True, timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return None
    if r.returncode != 0:
        return None
    return r.stdout.split("\n", 1)[0].strip() or None


def _alignment_activity(als):
    """What is observably going on that belongs to an alignment right now, in words, or None. Used to keep a running alignment
    hold: Ekos' own status, a new line in its alignment log, and the mount being turned by direction motion (how polar alignment
    moves it, between two images). No fixed waiting time stands in for any of these. (Camera exposures add nothing: measured
    2026-11-27, they happen only while Ekos is "in progress", and the alignment camera may be the imaging or guide camera.)"""
    global _align_log_head
    head = _ekos_align_log_head()
    new_line = head is not None and _align_log_head is not None and head != _align_log_head
    if head is not None:
        _align_log_head = head
    if als in _ALIGN_BUSY_STATES:
        return {4: "Ekos is taking or solving an image", 6: "Ekos is syncing the mount", 7: "Ekos is slewing the mount",
                8: "Ekos is turning the rotator", 9: "Ekos has suspended the alignment"}[als]
    if indi_client.mount_direction_motion():
        return "the mount is being turned"
    if new_line:
        return "Ekos is working (new alignment log entry)"
    return None


def _align_pifinder_after_solve():
    """Ekos solved and synced the mount: PiFinder gets the same truth (its own Align on the mount's position). Does nothing with
    the coupling off. A refusal (PiFinder cannot see that position, no solve) is logged and never forced."""
    try:
        if indi_client.mount_bridge_drift().get("coupling_mode") in (None, "MODE_OFF"):
            return
    except indi_client.INDIClientError:
        return
    result = _pifinder_align_from_mount("8080")
    if result.get("success"):
        _mb_log("Alignment solved and synced the mount: PiFinder aligned to the mount's position.")
    else:
        _mb_log("Alignment solved and synced the mount, but PiFinder was NOT aligned: "
                f"{result.get('message') or result.get('error') or result.get('reason')}")


# Fail-safe by design (2026-09-27, re-reviewed against the original
# EXTERNAL_HOLD concept - docs/concepts/mount_bridge_external_hold.md -
# before reviving this branch): an allow-list of "held" states (the
# original form of this code) would leave calibration completely
# unprotected the very first time it runs in a session - calibration always
# precedes the first "guiding" observation, so the watchdog would have no
# prior held state to still be draining its debounce from, and a
# not-yet-enumerated GuideState (calibrating/dithering/suspended/reacquire)
# would read as "not guiding" outright. Inverted to a deny-list of
# confirmed-SAFE states instead: hold whenever Ekos reports anything other
# than one of these, so an unrecognized state fails toward protecting the
# session, not away from it.
#
# REGRESSION, found live 2026-10-03: this set originally held only {1}. On
# the real Pi5, Ekos's Guide module reports 0 continuously whenever it's
# simply loaded and not actively guiding (confirmed live: qdbus6
# org.kde.kstars /KStars/Ekos/Guide .status returned 0 repeatedly with
# KStars/Ekos running normally and no guide sequence active) - this is
# GUIDE_IDLE, the module's ordinary resting state for most of a session, not
# an unusual one. With 0 excluded from this set, the fail-safe design (by
# design!) treated every idle moment as "must protect", permanently engaging
# EXTERNAL_HOLD (reason "guiding (Ekos GuideState 0)") for days - Mount
# Bridge silently stopped forwarding/correcting the whole time. Added 0 here
# based on this live evidence, same live-confirmation bar as 1 and 12
# below - not a guess from memory (see _ekos_guide_status()'s own warning).
_GUIDE_SAFE_STATES = {0, 1}  # 0 = idle (not guiding), 1 = idle/aborted - both live-confirmed NOT held
_GUIDING_RELEASE_DEBOUNCE_S = 15


def _guiding_hold_watchdog(interval=3):
    """#372 - while Ekos reports guiding active, sets Mount Bridge's own
    EXTERNAL_HOLD switch so a threshold-triggered Sync/Goto doesn't kick the
    guide star out of frame, a dither doesn't get misread as an external
    reposition, and a PiFinder Align doesn't Sync the mount mid-guiding -
    all three of which the driver would otherwise do exactly as designed,
    just at the wrong moment. Releases the hold once guiding has been
    continuously idle for RELEASE_DEBOUNCE_S (so one missed/misread frame
    mid-session doesn't yank protection away right before the next guide
    correction).

    2026-09-27: originally shipped as a Control-Center-only simplification
    that temporarily forced Coupling to MODE_VERIFY_ALERT instead of using a
    real driver property - reverted to the concept's original design
    (docs/concepts/mount_bridge_external_hold.md) after a follow-up review
    found MODE_VERIFY_ALERT could not actually gate handlePiFinderAlignSync()
    (#313), which Syncs the mount in every Coupling mode except MODE_OFF.
    EXTERNAL_HOLD gates that path directly at the driver level instead.

    Does nothing if Ekos/Guide isn't reachable at all (_ekos_guide_status()
    returns None) - never guesses "not guiding" from a failed query. Does
    nothing (after logging once) if EXTERNAL_HOLD isn't a currently-defined
    property - an older Mount Bridge build without #372, or the property not
    seen yet."""
    while True:
        time.sleep(interval)
        try:
            _guiding_hold_watchdog_tick()
        except Exception as e:
            # Must never let this loop die (§3.3's "must not leave the
            # Bridge stuck held" requirement) - an uncaught exception here
            # would silently kill this daemon thread, and if that happened
            # right after engaging the hold, EXTERNAL_HOLD would stay ON
            # forever with nothing left to release it. Logging and retrying
            # next tick keeps the watchdog self-healing instead.
            _mb_log(f"Guiding watchdog: unexpected error, will retry next tick: {e}")


def _guiding_hold_watchdog_tick():
    global _guiding_hold_active, _guiding_hold_idle_since, _guiding_hold_supported
    global _guiding_hold_adopted_initial_state, _guiding_hold_seen, _align_hold_seen, _guiding_hold_reason
    if _guiding_hold_supported is False:
        return  # confirmed missing on this build - already logged once, stay quiet

    if not _guiding_hold_adopted_initial_state:
        # Found live 2026-10-03 (see _guiding_hold_adopted_initial_state's
        # own comment): adopt the driver's actual EXTERNAL_HOLD value on the
        # first tick after (re)start, rather than assuming it starts
        # released - a CC restart does not restart the driver.
        try:
            live = indi_client.mount_bridge_drift().get("external_hold")
        except indi_client.INDIClientError:
            live = None
        if live is None:
            return  # driver not ready / property not seen yet - retry next tick
        _guiding_hold_adopted_initial_state = True
        _guiding_hold_supported = True
        _guiding_hold_active = live
        if live:
            try:
                _align_hold_seen = str(indi_client.mount_bridge_drift().get("external_hold_reason") or "").startswith("alignment")
            except indi_client.INDIClientError:
                pass
            _mb_log("Guiding watchdog: adopted an external hold already engaged on the driver from before this restart.")

    gs = _ekos_guide_status()
    als = _ekos_align_status()
    if gs is None and (als is None or _guiding_hold_seen):
        return
    guiding_now = gs is not None and gs not in _GUIDE_SAFE_STATES
    # Only Ekos' own status starts an alignment hold; once started, any alignment activity keeps it.
    activity = _alignment_activity(als) if als is not None else None
    aligning_now = als in _ALIGN_BUSY_STATES or (_align_hold_seen and activity is not None)
    if guiding_now:
        _guiding_hold_seen = True
    if aligning_now:
        _align_hold_seen = True
    if guiding_now or aligning_now:
        _guiding_hold_idle_since = None
        want_hold = True
    elif _guiding_hold_active:
        _guiding_hold_idle_since = _guiding_hold_idle_since or time.monotonic()
        # bridges the gap between two steps (measured: below 1 s between the steps of one solve)
        want_hold = (time.monotonic() - _guiding_hold_idle_since) < _GUIDING_RELEASE_DEBOUNCE_S
    else:
        want_hold = False
    reason = f"alignment: {activity}" if aligning_now else f"guiding (Ekos GuideState {gs})"
    if want_hold and _guiding_hold_active and aligning_now and reason != _guiding_hold_reason:
        try:
            indi_client.set_text("PiFinder Mount Bridge", "EXTERNAL_HOLD_REASON", {"REASON": reason})   # shown on the page
            _guiding_hold_reason = reason
        except indi_client.INDIClientError:
            pass

    if want_hold and not _guiding_hold_active:
        # §3.3: don't start a hold mid-Multi-Point-Alignment run - the
        # driver itself also warns and lets an already-running sequence
        # finish rather than aborting it if this arrives anyway, but the CC
        # side checks first so a routine guiding start doesn't collide with
        # one in the first place.
        try:
            if indi_client.mount_bridge_drift().get("align_state") == "Busy":
                return
        except indi_client.INDIClientError:
            pass  # can't tell either way - proceed rather than block forever
        try:
            indi_client.set_mount_bridge_external_hold(True, reason)
            _guiding_hold_supported = True
            _guiding_hold_active = True
            _guiding_hold_reason = reason
            _mb_log(f"Hold: {reason} - the Mount Bridge keeps off the mount.")
        except indi_client.INDIClientError as e:
            if _guiding_hold_supported is None:
                _guiding_hold_supported = False
                _mb_log(f"Guiding watchdog: EXTERNAL_HOLD not available on this Mount Bridge build - "
                        f"guiding protection disabled until it's rebuilt/updated ({e}).")
    elif not want_hold and _guiding_hold_active:
        release_reason = ""
        if _align_hold_seen:
            solved = als in _ALIGN_SOLVED_STATES
            release_reason = "alignment ended: solved" if solved else "alignment ended: not solved"
            # While still held, so the Bridge does not turn PiFinder's Align into a Sync of its own.
            if solved and indi_client.mount_bridge_hold_syncs() > 0:
                _align_pifinder_after_solve()
        try:
            indi_client.set_mount_bridge_external_hold(False, release_reason)
            _guiding_hold_active = False
            _guiding_hold_seen = _align_hold_seen = False
            _mb_log(f"Hold released{' - ' + release_reason if release_reason else ' - guiding stopped'}.")
        except indi_client.INDIClientError as e:
            # Deliberately keep _guiding_hold_active True on failure - a
            # transient INDI error here must not silently let something
            # else (e.g. the readiness watchdog) believe the hold is
            # already released when the driver may still have it set.
            # Retried next tick.
            _mb_log(f"Guiding watchdog: could not release external hold, will retry: {e}")


def _ekos_start_profile(profile_name: str) -> dict:
    """Starts the given Ekos profile via org.kde.kstars.Ekos's D-Bus
    interface (setProfile + start) - unlike _ekos_indi_status() above,
    this DOES drive Ekos's own GUI, on purpose: found live 2026-08-04 that
    "go click Start/Connect in KStars yourself" was a hard blocker for
    Autoconnect, even though the profile name is already known here (same
    Web Manager profile the user already picked in this tile) and Ekos
    exposes exactly the needed calls (verified live via `qdbus6
    org.kde.kstars /KStars/Ekos org.kde.kstars.Ekos.getProfiles`).

    Only backs off while INDI is genuinely, currently connected
    (indiStatus == 2) - something is already going on (maybe the user's own
    unrelated KStars work) and yanking their live session out from under
    them would be wrong. Deliberately checks indiStatus here, not
    ekosStatus: found live (2026-08-05) that ekosStatus stays stuck at
    Success (2) even after the underlying INDI session was stopped
    externally (via the Web Manager's own Stop, not Ekos's Stop button),
    which permanently blocked every later Setup click from ever attempting
    a restart - Ekos never reset ekosStatus back to Idle on its own. If
    ekosStatus indicates a stale loaded-but-disconnected profile in that
    situation, stop() is called first to tear it down cleanly before
    reloading, rather than calling start() over it and risking a second,
    conflicting indiserver/driver launch alongside whatever's left running.

    Only ever called from the explicit, user-initiated Autoconnect flow,
    never from a passive/background poll - same reasoning
    _ekos_indi_status() already documents, just not an absolute "never
    touch Ekos" rule.

    Returns {"attempted": bool, "reason": str|None} - "attempted": False
    with a reason means the caller should fall back to the manual
    instructions, not that anything failed loudly.
    """
    try:
        status_result = _ekos_qdbus("org.kde.kstars.Ekos.ekosStatus")
    except (OSError, subprocess.TimeoutExpired):
        return {"attempted": False, "reason": "KStars/Ekos not reachable via D-Bus"}
    if status_result.returncode != 0:
        return {"attempted": False, "reason": "KStars not running"}
    try:
        ekos_status = int(status_result.stdout.strip())
    except ValueError:
        return {"attempted": False, "reason": "unexpected ekosStatus value"}

    try:
        indi_result = _ekos_qdbus("org.kde.kstars.Ekos.indiStatus")
        indi_status = int(indi_result.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError):
        indi_status = None
    # Idle or Error with a connected INDI status is left over from a restarted indiserver, not a session (#892).
    if indi_status == 2 and ekos_status in (link_heal.EKOS_PENDING, link_heal.EKOS_SUCCESS):
        return {"attempted": False, "reason": "Ekos already has a session in progress"}
    if _ekos_connecting(ekos_status, indi_status):
        # A start is under way. stop() here would tear down the very session that is being set up (#823).
        return {"attempted": False, "pending": True, "reason": "Ekos is connecting"}

    try:
        if ekos_status != 0 or indi_status == 2:
            _ekos_qdbus("org.kde.kstars.Ekos.stop")
        set_result = _ekos_qdbus("org.kde.kstars.Ekos.setProfile", profile_name)
        if set_result.returncode != 0 or set_result.stdout.strip() != "true":
            return {"attempted": False, "reason": f"profile '{profile_name}' not found in Ekos"}
        _ekos_qdbus("org.kde.kstars.Ekos.start")
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"attempted": False, "reason": str(e)}
    return {"attempted": True, "reason": None}


_mb_lines = []  # Mount Bridge action log, shown in #mount-bridge-tile's own log panel
# Mount silence (issue #583): a mount driver can be "connected" but silent
# (dead TCP session to the controller). A live mount's reported RA/Dec keeps
# changing - even a parked one, its RA follows the sidereal clock - so a
# position that has not changed at all for SILENT_AFTER_S while the driver
# says connected is flagged. The 60 s debounce means a signal that comes back
# by itself never raises it; the flag clears the moment the position moves.
# Simulators legitimately sit still and are exempt. Nothing is ever restarted
# automatically - the page only warns and offers "Reconnect mount".
# Correction (2026-11-26, found live): the first sentence is wrong for a mount that TRACKS. A tracking mount that stands still reports
# the same RA/Dec for minutes (OnStep gives them to a second), so "position unchanged" alone raised the warning on a healthy, connected
# mount. A mount that cannot be read, on the other hand, is marked by its driver: the coordinates get the state Alert. So unchanged
# coordinates only count as silence when the driver says so too (state Alert); a driver that gives no state at all keeps the old rule.
class _MountSilenceTracker:
    SILENT_AFTER_S = 60.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.device = None
        self.coords = None
        self.since = None

    def update(self, device, connected, coords, now=None, coord_state=None) -> dict:
        now = time.monotonic() if now is None else now
        if not device or connected is not True or coords is None or "simulator" in device.lower():
            self.reset()
            return {"silent": False, "silent_for_s": 0, "device": device}
        if device != self.device or coords != self.coords:
            self.device, self.coords, self.since = device, coords, now
        quiet = now - self.since
        driver_agrees = coord_state is None or str(coord_state).lower() == "alert"
        return {"silent": quiet >= self.SILENT_AFTER_S and driver_agrees, "silent_for_s": int(quiet), "device": device}


_mount_silence = _MountSilenceTracker()


def _mount_silence_for(status: dict) -> dict:
    """Silence verdict for the mount named in a mount_bridge_status() result,
    plus whether it is parked ("parked": True/False/None), tracking ("tracking": True/False/None) and the state INDI gives the
    coordinates ("coord_state", "Busy" while slewing). A failed or slow read counts as "no information", never as silence."""
    device = status.get("active_mount")
    if not device or status.get("mount_connected") is not True:
        out = _mount_silence.update(device, status.get("mount_connected"), None)
        out["parked"] = None
        return out
    try:
        state = indi_client.read_mount_state(device, timeout=indi_client.TIMEOUT_BACKGROUND_POLL)
    except indi_client.INDIClientError:
        return {"silent": False, "silent_for_s": 0, "device": device, "unknown": True, "parked": None}
    out = _mount_silence.update(device, True, state["coords"], coord_state=state.get("coord_state"))
    out["parked"] = state["parked"]
    out["tracking"] = state.get("tracking")
    out["coord_state"] = state.get("coord_state")
    return out


_mb_last_running = None  # last known /api/mount_bridge_status "running" value, to log transitions


def _mb_log(line: str):
    with _lock:
        _mb_lines.append(f"{time.strftime('%H:%M:%S')} {line}")


# Direct feedback (2026-09-27): the Web Manager loads driver definitions from
# exactly one drivers.xml per profile launch (System OR Flatpak - live-
# verified with indi_simulator_ccd: a profile containing any PiFinder driver
# launches every driver in it from System, even with "Flatpak" selected in
# the Driver Source dropdown, since our custom drivers only exist in the
# System catalog). This is a structural constraint of that mechanism, not a
# bug we can fix here - but it silently strips away whatever the Flatpak
# build bundles that the System build doesn't. Known cases go in this list
# so the UI can surface them generically instead of one bespoke check each
# time a new one turns up; each entry provides its own bridge/workaround,
# clearly labelled as a stopgap until our drivers ship in the Flatpak
# catalog too (tracked separately, needs upstream cooperation).
def _known_system_vs_flatpak_gaps() -> list:
    gaps = []
    gsc_bin = shutil.which("gsc") or (
        "/usr/local/bin/gsc" if os.access("/usr/local/bin/gsc", os.X_OK) else None
    )
    gsc_data = os.path.isdir("/usr/share/GSC") and bool(os.listdir("/usr/share/GSC"))
    gaps.append({
        "id": "gsc",
        "label": "Guide star catalog (GSC)",
        "available": bool(gsc_bin and gsc_data),
        "detail": "The System-build CCD/Guide/Telescope Simulator drivers render a blank star "
                  "field without it (affects any real image-based feature: Ekos guiding, "
                  "plate-solve align, autofocus - not PiFinder's own simulation, which never "
                  "needed it). The Flatpak build bundles a working copy; a one-time copy from "
                  "there to /usr/local/bin/gsc + /usr/share/GSC (the tool's own default catalog "
                  "path, no environment/service changes needed) closes the gap for the System "
                  "build too, independent of which source actually ends up running.",
    })
    return gaps


# Generous - a real mount's own connect handshake (serial autobaud, TCP
# handshake to a network mount) can take a few seconds, longer than the
# ~0.1s a healthy indiserver query normally takes elsewhere on this page.
_CONNECT_CONFIRM_TIMEOUT = 8.0


def _confirm_device_connected(device: str, timeout: float = _CONNECT_CONFIRM_TIMEOUT):
    """Polls `device`'s own CONNECTION property after connect_device() has
    already sent the CONNECT switch - that call only confirms indiserver
    *accepted* the command, not that the device actually came up (see
    indi_client.set_switch()'s own docstring: it fires the switch and
    returns, it never waits for a resulting state). Direct feedback
    (2026-09-13, Control host Mount setup): "wie ist die IP des Mount - wenn
    die nicht stimmt, fällt hier alles zusammen... muss man das abfragen,
    wenn es nicht funktioniert? So, wie es auch INDI und die SMOS Handy-App
    machen." Found live reading the code: today this endpoint reports
    success the instant the switch is sent, regardless of whether the
    device ever actually connects - a wrong serial port/network address for
    a real mount would show "Connected" here even though nothing is
    actually connected.

    Returns (True, None) once CONNECT is confirmed On with state Ok, or
    (False, detail) if the property instead reports Alert (the driver's own
    reported failure - wrong connection settings is the most common cause)
    or never resolves within `timeout` (still Busy, or indiserver stopped
    answering)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            vector = indi_client.get_properties(
                device=device, timeout=indi_client.TIMEOUT_QUICK_RETRY
            ).get(device, {}).get("CONNECTION")
        except Exception:
            vector = None
        if vector:
            if vector.get("elements", {}).get("CONNECT") == "On" and vector.get("state") == "Ok":
                return True, None
            if vector.get("state") == "Alert":
                return False, (
                    f"{device} reported a connection failure - check its connection "
                    "settings (serial port/baud rate, or network host/IP) in the INDI "
                    "Control Panel"
                )
        time.sleep(0.3)
    return False, (
        f"{device} hasn't confirmed connecting within {timeout:.0f}s - check its "
        "connection settings (serial port/baud rate, or network host/IP) in the "
        "INDI Control Panel"
    )


# #191/#217, corrected 2026-08-30 (direct feedback: "wie kann denn der
# Solve-Injector einen Wert liefern, wenn der PiFinder Simulator nichts
# liefert. Dafür haben wir Ihn doch!!!!"): PiFinder Truth Injector toggle -
# feeds a device's own position into PiFinder's /api/fake_solve on an
# interval (see test_tools/pifinder_truth_injector.py). WHICH device matters
# a great deal and is not interchangeable:
#   - "PiFinder Simulator" (the default here) - an INDEPENDENT simulated
#     truth for where PiFinder itself is physically pointed, unrelated to
#     the mount. This is what General Mount-Bridge coupling testing
#     (Auto-Correct/Goto-Forward - the "Full Simulation" tile's whole point)
#     needs: without an independent PiFinder position, there is nothing for
#     Mount Bridge to meaningfully detect/correct drift against - the
#     "drift" would just be artificial round-trip noise from mirroring the
#     mount back into itself.
#   - The COUPLED MOUNT (mount_bridge_status()'s own "active_mount" -
#     "Telescope Simulator" only while that happens to be what's configured
#     for testing, exactly as any other real mount driver name would be in
#     production) - deliberately used ONLY for Multi-Point Alignment's
#     solve-freshness-gate testing (#191/#217), which genuinely wants
#     PiFinder to mirror wherever the mount currently points (see
#     mount_bridge_multistar_alignment.md) - pass that device name
#     explicitly via the toggle endpoint's own query param for that specific
#     case; it is NOT the general-purpose default, and it must never be a
#     literal "Telescope Simulator" hardcoded anywhere - this has to work
#     with any INDI mount, the simulator is just one test case among many,
#     not a special-cased target (direct feedback, 2026-08-30).
# Found live (2026-08-30): this constant was still "Telescope Simulator"
# when the "Full Simulation" tile was built to reuse this same toggle -
# that made "Full Simulation" mirror the mount into itself instead of
# testing real coupling against an independent truth, which is almost
# certainly what produced that session's "TelSim jumps away then instantly
# snaps back to a near-identical position" pattern (see basic-memory
# pifinder-stellarmate) - a feedback loop chasing its own tail, not real
# drift-correction being exercised.
#
# Deliberately a tracked subprocess.Popen, NOT a systemd unit like
# KEYBOARD_BRIDGE_SERVICE above: that one is meant to survive reboots (its
# whole point), this one must NOT - it's test-only and would silently
# corrupt a real observing session if it ever auto-started outside an
# explicit simulator test. Scoped to this Control Center process's own
# lifetime; a Control Center restart always starts back OFF.
TRUTH_INJECTOR_SCRIPT = REPO_ROOT / "test_tools" / "pifinder_truth_injector.py"
TRUTH_INJECTOR_DEFAULT_DEVICE = "PiFinder Simulator"
_truth_injector_proc = None  # subprocess.Popen or None
_truth_injector_device = None  # the device the currently-running (or last-run) injector actually targets
_truth_injector_host = "127.0.0.1"  # which PiFinder it feeds - see _truth_injector_start()'s own comment
_truth_injector_desired = False  # True once the user has toggled it on - the watchdog below re-starts it if it dies while this is still True
_truth_injector_lock = threading.Lock()

# test_tools/pifinder_imu_injector.py's own docstring: it exists specifically
# to stop Mount Bridge's drift-plausibility check from flagging Full
# Simulation's own discrete ~2s fake-solve jumps as an implausible external
# reposition - but it was never started anywhere, only documented as
# "independently runnable alongside" the Truth Injector. Full Simulation is
# meant to be a complete stand-in for real hardware, not a partial one that
# silently depends on a second, undocumented manual script - so this starts/
# stops together with the Truth Injector itself, sharing its lock/desired
# flag rather than needing its own toggle.
#
# NOT a fix for the separate "Reseed from mount lands slightly off" symptom
# (live-investigated 2026-09-19) - that turned out to be Coupling mode
# (Verify/Alert never actively corrects a small residual; Goto-Forward does),
# unrelated to whether this script runs. Also NOT related to real-hardware
# IMU dead-reckoning (imu_dead_reckoning.py, real BNO055 IMU, same process as
# the real Integrator) - this script only ever feeds Full Simulation's own
# synthetic position pipeline. This script's own docstring already flags that
# its local re-anchor timer only approximates pifinder_truth_injector.py's
# actual injection moments ("residual misalignment... never accumulates
# beyond one such cycle") - acceptable for the false-positive-prevention
# purpose above, not verified beyond that.
IMU_INJECTOR_SCRIPT = REPO_ROOT / "test_tools" / "pifinder_imu_injector.py"
_imu_injector_proc = None  # subprocess.Popen or None


def _imu_injector_alive() -> bool:
    return _imu_injector_proc is not None and _imu_injector_proc.poll() is None


def _imu_injector_start(device: str, host: str = "127.0.0.1"):
    """Best-effort - a missing/unreadable screen_direction (Mount Bridge not
    connected yet) must not fail the Truth Injector start itself, since the
    Truth Injector's own position feed is the more important half and works
    fine without smooth IMU dead-reckoning, just with the plausibility-check
    symptom this is meant to prevent."""
    global _imu_injector_proc
    subprocess.run(["pkill", "-f", str(IMU_INJECTOR_SCRIPT)], capture_output=True)
    try:
        screen_direction = indi_client.mount_bridge_status(host=host).get("pifinder_screen_direction")
    except indi_client.INDIClientError:
        screen_direction = None
    if not screen_direction:
        _mb_log("  PiFinder IMU Injector not started - screen_direction unavailable "
                "(Mount Bridge not connected yet?).")
        return
    _imu_injector_proc = subprocess.Popen(
        [
            "python3", str(IMU_INJECTOR_SCRIPT),
            "--indi-device", device, "--pifinder-host", host,
            "--screen-direction", screen_direction,
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _imu_injector_stop():
    global _imu_injector_proc
    if _imu_injector_proc is not None:
        _imu_injector_proc.terminate()
        try:
            _imu_injector_proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            _imu_injector_proc.kill()
        _imu_injector_proc = None


def _truth_injector_alive() -> bool:
    return _truth_injector_proc is not None and _truth_injector_proc.poll() is None


def _optical_train_snapshot_and_enter_sim():
    """Full-Simulation turning ON (docs/concepts/optical_train_device_sync.md
    §4.1): every Ekos optical train field currently set to the REAL mount
    device (read from Mount Bridge's own ACTIVE_DEVICES.ACTIVE_MOUNT, not
    guessed) gets remembered and switched to "Telescope Simulator".

    2026-09-27 fix, live-caught the same session: the original version
    swapped ANY field not already "Telescope Simulator" - which silently
    clobbered `camera`/`focuser`/`guider` fields legitimately pointed at
    their OWN simulator devices ("CCD Simulator", "Focuser Simulator", ...)
    that have nothing to do with the mount at all, overwriting them with
    "Telescope Simulator" (nonsensical as a camera/focuser device) and then
    "restoring" them to the real mount's name on the way back out - equally
    wrong. Only a field whose value is EXACTLY the current real mount's own
    device name is a genuine mount reference; anything else (including
    another simulator device) is left completely alone, matching the manual
    path's (`swap_optical_train_devices()`) already-correct by-exact-value
    scoping. Best-effort throughout: KStars/qdbus6/Mount Bridge being
    unavailable must never block Full Simulation itself from starting."""
    global _optical_train_swap_memory
    try:
        real_mount = None
        try:
            mb_props = indi_client.get_properties(device="PiFinder Mount Bridge")
            real_mount = (
                mb_props.get("PiFinder Mount Bridge", {})
                .get("ACTIVE_DEVICES", {})
                .get("elements", {})
                .get("ACTIVE_MOUNT")
            )
        except indi_client.INDIClientError:
            pass
        if not real_mount or real_mount == _OPTICAL_TRAIN_SIM_DEVICE:
            return  # no real mount configured (or already the simulator) - nothing to snapshot/swap
        for train_id in indi_client.list_optical_train_ids():
            for prop in indi_client.optical_train_device_properties():
                try:
                    current = indi_client.get_optical_train_property(train_id, prop)
                except indi_client.INDIClientError:
                    continue
                if current != real_mount:
                    continue
                try:
                    indi_client.set_optical_train_property(train_id, prop, _OPTICAL_TRAIN_SIM_DEVICE)
                except indi_client.INDIClientError:
                    continue
                _optical_train_swap_memory.setdefault(train_id, {})[prop] = current
        if _optical_train_swap_memory:
            _save_mount_bridge_desired_state()
            _mb_log(f"Full Simulation: swapped optical train fields from \"{real_mount}\" to "
                     f"\"{_OPTICAL_TRAIN_SIM_DEVICE}\": {_optical_train_swap_memory}")
    except Exception as e:
        _mb_log(f"warning: optical train Full-Simulation snapshot/swap failed: {e}")


def _optical_train_restore_from_sim():
    """Full-Simulation turning OFF (docs/concepts/optical_train_device_sync.md
    §4.1): restore every remembered field - but only where it is STILL
    exactly "Telescope Simulator" right now. A field the user changed to
    something else while Full Simulation was active was a deliberate choice
    and must not be silently overwritten; its memory entry is dropped
    either way (there is nothing more this mechanism should do about it).
    Best-effort: a failed individual restore keeps its own memory entry for
    a future attempt instead of losing track of it."""
    global _optical_train_swap_memory
    if not _optical_train_swap_memory:
        return
    try:
        remaining: dict = {}
        for train_id, fields in _optical_train_swap_memory.items():
            for prop, old_value in fields.items():
                try:
                    current = indi_client.get_optical_train_property(train_id, prop)
                except indi_client.INDIClientError:
                    remaining.setdefault(train_id, {})[prop] = old_value
                    continue
                if current != _OPTICAL_TRAIN_SIM_DEVICE:
                    continue  # changed deliberately in between - drop the memory entry, leave it alone
                try:
                    indi_client.set_optical_train_property(train_id, prop, old_value)
                except indi_client.INDIClientError:
                    remaining.setdefault(train_id, {})[prop] = old_value
        restored_count = sum(len(f) for f in _optical_train_swap_memory.values()) - sum(len(f) for f in remaining.values())
        _optical_train_swap_memory = remaining
        _save_mount_bridge_desired_state()
        if restored_count:
            _mb_log(f"Full Simulation: restored {restored_count} optical train field(s) from before Full Simulation.")
    except Exception as e:
        _mb_log(f"warning: optical train Full-Simulation restore failed: {e}")


def _truth_injector_start(device: str, host: str = "127.0.0.1"):
    global _truth_injector_proc, _truth_injector_device, _truth_injector_host
    # The one-time pkill in main() only guards against an orphan that
    # already existed when THIS Control Center instance started - it does
    # nothing for a stray instance that appears later in the same instance's
    # lifetime (e.g. one launched by hand for a live test, as happened live
    # 2026-09-03: an old orphaned injector kept running after a fresh one was
    # started by toggling Full Simulation back on, and both fed PiFinder
    # duplicate/racing fake_solve POSTs every 2s at once - a real, confusing
    # source of jitter in a drift-correction-timing investigation). Every
    # caller of this function only reaches here when _truth_injector_proc is
    # already None/dead (see _truth_injector_alive()'s callers), so this can
    # never kill an instance we're still tracking - only a genuine stray one.
    subprocess.run(["pkill", "-f", str(TRUTH_INJECTOR_SCRIPT)], capture_output=True)
    _optical_train_snapshot_and_enter_sim()
    _truth_injector_device = device
    _truth_injector_host = host
    # Found live (2026-09-13, Control host testing): this never passed
    # --pifinder-host (the script's own default is 127.0.0.1), so "Full
    # Simulation" always fed THIS device's own PiFinder regardless of role -
    # on a Control host, the device actually reachable is the remote
    # PiFinder client, not anything running here. The script itself already
    # supported --pifinder-host; only this call site never used it.
    _truth_injector_proc = subprocess.Popen(
        [
            "python3", str(TRUTH_INJECTOR_SCRIPT),
            "--indi-device", device, "--interval", "2.0", "--pifinder-host", host,
        ],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _pifinder_fake_solve_active_live(host: str = "127.0.0.1") -> bool:
    """True if PiFinder itself currently reports an injected position -
    checked live on ports 80 and 8080, independent of `_truth_injector_
    desired` (which only tracks THIS process's own Truth Injector intent).
    Added 2026-09-09, direct feedback ("OFF ist OFF - Basta"): the Synthetic
    Solve toggle used to decide On/Off purely from `_truth_injector_desired`
    - correct for ITS OWN feature, but misleading whenever a DIFFERENT
    mechanism (Manual one-shot seed, #205) was the one actually holding
    fake_solve_active true. A user reasonably reads "Synthetic Solve: off"
    as "nothing is injected" - this makes the toggle check the real,
    combined ground truth instead of trusting a memory of its own intent.

    `host` - found live (2026-09-13, Control host testing, "Found 2"): this
    always checked 127.0.0.1, so on a Control host it could never see a
    remote PiFinder's own real fake_solve_active - the toggle always
    concluded "off" and only ever offered to turn it on, even when it was
    already genuinely active on the remote device."""
    for port in ("80", "8080"):
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=3) as resp:
                if json.loads(resp.read()).get("fake_solve_active"):
                    return True
        except Exception:
            continue
    return False


def _truth_injector_stop():
    global _truth_injector_proc
    if _truth_injector_proc is not None:
        _truth_injector_proc.terminate()
        try:
            _truth_injector_proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            _truth_injector_proc.kill()
        _truth_injector_proc = None
    _optical_train_restore_from_sim()
    # Found live (2026-09-09): this only ever killed the process - PiFinder's
    # own fake_solve_active flag was never cleared, so /api/status kept
    # reporting a stale "Injected Solve" state (and the no-solve banner's own
    # debounce never saw the real gap) indefinitely after stopping. DELETE
    # /api/fake_solve is idempotent/harmless if it was already off.
    _pifinder_disable_fake_solve("80")
    _pifinder_disable_fake_solve("8080")


def _truth_injector_watchdog(interval=5):
    """'Muss dann zuverlässig laufen' (direct feedback, 2026-08-10): once
    toggled on, the injector must not silently stay dead if its process
    exits for any reason - same reliability bar as
    _pifinder_lx200_reconnect_watchdog() above, same reasoning. Restarts
    against whichever device it was last running against
    (_truth_injector_device), not a fixed constant - see that variable's own
    comment for why the device matters."""
    while True:
        time.sleep(interval)
        with _truth_injector_lock:
            if _truth_injector_desired and not _truth_injector_alive():
                _mb_log(f"PiFinder Truth Injector died unexpectedly - restarting (device: '{_truth_injector_device}')...")
                try:
                    _truth_injector_start(_truth_injector_device, _truth_injector_host)
                except Exception as e:  # a watchdog thread must never die silently
                    _mb_log(f"  failed to restart: {e}")
            if _truth_injector_desired and not _imu_injector_alive():
                try:
                    _imu_injector_start(_truth_injector_device, _truth_injector_host)
                except Exception as e:  # a watchdog thread must never die silently
                    _mb_log(f"PiFinder IMU Injector restart failed: {e}")


def _parse_threshold(raw: str) -> float:
    """European keyboards/locales often produce a comma decimal separator
    (e.g. "0,5") - Python's float() only accepts a period and raises
    ValueError otherwise. The frontend already normalizes this before
    sending (see status_page.html's readThresholdInputRaw()), but this is a
    public HTTP endpoint - normalize here too as a backstop for any other
    caller. Raises ValueError on genuinely invalid input, same as float()."""
    return float(raw.replace(",", "."))


class _BackgroundRetrier:
    """Fire-and-forget 'run this in a background thread, but never run two
    attempts at once' helper - extracted from #118's original hand-rolled
    in-flight-flag + threading.Thread pattern so a future feature needing
    the same shape ("keep retrying an action from a polling loop without
    stacking concurrent attempts") can reuse it instead of reimplementing
    the guard by hand. Deliberately minimal: it does not schedule its own
    retries - the caller's own polling loop (e.g. a watchdog's `while True:
    time.sleep(interval)`) is what re-triggers a fresh attempt each tick;
    this only guards against overlapping ones."""

    def __init__(self):
        self._in_flight = False
        self._lock = threading.Lock()

    @property
    def in_flight(self) -> bool:
        return self._in_flight

    def trigger(self, action_fn) -> bool:
        """Starts action_fn() in a background daemon thread unless an
        earlier call's thread is still running. Returns True if a new
        attempt was started, False if one was already in flight (the
        caller's own next polling tick will just call trigger() again).
        action_fn takes no arguments; any exception it raises is swallowed
        (log inside action_fn if you want to know about failures)."""
        with self._lock:
            if self._in_flight:
                return False
            self._in_flight = True

        def _run():
            try:
                action_fn()
            finally:
                with self._lock:
                    self._in_flight = False

        threading.Thread(target=_run, daemon=True).start()
        return True


# Found live investigating #139: a 4-core Pi 4 at or above this 1-minute-
# load-average-per-core ratio was observed making PiFinder's own position
# server (pos_server.py) genuinely unresponsive to LX200 queries for several
# seconds at a time - not a bug anywhere, just a busy CPU. Deliberately
# coarse: a signal for a human to notice, not a claim that anything is
# actually broken (see /api/system_load and #139's own writeup).
_SYSTEM_LOAD_HIGH_RATIO = 1.5


def _cpu_temp_c():
    """SoC temperature in Celsius, or None if unreadable (non-Pi hardware,
    permissions, ...) - /sys/class/thermal is universal across Pi models
    and needs no subprocess (unlike vcgencmd)."""
    try:
        with open("/sys/class/thermal/thermal_zone0/temp") as f:
            return round(int(f.read().strip()) / 1000, 1)
    except Exception:
        return None


def _system_load_status() -> dict:
    """CPU load average (1/5/15 min, from os.getloadavg()) relative to core
    count, plus SoC temperature. "high" only means "worth a human glancing
    at" - see _SYSTEM_LOAD_HIGH_RATIO's own comment. "percent" (load1 as a
    percentage of total available CPU, uncapped - >100% means genuinely
    oversubscribed, not a display bug) is what the UI actually shows now;
    "a load average of 9.7" meant nothing to most users without also
    knowing the core count to divide by themselves."""
    load1, load5, load15 = os.getloadavg()
    cpu_count = os.cpu_count() or 1
    ratio1 = load1 / cpu_count
    return {
        "load1": round(load1, 2),
        "load5": round(load5, 2),
        "load15": round(load15, 2),
        "cpu_count": cpu_count,
        "ratio1": round(ratio1, 2),
        "percent": round(ratio1 * 100),
        "temp_c": _cpu_temp_c(),
        "high": ratio1 >= _SYSTEM_LOAD_HIGH_RATIO,
    }


def _pifinder_service_settings_stale():
    """True if pifinder.service's actually-running process's scheduling
    priority doesn't match what's currently configured for the unit -
    meaning it was started before the config last changed (e.g. an Update
    run that left an already-running instance untouched before
    pifinder_stellarmate_setup.sh's own start->restart fix - see that
    change's own comment) and needs a restart to pick up the current
    settings. Compares against the unit's OWN currently-loaded value
    rather than a hardcoded expected number, so this keeps working no
    matter what Nice= (or any future scheduling directive) is actually set
    to - nothing here needs to know the number itself.
    Returns None if pifinder.service isn't running or the check itself
    failed (nothing to report, not a mismatch)."""
    try:
        shown = subprocess.run(
            ["systemctl", "show", "pifinder.service", "--property=Nice,MainPID"],
            capture_output=True, text=True, timeout=5,
        ).stdout
        # Deliberately NOT --value with a comma-separated property list -
        # found live: systemctl does not guarantee returning --value output
        # in the order the properties were requested in, so a positional
        # unpack silently paired the wrong values together. Self-labeled
        # "Key=Value" lines (systemctl's default format) sidestep that
        # entirely regardless of what order they come back in.
        values = dict(line.split("=", 1) for line in shown.strip().splitlines() if "=" in line)
        configured_nice = values.get("Nice")
        main_pid = values.get("MainPID")
        if configured_nice is None or main_pid is None or int(main_pid) <= 0:
            return None
        actual_nice = subprocess.run(
            ["ps", "-o", "ni=", "-p", main_pid],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
        if not actual_nice:
            return None
        return int(actual_nice) != int(configured_nice)
    except (subprocess.TimeoutExpired, OSError, ValueError):
        return None


# #118: pos_server.py restarting (PiFinder service restart/crash-recovery/
# redeploy) silently breaks "PiFinder LX200"'s already-open TCP connection -
# CONNECTION stays On but ReadScopeStatus() keeps serving the frozen
# pre-restart RA/Dec forever, with nothing surfacing the failure. An
# in-driver fix was attempted and confirmed NOT to self-heal live (see
# #139, which tracks that alternative separately); this is the approved
# Control-Center-side fix instead: detect the restart from here and redo
# the same disconnect/connect cycle already confirmed live by hand via
# indi_setprop (#118's documented workaround).
_pifinder_lx200_healed_for_start = None  # pifinder.service start time we last confirmed LX200 connected against
_pifinder_lx200_reconnect_retrier = _BackgroundRetrier()
_PIFINDER_LX200_CONFIRM_SECONDS = 15  # how long a reconnect attempt waits for "PiFinder LX200" to say connected


def _pifinder_service_start_monotonic():
    """pifinder.service's ActiveEnterTimestampMonotonic (microseconds since
    boot), or None if the service isn't running / systemctl can't answer.
    Monotonic rather than the wall-clock timestamp - a plain integer,
    always comparable, and immune to wall-clock/timezone parsing edge
    cases; changes exactly once per service (re)start, which is all that's
    needed here."""
    try:
        result = subprocess.run(
            ["systemctl", "show", "pifinder.service", "--property=ActiveEnterTimestampMonotonic", "--value"],
            capture_output=True, text=True, timeout=5,
        )
        return int(result.stdout.strip())
    except (subprocess.TimeoutExpired, ValueError, OSError):
        return None


def _pifinder_lx200_auto_reconnect(status: dict) -> None:
    """Called every _pifinder_lx200_reconnect_watchdog() tick: whenever
    pifinder.service's own start time has moved on since we last confirmed
    "PiFinder LX200" freshly connected, force a reconnect to redo the TCP
    handshake. Deliberately keeps retrying every tick - not just once -
    until a fresh connect is actually confirmed: found live (2026-08-03)
    that pos_server.py isn't necessarily listening again the moment
    pifinder.service's own start time changes (PiFinder itself can still be
    mid-startup for camera/IMU init), so a single disconnect+connect attempt
    right after detecting the restart can itself fail and leave the driver
    *honestly* disconnected - gating retries on "still looks connected"
    would then never retry again. Once _pifinder_lx200_healed_for_start
    catches up to the current start time, this goes quiet again; only a
    genuinely new restart (a further-advanced start time) reawakens it.
    Runs the actual attempt in a background thread (via _BackgroundRetrier)
    so a detected restart never blocks the watchdog loop; its in-flight
    guard means a still-pending attempt is left alone rather than stacking
    a second one."""
    global _pifinder_lx200_healed_for_start
    if _maintenance_mode_since is not None:
        return
    if status.get("active_pifinder") != "PiFinder LX200":
        return
    current_start = _pifinder_service_start_monotonic()
    if current_start is None:
        return
    if _pifinder_lx200_healed_for_start is None:
        # First observation since this Control Center process started -
        # assume whatever's currently connected is already healthy rather
        # than forcing a reconnect for no reason on every restart of the
        # Control Center itself - unless the driver cannot read PiFinder:
        # if PiFinder was restarted together with the Control Center (an
        # update, an install) it still says "connected" over a dead link and
        # nothing would ever reconnect it (found 2026-11-27: PiFinder got no
        # targets for 14 minutes).
        if not (status.get("pifinder_connected") is True and _pifinder_lx200_link_failing()):
            _pifinder_lx200_healed_for_start = current_start
            return
        _pifinder_lx200_healed_for_start = -1
    if current_start == _pifinder_lx200_healed_for_start:
        return
    was_connected = status.get("pifinder_connected") is True

    def _do_reconnect():
        global _pifinder_lx200_healed_for_start
        try:
            if was_connected:
                # Frozen-stale case: CONNECTION was already On, so DISCONNECT
                # first (mirrors the manual indi_setprop workaround from #118).
                indi_client.disconnect_device("PiFinder LX200")
                time.sleep(1.0)
            indi_client.connect_device("PiFinder LX200")
            # The driver needs a few seconds to say "online" (measured 2026-12-09
            # on a PiFinder client: up to about 5 s, and its CONNECTION property
            # is briefly gone meanwhile). Reading once after 1 s took a good
            # reconnect for a failed one, so the next tick disconnected the
            # working connection again, every ~76 s (#826).
            now_connected = False
            for _ in range(_PIFINDER_LX200_CONFIRM_SECONDS):
                time.sleep(1.0)
                try:
                    fresh = indi_client.get_properties(device="PiFinder LX200").get("PiFinder LX200", {})
                except indi_client.INDIClientError:
                    continue
                if fresh.get("CONNECTION", {}).get("elements", {}).get("CONNECT") == "On":
                    now_connected = True
                    break
            if now_connected:
                _pifinder_lx200_healed_for_start = current_start
                _mb_log("PiFinder LX200 auto-reconnect after pifinder.service restart succeeded")
            else:
                _mb_log(
                    "PiFinder LX200 auto-reconnect attempt did not take yet "
                    "(pos_server.py likely still starting) - will retry"
                )
        except indi_client.INDIClientError as e:
            _mb_log(f"PiFinder LX200 auto-reconnect after pifinder.service restart failed: {e}")

    started = _pifinder_lx200_reconnect_retrier.trigger(_do_reconnect)
    if started:
        _mb_log(
            f"pifinder.service restarted (monotonic start {_pifinder_lx200_healed_for_start} -> "
            f"{current_start}) - PiFinder LX200 {'still showed connected' if was_connected else 'not connected yet'}, "
            "attempting reconnect (#118)"
        )


def _pifinder_lx200_link_failing() -> bool:
    """Whether "PiFinder LX200" currently cannot read PiFinder's position (INDI state Alert)."""
    try:
        props = indi_client.get_properties(device="PiFinder LX200", stop_after={"EQUATORIAL_EOD_COORD"})
    except indi_client.INDIClientError:
        return False
    return props.get("PiFinder LX200", {}).get("EQUATORIAL_EOD_COORD", {}).get("state") == "Alert"


def _pifinder_lx200_status_without_bridge():
    """What _pifinder_lx200_auto_reconnect() needs to know, read from the
    "PiFinder LX200" device itself, for a device that runs PiFinder but no
    Mount Bridge (a PiFinder client next to a separate Control host). The
    Mount Bridge's ACTIVE_DEVICES is the only place that names the PiFinder
    device there, so without a bridge the device is simply the fixed
    "PiFinder LX200". None when that device is not in the local indiserver
    (nothing to reconnect) or indiserver cannot be reached (#826)."""
    try:
        props = indi_client.get_properties(device="PiFinder LX200", stop_after={"CONNECTION"})
    except indi_client.INDIClientError:
        return None
    connection = props.get("PiFinder LX200", {}).get("CONNECTION")
    if not connection:
        return None
    return {
        "running": False,
        "active_pifinder": "PiFinder LX200",
        "pifinder_connected": connection.get("elements", {}).get("CONNECT") == "On",
    }


def _pifinder_lx200_watchdog_tick():
    """One watchdog pass (#118). With a Mount Bridge the status comes from the
    bridge as before; without one (#826) from "PiFinder LX200" itself - the
    restart detection and the reconnect never depended on the bridge."""
    try:
        status = indi_client.mount_bridge_status()
    except indi_client.INDIClientError:
        return
    if not status.get("running"):
        status = _pifinder_lx200_status_without_bridge()
        if status is None:
            return
    _pifinder_lx200_auto_reconnect(status)


def _pifinder_lx200_reconnect_watchdog(interval=20):
    """Runs for the Control Center's whole lifetime, independent of whether
    anyone has this web page open - #118's staleness bites just as easily
    during a KStars/Ekos-only session that never touches this GUI. Started
    once from main() as a daemon thread. Same 20s cadence as the frontend's
    own /api/mount_bridge_status poll (not tied to it - see that handler's
    own comment for why device_timeout is kept short by default here)."""
    while True:
        time.sleep(interval)
        try:
            _pifinder_lx200_watchdog_tick()
        except Exception as e:  # a watchdog thread must never die silently
            _mb_log(f"auto-reconnect watchdog raised unexpectedly: {e}")


# 2026-09-01, basic-memory pifinder-stellarmate/00106, issue #240, docs/
# concepts/mount_bridge_readiness_and_self_healing.md: "So ein 'Readiness'
# und 'Self-Healing' Prozess sollte nach jeder Benutzerinteraktion
# stattfinden" - direct user feedback after a session full of Mount Bridge
# flapping/hangs and reconnect actions racing ahead of the driver actually
# being ready. Tracks what the user most recently, explicitly asked for
# (set by the /api/mount_bridge_active_devices and /api/mount_bridge_coupling
# handlers above on success) so a watchdog can tell "this doesn't match what
# was asked for" apart from "nothing has been configured yet this session" -
# None in either case means the latter, not "should be Off/unlinked".
_mb_desired_mount = None
_mb_desired_coupling_mode = None
_mb_desired_coupling_threshold = None
_mb_desired_coupling_action = None
# None until the user has explicitly connected/disconnected Mount Bridge
# itself via /api/mount_bridge_connect this session - True/False afterwards.
# Direct user feedback, 2026-09-01: "was ist, wenn jemand bewusst einen
# Disconnect macht (kann ja notwendig sein)" - check 2 below must respect an
# explicit False and NOT fight it, unlike every other check here (which only
# ever restore something the user themselves asked for, so there's no
# equivalent "deliberately wanted it broken" case for them).
_mb_desired_connected = None
_mb_readiness_retrier = _BackgroundRetrier()

# #372, docs/concepts/mount_bridge_external_hold.md - mirrors what
# _guiding_hold_watchdog_tick() last wrote to Mount Bridge's own
# EXTERNAL_HOLD switch (not the sole source of truth for display purposes -
# mount_bridge_drift()'s "external_hold" reads the driver's live property
# directly - but needed here for idempotency and so
# _mount_bridge_readiness_self_heal() can skip a driver restart while held).
# Starts False, but see _guiding_hold_adopted_initial_state below - this
# default is only trusted once that adoption step has actually run.
_guiding_hold_active = False
_guiding_hold_idle_since = None
_guiding_hold_seen = False   # what caused the current hold: guiding, an Ekos alignment, or both
_align_hold_seen = False
_align_log_head = None       # newest line of Ekos' alignment log at the last look
_guiding_hold_reason = None
# None = not yet determined, True = confirmed present, False = confirmed
# missing (older Mount Bridge build without #372) - set on the first
# successful/failed hold attempt, see _guiding_hold_watchdog_tick().
_guiding_hold_supported = None
# REGRESSION, found live 2026-10-03: a Control Center restart does NOT
# restart the Mount Bridge driver (two separate processes) - if the driver
# was already genuinely held when the CC restarted, a fresh
# _guiding_hold_active=False here meant the new watchdog saw no "was held,
# now isn't" transition to act on, and the driver stayed stuck held forever.
# Set True once _guiding_hold_watchdog_tick() has adopted the driver's
# actual live external_hold value into _guiding_hold_active on its first
# tick after (re)start, instead of assuming it starts released.
_guiding_hold_adopted_initial_state = False

# Direct request (2026-09-11): "etwas, um das KStars Profil ausgeschaltet zu
# lassen, damit ich z.B. Änderungen an den Treibern machen kann" - developing
# against the Mount Bridge/PiFinder LX200 drivers (rebuild + redeploy) is
# fought by two independent, otherwise-desirable automatic mechanisms: this
# file's own Mount Bridge readiness watchdog (Check 2, _mb_desired_connected)
# and _pifinder_lx200_auto_reconnect() below. Reuses the exact same
# disconnect/connect primitives and _mb_desired_connected gate the manual
# Setup-checklist buttons already use (/api/mount_bridge_connect) - this is a
# convenience that does both devices at once and remembers it as a named,
# visible mode, not a new reconnection mechanism of its own. ISO timestamp
# string (not None) means active; used both for the "since HH:MM" badge and
# as the gate itself, so there is only ever one source of truth for whether
# it's on. Persisted (see _save_mount_bridge_desired_state()) so it survives
# a Control Center restart - a driver rebuild often involves exactly that.
# Unix timestamp (float, from time.time()) when set, not an ISO string -
# consistent with this file's other time.time()/time.monotonic() use.
_maintenance_mode_since = None

# The INDI Web Manager profile that was active when maintenance mode was
# turned on - server_status() reports no active_profile once stop_server()
# has been called, so this is the only place the name survives for turning
# maintenance mode back off (including across a Control Center restart
# while it's on, same reasoning as _maintenance_mode_since itself).
_maintenance_mode_profile = None

# The profile's own Auto Start / Auto Connect flags, captured right before
# maintenance mode forces both off (2026-09-19 fix - the first cut of this
# feature never touched either flag, so the Web Manager's own boot-time
# autostart and its post-launch autoconnect could both re-arm the profile
# out from under maintenance mode with no code path noticing). Restored
# verbatim when maintenance mode turns back off; None while off.
_maintenance_mode_orig_autostart = None
_maintenance_mode_orig_autoconnect = None

# Direct request (2026-09-12): "wenn ein entfernter PiFinder läuft ... dann
# sollte der lokale PF service ausgeschaltet werden ... Ausser, die IP ist
# localhost. Dann sollte dieser starten." - a local pifinder.service is
# pointless (and on a camera-less x86 Control Host, potentially just an
# error-loop) once PiFinder LX200 points at a remote device instead of this
# one; _pifinder_service_sync_with_lx200_target() below enforces this every
# watchdog tick. Holds the remote "host:port" spec while THIS logic is the
# reason pifinder.service is currently stopped - None means either it was
# never auto-stopped, or LX200 has gone back local since (in which case this
# same logic already restarted it and cleared this back to None). Never
# touches a service that's off for an unrelated reason (e.g. the user's own
# Fake Mode choice) - only ever acts when this variable itself already
# tracks having stopped it, or when LX200 is currently remote and the
# service is currently active.
_pifinder_service_auto_stopped_for_remote = None

# Debounce for the "Web Manager unreachable, can't check" log line in
# _pifinder_service_sync_with_lx200_target() - one line per unreachable
# spell, not one every 5s tick for as long as it lasts.
_wm_unreachable_for_pifinder_sync_warned = False

# Separate from the variable above on purpose: dismissing the header notice
# must not erase the "I stopped this, remember to start it back up later"
# memory that variable also carries - only hides the banner until the next
# fresh auto-stop (a NEW remote value, or stopped-then-restarted-then-
# stopped-again) resets this back to False.
_pifinder_service_notice_dismissed = False

# Direct feedback (2026-09-13), live on a freshly rebooted Control host:
# right after boot, stellarmatewebmanager.service is itself already up and
# answering, but hasn't started an Ekos profile yet - server_status()
# reports {"running": False, "active_profile": None} for however long that
# takes, and _pifinder_service_sync_with_lx200_target() correctly refuses
# to guess during that gap (same as the pre-existing "Web Manager
# unreachable" case just above), leaving a stray local pifinder.service
# running the whole time. But the answer usually isn't actually unknown -
# this device was very likely already confirmed pointing at a remote LX200
# target before the reboot, and that fact doesn't change just because the
# profile hasn't come back up yet. This remembers the last SUCCESSFULLY
# CONFIRMED `lx200_remote` value (via webmanager_client.pifinder_driver_
# status(), independent of _pifinder_service_auto_stopped_for_remote above,
# which only tracks "did *this* logic stop it") and persists it, so
# _sync_pifinder_service_from_cache() below has something to act on even
# before the first real check of a fresh boot succeeds. None means either
# "never successfully checked yet" or "last confirmed local" - both cases
# correctly mean "nothing to stop" for the cache fallback, which only ever
# acts on a truthy cached remote.
_last_known_lx200_remote = None

# #819: Ekos writes the Web Manager profile again from its own profile, so the PiFinder client's address has to be there too
# (ekos_profile.py). Pending = changes KStars could not take yet (not running), kept over a restart of the Control Center.
# Checked = (profile, address) already looked at since this start: an existing setup is brought in line once.
_ekos_remote_pending = {}     # profile -> {"add": "host:port" or None, "drop": ["host:port", ...]}
_ekos_remote_checked = set()
_ekos_remote_waiting_said = set()
_ekos_remote_lock = threading.Lock()


def _queue_ekos_remote(profile: str, add, old=None):
    """Notes that Ekos' profile has to follow: `add` is the PiFinder client's "host:port" (None: no remote PiFinder any
    more), `old` the address the Web Manager profile had before."""
    with _ekos_remote_lock:
        drop = set((_ekos_remote_pending.get(profile) or {}).get("drop") or [])
        previous = (_ekos_remote_pending.get(profile) or {}).get("add")
        drop.update(a for a in (old, previous) if a)
        drop.discard(add)
        if not add and not drop:
            return
        _ekos_remote_pending[profile] = {"add": add, "drop": sorted(drop)}
        _ekos_remote_checked.add((profile, add))
    _save_mount_bridge_desired_state()


def _apply_ekos_remote(active_profile=None):
    """Writes the pending addresses into Ekos' profiles. Cheap when nothing is pending."""
    done = False
    with _ekos_remote_lock:
        for profile, want in list(_ekos_remote_pending.items()):
            status, detail = ekos_profile.set_remote(profile, want.get("add"), want.get("drop") or [],
                                                     reselect=active_profile)
            if status == ekos_profile.NO_KSTARS:
                if profile not in _ekos_remote_waiting_said:
                    _ekos_remote_waiting_said.add(profile)
                    _mb_log(f"Ekos profile '{profile}': KStars is not answering, the address follows later.")
                continue
            if status == ekos_profile.WRITTEN:
                _mb_log(f"Ekos profile '{profile}': \"Remote:\" is now '{detail}'.")
            elif status == ekos_profile.NO_PROFILE:
                _mb_log(f"Ekos has no profile '{profile}', nothing to update there.")
            elif status == ekos_profile.FAILED:
                todo = f"enter '@{want['add']}'" if want.get("add") else "remove the PiFinder address"
                _mb_log(f"Ekos profile '{profile}' not updated ({detail}). In Ekos, field \"Remote:\", {todo}.")
            _ekos_remote_waiting_said.discard(profile)
            del _ekos_remote_pending[profile]
            done = True
    if done:
        _save_mount_bridge_desired_state()


# Direct feedback (2026-09-13), on whether self-heal should also start a
# cold Web Manager profile after a reboot: "Ein User möchte ein
# funktionierendes System mit sinnvollen default Werten. Hat er einmal
# etwas eingestellt und angepasst, soll es auch bestehen bleiben (Reboot,
# Reload)... Hat er etwas sinnloses konfiguriert, soll das System es
# heilen. Gibt es ein Problem, wird der User informiert." - a profile that
# was genuinely running before a restart is a deliberate, already-made
# choice, not a blank slate - the fresh-install "you haven't set anything
# up yet, click One-Click Setup" case is different and stays exactly as
# it was (this is None until the FIRST time a profile is ever confirmed
# running, so a genuinely new device gets no auto-start attempts at all).
# See _autostart_cold_profile() below for the self-heal itself.
_last_known_active_profile = None
# Direct feedback (2026-09-13): "auch hier den selben Mechanismus zum
# Speichern, der User muss frei in der Wahl sein" - Host and Client each
# remember whatever profile was last genuinely running while that role
# choice was active, exactly symmetrically - neither is hard-pinned to a
# fixed name. webmanager_client.PIFINDER_CLIENT_PROFILE_NAME ("PFSM
# Client") is only ever used to bootstrap _last_known_client_profile the
# very first time Client is activated with nothing remembered yet; after
# that, the user may point Client at any profile they like and this just
# remembers it. Live-caught the same day: switching roles without
# restoring the OTHER role's own remembered profile first left whichever
# profile happened to be active selected - reconfiguring it for the new
# role's driver shape would have corrupted a profile that belongs to the
# role being left.
_last_known_host_profile = None
_last_known_client_profile = None


def _is_client_reserved_profile(profile: str) -> bool:
    """True for the one profile Client owns - never a legitimate Host memory.

    Direct feedback (2026-09-13), live-caught: clicking "PiFinder host" while
    "PFSM Client" was the only (and currently running) profile on the device
    recorded _last_known_host_profile = "PFSM Client" anyway - its driver
    shape is identical to Host's, so the per-driver reconfigure step found
    "nothing to change" and only the role-choice/memory bookkeeping actually
    fired. Both writers of _last_known_host_profile (this function's own
    elif below, and /api/pifinder_role_choice's direct record) must refuse
    the client-reserved profile specifically - checked against both the
    fixed bootstrap name (covers a fresh install where nothing's connected
    the two yet) and whatever's actually remembered for Client now (covers
    the user having pointed Client at a renamed/different profile since)."""
    return profile == webmanager_client.PIFINDER_CLIENT_PROFILE_NAME or profile == _last_known_client_profile


def _note_active_profile(profile: str) -> None:
    """Called from every place that already independently confirms a Web
    Manager profile is genuinely running (_pifinder_service_sync_with_
    lx200_target()'s own live check, _autostart_cold_profile() after
    starting one) - not a self-heal check of its own, just the one spot
    both funnel through so the memory below and the Web Manager's own
    native autostart flag (docs: set_profile_autostart()'s own comment on
    why that flag, not a custom Python retry loop, is the right primary
    mechanism) always converge together instead of drifting apart.

    Routes into the Client or Host memory (see _last_known_host_profile's
    own comment) based on the CURRENT role choice at the moment this
    profile is confirmed active - not on whether its name happens to match
    the original "PFSM Client" default, since the user is free to have
    pointed either role at any profile they like."""
    global _last_known_active_profile, _last_known_host_profile, _last_known_client_profile
    changed = False
    if profile != _last_known_active_profile:
        _last_known_active_profile = profile
        changed = True
    # Direct feedback (2026-09-13): "last_known_client_profile wurde durch
    # den Hintergrund-Wächter mit 'Simulation PFSM' kontaminiert" - routing
    # into the Client bucket just because _pifinder_role_choice happened to
    # say "client" isn't enough - unlike Host (which accepts any profile),
    # a profile with Mount Bridge structurally can never be the Client
    # profile (see isPiFinderClientRole()'s own comment on the frontend).
    # Recording it there anyway is exactly how this got contaminated: some
    # OTHER path (the dropdown switch, the cold-profile autostart watchdog)
    # made a bridge-having profile the active one while role_choice was
    # still "client" from earlier, and this function recorded it as the
    # Client profile with no qualification check at all. Falls through to
    # the Host bucket instead - same reasoning as "keep it simple, trust
    # the existing checks" the user already established for the endpoint-
    # level version of this same qualification.
    # Direct feedback (2026-09-13), live-caught: "Change to Host mode
    # wechselt nicht zurück zum richtigen Profil (oder stimmt der Speicher
    # nicht?)" - root cause was this function's own fallback. Whenever
    # role_choice == "client" but the active profile didn't qualify (has a
    # bridge), the old code fell through to the same "elif" that Host relies
    # on to accept any profile - silently overwriting _last_known_host_
    # profile with whatever was transiently active during CLIENT mode (e.g.
    # a stray dropdown pick), even though the user never chose Host at all.
    # Host's "accept any profile" only makes sense when the CURRENT choice
    # actually is Host (or unset) - never as a catch-all for "Client chose
    # something that doesn't qualify". That anomalous case already gets its
    # own live warning (the "profile carries more than it needs" showstopper)
    # and isn't anyone's canonical profile - nothing to remember here.
    if _pifinder_role_choice == "client":
        try:
            client_qualifies = not webmanager_client.pifinder_driver_status(profile)["has_bridge"]
        except webmanager_client.WebManagerError:
            client_qualifies = False
        if client_qualifies and profile != _last_known_client_profile:
            _last_known_client_profile = profile
            changed = True
    elif not _is_client_reserved_profile(profile) and profile != _last_known_host_profile:
        _last_known_host_profile = profile
        changed = True
    if changed:
        _save_mount_bridge_desired_state()
    if _maintenance_mode_since is not None:
        # Found live 2026-09-19: maintenance mode explicitly turns this
        # profile's autostart OFF (see /api/maintenance_mode_toggle) - this
        # function running on the very next ordinary tick afterward (it's
        # called from _pifinder_service_sync_with_lx200_target() on every
        # tick, unconditionally) would otherwise flip it straight back ON
        # the moment the profile is observed running at all, undoing that
        # in seconds regardless of why it's still running. The memory
        # bookkeeping above stays live either way - only this side effect
        # needs to stand down while maintenance mode owns the flag.
        return
    try:
        if webmanager_client.set_profile_autostart(profile, True):
            _mb_log(
                f"Web Manager profile '{profile}' confirmed in active use - enabled its native "
                "autostart flag so it comes back on its own after any future reboot."
            )
    except webmanager_client.WebManagerError as e:
        _mb_log(f"Could not enable autostart for Web Manager profile '{profile}': {e}")


# Direct feedback (2026-09-13), live-caught via journalctl: a deliberate
# role switch (/api/pifinder_client_profile, /api/pifinder_host_profile)
# stops the old profile then starts the new one - a brief window with
# NOTHING running. _autostart_cold_profile() below runs independently every
# _mount_bridge_readiness_watchdog() tick (5s) and treats exactly that gap
# as "profile died, self-heal it" - racing to restart the OLD profile
# (_last_known_active_profile) while the deliberate switch is still
# starting the NEW one. Both calls hit the Web Manager's own start/stop API
# concurrently; found live as a raw TimeoutError from urllib in one or the
# other (surfaced to the browser as "Failed to fetch", no useful message).
# Direct feedback (2026-09-13): "kein kosmetischer Fix, ordentliche
# Heuristik: Sperre aufheben wenn alle Punkte abgearbeitet sind plus
# Timeout" - a fixed guessed buffer isn't good enough (confirmed live: the
# race still happened with a buffer sized to look "safe" on paper). Held
# from the moment either endpoint decides to switch until
# _wait_for_profile_running() below has actually CONFIRMED the target is
# running (polling the Web Manager itself, same proven pattern the
# per-driver restart flow already uses) - or its own bounded timeout gives
# up, so a genuinely stuck switch can't wedge this open forever either.
_profile_switch_in_progress = False


def _wait_for_profile_running(profile: str, timeout: float = 15.0) -> bool:
    """Polls the Web Manager until `profile` is confirmed actually running,
    or `timeout` elapses - same proven pattern as the per-driver restart
    flow's own wait (see its own comment: avoids a caller's immediate
    post-action refresh landing in the brief "not running yet" window and
    flashing a confusing state). 15s default, not the other call site's 8s -
    issue #385's own indiserver query times (regularly 3-7s+ live) leave
    less margin in an 8s budget than intended when it was first chosen.
    Returns whether it was actually confirmed running before the timeout."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status = webmanager_client.server_status()
        except webmanager_client.WebManagerError:
            status = {"running": False, "active_profile": None}
        if status["running"] and status["active_profile"] == profile:
            return True
        time.sleep(0.3)
    return False


_cold_profile_retrier = _BackgroundRetrier()
_cold_profile_start_attempts = 0
_cold_profile_start_cooldown_until = 0.0  # time.monotonic() deadline, not a wall-clock time
# Surfaced via /state so the frontend can show a clear, actionable notice
# (per the same feedback: "wird der User informiert und... sinnvolle
# Lösungen angeboten") instead of this failing silently forever in the
# background - see _autostart_cold_profile()'s own docstring for when
# this gets set, and its "already running again" branch for when it
# clears.
_cold_profile_start_gave_up = False
_COLD_PROFILE_START_MAX_ATTEMPTS = 3
_COLD_PROFILE_START_COOLDOWN_SEC = 30.0
# A profile restart from Ekos or the SMOS app is a stop followed by a start. Starting the profile in that gap put every driver into
# indiserver twice (found 2026-11-27), so it must have been without a running profile this long before it counts as cold.
_COLD_PROFILE_MIN_IDLE_SEC = 30.0
_cold_profile_idle_since = None  # time.monotonic() when the Web Manager was first seen with no profile running
# #905: a start can succeed and the profile still not last - indiserver 2.2.6 ends a few seconds after its remote PiFinder
# cannot be reached. Only a profile that stayed up this long counts as a start that worked; without this the attempt budget
# below was reset by every short-lived start and a Control host with its client switched off restarted without end.
_COLD_PROFILE_STABLE_SEC = 90.0
_COLD_PROFILE_PROBE_EVERY_SEC = 15.0
_cold_profile_started_at = None     # our own start that has not yet lasted _COLD_PROFILE_STABLE_SEC
_cold_profile_running_since = None
_cold_profile_client_unreachable = None   # "host" of the PiFinder client that did not answer when we gave up
_cold_profile_probe_after = 0.0
_cold_profile_recovery_armed = True


def _cold_profile_remote_pifinder():
    """(host, port) of the running-or-last profile's remote PiFinder, or None."""
    try:
        for spec in webmanager_client.get_remote_drivers(_last_known_active_profile):
            if webmanager_client.is_pifinder_remote_spec(spec):
                host, _, port = webmanager_client.pifinder_remote_target(spec).partition(":")
                return host, int(port or 7624)
    except (webmanager_client.WebManagerError, ValueError):
        pass
    return None


def _port_answers(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def _cold_profile_wait_for_client():
    """After giving up: a PiFinder client that answers again gets one new round of starts. Once that was used, the client has
    to be seen away first - a client whose port is open while the profile still does not last must not restart the loop."""
    global _cold_profile_start_attempts, _cold_profile_start_gave_up, _cold_profile_client_unreachable
    global _cold_profile_probe_after, _cold_profile_recovery_armed, _cold_profile_idle_since
    if time.monotonic() < _cold_profile_probe_after:
        return
    _cold_profile_probe_after = time.monotonic() + _COLD_PROFILE_PROBE_EVERY_SEC
    remote = _cold_profile_remote_pifinder()
    if remote is None:
        _cold_profile_client_unreachable = None
        return
    if not _port_answers(*remote):
        _cold_profile_client_unreachable = remote[0]
        _cold_profile_recovery_armed = True
        return
    if not _cold_profile_recovery_armed:
        return
    _cold_profile_recovery_armed = False
    _cold_profile_client_unreachable = None
    _cold_profile_start_attempts = 0
    _cold_profile_start_gave_up = False
    _cold_profile_idle_since = time.monotonic() - _COLD_PROFILE_MIN_IDLE_SEC
    _mb_log(f"PiFinder Client {remote[0]} answers again - starting '{_last_known_active_profile}'.")


def _autostart_cold_profile():
    """Self-heal: if this device once had a genuinely running Web Manager
    profile (_last_known_active_profile, persisted across restarts) and
    the Web Manager currently reports none running at all - the common
    "right after a reboot, before anything else got a chance to start it"
    gap - starts that profile back up automatically instead of waiting
    for a manual One-Click Setup click every single time. Called once per
    _mount_bridge_readiness_watchdog() tick, independent of that loop's
    own indiserver-status query (this only ever talks to the Web Manager,
    never indiserver directly).

    Bounded (_COLD_PROFILE_START_MAX_ATTEMPTS, a cooldown between tries)
    so a profile that's actually broken (bad driver config, hardware
    gone) doesn't get hammered forever - gives up after that many failed
    attempts and surfaces it via _cold_profile_start_gave_up (see /state)
    rather than silently retrying into eternity. A fresh problem (profile
    goes idle again some time after a successful start) gets a fresh
    attempt budget - only a run of CONSECUTIVE failures right now exhausts
    it."""
    global _cold_profile_start_attempts, _cold_profile_start_cooldown_until
    global _cold_profile_start_gave_up, _cold_profile_idle_since
    global _cold_profile_started_at, _cold_profile_running_since
    global _cold_profile_client_unreachable, _cold_profile_recovery_armed
    if _maintenance_mode_since is not None:
        _cold_profile_start_attempts = 0    # switching maintenance off again is a fresh try
        _cold_profile_start_gave_up = False
        _cold_profile_started_at = _cold_profile_client_unreachable = None
        _cold_profile_recovery_armed = True
        return  # deliberately stopped - see /api/maintenance_mode_toggle. Found live 2026-09-19:
        # this self-heal has no maintenance-mode gate of its own, so it was starting the profile
        # straight back up (and re-enabling its autostart flag via _note_active_profile() below)
        # within one watchdog tick of maintenance mode stopping it - the other two things this
        # toggle stops (_mount_bridge_readiness_self_heal(), _pifinder_lx200_auto_reconnect()) were
        # already gated; this one just never got the same treatment.
    if _profile_switch_in_progress:
        return  # a deliberate Host/Client switch is already mid-flight - see that global's own comment
    if not _last_known_active_profile:
        return  # nothing ever confirmed running here - not this self-heal's job (see One-Click Setup)
    try:
        wm_status = webmanager_client.server_status()
    except webmanager_client.WebManagerError:
        return  # can't even ask right now - next tick retries, no guessing
    if wm_status.get("running") and wm_status.get("active_profile"):
        # Genuinely running again (this profile, or a different one started
        # some other way) - remember whichever it actually is (and enable
        # its native autostart flag, see _note_active_profile()), and
        # reset the attempt budget so a LATER, unrelated gap gets a fresh try.
        _note_active_profile(wm_status["active_profile"])
        _cold_profile_start_gave_up = False
        _cold_profile_client_unreachable = None
        _cold_profile_idle_since = None
        if _cold_profile_running_since is None:
            _cold_profile_running_since = time.monotonic()
        if time.monotonic() - _cold_profile_running_since >= _COLD_PROFILE_STABLE_SEC:
            _cold_profile_start_attempts = 0
            _cold_profile_started_at = None
            _cold_profile_recovery_armed = True
        return
    _cold_profile_running_since = None
    if _cold_profile_started_at is not None:  # our start did not last
        _cold_profile_started_at = None
        if _cold_profile_start_attempts >= _COLD_PROFILE_START_MAX_ATTEMPTS:
            _cold_profile_start_gave_up = True
            _mb_log(f"'{_last_known_active_profile}' did not stay up after {_cold_profile_start_attempts} starts - "
                    "giving up.")
    if _cold_profile_idle_since is None:
        _cold_profile_idle_since = time.monotonic()
    if time.monotonic() - _cold_profile_idle_since < _COLD_PROFILE_MIN_IDLE_SEC:
        return
    if _cold_profile_start_gave_up:
        _cold_profile_wait_for_client()
        return
    if time.monotonic() < _cold_profile_start_cooldown_until:
        return

    def _do_start():
        global _cold_profile_start_attempts, _cold_profile_start_cooldown_until
        global _cold_profile_start_gave_up, _cold_profile_started_at
        _cold_profile_start_attempts += 1
        _cold_profile_start_cooldown_until = time.monotonic() + _COLD_PROFILE_START_COOLDOWN_SEC
        try:
            webmanager_client.start_server(_last_known_active_profile)
            _cold_profile_started_at = time.monotonic()
            _mb_log(
                f"Web Manager profile '{_last_known_active_profile}' wasn't running - started it "
                "automatically (it was running before a restart/reboot)."
            )
        except webmanager_client.WebManagerError as e:
            _mb_log(
                f"Auto-start of Web Manager profile '{_last_known_active_profile}' failed "
                f"(attempt {_cold_profile_start_attempts}/{_COLD_PROFILE_START_MAX_ATTEMPTS}): {e}"
            )
            if _cold_profile_start_attempts >= _COLD_PROFILE_START_MAX_ATTEMPTS:
                _cold_profile_start_gave_up = True
                _mb_log(
                    f"Giving up auto-starting '{_last_known_active_profile}' after "
                    f"{_COLD_PROFILE_START_MAX_ATTEMPTS} failed attempts - open the Web Manager to "
                    "check what's wrong (One-Click Setup below also retries manually)."
                )

    _cold_profile_retrier.trigger(_do_start)


# docs/concepts/pifinder_client_role_and_indi_setup_review.md, section 3a:
# "PiFinder host" (GoTo Mode, mount optional) and "PiFinder Client" (no
# mount, ready for a remote Control host) both derive the identical
# frontend role === 'host' from the profile alone (local PiFinder LX200, no
# Mount Bridge) - this is the one bit that tells them apart, a deliberate
# user choice, not something derivable from the profile. "host" | "client"
# | None (None = no explicit choice yet, e.g. a fresh install).
_pifinder_role_choice = None
# Profiles whose local "PiFinder Simulator" was taken out because they use an external PiFinder (#817) - it comes back when
# the address is removed. A list that is only changed in place.
_profiles_simulator_removed_for_remote = []

# 2026-09-26, docs/concepts/optical_train_device_sync.md: which optical-train
# device fields the Full-Simulation on/off pair changed and must restore -
# {train_id: {property_name: old_value}}, only entries that actually changed
# (a field already on "Telescope Simulator" is never recorded, nothing to
# restore for it). Persisted the same way as the _mb_desired_* fields above -
# a Control Center restart mid-Full-Simulation must not lose track of what
# to restore later.
_optical_train_swap_memory: dict = {}
_OPTICAL_TRAIN_SIM_DEVICE = "Telescope Simulator"


def _fake_mode_unavailable_reason() -> str | None:
    """Why Fake Mode cannot start on this computer, or None. PiFinder ships its star detector (cedar-detect-server) only for the
    Raspberry Pi (ARM); on x86 the launch ends in "Exec format error" and the page kept "Fake Mode failed to start"."""
    machine = platform.machine().lower()
    if machine in ("aarch64", "arm64"):
        return None
    for binary in (PIFINDER_DIR / "bin").glob("cedar-detect-server*"):
        if binary.name.endswith((machine, "amd64")):
            return None
    return (f"Fake Mode is not available on this computer: PiFinder's star detector (cedar-detect-server) exists only for the "
            f"Raspberry Pi (ARM), not for {machine}.")


def _begin_mode_action(action: str):
    """Start the Fake/Real Mode switch of THIS computer in the background. Returns (answer, http status)."""
    global _mode_action_running
    if action not in ("enable_fake", "disable_fake"):
        return {"started": False, "error": f"invalid action '{action}'"}, 400
    if action == "enable_fake" and _fake_mode_unavailable_reason():
        return {"started": False, "error": _fake_mode_unavailable_reason()}, 409
    with _lock:
        for busy, text in ((_mode_action_running, "A mode switch is already in progress."),
                           (_running, "An install/update run is in progress - wait for it to finish first."),
                           (_hwtest_running, "A hardware test is in progress - wait for it to finish first."),
                           (_reset_running, "A reset is in progress - wait for it to finish first."),
                           (_uninstall_running, "An uninstall is in progress - wait for it to finish first.")):
            if busy:
                return {"started": False, "error": text}, 409
        _mode_action_running = True
    threading.Thread(target=_run_fake_mode_action, args=("start" if action == "enable_fake" else "stop",), daemon=True).start()
    return {"started": True}, 200


def _control_host_action_mode(body: dict) -> dict:
    """The Control Host asks this PiFinder Client to switch between Fake and Real Mode (its own switch, same as its page)."""
    answer, _ = _begin_mode_action(str(body.get("action") or ""))
    return dict(answer, success=bool(answer.get("started")))


def _current_pifinder_mode_snapshot() -> dict:
    """This device's own mode/role state - see /api/pifinder_mode's own
    (former) inline comment for what each field means. Factored out
    (2026-09-15) so _pifinder_mode_indi_mirror_watchdog() below can reuse the
    exact same computation to push it into INDI."""
    with _lock:
        transitioning = _mode_action_running
        error = _mode_error
        target = _mode_target
    fake_up = _fake_mode_up()
    real_active = _real_service_active()
    if fake_up:
        mode = "fake"
    elif real_active:
        mode = "real"
    else:
        mode = "none"
    return {
        "mode": mode,
        "transitioning": transitioning,
        "error": error,
        "target": target,
        # Raw systemd state (#192) - lets the OLED-mirror wait overlay
        # distinguish "service not started"/"failed" from "started, just not
        # answering /image yet" instead of a single generic message
        # throughout.
        "real_service_state": _real_service_state(),
        # "host" | "client" | None - see its own module-level comment
        # (docs/concepts/pifinder_client_role_and_indi_setup_review.md, 3a).
        "pifinder_role_choice": _pifinder_role_choice,
        "fake_mode_unavailable": _fake_mode_unavailable_reason(),
    }


# Direct request (2026-09-15): "pifinder_mode ist raus [of the INDI
# migration], du kannst es ja als Property Zustand im INDI spiegeln -
# brauchen wir vielleicht später für die Darstellung in EKOS oder der SMATE
# App" - this state describes this Control Center's own process/service
# orchestration (which systemd unit it's running, mid-mode-switch or not),
# not a PiFinder or hardware fact, so the *control* stays entirely on the
# existing Control-Center-to-Control-Center channel (unlike Camera/IMU/
# System Load/Orientation above). But mirroring the current *value*
# read-only into "PiFinder LX200"'s own PIFINDER_MODE property costs nothing
# and means any generic INDI client (EKOS, the StellarMate App, ...) can see
# it for free, without knowing anything about this project's own HTTP API.
# Only pushes on change (not every tick) to avoid spamming setText updates
# to every INDI client watching this device. Silently does nothing if there
# is no local "PiFinder LX200" driver to write to (e.g. a pure Control Host
# with a remote-only PiFinder LX200) - this mirror is only meaningful on the
# device that actually runs the mode being described.
_last_pushed_pifinder_mode_snapshot = None


def _pifinder_mode_indi_mirror_watchdog(interval=10):
    """Runs for the Control Center's whole lifetime. Started once from
    main() as a daemon thread."""
    global _last_pushed_pifinder_mode_snapshot
    while True:
        time.sleep(interval)
        snapshot = _current_pifinder_mode_snapshot()
        if snapshot == _last_pushed_pifinder_mode_snapshot:
            continue
        try:
            indi_client.set_text(
                "PiFinder LX200",
                "PIFINDER_MODE",
                {
                    "MODE": snapshot["mode"] or "",
                    "TRANSITIONING": "yes" if snapshot["transitioning"] else "no",
                    "TARGET": snapshot["target"] or "",
                    "REAL_SERVICE_STATE": snapshot["real_service_state"] or "",
                    "ROLE_CHOICE": snapshot["pifinder_role_choice"] or "",
                },
            )
            _last_pushed_pifinder_mode_snapshot = snapshot
        except indi_client.INDIClientError:
            pass  # no local "PiFinder LX200" driver here - nothing to mirror to

# Direct request (2026-09-11): "Die gelbe Meldung nervt ungemein. Die
# brauchen wir wirklich nur beim ersten Start. Dann nicht mehr." -
# indi_pifinder_simulator's own STARTUP_DEFAULT_SOURCE is computed fresh on
# every restart of THAT PROCESS (a simulation-only device, restarted often
# during a long dev/test session - self-heal cycles, manual reconnects,
# indiserver restarts), so PR #395's live-drift check re-derives "still a
# mismatch?" correctly per-restart but the card can still flash back on
# right after each one, before drift has been freshly confirmed small
# again. This tracks "has this ever actually been resolved this
# installation" permanently (survives every driver/Control Center restart,
# not just the current process/page load) - once true, never goes back to
# false short of deleting MOUNT_BRIDGE_DESIRED_STATE_FILE (a fresh
# install). Set the first time the readiness watchdog observes a small
# drift (same <10' threshold as the frontend's own liveDriftConfirmsRelated)
# - piggybacks on that already-running poll, no extra INDI round-trip.
_sim_mismatch_ever_resolved = False


def _save_mount_bridge_desired_state():
    """Best-effort atomic write (temp file + os.replace, same pattern as
    _write_result_file()) - a save failure here must not fail the API call
    that triggered it, since the live change already took effect either
    way; only the restart-survival gets lost."""
    try:
        tmp = MOUNT_BRIDGE_DESIRED_STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "mb_desired_mount": _mb_desired_mount,
            "mb_desired_coupling_mode": _mb_desired_coupling_mode,
            "mb_desired_coupling_threshold": _mb_desired_coupling_threshold,
            "mb_desired_coupling_action": _mb_desired_coupling_action,
            "mb_desired_connected": _mb_desired_connected,
            "maintenance_mode_since": _maintenance_mode_since,
            "maintenance_mode_profile": _maintenance_mode_profile,
            "maintenance_mode_orig_autostart": _maintenance_mode_orig_autostart,
            "maintenance_mode_orig_autoconnect": _maintenance_mode_orig_autoconnect,
            "sim_mismatch_ever_resolved": _sim_mismatch_ever_resolved,
            "pifinder_service_auto_stopped_for_remote": _pifinder_service_auto_stopped_for_remote,
            "pifinder_service_notice_dismissed": _pifinder_service_notice_dismissed,
            "pifinder_role_choice": _pifinder_role_choice,
            "pifinder_host_guard": _host_guard.state,
            "profiles_simulator_removed_for_remote": _profiles_simulator_removed_for_remote,
            "last_known_lx200_remote": _last_known_lx200_remote,
            "ekos_remote_pending": dict(_ekos_remote_pending),
            "last_known_active_profile": _last_known_active_profile,
            "last_known_host_profile": _last_known_host_profile,
            "last_known_client_profile": _last_known_client_profile,
            "optical_train_swap_memory": _optical_train_swap_memory,
        }))
        os.replace(tmp, MOUNT_BRIDGE_DESIRED_STATE_FILE)
    except Exception as e:
        _mb_log(f"warning: could not persist Mount Bridge desired state: {e}")


def _load_mount_bridge_desired_state():
    """Called once at startup, before the readiness watchdog starts - restores
    what _save_mount_bridge_desired_state() wrote, so a Control Center
    restart doesn't leave the watchdog with nothing to compare against (see
    MOUNT_BRIDGE_DESIRED_STATE_FILE's own comment). Missing/corrupt file
    just means "nothing configured yet", the same as a fresh install."""
    global _mb_desired_mount, _mb_desired_coupling_mode, _mb_desired_coupling_threshold
    global _mb_desired_coupling_action, _mb_desired_connected, _maintenance_mode_since
    global _maintenance_mode_profile, _sim_mismatch_ever_resolved
    global _maintenance_mode_orig_autostart, _maintenance_mode_orig_autoconnect
    global _pifinder_service_auto_stopped_for_remote, _pifinder_service_notice_dismissed
    global _pifinder_role_choice, _last_known_lx200_remote, _last_known_active_profile
    global _last_known_host_profile, _last_known_client_profile, _optical_train_swap_memory
    if not MOUNT_BRIDGE_DESIRED_STATE_FILE.exists():
        return
    try:
        data = json.loads(MOUNT_BRIDGE_DESIRED_STATE_FILE.read_text())
    except Exception as e:
        _mb_log(f"warning: could not load persisted Mount Bridge desired state: {e}")
        return
    _mb_desired_mount = data.get("mb_desired_mount")
    _mb_desired_coupling_mode = data.get("mb_desired_coupling_mode")
    _mb_desired_coupling_threshold = data.get("mb_desired_coupling_threshold")
    _mb_desired_coupling_action = data.get("mb_desired_coupling_action")
    _mb_desired_connected = data.get("mb_desired_connected")
    _maintenance_mode_since = data.get("maintenance_mode_since")
    _maintenance_mode_profile = data.get("maintenance_mode_profile")
    _maintenance_mode_orig_autostart = data.get("maintenance_mode_orig_autostart")
    _maintenance_mode_orig_autoconnect = data.get("maintenance_mode_orig_autoconnect")
    _sim_mismatch_ever_resolved = data.get("sim_mismatch_ever_resolved", False)
    _pifinder_service_auto_stopped_for_remote = data.get("pifinder_service_auto_stopped_for_remote")
    _pifinder_service_notice_dismissed = data.get("pifinder_service_notice_dismissed", False)
    _pifinder_role_choice = data.get("pifinder_role_choice")
    _host_guard.state = data.get("pifinder_host_guard")
    _profiles_simulator_removed_for_remote[:] = data.get("profiles_simulator_removed_for_remote") or []
    _last_known_lx200_remote = data.get("last_known_lx200_remote")
    _ekos_remote_pending.clear()
    _ekos_remote_pending.update(data.get("ekos_remote_pending") or {})
    _last_known_active_profile = data.get("last_known_active_profile")
    _last_known_host_profile = data.get("last_known_host_profile")
    _last_known_client_profile = data.get("last_known_client_profile")
    _optical_train_swap_memory = data.get("optical_train_swap_memory", {})
    _mb_log(
        "restored Mount Bridge desired state from before the last restart "
        f"(mount={_mb_desired_mount!r}, coupling={_mb_desired_coupling_mode!r}, "
        f"connected={_mb_desired_connected!r}, maintenance_mode_since={_maintenance_mode_since!r})."
    )

# Restart-storm guard for check 1 (unresponsive driver) - see the concept
# doc's own "Restart storms" open question. If restarting genuinely doesn't
# help (root cause of #238 still unknown), this stops trying after a
# handful of attempts within one cooldown window and logs loudly instead of
# retrying forever every tick.
_MB_READINESS_MAX_RESTARTS_PER_WINDOW = 3
_MB_READINESS_RESTART_WINDOW_SEC = 120
_mb_readiness_restart_times: list = []
_mb_readiness_gave_up = False

# Debounce for check 1 - found live 2026-09-03 chasing the "vierter Fund"-
# style symptoms (very late/no drift correction, a mount jump to RA0/Dec0):
# gdb-attaching BOTH indiserver and Mount Bridge at the exact instant a
# status poll timed out showed both processes cleanly idle (indiserver in
# libev's ev_run()/epoll_wait(), Mount Bridge's two threads in select()) -
# no deadlock, no stuck code path anywhere. On a resource-constrained VM
# (UTM/Apple Silicon) running KStars+EKOS+several INDI drivers+test tooling
# at once, a single momentary scheduling stall past mount_bridge_status()'s
# own 7s/3s timeouts is plausible and harmless on its own - but check 1
# used to act on ONE such poll immediately, restarting a driver that was
# never actually broken. Every restart wipes ALL of Mount Bridge's
# in-memory tracking state (trusted drift baseline, last-forwarded target,
# reposition-detection history) and forces a cold Sync+re-forward Goto from
# scratch - repeated every few minutes, that alone plausibly explains both
# the "reacts far slower than PiFinder's own solve rate" complaint and is a
# strong contributing factor to the RA0/Dec0 jumps. Now requires this many
# CONSECUTIVE not-running ticks (5s apart) before concluding the driver is
# actually stuck rather than just momentarily slow to answer.
# 2026-11-26 (#385, caught live with test_tools/mount_bridge_hang_catcher.py): the Bridge goes silent for 15-60 s about every 5 minutes
# while only IT is silent (PiFinder LX200 and the mount answer at the same moment), both of its threads idle in select(), memory and CPU
# fine - and it recovers by itself. A restart after 3 ticks (15 s) therefore only did harm (state lost, GoTos in flight lost, the
# readiness panel flapping). 12 ticks = 60 s: a really dead driver is still restarted, a stall that passes is left alone.
_MB_READINESS_CONSECUTIVE_FAILS_BEFORE_RESTART = 12
_mb_readiness_consecutive_fails = 0

# Debounce for check 6 - found live 2026-09-05: an "PiFinder Simulator" INDI
# driver build that predates FOLLOW_MOUNT_DEVICE (introduced afafbf0,
# 2026-09-01) reports the device as present but the property as permanently
# absent (get_pifinder_simulator_follow_mount() returns "" instead of the
# desired mount, since it's reading a property the old binary never
# defines) - the write in _do_follow() below is then a silent no-op against
# that same missing property. Without a limit, check 6 retried this
# unwinnable action every single 5s tick forever, filling the Mount Bridge
# log panel with "set PiFinder Simulator to follow ..." lines that never
# actually change anything. This mirrors check 1's give-up pattern above,
# but keyed on the specific mount name rather than a time window: a build
# that's simply stale for THIS mount stays quiet after the first warning,
# while a genuinely new target (user re-links to a different mount) gets a
# fresh set of attempts rather than staying silenced by an unrelated
# earlier give-up.
_MB_READINESS_FOLLOW_MOUNT_FAILS_BEFORE_WARNING = 3
_mb_readiness_follow_mount_consecutive_fails = 0
_mb_readiness_follow_mount_gave_up_target = None

# Direct feedback (2026-09-15): the #385 slow-query log below used to fire on
# EVERY tick (every `interval` seconds) for as long as indiserver stayed
# slow, which can be minutes at a time - "nervt" (annoying), drowning out
# everything else in the panel. Logs only on the transition into/out of
# "slow" now, not on every tick while it persists - still leaves the same
# permanent evidence trail the original comment cared about (first
# occurrence, and how long it lasted), just without the per-tick repeats.
_mb_readiness_query_was_slow = False

# Debounce for the profile-bookkeeping check below - found live 2026-09-12:
# the driver can be fully running/connected/linked while the Web Manager's
# own PERSISTED profile record no longer lists "PiFinder Mount Bridge" as a
# driver (root cause not fully pinned down - the removal path is a delete-
# and-recreate of the whole profile, see webmanager_client.py's module
# docstring, and nothing on that path is logged with who/what triggered it).
# deriveProfileRole() then reads the profile as plain "PiFinder host" (no
# mount) and the whole coupling UI disappears, even though the driver is
# demonstrably alive and doing real work. Same reasoning as check 1's
# debounce: a driver just (re)added to the profile may not show up via the
# Web Manager's own /labels endpoint on the very next tick, and this must
# never fight a genuine, in-progress removal (switching to "PiFinder host"
# on purpose) while the old process is still shutting down.
_MB_READINESS_PROFILE_DESYNC_TICKS_BEFORE_HEAL = 3
_mb_readiness_profile_desync_consecutive = 0

# Found live (2026-09-20): (active_profile, _mb_desired_mount) tuple last
# warned about below - a plain "warned once" bool would still re-log every
# tick a DIFFERENT stale-mount/profile combination shows up, and would stay
# permanently silent about a second, genuinely new occurrence after the
# first one happened to involve the same profile.
_mb_desired_mount_missing_from_profile_warned = None


# Check 3.5 (found live 2026-11-27): after a profile switch to the Telescope Simulator the Bridge was connected, answered every request
# and its devices were connected, but it had never bound to them (its INDI client was connected to indiserver, yet the mount and PiFinder
# properties never arrived): no drift, no status, no Goto forwarding, for 15 minutes, until somebody cycled its CONNECTION. Nothing showed
# it, because every other check looks at answers, not at whether the Bridge works. The signal: the Bridge publishes MOUNT_HORIZON_STATUS
# every tick once bound, so that property staying Idle with both devices connected is "not bound". Heal: cycle the Bridge's CONNECTION
# (what fixed it by hand), bounded, never while guiding is held.
class _BridgeBindingTracker:
    UNBOUND_AFTER_S = 45.0
    MAX_PER_WINDOW = 3
    WINDOW_S = 600.0
    MIN_GAP_S = 60.0

    def __init__(self):
        self.idle_since = None
        self.heals = []

    def reset(self):
        self.idle_since = None

    def unbound_for(self, state, now):
        """Seconds the Bridge has been unbound ("Idle" in a row), 0.0 when it is bound or we do not know."""
        if state != "Idle":
            self.idle_since = None
            return 0.0
        if self.idle_since is None:
            self.idle_since = now
        return now - self.idle_since

    def may_heal(self, state, now):
        if self.unbound_for(state, now) < self.UNBOUND_AFTER_S:
            return False
        self.heals = [x for x in self.heals if now - x < self.WINDOW_S]
        if len(self.heals) >= self.MAX_PER_WINDOW:
            return False
        if self.heals and now - self.heals[-1] < self.MIN_GAP_S:
            return False
        return True

    def healed(self, now):
        self.heals.append(now)
        self.idle_since = None


_bridge_binding = _BridgeBindingTracker()


_MB_TICKS_BEFORE_ADOPT = 2
_mb_adopt_seen = (None, 0)  # (mode, ticks in a row)


def _adopt_external_off(status: dict) -> bool:
    """An Off is an Off, whoever chose it - this page, KStars' INDI panel or any other client (owner, 2026-11-28; before, the
    self-healing switched the coupling on again some seconds later). An Off, and whatever is chosen after an Off, becomes the
    remembered choice once it has been seen on two ticks (a single reading may predate a choice just made on this page); the
    self-healing overrides neither. Returns True when a choice was taken over now."""
    global _mb_desired_coupling_mode, _mb_adopt_seen
    mode = status.get("coupling_mode")
    off_chosen = mode == "MODE_OFF" and _mb_desired_coupling_mode != "MODE_OFF"
    on_after_off = mode not in (None, "MODE_OFF") and _mb_desired_coupling_mode == "MODE_OFF"
    if not off_chosen and not on_after_off:
        _mb_adopt_seen = (None, 0)
        return False
    ticks = _mb_adopt_seen[1] + 1 if _mb_adopt_seen[0] == mode else 1
    _mb_adopt_seen = (mode, ticks)
    if ticks < _MB_TICKS_BEFORE_ADOPT:
        return False
    _mb_adopt_seen = (None, 0)
    _mb_desired_coupling_mode = mode
    _save_mount_bridge_desired_state()
    if off_chosen:
        _mb_log("Coupling is off (switched off here or by another client such as KStars) - the Control Center keeps it off.")
    else:
        _mb_log(f"Coupling {mode} chosen by another client after it had been off - kept.")
    return True


def _profile_connected_mounts(active_profile=None, first_only=False) -> list:
    """The mounts of the running profile that are connected right now: the profile's telescope-family drivers
    (webmanager_client.other_profile_drivers(), PiFinder's own devices excluded) whose INDI CONNECTION is On, in profile order.
    Used by the Mount Bridge's self-heal (Check 0) and by the sky simulation (_gsc_sim_mount)."""
    if active_profile is None:
        try:
            active_profile = webmanager_client.server_status().get("active_profile")
        except webmanager_client.WebManagerError:
            return []
    if not active_profile:
        return []
    try:
        candidates = [d["label"] for d in webmanager_client.other_profile_drivers(active_profile) if d.get("is_telescope")]
    except webmanager_client.WebManagerError:
        return []
    found = []
    for label in candidates:
        try:
            vector = indi_client.get_properties(device=label, timeout=indi_client.TIMEOUT_QUICK_RETRY).get(label, {}).get("CONNECTION")
        except Exception:
            vector = None
        if vector and vector.get("elements", {}).get("CONNECT") == "On":
            found.append(label)
            if first_only:
                break
    return found


def _control_host_pifinder():
    """The one criterion for "this computer is the Control host" (#834): the address of the PiFinder client it uses, as the Mount
    Bridge is told, else None. A device the user chose as PiFinder Client or PiFinder host runs its own PiFinder and is never a
    Control host. Kept 10 s: the pages and the mode tile poll."""
    if _pifinder_role_choice in ("client", "host"):
        return None
    if time.time() - _control_host_seen["at"] >= 10.0:
        host = _clock_pifinder_host()
        _control_host_seen.update(at=time.time(), host=None if _clock_is_local(host) else host)
    return _control_host_seen["host"]


_control_host_seen = {"at": 0.0, "host": None}
gsc_sim.PIFINDER_ELSEWHERE = _control_host_pifinder


def _gsc_sim_mount():
    """(mount, error): the mount the sky simulation follows - see gsc_sim.choose_mount(). The Bridge's active mount, else the mount
    remembered for the Bridge, else the one connected mount of the profile, else the Telescope Simulator if it is there."""
    try:
        bridge_active = indi_client.bridge_active_mount()
    except Exception:
        bridge_active = None
    return gsc_sim.choose_mount(bridge_active=bridge_active, remembered=_mb_desired_mount, profile_mounts=_profile_connected_mounts,
                                answers=gsc_sim.indi_device_answers)


def _profile_has_nothing_for_a_bridge() -> bool:
    """True only when it is certain that the running profile has neither a mount nor the Mount Bridge. Found 2026-12-13 (#839):
    a PiFinder host that switched to a profile without a mount got the Bridge started from the remembered mount and then written
    into that profile. Whatever cannot be told for sure (no answer, a driver from another computer, an empty catalog) is False."""
    try:
        profile = webmanager_client.server_status().get("active_profile")
        if not profile or webmanager_client.pifinder_driver_status(profile).get("has_bridge") is not False:
            return False
        if any(not webmanager_client.is_pifinder_remote_spec(spec) for spec in webmanager_client.get_remote_drivers(profile)):
            return False
        others = webmanager_client.other_profile_drivers(profile)
        if not webmanager_client.driver_families():
            return False
    except webmanager_client.WebManagerError:
        return False
    return not any(d.get("is_telescope") for d in others)


def _mount_bridge_readiness_self_heal(status: dict) -> None:
    """One evaluation pass, called every _mount_bridge_readiness_watchdog()
    tick. Checks are ordered per the concept doc's table and this only ever
    acts on the FIRST mismatch found - a driver restart (check 1) makes
    every later check meaningless for this same tick anyway (nothing is
    connected/linked immediately after), and piling up several repairs at
    once makes a failure harder to attribute to any one of them."""
    global _mb_readiness_gave_up, _mb_readiness_consecutive_fails
    global _mb_readiness_follow_mount_consecutive_fails, _mb_readiness_follow_mount_gave_up_target
    global _mb_desired_mount_missing_from_profile_warned

    # Maintenance mode (2026-09-11/12): this Control Center's own driver
    # self-healing is one of the three things maintenance mode stops (see
    # /api/maintenance_mode_toggle's own comment) - found live 2026-09-12
    # that this gate had only ever been added to
    # _pifinder_lx200_auto_reconnect(), not here, which is exactly why
    # disconnecting devices alone didn't stop them from being reconnected:
    # Check 1 below restarts the Mount Bridge driver whenever it isn't
    # running at all, with no maintenance-mode awareness.
    if _maintenance_mode_since is not None:
        return

    # A PiFinder Client has no Mount Bridge, the Control host has the mount. A mount or coupling mode remembered from an
    # earlier role stays stored for the way back, but must not start a Bridge here: found 2026-12-08 on smate-pi5, where the
    # restarted Bridge reached the Control host as a second "PiFinder Mount Bridge".
    if _pifinder_role_choice == "client":
        _mb_readiness_consecutive_fails = 0
        return

    # The PiFinder used from here is a PiFinder host again: the Bridge stays stopped (control_host_guard.py).
    if _host_guard.active():
        _mb_readiness_consecutive_fails = 0
        return

    _adopt_external_off(status)

    if _profile_has_nothing_for_a_bridge():
        _mb_readiness_consecutive_fails = 0
        return

    # --- Check 0: a mount is live-connected but never told to Mount Bridge -
    # Direct feedback (2026-09-19), decision matrix: "wenn ein Mount
    # verknuepft ist dann sowieso -> MB aktivieren oder hinzufuegen - das
    # macht ja sonst in dem Mode gar keinen Sinn", restricted to "wenn das
    # vorher so war" (only heal a regression, never invent config from
    # nothing) - and confirmed live the same day that Check 1 below ALREADY
    # does exactly that restart/reconnect/re-link chain once _mb_desired_mount
    # is set (watched it bring a fully-detached Mount Bridge back on its own
    # within a few ticks). The one gap that chain can't cover on its own:
    # _mb_desired_mount is None - never configured, or cleared by profile
    # churn - even though a real mount is genuinely connected right now.
    # Fixes exactly that gap, minimally: detect a live-connected telescope-
    # family driver (reusing other_profile_drivers()'s own is_telescope
    # classification - the same one status_page.html already uses to
    # auto-select a mount candidate in its UI, not a second invented
    # heuristic) and simply SET _mb_desired_mount to it - Check 1 through 3
    # below then take over exactly as they already do for the manually-
    # configured case, no separate healing logic duplicated here. Skipped
    # for "client" role - structurally never wants Mount Bridge at all (see
    # Check 2.5's own opposite rule below) - and only when nothing is
    # desired yet, so a deliberate "no mount" Host (handheld GoTo Mode)
    # or an already-configured one is never overridden.
    global _mb_desired_mount
    if _pifinder_role_choice != "client" and _mb_desired_mount is None and _mb_desired_coupling_mode is None:
        try:
            active_profile = webmanager_client.server_status().get("active_profile")
        except webmanager_client.WebManagerError:
            active_profile = None
        if active_profile:
            for label in _profile_connected_mounts(active_profile, first_only=True):
                _mb_desired_mount = label
                _save_mount_bridge_desired_state()
                _mb_log(
                    f"Mount Bridge self-heal: '{label}' is live-connected in profile "
                    f"'{active_profile}' with no mount ever configured for Mount Bridge - "
                    "set it as the desired mount so Mount Bridge gets added/started/linked "
                    "automatically."
                )

    # --- Check 1: responsive at all -------------------------------------
    # mount_bridge_status() itself can't distinguish "driver never started"
    # from "driver alive but unresponsive" (issue #238) - both look
    # identical from here (no properties came back in time), and both get
    # the same self-heal (start/restart is a safe no-op-if-already-fine
    # operation either way). Only acts once the user has actually asked for
    # Mount Bridge to do something this session - otherwise a system that
    # simply doesn't use Mount Bridge at all would get "restarted" for no
    # reason on every tick.
    if not status.get("running"):
        if _mb_desired_mount is None and _mb_desired_coupling_mode is None:
            _mb_readiness_consecutive_fails = 0
            return
        _mb_readiness_consecutive_fails += 1
        if _mb_readiness_consecutive_fails < _MB_READINESS_CONSECUTIVE_FAILS_BEFORE_RESTART:
            # See _MB_READINESS_CONSECUTIVE_FAILS_BEFORE_RESTART's own
            # comment - a single slow poll isn't trusted as "actually stuck"
            # yet, the next tick(s) will confirm or clear it.
            return
        now = time.monotonic()
        recent = [t for t in _mb_readiness_restart_times if now - t < _MB_READINESS_RESTART_WINDOW_SEC]
        _mb_readiness_restart_times[:] = recent
        if len(recent) >= _MB_READINESS_MAX_RESTARTS_PER_WINDOW:
            if not _mb_readiness_gave_up:
                _mb_readiness_gave_up = True
                _mb_log(
                    f"Mount Bridge self-heal: gave up after {_MB_READINESS_MAX_RESTARTS_PER_WINDOW} driver "
                    f"restarts within {_MB_READINESS_RESTART_WINDOW_SEC}s - still unresponsive. Not retrying "
                    "again automatically (see issue #238) - a manual look is needed."
                )
            return

        # #372, docs/concepts/mount_bridge_external_hold.md §2.2: a restart
        # mid-guiding-session is actively harmful (drops the mount
        # connection for however long the restart takes, right as guiding
        # depends on it staying still) - skip it while the guiding watchdog
        # currently has EXTERNAL_HOLD engaged. Deliberately does not reset
        # _mb_readiness_consecutive_fails here - if the hold clears while
        # Mount Bridge is still genuinely unresponsive, the next tick picks
        # up exactly where this left off instead of restarting the
        # multi-tick confirmation window from zero.
        if _guiding_hold_active:
            _mb_log("Mount Bridge self-heal: driver unresponsive, but guiding is currently held (#372) - "
                    "skipping restart until guiding stops.")
            return

        def _do_restart():
            try:
                indi_client.restart_mount_bridge_driver()
                _mb_log("Mount Bridge self-heal: driver was unresponsive - restarted it.")
            except OSError as e:
                _mb_log(f"Mount Bridge self-heal: restart attempt failed: {e}")

        if _mb_readiness_retrier.trigger(_do_restart):
            _mb_readiness_restart_times.append(now)
            _mb_readiness_consecutive_fails = 0
        return
    _mb_readiness_gave_up = False
    _mb_readiness_consecutive_fails = 0

    # --- Check 2: connected ----------------------------------------------
    if not status.get("bridge_connected") and _mb_desired_connected is not False:
        # The Bridge refuses to connect without a mount (before 2026-12-05 it crashed), and the re-link below only runs once it is
        # connected: a Bridge without a saved config (a fresh device, found on stellarmate-lk with SMOS 2.5.0) was never connected.
        # So the remembered mount is set first when the Bridge has none.
        link_first = _mb_desired_mount if _mb_desired_mount and not status.get("active_mount") else None

        def _do_connect():
            try:
                if link_first:
                    indi_client.set_mount_bridge_active_devices("PiFinder LX200", link_first)
                    _mb_log(f"Mount Bridge self-heal: no mount set - linked '{link_first}' before connecting.")
                indi_client.connect_device("PiFinder Mount Bridge")
                _mb_log("Mount Bridge self-heal: was disconnected - reconnected.")
            except indi_client.INDIClientError as e:
                _mb_log(f"Mount Bridge self-heal: reconnect attempt failed: {e}")

        _mb_readiness_retrier.trigger(_do_connect)
        return
    if not status.get("bridge_connected"):
        # Either still not connected (self-heal above just fired and needs
        # a tick to land), or the user deliberately disconnected
        # (_mb_desired_connected is False) - either way, checks 3/4/6 below
        # all need a connected Mount Bridge to mean anything and would just
        # fail/no-op against a disconnected one.
        return

    # --- Check 2.5: profile bookkeeping matches live reality -------------
    # See _MB_READINESS_PROFILE_DESYNC_TICKS_BEFORE_HEAL's own comment for
    # the incident this covers. Only reachable once checks 1/2 above already
    # confirmed the driver is genuinely running AND connected - i.e. this
    # never fires against a driver that's actually gone, only against one
    # that's demonstrably fine but the profile's own record disagrees.
    global _mb_readiness_profile_desync_consecutive
    try:
        active_profile = webmanager_client.server_status().get("active_profile")
    except webmanager_client.WebManagerError:
        active_profile = None
    if active_profile:
        try:
            has_bridge = webmanager_client.pifinder_driver_status(active_profile).get("has_bridge")
        except webmanager_client.WebManagerError:
            has_bridge = None
        if has_bridge is False:
            # Found live (2026-09-13), direct feedback: "Der PiFinder Client
            # Status übersteht den Reboot / Reinstall nicht" - a genuine
            # "PiFinder Client" choice means no bridge in the profile is the
            # permanently CORRECT state, not a desync to heal - if a stale/
            # leftover Mount Bridge driver instance from before a reboot or
            # reinstall ever shows up as "connected" again (checks 1/2
            # above only look at whether SOMETHING answers, not which
            # profile it belongs to), this self-heal would otherwise re-add
            # Bridge to the profile and undo the choice entirely (which
            # then also silently clears pifinder_role_choice back to null
            # via _pifinder_service_sync_with_lx200_target()'s own cleanup,
            # since the profile now looks like 'aio' again). The 3-tick
            # debounce above already protects an in-progress switch AWAY
            # from Client; this protects the steady state once Client is
            # actually chosen and stays chosen.
            if _pifinder_role_choice == "client":
                _mb_readiness_profile_desync_consecutive = 0
                return
            _mb_readiness_profile_desync_consecutive += 1
            if _mb_readiness_profile_desync_consecutive >= _MB_READINESS_PROFILE_DESYNC_TICKS_BEFORE_HEAL:
                def _do_resync():
                    try:
                        webmanager_client.set_pifinder_bridge(active_profile, True)
                        _mb_log(
                            "Mount Bridge self-heal: driver is live/connected but profile "
                            f"'{active_profile}' no longer listed it - re-added it there "
                            "(bookkeeping only, did not touch the running driver)."
                        )
                    except webmanager_client.WebManagerError as e:
                        _mb_log(f"Mount Bridge self-heal: re-adding to profile failed: {e}")

                if _mb_readiness_retrier.trigger(_do_resync):
                    _mb_readiness_profile_desync_consecutive = 0
            return
        _mb_readiness_profile_desync_consecutive = 0

    # --- Check 2.75: desired mount actually exists in the active profile -
    # Found live (2026-09-20): _mb_desired_mount can be a leftover from a
    # DIFFERENT, previously active profile (e.g. remembered while "PFSM UTM
    # Simulation" was active, then the user switches to "PFSM Client", which
    # was never meant to have a mount driver at all) - Check 3 below has no
    # way to tell "genuinely disconnected, keep retrying" apart from
    # "doesn't exist in this profile at all, retrying can never succeed",
    # and kept firing indi_client.connect_device(_mb_desired_mount) every
    # tick forever against a device indiserver has never even heard of
    # ("property 'CONNECTION' not currently defined"). Reuses
    # other_profile_drivers() - the same call Check 0 above already uses to
    # find mount candidates - rather than a second, separate device-listing
    # mechanism. Deliberately does NOT clear _mb_desired_mount itself - an
    # explicit choice persists until the user changes it (same principle as
    # pifinder_role_choice's own comment) - just stops retrying a connect
    # that cannot succeed until the profile situation changes, logged once
    # per (profile, mount) combination rather than every 5s tick.
    if _mb_desired_mount and active_profile:
        try:
            other_drivers = {d["label"] for d in webmanager_client.other_profile_drivers(active_profile)}
        except webmanager_client.WebManagerError:
            other_drivers = None
        if other_drivers is not None and _mb_desired_mount not in other_drivers:
            combo = (active_profile, _mb_desired_mount)
            if _mb_desired_mount_missing_from_profile_warned != combo:
                _mb_desired_mount_missing_from_profile_warned = combo
                _mb_log(
                    f"Mount Bridge self-heal: desired mount '{_mb_desired_mount}' isn't in the "
                    f"active profile '{active_profile}' at all - not retrying the connect until "
                    "either the mount is added there or a different mount is chosen."
                )
            return
        _mb_desired_mount_missing_from_profile_warned = None

    # --- Check 3: linked to the desired mount, both devices connected ----
    # Found live (2026-09-16, #385-adjacent investigation): "not_connected"
    # used to be lumped in with "mismatched" and both got the SAME remedy
    # (re-link ACTIVE_DEVICES) - but re-linking only fixes "the wrong device
    # is linked", it's a pure bookkeeping write and does nothing to an
    # already-correctly-linked device that's simply disconnected. Against a
    # disconnected PiFinder LX200 this produced an infinite, harmless-but-
    # noisy "re-linked to '<mount>'" loop every tick, forever, without ever
    # actually reconnecting anything - live-confirmed via `indi_getprop
    # PiFinder LX200.CONNECTION.CONNECT` reading Off throughout. Per the
    # project's own established principle (basic-memory pifinder-stellarmate/
    # 00153, "gegen tatsächliche Zustandsbestätigung, nicht Zeitpuffer"): the
    # fix here is not a guessed wait/timeout - it's applying the RIGHT
    # truthful action (a real connect_device() call) for the failure this
    # tick's live status actually shows, then letting this same function's
    # own next 5s tick re-read the live CONNECTION state and judge the truth
    # of whether that worked - no invented pause, no assumed success.
    if _mb_desired_mount:
        mismatched = status.get("active_mount") != _mb_desired_mount
        if mismatched:
            def _do_link():
                try:
                    indi_client.set_mount_bridge_active_devices("PiFinder LX200", _mb_desired_mount)
                    _mb_log(f"Mount Bridge self-heal: re-linked to '{_mb_desired_mount}'.")
                except indi_client.INDIClientError as e:
                    _mb_log(f"Mount Bridge self-heal: re-link attempt failed: {e}")

            _mb_readiness_retrier.trigger(_do_link)
            return
        if status.get("pifinder_connected") is not True:
            def _do_connect_pifinder():
                try:
                    indi_client.connect_device("PiFinder LX200")
                    _mb_log(
                        "Mount Bridge self-heal: PiFinder LX200 is correctly linked but wasn't "
                        "connected - sent connect (next tick confirms whether it actually came up)."
                    )
                except indi_client.INDIClientError as e:
                    _mb_log(f"Mount Bridge self-heal: PiFinder LX200 connect attempt failed: {e}")

            _mb_readiness_retrier.trigger(_do_connect_pifinder)
            return
        if status.get("mount_connected") is not True:
            def _do_connect_mount():
                try:
                    indi_client.connect_device(_mb_desired_mount)
                    _mb_log(
                        f"Mount Bridge self-heal: '{_mb_desired_mount}' is correctly linked but wasn't "
                        "connected - sent connect (next tick confirms whether it actually came up)."
                    )
                except indi_client.INDIClientError as e:
                    _mb_log(f"Mount Bridge self-heal: '{_mb_desired_mount}' connect attempt failed: {e}")

            _mb_readiness_retrier.trigger(_do_connect_mount)
            return

    # --- Check 3.5: the Bridge is bound to its devices and actually working ---
    if _mb_desired_mount and _mb_desired_coupling_mode not in (None, "MODE_OFF"):
        try:
            binding = indi_client.bridge_binding_state()
        except indi_client.INDIClientError:
            binding = None
        if binding is None:
            _bridge_binding.reset()
        elif _bridge_binding.may_heal(binding, time.monotonic()):
            if _guiding_hold_active:
                return
            def _do_rebind():
                try:
                    indi_client.disconnect_device("PiFinder Mount Bridge")
                    time.sleep(2.0)
                    indi_client.connect_device("PiFinder Mount Bridge")
                    _mb_log("Mount Bridge self-heal: the Bridge was connected but never bound to its mount and PiFinder "
                            "(it published nothing) - cycled its connection.")
                except indi_client.INDIClientError as e:
                    _mb_log(f"Mount Bridge self-heal: cycling the Bridge's connection failed: {e}")

            if _mb_readiness_retrier.trigger(_do_rebind):
                _bridge_binding.healed(time.monotonic())
            return

    # --- Check 4: coupling mode matches what was last actually chosen ----
    # Never over an Off, nor over what somebody chose after one: see _adopt_external_off().
    if _mb_desired_coupling_mode == "MODE_OFF":
        pass
    elif _mb_desired_coupling_mode:
        if status.get("coupling_mode") not in (_mb_desired_coupling_mode, "MODE_OFF"):
            def _do_coupling():
                try:
                    indi_client.set_coupling_mode(
                        _mb_desired_coupling_mode,
                        drift_threshold=_mb_desired_coupling_threshold,
                        correction_action=_mb_desired_coupling_action,
                    )
                    _mb_log(f"Mount Bridge self-heal: re-applied coupling mode {_mb_desired_coupling_mode}.")
                except indi_client.INDIClientError as e:
                    _mb_log(f"Mount Bridge self-heal: re-apply coupling mode failed: {e}")

            _mb_readiness_retrier.trigger(_do_coupling)
            return
    elif status.get("coupling_mode") is None:
        # Nothing was ever chosen and the driver reports no mode: Verify/Alert only (2026-09-13: a device on which nobody had
        # clicked a preset had no default on either side). A reported Off is somebody's choice and is left alone.
        def _do_default_coupling():
            global _mb_desired_coupling_mode, _mb_desired_coupling_threshold
            try:
                indi_client.set_coupling_mode("MODE_VERIFY_ALERT")
                _mb_desired_coupling_mode = "MODE_VERIFY_ALERT"
                _mb_desired_coupling_threshold = indi_client.DRIFT_THRESHOLD_DEFAULT
                _save_mount_bridge_desired_state()
                _mb_log(
                    "Mount Bridge self-heal: no Coupling mode had ever been chosen via this GUI and "
                    "the driver reported none - defaulted to Verify/Alert only."
                )
            except indi_client.INDIClientError as e:
                _mb_log(f"Mount Bridge self-heal: default-coupling attempt failed: {e}")

        _mb_readiness_retrier.trigger(_do_default_coupling)
        return

    # --- Check 6: PiFinder Simulator's mount-follow (PR #239) stays in
    # lockstep with whichever mount is actually linked - no manual
    # configuration should ever be needed for this.
    #
    # Originally gated on the Truth Injector actively targeting "PiFinder
    # Simulator" (Full Simulation testing only) - broadened 2026-09-18
    # (direct feedback, found live on real hardware under a real sky):
    # FOLLOW_MOUNT_DEVICE is only ever set here, so a device that was
    # pointed at "Telescope Simulator" during an earlier Full Simulation
    # session stayed stuck there forever afterward, including once Real
    # Hardware took over with a real mount linked - nothing surfaced this
    # anywhere (the Setup checklist's own Mount step only checks the Bridge's
    # ACTIVE_MOUNT, a completely different property on a completely
    # different device), so the mismatch was only found by directly querying
    # "PiFinder Simulator"'s own FOLLOW_MOUNT_DEVICE via indi_getprop. Kept
    # in sync with the linked mount now, in every mode, since a correct
    # position is strictly better than a stale leftover one regardless of
    # whether anything is actively reading it.
    #
    # Skipped if Shadow Sync is enabled and targets the same device (default
    # target is also "PiFinder Simulator", see handleShadowSync() in
    # pifinder_mount_bridge.cpp) - that mechanism mirrors PiFinder's OWN
    # position onto the shadow device from the C++ driver side, independent
    # of this Python-side watchdog; both trying to own the same device's
    # position at once would just have them fight each other every tick.
    active_mount = status.get("active_mount")
    shadow_enabled, shadow_device = False, ""
    if active_mount:
        try:
            shadow_enabled, shadow_device = indi_client.get_shadow_sync_state()
        except indi_client.INDIClientError:
            pass
    if active_mount and not (shadow_enabled and shadow_device == "PiFinder Simulator"):
        target = active_mount
        try:
            current = indi_client.get_pifinder_simulator_follow_mount()
        except indi_client.INDIClientError:
            current = None
        if current is not None and current != target:
            if target != _mb_readiness_follow_mount_gave_up_target:
                # Either the first mismatch ever seen, or the desired mount
                # changed since we last gave up on a *different* one -
                # either way this is a fresh situation, retry it properly.
                _mb_readiness_follow_mount_gave_up_target = None
                _mb_readiness_follow_mount_consecutive_fails = 0
            _mb_readiness_follow_mount_consecutive_fails += 1
            if _mb_readiness_follow_mount_consecutive_fails >= _MB_READINESS_FOLLOW_MOUNT_FAILS_BEFORE_WARNING:
                if _mb_readiness_follow_mount_gave_up_target != target:
                    _mb_readiness_follow_mount_gave_up_target = target
                    _mb_log(
                        "Mount Bridge self-heal: PiFinder Simulator still won't follow "
                        f"'{target}' after {_MB_READINESS_FOLLOW_MOUNT_FAILS_BEFORE_WARNING} attempts - "
                        "FOLLOW_MOUNT_DEVICE may be missing on this driver build (rebuild via "
                        "bin/build_indi_simulator.sh). Not retrying again automatically for this mount."
                    )
                return

            def _do_follow():
                try:
                    indi_client.set_pifinder_simulator_follow_mount(target)
                    _mb_log(f"Mount Bridge self-heal: set PiFinder Simulator to follow '{target}'.")
                except indi_client.INDIClientError as e:
                    _mb_log(f"Mount Bridge self-heal: setting follow-mount failed: {e}")

            _mb_readiness_retrier.trigger(_do_follow)
            return
        _mb_readiness_follow_mount_consecutive_fails = 0
        _mb_readiness_follow_mount_gave_up_target = None


_CLOCK_ONSTEP_CACHE_SEC = 300.0   # a controller's network port is not for constant knocking
_clock_onstep_cache = (None, 0.0, None)  # (address, read at (monotonic), (clock minus Pi in seconds, location) or None)
_clock_lock = threading.Lock()


def _clock_onstep_address(props: dict):
    """(host, driver port) of an OnStep the mount driver reaches over the network, else None."""
    if "lx200_OnStep" not in str(props.get("DRIVER_INFO", {}).get("elements", {}).get("DRIVER_EXEC", "")):
        return None
    if props.get("CONNECTION_MODE", {}).get("elements", {}).get("CONNECTION_TCP") != "On":
        return None
    address = props.get("DEVICE_ADDRESS", {}).get("elements", {})
    try:
        return (address["ADDRESS"], int(address["PORT"])) if address.get("ADDRESS") else None
    except (KeyError, ValueError):
        return None


def _clock_onstep_read(address, fresh: bool):
    """The controller's own clock and site, cached. The cache keeps the difference to the Pi's clock, not the time itself."""
    global _clock_onstep_cache
    key, read_at, value = _clock_onstep_cache
    if fresh or key != address or time.monotonic() - read_at > _CLOCK_ONSTEP_CACHE_SEC:
        reading = clock_status.read_onstep(*address)
        value = None
        if reading:
            value = ((reading["utc"] - datetime.datetime.now(datetime.timezone.utc)).total_seconds(), reading["location"])
        _clock_onstep_cache = (address, time.monotonic(), value)
    if value is None:
        return None
    return {"utc": datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=value[0]), "location": value[1]}


_CLOCK_PROPERTIES = {"DRIVER_INFO", "TIME_UTC", "GEOGRAPHIC_COORD", "EQUATORIAL_EOD_COORD"}


def _clock_mount_properties():
    """(mount name, its INDI properties) or (None, {}). A tracking mount never falls silent, so the read ends as soon as the
    needed properties are there; only an OnStep is read completely (its address and alignment state)."""
    try:
        name = indi_client.active_mount_name()
        if not name:
            return None, {}
        def read(**kwargs):
            return indi_client.get_properties(device=name, timeout=indi_client.TIMEOUT_BACKGROUND_POLL, **kwargs).get(name, {})
        props = read(stop_after=_CLOCK_PROPERTIES)
        if "lx200_OnStep" in str(props.get("DRIVER_INFO", {}).get("elements", {}).get("DRIVER_EXEC", "")):
            props = read()
        return name, props
    except indi_client.INDIClientError:
        return None, {}


def _clock_mount_inputs(fresh: bool):
    name, props = _clock_mount_properties()
    if not name or not props:
        return None
    clock = props.get("TIME_UTC", {}).get("elements", {})
    place = props.get("GEOGRAPHIC_COORD", {}).get("elements", {})
    value = clock_status.parse_utc(clock.get("UTC"))
    clock_status.observations.observe(name, value, datetime.datetime.now(datetime.timezone.utc), time.monotonic())
    address = _clock_onstep_address(props)
    return {"device": name, "time_utc": value, "offset": clock_status.number(clock.get("OFFSET")),
            "location": clock_status.location(place.get("LAT"), place.get("LONG")),
            "seen_utc": clock_status.observations.seen_at(name, value),
            "real": _clock_onstep_read(address, fresh) if address else None}


def _clock_is_local(host: str) -> bool:
    """Whether `host` is this computer (only a local address can be bound to)."""
    if host in ("", "localhost"):
        return True
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((socket.gethostbyname(host), 0))
        return True
    except OSError:
        return False


def _clock_pifinder_host() -> str:
    """The computer PiFinder runs on, as the Mount Bridge is told (a Control host: the PiFinder client's address)."""
    try:
        settings = indi_client.get_properties(device="PiFinder Mount Bridge", timeout=indi_client.TIMEOUT_BACKGROUND_POLL,
                                              stop_after={"BRIDGE_SETTINGS"})
        host = settings.get("PiFinder Mount Bridge", {}).get("BRIDGE_SETTINGS", {}).get("elements", {}).get(
            "PIFINDER_HTTP_HOST")
    except indi_client.INDIClientError:
        host = None
    if not host and _last_known_lx200_remote:   # no Mount Bridge: where "PiFinder LX200" last pointed
        host = _last_known_lx200_remote.rsplit(":", 1)[0]
    return host if host and _valid_pifinder_host(host) else "127.0.0.1"


def _clock_pifinder_inputs(host: str, auth_header: str | None = None):
    remote = not _clock_is_local(host)
    status = None
    if remote and _control_host_pifinder():
        # #834 step 7: on a Control Host the PiFinder Client says itself where its PiFinder answers (8080, 80 or Fake Mode 8081).
        answer, problem, _ = _cc_proxy_post(host, control_host_link.PREFIX + "status", auth_header, timeout=12)
        if problem is None and answer and answer.get("reachable"):
            status = {"location": {"lat": answer["location"]["lat"], "lon": answer["location"]["lon"], "lock": answer["location"]["lock"]},
                      "datetime": {"utc": answer.get("utc")}}
    if status is None:   # PiFinder Host, Client alone, or a client that does not know "status" yet: as before
        status = _pifinder_status_snapshot(ports=("8080", "80"), host=host)
    if not status:
        return {"location": None, "utc": None, "host": host} if remote else None
    place = status.get("location") or {}
    return {"location": clock_status.location(place.get("lat"), place.get("lon")) if place.get("lock") else None,
            "utc": clock_status.parse_utc((status.get("datetime") or {}).get("utc")), "host": host if remote else None}


def _clock_check(recheck: bool, auth_header: str | None = None, local_only: bool = False) -> dict:
    """local_only: asked by another Control Center about this computer - no further computer is asked (no circles)."""
    host = "127.0.0.1" if local_only else _clock_pifinder_host()
    peer = None
    if not local_only and not _clock_is_local(host):
        peer = clock_status.parse_peer(host, _cc_proxy_get(host, "/api/clock_status?local=1", auth_header, timeout=8))
    inputs = {"mount": _clock_mount_inputs(recheck), "pifinder": _clock_pifinder_inputs(host, auth_header),
              "kstars": clock_status.read_kstars(), "ntp": clock_status.ntp_synchronized(),
              "pi_offset": clock_status.pi_offset_hours(), "peer": peer}
    inputs["now"] = datetime.datetime.now(datetime.timezone.utc)
    with _clock_lock:  # the HTTP server is threaded; the debounce state is shared
        result = clock_status.evaluate(inputs, time.monotonic(), immediately=recheck)
    result["timezone"] = clock_status.timezone_name()
    return result


def _clock_pointing(props: dict):
    """(RA hours, Dec degrees) the mount reports, None when that is no position."""
    elements = props.get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
    ra, dec = clock_status.number(elements.get("RA")), clock_status.number(elements.get("DEC"))
    return None if ra is None or dec is None else (ra, dec)


def _separation_arcmin(a, b) -> float:
    return clock_status.distance_km((a[1], a[0] * 15.0), (b[1], b[0] * 15.0)) / 12742.0 * 2 * 3437.75


def _clock_fix_mount() -> dict:
    """KStars' location and time to the mount, step by step, each step verified. Nothing is sent when a precondition fails."""
    steps = []

    def step(ok, text):
        steps.append({"ok": bool(ok), "text": text})
        return ok

    def done():
        return {"success": bool(steps) and all(s["ok"] for s in steps), "steps": steps}

    kstars = clock_status.read_kstars()
    if not step(kstars and kstars.get("location"), "KStars on this Pi gives its location" if kstars and kstars.get("location")
                else "KStars on this Pi does not answer - nothing was sent"):
        return done()
    if kstars.get("realtime") is False:
        step(False, "KStars runs a simulated time. Switch it to real time first - nothing was sent")
        return done()
    name, props = _clock_mount_properties()
    if not step(name and props, "mount: %s" % name if name and props else "no mount answers - nothing was sent"):
        return done()
    if props.get("EQUATORIAL_EOD_COORD", {}).get("state") == "Busy":
        step(False, "the mount is slewing - nothing was sent")
        return done()
    align = props.get("Align Process", {}).get("elements", {})
    if str(align.get("6", "0")).isdigit() and str(align.get("7", "0")).isdigit() and 0 < int(align.get("6", 0)) <= int(align.get("7", 0)):
        step(False, "an alignment is running on the controller - nothing was sent")
        return done()
    latitude, longitude = kstars["location"]
    elevation = kstars.get("elevation") or clock_status.number(
        props.get("GEOGRAPHIC_COORD", {}).get("elements", {}).get("ELEV")) or 0.0
    offset = kstars["offset"] if kstars.get("offset") is not None else clock_status.pi_offset_hours()
    pointed = _clock_pointing(props)
    sent = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    try:
        indi_client.set_number(name, "GEOGRAPHIC_COORD", {"LAT": latitude, "LONG": longitude % 360.0, "ELEV": elevation})
        indi_client.set_text(name, "TIME_UTC", {"UTC": sent.strftime("%Y-%m-%dT%H:%M:%S"), "OFFSET": "%.2f" % offset})
    except indi_client.INDIClientError as e:
        step(False, "could not send to the mount: %s" % e)
        return done()
    step(True, "sent: %.4f, %.4f and %s UTC (offset %+.2f h)" % (latitude, longitude, sent.strftime("%H:%M:%S"), offset))
    time.sleep(4)
    name, props = _clock_mount_properties()
    place = props.get("GEOGRAPHIC_COORD", {})
    got = clock_status.location(place.get("elements", {}).get("LAT"), place.get("elements", {}).get("LONG"))
    step(got and place.get("state") != "Alert" and clock_status.distance_km(got, (latitude, longitude)) <= 1.0,
         "the mount reports the new location" if got and place.get("state") != "Alert" and
         clock_status.distance_km(got, (latitude, longitude)) <= 1.0 else "the mount does not report the new location")
    clock = props.get("TIME_UTC", {})
    value = clock_status.parse_utc(clock.get("elements", {}).get("UTC"))
    taken = bool(value and clock.get("state") != "Alert" and abs((value - sent).total_seconds()) <= 30)
    step(taken, "the mount driver took the time" if taken else "the mount driver did not take the time")
    if taken:
        clock_status.observations.set_now(name, value, datetime.datetime.now(datetime.timezone.utc), time.monotonic())
    # A mount's pointing model rests on its time and place: say what the change did to the position it reports.
    now_pointed = _clock_pointing(props)
    if not now_pointed:
        step(False, "the mount no longer reports a position - clear its alignment points or restart its driver")
    elif pointed:
        moved = _separation_arcmin(pointed, now_pointed)
        step(True, "the mount still reports a position%s" % (
            ", %.0f' from before - sync or align it again" % moved if moved > 5 else ""))
    address = _clock_onstep_address(props)
    if address:
        real = _clock_onstep_read(address, True)
        if not real:
            step(False, "the controller's own clock could not be read back")
        else:
            seconds = (real["utc"] - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
            step(abs(seconds) <= clock_status.REAL_CLOCK_THRESHOLD_SEC,
                 "the controller's own clock differs by %.0f s from the Pi's" % abs(seconds))
            if real.get("location"):
                km = clock_status.distance_km(real["location"], (latitude, longitude))
                step(km <= clock_status.ONSTEP_LOCATION_THRESHOLD_KM, "the controller's stored site is %.1f km from KStars'" % km)
    return done()


def _clock_fix_client(auth_header: str | None = None) -> dict:
    """Control Host: puts the KStars of the PiFinder Client at the location of this computer's KStars (#834, step 5). Each step
    is told to the user; nothing is sent when a precondition fails. Same shape as _clock_fix_mount()."""
    steps = []

    def step(ok, text):
        steps.append({"ok": bool(ok), "text": text})
        return ok

    def done():
        return {"success": bool(steps) and all(s["ok"] for s in steps), "steps": steps}

    host = _control_host_pifinder()
    if not step(host, "this computer uses a PiFinder Client" if host else "this computer is not a Control Host - nothing was sent"):
        return done()
    kstars = clock_status.read_kstars()
    if not step(kstars and kstars.get("location"), "KStars on this computer gives its location" if kstars and kstars.get("location")
                else "KStars on this computer does not answer - nothing was sent"):
        return done()
    latitude, longitude = kstars["location"]
    answer, problem, message = _cc_proxy_post(host, control_host_link.PREFIX + "kstars_location", auth_header, {
        "latitude": latitude, "longitude": longitude, "elevation": kstars.get("elevation") or 0.0, "tz0": kstars.get("tz0")}, timeout=20)
    if not step(problem is None, "the PiFinder Client (%s) took the location %.4f, %.4f from KStars" % (host, latitude, longitude)
                if problem is None else control_host_link.describe(problem, host, message)):
        return done()
    got = (answer or {}).get("location")
    step(bool(got), "KStars on the PiFinder Client reports %.4f, %.4f" % tuple(got) if got else "KStars on the PiFinder Client reports no location")
    return done()


def _clock_observer(interval=20):
    """Looks at the mount's TIME_UTC often enough to see when it is set (see clock_status.TimeObservations)."""
    while True:
        name, props = _clock_mount_properties()
        if name and props:
            value = clock_status.parse_utc(props.get("TIME_UTC", {}).get("elements", {}).get("UTC"))
            clock_status.observations.observe(name, value, datetime.datetime.now(datetime.timezone.utc), time.monotonic())
        time.sleep(interval)


def _gsc_sim_restore_watchdog(interval=15):
    """The GSC simulation stays the way it was last chosen: after an update (PiFinder restarted, Test Mode off, test picture put back),
    a crash or a reboot it is brought back without anybody opening the page. See gsc_sim.restore()."""
    last = None
    while True:
        time.sleep(interval)
        try:
            what = gsc_sim.restore(indi=indi_client, active_mount=lambda: _gsc_sim_mount()[0])
        except Exception as e:  # never let this thread die
            what = "error: %s" % e
        if what != last and what not in ("none", "healthy"):
            _mb_log("GSC simulation self-heal: %s" % what)
        last = what


def _mount_bridge_readiness_watchdog(interval=5):
    """Runs the readiness loop and restarts it after any unexpected error: this thread is the only self-heal for Mount Bridge, so
    it must never die (2026-12-05, stellarmate-lk: a ConnectionResetError during a profile restart ended it, and the Bridge then
    stayed disconnected until the Control Center was restarted)."""
    while True:
        try:
            _mount_bridge_readiness_loop(interval)
        except Exception as e:  # never let this thread die
            _mb_log(f"Mount Bridge readiness watchdog: unexpected error, restarting the loop: {e!r}")
            time.sleep(interval)


def _mount_bridge_readiness_loop(interval=5):
    """Same shape/cadence as _truth_injector_watchdog() above, extended to
    cover Mount Bridge itself - see docs/concepts/
    mount_bridge_readiness_and_self_healing.md for the full design and
    per-check rationale. Deliberately checks only ONE thing wrong per tick
    (see _mount_bridge_readiness_self_heal()'s own comment) and lets the
    next tick discover whatever still doesn't match, rather than trying to
    fix everything in one pass."""
    global _mb_readiness_query_was_slow
    while True:
        time.sleep(interval)
        # Diagnostic timing (2026-09-11, issue #385): this call already
        # happens every tick regardless - just measuring how long it took
        # costs nothing extra (no new connection, no added load, unlike a
        # separate dedicated probe loop would). Live-caught this same day:
        # the driver process itself stays perfectly healthy throughout
        # (confirmed via /proc/<pid>/status sampling) while indiserver
        # itself goes silent to every client - including a totally
        # unrelated ad-hoc test connection - for ~28s roughly every ~5min,
        # discovered only by someone happening to be watching with a
        # hand-rolled timing script at the right moment. Logging it here
        # permanently means the NEXT occurrence (in this VM, on a Pi5, or
        # in the field) leaves this evidence on its own, for anyone to find
        # later - no one has to be actively investigating when it happens.
        # Threshold chosen well under TIMEOUT_BACKGROUND_POLL (7s) so a
        # genuinely slow-but-fine poll doesn't spam this, but well above
        # the sub-100ms this call normally takes over loopback.
        _tick_start = time.monotonic()
        status = None
        try:
            status = indi_client.mount_bridge_status(
                timeout=indi_client.TIMEOUT_BACKGROUND_POLL,
                device_timeout=indi_client.DEVICE_TIMEOUT_BACKGROUND_POLL,
            )
        except indi_client.INDIClientError as e:
            _elapsed = time.monotonic() - _tick_start
            if _elapsed > 1.0:
                if not _mb_readiness_query_was_slow:
                    _mb_readiness_query_was_slow = True
                    _mb_log(
                        f"Mount Bridge readiness watchdog: indiserver query itself took {_elapsed:.1f}s "
                        f"then failed ({e}) - see issue #385, this points at indiserver itself, not "
                        "necessarily the Mount Bridge driver."
                    )
            else:
                _mb_readiness_query_was_slow = False
            # No response at all from indiserver itself (not just Mount
            # Bridge) - status stays None below, which correctly skips the
            # two checks that actually need it (the driver self-heal and
            # the sim-mismatch check), but must NOT skip
            # _pifinder_service_sync_with_lx200_target() further down -
            # found live (2026-09-13): this used to `continue` straight
            # past it, so on a Control host where indiserver/the Web
            # Manager profile isn't even up yet (right after a reboot -
            # the exact gap PR #438's cache fallback was built to close),
            # the stray-pifinder.service check never ran AT ALL, not even
            # via its own cache fallback - it needs no live indiserver
            # connection of its own to work (it reads the Web Manager
            # directly, or its own persisted cache), so it has no business
            # being skipped just because THIS unrelated query failed.
        else:
            _elapsed = time.monotonic() - _tick_start
            if _elapsed > 1.0:
                if not _mb_readiness_query_was_slow:
                    _mb_readiness_query_was_slow = True
                    _mb_log(
                        f"Mount Bridge readiness watchdog: indiserver query took {_elapsed:.1f}s "
                        f"(normally well under 0.1s) - see issue #385."
                    )
            else:
                if _mb_readiness_query_was_slow:
                    _mb_log(
                        f"Mount Bridge readiness watchdog: indiserver query back to normal "
                        f"({_elapsed:.2f}s)."
                    )
                _mb_readiness_query_was_slow = False
        if status is not None:
            try:
                _mount_bridge_readiness_self_heal(status)
            except Exception as e:  # a watchdog thread must never die silently
                _mb_log(f"Mount Bridge readiness watchdog raised unexpectedly: {e}")
        try:
            _pifinder_service_sync_with_lx200_target()
        except Exception as e:  # same reasoning - must never kill this thread
            _mb_log(f"pifinder.service/LX200-target sync raised unexpectedly: {e}")
        try:
            _autostart_cold_profile()
        except Exception as e:  # same reasoning - must never kill this thread
            _mb_log(f"Cold Web Manager profile auto-start raised unexpectedly: {e}")
        # See _sim_mismatch_ever_resolved's own comment - same <10' threshold
        # as the frontend's own liveDriftConfirmsRelated (PR #395), just
        # persisted permanently instead of only for the current page/process.
        # Needs a real `status` (indiserver reachable) to have a drift value
        # to check at all.
        global _sim_mismatch_ever_resolved
        if status is not None and not _sim_mismatch_ever_resolved:
            drift = status.get("drift_arcmin")
            if isinstance(drift, (int, float)) and drift < 10:
                _sim_mismatch_ever_resolved = True
                _save_mount_bridge_desired_state()
                _mb_log("Sim-mismatch warning resolved for good this install (drift confirmed small) - won't show again.")


def _run_hardware_test():
    """Runs all three checks in sequence and stores the combined result.
    Camera/IMU/GPS are deliberately sequential, not parallel: the camera
    test's PiFinder-is-running branch and the GPS snapshot both hit the same
    /api/status endpoint, and running I2C/camera probes concurrently would
    only make failures harder to attribute to one subsystem."""
    # try/finally is load-bearing, not defensive style: found live 2026-08-01
    # that without it, an uncaught exception from any of the three checks
    # below (plausible whenever the device is between installs - ~/PiFinder
    # missing, no venv, etc.) leaves _hwtest_running stuck True forever, in a
    # daemon thread that just dies silently - permanently locking out every
    # other mutex-guarded action (Reset/Uninstall/Reinstall/mode switch/...)
    # until the whole service is restarted, and the startup auto-run (see
    # _startup_hardware_test() below) can then hit the exact same failure
    # again on the very next start.
    global _hwtest_running, _hwtest_result, _hwtest_started_at
    with _lock:
        _hwtest_lines.clear()
        _hwtest_result = {"camera": None, "imu": None, "gps": None}
        _hwtest_started_at = time.monotonic()
    try:
        _hwtest_log("=== Test Hardware: starting Camera / IMU / GPS checks ===")
        camera_result = _camera_functional_test(_hwtest_log)
        imu_result = _imu_functional_test(_hwtest_log)
        gps_location = _gps_status_snapshot(_hwtest_log)
        _hwtest_log("=== Test Hardware: done ===")
        with _lock:
            _hwtest_result = {"camera": camera_result, "imu": imu_result, "gps": gps_location}
    except Exception as e:
        _hwtest_log(f"=== Test Hardware: internal error - {e} ===")
    finally:
        with _lock:
            _hwtest_running = False


def _startup_hardware_test(timeout=120, interval=2, extended_retry_interval=15):
    """Runs at Control Center startup (see main()). pifinder-control-center.
    service has no ordering dependency on pifinder.service (deliberately -
    the Control Center must be able to start standalone, e.g. before PiFinder
    is even installed) - the two race independently at boot. Running the
    test immediately then reliably lost that race: PiFinder's own web server
    typically isn't up for several seconds after its service starts, so the
    very first startup test kept reporting a stale "PiFinder API
    unreachable" Camera/GPS result that then sat there until someone
    clicked the button by hand (live-reproduced across two reboots - see
    basic-memory pifinder-stellarmate/00048). Poll for PiFinder to answer
    first, then run the real test - if it never comes up within `timeout`,
    run anyway (accurately reports "not running" rather than waiting forever).

    Found live (2026-08-09, #188) after a full Pi reboot (not just a Control
    Center restart): PiFinder can take noticeably longer than this initial
    `timeout` to become reachable, competing with everything else the whole
    system is starting at once (X11, KStars, indiserver, ...) - the original
    design's own tradeoff ("run anyway, accurately reports not-running") then
    left a stale "PiFinder API unreachable" result sitting there with nothing
    to self-correct it once PiFinder actually did come up moments later,
    same symptom as before the 00048 fix just with a longer boot this time.
    Self-heals now: if the first attempt still couldn't reach PiFinder, keep
    quietly re-running the test every extended_retry_interval seconds,
    indefinitely, stopping as soon as PiFinder answers - each check is cheap
    (one HTTP call plus, once reachable, the same lightweight camera/imu/gps
    checks the button itself triggers) and this loop's whole purpose is
    stopping itself the moment it succeeds, so there's no real cost to not
    giving up after some arbitrary window - the alternative (silently
    staying stale forever after a slow-but-real boot) is worse than a few
    more harmless checks."""
    # Found live 2026-09-04 on stellarmate-utm: on a device with no
    # ~/PiFinder at all yet (never installed, between Uninstall and the next
    # install, or a setup run that died before reaching "Configuring
    # hardware & services" - never installing pifinder.service at all), this
    # poll loop burned its full `timeout` (2 minutes) every single time
    # before falling through to the fast "not running" result. Neither case
    # can ever make PiFinder answer, so waiting for it isn't "give it a
    # moment to boot", it's a guaranteed, pointless full-timeout stall.
    #
    # Checking the systemd unit's own existence (not just the checkout
    # directory) is the sharper signal a partially-failed install needs:
    # ~/PiFinder can exist (cloned, patched) while the run still died before
    # ever installing pifinder.service - directory presence alone would have
    # kept waiting the full timeout in exactly that case too.
    #
    # Deliberately NOT also bailing early on _real_service_failed() inside
    # the loop below: pifinder.service runs with Restart=on-failure (the
    # PWM-sysfs boot race fix, see 00087) - a "failed" reading can be
    # transient, self-healing moments later via systemd's own restart, and
    # bailing on the first sighting of it would abandon a real recovery in
    # progress. The unit-existence check above is a safe, permanent "can
    # this ever come up" signal; mid-flight ActiveState readings are not.
    if PIFINDER_DIR.exists() and PIFINDER_SERVICE_UNIT.exists():
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if _pifinder_status_snapshot(ports=("80", "8080")) is not None or _fake_mode_up():
                break
            time.sleep(interval)
    _run_hardware_test()

    while True:
        with _lock:
            still_unreachable = _hwtest_result.get("gps") is None
        if not still_unreachable:
            break
        time.sleep(extended_retry_interval)
        if _pifinder_status_snapshot(ports=("80", "8080")) is None and not _fake_mode_up():
            continue  # still not reachable - no point re-running the test yet
        _run_hardware_test()


def _host_guard_bridge_host():
    """The address the running Mount Bridge reads PiFinder from, or None. Only what it really uses, no remembered address."""
    if not indi_client.mount_bridge_running():
        return None
    try:
        settings = indi_client.get_properties(device="PiFinder Mount Bridge", timeout=indi_client.TIMEOUT_BACKGROUND_POLL,
                                              stop_after={"BRIDGE_SETTINGS"})
    except indi_client.INDIClientError:
        return None
    host = settings.get("PiFinder Mount Bridge", {}).get("BRIDGE_SETTINGS", {}).get("elements", {}).get("PIFINDER_HTTP_HOST")
    return host if host and _valid_pifinder_host(host) else None


def _host_guard_peer_role(host: str):
    """"host", "client" or None, as the Control Center on `host` says; None also when it cannot be reached."""
    answer = _cc_proxy_get(host, "/api/pifinder_mode", _host_guard_auth, timeout=3)
    return answer.get("pifinder_role_choice") if isinstance(answer, dict) else None


def _host_guard_ekos_connect():
    try:
        _ekos_qdbus("org.kde.kstars.Ekos.connectDevices")
    except (OSError, subprocess.TimeoutExpired) as e:
        _mb_log(f"Ekos could not be asked to connect again: {e}")


# The login of the page, for asking the other Control Center (same password on both, as _cc_proxy_get() assumes).
_host_guard_auth = None
_host_guard = control_host_guard.Guard(
    role_choice=lambda: _pifinder_role_choice, bridge_host=_host_guard_bridge_host, peer_role=_host_guard_peer_role,
    bridge_fifo=indi_client.mount_bridge_fifo_path, bridge_running=indi_client.mount_bridge_running,
    ekos_connected=lambda: _ekos_indi_status().get("connected") is True, ekos_connect=_host_guard_ekos_connect,
    save=lambda: _save_mount_bridge_desired_state(), log=lambda line: _mb_log(line))


def _host_guard_watchdog(interval=5):
    while True:
        time.sleep(interval)
        try:
            _host_guard.tick()
        except Exception as e:  # a watchdog thread must never die silently
            _mb_log(f"Control host guard raised unexpectedly: {e!r}")


def _add_client_position(drift: dict) -> dict:
    """Control host: fills in the PiFinder position from the PiFinder Client's indiserver when the local one gives none."""
    sky = drift.get("sky")
    if sky and sky.get("pifinder"):
        return drift
    host = None if _host_guard.active() else _control_host_pifinder()
    if not host:
        return drift
    try:
        client_sky = indi_client.sky_panel_without_bridge(host=host, timeout=indi_client.TIMEOUT_FAST_POLL)
    except indi_client.INDIClientError:
        return drift
    merged = indi_client.sky_with_client_position(sky, client_sky)
    return drift if merged is sky else dict(drift, sky=merged)


def _indiservers_to_watch():
    """This computer's indiserver, and on a Control host also the one on the PiFinder client."""
    servers = [("local", "127.0.0.1", 7624)]
    host = _control_host_pifinder()
    if host:
        servers.append(("pifinder", host, 7624))
    return servers


_indiservers = indiserver_health.Monitor(_indiservers_to_watch, lambda line: _mb_log(line))


def _indiserver_health_watchdog(interval=15):
    while True:
        time.sleep(interval)
        try:
            _indiservers.check()
        except Exception as e:  # a watchdog thread must never die silently
            _mb_log(f"indiserver check raised unexpectedly: {e!r}")


_ekos_heal = link_heal.EkosHeal()
_remote_heal = link_heal.RemoteHeal()


def _indiserver_ended_itself(log="/tmp/indiserver.log") -> bool:
    """True while the last thing the indiserver on 7624 wrote is its farewell: it exited on its own (#891). The Web Manager
    empties the file at the next start; a stop from outside kills the server without that line."""
    try:
        with open(log, "rb") as f:
            f.seek(max(0, os.path.getsize(log) - 200))
            return f.read().rstrip().endswith(b"good bye")
    except OSError:
        return False


def _indiserver_connected_to(host: str, port: int) -> bool:
    """True while this computer's indiserver holds a TCP connection to host:port, its remote driver. Only indiserver's own
    connections count: the health checks here connect to the client as well. True too when it cannot be told - starting the
    remote driver a second time is worse than waiting (#909)."""
    try:
        peers = {f"{a[4][0]}:{port}" for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
        out = subprocess.run(["ss", "-Htnp", "state", "established"], capture_output=True, text=True, timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return True
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 5 and '"indiserver"' in cols[4]:
            if cols[3].replace("[", "").replace("]", "").replace("::ffff:", "") in peers:
                return True
    return False


def _link_heal_tick(now: float) -> None:
    """One look at Ekos and at the remote PiFinder driver of the profile (#891, #892). See link_heal.py for when it acts."""
    if _maintenance_mode_since is not None:
        return                              # stopped on purpose
    if _profile_switch_in_progress:
        return
    status = webmanager_client.server_status()
    profile = status.get("active_profile") if status.get("running") else None
    server_ok = bool(profile) and indiserver_health.probe("127.0.0.1", 7624) == "ok"
    ekos = _ekos_qdbus("org.kde.kstars.Ekos.ekosStatus").stdout.strip()
    indi = _ekos_qdbus("org.kde.kstars.Ekos.indiStatus").stdout.strip()
    if ekos.isdigit() and indi.isdigit() and _ekos_heal.tick(int(ekos), int(indi), server_ok, _indiserver_ended_itself(), now):
        _mb_log(f"Ekos is not connected although the INDI server answers (Ekos {ekos}, INDI {indi}) - stopping and starting Ekos.")
        _ekos_qdbus("org.kde.kstars.Ekos.stop")
        time.sleep(ekos_session.SETTLE_SEC)
        started = _ekos_start_profile(profile)
        _mb_log(f"Ekos restart: {'started' if started.get('attempted') else started.get('reason')}.")
    specs = [s for s in webmanager_client.get_remote_drivers(profile) if webmanager_client.is_pifinder_remote_spec(s)] if profile else []
    if not specs or not server_ok:
        _remote_heal.tick(False, False, False, False, now)
        return
    # Asked of the connection, not of the properties: the client's driver often takes longer than a quick read, and was
    # then started again and again next to itself (#909).
    host, _, port = webmanager_client.pifinder_remote_target(specs[0]).rpartition(":")
    linked = _indiserver_connected_to(host, int(port))
    answers = not linked and indiserver_health.probe(host, int(port)) == "ok"
    if _remote_heal.tick(True, linked, answers, server_ok, now):
        # The command the Web Manager itself uses. Non-blocking: without a reading indiserver this raises instead of hanging.
        fifo = os.open("/tmp/indiFIFO", os.O_WRONLY | os.O_NONBLOCK)
        try:
            os.write(fifo, f"start @{host}:{port}\n".encode())
        finally:
            os.close(fifo)
        _mb_log(f"The PiFinder Client at {host} answers again but its driver was gone - started it again.")


def _link_heal_watchdog(interval=5):
    while True:
        time.sleep(interval)
        try:
            _link_heal_tick(time.monotonic())
        except (webmanager_client.WebManagerError, indi_client.INDIClientError, subprocess.TimeoutExpired, OSError):
            pass    # nothing to judge without the Web Manager, KStars or the server; the next tick tries again
        except Exception as e:  # a watchdog thread must never die silently
            _mb_log(f"link self-heal raised unexpectedly: {e!r}")


def _restart_ekos() -> dict:
    """Stops Ekos and its indiserver and starts the running profile again. Only on the user's confirmed click: it ends a running
    imaging session."""
    try:
        profile = webmanager_client.server_status().get("active_profile") or _last_known_active_profile
    except webmanager_client.WebManagerError:
        profile = _last_known_active_profile
    if not profile:
        return {"success": False, "error": "no profile known to start again"}
    try:
        _ekos_qdbus("org.kde.kstars.Ekos.stop")
        time.sleep(3)
        webmanager_client.stop_server()
        time.sleep(3)
        webmanager_client.start_server(profile)
        time.sleep(5)
    except (OSError, subprocess.TimeoutExpired, webmanager_client.WebManagerError) as e:
        return {"success": False, "error": str(e)}
    started = _ekos_start_profile(profile)
    _mb_log(f"Ekos restarted with profile '{profile}': {'ok' if started.get('attempted') else started.get('reason')}.")
    return {"success": bool(started.get("attempted")), "error": started.get("reason")}


def _cc_proxy_post(host: str, path: str, auth_header: str | None, body: dict | None = None, timeout: float = 8):
    """POST to the Control Center of the PiFinder Client (#834, step 4; see control_host_link.py). Only for paths under
    /api/control_host/. Same login as _cc_proxy_get (the page's own, then the fleet default). Returns (answer dict or None,
    problem code or None, message): the problem says why it failed, so the page can tell "update the client" from "not reachable"."""
    if not _valid_pifinder_host(host) or not path.startswith(control_host_link.PREFIX):
        return None, control_host_link.FAILED, "invalid request"
    payload = json.dumps(body or {}).encode("utf-8")

    def _post(header, port):
        req = urllib.request.Request(f"http://{host}:{port}{path}", data=payload, method="POST")
        req.add_header("Content-Type", "application/json")
        if header:
            req.add_header("Authorization", header)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                return e.code, json.loads(e.read() or b"{}")
            except ValueError:
                return e.code, {}

    def _try(header):
        try:
            return _post(header, PORT)
        except (urllib.error.URLError, OSError):
            try:
                return _post(header, LEGACY_PORT)
            except (urllib.error.URLError, OSError, ValueError):
                return None, None

    status, answer = _try(auth_header)
    if status == 401:
        fallback = "Basic " + base64.b64encode(f"{AUTH_USER}:{_PIFINDER_REMOTE_PASSWORD}".encode()).decode()
        status, answer = _try(fallback)
    problem, message = control_host_link.classify(status, answer)
    return (answer if problem is None else None), problem, message


# What a Control Host may ask a PiFinder Client's Control Center to do. Each entry takes the JSON body, returns a dict.
# Step 4 only knows "ping"; the next steps add their actions here.
def _control_host_action_ping(body: dict) -> dict:
    version, unreleased = _pfsm_version()
    return {"success": True, "version": version, "unreleased": unreleased, "role": _pifinder_role_choice}


def _control_host_action_kstars_location(body: dict) -> dict:
    """The Control Host asks this PiFinder Client to put its KStars at the Control Host's location (#834, step 5). Verified by
    reading KStars back: PiFinder takes its location from this KStars."""
    try:
        latitude, longitude = float(body["latitude"]), float(body["longitude"])
        elevation = float(body.get("elevation") or 0.0)
        tz0 = float(body["tz0"]) if body.get("tz0") is not None else None
    except (KeyError, TypeError, ValueError):
        return {"success": False, "code": "bad_body", "error": "latitude and longitude are needed"}
    if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 360.0 and -500.0 <= elevation <= 9000.0
            and (tz0 is None or -14.0 <= tz0 <= 14.0)):
        return {"success": False, "code": "bad_body", "error": "location out of range"}
    before = clock_status.read_kstars()
    if not before:
        return {"success": False, "code": "no_kstars", "error": "KStars on the PiFinder Client does not answer - nothing was changed"}
    if tz0 is None:
        tz0 = before.get("tz0") if before.get("tz0") is not None else before.get("offset") or 0.0
    env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/%d/bus" % os.getuid())
    try:
        run = subprocess.run(["qdbus6", "org.kde.kstars", "/KStars", "org.kde.kstars.setGPSLocation", repr(longitude), repr(latitude),
                              repr(elevation), repr(tz0)], env=env, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"success": False, "code": "dbus", "error": "KStars could not be asked: %s" % e}
    after = clock_status.read_kstars()
    got = after.get("location") if after else None
    ok = bool(run.returncode == 0 and got and clock_status.distance_km(got, (latitude, clock_status.east_longitude(longitude))) <= 1.0)
    if ok:
        _mb_log("KStars location set from the Control Host: %.4f, %.4f" % got)
    return {"success": ok, "location": list(got) if got else None,
            "error": None if ok else "KStars did not take the new location (it reports %s)" % (str(tuple(got)) if got else "nothing")}


def _stock_client_status(host: str, ports: tuple = ("8080", "80")) -> dict | None:
    """The PiFinder Client has no Control Center (a stock PiFinder, #834): ask its own web server. kind says what it is: "stock"
    when /api/status lacks the fields PFSM adds (last_align_time, fake_solve_active), else "pfsm_without_control_center".
    Read only. None when nothing answers."""
    if not _valid_pifinder_host(host):
        return None
    for port in ports:
        try:
            with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=3) as resp:
                status = json.loads(resp.read() or b"{}")
        except (urllib.error.URLError, OSError, ValueError):
            continue
        if not isinstance(status, dict) or "solution" not in status:
            continue
        pfsm = "fake_solve_active" in status or "last_align_time" in (status.get("solution") or {}) or "last_align_time" in status
        answer = _client_status_summary(status, port)
        answer.update({"success": True, "kind": "pfsm_without_control_center" if pfsm else "stock", "mode": None,
                       "transitioning": False, "error": None, "role": None})
        return answer
    return None


def _client_status_summary(status: dict | None, port: str | None) -> dict:
    """What a PiFinder answers on /api/status, reduced to what the Control Host needs (#834, step 7)."""
    status = status if isinstance(status, dict) else {}
    place = status.get("location") or {}
    sol = status.get("solution") or {}
    return {
        "reachable": bool(port),
        "port": port,
        "location": {"lat": place.get("lat"), "lon": place.get("lon"), "lock": bool(place.get("lock"))},
        "solve": {"state": status.get("solve_state"), "fake_solve_active": bool(status.get("fake_solve_active")),
                  "last_success": sol.get("last_solve_success"), "source": sol.get("solve_source"),
                  "camera_type": status.get("camera_type")},
        "position": {"ra": sol.get("RA"), "dec": sol.get("Dec"), "alt": sol.get("Alt"), "az": sol.get("Az")},
        "utc": (status.get("datetime") or {}).get("utc"),
    }


def _control_host_action_status(body: dict) -> dict:
    """One answer for the Control Host about this PiFinder Client (#834, step 7): mode, the port its PiFinder really answers on,
    location, solve state and position - so the Control Host does not probe ports 8080, 80 and 8081 on this computer itself."""
    snapshot = _current_pifinder_mode_snapshot()
    port, status = None, None
    for candidate in ("8080", "80", str(FAKE_MODE_PORT)):
        status = _pifinder_status_snapshot(ports=(candidate,))
        if status is not None:
            port = candidate
            break
    answer = _client_status_summary(status, port)
    answer.update({"success": True, "mode": snapshot["mode"], "transitioning": snapshot["transitioning"], "error": snapshot["error"],
                   "real_service_state": snapshot["real_service_state"], "role": _pifinder_role_choice})
    return answer


_CONTROL_HOST_ACTIONS = {"ping": _control_host_action_ping, "kstars_location": _control_host_action_kstars_location,
                         "status": _control_host_action_status, "mode": _control_host_action_mode}


def _cc_proxy_get(host: str, path: str, auth_header: str | None, timeout: float = 5):
    """GET another device's own Control Center (PORT, falling back to LEGACY_PORT for a peer not yet updated) - category
    2b of docs/concepts/control_host_hardware_badges_mirroring.md. First
    forwards THIS request's own Authorization header unchanged (the original
    2026-09-12 decision: assume the same stellarmate account password across
    every device in one PFSM fleet - _require_auth() on the remote end only
    ever checks the password half of Basic Auth, never the username, so the
    browser's own already-supplied header authenticates there unchanged, no
    credential storage needed on either side).

    Direct feedback (2026-09-15): that assumption silently breaks - as
    "unavailable/not reachable", no hint why - the moment two devices in the
    same fleet don't happen to share a password (e.g. an independently
    provisioned VM). _PIFINDER_REMOTE_PASSWORD ("smate") is already treated
    as a non-secret, well-known fleet default elsewhere in this exact file
    (PiFinder's own Remote page) - worth trying automatically before giving
    up, since it covers the common case (remote device still on the
    install-time default) with no user interaction at all. Only retried on
    an actual 401 from the remote end, never on a genuine timeout/network
    failure - retrying a truly unreachable host under a different password
    would just double the wait for no benefit.

    Returns the parsed JSON dict, or None on any failure (unreachable, wrong
    password there too, older PFSM without this route, ...) - fails soft,
    same as every other unreachable-remote case already does."""
    # The only caller validates already; checked again here so no unvalidated host can ever
    # reach the URL below (CodeQL py/full-ssrf flagged this line after the port change).
    if not _valid_pifinder_host(host) or not path.startswith("/"):
        return None
    global _host_guard_auth
    if auth_header:
        _host_guard_auth = auth_header

    def _get(header: str | None, port: int):
        req = urllib.request.Request(f"http://{host}:{port}{path}")
        if header:
            req.add_header("Authorization", header)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())

    def _try(header: str | None):
        # A peer still on a pre-port-change PFSM listens on LEGACY_PORT only:
        # fall back there only when nothing answers on PORT at all (a refused
        # connection), never on an HTTP-level answer.
        try:
            return _get(header, PORT)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, OSError):
            return _get(header, LEGACY_PORT)

    try:
        return _try(auth_header)
    except urllib.error.HTTPError as e:
        if e.code != 401:
            return None
    except Exception:
        return None
    try:
        fallback = "Basic " + base64.b64encode(f"{AUTH_USER}:{_PIFINDER_REMOTE_PASSWORD}".encode()).decode()
        return _try(fallback)
    except Exception:
        return None


def _pifinder_lx200_indi_status(host: str) -> dict | None:
    """Camera/IMU presence, system load, and Mount Type/Screen Direction for
    whichever device 'PiFinder LX200' is pointed at - read straight off its
    own INDI properties (HARDWARE_PRESENCE/PIFINDER_SYSTEM_LOAD/
    PIFINDER_ORIENTATION, see diffs/server_py.diff + indi_pifinder/
    lx200_pifinder.cpp) instead of the old password-protected Control-
    Center-to-Control-Center proxy (_cc_proxy_get() above) - these are
    read-only device/host facts, already carried transparently by INDI, same
    as position (2026-09-15). Returns None if unreachable or on an older
    driver build that predates these properties (all three groups empty)."""
    try:
        props = indi_client.get_properties(device="PiFinder LX200", host=host)
    except indi_client.INDIClientError:
        return None
    device = props.get("PiFinder LX200") or {}
    hw = device.get("HARDWARE_PRESENCE", {}).get("elements", {})
    load = device.get("PIFINDER_SYSTEM_LOAD", {}).get("elements", {})
    orient = device.get("PIFINDER_ORIENTATION", {}).get("elements", {})
    if not hw and not load and not orient:
        return None

    def _tri(v):
        return {"yes": True, "no": False}.get(v)

    def _num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    return {
        "camera": _tri(hw.get("CAMERA_PRESENT")),
        "imu": _tri(hw.get("IMU_PRESENT")),
        "load1": _num(load.get("LOAD1")),
        "load5": _num(load.get("LOAD5")),
        "load15": _num(load.get("LOAD15")),
        "cpu_count": _num(load.get("CPU_COUNT")),
        "percent": _num(load.get("PERCENT")),
        "temp_c": _num(load.get("TEMP_C")),
        "mount_type": orient.get("MOUNT_TYPE") or None,
        "screen_direction": orient.get("SCREEN_DIRECTION") or None,
    }


def _pifinder_solve_status(port: str, host: str = "127.0.0.1"):
    """GET the currently-reachable PiFinder instance's own /api/status and
    pull out debug_solve (Tools -> Test Mode's on/off state) plus the real
    solve-freshness fields (solve_source/last_solve_attempt/last_solve_success)
    - all from the same request, since /api/status already returns both.
    None if unreachable.

    solve_source is "CAM" (fresh plate-solve), "CAM_FAILED" (attempted, no
    star match - normal indoors/no sky view, not itself a hardware problem),
    or "IMU" (currently dead-reckoning between solves). See
    PiFinder/types/positioning.py's SolveSource enum.

    `host` defaults to this device's own PiFinder (docs/concepts/
    control_host_hardware_badges_mirroring.md, category 2a - same fix as
    _pifinder_send_key()'s host param, #419) - the route handler is
    responsible for validating it before it reaches here."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return None
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=3) as resp:
            data = json.loads(resp.read())
        # solve_source/last_solve_attempt/last_solve_success live under
        # data["solution"], not top-level (only debug_solve is top-level) -
        # found live during TC-PFSM-85-01 step 4 (2026-08-02): the badge
        # stayed grey/"unknown" through a real, confirmed plate-solve because
        # this always read None from the wrong path.
        solution = data.get("solution") or {}
        # PiFinder's own Mount Type + PiFinder Type (Settings -> Mount Type /
        # Settings -> Advanced -> PiFinder Type), read directly from
        # PiFinder's own /api/orientation_status - deliberately NOT sourced
        # from Mount Bridge's PIFINDER_ORIENTATION INDI property, which only
        # exists while Mount Bridge is running/connected. The PiFinder
        # orientation ampel badge must show whenever PiFinder hardware
        # itself is present, regardless of Mount Bridge/coupling state
        # (direct feedback, 2026-08-09: "the PiFinder badge MUST be visible
        # when Hardware ist present, not only, when coupling is enable").
        # Best-effort: an older PiFinder without this route, or a transient
        # failure, just leaves both fields None - never breaks the rest of
        # this (already independently useful) response.
        pifinder_mount_type = None
        pifinder_screen_direction = None
        if host in ("127.0.0.1", "::1"):
            try:
                with urllib.request.urlopen(
                    f"http://{host}:{port}/api/orientation_status", timeout=3
                ) as resp:
                    orientation = json.loads(resp.read())
                pifinder_mount_type = orientation.get("mount_type")
                pifinder_screen_direction = orientation.get("screen_direction")
            except Exception:
                pass
        else:
            # Found live (2026-09-12): PiFinder's own server.py hardcodes
            # request.remote_addr in ("127.0.0.1", "::1") on this specific
            # route - a 403 for any remote caller, unrelated to and
            # unfixable by our own host param. Read the same two fields off
            # "PiFinder LX200"'s own PIFINDER_ORIENTATION INDI property
            # instead (2026-09-15) - already carried transparently over the
            # network, no Control-Center-to-Control-Center proxy needed.
            status = _pifinder_lx200_indi_status(host)
            if status:
                pifinder_mount_type = status["mount_type"]
                pifinder_screen_direction = status["screen_direction"]
        # Why nothing gets solved (solve_health.py). A simulated sky is no missing camera - but only the local simulation is
        # known here (the page names this device by its network name, hence _clock_is_local).
        health = data.get("solve_health")
        problem, problem_age = solve_health.judge(health, simulation=gsc_sim.simulates(host, _clock_is_local(host)))
        return {
            "solve_health_supported": health is not None,
            "solve_problem": problem,
            "solve_problem_age_sec": problem_age,
            "stars_in_picture": (health or {}).get("centroids"),
            "pifinder_mount_type": pifinder_mount_type,
            "pifinder_screen_direction": pifinder_screen_direction,
            # PiFinder's own software version (its /api/status "software_version", the content of its version.txt) - read
            # from the same host:port as everything else here, so the PiFinder tile names the version of the PiFinder it mirrors.
            "pifinder_version": data.get("software_version"),
            "debug_solve": data.get("debug_solve"),
            # Fake-Solve (see #106/#128) - a synthetic RA/Dec injected via
            # PiFinder's /api/fake_solve, with real IMU dead-reckoning taking
            # over from there. Deliberately separate from debug_solve above
            # (which only swaps in a canned test image for the camera) and
            # from solve_source below (real solve health) - must never be
            # displayed as if it were a real "CAM" solve, see #128.
            "fake_solve_active": data.get("fake_solve_active"),
            # RA/Dec of the currently-tracked (injected + dead-reckoned)
            # position, shown alongside the active/off state - "active" alone
            # doesn't say much for what's meant to be a real, usable
            # simulator (User feedback, #128).
            "fake_solve_ra": solution.get("RA"),
            "fake_solve_dec": solution.get("Dec"),
            "solve_source": data.get("solve_source", solution.get("solve_source")),
            "last_solve_attempt": data.get(
                "last_solve_attempt", solution.get("last_solve_attempt")
            ),
            "last_solve_success": data.get(
                "last_solve_success", solution.get("last_solve_success")
            ),
            # 2026-09-11, direct feedback ("Es sollte immer die Zeit im Raspberry
            # Pi... gelten! Die Browser-Zeit kann durch alles mögliche
            # beeinflusst sein. Und StellarMate läuft auf dem Device, das ist
            # die Referenz!"): status_page.html used to compute this itself as
            # Date.now()/1000 - last_solve_attempt - mixing the VIEWING
            # DEVICE's clock (laptop/phone, arbitrary skew) with a timestamp
            # PiFinder stamped using THIS Pi's own clock. Both PiFinder and
            # this server run on the same device, so time.time() here is
            # always the correct reference - computed once, server-side,
            # instead of trusting whatever clock happens to be viewing.
            "last_solve_attempt_age_sec": (
                time.time() - last_solve_attempt_raw
                if isinstance(last_solve_attempt_raw := data.get(
                    "last_solve_attempt", solution.get("last_solve_attempt")
                ), (int, float))
                else None
            ),
            # Same reasoning/fix as last_solve_attempt_age_sec above, for the
            # sibling "how long ago did a real solve last *succeed*" check
            # (applySolveStatus()'s "stale" detection).
            "last_solve_success_age_sec": (
                time.time() - last_solve_success_raw
                if isinstance(last_solve_success_raw := data.get(
                    "last_solve_success", solution.get("last_solve_success")
                ), (int, float))
                else None
            ),
        }
    except Exception:
        return None


def _read_coupled_mount_position():
    """The coupled mount's live position as (ra_deg, dec_deg, error): read once
    via INDI, JNow (what the mount reports as EQUATORIAL_EOD_COORD), RA already
    converted to degrees. Shared by the Injected-Solve re-seed and the Align-
    based "Sync PiFinder from mount"; `error` is a short user-readable string
    when the position can't be trusted (no mount, not connected, read failed).
    The mount itself is always local to THIS device (Mount Bridge is a local
    INDI driver); only the PiFinder being synced can be remote."""
    try:
        status = indi_client.mount_bridge_status()
    except Exception as e:
        return None, None, f"could not reach Mount Bridge: {e}"
    active_mount = status.get("active_mount")
    if not active_mount:
        return None, None, "no mount configured in Mount Bridge"
    # Live-found (2026-09-11, TE for #374): active_mount is just the
    # *configured* name (ACTIVE_DEVICES, persisted) - during a reconnect
    # (e.g. right after a Control Center restart) it can already be set
    # while the device itself isn't connected yet. get_properties() below
    # then either errors (caught, visible) or - the actually-observed,
    # more dangerous case - succeeds against a stale EQUATORIAL_EOD_COORD
    # indiserver is still holding from before the reconnect, silently
    # seeding the re-seed from an old position instead of the live one.
    # mount_connected is the device's own live CONNECTION.CONNECT read, not
    # a persisted name - check it explicitly before trusting the position.
    if not status.get("mount_connected"):
        return None, None, f"{active_mount} isn't connected yet - wait for it to finish reconnecting, then try again"
    try:
        props = indi_client.get_properties(device=active_mount)
        eq = props.get(active_mount, {}).get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
        ra_deg = float(eq["RA"]) * 15.0  # INDI reports RA in hours
        dec_deg = float(eq["DEC"])
    except Exception as e:
        return None, None, f"could not read {active_mount}'s position: {e}"
    return ra_deg, dec_deg, None


def _pifinder_align_from_mount(port: str, host: str = "127.0.0.1") -> dict:
    """"Sync PiFinder from mount" on real hardware: tell PiFinder where the
    mount points, using PiFinder's own Align (POST /api/align) - the same
    calibration step as picking the centred star on the device. Real plate-
    solving keeps running (unlike /api/fake_solve, which pauses it).

    Returns a dict: {"success": True, "ra", "dec" (J2000), "mount_ra_deg",
    "mount_dec_deg" (JNow), "separation_deg", "fov_deg"} or {"success": False,
    "reason": "no_solve"|"outside_fov"|"timeout"|"fake_solve_active"|"busy"|
    "mount"|"unreachable"|"error", "message"/"error": str, plus
    "separation_deg"/"fov_deg" when PiFinder reported them}. PiFinder answers
    these refusals itself (HTTP 409 with a JSON body); the reason texts the page
    shows are built from them, see triggerSyncPiFinderFromMount() in
    status_page.html. Full Simulation has no camera/solve to align against and
    uses the injected-solve path instead - the page picks, not this function."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return {"success": False, "reason": "error", "error": "invalid port"}
    ra_deg, dec_deg, err = _read_coupled_mount_position()
    if err:
        return {"success": False, "reason": "mount", "error": err}
    body = json.dumps({"ra": ra_deg, "dec": dec_deg}).encode()
    req = urllib.request.Request(
        f"http://{host}:{port}/api/align",
        method="POST",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        # PiFinder's own timeout for the solver is 2 s; allow for the main loop.
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read())
        except Exception:
            return {"success": False, "reason": "error", "error": f"PiFinder answered HTTP {e.code}"}
        if e.code == 404:
            return {
                "success": False, "reason": "error",
                "error": "this PiFinder has no Align API yet - update PiFinder_Stellarmate",
            }
        if "reason" not in data:
            return {"success": False, "reason": "error", "error": data.get("error") or f"PiFinder answered HTTP {e.code}"}
    except Exception as e:
        return {"success": False, "reason": "unreachable", "error": f"could not reach PiFinder: {e}"}
    data["mount_ra_deg"] = ra_deg
    data["mount_dec_deg"] = dec_deg
    # PiFinder can only align on something its camera sees. In the sky simulation the "camera" is our rendered picture: if it shows
    # another part of the sky, the picture is wrong, and what the user asked for - PiFinder where the mount points - is reached by
    # rendering the sky there again (direct feedback, 2026-11-27: a sensible action must not just be refused).
    if data.get("reason") == "outside_fov" and gsc_sim.simulates(host, host in ("127.0.0.1", "localhost")) and gsc_sim.recentre():
        _mb_log("Sync PiFinder from mount: the simulated sky was elsewhere - rendering it at the mount's position again.")
        return {"success": True, "method": "simulation_recentred", "mount_ra_deg": ra_deg, "mount_dec_deg": dec_deg}
    return data


def _pifinder_enable_fake_solve_from_mount(port: str, host: str = "127.0.0.1", skip_auto_release: bool = False):
    """Turn Injected Solve on, seeded with the currently coupled mount's
    live RA/Dec (read once via INDI, same source as /api/mount_bridge_status'
    active_mount) - a one-time "start here", not a continuous mount-follow
    (that's the larger #130 concept, not yet built). Returns
    (success: bool, error: str or None). `host` - see
    _pifinder_solve_status()'s own comment (docs/concepts/
    control_host_hardware_badges_mirroring.md, category 2a) - the mount
    itself is always local to THIS device (Mount Bridge is a local INDI
    driver), only the PiFinder being seeded can be remote.

    `skip_auto_release` (2026-09-16, TF-6 - basic-memory pifinder-stellarmate/
    00162/00163): the auto-release below exists ONLY to protect a real
    camera from being permanently locked out - see its own comment. Full
    Simulation has no real camera to protect, and there Injected Solve is
    the sole, intended-to-be-continuous position source - auto-releasing it
    there left PiFinder with no active solve at all, worse than before the
    call. The caller (the one HTTP route below) sets this whenever the
    Truth Injector was the desired state right before this call, i.e. a
    Full Simulation context - Real Hardware's own behavior (the case the
    auto-release was actually built for) is completely unchanged by this
    flag defaulting to False."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return False, "invalid port"
    ra_deg, dec_deg, err = _read_coupled_mount_position()
    if err:
        return False, err
    try:
        body = json.dumps({"ra": ra_deg, "dec": dec_deg}).encode()
        req = urllib.request.Request(
            f"http://{host}:{port}/api/fake_solve",
            method="POST",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            ok = resp.status == 200
    except Exception as e:
        return False, str(e)
    # 2026-09-09, direct feedback: the REST call above only ever reached
    # PiFinder's real solve pipeline ("PiFinder LX200"'s INDI mirror) -
    # "PiFinder Simulator" is a separate INDI device it can't touch at all.
    # Best-effort, never fails this whole re-seed if the simulator isn't
    # loaded (Real Hardware mode) - see sync_pifinder_simulator_to()'s own
    # docstring.
    indi_client.sync_pifinder_simulator_to(ra_deg, dec_deg)
    # Live-found on real hardware (2026-09-11, direct field feedback):
    # POST /api/fake_solve doesn't just seed a starting position - per
    # integrator.py's own "while fake-solve simulation is active, it is
    # authoritative and exclusive" guard, it makes PiFinder silently drop
    # every subsequent REAL camera solve too, forever, until something
    # explicitly clears it. This docstring already calls the re-seed "a
    # one-time 'start here'", but the implementation never actually
    # released that lock - so a real-hardware recovery click permanently
    # disabled real solving, surfacing (misleadingly) as "Full Simulation"
    # turning itself on: "Full Simulation hat sich automatisch eingeschaltet
    # ... genau das wollten wir doch auf dem echten PiFinder verhindert."
    #
    # First attempt (also live-caught, before it shipped): an immediate
    # DELETE right after the POST above returns is itself a race.
    # api_fake_solve() only *enqueues* the FakeSolve command
    # (fake_solve_command_queue) - integrator.py's own loop drains and
    # applies it (including up to FAKE_SOLVE_ANCHOR_RETRIES *
    # FAKE_SOLVE_ANCHOR_RETRY_DELAY, ~0.5s worst case, while it waits for a
    # usable IMU anchor) on its own schedule, asynchronously. A DELETE that
    # lands before that drain sets fake_solve_active back to False for a
    # moment, then the Integrator's own delayed processing of the already-
    # queued command sets it right back to True - silently re-locking
    # exactly what this was meant to release. Confirmed live: a bare
    # POST-then-immediate-DELETE with no wait left fake_solve_active=True
    # afterward. Poll for the seed actually having landed (fake_solve_active
    # confirmed True) before releasing it, bounded so a seed that never gets
    # a usable IMU anchor at all can't hang this call forever - release
    # unconditionally once the wait ends either way (skip_auto_release aside),
    # so the lock never gets left stuck on regardless of which branch was
    # hit. Manual one-shot seed / the Truth Injector (deliberate simulation/
    # testing, possibly with no real camera at all) intentionally do NOT do
    # this on their own - only this real-hardware-recovery code path, and
    # only when skip_auto_release wasn't requested (see this function's own
    # docstring - Full Simulation has no real camera for this to protect).
    if ok:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://{host}:{port}/api/status", timeout=2) as resp:
                    if json.loads(resp.read()).get("fake_solve_active") is True:
                        break
            except Exception:
                pass
            time.sleep(0.1)
        if not skip_auto_release:
            _pifinder_disable_fake_solve(port, host)
    return ok, None


def _pifinder_disable_fake_solve(port: str, host: str = "127.0.0.1") -> bool:
    """DELETE to PiFinder's own /api/fake_solve - turns Fake-Solve back off,
    resuming normal real-camera solving."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return False
    try:
        req = urllib.request.Request(
            f"http://{host}:{port}/api/fake_solve", method="DELETE"
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


def _pifinder_set_fake_solve(port: str, ra_deg: float, dec_deg: float, host: str = "127.0.0.1"):
    """POST an explicit RA/Dec (degrees, JNow) straight to PiFinder's own
    /api/fake_solve - independent of any coupled mount, unlike
    _pifinder_enable_fake_solve_from_mount() above. Turns Injected Solve on
    if it wasn't already, or re-seeds it to this exact position if it was
    (#205 - the GUI had no way to set/nudge a specific position without
    direct API access). Returns (success: bool, error: str or None)."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return False, "invalid port"
    if not (0 <= ra_deg <= 360) or not (-90 <= dec_deg <= 90):
        return False, "RA/Dec out of range"
    try:
        body = json.dumps({"ra": ra_deg, "dec": dec_deg}).encode()
        req = urllib.request.Request(
            f"http://{host}:{port}/api/fake_solve",
            method="POST",
            data=body,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200, None
    except Exception as e:
        return False, str(e)


def _pifinder_toggle_debug_solve(port: str, host: str = "127.0.0.1") -> bool:
    """POST to PiFinder's own /api/debug_solve - toggles Tools -> Test Mode
    directly via PiFinder's ui_queue, bypassing menu navigation/keyboard_queue
    (which drops keypresses unreliably - see basic-memory/pifinder-stellarmate/
    00021 for how this was found). `host` - see _pifinder_solve_status()'s
    own comment."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return False
    try:
        req = urllib.request.Request(
            f"http://{host}:{port}/api/debug_solve", method="POST", data=b""
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status == 200
    except Exception:
        return False


# The exact key codes PiFinder's own remote.html sends to /key_callback -
# LNG_* is that page's "arm Long, then press a key" combo, reproduced here
# so the Control Center's compact keypad (PiFinder tile "Quick keys") drives
# PiFinder through the identical, already-battle-tested code path instead of
# inventing a second key-mapping convention.
_ALLOWED_PIFINDER_KEY_CODES = {
    # PLUS/MINUS deliberately have no LNG_ counterpart here: PiFinder's own
    # server.py button_dict only defines ALT_PLUS/ALT_MINUS, never
    # LNG_PLUS/LNG_MINUS (checked live in PiFinder/python/PiFinder/server.py,
    # 2026-09-03) - forwarding an LNG_PLUS/LNG_MINUS code would just hit an
    # unmapped int("LNG_PLUS") on PiFinder's side and 500. Plain PLUS/MINUS
    # (this keypad's only +/- affordance, no Long combo) are fully supported.
    "LEFT", "UP", "DOWN", "RIGHT", "SQUARE", "PLUS", "MINUS",
    "LNG_LEFT", "LNG_UP", "LNG_DOWN", "LNG_RIGHT", "LNG_SQUARE",
    # The digits 0-9 (2026-11-30, number field next to the Quick keys): PiFinder's /key_callback passes a
    # button that is not in its button_dict on as int(button) to key_number(), the same as its own Remote
    # page's numpad; in an object list "3" then "1" jumps to number 31 (M31 in the Messier list). Digits
    # only, no LNG_ form (int("LNG_3") would fail on PiFinder's side).
    *(str(digit) for digit in range(10)),
}


# /key_callback is a browser-facing route on PiFinder's side, gated by its
# own @auth_required (Flask session cookie) - unlike /api/debug_solve, which
# is explicitly exempted there as a machine-to-machine call (see that
# route's own comment in PiFinder/server.py). A plain proxy POST here with
# no cookie gets silently 302-redirected to /login and urlopen happily
# reports 200 for the login PAGE it followed to - found live 2026-08-04:
# the Quick keys looked like they worked (no error anywhere) but never
# actually pressed anything. Fix: log in first (same account + password
# this Control Center's own auth already uses - see AUTH_USER/the comment
# above it), keep the resulting session cookie only for the one key press.
# "smate" is this project's documented default Remote-page password (shown
# in the Quick Links row) - if a user changed their stellarmate account
# password from that default, this login attempt fails and _pifinder_send_key
# returns False (Quick keys quietly stop working, same as PiFinder being
# unreachable for any other reason - no crash).
_PIFINDER_REMOTE_PASSWORD = "smate"

# Logging in is expensive - PAM's own password verification alone measured
# ~5s live on this hardware (crypt() cost, not a bug) - paying that on every
# single key press made the Quick keys feel completely unresponsive (found
# live 2026-08-04 right after adding the login step above: presses "worked"
# but took ~5s each, several seconds behind a burst of clicks). Cache one
# opener (with its session cookie) per port and reuse it; only pay the
# login cost again if a cached session turns out to be gone/expired.
_pifinder_key_openers: dict[tuple[str, str], urllib.request.OpenerDirector] = {}
_pifinder_key_openers_lock = threading.Lock()


def _pifinder_login(port: str, host: str = "127.0.0.1") -> urllib.request.OpenerDirector | None:
    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    login_req = urllib.request.Request(
        f"http://{host}:{port}/login",
        method="POST",
        data=urlencode({"password": _PIFINDER_REMOTE_PASSWORD}).encode(),
    )
    opener.open(login_req, timeout=10)
    if not any(c.name == "session" for c in cookie_jar):
        return None  # wrong password (account password changed from the default)
    return opener


def _pifinder_send_key(port: str, code: str, host: str = "127.0.0.1") -> bool:
    """POST to PiFinder's own /key_callback - same endpoint remote.html's
    buttonClicked() uses, so a press from this Control Center's compact
    keypad behaves identically to one from PiFinder's own remote page.

    host (2026-09-12, direct feedback: Control host's Quick keys did nothing
    against a remote PiFinder) defaults to this device's own PiFinder, same
    as every call site before this - only the Control host role, which now
    knows the remote PiFinder's address, ever passes something else. The
    opener cache is keyed on (host, port) together, not port alone, so a
    remote and a local PiFinder that happen to share a port number never
    collide."""
    if port not in _ALLOWED_PIFINDER_PORTS or code not in _ALLOWED_PIFINDER_KEY_CODES:
        return False
    cache_key = (host, port)
    key_req_data = json.dumps({"button": code}).encode()
    try:
        with _pifinder_key_openers_lock:
            opener = _pifinder_key_openers.get(cache_key)
            if opener is None:
                opener = _pifinder_login(port, host)
                if opener is None:
                    return False
                _pifinder_key_openers[cache_key] = opener
        key_req = urllib.request.Request(
            f"http://{host}:{port}/key_callback",
            method="POST",
            data=key_req_data,
            headers={"Content-Type": "application/json"},
        )
        with opener.open(key_req, timeout=8) as resp:
            if resp.status == 200 and "/login" not in resp.url:
                return True
        # Cached session no longer valid (PiFinder restarted, cookie
        # expired, ...) - drop it and try exactly once more with a fresh
        # login rather than silently failing from here on.
        with _pifinder_key_openers_lock:
            _pifinder_key_openers.pop(cache_key, None)
            opener = _pifinder_login(port, host)
            if opener is None:
                return False
            _pifinder_key_openers[cache_key] = opener
        key_req = urllib.request.Request(
            f"http://{host}:{port}/key_callback",
            method="POST",
            data=key_req_data,
            headers={"Content-Type": "application/json"},
        )
        with opener.open(key_req, timeout=8) as resp:
            return resp.status == 200 and "/login" not in resp.url
    except Exception:
        return False


# A refused login costs PiFinder about 5 s of CPU (PAM). The page asks every few seconds, so after a refused login it is left
# alone for a while.
_UI_STATE_LOGIN_RETRY = 120
_ui_state_login_refused: dict[tuple[str, str], float] = {}


def _pifinder_ui_state(port: str, host: str = "127.0.0.1") -> dict | None:
    """What PiFinder shows (/api/current-selection, behind its login like the keys); None when it cannot be read."""
    if port not in _ALLOWED_PIFINDER_PORTS:
        return None
    cache_key = (host, port)
    if time.monotonic() < _ui_state_login_refused.get(cache_key, 0):
        return None
    try:
        for attempt in (1, 2):
            with _pifinder_key_openers_lock:
                opener = _pifinder_key_openers.get(cache_key)
                if opener is None:
                    opener = _pifinder_login(port, host)
                    if opener is None:
                        _ui_state_login_refused[cache_key] = time.monotonic() + _UI_STATE_LOGIN_RETRY
                        return None
                    _pifinder_key_openers[cache_key] = opener
            with opener.open(f"http://{host}:{port}/api/current-selection", timeout=8) as resp:
                if "/login" not in resp.url:
                    return json.loads(resp.read())
            with _pifinder_key_openers_lock:  # the session is gone (PiFinder restarted): log in once more
                _pifinder_key_openers.pop(cache_key, None)
    except Exception:
        return None
    return None


_name_entry_lock = threading.Lock()  # two entries at once would mix their key presses


def _pifinder_type_name(port: str, text: str, host: str = "127.0.0.1") -> dict:
    """Types text into PiFinder's Name Search (#883), see name_entry.py."""
    if not _name_entry_lock.acquire(blocking=False):
        return {"success": False, "error": "A name is being typed already."}
    try:
        typist = name_entry.Typist(lambda code: _pifinder_send_key(port, code, host), lambda: _pifinder_ui_state(port, host))
        return {"success": True, **typist.type(text)}
    except name_entry.NameEntryError as e:
        return {"success": False, "error": str(e)}
    finally:
        _name_entry_lock.release()


def _run_fake_mode_action(action):
    # try/finally wrapper is load-bearing, not defensive style - see
    # _run_hardware_test()'s comment for the general shape of this bug
    # (found live there first, 2026-08-01). _run_fake_mode_action_inner()'s
    # tail (settle-check loop, _camera_hardware_present()/
    # _imu_hardware_present() probes, a journalctl subprocess.run() call) has
    # no exception handling of its own - an uncaught exception anywhere in
    # there would leave _mode_action_running stuck True forever, same
    # lock-everything-out consequence. Wrapped here instead of re-indenting
    # the whole (long, already-branchy) inner function.
    global _mode_action_running
    try:
        _run_fake_mode_action_inner(action)
    finally:
        with _lock:
            _mode_action_running = False


def _run_fake_mode_action_inner(action):
    global _mode_lines, _mode_exit_code, _mode_error, _mode_target
    target = "fake" if action == "start" else "real"
    with _lock:
        _mode_lines = []
        _mode_exit_code = None
        _mode_error = None
        _mode_target = target
    try:
        proc = subprocess.Popen(
            ["bash", str(FAKE_MODE_SCRIPT), action],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        for line in iter(proc.stdout.readline, ""):
            with _lock:
                _mode_lines.append(line.rstrip("\n"))
        proc.wait(timeout=120)
        with _lock:
            _mode_exit_code = proc.returncode
    except Exception as e:
        with _lock:
            _mode_lines.append(f"[setup GUI] failed to run {FAKE_MODE_SCRIPT.name}: {e}")
            _mode_exit_code = -1

    with _lock:
        script_failed = _mode_exit_code not in (0, None)

    ok = False
    cam_present = None
    imu_present = None
    if not script_failed:
        # The subprocess exiting 0 isn't the same as the target actually
        # being up - settle-check the real, observable state before
        # declaring success.
        deadline = time.monotonic() + _MODE_SETTLE_TIMEOUT
        while time.monotonic() < deadline:
            if target == "fake":
                ok = _fake_mode_up()
            else:
                ok = _real_service_active() and not _real_service_failed()
            if ok:
                break
            time.sleep(_MODE_SETTLE_INTERVAL)

        if ok and target == "real":
            # systemd can report "active" with no camera/IMU attached at all
            # (see _camera_hardware_present() docstring) - a raw hardware
            # check is the only reliable way to catch that specific case. A
            # real instance without either isn't functional, so a switch
            # attempt should fail rather than report success.
            cam_present = _camera_hardware_present()
            imu_present = _imu_hardware_present()
            if cam_present is False or imu_present is False:
                ok = False

    with _lock:
        if ok:
            _mode_error = None
        else:
            if target == "real":
                missing = []
                if cam_present is False:
                    missing.append("camera")
                if imu_present is False:
                    missing.append("IMU")
                if missing:
                    _mode_error = (f"No PiFinder {' and '.join(missing)} hardware detected - "
                                   "reconnect the HAT, then try again, or use 'Back to Fake Mode' below.")
                else:
                    _mode_error = "Real Mode failed to start - see Terminal below."
                _mode_lines.append("")
                _mode_lines.append("--- pifinder.service journal (last 40 lines) ---")
                journal = subprocess.run(
                    ["journalctl", "-u", "pifinder.service", "-n", "40", "--no-pager", "--output=cat"],
                    capture_output=True, text=True,
                ).stdout
                _mode_lines.extend(journal.splitlines())
            else:
                _mode_error = "Fake Mode failed to start - see Terminal below."
    # _mode_action_running is cleared by the _run_fake_mode_action() wrapper's
    # finally block, not here - see its comment.


def _get_device_type():
    """Coarse device classification for the header's device icon (#268) -
    same source and classification as bin/functions.sh's get_hw_model()
    (/proc/device-tree/model, empty on x86 which has no device tree), kept
    in sync with that shell function rather than reinventing detection."""
    try:
        model = Path("/proc/device-tree/model").read_text(errors="ignore").strip("\x00").strip()
    except Exception:
        model = ""
    if "Raspberry Pi 5" in model:
        return "pi5"
    if "Raspberry Pi 4" in model:
        return "pi4"
    if model:
        return "pi_other"
    return "x86"


def _get_all_ips():
    """Every non-loopback IPv4 address on this machine, for the remote-access links."""
    try:
        output = subprocess.run(
            ["ip", "-4", "-o", "addr", "show"],
            capture_output=True,
            text=True,
            timeout=3,
        ).stdout
    except Exception:
        return []
    ips = []
    for line in output.splitlines():
        fields = line.split()
        if len(fields) < 4 or fields[1] == "lo":
            continue
        ips.append(fields[3].split("/")[0])
    return ips


def _consume_result_file():
    """Read-once: called by GET /last_run_summary, right after this process
    restarted following a successful run - tells the reloaded page what the
    run it was watching actually did, since a brand-new process otherwise
    has no memory of it (see RESULT_FILE's own comment). Always deletes the
    file, whether or not it's fresh enough to report - a stale/interrupted
    leftover must never linger for some later, unrelated restart to pick up
    (found live 2026-08-01, see basic-memory pifinder-stellarmate/00001).

    A process that is about to be restarted neither hands the result out nor deletes it: the page reloads about half a
    second after it sees "restarting", but _restart_control_center() waits 2 s, so that reload still reached the old
    process - it served the banner for a moment and deleted the file, and the new process had nothing to show
    (2026-12-07, Axel: the "finished successfully" banner is missing)."""
    with _lock:
        if _cc_restart_pending:
            return {"available": False}
    if not RESULT_FILE.exists():
        return {"available": False}
    try:
        result = json.loads(RESULT_FILE.read_text())
        written_at = result["written_at"]
        had_critical_warnings = bool(result.get("had_critical_warnings"))
    except Exception:
        written_at = 0
        had_critical_warnings = False
    finally:
        RESULT_FILE.unlink(missing_ok=True)
    if time.time() - written_at > 300:
        return {"available": False}
    try:
        log_tail = LOG_FILE.read_text().splitlines()[-50:]
    except Exception:
        log_tail = []
    return {"available": True, "log_tail": log_tail, "had_critical_warnings": had_critical_warnings}


def _write_result_file(had_critical_warnings=False):
    """Atomic write (temp file + os.replace) - a torn/partial write here
    would otherwise be readable by /last_run_summary as valid JSON garbage
    before the fresh process even starts. had_critical_warnings: see
    _had_critical_warnings' own module-level comment - lets the post-restart
    banner distinguish a genuinely clean run from one that needs attention,
    same as the live /log poll already does."""
    tmp = RESULT_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps({"written_at": time.time(), "had_critical_warnings": had_critical_warnings}))
    os.replace(tmp, RESULT_FILE)


def _restart_control_center():
    """Kills and relaunches this process via systemd, so it picks up
    whatever PiFinder_Stellarmate code a just-finished run landed on - see
    _cc_restart_pending's own comment for why this process doesn't already
    pick that up on its own. The sleep gives the frontend one more /log or
    /state poll to observe _cc_restart_pending before this process dies -
    without it, a fast enough restart could kill the process before the
    browser ever learns a restart was coming, and it'd just look like a
    crash instead of the deliberate, communicated restart it actually is."""
    time.sleep(2)
    subprocess.run(["sudo", "systemctl", "restart", "pifinder-control-center.service"])


def _ingest_run_line(line, phases, replay=False):
    """One line of the run's output: markers set the run state, everything else goes to the log panel. replay: a line that was
    already in the log when this process picked the run up after a restart - a CC_RESTART_MARKER there is the restart that
    started this very process, not a new one."""
    global _phase_index, _reboot_needed, _had_critical_warnings, _cc_restart_pending, _cc_restart_reason
    stripped = line.rstrip("\n")
    if stripped.startswith(PHASE_MARKER):
        label = stripped[len(PHASE_MARKER):]
        if label in phases:
            with _lock:
                _phase_index = max(_phase_index, phases.index(label))
        return  # phase markers are for the progress bar, not the log panel
    if stripped.startswith(REBOOT_MARKER):
        with _lock:
            _reboot_needed = stripped[len(REBOOT_MARKER):] == "true"
        return  # marker is for the Reboot button, not the log panel
    if stripped.startswith(CC_RESTART_MARKER):
        if not replay:
            with _lock:
                _cc_restart_pending = True
                _cc_restart_reason = "mid_run"
        return
    if CRITICAL_WARNINGS_MARKER in stripped:
        with _lock:
            _had_critical_warnings = True
        # not a return - this line is real log content too
    with _lock:
        _lines.append(stripped)


def _pid_alive(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            stat = f.read()
        return stat[stat.rindex(")") + 2:].split()[0] != "Z"
    except (OSError, ValueError, IndexError):
        return False


def _is_run_wrapper(pid):
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return False
    return len(argv) > 3 and argv[1] == b"-c" and argv[3] == RUN_WRAPPER_NAME.encode()


def _read_rc():
    try:
        return int(RUN_RC_FILE.read_text().strip())
    except (OSError, ValueError):
        return None


def _follow_run(pid, proc=None, reattached=False):
    """Follows a run's output in LOG_FILE until the run has ended (also a run this process did not start: a Control Center
    restarted in the middle of a run picks it up, see _reattach_run()). The exit code comes from proc, or from RUN_RC_FILE.
    try/finally is load-bearing, not defensive style: a failure here must not leave _running stuck True (found live
    2026-08-01 with the hardware test's reader), which would lock every other action and any retry of the run."""
    global _running, _exit_code, _cc_restart_pending, _cc_restart_reason
    phases = PHASES_INDI_ONLY if _last_mode == "indi_only" else PHASES
    try:
        with open(LOG_FILE, errors="replace") as log_f:
            if reattached:
                for line in log_f.read().splitlines():
                    _ingest_run_line(line, phases, replay=True)
                with _lock:
                    _lines.append("[Control Center] restarted with the new version - this run continues.")
            partial = ""
            ended = False
            while True:
                chunk = log_f.readline()
                if chunk:
                    partial += chunk
                    if partial.endswith("\n"):
                        _ingest_run_line(partial, phases)
                        partial = ""
                    continue
                if ended:
                    break
                ended = (proc.poll() is not None) if proc is not None else (RUN_RC_FILE.exists() or not _pid_alive(pid))
                if not ended:
                    time.sleep(0.3)
            if partial:
                _ingest_run_line(partial, phases)
        if proc is not None:
            proc.wait()
            rc = proc.returncode
        else:
            rc = _read_rc()
            if rc is None:
                with _lock:
                    _lines.append("[Control Center] the run ended without an exit code (killed?).")
                rc = -1
        with _lock:
            _exit_code = rc
    except Exception as e:
        with _lock:
            _lines.append(f"[setup GUI] internal error: {e}")
            _exit_code = -1
    finally:
        RUN_STATE_FILE.unlink(missing_ok=True)
        restart = False
        with _lock:
            _running = False
            # Every successful run restarts this process, as before 3.6.3: the run may have landed on different
            # PiFinder_Stellarmate code (branch switch, self-update), and the restart is what shows the user the
            # "finished successfully" banner with the log tail (RESULT_FILE -> /last_run_summary). 3.6.3 restarted only when
            # the code was stale, which silently dropped that banner (Axel 2026-12-07: "Du kannst nicht einfach Features
            # wegoptimieren") - so: always, also after a restart in the middle of the run.
            if _exit_code == 0:
                _cc_restart_pending = True
                _cc_restart_reason = "after_run"
                _write_result_file(had_critical_warnings=_had_critical_warnings)
                restart = True
    if restart:
        threading.Thread(target=_restart_control_center, daemon=True).start()


def _reattach_run():
    """At startup: is a run going on that a previous Control Center process started (it was restarted in the middle of the
    run)? Then show it again - log, progress, warnings - and follow it to its end, as if this process had started it. Also a
    run that ended while the Control Center was down is reported (RUN_RC_FILE is there)."""
    global _running, _exit_code, _lines, _phase_index, _reboot_needed, _last_action, _last_mode, _had_critical_warnings
    try:
        state = json.loads(RUN_STATE_FILE.read_text())
        pid = int(state["pid"])
    except (OSError, ValueError, KeyError, TypeError):
        return False
    alive = _pid_alive(pid) and _is_run_wrapper(pid)
    if not alive and not RUN_RC_FILE.exists():
        RUN_STATE_FILE.unlink(missing_ok=True)
        return False
    with _lock:
        _lines = []
        _running = True
        _exit_code = None
        _phase_index = -1
        _reboot_needed = None
        _had_critical_warnings = False
        _last_action = state.get("action")
        _last_mode = state.get("mode") or "full"
    threading.Thread(target=_follow_run, args=(pid,), kwargs={"reattached": True}, daemon=True).start()
    return True


def _current_pifinder_stellarmate_branch():
    """Best-effort - None if this isn't a git checkout or the command fails,
    which the branch-picker UI treats as "can't tell, show nothing"."""
    try:
        result = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "symbolic-ref", "--short", "-q", "HEAD"],
            capture_output=True, text=True, timeout=5,
        )
        branch = result.stdout.strip()
        return branch if result.returncode == 0 and branch else None
    except Exception:
        return None


def _read_first_line(path: Path):
    try:
        v = path.read_text().strip().splitlines()[0].strip()
    except (OSError, IndexError):
        return None
    return v or None


_CHANGELOG_RELEASE = re.compile(r"^## \[(\d+\.\d+\.\d+)\]")


def _pfsm_version(changelog: Path = None):
    """(version, unreleased) of this PiFinder_Stellarmate checkout, for the page header: the newest "## [x.y.z]" heading of the
    changelog, and whether "[Unreleased]" above it already has entries (a checkout between two releases). Read from the file, not
    from git: it is right without tags, in a copy and on any branch. (None, False) when there is no readable release heading."""
    try:
        text = (changelog or REPO_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None, False
    unreleased = False
    section = False
    for line in text.splitlines():
        release = _CHANGELOG_RELEASE.match(line)
        if release:
            return release.group(1), unreleased
        if line.startswith("## "):
            section = line.startswith("## [Unreleased]")
        elif section and line.startswith("- "):
            unreleased = True
    return None, False


def _nvme_system_info() -> dict:
    """Is this device booted from a non-default-labelled root (the NVMe/USB
    layout, label SM_ROOT_NVM)? A SMOS update can rewrite the boot
    configuration to LABEL=SM_ROOT, which such a system cannot find (seen
    2026-10-10, 2.3.0 -> 2.4.0): it then never boots again. Only a hint for
    the warning card - the fix is bin/smos-post-update.sh (issue #561)."""
    try:
        src = subprocess.run(["findmnt", "-no", "SOURCE", "/"], capture_output=True, text=True, timeout=3).stdout.strip()
        dev = src.split("[")[0]
        label = subprocess.run(["lsblk", "-no", "LABEL", dev], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return {"external_root": False, "root_label": None, "pre_reboot_hook": False}
    hook = subprocess.run(["systemctl", "is-active", "smos-pre-reboot-fix.service"], capture_output=True, text=True, timeout=3).stdout.strip() == "active"
    return {"external_root": label.startswith("SM_ROOT") and label != "SM_ROOT", "root_label": label or None, "pre_reboot_hook": hook}


def _smos_update_info() -> dict:
    """{current, recorded, pending}. A missing record (first start of a
    Control Center that predates this check) is initialized silently with the
    current version rather than raising a false alarm."""
    current = _read_first_line(SMOS_VERSION_FILE)
    recorded = _read_first_line(SMOS_VERSION_RECORD_FILE)
    if current and not recorded:
        try:
            SMOS_VERSION_RECORD_FILE.write_text(current + "\n")
            recorded = current
        except OSError:
            pass
    return {
        "current": current,
        "recorded": recorded,
        "pending": bool(current and recorded and current != recorded),
        "nvme": _nvme_system_info(),
        "running": _running_run_info(),
        "staged": _smos_staged_info(),
    }


SMOS_STEPS_DIR = Path.home() / ".local" / "state" / "pifinder_stellarmate" / "smos_steps"


def _running_subvol(mountinfo=Path("/proc/self/mountinfo")):
    """Subvolume of the running root (field 4 of the "/" line in mountinfo), e.g. "@system-2.5.0"."""
    try:
        for line in mountinfo.read_text().splitlines():
            f = line.split()
            if len(f) > 4 and f[4] == "/":
                return f[3].lstrip("/") or None
    except OSError:
        pass
    return None


def _root_resolvable(root, dev=Path("/dev")):
    """(ok, problem): does the root= of the next boot name a device that exists on this machine?"""
    kinds = {"LABEL": "by-label", "UUID": "by-uuid", "PARTUUID": "by-partuuid", "PARTLABEL": "by-partlabel"}
    if not root:
        return False, "no root= in the boot configuration"
    key, sep, value = root.partition("=")
    if sep and key in kinds:
        if (dev / "disk" / kinds[key] / value).exists():
            return True, ""
        return False, f"root={root}, but no disk with {key} {value} is attached"
    if root.startswith("/dev/"):
        return (True, "") if Path(root).exists() else (False, f"root={root} does not exist")
    return True, ""


def _smos_staged_info(cmdline=Path("/boot/cmdline.txt"), mountinfo=Path("/proc/self/mountinfo"), dev=Path("/dev"),
                      steps_dir=None):
    """A SMOS update installed but not booted yet (2026-12-07, Axel: ask for post-update and restore right after the
    update). Pi only: the next boot's subvolume (rootflags=subvol= in /boot/cmdline.txt) differs from the running one.
    x86 boots the update cleanly and is handled after the reboot. Read on every poll (one small file); None when there
    is nothing to show."""
    steps_dir = steps_dir or SMOS_STEPS_DIR
    try:
        text = cmdline.read_text()
    except OSError:
        return None
    m_sub = re.search(r"rootflags=\S*?subvol=/?([^,\s]+)", text)
    m_root = re.search(r"(?:^|\s)root=(\S+)", text)
    nxt = m_sub.group(1) if m_sub else None
    running = _running_subvol(mountinfo)
    if not nxt or not running or nxt == running or not nxt.startswith("@system-"):
        return None
    boot_ok, problem = _root_resolvable(m_root.group(1) if m_root else "", dev)
    # Only the post-update belongs before the reboot: the restore writes into the running (old) system and runs after
    # the reboot (2026-12-07, Pi 5).
    steps = {}
    for step in ("post_update",):
        try:
            fields = dict(kv.split("=", 1) for kv in (steps_dir / f"{nxt}.{step}").read_text().split() if "=" in kv)
            steps[step] = {"rc": int(fields.get("rc", "1")), "at": int(fields.get("at", "0"))}
        except (OSError, ValueError):
            steps[step] = None
    done = steps["post_update"] is not None and steps["post_update"]["rc"] == 0
    return {"next": nxt, "running_subvol": running, "next_version": nxt[len("@system-"):],
            "running_version": running[len("@system-"):] if running.startswith("@system-") else running,
            "root": m_root.group(1) if m_root else None, "boot_ok": boot_ok, "boot_problem": problem,
            "steps": steps, "ready": done and boot_ok}


def _running_run_info():
    """The restore/setup run going on right now, also one started outside the Control Center (shell, systemd-run, the
    post-update notice), or None. Lets the page show it instead of a button (2026-12-06, Axel: the restore must not be
    started a second time by accident)."""
    runs = run_detect.running_runs()
    if not runs:
        return None
    run = runs[0]
    # started by this Control Center (also by the process before a restart): the run writes into this Control Center's log
    managed = run["pid"] if _running and run["log"] == str(LOG_FILE) else None
    return {"pid": run["pid"], "script": run["script"], "log": run["log"], "managed": managed is not None,
            "text": run_detect.describe(run, managed),
            # every script running now: which step of the card is going on (post-update, restore)
            "scripts": sorted({r["script"] for r in runs})}


def _start_run(action, branch=None, mode=None):
    global _running, _exit_code, _process, _lines, _phase_index, _reboot_needed, _last_action, _last_mode, _had_critical_warnings
    with _lock:
        if _running:
            return False, "A run is already in progress."
        other = run_detect.running_runs()
        if other:
            return False, (f"{run_detect.describe(other[0])} - PID {other[0]['pid']}"
                           + (f", log {other[0]['log']}" if other[0]["log"] else "") + ". Wait until it has finished.")
        if _mode_action_running:
            return False, "A PiFinder mode switch is still in progress - wait for it to finish first."
        if _hwtest_running:
            return False, "A hardware test is still in progress - wait for it to finish first."
        if _reset_running:
            return False, "A reset is still in progress - wait for it to finish first."
        if _uninstall_running:
            return False, "An uninstall is still in progress - wait for it to finish first."
        _lines = []
        _running = True
        _exit_code = None
        _phase_index = -1
        _reboot_needed = None
        _had_critical_warnings = False
        _last_action = action
        _last_mode = mode or "full"
        if action == "restore":
            cmd = ["bash", str(RESTORE_SCRIPT)]
        elif action == "before_reboot":
            cmd = ["bash", str(BEFORE_REBOOT_SCRIPT)]
        else:
            cmd = ["bash", str(SETUP_SCRIPT), f"--action={action}"]
        if action != "restore" and branch:
            cmd.append(f"--branch={branch}")
        if action != "restore" and mode and mode != "full":
            cmd.append(f"--mode={mode}")
        # PFSM_CC_MANAGED_RUN tells the script's own final "restart the
        # Control Center" line (see its own comment) that THIS run is being
        # tracked by _follow_run()/_cc_restart_pending below - it must
        # skip its own restart and leave that to the already-correct, graceful
        # mechanism (which waits for proc.wait(), writes the result file, and
        # tells the frontend via "restarting": true) rather than racing it.
        # Found live (2026-09-12): the script's unconditional restart killed
        # this very Python process's reader thread mid-readline (before
        # proc.wait() ever returned), so _cc_restart_pending never got set -
        # the freshly restarted process came up with phase_index/running/
        # exit_code all reset, and the frontend just saw the run vanish into
        # "Idle" instead of the proper restarting/success handoff. A run
        # started outside the Control Center (plain CLI/SSH) has no such
        # process to race against - PFSM_CC_MANAGED_RUN is simply absent
        # there, so the script's own restart still fires unconditionally,
        # same guarantee as before.
        env = dict(os.environ, PFSM_CC_MANAGED_RUN="1")
        # The run writes into LOG_FILE, not into a pipe to this process: the setup may restart this Control Center in the
        # middle of the run (bin/cc_restart.sh, when its self-update or branch switch changed the Control Center's code), and
        # a pipe would break then (SIGPIPE, seen 2026-08-01). KillMode=process keeps the run alive across that restart; the
        # new process picks it up from RUN_STATE_FILE (_reattach_run). PFSM_CC_REATTACH tells the setup this Control Center
        # can do that; PFSM_CC_CODE_HEAD is the code this process loaded.
        env["PFSM_CC_REATTACH"] = "1"
        env["PFSM_CC_CODE_HEAD"] = _CC_CODE_HEAD or ""
        RUN_RC_FILE.unlink(missing_ok=True)
        wrapper = ['bash', '-c', 'rc_file="$1"; shift; "$@"; rc=$?; echo "$rc" > "$rc_file.tmp" && mv -f "$rc_file.tmp" "$rc_file"; exit "$rc"',
                   RUN_WRAPPER_NAME, str(RUN_RC_FILE)] + cmd
        with open(LOG_FILE, "w") as log_out:
            _process = subprocess.Popen(
                wrapper,
                cwd=str(REPO_ROOT),
                stdin=subprocess.DEVNULL,
                stdout=log_out,
                stderr=subprocess.STDOUT,
                env=env,
                start_new_session=True,
            )
        try:
            tmp = RUN_STATE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"pid": _process.pid, "action": action, "mode": _last_mode, "started_at": time.time()}))
            os.replace(tmp, RUN_STATE_FILE)
        except OSError:
            pass
        threading.Thread(target=_follow_run, args=(_process.pid, _process), daemon=True).start()
    return True, None


def _do_reboot():
    time.sleep(1)  # give the HTTP response a moment to reach the browser
    subprocess.run(["sudo", "reboot"])


def _do_poweroff():
    # Deliberately a separate function/route from _do_shutdown() below, which
    # only stops this GUI's own web server process - this one powers off the
    # whole Pi, matching the "Shutdown Pi" button (distinct from "Close Setup").
    time.sleep(1)  # give the HTTP response a moment to reach the browser
    subprocess.run(["sudo", "poweroff"])


_server = None  # set in main(); used by /shutdown to stop serve_forever()


UNINSTALL_SCRIPT = REPO_ROOT / "bin" / "uninstall_pifinder_stellarmate.sh"


_uninstall_running = False  # True while an Uninstall run is in flight
_uninstall_lines = []  # progress log, shown in the shared Terminal tile


def _do_uninstall():
    # This server process runs from inside the very directory tree being
    # deleted (~/PiFinder_Stellarmate) - --selfmove copies the uninstall
    # script to /tmp first and continues from there, so the removal of this
    # repo (and this server's own pifinder-control-center.service) survives
    # this process's own directory disappearing out from under it. See the
    # script's own --selfmove header comment for the full rationale.
    #
    # Streams into _uninstall_lines exactly like _run_reset() (found live,
    # 2026-08-01, user: "der User muss sehen, was passiert") - the bulk of
    # the real work (stopping/disabling/removing units incl. this server's
    # own pifinder-control-center.service, removing INDI drivers, deleting
    # ~/PiFinder) runs in *this* subprocess, before --selfmove hands off to
    # the detached /tmp copy that deletes ~/PiFinder_Stellarmate itself -
    # that final step is no longer observable here once this process's own
    # unit gets stopped partway through, same as it always was; this only
    # changes how the part that IS still running gets surfaced (Popen +
    # incremental read instead of blocking subprocess.run(), same child
    # process either way - no change to what actually runs or how/when it
    # can get signaled).
    global _uninstall_running
    time.sleep(1)  # give the HTTP response a moment to reach the browser
    try:
        proc = subprocess.Popen(
            ["bash", str(UNINSTALL_SCRIPT), "--selfmove"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        for line in iter(proc.stdout.readline, ""):
            with _lock:
                _uninstall_lines.append(line.rstrip("\n"))
        proc.wait()
    except Exception:
        pass
    finally:
        with _lock:
            _uninstall_running = False


def _run_reset():
    """Runs bin/uninstall_pifinder_stellarmate.sh --reset via Popen, streaming
    output into _reset_lines line-by-line so it shows live in the shared
    Terminal tile (like Install/Update/Test Hardware) - unlike the previous
    _do_reset(), which blocked on subprocess.run(capture_output=True) and
    only reported the result via a browser alert() at the end, with nothing
    visible in the terminal while it ran (found live during TC-PFSM-84-01,
    user: "There is no Terminal output at all"). --reset only touches
    ~/PiFinder's own venv/build state, never this repo's own directory -
    unlike _do_uninstall(), safe to run directly, no --selfmove/self-deletion
    concern."""
    # try/finally is load-bearing - see _run_hardware_test()'s comment for
    # why (found live 2026-08-01: the same missing-try/finally bug, there in
    # _run_hardware_test(), permanently locked out every other mutex-guarded
    # action). Popen()/readline() throwing here is less likely than a real
    # hardware check throwing, but "less likely" isn't "impossible."
    global _reset_running, _reset_exit_code
    try:
        proc = subprocess.Popen(
            ["bash", str(UNINSTALL_SCRIPT), "--reset"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        for line in iter(proc.stdout.readline, ""):
            with _lock:
                _reset_lines.append(line.rstrip("\n"))
        proc.wait()
        with _lock:
            _reset_exit_code = proc.returncode
    except Exception as e:
        with _lock:
            _reset_lines.append(f"[setup GUI] internal error: {e}")
            _reset_exit_code = -1
    finally:
        with _lock:
            _reset_running = False


def _do_shutdown():
    time.sleep(1)  # give the HTTP response a moment to reach the browser
    # Persist "should NOT run after a reboot" the same way starting it (via
    # launch_setup_gui.sh's `systemctl enable --now`) persists "should run" -
    # mirrors systemd's own enabled-state instead of a separate flag file.
    # Best-effort: a failure here shouldn't block the actual shutdown below.
    subprocess.run(["sudo", "systemctl", "disable", "pifinder-control-center.service"])
    if _server is not None:
        _server.shutdown()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass  # keep the terminal quiet; the browser is the UI

    def _send_401(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", f'Basic realm="{AUTH_REALM}"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _require_auth(self):
        """Checks HTTP Basic Auth against the stellarmate account's own
        password via PAM. Sends the 401 challenge itself and returns False
        if missing/invalid; caller should return immediately in that case.

        Rate-limited per client IP: after _AUTH_LOCKOUT_THRESHOLD *confirmed
        wrong-password* attempts within _AUTH_LOCKOUT_WINDOW seconds,
        further attempts are rejected immediately without calling PAM at
        all. Only counts requests that actually included a password AND
        got it wrong (never the plain "no Authorization header at all"
        case - see _auth_failures' own comment). The PAM call itself is
        additionally gated by _auth_semaphore, capping how many can run
        concurrently regardless of outcome - see that semaphore's own
        comment for why: an earlier version counted every *attempt* before
        knowing whether it would succeed, which under this page's ~15
        concurrent polling loops false-locked-out the *correct* password
        purely from concurrent timing, not from it actually being wrong -
        reproduced live (entering the right password worked, then locked
        out again a few seconds later, repeatedly)."""
        header = self.headers.get("Authorization", "")
        password = None
        if header.startswith("Basic "):
            try:
                decoded = base64.b64decode(header[len("Basic "):]).decode("utf-8")
                _, _, password = decoded.partition(":")
            except Exception:
                password = None

        if password is None:
            self._send_401()
            return False

        client_ip = self.client_address[0]
        now = time.monotonic()
        with _lock:
            count, first_failure = _auth_failures.get(client_ip, (0, now))
            if now - first_failure >= _AUTH_LOCKOUT_WINDOW:
                count, first_failure = 0, now
            if count >= _AUTH_LOCKOUT_THRESHOLD:
                self._send_401()
                return False

        digest = _auth_cache_digest(AUTH_USER, password)
        if _auth_cache_hit(digest, now):
            # A remembered success is still a success: it clears this client's failure count, as a PAM check does. Without
            # this, one stale tab with an old password locked out the open page with the right one.
            with _lock:
                _auth_failures.pop(client_ip, None)
            return True
        with _auth_semaphore:
            # Another request may have checked the same password while this one waited for the semaphore.
            ok = _auth_cache_hit(digest, time.monotonic()) or pam_auth.verify_password(AUTH_USER, password)

        if ok:
            _auth_cache_store(digest, time.monotonic())
            with _lock:
                _auth_failures.pop(client_ip, None)
            return True

        with _lock:
            count, first_failure = _auth_failures.get(client_ip, (0, now))
            if now - first_failure >= _AUTH_LOCKOUT_WINDOW:
                count, first_failure = 0, now
            _auth_failures[client_ip] = (count + 1, first_failure)
        self._send_401()
        return False

    def _client_id(self):
        """The requesting client's self-chosen id (status_page.html:
        CC_CLIENT_ID, a UUID stored in localStorage) - the fetch() wrapper
        near the top of that file's <script> sends it as a header on every
        request; the /api/host/* endpoints also accept it as a query param
        since navigator.sendBeacon() (used to release the lease on page
        unload) can't set custom headers."""
        header = self.headers.get("X-CC-Client-Id")
        if header:
            return header
        qs = parse_qs(urlparse(self.path).query)
        return qs.get("client_id", [""])[0] or None

    def _require_host(self):
        """Gate for mutating (POST) endpoints - see _host_lock's own module-
        level comment. Sends its own error response and returns False if
        this request's client doesn't currently hold the lease; caller
        should return immediately in that case."""
        client_id = self._client_id()
        if not client_id:
            self._send_json({"success": False, "error": "missing client id - reload the page"}, status=428)
            return False
        if not _host_status(client_id)["is_host"]:
            self._send_json(
                {"success": False, "error": "This Control Center is currently controlled by another client - "
                                             "use “Take control” if that session is gone."},
                status=409,
            )
            return False
        return True

    def _control_host_write(self, action):
        """The PiFinder Client's side of the write path (control_host_link.py). The login was checked in do_POST."""
        if _pifinder_role_choice != "client":
            self._send_json({"success": False, "code": control_host_link.NOT_CLIENT,
                             "error": "this computer is not set to the role PiFinder Client"}, status=409)
            return
        handler = _CONTROL_HOST_ACTIONS.get(action)
        if handler is None:
            self._send_json({"success": False, "code": "unknown_action", "error": "unknown action '%s'" % action}, status=400)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if length else {}
        except (ValueError, OSError):
            self._send_json({"success": False, "code": "bad_body", "error": "the request body is not JSON"}, status=400)
            return
        self._send_json(handler(body if isinstance(body, dict) else {}))

    def _send_json(self, obj, status=200):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        # /state and /log (the only _send_json callers reachable without
        # auth, see _require_auth()) are meant to be freely reachable on the
        # LAN - CORS headers don't change that, they just let PiFinder's own
        # "PFSM" page (served from a different port, hence a
        # different origin) read the response via fetch().
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _send_file(self, path, content_type, no_cache=False):
        if not path.is_file():
            self.send_error(404)
            return
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if no_cache:
            # Found live (2026-09-12): a 404 response (this route genuinely
            # didn't exist yet on an older, not-yet-restarted process) can
            # get cached by the browser and keep being served on a plain
            # reload even once the route exists - same class of staleness
            # as "/"'s own Cache-Control above, just for an image route
            # instead of the page itself. Not applied to every _send_file()
            # call - most of them (logos etc.) never change and benefit from
            # the default caching.
            self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)

        # /api/uninstall_log exempted like /state and /log: the PAM check
        # inside _require_auth() adds real latency per request, and every
        # millisecond matters here specifically - this server stops its own
        # systemd unit partway through an uninstall run, so a slower/
        # authenticated poll has a worse chance of completing at all before
        # the connection drops (found live 2026-08-01).
        if parsed.path not in ("/state", "/log", "/page_version", "/api/uninstall_log") and not self._require_auth():
            return

        if parsed.path == "/page_version":
            self._send_json({"version": _page_version()})
            return

        if parsed.path == "/last_run_summary":
            self._send_json(_consume_result_file())
            return

        if parsed.path == "/api/host/status":
            self._send_json(_host_status(self._client_id()))
            return

        if parsed.path == "/":
            body = STATUS_PAGE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            # This page's JS/HTML has changed repeatedly across sessions -
            # a browser caching a stale copy after an update makes fixed
            # bugs look like they're still there (e.g. a renamed route the
            # cached JS still links to). Never worth caching for a page
            # that's only open during an active install/update anyway.
            self.send_header("Cache-Control", "no-store, must-revalidate")
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/help.html":
            self._send_file(HELP_PAGE, "text/html; charset=utf-8")
            return

        if parsed.path == "/pifinder.jpg":
            self._send_file(PIFINDER_IMAGE, "image/jpeg")
            return

        if parsed.path == "/avvp_logo.png":
            self._send_file(AVVP_LOGO, "image/png")
            return

        if parsed.path == "/heyapos_logo.png":
            self._send_file(HEYAPOS_LOGO, "image/png")
            return

        if parsed.path == "/project_logo.png":
            self._send_file(PROJECT_LOGO, "image/png")
            return

        if parsed.path == "/project_icon.png":
            self._send_file(PROJECT_ICON, "image/png")
            return

        if parsed.path == "/pifinder_welcome_blue.png":
            self._send_file(PIFINDER_WELCOME_IMAGE_BLUE, "image/png", no_cache=True)
            return

        if parsed.path == "/pifinder_welcome_red.png":
            self._send_file(PIFINDER_WELCOME_IMAGE_RED, "image/png", no_cache=True)
            return

        if parsed.path == "/api/compat_check":
            # bin/compat_check.py (read-only): does what PFSM built still fit the system? Cached for a minute,
            # the checks start a few processes (ldd, pacman, qdbus6).
            global _compat_cache
            now = time.time()
            if _compat_cache is None or now - _compat_cache[0] > 60:
                try:
                    proc = subprocess.run(
                        ["python3", str(REPO_ROOT / "bin" / "compat_check.py"), "--json"],
                        capture_output=True, text=True, timeout=30,
                    )
                    _compat_cache = (now, json.loads(proc.stdout))
                except (OSError, subprocess.TimeoutExpired, ValueError) as e:
                    _compat_cache = (now, {"status": "unknown", "checks": [], "error": str(e)})
            self._send_json(_compat_cache[1])
            return

        if parsed.path == "/api/smos_update_status":
            self._send_json(_smos_update_info())
            return

        if parsed.path == "/state":
            with _lock:
                running = _running
                exit_code = _exit_code
                phase_index = _phase_index
                reboot_needed = _reboot_needed
                last_action = _last_action
                restarting = _cc_restart_pending
                restart_reason = _cc_restart_reason
                phases = PHASES_INDI_ONLY if _last_mode == "indi_only" else PHASES
                mode_action_running = _mode_action_running
                hwtest_running = _hwtest_running
                reset_running = _reset_running
                uninstall_running = _uninstall_running
            self._send_json(
                {
                    "existing_install": PIFINDER_DIR.is_dir(),
                    "running": running,
                    "exit_code": exit_code,
                    "phase_index": phase_index,
                    "phase_total": len(phases),
                    "phase_label": phases[phase_index] if phase_index >= 0 else None,
                    "phases": phases,
                    "setup_script_path": str(SETUP_SCRIPT),
                    "ips": _get_all_ips(),
                    "port": PORT,
                    # #268: shown prominently in the sticky header - lets
                    # multiple open tabs/devices be told apart at a glance,
                    # not just by IP in the URL bar.
                    "hostname": socket.gethostname(),
                    "device_type": _get_device_type(),
                    "pfsm_version": _pfsm_version()[0],
                    "pfsm_unreleased": _pfsm_version()[1],
                    "smos_version": _read_first_line(SMOS_VERSION_FILE),
                    "maintenance_mode_since": _maintenance_mode_since,
                    "sim_mismatch_ever_resolved": _sim_mismatch_ever_resolved,
                    "pifinder_service_auto_stopped_for_remote": (
                        _pifinder_service_auto_stopped_for_remote if not _pifinder_service_notice_dismissed else None
                    ),
                    "pifinder_host_guard": _host_guard.state and _host_guard.state["host"],
                    "indiserver_hung": _indiservers.hung(),
                    # _autostart_cold_profile()'s own "gave up" escalation -
                    # only meaningful together, so the frontend can name the
                    # profile in its notice.
                    "cold_profile_start_gave_up": _cold_profile_start_gave_up,
                    "cold_profile_client_unreachable": _cold_profile_client_unreachable,
                    "last_known_active_profile": _last_known_active_profile,
                    # Found live (2026-09-13): missing here the whole time -
                    # every "/state says X is None" diagnostic read during
                    # tonight's per-role-profile-memory debugging was reading
                    # a field that was simply absent from this response, not
                    # necessarily reflecting the real in-memory/persisted
                    # value (cross-checked against .mount_bridge_desired_
                    # state.json directly, which had correct non-None values
                    # at the same moment this endpoint reported them as
                    # missing).
                    "pifinder_role_choice": _pifinder_role_choice,
                    "last_known_host_profile": _last_known_host_profile,
                    "last_known_client_profile": _last_known_client_profile,
                    "reboot_needed": reboot_needed,
                    "action": last_action,
                    "current_branch": _current_pifinder_stellarmate_branch(),
                    "restarting": restarting,
                    "restart_reason": restart_reason,
                    # Diagnostic - lets a stuck mutex guard (any action
                    # rejected with "X is in progress" when nothing visibly
                    # is) be root-caused from the outside instead of guessed
                    # at (found live, 2026-08-01: a rejected Uninstall click
                    # with no way to tell which flag was actually stuck).
                    "mode_action_running": mode_action_running,
                    "hwtest_running": hwtest_running,
                    "reset_running": reset_running,
                    "uninstall_running": uninstall_running,
                }
            )
            return

        if parsed.path == "/api/pifinder_name_search":
            qs = parse_qs(parsed.query)
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"active": False}, status=400)
                return
            self._send_json({"active": name_entry.is_name_search(_pifinder_ui_state(qs.get("port", [""])[0], host))})
            return

        if parsed.path == "/api/system_load":
            qs = parse_qs(parsed.query)
            host = qs.get("host", [""])[0]
            # Control host's own CPU/Temp proxy (category 2b) - direct
            # feedback (2026-09-13): "auf dem CH brauche ich sowohl die
            # lokalen als auch die remote Werte" - this route stays local-only
            # when host is omitted (the common case, and this device's own
            # reading in the Control host case too), only proxies when the
            # frontend explicitly asks for the mirrored device's own load.
            if host:
                if not _valid_pifinder_host(host):
                    self._send_json({"error": f"invalid host '{host}'"}, status=400)
                    return
                # Read straight off "PiFinder LX200"'s own PIFINDER_SYSTEM_LOAD
                # INDI property instead of the old Control-Center-to-Control-
                # Center proxy (2026-09-15) - see _pifinder_lx200_indi_status()'s
                # own docstring.
                status = _pifinder_lx200_indi_status(host)
                if status is None:
                    self._send_json({
                        "load1": None, "load5": None, "load15": None, "cpu_count": None,
                        "ratio1": None, "percent": None, "temp_c": None, "high": False,
                    })
                    return
                ratio1 = (status["percent"] / 100) if status["percent"] is not None else None
                self._send_json({
                    "load1": status["load1"], "load5": status["load5"], "load15": status["load15"],
                    "cpu_count": status["cpu_count"], "ratio1": ratio1, "percent": status["percent"],
                    "temp_c": status["temp_c"],
                    "high": ratio1 is not None and ratio1 >= _SYSTEM_LOAD_HIGH_RATIO,
                })
                return
            self._send_json(_system_load_status())
            return

        if parsed.path == "/api/pifinder_mode":
            # Control host's own view of the mirrored device's role choice
            # (docs/concepts/pifinder_client_role_and_indi_setup_review.md,
            # section 5 point 4) - proxies to the remote CC's own
            # /api/pifinder_mode (same category 2b machinery as Camera/IMU/
            # orientation/CPU) instead of reading anything locally, since
            # every field this endpoint returns (mode/pifinder_role_choice/
            # etc.) describes whichever device answers it. Local behavior
            # (no ?host=) is completely unchanged.
            qs = parse_qs(parsed.query)
            host = qs.get("host", [""])[0]
            if host:
                if not _valid_pifinder_host(host):
                    self._send_json({"error": f"invalid host '{host}'"}, status=400)
                    return
                proxied = _cc_proxy_get(host, "/api/pifinder_mode", self.headers.get("Authorization"))
                self._send_json(proxied or {
                    "mode": None, "transitioning": False, "error": None, "target": None,
                    "real_service_state": None, "pifinder_role_choice": None,
                })
                return
            self._send_json(_current_pifinder_mode_snapshot())
            return

        if parsed.path == "/api/remote_mount_bridge_coupling":
            # Control host only - whether the mirrored PiFinder's OWN device
            # also runs its own local "PiFinder Mount Bridge" with an active,
            # steering coupling mode. Found live (2026-09-20): a remote
            # PiFinder in "PiFinder host" role can (by that role's own
            # design - "with its own mount coupling here too") run a fully
            # independent local Mount Bridge/mount at the same time this
            # Control Host couples to the very same PiFinder - PiFinder is
            # NOT purely read-only from a Bridge's perspective (a confirmed
            # external reposition gets pushed back into it, see
            # docs/concepts/mount_bridge_reposition_detection.md), so two
            # independently-coupled Bridges can end up cross-talking through
            # PiFinder as a shared position sink, each thinking the other's
            # mount motion/glitch is a real external reposition of ITS OWN
            # target. Reads "PiFinder Mount Bridge"'s own properties directly
            # off the remote host's indiserver (2026-09-15 pattern - see
            # _pifinder_lx200_indi_status()'s own docstring - no CC-to-CC
            # HTTP/password needed, same as /api/system_load?host=).
            # MODE_VERIFY_ALERT is deliberately not flagged - it never writes
            # back to the mount or to PiFinder (TE-5, bm pifinder-stellarmate/
            # 00162), so it carries none of this risk.
            qs = parse_qs(parsed.query)
            host = qs.get("host", [""])[0]
            if not host or not _valid_pifinder_host(host):
                self._send_json({"error": f"invalid host '{host}'"}, status=400)
                return
            try:
                status = indi_client.mount_bridge_status(host=host)
            except indi_client.INDIClientError:
                status = None
            coupling_mode = status.get("coupling_mode") if status else None
            active = bool(
                status and status.get("running") and status.get("bridge_connected")
                and coupling_mode in ("MODE_GOTO_FORWARD", "MODE_AUTO_CORRECT")
            )
            self._send_json({"active": active, "coupling_mode": coupling_mode if active else None})
            return

        if parsed.path == "/api/display_bridge":
            self._send_json({"enabled": _lcd_overlay_active()})
            return

        if parsed.path == "/api/keyboard_bridge":
            self._send_json({"running": _keyboard_bridge_running()})
            return

        if parsed.path == "/api/control_host_attached":
            # Other computers connected to this device's INDI server, e.g. a Control host using its PiFinder. Asked before the
            # switch back to "PiFinder host".
            hosts = {c["host"] for c in control_host_guard.links()[1] if not control_host_guard.is_local(c["host"])}
            self._send_json({"hosts": sorted(hosts)})
            return
        if parsed.path == "/api/mount_bridge_status":
            # Phase 1 of the Mount Bridge web integration (see
            # docs/concepts/mount_bridge_web_integration.md) - read-only
            # snapshot via indi_client.py's minimal INDI client, talking
            # directly to indiserver (default 127.0.0.1:7624). Coupling
            # mode/drift are only ever populated once the device is
            # actually connected (BRIDGE_MODE/DRIFT_STATUS aren't defined
            # by the driver until then - verified against
            # indi_pifinder_bridge's own updateProperties()) - "running":
            # true with everything else null/None is the normal, expected
            # shape for "loaded but not yet connected", not a bug.
            global _mb_last_running
            try:
                # Longer timeout than indi_client's own default (3.0s/1.5s) -
                # deliberately scoped to ONLY this passive, periodic
                # background poll (called every 20s from the frontend, see
                # setInterval in status_page.html), not the module-wide
                # DEFAULT_TIMEOUT every interactive action (Connect/
                # Disconnect, driver toggles, coupling changes) also relies
                # on - those stay snappy on a genuine failure. Found live
                # (2026-07-29): indiserver occasionally takes longer than 3s
                # to answer a getProperties request for "PiFinder Mount
                # Bridge" specifically while it's busy relaying a burst of
                # unrelated property updates from the mount driver - proven
                # harmless via direct polling of the same properties during
                # several live occurrences (Mount Bridge's own drift
                # computation, and the underlying PiFinder/mount position
                # data, kept updating throughout; Ekos was seen actively
                # correcting the mount at the same moment this poll came back
                # empty). Not a real disconnect, just this poll's own
                # patience being too short for an otherwise-healthy system.
                status = indi_client.mount_bridge_status(
                    timeout=indi_client.TIMEOUT_BACKGROUND_POLL,
                    device_timeout=indi_client.DEVICE_TIMEOUT_BACKGROUND_POLL,
                )
            except indi_client.INDIClientError as e:
                # Direct feedback (2026-09-20, issue #506): this used to report
                # {"running": False, ...} - the frontend treats "running": false
                # as a CONFIRMED fact ("false here is a confirmed answer, not a
                # miss", see updateMbStatus()'s own comment) and blanks the
                # whole diagram/badges accordingly. But an INDIClientError here
                # just means this one poll couldn't reach indiserver (e.g.
                # issue #385's periodic stall) - the driver process itself is
                # typically still healthy the whole time (see bm 00089 §9).
                # "running": None (neither true nor false) instead falls into
                # the frontend's existing "genuinely couldn't tell" path
                # (mbStatusMissStreak), which pulses the unconfirmed dot and
                # keeps the last known state instead of wiping it.
                status = {"running": None, "error": str(e)}
                _mb_log(f"status check failed: {e}")
            if status.get("running") != _mb_last_running:
                _mb_log(
                    "Mount Bridge status changed: running={} bridge_connected={} "
                    "active_mount={}".format(
                        status.get("running"), status.get("bridge_connected"), status.get("active_mount")
                    )
                )
                _mb_last_running = status.get("running")
            if status.get("running") is True:
                try:
                    status["mount_silence"] = _mount_silence_for(status)
                except Exception as e:  # a diagnostic must never break the poll
                    _mb_log(f"mount silence check failed: {e}")
            self._send_json(status)
            return

        if parsed.path == "/api/simulator_startup_source":
            # Read-only snapshot of "PiFinder Simulator"'s own
            # STARTUP_DEFAULT_SOURCE text property (indi_pifinder_simulator's
            # maybeApplyStartupDefault(), 2026-09-09) - lets the no-solve
            # banner warn when the Full-Simulation "sky truth" device landed
            # nowhere near the mount (no snoop yet, or nothing safe found
            # nearby) rather than silently looking fine because *a* real star
            # was picked. Only meaningful in Full Simulation - "PiFinder
            # Simulator" doesn't exist as a device otherwise, so a failed
            # read here (device not present) is the normal, expected case on
            # Real Hardware, not an error.
            try:
                props = indi_client.get_properties(device="PiFinder Simulator", timeout=3.0)
                source = (
                    props.get("PiFinder Simulator", {})
                    .get("STARTUP_DEFAULT_SOURCE", {})
                    .get("elements", {})
                    .get("SOURCE")
                )
                self._send_json({"source": source})
            except Exception:
                self._send_json({"source": None})
            return

        if parsed.path == "/api/mount_bridge_drift":
            # Fast, best-effort companion to /api/mount_bridge_status above -
            # added because tying the drift readout to that endpoint's 20s
            # cadence (deliberately slow, see the comment above) made it feel
            # "sluggish" and out of sync with the mount's actual movement
            # (live feedback, 2026-07-29). Polled every few seconds from the
            # frontend (see refreshMbDrift() in status_page.html); a miss
            # here just skips one number update - it never touches the
            # connection-status miss-streak/unconfirmed gate, so a short
            # timeout is fine and doesn't risk reintroducing the flapping
            # that the longer timeout above was chosen to avoid.
            try:
                drift = indi_client.mount_bridge_drift()
            except indi_client.INDIClientError as e:
                drift = {"running": False, "error": str(e)}
            self._send_json(_add_client_position(drift))
            return

        if parsed.path == "/api/pifinder_mount_apart":
            # For the sync confirmation: how far PiFinder's reported position (camera, motion sensor or set) is from the mount's.
            try:
                apart = indi_client.pifinder_mount_apart_arcmin()
            except indi_client.INDIClientError:
                apart = None
            self._send_json({"apart_arcmin": apart})
            return

        if parsed.path == "/api/clock_status":
            # Polled every 30 s by the page: the time stamp under the Sky and the time-and-location notice. See
            # clock_status.py for what can and cannot be seen. ?recheck=1: the user asked - read everything anew, no debounce.
            query = parse_qs(parsed.query)
            self._send_json(_clock_check(query.get("recheck", ["0"])[0] == "1", self.headers.get("Authorization"),
                                         local_only=query.get("local", ["0"])[0] == "1"))
            return

        if parsed.path == "/api/extra_packages_status":
            # The user's extra package list (extra_packages.py): the link bin/package.list @includes, its packages, the
            # former ~/bin/package.list. check=1 also marks packages not in this device's package databases.
            check = parse_qs(parsed.query).get("check", ["0"])[0] == "1"
            self._send_json(extra_packages.status(check=check))
            return

        if parsed.path == "/api/extra_packages_browse":
            # File picker for the extra package list: one folder on this device (path=...; empty: where the list lies).
            self._send_json(extra_packages.browse(parse_qs(parsed.query).get("path", [""])[0]))
            return

        if parsed.path == "/api/catalog_images_status":
            # PiFinder's object images (catalog_images.py): how many are on disk, which copy runs, its progress. scan=1 also lists
            # folders to copy from (USB drives, the SMB share "Pictures") and USB drives to copy to.
            scan = parse_qs(parsed.query).get("scan", ["0"])[0] == "1"
            self._send_json(catalog_images.status(scan=scan))
            return

        if parsed.path == "/api/gsc_sim_status":
            # The "Real hardware + GSC simulation" mode (gsc_sim.py): whether the sky follower runs, whether PiFinder is in Test
            # Mode and solving, and what this device can do at all. Polled by the mode tile.
            self._send_json(gsc_sim.status(heal=True))
            return

        if parsed.path == "/api/truth_injector_status":
            # Polled by the toggle button's own status dot - reports the
            # user's last desired state plus whether the process is
            # actually, currently alive right now, so the GUI can show
            # "should be on but died" (red) distinctly from "on and
            # confirmed alive" (green), not just a single on/off bit.
            # "device" (2026-08-30): which device it's actually feeding from
            # right now - None until first started this process lifetime.
            # Surfacing this was the missing piece that would have caught
            # live that "Full Simulation" was mirroring the mount instead of
            # using an independent PiFinder truth, instead of that only
            # being found by tracing server logs after the fact.
            with _truth_injector_lock:
                self._send_json({
                    "desired": _truth_injector_desired,
                    "alive": _truth_injector_alive(),
                    "device": _truth_injector_device,
                })
            return

        if parsed.path == "/api/webmanager/profiles":
            # Phase 2 of the Mount Bridge web integration (see
            # docs/concepts/mount_bridge_web_integration.md) - UC3 (profile
            # selection, read-only list) + server running-state, so the
            # frontend can show which profile is actually active right now.
            try:
                profiles = webmanager_client.list_profiles()
                status = webmanager_client.server_status()
            except webmanager_client.WebManagerError as e:
                self._send_json({"error": str(e)}, status=502)
                return
            self._send_json(
                {
                    "profiles": [p.get("name") for p in profiles],
                    "running": status["running"],
                    "active_profile": status["active_profile"],
                }
            )
            return

        if parsed.path == "/api/webmanager/pifinder_drivers":
            # UC4/UC5 groundwork: whether PiFinder LX200 / Mount Bridge are
            # currently in the given profile - drives the two toggle
            # buttons' checked state.
            qs = parse_qs(parsed.query)
            profile = qs.get("profile", [""])[0]
            if not profile:
                self._send_json({"error": "missing 'profile' query param"}, status=400)
                return
            try:
                status = webmanager_client.pifinder_driver_status(profile)
                # Direct feedback (2026-09-27): the Web Manager can only load
                # ONE drivers.xml per profile (System OR Flatpak, live-verified:
                # a profile with any PiFinder driver launches EVERY driver in
                # it from System, regardless of the Driver Source dropdown) -
                # our custom drivers only exist in the System catalog, so any
                # profile that needs them can never actually benefit from
                # Flatpak-only extras (e.g. GSC-based star simulation) no
                # matter what the dropdown shows. Surfacing this as a general,
                # always-checked condition rather than a one-off GSC check,
                # since more such gaps may turn up later - see
                # _known_system_vs_flatpak_gaps()'s own docstring.
                status["any_pifinder_driver"] = bool(
                    status.get("has_lx200") or status.get("has_bridge") or status.get("has_simulator")
                )
                status["known_gaps"] = _known_system_vs_flatpak_gaps()
                self._send_json(status)
            except webmanager_client.WebManagerError as e:
                self._send_json({"error": str(e)}, status=502)
            return

        if parsed.path == "/api/webmanager/other_drivers":
            # Phase 3 (UC5): candidates for "which loaded driver is the
            # mount" - every profile driver except the two PiFinder ones,
            # each now flagged is_telescope so the frontend can auto-select
            # an unambiguous single candidate (see other_profile_drivers()'s
            # own docstring for the one real exception this needs to
            # account for).
            qs = parse_qs(parsed.query)
            profile = qs.get("profile", [""])[0]
            if not profile:
                self._send_json({"error": "missing 'profile' query param"}, status=400)
                return
            try:
                self._send_json({"drivers": webmanager_client.other_profile_drivers(profile)})
            except webmanager_client.WebManagerError as e:
                self._send_json({"error": str(e)}, status=502)
            return

        if parsed.path == "/api/profile_health":
            # Direct request (2026-09-16): "Jedes CC prüft sein Profil, ob es
            # überhaupt ordentlich funktioniert und sich verbindet." Concrete
            # trigger: a live-found case where a profile meant to be a clean
            # PFSM simulation profile had picked up a PlayerOne CCD and an
            # OnStep driver alongside the expected PiFinder ones - nothing in
            # this codebase would have surfaced that on its own; a user had
            # to notice it by eye. This is the local half only - each CC
            # checking ITS OWN active profile. Reporting this to a Control
            # Host ("CH Status"/"Client Status", centrally queried) is
            # deliberately not wired up yet - that only matters once CH-mode
            # testing actually starts (currently Host-mode-only per direct
            # instruction), see basic-memory pifinder-stellarmate/00161.
            # Live query, not _last_known_active_profile - found live
            # 2026-09-19: "das CC spiegelt die Wahrheit wieder" - this
            # endpoint's whole job is checking whatever profile is
            # ACTUALLY active right now, not whichever one was last
            # remembered (which can be a different, superseded profile,
            # e.g. after switching to an ad-hoc test profile in Ekos).
            try:
                profile = webmanager_client.server_status().get("active_profile")
            except webmanager_client.WebManagerError as e:
                self._send_json({"checked": False, "error": f"Web Manager unreachable: {e}"})
                return
            if not profile:
                self._send_json({"checked": False, "error": "no active profile"})
                return
            try:
                driver_status = webmanager_client.pifinder_driver_status(profile)
                other = webmanager_client.other_profile_drivers(profile)
            except webmanager_client.WebManagerError as e:
                self._send_json({"checked": False, "profile": profile, "error": str(e)})
                return
            issues = []
            devices = {}
            for label, present in (
                ("PiFinder LX200", driver_status["has_lx200"] and not driver_status["lx200_remote"]),
                ("PiFinder Mount Bridge", driver_status["has_bridge"]),
                ("PiFinder Simulator", driver_status["has_simulator"]),
            ):
                if not present:
                    continue
                try:
                    vector = indi_client.get_properties(
                        device=label, timeout=indi_client.TIMEOUT_QUICK_RETRY
                    ).get(label, {}).get("CONNECTION")
                except Exception:
                    vector = None
                connected = bool(vector and vector.get("elements", {}).get("CONNECT") == "On")
                devices[label] = connected
                if not connected:
                    issues.append(f"{label} is in the profile but not connected")
            if not driver_status["has_lx200"]:
                issues.append("PiFinder LX200 isn't in this profile at all")
            # Direct feedback (2026-09-19): "bei PiFinder Host MUSS die Mount
            # Bridge an sein" - but only when a mount is actually wanted. A
            # genuine mount-less Host (pure handheld GoTo Mode, no telescope
            # at all) has nothing for Mount Bridge to couple to and correctly
            # has no Bridge - flagging that as broken would be wrong. Gated
            # on the exact same signal _mount_bridge_readiness_self_heal()'s
            # own Check 1 already uses for "has the user ever asked Mount
            # Bridge to do something this session" - not a new heuristic,
            # the one already-established source of truth for that question.
            # Can't use Mount Bridge's own live ACTIVE_DEVICES here (the
            # whole point of this branch is that it doesn't exist at all).
            if (_pifinder_role_choice == "host" and not driver_status["has_bridge"]
                    and (_mb_desired_mount is not None or _mb_desired_coupling_mode is not None)):
                issues.append(
                    "PiFinder Mount Bridge isn't in this profile at all "
                    "(a mount is linked/desired for Host role)"
                )
            self._send_json({
                "checked": True,
                "profile": profile,
                "has_lx200": driver_status["has_lx200"],
                "lx200_remote": driver_status["lx200_remote"],
                "has_bridge": driver_status["has_bridge"],
                "has_simulator": driver_status["has_simulator"],
                "devices": devices,
                "other_drivers": [d["label"] for d in other],
                "ok": not issues,
                "issues": issues,
            })
            return

        if parsed.path == "/api/webmanager/test_remote_pifinder":
            # Control-host role: before committing a remote PiFinder LX200
            # entry (POST .../pifinder_drivers&action=add_remote), let the
            # user verify the address actually has a PiFinder LX200 driver
            # answering there - a plain TCP-reachability check alone can't
            # tell "wrong device/its profile isn't started" from "nothing at
            # this address at all" (direct feedback: "der Test soll auch
            # prüfen, ob dort ein PiFinder LX200 lauscht"). Read-only - GET,
            # not a driver/profile change.
            qs = parse_qs(parsed.query)
            remote = qs.get("remote", [""])[0].strip()
            if not re.fullmatch(r"[A-Za-z0-9._-]+(:\d{1,5})?", remote):
                self._send_json(
                    {"reachable": False, "device_found": False,
                     "error": f"invalid remote host '{remote}' (expected host or host:port)"},
                    status=400,
                )
                return
            test_host, _, test_port_s = remote.partition(":")
            test_port = int(test_port_s) if test_port_s else 7624
            try:
                props = indi_client.get_properties(
                    device="PiFinder LX200", host=test_host, port=test_port,
                    timeout=indi_client.DEFAULT_TIMEOUT,
                )
            except indi_client.INDIClientError as e:
                # Covers both "nothing listening there" (connection refused/
                # timed out) and "something answered but not INDI" (parse
                # error) - either way, not reachable as a PiFinder host.
                self._send_json({"reachable": False, "device_found": False, "error": str(e)})
                return
            self._send_json({"reachable": True, "device_found": "PiFinder LX200" in props, "error": None})
            return

        if parsed.path == "/api/kstars_webmanager_link":
            # Setup-wizard step: is this profile's *KStars-side* Equipment
            # Profile actually set to use the local Web Manager? This is a
            # separate thing from the Web-Manager-side profile this feature
            # otherwise manages - KStars keeps its own copy in its own
            # SQLite DB (read-only check, see _kstars_webmanager_link_status()
            # docstring for why this is never auto-fixed).
            qs = parse_qs(parsed.query)
            profile = qs.get("profile", [""])[0]
            if not profile:
                self._send_json({"error": "missing 'profile' query param"}, status=400)
                return
            self._send_json(_kstars_webmanager_link_status(profile))
            return

        if parsed.path == "/api/ekos_indi_status":
            # Gates the Coupling presets (see status_page.html's
            # isFullyReadyForCoupling()): a Coupling command only matters if
            # it reaches the same Ekos session the user (or the StellarMate
            # App) is actually observing through - see
            # _ekos_indi_status()'s own docstring.
            self._send_json(_ekos_indi_status())
            return

        if parsed.path == "/api/hardware_status":
            qs = parse_qs(parsed.query)
            host = qs.get("host", [""])[0]
            # Control host's own Camera/IMU badges - camera/imu are genuine
            # local hardware checks (rpicam-hello/an I2C scan), meaningless
            # run against anything but the machine that actually has the
            # hardware, so a remote reading means reading whichever device
            # "PiFinder LX200" is pointed at. Read straight off its own
            # HARDWARE_PRESENCE INDI property instead of the old Control-
            # Center-to-Control-Center proxy (2026-09-15) - see
            # _pifinder_lx200_indi_status()'s own docstring. gps stays out of
            # this (see the local branch's own comment below - separate
            # mechanism, separate route, /api/gps_status).
            if host:
                if not _valid_pifinder_host(host):
                    self._send_json({"camera": None, "imu": None, "gps": None, "error": f"invalid host '{host}'"}, status=400)
                    return
                status = _pifinder_lx200_indi_status(host)
                self._send_json({
                    "camera": status["camera"] if status else None,
                    "imu": status["imu"] if status else None,
                    "gps": None,
                })
                return
            # gps deliberately does NOT use _gps_hardware_present() here (a
            # direct gpsd query for physical serial/USB GPS hardware) unlike
            # camera/imu above - PFSM devices normally have no physical GPS
            # chip at all and get their location from StellarMate/KStars
            # instead (see _gps_status_snapshot()'s own docstring: "don't
            # reimplement what PiFinder already does"). Using the physical
            # check here made this passive ~20s poll flip the Control
            # Center's GPS row to a misleading "not detected" on every page
            # load - even while PiFinder itself, fed via the KStars bridge,
            # was reporting a real lock - until the user clicked "Test
            # Hardware" by hand to get the correct, PiFinder-sourced result
            # (found live 2026-09-06). Reusing _gps_status_snapshot() here
            # makes the passive poll and the Test Hardware button agree
            # always, not just after an explicit click.
            self._send_json(
                {
                    "camera": _camera_hardware_present(),
                    "imu": _imu_hardware_present(),
                    "gps": _gps_status_snapshot(lambda *_a: None),
                }
            )
            return

        # Control host's own GPS badge (docs/concepts/
        # control_host_hardware_badges_mirroring.md, category 2a) - a
        # separate route from /api/hardware_status above rather than folding
        # it into that one's own ?host= handling: gps is a thin proxy
        # straight to PiFinder's own /api/status (like Solve), while
        # /api/hardware_status's ?host= is a genuine Control-Center-to-
        # Control-Center proxy (category 2b) - two different mechanisms
        # that happen to serve the same badge row.
        if parsed.path == "/api/gps_status":
            qs = parse_qs(parsed.query)
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"gps": None, "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json({"gps": _gps_status_snapshot(lambda *_a: None, host=host)})
            return

        if parsed.path == "/api/debug_solve":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"debug_solve": None, "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json(_pifinder_solve_status(port, host) or {"debug_solve": None})
            return

        if parsed.path == "/api/hardware_test_log":
            qs = parse_qs(parsed.query)
            position = int(qs.get("position", ["0"])[0])
            with _lock:
                new_lines = _hwtest_lines[position:]
                new_position = len(_hwtest_lines)
                running = _hwtest_running
                result = _hwtest_result
                started_at = _hwtest_started_at
            # Computed server-side (monotonic clock) rather than sending a
            # raw timestamp for the client to diff against its own clock -
            # avoids any client/server clock-skew edge case, and works
            # identically whether this client started the run itself or is
            # just picking up an already-running one on page load (e.g. the
            # startup auto-run after a post-install Control Center restart).
            elapsed_seconds = round(time.monotonic() - started_at) if (running and started_at is not None) else None
            self._send_json(
                {
                    "lines": new_lines,
                    "position": new_position,
                    "running": running,
                    "result": result,
                    "elapsed_seconds": elapsed_seconds,
                }
            )
            return

        if parsed.path == "/api/reset_log":
            qs = parse_qs(parsed.query)
            position = int(qs.get("position", ["0"])[0])
            with _lock:
                new_lines = _reset_lines[position:]
                new_position = len(_reset_lines)
                running = _reset_running
                exit_code = _reset_exit_code
            self._send_json(
                {"lines": new_lines, "position": new_position, "running": running, "exit_code": exit_code}
            )
            return

        if parsed.path == "/api/uninstall_log":
            qs = parse_qs(parsed.query)
            position = int(qs.get("position", ["0"])[0])
            with _lock:
                new_lines = _uninstall_lines[position:]
                new_position = len(_uninstall_lines)
                running = _uninstall_running
            self._send_json({"lines": new_lines, "position": new_position, "running": running})
            return

        if parsed.path == "/api/mount_bridge_log":
            qs = parse_qs(parsed.query)
            position = int(qs.get("position", ["0"])[0])
            with _lock:
                new_lines = _mb_lines[position:]
                new_position = len(_mb_lines)
            self._send_json({"lines": new_lines, "position": new_position})
            return

        if parsed.path == "/api/pifinder_mode_log":
            qs = parse_qs(parsed.query)
            position = int(qs.get("position", ["0"])[0])
            with _lock:
                new_lines = _mode_lines[position:]
                new_position = len(_mode_lines)
                running = _mode_action_running
                exit_code = _mode_exit_code
            self._send_json(
                {"lines": new_lines, "position": new_position, "running": running, "exit_code": exit_code}
            )
            return

        if parsed.path == "/log":
            qs = parse_qs(parsed.query)
            position = int(qs.get("position", ["0"])[0])
            with _lock:
                new_lines = _lines[position:]
                new_position = len(_lines)
                running = _running
                exit_code = _exit_code
                phase_index = _phase_index
                reboot_needed = _reboot_needed
                last_action = _last_action
                restarting = _cc_restart_pending
                restart_reason = _cc_restart_reason
                had_critical_warnings = _had_critical_warnings
                phases = PHASES_INDI_ONLY if _last_mode == "indi_only" else PHASES
            self._send_json(
                {
                    "lines": new_lines,
                    "position": new_position,
                    "running": running,
                    "exit_code": exit_code,
                    "phase_index": phase_index,
                    "phase_total": len(phases),
                    "phase_label": phases[phase_index] if phase_index >= 0 else None,
                    # Same list /state sends - lets a page whose one-time
                    # init fetch missed it (e.g. loaded while the server was
                    # still coming up after a restart) recover its step list.
                    "phases": phases,
                    "reboot_needed": reboot_needed,
                    "action": last_action,
                    "restarting": restarting,
                    "restart_reason": restart_reason,
                    # See _had_critical_warnings' own module-level comment -
                    # exit_code alone can be 0 even when the run printed a
                    # "CRITICAL WARNINGS" block (e.g. a driver build the OOM
                    # killer killed) that genuinely needs the user's attention.
                    "had_critical_warnings": had_critical_warnings,
                }
            )
            return

        self.send_error(404)

    def do_POST(self):
        # _pifinder_role_choice: found live (2026-09-13) - two separate
        # `global _pifinder_role_choice` statements deeper in this function
        # (one per handler branch that sets it) is itself a SyntaxError in
        # Python if any assignment to that name occurs, in source order,
        # between them - not caught by ast.parse() (which doesn't run the
        # symbol-table pass that raises it), only by actually compiling the
        # file. One declaration here, before every branch, covers the whole
        # function and avoids the trap entirely.
        global _hwtest_running, _mode_action_running, _reset_running, _reset_exit_code, _uninstall_running
        global _pifinder_role_choice
        global _profile_switch_in_progress
        global _last_known_host_profile
        global _last_known_client_profile
        parsed = urlparse(self.path)

        # /shutdown stays open: PiFinder's PFSM page (a different
        # origin/port) cross-origin-POSTs here to stop the installer, and
        # cross-origin requests never carry this page's cached Basic Auth
        # credentials. Shutting the installer down isn't destructive, unlike
        # /start and /reboot below, which do require auth.
        if parsed.path != "/shutdown" and not self._require_auth():
            return

        # Single-host lock (see _host_lock's module-level comment): every
        # mutating request must come from the client currently holding the
        # lease, except the handful of paths below that manage the lease
        # itself (claiming it is obviously not gated behind already holding
        # it) and /shutdown (already exempt from auth above, same reasoning -
        # not destructive, and the cross-origin PiFinder page has no way to
        # carry a client id either).
        _HOST_EXEMPT_PATHS = {
            "/shutdown", "/api/host/claim", "/api/host/heartbeat",
            "/api/host/release", "/api/host/take_control",
        }
        # #834 step 4: a Control Host's Control Center writes to its PiFinder Client under its own prefix with its own rule
        # (login above, role "client", listed actions only). Everything else keeps the page-lease rule.
        if parsed.path.startswith(control_host_link.PREFIX):
            self._control_host_write(parsed.path[len(control_host_link.PREFIX):])
            return
        if parsed.path not in _HOST_EXEMPT_PATHS and not self._require_host():
            return

        if parsed.path == "/api/client_ping":
            # Control Host page: is the PiFinder Client's Control Center there, a version that takes writes, and the same login?
            host = _control_host_pifinder()
            if not host:
                self._send_json({"success": False, "error": "this computer is not a Control Host"}, status=409)
                return
            answer, problem, message = _cc_proxy_post(host, control_host_link.PREFIX + "ping", self.headers.get("Authorization"))
            self._send_json({"success": problem is None, "host": host, "problem": problem, "answer": answer,
                             "error": None if problem is None else control_host_link.describe(problem, host, message)})
            return

        if parsed.path == "/api/client_status":
            # Control Host page: one status answer from the PiFinder Client's Control Center (#834, step 7).
            host = _control_host_pifinder()
            if not host:
                self._send_json({"success": False, "error": "this computer is not a Control Host"}, status=409)
                return
            answer, problem, message = _cc_proxy_post(host, control_host_link.PREFIX + "status", self.headers.get("Authorization"), timeout=12)
            if problem is not None:
                stock = _stock_client_status(host)
                if stock is not None:    # no Control Center there, but a PiFinder answers: say which kind
                    self._send_json({"success": True, "host": host, "problem": None, "status": stock, "error": None})
                    return
            self._send_json({"success": problem is None, "host": host, "problem": problem, "status": answer,
                             "error": None if problem is None else control_host_link.describe(problem, host, message)})
            return

        if parsed.path == "/api/host/claim":
            self._send_json({"success": True, "is_host": _host_claim(self._client_id())})
            return

        if parsed.path == "/api/host/heartbeat":
            self._send_json({"success": _host_heartbeat(self._client_id())})
            return

        if parsed.path == "/api/host/release":
            self._send_json({"success": _host_release(self._client_id())})
            return

        if parsed.path == "/api/host/take_control":
            client_id = self._client_id()
            if not client_id:
                self._send_json({"success": False, "error": "missing client id - reload the page"}, status=428)
                return
            _host_take_control(client_id)
            self._send_json({"success": True, "is_host": True})
            return

        if parsed.path == "/api/smos_before_reboot":
            # A SMOS update is installed but not booted (Pi): the post-update fixes the new system's boot configuration
            # (bin/smos_before_reboot.sh), only while _smos_staged_info() sees it; the page asks twice before it calls
            # this. The restore follows after the reboot.
            if not _smos_staged_info():
                self._send_json({"started": False, "error": "No new SMOS system is waiting for the reboot."}, status=409)
                return
            started, error = _start_run("before_reboot")
            self._send_json({"started": started, "error": error}, status=200 if started else 409)
            return

        if parsed.path == "/api/smos_post_update_restore":
            # Same run machinery/terminal as Update; only offered while the
            # SMOS version differs from the one recorded at the last
            # completed setup/restore (the page shows the notice card).
            if not _smos_update_info()["pending"]:
                self._send_json({"started": False, "error": "No SMOS update is pending."}, status=409)
                return
            started, error = _start_run("restore")
            self._send_json({"started": started, "error": error}, status=200 if started else 409)
            return

        if parsed.path == "/start":
            qs = parse_qs(parsed.query)
            action = qs.get("action", [""])[0]
            # "cancel" isn't accepted here - it's still a real interactive-
            # terminal menu option in pifinder_stellarmate_setup.sh, but the
            # GUI's own Cancel button (which just round-tripped through the
            # whole script to print one line and exit 0, then shut the
            # server down anyway) is gone in favor of "Close Setup" being
            # shown directly on the choices screen too.
            if action not in ("fresh", "reinstall", "update"):
                self._send_json({"started": False, "error": f"invalid action '{action}'"}, status=400)
                return
            # branch is optional (see bin/switch_branch.sh) - only a plain
            # branch-name shape is accepted here, since this becomes a shell
            # argument; git's own naming rules already rule out most of the
            # dangerous characters, but this is a defense-in-depth check, not
            # a git-refname validator.
            branch = qs.get("branch", [""])[0].strip()
            if branch and not re.fullmatch(r"[A-Za-z0-9._/-]+", branch):
                self._send_json({"started": False, "error": f"invalid branch name '{branch}'"}, status=400)
                return
            # --mode=indi_only (see docs/concepts/setup_indi_only_install_mode.md,
            # R1) - installs just the INDI stack, no PiFinder hardware/
            # application. Optional; omitted/"full" is today's unchanged behavior.
            mode = qs.get("mode", ["full"])[0].strip()
            if mode not in ("full", "indi_only"):
                self._send_json({"started": False, "error": f"invalid mode '{mode}'"}, status=400)
                return
            started, error = _start_run(action, branch or None, mode)
            self._send_json({"started": started, "error": error})
            return

        if parsed.path == "/api/restart_control_center":
            # Manual trigger for the same restart path a successful install/
            # update run already uses (see _restart_control_center() and
            # _cc_restart_pending's own comments) - lets a manually-updated
            # checkout (e.g. a terminal `git pull`) get picked up without
            # waiting for the next install run, and doubles as a quick
            # recovery button if the page seems stuck. Guarded the same way
            # reboot/shutdown/uninstall are - restarting this process out
            # from under a real run would abort it uncleanly.
            global _cc_restart_pending
            with _lock:
                if _running or _mode_action_running or _hwtest_running or _reset_running or _uninstall_running:
                    self._send_json(
                        {"restarting": False, "error": "An install/update run, mode switch, hardware test, reset, or uninstall is in progress - wait for it to finish first."},
                        status=409,
                    )
                    return
                _cc_restart_pending = True
                _write_result_file()
            self._send_json({"restarting": True})
            threading.Thread(target=_restart_control_center, daemon=True).start()
            return

        if parsed.path == "/reboot":
            with _lock:
                if _running:
                    self._send_json({"rebooting": False, "error": "A run is still in progress."}, status=409)
                    return
            self._send_json({"rebooting": True})
            threading.Thread(target=_do_reboot, daemon=True).start()
            return

        if parsed.path == "/shutdown":
            with _lock:
                if _running:
                    self._send_json({"shutting_down": False, "error": "A run is still in progress."}, status=409)
                    return
            self._send_json({"shutting_down": True})
            threading.Thread(target=_do_shutdown, daemon=True).start()
            return

        if parsed.path == "/poweroff":
            with _lock:
                if _running:
                    self._send_json({"powering_off": False, "error": "A run is still in progress."}, status=409)
                    return
            self._send_json({"powering_off": True})
            threading.Thread(target=_do_poweroff, daemon=True).start()
            return

        if parsed.path == "/uninstall":
            with _lock:
                if _running or _mode_action_running or _hwtest_running or _reset_running or _uninstall_running:
                    self._send_json(
                        {"uninstalling": False, "error": "An install/update run, mode switch, hardware test, reset, or uninstall is in progress - wait for it to finish first."},
                        status=409,
                    )
                    return
                _uninstall_lines.clear()
                _uninstall_running = True
            self._send_json({"uninstalling": True})
            threading.Thread(target=_do_uninstall, daemon=True).start()
            return

        if parsed.path == "/reset":
            with _lock:
                if _running or _mode_action_running or _hwtest_running or _reset_running or _uninstall_running:
                    self._send_json(
                        {"started": False, "error": "An install/update run, mode switch, hardware test, reset, or uninstall is in progress - wait for it to finish first."},
                        status=409,
                    )
                    return
                _reset_lines.clear()
                _reset_running = True
                _reset_exit_code = None
            self._send_json({"started": True})
            threading.Thread(target=_run_reset, daemon=True).start()
            return

        if parsed.path == "/api/pifinder_mode":
            answer, status = _begin_mode_action(parse_qs(parsed.query).get("action", [""])[0])
            self._send_json(answer, status=status)
            return

        if parsed.path == "/api/client_mode":
            # Control Host only: switch the Fake/Real Mode of the PiFinder Client (its PiFinder is the one the Bridge follows).
            host = _control_host_pifinder()
            if not host:
                self._send_json({"started": False, "error": "this computer is not a Control Host"}, status=409)
                return
            wanted = parse_qs(parsed.query).get("action", [""])[0]
            if wanted not in ("enable_fake", "disable_fake"):
                self._send_json({"started": False, "error": f"invalid action '{wanted}'"}, status=400)
                return
            answer, problem, message = _cc_proxy_post(host, control_host_link.PREFIX + "mode", self.headers.get("Authorization"),
                                                      {"action": wanted}, timeout=20)
            if problem is not None:
                self._send_json({"started": False, "error": control_host_link.describe(problem, host, message)})
                return
            _mb_log("Mode of the PiFinder Client (%s): %s" % (host, "Fake Mode" if wanted == "enable_fake" else "Real Mode"))
            self._send_json({"started": bool((answer or {}).get("started")), "error": (answer or {}).get("error")})
            return

        if parsed.path == "/api/pifinder_service":
            # Direct pifinder.service (Real Mode) control - shouldn't
            # normally be needed (the Real/Fake Mode toggle above already
            # manages it via fake_mode.sh), but useful to recover a
            # crashed/hung Real Mode instance without a full mode
            # round-trip. Deliberately does NOT touch Fake Mode's own
            # separate process (pf_remote.py) - this is only ever the
            # systemd unit.
            qs = parse_qs(parsed.query)
            action = qs.get("action", [""])[0]
            if action not in ("start", "stop", "restart"):
                self._send_json({"success": False, "error": f"invalid action '{action}'"}, status=400)
                return
            with _lock:
                if _running or _mode_action_running or _hwtest_running or _reset_running or _uninstall_running:
                    self._send_json(
                        {"success": False, "error": "An install/update run, mode switch, hardware test, reset, or uninstall is in progress - wait for it to finish first."},
                        status=409,
                    )
                    return
            try:
                # daemon-reload first: systemd caches a unit's parsed config
                # in memory and does NOT re-read a changed file on disk on
                # its own before start/restart (only warns "Unit file
                # changed on disk" in its log) - without this, a button
                # click right after an update could restart the OLD,
                # already-loaded config instead of whatever's actually in
                # /etc/systemd/system/pifinder.service right now (found live
                # investigating #139's Nice=/CPUWeight= rollout - see that
                # change's own commit for the underlying finding).
                subprocess.run(["sudo", "systemctl", "daemon-reload"], capture_output=True, text=True, timeout=10)
                result = subprocess.run(
                    ["sudo", "systemctl", action, "pifinder.service"],
                    capture_output=True, text=True, timeout=30,
                )
            except subprocess.TimeoutExpired:
                self._send_json({"success": False, "error": f"systemctl {action} pifinder.service timed out"}, status=502)
                return
            if result.returncode != 0:
                self._send_json({"success": False, "error": result.stderr.strip() or f"systemctl {action} failed"}, status=502)
                return
            self._send_json({"success": True})
            return

        if parsed.path == "/api/pifinder_service_stop_for_remote":
            # Direct request (2026-09-12): the manual Control-host remote-
            # address flow (applyCtrlRemoteAddress()'s own confirm()) needs
            # to stop pifinder.service for the exact same reason
            # _pifinder_service_sync_with_lx200_target() does it
            # automatically in the background - found live testing the
            # watchdog feature itself: a stop via the plain
            # /api/pifinder_service?action=stop endpoint above left
            # _pifinder_service_auto_stopped_for_remote unset, so neither
            # the header notice nor the later auto-restart-once-LX200-goes-
            # local-again logic ever engaged for a manually-triggered stop.
            # This endpoint is the single place both paths now go through -
            # the watchdog calls the same stop+record logic internally
            # rather than duplicating it.
            qs = parse_qs(parsed.query)
            remote = qs.get("remote", [""])[0]
            if not remote:
                self._send_json({"success": False, "error": "missing 'remote' query param"}, status=400)
                return
            try:
                _stop_pifinder_service_for_remote(remote)
            except subprocess.TimeoutExpired:
                self._send_json({"success": False, "error": "systemctl stop pifinder.service timed out"}, status=502)
                return
            except RuntimeError as e:
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log(
                f"pifinder.service stopped (requested) - PiFinder LX200 now points at remote '{remote}', "
                "a local PiFinder isn't needed."
            )
            self._send_json({"success": True})
            return

        if parsed.path == "/api/debug_solve":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json({"success": _pifinder_toggle_debug_solve(port, host)})
            return

        if parsed.path == "/api/pifinder_name":
            qs = parse_qs(parsed.query)
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json(_pifinder_type_name(qs.get("port", [""])[0], qs.get("text", [""])[0], host))
            return

        if parsed.path == "/api/pifinder_key":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            key = qs.get("key", [""])[0]
            # Control host role only (2026-09-12) - the frontend passes this
            # whenever pifinderScreenUrl points at a remote host; same
            # hostname/IP shape already validated for the Control host
            # card's own remote address elsewhere, so reject anything else
            # rather than build an arbitrary-host request from unchecked
            # input.
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json({"success": _pifinder_send_key(port, key, host)})
            return

        if parsed.path == "/api/fake_solve_disable":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json({"success": _pifinder_disable_fake_solve(port, host)})
            return

        if parsed.path == "/api/fake_solve_enable_from_mount":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "error": f"invalid host '{host}'"}, status=400)
                return
            # See _pifinder_enable_fake_solve_from_mount()'s own docstring
            # (TF-6, 2026-09-16) - the caller (reseedFakeSolve() in
            # status_page.html) sets this whenever the Truth Injector was
            # the desired state right before this call, i.e. Full
            # Simulation - it already knows this itself, from the exact
            # same flag it just used to decide whether to toggle the
            # injector off first.
            skip_auto_release = qs.get("skip_auto_release", [""])[0] == "true"
            ok, err = _pifinder_enable_fake_solve_from_mount(port, host, skip_auto_release=skip_auto_release)
            self._send_json({"success": ok, "error": err})
            return

        if parsed.path == "/api/pifinder_align_from_mount":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "reason": "error", "error": f"invalid host '{host}'"}, status=400)
                return
            self._send_json(_pifinder_align_from_mount(port, host))
            return

        if parsed.path == "/api/fake_solve_set":
            qs = parse_qs(parsed.query)
            port = qs.get("port", [""])[0]
            host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            if not _valid_pifinder_host(host):
                self._send_json({"success": False, "error": f"invalid host '{host}'"}, status=400)
                return
            try:
                ra_deg = float(qs.get("ra", [""])[0])
                dec_deg = float(qs.get("dec", [""])[0])
            except (ValueError, IndexError):
                self._send_json({"success": False, "error": "ra/dec must be numeric degrees"}, status=400)
                return
            ok, err = _pifinder_set_fake_solve(port, ra_deg, dec_deg, host)
            self._send_json({"success": ok, "error": err})
            return

        if parsed.path == "/api/hardware_test":
            with _lock:
                if _hwtest_running:
                    self._send_json({"started": False, "error": "A hardware test is already in progress."}, status=409)
                    return
                if _running or _mode_action_running:
                    self._send_json(
                        {"started": False, "error": "An install/update run or mode switch is in progress - wait for it to finish first."},
                        status=409,
                    )
                    return
                if _reset_running:
                    self._send_json({"started": False, "error": "A reset is in progress - wait for it to finish first."}, status=409)
                    return
                if _uninstall_running:
                    self._send_json({"started": False, "error": "An uninstall is in progress - wait for it to finish first."}, status=409)
                    return
                _hwtest_running = True
            threading.Thread(target=_run_hardware_test, daemon=True).start()
            self._send_json({"started": True})
            return

        if parsed.path == "/api/display_bridge":
            qs = parse_qs(parsed.query)
            action = qs.get("action", [""])[0]
            if action not in ("start", "stop"):
                self._send_json({"success": False, "error": f"invalid action '{action}'"}, status=400)
                return
            with _lock:
                if _mode_action_running or _running or _hwtest_running or _reset_running or _uninstall_running:
                    self._send_json({"success": False, "error": "An install/update, mode switch, hardware test, reset, or uninstall is in progress - wait for it to finish first."}, status=409)
                    return
            want_enabled = action == "start"
            if _lcd_overlay_active() == want_enabled:
                self._send_json({"success": True, "rebooting": False})
                return
            ok, error = _set_lcd_overlay(want_enabled)
            self._send_json({"success": ok, "error": error, "rebooting": ok})
            return

        if parsed.path == "/api/keyboard_bridge":
            qs = parse_qs(parsed.query)
            action = qs.get("action", [""])[0]
            if action not in ("start", "stop"):
                self._send_json({"success": False, "error": f"invalid action '{action}'"}, status=400)
                return
            if action == "stop":
                _stop_keyboard_bridge()
                self._send_json({"success": True})
                return
            if _keyboard_bridge_running():
                self._send_json({"success": True})
                return
            ok, error = _start_keyboard_bridge()
            self._send_json({"success": ok, "error": error})
            return

        if parsed.path == "/api/webmanager/server":
            # UC2: start/stop the selected profile's indiserver instance -
            # scoped in the concept doc from the start but never actually
            # wired up until live testing showed why it matters: indiserver
            # only reads a profile's driver list at *startup*, so adding/
            # removing drivers via UC4/UC5 while the profile keeps running
            # never takes effect on the live indiserver until it's restarted
            # (found live: "LX200 OnStep" added via Web Manager stayed in
            # the profile's DB row but never actually started as a process).
            qs = parse_qs(parsed.query)
            action = qs.get("action", [""])[0]
            profile = qs.get("profile", [""])[0]
            if action not in ("start", "stop"):
                self._send_json({"success": False, "error": "expected ?action=start|stop"}, status=400)
                return
            if action == "start" and not profile:
                self._send_json({"success": False, "error": "missing 'profile' query param"}, status=400)
                return
            _mb_log(f"{'starting' if action == 'start' else 'stopping'} profile{' ' + profile if profile else ''}...")
            try:
                if action == "start":
                    webmanager_client.start_server(profile)
                else:
                    webmanager_client.stop_server()
            except webmanager_client.WebManagerError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log(f"  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/webmanager/pifinder_drivers":
            # UC4: add/remove ONLY PiFinder LX200 / PiFinder Mount Bridge to/
            # from a profile - no other profile editing. See
            # webmanager_client.py's module docstring for why removal uses a
            # delete-and-recreate-the-profile workaround (a StellarMate Web
            # Manager quirk found and verified live while building this -
            # not present in the open-source project it's based on).
            qs = parse_qs(parsed.query)
            profile = qs.get("profile", [""])[0]

            # add_remote (lx200 only): use a PiFinder LX200 running on
            # another device, via INDI's own remote-driver mechanism - see
            # docs/concepts/remote_indi_coupling_split_host.md (R-CH1).
            def _build_change(driver: str, action: str, remote_raw):
                """Validates one (driver, action, remote) triple and returns
                (setter, driver_label, action). Raises ValueError with a
                user-facing message on anything invalid - never touches the
                server itself, just prepares the change."""
                valid = (driver in ("lx200", "bridge", "simulator") and action in ("add", "remove")) or (
                    driver == "lx200" and action == "add_remote"
                )
                if not valid:
                    raise ValueError(
                        f"invalid driver/action '{driver}'/'{action}' - expected "
                        "driver=lx200|bridge|simulator&action=add|remove (or "
                        "driver=lx200&action=add_remote&remote=<host[:port]>)"
                    )
                remote_spec = None
                if action == "add_remote":
                    remote_spec = (remote_raw or "").strip()
                    # Hostname or IP, optional :port - becomes part of a Web
                    # Manager profile entry, so keep the shape strict.
                    if not re.fullmatch(r"[A-Za-z0-9._-]+(:\d{1,5})?", remote_spec):
                        raise ValueError(f"invalid remote host '{remote_spec}' (expected host or host:port)")
                    if ":" not in remote_spec:
                        remote_spec += ":7624"

                if driver == "lx200":
                    lx200_state = {"add": "local", "remove": "absent", "add_remote": "remote"}[action]
                    def setter(prof, _present, _lx200_state=lx200_state, _remote_spec=remote_spec):
                        webmanager_client.set_pifinder_lx200_state(prof, _lx200_state, remote=_remote_spec)
                elif driver == "bridge":
                    setter = webmanager_client.set_pifinder_bridge
                else:
                    setter = webmanager_client.set_pifinder_simulator
                driver_label = {"lx200": "PiFinder LX200", "bridge": "PiFinder Mount Bridge",
                                 "simulator": "PiFinder Simulator"}[driver]
                if action == "add_remote":
                    driver_label = f"PiFinder LX200 (remote {remote_spec})"
                return setter, driver_label, action

            # Normally a single driver/action pair (unchanged, original
            # shape). A role switch (onRoleCardClick() in status_page.html)
            # can need TWO independent changes at once (e.g. "add PiFinder
            # LX200" + "remove Mount Bridge") - originally sent as two
            # separate requests, each with its own full stop/restart cycle
            # of indiserver. Found live (2026-09-18, TF-7/TF-8): the SECOND
            # restart collaterally kills and relaunches drivers untouched by
            # that second request too, producing a visible Coupling-mode
            # "Off" flash (a disconnected driver's missing coupling_mode is
            # displayed identically to an explicit Off, see status_page.html
            # ~L7398) and a window where deriveProfileRole() can read a
            # genuinely inconsistent has_lx200/has_bridge combination. Fix:
            # an optional `changes=driver|action|remote,...` batch param -
            # every change in one request, ONE stop/restart cycle total.
            changes_param = qs.get("changes", [""])[0]
            try:
                if changes_param:
                    raw_changes = []
                    for entry in changes_param.split(","):
                        fields = entry.split("|")
                        raw_changes.append((fields[0], fields[1] if len(fields) > 1 else "",
                                             fields[2] if len(fields) > 2 else None))
                else:
                    raw_changes = [(qs.get("driver", [""])[0], qs.get("action", [""])[0],
                                     qs.get("remote", [""])[0])]
                if not profile or not raw_changes or any(not d for d, _a, _r in raw_changes):
                    raise ValueError(
                        "expected ?profile=<name>&driver=...&action=... (or &changes=driver|action|remote,...)"
                    )
                changes = [_build_change(driver, action, remote) for driver, action, remote in raw_changes]
            except ValueError as e:
                self._send_json({"success": False, "error": str(e)}, status=400)
                return

            # #817: an external PiFinder brings its own "PiFinder Simulator" - the local one leaves the profile with the same
            # restart, and comes back when the address is removed.
            removed_before = profile in _profiles_simulator_removed_for_remote
            removed_after = removed_before
            old_remote = None
            try:
                before = webmanager_client.pifinder_driver_status(profile)
            except webmanager_client.WebManagerError as e:
                _mb_log(f"PiFinder Simulator not checked, profile '{profile}' could not be read: {e}")
            else:
                old_remote = before.get("lx200_remote")
                planned, removed_after = webmanager_client.plan_simulator_for_external_pifinder(
                    raw_changes, before, removed_before)
                if planned != raw_changes:
                    if ("simulator", "add", None) in planned and ("simulator", "add", None) not in raw_changes:
                        _mb_log("PiFinder Simulator: the external PiFinder is gone - bringing the local one back.")
                    else:
                        _mb_log("PiFinder Simulator: the external PiFinder brings its own - no local one in this profile.")
                    changes = [_build_change(driver, action, remote) for driver, action, remote in planned]
                if not changes:
                    self._send_json({"success": True})
                    return

            # indiserver only reads a profile's driver list at startup - a
            # driver added/removed here never takes effect on an already-
            # running indiserver until it's restarted (found live: "LX200
            # OnStep" added via Web Manager sat in the profile's DB row for
            # over an hour without ever actually starting as a process).
            # Rather than expect the user to remember "stop, change, start"
            # as three separate steps, do it automatically here whenever
            # this profile is the one currently running - one click, fully
            # visible in the log below. Exactly one stop/restart cycle for
            # the whole batch, not one per change (see comment above).
            try:
                srv_status = webmanager_client.server_status()
            except webmanager_client.WebManagerError:
                srv_status = {"running": False, "active_profile": None}
            was_running = srv_status["running"] and srv_status["active_profile"] == profile

            if was_running:
                _mb_log(f"stopping profile '{profile}' (needed to apply the driver change)...")
                try:
                    webmanager_client.stop_server()
                except webmanager_client.WebManagerError as e:
                    _mb_log(f"  failed: {e}")
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return
                _mb_log(f"  done.")

            for setter, driver_label, action in changes:
                _mb_log(f"{'add' if action != 'remove' else 'remove'} {driver_label} {'to' if action != 'remove' else 'from'} profile '{profile}'...")
                try:
                    setter(profile, action == "add")
                except webmanager_client.WebManagerError as e:
                    _mb_log(f"  failed: {e}")
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return
                _mb_log(f"  done.")

            if removed_after != removed_before:
                if removed_after:
                    _profiles_simulator_removed_for_remote.append(profile)
                else:
                    _profiles_simulator_removed_for_remote.remove(profile)
                _save_mount_bridge_desired_state()

            # #819: Ekos' own profile has to carry the same address, or its next start drops it again.
            for driver, action, remote in raw_changes:
                if driver != "lx200":
                    continue
                new_remote = None
                if action == "add_remote":
                    new_remote = remote.strip() if ":" in remote else remote.strip() + ":7624"
                try:
                    _queue_ekos_remote(profile, new_remote, old_remote)
                    _apply_ekos_remote(srv_status["active_profile"] if srv_status["running"] else None)
                except Exception as e:  # the Web Manager profile is already changed
                    _mb_log(f"Could not update Ekos' profile: {e}")

            if was_running:
                _mb_log(f"restarting profile '{profile}'...")
                try:
                    webmanager_client.start_server(profile)
                except webmanager_client.WebManagerError as e:
                    _mb_log(f"  failed: {e}")
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return
                # Wait for indiserver to actually be back up before this
                # request returns - otherwise the frontend's immediate
                # post-action refresh can land in the brief window where
                # Web Manager reports "not running" yet, flashing a
                # confusing "profile not running" state that then
                # self-corrects a moment later (seen live, 2026-07-25).
                deadline = time.monotonic() + 8.0
                while time.monotonic() < deadline:
                    try:
                        status = webmanager_client.server_status()
                    except webmanager_client.WebManagerError:
                        status = {"running": False, "active_profile": None}
                    if status["running"] and status["active_profile"] == profile:
                        break
                    time.sleep(0.3)
                _mb_log(f"  done.")

            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_active_devices":
            # Phase 3 (UC5): sets PiFinder Mount Bridge's ACTIVE_DEVICES to
            # point at the user-selected mount driver. ACTIVE_PIFINDER is
            # always re-asserted as "PiFinder LX200" (its own default -
            # there is exactly one PiFinder LX200 device, no need to make
            # this configurable) rather than left to chance.
            qs = parse_qs(parsed.query)
            mount = qs.get("mount", [""])[0]
            unlink = qs.get("action", [""])[0] == "unlink"
            if not mount and not unlink:
                self._send_json({"success": False, "error": "missing 'mount' query param"}, status=400)
                return
            _mb_log("unlinking Mount Bridge's mount..." if unlink else f"linking Mount Bridge to mount '{mount}'...")
            try:
                indi_client.set_mount_bridge_active_devices("PiFinder LX200", "" if unlink else mount)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            # Persist to the driver's own config file (CONFIG_PROCESS.CONFIG_SAVE) -
            # set_text() above only changes the *live* property. Without this, any
            # later reconnect (driver restart, Ekos profile restart, ...) silently
            # reloads whatever ACTIVE_MOUNT was saved on disk from a much earlier
            # session, undoing this selection with no indication anything reverted -
            # found live (#158) chasing a "Mount is source" test that kept reading
            # from a stale mount device not even in the current profile. Best-effort:
            # the live selection above already took effect either way, so a save
            # failure here is logged, not fatal to the request.
            try:
                indi_client.set_switch("PiFinder Mount Bridge", "CONFIG_PROCESS", "CONFIG_SAVE")
            except indi_client.INDIClientError as e:
                _mb_log(f"  warning: active-devices selection applied but not saved to disk: {e}")
            _mb_log(f"  done.")
            global _mb_desired_mount
            _mb_desired_mount = None if unlink else mount
            _save_mount_bridge_desired_state()
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_connect":
            # Phase 3 (UC5/UC6 groundwork): generic CONNECTION.CONNECT/
            # DISCONNECT trigger - works for PiFinder LX200, PiFinder Mount
            # Bridge, or whichever mount driver the user selected, since
            # CONNECTION is a standard property every INDI driver has.
            # Connection *parameters* (serial port, baud, TCP host) are
            # never touched here for the user's own mount - see the concept
            # doc's explicit non-goal. "PiFinder LX200" is the one
            # exception: its target is always this project's own
            # pos_server.py (127.0.0.1:4030), a fixed constant, not
            # something to expect the user to configure by hand - see
            # ensure_pifinder_lx200_tcp()'s own docstring for why (left on
            # its default of a shared serial port, it competes with the
            # user's real mount driver for the same USB adapter). The
            # not-currently-defined auto-heal (restart the profile, retry)
            # only applies to connecting - disconnecting a device that
            # isn't even loaded is just an plain error, nothing to recover.
            qs = parse_qs(parsed.query)
            device = qs.get("device", [""])[0]
            profile = qs.get("profile", [""])[0]
            disconnecting = qs.get("action", [""])[0] == "disconnect"
            if not device:
                self._send_json({"success": False, "error": "missing 'device' query param"}, status=400)
                return

            if disconnecting:
                _mb_log(f"disconnecting '{device}'...")
                try:
                    indi_client.disconnect_device(device)
                except indi_client.INDIClientError as e:
                    _mb_log(f"  failed: {e}")
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return
                _mb_log(f"  done.")
                if device == "PiFinder Mount Bridge":
                    # A deliberate disconnect (2026-09-01, direct user
                    # feedback: "was ist, wenn jemand bewusst einen
                    # Disconnect macht - kann ja notwendig sein") must NOT
                    # be fought by the readiness watchdog's check 2 - see
                    # _mb_desired_connected's own comment.
                    global _mb_desired_connected
                    _mb_desired_connected = False
                    _save_mount_bridge_desired_state()
                self._send_json({"success": True})
                return

            # Most common cause of "not currently defined" here, seen live:
            # the device was added to the profile (by this UI or directly in
            # Web Manager) after indiserver was last started, so it was
            # never actually spawned/proxied as a process - INDI's way of
            # saying "I've never heard of this device". Rather than surface
            # that cryptic message, restart the profile once and retry
            # automatically - the user shouldn't have to know/remember that
            # indiserver needs a restart to pick up driver-list changes.
            # Applies equally to PiFinder LX200's own TCP-connection-settings
            # check below (ensure_pifinder_lx200_tcp() raises the identical
            # error, and hit this exact gap live on a REMOTE PiFinder LX200
            # entry, 2026-07-29: the local indiserver needs a moment longer
            # to finish proxying a remote device's properties than a local
            # one, and this check used to fail hard before ever reaching the
            # retry logic below - restart_and_retry()'s own poll (not a flat
            # sleep) already tolerates that extra beat, no separate timeout
            # needed for the remote case specifically.
            def restart_and_retry(retry_fn):
                # This restart doesn't just affect `device` - it kills and
                # respawns every driver process in the profile, so Mount
                # Bridge's own ACTIVE_DEVICES link (if it had one) is wiped
                # along with everything else. Found live: this left the tile
                # showing "not coupled" for up to 30s afterward (until the
                # unrelated periodic poll noticed and re-linked it), which
                # looked like step 4 "hanging" even though nothing was
                # actually stuck - just waiting on a poll that had no idea a
                # restart had just happened. Capture the link now, while
                # it's still there, so it can be restored immediately after
                # rather than left to that poll's own schedule.
                mb_before = indi_client.mount_bridge_status()
                previous_mount = mb_before.get("active_mount") if mb_before.get("running") else None
                previous_pifinder = mb_before.get("active_pifinder") if mb_before.get("running") else None

                _mb_log(f"'{device}' not loaded yet - restarting profile '{profile}' to pick it up...")
                try:
                    webmanager_client.stop_server()
                    webmanager_client.start_server(profile)
                except webmanager_client.WebManagerError as e:
                    _mb_log(f"  restart failed: {e}")
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return False
                # indiserver needs a moment to actually fork/proxy the
                # driver and complete its own startup handshake before
                # it'll answer getProperties for it - poll briefly instead
                # of a flat sleep.
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    if indi_client.get_properties(device=device, timeout=indi_client.TIMEOUT_QUICK_RETRY).get(device):
                        break
                    time.sleep(0.3)
                _mb_log(f"  restarted. retrying...")
                try:
                    retry_fn()
                except indi_client.INDIClientError as e:
                    _mb_log(f"  still failed: {e}")
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return False
                _mb_log(f"  done.")
                if previous_mount:
                    _mb_log(f"  restoring Mount Bridge's link to '{previous_mount}' (lost in the restart above)...")
                    try:
                        indi_client.set_mount_bridge_active_devices(previous_pifinder or "PiFinder LX200", previous_mount)
                        _mb_log(f"  done.")
                    except indi_client.INDIClientError as e:
                        # Not fatal to this connect call - the retry itself
                        # already succeeded above. The periodic poll's own
                        # auto-link will still catch this as a fallback.
                        _mb_log(f"  failed: {e} (will retry via the periodic auto-link check instead)")
                return True

            if device == "PiFinder LX200":
                try:
                    if indi_client.ensure_pifinder_lx200_tcp():
                        _mb_log(
                            "PiFinder LX200: connection settings were wrong "
                            "(not TCP 127.0.0.1:4030) - corrected."
                        )
                except indi_client.INDIClientError as e:
                    if "not currently defined" not in str(e) or not profile:
                        _mb_log(f"could not verify PiFinder LX200's connection settings: {e}")
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    if not restart_and_retry(indi_client.ensure_pifinder_lx200_tcp):
                        return  # restart_and_retry() already sent the error response

            def _mark_mount_bridge_connect_desired():
                if device == "PiFinder Mount Bridge":
                    global _mb_desired_connected
                    _mb_desired_connected = True
                    _save_mount_bridge_desired_state()

            _mb_log(f"connecting '{device}'...")
            try:
                indi_client.connect_device(device)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                if "not currently defined" not in str(e) or not profile:
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return
                if not restart_and_retry(lambda: indi_client.connect_device(device)):
                    return  # restart_and_retry() already sent the error response

            # The switch send above only confirms indiserver accepted the
            # command - poll the device's own CONNECTION property for the
            # actual outcome (see _confirm_device_connected()'s own comment:
            # a wrong serial port/network address otherwise still reported
            # as "Connected").
            ok, detail = _confirm_device_connected(device)
            if not ok:
                _mb_log(f"  {device}: {detail}")
                self._send_json({"success": False, "error": detail}, status=502)
                return
            _mb_log(f"  done.")
            _mark_mount_bridge_connect_desired()
            self._send_json({"success": True})
            return

        if parsed.path == "/api/remember_host_profile":
            # Direct feedback (2026-09-13): "Den extra Bestätigungsklick
            # verstehe ich nicht, Kopple das Merken an 'on change' ... bei
            # der Auswahl des Profils. Der Klick ist überflüssig" - picking
            # a profile in the "1. INDI WM" dropdown (onWmProfileChange())
            # now calls this immediately, no separate role-card click/
            # confirm needed. Follow-up feedback the same day: "natürlich
            # musst du bei Wechsel das Profil auch starten. Wieviel Klicks
            # soll der User denn noch machen" - remembering alone left the
            # dropdown showing a profile that wasn't actually running at
            # all, an even more confusing half-state. Now does both:
            # remembers it (same as before) AND actually switches to it
            # (stop whatever's running, start this one) - one selection,
            # one result, matching every other switch endpoint's own
            # stop/start/wait/lock pattern (_profile_switch_in_progress,
            # _wait_for_profile_running()).
            qs = parse_qs(parsed.query)
            profile = qs.get("profile", [""])[0]
            if not profile:
                self._send_json({"success": False, "error": "missing profile"}, status=400)
                return
            # Direct feedback (2026-09-14): "Wird überhaupt geprüft, ob die
            # Auswahl mit dem gespeicherten Wert übereinstimmt, nachdem der
            # Modus gewählt wurde?" - it wasn't: this endpoint (named for
            # when it only ever served Host, before Client got the same
            # "whatever's selected wins" treatment) always wrote
            # _last_known_host_profile, regardless of which role was
            # actually active - picking a profile from the dropdown while
            # Client was the current choice silently recorded it as Host's
            # memory instead. Simple, symmetric fix: write into whichever
            # role is currently chosen, same as every other write site now.
            if _pifinder_role_choice == "client":
                _last_known_client_profile = profile
            else:
                _last_known_host_profile = profile
            _profile_switch_in_progress = True
            try:
                try:
                    srv_status = webmanager_client.server_status()
                except webmanager_client.WebManagerError:
                    srv_status = {"running": False, "active_profile": None}
                if srv_status["active_profile"] != profile:
                    if srv_status["running"]:
                        _mb_log(f"stopping profile '{srv_status['active_profile']}' "
                                f"(switching to '{profile}', selected in the profile dropdown)...")
                        try:
                            webmanager_client.stop_server()
                        except webmanager_client.WebManagerError as e:
                            self._send_json({"success": False, "error": str(e)}, status=502)
                            return
                    _mb_log(f"starting profile '{profile}'...")
                    try:
                        webmanager_client.start_server(profile)
                    except webmanager_client.WebManagerError as e:
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    _wait_for_profile_running(profile)
                _save_mount_bridge_desired_state()
                self._send_json({"success": True})
                return
            finally:
                _profile_switch_in_progress = False

        if parsed.path == "/api/pifinder_host_profile":
            # Symmetric counterpart to /api/pifinder_client_profile below.
            # "PiFinder host" has no single fixed profile name the way
            # Client does - it can be whatever the user set up - so instead
            # it restores _last_known_host_profile (see that global's own
            # comment): whatever was last genuinely running while NOT on
            # the dedicated Client profile. Direct feedback (2026-09-13):
            # "wenn Host aktiv ist, musst du wieder zurück wechseln" -
            # without this, switching to "PiFinder host" right after having
            # been on "PFSM Client" left PFSM Client itself selected, and
            # the existing per-driver add/remove flow would then reconfigure
            # THAT profile for Host use - corrupting the one profile that's
            # supposed to stay Client-only. A no-op (never sends a stop/
            # start) if nothing has ever been remembered yet, or if the
            # remembered profile is already the active one.
            if not _last_known_host_profile:
                self._send_json({"success": True, "profile": None})
                return
            target = _last_known_host_profile
            _profile_switch_in_progress = True
            try:
                try:
                    srv_status = webmanager_client.server_status()
                except webmanager_client.WebManagerError:
                    srv_status = {"running": False, "active_profile": None}
                if srv_status["active_profile"] != target:
                    if srv_status["running"]:
                        _mb_log(f"stopping profile '{srv_status['active_profile']}' "
                                f"(switching back to '{target}' for PiFinder host)...")
                        try:
                            webmanager_client.stop_server()
                        except webmanager_client.WebManagerError as e:
                            self._send_json({"success": False, "error": str(e)}, status=502)
                            return
                    _mb_log(f"starting profile '{target}'...")
                    try:
                        webmanager_client.start_server(target)
                    except webmanager_client.WebManagerError as e:
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    _wait_for_profile_running(target)
                self._send_json({"success": True, "profile": target})
                return
            finally:
                _profile_switch_in_progress = False

        if parsed.path == "/api/pifinder_client_profile":
            # "PiFinder Client" restores whatever profile is remembered for
            # it (_last_known_client_profile) IF it still qualifies (no
            # Mount Bridge - the one thing that's structurally, never
            # legitimately compatible with this role, see deriveProfileRole()
            # on the frontend: LX200+bridge reads as 'aio', not 'host').
            #
            # Direct feedback (2026-09-13), the exact sequence: "1. Profil
            # aktivieren, 2. dann schauen, dass alles richtig eingerichtet
            # ist... wenn dann(!) [ein Fehler auftritt, z.B. der User
            # wechselt im Client Modus auf ein nicht geeignetes Profil,]
            # dann kommt die Warnung" - activation itself never shows a
            # warning: if the remembered profile no longer qualifies, it
            # silently falls back to the well-known default (healing that
            # default too, if even IT somehow has Mount Bridge on it),
            # exactly like the "nothing remembered yet" bootstrap case. The
            # "client-has-bridge" showstopper card (collectActiveShowstoppers())
            # still fires - but only for the live case this leaves uncovered
            # on purpose: the user manually picking an unsuitable profile
            # via the dropdown WHILE ALREADY on this role, an active
            # deviation happening right now, not a leftover from before.
            #
            # ?reset=1 (the explicit "Reset to minimal Client set" button)
            # still force-replaces the CURRENTLY remembered profile's
            # drivers back to exactly PiFinder LX200 + PiFinder Simulator -
            # Grundsatz: "Minimal-Ansatz ist ein bewusster Klick des Users,
            # nicht von dir" for anything BEYOND Mount Bridge (other drivers
            # the user deliberately added stay untouched unless they ask).
            qs = parse_qs(parsed.query)
            reset = qs.get("reset", ["0"])[0] == "1"
            changed = False
            _profile_switch_in_progress = True
            try:
                remembered = _last_known_client_profile
                remembered_qualifies = False
                if remembered:
                    try:
                        # A Mount Bridge or a REMOTE PiFinder LX200 make it a profile of another role (all-in-one, Control host).
                        _remembered_status = webmanager_client.pifinder_driver_status(remembered)
                        remembered_qualifies = not _remembered_status["has_bridge"] and not _remembered_status["lx200_remote"]
                    except webmanager_client.WebManagerError:
                        remembered_qualifies = False  # profile no longer exists at all

                if remembered and remembered_qualifies:
                    profile = remembered
                    if reset:
                        try:
                            changed = webmanager_client.reset_client_profile_drivers(profile)
                        except webmanager_client.WebManagerError as e:
                            self._send_json({"success": False, "error": str(e)}, status=502)
                            return
                        if changed:
                            _mb_log(
                                f"reset PiFinder Client profile '{profile}' back to "
                                "PiFinder LX200 + PiFinder Simulator only."
                            )
                else:
                    profile = webmanager_client.PIFINDER_CLIENT_PROFILE_NAME
                    try:
                        changed = webmanager_client.ensure_pifinder_client_profile()
                        if webmanager_client.pifinder_driver_status(profile)["has_bridge"]:
                            changed = webmanager_client.reset_client_profile_drivers(profile) or changed
                    except webmanager_client.WebManagerError as e:
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    if changed:
                        reason = (
                            f"'{remembered}' no longer qualifies (Mount Bridge or a remote PiFinder LX200 present)"
                            if remembered else "first time this role has been used"
                        )
                        _mb_log(
                            f"using default PiFinder Client profile '{profile}' ({reason}) - "
                            "PiFinder LX200 + PiFinder Simulator only."
                        )
                # Finding C of the Control-host test (2026-12-08): a remembered or chosen Client profile was taken as it was, also
                # without "PiFinder LX200" - the one driver a Control host takes from this device. The host could not couple. Add
                # only that driver (what the user chose stays); the restart below applies it.
                try:
                    if not webmanager_client.pifinder_driver_status(profile)["has_lx200"]:
                        webmanager_client.set_pifinder_lx200(profile, True)
                        changed = True
                        _mb_log(f"added PiFinder LX200 to the PiFinder Client profile '{profile}' - a Control host takes it from here.")
                except webmanager_client.WebManagerError as e:
                    self._send_json({"success": False, "error": str(e)}, status=502)
                    return
                try:
                    srv_status = webmanager_client.server_status()
                except webmanager_client.WebManagerError:
                    srv_status = {"running": False, "active_profile": None}
                # `changed` also needs a restart even if this was ALREADY the
                # active profile - found live (2026-09-13): indiserver only
                # reads a profile's driver list at its own startup, so healing
                # the DB row alone (above) does nothing observable until it
                # restarts. Without this, self-heal while already on this role
                # silently updated the profile but left the stale (bloated)
                # driver set running - exactly the "system heals it" guarantee
                # this endpoint exists for, quietly failing in its most likely
                # trigger case (drift discovered while already active, not just
                # on first switching in).
                if srv_status["active_profile"] != profile or (changed and srv_status["running"]):
                    if srv_status["running"]:
                        _mb_log(f"stopping profile '{srv_status['active_profile']}' "
                                f"({'applying the driver fix' if srv_status['active_profile'] == profile else f'switching to {profile!r}'})...")
                        try:
                            webmanager_client.stop_server()
                        except webmanager_client.WebManagerError as e:
                            self._send_json({"success": False, "error": str(e)}, status=502)
                            return
                    _mb_log(f"starting profile '{profile}'...")
                    try:
                        webmanager_client.start_server(profile)
                    except webmanager_client.WebManagerError as e:
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    _wait_for_profile_running(profile)
                _pifinder_role_choice = "client"
                _last_known_client_profile = profile
                _save_mount_bridge_desired_state()
                self._send_json({"success": True, "profile": profile})
                return
            finally:
                _profile_switch_in_progress = False

        if parsed.path == "/api/ekos_restart":
            self._send_json(_restart_ekos())
            return
        if parsed.path == "/api/pifinder_role_choice":
            # docs/concepts/pifinder_client_role_and_indi_setup_review.md,
            # section 3a - the one bit that tells "PiFinder host"/"PiFinder
            # Client" apart, since both derive the identical role === 'host'
            # from the profile alone. Bookkeeping only: never touches the
            # actual INDI/Web Manager configuration, same reasoning as
            # switching between "PiFinder host"/"Control host" today (see
            # onRoleCardClick() - those don't reconfigure a profile either,
            # they only offer the matching setup steps for whichever a user
            # then goes on to do manually).
            qs = parse_qs(parsed.query)
            choice = qs.get("choice", [""])[0]
            # choice="" clears it back to None - found live (2026-09-20):
            # switching to "Control host" never called this endpoint at all
            # (onRoleCardClick() only wires host/client here, see its own
            # comment), so a stale "client"/"host" choice from before
            # survived the switch and kept driving isPiFinderClientRole()-
            # gated UI (the role card itself, the 'client-has-bridge'
            # showstopper, its Reset button) even though the profile's
            # actual shape had moved to the unambiguous 'ctrl'/'ctrl-
            # incomplete' derivation, which needs no disambiguation at all.
            if choice not in ("host", "client", ""):
                self._send_json({"success": False, "error": f"invalid choice '{choice}'"}, status=400)
                return
            _pifinder_role_choice = choice or None
            # Direct feedback (2026-09-13): "wechselt das Profil wieder nicht
            # zurück, sondern bleibt auf PFSM Client stehen" - unlike Client
            # (which records _last_known_client_profile itself, synchronously,
            # as part of its own dedicated endpoint), choosing "host" here
            # never recorded _last_known_host_profile directly - it relied
            # entirely on the next _mount_bridge_readiness_watchdog() tick to
            # notice and record it via _note_active_profile(), which only
            # works once role_choice has ALREADY flipped to "host" (a
            # chicken-and-egg gap on the very tick this request itself
            # causes). Record it explicitly, right here, the same way Client
            # already does - whatever's actually running the moment "host" is
            # chosen becomes the profile restorePiFinderHostProfile() returns
            # to next time.
            # Direct feedback (2026-09-13): "Der User muss die Wahl haben! Die
            # Warnungen genügen als Hinweis." - restated the original,
            # unchanged requirement after this session's dedicated-Client-
            # profile mechanism had drifted away from it: this endpoint only
            # ever fires as part of a deliberate, confirmed role-card click
            # (onRoleCardClick()) - whatever profile is actually active at
            # that moment IS the user's choice, recorded as-is, symmetrically
            # for both roles. No qualification/reserved-profile gate here on
            # purpose - the existing showstopper warnings (Mount Bridge
            # present, extra drivers) are the agreed-on safety net for a
            # pick that doesn't fit, not a silent override. That gate still
            # applies to _note_active_profile() below, which runs
            # unattended (the background readiness watchdog, not a click)
            # and has no confirm dialog of its own to rely on instead.
            try:
                srv_status = webmanager_client.server_status()
                active = srv_status["active_profile"] if srv_status["running"] else None
            except webmanager_client.WebManagerError:
                active = None
            if active and choice == "host":
                _last_known_host_profile = active
            elif active and choice == "client":
                _last_known_client_profile = active
            _save_mount_bridge_desired_state()
            self._send_json({"success": True})
            return

        if parsed.path == "/api/maintenance_mode_toggle":
            # Direct request (2026-09-11, revised 2026-09-12, revised again
            # 2026-09-19 after live use showed devices coming back on their
            # own while "off"): one button, three things on the way ON, all
            # three reversed in the opposite order on the way back OFF.
            # NOTE (2026-09-19, same day): a same-day draft of this comment
            # also stopped/started stellarmatewebmanager.service itself
            # (port 8624) as a fourth step - reverted live, same day, per
            # direct correction: "Der INDI WM darf nicht gestoppt werden,
            # nur das Profil (und Autostart/Autoconnect raus)." Stopping the
            # Web Manager process itself was one step too many - it must
            # stay reachable (e.g. for the Ekos Profile Editor's own
            # save-as-Web-Manager-profile round trip) even while maintenance
            # mode is on.
            #
            # 1. The profile's own Auto Start / Auto Connect flags, forced
            #    off via webmanager_client.set_profile_autostart()/
            #    set_profile_autoconnect(). Found live 2026-09-19: without
            #    this, the Web Manager's own boot-time autostart or its
            #    post-launch autoconnect could re-arm the very profile this
            #    button just stopped, with no code path here even looking -
            #    the two watchdog gates below only stop *this* process from
            #    reconnecting, not the Web Manager from doing it on its own.
            #    Original values captured first so OFF restores exactly
            #    what was there, not a hardcoded guess.
            # 2. KStars/Ekos's *own* profile session (org.kde.kstars.Ekos.
            #    stop()/start() via _ekos_qdbus() - the same D-Bus calls
            #    _ekos_start_profile() already uses elsewhere) - stops Ekos's
            #    own INDI client without closing KStars itself.
            # 3. The INDI Web Manager's *profile* (indiserver + every driver
            #    it launched - verified live to run as direct child
            #    processes of the stellarmatewebmanager.service cgroup, not
            #    a separate systemd unit) via webmanager_client.stop_server()
            #    / start_server(). This is NOT stellarmatewebmanager.service
            #    itself (port 8624 stays up the whole time - see the NOTE
            #    above - so this Control Center can still call
            #    start_server() later, and so can anything else, like Ekos).
            #
            # This Control Center's OWN driver self-healing
            # (_mount_bridge_readiness_self_heal()) is gated on
            # _maintenance_mode_since directly, same as
            # _pifinder_lx200_auto_reconnect() - unchanged from the first
            # cut of this feature.
            #
            # The INDI WM profile name is captured into
            # _maintenance_mode_profile *before* stopping it, since
            # server_status() reports no active_profile once stopped - the
            # only place the name survives for turning this back off
            # (including across a Control Center restart while it's on).
            #
            # _mb_desired_connected is already declared global earlier in
            # this same do_POST method (the /api/mount_bridge_connect
            # disconnect branch above) - Python raises "assigned to before
            # global declaration" if it's redeclared global a second time
            # here, even in an unrelated branch (verified live: the interp
            # analyzes the whole function body flatly, not per-branch).
            global _maintenance_mode_since, _maintenance_mode_profile
            global _maintenance_mode_orig_autostart, _maintenance_mode_orig_autoconnect
            turning_on = _maintenance_mode_since is None
            if turning_on:
                try:
                    profile = webmanager_client.server_status().get("active_profile")
                except webmanager_client.WebManagerError as e:
                    profile = None
                    _mb_log(f"maintenance mode: could not read active INDI profile: {e}")
                _maintenance_mode_profile = profile
                _maintenance_mode_since = time.time()
                _mb_desired_connected = False

                if profile:
                    try:
                        meta = next(
                            (p for p in webmanager_client.list_profiles() if p.get("name") == profile), {}
                        )
                        _maintenance_mode_orig_autostart = bool(meta.get("autostart"))
                        _maintenance_mode_orig_autoconnect = bool(meta.get("autoconnect"))
                        webmanager_client.set_profile_autostart(profile, False)
                        webmanager_client.set_profile_autoconnect(profile, False)
                    except webmanager_client.WebManagerError as e:
                        _mb_log(f"maintenance mode: could not turn off Auto Start/Auto "
                                f"Connect on profile '{profile}': {e}")

                ekos_stop = _ekos_qdbus("org.kde.kstars.Ekos.stop")
                if ekos_stop.returncode != 0:
                    _mb_log(f"maintenance mode: KStars/Ekos stop failed or KStars not running: "
                            f"{ekos_stop.stderr.strip() or ekos_stop.stdout.strip()}")

                try:
                    webmanager_client.stop_server()
                except webmanager_client.WebManagerError as e:
                    _mb_log(f"maintenance mode: could not stop INDI profile: {e}")

                _mb_log("Maintenance mode ON - Auto Start/Auto Connect off, KStars/Ekos "
                        "profile stopped, INDI profile stopped, this Control Center's "
                        "driver self-healing paused until turned off.")
                # KNOWN LIMITATION (2026-09-19, direct finding, accepted per direct instruction -
                # "KStars schliessen ist keine Option, dann kann ich keine Profile editieren"):
                # KStars/Ekos can reconnect to the Web Manager profile entirely on its own within
                # seconds of the stop above (its own internal reconnect logic - confirmed live via
                # its own log: "Establishing communication with remote INDI Web Manager..." →
                # re-creates/re-saves the profile → starts it - all without any Auto Connect
                # checkbox involved, and without this Control Center doing anything). Nothing here
                # can prevent that short of closing KStars entirely, which was explicitly rejected
                # since it would also block editing profiles in the first place. If a driver looks
                # "wrong" again moments after enabling maintenance mode, this is almost certainly
                # why - check this log for a fresh Ekos reconnect, not a bug in this toggle.
                _mb_log("Maintenance mode note: KStars/Ekos may reconnect and restart the INDI "
                        "profile on its own within seconds (its own internal behavior, not "
                        "something this Control Center can prevent without closing KStars "
                        "entirely - see this handler's own comment). If that happens, this is "
                        "not a bug in this toggle.")
            else:
                if _maintenance_mode_profile:
                    try:
                        webmanager_client.start_server(_maintenance_mode_profile)
                        if _maintenance_mode_orig_autostart:
                            webmanager_client.set_profile_autostart(_maintenance_mode_profile, True)
                        if _maintenance_mode_orig_autoconnect:
                            webmanager_client.set_profile_autoconnect(_maintenance_mode_profile, True)
                    except webmanager_client.WebManagerError as e:
                        _mb_log(f"maintenance mode: could not restart INDI profile "
                                f"'{_maintenance_mode_profile}': {e}")
                else:
                    _mb_log("maintenance mode: no INDI profile name was captured - "
                            "start it manually from the Setup checklist above.")

                ekos_start = _ekos_qdbus("org.kde.kstars.Ekos.start")
                if ekos_start.returncode != 0:
                    _mb_log(f"maintenance mode: KStars/Ekos start failed or KStars not running: "
                            f"{ekos_start.stderr.strip() or ekos_start.stdout.strip()}")

                _maintenance_mode_since = None
                _maintenance_mode_profile = None
                _maintenance_mode_orig_autostart = None
                _maintenance_mode_orig_autoconnect = None
                _mb_desired_connected = None
                _mb_log("Maintenance mode OFF - reconnecting, normal self-healing resumed.")
            _save_mount_bridge_desired_state()
            self._send_json({"success": True, "maintenance_mode_since": _maintenance_mode_since})
            return

        if parsed.path == "/api/pifinder_service_notice_dismiss":
            # Only hides the header banner - does NOT clear
            # _pifinder_service_auto_stopped_for_remote itself, which
            # _pifinder_service_sync_with_lx200_target() still needs intact
            # to know it's the one that should restart pifinder.service once
            # PiFinder LX200 goes local again (see that variable's own
            # comment).
            global _pifinder_service_notice_dismissed
            _pifinder_service_notice_dismissed = True
            _save_mount_bridge_desired_state()
            self._send_json({"success": True})
            return

        if parsed.path == "/api/ekos_start_profile":
            # Explicit, user-initiated only (Autoconnect step 5) - see
            # _ekos_start_profile()'s own docstring for why this is safe to
            # do here despite _ekos_indi_status() elsewhere deliberately
            # never touching Ekos from a passive poll.
            qs = parse_qs(parsed.query)
            profile = qs.get("profile", [""])[0]
            if not profile:
                self._send_json({"attempted": False, "reason": "missing 'profile' query param"}, status=400)
                return
            self._send_json(_ekos_start_profile(profile))
            return

        if parsed.path == "/api/mount_bridge_coupling":
            # Phase 4: the three one-click Coupling presets, plus "off" (the
            # Decouple button - no dedicated preset button of its own, see
            # onDecoupleClick()). mode is "verify_alert"|"auto_correct"|
            # "goto_forward"|"off" (short form here, translated to the
            # driver's own MODE_* constants in indi_client.set_coupling_
            # mode()). threshold/action are only meaningful for
            # verify_alert/auto_correct - harmless if sent for goto_forward
            # or off, indi_client.py ignores them there.
            qs = parse_qs(parsed.query)
            mode_arg = qs.get("mode", [""])[0]
            mode_map = {
                "verify_alert": "MODE_VERIFY_ALERT",
                "auto_correct": "MODE_AUTO_CORRECT",
                "goto_forward": "MODE_GOTO_FORWARD",
                "off": "MODE_OFF",
            }
            if mode_arg not in mode_map:
                self._send_json(
                    {"success": False, "error": "expected ?mode=verify_alert|auto_correct|goto_forward|off"},
                    status=400,
                )
                return
            threshold_arg = qs.get("threshold", [""])[0]
            action_arg = qs.get("action", [""])[0]
            try:
                threshold = _parse_threshold(threshold_arg) if threshold_arg else None
            except ValueError:
                self._send_json({"success": False, "error": f"invalid threshold '{threshold_arg}'"}, status=400)
                return
            _mb_log(
                f"setting coupling mode {mode_arg} (threshold={threshold_arg or 'default'}, "
                f"action={action_arg or 'default'})..."
            )
            try:
                indi_client.set_coupling_mode(
                    mode_map[mode_arg],
                    drift_threshold=threshold,
                    correction_action=action_arg or None,
                )
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log(f"  done.")
            global _mb_desired_coupling_mode, _mb_desired_coupling_threshold, _mb_desired_coupling_action
            _mb_desired_coupling_mode = mode_map[mode_arg]
            _mb_desired_coupling_threshold = threshold
            _mb_desired_coupling_action = action_arg or None
            _save_mount_bridge_desired_state()
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_own_alignment":
            on = parse_qs(parsed.query).get("on", [""])[0]
            if on not in ("0", "1"):
                self._send_json({"success": False, "error": "on must be 0 or 1"}, status=400)
                return
            _mb_log("setting 'mount has its own alignment' to %s..." % ("on" if on == "1" else "off"))
            try:
                indi_client.set_mount_own_alignment(on == "1")
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_threshold":
            # Standalone threshold push, separate from /api/mount_bridge_coupling
            # above - added because the threshold input field previously only
            # ever reached the driver via a coupling-preset button click, so
            # editing it while Verify/Alert or Auto-correct was already active
            # silently had no effect even though the tile's own drift caption
            # (client-side, from the same input field) made it look like it
            # had (found live, 2026-07-29). The frontend only calls this while
            # one of those two modes is already active - see status_page.html's
            # applyThresholdChange().
            qs = parse_qs(parsed.query)
            threshold_arg = qs.get("threshold", [""])[0]
            try:
                threshold = _parse_threshold(threshold_arg)
            except ValueError:
                self._send_json({"success": False, "error": f"invalid threshold '{threshold_arg}'"}, status=400)
                return
            _mb_log(f"setting drift threshold to {threshold}...")
            try:
                indi_client.set_drift_threshold(threshold)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log(f"  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_align_config":
            # #191/#217: search radius/point count/min altitude for
            # candidate selection - these already existed as INDI properties
            # (AlignConfigNP) but had no GUI control at all until now (direct
            # feedback, 2026-08-10). Same one-field-at-a-time pattern as
            # /api/mount_bridge_threshold above.
            qs = parse_qs(parsed.query)
            try:
                values = {}
                if "radius" in qs:
                    values["RADIUS_DEG"] = _parse_threshold(qs["radius"][0])
                if "count" in qs:
                    values["POINT_COUNT"] = _parse_threshold(qs["count"][0])
                if "min_altitude" in qs:
                    values["MIN_ALTITUDE_DEG"] = _parse_threshold(qs["min_altitude"][0])
            except ValueError as e:
                self._send_json({"success": False, "error": f"invalid value: {e}"}, status=400)
                return
            if not values:
                self._send_json({"success": False, "error": "no radius/count/min_altitude given"}, status=400)
                return
            _mb_log(f"setting alignment point selection ({values})...")
            try:
                indi_client.set_number("PiFinder Mount Bridge", "ALIGN_CONFIG", values)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_align_direction":
            # #191: preferred-direction hard filter for candidate selection -
            # found live under real sky (direct feedback, 2026-08-10):
            # "vom Zenith aus wandert der PiFinder sonst gerne mal in eine
            # Region, die z.B. nicht geeignet ist" (e.g. a real obstruction
            # in one azimuth quadrant that min_altitude alone can't model).
            qs = parse_qs(parsed.query)
            direction = qs.get("direction", [""])[0].strip().upper()
            element = {
                "ANY": "ALIGN_DIR_ANY", "N": "ALIGN_DIR_N", "E": "ALIGN_DIR_E",
                "S": "ALIGN_DIR_S", "W": "ALIGN_DIR_W",
            }.get(direction)
            if element is None:
                self._send_json({"success": False, "error": f"invalid direction '{direction}' (expected ANY/N/E/S/W)"}, status=400)
                return
            _mb_log(f"setting alignment preferred direction to '{direction}'...")
            try:
                indi_client.set_switch("PiFinder Mount Bridge", "ALIGN_DIRECTION", element)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_manual_sync":
            # Manual, immediate one-shot: syncs the mount to PiFinder's
            # current solved position right now, regardless of Coupling
            # mode - the one case none of the presets react to on their own
            # is the mount having been moved entirely by hand (no Goto at
            # all involved).
            _mb_log("syncing mount from PiFinder's current position...")
            try:
                indi_client.trigger_manual_sync()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_goto_home":
            # Native OnStep Home (TELESCOPE_HOME.GO) - bypasses Mount Bridge,
            # works even while below horizon (§8.8 showstopper action).
            _mb_log("sending mount to its native Home position...")
            try:
                indi_client.trigger_goto_home()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_reposition_adopt":
            _mb_log("adopting the position PiFinder sees (answer to the Mount Bridge's question)...")
            try:
                indi_client.trigger_reposition_adopt()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_reconnect":
            _mb_log("reconnecting the Mount Bridge (it does not read one of its devices)...")
            try:
                indi_client.disconnect_device("PiFinder Mount Bridge")
                time.sleep(2.0)
                indi_client.connect_device("PiFinder Mount Bridge")
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_reposition_revert":
            # 2026-09-11, direct feedback: exposes REPOSITION_CONFIRM_NO
            # ("Revert to held target") - already-existing, already-safe
            # driver logic, previously only reachable by waiting up to 45s
            # or via the raw INDI Control Panel. See
            # trigger_reposition_revert()'s own docstring for why this is
            # PushTo-safe (verified live, doesn't touch PiFinder's own
            # push-to counter/target).
            _mb_log("reverting to the target now...")
            try:
                indi_client.trigger_reposition_revert()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_sync_to_pifinder_visible":
            # Below-horizon recovery action (§8.8 showstopper) - syncs the
            # mount to whatever PiFinder LX200 is CURRENTLY showing, no
            # freshness/source check (see sync_mount_to_pifinder_visible_
            # position()'s own docstring for why this is a deliberately
            # separate primitive from /api/mount_bridge_manual_sync).
            below_horizon = parse_qs(parsed.query).get("below_horizon", ["0"])[0] == "1"
            if below_horizon and not _control_host_pifinder():
                # A PiFinder Host, a PiFinder Client and any other computer keep the refusal below the horizon (#834 step 6).
                self._send_json({"success": False, "error": "a Sync below the horizon is only possible on a Control Host"}, status=409)
                return
            _mb_log("syncing mount to PiFinder's currently visible position%s..." % (
                " (below the horizon, confirmed by the user)" if below_horizon else ""))
            # A parked mount ignores Sync (INDI refuses motion/sync commands
            # while parked) - say so instead of sending something that goes
            # nowhere (found live 2026-11-24, OnStep "At Home and Parked").
            try:
                _mount = indi_client.active_mount_name()
                if _mount and indi_client.read_mount_state(_mount)["parked"] is True:
                    _mb_log(f"  not sent: {_mount} is parked.")
                    self._send_json(
                        {"success": False, "reason": "parked", "device": _mount,
                         "error": "The mount is parked. Unpark it first, then sync."},
                        status=409,
                    )
                    return
            except indi_client.INDIClientError:
                pass  # can't tell - fall through and let the sync + read-back decide
            try:
                target = indi_client.sync_mount_to_pifinder_visible_position(allow_below_horizon=below_horizon)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            # INDI accepted the command; did the mount take it? (issue #583:
            # a connected-but-silent driver accepts it and does nothing.)
            check = {"verified": None}
            try:
                check = indi_client.verify_mount_position(target[0], target[1])
            except Exception as e:
                _mb_log(f"  could not verify the sync: {e}")
            if check.get("verified") is False:
                _mb_log(
                    "  sent, but the mount did not take it: it still reports {:.3f}h {:+.2f} deg, {:.1f}' from the target".format(
                        check.get("mount_ra_h", 0.0), check.get("mount_dec", 0.0), check.get("separation_arcmin", 0.0)
                    )
                )
            else:
                _mb_log("  done." if check.get("verified") else "  done (not verified).")
            self._send_json({"success": True, **check})
            return

        if parsed.path == "/api/mount_bridge_set_position":
            # "The telescope points at ..." (2026-12-05, below-horizon cards): the user names where the telescope points - the pole,
            # or 45 degrees high / the horizon in N, E, S or W - and the Mount Bridge syncs the mount there (nothing moves, never a
            # GoTo: the mount's own position is unknown at that moment) and holds it. The page then sets PiFinder the same way as
            # "Sync PiFinder from mount". ?spot=pole | high | horizon, &dir=N|E|S|W for high and horizon.
            query = parse_qs(parsed.query)
            spot = (query.get("spot") or [""])[0]
            direction = (query.get("dir") or [""])[0].upper()
            try:
                indi_client.telescope_spot_altaz(spot, direction, 45.0)
            except ValueError as e:
                self._send_json({"success": False, "error": str(e)}, status=400)
                return
            try:
                _mount = indi_client.active_mount_name()
                if _mount and indi_client.read_mount_state(_mount)["parked"] is True:
                    _mb_log(f"telescope position not set: {_mount} is parked.")
                    self._send_json(
                        {"success": False, "reason": "parked", "device": _mount,
                         "error": "The mount is parked. Unpark it first, then set the position."},
                        status=409,
                    )
                    return
            except indi_client.INDIClientError:
                pass  # can't tell - the Sync and its read-back decide
            try:
                spot_set = indi_client.set_telescope_position(spot, direction)
            except indi_client.INDIClientError as e:
                _mb_log(f"telescope position not set: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("telescope points at {} (Alt {:.1f}, Az {:.0f}): mount synced to {:.3f}h {:+.2f} deg, nothing moves.".format(
                spot_set["name"], spot_set["alt"], spot_set["az"], spot_set["ra"], spot_set["dec"]))
            check = {"verified": None}
            try:
                check = indi_client.verify_mount_position(spot_set["ra"], spot_set["dec"])
            except Exception as e:
                _mb_log(f"  could not verify the sync: {e}")
            if check.get("verified") is False:
                _mb_log("  sent, but the mount did not take it: {:.1f}' from the spot".format(check.get("separation_arcmin", 0.0)))
            self._send_json({"success": True, **spot_set, **check})
            return

        if parsed.path == "/api/clock_fix":
            # User-triggered only: write KStars' location and time to the mount and verify that it took them.
            result = _clock_fix_mount()
            for step in result["steps"]:
                _mb_log("Mount time and location from KStars: %s %s" % ("ok -" if step["ok"] else "FAILED -", step["text"]))
            self._send_json(result)
            return

        if parsed.path == "/api/clock_fix_client":
            # User-triggered only, Control Host only: KStars' location here to KStars on the PiFinder Client.
            result = _clock_fix_client(self.headers.get("Authorization"))
            for step in result["steps"]:
                _mb_log("Location of the PiFinder Client from KStars: %s %s" % ("ok -" if step["ok"] else "FAILED -", step["text"]))
            self._send_json(result)
            return

        if parsed.path == "/api/mount_unpark":
            # User-triggered only: a parked mount ignores Sync and Goto.
            try:
                device = indi_client.active_mount_name()
                if not device:
                    self._send_json({"success": False, "error": "no mount is configured in the Mount Bridge"}, status=409)
                    return
                _mb_log(f"unparking '{device}' (user request)...")
                ok = indi_client.unpark_mount(device)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  unparked." if ok else "  the mount did not report unparked within 20 s.")
            self._send_json({"success": ok, "device": device, "error": None if ok else "the mount did not report unparked within 20 s"})
            return

        if parsed.path == "/api/mount_reconnect":
            # User-triggered only (issue #583): disconnect/connect the coupled
            # mount's INDI driver. Never while Ekos guides, and never on its own.
            if _guiding_hold_active:
                self._send_json({"success": False, "error": "Ekos is guiding - stop guiding before reconnecting the mount driver"}, status=409)
                return
            try:
                device = indi_client.active_mount_name()
                if not device:
                    self._send_json({"success": False, "error": "no mount is configured in the Mount Bridge"}, status=409)
                    return
                _mb_log(f"reconnecting mount driver '{device}' (user request)...")
                ok = indi_client.reconnect_device(device)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mount_silence.reset()
            _mb_log("  reconnected." if ok else "  the driver did not report connected again within 20 s.")
            self._send_json({"success": ok, "device": device, "error": None if ok else "the driver did not report connected again within 20 s"})
            return

        if parsed.path == "/api/optical_train_sync":
            # Manual trigger (docs/concepts/optical_train_device_sync.md §4.2)
            # - covers a mount driver switch the automatic Full-Simulation
            # on/off pair (§4.1) never sees, e.g. a user directly linking a
            # new real mount driver via KStars/the StellarMate app (the
            # 2026-09-26 session's own real-hardware transition). Swaps every
            # optical-train field whose CURRENT value is exactly
            # `from_device` to `to_device` - not just "mount", see
            # swap_optical_train_devices()'s own docstring.
            qs = parse_qs(parsed.query)
            from_device = qs.get("from_device", [_OPTICAL_TRAIN_SIM_DEVICE])[0]
            to_device = qs.get("to_device", [""])[0]
            if not to_device:
                self._send_json({"success": False, "error": "to_device is required"}, status=400)
                return
            _mb_log(f"syncing optical trains: \"{from_device}\" -> \"{to_device}\"...")
            try:
                changed = indi_client.swap_optical_train_devices(from_device, to_device)
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log(f"  done: {changed}" if changed else "  done: nothing matched, no train changed.")
            self._send_json({"success": True, "changed": changed})
            return

        if parsed.path == "/api/mount_bridge_goto_held":
            # Manual, immediate one-shot: sends the mount to the held
            # Push-To (PUSH_TO_TARGET), not PiFinder's current live position (see
            # trigger_goto_held()'s own docstring) - the recovery action for
            # when the mount was physically disturbed (bumped, a
            # friction-clutch slip, overbalance) and PiFinder's own live
            # solve reflects that same disturbance, not the original intent.
            _mb_log("sending mount back to the target...")
            try:
                indi_client.trigger_goto_held()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_align_held":
            # Manual, immediate one-shot: sends the Push-To (PUSH_TO_TARGET) to
            # PiFinder itself (see trigger_align_held()'s own docstring) -
            # unlike goto_held above, this corrects PiFinder's own belief
            # about "what am I pushed-to" rather than the mount, so a later
            # Mount Bridge restart doesn't re-read PiFinder's still-wrong
            # target as its recovery baseline and slew the mount right back.
            _mb_log("sending the target to PiFinder...")
            try:
                indi_client.trigger_align_held()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_abort":
            # Emergency stop - see #179. Two steps, in this order:
            # 1. ABORT_MOUNT stops the mount's *current* physical motion
            #    immediately.
            # 2. Coupling -> Off (same as Decouple/onDecoupleClick()) stops
            #    Mount Bridge from re-triggering another correction on its
            #    next poll tick - found live 2026-08-07: sending ABORT
            #    alone stopped the mount for a moment, then Auto-correct/
            #    Goto-Forward just synced and re-slewed it right back
            #    toward the same target, since nothing about the drift/mode
            #    that caused the original correction had changed. A stop
            #    button that only pauses for one tick isn't a stop button.
            _mb_log("EMERGENCY STOP: sending ABORT to the mount...")
            try:
                indi_client.trigger_abort_mount()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  decoupling (Coupling -> Off) so nothing re-triggers another correction...")
            try:
                indi_client.set_coupling_mode("MODE_OFF")
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_multialign_start":
            # #191/#217: kicks off a Multi-Point Alignment sequence. Fresh
            # candidates are fetched by the driver itself on every Start
            # (fetchAlignmentCandidates()) - nothing to pass from here.
            # Independent of Coupling mode, same as Manual Sync/Abort above.
            _mb_log("starting Multi-Point Alignment...")
            try:
                indi_client.trigger_multipoint_align_start()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  started - see the Alignment progress readout for per-point status.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_align_save":
            _mb_log("saving the alignment model on OnStep...")
            try:
                indi_client.trigger_onstep_align_save()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  sent - see the Mount Bridge's log (OnStep does not confirm it).")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/mount_bridge_multialign_stop":
            # #217: verified live against Telescope Simulator that this
            # correctly aborts an in-progress sequence at the INDI level
            # (stopMultiPointAlignment() -> abortMount()) - the earlier
            # "can't abort" report traced to this button not existing in the
            # GUI at all, not to a backend fault.
            _mb_log("stopping Multi-Point Alignment...")
            try:
                indi_client.trigger_multipoint_align_stop()
            except indi_client.INDIClientError as e:
                _mb_log(f"  failed: {e}")
                self._send_json({"success": False, "error": str(e)}, status=502)
                return
            _mb_log("  done.")
            self._send_json({"success": True})
            return

        if parsed.path == "/api/extra_packages_link":
            # Link ~/.config/pifinder_stellarmate/package.list.local to the chosen file (path=...); checked first.
            self._send_json(extra_packages.link(parse_qs(parsed.query).get("path", [""])[0]))
            return

        if parsed.path == "/api/extra_packages_unlink":
            # Remove that link; the user's file stays.
            self._send_json(extra_packages.unlink())
            return

        if parsed.path == "/api/catalog_images_start":
            # Start or resume the download of PiFinder's object images (catalog_images.py); checks free space and the image server.
            self._send_json(catalog_images.start())
            return

        if parsed.path == "/api/catalog_images_import":
            # Copy the missing pictures from a folder on this device (path=...: a USB drive, the SMB share "Pictures", any folder).
            path = parse_qs(parsed.query).get("path", [""])[0]
            self._send_json(catalog_images.start_import(path))
            return

        if parsed.path == "/api/catalog_images_export":
            # Copy this device's pictures into <path>/PiFinder_catalog_images: a USB drive, the SMB share "Pictures" or any folder
            # (path=...; mount=... still accepted).
            qs = parse_qs(parsed.query)
            self._send_json(catalog_images.start_export(qs.get("path", qs.get("mount", [""]))[0]))
            return

        if parsed.path == "/api/catalog_images_eject":
            # Unmount and power off a USB drive (mount=...) so it can be pulled.
            mount = parse_qs(parsed.query).get("mount", [""])[0]
            self._send_json(catalog_images.eject(mount))
            return

        if parsed.path == "/api/catalog_images_stop":
            # Pause the download; pictures cut off by the stop are removed so the next run fetches them again.
            self._send_json(catalog_images.stop())
            return

        if parsed.path == "/api/catalog_images_dont_ask":
            # "Don't ask again" on the banner at the top: the banner stays hidden; the row in Device, Data and Service remains.
            self._send_json(catalog_images.set_dont_ask(True))
            return

        if parsed.path == "/api/gsc_sim_start":
            # Start the GSC sky simulation (gsc_sim.py). landing: off | typical | large; the mount followed: see _gsc_sim_mount()
            # (refused with a reason when no mount is known). The old PiFinder Simulator device is disconnected while it runs.
            qs = parse_qs(parsed.query)
            landing = qs.get("landing", ["typical"])[0]
            if landing not in gsc_sim.LANDING:
                self._send_json({"ok": False, "error": f"invalid landing '{landing}'"}, status=400)
                return
            mount, error = _gsc_sim_mount()
            if not mount:
                _mb_log(f"GSC simulation: not started - {error}")
                self._send_json({"ok": False, "error": error}, status=409)
                return
            _mb_log(f"GSC simulation: starting (landing '{landing}', following '{mount}')...")
            result = gsc_sim.start(landing=landing, device=mount, indi=indi_client)
            _mb_log("GSC simulation: " + ("started." if result.get("ok") else f"not started - {result.get('error')}"))
            self._send_json(result, status=200 if result.get("ok") else 409)
            return

        if parsed.path == "/api/gsc_sim_set_landing":
            # Change the landing error of the RUNNING GSC simulation (bm 00237): the follower takes it without a restart, Test Mode,
            # solving source, followed mount and coupling stay as they are; the new error applies to the next GoTo that finishes.
            qs = parse_qs(parsed.query)
            landing = qs.get("landing", [""])[0]
            if landing not in gsc_sim.LANDING:
                self._send_json({"ok": False, "error": f"invalid landing '{landing}'"}, status=400)
                return
            _mb_log(f"GSC simulation: landing error -> '{landing}'...")
            result = gsc_sim.set_landing(landing)
            _mb_log("GSC simulation: " + ((f"landing error is now '{landing}'" + (" (follower restarted)" if result.get("restarted") else ""))
                                          if result.get("ok") else f"landing error not changed - {result.get('error')}"))
            self._send_json(result, status=200 if result.get("ok") else 409)
            return

        if parsed.path == "/api/gsc_sim_stop":
            _mb_log("GSC simulation: stopping...")
            result = gsc_sim.stop(indi=indi_client)
            _mb_log("GSC simulation: stopped.")
            self._send_json(result)
            return

        if parsed.path == "/api/truth_injector_toggle":
            global _truth_injector_desired
            # device: optional override, see TRUTH_INJECTOR_DEFAULT_DEVICE's
            # own comment - "PiFinder Simulator" (independent truth) unless
            # a caller explicitly asks for "Telescope Simulator" (Multi-Point
            # Alignment's mount-mirroring case).
            qs = parse_qs(parsed.query)
            requested_device = qs.get("device", [TRUTH_INJECTOR_DEFAULT_DEVICE])[0]
            requested_host = qs.get("host", ["127.0.0.1"])[0] or "127.0.0.1"
            # 2026-09-27, live-caught: reseedFakeSolve() toggles the injector
            # off, does a one-shot /api/fake_solve_enable_from_mount (which
            # itself sets fake_solve_active=true), then toggles again to turn
            # it back on. That second toggle's own auto-detect (below) reads
            # fake_solve_active_live - which the one-shot seed it just did
            # already made true - and concludes "something's already on,
            # this click means stop", turning it off instead of restarting
            # it. Full Simulation was left silently, permanently off after
            # every single "Re-seed from mount" click. An explicit
            # `direction=on`/`off` bypasses the ambiguous combined-state
            # check entirely for a caller that already knows, unambiguously,
            # which direction it wants - the auto-detect below is for a
            # genuine, undirected user click only.
            direction = qs.get("direction", [""])[0]
            if direction not in ("", "on", "off"):
                self._send_json({"success": False, "error": f"invalid direction '{direction}'"}, status=400)
                return
            if not _valid_pifinder_host(requested_host):
                self._send_json({"success": False, "error": f"invalid host '{requested_host}'"}, status=400)
                return
            with _truth_injector_lock:
                # Decide On/Off from the REAL, live combined state (2026-09-09,
                # "OFF ist OFF") - not just `_truth_injector_desired`, which
                # only remembers THIS toggle's own intent and stays False if
                # e.g. Manual one-shot seed (#205) is what's actually holding
                # fake_solve_active true. A click while anything is injected
                # always clears it - "start" only fires when truly nothing is.
                # Skipped entirely when `direction` was given explicitly (see
                # comment above).
                should_stop = (
                    direction == "off" if direction
                    else (_truth_injector_desired or _pifinder_fake_solve_active_live(requested_host))
                )
                if should_stop:
                    _truth_injector_desired = False
                    _mb_log("stopping PiFinder Truth Injector / clearing Injected Solve...")
                    try:
                        _truth_injector_stop()
                    except Exception as e:
                        _mb_log(f"  failed: {e}")
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    _imu_injector_stop()
                    _mb_log("  done.")
                else:
                    _truth_injector_desired = True
                    _mb_log(f"starting PiFinder Truth Injector (feeding '{requested_device}''s "
                             "position into PiFinder's /api/fake_solve, simulator testing only)...")
                    try:
                        _truth_injector_start(requested_device, requested_host)
                    except Exception as e:
                        _truth_injector_desired = False
                        _mb_log(f"  failed: {e}")
                        self._send_json({"success": False, "error": str(e)}, status=502)
                        return
                    _imu_injector_start(requested_device, requested_host)
                    _mb_log("  started.")
            self._send_json({"success": True})
            return

        self.send_error(404)


def main():
    # 0.0.0.0: reachable from other devices on the LAN, not just this Pi.
    # The page itself and the destructive actions (delete + reinstall, sudo
    # reboot) require the stellarmate account's own password (see
    # _require_auth()); /state, /log, /shutdown stay open (see their own
    # comments). Do not expose this port beyond a private home/observatory
    # LAN regardless.
    global _server, _hwtest_running
    _server = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    if _reattach_run():
        print("Picked up a setup/restore run that a previous Control Center process started.", flush=True)
    print(f"PiFinder setup GUI listening on http://0.0.0.0:{PORT}/ (all interfaces)")
    # Run Test Hardware once automatically on every Control Center start
    # (not just on a manual button click) - the tile would otherwise sit on
    # the bare "present (not yet tested)" presence check, possibly for a long
    # time, after every restart (including the one that just deployed this
    # feature - see basic-memory pifinder-stellarmate/00048). No mutex check
    # needed here: nothing else can possibly be running yet this early.
    _hwtest_running = True
    threading.Thread(target=_startup_hardware_test, daemon=True).start()
    # #118: auto-heal "PiFinder LX200"'s silent stale-connection bug after a
    # pifinder.service restart - see _pifinder_lx200_reconnect_watchdog()'s
    # own docstring.
    threading.Thread(target=_pifinder_lx200_reconnect_watchdog, daemon=True).start()
    # Mirrors this device's own mode/role state into "PiFinder LX200"'s
    # PIFINDER_MODE INDI property - see _pifinder_mode_indi_mirror_watchdog()'s
    # own docstring.
    threading.Thread(target=_pifinder_mode_indi_mirror_watchdog, daemon=True).start()
    # #191/#217: found live (2026-08-10) - this unit's own KillMode=process
    # (see its own comment in the .service file, needed for Uninstall's
    # --selfmove continuation) means a restart/redeploy does NOT kill this
    # process's subprocess children, only the main process itself. A Truth
    # Injector left running from a previous instance survives as an orphan,
    # invisible to this fresh instance's own _truth_injector_desired=False -
    # directly contradicting this feature's own documented guarantee
    # ("always starts back OFF... never persists across reboots") and, worse,
    # silently keeps feeding PiFinder a synthetic solve indefinitely with no
    # visible control anywhere. Enforce the guarantee for real: kill any
    # stray instance by command line before the watchdog (which only manages
    # processes THIS instance itself started) takes over.
    killed = subprocess.run(
        ["pkill", "-f", "test_tools/pifinder_truth_injector.py"],
    ).returncode == 0
    if killed:
        _mb_log("killed a stray PiFinder Truth Injector process left over from before this restart.")
    if subprocess.run(["pkill", "-f", str(IMU_INJECTOR_SCRIPT)]).returncode == 0:
        _mb_log("killed a stray PiFinder IMU Injector process left over from before this restart.")
    # Found live (2026-09-13, on the actual device this process feeds - not
    # the remote-coupling case below): killing the stray process above does
    # NOT clear PiFinder's own fake_solve_active flag on 127.0.0.1 - only
    # _truth_injector_stop() does that, and it's only ever called from a
    # graceful toggle-off, never from this startup path. Confirmed live: a
    # Truth Injector left desired-on across an ungraceful restart (kill/
    # crash/redeploy) left fake_solve_active stuck True with no process left
    # to blame it on - PiFinder then kept serving a frozen fake position
    # (wrong Alt, no "below horizon", stale-reading Drift) forever after,
    # completely invisible from this GUI since the stray-process check above
    # only looks for the process, not the flag it leaves behind. Same
    # unconditional cleanup as the remote case below, just for this device
    # itself.
    _cleared_local_80 = _pifinder_disable_fake_solve("80")
    _cleared_local_8080 = _pifinder_disable_fake_solve("8080")
    if _cleared_local_80 or _cleared_local_8080:
        _mb_log(
            "cleared a stale local Injected Solve flag left stuck on from before this restart."
        )
    threading.Thread(target=_truth_injector_watchdog, daemon=True).start()
    # #240: readiness + self-healing for Mount Bridge itself - see its own
    # comment for the full rationale. Restore what was desired before the
    # last restart (MOUNT_BRIDGE_DESIRED_STATE_FILE) BEFORE starting the
    # watchdog, so its very first tick already has something to compare
    # against instead of a blank slate.
    _load_mount_bridge_desired_state()
    # Found live (2026-09-13), direct feedback ("Driftanzeige ist nicht
    # korrekt, obwohl der Treiber korrekt verbunden ist"): the stray-local-
    # process kill above (and _truth_injector_stop()'s own disable calls)
    # only ever clear fake_solve_active on 127.0.0.1 - a Control host whose
    # Truth Injector was feeding a REMOTE PiFinder when this process last
    # went down (any restart that isn't a graceful toggle-off: a redeploy,
    # a crash, systemd restart) leaves that remote's fake_solve_active
    # flag stuck true with nothing left to keep refreshing it. The remote
    # PiFinder itself then keeps reporting a frozen, aging position
    # instead of "no solve" - which Mount Bridge (coupled to that same
    # remote) correctly reads as stale (SOLVE_FRESHNESS) but the GUI keeps
    # showing "Full Simulation: on" as if it were still live. Same
    # guarantee as the local case, extended to wherever this device was
    # last actually configured to feed - _last_known_lx200_remote is the
    # one persisted fact that says which remote that could even be.
    if _last_known_lx200_remote:
        _remote_host_for_cleanup = _last_known_lx200_remote.rsplit(":", 1)[0]
        _cleared_80 = _pifinder_disable_fake_solve("80", _remote_host_for_cleanup)
        _cleared_8080 = _pifinder_disable_fake_solve("8080", _remote_host_for_cleanup)
        if _cleared_80 or _cleared_8080:
            _mb_log(
                f"sent a fake-solve-off reset to remote PiFinder '{_remote_host_for_cleanup}' on startup "
                "(clears any Injected Solve flag left stuck on from before this restart, if there was one)."
            )
    threading.Thread(target=_mount_bridge_readiness_watchdog, daemon=True).start()
    threading.Thread(target=_host_guard_watchdog, daemon=True).start()
    threading.Thread(target=_indiserver_health_watchdog, daemon=True).start()
    threading.Thread(target=_link_heal_watchdog, daemon=True).start()
    threading.Thread(target=_clock_observer, daemon=True).start()
    threading.Thread(target=_gsc_sim_restore_watchdog, daemon=True).start()
    # #372 (simplified) - independent of the readiness watchdog above; see
    # _guiding_hold_watchdog()'s own docstring.
    threading.Thread(target=_guiding_hold_watchdog, daemon=True).start()
    # One-time check, not a watchdog: an already-running pifinder.service
    # left over from before this Control Center's own start (e.g. surviving
    # an Update run from before the setup script's start->restart fix, or a
    # manual `systemctl start` from outside this GUI) won't self-correct on
    # its own - just log it once so it's visible instead of silently stale.
    # Deliberately not auto-restarted: this only reports, it never
    # interrupts a possibly-active observing session on its own initiative.
    if _pifinder_service_settings_stale():
        _mb_log(
            "pifinder.service is running with a stale scheduling priority (doesn't match the "
            "currently configured Nice=/CPUWeight=) - restart it (Mode tile or the Control Center "
            "itself) to apply the current settings."
        )
    _server.serve_forever()


if __name__ == "__main__":
    main()
