#!/bin/bash
# After a SMOS update on a Pi, before the reboot: post-update (boot configuration, labels, extra packages, WireGuard)
# and then the restore, in this order - Axel 2026-12-06: "post update UND restore UND Check VOR dem Reboot". Started by
# the Control Center's card while a new @system-* is staged (2026-12-07); can also be run by hand:
#   bash ~/PiFinder_Stellarmate/bin/smos_before_reboot.sh
# The restore does not start when the post-update failed: rebooting then could leave the device unable to boot.
dir="$(dirname "$(realpath "$0")")"
echo "=== Step 1 of 2: post-update (smos-post-update.sh) ==="
if ! sudo -n bash "${dir}/smos-post-update.sh"; then
    echo "!! The post-update failed (see above). The restore was not started. Do not reboot until this is fixed."
    exit 1
fi
echo ""
echo "=== Step 2 of 2: restore (restore_after_smos_update.sh) ==="
bash "${dir}/restore_after_smos_update.sh"
rc=$?
echo ""
[ "${rc}" -eq 0 ] && echo "=== Both steps done. Reboot through StellarMate Tools. ===" || echo "!! The restore ended with code ${rc} (see above)."
exit "${rc}"
