# shellcheck shell=busybox
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Functions for early (PID 1 of slot b). Sourcing this file does nothing but set defaults.
#
# The passphrase lives in the unexported shell variable P. It reaches cryptsetup through a
# pipe from the shell's own printf: never an argument, a file, the environment or a log.
# Never add set -x or set -a here.

PART_NAME=ryu_linux                                  # GPT name of the 55 GiB partition
ROOT_GUID=dcc59e82-fc7e-5d53-99f0-b9864279c7aa       # nested p2, ryu_linux_layout.py ROOT_GUID
ROOT_ID=2898a9c9-7ad5-4020-9e36-1e75bbb711aa         # the ext4 inside
MAP=ryu-root
MIN_PASS=12
ROOM=$((32 * 1024 * 1024))                           # ryu_linux_layout.py LUKS_ROOM
PBKDF="--pbkdf argon2id --pbkdf-memory 1048576 --pbkdf-parallel 4"
RUN=/run/ryu-early
UI=unl0kr
IDLE=60                                              # seconds until the screen goes dark
DARK=240                                             # then until power off (5 minutes in all)
DARK_CHARGER=10800                                   # the same when started by the charger
BRIGHTNESS=1200                                      # of 16383
BACKLIGHT=/sys/class/backlight/panel0-backlight/brightness
SUPPLIES=/sys/class/power_supply
BOOTCONFIG=/proc/bootconfig
P=
UI_PID=
WRONG=0

log() {
    echo "$*" >> $RUN/log
    echo "<6>ryu-early: $*" > /dev/kmsg
}

# --- system -----------------------------------------------------------------------------

start_system() {
    mount -t proc -o nodev,noexec,nosuid proc /proc
    # Android's vendor command line asks for a 60 s wait on every missing firmware file.
    echo 0 > /proc/sys/kernel/firmware_config/force_sysfs_fallback
    echo 0 > /proc/sys/kernel/sysrq
    mount -t sysfs -o nodev,noexec,nosuid sysfs /sys
    mount -t devtmpfs -o mode=0755,nosuid dev /dev
    mount -t tmpfs -o nosuid,nodev,mode=0755 run /run
    mkdir -m 700 $RUN
    exec > /dev/null 2>&1 < /dev/null
    printf /lib/firmware/postmarketos > /sys/module/firmware_class/parameters/path
}

load_modules() {
    while read -r module; do
        insmod "$module" || log "module failed: $module"
    done < "$1"
}

start_udev() {
    /usr/lib/systemd/systemd-udevd --daemon
    udevadm trigger --action=add
    udevadm settle --timeout=20
}

wait_for_display() {
    n=0
    until [ -e /dev/dri/card0 ] || [ $n -ge 100 ]; do n=$((n + 1)); sleep 0.1; done
    [ -e /dev/dri/card0 ] || log "no display after 10 s"
    backlight $BRIGHTNESS
}

backlight() { [ ! -w $BACKLIGHT ] || echo "$1" > $BACKLIGHT; }

power_off() { log "power off"; sync; poweroff -f; sleep 60; }
restart() { log "restart"; sync; reboot -f; sleep 60; }

charger_mode() { grep -Eq '^androidboot\.mode *= *"?charger"? *$' $BOOTCONFIG; }

# The ADSP reports the charger, and its firmware is only available after the unlock. So this
# is false here unless the kernel already knows better.
charging() {
    for s in "$SUPPLIES"/*; do
        [ "$(cat "$s/type")" != Battery ] || continue
        [ "$(cat "$s/online")" != 1 ] || return 0
    done 2>/dev/null
    return 1
}

# --- touch, keys and screen ---------------------------------------------------------------

# Every input device feeds one pipe, only to notice that somebody is there.
start_inputs() {
    [ -p $RUN/events ] || mkfifo -m 600 $RUN/events
    exec 7<> $RUN/events
    for d in ${INPUTS:-/dev/input/event*}; do cat "$d" > $RUN/events & done
}

any_event() { timeout "$1" dd bs=4096 count=1 <&7 > /dev/null 2>&1; }

ui_stop() {
    [ -z "$UI_PID" ] || { kill "$UI_PID"; wait "$UI_PID"; } 2>/dev/null
    UI_PID=
}

# Show a message without waiting. Anything typed is thrown away.
ui_show() {
    ui_stop
    $UI -m "$1" > /dev/null 2>&1 < /dev/null &
    UI_PID=$!
}

# Screen off until somebody touches the phone. Power off after a while, unless charging.
dark() {
    log "screen off"
    ui_stop
    backlight 0
    limit=$DARK
    ! charger_mode || limit=$DARK_CHARGER
    waited=0
    until any_event 10; do
        waited=$((waited + 10))
        ! charging || waited=0
        [ $waited -lt "$limit" ] || power_off
    done
    backlight $BRIGHTNESS
}

# Ask for a line of text and leave it in P. Goes dark when nobody is there; what was typed
# so far is dropped then.
ask() {
    ui_stop
    failures=0
    while :; do
        rm -f $RUN/idle
        (
            while any_event "$IDLE"; do :; done
            : > $RUN/idle
            killall "${UI##*/}"
        ) > /dev/null 2>&1 &
        watcher=$!
        P=$($UI -n -m "$1" 2>/dev/null < /dev/null)
        result=$?
        { kill $watcher; wait $watcher; } 2>/dev/null
        if [ -e $RUN/idle ]; then P=; dark; continue; fi
        if [ $result = 0 ]; then [ -z "$P" ] || return 0; continue; fi
        failures=$((failures + 1))
        log "passphrase screen failed ($result)"
        [ $failures -lt 5 ] || power_off
        sleep 1
    done
}

# Last stop. There is no way to a shell from here: restart or power off only.
fail_screen() {
    trap - EXIT
    log "stopped: $1"
    P=
    ui_stop
    timeout 300 $UI -m "$1 Type any letter and confirm to restart, or tap the power symbol to turn the phone off." > /dev/null 2>&1 < /dev/null
    [ $? != 0 ] || restart
    power_off
}

# --- finding the root ---------------------------------------------------------------------

# Device name of the block device whose uevent has the line $1. Fails unless there is
# exactly one, so a second disk with the same name can't take its place.
block_device() {
    found=
    for u in ${2:-/sys/class/block/*}/uevent; do
        grep -qx "$1" "$u" 2>/dev/null || continue
        [ -z "$found" ] || return 1
        found=$(sed -n 's/^DEVNAME=//p' "$u")
    done
    [ -n "$found" ] && [ -b "/dev/$found" ] && echo "/dev/$found"
}

wait_for_device() {
    n=0
    until block_device "$@"; do
        n=$((n + 1))
        [ $n -lt 100 ] || return 1
        sleep 0.1
    done
}

# Sets P2. Filesystem labels and UUIDs play no part.
find_root() {
    disk=$(wait_for_device "PARTNAME=$PART_NAME") || return 1
    loop=$(losetup --show -f -P --direct-io=on --sector-size 4096 "$disk") || return 1
    P2=$(wait_for_device "PARTUUID=$ROOT_GUID" "/sys/class/block/${loop##*/}/${loop##*/}p*") || return 1
    log "root: $P2 on $disk"
}

# luks, encrypting, plain, damaged or unknown. Only the first three are ever used.
root_state() {
    if cryptsetup isLuks --type luks2 "$1"; then
        header=$(cryptsetup luksDump "$1") || { echo damaged; return; }
        case "$header" in *online-reencrypt*) echo encrypting ;; *) echo luks ;; esac
    elif luks_leftovers "$1"; then echo damaged
    elif [ "$(blkid -p -o value -s TYPE "$1")" = ext4 ] &&
         [ "$(blkid -p -o value -s UUID "$1")" = "$ROOT_ID" ]; then echo plain
    else echo unknown
    fi
}

# Any trace of a LUKS header, so that a damaged one is never taken for a new phone.
luks_leftovers() {
    for at in 0 16384 32768 65536 131072 262144 524288 1048576 2097152 4194304; do
        case "$(dd if="$1" bs=1 skip=$at count=6 2>/dev/null | hexdump -e '6/1 "%02x"')" in
            4c554b53babe | 534b554cbabe) return 0 ;;
        esac
    done
    return 1
}

# --- unlocking ----------------------------------------------------------------------------

# Status 0: right. 2: wrong passphrase. Anything else: the header or device has a problem.
try_passphrase() {
    printf '%s' "$P" | cryptsetup open --test-passphrase --type luks2 --key-file=- "$1"
}

unlock() {
    printf '%s' "$P" | cryptsetup --perf-no_read_workqueue --perf-no_write_workqueue \
        open --type luks2 --key-file=- "$1" $MAP
}

wrong_delay() {
    case $1 in 1) echo 2 ;; 2) echo 5 ;; 3) echo 15 ;; 4) echo 30 ;; *) echo 60 ;; esac
}

# Ask until the passphrase opens $1.
ask_passphrase() {
    message=$2
    while :; do
        ask "$message"
        ui_show "Checking..."
        try_passphrase "$1"
        case $? in
            0) return 0 ;;
            2) ;;
            *) log "header check failed"; P=; return 1 ;;
        esac
        P=
        WRONG=$((WRONG + 1))
        log "wrong passphrase $WRONG"
        ui_show "Wrong passphrase. Wait $(wrong_delay $WRONG) seconds."
        sleep "$(wrong_delay $WRONG)"
        message="Wrong passphrase. Try again."
    done
}

open_root() {
    state=$(root_state "$1")
    log "root is $state"
    case $state in
        luks) ask_passphrase "$1" "Enter your Linux passphrase." || return 1 ;;
        encrypting)
            ask_passphrase "$1" "Encryption was interrupted. Enter your Linux passphrase to finish it. Connect the charger." || return 1
            reencrypt --resume-only "$1" || return 1 ;;
        plain) first_start "$1" || return 1 ;;
        *) return 1 ;;
    esac
    ui_show "Starting Linux..."
    unlock "$1"
}

# --- first start --------------------------------------------------------------------------

# cryptsetup does not check that the filesystem leaves room for its header. Without this
# check it would cut off the end of the files.
has_room() {
    log_size=$(dd if="$1" bs=1 skip=1048 count=4 2>/dev/null | od -An -tu4 | tr -d ' ')
    blocks=$(dd if="$1" bs=1 skip=1028 count=4 2>/dev/null | od -An -tu4 | tr -d ' ')
    [ $((blocks * (1024 << log_size) + ROOM)) -le "$(blockdev --getsize64 "$1")" ]
}

new_passphrase() {
    message="FIRST START: choose a NEW passphrase for Linux, at least $MIN_PASS characters. If you forget it, your Linux files are lost. Connect the charger."
    while :; do
        ask "$message"
        first=$P
        P=
        if [ ${#first} -lt $MIN_PASS ]; then
            first=
            message="Too short. Choose a NEW passphrase of at least $MIN_PASS characters."
            continue
        fi
        ask "Type the NEW passphrase again."
        if [ "$P" = "$first" ]; then first=; return 0; fi
        first=
        P=
        message="The two did not match. Choose a NEW passphrase, at least $MIN_PASS characters."
    done
}

first_start() {
    has_room "$1" || { log "no room for the header"; return 1; }
    ui_show "Checking the Linux files..."
    e2fsck -fn "$1" > /dev/null 2>&1 || fail_screen "The new Linux files have errors. Nothing was changed. Install the image again."
    new_passphrase
    # shellcheck disable=SC2086
    reencrypt --encrypt --type luks2 --reduce-device-size 32M --cipher aes-xts-plain64 \
        --key-size 512 --sector-size 4096 --hash sha256 $PBKDF "$1"
}

# Encrypt (or finish encrypting) in place, showing progress. Safe to interrupt: cryptsetup
# keeps enough in the header to carry on, and root_state then says "encrypting".
reencrypt() {
    rm -f $RUN/done
    : > $RUN/progress
    (
        printf '%s' "$P" | cryptsetup reencrypt --batch-mode --key-file=- --progress-frequency 1 "$@" > $RUN/progress 2>&1
        echo $? > $RUN/done
    ) &
    shown=-5
    while [ ! -e $RUN/done ]; do
        percent=$(tr '\r' '\n' < $RUN/progress | sed -n 's/^Progress: *\([0-9]*\).*/\1/p' | tail -n 1)
        percent=${percent:-0}
        if [ "$percent" -ge $((shown + 5)) ]; then
            shown=$percent
            ui_show "Encrypting your Linux files: $percent%. Keep the charger connected."
        fi
        sleep 1
    done
    result=$(cat $RUN/done)
    [ "$result" = 0 ] || log "encryption stopped ($result): $(grep -v '^Progress' $RUN/progress | tail -n 2)"
    return "$result"
}

# --- starting Linux -----------------------------------------------------------------------

check_root() {
    e2fsck -p /dev/mapper/$MAP > /dev/null 2>&1
    if [ $? -ge 4 ]; then
        ui_stop
        ask "The Linux files have errors. Type REPAIR to repair them. This can lose damaged files."
        case $P in REPAIR | repair | Repair) ;; *) P=; return 1 ;; esac
        P=
        ui_show "Repairing the Linux files..."
        e2fsck -fy /dev/mapper/$MAP > /dev/null 2>&1
        [ $? -lt 4 ] || return 1
    fi
    # Uses the space left over by the encryption. Does nothing on later starts.
    [ "$(blockdev --getsize64 /dev/mapper/$MAP)" -le "$(filesystem_bytes /dev/mapper/$MAP)" ] ||
        { e2fsck -fp /dev/mapper/$MAP && resize2fs /dev/mapper/$MAP; } > /dev/null 2>&1 || log "could not grow the filesystem"
    return 0
}

filesystem_bytes() {
    log_size=$(dd if="$1" bs=1 skip=1048 count=4 2>/dev/null | od -An -tu4 | tr -d ' ')
    blocks=$(dd if="$1" bs=1 skip=1028 count=4 2>/dev/null | od -An -tu4 | tr -d ' ')
    echo $((blocks * (1024 << log_size)))
}

mount_root() {
    mkdir -p /sysroot
    mount -t ext4 -o rw /dev/mapper/$MAP /sysroot || return 1
    [ -e /sysroot/usr/lib/os-release ] && [ -x /sysroot/sbin/init ] || return 1
    # The owner unlocked the phone, so don't show the charging screen after a charger start.
    ! charger_mode || { mkdir -p /sysroot/var/lib/ryu-charger && : > /sysroot/var/lib/ryu-charger/rebooting; }
}

# Android's vendor partition carries the firmware that Linux loads later.
map_android() {
    super=$(block_device PARTNAME=super) || { log "no super partition"; return 0; }
    make-dynpart-mappings "$super" 0 || log "could not map $super"
}

leave() {
    trap - EXIT
    ui_stop
    udevadm settle --timeout=5
    udevadm control --exit
    exec 7>&-
    killall5 -9
    cp $RUN/log /run/ryu-early.log
    rm -rf $RUN
}
