#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Can KWin itself draw this phone's screen through Turnip? Phoc could not: gles2 over Zink left
# old frames behind, so an unlocked app showed through the lock screen (zz-turnip-gpu.conf).
# Run on slot B over USB SSH. It stops Phosh, runs KWin for a while, then starts Phosh again.
#
#   kwin-probe.sh check               what is installed (changes nothing)
#   kwin-probe.sh gpu [--go]          KWin through Zink on Turnip
#   kwin-probe.sh gpu-full [--go]     the same, redrawing whole frames (no partial damage)
#   kwin-probe.sh cpu [--go]          KWin's software renderer, for comparison
#   --seconds N                       how long KWin stays up (default 120, 20 to 900)
#
# Without --go it only prints the plan. While it runs, the phone shows an UNLOCKED terminal.
set -euo pipefail
UNIT=ryu-kwin-probe
RYU_USER=${RYU_USER:-ryu}
ICD=${RYU_ICD:-/usr/local/share/vulkan/icd.d/freedreno_icd.aarch64.json}
REPORT=/tmp/kwin-probe.txt
SELF=$(readlink -f "${BASH_SOURCE[0]}")

fail() { echo "STOP: $*" >&2; exit 1; }

terminal() {
    local app
    for app in konsole kgx foot xterm; do
        if command -v "$app" >/dev/null; then echo "$app"; return; fi
    done
    return 1
}

# Reads KWin's support information on stdin. Prints what drew the screen.
judge() {
    local text
    text=$(cat)
    case "${text,,}" in
        *llvmpipe*|*softpipe*) echo "software" ;;
        *turnip*)              echo "turnip" ;;
        *qpainter*)            echo "software" ;;
        *)                     echo "unknown" ;;
    esac
}

mode_env() {
    case $1 in
        gpu|gpu-full)
            printf '%s\n' KWIN_COMPOSE=O2ES LIBGL_ALWAYS_SOFTWARE=0 GALLIUM_DRIVER=zink \
                MESA_LOADER_DRIVER_OVERRIDE=zink "VK_DRIVER_FILES=$ICD"
            [[ $1 != gpu-full ]] || echo KWIN_USE_BUFFER_AGE=0 ;;
        cpu) printf '%s\n' KWIN_COMPOSE=Q ;;
    esac
}

check() {
    local missing=0 tool
    for tool in kwin_wayland gdbus systemd-run; do
        if command -v "$tool" >/dev/null; then echo "  ok       $tool"
        else echo "  MISSING  $tool"; missing=1; fi
    done
    if terminal >/dev/null; then echo "  ok       terminal: $(terminal)"; else echo "  MISSING  a terminal"; missing=1; fi
    if [[ -r $ICD ]]; then echo "  ok       Turnip: $ICD"; else echo "  MISSING  $ICD"; missing=1; fi
    if (( missing )); then
        echo "On Kali, KWin comes from: sudo apt install --no-install-recommends kwin-wayland libglib2.0-bin"
        return 1
    fi
}

# Runs inside KWin as the phone user: save what KWin reports, then leave a terminal to try out.
inside() {
    local try
    for try in {1..40}; do
        if gdbus call --session --dest org.kde.KWin --object-path /KWin \
            --method org.kde.KWin.supportInformation > "$REPORT.new" 2>/dev/null; then
            mv "$REPORT.new" "$REPORT"
            break
        fi
        sleep 0.5
    done
    exec "$(terminal)"
}

run() {
    local mode=$1 seconds=$2 line result
    local -a env=()
    while read -r line; do env+=("--setenv=$line"); done < <(mode_env "$mode")
    [[ $EUID == 0 ]] || exec sudo "$SELF" "$mode" --seconds "$seconds" --go
    # A running probe would lose its way back to Phosh if a second one replaced it.
    ! systemctl is-active --quiet "$UNIT" || fail "$UNIT is already running"
    systemctl is-active --quiet phosh.service || fail "Phosh is not running, so there is nothing to return to"
    rm -f "$REPORT" "$REPORT.new"
    # ExecStopPost runs however KWin ends: closed, crashed or out of time.
    systemd-run --unit="$UNIT" --collect --quiet \
        -p User="$RYU_USER" -p PAMName=login -p TTYPath=/dev/tty1 -p StandardInput=tty \
        -p StandardOutput=journal -p StandardError=journal \
        -p Conflicts="phosh.service getty@tty1.service" -p After="phosh.service getty@tty1.service" \
        -p RuntimeMaxSec="$seconds" -p TimeoutStopSec=8 \
        -p "ExecStopPost=+/usr/bin/systemctl --no-block start phosh.service" \
        --setenv=XDG_VTNR=1 --setenv=XDG_SEAT=seat0 --setenv=XDG_SESSION_TYPE=wayland "${env[@]}" \
        kwin_wayland --exit-with-session="$SELF inside"
    echo "KWin is starting. On the phone: type, scroll, turn the screen off and on, and watch for"
    echo "flicker or leftover pieces of old frames. Stop early with: sudo systemctl stop $UNIT"
    while systemctl is-active --quiet "$UNIT"; do sleep 1; done
    if [[ -s $REPORT ]]; then
        result=$(judge < "$REPORT")
        echo "Drawn by: $result (details: $REPORT)"
    else
        result=none
        echo "KWin never answered. See: journalctl -b -u $UNIT"
    fi
    systemctl start phosh.service || fail "Phosh did not come back. Restart the phone."
    if [[ $mode == cpu ]]; then [[ $result == software ]]; else [[ $result == turnip ]]; fi
}

main() {
    local mode=${1:-} go=0 seconds=120
    [[ -n $mode ]] || { sed -n '4,/^set -euo/{ /^set -euo/!s/^# \{0,1\}//p; }' "$SELF"; exit 0; }
    shift
    while (( $# )); do
        case $1 in
            --go) go=1 ;;
            --seconds) seconds=${2:-}; shift
                [[ $seconds =~ ^[1-9][0-9]{1,2}$ ]] && (( seconds >= 20 && seconds <= 900 )) ||
                    fail "--seconds must be 20 to 900" ;;
            *) fail "Unknown option: $1" ;;
        esac
        shift
    done
    case $mode in
        check) check ;;
        inside) inside ;;
        judge) judge ;;
        gpu|gpu-full|cpu)
            check || fail "Install what is missing first"
            echo "Plan: stop Phosh, run KWin for up to $seconds seconds, start Phosh again."
            echo "Open work in the Phosh session will be lost. The phone shows an unlocked terminal meanwhile."
            mode_env "$mode" | sed 's/^/  /'
            (( go )) || { echo "Dry run: nothing changed. Add --go to do it."; exit 0; }
            run "$mode" "$seconds" ;;
        *) fail "Unknown mode: $mode" ;;
    esac
}
main "$@"
