#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Install the newest RyuKaeruOS OTA zip through AERA recovery's ADB sideload (2026-11-23).
# The default way to update the phone from now on; flash-lineage.sh stays for fastboot
# recovery work (wipes, broken boots, first install).
#
#   frogger-build/sideload-ota.sh            # newest out/.../RyuKaeruOS-*.zip
#   frogger-build/sideload-ota.sh some.zip   # a specific OTA zip
#
# What it does: preflight (same checks as flash-lineage.sh --check, plus "the OTA carries AERA"),
# reboot to recovery, start sideload with AERA's `twrp sideload` (or asks you to tap
# Advanced -> ADB Sideload), send the zip, reboot, wait for Android, then post-boot checks.
# An A/B OTA installs to the other slot and keeps /data (chroots, apps, settings).
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
OUT=$ROOT/out/target/product/FroggerPro
FB=$ROOT/frogger-build
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }
state() { adb get-state 2>/dev/null || true; }
wait_state() {   # wait_state <state> <seconds>
    local s=$1 t=$2 i
    for ((i = 0; i < t; i += 2)); do [ "$(state)" = "$s" ] && return 0; sleep 2; done
    return 1
}

EXPLICIT_ZIP=0
if [ -n "${1:-}" ]; then
    ZIP="$1"
    EXPLICIT_ZIP=1
else
    ZIP=$(ls "$OUT"/RyuKaeruOS-*-FroggerPro.zip 2>/dev/null | sort -V | tail -n 1 || true)
fi
[ -n "$ZIP" ] && [ -f "$ZIP" ] || die "no OTA zip (build first: brunch FroggerPro)"
unzip -p "$ZIP" META-INF/com/android/metadata 2>/dev/null | grep >/dev/null -x 'ota-type=AB' \
    || die "$ZIP is not an A/B OTA package"

say "Preflight: $ZIP ($(date -r "$ZIP" '+%F %T'))"
# The payload must carry exactly the stock firmware listed in proprietary-firmware.txt
# (xbl/abl/tz/modem/...): a partial set would leave the target slot with mismatched firmware.
python3 -I - "$ZIP" "$ROOT/device/nothing/FroggerPro/proprietary-firmware.txt" <<'PY' || die "OTA firmware check failed"
import re, struct, sys, zipfile
zf, fl = sys.argv[1:3]
want = {l.split(".img")[0] for l in open(fl).read().split("\n") if l.strip() and not l.startswith("#")}
p = zipfile.ZipFile(zf).open("payload.bin")
h = p.read(24)
if h[:4] != b"CrAU": sys.exit("payload.bin has no CrAU header")
m = p.read(struct.unpack(">Q", h[12:20])[0])
def varint(b, i):
    r = s = 0
    while True:
        c = b[i]; i += 1; r |= (c & 0x7f) << s; s += 7
        if c < 0x80: return r, i
names, i = set(), 0
while i < len(m):
    k, i = varint(m, i); f, t = k >> 3, k & 7
    if t == 0: _, i = varint(m, i)
    elif t == 1: i += 8
    elif t == 5: i += 4
    elif t == 2:
        n, i = varint(m, i); sub = m[i:i + n]; i += n
        if f == 13:
            j = 0
            while j < len(sub):
                kk, j = varint(sub, j); ff, tt = kk >> 3, kk & 7
                if tt == 2:
                    ll, j = varint(sub, j)
                    if ff == 1: names.add(sub[j:j + ll].decode())
                    j += ll
                elif tt == 0: _, j = varint(sub, j)
                elif tt == 1: j += 8
                elif tt == 5: j += 4
missing = sorted(want - names)
if missing: sys.exit("payload lacks firmware: " + " ".join(missing))
print(f"  ok  payload: {len(names)} partitions, incl. all {len(want)} stock firmware images")
PY
"$FB/flash-lineage.sh" --check | tail -n 3
if [ "$EXPLICIT_ZIP" -eq 0 ]; then
    # The auto-picked zip must come from the build that produced the checked images.
    [ "$ZIP" -nt "$OUT/system_ext.img" ] || [ "$(stat -c %Y "$ZIP")" -ge "$(stat -c %Y "$OUT/system_ext.img")" ] \
        || die "$ZIP is older than the built images; rebuild or pass the right zip"
fi
"$FB/finish-chroots.sh" check-ota | tail -n 1

say "Phone"
case "$(state)" in
    device) echo "Android is up; rebooting to recovery"; adb reboot recovery ;;
    recovery) echo "already in recovery" ;;
    sideload) echo "already in sideload mode" ;;
    *) die "phone not on adb (boot Android or AERA recovery, USB debugging allowed)" ;;
esac

if [ "$(state)" != sideload ]; then
    wait_state recovery 180 || die "AERA recovery did not come up on adb within 3 min"
    sleep 5    # let AERA finish starting before talking to it
    echo "starting ADB sideload in AERA (twrp sideload)"
    adb shell twrp sideload >/dev/null 2>&1 || true
    if ! wait_state sideload 30; then
        echo "AERA did not start sideload by itself. On the phone: Advanced -> ADB Sideload -> swipe."
        wait_state sideload 300 || die "phone never entered sideload mode"
    fi
fi

say "Sideloading (installs to the other slot; this takes a few minutes)"
adb sideload "$ZIP" || {
    # adb reports the transfer end as an error on some recoveries even when the install worked.
    echo "adb sideload returned an error; checking the phone..."
}

say "Rebooting"
for _ in $(seq 1 240); do
    case "$(state)" in
        recovery) adb reboot >/dev/null 2>&1 || true; break ;;
        device) break ;;
    esac
    sleep 3
done
echo "waiting for Android (first boot after an update takes longer)..."
for _ in $(seq 1 120); do
    [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ] && break
    sleep 5
done
[ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ] || die "Android did not finish booting in 10 min"

say "Post-boot"
adb shell 'echo "build: $(getprop ro.build.date)  slot: $(getprop ro.boot.slot_suffix)  $(getprop ro.kaeru.name) $(getprop ro.kaeru.version)"' | tr -d '\r'
crashes=$(adb shell 'logcat -b crash -d 2>/dev/null | grep -c "FATAL EXCEPTION IN SYSTEM PROCESS" || true' | tr -d '\r')
[ "${crashes:-0}" = 0 ] && echo "system_server: no crashes" || echo "WARNING: $crashes system_server crashes (adb logcat -b crash -d)"
# Hand-installed updates into /data hide the ROM's newer copy at the same versionCode.
for upkg in org.froggerpro.ryuheart com.android.launcher3; do
    if adb shell dumpsys package "$upkg" 2>/dev/null | grep >/dev/null UPDATED_SYSTEM_APP; then
        echo "$upkg: removing hand-installed /data update so the ROM copy runs"
        adb shell pm uninstall-system-updates "$upkg" | tr -d '\r'
    fi
done
for p in org.froggerpro.ryuheart com.termux.x11 org.fdroid.fdroid com.offsec.nethunter.store; do
    printf '  %-28s %s\n' "$p" "$(adb shell pm path "$p" 2>/dev/null | tr -d '\r' | head -n 1 | sed 's/^package://')"
done
echo "Done."
