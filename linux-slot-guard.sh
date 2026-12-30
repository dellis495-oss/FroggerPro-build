#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Sourced by sideload-ota.sh. Tells whether the slot an A/B OTA will overwrite holds Linux.
#
# An A/B OTA installs to the slot that is not running, and replaces its boot, init_boot,
# vendor_boot, dtbo, recovery and vbmeta images. The Linux bundles carry their root UUIDs in
# the boot image's kernel command line; Android's boot image does not. So the first 4 KiB of
# the target slot's boot image is enough, wherever the Linux root filesystem lives.
#
# Reads only. Needs root over adb: Ryu Recovery has it once USB debugging is on there, Android only if su is granted.

# ota_target_slot <current suffix>: prints the other slot's suffix.
ota_target_slot() {
    case "$1" in
        _a) echo _b ;;
        _b) echo _a ;;
        *) return 1 ;;
    esac
}

# boot_header_kind: reads a base64 boot image header on stdin; prints linux, android or unknown.
boot_header_kind() {
    python3 -I -c '
import base64, re, sys
try:
    header = base64.b64decode("".join(sys.stdin.read().split()), validate=True)
except ValueError:
    header = b""
if len(header) < 4096 or not header.startswith(b"ANDROID!"):
    print("unknown")
elif re.search(rb"pmos_(boot|root)|(?<![\w.])root=|plymouth|systemd\.", header):
    print("linux")
else:
    print("android")
'
}

# target_slot_kind <target suffix> <recovery|device>: prints linux, android or unknown.
target_slot_kind() {
    case "${1:-}" in
        _a|_b) ;;
        *) echo unknown; return 0 ;;
    esac
    local read_cmd="dd if=/dev/block/by-name/boot$1 bs=4096 count=1 2>/dev/null | base64"
    [ "$2" = recovery ] || read_cmd="su -c '$read_cmd'"
    { timeout 20 adb shell "$read_cmd" 2>/dev/null </dev/null || true; } | tr -d '\r' | boot_header_kind
}
