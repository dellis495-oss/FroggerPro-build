#!/usr/bin/env bash
# Invoked as the build user. Only these paths cross into the mapped namespace.
set -euo pipefail
files=(
    -C "$1" brand.py customize.sh ryukaeru-tools.py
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
case ${2:-} in
    --check)
        for ((i=0; i<${#files[@]}; ++i)); do
            if [[ ${files[i]} == -C ]]; then
                cd "${files[++i]}"
            else
                [[ -r ${files[i]} ]] || { echo "Missing input: $PWD/${files[i]}" >&2; exit 1; }
            fi
        done ;;
    --transfer)
        umask 077
        tar --create --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
            "${files[@]}" -C "$WORK" credential ;;
    *) exit 2 ;;
esac
