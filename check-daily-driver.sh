#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Ryū KaeruOS (FroggerPro) — Automated Hardware & Daily-Driver Verification Suite
# Probes every hardware HAL, radio, sensor, audio, camera, biometric, power, security,
# launcher, F-Droid, and chroot subsystem over ADB and prints a concise PASS/WARN/FAIL report.
set -uo pipefail

PASS=0
WARN=0
FAIL=0

say()  { printf '\n\033[1;36m=== %s ===\033[0m\n' "$*"; }
ok()   { printf '  \033[1;32m[PASS]\033[0m %s\n' "$*"; PASS=$((PASS + 1)); }
warn() { printf '  \033[1;33m[WARN]\033[0m %s\n' "$*"; WARN=$((WARN + 1)); }
fail() { printf '  \033[1;31m[FAIL]\033[0m %s\n' "$*"; FAIL=$((FAIL + 1)); }

sh_adb() { adb shell "$@" 2>/dev/null | tr -d '\r'; }

if [ "$(adb get-state 2>/dev/null || true)" != "device" ]; then
    echo "ERROR: No Android device in 'device' state on adb." >&2
    exit 1
fi
say "1. Core OS, Kernel, SELinux & Stability"
boot=$(sh_adb getprop sys.boot_completed)
slot=$(sh_adb getprop ro.boot.slot_suffix)
bdate=$(sh_adb getprop ro.build.date)
kver=$(sh_adb uname -r)
selinux=$(sh_adb getenforce)
[ "$boot" = "1" ] && ok "Boot completed (slot=$slot, build=$bdate)" || fail "sys.boot_completed=$boot"
echo "         kernel: $kver"
[ "$selinux" = "Enforcing" ] && ok "SELinux: Enforcing" || warn "SELinux: $selinux"
if crash_log=$(sh_adb 'logcat -b crash -d'); then
    crashes=$(grep -c 'FATAL EXCEPTION IN SYSTEM PROCESS' <<< "$crash_log" || true)
    [ "$crashes" = "0" ] && ok "system_server crashes: 0" || fail "system_server crashes: $crashes"
    lcrashes=$(grep -cE 'Process: (org[.]froggerpro[.]launcher|com[.]android[.]launcher3)(:[^,]+)?,' <<< "$crash_log" || true)
    [ "$lcrashes" = "0" ] && ok "Launcher crashes: 0" || fail "Launcher crashes: $lcrashes"
else
    warn "Crash buffer could not be read over ADB"
fi
if avc_ps=$(sh_adb 'logs=$(dmesg 2>/dev/null) || exit 1; printf "%s\n" "$logs" | grep -cE "avc:.*(power_stats|hal_charge|qcom_stats)" || true'); then
    [ "$avc_ps" = "0" ] && ok "Power/charger SELinux AVCs: 0" || warn "Power/charger AVCs in dmesg: $avc_ps"
else
    warn "Power/charger SELinux AVCs could not be checked (dmesg unavailable)"
fi

say "2. Cellular, SIM, RIL & IMS (VoLTE / VoWiFi)"
sim=$(sh_adb getprop gsm.sim.state)
op=$(sh_adb getprop gsm.operator.alpha)
nettype=$(sh_adb getprop gsm.network.type)
if grep -qE '(^|,)(READY|LOADED)(,|$)' <<< "$sim"; then
    ok "SIM ready (state=$sim, operator='${op:-none}', net='${nettype:-none}')"
else
    warn "SIM state=$sim (insert SIM to test calls/VoLTE/5G)"
fi
ims_dump=$(sh_adb 'dumpsys phone | grep -iE "mImsRegistered|isVolteEnabled|isWifiCallingEnabled|IMS registration|mVoiceRegState|mDataRegState" | head -n 12')
if [ -z "$ims_dump" ]; then
    ims_dump=$(sh_adb 'dumpsys activity service com.android.phone | grep -Eio "mImsRegistered[=: ]+(true|false)" | sort -u')
fi
if [ -n "$ims_dump" ]; then
    echo "$ims_dump" | sed 's/^/         /'
    if grep -qiE 'mImsRegistered[=:][[:space:]]*true|IMS registration[[:space:]]*[:=][[:space:]]*REGISTERED([[:space:],]|$)' <<< "$ims_dump"; then
        ok "IMS registration observed"
    else
        warn "IMS registration unconfirmed (verify with a carrier call)"
    fi
else
    warn "No IMS status lines in dumpsys phone"
fi
ril_proc=$(sh_adb 'ps -A | grep -E "qcrild|rild" | head -n 2')
[ -n "$ril_proc" ] && ok "RIL daemon running (qcrild)" || fail "No RIL daemon running"

say "3. Wi-Fi, Bluetooth, GNSS (GPS) & NFC"
wifi_ip=$(sh_adb 'ip -4 addr show wlan0 | awk "/inet /{print \$2}" | head -n 1')
wifi_up=$(sh_adb 'ip link show wlan0 | head -n 1')
if [ -n "$wifi_ip" ]; then
    ok "Wi-Fi wlan0 connected ($wifi_ip)"
elif [ -n "$wifi_up" ]; then
    warn "Wi-Fi wlan0 present (not connected to AP)"
else
    fail "Wi-Fi wlan0 interface missing"
fi
bt_state=$(sh_adb 'dumpsys bluetooth_manager | grep -i -m 1 -E "^[[:space:]]*State:[[:space:]]+[^[:space:]]" | xargs')
[ -n "$bt_state" ] && ok "Bluetooth manager alive ($bt_state)" || fail "Bluetooth manager state unavailable"
gnss_svc=$(sh_adb 'dumpsys location | grep -E "gps provider|gnss" -i | head -n 3')
gnss_hal=$(sh_adb 'ps -A | grep -i gnss | head -n 1')
[ -n "$gnss_hal" ] && ok "GNSS/GPS HAL running" || fail "GNSS HAL not running"
[ -n "$gnss_svc" ] && echo "         $gnss_svc" | head -n 3
nfc_state=$(sh_adb 'dumpsys nfc | grep -m1 "mState=" | xargs')
[ -n "$nfc_state" ] && ok "NFC service alive ($nfc_state)" || warn "NFC service unavailable"

say "4. Display, Touch & Refresh Rate"
disp_mode=$(sh_adb 'dumpsys display | grep -m1 "mActiveSfDisplayMode\|ActiveDisplayMode\|renderFrameRate" | xargs')
disp_res=$(sh_adb 'wm size | head -n 1')
touch_drv=$(sh_adb 'lsmod | grep -iE "focaltech|touch|fts" | head -n 2')
[ -n "$disp_res" ] && ok "Display active ($disp_res)" || fail "Display wm size failed"
[ -n "$disp_mode" ] && echo "         $disp_mode"
[ -n "$touch_drv" ] && ok "Touch driver loaded ($(echo "$touch_drv" | awk '{print $1}' | paste -sd,))" || warn "Touch module not in lsmod (may be built-in)"

say "5. Audio & Haptics (Vibration)"
if sound_cards=$(sh_adb 'cat /proc/asound/cards'); then
    if grep -qE '^[[:space:]]*[0-9]+[[:space:]]' <<< "$sound_cards"; then
        ok "ALSA sound card listed"
    else
        fail "No ALSA sound cards in /proc/asound/cards"
    fi
elif sh_adb 'dumpsys media.audio_flinger' | grep '^Output thread ' >/dev/null; then
    ok "AudioFlinger output thread present (ALSA list inaccessible)"
else
    warn "Cannot verify ALSA cards or AudioFlinger output"
fi
audio_hal=$(sh_adb 'ps -A | grep -i "audio.*service" | head -n 1')
[ -n "$audio_hal" ] && ok "Audio HAL running" || fail "Audio HAL not running"
vib_hal=$(sh_adb 'ps -A | grep -i vibrator | head -n 1')
vib_info=$(sh_adb 'dumpsys vibrator_manager | grep -iE "Vibrator id=|capabilities" | head -n 3')
if [ -n "$vib_hal" ] || [ -n "$vib_info" ]; then
    ok "Vibrator HAL online"
else
    fail "Vibrator HAL missing"
fi

say "6. Cameras (HAL + Lens Enumeration)"
cam_count=$(sh_adb 'dumpsys media.camera | grep -c "^  Device [0-9]" || true')
cam_hal=$(sh_adb 'ps -A | grep -i "camera.provider" | head -n 1')
if [ "${cam_count:-0}" -ge 2 ] && [ -n "$cam_hal" ]; then
    ok "Camera provider running — $cam_count camera devices enumerated"
else
    fail "Camera check failed (devices=${cam_count:-0}, hal=${cam_hal:-none})"
fi

say "7. Fingerprint (UDFPS) & Sensors"
fp_hal=$(sh_adb 'ps -A | grep -iE "fingerprint|biometrics" | head -n 2')
fp_dump=$(sh_adb 'dumpsys fingerprint | grep -iE "Sensor|enrolled|id=" | head -n 4')
if [ -n "$fp_hal" ]; then
    ok "Fingerprint/Biometrics HAL running"
    [ -n "$fp_dump" ] && echo "$fp_dump" | sed 's/^/         /'
else
    fail "Fingerprint HAL not running"
fi
sensor_list=$(sh_adb 'dumpsys sensorservice | grep -E "0x[0-9a-f]+\)"')
sensor_cnt=$(echo "$sensor_list" | grep -c "0x" || true)
if [ "${sensor_cnt:-0}" -ge 10 ]; then
    ok "Hardware sensors enumerated: $sensor_cnt"
else
    fail "Low hardware sensor count: ${sensor_cnt:-0}"
fi
for sname in Accelerometer Gyroscope Magnetometer Proximity Light; do
    if echo "$sensor_list" | grep >/dev/null -i "$sname"; then
        ok "  Sensor present: $sname"
    else
        warn "  Sensor not matched by name: $sname"
    fi
done

say "8. Battery, Charging, PowerStats & Thermal"
batt=$(sh_adb 'dumpsys battery | grep -E "level:|status:|temperature:|voltage:|AC powered:|USB powered:" | xargs')
[ -n "$batt" ] && ok "Battery: $batt" || fail "dumpsys battery failed"
pstats=$(sh_adb 'dumpsys powerstats | head -n 8')
if echo "$pstats" | grep >/dev/null -iE "Entity|PowerEntity|StateResidency|EnergyConsumer|RPMH|SOC"; then
    ok "PowerStats HAL returning live telemetry (no soft-reboot bug)"
else
    warn "PowerStats output minimal: $(echo "$pstats" | head -n 1)"
fi
therm=$(sh_adb 'dumpsys thermalservice | grep -F "Temperature{" | head -n 2 | xargs')
[ -n "$therm" ] && ok "Thermal service: $therm" || warn "Thermal service status unknown"

say "9. Encryption, KeyMint, USB & Media Codecs"
crypto=$(sh_adb getprop ro.crypto.state)
ctype=$(sh_adb getprop ro.crypto.type)
[ "$crypto" = "encrypted" ] && ok "Storage encryption: $crypto ($ctype)" || fail "Storage encryption: $crypto ($ctype)"
km_hal=$(sh_adb 'ps -A | grep -i keymint | head -n 1')
[ -n "$km_hal" ] && ok "KeyMint HAL running" || fail "KeyMint HAL not running"
c2_prop=$(sh_adb getprop debug.stagefright.c2inputsurface)
[ "$c2_prop" = "-1" ] && ok "Screen-record/scrcpy codec prop set (c2inputsurface=-1)" || warn "debug.stagefright.c2inputsurface='${c2_prop:-unset}'"
usb_state=$(sh_adb getprop sys.usb.state)
if [ -n "$usb_state" ]; then
    ok "USB state: $usb_state"
else
    if sh_adb 'dumpsys usb' | grep -E '^[[:space:]]*configured=true$' >/dev/null; then
        ok "USB gadget configured (USB manager)"
    else
        warn "USB gadget state unavailable (ADB connected)"
    fi
fi

say "10. Ryū KaeruOS Suite, Launcher, F-Droid Repos & Chroots"
launcher_path=$(sh_adb 'pm path org.froggerpro.launcher | head -n 1 | sed "s/^package://"')
launcher_system=$(sh_adb 'pm list packages -s org.froggerpro.launcher')
if [[ "$launcher_path" == /system_ext/* ]]; then
    ok "Running the ROM-bundled KaeruLauncher APK ($launcher_path)"
elif [[ "$launcher_path" == /data/app/* && "$launcher_system" == package:org.froggerpro.launcher ]]; then
    warn "Running a KaeruLauncher APK update; clean ROM launcher was not exercised"
elif [[ -n "$launcher_path" ]]; then
    warn "KaeruLauncher path: $launcher_path"
else
    fail "KaeruLauncher package missing"
fi

home=$(sh_adb 'cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME | tail -n 1')
if [[ "$home" == org.froggerpro.launcher/* ]]; then
    ok "KaeruLauncher is the default home"
else
    warn "Default home: ${home:-unavailable}"
fi

fd_json=$(sh_adb 'ls -lh /product/etc/org.fdroid.fdroid/additional_repos.json 2>/dev/null')
[ -n "$fd_json" ] && ok "F-Droid additional_repos.json present in /product/etc/org.fdroid.fdroid/" || fail "additional_repos.json missing"

store_extras=()
if [[ ${KAERU_PRIVILEGED_STORES:-false} == true ]]; then
    store_extras+=(org.fdroid.fdroid.privileged)
fi
missing=0
for pkg in \
    org.froggerpro.ryuheart org.froggerpro.files org.froggerpro.osint \
    org.froggerpro.privacyaudit org.froggerpro.glyph org.froggerpro.keyboard com.rifsxd.ksunext \
    org.fdroid.fdroid "${store_extras[@]}" \
    org.froggerpro.browser org.froggerpro.veil org.froggerpro.calculator im.molly.app chat.simplex.app \
    org.torproject.torbrowser ch.protonvpn.android \
    org.froggerpro.pass org.froggerpro.qr \
    org.froggerpro.camera org.froggerpro.messages org.froggerpro.gallery \
    dev.imranr.obtainium org.froggerpro.dolphy com.emanuelef.remote_capture; do
    pkg_path=$(sh_adb "pm path $pkg")
    if ! grep -q "^package:" <<< "$pkg_path"; then
        fail "Missing package: $pkg"
        missing=$((missing + 1))
    fi
done
if [ "$missing" -eq 0 ]; then
    ok "Expected Kaeru and bundled app packages present"
fi

if kaeru_mode=$(sh_adb '/system_ext/bin/kaeru-mode status 2>&1'); then
    ok "kaeru-mode: $(head -n 3 <<< "$kaeru_mode" | xargs)"
elif [[ $kaeru_mode == *"run as root"* ]]; then
    warn "kaeru-mode installed, status requires root"
else
    warn "kaeru-mode status unavailable"
fi

printf '\n\033[1mSummary: \033[32m%d PASS\033[0m  \033[33m%d WARN\033[0m  \033[31m%d FAIL\033[0m\n' "$PASS" "$WARN" "$FAIL"
exit "$FAIL"
