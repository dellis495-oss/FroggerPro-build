#!/system/bin/sh
# Mount the BlackArch chroot: the image plus /dev, /proc, /sys, tmpfs and storage.
# Safe to run repeatedly: anything already mounted is left alone.
#
#   su -c sh /data/local/chroots/ba-mount.sh

SELF=$(readlink -f "$0")
. "${SELF%/*}/ba-common.sh"
ba_require_root
ba_global_ns "$SELF" "$@"

[ -f "$BA_IMG" ] || ba_die "no image at $BA_IMG (run ba-create.sh first)"
mkdir -p "$BA_MNT"

if ! ba_is_mounted "$BA_MNT"; then
    ba_label_image
    mount -t ext4 -o loop,noatime "$BA_IMG" "$BA_MNT" || ba_die "cannot loop-mount $BA_IMG"
    ba_log "mounted $BA_IMG"
fi
[ -x "$BA_MNT$BA_ROOTFS_CHECK" ] || ba_die "$BA_MNT does not look like the $CHROOT rootfs (no $BA_ROOTFS_CHECK)"

# mount_once <target inside chroot> <mount args...>
mount_once() {
    target="$BA_MNT$1"; shift
    mkdir -p "$target"
    ba_is_mounted "$target" && return 0
    mount "$@" "$target" || ba_die "mount failed: $* -> $target"
}

mount_once /proc     -t proc proc
mount_once /sys      -o bind /sys
mount_once /dev      -o bind /dev
mount_once /dev/pts  -o bind /dev/pts
mount_once /dev/shm  -t tmpfs -o mode=1777,nosuid,nodev tmpfs
mount_once /tmp      -t tmpfs -o mode=1777,nosuid,nodev tmpfs
mount_once /run      -t tmpfs -o mode=0755,nosuid,nodev tmpfs

if [ "$BA_SDCARD" = 1 ]; then
    if [ -d /storage/emulated/0/Android ]; then
        sdcard=/storage/emulated/0
    else
        sdcard=/data/media/0
    fi
    mount_once /mnt/sdcard -o bind "$sdcard"
fi

# In-chroot helpers shipped next to these scripts: ba-resolve (which tools of a BlackArch
# group install on aarch64) and ba-install (batch install of that list). Refreshed on every
# mount so ROM updates reach the chroot.
# Taken from next to this script, else from the ROM copy in /system_ext/bin.
for t in ba-resolve ba-install; do
    [ "$CHROOT" = blackarch ] || break
    for d in "${SELF%/*}" /system_ext/bin; do
        if [ -f "$d/$t.sh" ]; then
            mkdir -p "$BA_MNT/usr/local/bin"
            cp "$d/$t.sh" "$BA_MNT/usr/local/bin/$t" && chmod 0755 "$BA_MNT/usr/local/bin/$t"
            break
        fi
    done
done

# DNS: ALARM ships resolv.conf as a symlink to systemd-resolved, which won't run here.
resolv="$BA_MNT/etc/resolv.conf"
[ -L "$resolv" ] && rm -f "$resolv"
{
    echo "# Written by ba-mount.sh from the phone's DNS servers"
    for s in $(ba_dns_servers); do echo "nameserver $s"; done
} > "$resolv"

ba_log "ready: $BA_MNT"
