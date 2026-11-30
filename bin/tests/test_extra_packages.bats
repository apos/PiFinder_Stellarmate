#!/usr/bin/env bats
# pfsm_extra_packages() from bin/functions.sh: which extra programs the post-SMOS-update restore installs again
# (bin/package.list, plus spice-vdagent in a virtual machine such as the UTM - 2026-11-30). Only that one function
# is pulled out of functions.sh.

setup() {
    TMP="$(mktemp -d)"
    source <(sed -n '/^pfsm_extra_packages() {/,/^}/p' "${BATS_TEST_DIRNAME}/../functions.sh")
}

teardown() {
    rm -rf "$TMP"
}

@test "pfsm_extra_packages: one name per line, blank lines and comments skipped" {
    printf 'vim\n\n# a comment\ntmux  # the terminal multiplexer\n  tree\n' > "$TMP/list"
    run pfsm_extra_packages "$TMP/list" ""
    [ "$status" -eq 0 ]
    [ "$output" = "$(printf 'vim\ntmux\ntree')" ]
}

@test "pfsm_extra_packages: a last line without a newline still counts" {
    printf 'vim\ntmux' > "$TMP/list"
    run pfsm_extra_packages "$TMP/list" ""
    [ "$output" = "$(printf 'vim\ntmux')" ]
}

@test "pfsm_extra_packages: in a virtual machine spice-vdagent is added (clipboard of the UTM)" {
    printf 'vim\n' > "$TMP/list"
    run pfsm_extra_packages "$TMP/list" "vm"
    [ "$output" = "$(printf 'vim\nspice-vdagent')" ]
}

@test "pfsm_extra_packages: a missing list is no error" {
    run pfsm_extra_packages "$TMP/nope" "vm"
    [ "$status" -eq 0 ]
    [ "$output" = "spice-vdagent" ]
}

@test "the shipped package.list carries tmux and the programs the Pis had before" {
    run pfsm_extra_packages "${BATS_TEST_DIRNAME}/../package.list" ""
    for pkg in github-cli rclone tmux vim; do
        echo "$output" | grep -qx "$pkg"
    done
}
