#!/system/bin/sh
# Enter the BlackArch chroot (mounting it first if needed).
#
#   su -c sh /data/local/chroots/ba-enter.sh              login shell as root
#   su -c sh /data/local/chroots/ba-enter.sh pacman -Syu  run one command
#
# The phone's environment is not passed in: the chroot gets a clean Arch one.

SELF=$(readlink -f "$0")
. "${SELF%/*}/ba-common.sh"
ba_require_root
ba_global_ns "$SELF" "$@"

sh "${SELF%/*}/ba-mount.sh" || exit 1

CLEAN_ENV="HOME=/root TERM=${TERM:-xterm-256color} LANG=C.UTF-8 SHELL=/bin/bash PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

if [ $# -eq 0 ]; then
    # shellcheck disable=SC2086 # CLEAN_ENV is meant to split into NAME=value words
    exec chroot "$BA_MNT" /usr/bin/env -i $CLEAN_ENV /bin/bash -l
else
    # shellcheck disable=SC2086
    exec chroot "$BA_MNT" /usr/bin/env -i $CLEAN_ENV "$@"
fi
