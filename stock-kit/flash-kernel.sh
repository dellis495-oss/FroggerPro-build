#!/usr/bin/env bash
# Put the Ryū KaeruOS kernel set on a phone running stock Nothing OS, all from the bootloader:
# vbmeta (verification off), boot, init_boot, vendor_boot, dtbo, recovery, then one super image
# holding stock's odm, product, system, system_ext and vendor with our vendor_dlkm and system_dlkm.
# No fastbootd: it lives in recovery, which runs on boot's kernel with vendor_boot's modules, and
# neither stock recovery nor the ROM's OrangeFox came up that way on stock (2026-12-05).
# The super image is built (lpmake) and stock's images checked BEFORE anything is flashed. It
# holds the current slot only, so the other slot's logical partitions end up empty.
# Run right after flashing stock and BEFORE setting the phone up: switching vbmeta
# verification can make /data unreadable on some bootloaders, and fresh data has nothing to lose.
# Ends in the bootloader; nothing reboots into Android on its own. Undo with ./restore-stock-kernel.sh.
set -euo pipefail
cd "$(dirname "$0")"
KIT_DIR=$PWD
. ./kit.env
FB="${FASTBOOT:-fastboot}"; ADB="${ADB:-adb}"
die() { echo "ERROR: $*" >&2; exit 1; }
var() { "$FB" getvar "$1" 2>&1 | tr -d '\r' | awk -v k="$1:" '$1 == k {print $2}'; }
STEP="checking the kit"
SUPER=""
trap 'echo "ERROR: failed while $STEP" >&2' ERR
trap '[ -z "$SUPER" ] || rm -f "$SUPER"' EXIT
sha256sum -c --quiet SHA256SUMS || die "kit files do not match SHA256SUMS"
[ -x "$LPMAKE" ] || die "lpmake not found at $LPMAKE (kit.env LPMAKE)"

STEP="checking stock's logical images in $STOCK_IMAGES"
echo "Checking stock's logical images in $STOCK_IMAGES ..."
(cd "$STOCK_IMAGES" && sha256sum -c --quiet "$KIT_DIR/stock-logical.sha256") \
    || die "stock's logical images in $STOCK_IMAGES are not the ones this kit was made for; nothing flashed"

if "$ADB" get-state >/dev/null 2>&1; then
    b=$("$ADB" shell getprop ro.build.display.id | tr -d '\r')
    case "$b" in *"$STOCK_BUILD"*) echo "phone runs $b" ;; *) die "phone runs '$b', this kit is for $STOCK_BUILD" ;; esac
    "$ADB" reboot bootloader
else
    echo "No adb device. Make sure the phone is on stock $STOCK_BUILD."
fi
STEP="checking the phone"
[ "$(var is-userspace)" = no ] || "$FB" reboot bootloader
[ "$(var unlocked)" = yes ] || die "bootloader is locked"
SLOT=$(var current-slot)
case "$SLOT" in a|b) OTHER=$([ "$SLOT" = a ] && echo b || echo a) ;; *) die "could not read the current slot (got '$SLOT')" ;; esac

# Size of the partition an image fills: Android sparse images (magic 0xed26ff3a) expand to
# total_blks (u32 at offset 16) * blk_sz (u32 at offset 12).
img_size() {
    if [ "$(od -An -tx4 -N4 "$1" | tr -d ' ')" = ed26ff3a ]; then
        echo $(( $(od -An -tu4 -j12 -N4 "$1" | tr -d ' ') * $(od -An -tu4 -j16 -N4 "$1" | tr -d ' ') ))
    else
        stat -c %s "$1"
    fi
}
STEP="building the super image"
SUPER="$KIT_DIR/super-flash-$SLOT.img"
echo "Building $SUPER (slot $SLOT; nothing flashed yet) ..."
args=(--metadata-size 65536 --super-name super --metadata-slots 3 --virtual-ab
      --device super:9663676416
      --group "qualcomm_dynamic_partitions_$SLOT:9659482112"
      --group "qualcomm_dynamic_partitions_$OTHER:9659482112")
for p in odm product system system_ext vendor vendor_dlkm system_dlkm; do
    case "$p" in *_dlkm) img="$KIT_DIR/kernel/$p.img" ;; *) img="$STOCK_IMAGES/$p.img" ;; esac
    args+=(--partition "${p}_$SLOT:readonly:$(img_size "$img"):qualcomm_dynamic_partitions_$SLOT"
           --image "${p}_$SLOT=$img"
           --partition "${p}_$OTHER:readonly:0:qualcomm_dynamic_partitions_$OTHER")
done
"$LPMAKE" "${args[@]}" --sparse --output "$SUPER" > "$KIT_DIR/lpmake.log" 2>&1 \
    || die "lpmake could not build the super image (see lpmake.log); nothing flashed"

echo "Flashing kernel $KREL to slot $SLOT, and super (slot $OTHER's logical partitions end up empty)."
read -r -p "Type FLASH to continue: " a; [ "$a" = FLASH ] || exit 1

STEP="flashing from the bootloader"
"$FB" flash "vbmeta_$SLOT" kernel/vbmeta-disabled.img
for p in boot init_boot vendor_boot dtbo recovery; do
    "$FB" flash "${p}_$SLOT" "kernel/$p.img"
done
STEP="flashing super from the bootloader"
"$FB" flash super "$SUPER"
echo
echo "Done. Phone is in the bootloader (slot $SLOT). Run: $FB reboot"
echo "Check after boot: adb shell uname -r   (expect $KREL)"
