#!/system/bin/sh
# FroggerPro first-boot chroot setup (started by init.frogger-chroot.rc after boot completes).
#
# If there is no BlackArch image yet and the Arch Linux ARM aarch64 rootfs tarball has been
# placed in /data/local/chroots/ or the user's Download folder, create the image with
# ba-create.sh, then initialise pacman's keyring inside it (offline). Network steps
# (pacman -Syu, BlackArch strap.sh, tool installs) stay manual: run ba-enter.sh.
#
# Runs at most once per tarball: a failure leaves firstboot.failed so it doesn't retry every
# boot; delete that file to try again. Everything is logged to firstboot.log.

SELF=$(readlink -f "$0")
. "${SELF%/*}/ba-common.sh"
ba_require_root

LOG="$BA_DIR/firstboot.log"
TARBALL_NAME=ArchLinuxARM-aarch64-latest.tar.gz

mkdir -p "$BA_DIR" && chmod 0700 "$BA_DIR"
exec >>"$LOG" 2>&1
echo "== $(date '+%F %T') frogger-chroot-firstboot"

[ -e "$BA_IMG" ] && { ba_log "image already exists; nothing to do"; exit 0; }
[ -e "$BA_DIR/firstboot.failed" ] && { ba_log "previous attempt failed; delete $BA_DIR/firstboot.failed to retry"; exit 0; }

tarball=""
for d in "$BA_DIR" /data/media/0/Download; do
    if [ -f "$d/$TARBALL_NAME" ]; then tarball="$d/$TARBALL_NAME"; break; fi
done
[ -n "$tarball" ] || { ba_log "no $TARBALL_NAME in $BA_DIR or Download; skipping"; exit 0; }
if [ ! -f "$tarball.md5" ]; then
    ba_log "no $tarball.md5 next to the tarball; refusing to install an unverified rootfs"
    exit 0
fi

ba_log "creating BlackArch image from $tarball"
if ! sh "${SELF%/*}/ba-create.sh" "$tarball"; then
    touch "$BA_DIR/firstboot.failed"
    ba_log "ba-create.sh failed"
    exit 1
fi

ba_log "initialising pacman keyring (offline)"
# The ALARM kernel/firmware packages are useless in a chroot, and upgrading them tries to
# rebuild an initramfs there. Removing them needs no network.
if sh "${SELF%/*}/ba-enter.sh" /bin/sh -c 'pacman-key --init && pacman-key --populate archlinuxarm && pacman -Rdd --noconfirm linux-aarch64 linux-firmware $(pacman -Qq | grep "^linux-firmware-")'; then
    ba_log "done. Next, as root: sh ${SELF%/*}/ba-enter.sh  (then pacman -Syu and BlackArch strap.sh)"
else
    ba_log "pacman-key setup failed; the image exists, finish it by hand with ba-enter.sh"
fi
sh "${SELF%/*}/ba-umount.sh" --force
exit 0
