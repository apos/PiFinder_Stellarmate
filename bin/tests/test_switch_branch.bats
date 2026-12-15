#!/usr/bin/env bats
# bin/switch_branch.sh: the requested branch follows the branch of the same name on origin.
#
# Found live on a Pi 5 (2026-12-08, #820): the local branch "dev" tracked origin/main. An update with --branch=dev ended
# without a warning and left the old code, because the switch was a no-op and the self-update followed origin/main.
#
# All repositories live in a temporary folder, nothing of the real checkout is touched.

git_q() { git -c user.name=t -c user.email=t@example.invalid "$@" >/dev/null 2>&1; }

setup() {
    SRC="${BATS_TEST_TMPDIR}/src"
    REPO="${BATS_TEST_TMPDIR}/repo"
    git_q init -b main "${SRC}"
    git_q -C "${SRC}" commit --allow-empty -m main
    git_q -C "${SRC}" branch dev
    git_q clone "${SRC}" "${REPO}"
    source "${BATS_TEST_DIRNAME}/../switch_branch.sh"
    source "${BATS_TEST_DIRNAME}/../self_update.sh"
}

new_commit_on_dev() {
    git_q -C "${SRC}" checkout dev
    git_q -C "${SRC}" commit --allow-empty -m "newer dev"
}

head_of() { git -C "$1" rev-parse "$2"; }

@test "branch switch: local dev that tracks origin/main follows origin/dev afterwards" {
    git_q -C "${REPO}" checkout -b dev origin/main
    git_q -C "${REPO}" branch --set-upstream-to=origin/main dev
    new_commit_on_dev
    switch_pifinder_stellarmate_branch "${REPO}" dev
    [ "$(git -C "${REPO}" rev-parse --abbrev-ref '@{u}')" = "origin/dev" ]
    git_q -C "${REPO}" pull --ff-only
    [ "$(head_of "${REPO}" HEAD)" = "$(head_of "${SRC}" dev)" ]
}

@test "branch switch: the same when dev exists but another branch is checked out" {
    git_q -C "${REPO}" branch dev origin/main
    git_q -C "${REPO}" branch --set-upstream-to=origin/main dev
    new_commit_on_dev
    switch_pifinder_stellarmate_branch "${REPO}" dev
    [ "$(git -C "${REPO}" rev-parse --abbrev-ref '@{u}')" = "origin/dev" ]
    [ "$(head_of "${REPO}" HEAD)" = "$(head_of "${SRC}" dev)" ]
}

@test "branch switch: a branch that only exists locally keeps its upstream and does not fail" {
    git_q -C "${REPO}" checkout -b local-only
    run switch_pifinder_stellarmate_branch "${REPO}" local-only
    [ "$status" -eq 0 ]
}
