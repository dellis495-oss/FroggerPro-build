#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Preserve the Kali + BlackArch + Alpine + Parrot chroot images across a clean install / Format Data.
# A pure wipe erases /data/local/chroots, so: `save` copies the images to the PC and verifies
# them, you wipe + reinstall, then `restore` puts them back with the right label and mode.
#
#   frogger-build/preserve-chroots.sh save [all|blackarch|kali|alpine|parrot]     # phone in Android, USB debugging: copy + verify
#   frogger-build/preserve-chroots.sh verify [all|blackarch|kali|alpine|parrot]   # re-check the saved copies only
#   frogger-build/preserve-chroots.sh restore [all|blackarch|kali|alpine|parrot]  # after the clean install: push images back
#   frogger-build/preserve-chroots.sh erase [all|blackarch|kali|alpine|parrot] [-y]    # unmount & delete image(s) on phone
#   frogger-build/preserve-chroots.sh erase-pc [all|blackarch|kali|alpine|parrot] [-y] # delete saved backup(s) on PC
#
# Each image is zstd-compressed to a file ON THE PHONE (holes collapse away), then adb-pulled via
# the file-sync service. This boot's adbd can't allocate a pty, so streaming binary over
# `adb exec-out`/`adb shell` is broken here; push/pull of files is not affected.
set -euo pipefail

DEST=${PRESERVE_DIR:-/mnt/backup/frogger-chroots-preserve}
TMP=/data/local/tmp               # on-phone scratch for the .zst (reliable, shell_data_file)
ZSTD=/system_ext/bin/zstd         # on the phone
IMAGES=(blackarch kali alpine parrot)
USE_SU=0
say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }
sh_root() {
    if [ "$USE_SU" = 1 ]; then
        adb shell "su -c $(printf '%q' "$1")" | tr -d '\r'
    else
        adb shell "$1" | tr -d '\r'
    fi
}
run_root() {
    if [ "$USE_SU" = 1 ]; then
        adb shell "su -c $(printf '%q' "$1")"
    else
        adb shell "$1"
    fi
}

need_adb_root() {
    [ "$(adb get-state 2>/dev/null)" = device ] || die "phone not in Android on adb (boot it, allow USB debugging)"
    adb root >/dev/null 2>&1 || true; sleep 2; adb wait-for-device
    if [ "$(adb shell 'id -u' | tr -d '\r')" = 0 ]; then
        USE_SU=0
    elif [ "$(adb shell 'su -c "id -u"' 2>/dev/null | tr -d '\r')" = 0 ]; then
        USE_SU=1
    else
        die "adb root and su both failed (grant shell root in KernelSU-Next or use userdebug)"
    fi
    if [ "${1:-need_zstd}" != "no_zstd" ]; then
        [ "$(sh_root "[ -x $ZSTD ] && echo y")" = y ] || die "no zstd at $ZSTD on the phone"
        command -v zstd >/dev/null || die "install zstd on this PC (pacman -S zstd)"
    fi
}

mountpoint_of() {   # echo the mount point of chroot $1, empty if not mounted
    sh_root "grep -E 'chroots/$1 |nhsystem/$1(-arm64)? ' /proc/mounts | awk '{print \$2}' | head -n1"
}

step_save() {
    need_adb_root
    (umask 077; mkdir -p "$DEST")
    chmod 700 "$DEST"
    say "Quiescing chroots (stop app, remount read-only) so the copy is consistent"
    run_root 'am force-stop org.froggerpro.ryuheart' >/dev/null 2>&1 || true
    sleep 1
    for c in "${TARGETS[@]}"; do
        local mp; mp=$(mountpoint_of "$c")
        if [ -n "$mp" ]; then
            run_root "mount -o remount,ro '$mp'" >/dev/null 2>&1 \
                && echo "  $c: read-only ($mp)" || echo "  $c: copying live (fsck will confirm)"
        else echo "  $c: not mounted"; fi
    done
    run_root 'sync' >/dev/null 2>&1 || true

    for c in "${TARGETS[@]}"; do
        local img=/data/local/chroots/$c.img
        [ "$(sh_root "[ -e $img ] && echo y")" = y ] || { echo "$c.img not on phone; skipping"; continue; }
        sh_root "stat -c %s $img" > "$DEST/$c.img.size"
        say "Compressing $c.img on the phone (zstd), then pulling"
        # Android's libzstd is built without ZSTD_MULTITHREAD even though the zstd CLI is;
        # omitting --single-thread or passing -T# fails with error 11 (Unsupported parameter).
        run_root "$ZSTD -1 --single-thread -q -f -c $img > $TMP/$c.img.zst && chmod 644 $TMP/$c.img.zst" \
            || { run_root "rm -f $TMP/$c.img.zst" >/dev/null 2>&1; die "on-phone zstd failed for $c"; }
        echo "  on-phone size: $(sh_root "du -h $TMP/$c.img.zst | cut -f1")"
        rm -f "$DEST/$c.img.zst.part"
        adb pull "$TMP/$c.img.zst" "$DEST/$c.img.zst.part" || { rm -f "$DEST/$c.img.zst.part"; die "adb pull failed for $c"; }
        chmod 600 "$DEST/$c.img.zst.part"
        mv -f "$DEST/$c.img.zst.part" "$DEST/$c.img.zst"
        run_root "rm -f $TMP/$c.img.zst" >/dev/null 2>&1 || true
    done

    # chroots back to read-write (a copy doesn't change them).
    for c in "${TARGETS[@]}"; do
        local mp; mp=$(mountpoint_of "$c"); [ -n "$mp" ] && run_root "mount -o remount,rw '$mp'" >/dev/null 2>&1 || true
    done
    step_verify
}

step_verify() {
    say "Verifying saved copies in $DEST"
    local ok=1
    for c in "${TARGETS[@]}"; do
        local z=$DEST/$c.img.zst
        [ -f "$z" ] || { echo "  $c: no $z"; continue; }
        if ! zstd -t "$z" 2>/dev/null; then echo "  $c: FAILED zstd integrity"; ok=0; continue; fi
        local want have
        want=$(cat "$DEST/$c.img.size" 2>/dev/null || echo 0)
        have=$(zstd -dc "$z" | wc -c)
        if [ "$want" = "$have" ] && [ "$want" -gt 0 ]; then
            echo "  $c: OK (zstd valid, $(numfmt --to=iec "$have" 2>/dev/null || echo "$have") = image size)"
        else echo "  $c: SIZE MISMATCH (image $want, decompressed $have)"; ok=0; fi
    done
    [ "$ok" = 1 ] || die "a copy did not verify; do NOT wipe yet"
    echo
    echo "Verified. Safe to wipe now:  frogger-build/flash-lineage.sh --wipe   (or Wipe > Android in Ryu Recovery),"
    echo "then boot, then:  frogger-build/preserve-chroots.sh restore"
    echo "Deeper check (needs sudo): zstd -dc $DEST/kali.img.zst > /tmp/k.img && sudo e2fsck -nf /tmp/k.img; rm /tmp/k.img"
}

step_restore() {
    need_adb_root
    sh_root 'mkdir -p /data/local/chroots && chmod 700 /data/local/chroots' >/dev/null
    local restored=() skipped=()
    for c in "${TARGETS[@]}"; do
        local z=$DEST/$c.img.zst img=/data/local/chroots/$c.img
        [ -f "$z" ] || { echo "$c: no saved copy, skipping"; continue; }
        [ "$(sh_root "[ -e $img ] && echo y")" = y ] && { echo "$c.img already on phone; delete it first to overwrite. skipping"; continue; }
        # A corrupt archive is skipped, not fatal: the other images still get restored.
        if ! zstd -t "$z" 2>/dev/null; then
            echo "$c: saved archive $z is corrupt/truncated; NOT restoring $c (bootstrap it again)"
            skipped+=("$c"); continue
        fi
        say "Restoring $c.img (push + decompress on phone)"
        adb push "$z" "$TMP/$c.img.zst" || die "push failed for $c"
        # --sparse keeps holes sparse when writing via stdout redirection; otherwise full 32G+64G gets allocated.
        run_root "$ZSTD -dq --sparse -f -c $TMP/$c.img.zst > $img && rm -f $TMP/$c.img.zst" \
            || { run_root "rm -f $img $TMP/$c.img.zst" >/dev/null 2>&1 || true; die "on-phone decompress failed for $c"; }
        sh_root "chmod 600 $img; chcon u:object_r:frogger_chroot_image_file:s0 $img; ls -lsZ $img"
        restored+=("$c")
    done
    echo
    echo "Restored: ${restored[*]:-none}${skipped:+   Skipped (corrupt backup): ${skipped[*]}}"
    echo "Done. Reboot so the ROM mounts Kali; BlackArch mounts from the Chroots app."
    echo "Verify: frogger-build/finish-chroots.sh verify"
}

parse_targets() {
    TARGETS=()
    YES=0
    PC_MODE=0
    for arg in "$@"; do
        case "$arg" in
            -y|--yes) YES=1 ;;
            --pc) PC_MODE=1 ;;
            --phone) PC_MODE=0 ;;
            all) TARGETS=("${IMAGES[@]}") ;;
            blackarch|kali|alpine|parrot) TARGETS+=("$arg") ;;
            *) die "unknown argument '$arg' (expected: all|blackarch|kali|alpine|parrot|--yes|--pc)" ;;
        esac
    done
    [ "${#TARGETS[@]}" -gt 0 ] || TARGETS=("${IMAGES[@]}")
}

confirm_erase() {
    local prompt=$1
    [ "$YES" = 1 ] && return 0
    read -r -p "$prompt [type 'yes' to proceed]: " ans
    [ "$ans" = "yes" ] || die "aborted"
}

step_erase_pc() {
    say "Checking saved backups in $DEST"
    local found=()
    for c in "${TARGETS[@]}"; do
        for f in "$DEST/$c.img.zst" "$DEST/$c.img.size"; do
            [ -e "$f" ] && found+=("$f")
        done
    done
    [ "${#found[@]}" -gt 0 ] || { echo "Nothing to erase in $DEST for: ${TARGETS[*]}"; return 0; }
    ls -lh "${found[@]}"
    confirm_erase "Delete these ${#found[@]} backup file(s) from $DEST?"
    rm -fv "${found[@]}"
    echo "Erased saved backup(s) for: ${TARGETS[*]}"
}

step_erase_phone() {
    need_adb_root no_zstd
    say "Checking chroot images on phone (/data/local/chroots)"
    local found=()
    for c in "${TARGETS[@]}"; do
        if [ "$(sh_root "[ -e /data/local/chroots/$c.img ] && echo y")" = y ]; then
            found+=("$c")
            local disk logical
            disk=$(sh_root "du -h /data/local/chroots/$c.img | cut -f1")
            logical=$(sh_root "stat -c %s /data/local/chroots/$c.img")
            echo "  $c: $disk on disk (logical $(numfmt --to=iec "$logical" 2>/dev/null || echo "$logical"))"
        else
            echo "  $c: not present on phone"
        fi
    done
    [ "${#found[@]}" -gt 0 ] || { echo "Nothing to erase on phone for: ${TARGETS[*]}"; return 0; }
    confirm_erase "Unmount and DELETE on-phone chroot image(s): ${found[*]}?"
    run_root 'am force-stop org.froggerpro.ryuheart' >/dev/null 2>&1 || true
    for c in "${found[@]}"; do
        say "Unmounting & deleting $c.img on phone"
        run_root "/system_ext/bin/ba-umount --force $c >/dev/null 2>&1 || true"
        local mp; mp=$(mountpoint_of "$c")
        if [ -n "$mp" ]; then
            run_root "umount -l '$mp' 2>/dev/null || true"
        fi
        run_root "for lp in \$(losetup -a 2>/dev/null | grep -F '/data/local/chroots/$c.img' | cut -d: -f1); do losetup -d \"\$lp\" 2>/dev/null || true; done"
        run_root "rm -f /data/local/chroots/$c.img $TMP/$c.img.zst && sync"
        echo "  $c: erased"
    done
    echo "Done. Free space on /data: $(sh_root "df -h /data | tail -n1 | awk '{print \$4 \" free / \" \$2 \" total\"}'")"
}

case "${1:-}" in
    save) shift; parse_targets "$@"; step_save ;;
    verify) shift; parse_targets "$@"; step_verify ;;
    restore) shift; parse_targets "$@"; step_restore ;;
    erase)
        shift
        parse_targets "$@"
        if [ "$PC_MODE" = 1 ]; then step_erase_pc; else step_erase_phone; fi
        ;;
    erase-phone)
        shift
        parse_targets "$@"
        step_erase_phone
        ;;
    erase-pc)
        shift
        parse_targets "$@"
        step_erase_pc
        ;;
    *) sed -n '2,15p' "$0"; exit 2 ;;
esac
