#!/system/bin/sh
# Create the BlackArch chroot image once, from the Arch Linux ARM aarch64 rootfs.
#
#   su -c sh /data/local/chroots/ba-create.sh /data/local/chroots/ArchLinuxARM-aarch64-latest.tar.gz [size]
#
# size defaults to 32G (sparse: only used space takes room on /data). If a matching
# <tarball>.md5 sits next to the tarball it must match, or nothing is created.
# Refuses to touch an existing image.

SELF=$(readlink -f "$0")
. "${SELF%/*}/ba-common.sh"
ba_require_root
ba_global_ns "$SELF" "$@"

TARBALL="$1"
SIZE="${2:-32G}"
[ -n "$TARBALL" ] || ba_die "usage: $0 <ArchLinuxARM-aarch64-latest.tar.gz> [size, default 32G]"
[ -f "$TARBALL" ] || ba_die "no such file: $TARBALL"
[ -e "$BA_IMG" ] && ba_die "$BA_IMG already exists; not overwriting it"

if [ -f "$TARBALL.md5" ]; then
    want=$(awk '{ print $1; exit }' "$TARBALL.md5")
    have=$(md5sum "$TARBALL" | awk '{ print $1 }')
    [ "$want" = "$have" ] || ba_die "md5 mismatch for $TARBALL (want $want, got $have)"
    ba_log "md5 OK"
else
    ba_log "WARNING: no $TARBALL.md5 next to the tarball; skipping the checksum"
fi

mkdir -p "$BA_DIR" "$BA_MNT" || ba_die "cannot create $BA_DIR"
chmod 0700 "$BA_DIR"

ba_log "creating sparse $SIZE image $BA_IMG"
truncate -s "$SIZE" "$BA_IMG" || ba_die "truncate failed"
if ! mke2fs -F -q -t ext4 -m 1 -L blackarch "$BA_IMG"; then
    rm -f "$BA_IMG"
    ba_die "mke2fs failed"
fi

ba_label_image
mount -t ext4 -o loop,noatime "$BA_IMG" "$BA_MNT" || ba_die "cannot loop-mount $BA_IMG"

ba_log "extracting $TARBALL (takes a few minutes)"
if ! tar -xzpf "$TARBALL" -C "$BA_MNT"; then
    umount "$BA_MNT"
    ba_die "extract failed; image left at $BA_IMG for inspection (delete it to retry)"
fi
[ -x "$BA_MNT/usr/bin/pacman" ] || { umount "$BA_MNT"; ba_die "no /usr/bin/pacman in the extracted rootfs"; }

# pacman downloads in a Landlock sandbox as user alpm; this kernel has no Landlock, so
# every sync fails ("Landlock is not supported by the kernel"). Enable the opt-outs
# (DisableSandbox on older pacman, DisableSandboxFilesystem/Syscalls on newer).
sed -i 's/^#DisableSandbox/DisableSandbox/' "$BA_MNT/etc/pacman.conf"

# Android only lets members of these groups open inet / raw sockets. Root in the
# chroot is unaffected; non-root users (and pacman's download user) need them.
for g in aid_inet:3003 aid_net_raw:3004; do
    name=${g%:*}; gid=${g#*:}
    grep -q "^$name:" "$BA_MNT/etc/group" || echo "$name:x:$gid:root,alpm" >> "$BA_MNT/etc/group"
    if [ -f "$BA_MNT/etc/gshadow" ] && ! grep -q "^$name:" "$BA_MNT/etc/gshadow"; then
        echo "$name:!::root,alpm" >> "$BA_MNT/etc/gshadow"
    fi
done

sync
umount "$BA_MNT" || ba_die "cannot unmount $BA_MNT"
ba_detach_loops
ba_log "done: $BA_IMG ($(du -h "$BA_IMG" | awk '{ print $1 }') used)"
ba_log "next: su -c sh $BA_DIR/ba-enter.sh"
