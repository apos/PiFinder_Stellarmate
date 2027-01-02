#!/bin/bash
# Get important functions and paths
source "$(dirname "$0")/functions.sh"

### Checks for Pi-Type (Pi4/Pi5) and OS (Bookworm) and applies patches to PiFinder installation files accordingly
### This script is intended to be run on a Raspberry Pi running Stellarmate with PiFinder installed

# Detect PiFinder version from version.txt
current_pifinder=$(cat "${pifinder_stellarmate_dir}/version.txt" | tr -d '[:space:]')

# Detect current Pi hardware model
hw_model=$(get_hw_model)
if echo "$hw_model" | grep -q "Raspberry Pi 5"; then
    current_pi="P5"
elif echo "$hw_model" | grep -q "Raspberry Pi 4"; then
    current_pi="P4"
else
    current_pi="unknown"
fi

# Detect OS codename (lsb_release on Debian/bookworm, /etc/os-release ID on Arch/SMOS)
current_os=$(lsb_release -sc 2>/dev/null || grep "^ID=" /etc/os-release | cut -d= -f2)

# Helper function to decide whether a patch should apply (safe string splitting)
should_apply_patch() {
    local ok_pifinder="$1"
    local ok_pi="$2"
    local ok_os="$3"

    local match_pifinder="false"
    local match_pi="false"
    local match_os="false"

    # Check PiFinder version
    if [[ "$ok_pifinder" == "general" ]]; then
        match_pifinder="true"
    else
        IFS='|' read -ra vers <<< "$ok_pifinder"
        for v in "${vers[@]}"; do
            [[ "$v" == "$current_pifinder" ]] && match_pifinder="true"
        done
    fi

    # Check Pi model
    if [[ "$ok_pi" == "general" ]]; then
        match_pi="true"
    else
        IFS='|' read -ra pis <<< "$ok_pi"
        for p in "${pis[@]}"; do
            [[ "$p" == "$current_pi" ]] && match_pi="true"
        done
    fi

    # Check OS
    if [[ "$ok_os" == "general" || "$ok_os" == "$current_os" ]]; then
        match_os="true"
    fi

    [[ "$match_pifinder" == "true" && "$match_pi" == "true" && "$match_os" == "true" ]]
}

############################################################
# HELPER Functions
############################################################
show_diff_if_changed() {
    local file="$1"
    local bak="${file}.bak"

    if [[ -f "$file" && -f "$bak" ]] && [[ "$(sha256sum "$file" | awk '{print $1}')" != "$(sha256sum "$bak" | awk '{print $1}')" ]]; then
        echo "🔍 Showing changes for $file:"
        diff --unified "$bak" "$file"
    else
        echo "ℹ️ No changes for $file"
    fi

    rm -f "$bak"
}

############################################################
# MAIN
############################################################

# PiFinder 2.6.4+: python/tetra3 is no longer tracked, recreate the symlink after every checkout/clone
# PiFinder 3.x gets tetra3 from the cedar-solve package (requirements), not from a directory in the checkout
case "$current_pifinder" in 2.*) ensure_tetra3_symlink ;; esac

# PiFinder 3.x is built for NixOS: some things its image provides have to be put in place here
if [[ "$current_pifinder" == 3.* ]]; then
    # the star detector: 3.x no longer ships the program, the last release that did is v2.6.4
    git -C "$pifinder_dir" fetch -q origin tag v2.6.4 2>/dev/null || true
    for arch in aarch64 arm64; do
        bin_file="${pifinder_dir}/bin/cedar-detect-server-${arch}"
        if [ ! -s "$bin_file" ]; then
            git -C "$pifinder_dir" show "v2.6.4:bin/cedar-detect-server-${arch}" > "$bin_file" 2>/dev/null \
                && chmod +x "$bin_file" && echo "✅ cedar-detect-server-${arch} taken from v2.6.4" \
                || { rm -f "$bin_file"; add_warning "cedar-detect-server-${arch} could not be taken from v2.6.4 - solving uses the slower built-in star finder."; }
        fi
    done
    # the version PiFinder shows (on NixOS it comes from the image's build record)
    echo "$current_pifinder" > "${pifinder_dir}/version.txt"
    # left over from a 2.x installation: the link would shadow the installed tetra3 package
    [ -L "${pifinder_dir}/python/tetra3" ] && rm -f "${pifinder_dir}/python/tetra3" && echo "🔗 Removed the 2.x link python/tetra3"
    utils_py="${pifinder_dir}/python/PiFinder/utils.py"
    if ! grep -q 'PiFinder_Stellarmate: off NixOS' "$utils_py"; then
        apply_patch_or_warn "$utils_py" "${pifinder_stellarmate_dir}/diffs/utils_py.diff"
    fi
fi

# PiFinder data migrations that upstream runs from its own post-update script (not used by PFSM)
run_pifinder_data_migrations

# Copy a new pifinder_setup.sh 
mv "${pifinder_dir}/pifinder_setup.sh" "${pifinder_dir}/pifinder_setup.sh.before.stellarmate"
cp "${pifinder_stellarmate_dir}/pifinder_stellarmate_setup.sh" "${pifinder_dir}/pifinder_setup.sh"
mv "${pifinder_dir}/pifinder_update.sh" "${pifinder_dir}/pifinder_update.sh.before.stellarmate"
cp "${pifinder_stellarmate_dir}/pifinder_update.sh" "${pifinder_dir}/."
mv "${pifinder_dir}/pifinder_post_update.sh" "${pifinder_dir}/pifinder_post_update.sh.before.stellarmate"
cp "${pifinder_stellarmate_dir}/pifinder_post_update.sh" "${pifinder_dir}/."

############################################################
# Check if kstarsrc exists (no symlink needed)
echo "🔍 Checking for $kstarsrc_target ..."

if [ -f "$kstarsrc_target" ]; then
    echo "✅ Found $kstarsrc_target"
else
    echo "⚠️ $kstarsrc_target not found. Please launch KStars once to create it."
fi


echo "------------------------------------"
#######################################################
# Pi-model filter is deliberately "general", not "P4|P5": every fix below is
# a pure Python/numpy version-compatibility issue (nothing GPIO/camera/Pi-
# hardware specific), so it applies equally on a real Pi and on an x86
# Control-host development machine (current_pi="unknown" there - see
# get_hw_model() in functions.sh). Restricting this to P4|P5 previously made
# the whole block silently skip on x86, leaving skyfield/pandas uninstalled.
if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    # PiFinder 3.x has no requirements.txt: it pins its packages in python/uv.lock (for NixOS). Export that pin as the
    # requirements pip installs from. picamera2 stays at the version PFSM pins and patches itself; newer ones need openexr.
    if [ ! -f "$python_requirements" ] || grep -q '^# exported from uv.lock' "$python_requirements"; then
        { echo "# exported from uv.lock"; (cd "${pifinder_dir}/python" && uv export --frozen --no-hashes --no-dev --no-emit-project); } > "$python_requirements" \
            || add_warning "uv export of PiFinder's packages failed - the Python environment cannot be installed."
        # cedar-solve declares numpy<2, which PiFinder overrides for its own build; pip would refuse the whole list, so the
        # setup installs it on its own without dependencies (they are all in this list).
        sed -i -e 's/^cedar-solve @ \([^ ;]*\).*/# no-deps: cedar-solve @ \1/' -e 's/^picamera2==.*/# picamera2 (pinned by the setup)/' -e 's/^openexr==.*/# openexr (only for newer picamera2)/' "$python_requirements"
    fi
    echo "🔧 Patching Python requirements in $python_requirements ..."
    cp "$python_requirements" "$python_requirements.bak"

    # Ensure additional requirements are appended if not already present
    while IFS= read -r dep; do
        if ! grep -Fxq "$dep" "$python_requirements"; then
            echo "$dep" >> "$python_requirements"
            echo "✅ Added $dep to requirements.txt"
        else
            echo "ℹ️ $dep already present in requirements.txt"
        fi
    done < "$python_requirements_additional"

    # 3.x: the additional list adds picamera2 without a version; install the pinned one right away, newer ones build openexr
    [[ "$current_pifinder" == 3.* ]] && sed -i 's/^picamera2$/picamera2==0.3.37/' "$python_requirements"

    show_diff_if_changed "$python_requirements"
    python3 -m py_compile "$python_requirements" 2>/dev/null && echo "✅ Syntax OK" || echo "ℹ️ Text file – no syntax check needed"
echo "------------------------------------"

    # Unpin packages that are incompatible with Python 3.13+/3.14 or numpy 2.0
    # Each sed only acts if the pinned version is still present (idempotent)
    echo "🔧 Unpinning incompatible package versions for Python 3.13+/numpy 2.0 ..."

    # numpy: 1.26.x does not build on Python 3.14; numpy 2.0 removed numpy.float_
    sed -i 's/^numpy==.*/numpy>=2.0/' "$python_requirements" && echo "  ✅ numpy unpinned (>=2.0)"

    # pandas: old pinned version fails to build on Python 3.14
    sed -i 's/^pandas==.*/pandas/' "$python_requirements" && echo "  ✅ pandas unpinned"

    # pillow: unpin for Python 3.14 compatibility
    sed -i 's/^pillow==.*/pillow/' "$python_requirements" && echo "  ✅ pillow unpinned"

    # scikit-learn: old version has build issues
    sed -i 's/^scikit-learn==.*/scikit-learn/' "$python_requirements" && echo "  ✅ scikit-learn unpinned"

    # grpcio: pinned version fails to build on Python 3.14
    sed -i 's/^grpcio==.*/grpcio/' "$python_requirements" && echo "  ✅ grpcio unpinned"

    # protobuf: metaclass incompatibility with Python 3.14
    sed -i 's/^protobuf==.*/protobuf/' "$python_requirements" && echo "  ✅ protobuf unpinned"

    # skyfield: PiFinder pins 1.45, which uses numpy.float_ (removed in numpy
    # 2.0). >=1.48 drops float_, but >=1.51 has a batch-orbit propagate()
    # regression (skyfielders/python-skyfield#1138) that breaks PiFinder's
    # vectorized comet propagation (comets.py _calc_comets_vectorized()).
    # 1.50 is the last version with neither problem — pin there instead of
    # unpinning to "whatever's newest".
    sed -i 's/^skyfield==.*/skyfield==1.50/' "$python_requirements" && echo "  ✅ skyfield pinned to 1.50 (numpy 2.0-safe, before the #1138 regression)"

    # bottle: uses cgi module which was removed in Python 3.13
    sed -i 's/^bottle==.*/bottle/' "$python_requirements" && echo "  ✅ bottle unpinned"

    # timezonefinder: requires numpy<2, conflicts with numpy>=2.0
    sed -i 's/^timezonefinder==.*/timezonefinder/' "$python_requirements" && echo "  ✅ timezonefinder unpinned"

    # numpy-quaternion 2023.0.4 requires numpy<2.0 — conflicts with numpy>=2.0
    # 2024.0.3+ supports numpy 2.0
    sed -i 's/^numpy-quaternion==.*/numpy-quaternion>=2024.0.3/' "$python_requirements" && echo "  ✅ numpy-quaternion updated (>=2024.0.3, numpy 2.0 compatible)"

    # python-libinput: 0.3.0a0 not available; uses removed 'imp' module (Python 3.12+)
    # Installed manually as 0.1.0 with patched setup.py — must not be in requirements.txt
    sed -i 's/^python-libinput/# python-libinput/' "$python_requirements" && echo "  ✅ python-libinput commented out (installed manually as 0.1.0)"

    show_diff_if_changed "$python_requirements"
    else
        echo "⏩ Skipping requirements.txt patch: ❌ incompatible version/pi/os"
    fi
    echo "------------------------------------"
    ############################################################
    # PiFinder Services – patch dynamic paths from template
echo "🔧 Patching systemd service templates ..."

service_files=(
    "${pifinder_stellarmate_dir}/pi_config_files/pifinder.service"
    "${pifinder_stellarmate_dir}/pi_config_files/pifinder_splash.service"
)

for service_file in "${service_files[@]}"; do
    cp "$service_file" "$service_file.bak"

    sed -i "s|__PYTHON_EXEC__|${pifinder_dir}/python/.venv/bin/python|g" "$service_file"
    sed -i "s|__PIFINDER_USER__|${USER}|g" "$service_file"
    sed -i "s|__PIFINDER_STELLARMATE_DIR__|${pifinder_stellarmate_dir}|g" "$service_file"

        echo "✅ Patched placeholders in $service_file"

    done

    echo "------------------------------------"

    

    

    

    ######################################################

    # config.json and default_config.json – set gps_type to gpsd (we do not use ublox, only stellarmate/KStars GPS)
echo "🔧 Updating gps_type in config files ..."
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    for cfg in "$config_default_json" "$config_json"; do
        echo "🔍 Patching $cfg ..."
        cp "$cfg" "$cfg.bak"
        if grep -q '"gps_type": "ublox"' "$cfg"; then
            sed -i 's|"gps_type": "ublox"|"gps_type": "stellarmate"|' "$cfg"
            echo "✅ Replaced 'ublox' with 'stellarmate' in $cfg"
        elif grep -q '"gps_type": "gpsd"' "$cfg"; then
            sed -i 's|"gps_type": "gpsd"|"gps_type": "stellarmate"|' "$cfg"
            echo "✅ Replaced 'gpsd' with 'stellarmate' in $cfg"
        else
            echo "ℹ️ No 'ublox' or 'gpsd' GPS type found to replace in $cfg"
        fi
        show_diff_if_changed "$cfg"
    done
else
    echo "⏩ Skipping gps_type patch in config files: ❌ incompatible version/pi/os"
fi
echo "------------------------------------"

############################################################
# Copy gps_stellarmate.py module
echo "🔧 Copying Stellarmate GPS module..."
cp "${pifinder_stellarmate_dir}/src_pifinder/python/PiFinder/gps_stellarmate.py" "${pifinder_dir}/python/PiFinder/"
echo "✅ Copied gps_stellarmate.py"

# Ensure __init__.py exists in the python directory for package recognition
if [ ! -f "${pifinder_dir}/python/__init__.py" ]; then
    touch "${pifinder_dir}/python/__init__.py"
    echo "✅ Created empty __init__.py in ${pifinder_dir}/python/"
else
        echo "ℹ️ __init__.py already exists in ${pifinder_dir}/python/"
    fi
    echo "------------------------------------"
    
    #######################################
    # Patch displays.py for Pi5 SPI GPIO
echo "🔧 Updating displays.py for Pi5 SPI compatibility ..."
cp "$display_py" "$display_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0" "P5" "bookworm"; then
    if ! grep -q 'from luma.core.interface.serial import noop' "$display_py"; then
        sed -i '1i from luma.core.interface.serial import noop' "$display_py"
        echo "✅ Import for noop added"
    fi

    sed -i 's|serial = spi(device=0, port=0, |serial = spi(gpio=noop(), device=0, port=10, |' "$display_py"
    echo "✅ Patched all 'serial = spi(...)' calls for Pi5"
else
    echo "⏩ Skipping patch for displays.py: ✅ not required on Pi4 + Bookworm"
fi

show_diff_if_changed "$display_py"
python3 -m py_compile "$display_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

#######################################
# Patch keyboard_pi.py for Pi 5
echo "🔧 Updating keyboard_pi.py for Pi5 GPIO compatibility ..."
cp "$keyboard_py" "$keyboard_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0" "P5" "bookworm"; then
    if grep -q 'import RPi.GPIO as GPIO' "$keyboard_py"; then
        sed -i '/import RPi.GPIO as GPIO/i\
import types\n\
GPIO = types.SimpleNamespace()\n\
GPIO.IN = None\n\
GPIO.OUT = None\n\
GPIO.PUD_UP = None\n\
GPIO.BCM = None\n\
GPIO.setmode = lambda mode: None\n\
GPIO.setup = lambda pin, mode, pull_up_down=None, initial=None: None\n\
GPIO.input = lambda pin: False\n\
GPIO.LOW = 0\n\
GPIO.HIGH = 1\n\
GPIO_STUB_FOR_PI5 = True\n' "$keyboard_py"
        sed -i '/import RPi.GPIO as GPIO/d' "$keyboard_py"
        echo "✅ GPIO stub inserted and import removed for Pi5"
    else
        echo "ℹ️ GPIO stub already present in keyboard_pi.py"
    fi
else
    echo "⏩ Skipping patch for keyboard_pi.py: ✅ not required on Pi4 + Bookworm"
fi

show_diff_if_changed "$keyboard_py"
python3 -m py_compile "$keyboard_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"



########################################
# Raspberry Pi 4
#########################################

echo "------------------------------------"
#######################################
# Patch solver.py

echo "🔧 Updating solver.py ..."
cp "$solver_py" "$solver_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    if grep -q 'sys.path.append(str(utils.tetra3_dir))' "$solver_py"; then
        sed -i 's|sys.path.append(str(utils.tetra3_dir))|sys.path.append(str(utils.tetra3_dir.parent))|' "$solver_py"
    fi

    # 2.x only: tetra3 is a directory in the checkout there; 3.x imports the installed cedar-solve package unchanged
    if [[ "${current_pifinder:-2}" == 2* ]] && grep -q '^import tetra3$' "$solver_py"; then
        sed -i 's|^import tetra3$|from tetra3 import main|' "$solver_py"
        sed -i 's|tetra3\.Tetra3|main.Tetra3|' "$solver_py"
        sed -i 's|tetra3\.get_centroids_from_image|main.get_centroids_from_image|g' "$solver_py"
    fi

    if [[ "${current_pifinder:-2}" == 2* ]] && ! grep -q "from tetra3 import cedar_detect_client" "$solver_py"; then
        sed -i '/from tetra3 import main/a from tetra3 import cedar_detect_client' "$solver_py"
    fi

    # x86 (#234): only ARM builds of cedar-detect-server are bundled. Starting one there raises "Exec format error" and stops the
    # solver; without a matching program PiFinder uses tetra3's own star finder instead. Nothing changes on ARM.
    if grep -q 'for candidate in candidates:  # any executable cedar binary' "$solver_py"; then
        sed -i '/for candidate in candidates:  # any executable cedar binary/{n;s|if os.access(candidate, os.X_OK):|if os.access(candidate, os.X_OK) and (machine in ("aarch64", "arm64") or not candidate.name.endswith(("aarch64", "arm64"))):|}' "$solver_py"
    fi


else
    echo "⏩ Skipping patch for solver.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$solver_py"
python3 -m py_compile "$solver_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"

# Reports how many stars each picture held (state.solve_health(), "why does nothing solve" in the Control Center)
if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general" && ! grep -q 'note_star_extraction' "$solver_py"; then
    apply_patch_or_warn "$solver_py" "${pifinder_stellarmate_dir}/diffs/solver_health_py.diff"
    python3 -m py_compile "$solver_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
fi
echo "------------------------------------"



# The tetra3 files are part of the 2.x checkout only; 3.x installs them as the cedar-solve package
if [[ "$current_pifinder" == 2.* ]]; then
#######################################
# Fix Tetra3 at various places
echo "🔧 Updating __init__.py ..."
cp "$init_py" "$init_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    if grep -q 'from .tetra3 import Tetra3' "$init_py"; then
        sed -i 's|from .tetra3 import Tetra3|from .main import Tetra3|' "$init_py"
    fi
else
    echo "⏩ Skipping patch for __init__.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$init_py"
python3 -m py_compile "$init_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

echo "🔧 Updating cedar_detect_client.py ..."
cp "$client_py" "$client_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    if grep -q 'from tetra3 import cedar_detect_pb2, cedar_detect_pb2_grpc' "$client_py"; then
        sed -i 's|from tetra3 import cedar_detect_pb2, cedar_detect_pb2_grpc|from . import cedar_detect_pb2, cedar_detect_pb2_grpc|' "$client_py"
    fi
else
    echo "⏩ Skipping patch for cedar_detect_client.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$client_py"
python3 -m py_compile "$client_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

echo "🔧 Updating cedar_detect_pb2_grpc.py ..."
cp "$grpc_py" "$grpc_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    if grep -q '^import cedar_detect_pb2 as cedar__detect__pb2$' "$grpc_py"; then
        sed -i 's|^import cedar_detect_pb2 as cedar__detect__pb2$|from . import cedar_detect_pb2 as cedar__detect__pb2|' "$grpc_py"
    fi
else
    echo "⏩ Skipping patch for cedar_detect_pb2_grpc.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$grpc_py"

python3 -m py_compile "$grpc_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"

echo "------------------------------------"





echo "📄 Checking for tetra3.py -> main.py rename ..."
if [ -f "${t3_dir}/tetra3.py" ]; then
    mv "${t3_dir}/tetra3.py" "${t3_dir}/main.py"
    echo "✅ Renamed tetra3.py → main.py"
else
    echo "ℹ️ File tetra3.py already renamed or does not exist"
fi
echo "------------------------------------"



fi

#######################################
# Patch ui/marking_menus.py
echo "🔧 Updating ui/marking_menus.py ..."
cp "$ui_file" "$ui_file.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    if grep -q '^from dataclasses import dataclass$' "$ui_file"; then
        sed -i 's|^from dataclasses import dataclass$|from dataclasses import dataclass, field|' "$ui_file"
    fi
    if grep -q 'up: MarkingMenuOption = MarkingMenuOption(label="HELP")' "$ui_file"; then
        sed -i 's|up: MarkingMenuOption = MarkingMenuOption(label="HELP")|up: MarkingMenuOption = field(default_factory=lambda: MarkingMenuOption(label="HELP"))|' "$ui_file"
    fi
else
    echo "⏩ Skipping patch for ui/marking_menus.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$ui_file"
python3 -m py_compile "$ui_file" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"



#######################################
# Patch camera.py

echo "🔧 Updating camera_pi.py ..."
cp "$camera_file" "$camera_file.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    camera_insert="from picamera2 import Picamera"
    if ! grep -q "$camera_insert" "$camera_file"; then
        awk -v insert="$camera_insert" '
        /^import numpy as np$/ {
            print;
            print insert;
            next
        }
        { print }
        ' "$camera_file.bak" > "$camera_file"
    fi
    # Falls back to the debug camera if the real hardware fails to
    # initialize, instead of crashing the whole camera process - without
    # this, Solve Simulation/Test Mode can never be toggled on when no
    # camera is attached, since that toggle is itself a command the (now
    # dead) camera process would have to be alive to receive. See
    # basic-memory/pifinder-stellarmate/00001 and 00034.
    if grep -q "camera_hardware = CameraPI(exposure_time)" "$camera_file"; then
        apply_patch_or_warn "$camera_file" "${pifinder_stellarmate_dir}/diffs/camera_pi_py.diff"
    else
        echo "ℹ️ camera_pi.py already patched or pattern not found"
    fi
else
    echo "⏩ Skipping patch for camera_pi.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$camera_file"
python3 -m py_compile "$camera_file" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"



##################################################
# PiFinder  main.py

echo "🔧 Updating main.py ..."
cp "$main_py" "$main_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

    apply_patch_or_warn "$main_py" "${pifinder_stellarmate_dir}/diffs/main_py.diff"
show_diff_if_changed "$main_py"
python3 -m py_compile "$main_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder imu_pi.py / imu_fake.py - Full Simulation IMU dead-reckoning
# (docs/concepts/full_simulation_imu_dead_reckoning.md): lets the fake-IMU
# fallback (used whenever real IMU hardware isn't found, e.g. this x86 dev/
# Control-host machine, see PiFinder_Stellarmate#98 - same "general/general"
# reasoning as displays.py just below) be driven by externally injected
# orientation samples via the new /api/fake_imu endpoint, instead of a
# permanently-frozen identity quaternion that never published at all.

echo "🔧 Updating imu_pi.py ..."
cp "$imu_pi_py" "$imu_pi_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$imu_pi_py" "${pifinder_stellarmate_dir}/diffs/imu_pi_py.diff"
else
    echo "⏩ Skipping patch for imu_pi.py: ❌ incompatible version/pi/os"
fi
show_diff_if_changed "$imu_pi_py"
python3 -m py_compile "$imu_pi_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

echo "🔧 Updating imu_fake.py ..."
cp "$imu_fake_py" "$imu_fake_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$imu_fake_py" "${pifinder_stellarmate_dir}/diffs/imu_fake_py.diff"
else
    echo "⏩ Skipping patch for imu_fake.py: ❌ incompatible version/pi/os"
fi
show_diff_if_changed "$imu_fake_py"
python3 -m py_compile "$imu_fake_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder displays.py - graceful fallback to the existing DisplayHeadless*
# classes when the real OLED/LCD SPI/GPIO hardware isn't available (e.g. an
# x86 dev/Control-host machine with no PiFinder hardware attached at all,
# see PiFinder_Stellarmate#98) instead of crashing the whole process. Same
# philosophy as camera_pi.py's existing CameraDebug fallback, general/
# general on purpose (not P4|P5) - see basic-memory/pifinder-stellarmate/00099.

echo "🔧 Updating displays.py (headless fallback) ..."
cp "$display_py" "$display_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$display_py" "${pifinder_stellarmate_dir}/diffs/displays_py.diff"
else
    echo "⏩ Skipping displays.py headless-fallback patch: ❌ incompatible version/pi/os"
fi
show_diff_if_changed "$display_py"
python3 -m py_compile "$display_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder state.py - exposes debug_solve (Tools -> Test Mode's on/off
# state, previously a local-only variable with no way to read it back)

echo "🔧 Updating state.py ..."
cp "$state_py" "$state_py.bak"

    apply_patch_or_warn "$state_py" "${pifinder_stellarmate_dir}/diffs/state_py.diff"
show_diff_if_changed "$state_py"
python3 -m py_compile "$state_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder camera_interface.py - reports debug_solve toggles into shared_state

echo "🔧 Updating camera_interface.py ..."
cp "$camera_interface_py" "$camera_interface_py.bak"

    apply_patch_or_warn "$camera_interface_py" "${pifinder_stellarmate_dir}/diffs/camera_interface_py.diff"
show_diff_if_changed "$camera_interface_py"
python3 -m py_compile "$camera_interface_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder api_extensions.py - POST /api/debug_solve to toggle Test Mode
# directly (reliable, bypasses menu navigation/keyboard_queue), debug_solve
# in GET /api/status to read the resulting state back, plus POST /api/fake_solve
# and DELETE /api/fake_solve for the Fake-Solve simulation feature below

echo "🔧 Updating api_extensions.py ..."
cp "$api_extensions_py" "$api_extensions_py.bak"

    apply_patch_or_warn "$api_extensions_py" "${pifinder_stellarmate_dir}/diffs/api_extensions_py.diff"
show_diff_if_changed "$api_extensions_py"
python3 -m py_compile "$api_extensions_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder ui/align.py - records the confirmed solve-based Align (RA/Dec +
# timestamp) into shared_state so /api/status can surface it; the Mount
# Bridge driver Syncs the mount to it regardless of Coupling mode (#313,
# docs/concepts/mount_bridge_sync_on_pifinder_align.md)

echo "🔧 Updating ui/align.py ..."
cp "$align_py" "$align_py.bak"

    apply_patch_or_warn "$align_py" "${pifinder_stellarmate_dir}/diffs/align_py.diff"
show_diff_if_changed "$align_py"
python3 -m py_compile "$align_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder tests/test_last_align_stamp.py - regression guard for the #313
# align-stamp behaviour above (new file, create-diff; inert on-device -
# only runs in a dev checkout with requirements_dev.txt, like every other
# file already in python/tests/). -N makes re-runs a no-op once it exists.

echo "🔧 Adding tests/test_last_align_stamp.py ..."
apply_patch_or_warn "${pifinder_dir}/python/tests/test_last_align_stamp.py" \
    "${pifinder_stellarmate_dir}/diffs/test_last_align_stamp_py.diff"
python3 -m py_compile "${pifinder_dir}/python/tests/test_last_align_stamp.py" \
    && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder tests/test_api_align.py - tests for POST /api/align (api_extensions
# above; "Sync PiFinder from mount"). New file, create-diff, inert on-device
# like test_last_align_stamp.py above; -N makes re-runs a no-op.

echo "🔧 Adding tests/test_api_align.py ..."
apply_patch_or_warn "${pifinder_dir}/python/tests/test_api_align.py" \
    "${pifinder_stellarmate_dir}/diffs/test_api_align_py.diff"
python3 -m py_compile "${pifinder_dir}/python/tests/test_api_align.py" \
    && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder: the Mount Bridge's positioning status on PiFinder's screen (#665). "MOUNT MOVING" in the title bar while the Bridge
# moves the mount or verifies the arrival, briefly "On target" afterwards. Three pieces: a new module (create-diff, -N makes
# re-runs a no-op) that holds the status and the POST /api/bridge_positioning route, a hook that registers the route in
# api_extensions.py, and the title bar in ui/base.py. A "hands off" status that is not renewed is ignored (fail safe).

echo "🔧 Adding pfsm_bridge_status.py ..."
apply_patch_or_warn "${pfsm_bridge_status_py}" "${pifinder_stellarmate_dir}/diffs/pfsm_bridge_status_py.diff"
python3 -m py_compile "${pfsm_bridge_status_py}" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"

echo "🔧 Registering POST /api/bridge_positioning in api_extensions.py ..."
apply_patch_or_warn "$api_extensions_py" "${pifinder_stellarmate_dir}/diffs/api_extensions_bridge_status_py.diff"
python3 -m py_compile "$api_extensions_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"

echo "🔧 Adding pfsm_test_image.py (GSC sky simulation run by a Control host) ..."
apply_patch_or_warn "${pfsm_test_image_py}" "${pifinder_stellarmate_dir}/diffs/pfsm_test_image_py.diff"
python3 -m py_compile "${pfsm_test_image_py}" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
apply_patch_or_warn "$api_extensions_py" "${pifinder_stellarmate_dir}/diffs/api_extensions_test_image_py.diff"
python3 -m py_compile "$api_extensions_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"

echo "🔧 Updating ui/base.py (title bar) ..."
cp "$ui_base_py" "$ui_base_py.bak"
apply_patch_or_warn "$ui_base_py" "${pifinder_stellarmate_dir}/diffs/ui_base_py.diff"
show_diff_if_changed "$ui_base_py"
python3 -m py_compile "$ui_base_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder ui/object_details.py - surfaces the on-device push-to target
# (UIState's own target()/set_target(), previously never called) so GET
# /api/current_target (see api_extensions.py above) can report it - see
# PiFinder_Stellarmate#171

echo "🔧 Updating ui/object_details.py ..."
cp "$object_details_py" "$object_details_py.bak"

    apply_patch_or_warn "$object_details_py" "${pifinder_stellarmate_dir}/diffs/object_details_py.diff"
show_diff_if_changed "$object_details_py"
python3 -m py_compile "$object_details_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder types/positioning.py - new FakeSolve dataclass, the message
# type used to inject a one-time synthetic solve (see integrator.py below)

echo "🔧 Updating types/positioning.py ..."
cp "$positioning_py" "$positioning_py.bak"

    apply_patch_or_warn "$positioning_py" "${pifinder_stellarmate_dir}/diffs/positioning_py.diff"
show_diff_if_changed "$positioning_py"
python3 -m py_compile "$positioning_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder integrator.py - Fake-Solve simulation: injects a one-time,
# synthetic solve (FakeSolve on fake_solve_command_queue) at a chosen
# RA/Dec, bypassing image capture/plate-solving, so PiFinder's own IMU
# dead-reckoning can be exercised (e.g. by an external mount bridge) without
# a real sky. See docs/concepts/pifinder_fake_solve_simulation.md.

echo "🔧 Updating integrator.py ..."
cp "$integrator_py" "$integrator_py.bak"

    apply_patch_or_warn "$integrator_py" "${pifinder_stellarmate_dir}/diffs/integrator_py.diff"
show_diff_if_changed "$integrator_py"
python3 -m py_compile "$integrator_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder pos_server.py - Fix #107: get_telescope_ra/dec return None
# instead of a fake "+00*00'01" placeholder when there's no valid pointing,
# so LX200 consumers (Mount Bridge, the PiFinder LX200 driver) see a
# connection/read error instead of mistaking it for a real RA=0/Dec=0 fix.

echo "🔧 Updating pos_server.py ..."
cp "$pos_server_py" "$pos_server_py.bak"

    apply_patch_or_warn "$pos_server_py" "${pifinder_stellarmate_dir}/diffs/pos_server_py.diff"
show_diff_if_changed "$pos_server_py"
python3 -m py_compile "$pos_server_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder server.py
server_py="${pifinder_dir}/python/PiFinder/server.py"
echo "🔧 Updating server.py ..."
cp "$server_py" "$server_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    # Login/password-change username, mount-type sync, First Steps route,
    # Setup Wizard control, port tracking, etc. are all in server_py.diff now.
    # (Used to also run two sed replacements here for the login/password-
    # change username: one was redundant with the diff's own hunk for
    # verify_password, always failing harmlessly ["Hunk FAILED" - already
    # applied]; the other, for change_password, used a single-line pattern
    # that never matched the actual multi-line call, so it silently never
    # ran and change_password() kept resetting the unused "pifinder" account
    # instead of "stellarmate" - see diffs/server_py.diff instead now.)
    apply_patch_or_warn "$server_py" "${pifinder_stellarmate_dir}/diffs/server_py.diff"
else
    echo "⏩ Skipping patch for server.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$server_py"
python3 -m py_compile "$server_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder sys_utils.py / sys_utils_fake.py: all_ips() for comprehensive
# IP address display (WiFi/LAN/WireGuard, etc.) on Web-UI + OLED status screen
echo "🔧 Updating sys_utils.py / sys_utils_fake.py (all_ips) ..."
cp "$sys_utils_py" "$sys_utils_py.bak"
cp "$sys_utils_fake_py" "$sys_utils_fake_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$sys_utils_py" "${pifinder_stellarmate_dir}/diffs/sys_utils_py.diff"
    apply_patch_or_warn "$sys_utils_fake_py" "${pifinder_stellarmate_dir}/diffs/sys_utils_fake_py.diff"
else
    echo "⏩ Skipping patch for sys_utils.py/sys_utils_fake.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$sys_utils_py"
show_diff_if_changed "$sys_utils_fake_py"
python3 -m py_compile "$sys_utils_py" "$sys_utils_fake_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder ui/software.py: the menu's own "update" is not started. PiFinder's updater (pifinder_update.sh)
# would pull the newest release and bypass the version StellarMate pins and the patches; on SMOS it also
# points at /home/pifinder, which does not exist. The menu now says to update through the Control Center.
echo "🔧 Updating ui/software.py (in-app update points to the Control Center) ..."
cp "$software_py" "$software_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$software_py" "${pifinder_stellarmate_dir}/diffs/software_py.diff"
else
    echo "⏩ Skipping patch for ui/software.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$software_py"
python3 -m py_compile "$software_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder ui/status.py: show every non-loopback IP on the OLED status screen
echo "🔧 Updating ui/status.py (all_ips) ..."
cp "$status_py" "$status_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$status_py" "${pifinder_stellarmate_dir}/diffs/status_py.diff"
else
    echo "⏩ Skipping patch for status.py: ❌ incompatible version/pi/os"
fi

show_diff_if_changed "$status_py"
python3 -m py_compile "$status_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

##################################################
# PiFinder index.html (2.6.0+: .tpl → .html)
echo "🔧 Updating index.html (network edit link) ..."
cp "$index_tpl" "$index_tpl.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if [ -f "${pifinder_dir}/python/views/index.html" ]; then
    apply_patch_or_warn "${pifinder_dir}/python/views/index.html" "${pifinder_stellarmate_dir}/diffs/index_html.diff"
    show_diff_if_changed "${pifinder_dir}/python/views/index.html"
elif [ -f "$index_tpl" ]; then
    apply_patch_or_warn "$index_tpl" "${pifinder_stellarmate_dir}/diffs/index_tpl.diff"
    show_diff_if_changed "$index_tpl"
fi
echo "------------------------------------"

##################################################
# PiFinder base.html / header.tpl (2.6.0+: .tpl → .html)
echo "🔧 Updating base.html / header.tpl (network menu link) ..."
cp "$header_tpl" "$header_tpl.bak" 2>/dev/null || true
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if [ -f "${pifinder_dir}/python/views/base.html" ]; then
    apply_patch_or_warn "${pifinder_dir}/python/views/base.html" "${pifinder_stellarmate_dir}/diffs/base_html.diff"
    show_diff_if_changed "${pifinder_dir}/python/views/base.html"
elif [ -f "$header_tpl" ]; then
    apply_patch_or_warn "$header_tpl" "${pifinder_stellarmate_dir}/diffs/header_tpl.diff"
    show_diff_if_changed "$header_tpl"
fi
echo "------------------------------------"

# #####################################################
# PiFinder: Tools > Control Center (On / Off) turns pifinder-control-center.service on and off (2026-11-30). A new module
# (create-diff), applied for every PiFinder version and BEFORE menu_structure.py, which imports it: a menu without its module
# would stop PiFinder from starting.
echo "🔧 Adding pfsm_control_center.py ..."
apply_patch_or_warn "${pfsm_control_center_py}" "${pifinder_stellarmate_dir}/diffs/pfsm_control_center_py.diff"
python3 -m py_compile "${pfsm_control_center_py}" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

# #####################################################
# menu_structure.py
echo "🔧 Updating menu_structure.py ..."
cp "$menu_py" "$menu_py.bak"
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"
if should_apply_patch "2.3.0|2.5.1|2.6.0|2.6.1|2.6.3|2.6.4|3.1.3-rc1" "general" "general"; then
    apply_patch_or_warn "$menu_py" "${pifinder_stellarmate_dir}/diffs/menu_structure_py.diff"
fi
show_diff_if_changed "$menu_py"
python3 -m py_compile "$menu_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
echo "------------------------------------"

############################################################
# SMOS (Arch Linux) specific patches
############################################################

#######################################
# Patch keyboard_pi.py for SMOS (python-libinput 0.1.0 API)
echo "🔧 Updating keyboard_pi.py for SMOS (python-libinput 0.1.0 API) ..."
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "general" "P4|P5" "arch"; then
    cp "$keyboard_py" "$keyboard_py.bak"
    if grep -q 'context_type=libinput.ContextType.UDEV' "$keyboard_py"; then
        apply_patch_or_warn "$keyboard_py" "${pifinder_stellarmate_dir}/diffs/keyboard_pi_smos.diff"
        echo "✅ Patched keyboard_pi.py for python-libinput 0.1.0"
    else
        echo "ℹ️ keyboard_pi.py already patched or pattern not found"
    fi
    show_diff_if_changed "$keyboard_py"
    python3 -m py_compile "$keyboard_py" && echo "✅ Syntax OK" || echo "❌ Syntax ERROR due to patch"
else
    echo "⏩ Skipping keyboard_pi.py SMOS patch: not on Arch Linux"
fi
echo "------------------------------------"

#######################################
# Patch picamera2 drm_preview.py for SMOS (pykms not available on Arch)
echo "🔧 Patching picamera2 drm_preview.py for SMOS (no pykms) ..."
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "general" "P4|P5" "arch"; then
    # Use find instead of Python import (import fails without pykms)
    drm_preview_py=$(find "${python_venv}" -name "drm_preview.py" 2>/dev/null | head -1)
    if [ -n "$drm_preview_py" ]; then
        if grep -q '_pykms_available' "$drm_preview_py"; then
            echo "ℹ️ drm_preview.py already patched"
        else
            cp "$drm_preview_py" "$drm_preview_py.bak"
            apply_patch_or_warn "$drm_preview_py" "${pifinder_stellarmate_dir}/diffs/drm_preview_smos.diff"
            echo "✅ Patched drm_preview.py for missing pykms"
            show_diff_if_changed "$drm_preview_py"
        fi
    else
        echo "⚠️ picamera2 not installed in venv, skipping drm_preview.py patch"
    fi
else
    echo "⏩ Skipping drm_preview.py patch: not on Arch Linux"
fi
echo "------------------------------------"

#######################################
# Patch skyfield starlib.py for numpy 2.0 (isnan on object dtype)
echo "🔧 Patching skyfield starlib.py for numpy 2.0 compatibility ..."
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "general" "P4|P5" "arch"; then
    starlib_py=$(find "${python_venv}" -name "starlib.py" -path "*/skyfield/*" 2>/dev/null | head -1)
    if [ -n "$starlib_py" ]; then
        if grep -q "numpy 2.0" "$starlib_py"; then
            echo "ℹ️ starlib.py already patched"
        else
            cp "$starlib_py" "$starlib_py.bak"
            apply_patch_or_warn "$starlib_py" "${pifinder_stellarmate_dir}/diffs/starlib_numpy2_smos.diff"
            echo "✅ Patched starlib.py for numpy 2.0"
            show_diff_if_changed "$starlib_py"
        fi
    else
        echo "⚠️ skyfield not installed in venv, skipping starlib.py patch"
    fi
else
    echo "⏩ Skipping starlib.py patch: not on Arch Linux"
fi
echo "------------------------------------"

#######################################
# Patch skyfield keplerlib.py: batch-propagating N>1 comets to one shared
# observation time drops the per-orbit dimension in propagate()'s output
# shape ("cannot reshape array of size 3*N into shape (3,)"), hit in
# PiFinder's _calc_comets_vectorized(). Also reported upstream to
# skyfielders/python-skyfield (PR #1138). Requirements.txt now pins
# skyfield==1.50, which predates this bug (introduced in 1.51), so this is
# a defensive no-op for the normal case — only kicks in if skyfield ever
# ends up unpinned/newer again.
echo "🔧 Patching skyfield keplerlib.py (batch comet propagation) ..."
echo "➡️ Detected Version Combo: $current_pifinder / $current_pi / $current_os"

if should_apply_patch "general" "P4|P5" "arch"; then
    keplerlib_py=$(find "${python_venv}" -name "keplerlib.py" -path "*/skyfield/*" 2>/dev/null | head -1)
    if [ -n "$keplerlib_py" ]; then
        if grep -q "n_orbits" "$keplerlib_py"; then
            echo "ℹ️ keplerlib.py already patched"
        elif ! grep -q "output_shape = (3,) + t1.shape" "$keplerlib_py"; then
            echo "ℹ️ keplerlib.py: bug pattern not present in this skyfield version (<1.51 or already fixed upstream) — no patch needed"
        else
            cp "$keplerlib_py" "$keplerlib_py.bak"
            apply_patch_or_warn "$keplerlib_py" "${pifinder_stellarmate_dir}/diffs/keplerlib_batch_propagate_smos.diff"
            echo "✅ Patched keplerlib.py for batch comet propagation"
            show_diff_if_changed "$keplerlib_py"
        fi
    else
        echo "⚠️ skyfield not installed in venv, skipping keplerlib.py patch"
    fi
else
    echo "⏩ Skipping keplerlib.py patch: not on Arch Linux"
fi
echo "------------------------------------"

# tetra3/main.py — numpy 2.0: np.math.factorial → math.factorial
[[ "$current_pifinder" == 2.* ]] && echo "🔧 Patching tetra3/main.py (numpy 2.0 compatibility) ..."
if [[ "$current_pifinder" != 2.* ]]; then
    :
elif [ -f "$tetra3_main_py" ]; then
    if grep -q 'np\.math\.factorial' "$tetra3_main_py"; then
        sed -i 's/np\.math\.factorial/math.factorial/g' "$tetra3_main_py"
        echo "✅ tetra3/main.py: np.math.factorial → math.factorial"
    else
        echo "⏩ tetra3/main.py: already patched or not needed"
    fi
else
    echo "⚠️ tetra3/main.py not found, skipping"
fi
echo "------------------------------------"

echo "------------------------------------"

