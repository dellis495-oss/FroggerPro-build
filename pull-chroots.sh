#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Back up the chroot images from the phone to the host before a data wipe.
#
#   frogger-build/pull-chroots.sh [DEST_DIR]     (default: frogger-build/backup-<date>/chroots)
#
# 1. Unmounts BlackArch (ba-umount.sh) and Kali (binds, then the image), so the ext4 images
#    are not being written while they are copied. Refuses if a process is still inside a chroot:
#    exit the shells / stop Kali in the NetHunter app first.
# 2. Streams each image over adb into a sparse file on the host (holes are not stored).
# 3. Compares SHA-256 of the image on the phone and on the host.
# 4. Remounts Kali at the NetHunter path again (BlackArch mounts on demand).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
DEST=${1:-$HERE/backup-$(date +%Y%m%d)/chroots}
DIR=/data/local/chroots
IMAGES=(kali.img blackarch.img)
KALI_MNT=/data/local/nhsystem/kali-arm64

su_run() { adb shell "su -c '$1'"; }
log() { echo "[pull-chroots] $*"; }

adb get-state >/dev/null 2>&1 || { log "no device on adb"; exit 1; }
[ "$(su_run 'id -u' | tr -d '\r')" = 0 ] || { log "su on the phone did not give root (grant adb shell in KernelSU)"; exit 1; }
mkdir -p "$DEST"

log "images on the phone:"
su_run "ls -ls $DIR/*.img; du -sh $DIR/*.img"

log "unmounting BlackArch"
su_run "sh /system_ext/bin/ba-umount.sh"
log "unmounting Kali (binds, then image)"
su_run "CHROOT=kali sh /system_ext/bin/ba-umount.sh"
if su_run "grep -q \" $KALI_MNT \" /proc/mounts"; then
    su_run "sync; umount $KALI_MNT" || { log "could not unmount $KALI_MNT (Kali still in use?)"; exit 1; }
fi
remount_kali() { log "remounting Kali"; su_run "sh /system_ext/bin/chroot-image-mount.sh --boot" || true; }
trap remount_kali EXIT

for img in "${IMAGES[@]}"; do
    su_run "[ -f $DIR/$img ]" || { log "no $DIR/$img on the phone; skipping"; continue; }
    if su_run "grep -q $DIR/$img /proc/mounts || losetup -a 2>/dev/null | grep -q $DIR/$img"; then
        log "$img is still mounted or attached to a loop device; not copying it"; exit 1
    fi
    size=$(su_run "stat -c %s $DIR/$img" | tr -d '\r')
    log "pulling $img ($((size / 1024 / 1024 / 1024)) GiB apparent size) -> $DEST/$img"
    if command -v pv >/dev/null; then
        adb exec-out "su -c 'cat $DIR/$img'" | pv -s "$size" | dd of="$DEST/$img.part" bs=4M conv=sparse status=none
    else
        adb exec-out "su -c 'cat $DIR/$img'" | dd of="$DEST/$img.part" bs=4M conv=sparse status=progress
    fi
    got=$(stat -c %s "$DEST/$img.part")
    [ "$got" = "$size" ] || { log "size mismatch for $img: phone $size, host $got"; exit 1; }
    # conv=sparse skips writing zero blocks; make sure a trailing hole still has the right length.
    truncate -s "$size" "$DEST/$img.part"

    log "checksumming $img on the phone and on the host"
    phone=$(su_run "sha256sum $DIR/$img" | awk '{print $1}')
    host=$(sha256sum "$DEST/$img.part" | awk '{print $1}')
    [ "$phone" = "$host" ] || { log "SHA-256 mismatch for $img: phone $phone, host $host"; exit 1; }
    mv "$DEST/$img.part" "$DEST/$img"
    echo "$host  $img" >> "$DEST/SHA256SUMS"
    log "$img OK ($host, $(du -h "$DEST/$img" | cut -f1) on disk)"
done

if command -v e2fsck >/dev/null; then
    for img in "${IMAGES[@]}"; do
        [ -f "$DEST/$img" ] && { log "e2fsck -n $img"; e2fsck -fn "$DEST/$img" >/dev/null 2>&1 && log "  clean" || log "  WARNING: e2fsck reported problems"; }
    done
fi
log "done: $DEST"
