#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Make the 55 GiB Linux partition for dual boot on a Nothing Phone (4a) Pro, or remove it again.
#   ./repartition.sh           show the plan. Changes nothing.
#   ./repartition.sh --make    ERASES ALL ANDROID DATA. Shrinks userdata and adds ryu_linux. Asks first.
#   ./repartition.sh --undo    ERASES ALL ANDROID DATA AND LINUX. Restores the original layout. Asks first.
# Needs Android running from slot A with a recovery that gives adb root (Ryu KaeruOS has one; stock does
# not). Start with the phone in bootloader mode: adb reboot bootloader
# Refuses every partition table except the exact original or 55 GiB one, and reads back what it wrote.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOOLS=$HERE/partition
[[ -d $TOOLS ]] || TOOLS=$(dirname "$HERE")/dualboot-45g/grow-55g
fail() { echo "STOPPED: $*" >&2; exit 1; }
[[ $# -le 1 ]] || { sed -n '5,11p' "$0"; exit 2; }
BLOCKS=61390848                 # sda in 4 KiB blocks
STOCK=241153290240 SMALL=182096461824 LINUX=59055800320
SAME="The partition table was not changed."

case ${1:-} in
    '')     sed -n '5,11p' "$0"; exit 0 ;;
    --make) BUILD=make-gpt-stock.py FROM=$STOCK FROM_LINUX=0 TO=$SMALL TO_LINUX=$LINUX PHRASE="ERASE MY PHONE" ;;
    --undo) BUILD=make-gpt-undo.py FROM=$SMALL FROM_LINUX=$LINUX TO=$STOCK TO_LINUX=0 PHRASE="ERASE ANDROID AND LINUX" ;;
    *)      fail "unknown option $1" ;;
esac
for tool in adb fastboot python3 sha256sum cmp; do command -v "$tool" >/dev/null || fail "install $tool first"; done
for file in make-gpt.py "$BUILD" repartition-55g.sh; do [[ -f $TOOLS/$file ]] || fail "missing $TOOLS/$file"; done

SERIAL=
wait_bootloader() {
    local ids
    for _ in $(seq 1 "$1"); do
        mapfile -t ids < <(fastboot devices | awk -v s="$SERIAL" '$2 == "fastboot" && (s == "" || $1 == s) {print $1}')
        [[ ${#ids[@]} -le 1 ]] || fail "connect only one phone"
        if [[ ${#ids[@]} -eq 1 ]]; then SERIAL=${ids[0]}; return 0; fi
        sleep 1
    done
    return 1
}
wait_recovery() {
    for _ in $(seq 1 60); do
        [[ $(rec get-state 2>/dev/null) != recovery ]] || return 0
        sleep 1
    done
    return 1
}
fb() { fastboot -s "$SERIAL" "$@"; }
rec() { adb -s "$SERIAL" "$@" </dev/null; }
var() { fb getvar "$1" 2>&1 | tr -d '\r' | sed -n "s/^$1: *//p" | head -n1 || true; }
bytes() {
    local size
    size=$(var "partition-size:$1")
    [[ $size =~ ^(0x)?[0-9a-fA-F]{1,15}$ ]] || size=0
    echo $((16#${size#0x}))
}
save() {   # NAME: copy the live table to the PC
    rec exec-out "dd if=/dev/block/sda bs=4096 count=6 2>/dev/null" > "$KEEP/primary.$1" &&
        rec exec-out "dd if=/dev/block/sda bs=4096 skip=$((BLOCKS - 5)) count=5 2>/dev/null" > "$KEEP/secondary.$1"
}
same() { cmp -s "$KEEP/primary.$1" "$KEEP/primary.$2" && cmp -s "$KEEP/secondary.$1" "$KEEP/secondary.$2"; }

wait_bootloader 5 || fail "no phone in bootloader mode (adb reboot bootloader)"
product=$(var product)
[[ ${product,,} == froggerpro ]] || fail "this is '${product:-unknown}', not a Nothing Phone (4a) Pro"
[[ $(var unlocked) == yes ]] || fail "the bootloader is locked"
[[ $(var battery-soc-ok) != no ]] || fail "charge the phone first"
if [[ $(bytes userdata) == "$TO" && $(bytes ryu_linux) == "$TO_LINUX" ]]; then
    echo "This phone already has that layout. Nothing was changed."; exit 0
fi
[[ $(bytes userdata) == "$FROM" && $(bytes ryu_linux) == "$FROM_LINUX" ]] ||
    fail "unknown partition sizes (another storage size, or changed by another tool). $SAME"
if [[ $1 == --make ]]; then
    # Linux goes into slot B. If Android runs from there, installing Linux would destroy it.
    [[ $(var current-slot) == a ]] ||
        fail "slot A is not active. Android must run from slot A first; Linux replaces slot B. $SAME"
fi
snapshot=$(var snapshot-update-status)
[[ -z $snapshot || $snapshot == none ]] || fail "an Android update is not finished. Start Android and let it finish. $SAME"

echo "Phone $SERIAL, Nothing Phone (4a) Pro"
if [[ $1 == --make ]]; then
    echo "ERASES every app, photo and file in Android."
    echo "Android storage goes from 224 GiB to 169 GiB. Linux gets 55 GiB."
else
    echo "ERASES every app, photo and file in Android, and all of Linux."
    echo "Android gets its original 224 GiB back."
fi
echo "Do not unplug the phone until this has finished."
read -r -p "Type $PHRASE to continue: " answer
[[ $answer == "$PHRASE" ]] || fail "not confirmed. Nothing was changed."

[[ $(var current-slot) == a ]] || fb set_active a || fail "could not select slot A. $SAME"
[[ $(var current-slot) == a ]] || fail "could not select slot A. $SAME"
echo "== Starting recovery"
fb reboot recovery || fail "could not start recovery. $SAME"
wait_recovery || fail "recovery did not appear over adb. $SAME"
rec root >/dev/null 2>&1 || true
sleep 2
wait_recovery || fail "recovery did not come back. $SAME"
[[ $(rec shell id -u | tr -d '\r') == 0 ]] || fail "this recovery gives no adb root. Install Ryu KaeruOS first. $SAME"
[[ $(rec shell readlink -f /dev/block/by-name/userdata | tr -d '\r') == /dev/block/sda13 ]] || fail "unexpected userdata. $SAME"
rec shell 'sync; umount /data/user/0; umount /data' >/dev/null 2>&1 || true

# Always built from the live table: the slot flags inside it change, so an old copy would not fit.
KEEP=$HERE/partition-backup-$(date +%Y%m%d-%H%M%S)
(umask 077; mkdir "$KEEP") || fail "cannot create $KEEP. $SAME"
save old || fail "could not read the partition table. $SAME"
python3 -B "$TOOLS/$BUILD" "$KEEP/primary.old" "$KEEP/secondary.old" "$KEEP/primary.new" "$KEEP/secondary.new" >/dev/null ||
    fail "this partition table is not supported. $SAME"
(cd "$KEEP" && sha256sum primary.old secondary.old primary.new secondary.new > SHA256SUMS)
rec shell 'rm -rf /tmp/ryu-gpt && mkdir /tmp/ryu-gpt' || fail "cannot use /tmp in recovery. $SAME"
for file in "$KEEP"/{primary,secondary}.{old,new} "$KEEP/SHA256SUMS" "$TOOLS/repartition-55g.sh"; do
    rec push "$file" /tmp/ryu-gpt/ >/dev/null || fail "copy to the phone failed. $SAME"
done
echo "== Writing the partition table"
# Judged by reading it back, not by this command: its closing text describes only the 55 GiB layout.
out=$(rec shell 'cd /tmp/ryu-gpt && sha256sum -c SHA256SUMS >/dev/null && TMPDIR=/tmp sh repartition-55g.sh primary.new secondary.new primary.old secondary.old --yes' 2>&1) || true
rec shell 'echo 3 > /proc/sys/vm/drop_caches' >/dev/null 2>&1 || true
if ! save live || ! same live new; then
    printf '%s\n' "$out" >&2
    ! same live old || fail "the table was not written. The phone still has the old one and its data."
    fail "the table could not be confirmed. LEAVE THE PHONE ON in recovery and ask for help. Old table: $KEEP"
fi
echo "   read back and confirmed; the old table is in $KEEP"
rec reboot bootloader || true
wait_bootloader 90 || fail "the table is ready, but the bootloader did not appear. Start it by hand, then: fastboot erase userdata && fastboot -w"
[[ $(bytes userdata) == "$TO" && $(bytes ryu_linux) == "$TO_LINUX" ]] ||
    fail "the bootloader shows other sizes. Do not flash anything and ask for help. Old table: $KEEP"
echo "== Formatting Android storage"
{ fb erase userdata && fb -w; } || fail "the partitions are ready, but formatting failed. Run: fastboot erase userdata && fastboot -w"
if [[ $1 == --make ]]; then echo "Done. The phone has a 55 GiB Linux partition. Next: ./install.sh . --flash"
else echo "Done. The original layout is back. Start Android: fastboot reboot"; fi
