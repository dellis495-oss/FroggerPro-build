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
# RYU_PLAIN=1: stock NetHunter Pro plus the hardware support this phone needs, nothing else.
PLAIN=${RYU_PLAIN:-0}
PUBLIC=${RYU_PUBLIC:-0}
export LINUX_USER=${LINUX_USER:-ryu} PLAIN
[[ $PLAIN == [01] && $PUBLIC == [01] && $LINUX_USER =~ ^[a-z][a-z0-9-]*$ ]] || exit 1
TAG=ryukaeru
(( ! PLAIN )) || TAG=froggerpro
export TAG
(( PLAIN )) || DESTDIR="$r" sh "$LINUX/ryu-linux-base/install.sh"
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
# Header v4 puts androidboot.slot_suffix in /proc/bootconfig, not /proc/cmdline, so qbootctl -a
# prints errors and returns empty. Fall back to /proc/bootconfig inside ab_get_slot().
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
for name in froggerpro-wifi-init ryu-adsp; do
    copy "$DEVICE/$name" "usr/libexec/$name" 755
done
if (( ! PLAIN )); then
    copy "$DEVICE/froggerpro-switch-android" usr/libexec/froggerpro-switch-android 755
    copy "$DEVICE/org.froggerpro.bootandroid.desktop" usr/share/applications/org.froggerpro.bootandroid.desktop
fi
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
if [[ -x $WORK/ryu-voice-stage/usr/local/bin/ryu-voice ]]; then
    install -m 755 "$WORK/ryu-voice-stage/usr/local/bin/ryu-voice" "$r/usr/local/bin/ryu-voice"
fi
sed -i "s/<policy user=\"ryu\">/<policy user=\"$LINUX_USER\">/;s/ryu by name too/$LINUX_USER by name too/" \
    "$r/etc/dbus-1/system.d/org.Qti.AgmService.conf"
sed -i "s/<policy user=\"ryu\">/<policy user=\"$LINUX_USER\">/" \
    "$r/etc/dbus-1/system.d/90-ryu-modemmanager.conf"
# MCFG for the modem (tqftpserv) and the ADSP dynamic modules (audio PD) come from the
# slot b firmware partitions that msm-firmware-loader mounts at boot.
ln -sfn /run/msm-firmware-loader/mnt/modem_b/image/modem_pr "$r/usr/lib/firmware/modem_pr"
install -d "$r/var/lib/ryu-audio/dsproot"
ln -sfn /run/msm-firmware-loader/mnt/dsp_b "$r/var/lib/ryu-audio/dsproot/dsp"
ln -sfn /etc/acdbdata "$r/var/lib/ryu-audio/dsproot/acdb"

# NetHunter Pro overlay: Kali MOTD suppression.
copy "$WORK/overlays/kali-motd/disable-minimal-warning" \
    etc/kali-motd/disable-minimal-warning
# KaeruKeyboard on-screen keyboard and navigation gestures (RyuKaeru builds; plain keeps phosh-osk-stevia).
if (( ! PLAIN )); then
    copy_tree "$WORK/kaeru-keyboard" "$r"
    copy_tree "$WORK/ryu-gestures" "$r"
fi

# The image has basic NetHunter. RyuHeart > Packages > Everything adds the full toolset on
# the phone. The plain image has no RyuHeart, so it gets a launcher instead.
copy "$WORK/tools/kali-full-tools" usr/bin/kali-full-tools 755
copy "$WORK/tools/policy-rc.d" usr/share/kali-full-tools/policy-rc.d 755
copy "$WORK/tools/packages" usr/share/kali-full-tools/packages
copy "$WORK/tools/hidden-desktops" usr/share/kali-full-tools/hidden-desktops
copy "$WORK/tools/kali-full-tools.service" usr/lib/systemd/system/kali-full-tools.service
(( ! PLAIN )) || copy "$WORK/tools/kali-full-tools.desktop" usr/share/applications/kali-full-tools.desktop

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

if (( PLAIN )); then
    python3 "$(dirname "$0")/brand.py" --plain "$r"
    sh "$WORK/apps/install.sh" --camera "$r"
else
    python3 "$(dirname "$0")/brand.py" "$r"
    sh "$WORK/mobile/install.sh" "$r"
    for font in barlow_medium.ttf barlow_bold.ttf; do
        copy "$TOP/device/nothing/FroggerPro/apps/KaeruCommon/res/font/$font" \
            "usr/share/fonts/truetype/barlow/$font"
    done
    # Ensure GTK4/libadwaita apps inherit the shared Obsidian + Emerald + Crimson stylesheet
    # while preserving hw/'s Console VTE inset rule.
    skel_gtk="$r/etc/skel/.config/gtk-4.0/gtk.css"
    if [[ -f $skel_gtk ]] && ! grep -qF "ryukaeru-gtk4.css" "$skel_gtk"; then
        tmp_css=$(mktemp)
        { printf '@import url("file:///usr/share/ryukaeru/ryukaeru-gtk4.css");\n'; cat "$skel_gtk"; } > "$tmp_css"
        install -m 644 "$tmp_css" "$skel_gtk"
        rm -f "$tmp_css"
    fi
    sh "$WORK/apps/install.sh" "$r"
    RYU_STAGE="$r" python3 "$WORK/ryukaeru-tools.py" --stage
    # "Restart into Android" in quick settings; turned on in brand.py. build-solo.py takes it out again.
    for part in ryu-android.plugin libphosh-plugin-ryu-android.so; do
        copy "$WORK/quick-setting/$part" "usr/lib/aarch64-linux-gnu/phosh/plugins/$part"
    done
fi
copy "$WORK/camera/libkaeru-pixels.so" usr/lib/ryukaeru/libkaeru-pixels.so
# A public image makes this table on the phone (ryu-camera-table.service).
(( PUBLIC )) || copy "$WORK/camera/cameras.json" usr/share/ryukaeru/cameras.json
# The phone has no usable clock at power-on. systemd never starts earlier than this file's date;
# without it the clock began at systemd's own release date and jumped weeks once the network was up.
touch "$r/usr/lib/clock-epoch"
install -d "$r/etc/systemd/journald.conf.d"
cat > "$r/etc/systemd/journald.conf.d/70-$TAG.conf" <<'JOURNAL'
[Journal]
Storage=persistent
# 55 GiB root: keep enough history that Wi-Fi driver noise
# (qca6750 cld80211 errors, ~25/min) cannot rotate away crash evidence.
SystemMaxUse=512M
SystemMaxFileSize=64M
SystemKeepFree=2G
# No age limit: the clock starts weeks behind on the first boot after an install, and
# everything logged before it is set would look too old. SystemMaxUse still caps the size.
MaxRetentionSec=0
SyncIntervalSec=30s
JOURNAL
install -Dm644 /dev/stdin "$r/etc/systemd/pstore.conf.d/70-$TAG.conf" <<'PSTORE'
[PStore]
Storage=external
Unlink=yes
PSTORE
# The SSC accelerometer is mounted rotated 180 degrees relative to the panel.
install -Dm644 /dev/stdin "$r/usr/lib/udev/rules.d/61-froggerpro-accel-mount.rules" <<'ACCEL'
SUBSYSTEM=="misc", KERNEL=="fastrpc-adsp-secure", ENV{ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"
ACCEL
# Containers for RyuHeart (ryu-box). A kernel without PID and user namespaces and the pids
# cgroup needs the host PID namespace. With either kernel, overlayfs needs CAP_SYS_ADMIN for
# nested copy-up inside a container, so podman uses fuse-overlayfs.
if [[ ${KERNEL_NS:?} == 0 ]]; then
    install -Dm644 /dev/stdin "$r/etc/containers/containers.conf.d/50-froggerpro.conf" <<'CTR'
[containers]
pidns = "host"
pids_limit = 0
CTR
fi
install -Dm644 /dev/stdin "$r/etc/containers/storage.conf" <<'STORAGE'
[storage]
driver = "overlay"
# No graphroot or runroot: the defaults suit root and ordinary users, but a graphroot set here
# applies to both, so podman without root fails on /var/lib/containers.

[storage.options.overlay]
mount_program = "/usr/bin/fuse-overlayfs"
mountopt = "nodev"
STORAGE
# Flatpak needs PID and user namespaces, and Kali publishes no app catalogue, so without them
# GNOME Software is an empty window. Hide it; the App store button installs Kali packages.
# A launcher in /usr/local wins over the packaged one and survives package updates.
if (( ! KERNEL_NS )); then
    install -Dm644 /dev/stdin "$r/usr/local/share/applications/org.gnome.Software.desktop" <<'HIDE'
[Desktop Entry]
Type=Application
Name=Software
Exec=gnome-software
NoDisplay=true
HIDE
fi
# Route xdg-desktop-portal to the GTK backend under XDG_CURRENT_DESKTOP=Phosh:GNOME.
install -Dm644 /dev/stdin "$r/usr/share/xdg-desktop-portal/phosh-portals.conf" <<'PORTALS'
[preferred]
default=gtk
PORTALS
install -d "$r/usr/local/share/applications"
sed 's/^Name=hijacker$/Name=Hijacker/' "$r/usr/share/applications/hijacker.desktop" \
    > "$r/usr/local/share/applications/hijacker.desktop"
# Hide competing X11 OSKs, duplicate XFCE/MATE apps, and broken legacy Kali GUI launchers
# from Phosh's mobile grid via /usr/local overrides (keeps /usr/share/applications dpkg-clean).
while read -r desktop; do
    [[ -n $desktop && $desktop != \#* ]] || continue
    [[ -e $r/usr/local/share/applications/$desktop ]] && continue
    cat > "$r/usr/local/share/applications/$desktop" <<'HIDE'
[Desktop Entry]
Type=Application
Hidden=true
NoDisplay=true
HIDE
done < "$WORK/tools/hidden-desktops"
# pmOS_boot is unsigned and startup does not use it, so it is only mounted by hand.
# Nothing may be mounted below it: systemd would then mount it as well. kali-themes writes to /boot/grub.
install -d "$r/boot/grub"
printf 'UUID=%s / ext4 defaults 0 1\nUUID=%s /boot ext2 ro,nodev,nosuid,noexec,noauto,nofail 0 0\n' \
    "$ROOT_ID" "$BOOT_ID" > "$r/etc/fstab"
# Boot images live in Android partitions (boot_b/init_boot_b), and /boot stays read-only.
install -Dm644 /dev/stdin "$r/etc/initramfs-tools/update-initramfs.conf" <<'INITRAMFS'
update_initramfs=no
backup_initramfs=no
INITRAMFS

chroot "$r" /bin/sh -eu <<'GUEST'
test "$(dpkg --print-architecture)" = arm64
for exe in /sbin/init /usr/bin/phoc /usr/bin/phosh-session /usr/bin/gnome-session \
           /lib/ld-musl-aarch64.so.1 \
           /usr/lib/in.fossfrog.nethunter/nhlauncher /usr/bin/hijacker \
           /usr/local/bin/agm_server /usr/local/bin/hexagonrpcd /usr/local/bin/ryu-voice \
           /usr/libexec/ryu-bt-attach /usr/libexec/ryu-modem /usr/libexec/ryu-charger \
           /usr/lib/systemd/system-generators/ryu-charger-generator /usr/local/sbin/ryu-mobile-data \
           /usr/local/libexec/ryu-mobile-data-watch /usr/bin/podman /usr/bin/newuidmap /usr/bin/pasta \
           /usr/bin/kali-full-tools /usr/bin/kgx /usr/bin/nm-online /usr/bin/kalitorify /usr/bin/networkscanner /usr/bin/nmap /usr/bin/aircrack-ng \
           /usr/bin/kaeru-camera /usr/bin/ffmpeg /usr/bin/parec; do
    test -x "$exe" || { echo "Missing $exe" >&2; exit 1; }
done
if [ "$PLAIN" = 0 ]; then
    for exe in /usr/bin/ryu-control /usr/bin/ryukaeru-tools \
               /usr/bin/kaeru-keyboard /usr/bin/kaeru-keyboard-session /usr/bin/ryu-gestures \
               /usr/bin/kaeru-files /usr/bin/kaeru-assistant /usr/libexec/kaeru-vault \
               /usr/bin/kaeru-qr /usr/bin/kaeru-privacy /usr/bin/qrencode /usr/bin/llama-completion; do
        test -x "$exe" || { echo "Missing $exe" >&2; exit 1; }
    done
    update-alternatives --install /usr/share/applications/sm.puri.OSK0.desktop Phosh-OSK \
        /usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.desktop 50 \
        --slave /usr/lib/systemd/user/mobi.phosh.OSK.service Phosh-OSK.service \
        /usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.service
fi
test -f /usr/share/applications/sm.puri.OSK0.desktop
test -f /usr/lib/systemd/user/mobi.phosh.OSK.service
test -f /usr/lib/systemd/user/gnome-session@.target || { echo "Missing gnome-session@.target" >&2; exit 1; }
for group in input render video dialout netdev bluetooth plugdev audio; do
    getent group "$group" >/dev/null || groupadd --system "$group"
done
useradd -m -u 1000 -s /bin/bash -G sudo,video,input,render,dialout,netdev,bluetooth,plugdev,audio "$LINUX_USER"
ldconfig
# hexagonrpcd (sensors PD) reads the SSC registry as user fastrpc.
if getent passwd fastrpc >/dev/null; then chown -R fastrpc:fastrpc /var/lib/droid-juicer/sensors; fi
# Settings showed "Unspecified [ANSI_X3.4-1968]": only C.utf8 existed and LANG was unset.
sed -i 's/^# *\(en_US.UTF-8 UTF-8\)$/\1/' /etc/locale.gen
locale-gen
update-locale LANG=en_US.UTF-8
locale -a | grep -qx en_US.utf8
passwd -l root
# Kali's desktop override can reference Mutter keys missing on mobile.
# Strictly validate our own overrides, then compile vendor defaults as GLib does.
schemas=/usr/share/glib-2.0/schemas
check=$(mktemp -d)
ln -s "$schemas"/*.xml "$schemas/99_$TAG.gschema.override" "$check/"
glib-compile-schemas --strict --dry-run "$check"
rm -f "$check"/*.xml "$check/99_$TAG.gschema.override"
rmdir "$check"
glib-compile-schemas "$schemas"
# kali-defaults names a "local" dconf database but nothing creates it: every app warned.
install -d /etc/dconf/db/local.d
dconf update
test -s /etc/dconf/db/local
export GSETTINGS_BACKEND=memory XDG_CURRENT_DESKTOP=Phosh:GNOME
test "$(gsettings get org.gnome.desktop.session idle-delay)" = "uint32 120"
test "$(gsettings get org.gnome.desktop.screensaver lock-enabled)" = "true"
for source in battery ac; do
    test "$(gsettings get org.gnome.settings-daemon.plugins.power sleep-inactive-$source-type)" = "'nothing'"
done
python3 -c 'import gi; gi.require_version("Adw","1"); from gi.repository import Adw; assert hasattr(Adw,"PreferencesDialog")'
python3 -c 'import numpy, zxingcpp; assert zxingcpp.read_barcodes'
python3 -c 'from cryptography.hazmat.primitives.ciphers.aead import AESGCM'
update-mime-database /usr/share/mime
# Files staged after the packages are missing from the icon cache that the packages made.
if command -v gtk-update-icon-cache >/dev/null; then gtk-update-icon-cache -q -f /usr/share/icons/hicolor; fi
if command -v fc-cache >/dev/null && [ -d /usr/share/fonts/truetype/barlow ]; then fc-cache -f /usr/share/fonts/truetype/barlow; fi
if command -v update-desktop-database >/dev/null; then update-desktop-database /usr/share/applications; fi
python3 -c 'import gi; gi.require_version("Gtk","3.0"); gi.require_version("Notify","0.7"); from gi.repository import Gtk, Notify'
# flatpak reads remotes.d only when root next changes something, so the App store saw no Flathub.
if [ "$PLAIN" = 0 ]; then
    flatpak remote-add --system --if-not-exists flathub /usr/share/ryukaeru/flathub.flatpakrepo
    flatpak remotes --system --columns=name | grep -qx flathub
fi
dpkg-query -W > /usr/share/ryu-nethunter-packages.tsv
GUEST
if (( PUBLIC )); then
    # Safe to share: the login stays locked until the installer fills the slot, and everything
    # that must be unique to one phone is made or read on that phone (ryu-first-start).
    install -m 600 "$WORK/credential" "$r/etc/ryu-login-slot"
    copy "$WORK/public/ryu-first-start" usr/libexec/ryu-first-start 755
    copy "$WORK/public/ryu-vendor-files" usr/libexec/ryu-vendor-files 755
    copy "$WORK/public/vendor-files" usr/share/ryu-vendor-files/list
    [[ -x $r/usr/sbin/dmsetup ]] || { echo "Missing dmsetup" >&2; exit 1; }
    copy "$WORK/camera/export-cameras.py" usr/libexec/ryu-export-cameras.py
    for unit in ryu-first-start ryu-vendor-files ryu-sensor-calibration ryu-camera-table; do
        copy "$WORK/public/$unit.service" "usr/lib/systemd/system/$unit.service"
        systemctl --root="$r" enable "$unit.service"
    done
    rm -f -- "$r"/etc/ssh/ssh_host_* "$r"/etc/ssl/private/* "$r/var/lib/dbus/machine-id" "$r/var/lib/systemd/random-seed"
else
    { printf '%s:' "$LINUX_USER"; cat "$WORK/credential"; } | chroot "$r" chpasswd -e
fi
# Remove the staging copy (including the login hash) before serialization.
rm -rf -- "$r/tmp/ryukaeru-input"

# Match upstream NetHunter Pro rootfs-cleanup: avoid 1-minute boot stall from wpa_supplicant@ units.
rm -f -- "$r/usr/lib/systemd/system/wpa_supplicant@.service" \
    "$r/usr/lib/systemd/system/wpa_supplicant-wired@.service" \
    "$r/usr/lib/systemd/system/wpa_supplicant-nl80211@.service"

systemctl --root="$r" mask systemd-repart.service systemd-firstboot.service
# Without user namespaces UPower exits 217/USER.
if [[ ${KERNEL_NS:?} == 0 ]]; then
    install -d "$r/etc/systemd/system/upower.service.d"
    printf '[Service]\nPrivateUsers=no\n' > "$r/etc/systemd/system/upower.service.d/90-froggerpro.conf"
fi
# No SUNRPC in the kernel, with or without the container options.
install -d "$r/etc/systemd/system-generators"
ln -s /dev/null "$r/etc/systemd/system-generators/rpc-pipefs-generator"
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
cat > "$r/etc/polkit-1/rules.d/49-ryu-power.rules" <<POLICY
polkit.addRule(function(action, subject) {
    // Phosh runs under the user manager without a logind seat.
    if (action.id === "org.freedesktop.login1.inhibit-handle-power-key" &&
        subject.user === "$LINUX_USER" && (!subject.session || subject.local))
        return polkit.Result.YES;
});
POLICY
chmod 644 "$r/etc/systemd/logind.conf.d/90-froggerpro-power.conf" "$r/etc/polkit-1/rules.d/49-ryu-power.rules"
# Phosh Settings launches under the user manager without a logind seat.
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
# Keep the user manager alive across SSH logouts.
install -Dm644 /dev/null "$r/var/lib/systemd/linger/$LINUX_USER"
# First-boot backlight (of 16383). systemd-backlight saves the user's own level at each shutdown.
install -d "$r/var/lib/systemd/backlight"
echo 6000 > "$r/var/lib/systemd/backlight/platform-ae00000.qcom,mdss_mdp:backlight:panel0-backlight"
if [[ -f $r/usr/lib/systemd/system/lightdm.service ]]; then
    systemctl --root="$r" disable lightdm.service
fi
# Phosh is the only session. lightdm still got started (and failed) while disabled,
# and plymouthd segfaults on this panel, so mask both.
systemctl --root="$r" mask lightdm.service plymouth-start.service plymouth-quit.service \
    plymouth-read-write.service plymouth-reboot.service plymouth-poweroff.service \
    plymouth-halt.service plymouth-kexec.service plymouth-switch-root.service
# Keep servers off (sshd included) so nothing listens until the owner starts it:
# sudo systemctl start <unit>. kali-full-tools applies the same list to what it installs.
SERVER_UNITS=(
    ssh.service ssh.socket apache2.service nginx.service lighttpd.service
    smbd.service nmbd.service samba-ad-dc.service winbind.service
    mariadb.service mysql.service postgresql.service redis-server.service
    docker.service docker.socket containerd.service xrdp.service xrdp-sesman.service
    avahi-daemon.service avahi-daemon.socket cups.service cups.socket cups-browsed.service
    rpcbind.service rpcbind.socket nfs-server.service snmpd.service snmptrapd.service
    tftpd-hpa.service atftpd.service vsftpd.service pure-ftpd.service proftpd.service
    inetutils-inetd.service openbsd-inetd.service exim4.service postfix.service
    dnsmasq.service isc-dhcp-server.service hostapd.service freeradius.service
    slapd.service named.service openvpn.service stunnel4.service iodined.service
    miredo.service mosquitto.service gvmd.service gsad.service ospd-openvas.service
    notus-scanner.service beef-xss.service couchdb.service neo4j.service
    arpwatch.service tinyproxy.service privoxy.service squid.service rsync.service
    nginx-debug.service haproxy.service dovecot.service ntpsec.service
)
printf '%s\n' "${SERVER_UNITS[@]}" > "$r/usr/share/kali-full-tools/server-units"
for unit in "${SERVER_UNITS[@]}"; do
    if [[ -e $r/usr/lib/systemd/system/$unit || -e $r/lib/systemd/system/$unit || -e $r/etc/init.d/${unit%.*} ]]; then
        systemctl --root="$r" disable "$unit" 2>/dev/null || true
    fi
done
systemctl --root="$r" enable phosh.service seatd.service NetworkManager.service systemd-resolved.service \
    bluetooth.service msm-firmware-loader.service msm-firmware-loader-unpack.service \
    froggerpro-wifi.service ryu-adsp.service kali-full-tools.service
(( PLAIN )) || systemctl --root="$r" enable ryu-ids.timer ryu-posture.service ryu-shared-shutdown.service ryu-glyph.service ryu-boot-intent.service ryu-buttond.service
# Hardware kits. ryu-mobile-data itself stays off; the watcher runs it when Mobile Data is on in Settings.
# A public image must not guess a carrier, so only a private one gets this last-resort APN.
(( PUBLIC )) || printf 'RYU_APN_FALLBACK=wholesale\n' > "$r/etc/default/ryu-mobile-data"
systemctl --root="$r" enable rmtfs.service tqftpserv.service ModemManager.service ryu-modem.service \
    ryu-bt.service ryu-audiopd.service ryu-agm.service ryu-haptics.service ryu-mark-boot-successful.service \
    ryu-cpu-governor.service \
    ryu-mobile-data-watch.service
# USB power on a phone that is off boots to a charging screen (ryu-charger-generator).
systemctl --root="$r" enable ryu-reboot-marker.service
systemctl --root="$r" add-wants sysinit.target hexagonrpcd.service
systemctl --root="$r" --global enable ryu-call-audio.service
# RyuHeart > Hardware > Gestures turns these off per user.
(( PLAIN )) || systemctl --root="$r" --global enable ryu-gestures.service
systemctl --root="$r" set-default graphical.target
# Record what starts at boot, for review after each build.
systemctl --root="$r" list-unit-files --state=enabled --no-legend --no-pager \
    > "$r/usr/share/ryu-enabled-units.txt" 2>/dev/null || true
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$r/etc/resolv.conf"
: > "$r/etc/machine-id"
