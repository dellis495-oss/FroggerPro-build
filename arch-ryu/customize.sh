#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Executed inside the staged Arch Linux ARM aarch64 rootfs during bootstrap.sh.
set -euo pipefail
r=${1:?missing Ryu Arch staging directory}
[[ ${ARCH_CUSTOMIZE_HOOK:-} == 1 ]] || exit 1
[[ $EUID == 0 && $r == /* && ! $r -ef / && -f $r/usr/lib/os-release ]]
grep -qx 'ID=archarm' "$r/usr/lib/os-release"

WORK="$r/tmp/ryukaeru-input"
export TOP="$WORK" LINUX="$WORK" DEVICE="$WORK" HW="$WORK"
[[ -s $WORK/credential ]]
umask 022

LINUX_USER=${LINUX_USER:-ryu}
[[ $LINUX_USER =~ ^[a-z][a-z0-9-]*$ ]] || exit 1

copy() { install -D -m "${3:-644}" "$1" "$r/$2"; }

# Disable ONLY Landlock filesystem sandboxing in pacman (kernel 6.6 lacks Landlock).
if grep -q '^#DisableSandboxFilesystem$' "$r/etc/pacman.conf"; then
    sed -i 's/^#DisableSandboxFilesystem$/DisableSandboxFilesystem/' "$r/etc/pacman.conf"
elif grep -q '^#DisableSandbox$' "$r/etc/pacman.conf"; then
    sed -i 's/^#DisableSandbox$/DisableSandbox/' "$r/etc/pacman.conf"
fi

# Ensure signed BlackArch & optional ryu repo stanzas sit LAST so ALARM always wins base pkgs.
if ! grep -q '^#\[blackarch\]' "$r/etc/pacman.conf"; then
    cat >> "$r/etc/pacman.conf" <<'PAC'

# Optional signed repositories (kept last so Arch Linux ARM supplies all base packages).
# Enable after installing blackarch-keyring / ryu-keyring on the device.
#[blackarch]
#SigLevel = Required DatabaseOptional
#Include = /etc/pacman.d/blackarch-mirrorlist

#[ryu]
#SigLevel = Required DatabaseOptional
#Server = https://ota.reapingonline.org/ryukaeruos/arch/$arch
PAC
fi

# Initialize a temporary build-time keyring, update, drop ALARM kernel/firmware, install core pkgs.
readarray -t PKGS < <(grep -vE '^\s*(#|$)' "$WORK/packages")
chroot "$r" /bin/bash -eu <<GUEST
pacman-key --init
pacman-key --populate archlinuxarm
# qemu-aarch64 on x86_64 cannot load aarch64 seccomp BPF (EINVAL 22), so pass --disable-sandbox
# only at build time; the shipped /etc/pacman.conf keeps only DisableSandboxFilesystem.
pacman -Syu --noconfirm --disable-sandbox
for drop in linux-aarch64 linux-firmware linux-firmware-whence; do
    pacman -Qq "\$drop" >/dev/null 2>&1 && pacman -Rdd --noconfirm "\$drop" || true
done
pacman -S --noconfirm --needed --disable-sandbox ${PKGS[*]}
pacman -Scc --noconfirm
# Remove build-time keyring so no shared private key ships in the image;
# ryu-firstboot.service generates a unique per-phone keyring on first start.
rm -rf /etc/pacman.d/gnupg
GUEST

# Install ryu-linux-base tools, control app, and shared vault units.
DESTDIR="$r" sh "$LINUX/ryu-linux-base/install.sh"

# Kernel modules & firmware matching the signed FroggerPro 6.6.143 boot chain.
mkdir -p "$r/usr/lib/modules/$KVER" "$r/usr/lib/firmware"
cp -R --no-preserve=ownership "$HW/usr/lib/modules/$KVER/." "$r/usr/lib/modules/$KVER/"
cp -R --no-preserve=ownership "$HW/usr/lib/firmware/." "$r/usr/lib/firmware/"
copy "$HW/usr/bin/qbootctl" usr/bin/qbootctl 755
copy "$HW/usr/lib/ld-musl-aarch64.so.1" usr/lib/ld-musl-aarch64.so.1 755
ln -sf ld-musl-aarch64.so.1 "$r/usr/lib/libc.musl-aarch64.so.1"
for item in msm-firmware-loader msm-firmware-loader-unpack; do
    copy "$HW/usr/sbin/$item.sh" "usr/sbin/$item.sh" 755
    copy "$HW/usr/lib/systemd/system/$item.service" "usr/lib/systemd/system/$item.service"
done
# Header v4 puts androidboot.slot_suffix in /proc/bootconfig, not /proc/cmdline.
python3 - "$r/usr/sbin/msm-firmware-loader.sh" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
old = '\techo "$ab_slot_suffix"'
new = ('\t[ -n "$ab_slot_suffix" ] || ab_slot_suffix=$(sed -n '
       '\'s/^androidboot\\.slot_suffix *= *"\\?\\(_[ab]\\)"\\?/\\1/p\' /proc/bootconfig 2>/dev/null | head -n1) || :\n'
       '\techo "$ab_slot_suffix"')
text = p.read_text()
assert text.count(old) == 1, "unexpected ab_get_slot layout in msm-firmware-loader.sh"
p.write_text(text.replace(old, new, 1))
PY

# Shared hardware scripts & configs (udev, modem, bt, haptics, charger, slot switcher).
for sub in etc usr; do
    if [[ -d $WORK/$sub ]]; then
        (cd "$WORK/$sub" && find . -mindepth 1 -type d -printf '%P\0') |
            while IFS= read -r -d '' d; do install -d -m 755 "$r/$sub/$d"; done
        (cd "$WORK/$sub" && find . -mindepth 1 ! -type d -printf '%P\0') |
            while IFS= read -r -d '' f; do
                if [[ -L $WORK/$sub/$f ]]; then ln -sfn "$(readlink "$WORK/$sub/$f")" "$r/$sub/$f"
                elif [[ -x $WORK/$sub/$f ]]; then install -m 755 "$WORK/$sub/$f" "$r/$sub/$f"
                else install -m 644 "$WORK/$sub/$f" "$r/$sub/$f"; fi
            done
    fi
done

# Optional calibration files (ACDB, BT firmware, SSC sensors — never Debian ELFs).
if [[ -d $WORK/calibration ]]; then
    cp -a --no-preserve=ownership "$WORK/calibration/." "$r/"
fi

# Device-specific Wi-Fi, ADSP, modules, MDP PM, accelerometer, Plasma Mobile session.
for name in froggerpro-wifi-init ryu-adsp froggerpro-switch-android; do
    copy "$DEVICE/$name" "usr/libexec/$name" 755
done
for unit in froggerpro-wifi ryu-adsp; do
    copy "$DEVICE/$unit.service" "usr/lib/systemd/system/$unit.service"
done
copy "$DEVICE/90-froggerpro-modules.conf" usr/lib/modules-load.d/90-froggerpro.conf
copy "$DEVICE/99-ryu-mdp.rules" usr/lib/udev/rules.d/99-ryu-mdp.rules
copy "$WORK/99-ryu-accel.rules" usr/lib/udev/rules.d/99-ryu-accel.rules
copy "$DEVICE/org.froggerpro.bootandroid.desktop" usr/share/applications/org.froggerpro.bootandroid.desktop
copy "$WORK/ryu-plasma.service" usr/lib/systemd/system/ryu-plasma.service

# First-boot per-phone keyring/machine-id setup + resumable role installer.
copy "$WORK/firstboot/ryu-firstboot" usr/libexec/ryu-firstboot 755
copy "$WORK/firstboot/ryu-firstboot.service" usr/lib/systemd/system/ryu-firstboot.service
copy "$WORK/roles/ryu-role-install" usr/bin/ryu-role-install 755
install -d "$r/usr/share/ryu-roles"
install -m 644 "$WORK"/roles/*.list "$r/usr/share/ryu-roles/"

# Without user namespaces: UPower PrivateUsers=no and Podman host PID/no pids limit.
if [[ ${KERNEL_NS:-0} == 0 ]]; then
    install -d "$r/etc/systemd/system/upower.service.d" "$r/etc/containers/containers.conf.d"
    printf '[Service]\nPrivateUsers=no\n' > "$r/etc/systemd/system/upower.service.d/90-froggerpro.conf"
    cat > "$r/etc/containers/containers.conf.d/50-froggerpro.conf" <<'CONTAINERS'
[containers]
pidns = "host"
pids_limit = 0
CONTAINERS
fi

# Power key handled by Plasma Mobile / powerdevil; logind ignores it.
install -d "$r/etc/systemd/logind.conf.d"
printf '[Login]\nHandlePowerKey=ignore\n' > "$r/etc/systemd/logind.conf.d/90-froggerpro-power.conf"

# Create login user (minimal hardware groups), lock root, enable wheel sudo.
chroot "$r" /bin/bash -eu <<GUEST
for g in wheel video input render audio network rfkill; do
    getent group "\$g" >/dev/null || groupadd --system "\$g"
done
id "$LINUX_USER" >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash -G wheel,video,input,render,audio,network,rfkill "$LINUX_USER"
passwd -l root
mkdir -p /etc/sudoers.d
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/10-wheel
chmod 0440 /etc/sudoers.d/10-wheel
GUEST
{ printf '%s:' "$LINUX_USER"; cat "$WORK/credential"; } | chroot "$r" chpasswd -e
install -Dm644 /dev/null "$r/var/lib/systemd/linger/$LINUX_USER"

# Brand as Ryu Arch (keeps ID=archarm intact).
python3 "$WORK/brand.py" "$r"

# Record installed package manifest for release tracking and rollback.
chroot "$r" pacman -Q > "$r/usr/share/ryu-arch-packages.tsv"

# Slot B fstab: keep unsigned pmOS_boot unmounted by default.
printf 'UUID=%s / ext4 defaults 0 1\nUUID=%s /boot ext2 ro,nodev,nosuid,noexec,noauto,nofail 0 0\n' \
    "$ROOT_ID" "$BOOT_ID" > "$r/etc/fstab"

# Clean staging inputs (including login hash).
rm -rf -- "$WORK"

# Keep SSH and server units off by default.
for unit in sshd.service sshd.socket avahi-daemon.service avahi-daemon.socket cups.service; do
    systemctl --root="$r" disable "$unit" 2>/dev/null || true
done
systemctl --root="$r" mask systemd-repart.service systemd-firstboot.service

# Enable Plasma Mobile, core hardware, first-boot keyring, and shared vault shutdown.
systemctl --root="$r" enable \
    ryu-plasma.service seatd.service NetworkManager.service systemd-resolved.service \
    bluetooth.service ModemManager.service \
    msm-firmware-loader.service msm-firmware-loader-unpack.service \
    froggerpro-wifi.service ryu-adsp.service ryu-firstboot.service \
    ryu-ids.timer ryu-posture.service ryu-shared-shutdown.service \
    ryu-bt.service ryu-haptics.service \
    ryu-cpu-governor.service ryu-mark-boot-successful.service ryu-reboot-marker.service
# Enable Step-6 modem daemons only when their Arch packages are present.
for unit in rmtfs.service tqftpserv.service pd-mapper.service ryu-modem.service; do
    if [[ -e $r/usr/lib/systemd/system/$unit || -e $r/etc/systemd/system/$unit ]]; then
        systemctl --root="$r" enable "$unit" 2>/dev/null || true
    fi
done
systemctl --root="$r" set-default graphical.target

# Restore systemd-resolved stub symlink (host resolv.conf was copied for build-time pacman).
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$r/etc/resolv.conf"
# Empty machine-id so ryu-firstboot generates a unique ID per phone.
: > "$r/etc/machine-id"
