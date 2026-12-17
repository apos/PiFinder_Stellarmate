#!/usr/bin/env python3
"""A stand-in for the INDI "LX200 OnStep" mount driver, for onstep_controller_test.py: just the properties the Mount Bridge reads.

indiserver starts it like any driver. Its connection settings say "OnStep over TCP at 127.0.0.1, port 9999"; a GoTo or Sync sent
to it is answered like the real driver does (new target on a GoTo). The alignment switches and a Sync are passed to a stand-in
controller on 127.0.0.1:9999 (:An# :CM# :AW#), as the real driver does; without one listening nothing else happens.

FAKE_ONSTEP_CONNECTION=serial in the environment: it says it is connected over USB. A test can play the controller's side with
the text property TEST_CONTROL: STAR / STARS set what "Align Process" reports (the real driver reads :A?# and publishes it
there), RA / DEC move the mount without any command (hand controller) - the position stays Busy while BUSY is "1", as the
real driver reports a GoTo or a way home of the controller, but not its direction buttons -, FLAGS sets what "OnStep Status"
reports (":GU#": p unparked, I parking, P parked, h on the way home, H at home).
"""
import os
import socket
import sys
import xml.etree.ElementTree as ET

DEVICE = "LX200 OnStep"


def out(text):
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def vector(kind, name, elements, state="Ok", verb="def"):
    one = {"Number": "Number", "Text": "Text", "Switch": "Switch"}[kind]
    tag = "def" if verb == "def" else "one"
    extra = ""
    if verb == "def":
        extra = ' label="%s" group="Main Control" perm="rw"' % name
        if kind == "Switch":
            extra += ' rule="OneOfMany"'
    body = []
    for key, value in elements.items():
        fmt = ' format="%.8f" min="-90" max="360" step="0"' if kind == "Number" and verb == "def" else ""
        body.append('<%s%s name="%s"%s>%s</%s%s>' % (tag, one, key, fmt, value, tag, one))
    out('<%s%sVector device="%s" name="%s" state="%s"%s>%s</%s%sVector>' % (verb, kind, DEVICE, name, state, extra, "".join(body),
                                                                           verb, kind))


def to_controller(command):
    try:
        with socket.create_connection(("127.0.0.1", 9999), timeout=2) as s:
            s.sendall(command.encode())
            s.recv(64)
    except OSError:
        pass


align_stars = {str(n): "On" if n == 3 else "Off" for n in range(1, 10)}
position = {"RA": 1.0, "DEC": 10.0}
target = dict(position)  # changes with a GoTo only, as the real driver's
on_coord = {"TRACK": "Off", "SLEW": "On", "SYNC": "Off"}
serial = os.environ.get("FAKE_ONSTEP_CONNECTION") == "serial"
align_status = {str(n): "Not Updated" for n in range(8)}
align_status.update({"5": "9", "6": "0", "7": "0"})
status = {":GU# return": "nNp/Eo060"}
slewing = False
aborts = 0


def define():
    vector("Switch", "CONNECTION", {"CONNECT": "On", "DISCONNECT": "Off"})
    vector("Text", "DRIVER_INFO", {"DRIVER_NAME": DEVICE, "DRIVER_EXEC": "indi_lx200_OnStep", "DRIVER_VERSION": "1.0",
                                   "DRIVER_INTERFACE": "5"})
    vector("Switch", "CONNECTION_MODE", {"CONNECTION_SERIAL": "On" if serial else "Off", "CONNECTION_TCP": "Off" if serial else "On"})
    vector("Text", "DEVICE_ADDRESS", {"ADDRESS": "127.0.0.1", "PORT": "9999"})
    vector("Switch", "ON_COORD_SET", on_coord)
    vector("Switch", "TELESCOPE_ABORT_MOTION", {"ABORT": "Off"})
    vector("Number", "TEST_ABORTS", {"COUNT": aborts})
    vector("Number", "EQUATORIAL_EOD_COORD", position)
    vector("Number", "TARGET_EOD_COORD", target, state="Idle")
    vector("Switch", "AlignStars", align_stars)
    vector("Switch", "NewAlignStar", {"0": "Off", "1": "Off"})
    vector("Switch", "NewAlignStar2", {"0": "Off"})
    vector("Text", "Align Process", align_status)
    vector("Text", "OnStep Status", status)
    vector("Text", "TEST_CONTROL", {"STAR": "0", "STARS": "0", "RA": "", "DEC": "", "BUSY": "", "FLAGS": ""})


buf = ""
for line in sys.stdin:
    buf += line
    try:
        root = ET.fromstring("<r>%s</r>" % buf)
    except ET.ParseError:
        continue
    buf = ""
    for item in root:
        if item.tag == "getProperties":
            if item.get("device") in (None, DEVICE):
                define()
        elif item.get("device") == DEVICE and item.get("name") == "TEST_CONTROL":
            wanted = {e.get("name"): (e.text or "").strip() for e in item}
            if wanted.get("STAR") and wanted.get("STARS"):
                align_status.update({"6": wanted["STAR"], "7": wanted["STARS"]})
                vector("Text", "Align Process", align_status, verb="set")
            if wanted.get("BUSY"):
                slewing = wanted["BUSY"] == "1"
            if wanted.get("FLAGS"):
                status[":GU# return"] = wanted["FLAGS"]
                vector("Text", "OnStep Status", status, verb="set")
            if wanted.get("RA") and wanted.get("DEC"):
                position.update({"RA": float(wanted["RA"]), "DEC": float(wanted["DEC"])})
                vector("Number", "EQUATORIAL_EOD_COORD", position, state="Busy" if slewing else "Ok", verb="set")
        elif item.get("device") == DEVICE and item.get("name") == "TELESCOPE_ABORT_MOTION":
            aborts += 1
            slewing = False
            vector("Number", "TEST_ABORTS", {"COUNT": aborts}, verb="set")
            vector("Number", "EQUATORIAL_EOD_COORD", position, verb="set")
        elif item.get("device") == DEVICE and item.get("name") == "ON_COORD_SET":
            chosen = [e.get("name") for e in item if (e.text or "").strip() == "On"]
            if chosen:
                on_coord.update({k: "On" if k == chosen[0] else "Off" for k in on_coord})
                vector("Switch", "ON_COORD_SET", on_coord, verb="set")
        elif item.get("device") == DEVICE and item.get("name") in ("AlignStars", "NewAlignStar", "NewAlignStar2"):
            chosen = [e.get("name") for e in item if (e.text or "").strip() == "On"]
            if not chosen:
                continue
            if item.get("name") == "AlignStars":
                align_stars.update({k: "On" if k == chosen[0] else "Off" for k in align_stars})
                vector("Switch", "AlignStars", align_stars, verb="set")
            elif item.get("name") == "NewAlignStar" and chosen[0] == "0":
                to_controller(":A%s#" % [k for k, v in align_stars.items() if v == "On"][0])
            elif item.get("name") == "NewAlignStar2":
                to_controller(":AW#")
        elif item.get("device") == DEVICE and item.get("name") == "EQUATORIAL_EOD_COORD":
            position.update({e.get("name"): float(e.text) for e in item})
            if on_coord["SYNC"] != "On":
                target.update(position)
                vector("Number", "TARGET_EOD_COORD", target, state="Idle", verb="set")
            else:
                to_controller(":CM#")
            moving = slewing and on_coord["SYNC"] != "On"  # BUSY "1": a GoTo stays under way until BUSY "0"
            vector("Number", "EQUATORIAL_EOD_COORD", position, state="Busy" if moving else "Ok", verb="set")
