#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Explicit input list for Ryu Arch (Arch Linux ARM / Plasma Mobile).
# Never pulls Phosh overlays, Kali keyrings, or Debian-built AudioReach ELFs.
set -euo pipefail
CFG_DIR=$(cd "$1" && pwd)
FB=$(dirname "$CFG_DIR")
NH_HW=$FB/nethunter-ryu/hw/rootfs
NH_MOBILE=$FB/nethunter-ryu/mobile
SLOTB_HW=${SLOTB_HW:-$FB/local-builds/slotb-hw}
RYU_ARCH_REPO=${RYU_ARCH_REPO:-$FB/local-builds/ryu-arch-repo}
TURNIP=${TURNIP:-$FB/local-builds/turnip-kgsl-26.3.2}

# Shared hardware config/scripts from nethunter-ryu/hw/rootfs (no Phosh drop-ins or Debian ELFs).
SHARED_HW_FILES=(
    etc/alsa/conf.d/60-ryu-agm.conf
    etc/backend_conf.xml
    etc/card-defs.xml
    etc/dbus-1/system.d/90-ryu-modemmanager.conf
    etc/dbus-1/system.d/org.Qti.AgmService.conf
    etc/modules-load.d/froggerpro-audio.conf
    etc/modules-load.d/froggerpro-modem.conf
    etc/pipewire/pipewire.conf.d/60-ryu-speaker.conf
    etc/pipewire/pipewire.conf.d/61-ryu-mic.conf
    etc/sysctl.d/90-ryu-hung-task.conf
    etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf
    etc/systemd/system/pd-mapper.service.d/zz-ryu-modem-ready.conf
    etc/systemd/system/rmtfs.service.d/froggerpro.conf
    etc/systemd/system/rmtfs.service.d/zz-ryu-modem-ready.conf
    etc/systemd/system/ryu-adsp-recovery.service
    etc/systemd/system/ryu-agm.service
    etc/systemd/system/ryu-audiopd.service
    etc/systemd/system/ryu-bt.service
    etc/systemd/system/ryu-cpu-governor.service
    etc/systemd/system/ryu-haptics.service
    etc/systemd/system/ryu-ims-data.service
    etc/systemd/system/ryu-mark-boot-successful.service
    etc/systemd/system/ryu-mobile-data.service
    etc/systemd/system/ryu-mobile-data-watch.service
    etc/systemd/system/ryu-modem-ready.service
    etc/systemd/system/ryu-modem.service
    etc/systemd/system/ryu-modem.service.d/ipa.conf
    etc/systemd/system/ryu-modem.service.d/zz-ryu-modem-ready.conf
    etc/systemd/system/tqftpserv.service.d/froggerpro.conf
    etc/systemd/user/pipewire.service.d/60-ryu-wait-agm.conf
    etc/udev/rules.d/59-froggerpro-ssc.rules
    etc/udev/rules.d/65-froggerpro-rmtfs.rules
    etc/udev/rules.d/70-froggerpro-kgsl.rules
    etc/udev/rules.d/72-ryu-haptics.rules
    etc/udev/rules.d/77-froggerpro-mm-ipa.rules
    etc/wireplumber/wireplumber.conf.d/60-ryu-audio.conf
    usr/bin/qbootctl
    usr/libexec/froggerpro-switch-android
    usr/libexec/ryu-adsp-recovery
    usr/libexec/ryu-bt-attach
    usr/libexec/ryu-bt-detach
    usr/libexec/ryu-btpower
    usr/libexec/ryu-charger
    usr/libexec/ryu-cpu-governor
    usr/libexec/ryu-haptics
    usr/libexec/ryu-modem
    usr/lib/systemd/system-generators/ryu-charger-generator
    usr/lib/systemd/system/ryu-charger.service
    usr/lib/systemd/system/ryu-charger.target
    usr/lib/systemd/system/ryu-reboot-marker.service
    usr/lib/tmpfiles.d/ryu-charger.conf
    usr/local/bin/ryu-audio-output
    usr/local/libexec/ryu-audio-route
    usr/local/libexec/ryu-call-audio
    usr/local/libexec/ryu-ims-data
    usr/local/libexec/ryu-mobile-data-watch
    usr/local/lib/systemd/user/ryu-call-audio.service
    usr/local/sbin/ryu-mobile-data
    usr/local/sbin/ryu-slotctl
    usr/local/share/dbus-1/services/org.mobian_project.CallAudio.service
)

files=(
    -C "$CFG_DIR" brand.py customize.sh packages ryu-plasma.service froggerpro-display-setup froggerpro-display-setup.service froggerpro-backlight-kick froggerpro-backlight-kick.service ryu-usb-ncm ryu-usb-ncm.service ryu-usb.nmconnection ryu-wifi-diag ryu-sim-activate ryu-sim-activate.service 95-ryu-arch-display.conf 99-ryu-accel.rules firstboot roles session gpu look apps blackarch
    -C "$TURNIP" libvulkan_freedreno.so
    -C "$NH_MOBILE" ryu-android-confirm ryukaeru-gtk4.css icons/kaeru-android.svg icons/kaeru-heart.svg icons/kaeru-search.svg icons/kaeru-tools.svg
    -C "$TOP" device/nothing/FroggerPro/branding/{kaeru-emblem-512.png,kaeru-wallpaper-1260x2800.jpg,icons/mipmap-xxxhdpi/ic_launcher.png}
    -C "$LINUX" ryu-linux-base/{install.sh,apps/ryu-control.py,apps/ryuheart_core.py,apps/kaeru-osint-linux.py,bin,etc,systemd,share}
    -C "$HW" "usr/lib/modules/$KVER" usr/lib/firmware usr/bin/qbootctl usr/lib/ld-musl-aarch64.so.1
    usr/sbin/msm-firmware-loader{,-unpack}.sh usr/lib/systemd/system/msm-firmware-loader{,-unpack}.service
    -C "$DEVICE" froggerpro-wifi-init ryu-adsp froggerpro-wifi.service ryu-adsp.service
    90-froggerpro-modules.conf 99-ryu-mdp.rules org.froggerpro.bootandroid.desktop
)

# A public image carries neither this phone's calibration nor vendor files. As in the public Kali image,
# ryu-first-start and ryu-vendor-files read them on the phone the image is installed on.
PUBLIC=${RYU_PUBLIC:-0}
PUBLIC_DIR=$FB/nethunter-ryu/public
public_files=(ryu-first-start ryu-first-start.service ryu-vendor-files ryu-vendor-files.service ryu-sensor-calibration.service vendor-files)
if [[ $PUBLIC != 0 ]]; then
    for i in "${!files[@]}"; do
        [[ ${files[i]} != usr/lib/firmware ]] || unset "files[i]"
    done
    # Open files only: the wireless rules database and the Wi-Fi driver's settings.
    files=("${files[@]}" -C "$HW" usr/lib/firmware/regulatory.db{,.p7s} usr/lib/firmware/wlan
        -C "$CFG_DIR" public camera/export-cameras.py)
fi

# Kaeru Camera: the sensor table comes from this phone's vendor files and the picture library from source.
# Both are made here at build time; the table holds vendor settings and stays out of git and public downloads.
CAMERA_VENDOR=${CAMERA_VENDOR:-$TOP/vendor/nothing/FroggerPro/proprietary/vendor/lib64/camera}
make_camera() {
    mkdir -p "$1/camera"
    [[ $PUBLIC != 0 ]] || python3 -I "$CFG_DIR/camera/export-cameras.py" "$CAMERA_VENDOR" "$1/camera/cameras.json" >/dev/null
    clang --target=aarch64-linux-gnu -O3 -mcpu=cortex-a78 -ffreestanding -fno-builtin -fno-stack-protector \
        -shared -fPIC -nostdlib -fuse-ld=lld -Wall -Werror -o "$1/camera/libkaeru-pixels.so" "$CFG_DIR/camera/kaeru_pixels.c"
}

check_calibration() {
    if [[ -d $SLOTB_HW ]]; then
        SLOTB_HW=$SLOTB_HW bash "$FB/nethunter-ryu/stage-slotb-hw.sh" --check-calibration >/dev/null
    elif [[ ${RYU_ARCH_REQUIRE_CALIBRATION:-0} == 1 ]]; then
        echo "Missing calibration staging dir: $SLOTB_HW" >&2
        exit 1
    else
        echo "Note: $SLOTB_HW not present; calibration files will be added once staged." >&2
    fi
}

check_ryu_repo() {
    if [[ -r $RYU_ARCH_REPO/ryu.db.tar.gz ]]; then
        if [[ -r $RYU_ARCH_REPO/SHA256SUMS ]]; then
            (cd "$RYU_ARCH_REPO" && sha256sum -c --quiet SHA256SUMS) || {
                echo "Step-6 repo SHA256SUMS verification failed: $RYU_ARCH_REPO" >&2
                exit 1
            }
        fi
    elif [[ ${RYU_ARCH_REQUIRE_STEP6:-0} == 1 ]]; then
        echo "Missing Step-6 local package repo: $RYU_ARCH_REPO/ryu.db.tar.gz" >&2
        exit 1
    else
        echo "Note: $RYU_ARCH_REPO/ryu.db.tar.gz not present; base image will build without Step-6 packages." >&2
    fi
}

case ${2:-} in
    --check)
        check_calibration
        check_ryu_repo
        trial=$(mktemp -d)
        make_camera "$trial" || { echo "Kaeru Camera parts can't be made (needs clang, lld and $CAMERA_VENDOR)" >&2; rm -rf "$trial"; exit 1; }
        rm -rf "$trial"
        (cd "$CFG_DIR/blackarch" && sha256sum -c --quiet SHA256SUMS) || { echo "BlackArch keyring files changed" >&2; exit 1; }
        [[ $PUBLIC == 0 ]] || files+=(-C "$PUBLIC_DIR" "${public_files[@]}")
        check_files=("${files[@]}" -C "$NH_HW" "${SHARED_HW_FILES[@]}" -C "$FB/nethunter-ryu" apps/install.sh)
        for ((i=0; i<${#check_files[@]}; ++i)); do
            if [[ ${check_files[i]} == -C ]]; then
                cd "${check_files[++i]}"
            else
                [[ -r ${check_files[i]} ]] || { echo "Missing input: $PWD/${check_files[i]}" >&2; exit 1; }
            fi
        done ;;
    --transfer)
        check_calibration
        check_ryu_repo
        umask 077
        make_camera "$WORK"
        tar --create --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" --exclude=__pycache__ \
            "${files[@]}" -C "$WORK" credential camera
        tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" --exclude=__pycache__ \
            --transform='flags=r;s|^|hw-overlay/|' -C "$NH_HW" "${SHARED_HW_FILES[@]}"
        tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" --exclude=__pycache__ \
            --transform='flags=r;s|^apps|kaeru-apps|' -C "$FB/nethunter-ryu" apps
        if [[ $PUBLIC != 0 ]]; then
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
                --transform='flags=r;s|^|first-start/|' -C "$PUBLIC_DIR" "${public_files[@]}"
        elif [[ -d $SLOTB_HW ]]; then
            # Calibration only — never transfer Debian-built ELF binaries into Arch.
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
                --transform='flags=r;s|^|calibration/|' -C "$SLOTB_HW" \
                etc/acdbdata usr/lib/firmware/qca var/lib/droid-juicer/sensors
        fi
        if [[ -r $RYU_ARCH_REPO/ryu.db.tar.gz ]]; then
            tar --append --owner=0 --group=0 --numeric-owner --file="$WORK/inputs.tar" \
                --transform='flags=r;s|^\./|ryu-repo/|;s|^\.$|ryu-repo|' -C "$RYU_ARCH_REPO" .
        fi ;;
    *) exit 2 ;;
esac
