#!/usr/bin/env python3
"""
Minimal, framework-agnostic INDI protocol client - stdlib only (`socket` +
`xml.parsers.expat`), no `PyIndi`. Deliberately narrow: only understands the
handful of message shapes this project's Mount Bridge web integration needs
(see docs/concepts/mount_bridge_web_integration.md) - not a general-purpose
INDI client. A wider client means more protocol surface that has to be
gotten right for no benefit here.

Framework-agnostic on purpose: no `http.server`/`bottle` import anywhere in
this module. The Control Center (`gui_installer/server.py`) is the first
caller, but the same module is meant to be reusable, unchanged, by PiFinder's
own bottle-based web interface later (see the concept doc's Portability
Strategy) - only a thin route-layer adapter should differ between the two.

Protocol note: indiserver streams a continuous sequence of sibling top-level
XML elements (<defTextVector>, <defSwitchVector>, ...), not one well-formed
document with a single root. A strict single-document parser like
xml.parsers.expat rejects a second top-level element with "junk after
document element" once the first one closes. Worked around here by feeding
the parser a synthetic, never-closed wrapper root (<indiwrapper>) before any
real data - everything indiserver actually sends is then treated as (nested)
children of that root, which expat never complains about since it's never
closed. This is the standard workaround for parsing INDI's wire protocol
with a strict incremental XML parser; verified live against a real
`indiserver` (Simulators profile, `Telescope Simulator`'s `CONNECTION`
property and 25 others) before being written here as this module.
"""
import os
import socket
import subprocess
import time
import xml.parsers.expat
from typing import Optional
from xml.sax.saxutils import escape as _xml_escape

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7624

# Named timeout tiers, consolidated here instead of scattered ad hoc literals
# across server.py/indi_client.py (each value already existed somewhere before
# this - this only gives them one shared name and place, not new numbers).
# Pick the tier that matches *why* a call is timed the way it is, not just
# "whatever number happened to work":
DEFAULT_TIMEOUT = 3.0        # interactive: a user just clicked something and is watching for a result
TIMEOUT_BACKGROUND_POLL = 7.0        # passive, periodic UI polling - indiserver occasionally answers slowly
                                      # under load, and flapping the UI over that is worse than a slow number
                                      # (see /api/mount_bridge_status's own long-standing comment)
DEVICE_TIMEOUT_BACKGROUND_POLL = 3.0  # the extra per-device lookups nested inside that same background poll
TIMEOUT_FAST_POLL = 2.0        # tight-cadence, best-effort readouts where a single miss just skips one
                                # update (e.g. mount_bridge_drift()) - never gates a button's enabled state
TIMEOUT_QUICK_RETRY = 1.0      # short-lived polling loop with its own retry/backoff already built around it
                                # (e.g. waiting for a just-restarted driver to answer) - a slow individual
                                # attempt should fail fast so the loop can just try again

_VECTOR_TAGS = {
    "defTextVector": "text",
    "defSwitchVector": "switch",
    "defNumberVector": "number",
}
_ELEMENT_TAGS = {"defText", "defSwitch", "defNumber"}


class INDIClientError(Exception):
    """Raised for connection/protocol failures talking to indiserver."""


def get_properties(
    device: Optional[str] = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    stop_after: Optional[set] = None,
) -> dict:
    """
    Opens a short-lived connection to indiserver, sends getProperties for
    the given device (or every device if None), and collects every
    def*Vector element sent back within the read timeout.

    Returns {device_name: {property_name: {"type": "text"|"switch"|"number",
    "state": <IPS state string>, "elements": {element_name: value}}}}.

    A single getProperties round-trip only returns each property's current
    *definition* (defXxxVector) - indiserver sends the live values as part
    of that same definition for properties that already have a value, which
    is all this read-only status feature needs (Phase 1). It does not need
    to distinguish a fresh define from a later update (setXxxVector) since
    it never keeps the connection open long enough to see one.

    `stop_after` (2026-08-30): an optional set of property names for `device`
    - once all of them have been seen, return immediately instead of relying
    on the general SETTLE_GAP quiet-period below. Only useful together with
    `device`, for a caller that knows in advance it only needs a handful of
    specific, early-defined base properties (e.g. just CONNECTION) from a
    device that might otherwise stream continuous live updates for OTHER
    properties (a tracking mount's coordinates) fast enough that a
    quiet-period never naturally occurs - see mount_bridge_status()'s two
    per-device connection-state lookups for exactly this case.
    """
    result: dict = {}
    current: dict = {}

    def start_element(name, attrs):
        if name in _VECTOR_TAGS:
            current.clear()
            current["device"] = attrs.get("device")
            current["property"] = attrs.get("name")
            current["type"] = _VECTOR_TAGS[name]
            current["state"] = attrs.get("state")
            current["elements"] = {}
            current["_active"] = None
        elif name in _ELEMENT_TAGS and current:
            if "elements" not in current:
                # Reproduced live against real indiserver traffic (see
                # basic-memory pifinder-stellarmate note on this bug): a
                # def{Text,Switch,Number} element occasionally arrives while
                # `current` still holds a stale, non-empty leftover from
                # elsewhere in the stream without an "elements" key (exact
                # trigger not fully pinned down - intermittent, ~1 in 10-50
                # queries against an actively-polling device). Crashing the
                # whole read (and thus the HTTP request calling it) on a
                # single unexpected element is worse than dropping that one
                # element - every other property still parses fine.
                return
            current["_active"] = attrs.get("name")
            current["elements"][current["_active"]] = ""

    def char_data(data):
        if current.get("_active"):
            current["elements"][current["_active"]] += data

    def end_element(name):
        if name in _VECTOR_TAGS:
            dev = current.get("device")
            prop = current.get("property")
            if dev and prop:
                for key in current["elements"]:
                    current["elements"][key] = current["elements"][key].strip()
                result.setdefault(dev, {})[prop] = {
                    "type": current["type"],
                    "state": current["state"],
                    "elements": current["elements"],
                }
            current.clear()
        elif name in _ELEMENT_TAGS:
            current["_active"] = None

    parser = xml.parsers.expat.ParserCreate()
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.CharacterDataHandler = char_data
    parser.Parse(b"<indiwrapper>", False)

    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as e:
        raise INDIClientError(f"Could not connect to indiserver at {host}:{port}: {e}") from e

    try:
        request = (
            f'<getProperties version="1.7" device="{device}"/>'
            if device
            else '<getProperties version="1.7"/>'
        )
        try:
            sock.sendall(request.encode())
        except OSError as e:
            # indiserver can reset the connection right after accept (seen 2026-12-05 on stellarmate-lk during a profile restart):
            # an uncaught ConnectionResetError here killed the Control Center's Mount Bridge readiness watchdog for good.
            raise INDIClientError(f"Lost connection to indiserver while sending: {e}") from e
        # Hard wall-clock deadline for the whole read, NOT "stop after N
        # seconds of silence" - a *connected* device (the normal case once
        # Phase 3 has run) keeps the connection continuously busy with
        # periodic setXxxVector updates (e.g. a connected mount broadcasting
        # its coordinates), which never produces a quiet gap for a
        # silence-based read loop to stop on. Found live: a single
        # get_properties() call against an already-connected "Telescope
        # Simulator" hung indefinitely under the old silence-based version
        # of this function - fixed by capping total read time instead,
        # regardless of how much traffic keeps arriving. This deadline
        # remains the ultimate safety net below - it's what still protects
        # against exactly that old hang.
        #
        # SETTLE_GAP (2026-08-30, direct feedback: "so kann man doch nicht
        # ernsthaft ins Rennen gehen" - measured live, exact 7.01s/13.01s
        # timings, see basic-memory pifinder-stellarmate): before this, the
        # loop above always ran until the FULL deadline even on a completely
        # successful, fast reply - a live device's connection never gives it
        # a "not chunk" EOF to stop on early (indiserver keeps it open), so
        # every single call against an actively-connected device burned its
        # entire timeout budget for no reason. mount_bridge_status() chains
        # up to three such calls (7s + 3s + 3s), which is exactly where the
        # measured 13.01s came from. Over loopback, indiserver sends a
        # device's whole defXxxVector burst in one or two TCP segments,
        # essentially instantly - once we've received at least one complete
        # element, a short SETTLE_GAP of genuine silence reliably means "that
        # burst has finished," not "the device went quiet forever" (Mount
        # Bridge/a tracking mount's *live* setXxxVector updates afterward are
        # spaced by its own polling period, far longer than this gap). If
        # nothing at all has arrived yet, this still waits out the full
        # remaining deadline exactly as before - only the already-got-data
        # case gets faster, the already-documented no-data timeout is
        # unchanged.
        SETTLE_GAP = 0.4
        deadline = time.monotonic() + timeout
        got_any_element = False
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                wait_for = min(remaining, SETTLE_GAP) if got_any_element else remaining
                sock.settimeout(wait_for)
                try:
                    chunk = sock.recv(65536)
                except socket.timeout:
                    if got_any_element:
                        break  # settled - the initial burst is done
                    continue  # nothing at all yet - keep waiting out the full deadline
                if not chunk:
                    break
                parser.Parse(chunk, False)
                if result:
                    got_any_element = True
                if stop_after and device and stop_after.issubset(result.get(device, {}).keys()):
                    break  # got everything this caller asked for - no need to wait for a quiet gap at all
        except xml.parsers.expat.ExpatError as e:
            raise INDIClientError(f"Malformed INDI XML from indiserver: {e}") from e
        except OSError as e:
            # sendall()/recv() can also fail after connect() succeeded (e.g.
            # ConnectionResetError if indiserver restarts mid-read while a
            # profile's driver list changes) - only socket.timeout above is
            # a normal/expected outcome, everything else here means the
            # caller got an empty/partial result for the wrong reason and
            # should see why, not silently read as "device not loaded".
            raise INDIClientError(f"Lost connection to indiserver while reading: {e}") from e
    finally:
        sock.close()

    return result


def _connection_state(device_props: Optional[dict]) -> Optional[bool]:
    """True/False from a device's own CONNECTION.CONNECT, None if that
    property isn't defined at all (device not loaded, or never queried)."""
    if not device_props:
        return None
    conn = device_props.get("CONNECTION")
    if not conn:
        return None
    return conn["elements"].get("CONNECT") == "On"


def mount_bridge_status(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    device_timeout: float = 1.5,
) -> dict:
    """
    Read-only snapshot of "PiFinder Mount Bridge"'s relevant properties (see
    docs/concepts/mount_bridge_web_integration.md §4 for the verified
    property reference this maps to), plus each linked device's own
    connection state - used for the Control Center's connection diagram.
    Returns a dict with:
      - "running": bool - whether Mount Bridge answered at all
      - "bridge_connected": bool or None - Mount Bridge's own CONNECTION state
      - "active_pifinder"/"active_mount": str or None - ACTIVE_DEVICES elements
      - "pifinder_connected"/"mount_connected": bool or None - the linked
        devices' own CONNECTION state (None if not set/queryable yet)
      - "coupling_mode": str or None - whichever BRIDGE_MODE element is "On"
      - "correction_action": "sync"/"goto"/None - whichever CORRECTION_ACTION
        element is "On", normalized to set_coupling_mode()'s own short-form
        vocabulary - only meaningful when coupling_mode is MODE_AUTO_CORRECT
      - "drift_arcmin": float or None - current DRIFT_STATUS reading
      - "drift_threshold": float or None - current DRIFT_THRESHOLD reading -
        added 2026-08-06: status_page.html's own Threshold input field had
        no way to ever learn the driver's actual current value (a page
        reload always showed its hardcoded HTML default, 5, regardless of
        what was really set) - found live to cause the field showing a
        stale value that a later coupling-preset click would then push,
        silently overwriting a real, different threshold the driver
        already had.
      - "target_source_age_sec": float or None - seconds since TARGET_SOURCE
        last actually changed (see pifinder_mount_bridge.h's own comment) -
        added 2026-08-31 for the Control Center's drift-guidance banner.
      - "solve_freshness_max_age_sec": float or None - the driver's own
        SOLVE_FRESHNESS max-age setting, i.e. what isPiFinderSolveFresh()
        itself compares against - added 2026-08-31, same purpose.
      - "settings_host"/"settings_port": str or None - BRIDGE_SETTINGS'
        own INDISERVER_HOST/PORT, i.e. where the *driver itself* thinks
        indiserver is - not necessarily this function's own host/port args
      - "settings_correct": bool - settings_host/port actually match this
        function's own host/port (treating "localhost"/"127.0.0.1" as the
        same thing - the driver's own default is the string "localhost")
        *and* active_pifinder is exactly "PiFinder LX200" (its own fixed
        default) - a quick "is Mount Bridge pointed at the right things"
        sanity check, surfaced in the tile per user request rather than
        only being visible via the INDI Control Panel.
      - "mount_web_ip": str or None - the mount device's own DEVICE_ADDRESS.
        ADDRESS, i.e. the IP the mount driver itself connects to, but only
        when CONNECTION_MODE says that connection is CONNECTION_TCP (a
        serial/USB-connected mount has no IP at all here). This is the same
        IP the mount's own onboard web UI listens on (OnStep's WiFi module
        serves both its LX200 command port and its web interface from the
        same address) - added 2026-08-09 for the Control Center's "open all
        the important links at once" button, no separate INDI round-trip
        needed since mt_props below already has the mount's full property
        set from the connection-state lookup just above it.
    All fields besides "running" are None (or False for settings_correct)
    if the device isn't running/known. `device_timeout` is shorter than
    `timeout` for the two extra per-device lookups (kept modest since this
    function is polled regularly - see status_page.html's
    refreshMountBridgeStatus()).
    """
    props = get_properties(device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout)
    device_props = props.get("PiFinder Mount Bridge")
    if not device_props:
        return {
            "running": False,
            "bridge_connected": None,
            "active_pifinder": None,
            "active_mount": None,
            "pifinder_connected": None,
            "mount_connected": None,
            "coupling_mode": None,
            "correction_action": None,
            "drift_arcmin": None,
            "drift_threshold": None,
            "settings_host": None,
            "settings_port": None,
            "settings_correct": False,
            "target_source": None,
            "target_source_age_sec": None,
            "solve_freshness_max_age_sec": None,
            "mount_reject_active": False,
            "mount_reject_message": None,
            "mount_web_ip": None,
            "mount_type_raw": None,
            "pifinder_mount_type": None,
            "pifinder_screen_direction": None,
            "orientation_state": None,
            "align_radius": None,
            "align_count": None,
            "align_min_altitude": None,
            "align_direction": None,
            "external_hold": None,
            "external_hold_reason": None,
        }

    active_devices = device_props.get("ACTIVE_DEVICES", {}).get("elements", {})
    bridge_mode = device_props.get("BRIDGE_MODE", {}).get("elements", {})
    drift_status_prop = device_props.get("DRIFT_STATUS", {})
    drift_status = drift_status_prop.get("elements", {})
    drift_threshold_elements = device_props.get("DRIFT_THRESHOLD", {}).get("elements", {})
    align_config_elements = device_props.get("ALIGN_CONFIG", {}).get("elements", {})
    # #191: preferred-direction hard filter - whichever ALIGN_DIRECTION
    # element is "On", normalized to the short form the GUI/API already use
    # elsewhere (matches direction= on /api/nearby_bright_stars directly).
    align_direction_elements = device_props.get("ALIGN_DIRECTION", {}).get("elements", {})
    align_direction_raw = next((n for n, v in align_direction_elements.items() if v == "On"), None)
    align_direction = {
        "ALIGN_DIR_ANY": "ANY", "ALIGN_DIR_N": "N", "ALIGN_DIR_E": "E",
        "ALIGN_DIR_S": "S", "ALIGN_DIR_W": "W",
    }.get(align_direction_raw)
    bridge_settings = device_props.get("BRIDGE_SETTINGS", {}).get("elements", {})
    # #372, docs/concepts/mount_bridge_external_hold.md §4 - see
    # mount_bridge_drift()'s identical read for why this is read live from
    # the driver rather than mirrored from the Control Center's own watchdog
    # state.
    external_hold_elements = device_props.get("EXTERNAL_HOLD", {}).get("elements", {})
    external_hold = (
        external_hold_elements.get("HOLD_ON") == "On" if external_hold_elements else None
    )
    external_hold_reason = device_props.get("EXTERNAL_HOLD_REASON", {}).get("elements", {}).get("REASON") or None

    coupling_mode = next((name for name, val in bridge_mode.items() if val == "On"), None)
    # #178 unified GoTo button: read-only "who does the held target come
    # from" badge (TARGET_SOURCE_PIFINDER/TARGET_SOURCE_MOUNT) - see
    # docs/concepts/mount_bridge_reposition_detection.md.
    target_source_elements = device_props.get("TARGET_SOURCE", {}).get("elements", {})
    target_source_raw = next((name for name, val in target_source_elements.items() if val == "On"), None)
    target_source = {"TARGET_SOURCE_PIFINDER": "pifinder", "TARGET_SOURCE_MOUNT": "mount"}.get(target_source_raw)
    # See TARGET_SOURCE_AGE's own comment in pifinder_mount_bridge.h/.cpp -
    # how long target_source has held its current value, so a client can
    # tell "just now" (still mid a manual PushTo, expect drift) from "days
    # ago" (a stale badge, drift is drift). None until the driver has ever
    # actually changed it this run.
    target_source_age_elements = device_props.get("TARGET_SOURCE_AGE", {}).get("elements", {})
    target_source_age_raw = target_source_age_elements.get("AGE_SEC")
    # Same idea as isPiFinderSolveFresh() in pifinder_mount_bridge.cpp - the
    # driver's own configured SOLVE_FRESHNESS max-age, read back so the
    # Control Center can apply the exact same freshness gate the driver
    # itself uses for auto-correct, instead of guessing a second constant
    # that could silently drift out of sync with it.
    solve_freshness_elements = device_props.get("SOLVE_FRESHNESS", {}).get("elements", {})
    solve_freshness_max_age_raw = solve_freshness_elements.get("MAX_AGE_SEC")
    # Mount refused a Goto/Sync outright (elevation/cable-wrap/axis limit) -
    # distinct from ordinary drift, see MOUNT_REJECT's own comment in
    # pifinder_mount_bridge.cpp. IPS_ALERT means still active.
    mount_reject_prop = device_props.get("MOUNT_REJECT", {})
    mount_reject_active = mount_reject_prop.get("state") == "Alert"
    mount_reject_message = mount_reject_prop.get("elements", {}).get("MESSAGE") or None
    correction_action_elements = device_props.get("CORRECTION_ACTION", {}).get("elements", {})
    correction_action_raw = next((name for name, val in correction_action_elements.items() if val == "On"), None)
    correction_action = {"ACTION_SYNC": "sync", "ACTION_GOTO": "goto"}.get(correction_action_raw)
    drift_raw = drift_status.get("DRIFT_ARCMIN")
    drift_threshold_raw = drift_threshold_elements.get("THRESHOLD_ARCMIN")
    active_pifinder = active_devices.get("ACTIVE_PIFINDER") or None
    active_mount = active_devices.get("ACTIVE_MOUNT") or None
    settings_host = bridge_settings.get("INDISERVER_HOST") or None
    settings_port = bridge_settings.get("INDISERVER_PORT") or None
    # Diagnostic only (2026-09-14): direct visibility into PIFINDER_HTTP_HOST
    # while verifying the Control Host HTTP-host fix live - not otherwise
    # consumed yet.
    pifinder_http_host = bridge_settings.get("PIFINDER_HTTP_HOST") or None
    # "localhost" and "127.0.0.1" are the same thing here (the driver's own
    # default is the string "localhost") - comparing by string alone would
    # flag a perfectly fine setup as wrong.
    settings_correct = (
        settings_host in ("localhost", "127.0.0.1")
        and settings_port == str(port)
        and active_pifinder == "PiFinder LX200"
    )

    pifinder_connected = None
    if active_pifinder:
        # stop_after: only CONNECTION is actually read below - without this,
        # a chatty device (this is the LX200 driver, not itself usually
        # chatty, but shares this code path with the mount lookup below)
        # could otherwise force waiting out the full SETTLE_GAP/deadline
        # instead of returning the moment this one early-defined base
        # property has arrived.
        pf_props = get_properties(
            device=active_pifinder, host=host, port=port, timeout=device_timeout,
            stop_after={"CONNECTION"},
        )
        pifinder_connected = _connection_state(pf_props.get(active_pifinder))

    mount_connected = None
    mount_web_ip = None
    mount_type_raw = None
    if active_mount:
        # stop_after: CONNECTION/CONNECTION_MODE/TELESCOPE_MOUNT_TYPE are
        # standard INDI::Telescope base properties basically every driver
        # defines regardless of connection type. Deliberately NOT including
        # DEVICE_ADDRESS here even though it's also read below - unlike the
        # other three, it's genuinely conditional (only meaningful/defined
        # for a TCP-capable mount, see the CONNECTION_TCP check below) -
        # requiring it would make this fast path unreachable for any
        # serial/USB-connected mount. Picked up opportunistically instead if
        # it happens to arrive in the same read; mount_web_ip staying None
        # for one poll on a TCP mount is a minor, already-tolerated "not
        # queryable yet" case, not a functional regression. Genuinely needed
        # here at all: an actively-tracked mount continuously streams
        # EQUATORIAL_EOD_COORD (and, mid-coupling-correction, GOTO/SYNC-
        # triggered updates) fast enough that the general SETTLE_GAP
        # quiet-period may never naturally occur - this exact case is what
        # originally produced the observed 13.01s worst-case
        # (mount_bridge_status()'s own chained timeouts) even after adding
        # SETTLE_GAP above.
        mt_props = get_properties(
            device=active_mount, host=host, port=port, timeout=device_timeout,
            stop_after={"CONNECTION", "CONNECTION_MODE", "TELESCOPE_MOUNT_TYPE"},
        )
        mt_device_props = mt_props.get(active_mount)
        mount_connected = _connection_state(mt_device_props)
        if mt_device_props:
            mount_connection_mode = mt_device_props.get("CONNECTION_MODE", {}).get("elements", {})
            if mount_connection_mode.get("CONNECTION_TCP") == "On":
                mount_web_ip = mt_device_props.get("DEVICE_ADDRESS", {}).get("elements", {}).get("ADDRESS") or None
            # TELESCOPE_MOUNT_TYPE - standard INDI::Telescope switch, whichever
            # element is "On" (MOUNT_ALTAZ/MOUNT_EQ_FORK/MOUNT_EQ_GEM). Reused
            # for the "Mount" orientation badge (2026-08-09) - already fetched
            # above for the connection-state check, no extra INDI round-trip.
            mount_type_elements = mt_device_props.get("TELESCOPE_MOUNT_TYPE", {}).get("elements", {})
            mount_type_raw = next((name for name, val in mount_type_elements.items() if val == "On"), None)

    # PiFinder's own Mount Type/PiFinder Type status, pushed by the driver's
    # own syncOrientationStatus() (PIFINDER_ORIENTATION property) - see
    # docs/concepts/simulation_fidelity_and_pifinder_orientation.md §6.
    orientation_elements = device_props.get("PIFINDER_ORIENTATION", {}).get("elements", {})
    orientation_prop = device_props.get("PIFINDER_ORIENTATION", {})

    return {
        "running": True,
        "bridge_connected": _connection_state(device_props),
        "active_pifinder": active_pifinder,
        "active_mount": active_mount,
        "pifinder_connected": pifinder_connected,
        "mount_connected": mount_connected,
        "coupling_mode": coupling_mode,
        "correction_action": correction_action,
        # See mount_bridge_drift()'s matching field for why this exists.
        "drift_state": drift_status_prop.get("state"),
        "drift_arcmin": float(drift_raw) if drift_raw not in (None, "") else None,
        "drift_threshold": float(drift_threshold_raw) if drift_threshold_raw not in (None, "") else None,
        "settings_host": settings_host,
        "settings_port": settings_port,
        "settings_correct": settings_correct,
        "pifinder_http_host": pifinder_http_host,
        "target_source": target_source,
        "target_source_age_sec": float(target_source_age_raw) if target_source_age_raw not in (None, "") else None,
        "solve_freshness_max_age_sec": float(solve_freshness_max_age_raw) if solve_freshness_max_age_raw not in (None, "") else None,
        "mount_reject_active": mount_reject_active,
        "mount_reject_message": mount_reject_message,
        "mount_web_ip": mount_web_ip,
        "mount_type_raw": mount_type_raw,
        "pifinder_mount_type": orientation_elements.get("MOUNT_TYPE") or None,
        "pifinder_screen_direction": orientation_elements.get("SCREEN_DIRECTION") or None,
        "orientation_state": orientation_prop.get("state"),
        # #191/#217: pre-fills the Multi-Point Alignment config fields on
        # load, same reasoning as drift_threshold above - without this a
        # page reload always showed the HTML defaults regardless of what
        # was actually saved/set on the driver.
        "align_radius": float(align_config_elements["RADIUS_DEG"]) if align_config_elements.get("RADIUS_DEG") not in (None, "") else None,
        "align_count": float(align_config_elements["POINT_COUNT"]) if align_config_elements.get("POINT_COUNT") not in (None, "") else None,
        "align_min_altitude": float(align_config_elements["MIN_ALTITUDE_DEG"]) if align_config_elements.get("MIN_ALTITUDE_DEG") not in (None, "") else None,
        "align_direction": align_direction,
        "external_hold": external_hold,
        "external_hold_reason": external_hold_reason,
    }


def mount_bridge_drift(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = TIMEOUT_FAST_POLL,
) -> dict:
    """
    Lightweight companion to mount_bridge_status(): only "PiFinder Mount
    Bridge"'s own properties (coupling_mode/correction_action/drift_arcmin),
    no per-device CONNECTION lookups for the linked PiFinder/mount - those
    don't change fast enough to be worth polling on a tight cadence, and
    skipping them keeps this call cheap enough to run every few seconds.
    Added because the drift readout felt "sluggish" tied to the 20s
    connection-status poll (see status_page.html's refreshMbDrift(), kept
    entirely separate from refreshMountBridgeStatus()'s miss-streak/
    unconfirmed-gate logic - a low default timeout here is fine precisely
    because a miss just skips one number update, unlike a miss on the
    connection-status poll which affects button-gating).
    Returns {"running": bool, "coupling_mode": str or None,
    "correction_action": "sync"/"goto"/None, "drift_arcmin": float or None}.
    """
    props = get_properties(device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout)
    device_props = props.get("PiFinder Mount Bridge")
    if not device_props:
        # No Mount Bridge (for example a Dobsonian with push-to only): the Sky tile still
        # works, computed from PiFinder LX200's own properties.
        try:
            sky_without_bridge = sky_panel_without_bridge(host, port, timeout)
        except INDIClientError:
            sky_without_bridge = None
        return {
            "running": False,
            "coupling_mode": None,
            "correction_action": None,
            "drift_arcmin": None,
            "mount_reject_active": False,
            "mount_reject_message": None,
            "align_state": None,
            "align_point_index": None,
            "align_point_count": None,
            "align_point_synced": None,
            "align_current_name": None,
            "align_synced_names": None,
            "external_hold": None,
            "external_hold_reason": None,
            "align_radius": None,
            "align_count": None,
            "align_min_altitude": None,
            "align_direction": None,
            "mount_altitude_deg": None,
            "mount_below_horizon": None,
            "pifinder_altitude_deg": None,
            "pifinder_below_horizon": None,
            "sky": sky_without_bridge,
        }

    bridge_mode = device_props.get("BRIDGE_MODE", {}).get("elements", {})
    drift_status_prop = device_props.get("DRIFT_STATUS", {})
    drift_status = drift_status_prop.get("elements", {})
    # §8.8 (docs/concepts/session_start_position_reconciliation.md): not
    # defined at all on an older driver build (pre-this-fix) - elements.get()
    # below then yields None throughout, same as "no reading yet", not an
    # error. IPS_ALERT is the driver's own signal for "at/below the horizon
    # safety margin" (see HORIZON_SAFETY_MARGIN_DEG in the C++ source) -
    # trust that directly rather than re-deriving a threshold here.
    mount_horizon_prop = device_props.get("MOUNT_HORIZON_STATUS", {})
    mount_horizon_elements = mount_horizon_prop.get("elements", {})
    mount_altitude_raw = mount_horizon_elements.get("ALTITUDE_DEG")
    mount_altitude_deg = float(mount_altitude_raw) if mount_altitude_raw not in (None, "") else None
    mount_below_horizon = (mount_horizon_prop.get("state") == "Alert") if mount_altitude_deg is not None else None
    # PiFinder's own altitude - same idea as MountHorizonStatusNP above, the
    # other side of a Sync. Lets the GUI pre-empt "Sync mount from PiFinder"
    # before the driver refuses it (direct feedback: a night-field user
    # won't see the driver log's refusal message).
    pifinder_horizon_prop = device_props.get("PIFINDER_HORIZON_STATUS", {})
    pifinder_horizon_elements = pifinder_horizon_prop.get("elements", {})
    pifinder_altitude_raw = pifinder_horizon_elements.get("ALTITUDE_DEG")
    pifinder_altitude_deg = float(pifinder_altitude_raw) if pifinder_altitude_raw not in (None, "") else None
    pifinder_below_horizon = (pifinder_horizon_prop.get("state") == "Alert") if pifinder_altitude_deg is not None else None
    # The mount's own state (tracking / not tracking / parked) for the Sky
    # Position Panel: only read when a mount is configured, and cached for a
    # few seconds so this 2 s poll does not add a getProperties round trip each time.
    active_mount_name_ = (device_props.get("ACTIVE_DEVICES", {}).get("elements", {}).get("ACTIVE_MOUNT") or None)
    sky = _sky_panel_data(
        device_props,
        mount_name=active_mount_name_,
        mount_state=_mount_motion_state_cached(active_mount_name_, host, port, timeout) if active_mount_name_ else None,
    )
    coupling_mode = next((name for name, val in bridge_mode.items() if val == "On"), None)
    correction_action_elements = device_props.get("CORRECTION_ACTION", {}).get("elements", {})
    correction_action_raw = next((name for name, val in correction_action_elements.items() if val == "On"), None)
    correction_action = {"ACTION_SYNC": "sync", "ACTION_GOTO": "goto"}.get(correction_action_raw)
    # The Hold position (the driver's held target) only means something in the modes that keep the scope on a target:
    # Goto-Forward, and Auto-correct with the Goto action. Verify/Alert and Auto-correct (Sync) never use it, so what
    # the property still holds from an earlier mode is not shown as "where the scope is held".
    sky["hold_used"] = coupling_mode == "MODE_GOTO_FORWARD" or (coupling_mode == "MODE_AUTO_CORRECT" and correction_action == "goto")
    drift_raw = drift_status.get("DRIFT_ARCMIN")
    mount_reject_prop = device_props.get("MOUNT_REJECT", {})
    mount_reject_active = mount_reject_prop.get("state") == "Alert"
    mount_reject_message = mount_reject_prop.get("elements", {}).get("MESSAGE") or None

    # #191/#217: Multi-Point Alignment's own coarse state (MULTI_POINT_ALIGN
    # itself has no numeric elements worth reading - it's a Start/Stop
    # switch pair, "align_state" here is its *vector* state Idle/Busy/Ok/
    # Alert) plus ALIGN_PROGRESS's poll-friendly point-by-point numbers -
    # added alongside drift/coupling_mode in this same fast-poll companion
    # (not mount_bridge_status()) because progress changes on the same
    # multi-second cadence as drift while a sequence is running.
    align_state = device_props.get("MULTI_POINT_ALIGN", {}).get("state")
    align_progress = device_props.get("ALIGN_PROGRESS", {}).get("elements", {})
    # 2026-09-27, direct feedback: show which star is being solved right
    # now, not just "1/2 points" - ALIGN_PROGRESS_NAMES is the driver's
    # companion text vector to ALIGN_PROGRESS (same cadence, just names
    # instead of numbers; empty string when PiFinder returned no name for
    # that candidate).
    align_progress_names = device_props.get("ALIGN_PROGRESS_NAMES", {}).get("elements", {})
    # #191/#217: found live (2026-08-10, direct feedback - "die Werte werden
    # immer wieder auf Default gesetzt") that relying solely on
    # mount_bridge_status() (gated behind role/wmServerRunning checks in the
    # frontend, 20s cadence) left the config fields stuck on their HTML
    # defaults whenever that slower poll's own gating didn't fire for
    # whatever reason - added here too, on the same always-on fast poll the
    # Threshold/drift fields already trust, so reading them back is as
    # reliable as everything else on this row.
    # #372, docs/concepts/mount_bridge_external_hold.md §4: read live from the
    # driver's own properties, not just mirrored from whatever the Control
    # Center's guiding watchdog last wrote - a hand-set EXTERNAL_HOLD (INDI
    # Control Panel, testing) must show up here too.
    external_hold_elements = device_props.get("EXTERNAL_HOLD", {}).get("elements", {})
    external_hold = (
        external_hold_elements.get("HOLD_ON") == "On" if external_hold_elements else None
    )
    external_hold_reason = device_props.get("EXTERNAL_HOLD_REASON", {}).get("elements", {}).get("REASON") or None
    align_config_elements = device_props.get("ALIGN_CONFIG", {}).get("elements", {})
    # #191: preferred-direction hard filter - whichever ALIGN_DIRECTION
    # element is "On", normalized to the short form the GUI/API already use
    # elsewhere (matches direction= on /api/nearby_bright_stars directly).
    align_direction_elements = device_props.get("ALIGN_DIRECTION", {}).get("elements", {})
    align_direction_raw = next((n for n, v in align_direction_elements.items() if v == "On"), None)
    align_direction = {
        "ALIGN_DIR_ANY": "ANY", "ALIGN_DIR_N": "N", "ALIGN_DIR_E": "E",
        "ALIGN_DIR_S": "S", "ALIGN_DIR_W": "W",
    }.get(align_direction_raw)

    def _int_or_none(raw):
        return int(float(raw)) if raw not in (None, "") else None

    return {
        "running": True,
        "coupling_mode": coupling_mode,
        "correction_action": correction_action,
        "mount_reject_active": mount_reject_active,
        "mount_reject_message": mount_reject_message,
        # DRIFT_STATUS's own INDI state (Ok/Busy/Alert/Idle) - in
        # MODE_AUTO_CORRECT specifically, the driver sets Busy while
        # actually sending a correction vs. Alert when drift exceeds the
        # threshold but is gated by #79's solve-freshness check (still
        # "wrong", just not something the driver will act on yet). Exposed
        # so the GUI can tell those two apart instead of assuming "exceeded
        # threshold" always means "correcting now" - found live (2026-08-05)
        # showing "Correcting the mount now" while the driver silently
        # skipped every attempt because PiFinder's last solve was minutes
        # old.
        "drift_state": drift_status_prop.get("state"),
        "drift_arcmin": float(drift_raw) if drift_raw not in (None, "") else None,
        "align_state": align_state,
        "align_point_index": _int_or_none(align_progress.get("POINT_INDEX")),
        "align_point_count": _int_or_none(align_progress.get("POINT_COUNT")),
        "align_point_synced": _int_or_none(align_progress.get("POINT_SYNCED")),
        "align_current_name": align_progress_names.get("CURRENT_NAME") or None,
        "align_synced_names": align_progress_names.get("SYNCED_NAMES") or None,
        # what an OnStep controller the Bridge reads says about its alignment (None: no such controller)
        "onstep_align": _onstep_align(device_props),
        # "Mount has its own alignment" (never synced automatically): the setting of the watched mount (None: older Bridge) and,
        # while a difference stands that the Bridge leaves alone, that difference in arc minutes (None: nothing to offer).
        "own_alignment": _own_alignment(device_props),
        "sync_offer_arcmin": _sync_offer(device_props),
        "external_hold": external_hold,
        "external_hold_reason": external_hold_reason,
        "align_radius": float(align_config_elements["RADIUS_DEG"]) if align_config_elements.get("RADIUS_DEG") not in (None, "") else None,
        "align_count": float(align_config_elements["POINT_COUNT"]) if align_config_elements.get("POINT_COUNT") not in (None, "") else None,
        "align_min_altitude": float(align_config_elements["MIN_ALTITUDE_DEG"]) if align_config_elements.get("MIN_ALTITUDE_DEG") not in (None, "") else None,
        "align_direction": align_direction,
        "mount_altitude_deg": mount_altitude_deg,
        "mount_below_horizon": mount_below_horizon,
        "pifinder_altitude_deg": pifinder_altitude_deg,
        "pifinder_below_horizon": pifinder_below_horizon,
        "sky": sky,
        "positioning": _positioning_status(device_props),
        # BRIDGE_BINDING: "Alert" = the connected Bridge gets nothing from the named device(s) and does nothing.
        "binding_state": device_props.get("BRIDGE_BINDING", {}).get("state"),
        "binding_missing": device_props.get("BRIDGE_BINDING", {}).get("elements", {}).get("MISSING") or None,
        # an open question after a sudden disagreement without any mount movement (clutch, bump): nothing moves until answered
        "reposition_question": device_props.get("REPOSITION_CONFIRM", {}).get("state") == "Busy",
    }


def _sky_point(prop: dict):
    """One ALTITUDE_DEG/AZIMUTH_DEG property of the Sky Position Panel
    (docs/concepts/sky_position_panel.md) as {"alt", "az", "below", "stale"},
    or None when the driver has no such position (property missing on an older
    driver, or IPS_IDLE = no such target / no location). `below` mirrors the
    driver's own IPS_ALERT (at/below the horizon safety margin); `stale` is its
    IPS_BUSY ("last known, not currently confirmed")."""
    state = prop.get("state")
    elements = prop.get("elements", {})
    if state in (None, "Idle") or elements.get("ALTITUDE_DEG") in (None, "") or elements.get("AZIMUTH_DEG") in (None, ""):
        return None
    try:
        return {
            "alt": float(elements["ALTITUDE_DEG"]),
            "az": float(elements["AZIMUTH_DEG"]),
            "below": state == "Alert",
            "stale": state == "Busy",
        }
    except (TypeError, ValueError):
        return None


def equatorial_to_horizontal(ra_hours: float, dec_deg: float, lat_deg: float, lon_deg_east: float, unix_time: float):
    """Altitude and azimuth (degrees, azimuth from NORTH, east 90) of a JNow
    position at a site and time. Mean sidereal time, no refraction: good to a few
    arcseconds, plenty for a picture. Checked against libnova (the Mount Bridge
    driver's own maths) in test_tools/sky_math_test.py."""
    import math
    jd = unix_time / 86400.0 + 2440587.5
    gmst = (280.46061837 + 360.98564736629 * (jd - 2451545.0)) % 360.0
    ha = math.radians((gmst + lon_deg_east - ra_hours * 15.0) % 360.0)
    dec, lat = math.radians(dec_deg), math.radians(lat_deg)
    alt = math.asin(max(-1.0, min(1.0, math.sin(dec) * math.sin(lat) + math.cos(dec) * math.cos(lat) * math.cos(ha))))
    az_south = math.atan2(math.sin(ha), math.cos(ha) * math.sin(lat) - math.tan(dec) * math.cos(lat))
    return math.degrees(alt), (math.degrees(az_south) + 180.0) % 360.0


def horizontal_to_equatorial(alt_deg: float, az_deg: float, lat_deg: float, lon_deg_east: float, unix_time: float):
    """The JNow position (RA hours 0-24, Dec degrees) at an altitude and azimuth (degrees, azimuth from NORTH, east 90) for a site
    and time. The inverse of equatorial_to_horizontal(), same mean sidereal time and no refraction."""
    import math
    jd = unix_time / 86400.0 + 2440587.5
    lst = (280.46061837 + 360.98564736629 * (jd - 2451545.0) + lon_deg_east) % 360.0
    alt, az, lat = math.radians(alt_deg), math.radians(az_deg), math.radians(lat_deg)
    sin_dec = math.sin(alt) * math.sin(lat) + math.cos(alt) * math.cos(lat) * math.cos(az)
    dec = math.asin(max(-1.0, min(1.0, sin_dec)))
    ha = math.atan2(-math.sin(az) * math.cos(alt), math.sin(alt) * math.cos(lat) - math.cos(alt) * math.sin(lat) * math.cos(az))
    ra = (lst - math.degrees(ha)) % 360.0
    return ra / 15.0, math.degrees(dec)


# "The telescope points at ..." (2026-12-05): the spots a user can name without any star, as at the start of a session with a GoTo
# Dobson. The horizon is 0.1 degrees: a rough manual setting anyway (Axel), and it keeps the spot itself out of "below the horizon".
TELESCOPE_SPOT_DIRECTIONS = {"N": 0.0, "E": 90.0, "S": 180.0, "W": 270.0}
TELESCOPE_SPOT_ALTITUDES = {"high": 45.0, "horizon": 0.1}


def telescope_spot_altaz(spot: str, direction: str, lat_deg: float):
    """Altitude, azimuth (degrees, azimuth from north) and a plain name of a spot: spot "pole" (the visible celestial pole: NCP
    north of the equator, SCP south of it - its altitude is the latitude), or "high" / "horizon" with a direction N/E/S/W.
    Raises ValueError for anything else."""
    if spot == "pole":
        if lat_deg >= 0.0:
            return lat_deg, 0.0, "the north celestial pole (NCP)"
        return -lat_deg, 180.0, "the south celestial pole (SCP)"
    if spot in TELESCOPE_SPOT_ALTITUDES and direction in TELESCOPE_SPOT_DIRECTIONS:
        alt = TELESCOPE_SPOT_ALTITUDES[spot]
        where = "45 degrees high" if spot == "high" else "the horizon"
        return alt, TELESCOPE_SPOT_DIRECTIONS[direction], "%s in the %s" % (
            where, {"N": "north", "E": "east", "S": "south", "W": "west"}[direction])
    raise ValueError("unknown spot %r / direction %r" % (spot, direction))


def telescope_spot_position(spot: str, direction: str, lat_deg: float, lon_deg_east: float, unix_time: float):
    """The JNow RA (hours) / Dec (degrees) of a spot (see telescope_spot_altaz()). The pole is exactly Dec +90 / -90, with RA on
    the meridian (local sidereal time)."""
    alt, az, name = telescope_spot_altaz(spot, direction, lat_deg)
    if spot == "pole":
        jd = unix_time / 86400.0 + 2440587.5
        lst = (280.46061837 + 360.98564736629 * (jd - 2451545.0) + lon_deg_east) % 360.0
        return lst / 15.0, (90.0 if lat_deg >= 0.0 else -90.0), alt, az, name
    ra, dec = horizontal_to_equatorial(alt, az, lat_deg, lon_deg_east, unix_time)
    return ra, dec, alt, az, name


def set_telescope_position(
    spot: str,
    direction: str = "",
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    _now=time.time,
) -> dict:
    """"The telescope points at <spot>": the user says where the telescope points (see telescope_spot_altaz()). The Mount Bridge
    syncs the mount there - nothing moves, never a GoTo - and holds it as its position and Push-To (TRIGGER_SET_POSITION). The
    spot is computed for the Mount Bridge's own observer location (OBSERVER_LOCATION) and this moment. PiFinder is set to it
    by the caller (the same path as "Sync PiFinder from mount"). Returns {"ra", "dec", "alt", "az", "name"}.
    Raises INDIClientError without a known location, ValueError for an unknown spot."""
    props = get_properties(
        device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout, stop_after={"OBSERVER_LOCATION"}
    )
    location = props.get("PiFinder Mount Bridge", {}).get("OBSERVER_LOCATION", {})
    elements = location.get("elements", {})
    try:
        if location.get("state") not in ("Ok", "Busy"):
            raise ValueError
        lat, lon = float(elements["LAT"]), float(elements["LONG"])
    except (KeyError, TypeError, ValueError):
        raise INDIClientError("the observer location is not known yet (KStars, the StellarMate app or PiFinder's GPS sets it)")
    if lon > 180.0:
        lon -= 360.0
    ra, dec, alt, az, name = telescope_spot_position(spot, direction, lat, lon, _now())
    set_number("PiFinder Mount Bridge", "SYNC_TO_COORDS", {"RA": ra, "DEC": dec}, host, port, timeout)
    mount = active_mount_name(host, port, timeout)
    _send_switch_and_confirm(
        "PiFinder Mount Bridge",
        "MANUAL_TRIGGER",
        "TRIGGER_SET_POSITION",
        watch_devices={"PiFinder Mount Bridge"} | ({mount} if mount else set()),
        host=host,
        port=port,
        timeout=timeout,
    )
    # "PiFinder Simulator" is a device of its own: bring it along (best-effort, as in sync_mount_to_pifinder_visible_position()).
    sync_pifinder_simulator_to(ra * 15.0, dec, host, port, timeout)
    return {"ra": ra, "dec": dec, "alt": alt, "az": az, "name": name}


def sky_panel_without_bridge(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = TIMEOUT_FAST_POLL, _now=time.time):
    """The Sky Position Panel's data when no Mount Bridge runs (for example a
    Dobsonian with push-to only): computed here from "PiFinder LX200"'s own INDI
    properties - its position (EQUATORIAL_EOD_COORD), the last Goto target
    (TARGET_EOD_COORD) and the observer location (GEOGRAPHIC_COORD, which KStars or
    the StellarMate app set). Same shape as the Mount Bridge's `sky`; there is no
    mount and no held target. None when PiFinder LX200 isn't there at all. RA 0 /
    Dec 0 is INDI's "never set" and counts as no position; so does a 0/0 location."""
    props = get_properties(
        device="PiFinder LX200", host=host, port=port, timeout=timeout,
        stop_after={"GEOGRAPHIC_COORD", "EQUATORIAL_EOD_COORD", "TARGET_EOD_COORD"},
    )
    dev = props.get("PiFinder LX200")
    if not dev:
        return None
    geo = dev.get("GEOGRAPHIC_COORD", {}).get("elements", {})
    try:
        lat, lon = float(geo["LAT"]), float(geo["LONG"])
    except (KeyError, TypeError, ValueError):
        lat = lon = 0.0
    if abs(lat) < 1e-9 and abs(lon) < 1e-9:
        return {"location_known": False, "lat": None, "lon": None, "mount": None, "mount_state": None,
                "mount_configured": False, "pifinder": None, "goto": None, "held": None}
    if lon > 180.0:
        lon -= 360.0
    now = _now()

    def point(name):
        el = dev.get(name, {}).get("elements", {})
        try:
            ra, dec = float(el["RA"]), float(el["DEC"])
        except (KeyError, TypeError, ValueError):
            return None
        if ra == 0.0 and dec == 0.0:
            return None
        alt, az = equatorial_to_horizontal(ra, dec, lat, lon, now)
        return {"alt": alt, "az": az, "below": alt < 0, "stale": False}

    return {"location_known": True, "lat": lat, "lon": lon, "mount": None, "mount_state": None,
            "mount_configured": False, "pifinder": point("EQUATORIAL_EOD_COORD"),
            "goto": point("TARGET_EOD_COORD"), "held": None}


def sky_with_client_position(sky, client_sky):
    """Control host: the local indiserver gives no PiFinder position (hung, or PiFinder LX200 is not there), so take the one from
    the indiserver on the PiFinder Client, marked "from_client". Everything local stays as it is."""
    if (sky and sky.get("pifinder")) or not (client_sky and client_sky.get("pifinder")):
        return sky
    merged = dict(sky) if sky and sky.get("location_known") else dict(client_sky, goto=None)
    merged["pifinder"] = dict(client_sky["pifinder"], from_client=True)
    return merged


def mount_motion_state(props: dict):
    """The mount's state from its own standard INDI properties: "parked" (a
    parked mount wins over its tracking state), "slewing" (its coordinates are
    Busy - whatever the tracking switch says meanwhile), "tracking", "not tracking", or
    None when the mount reports neither TELESCOPE_PARK nor TELESCOPE_TRACK_STATE.
    `props` is one device's property dict as returned by get_properties()."""
    park = props.get("TELESCOPE_PARK", {}).get("elements")
    if park is not None and park.get("PARK") == "On":
        return "parked"
    if props.get("EQUATORIAL_EOD_COORD", {}).get("state") == "Busy":
        return "slewing"
    track = props.get("TELESCOPE_TRACK_STATE", {}).get("elements")
    if track is not None:
        if track.get("TRACK_ON") == "On":
            return "tracking"
        if track.get("TRACK_OFF") == "On":
            return "not tracking"
    return None


_MOUNT_MOTION_CACHE: dict = {}
_MOUNT_MOTION_CACHE_S = 1.5


def _mount_motion_state_cached(device: str, host: str, port: int, timeout: float, _now=time.monotonic):
    """mount_motion_state() of `device`, read at most every few seconds. Any
    read failure gives None (the panel then just omits the state word)."""
    cached = _MOUNT_MOTION_CACHE.get(device)
    if cached is not None and _now() - cached[0] < _MOUNT_MOTION_CACHE_S:
        return cached[1]
    try:
        props = get_properties(
            device=device, host=host, port=port, timeout=timeout,
            stop_after={"TELESCOPE_PARK", "TELESCOPE_TRACK_STATE", "EQUATORIAL_EOD_COORD"},
        )
        state = mount_motion_state(props.get(device, {}))
    except INDIClientError:
        state = None
    _MOUNT_MOTION_CACHE[device] = (_now(), state)
    return state


def _onstep_align(device_props: dict):
    """The alignment of an OnStep controller the Mount Bridge reads (ONSTEP_ALIGNMENT): {"max_stars", "star", "stars",
    "aligning" (it waits for a star)}; None while there is no such controller (another mount, USB, not answering)."""
    prop = device_props.get("ONSTEP_ALIGNMENT", {})
    if prop.get("state") not in ("Ok", "Busy"):
        return None
    el = prop.get("elements", {})
    try:
        max_stars, star, stars = (int(float(el[k])) for k in ("MAX_STARS", "STAR", "STARS"))
    except (KeyError, TypeError, ValueError):
        return None
    return {"max_stars": max_stars, "star": star, "stars": stars, "aligning": 0 < star <= stars}


def _own_alignment(device_props: dict):
    el = device_props.get("MOUNT_OWN_ALIGNMENT", {}).get("elements", {})
    return el.get("OWN_ALIGNMENT_ON") == "On" if el else None


def _sync_offer(device_props: dict):
    prop = device_props.get("MOUNT_SYNC_OFFER", {})
    if prop.get("state") != "Alert":
        return None
    try:
        return float(prop.get("elements", {})["DRIFT_ARCMIN"])
    except (KeyError, TypeError, ValueError):
        return None


def set_mount_own_alignment(on: bool, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Whether the watched mount keeps its own alignment: the Mount Bridge then never syncs it on its own (saved per mount by
    the driver). Raises INDIClientError with a Bridge build that has no such setting."""
    set_switch("PiFinder Mount Bridge", "MOUNT_OWN_ALIGNMENT", "OWN_ALIGNMENT_ON" if on else "OWN_ALIGNMENT_OFF",
               host, port, timeout)


def _positioning_status(device_props: dict):
    """The Mount Bridge's POSITIONING_STATUS / POSITIONING_PHASE (what it is doing to get the scope onto the target, and whether
    the user should keep their hands off the hand controller): {"phase", "attempt", "attempts_max", "residual_arcmin",
    "elapsed_sec", "to_go_deg", "solve_age_sec" (None when unknown), "hands_off"} or None for an older driver without the
    property or an unreadable value. Phase is one of IDLE, SLEWING, VERIFYING, REFINING, ON_TARGET, GAVE_UP, OFF_TARGET, HOLDING,
    CHECK_SCOPE (an open question, see "reposition_question"), ALIGNING (a Multi-Point Alignment run), WAITING (nothing moves until the next GoTo and the mount is away from the Push-To; residual = that distance). "reason": why the Bridge corrects nothing while HOLDING (empty: nothing to explain)."""
    prop = device_props.get("POSITIONING_STATUS", {})
    phase = device_props.get("POSITIONING_PHASE", {}).get("elements", {}).get("PHASE")
    if not prop or not phase:
        return None
    el = prop.get("elements", {})
    try:
        solve_age = float(el["SOLVE_AGE_SEC"])
        return {
            "phase": phase,
            "attempt": int(float(el["ATTEMPT"])),
            "attempts_max": int(float(el["ATTEMPTS_MAX"])),
            "residual_arcmin": float(el["RESIDUAL_ARCMIN"]),
            "elapsed_sec": float(el["ELAPSED_SEC"]),
            "to_go_deg": float(el["TO_GO_DEG"]),
            "solve_age_sec": solve_age if solve_age >= 0 else None,
            "hands_off": float(el["HANDS_OFF"]) >= 0.5,
            "reason": device_props.get("POSITIONING_PHASE", {}).get("elements", {}).get("REASON") or "",
        }
    except (KeyError, TypeError, ValueError):
        return None


def _target_status(device_props: dict):
    """The Mount Bridge's TARGET_STATUS (the target as REQUESTED, and PiFinder's offset from it), for the Sky Position
    Panel: {"ra", "dec" (JNow hours/degrees), "offset_arcmin", "age_sec", "source" ("Mount"/"PiFinder"/None),
    "fresh" (offset is current: the property is Ok, not Busy)} or None when there is no target (Idle, missing, a driver
    without the property, or an unreadable value)."""
    prop = device_props.get("TARGET_STATUS", {})
    if prop.get("state") not in ("Ok", "Busy"):
        return None
    el = prop.get("elements", {})
    try:
        ra, dec = float(el["RA"]), float(el["DEC"])
        offset, age = float(el["OFFSET_ARCMIN"]), float(el["AGE_SEC"])
    except (KeyError, TypeError, ValueError):
        return None
    if ra == 0.0 and dec == 0.0:
        return None
    source = device_props.get("TARGET_STATUS_SOURCE", {}).get("elements", {}).get("SOURCE") or None
    return {"ra": ra, "dec": dec, "offset_arcmin": offset, "age_sec": age, "source": source, "fresh": prop.get("state") == "Ok"}


def _sky_panel_data(device_props: dict, mount_name=None, mount_state=None):
    """Everything the Sky Position Panel draws, from the Mount Bridge's own
    properties: {"location_known", "lat", "lon", "mount", "mount_state",
    "pifinder", "goto", "held"}. Each position is None when there is nothing to
    draw. Without a known observer location NO position is returned: the
    driver's altitude is then its fail-open placeholder (90), which must never
    be plotted. `mount_name` is the configured mount device (None = no mount,
    e.g. a Dobsonian: no mount marker); `mount_state` see mount_motion_state()."""
    location_prop = device_props.get("OBSERVER_LOCATION", {})
    location_elements = location_prop.get("elements", {})
    known = location_prop.get("state") in ("Ok", "Busy") and location_elements.get("LAT") not in (None, "")
    if not known:
        return {"location_known": False, "lat": None, "lon": None,
                "mount": None, "mount_state": None, "mount_configured": False, "pifinder": None, "goto": None, "held": None}
    try:
        lat = float(location_elements["LAT"])
        lon = float(location_elements["LONG"])
    except (KeyError, TypeError, ValueError):
        return {"location_known": False, "lat": None, "lon": None,
                "mount": None, "mount_state": None, "mount_configured": False, "pifinder": None, "goto": None, "held": None}
    return {
        "location_known": True,
        "lat": lat,
        "lon": lon,
        "mount": _sky_point(device_props.get("MOUNT_HORIZON_STATUS", {})) if mount_name else None,
        "mount_state": mount_state if mount_name else None,
        "mount_configured": bool(mount_name),
        "pifinder": _sky_point(device_props.get("PIFINDER_HORIZON_STATUS", {})),
        "goto": _sky_point(device_props.get("GOTO_TARGET_HORIZON_STATUS", {})),
        "held": _sky_point(device_props.get("HELD_TARGET_HORIZON_STATUS", {})),
        "target": _target_status(device_props),
    }


def _send(message: str, host: str, port: int, timeout: float) -> None:
    """Fire-and-forget: opens a fresh connection, sends one message, closes.
    indiserver doesn't reply to a new*Vector with a synchronous ack - the
    driver processes it and broadcasts an updated def/setXxxVector to every
    connected client afterward, which a caller can pick up with a follow-up
    get_properties() call if it needs to confirm the change took effect
    (see mount_bridge_status(), used exactly that way elsewhere in this
    module)."""
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as e:
        raise INDIClientError(f"Could not connect to indiserver at {host}:{port}: {e}") from e
    try:
        sock.sendall(message.encode())
    except OSError as e:
        raise INDIClientError(f"Lost connection to indiserver while sending: {e}") from e
    finally:
        sock.close()


def set_switch(
    device: str,
    vector_name: str,
    on_element: str,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets a one-of-many INDI switch vector (e.g. CONNECTION, BRIDGE_MODE)
    so that exactly `on_element` is On. Reads the vector's current element
    list first and sends every other element explicitly as Off in the same
    message, rather than relying on the driver to infer it - this is the
    same explicit-every-element form verified live while testing Phase 1's
    CONNECTION.CONNECT trigger.

    Raises INDIClientError if the device/vector isn't currently defined
    (e.g. a vector that, like BRIDGE_MODE, only exists once the device is
    already connected - see mount_bridge_status()'s own docstring note)."""
    props = get_properties(device=device, host=host, port=port, timeout=timeout)
    vector = props.get(device, {}).get(vector_name)
    if not vector:
        raise INDIClientError(
            f"{device}: property {vector_name!r} not currently defined "
            "(device may not be connected yet, or the name is wrong)"
        )
    elements = list(vector["elements"].keys())
    if on_element not in elements:
        raise INDIClientError(f"{device}.{vector_name}: unknown element {on_element!r} (known: {elements})")

    lines = [f'<newSwitchVector device="{_xml_escape(device)}" name="{_xml_escape(vector_name)}">']
    for el in elements:
        state = "On" if el == on_element else "Off"
        lines.append(f'<oneSwitch name="{_xml_escape(el)}">{state}</oneSwitch>')
    lines.append("</newSwitchVector>")
    _send("\n".join(lines), host, port, timeout)


def set_text(
    device: str,
    vector_name: str,
    values: dict,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets one or more elements of an INDI text vector. `values` is
    {element_name: new_value} - elements not included are left untouched by
    the driver (confirmed for ACTIVE_DEVICES specifically by reading
    pifinder_mount_bridge.cpp's ISNewText(): IUUpdateText() only updates the
    named elements it's given), so a caller only needs to include the
    element(s) it actually wants to change."""
    lines = [f'<newTextVector device="{_xml_escape(device)}" name="{_xml_escape(vector_name)}">']
    for element, value in values.items():
        lines.append(f'<oneText name="{_xml_escape(element)}">{_xml_escape(str(value))}</oneText>')
    lines.append("</newTextVector>")
    _send("\n".join(lines), host, port, timeout)


def connect_device(
    device: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT
) -> None:
    """Triggers the standard INDI CONNECTION.CONNECT switch - present on
    every INDI driver, so this works generically for PiFinder LX200, PiFinder
    Mount Bridge, or the user's own mount driver alike. Only sends the
    trigger; connection *parameters* (serial port, baud, TCP host) are the
    user's own responsibility, already configured and saved through some
    other INDI client before this runs - see docs/concepts/
    mount_bridge_web_integration.md's explicit non-goal.

    Exception: "PiFinder LX200" itself (see ensure_pifinder_lx200_tcp()
    below) - its connection target is this project's own pos_server.py, a
    fixed constant on every PFSM install, not user/hardware-specific like a
    real mount's serial port - so that one is set automatically rather than
    left to the user."""
    set_switch(device, "CONNECTION", "CONNECT", host, port, timeout)


def disconnect_device(
    device: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT
) -> None:
    """Triggers the standard INDI CONNECTION.DISCONNECT switch - the
    opposite of connect_device(), same generic applicability."""
    set_switch(device, "CONNECTION", "DISCONNECT", host, port, timeout)


PIFINDER_LX200_TCP_HOST = "127.0.0.1"
PIFINDER_LX200_TCP_PORT = "4030"  # pos_server.py's fixed LX200 port - see Readme_PiFinder_LX200.md


def ensure_pifinder_lx200_tcp(
    host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT,
    check_timeout: float = 1.5,
) -> bool:
    """Forces "PiFinder LX200"'s own connection onto TCP 127.0.0.1:4030
    (pos_server.py) rather than the INDI/LX200Telescope base class's default
    of a serial port. Found live (2026-07-25): left at its default, this
    driver competes for the same physical USB-serial adapter as the user's
    real mount driver (e.g. "LX200 OnStep"), and whichever connects first
    locks the other out ("already used by another driver or process") -
    confirmed with only one USB-serial adapter (lsusb: one CH340) actually
    present. Unlike a real mount's connection, this one is always the same
    fixed value on every PFSM install - not something to make the user
    remember to configure by hand, per Readme_PiFinder_LX200.md's own setup
    instructions (Connection Mode: TCP, 127.0.0.1:4030).

    Idempotent and safe to call every time before connecting: no-ops if
    already on TCP with the right address (this first check is the only
    slow part if the device happens to already be connected and broadcasting
    - see get_properties()'s own docstring on why an active device's query
    takes close to the full timeout - everything after an actual change is
    needed uses the shorter `check_timeout` instead, since a disconnected/
    reconfiguring device goes quiet quickly). INDI conventionally only
    accepts connection-parameter changes while disconnected, so this
    disconnects first if needed and leaves the device disconnected - the
    caller (see server.py's /api/mount_bridge_connect) does the actual
    CONNECT afterwards.

    Returns True if the connection settings were wrong and had to be
    corrected, False if they were already right - found live (2026-09-11)
    that a profile's PiFinder LX200 can sit on the base-class Serial default
    for a long time if it was never connected through this Control Center
    before (e.g. right after a fresh install/reinstall), silently, until
    something - here, Ekos's own Auto Connect - tries to use it and fails.
    Callers should surface a `True` return as a visible warning rather than
    swallow it, per the same "detect it happened and say so" requirement
    this function's TCP-forcing behaviour itself was built for."""
    props = get_properties(device="PiFinder LX200", host=host, port=port, timeout=timeout)
    device_props = props.get("PiFinder LX200")
    if not device_props:
        raise INDIClientError("PiFinder LX200: not currently defined (not loaded in the running profile)")

    mode = device_props.get("CONNECTION_MODE", {}).get("elements", {})
    address = device_props.get("DEVICE_ADDRESS", {}).get("elements", {})
    already_correct = (
        mode.get("CONNECTION_TCP") == "On"
        and address.get("ADDRESS") == PIFINDER_LX200_TCP_HOST
        and address.get("PORT") == PIFINDER_LX200_TCP_PORT
    )
    if already_correct:
        return False

    if _connection_state(device_props):
        set_switch("PiFinder LX200", "CONNECTION", "DISCONNECT", host, port, check_timeout)

    set_switch("PiFinder LX200", "CONNECTION_MODE", "CONNECTION_TCP", host, port, check_timeout)

    # DEVICE_ADDRESS is only defined by the driver once CONNECTION_TCP has
    # actually been processed (same "properties only exist once triggered"
    # pattern as Mount Bridge's own BRIDGE_MODE-derived properties) - poll
    # briefly rather than assume the switch above has already taken effect
    # by the time this runs.
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        check = get_properties(device="PiFinder LX200", host=host, port=port, timeout=check_timeout)
        if "DEVICE_ADDRESS" in check.get("PiFinder LX200", {}):
            break
        time.sleep(0.2)
    else:
        raise INDIClientError("PiFinder LX200: DEVICE_ADDRESS did not appear after switching to TCP mode")

    set_text(
        "PiFinder LX200", "DEVICE_ADDRESS",
        {"ADDRESS": PIFINDER_LX200_TCP_HOST, "PORT": PIFINDER_LX200_TCP_PORT},
        host, port, check_timeout,
    )
    return True


def set_mount_bridge_active_devices(
    pifinder_device: str,
    mount_device: str,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets PiFinder Mount Bridge's ACTIVE_DEVICES (ACTIVE_PIFINDER +
    ACTIVE_MOUNT) in one call. `pifinder_device` is normally always
    "PiFinder LX200" (the driver's own default) - passed explicitly rather
    than hardcoded so a caller can confirm/re-assert it rather than assume."""
    set_text(
        "PiFinder Mount Bridge",
        "ACTIVE_DEVICES",
        {"ACTIVE_PIFINDER": pifinder_device, "ACTIVE_MOUNT": mount_device},
        host, port, timeout,
    )


def set_number(
    device: str,
    vector_name: str,
    values: dict,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets one or more elements of an INDI number vector. `values` is
    {element_name: float} - like set_text(), elements not included are left
    untouched by the driver."""
    lines = [f'<newNumberVector device="{_xml_escape(device)}" name="{_xml_escape(vector_name)}">']
    for element, value in values.items():
        lines.append(f'<oneNumber name="{_xml_escape(element)}">{value}</oneNumber>')
    lines.append("</newNumberVector>")
    _send("\n".join(lines), host, port, timeout)


# Phase 4: the three Coupling-mode presets. See docs/concepts/
# mount_bridge_web_integration.md §4 for the verified reference table this
# maps to - which mode needs DRIFT_THRESHOLD/CORRECTION_ACTION and which
# doesn't (MODE_GOTO_FORWARD needs neither, confirmed against
# pifinder_mount_bridge.cpp's TimerHit()).
COUPLING_MODES = {"MODE_OFF", "MODE_VERIFY_ALERT", "MODE_AUTO_CORRECT", "MODE_GOTO_FORWARD"}
DRIFT_THRESHOLD_DEFAULT = 5.0  # matches the driver's own IUFillNumber default
CORRECTION_ACTION_DEFAULT = "sync"  # matches the driver's own default (ACTION_SYNC is ISS_ON)


def set_drift_threshold(
    drift_threshold: float,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Standalone DRIFT_THRESHOLD write, split out of set_coupling_mode()
    below so the Control Center can push a changed threshold live while
    Verify/Alert or Auto-correct is already active, without re-asserting
    BRIDGE_MODE (which set_coupling_mode() would also do) - added because
    the threshold input field previously only ever reached the driver via
    a coupling-preset button click, so editing it while a mode was already
    running silently had no effect (found live, 2026-07-29)."""
    set_number(
        "PiFinder Mount Bridge", "DRIFT_THRESHOLD",
        {"THRESHOLD_ARCMIN": drift_threshold},
        host, port, timeout,
    )


def set_coupling_mode(
    mode: str,
    drift_threshold: Optional[float] = None,
    correction_action: Optional[str] = None,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets PiFinder Mount Bridge's Coupling mode (BRIDGE_MODE) plus exactly
    the supporting properties that mode actually uses:
      - MODE_VERIFY_ALERT: DRIFT_THRESHOLD only
      - MODE_AUTO_CORRECT: DRIFT_THRESHOLD + CORRECTION_ACTION
      - MODE_GOTO_FORWARD: neither (both args silently ignored if given)
    `correction_action` is "sync" or "goto" (matching the driver's own
    Sync/Goto-Track choice). Supporting properties are set *before*
    BRIDGE_MODE itself, so there's no window where coupling is already
    active with stale threshold/action values still in effect."""
    if mode not in COUPLING_MODES:
        raise INDIClientError(f"Unknown coupling mode {mode!r} (expected one of {COUPLING_MODES})")

    if mode in ("MODE_VERIFY_ALERT", "MODE_AUTO_CORRECT"):
        set_drift_threshold(
            drift_threshold if drift_threshold is not None else DRIFT_THRESHOLD_DEFAULT,
            host, port, timeout,
        )
    if mode == "MODE_AUTO_CORRECT":
        action = correction_action or CORRECTION_ACTION_DEFAULT
        element = "ACTION_GOTO" if action == "goto" else "ACTION_SYNC"
        set_switch("PiFinder Mount Bridge", "CORRECTION_ACTION", element, host, port, timeout)

    set_switch("PiFinder Mount Bridge", "BRIDGE_MODE", mode, host, port, timeout)


def mount_direction_motion(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = TIMEOUT_BACKGROUND_POLL) -> bool:
    """Whether the Mount Bridge's mount is being moved by direction motion (TELESCOPE_MOTION_NS / WE) right now."""
    try:
        mount = bridge_active_mount(host, port, timeout)
        if not mount:
            return False
        props = get_properties(device=mount, host=host, port=port, timeout=timeout,
                               stop_after={"TELESCOPE_MOTION_NS", "TELESCOPE_MOTION_WE"}).get(mount, {})
    except INDIClientError:
        return False
    return any(value == "On" for name in ("TELESCOPE_MOTION_NS", "TELESCOPE_MOTION_WE")
               for value in props.get(name, {}).get("elements", {}).values())


def mount_bridge_hold_syncs(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT) -> int:
    """How many Syncs another client sent to the mount during the current external hold (Ekos after a plate solve); 0 if the
    driver does not say."""
    try:
        props = get_properties(device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout,
                               stop_after={"EXTERNAL_HOLD_SEEN"})
        return int(float(props["PiFinder Mount Bridge"]["EXTERNAL_HOLD_SEEN"]["elements"]["MOUNT_SYNCS"]))
    except (INDIClientError, KeyError, TypeError, ValueError):
        return 0


def set_mount_bridge_external_hold(
    on: bool,
    reason: str = "",
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets Mount Bridge's EXTERNAL_HOLD switch (+ EXTERNAL_HOLD_REASON text)
    - #372, docs/concepts/mount_bridge_external_hold.md. While held, the
    driver keeps computing/publishing drift but skips every acting path
    (Auto-correct's Sync/Goto, Goto-Forward, Reposition-Detection's
    reaction, handlePiFinderAlignSync()) regardless of the selected Coupling
    mode - the reason this exists as its own driver-side property instead of
    the Control Center juggling BRIDGE_MODE itself: handlePiFinderAlignSync()
    fires in every Coupling mode except MODE_OFF, so a Coupling-mode-only
    override could not actually gate it.

    Sets the reason text FIRST, then the switch - the driver's own
    ISNewSwitch handler for EXTERNAL_HOLD logs the reason it already has by
    the time the switch write arrives, so this order lets that log line be
    accurate on the very first HOLD_ON.

    Raises INDIClientError if EXTERNAL_HOLD isn't a currently-defined
    property (e.g. an older Mount Bridge build without #372) - callers
    should catch this once and stay quiet rather than retrying every poll."""
    set_text("PiFinder Mount Bridge", "EXTERNAL_HOLD_REASON", {"REASON": reason}, host, port, timeout)
    set_switch(
        "PiFinder Mount Bridge", "EXTERNAL_HOLD",
        "HOLD_ON" if on else "HOLD_OFF",
        host, port, timeout,
    )


def _send_switch_and_confirm(
    device: str,
    vector_name: str,
    on_element: str,
    watch_devices: set,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    settle_gap: float = 1.5,
) -> None:
    """Like set_switch(), but additionally watches the driver's own
    <message> log (basic-memory 00090 Regel 3's technique) for `settle_gap`
    seconds after sending, on one persistent connection, and raises
    INDIClientError with the driver's own text if any device in
    `watch_devices` logs an error-looking message in that window.

    Added 2026-09-09, direct feedback: set_switch() alone only confirms the
    command was SENT, not that the mount actually accepted it - a real
    OnStep meridian/pier-side Sync refusal was being reported to the GUI as
    "success" because nothing checked the actual outcome ("Das kann doch
    nicht sein, dass ich in der GUI ein Sync hinbekomme und du nicht").

    Deliberately not "wait for an explicit success message" - many
    drivers/actions don't emit one for a routine command. Only an
    error-looking message (case-insensitive "error"/"fail" in the text) is
    treated as failure; silence within the window is the expected good
    case, same as set_switch()'s own fire-and-forget contract otherwise."""
    props = get_properties(device=device, host=host, port=port, timeout=timeout)
    vector = props.get(device, {}).get(vector_name)
    if not vector:
        raise INDIClientError(
            f"{device}: property {vector_name!r} not currently defined "
            "(device may not be connected yet, or the name is wrong)"
        )
    elements = list(vector["elements"].keys())
    if on_element not in elements:
        raise INDIClientError(f"{device}.{vector_name}: unknown element {on_element!r} (known: {elements})")

    lines = [f'<newSwitchVector device="{_xml_escape(device)}" name="{_xml_escape(vector_name)}">']
    for el in elements:
        state = "On" if el == on_element else "Off"
        lines.append(f'<oneSwitch name="{_xml_escape(el)}">{state}</oneSwitch>')
    lines.append("</newSwitchVector>")
    message = "\n".join(lines)

    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except OSError as e:
        raise INDIClientError(f"Could not connect to indiserver at {host}:{port}: {e}") from e

    error_holder: dict = {}
    msg_attrs: dict = {}

    def start_element(name, attrs):
        if name == "message":
            msg_attrs.clear()
            msg_attrs.update(attrs)

    def end_element(name):
        if name == "message" and "text" not in error_holder:
            dev = msg_attrs.get("device", "")
            msg = msg_attrs.get("message", "")
            if dev in watch_devices:
                low = msg.lower()
                if "error" in low or "fail" in low:
                    error_holder["text"] = f"{dev}: {msg}"

    parser = xml.parsers.expat.ParserCreate()
    parser.StartElementHandler = start_element
    parser.EndElementHandler = end_element
    parser.Parse(b"<indiwrapper>", False)

    try:
        sock.sendall(b'<getProperties version="1.7"/>')
        sock.sendall(message.encode())
        deadline = time.monotonic() + settle_gap
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or "text" in error_holder:
                break
            sock.settimeout(remaining)
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            try:
                parser.Parse(chunk, False)
            except xml.parsers.expat.ExpatError:
                continue
    except OSError as e:
        raise INDIClientError(f"Lost connection to indiserver: {e}") from e
    finally:
        sock.close()

    if "text" in error_holder:
        raise INDIClientError(error_holder["text"])


def trigger_manual_sync(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """One-shot: syncs the mount to PiFinder's current solved position right
    now (MANUAL_TRIGGER's TRIGGER_SYNC_NOW element) - works regardless of
    which Coupling mode (or Off) is active. Useful after moving the mount by
    hand (no Goto involved at all), where none of the Coupling presets would
    otherwise react."""
    set_switch("PiFinder Mount Bridge", "MANUAL_TRIGGER", "TRIGGER_SYNC_NOW", host, port, timeout)


def trigger_goto_home(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Native OnStep Home (TELESCOPE_HOME.GO) - distinct from Park: OnStep's
    own reference/index position (its "0h RA at the pole" mechanical
    reference), not a user-saved parking spot. Bypasses Mount Bridge
    entirely (no isAboveHorizon() gate on this path)."""
    set_switch("LX200 OnStep", "TELESCOPE_HOME", "GO", host, port, timeout)


def sync_mount_to_pifinder_visible_position(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    allow_below_horizon: bool = False,
) -> None:
    """Below-horizon recovery action (2026-09-09, direct feedback): syncs the
    mount to whatever "PiFinder LX200" is CURRENTLY reporting - the exact
    same live value KStars/SkySafari already display - with no freshness/
    source judgment at all. Deliberately does NOT touch trigger_manual_sync()
    above (that stays fresh-CAM-solve-gated for normal operation, #227);
    this reads the plain live INDI mirror itself and feeds it into the
    driver's SYNC_TO_COORDS/TRIGGER_SYNC_TO_COORDS primitive, which the
    driver executes with no freshness check of its own either - the whole
    point being "what the user can see is what gets synced to."
    Returns (ra_hours, dec_degrees) - what the mount was asked to sync to
    (JNow, as INDI reports it) - so the caller can check that the mount
    really took it (see verify_mount_position()).
    Raises INDIClientError if PiFinder LX200's position isn't available."""
    props = get_properties(device="PiFinder LX200", host=host, port=port, timeout=timeout)
    coord_prop = props.get("PiFinder LX200", {}).get("EQUATORIAL_EOD_COORD", {})
    coord = coord_prop.get("elements", {})
    ra, dec = coord.get("RA"), coord.get("DEC")
    if ra in (None, "") or dec in (None, ""):
        raise INDIClientError("PiFinder LX200's own reported position isn't available")

    # 2026-09-26, direct feedback ("Wenn ich sage: Sync mount, und ein Solve
    # war da, dann soll er das tun! Basta"): an open REPOSITION_CONFIRM
    # (state="Busy" - Mount Bridge still waiting on a Yes/No for a detected
    # "unexplained reposition", see handleRepositionDetection()) silently
    # swallowed this button's own TRIGGER_SYNC_TO_COORDS below with no
    # error and no visible effect - live-caught the same session, first
    # noticed right at Control Center startup (a startup PiFinder/mount
    # mismatch is the routine case, not a corner case). An explicit,
    # user-initiated Sync click IS the confirmation; it should not also
    # have to clear a separate pending prompt first. Auto-resolve via the
    # same REPOSITION_CONFIRM_YES ("Adopt new position") this session's own
    # live testing already confirmed unblocks it - best-effort: if this
    # read/write fails for any reason, fall through and attempt the sync
    # exactly as before rather than blocking on a diagnostic step.
    try:
        mb_props = get_properties(
            device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout,
            stop_after={"REPOSITION_CONFIRM"},
        )
        if mb_props.get("PiFinder Mount Bridge", {}).get("REPOSITION_CONFIRM", {}).get("state") == "Busy":
            set_switch("PiFinder Mount Bridge", "REPOSITION_CONFIRM", "REPOSITION_CONFIRM_YES", host, port, timeout)
    except INDIClientError:
        pass
    # No `state == "Ok"` gate here (removed 2026-09-09, direct feedback +
    # live-verified): the original assumption - that this INDI property's
    # state transitions Idle -> Ok once a real position is confirmed, same
    # as the #107 pattern elsewhere - does NOT hold for "PiFinder LX200".
    # Confirmed live: even with a fully valid, deliberately injected solve
    # (fake_solve_active=True, solve_state=True, matching RA/Dec) the state
    # stayed "Idle". This property is the generic INDI LX200 driver's own
    # internal notion of "has this telescope wrapper itself been Synced",
    # not a reflection of PiFinder's solve validity - unrelated to what this
    # function needs to know. The RA/Dec-present check above is the only
    # meaningful guard; whether that value is *fresh* is deliberately not
    # this function's concern (see the module-level docstring above it) -
    # same as a manual Sync in KStars' own INDI panel.
    set_number("PiFinder Mount Bridge", "SYNC_TO_COORDS", {"RA": float(ra), "DEC": float(dec)}, host, port, timeout)
    if allow_below_horizon:
        # #834 step 6: the user confirmed this one Sync below the horizon. The Bridge takes it for 60 s and for one Sync to
        # explicit coordinates (ARM_SYNC_BELOW_HORIZON). Only the Control Host's route asks for it.
        set_switch("PiFinder Mount Bridge", "ARM_SYNC_BELOW_HORIZON_P", "ARM_SYNC_BELOW_HORIZON", host, port, timeout)
    # _send_switch_and_confirm (not plain set_switch, 2026-09-09 direct
    # feedback): watches "PiFinder Mount Bridge" AND "LX200 OnStep" - a
    # rejection can come from either (our own horizon-safety refusal, or
    # the mount's own firmware refusing the Sync, e.g. a pier-side
    # conflict) - both must surface as a real error here, not silent
    # reported success.
    _send_switch_and_confirm(
        "PiFinder Mount Bridge",
        "MANUAL_TRIGGER",
        "TRIGGER_SYNC_TO_COORDS",
        watch_devices={"PiFinder Mount Bridge", "LX200 OnStep"},
        host=host,
        port=port,
        timeout=timeout,
    )
    # 2026-09-11, direct feedback ("Die (echten) Solves sind da. Aber der
    # PiFinder Simulator bleibt zurück"): same gap as "Re-seed from mount"
    # had before sync_pifinder_simulator_to() was added for it (2026-09-09)
    # - this function moves the MOUNT to match PiFinder LX200, but
    # "PiFinder Simulator" is a wholly separate INDI device neither this nor
    # the mount Sync can reach on its own. Now that mount and PiFinder LX200
    # agree (the Sync above just succeeded), bring the simulator to the same
    # place too - best-effort, never fails this function if it's not loaded.
    sync_pifinder_simulator_to(float(ra) * 15.0, float(dec), host, port, timeout)
    return float(ra), float(dec)


def active_mount_name(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT) -> Optional[str]:
    """The mount device the Mount Bridge is coupled to (ACTIVE_DEVICES.ACTIVE_MOUNT),
    or None if none is configured. A light read - unlike mount_bridge_status()."""
    props = get_properties(
        device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout, stop_after={"ACTIVE_DEVICES"}
    )
    elements = props.get("PiFinder Mount Bridge", {}).get("ACTIVE_DEVICES", {}).get("elements", {})
    return elements.get("ACTIVE_MOUNT") or None


def read_mount_position(device: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT):
    """The mount's own EQUATORIAL_EOD_COORD as the raw INDI strings (ra, dec),
    or None if it isn't available. Raw strings on purpose: "did it change at
    all" must not be confused by float formatting."""
    props = get_properties(device=device, host=host, port=port, timeout=timeout, stop_after={"EQUATORIAL_EOD_COORD"})
    el = props.get(device, {}).get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
    ra, dec = el.get("RA"), el.get("DEC")
    if ra in (None, "") or dec in (None, ""):
        return None
    return ra, dec


def bridge_active_mount(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = TIMEOUT_BACKGROUND_POLL):
    """The mount the Mount Bridge is linked to (its ACTIVE_DEVICES.ACTIVE_MOUNT), or None. One light read, one connection."""
    props = get_properties(device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout, stop_after={"ACTIVE_DEVICES"})
    el = props.get("PiFinder Mount Bridge", {}).get("ACTIVE_DEVICES", {}).get("elements", {})
    return (el.get("ACTIVE_MOUNT") or "").strip() or None


def bridge_binding_state(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = TIMEOUT_BACKGROUND_POLL):
    """The state INDI gives the Mount Bridge's MOUNT_HORIZON_STATUS: the Bridge publishes it every tick once it is bound to its mount and
    PiFinder, so "Idle" means it has never read the mount ("Ok" or "Alert" mean it did). None when the property is not there."""
    props = get_properties(device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout, stop_after={"MOUNT_HORIZON_STATUS"})
    return props.get("PiFinder Mount Bridge", {}).get("MOUNT_HORIZON_STATUS", {}).get("state") or None


def pifinder_mount_apart_arcmin(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = TIMEOUT_BACKGROUND_POLL):
    """Distance in arcminutes between the position "PiFinder LX200" reports and the Bridge's active mount (both JNow), or None."""
    mount = bridge_active_mount(host=host, port=port, timeout=timeout)
    if not mount:
        return None
    positions = []
    for device in ("PiFinder LX200", mount):
        props = get_properties(device=device, host=host, port=port, timeout=timeout, stop_after={"EQUATORIAL_EOD_COORD"})
        el = props.get(device, {}).get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
        try:
            positions.append((float(el["RA"]), float(el["DEC"])))
        except (KeyError, TypeError, ValueError):
            return None
    return _separation_arcmin(positions[0][0], positions[0][1], positions[1][0], positions[1][1])


def read_mount_state(device: str, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT) -> dict:
    """One light read of what the page needs to know about a mount:
    {"coords": (ra, dec) raw INDI strings or None, "parked": True/False/None, "tracking": True/False/None}.
    `parked`/`tracking` are None for a mount that has no TELESCOPE_PARK/TELESCOPE_TRACK_STATE property at all. "coord_state" is the state INDI gives the coordinates
    ("Ok", "Busy", "Idle" or "Alert"; the driver sets Alert when it cannot read the mount), None when the mount does not define them."""
    props = get_properties(
        device=device, host=host, port=port, timeout=timeout,
        stop_after={"EQUATORIAL_EOD_COORD", "TELESCOPE_PARK"},
    )
    dev = props.get(device, {})
    el = dev.get("EQUATORIAL_EOD_COORD", {}).get("elements", {})
    coord_state = dev.get("EQUATORIAL_EOD_COORD", {}).get("state") or None
    ra, dec = el.get("RA"), el.get("DEC")
    coords = None if ra in (None, "") or dec in (None, "") else (ra, dec)
    park_el = dev.get("TELESCOPE_PARK", {}).get("elements")
    parked = None if park_el is None else park_el.get("PARK") == "On"
    # TELESCOPE_TRACK_STATE is defined before TELESCOPE_PARK (INDI::Telescope), so the early stop above already contains it.
    track_el = dev.get("TELESCOPE_TRACK_STATE", {}).get("elements")
    tracking = None if track_el is None else track_el.get("TRACK_ON") == "On"
    return {"coords": coords, "parked": parked, "tracking": tracking, "coord_state": coord_state}


def unpark_mount(
    device: str,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    wait_s: float = 20.0,
    _sleep=time.sleep,
    _now=time.monotonic,
) -> bool:
    """User-triggered: unpark the mount (TELESCOPE_PARK.UNPARK). A parked mount
    ignores Sync and Goto. Returns True once the mount reports not parked
    within `wait_s`. Raises INDIClientError if the mount has no park control."""
    set_switch(device, "TELESCOPE_PARK", "UNPARK", host, port, timeout)
    deadline = _now() + wait_s
    while _now() < deadline:
        try:
            if read_mount_state(device, host, port, timeout)["parked"] is False:
                return True
        except INDIClientError:
            pass
        _sleep(0.7)
    return False


def _separation_arcmin(ra1_h: float, dec1: float, ra2_h: float, dec2: float) -> float:
    """Great-circle separation in arcmin between two RA(hours)/Dec(degrees) points."""
    import math
    r1, d1, r2, d2 = math.radians(ra1_h * 15.0), math.radians(dec1), math.radians(ra2_h * 15.0), math.radians(dec2)
    a = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(min(1.0, math.sqrt(a)))) * 60.0


def verify_mount_position(
    target_ra_h: float,
    target_dec: float,
    tolerance_arcmin: float = 3.0,
    wait_s: float = 6.0,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    _sleep=time.sleep,
    _now=time.monotonic,
) -> dict:
    """After a Sync: did the mount really take it? INDI accepts a sync command
    even if the mount's driver is connected but silent (dead TCP session), so
    "sent" is not "done" (issue #583). Reads the mount's reported position for
    up to `wait_s` and returns {"verified": True/False/None, "mount_ra_h",
    "mount_dec", "separation_arcmin", "device"}: True once it is within
    `tolerance_arcmin` of the target, False if it never got there in time,
    None if the check itself could not be made (no mount named, nothing
    readable) - unknown is not reported as a failure."""
    try:
        device = active_mount_name(host, port, timeout)
    except INDIClientError:
        device = None
    if not device:
        return {"verified": None, "device": None}
    deadline = _now() + wait_s
    last = None
    while True:
        try:
            pos = read_mount_position(device, host, port, timeout)
        except INDIClientError:
            pos = None
        if pos is not None:
            try:
                ra_h, dec = float(pos[0]), float(pos[1])
                sep = _separation_arcmin(ra_h, dec, target_ra_h, target_dec)
                last = {"mount_ra_h": ra_h, "mount_dec": dec, "separation_arcmin": sep}
                if sep <= tolerance_arcmin:
                    return {"verified": True, "device": device, **last}
            except ValueError:
                pass
        if _now() >= deadline:
            break
        _sleep(0.7)
    if last is None:
        return {"verified": None, "device": device}
    return {"verified": False, "device": device, **last}


def reconnect_device(
    device: str,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
    settle_s: float = 2.0,
    wait_s: float = 20.0,
    _sleep=time.sleep,
    _now=time.monotonic,
) -> bool:
    """User-triggered: disconnect and connect an INDI device again (what a
    manual "Disconnect/Connect" in Ekos does). Returns True once the device
    reports CONNECT=On again within `wait_s`. Never called automatically."""
    set_switch(device, "CONNECTION", "DISCONNECT", host, port, timeout)
    _sleep(settle_s)
    set_switch(device, "CONNECTION", "CONNECT", host, port, timeout)
    deadline = _now() + wait_s
    while _now() < deadline:
        try:
            props = get_properties(device=device, host=host, port=port, timeout=timeout, stop_after={"CONNECTION"})
            if _connection_state(props.get(device)) is True:
                return True
        except INDIClientError:
            pass
        _sleep(0.7)
    return False


def trigger_goto_held(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """One-shot: sends the mount back to the Push-To (PUSH_TO_TARGET)
    (MANUAL_TRIGGER's TRIGGER_GOTO_HELD element) - unlike trigger_manual_sync
    above, this does NOT read PiFinder's current live position at all, so it
    still works when that position is itself the problem (mount bumped,
    friction-clutch slip, overbalance - PiFinder is rigidly mounted to the
    OTA and moves with any of those)."""
    set_switch("PiFinder Mount Bridge", "MANUAL_TRIGGER", "TRIGGER_GOTO_HELD", host, port, timeout)


def trigger_align_held(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """One-shot: sends the Push-To (PUSH_TO_TARGET) to PiFinder itself
    (MANUAL_TRIGGER's TRIGGER_ALIGN_HELD element, via
    PiFinderBridgeClient::sendPiFinderCoords()) - unlike trigger_goto_held
    above, this corrects PiFinder's own belief about "what am I pushed-to"
    rather than the mount, closing the gap where a later Mount Bridge
    restart would otherwise re-read PiFinder's still-wrong target as its
    recovery baseline and slew the mount right back to it."""
    set_switch("PiFinder Mount Bridge", "MANUAL_TRIGGER", "TRIGGER_ALIGN_HELD", host, port, timeout)


def trigger_reposition_adopt(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT) -> None:
    """Answers the Mount Bridge's open question with "yes, I moved it on purpose": PiFinder's position becomes the target."""
    set_switch("PiFinder Mount Bridge", "REPOSITION_CONFIRM", "REPOSITION_CONFIRM_YES", host, port, timeout)


def trigger_reposition_revert(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Immediately fires REPOSITION_CONFIRM's "No" branch (`RepositionConfirmSP`
    REPOSITION_CONFIRM_NO, "Revert to held target") - already-existing,
    already-working driver logic (pifinder_mount_bridge.cpp ~3307-3336):
    Sync mount to PiFinder's current live position, then Track to the held
    target, routed through the normal SLEWING/SETTLING state machine so real
    convergence is verified. Live-verified 2026-09-11: this specific path -
    Sync+Track sent to the MOUNT device, never to PiFinder's own LX200
    mirror - does NOT touch PiFinder's own PushTo counter/target at all
    (confirmed by watching PiFinder's own PUSH N display during an
    automatic firing of this same code via the 45s timeout path - it did
    not increment).

    Previously only reachable by waiting up to 45s for
    REPOSITION_CONFIRM's own timeout, or via the raw INDI Control Panel -
    invisible from the Control Center GUI. This is the GUI-side trigger for
    the exact same, already-safe mechanism - no driver change involved."""
    set_switch("PiFinder Mount Bridge", "REPOSITION_CONFIRM", "REPOSITION_CONFIRM_NO", host, port, timeout)


# 2026-09-26, direct feedback (Real Hardware transition, live at the scope):
# switching which mount device is actually in use (Telescope Simulator <->
# a real mount driver like "LX200 OnStep") leaves every Ekos optical train
# still pointing at the OLD device - found live with TWO trains both still
# set to "Telescope Simulator" after adding the real mount driver. Not INDI
# at all - Ekos optical trains are KStars' own concept, reached via its
# DBus interface (org.kde.kstars.Ekos.OpticalTrain), not indiserver.
_OPTICAL_TRAIN_DEVICE_PROPERTIES = (
    "mount", "camera", "guider", "focuser", "filterWheel", "rotator", "dustCap", "lightBox",
)

# KStars' own placeholder for "no device selected" on any of the 8 fields
# above - not a real device name, must never be treated as one (e.g. by a
# caller deciding whether a field currently "has a device worth
# remembering/swapping"). Confirmed live: an unset field's property value is
# literally the two-character string "--", not empty/None.
OPTICAL_TRAIN_NONE_SENTINEL = "--"


def _qdbus(*args: str, timeout: float = 5.0) -> str:
    """Runs qdbus6 against the local KStars instance's session bus, returns
    stdout stripped. Raises INDIClientError on any failure (KStars not
    running, qdbus6 missing, DBus call rejected, ...) - callers decide
    whether that's fatal or best-effort for their own use."""
    try:
        result = subprocess.run(
            ["qdbus6", "org.kde.kstars", *args],
            capture_output=True, text=True, timeout=timeout,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError) as e:
        raise INDIClientError(f"qdbus6 call failed: {e}") from e
    if result.returncode != 0:
        raise INDIClientError(f"qdbus6 {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def list_optical_train_ids(timeout: float = 5.0) -> list:
    """Every currently-registered Ekos optical train's DBus object id (e.g.
    ["81", "82"]), discovered from the same top-level object list `qdbus6
    org.kde.kstars` prints (introspection) - KStars exposes no direct "list
    trains" call, but a train's own object path IS this id."""
    output = _qdbus(timeout=timeout)
    prefix = "/KStars/Ekos/OpticalTrain/"
    return [
        line.strip()[len(prefix):]
        for line in output.splitlines()
        if line.strip().startswith(prefix) and line.strip()[len(prefix):].isdigit()
    ]


def get_optical_train_property(train_id: str, prop: str, timeout: float = 5.0) -> str:
    return _qdbus(
        f"/KStars/Ekos/OpticalTrain/{train_id}", f"org.kde.kstars.Ekos.OpticalTrain.{prop}", timeout=timeout,
    )


def set_optical_train_property(train_id: str, prop: str, value: str, timeout: float = 5.0) -> None:
    setter = "set" + prop[0].upper() + prop[1:]
    _qdbus(
        f"/KStars/Ekos/OpticalTrain/{train_id}", f"org.kde.kstars.Ekos.OpticalTrain.{setter}", value, timeout=timeout,
    )


def optical_train_device_properties() -> tuple:
    """Public accessor for the 8 device-role property names (mount, camera,
    guider, focuser, filterWheel, rotator, dustCap, lightBox) - callers
    outside this module (server.py's Full-Simulation snapshot/restore) use
    this instead of reaching into the underscore-prefixed module constant."""
    return _OPTICAL_TRAIN_DEVICE_PROPERTIES


def swap_optical_train_devices(from_device: str, to_device: str, timeout: float = 5.0) -> dict:
    """Replaces every optical-train field (Mount, Camera, Guide-via,
    Focuser, Filter Wheel, Rotator, Dust Cap, Light Box) whose CURRENT value
    is exactly `from_device` with `to_device`. Checks every field generically
    rather than assuming which one "should" hold a mount - a field can
    validly hold the mount's own name in more than one place (e.g. "Guide
    via" set to pulse-guide through the mount instead of a dedicated guide
    camera - live-confirmed the same session: one train's `guider` was
    "Telescope Simulator" too), or could just as validly hold something else
    entirely (a real guide camera) that must be left untouched.

    Returns {train_name: [changed_property, ...]} for every train that had
    at least one field changed - empty dict if nothing matched `from_device`
    anywhere. Best-effort per train/property: one failure doesn't abort the
    rest - the caller gets back exactly what did change."""
    changed: dict = {}
    for train_id in list_optical_train_ids(timeout=timeout):
        try:
            name = get_optical_train_property(train_id, "name", timeout=timeout)
        except INDIClientError:
            name = f"train {train_id}"
        train_changes = []
        for prop in _OPTICAL_TRAIN_DEVICE_PROPERTIES:
            try:
                current = get_optical_train_property(train_id, prop, timeout=timeout)
            except INDIClientError:
                continue
            if current == from_device:
                try:
                    set_optical_train_property(train_id, prop, to_device, timeout=timeout)
                    train_changes.append(prop)
                except INDIClientError:
                    continue
        if train_changes:
            changed[name] = train_changes
    return changed


# 2026-09-01, basic-memory pifinder-stellarmate/00106/#240: recovery for the
# still-not-root-caused "process alive but unresponsive to any INDI query"
# hang (#238) - live-verified by hand many times this same session
# (indiFIFO stop/start reliably recovers it). Restarts only Mount Bridge
# itself via indiserver's own FIFO control channel, the same mechanism
# StellarMate's Web Manager uses to add/remove drivers - much smaller blast
# radius than restarting the whole profile (webmanager_client.stop_server()/
# start_server()), since PiFinder/mount drivers are left untouched.
MOUNT_BRIDGE_FIFO_PATH = "/tmp/indiFIFO"


MOUNT_BRIDGE_PROCESS_NAME = "indi_pifinder_mount_bridge"
# Anchored to argv[0]: a bare `pgrep/pkill -f <name>` also matches any process
# that merely has the name somewhere in its command line - notably the C++
# compiler building this very driver (".../indi_pifinder_mount_bridge.dir/...
# .cpp.o"), which the force-kill below then SIGKILLed mid-build.
_MOUNT_BRIDGE_PROCESS_PATTERN = rf"^(/\S*/)?{MOUNT_BRIDGE_PROCESS_NAME}( |$)"
# How long to wait for the old process to actually exit before giving up and
# starting a new one anyway - see restart_mount_bridge_driver()'s own comment
# for why this wait exists at all.
_MOUNT_BRIDGE_STOP_WAIT_SEC = 5.0
_MOUNT_BRIDGE_STOP_POLL_INTERVAL_SEC = 0.2


def _mount_bridge_pids() -> list:
    try:
        out = subprocess.run(["pgrep", "-f", _MOUNT_BRIDGE_PROCESS_PATTERN],
                              capture_output=True, text=True, timeout=3)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []
    return [line for line in out.stdout.split() if line]


def mount_bridge_running() -> bool:
    return bool(_mount_bridge_pids())


def _pids_of(pattern: str) -> list:
    try:
        out = subprocess.run(["pgrep", "-f", pattern], capture_output=True, text=True, timeout=3)
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return []
    return [line for line in out.stdout.split() if line]


# PiFinder LX200 comes from the same package as the Bridge, so it runs on the indiserver that can start the Bridge.
_PIFINDER_LX200_PROCESS_PATTERN = r"^(/\S*/)?indi_pifinder_lx200( |$)"
_INDISERVER_PROCESS_PATTERN = r"^(/\S*/)?indiserver( |$)"


def _fifo_of_parent_indiserver(pids, proc: str):
    for pid in pids:
        try:
            with open(os.path.join(proc, str(pid), "status")) as f:
                parent = next(line.split()[1] for line in f if line.startswith("PPid:"))
            with open(os.path.join(proc, parent, "cmdline"), "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
        except (OSError, StopIteration, IndexError):
            continue
        if args and os.path.basename(args[0]) == "indiserver" and "-f" in args[:-1]:
            return args[args.index("-f") + 1]
    return None


def _fifo_of_indiserver_with_bridge(pids, proc: str):
    """The FIFO of the running indiserver that can start the Mount Bridge: the one in whose file system /usr/bin has the driver
    (<proc>/<pid>/root). The Flatpak indiserver runs in its own file system and does not have it."""
    for pid in pids:
        try:
            with open(os.path.join(proc, str(pid), "cmdline"), "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
        except OSError:
            continue
        if os.path.basename(args[0]) == "indiserver" and "-f" in args[:-1] and os.path.exists(
                os.path.join(proc, str(pid), "root", "usr/bin", MOUNT_BRIDGE_PROCESS_NAME)):
            return args[args.index("-f") + 1]
    return None


def mount_bridge_fifo_path(pids=None, proc: str = "/proc", sibling_pids=None, server_pids=None) -> str:
    """The control FIFO of the indiserver the running Mount Bridge belongs to. A profile that mixes driver sources runs several
    indiservers (found 2026-11-27: simulators from Flatpak on port 7624, the PiFinder drivers on a second, chained "system"
    server with /tmp/indiFIFO_system) - restarting through the default FIFO would start a second Bridge on the other one.
    When the Bridge is not running (it crashed, or never started), the FIFO of the server that runs PiFinder LX200: found
    2026-12-05 on stellarmate-lk (SMOS 2.5.0) - the default /tmp/indiFIFO belongs to the Flatpak indiserver there, which cannot
    see /usr/bin/indi_pifinder_mount_bridge ("execlp : No such file or directory" every restart, the Bridge never came back).
    When PiFinder LX200 does not run here either (a Control Host: it comes from the PiFinder Client), the FIFO of the indiserver
    that can see the Bridge's program: found 2026-12-24 on stellarmate-vm, reproduced 2026-12-29 on stellarmate-lk.
    Falls back to the default when no indiserver is found that way."""
    fifo = _fifo_of_parent_indiserver(_mount_bridge_pids() if pids is None else pids, proc)
    if fifo is None:
        siblings = _pids_of(_PIFINDER_LX200_PROCESS_PATTERN) if sibling_pids is None else sibling_pids
        fifo = _fifo_of_parent_indiserver(siblings, proc)
    if fifo is None:
        servers = _pids_of(_INDISERVER_PROCESS_PATTERN) if server_pids is None else server_pids
        fifo = _fifo_of_indiserver_with_bridge(servers, proc)
    return fifo or MOUNT_BRIDGE_FIFO_PATH


def _write_fifo(fifo_path: str, command: str) -> None:
    """Sends one command to indiserver. Raises OSError at once when no indiserver reads the FIFO: a plain open() would wait for the
    next one and then stop the Bridge that it has just started."""
    fd = os.open(fifo_path, os.O_WRONLY | os.O_NONBLOCK)
    try:
        os.write(fd, (command + "\n").encode())
    finally:
        os.close(fd)


def restart_mount_bridge_driver(fifo_path: Optional[str] = None, settle_sec: float = 2.0) -> None:
    """Stop/start "PiFinder Mount Bridge" via the indiFIFO control channel.
    Purely a driver-process bounce - callers are responsible for reconnecting
    and re-linking afterwards (see server.py's readiness watchdog, which does
    both as separate, independently-retried checks).

    Found live (2026-09-03): indiserver's FIFO "start" has no idempotency of
    its own - it blindly launches another instance regardless of whether one
    under the same device name is already running or still mid-shutdown.
    The original stop-then-sleep(settle_sec)-then-start here assumed that
    fixed delay was always enough for the old process to actually exit, but
    a manual stop/start race (or this function being invoked again before
    the previous call's process had fully gone) left TWO
    indi_pifinder_mount_bridge processes both claiming "PiFinder Mount
    Bridge" at once - a genuinely broken, double-answering device, not just
    wasted resources. Now actively confirms the old process is gone (or
    force-kills any that linger past the wait) before ever sending "start",
    so this function always leaves exactly one instance running - a real
    singleton guarantee, not a hopeful delay."""
    fifo_path = fifo_path or mount_bridge_fifo_path()   # before stopping: afterwards there is no process left to ask
    _write_fifo(fifo_path, 'stop indi_pifinder_mount_bridge "PiFinder Mount Bridge"')

    deadline = time.monotonic() + max(settle_sec, _MOUNT_BRIDGE_STOP_WAIT_SEC)
    while time.monotonic() < deadline and _mount_bridge_pids():
        time.sleep(_MOUNT_BRIDGE_STOP_POLL_INTERVAL_SEC)

    # Belt and suspenders: whatever's still there after the wait (indiFIFO's
    # own stop not landing, or a stray instance from outside this function
    # entirely) gets force-killed by process name - not by the PID(s) seen
    # above, since a new one could have raced in during the wait.
    remaining = _mount_bridge_pids()
    if remaining:
        subprocess.run(["pkill", "-9", "-f", _MOUNT_BRIDGE_PROCESS_PATTERN], capture_output=True)
        time.sleep(0.5)

    _write_fifo(fifo_path, 'start indi_pifinder_mount_bridge -n "PiFinder Mount Bridge"')


def set_pifinder_simulator_follow_mount(
    mount_device: str,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Sets "PiFinder Simulator"'s FOLLOW_MOUNT_DEVICE (PR #239) - while
    named, it dead-reckon-follows that mount's real slews instead of staying
    a fixed pin. `mount_device` empty turns following off. server.py's
    readiness watchdog is the only caller, keeping this in sync with
    whichever mount is actually linked in every mode (not just Full
    Simulation with the truth-injector targeting "PiFinder Simulator" - see
    Check 6's own comment, broadened 2026-09-18 after a stale value from an
    earlier Simulation session was found surviving unnoticed into Real
    Hardware use)."""
    set_text(
        "PiFinder Simulator", "FOLLOW_MOUNT_DEVICE",
        {"MOUNT_DEVICE": mount_device},
        host, port, timeout,
    )


def get_pifinder_simulator_follow_mount(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> Optional[str]:
    """Current FOLLOW_MOUNT_DEVICE value, or None if "PiFinder Simulator"
    isn't currently loaded/reachable at all (distinct from "" - loaded but
    deliberately not following anything)."""
    props = get_properties(device="PiFinder Simulator", host=host, port=port, timeout=timeout)
    device_props = props.get("PiFinder Simulator")
    if not device_props:
        return None
    return device_props.get("FOLLOW_MOUNT_DEVICE", {}).get("elements", {}).get("MOUNT_DEVICE", "")


def get_shadow_sync_state(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> "tuple[bool, str]":
    """Whether "PiFinder Mount Bridge"'s own Shadow Sync (mirrors PiFinder's
    *own* position onto a shadow device, default "PiFinder Simulator" - see
    pifinder_mount_bridge.cpp's handleShadowSync()) is currently enabled,
    and which device it targets. Used to avoid two independent, uncoordinated
    writers fighting over the same device's position - see
    _mount_bridge_readiness_watchdog()'s Check 6 in server.py, which manages
    a DIFFERENT thing (making the Simulator follow the *mount*) on the same
    "PiFinder Simulator" device by default. Returns (False, "") if the
    Bridge isn't reachable - treated as "not conflicting" by the caller."""
    props = get_properties(device="PiFinder Mount Bridge", host=host, port=port, timeout=timeout)
    device_props = props.get("PiFinder Mount Bridge")
    if not device_props:
        return False, ""
    enabled = device_props.get("SHADOW_SYNC", {}).get("elements", {}).get("SHADOW_SYNC_ENABLE") == "On"
    shadow_device = device_props.get("SHADOW_DEVICE_NAME", {}).get("elements", {}).get("SHADOW_DEVICE", "")
    return enabled, shadow_device


def sync_pifinder_simulator_to(
    ra_deg: float,
    dec_deg: float,
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Directly INDI-Syncs "PiFinder Simulator" itself to `ra_deg`/`dec_deg`
    (JNow, degrees - converted to hours for RA here).

    Added 2026-09-09, direct feedback ("Auch schon ein gutes Dutzend mal
    bemängelt"): "Re-seed from mount" only ever called PiFinder's own
    /api/fake_solve REST endpoint, which updates PiFinder's REAL solve
    pipeline (and through it, the separate "PiFinder LX200" INDI mirror) -
    it has no way to reach "PiFinder Simulator" at all, a wholly separate
    INDI device/driver process. So "Re-seed PiFinder from the mount" only
    ever moved half of what its own label promises; PiFinder Simulator
    stayed wherever it started, looking unrelated to the mount even right
    after a successful re-seed. Unlike the real mount's own
    sendMountCoordsSafe(), PiFinder Simulator is a pure test fixture with
    no horizon-safety concern of its own - a plain INDI::Telescope Sync
    via its standard ON_COORD_SET/EQUATORIAL_EOD_COORD properties (same
    ones queried in get_pifinder_simulator_follow_mount()'s sibling
    functions) is sufficient, no custom driver primitive needed like the
    real mount's SYNC_TO_COORDS.

    Best-effort: silently does nothing if "PiFinder Simulator" isn't
    currently loaded/connected (e.g. Real Hardware mode) - this is a
    convenience for simulator/test setups, not something that should ever
    block or fail the real mount's own re-seed."""
    try:
        set_switch("PiFinder Simulator", "ON_COORD_SET", "SYNC", host, port, timeout)
        set_number(
            "PiFinder Simulator", "EQUATORIAL_EOD_COORD",
            {"RA": ra_deg / 15.0, "DEC": dec_deg},
            host, port, timeout,
        )
    except INDIClientError:
        pass


def trigger_abort_mount(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Emergency stop: sends TELESCOPE_ABORT_MOTION to the active mount right
    now (ABORT_MOUNT's ABORT_MOUNT_NOW element) - works regardless of which
    Coupling mode (or Off) is active, and independent of whether PiFinder's
    own side is ready/available. See #179."""
    set_switch("PiFinder Mount Bridge", "ABORT_MOUNT", "ABORT_MOUNT_NOW", host, port, timeout)


def trigger_multipoint_align_start(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Starts a #191 Multi-Point Alignment sequence (MULTI_POINT_ALIGN's
    ALIGN_START element): fetches fresh candidate points from PiFinder's own
    /api/nearby_bright_stars and works through them one at a time (Goto,
    wait for arrival, wait for a fresh PiFinder solve, Sync). Independent of
    Coupling mode - works whether Coupling is Off or any other preset."""
    set_switch("PiFinder Mount Bridge", "MULTI_POINT_ALIGN", "ALIGN_START", host, port, timeout)


def trigger_onstep_align_save(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Keeps the OnStep controller's alignment model beyond a power-off (the Mount Bridge's ALIGN_SAVE, which presses the INDI
    OnStep driver's "Write Align to NVRAM/Flash")."""
    set_switch("PiFinder Mount Bridge", "ALIGN_SAVE", "SAVE", host, port, timeout)


def trigger_multipoint_align_stop(
    host: str = DEFAULT_HOST,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT,
) -> None:
    """Aborts an in-progress #191 Multi-Point Alignment sequence
    (MULTI_POINT_ALIGN's ALIGN_STOP element) - reuses the same ABORT_MOUNT
    path as the emergency-stop button, so any current mount motion also
    stops immediately, not just the sequence's own bookkeeping."""
    set_switch("PiFinder Mount Bridge", "MULTI_POINT_ALIGN", "ALIGN_STOP", host, port, timeout)
