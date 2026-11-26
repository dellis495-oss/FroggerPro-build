#!/system/bin/sh
# Loop-mount a chroot image at a mount point, idempotently. Image only: no /proc, /dev or
# other binds (NetHunter and ba-mount.sh add those when the chroot is started).
#
#   chroot-image-mount.sh <image> <mountpoint>
#   chroot-image-mount.sh --boot     mount every known image (used at boot)
#
# Known images: /data/local/chroots/kali.img -> /data/local/nhsystem/kali-arm64 (the path
# the NetHunter app expects). BlackArch is mounted on demand by ba-mount.sh.

log() { echo "[chroot-image-mount] $*"; }

label() {
    if grep -qs 'frogger_chroot_image_file' /system_ext/etc/selinux/system_ext_sepolicy.cil; then
        chcon u:object_r:frogger_chroot_image_file:s0 "$1"
    else
        chcon u:object_r:vold_data_file:s0 "$1"
    fi
}

mount_one() {
    img=$1 mnt=$2
    [ -f "$img" ] || { log "no $img; skipping"; return 0; }
    if awk -v m="$mnt" '$2 == m { found = 1 } END { exit !found }' /proc/mounts; then
        log "$mnt already mounted"; return 0
    fi
    mkdir -p "$mnt"
    label "$img" || { log "cannot label $img"; return 1; }
    if mount -t ext4 -o loop,noatime "$img" "$mnt"; then
        log "mounted $img at $mnt"
    else
        log "FAILED to mount $img at $mnt"; return 1
    fi
}

[ "$(id -u)" = 0 ] || { log "run as root"; exit 1; }

if [ "$1" = --boot ]; then
    rc=0
    mount_one /data/local/chroots/kali.img /data/local/nhsystem/kali-arm64 || rc=1
    exit $rc
fi
[ $# -eq 2 ] || { echo "usage: $0 <image> <mountpoint> | --boot" >&2; exit 2; }
mount_one "$1" "$2"
