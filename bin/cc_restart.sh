#!/usr/bin/env bash
# Restart the Control Center in the middle of a run when this run changed the Control Center's own code (2026-12-07, Axel:
# after the self-update the Control Center must load the new version right away, and the run must show again by itself).
#
# Usage: source this, then call   pfsm_restart_cc_if_code_changed "$SCRIPT_DIR"
# after the branch switch and the self-update. Does something only when all of this holds:
#   - the run was started by a Control Center that can pick a run up again (PFSM_CC_REATTACH=1, set by server.py _start_run:
#     it writes the run's output into a file, not a pipe, and finds the run again after its restart),
#   - that Control Center told which code it loaded (PFSM_CC_CODE_HEAD) and the checkout is now another commit,
#   - something under gui_installer/ differs between the two commits,
#   - this run has not restarted it already (PFSM_CC_RESTARTED, the setup re-executes itself for the venv).
# A Control Center older than this never sets PFSM_CC_REATTACH: it keeps reading the run through a pipe, which a restart would
# break, so then nothing happens here and it restarts after the run as before.
# The marker line tells the Control Center (still the old process) to show its restart overlay; the short wait gives the page
# one poll to see it. KillMode=process in pifinder-control-center.service keeps this run alive across the restart.

PFSM_CC_RESTART_MARKER="###CC_RESTART###"

pfsm_restart_cc_if_code_changed() {
    local repo_dir="$1" head
    [ "${PFSM_CC_REATTACH:-}" = "1" ] || return 0
    [ -z "${PFSM_CC_RESTARTED:-}" ] || return 0
    [ -n "${PFSM_CC_CODE_HEAD:-}" ] || return 0
    head="$(git -C "$repo_dir" rev-parse HEAD 2>/dev/null)" || return 0
    [ -n "$head" ] && [ "$head" != "$PFSM_CC_CODE_HEAD" ] || return 0
    if git -C "$repo_dir" diff --quiet "$PFSM_CC_CODE_HEAD" "$head" -- gui_installer/ 2>/dev/null; then
        return 0
    fi
    export PFSM_CC_RESTARTED=1
    echo "🔄 The Control Center's code changed (${PFSM_CC_CODE_HEAD:0:8} -> ${head:0:8}) - restarting it to load the new version. This run continues."
    echo "$PFSM_CC_RESTART_MARKER"
    sleep 3
    if ! sudo -n systemctl restart --no-block pifinder-control-center.service; then
        echo "⚠️  Could not restart the Control Center - it loads the new version after this run."
    fi
    return 0
}
