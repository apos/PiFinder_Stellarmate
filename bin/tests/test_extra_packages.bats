#!/usr/bin/env bats
# pfsm_extra_packages() from bin/functions.sh: which extra programs the post-SMOS-update restore installs again
# (bin/package.list with the user's list it @includes - 2026-12-06 - plus spice-vdagent in a virtual machine such as
# the UTM - 2026-11-30). Only that function and its two helpers are pulled out of functions.sh; the home folder is a
# temporary one.

setup() {
    TMP="$(mktemp -d)"
    mkdir -p "$TMP/PiFinder_Stellarmate"
    pifinder_home="$TMP"
    for f in pfsm_extra_packages pfsm_user_home _pfsm_read_package_list; do
        source <(sed -n "/^${f}() {/,/^}/p" "${BATS_TEST_DIRNAME}/../functions.sh")
    done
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

@test "the shipped package.list carries what PFSM needs, its first entry includes the user's list" {
    run pfsm_extra_packages "${BATS_TEST_DIRNAME}/../package.list" ""
    for pkg in dosfstools rclone tree github-cli; do
        echo "$output" | grep -qx "$pkg"
    done
    first="$(grep -v '^[[:space:]]*\(#\|$\)' "${BATS_TEST_DIRNAME}/../package.list" | head -1)"
    [ "$first" = "@include ~/.config/pifinder_stellarmate/package.list.local" ]
}

@test "pfsm_extra_packages: @include ~/... reads the linked list of the stellarmate home, duplicates dropped" {
    mkdir -p "$TMP/.config/pifinder_stellarmate" "$TMP/bm"
    printf 'vim
tmux
' > "$TMP/bm/mine"
    ln -s "$TMP/bm/mine" "$TMP/.config/pifinder_stellarmate/package.list.local"
    printf '@include ~/.config/pifinder_stellarmate/package.list.local
tree
vim
' > "$TMP/list"
    run pfsm_extra_packages "$TMP/list" ""
    [ "$status" -eq 0 ]
    echo "$output" | grep -q "2 package(s)"
    [ "$(echo "$output" | grep -v '^>>')" = "$(printf 'vim\ntmux\ntree')" ]
}

@test "pfsm_extra_packages: a broken include is skipped with a warning, no error" {
    mkdir -p "$TMP/.config/pifinder_stellarmate"
    ln -s "$TMP/gone" "$TMP/.config/pifinder_stellarmate/package.list.local"
    printf '@include ~/.config/pifinder_stellarmate/package.list.local
tree
' > "$TMP/list"
    run pfsm_extra_packages "$TMP/list" ""
    [ "$status" -eq 0 ]
    echo "$output" | grep -q "not found"
    [ "$(echo "$output" | grep -v '^!!')" = "tree" ]
}

@test "pfsm_extra_packages: the former ~/bin/package.list is not read, only reported" {
    mkdir -p "$TMP/bin"
    printf 'wireguard-tools\n' > "$TMP/bin/package.list"
    printf 'tree\n' > "$TMP/list"
    run pfsm_extra_packages "$TMP/list" ""
    echo "$output" | grep -q "no longer read"
    ! echo "$output" | grep -qx "wireguard-tools"
}

@test "install_extra_package_list: first install creates an empty my_packages.list and the link to it" {
    source <(sed -n "/^install_extra_package_list() {/,/^}/p" "${BATS_TEST_DIRNAME}/../functions.sh")
    HOME="$TMP" run install_extra_package_list
    [ "$status" -eq 0 ]
    [ "$(readlink "$TMP/.config/pifinder_stellarmate/package.list.local")" = "$TMP/.config/pifinder_stellarmate/my_packages.list" ]
    [ -z "$(grep -v '^#' "$TMP/.config/pifinder_stellarmate/my_packages.list")" ]
}

@test "install_extra_package_list: never touches a filled file or another link" {
    source <(sed -n "/^install_extra_package_list() {/,/^}/p" "${BATS_TEST_DIRNAME}/../functions.sh")
    mkdir -p "$TMP/.config/pifinder_stellarmate"
    printf 'vim\n' > "$TMP/.config/pifinder_stellarmate/my_packages.list"
    ln -s "$TMP/elsewhere" "$TMP/.config/pifinder_stellarmate/package.list.local"
    HOME="$TMP" run install_extra_package_list
    [ "$(cat "$TMP/.config/pifinder_stellarmate/my_packages.list")" = "vim" ]
    [ "$(readlink "$TMP/.config/pifinder_stellarmate/package.list.local")" = "$TMP/elsewhere" ]
}
