#!/bin/bash
# After a SMOS update on a Pi, before the reboot: the post-update fixes the boot configuration of the new, not yet
# running system (cmdline.txt, its template, fstab -> UUIDs; WireGuard offline), so the device boots again (issue #561).
# Started by the Control Center's card while a new @system-* is staged (2026-12-07); can also be run by hand:
#   bash ~/PiFinder_Stellarmate/bin/smos_before_reboot.sh
# The restore (restore_after_smos_update.sh) is NOT run here: it writes into the running system, i.e. the old one the
# reboot replaces (Axel 2026-12-07, Pi 5: PiFinder, Control Center and INDI drivers were missing in @system-2.5.0 after
# a restore before the reboot). It runs after the reboot.
dir="$(dirname "$(realpath "$0")")"
echo "=== Post-update before the reboot (smos-post-update.sh) ==="
if ! sudo -n bash "${dir}/smos-post-update.sh"; then
    echo "!! The post-update failed (see above). Do not reboot until this is fixed."
    exit 1
fi
echo ""
echo "=== Done. Reboot through StellarMate Tools; after the reboot run the restore (Control Center or restore_after_smos_update.sh). ==="
