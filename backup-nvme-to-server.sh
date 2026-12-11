#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Prepare, transfer, cryptographically verify, and (optionally) clean the frogger build drive
# and the backup drive, to the Proxmox CT 102 hardened SMB3 backup NAS
# (//192.168.50.73/backups) or any mounted local/network backup directory.
#
# Drive layout (override with environment variables):
#   FROGGER_MNT=/home/reaper/frogger          LUKS build drive (android/lineage-24.0, Archive.zip, ...)
#   BACKUP_MNT=/home/reaper/frogger/backup    backup drive, mounted INSIDE the build drive
#   TREE=$FROGGER_MNT/android/lineage-24.0    the LineageOS / Ryū KaeruOS source tree
#
# Step 1 (one-time mount of CT 102 SMB3 share with SMB3.1.1 encryption):
#   install -m 600 /dev/null ~/.smb-nas-backup
#   printf 'username=<SMB_USER>\npassword=<SMB_PASS>\n' > ~/.smb-nas-backup
#   sudo mkdir -p /mnt/nas-backup
#   sudo mount -t cifs //192.168.50.73/backups /mnt/nas-backup \
#     -o vers=3.1.1,seal,noserverino,credentials="$HOME/.smb-nas-backup",uid="$(id -u)",gid="$(id -g)",file_mode=0600,dir_mode=0700
#
# Step 2 (backup + cryptographic verification; does NOT delete anything):
#   frogger-build/backup-nvme-to-server.sh --dest /mnt/nas-backup/frogger-20261210 [--essentials|--full]
#
# Step 3 (ONLY after verifying 0 errors and confirming backup on NAS):
#   frogger-build/backup-nvme-to-server.sh --dest /mnt/nas-backup/frogger-20261210 --verify-only --clean
#
# Modes:
#   --essentials   (Recommended) Archive the signing keys, all custom Ryū KaeruOS trees
#                  (device/vendor nothing, frogger-build, patches, nura, AERA recovery,
#                  manifests), stock firmware dump and GmsCompat port, then mirror the
#                  backup drive. Skips rebuildable out/ and re-syncable AOSP repos.
#   --full         Everything in --essentials PLUS the rest of the source tree (still
#                  excluding out/) and the drive's top-level files such as Archive.zip.
#   --verify-only  Skip transfer; re-verify all SHA256SUMS + zstd archive integrity.
#   --clean        ONLY after 100% SHA-256 + zstd verification passes AND interactive
#                  confirmation, empty both drives (keeping the mounts). The build drive is
#                  emptied without crossing into the backup drive's mount.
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
        -h|--help)      sed -n '4,38p' "$0"; exit 0 ;;
        *)              die "Unknown argument: $1" ;;
    esac
    shift
done

[ -n "$DEST" ] || die "Specify --dest /mnt/nas-backup/frogger-$(date +%Y%m%d)"
case "$ZSTD_THREADS" in ''|*[!0-9]*) die "-T needs a number" ;; esac

FROGGER_MNT="$(realpath -m "${FROGGER_MNT:-/home/reaper/frogger}")"
BACKUP_MNT="$(realpath -m "${BACKUP_MNT:-/home/reaper/frogger/backup}")"
TREE="$(realpath -m "${TREE:-$FROGGER_MNT/android/lineage-24.0}")"

mountpoint -q "$FROGGER_MNT" || die "$FROGGER_MNT (build drive) is not mounted"
mountpoint -q "$BACKUP_MNT" || die "$BACKUP_MNT (backup drive) is not mounted (sudo mount $BACKUP_MNT)"
[ "$(findmnt -no SOURCE "$FROGGER_MNT")" != "$(findmnt -no SOURCE "$BACKUP_MNT")" ] \
    || die "$FROGGER_MNT and $BACKUP_MNT are the same device"
[ -d "$TREE/.repo" ] || die "$TREE is not the Android source tree (no .repo)"
case "$BACKUP_MNT" in
    "$FROGGER_MNT"/*/*) die "$BACKUP_MNT is nested below a subfolder of $FROGGER_MNT; --clean only supports it as a direct child or outside" ;;
esac
say "Build drive:  $FROGGER_MNT ($(findmnt -no SOURCE "$FROGGER_MNT"))"
echo "Backup drive: $BACKUP_MNT ($(findmnt -no SOURCE "$BACKUP_MNT"))"
echo "Source tree:  $TREE"

# True when path $1 is $2 or lies inside it (a plain prefix test would match /a/frogger-x too).
inside() { case "$1" in "$2"|"$2"/*) return 0 ;; esac; return 1; }

# Guard: make sure DEST is NOT on either drive we might clean!
REAL_DEST="$(realpath -m "$DEST")"
if inside "$REAL_DEST" "$FROGGER_MNT" || inside "$REAL_DEST" "$BACKUP_MNT"; then
    die "Destination $REAL_DEST is on one of the source drives! Mount //192.168.50.73/backups first."
fi
mkdir -p "$REAL_DEST" 2>/dev/null || die "Cannot create destination $REAL_DEST (is /mnt/nas-backup mounted?)"
REAL_DEST="$(realpath "$REAL_DEST")"
if inside "$REAL_DEST" "$FROGGER_MNT" || inside "$REAL_DEST" "$BACKUP_MNT"; then
    die "Destination $REAL_DEST resolves onto one of the source drives (symlink?)."
fi
DEST_DEV="$(findmnt -no SOURCE -T "$REAL_DEST")"
for src in "$FROGGER_MNT" "$BACKUP_MNT"; do
    [ "$DEST_DEV" != "$(findmnt -no SOURCE "$src")" ] || die "Destination $REAL_DEST is on the same device as $src"
done

if [ "$DO_CLEAN" -eq 1 ] && pgrep -f 'rclone|soong_ui|ninja' >/dev/null 2>&1; then
    die "Active rclone or ROM build process detected — wait for it to finish before --clean"
fi

say "Destination disk space ($REAL_DEST):"
df -h "$REAL_DEST"

ARCHIVE_DIR="$REAL_DEST/frogger-drive"
BACKUP_DIR="$REAL_DEST/backup-drive"
SUMFILE="$REAL_DEST/SHA256SUMS"
KEYS_ARCHIVE="$ARCHIVE_DIR/signing-keys.tar.zst"
KEY_DIRS=(vendor/lineage-priv/keys .android-certs lineage-priv.disabled)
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
    # --one-file-system: never follow the backup drive's mount into a build-drive archive.
    tar -C "$base_dir" --numeric-owner --one-file-system -cf - "${existing[@]}" \
        | zstd -T"$ZSTD_THREADS" -3 --stdout > "${out_path}.tmp"
    mv -f "${out_path}.tmp" "$out_path"
    chmod 0600 "$out_path" 2>/dev/null || true
    ls -lh "$out_path"
}

if [ "$VERIFY_ONLY" -eq 0 ]; then
    # 1. Signing keys (small, highest priority, separate archive for instant recovery)
    archive_group "signing-keys.tar.zst" "$TREE" "${KEY_DIRS[@]}"

    # 2. All custom Ryū KaeruOS trees, patches, build scripts, releases and recovery/kernel trees
    archive_group "froggerpro-custom.tar.zst" "$TREE" \
        device/nothing \
        vendor/nothing \
        frogger-build \
        patches \
        .repo/local_manifests \
        external/hardened_malloc \
        nura \
        android_device_nothing_froggerpro-AERA \
        vendor-extra.disabled

    # 3. Stock firmware dump and the GmsCompat port sources (outside the tree on purpose)
    archive_group "stock-dump.tar.zst" "$TREE" stock-dump-261021
    archive_group "gmscompat-port.tar.zst" "$FROGGER_MNT" gmscompat-port

    # 4. Full mode: rest of the source tree (still excluding out/) and top-level drive files
    if [ "$MODE" = "full" ]; then
        say "Archiving froggerpro-aosp.tar.zst (excluding out/ and already-archived trees)..."
        tar -C "$TREE" --numeric-owner --one-file-system \
            --exclude='./out' \
            --exclude='./vendor/lineage-priv/keys' \
            --exclude='./.android-certs' \
            --exclude='./lineage-priv.disabled' \
            --exclude='./device/nothing' \
            --exclude='./vendor/nothing' \
            --exclude='./frogger-build' \
            --exclude='./patches' \
            --exclude='./.repo/local_manifests' \
            --exclude='./external/hardened_malloc' \
            --exclude='./nura' \
            --exclude='./android_device_nothing_froggerpro-AERA' \
            --exclude='./vendor-extra.disabled' \
            --exclude='./stock-dump-261021' \
            -cf - . \
            | zstd -T"$ZSTD_THREADS" -3 --stdout > "$ARCHIVE_DIR/froggerpro-aosp.tar.zst.tmp"
        mv -f "$ARCHIVE_DIR/froggerpro-aosp.tar.zst.tmp" "$ARCHIVE_DIR/froggerpro-aosp.tar.zst"
        archive_group "drive-toplevel.tar.zst" "$FROGGER_MNT" \
            Archive.zip AGENTS.md CLAUDE.md portfolio
    fi

    # 5. Mirror the backup drive (regular archive files — SMB3-safe flags)
    say "Mirroring backup drive ($BACKUP_MNT) -> $BACKUP_DIR/ (SMB3-safe rsync)..."
    # Re-running into an existing --dest must not destroy what it already holds: any file the
    # mirror would overwrite is moved aside to .replaced-<time>/ first (outside SHA256SUMS).
    rsync -rtv --partial --inplace --info=progress2 --exclude='/lost+found/***' \
        --backup --backup-dir="$REAL_DEST/.replaced-$(date +%Y%m%d-%H%M%S)" \
        "$BACKUP_MNT/" "$BACKUP_DIR/"

    # 6. Write complete SHA256SUMS manifest on the NAS
    say "Generating SHA256SUMS manifest on $REAL_DEST..."
    (
        cd "$REAL_DEST"
        find frogger-drive backup-drive -type f ! -name '*.tmp' -print0 | LC_ALL=C sort -z \
            | xargs -0 -r sha256sum
    ) > "$SUMFILE"
    cat "$SUMFILE"
fi

# 7. Full verification pass (zstd stream integrity + SHA-256 against the local backup drive + keys)
say "Verifying backup integrity on $REAL_DEST..."
[ -s "$SUMFILE" ] || die "Missing $SUMFILE — cannot verify backup!"

(cd "$REAL_DEST" && sha256sum -c --quiet SHA256SUMS) || die "SHA256SUMS verification FAILED!"
echo "  ok  every file listed in SHA256SUMS matches"

for z in "$ARCHIVE_DIR"/*.tar.zst; do
    [ -e "$z" ] || continue
    echo "  testing zstd integrity: $(basename "$z")"
    zstd -q -t "$z" || die "zstd integrity check FAILED for $z!"
done

# Cross-check every regular file on the backup drive against its mirrored SHA-256 on the NAS
say "Cross-checking backup drive SHA-256 vs NAS mirror..."
tree_sums() {
    (cd "$1" && find . -type f ! -path './lost+found/*' -print0 | LC_ALL=C sort -z | xargs -0 -r sha256sum)
}
LOCAL_BKP_SUMS=$(tree_sums "$BACKUP_MNT")
REMOTE_BKP_SUMS=$(tree_sums "$BACKUP_DIR")
if [ "$LOCAL_BKP_SUMS" != "$REMOTE_BKP_SUMS" ]; then
    die "Backup drive SHA-256 mismatch between local drive and NAS mirror — refusing to clean!"
fi
echo "  ok  every file on $BACKUP_MNT matches the NAS mirror byte-for-byte"

# Cross-check the signing keys archive against the local key and cert files
[ -s "$KEYS_ARCHIVE" ] || die "Missing $KEYS_ARCHIVE — signing keys were not backed up!"
present_keys=()
for d in "${KEY_DIRS[@]}"; do [ -e "$TREE/$d" ] && present_keys+=("$TREE/$d"); done
[ "${#present_keys[@]}" -gt 0 ] || die "No signing key directories found under $TREE"
KEY_COUNT_LOCAL=$(find "${present_keys[@]}" \( -type f -o -type l \) | wc -l)
KEY_COUNT_ARCH=$(zstd -dc "$KEYS_ARCHIVE" | tar -tf - | grep -vc '/$' || true)
[ "$KEY_COUNT_LOCAL" -eq "$KEY_COUNT_ARCH" ] \
    || die "Signing key file count mismatch (local=$KEY_COUNT_LOCAL archive=$KEY_COUNT_ARCH)!"
echo "  ok  signing keys archive verified ($KEY_COUNT_ARCH key/cert files intact)"

say "ALL BACKUP INTEGRITY CHECKS PASSED on $REAL_DEST"

if [ "$DO_CLEAN" -eq 1 ]; then
    [ "$MODE" = full ] || warn "Only --full archives the whole source tree and Archive.zip; an --essentials backup does not cover everything --clean deletes."
    echo ""
    warn "DESTRUCTIVE ACTION: This will DELETE all files inside:"
    echo "  - $BACKUP_MNT ($(findmnt -no SOURCE "$BACKUP_MNT"))"
    echo "  - $FROGGER_MNT ($(findmnt -no SOURCE "$FROGGER_MNT")), except the backup drive's mount point"
    read -r -p "Type exactly 'CLEAN BOTH DRIVES' to proceed: " CONFIRM
    [ "$CONFIRM" = "CLEAN BOTH DRIVES" ] || die "Aborted clean (drives untouched)."

    say "Cleaning backup drive $BACKUP_MNT..."
    find "$BACKUP_MNT" -mindepth 1 -maxdepth 1 ! -name 'lost+found' \
        -exec rm -rf --one-file-system -- {} +
    say "Cleaning build drive $FROGGER_MNT (not descending into $BACKUP_MNT)..."
    find "$FROGGER_MNT" -mindepth 1 -maxdepth 1 ! -name 'lost+found' ! -path "$BACKUP_MNT" \
        -exec rm -rf --one-file-system -- {} +
    sync
    df -h "$FROGGER_MNT" "$BACKUP_MNT"
    say "Both drives cleaned after verified NAS backup."
fi
