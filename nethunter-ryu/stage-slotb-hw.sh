#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Stage the private slot b hardware inputs that must not live in git:
#   usr/local/            AudioReach graph manager + ALSA agm plugin + patched hexagonrpcd,
#                         built on the phone by dualboot-45g/slotb-audio/build-slotb-audio.sh
#   etc/acdbdata/         kera_qrd audio calibration (Qualcomm, from the Android build)
#   usr/lib/firmware/qca/ WCN6750 Bluetooth patch + NVM (Qualcomm, from the bluetooth partition)
#   var/lib/droid-juicer/sensors/  SSC sensor config (Android build) + THIS phone's persist
#                         calibration (per device: an image staged here is for this phone only)
#
#   nethunter-ryu/stage-slotb-hw.sh            check the staged folder (default, offline)
#   nethunter-ryu/stage-slotb-hw.sh --pull     fetch from the phone (read-only there) and out/
#
# Env: SLOTB_HW (default frogger-build/local-builds/slotb-hw), RYU_PHONE (ryu@172.16.42.1),
#      RYU_PHONE_KEY (~/.ssh/ryu_phone_ed25519), ANDROID_OUT (out/target/product/FroggerPro).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TOP=$(cd "$ROOT/.." && pwd)
SLOTB_HW=${SLOTB_HW:-$ROOT/local-builds/slotb-hw}
RYU_PHONE=${RYU_PHONE:-ryu@172.16.42.1}
RYU_PHONE_KEY=${RYU_PHONE_KEY:-$HOME/.ssh/ryu_phone_ed25519}
ANDROID_OUT=${ANDROID_OUT:-$TOP/out/target/product/FroggerPro}

CALIBRATION_REQUIRED=(
    etc/acdbdata/QRD_kera_acdb_cal.acdb etc/acdbdata/QRD_kera_workspaceFileXml.qwsp
    usr/lib/firmware/qca/msbtfw12.tlv usr/lib/firmware/qca/msnv12.bin
    var/lib/droid-juicer/sensors/vendor/etc/sensors/sns_reg_config
    var/lib/droid-juicer/sensors/mnt/vendor/persist/sensors/registry
)
DEBIAN_BIN_REQUIRED=(
    usr/local/bin/agm_server usr/local/bin/hexagonrpcd usr/local/bin/ryu-agm-route usr/local/bin/ryu-voice
    usr/local/lib/libagm.so.1 usr/local/lib/alsa-lib/libasound_module_pcm_agm.so
    usr/local/lib/aarch64-linux-gnu/libvulkan_freedreno.so
)
REQUIRED=("${DEBIAN_BIN_REQUIRED[@]}" "${CALIBRATION_REQUIRED[@]}")

fail() { echo "ERROR: $*" >&2; exit 1; }

check() {
    [[ -d $SLOTB_HW ]] || fail "$SLOTB_HW is missing (run with --pull)"
    for f in "${REQUIRED[@]}"; do [[ -e $SLOTB_HW/$f ]] || fail "missing $SLOTB_HW/$f"; done
    (cd "$SLOTB_HW" && sha256sum -c --quiet SHA256SUMS) || fail "SHA256SUMS mismatch in $SLOTB_HW"
    echo "slot b hardware inputs OK: $SLOTB_HW ($(grep -c . "$SLOTB_HW/SHA256SUMS") files)"
}

check_calibration() {
    [[ -d $SLOTB_HW ]] || fail "$SLOTB_HW is missing (run with --pull)"
    for f in "${CALIBRATION_REQUIRED[@]}"; do [[ -e $SLOTB_HW/$f ]] || fail "missing $SLOTB_HW/$f"; done
    [[ -r $SLOTB_HW/SHA256SUMS ]] || fail "missing $SLOTB_HW/SHA256SUMS"
    (cd "$SLOTB_HW" && grep -E '  (etc/acdbdata|usr/lib/firmware/qca|var/lib/droid-juicer/sensors)/' SHA256SUMS | sha256sum -c --quiet) \
        || fail "calibration SHA256SUMS mismatch in $SLOTB_HW"
    echo "slot b calibration inputs OK: $SLOTB_HW"
}

pull() {
    [[ -r $ANDROID_OUT/vendor/etc/acdbdata/kera_qrd/QRD_kera_acdb_cal.acdb ]] || fail "no Android build output at $ANDROID_OUT"
    ssh=(ssh -i "$RYU_PHONE_KEY" -o BatchMode=yes -o ConnectTimeout=8 "$RYU_PHONE")
    "${ssh[@]}" true || fail "cannot reach $RYU_PHONE (slot b over USB, SSH enabled)"
    tmp=$(mktemp -d "$SLOTB_HW.XXXXXX")
    trap 'rm -rf "$tmp"' EXIT
    chmod 700 "$tmp"
    # Built AudioReach tree: runtime files only (no headers, static libs, other boards' ACDBs).
    "${ssh[@]}" 'cd ~/ar/stage && tar --create --file=- --numeric-owner --owner=0 --group=0 \
        --exclude=usr/local/include --exclude="*.a" --exclude="*.la" --exclude="*/pkgconfig" \
        --exclude=usr/local/share/man --exclude=usr/local/share/doc --exclude=usr/local/etc/acdbdata usr/local' \
        | tar -x -C "$tmp"
    "${ssh[@]}" 'cd / && sudo -n tar --create --file=- --numeric-owner --owner=0 --group=0 \
        usr/local/lib/aarch64-linux-gnu/libvulkan_freedreno.so usr/local/bin/vulkaninfo \
        usr/lib/firmware/qca/msbtfw12.tlv usr/lib/firmware/qca/msbtfw12.ver usr/lib/firmware/qca/msnv12.bin \
        var/lib/droid-juicer/sensors/mnt/vendor/persist var/lib/droid-juicer/sensors/persist \
        var/lib/droid-juicer/sensors/sensors' | tar -x -C "$tmp"
    install -d "$tmp/etc/acdbdata" "$tmp/var/lib/droid-juicer/sensors/vendor/etc"
    install -m 644 "$ANDROID_OUT"/vendor/etc/acdbdata/kera_qrd/QRD_kera_{acdb_cal.acdb,workspaceFileXml.qwsp} "$tmp/etc/acdbdata/"
    cp -R --no-preserve=ownership "$ANDROID_OUT/vendor/etc/sensors" "$tmp/var/lib/droid-juicer/sensors/vendor/etc/"
    (cd "$tmp" && find . \( -type f -o -type l \) ! -name SHA256SUMS -printf '%P\n' | LC_ALL=C sort \
        | while IFS= read -r f; do [[ -L $f ]] || sha256sum "$f"; done > SHA256SUMS)
    rm -rf "$SLOTB_HW.old"
    [[ -d $SLOTB_HW ]] && mv "$SLOTB_HW" "$SLOTB_HW.old"
    mv "$tmp" "$SLOTB_HW"; trap - EXIT
    rm -rf "$SLOTB_HW.old"
    check
}

case ${1:-} in
    ''|--check) check ;;
    --check-calibration) check_calibration ;;
    --pull) pull ;;
    *) fail "usage: $0 [--check|--check-calibration|--pull]" ;;
esac
