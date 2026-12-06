"""PiFinder's object images (sky-survey pictures shown in the object details, SQUARE key).

PiFinder looks for them in ~/PiFinder_data/catalog_images/<last digit>/<name>_POSS.jpg (and _SDSS.jpg) and shows "No Image" when
the file is missing (PiFinder cat_images.py). PiFinder's prebuilt SD image ships them; a PFSM install builds PiFinder itself, so
they are missing until they are fetched.

Three ways, one at a time, all as the same transient user unit (systemd-run --user), so they keep running when the browser or the
Control Center closes; Pause is a plain stop of that unit, Resume starts it again and only what is missing is fetched or copied:
- download: PiFinder's own download functions (PiFinder.get_images) from PiFinder's image server, without the WDS double stars
            the server has no pictures for (see SKIP_PREFIXES);
- import:   copy from a folder on this device - a USB stick (/media, /run/media) or the SMOS SMB share "Pictures" (~/Pictures),
            where a Mac or PC can drop the folder (2026-12-06, Axel: "Wenn die Daten bereits lokal vorhanden sind, sollte man
            anbieten, diese davon zu laden");
- export:   copy this device's pictures to a USB stick to hand them on (folder PiFinder_catalog_images on the stick). FAT32 is
            refused: about 29,400 files per folder with long names need about 88,000 directory entries, FAT32 holds 65,536.

Progress is counted from the files on disk (one POSS picture per image name), not parsed from the tools' output. Free space is
checked before a start (the set is about 4 GB, see SKIP_PREFIXES and EST_BYTES_PER_IMAGE).
PiFinder's script writes each picture in one go, but a stop during a write can leave a cut-off file that would then count as
present; rsync writes through hidden temporary files that a stop leaves behind. After every stop, and before every start,
pictures written since the run began are checked for the JPEG end marker, and rsync's temporary files are removed.
"""

import json
import os
import shlex
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
PF_PYTHON_DIR = HOME / "PiFinder" / "python"
PF_PYTHON = PF_PYTHON_DIR / ".venv" / "bin" / "python"
PF_OBJECTS_DB = HOME / "PiFinder" / "astro_data" / "pifinder_objects.db"
IMAGE_DIR = HOME / "PiFinder_data" / "catalog_images"
STATE_PATH = HOME / ".pfsm" / "catalog_images.json"
LOG_PATH = HOME / ".pfsm" / "catalog_images.log"
UNIT = "pfsm-catalog-images"
# The server PiFinder's get_images.py loads from (get_images.py builds the same URL per picture).
IMAGE_HOST_URL = "https://ddbeeedxfpnp0.cloudfront.net/catalog_images/"
# Catalogs PiFinder's image server has no pictures for. Measured 2026-12-06 on stellarmate-vm: PiFinder's object database names
# 146,602 objects, 129,547 of them WDS double stars; 200 of 200 sampled WDS objects answer 403, and of all other objects only
# 17,055 exist, of which about 16,050 have pictures. PiFinder's get_images still asks for every one of them (hours of 403s), so
# the download skips these catalogs and progress is counted against the rest. PiFinder's docs ("13,000+ images, about 5 GB")
# match that rest.
SKIP_PREFIXES = ("WDS",)
# Size of one object's pictures (POSS + SDSS): about 211-250 KB measured on stellarmate-vm (4.1 GB for 16,042 objects). Once
# enough pictures are on disk the estimate uses their own average instead.
EST_BYTES_PER_IMAGE = 250_000
EST_MIN_SAMPLE = 200
# Kept free for the system on top of what the rest of the download still needs.
FREE_RESERVE_BYTES = 2 * 1024 ** 3
# Kept free on a USB stick on top of what the export still writes.
STICK_RESERVE_BYTES = 100 * 1024 ** 2
JPEG_END = b"\xff\xd9"
# Writes still in flight when a run stops are at most a few seconds old; the check looks a bit further back to be safe.
CUT_OFF_LOOKBACK_SEC = 120
# Where SMOS mounts USB drives (/media is also its SMB share "External-Drives"); the SMB share "Pictures" is ~/Pictures.
MOUNT_ROOTS = ("/media/", "/run/media/")
SMB_PICTURES = HOME / "Pictures"
EXPORT_FOLDER = "PiFinder_catalog_images"
# Folder names looked for inside a USB drive or the SMB share, in this order; the drive's root itself counts too.
SOURCE_FOLDERS = (EXPORT_FOLDER, "catalog_images", "PiFinder_data/catalog_images")
FAT_TYPES = ("vfat", "msdos", "fat", "fat32")
MOUNTS_PATH = "/proc/mounts"
# 2026-12-06 on smate-lk: the SD card with a second SMOS (/dev/mmcblk0p2) was listed as "USB drive" with an active Eject.
# A card in a USB reader is /dev/sdX and stays a USB drive.
BUILTIN_SD_PREFIX = "mmcblk"
JOB_LABELS = {"download": "internet", "import": "folder", "export": "USB stick"}

_cache = {"count_at": 0.0, "count": None, "size_at": 0.0, "size": None, "total": None}
_dir_counts = {}     # path -> (monotonic time, POSS count), for a source or export target
_sources_cache = {"at": 0.0, "value": None}
_rate_samples = []   # (time, progress count) while a run is active, for the remaining-time estimate


def _load_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {}


def _save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Own temporary file per process and thread: the Control Center answers requests in parallel threads, and a shared name let
    # one writer's replace take the other's file away (found live 2026-12-06: FileNotFoundError on catalog_images.tmp).
    tmp = STATE_PATH.with_name(f"{STATE_PATH.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(state, indent=1))
    os.replace(tmp, STATE_PATH)


def total_images(db_path=None):
    """How many objects PiFinder's object database has pictures for: the image names get_images.py asks for, without the catalogs
    in SKIP_PREFIXES (the image server has none for them). None without a database."""
    if _cache["total"] is not None and db_path is None:
        return _cache["total"]
    path = Path(db_path or PF_OBJECTS_DB)
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            names = [r[0] for r in conn.execute("SELECT DISTINCT image_name FROM object_images WHERE image_name != ''")]
            n = sum(1 for name in names if not name.startswith(SKIP_PREFIXES))
        finally:
            conn.close()
    except Exception:
        return None
    if db_path is None:
        _cache["total"] = n
    return n


def _image_subdirs(root):
    """The digit folders 0-9 that exist in an image folder."""
    return [root / str(d) for d in range(10) if (root / str(d)).is_dir()]


def _scan(image_dir, with_size):
    count, size = 0, 0
    for sub in _image_subdirs(Path(image_dir)):
        try:
            with os.scandir(sub) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    if entry.name.endswith("_POSS.jpg"):
                        count += 1
                    if with_size and entry.name.endswith(".jpg"):
                        try:
                            size += entry.stat().st_size
                        except OSError:
                            pass
        except OSError:
            pass
    return count, size


def present_images(image_dir=None, max_age=2.0):
    """How many POSS pictures are in an image folder (PiFinder counts an object as present by its POSS picture). Cached."""
    now = time.monotonic()
    if image_dir is None:
        if _cache["count"] is not None and now - _cache["count_at"] < max_age:
            return _cache["count"]
        count, _ = _scan(IMAGE_DIR, with_size=False)
        _cache.update(count=count, count_at=now)
        return count
    key = str(image_dir)
    hit = _dir_counts.get(key)
    if hit and now - hit[0] < max_age:
        return hit[1]
    count, _ = _scan(Path(image_dir), with_size=False)
    _dir_counts[key] = (now, count)
    return count


def images_size(image_dir=None, max_age=20.0):
    """Bytes of all pictures in an image folder; stats every file, so cached longer than the count."""
    now = time.monotonic()
    if image_dir is None and _cache["size"] is not None and now - _cache["size_at"] < max_age:
        return _cache["size"]
    _, size = _scan(Path(image_dir or IMAGE_DIR), with_size=True)
    if image_dir is None:
        _cache.update(size=size, size_at=now)
    return size


def remove_cut_off_files(since, image_dir=None):
    """Remove pictures written at or after `since` (epoch s) that do not end with the JPEG end marker, and hidden temporary
    files rsync leaves behind when it is stopped. Returns the removed paths."""
    removed = []
    for sub in _image_subdirs(Path(image_dir or IMAGE_DIR)):
        try:
            entries = list(os.scandir(sub))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.name.startswith("."):
                    os.remove(entry.path)          # rsync's temporary file (.<name>.<random>)
                    removed.append(entry.path)
                    continue
                if not entry.name.endswith(".jpg"):
                    continue
                st = entry.stat()
                if st.st_mtime < since:
                    continue
                ok = False
                if st.st_size >= 2:
                    with open(entry.path, "rb") as f:
                        f.seek(-2, os.SEEK_END)
                        ok = f.read(2) == JPEG_END
                if not ok:
                    os.remove(entry.path)
                    removed.append(entry.path)
            except OSError:
                pass
    return removed


# ---- USB drives and the SMB share ----

def _unescape_mount(s):
    return s.replace("\\040", " ").replace("\\011", "\t").replace("\\012", "\n").replace("\\134", "\\")


def mounted_drives(mounts_path=None):
    """USB drives SMOS has mounted: [{mount, device, fstype, label, free_bytes, writable}]."""
    drives = []
    try:
        lines = Path(mounts_path or MOUNTS_PATH).read_text().splitlines()
    except OSError:
        return drives
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mount, fstype = _unescape_mount(parts[0]), _unescape_mount(parts[1]), parts[2]
        if not mount.startswith(MOUNT_ROOTS) or fstype in ("autofs", "tmpfs"):
            continue
        if os.path.basename(device).startswith(BUILTIN_SD_PREFIX):
            continue                               # the built-in SD card slot (Pi boot card, smate-lk's SMOS card): not a stick to eject
        try:
            free = shutil.disk_usage(mount).free
        except OSError:
            continue
        if any(d["device"] == device for d in drives):
            continue                               # the same drive mounted twice: offer it once
        drives.append({"mount": mount, "device": device, "fstype": fstype, "label": os.path.basename(mount.rstrip("/")),
                       "free_bytes": free, "writable": os.access(mount, os.W_OK)})
    return drives


def image_folder_in(root):
    """The image folder inside a drive or share (one of SOURCE_FOLDERS, or the root itself), or None."""
    root = Path(root)
    for cand in [root / f for f in SOURCE_FOLDERS] + [root]:
        if _image_subdirs(cand):
            return cand
    return None


def _is_own_image_dir(path):
    try:
        return Path(path).resolve() == IMAGE_DIR.resolve()
    except OSError:
        return False


def find_sources(force=False, mounts_path=None, max_age=30.0):
    """Folders on this device with object images to copy from: [{path, kind, label, count}], best first."""
    now = time.monotonic()
    if not force and _sources_cache["value"] is not None and now - _sources_cache["at"] < max_age:
        return _sources_cache["value"]
    roots = [(Path(d["mount"]), "usb", f"USB drive {d['label']} ({d['fstype']})") for d in mounted_drives(mounts_path)]
    roots.append((SMB_PICTURES, "smb", 'SMB share "Pictures"'))
    sources = []
    for root, kind, label in roots:
        folder = image_folder_in(root) if root.is_dir() else None
        if folder is None or _is_own_image_dir(folder):
            continue
        count = present_images(folder, max_age=0)
        if count:
            sources.append({"path": str(folder), "kind": kind, "label": label, "count": count})
    sources.sort(key=lambda s: -s["count"])
    _sources_cache.update(at=now, value=sources)
    return sources


def fs_type_of(path, mounts_path=None):
    """Filesystem type of the mount a path lies on (longest mount point that contains it), or ''."""
    try:
        lines = Path(mounts_path or MOUNTS_PATH).read_text().splitlines()
        real = os.path.realpath(path)
    except OSError:
        return ""
    best, fstype = "", ""
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        mount = _unescape_mount(parts[1])
        prefix = mount.rstrip("/") + "/"
        if (real == mount or real.startswith(prefix) or mount == "/") and len(mount) > len(best):
            best, fstype = mount, parts[2]
    return fstype


def check_target_folder(path, mounts_path=None):
    """Why a folder cannot take the copy ('' if it can): it must exist, be writable, not be FAT32, not be this device's own."""
    p = Path(path) if path else None
    if p is None or not p.is_dir():
        return "the folder does not exist"
    if not os.access(p, os.W_OK):
        return "the folder is not writable"
    if fs_type_of(p, mounts_path) in FAT_TYPES:
        return ("it is on FAT32, which holds too few files per folder (about 88,000 entries are needed, FAT32 has 65,536). "
                "Use exFAT, NTFS or ext4.")
    try:
        if Path(p).resolve() == IMAGE_DIR.resolve() or IMAGE_DIR.resolve() in Path(p).resolve().parents \
                or Path(p).resolve() in IMAGE_DIR.resolve().parents:
            return "it is this device's own image folder or contains it"
    except OSError:
        pass
    return ""


def find_targets(mounts_path=None):
    """Where to copy this device's pictures to (2026-12-06, Axel: also the SMB share "Pictures", reachable from outside, or any
    folder): USB drives, then the SMB share. [{path, kind, label, fstype, free_bytes, ok, reason, count}]; the copy goes into
    <path>/PiFinder_catalog_images."""
    targets = []
    for s in find_sticks(mounts_path):
        targets.append({"path": s["mount"], "kind": "usb", "label": f"USB drive {s['label']} ({s['fstype']})", "fstype": s["fstype"],
                        "free_bytes": s["free_bytes"], "ok": s["ok"], "reason": s["reason"], "count": s["count"]})
    reason = check_target_folder(SMB_PICTURES, mounts_path)
    free = shutil.disk_usage(SMB_PICTURES).free if SMB_PICTURES.is_dir() else 0
    target = SMB_PICTURES / EXPORT_FOLDER
    targets.append({"path": str(SMB_PICTURES), "kind": "smb", "label": 'SMB share "Pictures"', "fstype": fs_type_of(SMB_PICTURES, mounts_path),
                    "free_bytes": free, "ok": not reason, "reason": reason,
                    "count": present_images(target, max_age=0) if target.is_dir() else 0})
    return targets


def find_sticks(mounts_path=None):
    """USB drives to copy to: [{mount, label, fstype, free_bytes, ok, reason, count}]."""
    sticks = []
    for d in mounted_drives(mounts_path):
        reason = ""
        if d["fstype"] in FAT_TYPES:
            reason = ("FAT32 holds too few files per folder (about 88,000 entries are needed, FAT32 has 65,536). "
                      "Format the stick as exFAT.")
        elif not d["writable"]:
            reason = "not writable"
        target = Path(d["mount"]) / EXPORT_FOLDER
        sticks.append({"mount": d["mount"], "label": d["label"], "fstype": d["fstype"], "free_bytes": d["free_bytes"],
                       "ok": not reason, "reason": reason, "count": present_images(target, max_age=0) if target.is_dir() else 0})
    return sticks


# ---- the unit ----

def _systemctl(*args, run=subprocess.run):
    return run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=20)


def unit_active(run=subprocess.run):
    try:
        return _systemctl("is-active", UNIT, run=run).stdout.strip() in ("active", "activating", "deactivating")
    except Exception:
        return False


def _last_result():
    """RC of the last finished run from the log (the wrapper appends RC=<n>), or None."""
    try:
        with open(LOG_PATH, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 4000))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for line in reversed(tail.splitlines()):
        if line.startswith("RC="):
            try:
                return int(line[3:].strip())
            except ValueError:
                return None
    return None


def estimate_total_bytes(total, present, size):
    """Estimated bytes of the whole set: from the pictures on disk once there are enough of them, else from EST_BYTES_PER_IMAGE."""
    if not total:
        return 0
    per = size / present if present >= EST_MIN_SAMPLE and size > 0 else EST_BYTES_PER_IMAGE
    return int(per * total)


def needed_free_bytes(total, present, size):
    """Free space a (re)start needs: what the rest of the download is estimated to take, plus the reserve."""
    remaining = max(0, estimate_total_bytes(total, present, size) - size)
    return remaining + FREE_RESERVE_BYTES


def _log_has_result_since(started_at):
    """Whether the log was written after the run started (an RC line from an older run must not count for this one)."""
    try:
        return started_at is None or LOG_PATH.stat().st_mtime >= started_at
    except OSError:
        return False


def server_reachable(timeout=8.0, opener=urllib.request.urlopen):
    """Whether PiFinder's image server answers at all (any HTTP answer counts; the folder itself answers 403)."""
    try:
        opener(urllib.request.Request(IMAGE_HOST_URL, method="HEAD"), timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True
    except Exception:
        return False


def _cleanup_dir(state):
    """The folder the last run wrote into: the stick's folder for an export, else this device's image folder."""
    return Path(state["target"]) if state.get("job") == "export" and state.get("target") else IMAGE_DIR


def _progress(state, present):
    """(count, goal) of the current job: pictures on the stick against this device's for an export, else on this device."""
    if state.get("job") == "export" and state.get("target"):
        return present_images(state["target"]), present
    if state.get("job") == "import":
        return present, max(present, state.get("source_count") or 0)
    return present, total_images() or 0


def status(run=subprocess.run, scan=False):
    state = _load_state()
    running = unit_active(run=run)
    total = total_images()
    present = present_images()
    now = time.time()
    if not running and state.get("phase") == "running":
        # The run ended on its own (finished, or failed): settle the state once.
        rc = _last_result() if _log_has_result_since(state.get("started_at")) else None
        # No RC line: the run was killed together with its wrapper (crash, power loss, kill), not finished by the tool.
        state["phase"] = "finished" if rc is not None else "interrupted"
        state["finished_at"] = now
        state["rc"] = rc
        if state.get("started_at"):
            state["cut_off_removed"] = len(remove_cut_off_files(state["started_at"] - CUT_OFF_LOOKBACK_SEC, _cleanup_dir(state)))
        _save_state(state)
        _rate_samples.clear()
        present = present_images(max_age=0)
    count, goal = _progress(state, present)
    eta = None
    if running:
        _rate_samples.append((now, count))
        del _rate_samples[:-60]
        if len(_rate_samples) >= 2 and goal:
            (t0, c0), (t1, c1) = _rate_samples[max(0, len(_rate_samples) - 20)], _rate_samples[-1]
            if t1 > t0 and c1 > c0:
                eta = int(max(0, goal - c1) / ((c1 - c0) / (t1 - t0)))
    usage = shutil.disk_usage(HOME)
    size = images_size()
    job = state.get("job", "download")
    out = {
        "available": PF_PYTHON.exists() and total is not None,
        "total": total,
        "present": present,
        "bytes": size,
        "est_total_bytes": estimate_total_bytes(total, present, size),
        "free_bytes": usage.free,
        "needed_free_bytes": needed_free_bytes(total, present, size),
        "running": running,
        "phase": "running" if running else state.get("phase", "never"),
        "job": job,
        "job_label": state.get("label") or JOB_LABELS.get(job, job),
        "source": state.get("source"),
        "target": state.get("target"),
        "job_count": count,
        "job_goal": goal,
        "rc": state.get("rc"),
        "eta_sec": eta,
        "dont_ask": bool(state.get("dont_ask")),
        "error": state.get("error"),
    }
    if scan:
        out["sources"] = find_sources()
        out["sticks"] = find_targets()
    return out


def _start_unit(job, cmd, extra, run):
    state = _load_state()
    # A run that ended without our stop (crash, power loss) may have left cut-off or temporary files behind.
    if state.get("started_at"):
        remove_cut_off_files(state["started_at"] - CUT_OFF_LOOKBACK_SEC, _cleanup_dir(state))
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Taken before the start: a job that ends at once (nothing missing) writes its RC before systemd-run even returns, and
    # status() only takes an RC written after started_at (found by the offline test with a real rsync).
    started_at = time.time() - 1
    wrapped = f"echo '=== {job} {time.strftime('%Y-%m-%d %H:%M:%S')}' >>{LOG_PATH}; {cmd} </dev/null >>{LOG_PATH} 2>&1; echo RC=$? >>{LOG_PATH}"
    try:
        res = run(["systemd-run", "--user", "--collect", f"--unit={UNIT}", f"--description=PiFinder object images ({job})",
                   "bash", "-c", wrapped], capture_output=True, text=True, timeout=30)
    except Exception as e:
        return {"success": False, "error": f"Could not start: {e}"}
    if res.returncode != 0:
        return {"success": False, "error": f"Could not start: {(res.stderr or res.stdout).strip()}"}
    state = {k: v for k, v in state.items() if k in ("dont_ask",)}
    state.update(phase="running", job=job, started_at=started_at, rc=None, error=None, **extra)
    _save_state(state)
    _rate_samples.clear()
    _cache["count_at"] = 0.0
    return {"success": True}


def _busy(job, run):
    """None if a new job may start, else the answer to give (the same job again is fine, another one is refused)."""
    if not unit_active(run=run):
        return None
    current = _load_state().get("job", "download")
    if current == job:
        return {"success": True, "already_running": True}
    return {"success": False, "error": f"Another copy is running ({JOB_LABELS.get(current, current)}). Pause it first."}


def _check_local_space(present):
    free = shutil.disk_usage(HOME).free
    need = needed_free_bytes(total_images(), present, images_size(max_age=0))
    if free < need:
        return (f"Only {free / 1024 ** 3:.1f} GB free in {HOME}; the rest of the images needs about {need / 1024 ** 3:.0f} GB "
                f"(including {FREE_RESERVE_BYTES / 1024 ** 3:.0f} GB kept free).")
    return None


def start(run=subprocess.run, reachable=server_reachable):
    """Start (or resume) the download from PiFinder's image server. Returns {success, error?}."""
    busy = _busy("download", run)
    if busy:
        return busy
    if not PF_PYTHON.exists():
        return {"success": False, "error": f"PiFinder's Python environment is missing ({PF_PYTHON}). Install PiFinder first."}
    if total_images() is None:
        return {"success": False, "error": f"PiFinder's object database is missing ({PF_OBJECTS_DB})."}
    err = _check_local_space(present_images(max_age=0))
    if err:
        return {"success": False, "error": err}
    if not reachable():
        return {"success": False, "error": "PiFinder's image server cannot be reached. Check this device's internet connection."}
    # PiFinder's own download functions, with the catalogs the server has no pictures for left out (see SKIP_PREFIXES).
    script = ("from PiFinder import get_images as g, cat_images\n"
              "cat_images.create_catalog_image_dirs()\n"
              f"skip = {SKIP_PREFIXES!r}\n"
              "names = [n for n in g.check_missing_images() if not n.startswith(skip)]\n"
              "print(f'{len(names)} objects to fetch; skipped: {skip} (the image server has no pictures for them)', flush=True)\n"
              "if names:\n    g.download_images_concurrent(names, max_workers=10)\n")
    cmd = f"cd {shlex.quote(str(PF_PYTHON_DIR))} && {shlex.quote(str(PF_PYTHON))} -c {shlex.quote(script)}"
    return _start_unit("download", cmd, {"label": "internet"}, run)


def start_import(path, run=subprocess.run):
    """Copy the pictures that are missing here from a folder on this device (USB drive, SMB share, any folder)."""
    busy = _busy("import", run)
    if busy:
        return busy
    if total_images() is None:
        return {"success": False, "error": f"PiFinder's object database is missing ({PF_OBJECTS_DB})."}
    if not path or not Path(path).is_dir():
        return {"success": False, "error": f"Folder not found: {path}"}
    folder = image_folder_in(path)
    if folder is None:
        return {"success": False, "error": f"No object images in {path}: expected the folders 0 to 9 with *_POSS.jpg files "
                                           f"(for example {EXPORT_FOLDER}/0/M31_POSS.jpg)."}
    if _is_own_image_dir(folder):
        return {"success": False, "error": "That is this device's own image folder."}
    count = present_images(folder, max_age=0)
    if not count:
        return {"success": False, "error": f"No *_POSS.jpg pictures in {folder}."}
    err = _check_local_space(present_images(max_age=0))
    if err:
        return {"success": False, "error": err}
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    # -r without -t: copied pictures get the time of the copy, so the cut-off check after a stop covers them.
    subdirs = " ".join(shlex.quote(str(d)) for d in _image_subdirs(folder))
    cmd = f"rsync -r --ignore-existing --exclude='.*' {subdirs} {shlex.quote(str(IMAGE_DIR))}/"
    label = next((s["label"] for s in find_sources(force=True) if s["path"] == str(folder)), str(folder))
    return _start_unit("import", cmd, {"source": str(folder), "source_count": count, "label": label}, run)


def start_export(path, run=subprocess.run, mounts_path=None):
    """Copy this device's pictures into <path>/PiFinder_catalog_images - a USB drive's mount point, the SMB share "Pictures" or
    any other folder; only what is missing there."""
    busy = _busy("export", run)
    if busy:
        return busy
    known = next((x for x in find_targets(mounts_path) if x["path"] == path), None)
    label = known["label"] if known else str(path)
    reason = known["reason"] if known else check_target_folder(path, mounts_path)
    if reason:
        return {"success": False, "error": f"{label}: {reason}"}
    present = present_images(max_age=0)
    if not present:
        return {"success": False, "error": "There are no object images on this device yet."}
    target = Path(path) / EXPORT_FOLDER
    already = present_images(target, max_age=0) if target.is_dir() else 0
    free = shutil.disk_usage(path).free
    size = images_size(max_age=0)
    need = int(size * max(0, present - already) / present) + STICK_RESERVE_BYTES
    if os.stat(path).st_dev == os.stat(HOME).st_dev:
        need += FREE_RESERVE_BYTES             # the same disk as this device's own data: keep the system's reserve too
    if free < need:
        return {"success": False, "error": f"{label} has {free / 1024 ** 3:.1f} GB free; the copy needs about {need / 1024 ** 3:.1f} GB."}
    try:
        target.mkdir(exist_ok=True)
    except OSError as e:
        return {"success": False, "error": f"Cannot write to {label}: {e}"}
    cmd = (f"rsync -r --ignore-existing --exclude='.*' {shlex.quote(str(IMAGE_DIR))}/ {shlex.quote(str(target))}/ && sync")
    return _start_unit("export", cmd, {"target": str(target), "mount": str(path), "label": label}, run)


def stop(run=subprocess.run):
    """Pause: stop the unit and remove pictures it may have cut off (and rsync's temporary files)."""
    state = _load_state()
    try:
        _systemctl("stop", UNIT, run=run)
    except Exception as e:
        return {"success": False, "error": f"Could not stop: {e}"}
    removed = remove_cut_off_files(state.get("started_at", time.time()) - CUT_OFF_LOOKBACK_SEC, _cleanup_dir(state))
    state.update(phase="paused", rc=None, cut_off_removed=len(removed))
    _save_state(state)
    _rate_samples.clear()
    _cache["count_at"] = 0.0
    return {"success": True, "cut_off_removed": len(removed)}


def eject(mount, run=subprocess.run, mounts_path=None):
    """Unmount a USB drive and power it off so it can be pulled (udisksctl, as the desktop's own Eject does)."""
    drive = next((d for d in mounted_drives(mounts_path) if d["mount"] == mount), None)
    if drive is None:
        return {"success": False, "error": f"No USB drive mounted at {mount}."}
    state = _load_state()
    if unit_active(run=run) and state.get("job") == "export" and state.get("mount") == mount:
        return {"success": False, "error": "The copy to this stick is still running. Pause it first."}
    try:
        run(["sync"], capture_output=True, text=True, timeout=120)
        res = run(["udisksctl", "unmount", "--no-user-interaction", "-b", drive["device"]], capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            return {"success": False, "error": f"Could not unmount {drive['label']}: {(res.stderr or res.stdout).strip()}"}
        parent = run(["lsblk", "-no", "PKNAME", drive["device"]], capture_output=True, text=True, timeout=10).stdout.strip()
        disk = f"/dev/{parent}" if parent else drive["device"]
        res = run(["udisksctl", "power-off", "--no-user-interaction", "-b", disk], capture_output=True, text=True, timeout=60)
    except Exception as e:
        return {"success": False, "error": f"Could not eject {drive['label']}: {e}"}
    _sources_cache["value"] = None
    if res.returncode != 0:
        return {"success": True, "warning": f"{drive['label']} is unmounted and can be pulled; powering it off did not work "
                                            f"({(res.stderr or res.stdout).strip()})."}
    return {"success": True}


def set_dont_ask(value=True):
    state = _load_state()
    state["dont_ask"] = bool(value)
    _save_state(state)
    return {"success": True, "dont_ask": bool(value)}
