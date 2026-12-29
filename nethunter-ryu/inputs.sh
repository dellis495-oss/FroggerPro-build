#!/usr/bin/env bash
# Invoked as the build user. Only these paths cross into the mapped namespace.
set -euo pipefail
CFG_DIR=$1
DEBIAN_CFG=$(dirname "$CFG_DIR")/debian-ryu
FOSSFROG_SHA=cb1ca15d92444fbcaa609a5d989b211b46ff21bb49f84f64a3abb86378180bfc
# Private hardware inputs (AudioReach build, Qualcomm audio/BT/sensor data): never in git.
SLOTB_HW=${SLOTB_HW:-$(dirname "$CFG_DIR")/local-builds/slotb-hw}
# Prebuilt arm64 KaeruKeyboard stage (for RyuKaeru builds; plain keeps phosh-osk-stevia).
KAERU_KEYBOARD=${KAERU_KEYBOARD:-$(dirname "$(dirname "${TOP:-$(dirname "$(dirname "$CFG_DIR")")}")")/kaeru-keyboard/stage-arm64}
KAERU_KB_FILES=(
    usr/bin/kaeru-keyboard
    usr/bin/kaeru-keyboard-session
    usr/share/kaeru-keyboard/kaeru-keyboard.svg
    usr/share/kaeru-keyboard/words.tsv
    usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.desktop
    usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.service
)
check_kaeru_keyboard() {
    [[ ${RYU_PLAIN:-0} == 0 ]] || return 0
    [[ -d $KAERU_KEYBOARD ]] || { echo "Missing KaeruKeyboard stage: $KAERU_KEYBOARD" >&2; exit 1; }
    [[ -r $KAERU_KEYBOARD/SHA256SUMS ]] || { echo "Missing $KAERU_KEYBOARD/SHA256SUMS" >&2; exit 1; }
    for f in "${KAERU_KB_FILES[@]}"; do
        [[ -r $KAERU_KEYBOARD/$f ]] || { echo "Missing KaeruKeyboard input: $KAERU_KEYBOARD/$f" >&2; exit 1; }
    done
    (cd "$KAERU_KEYBOARD" && sha256sum -c --quiet SHA256SUMS) || { echo "SHA256SUMS mismatch in $KAERU_KEYBOARD" >&2; exit 1; }
}
# Prebuilt arm64 ryu-gestures stage (for RyuKaeru builds; skipped in plain builds).
RYU_GESTURES=${RYU_GESTURES:-$(dirname "$(dirname "${TOP:-$(dirname "$(dirname "$CFG_DIR")")}")")/ryu-gestures/stage-arm64}
RYU_GESTURES_FILES=(
    usr/bin/ryu-gestures
    usr/lib/systemd/user/ryu-gestures.service
)
check_ryu_gestures() {
    [[ ${RYU_PLAIN:-0} == 0 ]] || return 0
    [[ -d $RYU_GESTURES ]] || { echo "Missing ryu-gestures stage: $RYU_GESTURES" >&2; exit 1; }
    [[ -r $RYU_GESTURES/SHA256SUMS ]] || { echo "Missing $RYU_GESTURES/SHA256SUMS" >&2; exit 1; }
    for f in "${RYU_GESTURES_FILES[@]}"; do
        [[ -r $RYU_GESTURES/$f ]] || { echo "Missing ryu-gestures input: $RYU_GESTURES/$f" >&2; exit 1; }
    done
    (cd "$RYU_GESTURES" && sha256sum -c --quiet SHA256SUMS) || { echo "SHA256SUMS mismatch in $RYU_GESTURES" >&2; exit 1; }
}
# Optional verified v3 ryu-voice arm64 override (overrides older slotb-hw/usr/local/bin/ryu-voice when present).
RYU_VOICE_STAGE=${RYU_VOICE_STAGE:-$(dirname "$(dirname "${TOP:-$(dirname "$(dirname "$CFG_DIR")")}")")/ryu-voice-arm64}
check_ryu_voice_stage() {
    [[ -d $RYU_VOICE_STAGE ]] || return 0
    [[ -r $RYU_VOICE_STAGE/SHA256SUMS ]] || { echo "Missing $RYU_VOICE_STAGE/SHA256SUMS" >&2; exit 1; }
    [[ -x $RYU_VOICE_STAGE/ryu-voice ]] || { echo "Missing executable $RYU_VOICE_STAGE/ryu-voice" >&2; exit 1; }
    (cd "$RYU_VOICE_STAGE" && sha256sum -c --quiet SHA256SUMS) || { echo "SHA256SUMS mismatch in $RYU_VOICE_STAGE" >&2; exit 1; }
}
source "$CFG_DIR/camera/make-parts.sh"
files=(
    -C "$CFG_DIR" brand.py customize.sh fossfrog.gpg logind-session.conf mobile hw tools public apps
    -C "$(dirname "$SLOTB_HW")" "$(basename "$SLOTB_HW")"
    -C "$DEBIAN_CFG" ryukaeru-tools.py
    -C "$KALI_NH_PRO" overlays/kali-motd/disable-minimal-warning
    -C "$TOP" device/nothing/FroggerPro/branding/{kaeru-emblem-512.png,icons/mipmap-xxxhdpi/ic_launcher.png}
    -C "$TOP" device/nothing/FroggerPro/apps/KaeruCommon/res/font/{barlow_medium.ttf,barlow_bold.ttf}
    -C "$LINUX" ryu-linux-base/{install.sh,apps/ryu-control.py,apps/ryuheart_core.py,apps/kaeru-osint-linux.py,bin,etc,systemd,share}
    -C "$HW" "usr/lib/modules/$KVER" usr/lib/firmware usr/bin/qbootctl usr/lib/ld-musl-aarch64.so.1
    usr/sbin/msm-firmware-loader{,-unpack}.sh usr/lib/systemd/system/msm-firmware-loader{,-unpack}.service
    -C "$DEVICE" froggerpro-wifi-init ryu-adsp froggerpro-switch-android froggerpro-wifi.service ryu-adsp.service
    90-froggerpro-modules.conf 99-ryu-mdp.rules 90-froggerpro-wayland.conf org.froggerpro.bootandroid.desktop phoc.ini
    -C "$OVERLAY" etc/systemd/system/seatd.service.d/froggerpro.conf
    etc/systemd/system/phosh.service.d/{device-layout,froggerpro,native-session}.conf
    usr/share/froggerpro/display-panels/nothing,froggerpro.json
    usr/libexec/froggerpro-display-setup etc/systemd/system/froggerpro-display-setup.service
)
# A public image carries neither this phone's factory calibration nor proprietary vendor files.
# ryu-first-start and ryu-vendor-files read both from the phone the image is installed on.
skip=()
if [[ ${RYU_PUBLIC:-0} != 0 ]]; then
    sensors=slotb-hw/var/lib/droid-juicer/sensors
    skip=(--exclude=$sensors/mnt --exclude=$sensors/vendor --exclude=slotb-hw/etc/acdbdata
        --exclude=slotb-hw/usr/lib/firmware --exclude=slotb-hw/SHA256SUMS)
    for i in "${!files[@]}"; do
        [[ ${files[i]} != usr/lib/firmware ]] || unset "files[i]"
    done
    # Open files only: the wireless rules database and the Wi-Fi driver's settings.
    files+=(-C "$HW" usr/lib/firmware/regulatory.db{,.p7s} usr/lib/firmware/wlan
        -C "$CFG_DIR" camera/export-cameras.py)
fi
case ${2:-} in
    --check)
        check_kaeru_keyboard
        check_ryu_gestures
        check_ryu_voice_stage
        check_camera
        if [[ ${RYU_PLAIN:-0} == 0 ]]; then
            trial=$(mktemp -d)
            "$CFG_DIR/quick-setting/make.sh" "$trial/x.so" || { rm -rf "$trial"; echo "The Phosh button can't be built" >&2; exit 1; }
            rm -rf "$trial"
        fi
        files=("${files[@]}")
        for ((i=0; i<${#files[@]}; ++i)); do
            if [[ ${files[i]} == -C ]]; then
                cd "${files[++i]}"
            else
                [[ -r ${files[i]} ]] || { echo "Missing input: $PWD/${files[i]}" >&2; exit 1; }
            fi
        done
        printf '%s  %s\n' "$FOSSFROG_SHA" "$CFG_DIR/fossfrog.gpg" | sha256sum -c --quiet
        SLOTB_HW=$SLOTB_HW "$CFG_DIR/stage-slotb-hw.sh" --check >/dev/null ;;
    --transfer)
        check_kaeru_keyboard
        check_ryu_gestures
        check_ryu_voice_stage
        SLOTB_HW=$SLOTB_HW "$CFG_DIR/stage-slotb-hw.sh" --check >/dev/null
        printf '%s  %s\n' "$FOSSFROG_SHA" "$CFG_DIR/fossfrog.gpg" | sha256sum -c --quiet
        umask 077
        make_camera "$WORK"
        tar --create --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" --exclude=__pycache__ "${skip[@]}" \
            "${files[@]}" -C "$WORK" credential camera
        if [[ ${RYU_PLAIN:-0} == 0 ]]; then
            mkdir -p "$WORK/quick-setting"
            cp "$CFG_DIR/quick-setting/ryu-android.plugin" "$WORK/quick-setting/"
            "$CFG_DIR/quick-setting/make.sh" "$WORK/quick-setting/libphosh-plugin-ryu-android.so"
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" -C "$WORK" quick-setting
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
                --transform='s|^|kaeru-keyboard/|' -C "$KAERU_KEYBOARD" "${KAERU_KB_FILES[@]}"
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
                --transform='s|^|ryu-gestures/|' -C "$RYU_GESTURES" "${RYU_GESTURES_FILES[@]}"
        fi
        if [[ -d $RYU_VOICE_STAGE ]]; then
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
                --transform='s|^|ryu-voice-stage/usr/local/bin/|' -C "$RYU_VOICE_STAGE" ryu-voice
        fi ;;
    *) exit 2 ;;
esac
