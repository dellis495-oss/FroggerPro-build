#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Verify the 55 GiB ryu_linux partition (sda14) against a bundle, from Android slot a.
# The FroggerPro bootloader has dropped regions of large sparse flashes (2026-12-17:
# 16 regions blank), so check after every `fastboot flash ryu_linux`.
#   verify-ryu-linux.sh BUNDLE             read-only: hash every 64 MiB chunk on the phone
#   verify-ryu-linux.sh BUNDLE --repair    only before Linux first boot (asks first)
# Needs: Android booted, adb authorised, root via su (KernelSU), ryu_linux not mounted.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ADB="$(command -v adb || echo "$ROOT/out/host/linux-x86/bin/adb")"
BUNDLE=${1:?usage: $0 BUNDLE [--repair]}
[[ $# -le 2 ]] || { echo "unexpected extra arguments" >&2; exit 2; }
REPAIR=0
case "${2:-}" in '') ;; --repair) REPAIR=1 ;; *) echo "unknown option: $2" >&2; exit 2 ;; esac
IMG=$BUNDLE/ryu_linux.img
SIMG=$BUNDLE/ryu_linux.simg
SUMS=$IMG.chunks
CHUNK=$((64 * 1024 * 1024))
BYTES=$(python3 "$(dirname "${BASH_SOURCE[0]}")/ryu_linux_layout.py" --bytes)
GIB=$((BYTES >> 30))
COUNT=$((BYTES / CHUNK))
DEV=/dev/block/by-name/ryu_linux

fail() { echo "VERIFY FAIL: $*" >&2; exit 1; }
[[ $(<"$BUNDLE/LAYOUT.txt") == ryu_linux ]] 2>/dev/null || fail "$BUNDLE is not a ryu_linux bundle"
[[ -f $IMG && $(stat -c %s "$IMG") -eq $BYTES && -f $SUMS ]] || fail "missing $IMG or $SUMS"
valid_chunks() {
    awk -v count="$COUNT" 'NF != 2 || $1 != NR-1 || $1 !~ /^(0|[1-9][0-9]*)$/ ||
        length($2) != 64 || $2 ~ /[^0-9a-f]/ {bad=1} END {exit (bad || NR != count)}'
}
valid_chunks < "$SUMS" || fail "invalid or incomplete bundle chunk list"
[[ $(wc -l < "$SUMS") -eq $COUNT ]] || fail "$SUMS should list $COUNT chunks"
[[ $("$ADB" get-state 2>/dev/null) == device ]] || fail "no Android device over adb (boot slot a)"
serial=$("$ADB" get-serialno)
[[ -n $serial && $serial != unknown ]] || fail "cannot identify device"
adb_target() { "$ADB" -s "$serial" "$@"; }
su() { adb_target shell "su -c '$1'" | tr -d '\r'; }
check_target() {
    [[ $(adb_target shell getprop ro.product.device | tr -d '\r') == FroggerPro ]] || fail "wrong Android product"
    [[ $(adb_target shell getprop ro.boot.slot_suffix | tr -d '\r') == _a ]] || fail "boot Android slot A first"
    [[ $(su "id -u") == 0 ]] || fail "no root over adb (allow Shell in KernelSU)"
    [[ $(su "readlink -f $DEV") == /dev/block/sda14 ]] || fail "unexpected Linux partition"
    [[ $(su "blockdev --getsize64 $DEV") == "$BYTES" ]] || fail "$DEV is missing or not $GIB GiB"
    local usage
    usage=$(su "cat /proc/mounts && losetup -a") || fail "cannot check mounts and loop devices"
    [[ -n $usage && $usage != *sda14* && $usage != *ryu_linux* ]] || fail "Linux partition busy or mount status unknown"
}

# After first boot the bundle is plaintext and the phone may be ciphertext.
# Refuse even a damaged or unreadable header, including an interrupted conversion.
check_fresh_flash() {
    check_target
    local probes first blocks expected actual
    probes=$(python3 "$(dirname "$0")/ryu_linux_layout.py" --repair-probes "$IMG") ||
        fail "cannot establish plaintext bundle geometry"
    [[ $(wc -l <<< "$probes") == 2 ]] || fail "missing repair probes"
    while read -r first blocks expected; do
        actual=$(su "dd if=$DEV bs=4096 skip=$first count=$blocks 2>/dev/null | sha256sum" </dev/null) ||
            fail "unable to read phone metadata"
        [[ $expected =~ ^[0-9a-f]{64}$ && ${actual%% *} == "$expected" ]] ||
            fail "GPT or root prefix differs. Linux may be encrypted or damaged. Do not repair."
    done <<< "$probes"
}
check_fresh_flash

hash_extents_on_phone() {  # args: idx:first:count specs; prints "idx sha256"
    local specs=("$@") i batch
    for ((i = 0; i < ${#specs[@]}; i += 25)); do
        batch="${specs[*]:i:25}"
        su "set -eo pipefail; for s in $batch; do idx=\${s%%:*}; rest=\${s#*:}; f=\${rest%%:*}; c=\${rest#*:}; if [ \$((f % 1024)) -eq 0 ] && [ \$((c % 1024)) -eq 0 ]; then h=\$(dd if=$DEV bs=4194304 skip=\$((f / 1024)) count=\$((c / 1024)) 2>/dev/null | sha256sum | cut -d\" \" -f1); else h=\$(dd if=$DEV bs=4096 skip=\$f count=\$c 2>/dev/null | sha256sum | cut -d\" \" -f1); fi; printf \"%s %s\n\" \"\$idx\" \"\$h\"; done"
    done
}

if [[ -f $SIMG ]]; then
    extents=$(python3 "$(dirname "$0")/ryu_linux_layout.py" --simg-extents "$SIMG") ||
        fail "invalid sparse image $SIMG"
    awk 'NF != 4 || $1 != NR-1 || $1 !~ /^(0|[1-9][0-9]*)$/ ||
        $2 !~ /^(0|[1-9][0-9]*)$/ || $3 !~ /^[1-9][0-9]*$/ ||
        length($4) != 64 || $4 ~ /[^0-9a-f]/ {bad=1} END {exit (bad || NR == 0)}' <<< "$extents" ||
        fail "invalid extent list from $SIMG"
    ECOUNT=$(wc -l <<< "$extents")
    RAW_MIB=$(awk '{s+=$3} END {printf "%d", (s*4096)/(1024*1024)}' <<< "$extents")
    mapfile -t specs < <(awk '{print $1 ":" $2 ":" $3}' <<< "$extents")
    echo "Hashing $ECOUNT written extents of $DEV on the phone (reads ${RAW_MIB} MiB, skips DONT_CARE holes)…"
    phone=$(hash_extents_on_phone "${specs[@]}")
    awk -v count="$ECOUNT" 'NF != 2 || $1 != NR-1 || $1 !~ /^(0|[1-9][0-9]*)$/ ||
        length($2) != 64 || $2 ~ /[^0-9a-f]/ {bad=1} END {exit (bad || NR != count)}' <<< "$phone" ||
        fail "invalid or incomplete phone extent list"
    bad=$(awk 'NR==FNR {want[$1]=$4; next} want[$1] != $2 {print $1}' <(printf '%s\n' "$extents") <(printf '%s\n' "$phone"))
    if [[ -z $bad ]]; then
        echo "ryu_linux matches $SIMG in all $ECOUNT written extents (${RAW_MIB} MiB)."
        exit 0
    fi
    echo "Mismatched written extents ($(wc -w <<< "$bad")): $(tr '\n' ' ' <<< "$bad")"
    (( REPAIR )) || { echo "Read-only run. Re-run with --repair to rewrite only these extents."; exit 1; }
    read -r -p "Rewrite $(wc -w <<< "$bad") written extent(s) of $DEV on the phone? Type REPAIR: " ans
    [[ $ans == REPAIR ]] || { echo "aborted"; exit 1; }
    check_fresh_flash
    tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
    for i in $bad; do
        read -r _ first count want < <(awk -v i="$i" '$1 == i {print}' <<< "$extents")
        [[ -n ${first:-} && -n ${count:-} && -n ${want:-} ]] || fail "missing extent $i metadata"
        dd if="$IMG" of="$tmp/extent" bs=4096 skip="$first" count="$count" status=none
        [[ $(stat -c %s "$tmp/extent") == "$((count * 4096))" && $(sha256sum "$tmp/extent") == "$want  $tmp/extent" ]] ||
            fail "bundle extent $i does not match its checksum"
        adb_target push -q "$tmp/extent" /data/local/tmp/ryu-extent
        su "test \"\$(sha256sum /data/local/tmp/ryu-extent | cut -c1-64)\" = $want && dd if=/data/local/tmp/ryu-extent of=$DEV bs=4096 seek=$first count=$count conv=notrunc,fsync 2>/dev/null; rc=\$?; rm -f /data/local/tmp/ryu-extent; exit \$rc"
        got=$(hash_extents_on_phone "$i:$first:$count" | awk '{print $2}')
        [[ $got == "$want" ]] || fail "extent $i still differs after rewrite"
        echo "  extent $i repaired (LBA $first, $count blocks)"
    done
    echo "All mismatched written extents rewritten and verified."
    exit 0
fi

hash_on_phone() {  # args: chunk numbers; prints "n sha256"
    su "set -eo pipefail; for n in $*; do printf \"%s \" \$n; dd if=$DEV bs=4194304 skip=\$((n*16)) count=16 2>/dev/null | sha256sum | cut -d\" \" -f1; done"
}
echo "Hashing $COUNT chunks of $DEV on the phone (reads $GIB GiB, several minutes)…"
phone=$(hash_on_phone $(seq 0 $((COUNT - 1))))
valid_chunks <<< "$phone" || fail "invalid or incomplete phone chunk list"
bad=$(awk 'NR==FNR {want[$1]=$2; next} want[$1] != $2 {print $1}' "$SUMS" - <<< "$phone")
if [[ -z $bad ]]; then
    echo "ryu_linux matches $IMG in all $COUNT chunks."
    exit 0
fi
echo "Mismatched chunks ($(wc -w <<< "$bad")): $(tr '\n' ' ' <<< "$bad")"
(( REPAIR )) || { echo "Read-only run. Re-run with --repair to rewrite only these chunks."; exit 1; }
read -r -p "Rewrite $(wc -w <<< "$bad") chunk(s) of $DEV on the phone? Type REPAIR: " ans
[[ $ans == REPAIR ]] || { echo "aborted"; exit 1; }
# Recheck after the long hash pass and the interactive prompt.
check_fresh_flash
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
for n in $bad; do
    dd if="$IMG" of="$tmp/chunk" bs=4194304 skip=$((n * 16)) count=16 status=none
    want=$(awk -v n="$n" '$1 == n {print $2}' "$SUMS")
    [[ $(stat -c %s "$tmp/chunk") == "$CHUNK" && $(sha256sum "$tmp/chunk") == "$want  $tmp/chunk" ]] ||
        fail "bundle chunk $n does not match its checksum"
    adb_target push -q "$tmp/chunk" /data/local/tmp/ryu-chunk
    su "test \"\$(sha256sum /data/local/tmp/ryu-chunk | cut -c1-64)\" = $want && dd if=/data/local/tmp/ryu-chunk of=$DEV bs=4194304 seek=$((n*16)) conv=notrunc,fsync 2>/dev/null; rc=\$?; rm -f /data/local/tmp/ryu-chunk; exit \$rc"
    got=$(hash_on_phone "$n" | awk '{print $2}')
    [[ $got == "$want" ]] || fail "chunk $n still differs after rewrite"
    echo "  chunk $n repaired"
done
echo "All mismatched chunks rewritten and verified."
