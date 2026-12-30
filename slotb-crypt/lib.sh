# shellcheck shell=busybox
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Functions for early (PID 1 of slot b). Sourcing this file does nothing but set defaults.
#
# The passphrase lives in the unexported shell variable P. It reaches cryptsetup through a
# pipe from the shell's own printf: never an argument, a file, the environment or a log.
# Never add set -x or set -a here.

PART_NAME=ryu_linux                                  # GPT name of the 55 GiB partition
SOLO_NAME=userdata                                   # holds Linux when there is no ryu_linux (solo/)
TRIES=100                                            # wait_for_device, 0.1 s each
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
BRIGHTNESS=4000                                      # of 16383
BACKLIGHT=/sys/class/backlight/panel0-backlight/brightness
BL_POWER=/sys/class/backlight/panel0-backlight/bl_power
SUPPLIES=/sys/class/power_supply
BOOTCONFIG=/proc/bootconfig
CMDLINE=/proc/cmdline
DRM_CLASS=/sys/class/drm
MDP_PM=/sys/devices/platform/soc/ae00000.qcom,mdss_mdp/power/control
CESTA_PM=/sys/devices/platform/soc/af20000.qcom,sde_cesta/power/control
P=
UI_PID=
WRONG=0

log() {
    echo "$*" >> $RUN/log || :
    echo "<6>ryu-early: $*" > /dev/kmsg || :
}

# --- system -----------------------------------------------------------------------------

start_system() {
    mount -t proc -o nodev,noexec,nosuid proc /proc || return 1
    # Android's vendor command line asks for a 60 s wait on every missing firmware file.
    echo 0 > /proc/sys/kernel/firmware_config/force_sysfs_fallback || :
    echo 0 > /proc/sys/kernel/sysrq || :
    mount -t sysfs -o nodev,noexec,nosuid sysfs /sys || return 1
    mount -t devtmpfs -o mode=0755,nosuid dev /dev || return 1
    mount -t tmpfs -o nosuid,nodev,mode=0755 run /run || return 1
    mkdir -m 700 $RUN || return 1
    exec > /dev/null 2>&1 < /dev/null
    printf /lib/firmware/postmarketos > /sys/module/firmware_class/parameters/path || :
    log "system ready"
}

# insmod does not read /proc/cmdline for loadable module parameters (unlike modprobe).
# Forward matching <module>.<param>=<value> tokens (notably msm_drm.dsi_display0=...).
load_modules() {
    dotted=
    for tok in $(cat "$CMDLINE" 2>/dev/null); do
        case "$tok" in *.*=*) dotted="$dotted $tok" ;; esac
    done
    while read -r module; do
        [ -n "$module" ] || continue
        base=${module##*/}
        base=${base%.ko}
        case "$base" in
            *-*) alt=$(printf '%s' "$base" | tr '-' '_') ;;
            *)   alt=$base ;;
        esac
        set --
        for tok in $dotted; do
            case "$tok" in
                "$base".*=*) set -- "$@" "${tok#*.}" ;;
                "$alt".*=*)  set -- "$@" "${tok#*.}" ;;
            esac
        done
        insmod "$module" "$@" || log "module failed: $module"
    done < "$1"
    log "modules loaded"
}

start_udev() {
    /usr/lib/systemd/systemd-udevd --daemon || return 1
    udevadm trigger --action=add || return 1
    udevadm settle --timeout=20 || log "udev settle timed out"
    log "udev ready"
}

# Qualcomm SDE registers Virtual (writeback) connectors before DSI-1 with status=connected.
# unl0kr picks the first connected connector, so force Virtual connectors off until switch_root.
set_virtual_connectors() {
    for c in "$DRM_CLASS"/card*-Virtual-*/status; do
        [ -w "$c" ] && echo "$1" > "$c" || :
    done
}

wait_for_display() {
    n=0
    until [ -e /dev/dri/card0 ] || [ $n -ge 200 ]; do n=$((n + 1)); sleep 0.1; done
    [ -e /dev/dri/card0 ] || { log "no display after 20 s"; return 1; }
    set_virtual_connectors off
    # Keep MDP/CESTA out of runtime-PM collapse between consecutive unl0kr screens and Phosh
    # handoff (sde_cesta mode2 entry fails in initramfs and breaks the next DRM client).
    [ ! -w "$MDP_PM" ] || echo on > "$MDP_PM" || :
    [ ! -w "$CESTA_PM" ] || echo on > "$CESTA_PM" || :
    if mount -t debugfs -o nodev,noexec,nosuid debugfs /sys/kernel/debug 2>/dev/null; then
        [ ! -w /sys/kernel/debug/dri/0/debug/panic ] || echo 0 > /sys/kernel/debug/dri/0/debug/panic || :
        umount /sys/kernel/debug 2>/dev/null || :
    fi
    log "display ready"
    backlight $BRIGHTNESS
}

backlight() {
    if [ "$1" = 0 ]; then
        [ ! -w "$BACKLIGHT" ] || echo 0 > "$BACKLIGHT" || :
        [ ! -w "$BL_POWER" ] || echo 4 > "$BL_POWER" || :
    else
        [ ! -w "$BL_POWER" ] || echo 0 > "$BL_POWER" || :
        if [ -w "$BACKLIGHT" ]; then
            [ "$1" -gt 1 ] && echo "$(($1 - 1))" > "$BACKLIGHT" || :
            echo "$1" > "$BACKLIGHT" || :
        fi
    fi
}

# After dsi_panel_disable resets the RM69260 OLED IC, brightness writes made while the panel
# is still off are dropped by sde_backlight. Re-apply brightness once DRM enables DSI-1.
backlight_kick() {
    (
        n=0
        while [ $n -lt 40 ]; do
            for e in "$DRM_CLASS"/card*-DSI-*/enabled; do
                [ -r "$e" ] && [ "$(cat "$e" 2>/dev/null)" = enabled ] && break 2
            done
            n=$((n + 1))
            sleep 0.1
        done
        sleep 0.2
        backlight "$BRIGHTNESS"
        sleep 0.5
        backlight "$BRIGHTNESS"
    ) > /dev/null 2>&1 < /dev/null &
}

power_off() { log "power off"; sync; while :; do poweroff -f || :; sleep 60; done; }
restart() { log "restart"; sync; reboot -f || :; sleep 60; power_off; }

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
    [ -p $RUN/events ] || mkfifo -m 600 $RUN/events || return 1
    exec 7<> $RUN/events
    for d in ${INPUTS:-/dev/input/event*}; do [ -e "$d" ] || continue; cat "$d" > $RUN/events & done
}

any_event() { timeout "$1" dd bs=4096 count=1 <&7 > /dev/null 2>&1; }

ui_stop() {
    [ -z "$UI_PID" ] || { kill "$UI_PID"; wait "$UI_PID"; } 2>/dev/null || :
    UI_PID=
}

# Show a message without waiting. Anything typed is thrown away.
ui_show() {
    ui_stop
    backlight $BRIGHTNESS
    backlight_kick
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
        backlight $BRIGHTNESS
        backlight_kick
        result=0
        P=$($UI -n -m "$1" 2>$RUN/ui.err < /dev/null) || result=$?
        { kill $watcher; wait $watcher; } 2>/dev/null || :
        if [ -e $RUN/idle ]; then P=; dark; continue; fi
        if [ $result = 0 ]; then [ -z "$P" ] || return 0; continue; fi
        failures=$((failures + 1))
        log "passphrase screen failed ($result): $(head -n 2 $RUN/ui.err 2>/dev/null | tr '\n' ' ')"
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
    backlight $BRIGHTNESS
    backlight_kick
    result=0
    timeout 300 $UI -m "$1 Type any letter and confirm to restart, or tap the power symbol to turn the phone off." > /dev/null 2>$RUN/ui.err < /dev/null || result=$?
    [ "$result" != 0 ] || restart
    log "fail screen exited ($result): $(head -n 2 $RUN/ui.err 2>/dev/null | tr '\n' ' ')"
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
        [ $n -lt $TRIES ] || return 1
        sleep 0.1
    done
}

# Sets P2. Filesystem labels and UUIDs play no part. A ryu_linux partition always wins, so Linux
# inside userdata is only used on a phone with the stock partition table. The kernel adds all
# partitions of a disk together: once userdata is there, ryu_linux needs no long wait.
find_root() {
    [ -z "$(block_device "PARTNAME=$SOLO_NAME")" ] || TRIES=10
    disk=$(wait_for_device "PARTNAME=$PART_NAME") || disk=
    TRIES=100
    [ -n "$disk" ] || disk=$(wait_for_device "PARTNAME=$SOLO_NAME") || return 1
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
        magic=$(dd if="$1" bs=1 skip=$at count=6 2>/dev/null | hexdump -v -e '1/1 "%02x"') || return 0
        # An incomplete read cannot establish that the header is absent.
        case "$magic" in
            4c554b53babe | 534b554cbabe) return 0 ;;
            *[!0-9a-f]*) return 0 ;;
            ????????????) ;;
            *) return 0 ;;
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
        status=0
        try_passphrase "$1" || status=$?
        case $status in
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

# --- YubiKey optional hardware unlock (fail-closed; passphrase fallback always kept) ------

yubikey_present() {
    for _ykv in "${SYS_USB:-/sys/bus/usb/devices}"/*/idVendor; do
        [ -r "$_ykv" ] || continue
        [ "$(tr -d ' \t\r\n' < "$_ykv" 2>/dev/null || :)" = "1050" ] && return 0
    done
    return 1
}

# Tries optional enrolled HMAC-SHA1 challenge-response (or FIDO2) unlock when a YubiKey is present
# AND the matching helper + config exist. Never removes or bypasses the unl0kr passphrase fallback.
try_yubikey_unlock() {
    _yk_conf="${YUBIKEY_CONF:-/ryu/yubikey.conf}"
    [ -f "$_yk_conf" ] && [ ! -L "$_yk_conf" ] || return 1
    yubikey_present || return 1
    _yk_slot= _yk_chal= _yk_mode=
    while IFS='=' read -r _yk_k _yk_v || [ -n "$_yk_k" ]; do
        case "$_yk_k" in
            SLOT) case "$_yk_v" in 1|2) _yk_slot="$_yk_v" ;; esac ;;
            CHALLENGE_HEX)
                case "$_yk_v" in
                    *[!0-9a-fA-F]*) ;;
                    *) [ "${#_yk_v}" -eq 64 ] && _yk_chal="$_yk_v" ;;
                esac
                ;;
            MODE) case "$_yk_v" in hmac-sha1-only|hmac-sha1-composite) _yk_mode="$_yk_v" ;; esac ;;
        esac
    done < "$_yk_conf"
    [ -n "$_yk_slot" ] && [ -n "$_yk_chal" ] || return 1
    if [ "$_yk_mode" = "hmac-sha1-only" ] && command -v "${YKCHALRESP:-ykchalresp}" >/dev/null 2>&1; then
        ui_show "Touch your YubiKey to unlock Linux..."
        P=$("${YKCHALRESP:-ykchalresp}" "-$_yk_slot" -x "$_yk_chal" 2>/dev/null | tr -d ' \t\r\n') || { P=; return 1; }
        case "$P" in
            *[!0-9a-fA-F]*) P=; return 1 ;;
        esac
        [ "${#P}" -eq 40 ] || { P=; return 1; }
        if try_passphrase "$1"; then
            log "unlocked via YubiKey challenge-response"
            return 0
        fi
        P=
        log "YubiKey unlock did not match; falling back to passphrase"
        return 1
    fi
    return 1
}

open_root() {
    state=$(root_state "$1")
    log "root is $state"
    case $state in
        luks)
            if ! try_yubikey_unlock "$1"; then
                ask_passphrase "$1" "Enter your Linux passphrase." || return 1
            fi
            ;;
        encrypting)
            ask_passphrase "$1" "Encryption was interrupted. Enter your Linux passphrase to finish it. Connect the charger." || return 1
            recover "$1" && reencrypt --resume-only "$1" || return 1 ;;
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
    size=$(filesystem_bytes "$1") || return 1
    capacity=$(blockdev --getsize64 "$1") || return 1
    [ $((size + ROOM)) -le "$capacity" ]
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

# After a power cut in the middle of a stretch, cryptsetup refuses to go on until that stretch is
# put right from the copy in the header. Does nothing when the last stretch was finished.
recover() {
    ui_show "Checking the interrupted encryption..."
    result=0
    message=$(printf '%s' "$P" | cryptsetup repair --batch-mode --type luks2 --key-file=- "$1" 2>&1) || result=$?
    [ "$result" = 0 ] || log "recovery failed ($result): $message"
    return "$result"
}

# Encrypt (or finish encrypting) in place, showing progress. Safe to interrupt: cryptsetup
# keeps enough in the header to carry on, and root_state then says "encrypting".
reencrypt() {
    rm -f $RUN/done || return 1
    : > $RUN/progress || return 1
    (
        status=0
        printf '%s' "$P" | cryptsetup reencrypt --batch-mode --key-file=- --progress-frequency 1 "$@" > $RUN/progress 2>&1 || status=$?
        : > $RUN/done
        exit "$status"
    ) &
    worker=$!
    shown=-5
    while [ ! -e $RUN/done ] && kill -0 "$worker" 2>/dev/null; do
        percent=$(tr '\r' '\n' < $RUN/progress | sed -n 's/^Progress: *\([0-9]*\).*/\1/p' | tail -n 1)
        percent=${percent:-0}
        if [ "$percent" -ge $((shown + 5)) ]; then
            shown=$percent
            ui_show "Encrypting your Linux files: $percent%. Keep the charger connected."
        fi
        sleep 1
    done
    result=0
    wait "$worker" || result=$?
    [ "$result" = 0 ] || log "encryption stopped ($result): $(grep -v '^Progress' $RUN/progress | tail -n 2)"
    return "$result"
}

# --- starting Linux -----------------------------------------------------------------------

check_root() {
    status=0
    e2fsck -p /dev/mapper/$MAP > /dev/null 2>&1 || status=$?
    # Only uncorrected errors (4, optionally with corrected errors) merit repair.
    # Reboot-required, I/O failures, cancellation and operational errors stop boot.
    case $status in
        0|1) ;;
        4|5)
            ui_stop
            ask "The Linux files have errors. Type REPAIR to repair them. This can lose damaged files."
            case $P in REPAIR | repair | Repair) ;; *) P=; return 1 ;; esac
            P=
            ui_show "Repairing the Linux files..."
            status=0
            e2fsck -fy /dev/mapper/$MAP > /dev/null 2>&1 || status=$?
            [ "$status" -le 1 ] || return 1 ;;
        *) return 1 ;;
    esac
    # Uses the space left over by the encryption. Does nothing on later starts.
    size=$(filesystem_bytes /dev/mapper/$MAP) || return 1
    capacity=$(blockdev --getsize64 /dev/mapper/$MAP) || return 1
    [ "$size" -le "$capacity" ] || return 1
    [ "$capacity" -eq "$size" ] && return 0
    status=0
    e2fsck -fp /dev/mapper/$MAP > /dev/null 2>&1 || status=$?
    [ "$status" -le 1 ] || return 1
    resize2fs /dev/mapper/$MAP > /dev/null 2>&1 || return 1
    [ "$(filesystem_bytes /dev/mapper/$MAP)" = "$capacity" ]
}

decode_le32() {
    [ "$#" -eq 4 ] || return 1
    echo $(($1 + ($2 << 8) + ($3 << 16) + ($4 << 24)))
}

filesystem_bytes() {
    # Only the supported 4 KiB ext4 layout fits the enrollment calculation.
    # Offset 0x150 in the superblock holds the high half of s_blocks_count.
    for at in 1048 1360 1028; do
        bytes=$(dd if="$1" bs=1 skip=$at count=4 2>/dev/null | od -An -tu1) || return 1
        value=$(decode_le32 $bytes) || return 1
        case $at in
            1048) [ "$value" = 2 ] || return 1 ;;
            1360) [ "$value" = 0 ] || return 1 ;;
            1028) [ "$value" -gt 0 ] || return 1; echo $((value * 4096)) ;;
        esac
    done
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

# Units for a root that was installed before they existed (ramdisk.py UNITS). /run moves on into
# Linux, and the same file in the root's /etc wins. Linux can start without them.
stage_units() {
    mkdir -p "${1:-/run/systemd/system}" && cp -r "${2:-/ryu/units}/." "${1:-/run/systemd/system}/" || log "could not stage units"
}

# Any process except this one and kernel threads. The list is made before tr starts.
others() {
    for c in /proc/[0-9]*/cmdline; do
        [ "$c" = /proc/1/cmdline ] || [ -z "$(tr '\0' ' ' 2>/dev/null < "$c")" ] || return 0
    done
    return 1
}

# Input readers and screen helpers (which may hold a copy of the passphrase) must not live on in
# Linux. Not killall5: it spares its own session, so all of those, and fails if nothing else runs.
end_processes() {
    [ $$ = 1 ] || return 1                           # -1 means every process there is
    kill -9 -1 2>/dev/null || :                      # fails when there is nothing to kill
    n=0
    while others; do
        n=$((n + 1))
        [ $n -lt 30 ] || { log "processes would not end"; return 1; }
        sleep 0.1
    done
}

leave() {
    ui_stop
    set_virtual_connectors detect
    udevadm settle --timeout=5 || :
    udevadm control --exit || :
    exec 7>&-
    end_processes || return 1
    cp $RUN/log /run/ryu-early.log
    rm -rf $RUN
}
