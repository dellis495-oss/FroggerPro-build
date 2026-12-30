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

PUBLIC=${RYU_PUBLIC:-0}   # safe to share: no login, carrier, calibration or vendor files
[[ $PUBLIC == [01] ]] || exit 1
copy() { install -D -m "${3:-644}" "$1" "$r/$2"; }

# Disable ONLY Landlock filesystem sandboxing in pacman (kernel 6.6 lacks Landlock).
if grep -q '^#DisableSandboxFilesystem$' "$r/etc/pacman.conf"; then
    sed -i 's/^#DisableSandboxFilesystem$/DisableSandboxFilesystem/' "$r/etc/pacman.conf"
elif grep -q '^#DisableSandbox$' "$r/etc/pacman.conf"; then
    sed -i 's/^#DisableSandbox$/DisableSandbox/' "$r/etc/pacman.conf"
fi

# BlackArch and the optional ryu repo sit LAST so ALARM always wins base pkgs. Its keyring and mirror list are
# the project's own packages, checked against its signing key when they were added (blackarch/SHA256SUMS).
if ! grep -q '^\[blackarch\]' "$r/etc/pacman.conf"; then
    (cd "$WORK/blackarch" && sha256sum -c --quiet SHA256SUMS)
    chroot "$r" /bin/bash -eu <<'GUEST'
pacman-key --init
pacman-key --populate archlinuxarm
sed -i 's/^CheckSpace$/#CheckSpace/' /etc/pacman.conf
# These packages are signed with the key that the first one brings, so trust exactly that key beforehand.
keys=$(mktemp -d)
bsdtar -xOf /tmp/ryukaeru-input/blackarch/blackarch-keyring-*.pkg.tar.zst usr/share/pacman/keyrings/blackarch.gpg > "$keys/blackarch.gpg"
pacman-key --add "$keys/blackarch.gpg"
pacman-key --lsign-key F9A6E68A711354D84A9B91637533BAFE69A25079
rm -rf "$keys"
pacman -U --noconfirm --needed --disable-sandbox /tmp/ryukaeru-input/blackarch/*.pkg.tar.zst
sed -i 's/^#CheckSpace$/CheckSpace/' /etc/pacman.conf
GUEST
    cat >> "$r/etc/pacman.conf" <<'PAC'

# Signed security tools (kept last so Arch Linux ARM supplies all base packages).
[blackarch]
SigLevel = Required DatabaseOptional
Include = /etc/pacman.d/blackarch-mirrorlist

# Optional. Enable after installing ryu-keyring on the device.
#[ryu]
#SigLevel = Required DatabaseOptional
#Server = https://ota.reapingonline.org/ryukaeruos/arch/$arch
PAC
fi

# Never install ALARM's own kernel, firmware, or mkinitcpio (signed boot chain supplies ours).
if ! grep -q '^IgnorePkg = .*linux-aarch64' "$r/etc/pacman.conf"; then
    sed -i '/^\[options\]/a IgnorePkg = linux-aarch64 linux-firmware* mkinitcpio' "$r/etc/pacman.conf"
fi

# Initialize a temporary build-time keyring, drop ALARM kernel/firmware/mkinitcpio BEFORE
# upgrading (saves ~350 MiB download and avoids emulated mkinitcpio), then install core pkgs.
# Disable CheckSpace only during the chroot build (bind-mounted /var/tmp confuses space checks).
CHECKSPACE_WAS_ON=0
if grep -q '^CheckSpace$' "$r/etc/pacman.conf"; then
    CHECKSPACE_WAS_ON=1
    sed -i 's/^CheckSpace$/#CheckSpace/' "$r/etc/pacman.conf"
fi
readarray -t PKGS < <(grep -vE '^\s*(#|$)' "$WORK/packages")
HAS_RYU_REPO=0
RYU_PACMAN_CONF_BACKUP=""
if [[ -r $WORK/ryu-repo/ryu.db.tar.gz ]]; then
    HAS_RYU_REPO=1
    ln -sfn ryu.db.tar.gz "$WORK/ryu-repo/ryu.db"
    [[ ! -r $WORK/ryu-repo/ryu.files.tar.gz ]] || ln -sfn ryu.files.tar.gz "$WORK/ryu-repo/ryu.files"
    RYU_PACMAN_CONF_BACKUP=$(mktemp)
    cp -a "$r/etc/pacman.conf" "$RYU_PACMAN_CONF_BACKUP"
    # Build-time only: shipped /etc/pacman.conf remains signed-only (no active [ryu]).
    cat >> "$r/etc/pacman.conf" <<'LOCALREPO'

[ryu]
SigLevel = Optional TrustAll
Server = file:///tmp/ryukaeru-input/ryu-repo
LOCALREPO
fi
chroot_status=0
chroot "$r" /bin/bash -eu <<GUEST || chroot_status=$?
pacman-key --init
pacman-key --populate archlinuxarm
# Remove ALARM kernel, linux-firmware*, and mkinitcpio before -Syu.
drop_pkgs=\$(pacman -Qq 2>/dev/null | grep -E '^(linux-aarch64|linux-firmware|mkinitcpio)' || true)
if [[ -n \$drop_pkgs ]]; then
    pacman -Rdd --noconfirm \$drop_pkgs
fi
# qemu-aarch64 on x86_64 cannot load aarch64 seccomp BPF (EINVAL 22), so pass --disable-sandbox
# only at build time; the shipped /etc/pacman.conf keeps only DisableSandboxFilesystem.
pacman -Syu --noconfirm --disable-sandbox
# Unquoted on purpose: this here-document is expanded first, so quotes would make one long package name.
pacman -S --noconfirm --needed --disable-sandbox ${PKGS[*]}
if [[ $HAS_RYU_REPO == 1 ]]; then
    pacman -Sy --noconfirm --disable-sandbox
    mapfile -t step6_pkgs < <(pacman -Slq ryu 2>/dev/null || true)
    # Include kaeru-keyboard explicitly whenever present in [ryu].
    if pacman -Si ryu/kaeru-keyboard >/dev/null 2>&1 && \
       ! printf '%s\n' "\${step6_pkgs[@]}" | grep -qx 'kaeru-keyboard'; then
        step6_pkgs+=(kaeru-keyboard)
    fi
    if (( \${#step6_pkgs[@]} > 0 )); then
        # iio-sensor-proxy-ssc replaces stock iio-sensor-proxy cleanly without conflict prompts.
        if printf '%s\n' "\${step6_pkgs[@]}" | grep -qx 'iio-sensor-proxy-ssc' && pacman -Qq iio-sensor-proxy >/dev/null 2>&1; then
            pacman -Rdd --noconfirm iio-sensor-proxy
        fi
        pacman -S --noconfirm --needed --disable-sandbox "\${step6_pkgs[@]/#/ryu/}"
    fi
fi
# Delete directly: pacman's own cache cleaning answers No under --noconfirm and keeps every download.
find /var/cache/pacman/pkg -mindepth 1 -delete
# Remove build-time keyring so no shared private key ships in the image;
# ryu-firstboot.service generates a unique per-phone keyring on first start.
rm -rf /etc/pacman.d/gnupg
GUEST
if [[ $HAS_RYU_REPO == 1 ]]; then
    mv -f "$RYU_PACMAN_CONF_BACKUP" "$r/etc/pacman.conf"
    rm -f "$r"/var/lib/pacman/sync/ryu.db* "$r"/var/lib/pacman/sync/ryu.files*
fi
if (( chroot_status != 0 )); then
    exit "$chroot_status"
fi
if [[ $CHECKSPACE_WAS_ON == 1 ]]; then
    sed -i 's/^#CheckSpace$/CheckSpace/' "$r/etc/pacman.conf"
fi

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
# Copied from hw-overlay/ so the patched msm-firmware-loader.sh and $HW firmware are untouched.
if [[ -d $WORK/hw-overlay ]]; then
    (cd "$WORK/hw-overlay" && find . -mindepth 1 -type d -printf '%P\0') |
        while IFS= read -r -d '' d; do install -d -m 755 "$r/$d"; done
    (cd "$WORK/hw-overlay" && find . -mindepth 1 ! -type d -printf '%P\0') |
        while IFS= read -r -d '' f; do
            if [[ -L $WORK/hw-overlay/$f ]]; then ln -sfn "$(readlink "$WORK/hw-overlay/$f")" "$r/$f"
            elif [[ -x $WORK/hw-overlay/$f ]]; then install -m 755 "$WORK/hw-overlay/$f" "$r/$f"
            else install -m 644 "$WORK/hw-overlay/$f" "$r/$f"; fi
        done
fi

# Optional calibration files (ACDB, BT firmware, SSC sensors — never Debian ELFs).
if [[ -d $WORK/calibration ]]; then
    cp -a --no-preserve=ownership "$WORK/calibration/." "$r/"
fi

# Ensure sysusers (e.g., fastrpc from ryu-hexagonrpcd) exist, then give hexagonrpcd
# read/write ownership of the SSC sensor registry.
if [[ -f $r/usr/lib/sysusers.d/hexagonrpcd.conf ]]; then
    chroot "$r" systemd-sysusers 2>/dev/null || systemd-sysusers --root="$r" 2>/dev/null || true
fi
chroot "$r" /bin/sh -eu -c 'if getent passwd fastrpc >/dev/null && [ -d /var/lib/droid-juicer/sensors ]; then chown -R fastrpc:fastrpc /var/lib/droid-juicer/sensors; fi'

# FroggerPro D-Bus user policy substitution, runtime firmware/DSP symlinks, and pd-mapper path override.
if [[ -f $r/etc/dbus-1/system.d/org.Qti.AgmService.conf ]]; then
    sed -i "s/<policy user=\"ryu\">/<policy user=\"$LINUX_USER\">/;s/ryu by name too/$LINUX_USER by name too/" \
        "$r/etc/dbus-1/system.d/org.Qti.AgmService.conf"
fi
if [[ -f $r/etc/dbus-1/system.d/90-ryu-modemmanager.conf ]]; then
    sed -i "s/<policy user=\"ryu\">/<policy user=\"$LINUX_USER\">/" \
        "$r/etc/dbus-1/system.d/90-ryu-modemmanager.conf"
fi
install -d "$r/usr/lib/firmware" "$r/var/lib/ryu-audio/dsproot"
ln -sfn /run/msm-firmware-loader/mnt/modem_b/image/modem_pr "$r/usr/lib/firmware/modem_pr"
ln -sfn /run/msm-firmware-loader/mnt/dsp_b "$r/var/lib/ryu-audio/dsproot/dsp"
ln -sfn /etc/acdbdata "$r/var/lib/ryu-audio/dsproot/acdb"
install -d "$r/etc/systemd/system/pd-mapper.service.d"
printf '/run/msm-firmware-loader/target\n' > "$r/etc/ryu-pd-path"
cat > "$r/etc/systemd/system/pd-mapper.service.d/froggerpro.conf" <<'PD'
[Unit]
After=msm-firmware-loader.service msm-firmware-loader-unpack.service
Wants=msm-firmware-loader.service msm-firmware-loader-unpack.service

[Service]
BindReadOnlyPaths=/etc/ryu-pd-path:/sys/module/firmware_class/parameters/path
PD

# Device-specific Wi-Fi, ADSP, modules, MDP PM, accelerometer, Plasma Mobile session.
# Keep hw-overlay's usr/libexec/froggerpro-switch-android (uses ryu-slotctl); do not overwrite it.
for name in froggerpro-wifi-init ryu-adsp; do
    copy "$DEVICE/$name" "usr/libexec/$name" 755
done
for unit in froggerpro-wifi ryu-adsp; do
    copy "$DEVICE/$unit.service" "usr/lib/systemd/system/$unit.service"
done
copy "$DEVICE/90-froggerpro-modules.conf" usr/lib/modules-load.d/90-froggerpro.conf
copy "$DEVICE/99-ryu-mdp.rules" usr/lib/udev/rules.d/99-ryu-mdp.rules
copy "$WORK/99-ryu-accel.rules" usr/lib/udev/rules.d/99-ryu-accel.rules
# The SSC accelerometer is mounted rotated 180 degrees relative to the panel.
install -Dm644 /dev/stdin "$r/usr/lib/udev/rules.d/61-froggerpro-accel-mount.rules" <<'ACCEL'
SUBSYSTEM=="misc", KERNEL=="fastrpc-adsp-secure", ENV{ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"
ACCEL
# Debian's hexagonrpcd package ships this rule; without it the sensor service cannot open the DSP.
install -Dm644 /dev/stdin "$r/usr/lib/udev/rules.d/60-hexagonrpcd.rules" <<'FASTRPC'
ACTION=="add", SUBSYSTEM=="misc", KERNEL=="fastrpc-*", OWNER="fastrpc", GROUP="fastrpc", MODE="0660"
FASTRPC
# Without -R it serves /usr/share/qcom, which does not exist here, and no sensor ever starts.
install -Dm644 /dev/stdin "$r/etc/systemd/system/hexagonrpcd.service.d/ryu-files.conf" <<'SENSORFILES'
[Service]
ExecStart=
ExecStart=/usr/bin/hexagonrpcd -s -f ${hexagonrpcd_device} -d ${hexagonrpcd_dsp} -R /var/lib/droid-juicer/sensors/
SENSORFILES
# A service that will not stop must not make a restart look like a freeze (systemd waits 90 s).
install -Dm644 /dev/stdin "$r/etc/systemd/system.conf.d/50-ryu-stop.conf" <<'STOPLIMIT'
[Manager]
DefaultTimeoutStopSec=20s
STOPLIMIT
install -Dm644 /dev/stdin "$r/etc/systemd/system/iio-sensor-proxy.service.d/ryu-stop.conf" <<'STOPLIMIT'
[Service]
TimeoutStopSec=5
STOPLIMIT
# Turning Bluetooth off also blocks the bt_power switch, which cuts the chip's power under the
# driver. Detach the driver then, and load its firmware again when Bluetooth is turned back on.
install -Dm644 /dev/stdin "$r/usr/lib/udev/rules.d/62-froggerpro-bt-power.rules" <<'BTPOWER'
ACTION=="change", SUBSYSTEM=="rfkill", ENV{RFKILL_NAME}=="bt_power", ENV{RFKILL_STATE}=="0", TEST!="/run/ryu-bt-cycle", RUN+="/usr/bin/systemctl --no-block stop ryu-bt.service"
ACTION=="change", SUBSYSTEM=="rfkill", ENV{RFKILL_NAME}=="bt_power", ENV{RFKILL_STATE}=="1", TEST!="/run/ryu-bt-cycle", RUN+="/usr/bin/systemctl --no-block start ryu-bt.service"
BTPOWER
copy "$DEVICE/org.froggerpro.bootandroid.desktop" usr/share/applications/org.froggerpro.bootandroid.desktop
copy "$WORK/froggerpro-display-setup" usr/libexec/froggerpro-display-setup 755
copy "$WORK/froggerpro-display-setup.service" usr/lib/systemd/system/froggerpro-display-setup.service
copy "$WORK/ryu-sim-activate" usr/libexec/ryu-sim-activate 755
copy "$WORK/ryu-sim-activate.service" usr/lib/systemd/system/ryu-sim-activate.service
copy "$WORK/froggerpro-backlight-kick" usr/libexec/froggerpro-backlight-kick 755
copy "$WORK/froggerpro-backlight-kick.service" usr/lib/systemd/system/froggerpro-backlight-kick.service
copy "$WORK/ryu-usb-ncm" usr/libexec/ryu-usb-ncm 755
copy "$WORK/ryu-usb-ncm.service" usr/lib/systemd/system/ryu-usb-ncm.service
copy "$WORK/ryu-usb.nmconnection" etc/NetworkManager/system-connections/ryu-usb.nmconnection 600
[[ $PUBLIC == 0 ]] || {
    # Fixed defaults, not somebody's saved networks: keep them with the system's own files.
    install -d "$r/usr/lib/NetworkManager/system-connections"
    mv "$r/etc/NetworkManager/system-connections/ryu-usb.nmconnection" "$r/usr/lib/NetworkManager/system-connections/"
}
# Without a saved mobile connection there is nothing for the Mobile Data switch to turn on.
# This private image uses the owner's carrier (Mint); a public one must leave the APN out.
install -Dm600 /dev/stdin "$r/etc/NetworkManager/system-connections/mobile-data.nmconnection" <<'MOBILE'
[connection]
id=Mobile data
type=gsm
autoconnect=false

[gsm]
apn=wholesale

[ipv4]
method=auto

[ipv6]
method=auto
MOBILE
if [[ $PUBLIC == 1 ]]; then
    # No carrier is assumed: ryu-mobile-data then uses the SIM's own default profile.
    sed -i '/^apn=/d' "$r/etc/NetworkManager/system-connections/mobile-data.nmconnection"
    mv "$r/etc/NetworkManager/system-connections/mobile-data.nmconnection" "$r/usr/lib/NetworkManager/system-connections/"
fi
copy "$WORK/ryu-wifi-diag" usr/local/bin/ryu-wifi-diag 755
install -d -m 755 "$r/etc/NetworkManager/conf.d"
cat > "$r/etc/NetworkManager/conf.d/10-ryu-wifi.conf" <<'NMWIFI'
[device]
wifi.backend=wpa_supplicant
wifi.scan-rand-mac-address=no

[connection]
wifi.cloned-mac-address=preserve
NMWIFI
chmod 644 "$r/etc/NetworkManager/conf.d/10-ryu-wifi.conf"
# As in Kali, where Wi-Fi works: udev must not rename wlan0 (froggerpro-wifi-init waits for that
# name and reloads the driver without it) or replace the address the modem hands over.
install -d -m 755 "$r/etc/systemd/network"
ln -sfn /dev/null "$r/etc/systemd/network/99-default.link"
copy "$WORK/95-ryu-arch-display.conf" etc/environment.d/95-ryu-arch-display.conf
copy "$WORK/ryu-plasma.service" usr/lib/systemd/system/ryu-plasma.service
# Graphics chip: our Turnip driver, and KWin without cap_sys_nice (with it the screen stays empty).
echo "b753aa107673eeb556c69509d230802837f0641d910253a06332d688d8254532  $WORK/libvulkan_freedreno.so" | sha256sum -c --quiet
copy "$WORK/libvulkan_freedreno.so" usr/local/lib/ryu-gpu/libvulkan_freedreno.so 755
copy "$WORK/gpu/ryu-turnip.json" etc/vulkan/icd.d/ryu-turnip.json
copy "$WORK/gpu/90-ryu-kwin-cap.hook" etc/pacman.d/hooks/90-ryu-kwin-cap.hook
copy "$WORK/gpu/ryu-kwin-cap" usr/libexec/ryu-kwin-cap 755
chroot "$r" /usr/libexec/ryu-kwin-cap
copy "$WORK/ryu-android-confirm" usr/bin/ryu-android-confirm 755
copy "$WORK/ryukaeru-gtk4.css" usr/share/ryukaeru/ryukaeru-gtk4.css 644
install -d -m 755 "$r/usr/share/ryukaeru/icons"
for icon in "$WORK"/icons/kaeru-*.svg; do
    install -m 644 "$icon" "$r/usr/share/ryukaeru/icons/${icon##*/}"
done
install -d "$r/etc/systemd/system/ryu-cpu-governor.service.d"
printf '[Unit]\nAfter=ryu-plasma.service\n' > "$r/etc/systemd/system/ryu-cpu-governor.service.d/ryu-arch.conf"
install -d "$r/var/lib/systemd/backlight"
printf '6000\n' > "$r/var/lib/systemd/backlight/platform-ae00000.qcom,mdss_mdp:backlight:panel0-backlight"
install -d "$r/etc/systemd/system/seatd.service.d"
printf '[Service]\nEnvironment=SEATD_VTBOUND=0\n' > "$r/etc/systemd/system/seatd.service.d/froggerpro.conf"

# Do not announce the phone or answer name questions from the local network.
install -Dm644 /dev/stdin "$r/etc/systemd/resolved.conf.d/50-ryu-quiet.conf" <<'RESOLVED'
[Resolve]
LLMNR=no
MulticastDNS=no
RESOLVED

# First-boot per-phone keyring/machine-id setup + resumable role installer.
copy "$WORK/firstboot/ryu-firstboot" usr/libexec/ryu-firstboot 755
copy "$WORK/firstboot/ryu-firstboot.service" usr/lib/systemd/system/ryu-firstboot.service
copy "$WORK/roles/ryu-role-install" usr/bin/ryu-role-install 755
install -d "$r/usr/share/ryu-roles"
install -m 644 "$WORK"/roles/*.list "$r/usr/share/ryu-roles/"

# Without user namespaces: UPower / iio-sensor-proxy PrivateUsers=no and Podman host PID/no pids limit.
if [[ ${KERNEL_NS:-0} == 0 ]]; then
    install -d "$r/etc/systemd/system/upower.service.d" "$r/etc/containers/containers.conf.d"
    printf '[Service]\nPrivateUsers=no\n' > "$r/etc/systemd/system/upower.service.d/90-froggerpro.conf"
    if [[ -e $r/usr/lib/systemd/system/iio-sensor-proxy.service || -e $r/etc/systemd/system/iio-sensor-proxy.service ]]; then
        install -d "$r/etc/systemd/system/iio-sensor-proxy.service.d"
        printf '[Service]\nPrivateUsers=no\n' > "$r/etc/systemd/system/iio-sensor-proxy.service.d/90-froggerpro.conf"
    fi
    cat > "$r/etc/containers/containers.conf.d/50-froggerpro.conf" <<'CONTAINERS'
[containers]
pidns = "host"
pids_limit = 0
CONTAINERS
fi

# Power key handled by Plasma Mobile / powerdevil; logind ignores it.
install -d "$r/etc/systemd/logind.conf.d" "$r/etc/polkit-1/rules.d" "$r/etc/ssh/sshd_config.d"
printf '[Login]\nHandlePowerKey=ignore\n' > "$r/etc/systemd/logind.conf.d/90-froggerpro-power.conf"
cat > "$r/etc/polkit-1/rules.d/49-ryu-power.rules" <<POLICY
polkit.addRule(function(action, subject) {
    if (action.id === "org.freedesktop.login1.inhibit-handle-power-key" &&
        subject.user === "$LINUX_USER" && (!subject.session || subject.local))
        return polkit.Result.YES;
});
POLICY
cat > "$r/etc/polkit-1/rules.d/49-ryu-network.rules" <<POLICY
polkit.addRule(function(action, subject) {
    if (subject.user !== "$LINUX_USER" || (subject.session && !subject.local))
        return;
    var nmAllowed = [
        "network-control", "wifi.scan", "enable-disable-wifi",
        "enable-disable-wwan", "enable-disable-network",
        "settings.modify.own", "settings.modify.system"
    ];
    if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 &&
        nmAllowed.indexOf(action.id.slice("org.freedesktop.NetworkManager.".length)) !== -1)
        return polkit.Result.YES;
    var mmAllowed = [
        "Device.Control", "Voice", "Messaging", "USSD",
        "Location", "Time", "CellBroadcast", "Contacts"
    ];
    if (action.id.indexOf("org.freedesktop.ModemManager1.") === 0 &&
        mmAllowed.indexOf(action.id.slice("org.freedesktop.ModemManager1.".length)) !== -1)
        return polkit.Result.YES;
});
POLICY
chmod 644 "$r/etc/polkit-1/rules.d/49-ryu-power.rules" "$r/etc/polkit-1/rules.d/49-ryu-network.rules"
cat > "$r/etc/ssh/sshd_config.d/20-ryu-arch.conf" <<'SSH'
# SSH is off. If you turn it on: keys only, except from a computer on the USB cable. The phone's
# password is usually a short number, which anyone on the same Wi-Fi could guess.
PermitRootLogin no
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
MaxAuthTries 3
Match LocalAddress 172.16.42.1 Address 172.16.42.0/24
    PasswordAuthentication yes
SSH
chmod 644 "$r/etc/ssh/sshd_config.d/20-ryu-arch.conf"

# Create login user (minimal hardware groups), lock root, enable wheel sudo.
# Drop Arch Linux ARM's default 'alarm' user so ryu can take UID/GID 1000 cleanly.
chroot "$r" /bin/bash -eu <<GUEST
id alarm >/dev/null 2>&1 && userdel -r alarm || true
getent group alarm >/dev/null 2>&1 && groupdel alarm || true
for g in wheel video input render audio network rfkill; do
    getent group "\$g" >/dev/null || groupadd --system "\$g"
done
id "$LINUX_USER" >/dev/null 2>&1 || useradd -m -u 1000 -s /bin/bash -G wheel,video,input,render,audio,network,rfkill "$LINUX_USER"
passwd -l root
mkdir -p /etc/sudoers.d
echo '%wheel ALL=(ALL:ALL) ALL' > /etc/sudoers.d/10-wheel
chmod 0440 /etc/sudoers.d/10-wheel
GUEST
if [[ $PUBLIC == 1 ]]; then
    # The login stays locked until the installer fills the slot. Everything that belongs to one
    # phone is made or read on that phone at its first start.
    install -m 600 "$WORK/credential" "$r/etc/ryu-login-slot"
    copy "$WORK/first-start/ryu-first-start" usr/libexec/ryu-first-start 755
    copy "$WORK/first-start/ryu-vendor-files" usr/libexec/ryu-vendor-files 755
    copy "$WORK/first-start/vendor-files" usr/share/ryu-vendor-files/list
    copy "$WORK/camera/export-cameras.py" usr/libexec/ryu-export-cameras.py
    [[ -x $r/usr/bin/dmsetup && -x $r/usr/bin/shred && -x $r/usr/bin/ssh-keygen ]] || { echo "Missing first-start tools" >&2; exit 1; }
    for unit in ryu-first-start ryu-vendor-files ryu-sensor-calibration ryu-camera-table; do
        copy "$WORK/first-start/$unit.service" "usr/lib/systemd/system/$unit.service"
    done
    install -Dm644 /dev/stdin "$r/usr/lib/systemd/system/ryu-first-start.service.d/arch.conf" <<'FIRST'
[Unit]
Before=ryu-plasma.service sshd.service
FIRST
    systemctl --root="$r" enable ryu-first-start.service ryu-vendor-files.service \
        ryu-sensor-calibration.service ryu-camera-table.service
    # Where hexagonrpcd looks for the sensor files that the first start copies from the phone.
    ssc=$r/var/lib/droid-juicer/sensors
    install -d "$ssc/sensors"
    ln -s mnt/vendor/persist "$ssc/persist"
    ln -s ../vendor/etc/sensors/config "$ssc/sensors/config"
    ln -s ../mnt/vendor/persist/sensors/registry "$ssc/sensors/registry"
    ln -s ../vendor/etc/sensors/sns_reg_config "$ssc/sensors/sns_reg.conf"
    chroot "$r" chown -hR fastrpc:fastrpc /var/lib/droid-juicer/sensors
    # Arch Linux ARM ships a well-known root password; do not carry even its locked hash.
    chroot "$r" usermod -p '!*' root
    rm -f -- "$r/etc/shadow-" "$r"/etc/ssh/ssh_host_* "$r/var/lib/dbus/machine-id" "$r/var/lib/systemd/random-seed"
else
    { printf '%s:' "$LINUX_USER"; cat "$WORK/credential"; } | chroot "$r" chpasswd -e
fi
install -Dm644 /dev/null "$r/var/lib/systemd/linger/$LINUX_USER"

# Wire kaeru-keyboard as KWin 6 Wayland InputMethod when packaged in [ryu].
if [[ -x $r/usr/bin/kaeru-keyboard && -f $r/usr/share/applications/org.froggerpro.kaerukeyboard-kwin.desktop ]]; then
    install -d -m 755 "$r/etc/skel/.config"
    cat > "$r/etc/skel/.config/kwinrc" <<'KWINRC'
[Wayland]
InputMethod=/usr/share/applications/org.froggerpro.kaerukeyboard-kwin.desktop
VirtualKeyboardEnabled=true
KWINRC
    chmod 644 "$r/etc/skel/.config/kwinrc"
    install -d -m 755 -o 1000 -g 1000 "$r/home/$LINUX_USER/.config"
    install -m 644 -o 1000 -g 1000 "$r/etc/skel/.config/kwinrc" "$r/home/$LINUX_USER/.config/kwinrc"
fi

# Calls and Chatty must run in the background to ring and receive texts. Their packaged units
# need gnome-session, so Plasma gets its own units, which restart after a crash. Plasma also runs
# their autostart files, which would take the same bus names first: mask those.
for unit in calls-daemon.service sm.puri.Chatty-daemon.service; do
    copy "$WORK/session/$unit" "etc/systemd/user/$unit"
done
systemctl --root="$r" --global enable calls-daemon.service sm.puri.Chatty-daemon.service
ln -sfn /dev/null "$r/etc/systemd/user/app-org.gnome.Calls\\x2ddaemon@autostart.service"
ln -sfn /dev/null "$r/etc/systemd/user/app-sm.puri.Chatty\\x2ddaemon@autostart.service"
# Qt and Konsole need a UTF-8 locale; the base image has plain C.
printf 'LANG=C.UTF-8\n' > "$r/etc/locale.conf"

# Brand as Ryu Arch (keeps ID=archarm intact).
python3 "$WORK/brand.py" "$r"

# The Ryu Arch look: colours, Barlow typography, home and lock pictures, applied once at each user's first login.
copy "$WORK/look/RyuArch.colors" usr/share/color-schemes/RyuArch.colors
for font in barlow_medium.ttf barlow_bold.ttf; do
    copy "$TOP/device/nothing/FroggerPro/apps/KaeruCommon/res/font/$font" "usr/share/fonts/TTF/$font"
done
[[ ! -x $r/usr/bin/fc-cache ]] || chroot "$r" /usr/bin/fc-cache -f /usr/share/fonts/TTF >/dev/null 2>&1 || true
for art in ryu-home.png ryu-lock.png; do
    copy "$WORK/look/$art" "usr/share/backgrounds/ryukaeru/$art"
done
copy "$WORK/look/ryu-look" usr/local/libexec/ryu-look 755
copy "$WORK/look/ryu-look.desktop" etc/xdg/autostart/ryu-look.desktop
for sound in index.theme stereo/phone-incoming-call.oga stereo/message-new-instant.oga; do
    copy "$WORK/look/sounds/ryu/$sound" "usr/share/sounds/ryu/$sound"
done
copy "$WORK/look/org.sigxcpu.Feedback.service" usr/local/share/dbus-1/services/org.sigxcpu.Feedback.service
(cd "$WORK/look/icons" && find ryu -type f) | while read -r icon; do
    copy "$WORK/look/icons/$icon" "usr/share/icons/$icon"
done
# These launchers and quick settings name their icon by full path.
for icon in heart search android; do
    copy "$WORK/look/icons/ryu/scalable/apps/kaeru-$icon.svg" "usr/share/ryukaeru/icons/kaeru-$icon.svg"
done
copy "$WORK/look/icons/ryu/scalable/apps/utilities-terminal.svg" usr/share/ryukaeru/icons/utilities-terminal.svg
# Kaeru apps: Files, Crybaby (kaeru-assistant), Privacy, QR and Camera are shared with Kali.
sh "$WORK/kaeru-apps/install.sh" "$r"
# A public image makes this table on the phone (ryu-camera-table.service).
[[ ${PUBLIC:-0} == 1 ]] || copy "$WORK/camera/cameras.json" usr/share/ryukaeru/cameras.json
copy "$WORK/camera/libkaeru-pixels.so" usr/lib/ryukaeru/libkaeru-pixels.so
for app in kaerufiles kaeruassistant kaeruprivacy kaeruqr kaerucamera kaerupass kaerunotes kaerunet kaerudrop kaerurecon kaerudolphy kaeruvoice kaerusdr kaeruglyph kaeruosint kaerucontrol; do
    sed -i "s|^Icon=.*|Icon=org.froggerpro.$app|" "$r/usr/share/applications/org.froggerpro.$app.desktop"
done
# Developer tools that come along with other packages stay out of the app drawer.
for app in assistant designer linguist lstopo qdbusviewer qv4l2 qvidcap; do
    [[ -f $r/usr/share/applications/$app.desktop ]] || continue
    install -d "$r/usr/local/share/applications"
    sed -e '/^NoDisplay=/d' -e 's/^\[Desktop Entry\]$/&\nNoDisplay=true/' "$r/usr/share/applications/$app.desktop" \
        > "$r/usr/local/share/applications/$app.desktop"
done
# RyuHeart on the home screen and in quick settings. Plasma Mobile shows new quick settings by itself.
# build-solo.py takes the Android button out again on phones without Android.
copy "$WORK/look/plasma/ryuheart-status" usr/libexec/ryuheart-status 755
(cd "$WORK/look/plasma" && find quicksettings plasmoids -type f) | while read -r part; do
    copy "$WORK/look/plasma/$part" "usr/share/plasma/$part"
done
# A missing module shows up only on the phone, as an empty widget or button.
grep -rhoE '^import org\.kde\.[A-Za-z0-9_.]+' "$WORK/look/plasma" | cut -d' ' -f2 | sort -u | while read -r module; do
    [[ -d $r/usr/lib/qt6/qml/${module//.//} ]] || { echo "The RyuHeart Plasma parts need $module" >&2; exit 1; }
done
# Loading screen. Set in the user's own files: it shows before ryu-look can run.
splash=usr/share/plasma/look-and-feel/org.froggerpro.ryuarch
copy "$WORK/look/org.froggerpro.ryuarch/metadata.json" "$splash/metadata.json"
copy "$WORK/look/org.froggerpro.ryuarch/contents/splash/Splash.qml" "$splash/contents/splash/Splash.qml"
copy "$WORK/look/ryu-lock.png" "$splash/contents/splash/images/ryu-lock.png"
install -d -m 755 "$r/etc/skel/.config"
install -d -m 755 -o 1000 -g 1000 "$r/home/$LINUX_USER/.config"
printf '[KSplash]\nEngine=KSplashQML\nTheme=org.froggerpro.ryuarch\n' > "$r/etc/skel/.config/ksplashrc"
install -m 644 -o 1000 -g 1000 "$r/etc/skel/.config/ksplashrc" "$r/home/$LINUX_USER/.config/ksplashrc"

# A missing Python package shows up only on the phone, as an app that never opens.
chroot "$r" /usr/bin/python3 -B -c '
import importlib, pathlib, sys
sys.path.insert(0, "/usr/lib/ryukaeru")
for core in sorted(pathlib.Path("/usr/lib/ryukaeru").glob("kaeru_*_core.py")):
    importlib.import_module(core.stem)
'

# Record installed package manifest for release tracking and rollback.
chroot "$r" pacman -Q > "$r/usr/share/ryu-arch-packages.tsv"

# Slot B fstab: keep unsigned pmOS_boot unmounted by default.
printf 'UUID=%s / ext4 defaults 0 1\nUUID=%s /boot ext2 ro,nodev,nosuid,noexec,noauto,nofail 0 0\n' \
    "$ROOT_ID" "$BOOT_ID" > "$r/etc/fstab"

# Verify critical session and hardware binaries exist before finalizing the rootfs.
for exe in /usr/bin/startplasmamobile /usr/bin/startplasma-wayland /usr/bin/kwin_wayland \
           /usr/bin/plasmashell /usr/bin/plasma-keyboard /usr/bin/konsole \
           /usr/bin/gnome-calls /usr/bin/chatty /usr/bin/angelfish /usr/bin/tor \
           /usr/libexec/froggerpro-display-setup /usr/libexec/froggerpro-backlight-kick /usr/libexec/ryu-usb-ncm /usr/libexec/froggerpro-wifi-init \
           /usr/libexec/froggerpro-switch-android /usr/bin/qbootctl /usr/bin/ryu-android-confirm \
           /usr/libexec/ryu-start-recovery \
           /usr/bin/ryu-control /usr/bin/ryu-role-install /usr/libexec/ryu-firstboot; do
    [[ -x "$r$exe" ]] || { echo "Missing executable: $exe" >&2; exit 1; }
done

# Clean staging inputs (including login hash).
rm -rf -- "$WORK"

# Match upstream NetHunter Pro rootfs-cleanup: avoid 1-minute boot stall from wpa_supplicant@ units.
# Keep wpa_supplicant.service enabled for dbus-broker activation.
rm -f -- "$r/usr/lib/systemd/system/wpa_supplicant@.service" \
    "$r/usr/lib/systemd/system/wpa_supplicant-wired@.service" \
    "$r/usr/lib/systemd/system/wpa_supplicant-nl80211@.service"

# Keep SSH and server units off by default, and disable systemd-networkd so NetworkManager owns interfaces.
# Keep qrtr-ns.service disabled because the FroggerPro 6.6 kernel provides in-kernel QRTR NS.
for unit in sshd.service sshd.socket avahi-daemon.service avahi-daemon.socket cups.service \
            qrtr-ns.service \
            systemd-networkd.service systemd-networkd.socket systemd-networkd-wait-online.service; do
    systemctl --root="$r" disable "$unit" 2>/dev/null || true
done
systemctl --root="$r" mask systemd-repart.service systemd-firstboot.service getty@tty1.service

# Enable Plasma Mobile, core hardware, first-boot keyring, and shared vault shutdown.
systemctl --root="$r" enable \
    froggerpro-display-setup.service froggerpro-backlight-kick.service ryu-plasma.service seatd.service \
    NetworkManager.service wpa_supplicant.service ryu-usb-ncm.service systemd-resolved.service \
    bluetooth.service ModemManager.service \
    msm-firmware-loader.service msm-firmware-loader-unpack.service \
    froggerpro-wifi.service ryu-adsp.service ryu-firstboot.service \
    ryu-ids.timer ryu-posture.service ryu-shared-shutdown.service ryu-glyph.service \
    ryu-bt.service ryu-haptics.service \
    ryu-cpu-governor.service ryu-mark-boot-successful.service ryu-reboot-marker.service
# Enable Step-6 AudioReach / Call Audio units only when their binaries are installed.
if [[ ( -x $r/usr/local/bin/agm_server || -x $r/usr/bin/agm_server ) && \
      ( -x $r/usr/local/bin/hexagonrpcd || -x $r/usr/bin/hexagonrpcd ) ]]; then
    for unit in ryu-audiopd.service ryu-agm.service ryu-adsp-recovery.service; do
        if [[ -e $r/usr/lib/systemd/system/$unit || -e $r/etc/systemd/system/$unit ]]; then
            systemctl --root="$r" enable "$unit" 2>/dev/null || true
        fi
    done
    if [[ -e $r/usr/local/lib/systemd/user/ryu-call-audio.service || -e $r/usr/lib/systemd/user/ryu-call-audio.service ]]; then
        systemctl --root="$r" --global enable ryu-call-audio.service 2>/dev/null || true
        # Call sound must be up before an incoming call is answered, or the modem crashes the phone.
        install -Dm644 /dev/stdin "$r/etc/systemd/user/ryu-call-audio.service.d/ring.conf" <<'RING'
[Service]
Environment=RYU_VOICE_ON_RING=1
RING
    fi
fi
# Enable Step-6 modem daemons only when all three daemon units are installed.
modem_deps_ok=1
for unit in rmtfs.service tqftpserv.service pd-mapper.service; do
    if [[ ! -e $r/usr/lib/systemd/system/$unit && ! -e $r/etc/systemd/system/$unit ]]; then
        modem_deps_ok=0
    fi
done
if [[ $modem_deps_ok == 1 ]]; then
    # QCA6750 WPSS needs tqftpserv serving qca6750/** and QMI DMS before bringing up wlan0.
    install -d -m 755 "$r/etc/systemd/system/froggerpro-wifi.service.d"
    cat > "$r/etc/systemd/system/froggerpro-wifi.service.d/step6-modem-tftp.conf" <<'WIFIDROP'
[Unit]
After=tqftpserv.service pd-mapper.service rmtfs.service ryu-modem.service
Wants=tqftpserv.service pd-mapper.service rmtfs.service ryu-modem.service

[Service]
ExecStartPre=-/usr/bin/rfkill unblock wifi
TimeoutStartSec=90
WIFIDROP
    chmod 644 "$r/etc/systemd/system/froggerpro-wifi.service.d/step6-modem-tftp.conf"
    systemctl --root="$r" enable rmtfs.service tqftpserv.service pd-mapper.service 2>/dev/null || true
    for unit in ryu-modem.service ryu-mobile-data-watch.service ryu-modem-ready.service ryu-sim-activate.service \
                ryu-ims-data.service; do
        if [[ -e $r/usr/lib/systemd/system/$unit || -e $r/etc/systemd/system/$unit ]]; then
            systemctl --root="$r" enable "$unit" 2>/dev/null || true
        fi
    done
fi
# Enable Step-6 sensors units only when installed.
if [[ -e $r/usr/lib/systemd/system/hexagonrpcd.service || -e $r/etc/systemd/system/hexagonrpcd.service ]]; then
    systemctl --root="$r" add-wants sysinit.target hexagonrpcd.service 2>/dev/null || true
    if [[ -e $r/usr/lib/systemd/system/iio-sensor-proxy.service || -e $r/etc/systemd/system/iio-sensor-proxy.service ]]; then
        systemctl --root="$r" enable iio-sensor-proxy.service 2>/dev/null || true
    fi
fi
systemctl --root="$r" set-default graphical.target

# Restore systemd-resolved stub symlink (host resolv.conf was copied for build-time pacman).
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$r/etc/resolv.conf"
# Empty machine-id so ryu-firstboot generates a unique ID per phone.
: > "$r/etc/machine-id"
