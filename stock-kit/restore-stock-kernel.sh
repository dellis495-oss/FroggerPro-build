#!/usr/bin/env bash
# Put Nothing's own kernel set, recovery and verified vbmeta back (stock/ images): boot,
# init_boot, vendor_boot, dtbo and recovery from the bootloader, vendor_dlkm and system_dlkm from
# stock recovery's fastbootd (it runs again once stock boot and vendor_boot are back), then
# vbmeta with verification on, last, once every image it checks is stock again.
# Ends in the bootloader.
set -euo pipefail
cd "$(dirname "$0")"
. ./kit.env
FB="${FASTBOOT:-fastboot}"; ADB="${ADB:-adb}"
die() { echo "ERROR: $*" >&2; exit 1; }
var() { "$FB" getvar "$1" 2>&1 | tr -d '\r' | awk -v k="$1:" '$1 == k {print $2}'; }
STEP="checking the kit"
trap 'echo "ERROR: failed while $STEP" >&2' ERR
sha256sum -c --quiet SHA256SUMS || die "kit files do not match SHA256SUMS"

if "$ADB" get-state >/dev/null 2>&1; then "$ADB" reboot bootloader; fi
STEP="checking the phone"
[ "$(var is-userspace)" = no ] || "$FB" reboot bootloader
SLOT=$(var current-slot)
case "$SLOT" in a|b) ;; *) die "could not read the current slot (got '$SLOT')" ;; esac
echo "Restoring stock $STOCK_BUILD kernel set on slot $SLOT."
read -r -p "Type RESTORE to continue: " a; [ "$a" = RESTORE ] || exit 1

STEP="flashing from the bootloader"
for p in boot init_boot vendor_boot dtbo recovery; do
    "$FB" flash "${p}_$SLOT" "stock/$p.img"
done

STEP="starting fastbootd"
"$FB" reboot fastboot || true
[ "$(var is-userspace)" = yes ] || die "stock recovery's fastbootd did not come up. The phone is in \
the bootloader with Nothing's kernel set but the kit's vendor_dlkm and system_dlkm: flash stock \
$STOCK_BUILD with its flash_all.sh."
STEP="flashing from fastbootd"
"$FB" flash "vendor_dlkm_$SLOT" stock/vendor_dlkm.img
"$FB" flash "system_dlkm_$SLOT" stock/system_dlkm.img

STEP="restoring verified vbmeta"
"$FB" reboot bootloader
"$FB" flash "vbmeta_$SLOT" stock/vbmeta.img
echo
echo "Done. Phone is in the bootloader (slot $SLOT) with stock's kernel set. Run: $FB reboot"
