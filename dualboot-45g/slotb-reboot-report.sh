#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Why does slot b (NetHunter Pro) reboot? Copies its logs to this PC and sorts every boot
# into "asked to reboot" or "died". Never reboots, flashes or changes a setting.
#   slotb-reboot-report.sh               phone running slot b, USB SSH up
#   slotb-reboot-report.sh --android     phone running slot a: reads slot b's partition read-only
#   slotb-reboot-report.sh --analyze DIR redo the report from a copy already on this PC
# Env: RYU_PHONE (ryu@172.16.42.1), RYU_PHONE_KEY (else ~/.ssh/froggerpro_slotb or
#      ~/.ssh/ryu_phone_ed25519), OUT (default ./slotb-reboots-<time>)
# The copy holds private logs (Wi-Fi names, addresses). Keep it on this PC.
set -euo pipefail
umask 077
fail() { echo "FAIL: $*" >&2; exit 1; }
MODE=${1:---ssh}
OUT=${OUT:-$PWD/slotb-reboots-$(date +%Y%m%d-%H%M%S)}

from_slotb() {
    local key=${RYU_PHONE_KEY:-} host=${RYU_PHONE:-ryu@172.16.42.1} k opts tmp
    for k in ~/.ssh/froggerpro_slotb ~/.ssh/ryu_phone_ed25519; do
        [[ -z $key && -f $k ]] && key=$k
    done
    opts=(-o ConnectTimeout=8 ${key:+-i "$key"})
    tmp=$(ssh "${opts[@]}" "$host" 'mktemp -d') || fail "cannot reach $host (slot b up, USB in, ssh enabled?)"
    [[ $tmp == /tmp/* ]] || fail "unexpected temp dir: $tmp"
    # -t so sudo can ask for the password; the archive goes to a file, not the terminal.
    ssh -t "${opts[@]}" "$host" "sudo sh -c '
        cd $tmp && mkdir s && journalctl --sync
        cat /proc/sys/kernel/random/boot_id > s/boot_id
        cat /proc/cmdline > s/cmdline; cat /proc/bootconfig > s/bootconfig 2>&1
        uname -a > s/uname; dmesg > s/dmesg-now
        sysctl -a 2>/dev/null | grep -E \"panic|watchdog|hung_task|sysrq\" > s/sysctl
        for r in /sys/class/remoteproc/*; do echo \"\$(cat \$r/name) state=\$(cat \$r/state) recovery=\$(cat \$r/recovery 2>&1) coredump=\$(cat \$r/coredump 2>&1)\"; done > s/remoteproc
        systemctl show phosh -p NRestarts,Result,ActiveState > s/phosh
        systemctl --failed --no-pager > s/failed-units
        systemctl list-timers --all --no-pager > s/timers
        df -h / > s/df; ls -la /sys/fs/pstore /var/lib/systemd/pstore > s/pstore-list 2>&1
        for d in /sys/fs/pstore /var/lib/systemd/pstore; do [ -d \$d ] && mkdir -p s/pstore\$d && cp -r \$d/. s/pstore\$d/; done
        tar -cf logs.tar -C $tmp/s . -C / var/log/journal; chown ryu $tmp/logs.tar'" \
        || echo "note: some items could not be read; carrying on" >&2
    scp -q "${opts[@]}" "$host:$tmp/logs.tar" "$OUT/logs.tar" || fail "no archive came back (sudo refused?)"
    ssh -t "${opts[@]}" "$host" "sudo rm -rf $tmp" || true
}

from_android() {
    local adb; adb=$(command -v adb) || fail "adb not found"
    [[ $("$adb" get-state 2>/dev/null) == device ]] || fail "no Android device over adb"
    [[ $("$adb" shell 'su -c "id -u"' | tr -d '\r') == 0 ]] || fail "no root over adb (allow Shell in KernelSU)"
    "$adb" exec-out 'su -c "dd if=/dev/block/by-name/ryu_linux bs=4096 count=8 2>/dev/null"' > "$OUT/gpt.bin"
    local off   # partition size is not assumed: the offset comes from the nested GPT on the phone
    off=$(python3 -I - "$OUT/gpt.bin" <<'PY'
import struct, sys, uuid
d = open(sys.argv[1], "rb").read()
want = uuid.UUID("b921b045-1df0-41c3-af44-4c6f280d3fae").bytes_le   # Linux root, ARM64
for bs in (4096, 512):
    if d[bs:bs + 8] != b"EFI PART":
        continue
    table, count, size = struct.unpack_from("<QII", d, bs + 72)
    for n in range(count):
        e = d[table * bs + n * size:][:size]
        if e[:16] == want:
            print(struct.unpack_from("<Q", e, 32)[0] * bs)
            sys.exit()
sys.exit("no Linux root partition inside ryu_linux")
PY
    ) || fail "cannot read slot b's partition table"
    cat > "$OUT/readlogs.sh" <<PHONE
m=/data/local/tmp/ryu-ro; mkdir -p \$m
l=\$(losetup -f) && losetup -r -o $off \$l /dev/block/by-name/ryu_linux || exit 1
trap 'umount \$m; losetup -d \$l; rmdir \$m; rm -f /data/local/tmp/ryu-readlogs.sh' EXIT
mount -t ext4 -o ro,noload \$l \$m || exit 1
tar -cf - -C \$m var/log/journal var/lib/systemd/pstore 2>/dev/null
PHONE
    "$adb" push -q "$OUT/readlogs.sh" /data/local/tmp/ryu-readlogs.sh > /dev/null
    "$adb" exec-out 'su -c "sh /data/local/tmp/ryu-readlogs.sh"' > "$OUT/logs.tar"
    "$adb" shell 'getprop | grep -iE "bootreason|boot.reason|slot"; su -c "ls -l /sys/fs/pstore /data/misc/frogger_lastkmsg"' > "$OUT/android-side.txt" 2>&1 || true
    mkdir -p "$OUT/pstore-android"
    local f
    for f in console-ramoops-0 dmesg-ramoops-0; do
        "$adb" exec-out "su -c 'cat /sys/fs/pstore/$f 2>/dev/null'" > "$OUT/pstore-android/$f" || true
    done
}

analyze() {
    local j=$OUT/var/log/journal id tail kind why n=0 died=0
    [[ -d $j ]] || fail "no journal in $OUT"
    jc() { journalctl -q -D "$j" --no-pager "$@"; }
    mkdir -p "$OUT/boots"
    local crash='Kernel panic|kernel BUG at|Unable to handle kernel|Internal error|Oops|watchdog.*(bite|bark)|soft lockup|hung_task|fatal error (received|occurred)|crash detected|remoteproc.*(crash|recover)|subsys.*(restart|crash)|SMMU.*fault|thermal.*(critical|shutdown)|Out of memory'
    local clean='System is (rebooting|powering down)|system will (reboot|power off)|(reboot|poweroff|power-off|halt) requested from|Reached target.*(Reboot|Power.?[Oo]ff|System Shutdown)|Journal stopped|Rebooting\.|Powering off'
    {
        echo "Slot b boots, oldest first. ASKED = a requested reboot or power-off. DIED = the log just stops."
        echo
        while read -r id; do
            n=$((n + 1))
            jc -b "$id" -o short-iso-precise > "$OUT/boots/$n.log"
            jc -b "$id" -k -o short-monotonic > "$OUT/boots/$n.kernel.log"
            tail=$(tail -n 400 "$OUT/boots/$n.log")
            kind=DIED; grep -qE "$clean" <<< "$tail" && kind=ASKED
            [[ -s $OUT/boot_id && $(tr -d '\n-' < "$OUT/boot_id") == "$id" ]] && kind=RUNNING
            [[ $kind == DIED ]] && died=$((died + 1))
            echo "[$n] $kind  $(head -n1 "$OUT/boots/$n.log" | cut -d' ' -f1) -> $(tail -n1 "$OUT/boots/$n.log" | cut -d' ' -f1)"
            why=$(grep -E 'COMMAND=.*(reboot|poweroff|shutdown|systemctl|qbootctl|switch-android)|System is (rebooting|powering down)|will (reboot|power off)|(reboot|poweroff|power-off|halt) requested from' <<< "$tail" | tail -n 4 || true)
            [[ $kind == ASKED && -n $why ]] && sed 's/^/      /' <<< "$why"
            if [[ $kind == DIED ]]; then
                echo "      crash lines:"; { grep -aE "$crash" "$OUT/boots/$n.log" || echo "(none reached the disk)"; } | tail -n 8 | sed 's/^/        /'
                echo "      last kernel lines:"; tail -n 6 "$OUT/boots/$n.kernel.log" | sed 's/^/        /'
            fi
        done < <(jc -o json --output-fields=_BOOT_ID | python3 -I -c '
import json, sys
seen = dict.fromkeys(json.loads(l).get("_BOOT_ID") for l in sys.stdin)
print("\n".join(b for b in seen if b))')
        echo; echo "$n boots, $died died without a shutdown."
        echo; echo "Crash records (pstore):"
        find "$OUT" -path '*pstore*/*' -type f -size +0 | sort | while read -r f; do
            echo "  ${f#"$OUT"/}"
            grep -aE "$crash|Call trace|^.*pc : |^.*lr : |Comm:" "$f" | tail -n 12 | sed 's/^/      /' || true
        done
    } > "$OUT/REPORT.txt"
    cat "$OUT/REPORT.txt"
    echo; echo "Saved in $OUT (private, do not publish)"
}

case $MODE in
    --ssh) mkdir -p "$OUT"; from_slotb; tar -xf "$OUT/logs.tar" -C "$OUT" ;;
    --android) mkdir -p "$OUT"; from_android; tar -xf "$OUT/logs.tar" -C "$OUT" ;;
    --analyze) OUT=$(realpath "${2:?usage: $0 --analyze DIR}") ;;
    *) sed -n '5,13p' "$0"; exit 2 ;;
esac
analyze
