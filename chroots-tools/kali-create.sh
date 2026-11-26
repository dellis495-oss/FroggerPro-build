#!/system/bin/sh
# Create the Kali chroot image from a rootfs tar stream on stdin (run as root on the phone):
#   unzip -p <nethunter zip> kalifs-full-arm64.tar.xz | xz -dc | adb shell 'sh /data/local/tmp/kali-create.sh'
# Same layout as kali-to-image.sh: /data/local/chroots/kali.img (sparse 64G ext4, labeled
# frogger_chroot_image_file), mounted at the NetHunter path /data/local/nhsystem/kali-arm64.
# Refuses to touch an existing image; removes a half-built one. Log: /data/local/chroots/kali-create.log

IMG=/data/local/chroots/kali.img
MNT=/data/local/nhsystem/kali-arm64
LOG=/data/local/chroots/kali-create.log
SIZE=64G

umask 022
mkdir -p /data/local/chroots && chmod 0700 /data/local/chroots
mkdir -p "${MNT%/*}" && chmod 0755 "${MNT%/*}"
log() { echo "[kali-create] $*" >>"$LOG"; echo "[kali-create] $*" >&2; }
die() { log "ERROR: $*"; exit 1; }
log "== $(date '+%F %T')"

[ -e "$IMG" ] && die "$IMG already exists; not overwriting it"
grep -q " $MNT " /proc/mounts && die "something is already mounted at $MNT"
grep -qs frogger_chroot_image_file /system_ext/etc/selinux/system_ext_sepolicy.cil \
    || die "this ROM has no frogger_chroot_image_file label; the loop device could not read the image"

truncate -s "$SIZE" "$IMG" || die "truncate failed"
chmod 600 "$IMG"
mke2fs -F -q -t ext4 -m 1 -L kali "$IMG" || { rm -f "$IMG"; die "mke2fs failed"; }
chcon u:object_r:frogger_chroot_image_file:s0 "$IMG" || { rm -f "$IMG"; die "chcon failed"; }
mkdir -p "$MNT"
mount -t ext4 -o loop,noatime "$IMG" "$MNT" || { rm -f "$IMG"; die "loop mount failed"; }

log "extracting rootfs from stdin into $MNT (takes several minutes)"
# The NetHunter rootfs tarball has one top-level kali-arm64/ directory (checked 2026-11-22),
# the same name as the mount point, so extract into the parent without --strip-components:
# toybox tar strips file names but not hard-link targets ("kali-arm64/usr/bin/unzip").
[ "${MNT##*/}" = kali-arm64 ] || die "mount point must be named kali-arm64 to match the tarball"
if ! tar -xpf - -C "${MNT%/*}" 2>>"$LOG"; then
    umount "$MNT"; rm -f "$IMG"; die "tar failed; image removed"
fi
[ -x "$MNT/usr/bin/apt" ] || { umount "$MNT"; rm -f "$IMG"; die "no usr/bin/apt after extraction; image removed"; }
sync
log "done: $(du -sh "$MNT" 2>/dev/null | cut -f1) used, mounted at $MNT"
