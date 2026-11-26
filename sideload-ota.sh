#!/usr/bin/env bash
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

ROOT=/mnt/frogger/FroggerPro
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

ZIP=${1:-$(ls -t "$OUT"/RyuKaeruOS-*.zip 2>/dev/null | head -n 1)}
[ -n "$ZIP" ] && [ -f "$ZIP" ] || die "no OTA zip (build first: brunch FroggerPro)"
unzip -p "$ZIP" META-INF/com/android/metadata 2>/dev/null | grep -qx 'ota-type=AB' \
    || die "$ZIP is not an A/B OTA package"

say "Preflight: $ZIP ($(date -r "$ZIP" '+%F %T'))"
"$FB/flash-lineage.sh" --check | tail -n 3
# The zip must come from the build that produced the checked images.
[ "$ZIP" -nt "$OUT/system_ext.img" ] || [ "$(stat -c %Y "$ZIP")" -ge "$(stat -c %Y "$OUT/system_ext.img")" ] \
    || die "$ZIP is older than the built images; rebuild or pass the right zip"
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
for upkg in org.froggerpro.chroots com.android.launcher3; do
    if adb shell dumpsys package "$upkg" 2>/dev/null | grep -q UPDATED_SYSTEM_APP; then
        echo "$upkg: removing hand-installed /data update so the ROM copy runs"
        adb shell pm uninstall-system-updates "$upkg" | tr -d '\r'
    fi
done
for p in org.froggerpro.chroots com.termux.x11 org.fdroid.fdroid com.offsec.nethunter.store; do
    printf '  %-28s %s\n' "$p" "$(adb shell pm path "$p" 2>/dev/null | tr -d '\r' | head -n 1 | sed 's/^package://')"
done
echo "Done."
