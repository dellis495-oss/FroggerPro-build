#!/usr/bin/env bash
# Invoked as the build user. Only these paths cross into the mapped namespace.
set -euo pipefail
CFG_DIR=$1
DEBIAN_CFG=$(dirname "$CFG_DIR")/debian-ryu
FOSSFROG_SHA=cb1ca15d92444fbcaa609a5d989b211b46ff21bb49f84f64a3abb86378180bfc
# Private hardware inputs (AudioReach build, Qualcomm audio/BT/sensor data): never in git.
SLOTB_HW=${SLOTB_HW:-$(dirname "$CFG_DIR")/local-builds/slotb-hw}
files=(
    -C "$CFG_DIR" brand.py customize.sh fossfrog.gpg logind-session.conf mobile hw tools public
    -C "$(dirname "$SLOTB_HW")" "$(basename "$SLOTB_HW")"
    -C "$DEBIAN_CFG" ryukaeru-tools.py
    -C "$KALI_NH_PRO" overlays/skel/.local/share/squeekboard/keyboards/terminal/us.yaml
    overlays/kali-motd/disable-minimal-warning
    -C "$TOP" device/nothing/FroggerPro/branding/{kaeru-emblem-512.png,kaeru-wallpaper-1260x2800.jpg,icons/mipmap-xxxhdpi/ic_launcher.png}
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
    files+=(-C "$HW" usr/lib/firmware/regulatory.db{,.p7s} usr/lib/firmware/wlan)
fi
case ${2:-} in
    --check)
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
        SLOTB_HW=$SLOTB_HW "$CFG_DIR/stage-slotb-hw.sh" --check >/dev/null
        printf '%s  %s\n' "$FOSSFROG_SHA" "$CFG_DIR/fossfrog.gpg" | sha256sum -c --quiet
        umask 077
        tar --create --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" --exclude=__pycache__ "${skip[@]}" \
            "${files[@]}" -C "$WORK" credential ;;
    *) exit 2 ;;
esac
