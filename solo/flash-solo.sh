#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Install a Linux bundle on FroggerPro. LAYOUT.txt says which kind it is:
#   solo-userdata  Linux alone, inside userdata, on the stock partition table
#   ryu_linux      next to Android, on a phone that already has the 55 GiB ryu_linux partition
#   flash-solo.sh BUNDLE             offline check (default). No adb or fastboot calls.
#   flash-solo.sh BUNDLE --login     public images only: choose the password (--flash asks too)
#   flash-solo.sh BUNDLE --flash     solo ERASES all Android data; dual boot replaces Linux. Asks first.
#   flash-solo.sh BUNDLE --verify    from slot a's recovery with adb root: hash the Linux partition (read-only)
#   flash-solo.sh BUNDLE --repair    same, then rewrite only the chunks that differ. Asks first.
# The partition table, slot a and super are never written.
# --verify and --repair only make sense before the first start, which encrypts Linux.
# The bootloader has dropped regions of large flashes, so always --verify before booting Linux.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# Published bundles carry their own avbtool; in the build tree it comes from the Android build.
AVB=$HERE/avbtool
[[ -f $AVB ]] || AVB=$(dirname "$(dirname "$HERE")")/out/host/linux-x86/bin/avbtool
fail() { echo "STOPPED: $*" >&2; exit 1; }
[[ $# -ge 1 && $# -le 2 && -d $1 ]] || { sed -n '5,16p' "$0"; exit 2; }
B=$(cd "$1" && pwd)
mode=${2:---check}
case $mode in --check|--login|--flash|--verify|--repair) ;; *) fail "unknown option $mode" ;; esac
layout=$(cat "$B/LAYOUT.txt" 2>/dev/null) || layout=
case $layout in
    solo-userdata) PART=userdata LAST=999999 PHRASE="ERASE ANDROID DATA" ;;
    # Chunks from 480 on (30 GiB) belong to the owner's shared volume: never read or rewrite them.
    ryu_linux) PART=ryu_linux LAST=479 PHRASE="REPLACE LINUX" ;;
    *) fail "$B is not a Linux bundle for this installer" ;;
esac
CHUNK=67108864
if [[ -f $B/$PART.img ]]; then BYTES=$(stat -c %s "$B/$PART.img")
else BYTES=$(($(wc -l < "$B/$PART.img.chunks") * CHUNK)); fi
BOOT=(boot init_boot vendor_boot dtbo pvmfw recovery vbmeta_system vbmeta_vendor vbmeta)

echo "== Bundle: $B"
for f in "${BOOT[@]/%/.img}" "$PART.simg" "$PART.img.chunks"; do
    grep -q " $f\$" "$B/SHA256SUMS" || fail "$f has no checksum"
done
(cd "$B" && sha256sum -c --quiet SHA256SUMS) || fail "checksum mismatch"
(cd "$B" && "$AVB" verify_image --image vbmeta.img --follow_chain_partitions >/dev/null) ||
    fail "boot chain does not verify"
echo "   checksums and signed boot chain OK"
[[ $mode != --check ]] || { echo "Offline check passed. Nothing was sent to a phone."; exit 0; }

# A public image has no password. Put the owner's own one in before the first flash.
set_login() {
    local one two hash
    [[ $(python3 "$HERE/login_slot.py" --status "$B") == empty ]] || { echo "   login already chosen"; return; }
    echo "== Choose the password for the Linux user (digits work best on the lock screen)"
    read -r -s -p "Password: " one; echo
    read -r -s -p "Again:    " two; echo
    [[ ${#one} -ge 6 ]] || fail "use at least 6 characters"
    [[ $one == "$two" ]] || fail "the two passwords differ"
    hash=$(openssl passwd -6 -stdin <<< "$one")
    python3 "$HERE/login_slot.py" "$B" <<< "$hash" || fail "cannot write the login"
}
if [[ $mode == --login ]]; then
    [[ -f $B/PUBLIC.txt ]] || fail "this image already has its login"
    set_login
    exit 0
fi

if [[ $mode == --flash ]]; then
    mapfile -t ids < <(fastboot devices | awk '$2 == "fastboot" {print $1}')
    [[ ${#ids[@]} -eq 1 ]] || fail "need exactly one phone in bootloader mode, found ${#ids[@]}"
    fb() { fastboot -s "${ids[0]}" "$@"; }
    var() { fb getvar "$1" 2>&1 | tr -d '\r' | sed -n "s/^$1: *//p" | head -n1; }
    product=$(var product)
    [[ ${product,,} == froggerpro ]] || fail "bootloader reports product '${product:-none}', not FroggerPro"
    [[ $(var unlocked) == yes ]] || fail "bootloader is locked"
    size=$(var "partition-size:$PART")
    if [[ $PART == ryu_linux ]]; then
        [[ $size =~ ^(0x)?[0-9a-fA-F]+$ ]] && ((16#${size#0x} == BYTES)) ||
            fail "phone has no 55 GiB ryu_linux partition (got '${size:-none}'). Run ./repartition.sh first (it erases the phone), or use the solo download"
    else
        [[ $size =~ ^(0x)?[0-9a-fA-F]+$ ]] || fail "cannot read the userdata size"
        ((16#${size#0x} >= BYTES)) || fail "userdata ($size) is smaller than the image"
        # Early boot always prefers ryu_linux, so Linux in userdata would never start there.
        old=$(var partition-size:ryu_linux)
        [[ -z $old || $old == 0x0 ]] || fail "phone still has a ryu_linux partition; run ./repartition.sh --undo first (it erases the phone)"
    fi
    echo "== Phone ${ids[0]} ($product), active slot $(var current-slot)"
    if [[ $PART == userdata ]]; then
        echo "   ERASES userdata: every app, photo and file on the phone"
    else
        echo "   REPLACES the Linux system on ryu_linux and all files in it. Android and its data stay."
    fi
    echo "   Writes slot b:   ${BOOT[*]}"
    echo "   Default OS:      Linux (slot b)"
    read -r -p "Type $PHRASE to continue: " a
    [[ $a == "$PHRASE" ]] || fail "not confirmed; nothing written"
    [[ ! -f $B/PUBLIC.txt ]] || set_login
    for p in "${BOOT[@]}"; do fb flash "${p}_b" "$B/$p.img"; done
    [[ $PART != userdata ]] || fb erase userdata
    fb flash "$PART" "$B/$PART.simg"
    fb set_active b
    # Slot b's vendor_boot has no recovery ramdisk, so recovery loops there. Slot a's works.
    # Never let slot a boot Android normally here: it could format userdata.
    echo "Written. To check it before the first start, use slot a's recovery (slot b has none):"
    echo "  fastboot set_active a && fastboot reboot recovery"
    echo "  $0 $B --verify"
    echo "  adb reboot bootloader, then: fastboot set_active b && fastboot reboot"
    exit 0
fi

[[ $(adb get-state 2>/dev/null || true) == recovery ]] || fail "boot slot a's recovery first (slot b cannot start one)"
[[ $(adb shell id -u | tr -d '\r') == 0 ]] || fail "recovery has no adb root (try: adb root)"
DEV=$(adb shell readlink -f "/dev/block/by-name/$PART" | tr -d '\r')
[[ $DEV == /dev/block/* ]] || fail "cannot find $PART"
[[ $(adb shell blockdev --getsize64 "$DEV" | tr -d '\r') -ge $BYTES ]] || fail "$PART is too small"
mounts=$(adb shell cat /proc/mounts | tr -d '\r')
[[ -n $mounts ]] || fail "cannot read the mount list"
awk -v d="$DEV" -v p="$PART" '$1 == d || (p == "userdata" && $2 == "/data") {f = 1} END {exit !f}' <<< "$mounts" && fail "$PART is mounted in recovery"
hash_phone() {
    local idx
    for idx in "$@"; do [[ $idx =~ ^[0-9]+$ ]] || fail "invalid chunk index: $idx"; done
    adb shell "for n in $*; do printf '%s ' \$n; dd if=$DEV bs=4194304 skip=\$((n*16)) count=16 2>/dev/null | sha256sum | cut -d' ' -f1; done" </dev/null | tr -d '\r'
}
# Empty chunks are never written and never read by the filesystem: skip them.
zero=$(head -c 67108864 /dev/zero | sha256sum | cut -d' ' -f1)
mapfile -t want < <(awk -v z="$zero" -v last="$LAST" '$2 != z && $1 <= last' "$B/$PART.img.chunks")
echo "== Hashing ${#want[@]} chunks on the phone (several minutes)"
bad=()
for ((i = 0; i < ${#want[@]}; i += 40)); do
    part=("${want[@]:i:40}")
    got=$(hash_phone "${part[@]%% *}")
    for line in "${part[@]}"; do grep -qxF "$line" <<< "$got" || bad+=("${line%% *}"); done
done
if [[ ${#bad[@]} -eq 0 ]]; then echo "All chunks match. Safe to boot Linux."; exit 0; fi
echo "${#bad[@]} chunks differ: ${bad[*]}"
# Chunks holding both data and unwritten gaps can differ harmlessly; rewriting them is safe.
[[ $mode == --repair ]] || { echo "Read-only run. Use --repair to rewrite them."; exit 1; }
read -r -p "Rewrite ${#bad[@]} chunks of $PART? Type REPAIR: " a
[[ $a == REPAIR ]] || fail "not confirmed"
if [[ ! -f $B/$PART.img ]]; then
    command -v simg2img >/dev/null || fail "need simg2img (package android-tools or android-sdk-libsparse-utils)"
    echo "== Unpacking $PART.simg once"
    simg2img "$B/$PART.simg" "$B/$PART.img.tmp" && mv "$B/$PART.img.tmp" "$B/$PART.img"
fi
for n in "${bad[@]}"; do
    # Recovery's dd (toybox) has no iflag=fullblock; the hash below checks every chunk.
    dd if="$B/$PART.img" bs=4194304 skip=$((n * 16)) count=16 status=none |
        adb exec-in "dd of=$DEV bs=1048576 seek=$((n * 64)) conv=notrunc,fsync 2>&1"
    adb shell "echo 3 >/proc/sys/vm/drop_caches" </dev/null
    grep -qxF "$(hash_phone "$n")" "$B/$PART.img.chunks" || fail "chunk $n still differs"
    echo "  chunk $n repaired"
done
echo "All chunks match. Safe to boot Linux."
