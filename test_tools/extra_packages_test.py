#!/usr/bin/env python3
"""Offline test of the extra package list (agreed 2026-12-06): bin/package.list @includes
~/.config/pifinder_stellarmate/package.list.local, a symlink the Control Center sets to the user's own file.

Everything runs in a temporary home folder; no pacman, no root. Checks:
  1. bin/package.list: the @include line is the first non-comment line; only the packages PFSM needs
  2. shell (bin/functions.sh, pfsm_extra_packages): repo packages plus the linked list; comments after a name;
     a nested @include is ignored; missing link, broken link and the old ~/bin/package.list are reported on stderr
  3. gui_installer/extra_packages.py: states none / ok / empty / missing; packages not in the package databases;
     link refuses bad files and never overwrites a regular file; unlink removes only the link; browse lists folders
  4. the Control Center serves the routes, and the page has the row, the install hint and the restore-card line
    python3 test_tools/extra_packages_test.py
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "gui_installer"))
import extra_packages as ep  # noqa: E402

failed = 0


def ok(cond, msg):
    global failed
    print(("ok:   " if cond else "FAIL: ") + msg)
    if not cond:
        failed += 1


REQUIRED = ["dosfstools", "rclone", "tree", "github-cli", "python-numpy", "python-pillow", "uv"]

# 1. the repo list
lines = [ln.strip() for ln in (REPO / "bin" / "package.list").read_text().splitlines()]
first = next(ln for ln in lines if ln and not ln.startswith("#"))
ok(first == "@include ~/.config/pifinder_stellarmate/package.list.local", "package.list: @include is the first entry")
parsed = ep.parse(REPO / "bin" / "package.list")
ok(parsed["packages"] == REQUIRED, f"package.list: only what PFSM needs ({parsed['packages']})")
ok(not parsed["invalid"], "package.list: no invalid lines")


def shell(home, where=""):
    script = (f'source "{REPO}/bin/functions.sh"; pifinder_home="{home}"; '
              f'pfsm_extra_packages "{REPO}/bin/package.list" "{where}"')
    r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    return r.stdout.split(), r.stderr


with tempfile.TemporaryDirectory() as tmp:
    home = Path(tmp) / "home"
    (home / "PiFinder_Stellarmate").mkdir(parents=True)
    cfg = home / ".config" / "pifinder_stellarmate"
    own = home / "basic-memory" / "pifinder-stellarmate"
    own.mkdir(parents=True)
    mine = own / "package.list.local"
    mine.write_text("# my tools\nvim   # editor\n\ntmux\n@include /etc/hostname\nhtop\nvim\n")

    # 2. shell
    out, err = shell(home)
    ok(out == REQUIRED, "shell, no link: only the repo packages")
    ok("No extra package list" in err, "shell, no link: says so on stderr")
    cfg.mkdir(parents=True)
    (cfg / "package.list.local").symlink_to(mine)
    out, err = shell(home, "vm")
    ok(out == ["vim", "tmux", "htop"] + REQUIRED + ["spice-vdagent"],
       f"shell, linked: own list first (duplicates dropped), then the repo packages, spice-vdagent in a VM ({out})")
    ok("hostname" not in " ".join(out) and "nested @include" in err, "shell: nested @include ignored and reported")
    ok("package(s)" in err and "->" in err, "shell, linked: logs the link and its target")
    mine.rename(own / "moved.list")
    out, err = shell(home)
    ok(out == REQUIRED and "not found" in err, "shell, broken link: repo packages, warning")
    (own / "moved.list").rename(mine)
    (home / "bin").mkdir()
    (home / "bin" / "package.list").write_text("dosfstools\nvim\nwireguard-tools\n")
    out, err = shell(home)
    ok("wireguard-tools" not in out and "no longer read" in err, "shell: old ~/bin/package.list not read, reported")

    # 3. module
    ep.HOME = str(home)
    ep.LINK = str(cfg / "package.list.local")
    ep.OLD_LIST = str(home / "bin" / "package.list")
    ep.known_packages = lambda: frozenset(REQUIRED + ["vim", "tmux", "wireguard-tools"])
    st = ep.status(check=True)
    ok(st["state"] == "ok" and st["packages"] == ["vim", "tmux", "htop"], f"status ok: packages without duplicates ({st['packages']})")
    ok(st["unknown"] == ["htop"], "status: marks packages not in the package databases")
    ok(st["nested_includes"] and st["required"] == REQUIRED, "status: nested include flagged, required packages listed")
    ok(st["old_list"] is None, "status: old list only offered while no link is set")
    r = ep.unlink()
    ok(r["success"] and r["state"] == "none" and mine.exists(), "unlink: link gone, own file kept")
    ok(r["old_list"] and r["old_list"]["packages"] == ["dosfstools", "vim", "wireguard-tools"], "status none: offers the old ~/bin/package.list")
    bad = own / "bad.list"
    bad.write_text("vim\nsudo rm -rf /\n")
    r = ep.link(str(bad))
    ok(not r["success"] and "not package names" in r["error"], "link refuses a file with non-package lines")
    r = ep.link(str(REPO / "bin" / "package.list"))
    ok(not r["success"] and "ships itself" in r["error"], "link refuses the repo list")
    r = ep.link(str(own))
    ok(not r["success"] and "not a file" in r["error"], "link refuses a folder")
    big = own / "big.list"
    big.write_text("vim\n" * 20000)
    r = ep.link(str(big))
    ok(not r["success"] and "64 KB" in r["error"], "link refuses a large file")
    r = ep.link(str(home / "bin" / "package.list"))
    ok(r["success"] and os.readlink(ep.LINK) == str(home / "bin" / "package.list"), "link: take over the old list")
    r = ep.link(str(mine))
    ok(r["success"] and os.readlink(ep.LINK) == str(mine) and r["state"] == "ok", "link: replaces an earlier link")
    empty = own / "empty.list"
    empty.write_text("# nothing yet\n")
    ep.link(str(empty))
    st = ep.status()
    ok(st["state"] == "empty", "status empty: file without packages")
    ok(st["old_list"] and st["old_list"]["path"] == ep.OLD_LIST, "status empty (the setup's default): still offers the old list")
    ep.link(str(mine))
    mine.rename(own / "moved.list")
    ok(ep.status()["state"] == "missing", "status missing: link points to nothing")
    (own / "moved.list").rename(mine)
    ep.unlink()
    Path(ep.LINK).write_text("vim\n")
    r = ep.link(str(mine))
    ok(not r["success"] and "regular file" in r["error"] and Path(ep.LINK).read_text() == "vim\n", "link never overwrites a regular file")
    r = ep.unlink()
    ok(not r["success"] and Path(ep.LINK).exists(), "unlink never removes a regular file")
    ok(ep.status()["state"] == "ok" and not ep.status()["is_symlink"], "status: a regular file there counts as the list")
    Path(ep.LINK).unlink()
    b = ep.browse(str(own))
    names = [f["name"] for f in b["files"]]
    ok(b["success"] and "package.list.local" in names and b["parent"] == str(own.parent), "browse lists files and the parent")
    ok(next(f for f in b["files"] if f["name"] == "package.list.local")["packages"] == 3, "browse counts the packages of a list")
    (own / ".hidden").write_text("x")
    ok(".hidden" not in [f["name"] for f in ep.browse(str(own))["files"]], "browse hides dot files")
    ok(not ep.browse(str(mine))["success"], "browse refuses a file as folder")

# 4. routes and page
server = (REPO / "gui_installer" / "server.py").read_text()
for route in ("/api/extra_packages_status", "/api/extra_packages_browse", "/api/extra_packages_link", "/api/extra_packages_unlink"):
    ok(route in server, f"server serves {route}")
page = (REPO / "gui_installer" / "status_page.html").read_text()
ok('id="xp-row"' in page, "page: row Extra packages in Device, Data and Service")
ok('id="xp-install-hint"' in page, "page: hint in Install or Update")
ok("extraPackagesRestoreLine" in page, "page: line on the SMOS restore card")

print(f"\n{'FAILED' if failed else 'PASSED'}: {failed} failure(s)")
sys.exit(1 if failed else 0)
