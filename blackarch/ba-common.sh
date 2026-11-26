#!/system/bin/sh
# Shared settings and helpers for the BlackArch chroot scripts (sourced, not run).
# Plan: FROGGERPRO_BUILD_ROADMAP.md, Phase 5 "BlackArch plan".
#
# Everything lives outside /data/local/nhsystem and nothing is named kali-*, so the
# NetHunter installer (which hunts for nhsystem/kali-* and kills its users) never
# touches it. Override any of these from the environment.

BA_DIR="${BA_DIR:-/data/local/chroots}"

# CHROOT selects the profile: blackarch (default) or kali. Kali's image is mounted
# permanently at boot (chroot-image-mount.sh) at the path the NetHunter app expects, so
# for Kali ba-umount.sh removes only the binds and leaves the image mounted.
CHROOT="${CHROOT:-blackarch}"
case "$CHROOT" in
    blackarch)
        BA_IMG="${BA_IMG:-$BA_DIR/blackarch.img}"
        BA_MNT="${BA_MNT:-$BA_DIR/blackarch}"
        BA_ROOTFS_CHECK="${BA_ROOTFS_CHECK:-/usr/bin/pacman}"
        BA_KEEP_IMAGE="${BA_KEEP_IMAGE:-0}"
        ;;
    kali)
        BA_IMG="${BA_IMG:-$BA_DIR/kali.img}"
        BA_MNT="${BA_MNT:-/data/local/nhsystem/kali-arm64}"
        BA_ROOTFS_CHECK="${BA_ROOTFS_CHECK:-/usr/bin/apt}"
        BA_KEEP_IMAGE="${BA_KEEP_IMAGE:-1}"
        ;;
    *)
        echo "[chroot] ERROR: unknown CHROOT=$CHROOT (blackarch|kali)" >&2; exit 1 ;;
esac
# 1 = bind the phone's shared storage at /mnt/sdcard inside the chroot.
BA_SDCARD="${BA_SDCARD:-1}"
# Used only when the phone's own DNS servers can't be read.
BA_DNS_FALLBACK="${BA_DNS_FALLBACK:-1.1.1.1 9.9.9.9}"

ba_log() { echo "[$CHROOT] $*"; }
ba_die() { echo "[$CHROOT] ERROR: $*" >&2; exit 1; }

ba_require_root() {
    [ "$(id -u)" = 0 ] || ba_die "run as root, e.g.: su -c sh $0"
}

# su (KernelSU or Magisk) may start us in a private mount namespace. Mounts made
# there vanish with the session and are invisible to other apps, so re-run the
# calling script inside init's namespace. Call as: ba_global_ns "$0" "$@"
ba_global_ns() {
    [ -n "$BA_IN_GLOBAL_NS" ] && return 0
    if [ "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)" ]; then
        command -v nsenter >/dev/null 2>&1 || ba_die "not in init's mount namespace and no nsenter"
        BA_IN_GLOBAL_NS=1 exec nsenter -t 1 -m -- /system/bin/sh "$@"
    fi
    BA_IN_GLOBAL_NS=1
    export BA_IN_GLOBAL_NS
}

# True if $1 is a mount point (exact match on the mount path).
ba_is_mounted() {
    awk -v m="$1" '$2 == m { found = 1 } END { exit !found }' /proc/mounts
}

# Phone's current DNS servers (space separated), or the fallback.
ba_dns_servers() {
    servers=$(dumpsys connectivity 2>/dev/null \
        | sed -n 's/.*DnsAddresses: \[\([^]]*\)\].*/\1/p' | head -n 1 \
        | tr -d '/' | tr ',' ' ')
    [ -n "$servers" ] || servers="$BA_DNS_FALLBACK"
    echo "$servers"
}

# The loop driver reads the image as the kernel (u:r:kernel:s0), which SELinux only allows
# for a few file types; files under /data/local are system_data_file and fail with I/O
# errors. Prefer the ROM's dedicated type, fall back to AOSP's vold_data_file (which
# kernel.te already lets the kernel read/write for vold's loop images).
# Pick the type by what the installed policy defines: KernelSU's root domain has mac_admin,
# so chcon to an undefined type "succeeds" and leaves an unlabeled file the kernel can't read.
ba_label_image() {
    if grep -qs 'frogger_chroot_image_file' /system_ext/etc/selinux/system_ext_sepolicy.cil; then
        ctx=u:object_r:frogger_chroot_image_file:s0
    else
        ctx=u:object_r:vold_data_file:s0
    fi
    chcon "$ctx" "$BA_IMG" || ba_die "cannot set $ctx on $BA_IMG"
}

# Detach loop devices still backed by the image (after it is unmounted).
ba_detach_loops() {
    img=$(readlink -f "$BA_IMG")
    for f in /sys/block/loop*/loop/backing_file; do
        [ -r "$f" ] || continue
        [ "$(cat "$f")" = "$img" ] || continue
        dev=${f#/sys/block/}; dev=${dev%%/*}
        for node in /dev/block/$dev /dev/$dev; do
            [ -b "$node" ] && losetup -d "$node" 2>/dev/null && break
        done
    done
}

# PIDs whose root directory is inside the chroot.
ba_chroot_pids() {
    for p in /proc/[0-9]*; do
        r=$(readlink "$p/root" 2>/dev/null) || continue
        case "$r" in
            "$BA_MNT" | "$BA_MNT"/*) echo "${p#/proc/}" ;;
        esac
    done
}
