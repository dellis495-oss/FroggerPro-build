#!/usr/bin/env bash
# Executed only by mmdebstrap in the new user namespace.
set -euo pipefail
r=${1:?missing NetHunter Pro staging directory}
[[ ${MMDEBSTRAP_HOOK:-} == customize && ${MMDEBSTRAP_MODE:-} == unshare ]] || exit 1
[[ $EUID == 0 && $r == /* && ! $r -ef / && -f $r/usr/lib/os-release && -f $r/usr/lib/systemd/system/phosh.service ]]
grep -qx 'ID=kali' "$r/usr/lib/os-release"
# The outer user transferred a private, explicit input list with tar-in.
WORK="$r/tmp/ryukaeru-input"
export TOP="$WORK" LINUX="$WORK" DEVICE="$WORK" OVERLAY="$WORK" HW="$WORK"
[[ -s $WORK/credential ]]
# Avoid inheriting the private build directory's restrictive umask in the guest.
umask 022
DESTDIR="$r" sh "$LINUX/ryu-linux-base/install.sh"
# Use Kali/Debian polkit authentication and packaged Tor unit.
rm -f -- "$r/etc/polkit-1/rules.d/50-ryu-control.rules"
copy() { install -D -m "${3:-644}" "$1" "$r/$2"; }

# Only the driver ABI and hardware files come from the working mobile tree.
mkdir -p "$r/usr/lib/modules/$KVER" "$r/usr/lib/firmware"
cp -R --no-preserve=ownership "$HW/usr/lib/modules/$KVER/." "$r/usr/lib/modules/$KVER/"
cp -R --no-preserve=ownership "$HW/usr/lib/firmware/." "$r/usr/lib/firmware/"
copy "$HW/usr/bin/qbootctl" usr/bin/qbootctl 755
copy "$HW/usr/lib/ld-musl-aarch64.so.1" usr/lib/ld-musl-aarch64.so.1 755
ln -s ld-musl-aarch64.so.1 "$r/usr/lib/libc.musl-aarch64.so.1"
for item in msm-firmware-loader msm-firmware-loader-unpack; do
    copy "$HW/usr/sbin/$item.sh" "usr/sbin/$item.sh" 755
    copy "$HW/usr/lib/systemd/system/$item.service" "usr/lib/systemd/system/$item.service"
done
for name in froggerpro-wifi-init ryu-adsp froggerpro-switch-android; do
    copy "$DEVICE/$name" "usr/libexec/$name" 755
done
for unit in froggerpro-wifi ryu-adsp; do
    copy "$DEVICE/$unit.service" "usr/lib/systemd/system/$unit.service"
done
copy "$DEVICE/90-froggerpro-modules.conf" usr/lib/modules-load.d/90-froggerpro.conf
copy "$DEVICE/99-ryu-mdp.rules" usr/lib/udev/rules.d/99-ryu-mdp.rules
copy "$DEVICE/90-froggerpro-wayland.conf" etc/environment.d/90-froggerpro-wayland.conf
cat > "$r/etc/environment.d/91-froggerpro-phosh.conf" <<'ENV'
GMOBILE_DT_COMPATIBLES=nothing,froggerpro:qcom,kera-qrd:qcom,kera
G_RESOURCE_OVERLAYS=/mobi/phosh/gmobile/devices/display-panels=/usr/share/froggerpro/display-panels
MESA_LOADER_DRIVER_OVERRIDE=kms_swrast
GALLIUM_DRIVER=softpipe
XDG_CURRENT_DESKTOP=Phosh:GNOME
XDG_SESSION_DESKTOP=phosh
ENV
copy "$DEVICE/org.froggerpro.bootandroid.desktop" usr/share/applications/org.froggerpro.bootandroid.desktop
copy "$DEVICE/phoc.ini" etc/phosh/phoc.ini

# Register the seatd Phosh session on the foreground VT for logind.
copy "$WORK/logind-session.conf" etc/systemd/system/phosh.service.d/logind-session.conf
for file in etc/systemd/system/seatd.service.d/froggerpro.conf \
    etc/systemd/system/phosh.service.d/{device-layout,froggerpro,native-session}.conf \
    usr/share/froggerpro/display-panels/nothing,froggerpro.json; do
    copy "$OVERLAY/$file" "$file"
done
copy "$OVERLAY/usr/libexec/froggerpro-display-setup" usr/libexec/froggerpro-display-setup 755
sed '/^Requires=froggerpro-devnodes.service$/d;s/ froggerpro-devnodes.service//g' \
    "$OVERLAY/etc/systemd/system/froggerpro-display-setup.service" > "$r/etc/systemd/system/froggerpro-display-setup.service"
sed -i '/^ExecStart=capsh/cExecStart=/usr/bin/phosh-session' "$r/etc/systemd/system/phosh.service.d/froggerpro.conf"

# FroggerPro hardware kits from the slot b bring-up (modem, Bluetooth, audio, sensors).
# hw/rootfs is tracked config; slotb-hw holds the private AudioReach build and Qualcomm
# data staged by stage-slotb-hw.sh. Files land as root:root, never with the staging owner.
copy_tree() {
    (cd "$1" && find . -mindepth 1 -type d -printf '%P\0') |
        while IFS= read -r -d '' d; do install -d -m 755 "$2/$d"; done
    (cd "$1" && find . -mindepth 1 ! -type d ! -name SHA256SUMS -printf '%P\0') |
        while IFS= read -r -d '' f; do
            if [[ -L $1/$f ]]; then ln -sfn "$(readlink "$1/$f")" "$2/$f"
            elif [[ -x $1/$f ]]; then install -m 755 "$1/$f" "$2/$f"
            else install -m 644 "$1/$f" "$2/$f"; fi
        done
}
copy_tree "$WORK/hw/rootfs" "$r"
copy_tree "$WORK/slotb-hw" "$r"
# MCFG for the modem (tqftpserv) and the ADSP dynamic modules (audio PD) come from the
# slot b firmware partitions that msm-firmware-loader mounts at boot.
ln -sfn /run/msm-firmware-loader/mnt/modem_b/image/modem_pr "$r/usr/lib/firmware/modem_pr"
install -d "$r/var/lib/ryu-audio/dsproot"
ln -sfn /run/msm-firmware-loader/mnt/dsp_b "$r/var/lib/ryu-audio/dsproot/dsp"
ln -sfn /etc/acdbdata "$r/var/lib/ryu-audio/dsproot/acdb"

# NetHunter Pro overlays: Squeekboard terminal layout and Kali MOTD suppression.
copy "$WORK/overlays/skel/.local/share/squeekboard/keyboards/terminal/us.yaml" \
    etc/skel/.local/share/squeekboard/keyboards/terminal/us.yaml
copy "$WORK/overlays/kali-motd/disable-minimal-warning" \
    etc/kali-motd/disable-minimal-warning

# Replace bootstrap trusted.gpg.d keys with scoped per-repository DEB822 sources.
copy "$WORK/fossfrog.gpg" etc/apt/keyrings/fossfrog.gpg
rm -f -- "$r/etc/apt/trusted.gpg.d/kali-archive-keyring.gpg" \
    "$r/etc/apt/trusted.gpg.d/fossfrog.gpg" \
    "$r/etc/apt/sources.list"
install -d "$r/etc/apt/sources.list.d" "$r/etc/apt/preferences.d"
cat > "$r/etc/apt/sources.list.d/kali.sources" <<'APT'
Types: deb
URIs: https://kali.download/kali
Suites: kali-rolling
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/kali-archive-keyring.gpg
APT
cat > "$r/etc/apt/sources.list.d/fossfrog.sources" <<'APT'
Types: deb
URIs: https://raw.githubusercontent.com/Shubhamvis98/deb/repo
Suites: rolling
Components: main
Signed-By: /etc/apt/keyrings/fossfrog.gpg
APT
cat > "$r/etc/apt/preferences.d/10-fossfrog-priority" <<'PIN'
Package: *
Pin: release o=fossfrog
Pin-Priority: 100
PIN

python3 "$(dirname "$0")/brand.py" "$r"
sh "$WORK/mobile/install.sh" "$r"
sh "$WORK/apps/install.sh" "$r"
RYU_STAGE="$r" python3 "$WORK/ryukaeru-tools.py" --stage
install -d "$r/etc/systemd/journald.conf.d"
cat > "$r/etc/systemd/journald.conf.d/70-ryukaeru.conf" <<'JOURNAL'
[Journal]
Storage=persistent
# 45 GiB root: keep enough history that Wi-Fi driver noise
# (qca6750 cld80211 errors, ~25/min) cannot rotate away crash evidence.
SystemMaxUse=512M
SystemMaxFileSize=64M
SystemKeepFree=2G
MaxRetentionSec=1month
SyncIntervalSec=30s
JOURNAL
install -Dm644 /dev/stdin "$r/etc/systemd/pstore.conf.d/70-ryukaeru.conf" <<'PSTORE'
[PStore]
Storage=external
Unlink=yes
PSTORE
# The SSC accelerometer is mounted rotated 180 degrees relative to the panel.
install -Dm644 /dev/stdin "$r/usr/lib/udev/rules.d/61-froggerpro-accel-mount.rules" <<'ACCEL'
SUBSYSTEM=="misc", KERNEL=="fastrpc-adsp-secure", ENV{ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"
ACCEL
# Containers for RyuHeart (ryu-box). The pinned kernel has no PID or user namespaces
# and no pids cgroup; its overlayfs needs CAP_SYS_ADMIN for nested copy-up inside a
# container, so podman uses fuse-overlayfs. Re-evaluate when replacing the kernel.
if [[ $KVER == 6.6.143-4k-ryu-gccb19b2cecea-dirty ]]; then
    install -Dm644 /dev/stdin "$r/etc/containers/containers.conf.d/50-froggerpro.conf" <<'CTR'
[containers]
pidns = "host"
pids_limit = 0
CTR
    install -Dm644 /dev/stdin "$r/etc/containers/storage.conf" <<'STORAGE'
[storage]
driver = "overlay"
graphroot = "/var/lib/containers/storage"
runroot = "/run/containers/storage"

[storage.options.overlay]
mount_program = "/usr/bin/fuse-overlayfs"
mountopt = "nodev"
STORAGE
fi
printf 'UUID=%s / ext4 defaults 0 1\nUUID=%s /boot ext2 ro,nodev,nosuid,noexec 0 2\n' \
    "$ROOT_ID" "$BOOT_ID" > "$r/etc/fstab"

chroot "$r" /bin/sh -eu <<'GUEST'
test "$(dpkg --print-architecture)" = arm64
for exe in /sbin/init /usr/bin/phoc /usr/bin/phosh-session /usr/bin/gnome-session \
           /usr/bin/ryu-control /usr/bin/ryukaeru-tools /usr/bin/kaeru-files /usr/bin/kaeru-assistant \
           /usr/libexec/kaeru-vault /usr/bin/llama-completion /lib/ld-musl-aarch64.so.1 \
           /usr/lib/in.fossfrog.nethunter/nhlauncher /usr/bin/hijacker \
           /usr/local/bin/agm_server /usr/local/bin/hexagonrpcd /usr/local/bin/ryu-voice \
           /usr/libexec/ryu-bt-attach /usr/libexec/ryu-modem /usr/local/sbin/ryu-mobile-data /usr/bin/podman \
           /usr/bin/kalitorify /usr/bin/networkscanner /usr/bin/nmap /usr/bin/aircrack-ng; do
    test -x "$exe" || { echo "Missing $exe" >&2; exit 1; }
done
test -f /usr/lib/systemd/user/gnome-session@.target || { echo "Missing gnome-session@.target" >&2; exit 1; }
for group in input render video dialout netdev bluetooth plugdev audio; do
    getent group "$group" >/dev/null || groupadd --system "$group"
done
useradd -m -u 1000 -s /bin/bash -G sudo,video,input,render,dialout,netdev,bluetooth,plugdev,audio ryu
ldconfig
# hexagonrpcd (sensors PD) reads the SSC registry as user fastrpc.
if getent passwd fastrpc >/dev/null; then chown -R fastrpc:fastrpc /var/lib/droid-juicer/sensors; fi
passwd -l root
# Kali's desktop override can reference Mutter keys missing on mobile.
# Strictly validate our own overrides, then compile vendor defaults as GLib does.
schemas=/usr/share/glib-2.0/schemas
check=$(mktemp -d)
ln -s "$schemas"/*.xml "$schemas/99_ryukaeru.gschema.override" "$check/"
glib-compile-schemas --strict --dry-run "$check"
rm -f "$check"/*.xml "$check/99_ryukaeru.gschema.override"
rmdir "$check"
glib-compile-schemas "$schemas"
export GSETTINGS_BACKEND=memory XDG_CURRENT_DESKTOP=Phosh:GNOME
test "$(gsettings get org.gnome.desktop.session idle-delay)" = "uint32 0"
for source in battery ac; do
    test "$(gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-$source-type)" = "'nothing'"
done
python3 -c 'import gi; gi.require_version("Adw","1"); from gi.repository import Adw; assert hasattr(Adw,"PreferencesDialog")'
python3 -c 'from cryptography.hazmat.primitives.ciphers.aead import AESGCM'
update-mime-database /usr/share/mime
# Files staged after the packages are missing from the icon cache that the packages made.
if command -v gtk-update-icon-cache >/dev/null; then gtk-update-icon-cache -q -f /usr/share/icons/hicolor; fi
if command -v update-desktop-database >/dev/null; then update-desktop-database /usr/share/applications; fi
python3 -c 'import gi; gi.require_version("Gtk","3.0"); gi.require_version("Notify","0.7"); from gi.repository import Gtk, Notify'
dpkg-query -W > /usr/share/ryu-nethunter-packages.tsv
GUEST
{ printf 'ryu:'; cat "$WORK/credential"; } | chroot "$r" chpasswd -e
# Remove the staging copy (including the login hash) before serialization.
rm -rf -- "$r/tmp/ryukaeru-input"

# Match upstream NetHunter Pro rootfs-cleanup: avoid 1-minute boot stall from wpa_supplicant@ units.
rm -f -- "$r/usr/lib/systemd/system/wpa_supplicant@.service" \
    "$r/usr/lib/systemd/system/wpa_supplicant-wired@.service" \
    "$r/usr/lib/systemd/system/wpa_supplicant-nl80211@.service"

systemctl --root="$r" mask systemd-repart.service systemd-firstboot.service
# This kernel lacks user namespaces (UPower exits 217/USER) and SUNRPC.
# Re-evaluate both exceptions when replacing the pinned kernel.
if [[ $KVER == 6.6.143-4k-ryu-gccb19b2cecea-dirty ]]; then
    install -d "$r/etc/systemd/system/upower.service.d" "$r/etc/systemd/system-generators"
    printf '[Service]\nPrivateUsers=no\n' > "$r/etc/systemd/system/upower.service.d/90-froggerpro.conf"
    ln -s /dev/null "$r/etc/systemd/system-generators/rpc-pipefs-generator"
fi
# pd-mapper expects a single directory, whereas the vendor kernel reports
# a comma-separated firmware search path. Limit the override to this unit.
install -d "$r/etc/systemd/system/pd-mapper.service.d"
printf '/run/msm-firmware-loader/target\n' > "$r/etc/ryu-pd-path"
cat > "$r/etc/systemd/system/pd-mapper.service.d/froggerpro.conf" <<'PD'
[Unit]
After=msm-firmware-loader.service msm-firmware-loader-unpack.service
Wants=msm-firmware-loader.service msm-firmware-loader-unpack.service

[Service]
BindReadOnlyPaths=/etc/ryu-pd-path:/sys/module/firmware_class/parameters/path
PD
systemctl --root="$r" enable pd-mapper.service systemd-timesyncd.service
# Let Phosh handle short presses. Never power off if its inhibitor is absent.
mkdir -p "$r/etc/systemd/logind.conf.d" "$r/etc/polkit-1/rules.d"
cat > "$r/etc/systemd/logind.conf.d/90-froggerpro-power.conf" <<'LOGIN'
[Login]
HandlePowerKey=ignore
LOGIN
cat > "$r/etc/polkit-1/rules.d/49-ryu-power.rules" <<'POLICY'
polkit.addRule(function(action, subject) {
    // Phosh runs under the user manager without a logind seat.
    if (action.id === "org.freedesktop.login1.inhibit-handle-power-key" &&
        subject.user === "ryu" && (!subject.session || subject.local))
        return polkit.Result.YES;
});
POLICY
chmod 644 "$r/etc/systemd/logind.conf.d/90-froggerpro-power.conf" "$r/etc/polkit-1/rules.d/49-ryu-power.rules"
# Phosh Settings launches under the user manager without a logind seat.
cat > "$r/etc/polkit-1/rules.d/49-ryu-network.rules" <<'POLICY'
polkit.addRule(function(action, subject) {
    if (subject.user !== "ryu" || (subject.session && !subject.local))
        return;
    var allowed = ["network-control", "wifi.scan", "enable-disable-wifi",
                   "settings.modify.own", "settings.modify.system"];
    if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 &&
        allowed.indexOf(action.id.slice("org.freedesktop.NetworkManager.".length)) !== -1)
        return polkit.Result.YES;
});
POLICY
# Keep the user manager alive across SSH logouts.
install -Dm644 /dev/null "$r/var/lib/systemd/linger/ryu"
if [[ -f $r/usr/lib/systemd/system/lightdm.service ]]; then
    systemctl --root="$r" disable lightdm.service
fi
# Phosh is the only session. lightdm still got started (and failed) while disabled,
# and plymouthd segfaults on this panel, so mask both.
systemctl --root="$r" mask lightdm.service plymouth-start.service plymouth-quit.service \
    plymouth-read-write.service plymouth-reboot.service plymouth-poweroff.service \
    plymouth-halt.service plymouth-kexec.service plymouth-switch-root.service
# Keep sshd disabled by default; user can enable on demand.
systemctl --root="$r" disable ssh.service || true
systemctl --root="$r" enable phosh.service seatd.service NetworkManager.service systemd-resolved.service \
    bluetooth.service msm-firmware-loader.service msm-firmware-loader-unpack.service \
    froggerpro-wifi.service ryu-adsp.service ryu-ids.timer
# Hardware kits. ryu-mobile-data stays off: start it by hand (or enable it) once the APN fits.
systemctl --root="$r" enable rmtfs.service tqftpserv.service ModemManager.service ryu-modem.service \
    ryu-bt.service ryu-audiopd.service ryu-agm.service ryu-mark-boot-successful.service
systemctl --root="$r" add-wants sysinit.target hexagonrpcd.service
systemctl --root="$r" --global enable ryu-call-audio.service
systemctl --root="$r" set-default graphical.target
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$r/etc/resolv.conf"
: > "$r/etc/machine-id"
