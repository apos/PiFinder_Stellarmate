#!/usr/bin/env bats
# pfsm_python_libcamera_pkg() and pfsm_check_python_libcamera() from bin/functions.sh: the python-libcamera package
# must match the installed libcamera's major.minor (0.7 on SMOS 2.4.0, 0.8 on 2.5.0), and a binding that does not load
# is a critical warning (2026-12-07, Pi 5: the pinned 0.7.0 binding asked for libcamera.so.0.7 after the SMOS 2.5.0
# update, PiFinder ran on its debug camera, the restore said "No critical warnings"). pacman and python3 are stand-ins.

setup() {
    TMP="$(mktemp -d)"
    mkdir -p "$TMP/packages"
    warnings_file="$TMP/warnings"
    for f in pfsm_python_libcamera_pkg pfsm_check_python_libcamera add_warning; do
        source <(sed -n "/^${f}() {/,/^}/p" "${BATS_TEST_DIRNAME}/../functions.sh")
    done
    touch "$TMP/packages/python-libcamera-0.7.0-3-aarch64.pkg.tar.xz"
    touch "$TMP/packages/python-libcamera-0.8.0-1-aarch64.pkg.tar.xz"
    touch "$TMP/packages/python-libcamera-0.8.0-1-aarch64.pkg.tar.xz.sig"
}

teardown() {
    rm -rf "$TMP"
}

libcamera_version() { LIBCAM="$1"; }
pacman() { [ "$1" = "-Q" ] && [ "$2" = "libcamera" ] && [ -n "$LIBCAM" ] && echo "libcamera $LIBCAM"; }

@test "SMOS 2.5.0 (libcamera 0.8.0): the 0.8 package, not the 0.7.0 pin" {
    libcamera_version "0.8.0-64"
    run pfsm_python_libcamera_pkg "$TMP/packages"
    [ "$status" -eq 0 ]
    [ "$output" = "$TMP/packages/python-libcamera-0.8.0-1-aarch64.pkg.tar.xz" ]
}

@test "SMOS 2.4.0 (libcamera 0.7.2): still the 0.7.0 package" {
    libcamera_version "0.7.2-64"
    run pfsm_python_libcamera_pkg "$TMP/packages"
    [ "$output" = "$TMP/packages/python-libcamera-0.7.0-3-aarch64.pkg.tar.xz" ]
}

@test "a libcamera without a matching package (0.9): nothing, so the caller warns" {
    libcamera_version "0.9.1-1"
    run pfsm_python_libcamera_pkg "$TMP/packages"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "no libcamera installed (x86): nothing, no error" {
    libcamera_version ""
    run pfsm_python_libcamera_pkg "$TMP/packages"
    [ "$status" -eq 0 ]
    [ -z "$output" ]
}

@test "the binding does not load: critical warning with the reason" {
    libcamera_version "0.8.0-64"
    python3() { echo "ImportError: libcamera.so.0.7: cannot open shared object file" >&2; return 1; }
    run pfsm_check_python_libcamera
    [ "$status" -eq 1 ]
    grep -q "PiFinder cannot use the camera" "$warnings_file"
    grep -q "libcamera.so.0.7" "$warnings_file"
    grep -q "0.8.0-64" "$warnings_file"
}

@test "the binding loads: no warning" {
    libcamera_version "0.8.0-64"
    python3() { return 0; }
    run pfsm_check_python_libcamera
    [ "$status" -eq 0 ]
    [ ! -s "$warnings_file" ]
}
