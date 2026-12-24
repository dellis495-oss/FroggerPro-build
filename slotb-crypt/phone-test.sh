#!/bin/bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Try this phone's disk encryption on a 512 MiB scratch file, never on a real partition.
# Run it on the phone, in Linux:
#   bash phone-test.sh             say what it would do (default)
#   sudo bash phone-test.sh --run  do it, then remove everything it made
#   sudo bash phone-test.sh --screen-start   before trying the automatic screen lock by hand
#   sudo bash phone-test.sh --screen-end     after it: any restart or new display errors?
# --run uses the settings of first start (lib.sh) with a throwaway passphrase, checks that files
# survive, that no readable copy is left and that a wrong passphrase fails, and measures speed.
set -euo pipefail
umask 077

SIZE=$((512 * 1024 * 1024))
ROOM=$((32 * 1024 * 1024))      # as in lib.sh
MAP=ryu-phone-test
MARK=RYU-PHONE-TEST-PLAINTEXT

fail() { echo "FAILED: $*" >&2; exit 1; }
if [[ -n ${SUDO_USER:-} ]]; then home=$(getent passwd "$SUDO_USER" | cut -d: -f6); else home=$HOME; fi
[[ -d $home ]] || fail "no home folder"
ok() { echo "  ok  $*"; }

record=$home/ryu-screen-test
boot_id() { cat "${BOOT_ID:-/proc/sys/kernel/random/boot_id}"; }
display_errors() {
    local log
    log=$(journalctl -k -b --no-pager -o cat 2> /dev/null) && [[ -n $log ]] || return 1
    grep -iE '(drm|sde|dsi|cesta|mdss).*(error|fail|timeout|panic)' <<< "$log" || :
}

screen_start() {
    local errors
    errors=$(display_errors) || fail "cannot read the kernel log; run it with sudo"
    rm -f -- "$record"
    { boot_id; printf '%s\n' "$errors"; } > "$record"
    cat <<STEPS
Recorded. Now, by hand:
  1. Leave the phone alone for more than 2 minutes. The screen must go dark.
  2. Wake it with the power button. It must ask for your password. Unlock it.
  3. Do that 5 times on battery, then 5 times on the charger.
Then run: sudo bash $0 --screen-end
STEPS
}

screen_end() {
    local before after new
    [[ -f $record ]] || fail "run --screen-start first"
    [[ $(head -n 1 "$record") == "$(boot_id)" ]] ||
        fail "the phone restarted during the test. The log of that run: sudo journalctl -k -b -1"
    before=$(tail -n +2 "$record")
    after=$(display_errors) || fail "cannot read the kernel log; run it with sudo"
    new=$(tail -n "+$(( $(grep -c . <<< "$before") + 1 ))" < <(grep . <<< "$after"))
    if [[ -n $new ]]; then
        printf '%s\n' "$new" | tail -n 40
        fail "new display errors, shown above"
    fi
    rm -f -- "$record"
    echo "PASSED: no restart and no new display errors"
}

case "${1:-}" in
    --screen-start|--screen-end)
        (( $# == 1 )) || fail "too many options"
        if [[ $1 == --screen-start ]]; then screen_start; else screen_end; fi
        exit 0 ;;
    --run) (( $# == 1 )) || fail "too many options" ;;
    ''|--check)
        echo "Would make a 512 MiB file in your home folder, encrypt it, open it, measure its"
        echo "speed and remove it. No partition is touched. To do it: sudo bash $0 --run"
        exit 0 ;;
    *) fail "unknown option $1" ;;
esac

(( EUID == 0 )) || fail "run it with sudo"
for tool in cryptsetup losetup mkfs.ext4 sha256sum dd; do
    command -v "$tool" > /dev/null || fail "$tool is missing"
done
[[ ! -e /dev/mapper/$MAP ]] || fail "/dev/mapper/$MAP exists already"
(( $(df --output=avail -B1 "$home" | tail -n 1) > SIZE * 2 )) || fail "less than 1 GiB free"

work=$(mktemp -d "$home/ryu-phone-test.XXXXXX")
disk=$work/disk loop='' mapped=0
cleanup() {
    local left=0
    ! mountpoint -q "$work/mnt" || umount "$work/mnt" || left=1
    (( ! mapped )) || cryptsetup close "$MAP" || left=1
    [[ -z $loop ]] || losetup -d "$loop" || left=1
    if (( left )); then
        echo "Could not remove everything. Left in place: $work" >&2
    else
        rm -rf -- "$work"
        echo "Removed the test files."
    fi
}
trap cleanup EXIT
trap 'exit 1' INT TERM HUP

mkdir "$work/files" "$work/mnt"
for n in 1 2 3; do dd if=/dev/urandom of="$work/files/$n" bs=1M count=16 status=none; done
yes "$MARK" | head -c 4194304 > "$work/files/text" || :
(cd "$work/files" && sha256sum -- *) > "$work/sums"
truncate -s "$SIZE" "$disk"
mkfs.ext4 -q -b 4096 -d "$work/files" "$disk" $(( (SIZE - ROOM) / 4096 ))
grep -qa "$MARK" "$disk" || fail "the test text is not on the disk"
loop=$(losetup --show -f --direct-io=on --sector-size 4096 "$disk")
pass=$(head -c 24 /dev/urandom | base64)

echo "Encrypting..."
start=$(date +%s%N)
printf '%s' "$pass" | cryptsetup reencrypt --batch-mode --key-file=- \
    --encrypt --type luks2 --reduce-device-size 32M --cipher aes-xts-plain64 \
    --key-size 512 --sector-size 4096 --hash sha256 \
    --pbkdf argon2id --pbkdf-memory 1048576 --pbkdf-parallel 4 "$loop"
ok "encrypted 480 MiB in $(( ($(date +%s%N) - start) / 1000000 )) ms"
sync "$disk"
! grep -qa "$MARK" "$disk" || fail "readable text is still on the encrypted disk"
ok "no readable text left"

status=0
printf '%s' "wrong passphrase" | cryptsetup open --test-passphrase --type luks2 --key-file=- "$loop" 2> /dev/null || status=$?
(( status == 2 )) || fail "a wrong passphrase gave status $status, not 2"
ok "wrong passphrase refused"

start=$(date +%s%N)
printf '%s' "$pass" | cryptsetup --perf-no_read_workqueue --perf-no_write_workqueue \
    open --type luks2 --key-file=- "$loop" "$MAP"
mapped=1
ok "unlocked in $(( ($(date +%s%N) - start) / 1000000 )) ms"
mount -o ro,nodev,nosuid,noexec "/dev/mapper/$MAP" "$work/mnt"
(cd "$work/mnt" && sha256sum --quiet -c "$work/sums") || fail "files changed"
umount "$work/mnt"
ok "files are identical"

# On an encrypted phone this data is encrypted twice, so the real disk is faster than this.
echo "Reading (encrypted):"
dd if="/dev/mapper/$MAP" of=/dev/null bs=4M iflag=direct 2>&1 | tail -n 1
echo "Writing (encrypted):"
dd if=/dev/zero of="/dev/mapper/$MAP" bs=4M count=100 oflag=direct conv=fsync 2>&1 | tail -n 1
echo "PASSED"
