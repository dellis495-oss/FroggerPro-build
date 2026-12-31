#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Install the current build's RyuKaeruOS OTA zip through Ryu Recovery.
# The default way to update the phone from now on; flash-lineage.sh stays for fastboot
# recovery work (wipes, broken boots, first install).
#
#   frogger-build/sideload-ota.sh            # OTA matching the local build
#   frogger-build/sideload-ota.sh some.zip   # a specific OTA zip
#   frogger-build/sideload-ota.sh --check-only [some.zip]  # preflight without connecting to the phone
#
# What it does: preflight (same checks as flash-lineage.sh --check, plus "the OTA carries Ryu Recovery"),
# restart straight into Ryu Recovery's USB install, send the zip, wait for Android, then
# post-boot checks.
# An A/B OTA installs to the other slot and keeps /data (chroots, apps, settings).
# If that slot holds Linux, the OTA would replace its boot images, so the script stops before
# sideloading; when it cannot tell, Ryu Recovery checks again itself and refuses. To give up
# Linux, erase it in Ryu Recovery first (Wipe). Recoveries older than Ryu do not check.
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
OUT=$ROOT/out/target/product/FroggerPro
FB=$ROOT/frogger-build
. "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/linux-slot-guard.sh"
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }
state() { adb get-state 2>/dev/null || true; }
phone_prop() { adb shell getprop "$1" 2>/dev/null | tr -d '\r'; }
check_phone_device() {
    local phone_device
    phone_device=$(phone_prop ro.product.device) || die "could not read the connected device model"
    case "$phone_device" in
        FroggerPro|froggerPro) ;;
        *) die "connected device is not FroggerPro (${phone_device:-unknown})" ;;
    esac
    case ",$ota_devices," in
        *,"$phone_device",*) ;;
        *) die "OTA does not list the connected device ($phone_device)" ;;
    esac
}
check_installed_build() {
    local current_timestamp current_fingerprint
    current_timestamp=$(phone_prop ro.build.date.utc) || die "could not read the installed build timestamp"
    [[ "$current_timestamp" =~ ^[0-9]+$ ]] || die "invalid installed build timestamp"
    if (( 10#$current_timestamp > 10#$expected_timestamp )) &&
        ! grep -Fxq 'ota-downgrade=yes' <<< "$metadata"; then
        die "OTA is older than the installed build ($expected_timestamp < $current_timestamp)"
    fi
    current_fingerprint=$(phone_prop ro.build.fingerprint) || die "could not read the installed build fingerprint"
    if [[ "$current_timestamp" = "$expected_timestamp" && "$current_fingerprint" = "$expected_fingerprint" ]]; then
        say "This OTA is already installed."
        exit 0
    fi
}

wait_state() {   # wait_state <state> <seconds>
    local s=$1 t=$2 i
    for ((i = 0; i < t; i += 2)); do [ "$(state)" = "$s" ] && return 0; sleep 2; done
    return 1
}

# refuse_linux_target <recovery|device>: stop if the OTA would overwrite Linux. In Android the
# slot is often unreadable (no su for adb), so only recovery treats "unknown" as a reason to stop.
refuse_linux_target() {
    local where=$1 current target kind
    current=$(phone_prop ro.boot.slot_suffix || true)
    if target=$(ota_target_slot "$current"); then
        kind=$(target_slot_kind "$target" "$where")
    else
        target= kind=unknown
    fi
    case "$kind" in
        android) echo "  ok  target slot ${target#_} holds Android boot images" ;;
        linux) die "slot ${target#_} holds Linux. This OTA would replace its boot images, so nothing was installed.
       To give up Linux on that slot, erase it in Ryu Recovery (Wipe) and run this again." ;;
        *)  [ "$where" = recovery ] || return 0
            die "could not tell whether the other slot holds Linux, so nothing was installed.
       To give up a Linux there, erase it in Ryu Recovery (Wipe) and run this again." ;;
    esac
}

CHECK_ONLY=0
while :; do
    case "${1:-}" in
        --check-only) CHECK_ONLY=1; shift ;;
        --*) die "unknown option $1" ;;
        *) break ;;
    esac
done
[ "$#" -le 1 ] || die "usage: $0 [--check-only] [OTA.zip]"

EXPLICIT_ZIP=0
if [ -n "${1:-}" ]; then
    ZIP="$1"
    EXPLICIT_ZIP=1
else
    ZIP=$(bash "$FB/select-built-ota.sh" "$OUT")
fi
[ -n "$ZIP" ] && [ -f "$ZIP" ] || die "no OTA zip (build first: lunch ryukaeruos_FroggerPro-cp2a-user && m bacon)"
metadata=$(python3 -I - "$ZIP" <<'PY_META'
import sys
import zipfile

with zipfile.ZipFile(sys.argv[1]) as archive:
    print(archive.read("META-INF/com/android/metadata").decode("utf-8"))
PY_META
) || die "cannot read OTA metadata"
grep -Fxq 'ota-type=AB' <<< "$metadata" \
    || die "$ZIP is not an A/B OTA package"
if grep -Fxq 'ota-wipe=yes' <<< "$metadata"; then
    die "OTA requests a data wipe; this helper only supports updates that preserve /data"
fi
ota_devices=$(awk -F= '$1 == "pre-device" { print $2 }' <<< "$metadata")
case ",$ota_devices," in
    *,FroggerPro,*|*,froggerPro,*) ;;
    *) die "OTA does not target FroggerPro (pre-device: ${ota_devices:-missing})" ;;
esac
expected_fingerprint=$(awk -F= '$1 == "post-build" { print $2 }' <<< "$metadata")
expected_timestamp=$(awk -F= '$1 == "post-timestamp" { print $2 }' <<< "$metadata")
[[ -n "$expected_fingerprint" && "$expected_timestamp" =~ ^[0-9]+$ ]] \
    || die "OTA metadata is missing the target fingerprint or timestamp"

say "Preflight: $ZIP ($(date -r "$ZIP" '+%F %T'))"
# A later local build can have the same file name as a staged or published release.
zip_sha=$(sha256sum -- "$ZIP" | cut -d' ' -f1) && [[ "$zip_sha" =~ ^[0-9a-f]{64}$ ]] || die "cannot hash $ZIP"
echo "  SHA-256: $zip_sha"
zip_name=$(basename -- "$ZIP")
staged=$FB/releases/${zip_name%.zip}/$zip_name.sha256
if [ -f "$staged" ]; then
    if [ "$(cut -d' ' -f1 "$staged")" = "$zip_sha" ]; then
        echo "  ok  same file as the staged release"
    elif [ "$EXPLICIT_ZIP" -eq 1 ]; then
        echo "  WARNING: this is NOT the staged release of the same name in ${staged%/*}"
    else
        die "$ZIP has the same name as the release in ${staged%/*} but different content.
       Pass the zip you want as an argument."
    fi
fi
# Check that every required stock firmware partition is in the selected payload.
python3 -I - "$ZIP" "$ROOT" <<'PY_PAYLOAD' || die "OTA firmware check failed"
import base64
import hashlib
from pathlib import Path
import sys
import zipfile

from google.protobuf.message import DecodeError

zip_path, tree = sys.argv[1:]
root = Path(tree)
sys.path.insert(0, str(root / "system/update_engine/scripts"))
import update_payload

firmware = root / "device/nothing/FroggerPro/proprietary-firmware.txt"
required = {
    line.strip().split(".img", 1)[0]
    for line in firmware.read_text().splitlines()
    if line.strip() and not line.lstrip().startswith("#")
}
try:
    with zipfile.ZipFile(zip_path) as archive:
        if "payload_properties.txt" in archive.namelist():
            props = dict(
                line.split("=", 1)
                for line in archive.read("payload_properties.txt").decode("utf-8").splitlines()
                if "=" in line
            )
            want_hash = props.get("FILE_HASH", "").strip()
            if want_hash:
                h = hashlib.sha256()
                with archive.open("payload.bin") as raw:
                    for chunk in iter(lambda: raw.read(1 << 20), b""):
                        h.update(chunk)
                got_hash = base64.b64encode(h.digest()).decode("ascii")
                if got_hash != want_hash:
                    sys.exit(f"payload.bin SHA-256 mismatch ({got_hash} != {want_hash})")
        with archive.open("payload.bin") as stream:
            payload = update_payload.Payload(stream)
            payload.Init()
            names = {part.partition_name for part in payload.manifest.partitions}
except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile,
        update_payload.PayloadError, DecodeError) as exc:
    sys.exit(f"Cannot read OTA payload manifest: {exc}")

missing = sorted(required - names)
if missing:
    sys.exit("payload lacks firmware: " + " ".join(missing))
print(f"  ok  payload: {len(names)} partitions, incl. all {len(required)} stock firmware images")
PY_PAYLOAD
"$FB/flash-lineage.sh" --check | tail -n 3
if [ "$EXPLICIT_ZIP" -eq 0 ]; then
    # The auto-picked zip must come from the build that produced the checked images.
    [ "$ZIP" -nt "$OUT/system_ext.img" ] || [ "$(stat -c %Y "$ZIP")" -ge "$(stat -c %Y "$OUT/system_ext.img")" ] \
        || die "$ZIP is older than the built images; rebuild or pass the right zip"
fi
(
    recovery_check_dir=$(mktemp -d) || die "could not create an OTA recovery check directory"
    trap 'rm -rf -- "$recovery_check_dir"' EXIT
    python3 -I "$FB/extract-payload-images.py" "$ZIP" "$recovery_check_dir" recovery || exit 1
    "$FB/finish-chroots.sh" check-ota "$recovery_check_dir/recovery.img"
) || die "selected OTA failed recovery verification"
if [ "$CHECK_ONLY" -eq 1 ]; then
    say "OTA preflight passed. No device changes made."
    exit 0
fi

say "Phone"
phone_serial=$(adb get-serialno 2>/dev/null | tr -d '\r') || die "could not select a single ADB device"
[[ -n "$phone_serial" && "$phone_serial" != unknown ]] || die "ADB did not identify the connected device"
export ANDROID_SERIAL="$phone_serial"
# Streaming sideload does not stage the whole ZIP. Reserve working space for snapshots.
check_resources() {
    local charge free
    charge=$(adb shell cat /sys/class/power_supply/battery/capacity | tr -d '\r') || die "cannot read battery capacity"
    [[ $charge =~ ^[0-9]{1,3}$ ]] && (( 10#$charge >= 30 && 10#$charge <= 100 )) || die "Charge battery to at least 30% before sideload"
    if [[ $1 == device ]]; then
        free=$(adb shell df -k /data | awk 'END {print $4}') || die "cannot read free space"
        [[ $free =~ ^[0-9]+$ ]] && (( free >= 1048576 )) || die "Need at least 1 GiB free on /data for update headroom"
    else
        echo "Recovery cannot reliably inspect encrypted /data. Check snapshot space in Android." >&2
    fi
}
diagnostics() {
    [[ -f "$FB/health-report.py" ]] || return 0
    local file
    mkdir -p "$FB/logs" || return 0
    file=$(mktemp "$FB/logs/boot-health-XXXXXX.json") || return 0
    if python3 "$FB/health-report.py" --output "$file" >/dev/null; then
        echo "Boot diagnostics saved to $file"
    else
        echo "Boot diagnostics unavailable" >&2
    fi
}
source_slot=
case "$(state)" in
    device)
        check_phone_device
        check_installed_build
        check_resources device
        source_slot=$(phone_prop ro.boot.slot_suffix || true)
        refuse_linux_target device
        echo "Android is up; restarting into Ryu Recovery's USB install" ;;
    recovery) check_phone_device; refuse_linux_target recovery; check_resources recovery; echo "already in recovery" ;;
    sideload)
        # Sideload mode has no shell, so the other slot cannot be read.
        die "phone is already in sideload mode, where the other slot cannot be checked for Linux.
       Tap Cancel on the phone, start Android and run this again." ;;
    *) die "phone not on adb (boot Android with USB debugging allowed)" ;;
esac

# Not a shell command: adb stays off in Ryu Recovery until someone turns it on there.
trap 'rc=$?; trap - EXIT; if (( rc != 0 )); then diagnostics; fi; exit "$rc"' EXIT
adb reboot sideload-auto-reboot
wait_state sideload 180 || die "Ryu Recovery did not start its USB install within 3 min"

say "Sideloading (installs to the other slot; this takes a few minutes)"
if ! adb sideload "$ZIP"; then
    # Some recoveries reboot themselves even though adb reports a transfer error.
    # Only continue in that case. Leave recovery available to inspect a rejected update.
    [[ "$(state)" = device ]] || die "adb sideload failed; check the installation result in recovery"
fi

say "Rebooting"
for _ in $(seq 1 240); do
    case "$(state)" in
        recovery) adb reboot >/dev/null 2>&1 || die "adb could not reboot from recovery"; break ;;
        device) break ;;
    esac
    sleep 3
done
echo "waiting for Android (first boot after an update takes longer)..."
for _ in $(seq 1 120); do
    [ "$(phone_prop sys.boot_completed || true)" = 1 ] && break
    sleep 5
done
[ "$(phone_prop sys.boot_completed || true)" = 1 ] || die "Android did not finish booting in 10 min"

say "Post-boot"
installed_fingerprint=$(phone_prop ro.build.fingerprint || true)
installed_timestamp=$(phone_prop ro.build.date.utc || true)
[[ "$installed_fingerprint" = "$expected_fingerprint" && "$installed_timestamp" = "$expected_timestamp" ]] \
    || die "phone booted a different build; expected $expected_fingerprint ($expected_timestamp), got ${installed_fingerprint:-unknown} (${installed_timestamp:-unknown})"
if [[ "$source_slot" = _a || "$source_slot" = _b ]]; then
    installed_slot=$(phone_prop ro.boot.slot_suffix || true)
    [[ "$installed_slot" = _a || "$installed_slot" = _b ]] && [[ "$installed_slot" != "$source_slot" ]] \
        || die "phone did not boot the other slot; started on $source_slot, now ${installed_slot:-unknown}"
fi
adb shell 'echo "build: $(getprop ro.build.date)  slot: $(getprop ro.boot.slot_suffix)  $(getprop ro.kaeru.name) $(getprop ro.kaeru.version)"' | tr -d '\r'
diagnostics
trap - EXIT
crashes=$(adb shell 'logcat -b crash -d 2>/dev/null | grep -c "FATAL EXCEPTION IN SYSTEM PROCESS" || true' | tr -d '\r')
[ "${crashes:-0}" = 0 ] && echo "system_server: no crashes" || echo "WARNING: $crashes system_server crashes (adb logcat -b crash -d)"
# A /data update can take precedence over the OTA's copy of a system app.
for upkg in org.froggerpro.ryuheart com.android.launcher3; do
    if adb shell dumpsys package "$upkg" 2>/dev/null | grep -F -e UPDATED_SYSTEM_APP >/dev/null; then
        echo "WARNING: $upkg is using an installed app update. Post-boot tests may exercise that version."
    fi
done
for p in org.froggerpro.ryuheart com.termux.x11 org.fdroid.fdroid com.offsec.nethunter.store; do
    printf '  %-28s %s\n' "$p" "$(adb shell pm path "$p" 2>/dev/null | tr -d '\r' | head -n 1 | sed 's/^package://')"
done
echo "Done."
