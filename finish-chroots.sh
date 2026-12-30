#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Finish the FroggerPro setup from the PC (written 2026-11-22). Run steps one at a time:
#
#   frogger-build/finish-chroots.sh chroots    # blackarch + kali + verify (what flash-lineage.sh --with-chroots runs)
#   frogger-build/finish-chroots.sh blackarch  # build blackarch.img from the verified Arch Linux ARM tarball
#   frogger-build/finish-chroots.sh kali       # build kali.img from the NetHunter zip's rootfs (no kernel flash)
#   frogger-build/finish-chroots.sh apps       # install NetHunter, NetHunter Terminal, KeX, Store
#   frogger-build/finish-chroots.sh verify     # enter both chroots, check pacman/apt, fix image modes
#   frogger-build/finish-chroots.sh online     # phone needs internet: pacman -Syu + BlackArch strap.sh, apt upgrade
#   frogger-build/finish-chroots.sh recovery   # reboot to bootloader, flash Ryu Recovery to the active slot
#   frogger-build/finish-chroots.sh check-ota [recovery.img]  # verify Ryu Recovery in an extracted or locally built recovery
#   frogger-build/finish-chroots.sh all        # kali + apps + verify
#
# Every image step skips an image that already exists (a flash without --wipe keeps /data).
# Phone must be booted to Android with USB debugging allowed (except for `recovery`).
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
FB=$ROOT/frogger-build
OUT=$ROOT/out/target/product/FroggerPro
HOSTBIN=$ROOT/out/host/linux-x86/bin
ZIP=$ROOT/kali-nethunter-installer/nethunter-20261120_195142-froggerpro-los-seventeen-kalifs_full.zip
ARCH_TGZ=$FB/blackarch-dl/ArchLinuxARM-aarch64-latest.tar.gz   # with .md5 and .sig (GPG-checked 2026-11-22)
ALPINE_VER=3.21.3
ALPINE_DIR=$FB/alpine-dl
ALPINE_TGZ=$ALPINE_DIR/alpine-minirootfs-${ALPINE_VER}-aarch64.tar.gz
ALPINE_URL=https://dl-cdn.alpinelinux.org/alpine/v3.21/releases/aarch64/alpine-minirootfs-${ALPINE_VER}-aarch64.tar.gz

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }
sh_root() { adb shell "$1" | tr -d '\r'; }

need_adb_root() {
    local i
    for i in $(seq 1 120); do                      # up to 10 min: first boot after a flash is slow
        [ "$(adb get-state 2>/dev/null)" = device ] && [ "$(sh_root 'getprop sys.boot_completed' 2>/dev/null)" = 1 ] && break
        [ "$i" = 1 ] && echo "waiting for Android to finish booting (allow USB debugging on the phone if asked)..."
        sleep 5
    done
    [ "$(adb get-state 2>/dev/null)" = device ] || die "phone not on adb (boot Android, allow USB debugging)"
    adb root >/dev/null 2>&1 || true
    sleep 3; adb wait-for-device
    [ "$(sh_root 'id -u')" = 0 ] || die "adb root failed (userdebug build needed)"
}

# True if a recovery image's ramdisk is Ryu Recovery, not Lineage recovery.
is_ryu() (
    local img=$1 t
    t=$(mktemp -d) || return 1
    trap 'rm -rf -- "$t"' EXIT
    "$HOSTBIN/unpack_bootimg" --boot_img "$img" --out "$t/u" >/dev/null 2>&1 || return 1
    { lz4 -dc "$t/u/ramdisk" 2>/dev/null || cat "$t/u/ramdisk"; } > "$t/rd" || return 1
    grep -aq res/ryu/home.png "$t/rd"
)

step_blackarch() {
    need_adb_root
    say "BlackArch image"
    if [ "$(sh_root '[ -e /data/local/chroots/blackarch.img ] && echo yes')" = yes ]; then
        echo "blackarch.img already exists; skipping (delete it on the phone to rebuild)"; return
    fi
    [ -f "$ARCH_TGZ" ] && [ -f "$ARCH_TGZ.md5" ] || die "need $ARCH_TGZ and its .md5"
    (cd "$(dirname "$ARCH_TGZ")" && md5sum -c "$(basename "$ARCH_TGZ").md5") || die "tarball md5 mismatch"
    sh_root 'mkdir -p /data/local/chroots && chmod 700 /data/local/chroots'
    adb push "$ARCH_TGZ" "$ARCH_TGZ.md5" /data/local/chroots/ >/dev/null
    # The ROM's own first-boot script: ba-create.sh (checks the md5) + offline pacman keyring.
    adb shell 'chmod 600 /data/local/chroots/ArchLinuxARM-aarch64-latest.tar.gz*; sh /system_ext/bin/frogger-chroot-firstboot.sh'
    sh_root 'tail -3 /data/local/chroots/firstboot.log; chmod 600 /data/local/chroots/blackarch.img 2>/dev/null; ls -lsZ /data/local/chroots/blackarch.img'
    [ "$(sh_root '[ -e /data/local/chroots/blackarch.img ] && echo ok')" = ok ] || die "blackarch.img was not created (see firstboot.log)"
}

step_kali() {
    need_adb_root
    say "Kali image"
    if [ "$(sh_root '[ -e /data/local/chroots/kali.img ] && echo yes')" = yes ]; then
        echo "kali.img already exists; skipping (delete it on the phone to rebuild)"; return
    fi
    [ -f "$ZIP" ] || die "no NetHunter zip at $ZIP"
    adb push "$ROOT/device/nothing/FroggerPro/chroots/kali-create.sh" /data/local/tmp/kali-create.sh >/dev/null
    echo "streaming the Kali rootfs (1.8 GB xz, about 7 GB unpacked) into kali.img..."
    unzip -p "$ZIP" kalifs-full-arm64.tar.xz | xz -dc | adb shell 'sh /data/local/tmp/kali-create.sh'
    adb shell 'rm -f /data/local/tmp/kali-create.sh' >/dev/null 2>&1 || true
    sh_root 'tail -3 /data/local/chroots/kali-create.log; ls -lsZ /data/local/chroots/kali.img'
    [ "$(sh_root '[ -x /data/local/nhsystem/kali-arm64/usr/bin/apt ] && echo ok')" = ok ] || die "Kali rootfs missing after create (see kali-create.log)"
}

step_alpine() {
    need_adb_root
    say "Alpine Linux aarch64 image ($ALPINE_VER)"
    if [ "$(sh_root '[ -e /data/local/chroots/alpine.img ] && echo yes')" = yes ]; then
        echo "alpine.img already exists; skipping (delete it on the phone to rebuild)"; return
    fi
    mkdir -p "$ALPINE_DIR"
    if [ ! -f "$ALPINE_TGZ" ] || [ ! -f "$ALPINE_TGZ.sha256" ]; then
        echo "downloading official $ALPINE_URL ..."
        curl -fsSL "$ALPINE_URL" -o "$ALPINE_TGZ"
        curl -fsSL "${ALPINE_URL}.sha256" -o "${ALPINE_TGZ}.sha256"
    fi
    (cd "$ALPINE_DIR" && sha256sum -c "$(basename "$ALPINE_TGZ").sha256") || die "Alpine tarball sha256 mismatch"
    sh_root 'mkdir -p /data/local/chroots && chmod 700 /data/local/chroots'
    adb push "$ALPINE_TGZ" "${ALPINE_TGZ}.sha256" /data/local/chroots/ >/dev/null
    # Push latest ba-common.sh + alpine-create.sh to /data/local/tmp so it works even before next OTA!
    adb push "$ROOT/device/nothing/FroggerPro/chroots/ba-common.sh" \
             "$ROOT/device/nothing/FroggerPro/chroots/ba-mount.sh" \
             "$ROOT/device/nothing/FroggerPro/chroots/ba-enter.sh" \
             "$ROOT/device/nothing/FroggerPro/chroots/ba-umount.sh" \
             "$ROOT/device/nothing/FroggerPro/chroots/alpine-create.sh" \
             /data/local/tmp/ >/dev/null
    trap 'adb shell "rm -f /data/local/tmp/ba-*.sh /data/local/tmp/alpine-create.sh" >/dev/null 2>&1 || true' RETURN
    adb shell "chmod 600 /data/local/chroots/$(basename "$ALPINE_TGZ")*; sh /data/local/tmp/alpine-create.sh /data/local/chroots/$(basename "$ALPINE_TGZ") 8G"
    adb shell "rm -f /data/local/chroots/$(basename "$ALPINE_TGZ")*"
    [ "$(sh_root '[ -e /data/local/chroots/alpine.img ] && echo ok')" = ok ] || die "alpine.img was not created"
    # Bootstrap lightweight core/net toolkit if online
    if sh_root 'ping -c 1 -W 3 dl-cdn.alpinelinux.org >/dev/null 2>&1 && echo ok' | grep >/dev/null ok; then
        echo "bootstrapping Alpine core + net tools via apk..."
        adb shell 'CHROOT=alpine sh /data/local/tmp/ba-enter.sh /bin/sh -lc "apk update && apk add bash curl git openssh-client python3 nmap tcpdump tmux jq socat bind-tools iproute2 ca-certificates proxychains-ng"'
    fi
    adb shell 'rm -f /data/local/tmp/ba-*.sh /data/local/tmp/alpine-create.sh' >/dev/null 2>&1 || true
    trap - RETURN
}

step_apps() {
    need_adb_root
    say "NetHunter apps (StorePrivilegedExtension skipped: it only works as a ROM system app)"
    local t; t=$(mktemp -d)
    trap 'rm -rf -- "$t"' RETURN
    unzip -o -q "$ZIP" 'data/app/*.apk' -d "$t"
    for a in NetHunter NetHunterTerminal NetHunterKeX NetHunterStore; do
        printf '  %-20s ' "$a"; adb install -r -g "$t/data/app/$a.apk" 2>&1 | tail -1
    done
    rm -rf -- "$t"
    trap - RETURN
    echo "Open NetHunter once and grant it root in KernelSU-Next (Superuser tab)."
}

step_verify() {
    need_adb_root
    say "Image files"
    sh_root 'chmod 600 /data/local/chroots/*.img 2>/dev/null; ls -lsZ /data/local/chroots/*.img'
    say "BlackArch"
    adb shell 'sh /system_ext/bin/ba-enter.sh /bin/sh -c "pacman -V | sed -n 2p; grep ^NAME= /etc/os-release; pacman -Q | wc -l"' || echo "BlackArch enter FAILED"
    say "Kali"
    adb shell 'CHROOT=kali sh /system_ext/bin/ba-enter.sh /bin/sh -c "apt --version | head -1; grep ^PRETTY_NAME= /etc/os-release; dpkg-query -W -f=. | wc -c"' || echo "Kali enter FAILED"
    if [ "$(sh_root '[ -e /data/local/chroots/alpine.img ] && echo yes')" = yes ]; then
        say "Alpine"
        adb shell 'CHROOT=alpine sh /system_ext/bin/ba-enter.sh /bin/sh -c "apk --version; grep ^PRETTY_NAME= /etc/os-release; apk info | wc -l"' || echo "Alpine enter FAILED"
    fi
    say "Mounts"
    sh_root 'grep -E "chroots|nhsystem" /proc/mounts | cut -d" " -f2 | sort'
}

step_online() {
    need_adb_root
    say "Network check from the phone"
    sh_root 'ping -c 1 -W 3 archlinuxarm.org >/dev/null 2>&1 && echo online || echo OFFLINE' | grep >/dev/null online || die "phone has no internet"
    say "BlackArch: pacman -Syu"
    adb shell -t 'sh /system_ext/bin/ba-enter.sh /bin/bash -lc "pacman -Syu --noconfirm"'
    say "BlackArch: strap.sh (adds the BlackArch repo)"
    adb shell 'sh /system_ext/bin/ba-enter.sh /bin/bash -lc "cd /root && curl -fsSLO https://blackarch.org/strap.sh && sha1sum strap.sh"'
    echo "Compare that SHA1 with the one on https://blackarch.org/downloads.html#install-repo"
    read -r -p "Does it match? Type yes to run strap.sh: " ok
    [ "$ok" = yes ] || die "strap.sh not run"
    adb shell -t 'sh /system_ext/bin/ba-enter.sh /bin/bash -lc "cd /root && chmod +x strap.sh && ./strap.sh && pacman -Syu --noconfirm"'
    say "Kali: apt update + full-upgrade"
    adb shell -t 'CHROOT=kali sh /system_ext/bin/ba-enter.sh /bin/bash -lc "apt update && DEBIAN_FRONTEND=noninteractive apt -y full-upgrade"'
    echo "Install tool groups from the RyuHeart app (Packages tab), e.g. a BlackArch category or kali-tools-*."
}

step_recovery() {
    local img=$OUT/recovery.img
    [ -f "$img" ] || die "no $img"
    is_ryu "$img" || die "$img is not Ryu Recovery; rebuild first"
    if [ -f "$FB/check-ryu-recovery.py" ]; then
        python3 -I "$FB/check-ryu-recovery.py" "$img" --out "$OUT" --boot "$OUT/boot.img" --vendor-boot "$OUT/vendor_boot.img" \
            || die "Ryu Recovery check failed ($img); fix the reported issues before flashing"
    fi
    say "Rebooting to the bootloader"
    if [ "$(adb get-state 2>/dev/null)" = device ]; then adb reboot bootloader; fi
    echo "Waiting for fastboot (from Lineage recovery: Advanced -> Reboot to bootloader)..."
    for _ in $(seq 1 120); do fastboot devices | grep >/dev/null fastboot && break; sleep 2; done
    fastboot devices | grep >/dev/null fastboot || die "no fastboot device"
    local serials
    mapfile -t serials < <(fastboot devices | awk '$2 == "fastboot" { print $1 }')
    [ "${#serials[@]}" -eq 1 ] || die "expected exactly one fastboot device, found ${#serials[@]}"
    local fb_serial=${serials[0]}
    local prod unlocked s
    prod=$(fastboot -s "$fb_serial" getvar product 2>&1 | tr -d '\r' | awk '/^product:/{print $2; exit}')
    [[ ${prod,,} == froggerpro ]] || die "bootloader reports product '${prod:-none}', not FroggerPro"
    unlocked=$(fastboot -s "$fb_serial" getvar unlocked 2>&1 | tr -d '\r' | awk '/^unlocked:/{print $2; exit}')
    [ "$unlocked" = yes ] || die "bootloader is not unlocked (got '${unlocked:-unknown}')"
    s=$(fastboot -s "$fb_serial" getvar current-slot 2>&1 | tr -d '\r' | awk '/^current-slot:/{print $2; exit}')
    [[ "$s" = a || "$s" = b ]] || die "invalid current slot: '${s:-unknown}'"
    say "Flashing Ryu Recovery to recovery_$s"
    fastboot -s "$fb_serial" flash "recovery_$s" "$img"
    fastboot -s "$fb_serial" reboot
    echo "Done. Test with: adb reboot recovery"
}

step_check_ota() {
    if [ "$#" -gt 0 ]; then
        [ "$#" -eq 1 ] || die "usage: $0 check-ota [recovery.img]"
        is_ryu "$1" || die "$1 does not contain Ryu Recovery"
        echo "OK: selected OTA carries Ryu Recovery."
        return 0
    fi
    local tf=$OUT/obj/PACKAGING/target_files_intermediates/ryukaeruos_FroggerPro-target_files/IMAGES/recovery.img
    say "Recovery inside the OTA's target files"
    [ -f "$tf" ] || die "no $tf (build first)"
    ls -l --time-style=+%F_%T "$tf" "$OUT/recovery.img"
    if is_ryu "$tf" && cmp -s "$tf" "$OUT/recovery.img"; then
        echo "OK: OTAs now carry Ryu Recovery (patches/0013 + BOARD_COPY_RECOVERY_IMAGE_TO_TARGET_FILES)."
    else
        echo "NOT Ryu Recovery: the OTA would still install Lineage recovery. Check that patches/0013 is applied"
        echo "(./patches/apply-patches.sh) and BoardConfig.mk has BOARD_COPY_RECOVERY_IMAGE_TO_TARGET_FILES := true."
        exit 1
    fi
}

case "${1:-}" in
    chroots) step_blackarch; step_kali; step_alpine; step_verify ;;
    blackarch) step_blackarch ;;
    kali) step_kali ;;
    alpine) step_alpine ;;
    apps) step_apps ;;
    verify) step_verify ;;
    online) step_online ;;
    recovery) step_recovery ;;
    check-ota) step_check_ota "${@:2}" ;;
    all) step_kali; step_apps; step_verify ;;
    *) sed -n '2,16p' "$0"; exit 2 ;;
esac
