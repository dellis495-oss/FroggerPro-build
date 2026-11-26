#!/system/bin/sh
# One-off: move the NetHunter Kali chroot from a plain directory into a loop-mounted ext4
# image, mounted back at the same path so the NetHunter app sees no difference.
# Keeps the original directory as kali-arm64.old until you delete it yourself.
# Log: /data/local/chroots/kali-to-image.log

SRC=/data/local/nhsystem/kali-arm64
IMG=/data/local/chroots/kali.img
TMP=/data/local/chroots/kali-new
LOG=/data/local/chroots/kali-to-image.log
SIZE=64G

exec >"$LOG" 2>&1
set -e
echo "== $(date '+%F %T') kali-to-image"

[ -d "$SRC/usr/bin" ] || { echo "no Kali at $SRC"; exit 1; }
[ -e "$IMG" ] && { echo "$IMG already exists; not overwriting"; exit 1; }
if grep -q " $SRC" /proc/mounts; then echo "something is mounted under $SRC; stop the chroot first"; exit 1; fi

truncate -s "$SIZE" "$IMG"
mke2fs -F -q -t ext4 -m 1 -L kali "$IMG"
if grep -qs frogger_chroot_image_file /system_ext/etc/selinux/system_ext_sepolicy.cil; then
    chcon u:object_r:frogger_chroot_image_file:s0 "$IMG"
else
    chcon u:object_r:vold_data_file:s0 "$IMG"
fi
mkdir -p "$TMP"
mount -t ext4 -o loop,noatime "$IMG" "$TMP"

echo "copying $(du -sh "$SRC" | cut -f1) ..."
cp -a --preserve=motx "$SRC/." "$TMP/"
sync

src_n=$(find "$SRC" -xdev | wc -l); dst_n=$(find "$TMP" -xdev | wc -l)
src_k=$(du -sk "$SRC" | cut -f1); dst_k=$(du -sk "$TMP" | cut -f1)
echo "entries: source $src_n, image $dst_n (image adds lost+found)"
echo "size KiB: source $src_k, image $dst_k"
if [ "$dst_n" -lt "$src_n" ]; then echo "MISSING ENTRIES: not swapping"; umount "$TMP"; exit 1; fi

umount "$TMP"; rmdir "$TMP"
mv "$SRC" "$SRC.old"
mkdir "$SRC"
mount -t ext4 -o loop,noatime "$IMG" "$SRC"
[ -x "$SRC/usr/bin/apt" ] && echo "mounted $IMG at $SRC; original kept at $SRC.old"
echo "== exit 0"
