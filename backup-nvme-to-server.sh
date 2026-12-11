#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Prepare, transfer, cryptographically verify, and (optionally) clean
# /dev/nvme1n1 (/mnt/frogger) and /dev/nvme2n1p1 (/mnt/backup) to the
# Proxmox CT 102 hardened SMB3 backup NAS (//192.168.50.73/backups)
# or any mounted local/network backup directory.
#
# Step 1 (one-time mount of CT 102 SMB3 share with SMB3.1.1 encryption):
#   install -m 600 /dev/null ~/.smb-nas-backup
#   printf 'username=<SMB_USER>\npassword=<SMB_PASS>\n' > ~/.smb-nas-backup
#   sudo mkdir -p /mnt/nas-backup
#   sudo mount -t cifs //192.168.50.73/backups /mnt/nas-backup \
#     -o vers=3.1.1,seal,noserverino,credentials="$HOME/.smb-nas-backup",uid="$(id -u)",gid="$(id -g)",file_mode=0600,dir_mode=0700
#
# Step 2 (backup + cryptographic verification; does NOT delete anything):
#   frogger-build/backup-nvme-to-server.sh --dest /mnt/nas-backup/frogger-20261202 [--essentials|--full]
#
# Step 3 (ONLY after verifying 0 errors and confirming backup on NAS):
#   frogger-build/backup-nvme-to-server.sh --dest /mnt/nas-backup/frogger-20261202 --verify-only --clean
#
# Modes:
#   --essentials   (Recommended) Archive all irreplaceable keys, custom FroggerPro
#                  trees/releases, stock firmware/tools from /dev/nvme1n1 (~61 GB
#                  uncompressed) + mirror all of /dev/nvme2n1p1 (139 GB).
#                  Skips rebuildable out/ (159 GB) and re-syncable AOSP/AERA repos.
#   --full         Everything in --essentials PLUS full /mnt/frogger LineageOS and
#                  AERA source trees (still excluding rebuildable out/ and .Trash-1000).
#   --verify-only  Skip transfer; re-verify all SHA256SUMS + zstd archive integrity.
#   --clean        ONLY after 100% SHA-256 + zstd verification passes AND interactive
#                  confirmation, empty /mnt/frogger and /mnt/backup (keeping mounts).
#   -T <N>         zstd compression threads (default: 8).
set -euo pipefail

DEST=""
MODE="essentials"
VERIFY_ONLY=0
DO_CLEAN=0
ZSTD_THREADS=8

die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
say()  { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }

while [ $# -gt 0 ]; do
    case "$1" in
        --dest)         shift; [ $# -gt 0 ] || die "--dest requires a directory path"; DEST="${1%/}" ;;
        --essentials)   MODE="essentials" ;;
        --full)         MODE="full" ;;
        --verify-only)  VERIFY_ONLY=1 ;;
        --clean)        DO_CLEAN=1 ;;
        -T)             shift; [ $# -gt 0 ] || die "-T requires thread count"; ZSTD_THREADS="$1" ;;
        -h|--help)      sed -n '4,33p' "$0"; exit 0 ;;
        *)              die "Unknown argument: $1" ;;
    esac
    shift
done

[ -n "$DEST" ] || die "Specify --dest /mnt/nas-backup/frogger-$(date +%Y%m%d)"

NVME1_MNT="/mnt/frogger"
NVME2_MNT="/mnt/backup"

mountpoint -q "$NVME1_MNT" || die "$NVME1_MNT (/dev/nvme1n1) is not mounted"
mountpoint -q "$NVME2_MNT" || die "$NVME2_MNT (/dev/nvme2n1p1) is not mounted"

# Guard: make sure DEST is NOT inside either drive we might clean!
mkdir -p "$DEST" 2>/dev/null || die "Cannot create destination $DEST (is /mnt/nas-backup mounted?)"
REAL_DEST="$(realpath "$DEST")"
case "$REAL_DEST" in
    "$NVME1_MNT"*|"$NVME2_MNT"*)
        die "Destination $REAL_DEST is inside one of the source NVMe drives! Mount //192.168.50.73/backups first."
        ;;
esac

if [ "$DO_CLEAN" -eq 1 ] && pgrep -f 'rclone|soong_ui|ninja' >/dev/null 2>&1; then
    die "Active rclone or ROM build process detected — wait for it to finish before --clean"
fi

say "Destination disk space ($REAL_DEST):"
df -h "$REAL_DEST"

ARCHIVE_DIR="$REAL_DEST/nvme1n1-frogger"
BACKUP_DIR="$REAL_DEST/nvme2n1p1-backup"
SUMFILE="$REAL_DEST/SHA256SUMS"
mkdir -p "$ARCHIVE_DIR" "$BACKUP_DIR"

archive_group() {
    local out_name="$1"
    local base_dir="$2"
    shift 2
    local out_path="$ARCHIVE_DIR/$out_name"
    local existing=()
    local p
    for p in "$@"; do
        if [ -e "$base_dir/$p" ]; then
            existing+=("$p")
        else
            warn "Skipping absent path: $base_dir/$p"
        fi
    done
    [ "${#existing[@]}" -gt 0 ] || { warn "No paths present for $out_name"; return 0; }
    say "Archiving $out_name (zstd -T$ZSTD_THREADS -3)..."
    tar -C "$base_dir" --numeric-owner -cf - "${existing[@]}" \
        | zstd -T"$ZSTD_THREADS" -3 --stdout > "${out_path}.tmp"
    mv -f "${out_path}.tmp" "$out_path"
    chmod 0600 "$out_path" 2>/dev/null || true
    ls -lh "$out_path"
}

if [ "$VERIFY_ONLY" -eq 0 ]; then
    # 1. Signing keys (small, highest priority, separate archive for instant recovery)
    archive_group "nvme1n1-signing-keys.tar.zst" "$NVME1_MNT/FroggerPro" \
        vendor/lineage-priv/keys \
        .android-certs \
        lineage-priv.disabled

    # 2. All custom FroggerPro trees, patches, build scripts, releases, and site
    archive_group "nvme1n1-froggerpro-custom.tar.zst" "$NVME1_MNT/FroggerPro" \
        device/nothing \
        vendor/nothing \
        frogger-build \
        patches \
        .repo/local_manifests \
        external/hardened_malloc \
        prebuilts/privacy \
        FROGGERPRO_BUILD_ROADMAP.md

    # 3. Stock firmware, flash tools, skeleton AERA, termux-x11, mtkclient, ndk
    archive_group "nvme1n1-stock-and-tools.tar.zst" "$NVME1_MNT" \
        stock-super-C5.0-261021-a.img \
        stock-extract-C5.0-261021 \
        nothing-flashtool \
        aera-16.0.skeleton-20261121 \
        termux-x11-frogger \
        mtkclient \
        ndk-dl

    # 4. Optional full mode: include AERA 16.0 & remaining LineageOS AOSP checkout (still excluding out/)
    if [ "$MODE" = "full" ]; then
        if [ -d "$NVME1_MNT/aera-16.0" ]; then
            say "Archiving nvme1n1-aera-16.0.tar.zst (excluding out/)..."
            tar -C "$NVME1_MNT" --numeric-owner --exclude='aera-16.0/out' -cf - aera-16.0 \
                | zstd -T"$ZSTD_THREADS" -3 --stdout > "$ARCHIVE_DIR/nvme1n1-aera-16.0.tar.zst.tmp"
            mv -f "$ARCHIVE_DIR/nvme1n1-aera-16.0.tar.zst.tmp" "$ARCHIVE_DIR/nvme1n1-aera-16.0.tar.zst"
        fi
        say "Archiving nvme1n1-froggerpro-aosp.tar.zst (excluding out/ and already-archived custom trees)..."
        tar -C "$NVME1_MNT/FroggerPro" --numeric-owner \
            --exclude='./out' \
            --exclude='./vendor/lineage-priv/keys' \
            --exclude='./.android-certs' \
            --exclude='./device/nothing' \
            --exclude='./vendor/nothing' \
            --exclude='./frogger-build' \
            --exclude='./patches' \
            --exclude='./.repo/local_manifests' \
            --exclude='./external/hardened_malloc' \
            --exclude='./prebuilts/privacy' \
            -cf - . \
            | zstd -T"$ZSTD_THREADS" -3 --stdout > "$ARCHIVE_DIR/nvme1n1-froggerpro-aosp.tar.zst.tmp"
        mv -f "$ARCHIVE_DIR/nvme1n1-froggerpro-aosp.tar.zst.tmp" "$ARCHIVE_DIR/nvme1n1-froggerpro-aosp.tar.zst"
    fi

    # 5. Mirror /dev/nvme2n1p1 (/mnt/backup, 139 GB of regular archive files — SMB3-safe flags)
    say "Mirroring /dev/nvme2n1p1 ($NVME2_MNT) -> $BACKUP_DIR/ (SMB3-safe rsync)..."
    # Re-running into an existing --dest must not destroy what it already holds: any file the
    # mirror would overwrite is moved aside to .replaced-<time>/ first (outside SHA256SUMS).
    rsync -rtv --partial --inplace --info=progress2 --exclude='/lost+found/***' \
        --backup --backup-dir="$REAL_DEST/.replaced-$(date +%Y%m%d-%H%M%S)" \
        "$NVME2_MNT/" "$BACKUP_DIR/"

    # 6. Write complete SHA256SUMS manifest on the NAS
    say "Generating SHA256SUMS manifest on $REAL_DEST..."
    (
        cd "$REAL_DEST"
        find nvme1n1-frogger nvme2n1p1-backup -type f ! -name '*.tmp' | LC_ALL=C sort \
            | xargs -d '\n' sha256sum
    ) > "$SUMFILE"
    cat "$SUMFILE"
fi

# 7. Full verification pass (zstd stream integrity + SHA-256 against local /mnt/backup + keys)
say "Verifying backup integrity on $REAL_DEST..."
[ -s "$SUMFILE" ] || die "Missing $SUMFILE — cannot verify backup!"

(cd "$REAL_DEST" && sha256sum -c SHA256SUMS) || die "SHA256SUMS verification FAILED!"

for z in "$ARCHIVE_DIR"/*.tar.zst; do
    [ -e "$z" ] || continue
    echo "  testing zstd integrity: $(basename "$z")"
    zstd -t "$z" || die "zstd integrity check FAILED for $z!"
done

# Cross-check every regular file in /mnt/backup against its mirrored SHA-256 on the NAS
say "Cross-checking /mnt/backup local SHA-256 vs NAS mirror..."
LOCAL_BKP_SUMS=$( (cd "$NVME2_MNT" && find . -type f ! -path './lost+found/*' | sed 's|^\./||' | LC_ALL=C sort | xargs -d '\n' sha256sum) )
REMOTE_BKP_SUMS=$( (cd "$BACKUP_DIR" && find . -type f ! -path './lost+found/*' | sed 's|^\./||' | LC_ALL=C sort | xargs -d '\n' sha256sum) )
if [ "$LOCAL_BKP_SUMS" != "$REMOTE_BKP_SUMS" ]; then
    die "/mnt/backup SHA-256 mismatch between local drive and NAS mirror — refusing to clean!"
fi
echo "  ok  every file on /mnt/backup matches NAS mirror byte-for-byte"

# Cross-check signing keys archive contents match local keys + symlinks count
# The optional path below is unquoted on purpose: when absent it must vanish, not become "".
# shellcheck disable=SC2046
KEY_COUNT_LOCAL=$(find "$NVME1_MNT/FroggerPro/vendor/lineage-priv/keys" "$NVME1_MNT/FroggerPro/.android-certs" \
    $([ -d "$NVME1_MNT/FroggerPro/lineage-priv.disabled" ] && echo "$NVME1_MNT/FroggerPro/lineage-priv.disabled") \
    \( -type f -o -type l \) | wc -l)
KEY_COUNT_ARCH=$(zstd -dc "$ARCHIVE_DIR/nvme1n1-signing-keys.tar.zst" | tar -tf - | grep -vc '/$')
[ "$KEY_COUNT_LOCAL" -eq "$KEY_COUNT_ARCH" ] \
    || die "Signing key file count mismatch (local=$KEY_COUNT_LOCAL archive=$KEY_COUNT_ARCH)!"
echo "  ok  signing keys archive verified ($KEY_COUNT_ARCH key/cert files intact)"

say "ALL BACKUP INTEGRITY CHECKS PASSED on $REAL_DEST"

if [ "$DO_CLEAN" -eq 1 ]; then
    echo ""
    warn "DESTRUCTIVE ACTION: This will DELETE all files inside:"
    echo "  - $NVME1_MNT (/dev/nvme1n1)"
    echo "  - $NVME2_MNT (/dev/nvme2n1p1)"
    read -r -p "Type exactly 'CLEAN BOTH DRIVES' to proceed: " CONFIRM
    [ "$CONFIRM" = "CLEAN BOTH DRIVES" ] || die "Aborted clean (drives untouched)."

    say "Cleaning $NVME2_MNT (/dev/nvme2n1p1)..."
    find "$NVME2_MNT" -mindepth 1 -maxdepth 1 ! -name 'lost+found' -exec rm -rf -- {} +
    say "Cleaning $NVME1_MNT (/dev/nvme1n1)..."
    find "$NVME1_MNT" -mindepth 1 -maxdepth 1 ! -name 'lost+found' -exec rm -rf -- {} +
    sync
    df -h "$NVME1_MNT" "$NVME2_MNT"
    say "Both drives cleaned after verified NAS backup."
fi
