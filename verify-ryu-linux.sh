#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Verify the 55 GiB ryu_linux partition (sda14) against a bundle, from Android slot a.
# The FroggerPro bootloader has dropped regions of large sparse flashes (2026-12-17:
# 16 regions blank), so check after every `fastboot flash ryu_linux`.
#   verify-ryu-linux.sh BUNDLE             read-only: hash every 64 MiB chunk on the phone
#   verify-ryu-linux.sh BUNDLE --repair    rewrite only mismatched chunks (asks first)
# Needs: Android booted, adb authorised, root via su (KernelSU), ryu_linux not mounted.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ADB="$(command -v adb || echo "$ROOT/out/host/linux-x86/bin/adb")"
BUNDLE=${1:?usage: $0 BUNDLE [--repair]}
REPAIR=0
case "${2:-}" in '') ;; --repair) REPAIR=1 ;; *) echo "unknown option: $2" >&2; exit 2 ;; esac
IMG=$BUNDLE/ryu_linux.img
SUMS=$IMG.chunks
CHUNK=$((64 * 1024 * 1024))
BYTES=$(python3 "$(dirname "${BASH_SOURCE[0]}")/ryu_linux_layout.py" --bytes)
GIB=$((BYTES >> 30))
COUNT=$((BYTES / CHUNK))
DEV=/dev/block/by-name/ryu_linux

fail() { echo "VERIFY FAIL: $*" >&2; exit 1; }
[[ $(<"$BUNDLE/LAYOUT.txt") == ryu_linux ]] 2>/dev/null || fail "$BUNDLE is not a ryu_linux bundle"
[[ -f $IMG && $(stat -c %s "$IMG") -eq $BYTES && -f $SUMS ]] || fail "missing $IMG or $SUMS"
[[ $(wc -l < "$SUMS") -eq $COUNT ]] || fail "$SUMS should list $COUNT chunks"
[[ $("$ADB" get-state 2>/dev/null) == device ]] || fail "no Android device over adb (boot slot a)"
su() { "$ADB" shell "su -c '$1'" | tr -d '\r'; }
[[ $(su "id -u") == 0 ]] || fail "no root over adb (allow Shell in KernelSU)"
[[ $(su "blockdev --getsize64 $DEV") == "$BYTES" ]] || fail "$DEV is missing or not $GIB GiB"
su "grep -q \$(readlink -f $DEV) /proc/mounts" && fail "$DEV is mounted on the phone"

hash_on_phone() {  # args: chunk numbers; prints "n sha256"
    su "for n in $*; do printf \"%s \" \$n; dd if=$DEV bs=4194304 skip=\$((n*16)) count=16 2>/dev/null | sha256sum | cut -d\" \" -f1; done"
}
echo "Hashing $COUNT chunks of $DEV on the phone (reads $GIB GiB, several minutes)…"
phone=$(hash_on_phone $(seq 0 $((COUNT - 1))))
bad=$(join <(sort -k1,1 "$SUMS") <(sort -k1,1 <<< "$phone") | awk '$2 != $3 {print $1}' | sort -n)
[[ $(wc -l <<< "$phone") -eq $COUNT ]] || fail "phone returned $(wc -l <<< "$phone") of $COUNT chunk hashes"
if [[ -z $bad ]]; then
    echo "ryu_linux matches $IMG in all $COUNT chunks."
    exit 0
fi
echo "Mismatched chunks ($(wc -w <<< "$bad")): $(tr '\n' ' ' <<< "$bad")"
(( REPAIR )) || { echo "Read-only run. Re-run with --repair to rewrite only these chunks."; exit 1; }
read -r -p "Rewrite $(wc -w <<< "$bad") chunk(s) of $DEV on the phone? Type REPAIR: " ans
[[ $ans == REPAIR ]] || { echo "aborted"; exit 1; }
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
for n in $bad; do
    dd if="$IMG" of="$tmp/chunk" bs=4194304 skip=$((n * 16)) count=16 status=none
    "$ADB" push -q "$tmp/chunk" /data/local/tmp/ryu-chunk
    su "dd if=/data/local/tmp/ryu-chunk of=$DEV bs=4194304 seek=$((n*16)) conv=notrunc,fsync 2>/dev/null; rm -f /data/local/tmp/ryu-chunk"
    want=$(awk -v n="$n" '$1 == n {print $2}' "$SUMS")
    got=$(hash_on_phone "$n" | awk '{print $2}')
    [[ $got == "$want" ]] || fail "chunk $n still differs after rewrite"
    echo "  chunk $n repaired"
done
echo "All mismatched chunks rewritten and verified."
