#!/usr/bin/env bash
# A stock PiFinder (PiFinder's own software and operating system) as the PiFinder Client of a Control Host.
# Concept: docs/concepts/single_install_and_standard_pifinder_client.md, chapter 3.2.
#
# Installs only what the Control Host needs from the PiFinder device: the "PiFinder LX200" INDI driver and one service that runs
# indiserver with it (port 7624). ~/PiFinder, its Python environment and its services are not touched, nothing is patched.
# The driver talks to PiFinder's own position server on 127.0.0.1:4030.
#
#   bash install_stock_pifinder_client.sh [install|remove] [--prefix DIR] [--port 7624] [--pos-port 4030]
#                                          [--skip-packages] [--no-service] [--dry-run]
#
#   --prefix DIR       where the driver is built and kept (default ~/.pfsm-stock-client)
#   --port N           indiserver port the Control Host connects to (default 7624)
#   --pos-port N       PiFinder's position server (default 4030)
#   --skip-packages    the build tools and libraries are there already
#   --no-service       build and configure only, start nothing (the command line for a manual start is printed)
#   --dry-run          print what would be done, change nothing
#
# Needs: bash and a copy of this repository (the script builds indi_pifinder/ next to it), sudo for packages and the service.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "${HERE}/.." && pwd)"
ACTION="install"
PREFIX="${HOME}/.pfsm-stock-client"
PORT=7624
POS_PORT=4030
SKIP_PACKAGES=0
NO_SERVICE=0
DRY_RUN=0
UNIT_NAME="pfsm-stock-client"

while [ $# -gt 0 ]; do
    case "$1" in
        install | remove) ACTION="$1" ;;
        --prefix) PREFIX="$2"; shift ;;
        --port) PORT="$2"; shift ;;
        --pos-port) POS_PORT="$2"; shift ;;
        --skip-packages) SKIP_PACKAGES=1 ;;
        --no-service) NO_SERVICE=1 ;;
        --dry-run) DRY_RUN=1 ;;
        -h | --help) sed -n '2,20p' "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

DRIVER="${PREFIX}/bin/indi_pifinder_lx200"
CONFIG_DIR="${HOME}/.indi"
CONFIG="${CONFIG_DIR}/PiFinder LX200_config.xml"
MARKER="${PREFIX}/.config-written-by-pfsm-stock-client"
UNIT="/etc/systemd/system/${UNIT_NAME}.service"

run() { # prints what it does; does it unless --dry-run
    echo "+ $*"
    [ "${DRY_RUN}" = "1" ] || "$@"
}

config_xml() {
    cat <<XML
<INDIDriver>
<newSwitchVector device="PiFinder LX200" name="CONNECTION_MODE">
<oneSwitch name="CONNECTION_SERIAL">Off</oneSwitch>
<oneSwitch name="CONNECTION_TCP">On</oneSwitch>
</newSwitchVector>
<newTextVector device="PiFinder LX200" name="DEVICE_ADDRESS">
<oneText name="ADDRESS">127.0.0.1</oneText>
<oneText name="PORT">${POS_PORT}</oneText>
</newTextVector>
</INDIDriver>
XML
}

unit_text() {
    cat <<UNITEND
[Unit]
Description=INDI server with the PiFinder LX200 driver (stock PiFinder client for a Control Host)
After=network.target

[Service]
User=$(id -un)
ExecStart=$(command -v indiserver) -v -p ${PORT} ${DRIVER}
ExecStartPost=/bin/sh -c 'sleep 4; $(command -v indi_setprop) -p ${PORT} "PiFinder LX200.CONNECTION.CONNECT=On"'
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
UNITEND
}

install_all() {
    if [ "${SKIP_PACKAGES}" = "0" ]; then
        # shellcheck source=os_detect.sh
        source "${HERE}/os_detect.sh"
        if [ "${DRY_RUN}" = "1" ]; then
            echo "+ install packages: build-tools cmake git pkg-config libindi-dev indi-bin libnova-dev libcurl-dev nlohmann-json"
        else
            os_install_packages build-tools cmake git pkg-config libindi-dev indi-bin libnova-dev libcurl-dev nlohmann-json
        fi
    fi
    [ -f "${REPO}/indi_pifinder/CMakeLists.txt" ] || { echo "no indi_pifinder/ next to this script (${REPO})" >&2; exit 1; }
    run mkdir -p "${PREFIX}/bin" "${PREFIX}/build"
    run cmake -S "${REPO}/indi_pifinder" -B "${PREFIX}/build" -DCMAKE_BUILD_TYPE=Release
    run cmake --build "${PREFIX}/build" -j"$(nproc 2>/dev/null || echo 2)"
    run cp "${PREFIX}/build/indi_pifinder_lx200" "${DRIVER}"
    # The driver setting: TCP to PiFinder's position server. Only when nobody set one before.
    if [ -e "${CONFIG}" ] && [ ! -e "${MARKER}" ]; then
        echo "keep the existing ${CONFIG} (not written by this script)"
    else
        echo "+ write ${CONFIG} (TCP 127.0.0.1:${POS_PORT})"
        if [ "${DRY_RUN}" = "0" ]; then
            mkdir -p "${CONFIG_DIR}"
            config_xml > "${CONFIG}"
            touch "${MARKER}"
        fi
    fi
    if [ "${NO_SERVICE}" = "1" ]; then
        echo "service not installed (--no-service). To run it by hand: $(command -v indiserver || echo indiserver) -v -p ${PORT} ${DRIVER}"
        echo "then, once: $(command -v indi_setprop || echo indi_setprop) -p ${PORT} \"PiFinder LX200.CONNECTION.CONNECT=On\""
        return
    fi
    echo "+ write ${UNIT}"
    if [ "${DRY_RUN}" = "0" ]; then
        unit_text | sudo tee "${UNIT}" >/dev/null
        sudo systemctl daemon-reload
        sudo systemctl enable --now "${UNIT_NAME}.service"
    fi
    echo "Done. The Control Host enters the address of this PiFinder; INDI port ${PORT}."
}

remove_all() {
    if [ -e "${UNIT}" ]; then
        run sudo systemctl disable --now "${UNIT_NAME}.service" || true
        run sudo rm -f "${UNIT}"
        run sudo systemctl daemon-reload
    fi
    if [ -e "${MARKER}" ]; then
        run rm -f "${CONFIG}"
    fi
    if [ -d "${PREFIX}" ]; then
        run rm -rf "${PREFIX}/bin" "${PREFIX}/build"
        run rm -f "${MARKER}"
        run rmdir "${PREFIX}"
    fi
    echo "Removed. ~/PiFinder and its services were never touched."
}

case "${ACTION}" in
    install) install_all ;;
    remove) remove_all ;;
esac
