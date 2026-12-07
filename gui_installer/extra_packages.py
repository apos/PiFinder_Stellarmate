"""Extra package list: the user's own programs that a SMOS update wipes.

bin/package.list (versioned) holds what PFSM needs to run and, at its top, the line
``@include ~/.config/pifinder_stellarmate/package.list.local``. That path is a symlink the
Control Center sets (Device, Data and Service > Extra packages) to any file the user picks;
smos-post-update.sh and restore_after_smos_update.sh install both lists (bin/functions.sh,
pfsm_extra_packages). Agreed with Axel 2026-12-06 (mockup variant 1 plus the hint of variant 2).

This module only reads files and sets or removes the symlink; it never writes the user's file.
"""

import glob
import os
import re
import tarfile

HOME = os.environ.get("PFSM_HOME") or ("/home/stellarmate" if os.path.isdir("/home/stellarmate")
                                        else os.path.expanduser("~"))
LINK = os.path.join(HOME, ".config", "pifinder_stellarmate", "package.list.local")
OLD_LIST = os.path.join(HOME, "bin", "package.list")
REPO_LIST = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin", "package.list")
SYNC_DBS = "/var/lib/pacman/sync/*.db"
LOCAL_DB = "/var/lib/pacman/local"
MAX_SIZE = 64 * 1024
NAME_RE = re.compile(r"^[a-z0-9@_+][a-z0-9@._+-]*$")


def parse(path):
    """Read a package list: one name per line, '#' starts a comment (also after a name).

    Returns {"packages": [...], "includes": [...], "invalid": [...]} in file order, duplicates dropped.
    "includes" are the targets of @include lines (only the repo list may use them).
    """
    packages, includes, invalid = [], [], []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if line.startswith("@include"):
                includes.append(line[len("@include"):].strip())
                continue
            if NAME_RE.match(line):
                if line not in packages:
                    packages.append(line)
            else:
                invalid.append(line)
    return {"packages": packages, "includes": includes, "invalid": invalid}


_known_cache = {"key": None, "names": frozenset()}


def known_packages():
    """Names in this device's package databases (sync DBs) plus the installed ones.

    Read straight from /var/lib/pacman: `pacman -Si` refuses as a user here (smos.db signature, keyring).
    Cached until a database changes.
    """
    dbs = sorted(glob.glob(SYNC_DBS))
    key = tuple((p, os.path.getmtime(p)) for p in dbs) + ((LOCAL_DB, _mtime(LOCAL_DB)),)
    if _known_cache["key"] == key:
        return _known_cache["names"]
    names = set()
    for db in dbs:
        try:
            with tarfile.open(db) as tf:
                for m in tf.getmembers():
                    if m.isdir():
                        names.add(_strip_version(m.name))
        except (OSError, tarfile.TarError):
            continue
    try:
        for entry in os.listdir(LOCAL_DB):
            names.add(_strip_version(entry))
    except OSError:
        pass
    _known_cache.update(key=key, names=frozenset(names))
    return _known_cache["names"]


def _strip_version(entry):
    return re.sub(r"-[^-]+-[^-]+$", "", entry.rstrip("/"))


def _mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def status(check=False):
    """State of the extra list for the Control Center.

    state: "none" (no link, the first-delivery state), "ok", "empty" (file has no packages),
    "missing" (link points to nothing, e.g. basic-memory not synced yet), "unreadable".
    check=True also marks packages not found in this device's package databases.
    """
    out = {"link": LINK, "target": None, "is_symlink": os.path.islink(LINK), "state": "none",
           "packages": [], "invalid": [], "unknown": [], "nested_includes": False,
           "required": _required(), "old_list": None}
    if os.path.islink(LINK):
        out["target"] = os.readlink(LINK)
    if not os.path.lexists(LINK):
        out["old_list"] = _old_list()
        return out
    if not os.path.exists(LINK):
        out["state"] = "missing"
        return out
    try:
        parsed = parse(LINK)
    except OSError as e:
        out.update(state="unreadable", error=str(e))
        return out
    out["packages"] = parsed["packages"]
    out["invalid"] = parsed["invalid"]
    out["nested_includes"] = bool(parsed["includes"])
    out["state"] = "ok" if parsed["packages"] else "empty"
    if out["state"] == "empty":
        # the setup's empty my_packages.list is the first-delivery state: still offer the former list
        out["old_list"] = _old_list()
    if check and parsed["packages"]:
        known = known_packages()
        if known:
            out["unknown"] = [p for p in parsed["packages"] if p not in known]
    return out


def _required():
    try:
        return parse(REPO_LIST)["packages"]
    except OSError:
        return []


def _old_list():
    """The former device-local ~/bin/package.list (it used to replace the repo list), offered for take-over."""
    if not os.path.isfile(OLD_LIST):
        return None
    try:
        return {"path": OLD_LIST, "packages": parse(OLD_LIST)["packages"]}
    except OSError:
        return None


def browse(path):
    """List a folder for the file picker: sub-folders first, then files; hidden entries left out."""
    if not path:
        # start where the current list lies, else in the home folder
        target = os.path.realpath(LINK) if os.path.exists(LINK) else ""
        path = os.path.dirname(target) if target else HOME
    path = os.path.realpath(path)
    if not os.path.isdir(path):
        return {"success": False, "error": f"{path} is not a folder"}
    try:
        names = sorted(os.listdir(path), key=str.lower)
    except OSError as e:
        return {"success": False, "error": f"{path} cannot be read ({e.strerror})"}
    dirs, files = [], []
    for name in names:
        if name.startswith("."):
            continue
        full = os.path.join(path, name)
        if os.path.isdir(full):
            dirs.append({"name": name, "path": full})
        elif os.path.isfile(full):
            entry = {"name": name, "path": full, "size": _size(full)}
            if entry["size"] <= MAX_SIZE and _looks_like_list(name):
                try:
                    entry["packages"] = len(parse(full)["packages"])
                except OSError:
                    pass
            files.append(entry)
    parent = os.path.dirname(path) if path != "/" else None
    return {"success": True, "path": path, "parent": parent, "dirs": dirs, "files": files}


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _looks_like_list(name):
    return "package" in name.lower() or name.endswith((".list", ".txt", ".local"))


def check_file(path):
    """Validate a file before linking it; returns (ok, message, parsed)."""
    if not path:
        return False, "Choose a file first.", None
    real = os.path.realpath(path)
    if real == os.path.realpath(REPO_LIST):
        return False, "That is the list PFSM ships itself; choose your own file.", None
    if os.path.abspath(path) == LINK:
        return False, "That is the link itself; choose the file it should point to.", None
    if not os.path.isfile(real):
        return False, f"{path} is not a file.", None
    if _size(real) > MAX_SIZE:
        return False, f"{path} is larger than 64 KB; a package list is a short text file.", None
    try:
        parsed = parse(real)
    except OSError as e:
        return False, f"{path} cannot be read ({e.strerror}).", None
    if parsed["invalid"]:
        shown = ", ".join(parsed["invalid"][:3])
        return False, f"{path} has lines that are not package names: {shown}.", parsed
    return True, "", parsed


def link(path):
    """Point LINK at path (replacing an earlier link). A regular file at LINK is never overwritten."""
    ok, msg, _ = check_file(path)
    if not ok:
        return {"success": False, "error": msg}
    if os.path.lexists(LINK) and not os.path.islink(LINK):
        return {"success": False, "error": f"{LINK} is a regular file, not a link; move it away first."}
    os.makedirs(os.path.dirname(LINK), exist_ok=True)
    tmp = LINK + ".tmp"
    if os.path.lexists(tmp):
        os.remove(tmp)
    os.symlink(os.path.abspath(path), tmp)
    os.replace(tmp, LINK)
    return {"success": True, **status(check=True)}


def unlink():
    """Remove the link (never the user's file)."""
    if not os.path.lexists(LINK):
        return {"success": True, **status()}
    if not os.path.islink(LINK):
        return {"success": False, "error": f"{LINK} is a regular file, not a link; remove it by hand if you want."}
    os.remove(LINK)
    return {"success": True, **status()}
