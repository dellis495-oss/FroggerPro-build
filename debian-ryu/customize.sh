#!/usr/bin/env bash
# Executed only by mmdebstrap in the new user namespace.
set -euo pipefail
r=${1:?missing Debian staging directory}
[[ ${MMDEBSTRAP_HOOK:-} == customize && ${MMDEBSTRAP_MODE:-} == unshare ]] || exit 1
[[ $EUID == 0 && $r == /* && ! $r -ef / && -f $r/etc/debian_version && -f $r/usr/lib/systemd/system/phosh.service ]]
# The outer user transferred a private, explicit input list with tar-in.
WORK="$r/tmp/ryukaeru-input"
export TOP="$WORK" LINUX="$WORK" DEVICE="$WORK" OVERLAY="$WORK" HW="$WORK"
[[ $(cat "$r/etc/debian_version") == 13* && -s $WORK/credential ]]
# Avoid inheriting the private build directory's restrictive umask in the guest.
umask 022
DESTDIR="$r" sh "$LINUX/ryu-linux-base/install.sh"
# Use Debian's polkit authentication and packaged Tor unit.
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
copy "$DEVICE/org.froggerpro.bootandroid.desktop" usr/share/applications/org.froggerpro.bootandroid.desktop
copy "$DEVICE/phoc.ini" etc/phosh/phoc.ini
# NetHunter's non-VT session and panel metadata. Skip the older kernel's
# devnode generator, accounts, radio services, SSH keys and userdata fstab.
for file in etc/systemd/system/seatd.service.d/froggerpro.conf \
    etc/systemd/system/phosh.service.d/{device-layout,froggerpro,native-session}.conf \
    usr/share/froggerpro/display-panels/nothing,froggerpro.json; do
    copy "$OVERLAY/$file" "$file"
done
copy "$OVERLAY/usr/libexec/froggerpro-display-setup" usr/libexec/froggerpro-display-setup 755
sed '/^Requires=froggerpro-devnodes.service$/d;s/ froggerpro-devnodes.service//g' \
    "$OVERLAY/etc/systemd/system/froggerpro-display-setup.service" > "$r/etc/systemd/system/froggerpro-display-setup.service"
# The packaged Debian session wrapper reads /etc/phosh/phoc.ini.
sed -i '/^ExecStart=capsh/cExecStart=/usr/bin/phosh-session' "$r/etc/systemd/system/phosh.service.d/froggerpro.conf"
python3 "$(dirname "$0")/brand.py" "$r"
RYU_STAGE="$r" python3 "$WORK/ryukaeru-tools.py" --stage
install -d "$r/etc/systemd/journald.conf.d"
cat > "$r/etc/systemd/journald.conf.d/70-ryukaeru.conf" <<'JOURNAL'
[Journal]
Storage=persistent
SystemMaxUse=32M
SystemKeepFree=128M
SyncIntervalSec=30s
JOURNAL
# Debian normally uses the super layout, whose startup does not encrypt. But --debian with
# --layout=ryu_linux is accepted and packs the encrypting startup (slotb-crypt), so the unsigned
# pmOS_boot partition is left unmounted here as well. Nothing in Debian needs it.
printf 'UUID=%s / ext4 defaults 0 1\nUUID=%s /boot ext2 ro,nodev,nosuid,noexec,noauto,nofail 0 0\n' \
    "$ROOT_ID" "$BOOT_ID" > "$r/etc/fstab"
chroot "$r" /bin/sh -eu <<'GUEST'
test "$(dpkg --print-architecture)" = arm64
for exe in /sbin/init /usr/bin/phoc /usr/bin/phosh-session /usr/bin/gnome-session /usr/bin/ryu-control /lib/ld-musl-aarch64.so.1; do
    test -x "$exe" || { echo "Missing $exe" >&2; exit 1; }
done
for group in input render video dialout netdev; do
    getent group "$group" >/dev/null || groupadd --system "$group"
done
useradd -m -u 1000 -s /bin/bash -G sudo,video,input,render,dialout,netdev ryu
# Settings showed "Unspecified [ANSI_X3.4-1968]": only C.utf8 existed and LANG was unset.
sed -i 's/^# *\(en_US.UTF-8 UTF-8\)$/\1/' /etc/locale.gen
locale-gen
update-locale LANG=en_US.UTF-8
locale -a | grep -qx en_US.utf8
passwd -l root
glib-compile-schemas --strict /usr/share/glib-2.0/schemas
python3 -c 'import gi; gi.require_version("Adw","1"); from gi.repository import Adw; assert hasattr(Adw,"PreferencesDialog")'
dpkg-query -W > /usr/share/ryu-debian-packages.tsv
GUEST
{ printf 'ryu:'; cat "$WORK/credential"; } | chroot "$r" chpasswd -e
# Remove the staging copy (including the login hash) before serialization.
rm -rf -- "$r/tmp/ryukaeru-input"
systemctl --root="$r" mask systemd-repart.service
systemctl --root="$r" enable phosh.service seatd.service NetworkManager.service systemd-resolved.service \
    bluetooth.service msm-firmware-loader.service msm-firmware-loader-unpack.service \
    froggerpro-wifi.service ryu-adsp.service ryu-ids.timer ryu-posture.service ryu-shared-shutdown.service
systemctl --root="$r" set-default graphical.target
ln -sfn ../run/systemd/resolve/stub-resolv.conf "$r/etc/resolv.conf"
: > "$r/etc/machine-id"
