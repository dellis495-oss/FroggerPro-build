#!/usr/bin/env bash
# Add the KernelSU-Next manager to the ROM: copies ksunext/ into the device tree and adds it
# to PRODUCT_PACKAGES. Safe to re-run. Then rebuild (brunch) and flash.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
DEV=/mnt/frogger/FroggerPro/device/nothing/FroggerPro
[ -d "$DEV" ] || { echo "no $DEV"; exit 1; }
if [ -e "$DEV/ksunext/Android.bp" ] && ! cmp -s "$HERE/files/ksunext/Android.bp.staged" "$DEV/ksunext/Android.bp"; then
    echo "$DEV/ksunext exists and differs; not overwriting. Compare: diff -r $HERE/files/ksunext $DEV/ksunext"; exit 1
fi
mkdir -p "$DEV/ksunext"
cp -p "$HERE/files/ksunext/"* "$DEV/ksunext/"
mv "$DEV/ksunext/Android.bp.staged" "$DEV/ksunext/Android.bp"
if ! grep -q 'frogger_ksunext_manager' "$DEV/device.mk"; then
    cat >> "$DEV/device.mk" <<'MK'

# KernelSU-Next manager (ksunext/): shipped in /system_ext/etc/froggerpro and installed into
# /data/app after boot, the only place KernelSU-Next accepts a manager from.
PRODUCT_PACKAGES += frogger_ksunext_manager
MK
fi
echo "done: $DEV/ksunext, device.mk: $(grep -c frogger_ksunext_manager "$DEV/device.mk") reference(s)"
