#####################################
# Paths
#####################################
pifinder_home="/home/${SUDO_USER:-${USER}}"
pifinder_stellarmate_dir="${pifinder_home}/PiFinder_Stellarmate"
pifinder_stellarmate_bin="${pifinder_stellarmate_dir}/bin"
pifinder_dir="${pifinder_home}/PiFinder"
pifinder_data_dir="${pifinder_home}/PiFinder_data"
python_venv="${pifinder_dir}/python/.venv"
# KStars ships as a Flatpak on StellarMate OS (org.kde.kstars) - its config
# lives in the Flatpak app-data sandbox, not ~/.config. Verified live
# 2026-08-03: no native kstars package/binary on SMOS, kstarsrc only exists
# under this path after running KStars once.
kstarsrc_source="${pifinder_home}/.var/app/org.kde.kstars/config/kstarsrc"
kstarsrc_target="${pifinder_home}/.var/app/org.kde.kstars/config/kstarsrc"
indi_pifinder_dir="${pifinder_stellarmate_dir}/indi_pifinder"

#####################################
# pifinder.service scheduling priority
#####################################
# Nice=/CPUWeight= live directly in pi_config_files/pifinder.service - not
# duplicated as a variable here. Deliberately: nothing else needs to KNOW
# the actual number - the Control Center's own staleness check
# (_pifinder_service_settings_stale() in gui_installer/server.py) compares
# the unit's currently-*configured* value against the *actually-running*
# process's real priority, so it keeps working correctly no matter what
# that number is changed to in the future, without a second copy to keep
# in sync. Change the number in pi_config_files/pifinder.service itself if
# it ever needs tuning (found live 2026-08-03 investigating #139 - see that
# file's own comment for the underlying finding).



# The files need to be patched for Pi4
python_requirements="${pifinder_dir}/python/requirements.txt" # Pfad zur requirements.txt
python_requirements_additional="${pifinder_stellarmate_bin}/requirements_additional.txt" # Pfad zur requirements_additional.txt
main_py="${pifinder_dir}/python/PiFinder/main.py"
state_py="${pifinder_dir}/python/PiFinder/state.py"
camera_interface_py="${pifinder_dir}/python/PiFinder/camera_interface.py"
api_extensions_py="${pifinder_dir}/python/PiFinder/api_extensions.py"
pfsm_bridge_status_py="${pifinder_dir}/python/PiFinder/pfsm_bridge_status.py"
pfsm_test_image_py="${pifinder_dir}/python/PiFinder/pfsm_test_image.py"
pfsm_control_center_py="${pifinder_dir}/python/PiFinder/pfsm_control_center.py"
ui_base_py="${pifinder_dir}/python/PiFinder/ui/base.py"
integrator_py="${pifinder_dir}/python/PiFinder/integrator.py"
imu_pi_py="${pifinder_dir}/python/PiFinder/imu_pi.py"
imu_fake_py="${pifinder_dir}/python/PiFinder/imu_fake.py"
pos_server_py="${pifinder_dir}/python/PiFinder/pos_server.py"
positioning_py="${pifinder_dir}/python/PiFinder/types/positioning.py"
gps_py="${pifinder_dir}/python/PiFinder/gps_gpsd.py"
solver_py="${pifinder_dir}/python/PiFinder/solver.py"
init_py="${pifinder_dir}/python/PiFinder/tetra3/tetra3/__init__.py"
client_py="${pifinder_dir}/python/PiFinder/tetra3/tetra3/cedar_detect_client.py"
grpc_py="${pifinder_dir}/python/PiFinder/tetra3/tetra3/cedar_detect_pb2_grpc.py"
t3_dir="${pifinder_dir}/python/PiFinder/tetra3/tetra3"
ui_file="${pifinder_dir}/python/PiFinder/ui/marking_menus.py"
post_update_file="${pifinder_dir}/pifinder_post_update.sh"
camera_file="${pifinder_dir}/python/PiFinder/camera_pi.py"
menu_py="${pifinder_dir}/python/PiFinder/ui/menu_structure.py"
catalogs_py="${pifinder_dir}/python/PiFinder/catalogs.py"
tetra3_main_py="${pifinder_dir}/python/PiFinder/tetra3/tetra3/main.py"
status_py="${pifinder_dir}/python/PiFinder/ui/status.py"
align_py="${pifinder_dir}/python/PiFinder/ui/align.py"
object_details_py="${pifinder_dir}/python/PiFinder/ui/object_details.py"
sys_utils_py="${pifinder_dir}/python/PiFinder/sys_utils.py"
sys_utils_fake_py="${pifinder_dir}/python/PiFinder/sys_utils_fake.py"
software_py="${pifinder_dir}/python/PiFinder/ui/software.py"
index_tpl="${pifinder_dir}/python/views/index.tpl"
header_tpl="${pifinder_dir}/python/views/header.tpl"
config_default_json="${pifinder_dir}/default_config.json"
config_json="${pifinder_data_dir}/config.json"

# For Pi5
display_py="${pifinder_dir}/python/PiFinder/displays.py"
keyboard_py="${pifinder_dir}/python/PiFinder/keyboard_pi.py"

############################################################
# FUNCTIONS
#############################################################

# Function to insert lines after a matched line
insert_lines_after_search() {
  local file_path="$1"
  local search_pattern="$2"
  local lines_to_insert="$3"

  # Check whether the file exists
  if [ -f "${file_path}" ]; then
    # Insert the lines after the target line using sed
    sed -i "/${search_pattern}/a ${lines_to_insert}" "${file_path}"
    echo "Lines successfully inserted after '${search_pattern}' in '${file_path}'."
  else
    echo "File '${file_path}' not found."
    exit 1
  fi
}

############################################################
# Function to create the file and insert lines at the top
create_dir_file_and_insert_lines() {
  local dir_path="$1"
  local file_name="$2"
  local lines_to_insert="$3"

  # Create the directory if it doesn't exist
  mkdir -p "${dir_path}"

  # Create the file if it doesn't exist
  if [ ! -f "${dir_path}" ]; then
    touch "${dir_path}/${file_name}"
  fi

  # Insert the lines at the top of the file
  {
    echo -e "${lines_to_insert}"
    cat ""${dir_path}/${file_name}""
  } > temp_file && mv temp_file ""${dir_path}/${file_name}""

  echo "Lines successfully inserted at the top of '"${dir_path}/${file_name}"'."
}

############################################################
# Function to comment out a line
comment_out_line() {
  local file_path="$1"
  local line_to_comment="$2"
  local commented_line="# COMMENTED" # Hardcoded commented_line for debugging

  if [ -f "${file_path}" ]; then
    # Use sudo sed with simplified command and line_to_comment variable
    sed -i "s|^[[:space:]]*\"${line_to_comment}\"|${commented_line}|" "${file_path}"
    echo "Line successfully commented out in '${file_path}'."
  else
    echo "File '${file_path}' not found."
    exit 1
  fi
}


comment_out_line_awk() {
  local file_path="$1"
  local line_to_comment="$2"
  local commented_line="# COMMENTED " # Trailing space for better readability

  if [ -f "${file_path}" ]; then
    # Use awk to comment out the line, preserving indentation

    awk_command='
      BEGIN {line_to_find = ENVIRON["line_to_comment"]}  # Pass line_to_comment in as a variable
      {
        if ($0 ~ "^[[:space:]]*" line_to_find) {        # Look for the line, keeping indentation
          sub(/^[[:space:]]*/, "&" ENVIRON["commented_line"], $0) # Comment it out, keep indentation
        }
        print $0                                          # Print every line (changed or not)
      }
    '
    export line_to_comment commented_line # Export variables for awk

    awk "${awk_command}" "${file_path}" > /tmp/solver.py.new && sudo mv /tmp/solver.py.new "${file_path}"

    echo "Line successfully commented out in '${file_path}' using awk."
  else
    echo "File '${file_path}' not found."
    exit 1
  fi
}

############################################################
append_line_to_file() {
  local file_path="$1"
  local line_to_append="$2"

  # Check if the file exists
  if [ -f "${file_path}" ]; then
    # Append the line to the file
    echo "${line_to_append}" >> "${file_path}"
    echo "Line successfully appended to '${file_path}'."
    return 0 # True: line appended successfully
  else
    echo "File '${file_path}' not found."
    return 1 # False: file not found
  fi
}


############################################################
check_line_exists() {
  local file_path="$1"
  local line_to_check="$2"

  if [ -f "${file_path}" ]; then
    grep -qF -- "${line_to_check}" "${file_path}"
    if [ $? -eq 0 ]; then
      echo "Line '${line_to_check}' already exists in '${file_path}'."
      return 0 # True: line exists
    else
      echo "Line '${line_to_check}' does not exist in '${file_path}'."
      return 1 # False: line does not exist
    fi
  else
    echo "File '${file_path}' not found."
    return 2 # File not found (different exit code to distinguish from line not existing in existing file)
  fi
}


############################################################
check_user_exists() {
  local username="$1"
  id -u "${username}" > /dev/null 2>&1
  if [ $? -eq 0 ]; then
    echo "User '${username}' exists."
    return 0 # True: user exists
  else
    echo "User '${username}' does NOT exist."
    return 1 # False: user does not exist
  fi
}


############################################################
# Returns the Raspberry Pi model string (e.g. "Raspberry Pi 5 Model B Rev 1.0"),
# or an empty string on non-Pi systems - /proc/device-tree/model is a Pi
# firmware/kernel concept and simply doesn't exist on an x86 Control-host
# development machine (see docs/concepts/setup_indi_only_install_mode.md and
# basic-memory/pifinder-stellarmate/00098). Centralized here so every caller
# gets the same non-fatal, quiet behavior instead of each one hitting a raw
# "No such file or directory" from the redirect.
get_hw_model() {
  if [ -r /proc/device-tree/model ]; then
    tr -d '\0' < /proc/device-tree/model 2>/dev/null
  else
    echo ""
  fi
}

############################################################
is_venv_active() {
  local venv_path="$1"

  if [ -n "${VIRTUAL_ENV}" ] && [ "${VIRTUAL_ENV}" = "${venv_path}" ]; then
    echo "Python venv '${venv_path}' is active."
    return 0 # True: venv is active
  else
    echo "Python venv '${venv_path}' is NOT active."
    return 1 # False: venv is not active
  fi
}

############################################################
check_venv_exists() {
  local venv_path="$1"
  if [ -d "${venv_path}" ]; then
    echo "Python venv directory '${venv_path}' exists."
    return 0 # True: venv directory exists
  else
    echo "Python venv directory '${venv_path}' does NOT exist."
    return 1 # False: venv directory does not exist
  fi
}

############################################################
create_venv() {
  local venv_path="$1"
  echo "Creating Python venv in '${venv_path}'..."
  /usr/bin/python3 -m venv "${venv_path}" --system-site-packages
  if [ $? -eq 0 ]; then
    echo "Python venv successfully created in '${venv_path}'."
    return 0 # True: venv created successfully
  else
    echo "Error creating Python venv in '${venv_path}'."
    return 1 # False: venv creation failed
  fi
}

############################################################
# Warnings collected across both this script and
# patch_PiFinder_installation_files.sh (run as a separate bash process, so
# it needs the same variable/function via functions.sh rather than
# inheriting them from the calling script's shell). pifinder_stellarmate_
# setup.sh clears this file at the start of a fresh run and prints/removes
# it in the final summary; add_warning() just appends to whatever's there.
warnings_file="${pifinder_stellarmate_dir}/.setup_warnings"

add_warning() {
  echo "  ⚠️  $1"
  echo "$1" >> "$warnings_file"
}

############################################################
# Wraps `patch -N` so a partially-failed patch (upstream PiFinder changed
# lines near ours, breaking the context - see 00014_workflow-regeln-
# update-install.md) is a loud, unmissable warning in the final summary,
# not just a "N out of M hunks FAILED" line buried in the scroll-by log.
############################################################
# Stops test_tools/fake_mode.sh's fake-hardware PiFinder instance if one is
# running, before any install/update step touches the PiFinder directory.
# Without this, a running Fake Mode process keeps its already-open files
# mapped in memory even after they're deleted/replaced out from under it
# (normal Unix "unlinked but still open" behavior) - it keeps running, but
# on stale pre-reinstall code, and the Setup GUI's own mode tile then shows
# a confusing "Fake Mode running" status for a process that no longer
# reflects what was just installed. Found live during a from-scratch
# reinstall (2026-07-19) - see
# basic-memory/pifinder-stellarmate/00027_fake-mode-not-stopped-during-reinstall.md.
#
# Fails loud (aborts) rather than silently continuing if the stop attempt
# itself fails - proceeding to delete/replace files out from under a
# process we know is still running is exactly the failure mode this
# guards against.
stop_fake_mode_if_running() {
  local fake_port=8081
  if ! curl -s -m 2 "http://127.0.0.1:${fake_port}/api/status" >/dev/null 2>&1; then
    return 0
  fi
  echo "🛑 Fake Mode is running - stopping it first (its files would otherwise go stale mid-install)..."
  local pf_remote="${pifinder_dir}/.claude/skills/pifinder-remote/scripts/pf_remote.py"
  if [ ! -f "$pf_remote" ]; then
    echo "❌ ERROR: ${pf_remote} not found - cannot stop the running Fake Mode instance." >&2
    echo "   Aborting rather than reinstalling/updating out from under it." >&2
    exit 1
  fi
  if ! python3 "$pf_remote" --port "$fake_port" stop; then
    echo "❌ ERROR: could not stop the running Fake Mode instance." >&2
    echo "   Aborting rather than reinstalling/updating out from under it." >&2
    exit 1
  fi
  echo "✅ Fake Mode stopped."
}

# Kills a specific INDI driver process (if running) and waits, with a
# timeout, until it's actually gone - so the caller's `sudo cp` to /usr/bin
# doesn't fail with "Text file busy". Must run immediately before each
# individual build_indi_*.sh script's own cp step, not just once up front
# in build_and_install_indi_drivers() before all three builds - the
# cmake configure+build in between takes long enough for StellarMate Web
# Manager to notice the killed driver and auto-relaunch it if a profile is
# actively connected. Reproduced live (2026-09-07): the LX200 driver (built
# first, right after the initial kill) installed fine, but Mount Bridge and
# Simulator (built afterwards) both failed with "Text file busy" despite
# the same kill having run moments earlier for all three.
# Ekos loses its INDI connection when the Web Manager profile is restarted (a driver rebuild does that) and does not come back on
# its own. Ask before stopping the profile, reconnect after starting it - only if it was connected (gui_installer/ekos_session.py).
ekos_session_was_connected() {
  python3 "${pifinder_stellarmate_dir}/gui_installer/ekos_session.py" connected >/dev/null 2>&1
}

reconnect_ekos_session() {
  echo "-> Reconnecting Ekos (restarting the INDI profile cut its connection) ..."
  if python3 "${pifinder_stellarmate_dir}/gui_installer/ekos_session.py" reconnect; then
    echo "✅ Ekos is connected again."
  else
    add_warning "Ekos did not connect again after the INDI profile restart - in KStars press Stop, then Start in Ekos."
  fi
}

# Starts the Web Manager profile that ran before a driver rebuild - unless it already runs again. Found 2026-12-05 on Pi 4, Pi 5 and
# stellarmate-vm (update to 3.4.1): right after `systemctl --user restart stellarmatewebmanager` the Web Manager starts an autostart
# profile by itself (3 s after the restart on the Pi 5, 38 s on the Pi 4), and a start request sent meanwhile is never answered
# (curl ran into its 120 s limit, before 3.4.1 it hung for good); Ekos then did not connect again on both Pis.
#   restore_webmanager_profile <profile> [seconds to wait for its own autostart, default 0]
webmanager_url="${PFSM_WEBMANAGER_URL:-http://localhost:8624}"

webmanager_profile_running() {
    curl -s --max-time 15 "${webmanager_url}/api/server/status" 2>/dev/null | python3 -c '
import json, sys
d = json.load(sys.stdin)[0]
sys.exit(0 if str(d.get("status")) == "True" and d.get("active_profile") == sys.argv[1] else 1)' "$1" 2>/dev/null
}

# Prints yes, no or unknown (Web Manager not answering yet - right after its restart it takes a few seconds, 8 s on the Pi 5).
webmanager_profile_autostarts() {
    curl -s --max-time 15 "${webmanager_url}/api/profiles/${1// /%20}" 2>/dev/null | python3 -c '
import json, sys
try:
    print("yes" if str(json.load(sys.stdin).get("autostart")) in ("1", "True", "true") else "no")
except Exception:
    print("unknown")' 2>/dev/null || echo unknown
}

restore_webmanager_profile() {
    local profile="$1" wait_s="${2:-0}" waited=0
    if [ "${wait_s}" -gt 0 ]; then
        # Found live 2026-12-06 on the Pi 5: 2 s after its restart the Web Manager did not answer yet, the profile looked like
        # "no autostart" and the start request went out anyway. So: keep waiting while the answer is unknown, stop only on "no".
        echo "-> Waiting up to ${wait_s} s for the Web Manager to start profile '${profile}' itself (autostart) ..."
        while [ "${waited}" -lt "${wait_s}" ]; do
            if webmanager_profile_running "${profile}"; then
                echo "✅ The Web Manager started profile '${profile}' itself (after ${waited} s) - no start request sent."
                return 0
            fi
            if [ "$(webmanager_profile_autostarts "${profile}")" = no ]; then
                echo "-> Profile '${profile}' has no autostart."
                break
            fi
            sleep 2
            waited=$((waited + 2))
        done
    fi
    if webmanager_profile_running "${profile}"; then
        echo "✅ Profile '${profile}' is running - no start request sent."
        return 0
    fi
    echo "-> Starting Web Manager profile '${profile}' ..."
    if ! curl -s --max-time 120 -X POST "${webmanager_url}/api/server/start/${profile// /%20}" >/dev/null 2>&1; then
        echo "⚠️  The Web Manager did not confirm the start of profile '${profile}' within 120 s - check the INDI profile in the Control Center."
        return 1
    fi
}

# Records the SMOS version this setup/restore completed against, so the Control
# Center (and bin/smos_update_guard.py, when the Control Center itself was
# wiped) can tell that a later SMOS update still needs a post-update restore.
# Lives in the repo checkout under /home, which a SMOS root reset leaves alone.
record_smos_version() {
  local v
  v="$(head -n1 /etc/stellarmate/version 2>/dev/null | tr -d '[:space:]')"
  if [ -n "${v}" ]; then
    echo "${v}" > "${pifinder_stellarmate_dir}/.smos_version_restored"
  fi
}

# Installs the post-SMOS-update guard as a USER unit: /home survives the SMOS
# root reset that removes the Control Center service, so the guard can still
# offer the restore when the Control Center itself is gone
# (bin/smos_update_guard.py). Enabled by symlink so this also works without a
# user session (SSH).
install_smos_update_guard() {
  mkdir -p "${HOME}/.config/systemd/user/default.target.wants"
  cp "${pifinder_stellarmate_dir}/pi_config_files/pifinder-smos-update-guard.service" "${HOME}/.config/systemd/user/"
  ln -sf ../pifinder-smos-update-guard.service "${HOME}/.config/systemd/user/default.target.wants/pifinder-smos-update-guard.service"
  systemctl --user daemon-reload 2>/dev/null || true
}

# The python-libcamera package that matches the installed libcamera (Pi only). The Python binding links against
# libcamera.so.<major>.<minor>, so it must come from the same minor version: SMOS 2.4.0 ships libcamera 0.7.x,
# SMOS 2.5.0 libcamera 0.8.0 (smos repo, without Python binding). Every package in packages/ is built with
# pybind11 2.x (no smart_holder, which picamera2 from pip cannot handle). Found 2026-12-07 on the Pi 5: after the
# SMOS 2.5.0 update the pinned 0.7.0 binding asked for libcamera.so.0.7, PiFinder fell back to its debug camera
# and the restore still said "No critical warnings". Prints the package path, nothing when none fits.
# $1: the packages/ directory of this repo.
pfsm_python_libcamera_pkg() {
  local dir="$1" ver mm f
  ver=$(pacman -Q libcamera 2>/dev/null | awk '{print $2}')
  mm=$(echo "${ver}" | cut -d. -f1,2)
  [ -n "${mm}" ] || return 0
  for f in "${dir}"/python-libcamera-"${mm}".*-aarch64.pkg.tar.* /var/cache/pacman/pkg/python-libcamera-"${mm}".*-aarch64.pkg.tar.*; do
    case "${f}" in *.sig) continue ;; esac
    [ -f "${f}" ] && { echo "${f}"; return 0; }
  done
  return 0
}

# Checks that the Python binding loads against the installed libcamera (the thing PiFinder's camera needs).
# Adds a critical warning when it does not. Returns 0 when it loads.
pfsm_check_python_libcamera() {
  local err
  if err=$(python3 -c 'import libcamera' 2>&1); then
    echo "  ✅ python-libcamera loads (libcamera $(pacman -Q libcamera 2>/dev/null | awk '{print $2}'))"
    return 0
  fi
  add_warning "PiFinder cannot use the camera: python-libcamera does not load with libcamera $(pacman -Q libcamera 2>/dev/null | awk '{print $2}') ($(echo "${err}" | tail -1)). PiFinder falls back to its debug camera."
  return 1
}

# The extra programs a SMOS update wipes and the post-update restore installs again: one name per line of
# bin/package.list, blank lines and # comments (also after a name) skipped. A line "@include PATH" reads a
# second list, one level deep (an @include inside it is ignored): bin/package.list includes
# ~/.config/pifinder_stellarmate/package.list.local, a symlink the Control Center sets to the user's own
# file (Device, Data and Service > Extra packages; empty on first delivery). A missing or broken include
# is skipped with a warning on stderr. "~" is the stellarmate home, also when the caller runs as root
# (smos-pre-reboot-fix.service). Until 3.5.0 a device-local ~/bin/package.list replaced the repo list
# instead; it is no longer read (the Control Center offers to link it). In a virtual machine (the UTM)
# also spice-vdagent: without it the clipboard between the Mac and the VM window does not work
# (2026-11-30). Prints one name per line. $1: the list file, $2: "vm" when running in a virtual machine.
pfsm_extra_packages() {
  local list="$1" where="$2"
  {
    if [ -f "${list}" ]; then
      _pfsm_read_package_list "${list}" 1
    fi
    [ "${where}" = "vm" ] && echo "spice-vdagent"
  } | awk '!seen[$0]++'
  if [ -f "$(pfsm_user_home)/bin/package.list" ]; then
    echo "!! $(pfsm_user_home)/bin/package.list is no longer read; link it as your extra list in the Control Center (Device, Data and Service > Extra packages)." >&2
  fi
  return 0
}

# The stellarmate home, also under sudo or as root (pifinder_home would then be /home/root).
pfsm_user_home() {
  if [ -d "${pifinder_home}/PiFinder_Stellarmate" ]; then echo "${pifinder_home}"; else echo "/home/stellarmate"; fi
}

# $1: list file, $2: 1 to follow @include lines (only for the top-level list).
_pfsm_read_package_list() {
  local list="$1" follow="$2" pkg inc count
  while IFS= read -r pkg || [ -n "${pkg}" ]; do
    pkg="${pkg%%#*}"
    if [[ "${pkg}" =~ ^[[:space:]]*@include[[:space:]]+(.*[^[:space:]])[[:space:]]*$ ]]; then
      inc="${BASH_REMATCH[1]}"
      [ "${follow}" = 1 ] || { echo "!! ${list}: nested @include ${inc} ignored." >&2; continue; }
      [[ "${inc}" == "~/"* ]] && inc="$(pfsm_user_home)/${inc#\~/}"
      if [ -f "${inc}" ]; then
        local names
        names="$(_pfsm_read_package_list "${inc}" 0)"
        [ -n "${names}" ] && echo "${names}"
        count="$(printf '%s' "${names}" | grep -c .)"
        echo ">> Extra package list ${inc}$( [ -L "${inc}" ] && echo " -> $(readlink "${inc}")"): ${count} package(s)." >&2
      elif [ -L "${inc}" ]; then
        echo "!! Extra package list ${inc} -> $(readlink "${inc}") not found (moved, or not synced yet) - skipped." >&2
      else
        echo ">> No extra package list (${inc}); set one in the Control Center if you want your own programs back." >&2
      fi
      continue
    fi
    pkg="${pkg//[[:space:]]/}"
    [ -n "${pkg}" ] && echo "${pkg}"
  done < "${list}"
}

# One canonical smos-post-update.sh: ~/bin/smos-post-update.sh used to be an independent copy
# that went stale (the Pi 4 still had the 31 May version, issue #561). Replaced by a symlink to
# the repo script; an existing regular file is kept as *.old-<date>.
install_smos_post_update_link() {
  local target="${pifinder_stellarmate_dir}/bin/smos-post-update.sh"
  local link="${HOME}/bin/smos-post-update.sh"
  [ -f "${target}" ] || return 0
  mkdir -p "${HOME}/bin"
  if [ -e "${link}" ] && [ ! -L "${link}" ]; then
    mv "${link}" "${link}.old-$(date +%Y%m%d)"
  fi
  ln -sfn "${target}" "${link}"
}

# The user's extra package list (2026-12-06/07, Axel: "ich hätte erwartet, dass du schon eine Datei angelegt hast"):
# on first install ~/.config/pifinder_stellarmate/my_packages.list (comment header only, no packages) and the link
# package.list.local -> it, which bin/package.list @includes. Never touches an existing file or link: the user may have
# filled the file or linked another one in the Control Center (Device, Data and Service > Extra packages).
install_extra_package_list() {
  local dir="${HOME}/.config/pifinder_stellarmate"
  local file="${dir}/my_packages.list" link="${dir}/package.list.local"
  mkdir -p "${dir}"
  if [ ! -e "${file}" ]; then
    cat > "${file}" <<'LIST'
# Your extra packages: programs you installed yourself that a StellarMate OS update removes.
# One package name per line, '#' starts a comment. After every SMOS update they are installed
# again, in addition to the packages PFSM needs (bin/package.list includes this list).
# Example:
# vim
# tmux
LIST
  fi
  [ -e "${link}" ] || [ -L "${link}" ] || ln -s "${file}" "${link}"
  return 0
}

# The root subvolume the NEXT boot takes, as the boot configuration names it (Pi: rootflags=subvol= in
# /boot/cmdline.txt; $PFSM_CMDLINE for tests). Empty where there is no cmdline.txt (x86). A SMOS update stages a new
# @system-<version> and points the boot at it while the old system keeps running (2026-12-07, Axel: the Control Center
# should ask for post-update and restore right after the update, before the reboot).
pfsm_smos_next_subvol() {
  local f="${PFSM_CMDLINE:-/boot/cmdline.txt}"
  [ -r "${f}" ] || return 0
  grep -o 'rootflags=[^ ]*' "${f}" | head -1 | grep -o 'subvol=[^, ]*' | sed 's/^subvol=//; s|^/||'
}

# Records that a step before the reboot finished, for the Control Center's card: one file per staged subvolume and step
# in ~/.local/state/pifinder_stellarmate/smos_steps/<subvolume>.<step> with "rc=<code> at=<epoch>". Nothing is written
# when no new system is staged. $1: post_update or restore, $2: exit code. Never fails the caller.
pfsm_mark_smos_step() {
  local step="$1" rc="$2" next running home dir
  next="$(pfsm_smos_next_subvol)"
  running="${PFSM_RUNNING_SUBVOL:-$(findmnt -n -o OPTIONS / 2>/dev/null | grep -o 'subvol=[^,]*' | sed 's/^subvol=//; s|^/||')}"
  [ -n "${next}" ] && [ "${next}" != "${running}" ] || return 0
  home="$(pfsm_user_home)"
  dir="${home}/.local/state/pifinder_stellarmate/smos_steps"
  mkdir -p "${dir}" 2>/dev/null || return 0
  printf 'rc=%s at=%s\n' "${rc}" "$(date +%s)" > "${dir}/${next}.${step}" 2>/dev/null || true
  # written by root (sudo smos-post-update.sh): hand it to the owner of the home folder
  [ "$(id -u)" -eq 0 ] && chown -R --reference="${home}" "${home}/.local/state/pifinder_stellarmate" 2>/dev/null
  return 0
}

# Shutdown hook (smos-pre-reboot-fix.service): only on devices whose root disk carries the
# dual-boot labels (SM_ROOT_NVM on a Pi 4 USB disk, SM_ROOT_NVE on a Pi 5 NVMe) - everywhere else
# a SMOS update does not break the boot configuration and the hook would be pointless.
install_smos_pre_reboot_hook() {
  local root_src root_label
  root_src="$(findmnt -no SOURCE / 2>/dev/null | sed 's/\[.*//')"
  root_label="$(lsblk -no LABEL "${root_src}" 2>/dev/null | head -1)"
  case "${root_label}" in
    SM_ROOT_NVM|SM_ROOT_NVE) ;;
    *) return 0 ;;
  esac
  sed "s#@REPO@#${pifinder_stellarmate_dir}#g" \
    "${pifinder_stellarmate_dir}/pi_config_files/smos-pre-reboot-fix.service" \
    | sudo tee /etc/systemd/system/smos-pre-reboot-fix.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now smos-pre-reboot-fix.service
}

stop_indi_driver_and_wait() {
  local process_name="$1"
  local max_wait_seconds="${2:-5}"
  # Anchored to argv[0] so a compiler/linker merely mentioning the driver name
  # in its own command line (".../<name>.dir/....o") isn't matched and killed.
  local pattern="^(/[^ ]*/)?${process_name}( |\$)"

  pkill -f "${pattern}" 2>/dev/null || true

  local elapsed=0
  while pgrep -f "${pattern}" &>/dev/null && (( elapsed < max_wait_seconds * 2 )); do
    sleep 0.5
    elapsed=$((elapsed + 1))
  done

  if pgrep -f "${pattern}" &>/dev/null; then
    echo "⚠️  ${process_name} still running after ${max_wait_seconds}s - install may fail with 'Text file busy'."
  fi
}

# PiFinder 2.6.4 and later leave python/tetra3 untracked (upstream ADR 0035): it
# must be a symlink to the tetra3 package inside the cedar-solve submodule, because
# `import tetra3` resolves through it. In 2.6.3 and earlier the symlink was tracked,
# so a checkout of the newer tag removes it, and a fresh clone of it never has it.
# Anything else at that path is moved aside (kept, not deleted). Idempotent.
ensure_tetra3_symlink() {
  local link="${pifinder_dir}/python/tetra3"
  local target="PiFinder/tetra3/tetra3"
  if [ -e "$link" ] || [ -L "$link" ]; then
    if [ "$(readlink "$link")" != "$target" ]; then
      mv "$link" "${pifinder_home}/tetra3_old_$(date +%Y%m%d-%H%M%S)"
    fi
  fi
  if ! [ -L "$link" ]; then
    ln -s "$target" "$link"
    echo "🔗 Created python/tetra3 -> $target (PiFinder 2.6.4+ does not track it)"
  fi
}

# PiFinder's own data migrations. Upstream runs them from its pifinder_post_update.sh, which PFSM does not use
# (see docs/concepts/lifecycle_install_update_upgrade.md section 4), so the ones that change user data are run here.
# Today that is v2.6.0: clear a stale flop_image=true on the shipped "Generic Dobsonian" in config.json (a Dobsonian
# needs neither flip nor flop; with the flag the object image comes out mirrored). Idempotent: PiFinder's script
# changes the file only when it finds exactly that old record. config.json is backed up first; the backup is kept only
# when the file really changed. Skipped while pifinder.service runs (PiFinder writes config.json itself, and the
# script does not write atomically); it then runs at the next update. A failure never stops the install or update.
run_pifinder_data_migrations() {
  local migration="${pifinder_dir}/python/PiFinder/migrations/v2_6_0_dob_flop.py"
  local config="${pifinder_data_dir}/config.json"
  [ -f "$migration" ] || return 0   # PiFinder older than 2.6.0 has no such migration
  [ -f "$config" ] || return 0      # nothing saved yet
  if systemctl is-active --quiet pifinder.service 2>/dev/null; then
    echo "ℹ️  PiFinder is running: the data migration check is skipped now and runs at the next update."
    return 0
  fi
  # a unique name: two runs in the same second must never share (and delete) one backup
  local backup
  backup="$(mktemp "${config}.pfsm-before-migration-$(date +%Y%m%d-%H%M%S)-XXXXXX" 2>/dev/null)" || backup=""
  if [ -z "$backup" ] || ! cp -p "$config" "$backup"; then
    [ -n "$backup" ] && rm -f "$backup"
    echo "⚠️  Could not back up ${config}: the data migration check is skipped."
    return 0
  fi
  local out
  if out="$(python3 "$migration" "$config" 2>&1)"; then
    if cmp -s "$config" "$backup"; then
      rm -f "$backup"
      echo "✅ PiFinder data migration (v2.6.0 flop_image): nothing to change."
    else
      echo "✅ PiFinder data migration (v2.6.0 flop_image): ${out}"
      echo "   config.json changed; the copy from before is kept at ${backup}"
    fi
  else
    cp -p "$backup" "$config"
    echo "⚠️  PiFinder data migration (v2.6.0 flop_image) failed, config.json restored from its backup (${backup}): ${out}"
  fi
  return 0
}

# Remember which libindi the PFSM drivers were just built against, so bin/compat_check.py can tell later (after a
# system update) that the library moved under them. Best effort: a failure here never stops a build.
record_driver_build_stamp() {
  local libindi_version=""
  if command -v pacman >/dev/null 2>&1; then
    libindi_version="$(pacman -Q libindi 2>/dev/null | awk '{print $2}' | cut -d- -f1)"
  fi
  if [ -z "$libindi_version" ] && command -v pkg-config >/dev/null 2>&1; then
    libindi_version="$(pkg-config --modversion libindi 2>/dev/null)"
  fi
  [ -n "$libindi_version" ] || return 0
  mkdir -p "${pifinder_home}/.pfsm" 2>/dev/null || return 0
  printf '{"libindi": "%s", "built_at": "%s"}\n' "$libindi_version" "$(date +%Y-%m-%dT%H:%M:%S%z)" \
    > "${pifinder_home}/.pfsm/driver_build.json" 2>/dev/null || true
}

apply_patch_or_warn() {
  local target_file="$1"
  local diff_file="$2"
  rm -f "${target_file}.rej"
  # A diff that creates a file ("@@ -0,0 ...") must start without that file: patch cannot tell it was applied before and adds the
  # content again at the top. After N updates the file held N copies and the OLDEST one, at the bottom, won (found 2026-11-27).
  if grep -q '^@@ -0,0 ' "$diff_file"; then
    rm -f "$target_file"
  fi
  patch -N "$target_file" < "$diff_file"
  if [ -f "${target_file}.rej" ]; then
    add_warning "Patch didn't fully apply: $(basename "$diff_file") -> $target_file (see ${target_file}.rej) - upstream PiFinder likely changed nearby lines; the diff needs regenerating."
  fi
}

############################################################
install_requirements() {
  local requirements_file="$1"
  echo "Installing Python Requirements from '${requirements_file}'..."
  # Found live (2026-09-05, SMOS 2.3.0/aarch64): Arch Linux ARM's own Python
  # package has CXX=/usr/lib/distcc/bin/g++ baked into sysconfig (a build-farm
  # artifact from however upstream compiled it - distcc isn't installed or
  # configured on an actual device). Any pip package that compiles a C++
  # extension and falls back to sysconfig's CXX for its compiler (e.g.
  # OpenEXR's scikit-build-core, a picamera2 dependency) fails outright, which
  # aborts pip's ENTIRE requirements install - not just that one package (see
  # the identical pandas-on-2.6.3 class of failure, basic-memory
  # pifinder-stellarmate/00109). Override with the real, present compiler.
  export CXX=g++ CC=gcc
  # nice -n 15: reduce CPU priority to prevent system overload during compilation
  # ionice -c 3: idle I/O class so system stays responsive during long builds
  nice -n 15 ionice -c 3 pip install -r "${requirements_file}"
  if [ $? -eq 0 ]; then
    echo "Python Requirements installed successfully."
    return 0
  else
    echo "Error installing Python Requirements."
    return 1
  fi
}
