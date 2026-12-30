#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# RyuKaeru dual boot for FroggerPro. Slot A Android, slot B Debian, NetHunter Pro or Alpine.
# Usage: flash-dualboot-clean.sh (--arch | --debian | --nethunter | --alpine | --ryu-dir DIR) [options]
#   --arch            Latest Ryu Arch (Arch Linux ARM / Plasma Mobile) bundle under local-builds/*/arch
#   --debian          Latest Debian 13 / Phosh bundle under local-builds/*/debian
#   --nethunter       Latest NetHunter Pro (Kali Rolling / Phosh) bundle under local-builds/*/nethunter
#   --alpine          Latest Alpine / postmarketOS bundle under RYU_ROOT/images
#   --ryu-dir DIR     Pin a bundle. Combine with a distro flag to require that OS.
#   --check           Offline preflight only (default). No adb or fastboot calls.
#   --slot-b-only     With --check, validate only the Slot B bundle (does not read Android out/).
#   --flash           Enable device operations after preflight and require confirmation.
#   --wipe            With --flash, erase Android userdata and metadata too.
#   --debug           Use Android vendor_boot-debug.img.
#   --boot-linux      Select slot B after flashing (default A).
#   --with-chroots    Run Android chroot setup after booting A.
# A flash replaces ALL of super, including Linux files, even without --wipe.
# Bundles with LAYOUT.txt = ryu_linux put Linux on the 55 GiB sda14 partition instead:
# super then holds Android only, and ryu_linux is overwritten (verify it afterwards with
# verify-ryu-linux.sh from Android slot a; the bootloader has dropped regions before).
# Selection never falls back to another distro. Check the printed path before flashing.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
OUT="$ROOT/out/target/product/FroggerPro"
HOST_BIN="${RYU_HOST_BIN:-$ROOT/out/host/linux-x86/bin}"
RYU_ROOT="${RYU_ROOT:-/run/media/reaper/FroggerPro/ryu-linux}"
RYU_DIR=""
DISTRO=auto
ACTION=""
export PATH="$PATH:/usr/sbin:/sbin"
fail() { echo "PREFLIGHT FAIL: $*" >&2; exit 1; }
ok()   { echo "  ok  $*"; }
FB="$(command -v fastboot || echo "$ROOT/out/host/linux-x86/bin/fastboot")"
ADB="$(command -v adb || echo "$ROOT/out/host/linux-x86/bin/adb")"
AVB="$HOST_BIN/avbtool"
LPMAKE="$HOST_BIN/lpmake"

DEBUG=0 WIPE=0 WITH_CHROOTS=0 BOOT_LINUX=0 SLOT_B_ONLY=0
while [ $# -gt 0 ]; do
    case "$1" in
        --arch|--debian|--nethunter|--alpine)
            [[ $DISTRO == auto ]] || fail "Choose exactly one Linux distribution"
            DISTRO=${1#--} ;;
        --check|--flash)
            [[ -z $ACTION ]] || fail "Choose either --check or --flash"
            ACTION=${1#--} ;;
        --debug)        DEBUG=1 ;;
        --wipe)         WIPE=1 ;;
        --with-chroots) WITH_CHROOTS=1 ;;
        --boot-linux)   BOOT_LINUX=1 ;;
        --slot-b-only)  SLOT_B_ONLY=1 ;;
        --ryu-dir)
            [[ -z $RYU_DIR && -n ${2:-} && $2 != --* ]] || fail "Specify --ryu-dir DIR once"
            RYU_DIR=$2; shift ;;
        -h|--help)      sed -n '5,/^set -euo/{ /^set -euo/!p; }' "$0"; exit 0 ;;
        *)              echo "Unknown option: $1" >&2; exit 2 ;;
    esac
    shift
done

[[ $DISTRO != auto || -n $RYU_DIR ]] || fail "Select --arch, --debian, --nethunter, --alpine or --ryu-dir DIR"
if [[ $ACTION != flash && $WIPE == 1 ]]; then
    fail "--wipe requires --flash. Use --check alone for an offline preflight."
fi
(( ! (WITH_CHROOTS && BOOT_LINUX) )) || fail "--with-chroots needs Android slot A active"
if (( SLOT_B_ONLY )) && [[ $ACTION == flash ]]; then
    fail "--slot-b-only is only valid with --check"
fi
args=("$DISTRO" "$RYU_ROOT" "$SCRIPT_DIR/local-builds")
[[ -z $RYU_DIR ]] || args+=(--directory "$RYU_DIR")
selection=$(python3 "$SCRIPT_DIR/dualboot_bundle.py" "${args[@]}") || exit 1
DISTRO=${selection%%$'\n'*}
RYU_DIR=${selection#*$'\n'}
case "$DISTRO" in
    arch)      LINUX_NAME="Ryu Arch (Arch Linux ARM / Plasma Mobile)" ;;
    debian)    LINUX_NAME="RyuKaeru Debian 13 / Phosh" ;;
    nethunter) LINUX_NAME="RyuKaeru NetHunter Pro (Kali Rolling / Phosh)" ;;
    alpine)    LINUX_NAME="RyuKaeru Alpine / postmarketOS" ;;
    *) fail "Unrecognized Linux selection" ;;
esac
LAYOUT=super
[[ -f $RYU_DIR/LAYOUT.txt ]] && LAYOUT=$(<"$RYU_DIR/LAYOUT.txt")
[[ $LAYOUT == super || $LAYOUT == ryu_linux ]] || fail "Unknown bundle layout: $LAYOUT"
RYU_LINUX_BYTES=$(python3 "$(dirname "${BASH_SOURCE[0]}")/ryu_linux_layout.py" --bytes) || fail "cannot read the ryu_linux geometry"
RYU_LINUX_GIB=$((RYU_LINUX_BYTES >> 30))
ok "$LINUX_NAME: image checksums, GPT and boot/root UUIDs verified (layout $LAYOUT)"
echo "  Slot B bundle: $RYU_DIR"
if [[ $LAYOUT == ryu_linux ]]; then
    # Geometry alone cannot prove that first boot will enroll LUKS.
    (
        scratch=$(mktemp -d)
        trap 'rm -rf -- "$scratch"' EXIT
        unpack=$HOST_BIN/unpack_bootimg
        "$unpack" --boot_img "$RYU_DIR/vendor_boot.img" --out "$scratch/vendor" >/dev/null
        "$unpack" --boot_img "$RYU_DIR/init_boot.img" --out "$scratch/init" >/dev/null
        shopt -s nullglob
        fragments=("$scratch/vendor"/vendor_ramdisk[0-9]*)
        (( ${#fragments[@]} == 1 )) || fail "Expected one slot B vendor ramdisk"
        python3 "$(dirname "${BASH_SOURCE[0]}")/slotb-crypt/ramdisk.py" --check \
            "${fragments[0]}" "$scratch/init/ramdisk"
    )
fi
# A public image has no password until solo/set-login.sh writes one into the owner's copy.
needs_password() { [[ -f $1/PUBLIC.txt ]] && LC_ALL=C grep -aqm1 'RYU-LOGIN-SLOT-' "$1/ryu_linux.simg"; }
if needs_password "$RYU_DIR"; then
    [[ $ACTION != flash ]] || fail "this image has no password yet; run set-login.sh on it first"
    echo "  NOTE: no password in this image yet; --flash will refuse it until set-login.sh has run"
fi

if (( ! SLOT_B_ONLY )); then
    echo "========================================================================"
    echo "  [1/3] Android Slot A Preflight (RyuKaeru)"
    echo "========================================================================"
    CHK_ARGS=(--check)
    [ "$DEBUG" -eq 1 ] && CHK_ARGS+=(--debug)
    "$SCRIPT_DIR/flash-lineage.sh" "${CHK_ARGS[@]}"
    echo
fi

echo "========================================================================"
echo "  [2/3] $LINUX_NAME Slot B Preflight ($RYU_DIR)"
echo "========================================================================"
[ -x "$AVB" ] || fail "avbtool missing ($AVB)"
if (( ! SLOT_B_ONLY )); then
    [ -x "$LPMAKE" ] || fail "lpmake missing ($LPMAKE)"
fi

rb_of() { "$AVB" info_image --image "$1" 2>/dev/null | sed -n 's/^ *Rollback Index: *//p' | head -n1; }
RB_RYU_VB="$(rb_of "$RYU_DIR/vbmeta.img")"
RB_RYU_BOOT="$(rb_of "$RYU_DIR/boot.img")"
[[ $RB_RYU_VB =~ ^[1-9][0-9]*$ ]] || fail "Invalid $LINUX_NAME vbmeta rollback index"
[ "$RB_RYU_VB" = "$RB_RYU_BOOT" ] || fail "$LINUX_NAME boot rollback ($RB_RYU_BOOT) != vbmeta ($RB_RYU_VB)"
if (( SLOT_B_ONLY )); then
    ok "$LINUX_NAME rollback indexes consistent ($RB_RYU_VB; Slot A out/ not checked in --slot-b-only mode)"
else
    RB_ANDROID="$(rb_of "$OUT/vbmeta.img")"
    [[ $RB_ANDROID =~ ^[1-9][0-9]*$ ]] || fail "Invalid Android rollback index"
    [ "$RB_RYU_VB" = "$RB_ANDROID" ]   || fail "$LINUX_NAME vbmeta rollback ($RB_RYU_VB) != Android ($RB_ANDROID) — use a matching bundle"
    [ "$RB_RYU_BOOT" = "$RB_ANDROID" ] || fail "$LINUX_NAME boot rollback ($RB_RYU_BOOT) != Android ($RB_ANDROID) — use a matching bundle"
    ok "$LINUX_NAME rollback indexes match Android ROM ($RB_ANDROID)"
fi

RYU_VB_INFO="$("$AVB" info_image --image "$RYU_DIR/vbmeta.img" 2>/dev/null || true)"
for desc in boot recovery vbmeta_system vbmeta_vendor dtbo init_boot pvmfw vendor_boot; do
    grep -qE "Partition Name: +${desc}$" <<< "$RYU_VB_INFO" \
        || fail "$LINUX_NAME vbmeta.img missing required descriptor: $desc"
done
(cd "$RYU_DIR" && "$AVB" verify_image --image vbmeta.img --follow_chain_partitions >/dev/null 2>&1) \
    || fail "$LINUX_NAME AVB chain verification failed"
ok "$LINUX_NAME AVB chain cryptographically verified (boot, recovery, vbmeta_system, vbmeta_vendor, dtbo, init_boot, pvmfw, vendor_boot)"

if (( SLOT_B_ONLY )); then
    if [[ $LAYOUT == ryu_linux ]]; then
        [ "$(stat -c %s "$RYU_DIR/ryu_linux.img")" -eq "$RYU_LINUX_BYTES" ] || fail "ryu_linux.img is not $RYU_LINUX_GIB GiB"
        [ -s "$RYU_DIR/ryu_linux.simg" ] || fail "missing ryu_linux.simg"
    fi
    echo
    echo "Slot B preflight passed (read-only)."
    exit 0
fi

echo
echo "========================================================================"
echo "  [3/3] super Partition Sizing (Android Slot A$([[ $LAYOUT == super ]] && echo ' + ryu_rootfs'))"
echo "========================================================================"
img_size() {
    local magic blk blks
    magic=$(od -An -tx4 -N4 "$1" | tr -d ' ')
    if [ "$magic" = ed26ff3a ]; then
        blk=$(od -An -tu4 -j12 -N4 "$1" | tr -d ' ')
        blks=$(od -An -tu4 -j16 -N4 "$1" | tr -d ' ')
        echo $(( blk * blks ))
    else
        stat -c %s "$1"
    fi
}

SUPER_DEV_SIZE=9663676416
GROUP_MAX=9659482112
LOGICAL=(system system_ext product vendor odm system_dlkm vendor_dlkm)
ANDROID_TOTAL=0
for p in "${LOGICAL[@]}"; do
    sz=$(img_size "$OUT/$p.img")
    [ "$sz" -gt 0 ] || fail "could not size $OUT/$p.img"
    ANDROID_TOTAL=$((ANDROID_TOTAL + sz))
done

if [[ $LAYOUT == ryu_linux ]]; then
    [ "$(stat -c %s "$RYU_DIR/ryu_linux.img")" -eq "$RYU_LINUX_BYTES" ] || fail "ryu_linux.img is not $RYU_LINUX_GIB GiB"
    [ -s "$RYU_DIR/ryu_linux.simg" ] || fail "missing ryu_linux.simg"
    RYU_PART_SIZE=0
else
    RYU_RAW_SIZE="$(stat -c %s "$RYU_DIR/ryu-linux-rootfs.img")"
    ALIGN=$((4 * 1024 * 1024))
    RYU_PART_SIZE=$(( ((RYU_RAW_SIZE + ALIGN - 1) / ALIGN) * ALIGN ))
fi
COMBINED_TOTAL=$((ANDROID_TOTAL + RYU_PART_SIZE))
FREE_BYTES=$((GROUP_MAX - COMBINED_TOTAL))

echo "  Android slot A logical total: $((ANDROID_TOTAL / 1048576)) MiB"
if [[ $LAYOUT == ryu_linux ]]; then
    echo "  $LINUX_NAME: ryu_linux partition ($RYU_LINUX_GIB GiB), not in super"
else
    echo "  $LINUX_NAME ryu_rootfs aligned: $((RYU_PART_SIZE / 1048576)) MiB"
fi
echo "  Combined super usage:         $((COMBINED_TOTAL / 1048576)) / $((GROUP_MAX / 1048576)) MiB ($((FREE_BYTES / 1048576)) MiB free)"
[ "$COMBINED_TOTAL" -le "$GROUP_MAX" ] || fail "combined super usage exceeds super capacity!"
ok "Android slot A$([[ $LAYOUT == super ]] && echo ' + ryu_rootfs') fit cleanly inside super"

if [[ $ACTION != flash ]]; then
    echo
    echo "== --flash would write (after checking the phone and asking you to confirm)"
    echo "  Slot A: RyuKaeru Android from $OUT"
    echo "  Slot B: $LINUX_NAME from $RYU_DIR"
    if [[ $LAYOUT == ryu_linux ]]; then
        echo "  Linux root: ryu_linux partition ($RYU_LINUX_BYTES bytes, $RYU_LINUX_GIB GiB) from ryu_linux.simg"
        echo "  super: Android slot A only"
        echo "  NOT checked offline: the phone must already have a $RYU_LINUX_GIB GiB ryu_linux partition."
    else
        echo "  Linux root: ryu_rootfs inside super from ryu-linux-rootfs.img"
    fi
    echo "  Active slot afterwards: $([ "$BOOT_LINUX" -eq 1 ] && echo 'b (Linux)' || echo 'a (Android)')"
    echo
    echo "== Dual-Boot Preflight PASSED (no changes made). =="
    exit 0
fi

echo
echo "== Device"
SERIAL="${ANDROID_SERIAL:-}"
if "$ADB" get-state >/dev/null 2>&1; then
    adb_serial="$("$ADB" get-serialno)" || fail "could not identify adb device"
    [ -n "$adb_serial" ] && [ "$adb_serial" != unknown ] || fail "adb returned unknown serial"
    [ -z "$SERIAL" ] || [ "$SERIAL" = "$adb_serial" ] || fail "adb device does not match ANDROID_SERIAL"
    SERIAL="$adb_serial"
    adb_product=$("$ADB" -s "$SERIAL" shell getprop ro.product.device </dev/null | tr -d '\r') ||
        fail "cannot identify Android device before reboot"
    [[ ${adb_product,,} == froggerpro ]] || fail "connected phone is not FroggerPro"
    echo "  adb device $SERIAL found, rebooting to bootloader..."
    "$ADB" -s "$SERIAL" reboot bootloader
fi
wait_fastboot() {
    local devices candidates=()
    for _ in $(seq 1 30); do
        devices="$("$FB" devices)" || fail "could not enumerate fastboot devices"
        mapfile -t candidates < <(awk -v serial="$SERIAL" '$2 == "fastboot" && (serial == "" || $1 == serial) { print $1 }' <<< "$devices")
        [ "${#candidates[@]}" -le 1 ] || fail "multiple fastboot devices found; set ANDROID_SERIAL"
        if [ "${#candidates[@]}" -eq 1 ]; then
            SERIAL="${candidates[0]}"
            return 0
        fi
        sleep 2
    done
    fail "no fastboot device found after waiting 60s"
}
wait_fastboot
fb() { "$FB" -s "$SERIAL" "$@"; }

PRODUCT="$(fb getvar product 2>&1 | tr -d '\r' | awk '/^product:/{print $2; exit}')"
[[ ${PRODUCT,,} == froggerpro ]] || fail "bootloader reports product '${PRODUCT:-none}', not FroggerPro"
UNLOCKED="$(fb getvar unlocked 2>&1 | tr -d '\r' | awk '/^unlocked:/{print $2; exit}')"
[ "$UNLOCKED" = yes ] || fail "bootloader is not unlocked (got '${UNLOCKED:-unknown}')"
TARGET_ACTIVE=a
[ "$BOOT_LINUX" -eq 1 ] && TARGET_ACTIVE=b
if [[ $LAYOUT == ryu_linux ]]; then
    part_size="$(fb getvar partition-size:ryu_linux 2>&1 | tr -d '\r' | awk '/^partition-size:ryu_linux:/{print $2; exit}')"
    [[ $part_size =~ ^(0[xX][a-fA-F0-9]{1,16}|[1-9][0-9]{0,17})$ && $((part_size)) -eq $RYU_LINUX_BYTES ]] \
        || fail "phone has no $RYU_LINUX_GIB GiB ryu_linux partition (got '${part_size:-none}'); repartition first (dualboot-45g/grow-55g/README.md)"
fi

echo
echo "About to CLEAN-FLASH dual-boot on device $SERIAL:"
echo "  - Slot A: RyuKaeru Android ($OUT)"
echo "  - Slot B: $LINUX_NAME           ($RYU_DIR)"
if [[ $LAYOUT == ryu_linux ]]; then
    echo "  - super:  Android slot A only ($((COMBINED_TOTAL / 1048576)) MiB)"
    echo "  - REPLACE: all existing Linux files on ryu_linux ($RYU_LINUX_GIB GiB, sda14) will be erased"
else
    echo "  - super:  Android slot A + ryu_rootfs ($((COMBINED_TOTAL / 1048576)) MiB)"
    echo "  - REPLACE: all existing Linux files on ryu_rootfs will be erased"
fi
echo "  - Active: slot $TARGET_ACTIVE"
if [ "$WIPE" -eq 1 ]; then
    echo "  - WIPE:   FORMAT userdata + metadata (ERASES ALL USER DATA!)"
else
    echo "  - WIPE:   no (--wipe not set; userdata preserved)"
fi
read -r -p "Continue flashing dualboot? [y/N]: " ans
case "$ans" in y|Y) ;; *) echo "aborted"; exit 1 ;; esac

VB_ANDROID=vendor_boot.img
[ "$DEBUG" -eq 1 ] && VB_ANDROID=vendor_boot-debug.img

SUPER="$OUT/super-dualboot.img"
echo "== Building combined $SUPER with lpmake"
lp_args=(
    --metadata-size 65536 --super-name super --metadata-slots 3 --virtual-ab
    --device "super:$SUPER_DEV_SIZE"
    --group "qualcomm_dynamic_partitions_a:$GROUP_MAX"
    --group "qualcomm_dynamic_partitions_b:$GROUP_MAX"
)
for p in "${LOGICAL[@]}"; do
    sz="$(img_size "$OUT/$p.img")"
    lp_args+=(
        --partition "${p}_a:readonly:${sz}:qualcomm_dynamic_partitions_a"
        --image "${p}_a=$OUT/$p.img"
        --partition "${p}_b:readonly:0:qualcomm_dynamic_partitions_b"
    )
done
if [[ $LAYOUT == super ]]; then
    lp_args+=(
        --partition "ryu_rootfs:none:${RYU_PART_SIZE}:default"
        --image "ryu_rootfs=$RYU_DIR/ryu-linux-rootfs.img"
    )
fi
"$LPMAKE" "${lp_args[@]}" --sparse --output "$SUPER" \
    || fail "lpmake could not build $SUPER; nothing has been flashed"

if [ "$WIPE" -eq 1 ]; then
    echo "== [1/5] Formatting userdata and metadata"
    fb -w
    fb erase metadata || fail "metadata erase failed after userdata wipe"
fi

echo "== [2/5] Flashing Slot A (Android) and Slot B ($LINUX_NAME) physical partitions"
for p in boot init_boot dtbo recovery vbmeta vbmeta_system vbmeta_vendor pvmfw; do
    fb flash "${p}_a" "$OUT/$p.img"
done
fb flash vendor_boot_a "$OUT/$VB_ANDROID"
for p in boot init_boot dtbo vendor_boot pvmfw vbmeta; do
    fb flash "${p}_b" "$RYU_DIR/$p.img"
done
for p in recovery vbmeta_system vbmeta_vendor; do
    fb flash "${p}_b" "$RYU_DIR/$p.img"
done
fb set_active "$TARGET_ACTIVE"

echo "== [3/5] Rebooting bootloader before super wipe/flash"
fb reboot bootloader
sleep 3
wait_fastboot

echo "== [4/5] Wiping and flashing super (Android Slot A$([[ $LAYOUT == super ]] && echo ' + ryu_rootfs'))"
fb erase super || echo "  note: bootloader declined erase super; overwriting via flash super"
fb flash super "$SUPER"

if [[ $LAYOUT == ryu_linux ]]; then
    echo "== [5/5] Flashing $LINUX_NAME root to ryu_linux ($RYU_LINUX_GIB GiB)"
    fb flash ryu_linux "$RYU_DIR/ryu_linux.simg"
fi
fb set_active "$TARGET_ACTIVE"

echo
echo "== Dual-Boot Clean Flash COMPLETE! Phone is in fastboot (slot $TARGET_ACTIVE active). =="
if [[ $LAYOUT == ryu_linux ]]; then
    echo "  NEXT: boot Android (slot a), then verify the $RYU_LINUX_GIB GiB partition before using slot b:"
    echo "        frogger-build/verify-ryu-linux.sh $RYU_DIR            (read-only)"
    echo "        frogger-build/verify-ryu-linux.sh $RYU_DIR --repair   (rewrites only bad chunks)"
fi
echo "  Boot active slot ($TARGET_ACTIVE):  fastboot -s $SERIAL reboot"
echo "  Boot RyuKaeru (slot A): fastboot -s $SERIAL set_active a && fastboot -s $SERIAL reboot"
echo "  Boot $LINUX_NAME   (slot B): fastboot -s $SERIAL set_active b && fastboot -s $SERIAL reboot"


if [ "$WITH_CHROOTS" -eq 1 ] && [ "$TARGET_ACTIVE" = a ]; then
    echo
    echo "== Waiting for RyuKaeru Android to boot for Kali + BlackArch chroot setup"
    ANDROID_SERIAL="$SERIAL" "$ROOT/frogger-build/finish-chroots.sh" chroots
fi
