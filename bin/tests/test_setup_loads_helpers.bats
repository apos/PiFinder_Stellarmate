#!/usr/bin/env bats
# pifinder_stellarmate_setup.sh loads its helpers (bin/functions.sh, ...) from its own folder, whatever folder it is started
# from, and stops before it changes anything when they are missing.
#
# Found live on a Pi 4 (2026-12-03): started as `bash ~/PiFinder_Stellarmate/pifinder_stellarmate_setup.sh --action=update`
# from ~, the script sourced `$(pwd)/bin/functions.sh` (= ~/bin/functions.sh, missing), went on with empty paths, switched
# Atomic Updates off, updated packages with pacman and only stopped at "Error creating Python venv".
#
# The tests run a copy of the real script in a temporary folder. The helpers loaded right after functions.sh
# (os_detect.sh) are stubs that print REACHED_OS_DETECT and exit 7, so an old script that goes on without functions.sh
# stops there - nothing of the real install runs. No --branch (no switch), PIFINDER_STELLARMATE_SELF_UPDATED=1 (no
# self-update).

setup() {
    REPO="${BATS_TEST_TMPDIR}/repo"
    ELSEWHERE="${BATS_TEST_TMPDIR}/elsewhere"
    mkdir -p "${REPO}/bin" "${ELSEWHERE}"
    cp "${BATS_TEST_DIRNAME}/../../pifinder_stellarmate_setup.sh" "${REPO}/"
    cp "${BATS_TEST_DIRNAME}/../switch_branch.sh" "${BATS_TEST_DIRNAME}/../self_update.sh" "${REPO}/bin/"
    printf 'echo REACHED_OS_DETECT\nexit 7\n' > "${REPO}/bin/os_detect.sh"
    printf ': # stub\n' > "${REPO}/bin/build_and_install_indi_drivers.sh"
}

run_setup_from_elsewhere() {
    cd "${ELSEWHERE}"
    run env PIFINDER_STELLARMATE_SELF_UPDATED=1 bash "${REPO}/pifinder_stellarmate_setup.sh" --action=update
}

@test "setup: missing bin/functions.sh stops the run before anything else is loaded or changed" {
    run_setup_from_elsewhere
    [ "$status" -ne 0 ]
    [ "$status" -ne 7 ]
    [[ "$output" == *"bin/functions.sh is missing"* ]]
    [[ "$output" != *"REACHED_OS_DETECT"* ]]
    [[ "$output" != *"###PHASE###"* ]]
}

@test "setup: started from another folder, the helpers are loaded from the script's own folder" {
    printf 'echo "FUNCTIONS_LOADED cwd=$(pwd)"\nexit 0\n' > "${REPO}/bin/functions.sh"
    run_setup_from_elsewhere
    [ "$status" -eq 0 ]
    [[ "$output" == *"FUNCTIONS_LOADED cwd=${REPO}"* ]]
}

@test "setup: a functions.sh that defines nothing stops the run (paths and functions are checked after loading)" {
    printf ': # defines nothing\n' > "${REPO}/bin/functions.sh"
    printf ': # stub\n' > "${REPO}/bin/os_detect.sh"
    run_setup_from_elsewhere
    [ "$status" -eq 1 ]
    [[ "$output" == *"did not load"* ]]
    [[ "$output" != *"###PHASE###"* ]]
}
