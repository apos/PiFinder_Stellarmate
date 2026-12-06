"""PiFinder's object images (sky-survey pictures shown in the object details, SQUARE key).

PiFinder looks for them in ~/PiFinder_data/catalog_images/<last digit>/<name>_POSS.jpg (and _SDSS.jpg) and shows "No Image" when
the file is missing (PiFinder cat_images.py). PiFinder's prebuilt SD image ships them; a PFSM install builds PiFinder itself, so
they are missing until PiFinder's own downloader (python -m PiFinder.get_images) has run.

This module lets the Control Center run that downloader in the background and report its progress:
- the downloader runs as a transient user unit (systemd-run --user), so it keeps running when the browser or the Control Center
  closes, and a Pause is a plain stop of that unit; Resume starts it again and PiFinder's script fetches only what is missing;
- before a start the free space is checked against what the rest of the download is estimated to take (the whole set is about
  31 GB, not the 5 GB PiFinder's docs give, see EST_BYTES_PER_IMAGE);
- progress is counted from the files on disk (one POSS picture per image name), not parsed from the script's output;
- PiFinder's script writes each picture in one go, but a stop during a write can leave a cut-off file that the script would then
  treat as present. After every stop, and before every start, pictures written since the run began are checked for the JPEG end
  marker and removed when it is missing.
"""

import json
import os
import shutil
import sqlite3
import subprocess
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
# Size of one object's pictures (POSS + SDSS). PiFinder's docs say "about 5 GB" for the set, but that dates from ~13,000 images;
# measured 2026-12-06 on stellarmate-vm: 372,853,685 bytes for the first 1,766 objects, about 211 KB each, so about 31 GB for
# 146,602. Once enough pictures are on disk the estimate uses their own average instead.
EST_BYTES_PER_IMAGE = 215_000
EST_MIN_SAMPLE = 200
# Kept free for the system on top of what the rest of the download still needs.
FREE_RESERVE_BYTES = 2 * 1024 ** 3
JPEG_END = b"\xff\xd9"
# Writes still in flight when a run stops are at most a few seconds old; the check looks a bit further back to be safe.
CUT_OFF_LOOKBACK_SEC = 120

_cache = {"count_at": 0.0, "count": None, "size_at": 0.0, "size": None, "total": None}
_rate_samples = []   # (time, present) while a run is active, for the remaining-time estimate


def _load_state():
    try:
        return json.loads(STATE_PATH.read_text())
    except Exception:
        return {}


def _save_state(state):
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    os.replace(tmp, STATE_PATH)


def total_images(db_path=None):
    """How many image names PiFinder's object database knows (the same query get_images.py uses), or None without a database."""
    if _cache["total"] is not None and db_path is None:
        return _cache["total"]
    path = Path(db_path or PF_OBJECTS_DB)
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            n = conn.execute("SELECT COUNT(DISTINCT image_name) FROM object_images WHERE image_name != ''").fetchone()[0]
        finally:
            conn.close()
    except Exception:
        return None
    if db_path is None:
        _cache["total"] = n
    return n


def _scan(image_dir, with_size):
    count, size = 0, 0
    if not image_dir.is_dir():
        return 0, 0
    for sub in image_dir.iterdir():
        if not sub.is_dir():
            continue
        with os.scandir(sub) as it:
            for entry in it:
                if entry.name.endswith("_POSS.jpg"):
                    count += 1
                if with_size and entry.name.endswith(".jpg"):
                    try:
                        size += entry.stat().st_size
                    except OSError:
                        pass
    return count, size


def present_images(image_dir=None, max_age=2.0):
    """How many POSS pictures are on disk (PiFinder counts an object as present by its POSS picture). Cached for max_age s."""
    now = time.monotonic()
    if image_dir is None and _cache["count"] is not None and now - _cache["count_at"] < max_age:
        return _cache["count"]
    count, _ = _scan(Path(image_dir or IMAGE_DIR), with_size=False)
    if image_dir is None:
        _cache.update(count=count, count_at=now)
    return count


def images_size(image_dir=None, max_age=20.0):
    """Bytes of all pictures on disk; stats every file, so cached longer than the count."""
    now = time.monotonic()
    if image_dir is None and _cache["size"] is not None and now - _cache["size_at"] < max_age:
        return _cache["size"]
    _, size = _scan(Path(image_dir or IMAGE_DIR), with_size=True)
    if image_dir is None:
        _cache.update(size=size, size_at=now)
    return size


def remove_cut_off_files(since, image_dir=None):
    """Remove pictures written at or after `since` (epoch s) that do not end with the JPEG end marker. Returns their paths."""
    removed = []
    root = Path(image_dir or IMAGE_DIR)
    if not root.is_dir():
        return removed
    for sub in root.iterdir():
        if not sub.is_dir():
            continue
        with os.scandir(sub) as it:
            for entry in it:
                if not entry.name.endswith(".jpg"):
                    continue
                try:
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


def status(run=subprocess.run):
    state = _load_state()
    running = unit_active(run=run)
    total = total_images()
    present = present_images()
    now = time.time()
    if running:
        _rate_samples.append((now, present))
        del _rate_samples[:-60]
    elif state.get("phase") == "running":
        # The run ended on its own (finished, or failed): settle the state once.
        rc = _last_result() if _log_has_result_since(state.get("started_at")) else None
        # No RC line: the run was killed together with its wrapper (crash, power loss, kill), not finished by the script.
        state["phase"] = "finished" if rc is not None else "interrupted"
        state["finished_at"] = now
        state["rc"] = rc
        if state.get("started_at"):
            state["cut_off_removed"] = len(remove_cut_off_files(state["started_at"] - CUT_OFF_LOOKBACK_SEC))
        _save_state(state)
        _rate_samples.clear()
        present = present_images(max_age=0)
    eta = None
    if running and len(_rate_samples) >= 2 and total:
        (t0, c0), (t1, c1) = _rate_samples[max(0, len(_rate_samples) - 20)], _rate_samples[-1]
        if t1 > t0 and c1 > c0:
            eta = int((total - c1) / ((c1 - c0) / (t1 - t0)))
    usage = shutil.disk_usage(HOME)
    size = images_size()
    return {
        "available": PF_PYTHON.exists() and total is not None,
        "total": total,
        "present": present,
        "bytes": size,
        "est_total_bytes": estimate_total_bytes(total, present, size),
        "free_bytes": usage.free,
        "needed_free_bytes": needed_free_bytes(total, present, size),
        "running": running,
        "phase": "running" if running else state.get("phase", "never"),
        "rc": state.get("rc"),
        "eta_sec": eta,
        "dont_ask": bool(state.get("dont_ask")),
        "error": state.get("error"),
    }


def start(run=subprocess.run, reachable=server_reachable):
    """Start (or resume) the download. Returns {success, error?}."""
    if unit_active(run=run):
        return {"success": True, "already_running": True}
    if not PF_PYTHON.exists():
        return {"success": False, "error": f"PiFinder's Python environment is missing ({PF_PYTHON}). Install PiFinder first."}
    if total_images() is None:
        return {"success": False, "error": f"PiFinder's object database is missing ({PF_OBJECTS_DB})."}
    free = shutil.disk_usage(HOME).free
    need = needed_free_bytes(total_images(), present_images(max_age=0), images_size(max_age=0))
    if free < need:
        return {"success": False, "error": f"Only {free / 1024 ** 3:.1f} GB free in {HOME}; the rest of the images needs about "
                                           f"{need / 1024 ** 3:.0f} GB (including {FREE_RESERVE_BYTES / 1024 ** 3:.0f} GB kept free)."}
    if not reachable():
        return {"success": False, "error": "PiFinder's image server cannot be reached. Check this device's internet connection."}
    state = _load_state()
    # A run that ended without our stop (crash, power loss) may have left cut-off files behind.
    if state.get("started_at"):
        remove_cut_off_files(state["started_at"] - CUT_OFF_LOOKBACK_SEC)
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    cmd = (f"cd {PF_PYTHON_DIR} && {PF_PYTHON} -m PiFinder.get_images </dev/null >>{LOG_PATH} 2>&1; "
           f"echo RC=$? >>{LOG_PATH}")
    try:
        res = run(["systemd-run", "--user", "--collect", f"--unit={UNIT}", "--description=PiFinder object images download",
                   "bash", "-c", cmd], capture_output=True, text=True, timeout=30)
    except Exception as e:
        return {"success": False, "error": f"Could not start the download: {e}"}
    if res.returncode != 0:
        return {"success": False, "error": f"Could not start the download: {(res.stderr or res.stdout).strip()}"}
    state.update(phase="running", started_at=time.time(), rc=None, error=None)
    _save_state(state)
    _rate_samples.clear()
    return {"success": True}


def stop(run=subprocess.run):
    """Pause: stop the download unit and remove pictures it may have cut off."""
    state = _load_state()
    try:
        _systemctl("stop", UNIT, run=run)
    except Exception as e:
        return {"success": False, "error": f"Could not stop the download: {e}"}
    removed = remove_cut_off_files(state.get("started_at", time.time()) - CUT_OFF_LOOKBACK_SEC)
    state.update(phase="paused", rc=None, cut_off_removed=len(removed))
    _save_state(state)
    _rate_samples.clear()
    _cache["count_at"] = 0.0
    return {"success": True, "cut_off_removed": len(removed)}


def set_dont_ask(value=True):
    state = _load_state()
    state["dont_ask"] = bool(value)
    _save_state(state)
    return {"success": True, "dont_ask": bool(value)}
