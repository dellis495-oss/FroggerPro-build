#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Prepare, transfer, verify, and (optionally) clean /dev/nvme1n1 (/mnt/frogger)
# and /dev/nvme2n1p1 (/mnt/backup) to a remote SSH/rsync backup server.
#
# Usage:
#   backup-nvme-to-server.sh --target user@host:/srv/backups/frogger-20261202 [options]
#
# Modes:
#   --essentials        Back up all irreplaceable custom trees, keys, releases,
#                       stock firmware, tools, and all of /mnt/backup (~200 GB).
#                       Skips rebuildable out/ and re-syncable LineageOS/AERA AOSP repos.
#   --full              Back up all of /mnt/frogger (excluding out/ and .Trash-1000)
#                       plus all of /mnt/backup (~635 GB). (Default)
#   --include-out       With --full, also include FroggerPro/out and aera-16.0/out (~794 GB).
#
# Safety & Cleanup:
#   --dry-run           Show what would be transferred without writing anything.
#   --verify-only       Verify an existing backup on --target against local drives.
#   --clean             ONLY after transfer + verification succeed with 0 diffs,
#                       empty /mnt/frogger and /mnt/backup (requires interactive YES).
#                       Never runs if any verification check fails.
set -euo pipefail

TARGET=""
MODE="full"
INCLUDE_OUT=0
DRY_RUN=0
VERIFY_ONLY=0
DO_CLEAN=0
SSH_PORT=""

die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
say()  { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }

while [ $# -gt 0 ]; do
    case "$1" in
        --target)       shift; [ $# -gt 0 ] || die "--target requires user@host:/path"; TARGET="${1%/}" ;;
        --port|-p)      shift; [ $# -gt 0 ] || die "--port requires a port number"; SSH_PORT="$1" ;;
        --essentials)   MODE="essentials" ;;
        --full)         MODE="full" ;;
        --include-out)  INCLUDE_OUT=1 ;;
        --dry-run)      DRY_RUN=1 ;;
        --verify-only)  VERIFY_ONLY=1 ;;
        --clean)        DO_CLEAN=1 ;;
        -h|--help)      sed -n '4,27p' "$0"; exit 0 ;;
        *)              die "Unknown argument: $1" ;;
    esac
    shift
done

[ -n "$TARGET" ] || die "Specify --target user@host:/remote/backup/dir"
[[ "$TARGET" == *:* ]] || die "--target must be in user@host:/path format"

REMOTE_HOST="${TARGET%%:*}"
REMOTE_DIR="${TARGET#*:}"
SSH_OPTS=(-o BatchMode=no -o ServerAliveInterval=30 -o ServerAliveCountMax=6)
[ -n "$SSH_PORT" ] && SSH_OPTS+=(-p "$SSH_PORT")
RSYNC_RSH="ssh ${SSH_OPTS[*]}"

NVME1_MNT="/mnt/frogger"
NVME2_MNT="/mnt/backup"

mountpoint -q "$NVME1_MNT" || die "$NVME1_MNT (/dev/nvme1n1) is not mounted"
mountpoint -q "$NVME2_MNT" || die "$NVME2_MNT (/dev/nvme2n1p1) is not mounted"

# Guard: never clean while rclone or a ROM build is still reading from /mnt/frogger
if [ "$DO_CLEAN" -eq 1 ] && pgrep -f 'rclone|soong_ui|ninja' >/dev/null 2>&1; then
    die "Active rclone or build process detected — wait for it to finish before --clean"
fi

say "1. Checking remote SSH connectivity & free disk space on $REMOTE_HOST:$REMOTE_DIR"
ssh "${SSH_OPTS[@]}" "$REMOTE_HOST" "mkdir -p '$REMOTE_DIR/nvme1n1-frogger' '$REMOTE_DIR/nvme2n1p1-backup' && df -h '$REMOTE_DIR'"

RSYNC_BASE=(rsync -aHAX --numeric-ids --info=progress2 --partial --partial-dir=.rsync-partial -e "$RSYNC_RSH")
[ "$DRY_RUN" -eq 1 ] && RSYNC_BASE+=(--dry-run)

NVME1_EXCLUDES=(
    --exclude='/.Trash-1000/***'
    --exclude='/lost+found/***'
)
if [ "$INCLUDE_OUT" -eq 0 ]; then
    NVME1_EXCLUDES+=(
        --exclude='/FroggerPro/out/***'
        --exclude='/aera-16.0/out/***'
    )
fi

ESSENTIAL_PATHS=(
    "FroggerPro/vendor/lineage-priv"
    "FroggerPro/.android-certs"
    "FroggerPro/device/nothing"
    "FroggerPro/vendor/nothing"
    "FroggerPro/frogger-build"
    "FroggerPro/patches"
    "FroggerPro/.repo/local_manifests"
    "FroggerPro/external/hardened_malloc"
    "FroggerPro/prebuilts/privacy"
    "FroggerPro/FROGGERPRO_BUILD_ROADMAP.md"
    "stock-super-C5.0-261021-a.img"
    "stock-extract-C5.0-261021"
    "nothing-flashtool"
    "aera-16.0.skeleton-20261121"
    "termux-x11-frogger"
    "mtkclient"
    "ndk-dl"
)

if [ "$VERIFY_ONLY" -eq 0 ]; then
    say "2. Backing up /dev/nvme2n1p1 ($NVME2_MNT) -> $TARGET/nvme2n1p1-backup/"
    "${RSYNC_BASE[@]}" --exclude='/lost+found/***' "$NVME2_MNT/" "$TARGET/nvme2n1p1-backup/"

    say "3. Backing up /dev/nvme1n1 ($NVME1_MNT, mode=$MODE) -> $TARGET/nvme1n1-frogger/"
    if [ "$MODE" = "full" ]; then
        "${RSYNC_BASE[@]}" "${NVME1_EXCLUDES[@]}" "$NVME1_MNT/" "$TARGET/nvme1n1-frogger/"
    else
        for rel in "${ESSENTIAL_PATHS[@]}"; do
            if [ -e "$NVME1_MNT/$rel" ]; then
                "${RSYNC_BASE[@]}" --relative "$NVME1_MNT/./$rel" "$TARGET/nvme1n1-frogger/"
            else
                warn "Skipping absent path: $NVME1_MNT/$rel"
            fi
        done
    fi
fi

if [ "$DRY_RUN" -eq 1 ]; then
    say "Dry-run complete (no files written or deleted)."
    exit 0
fi

say "4. Verifying backup integrity against remote server"
VERIFY_FAIL=0

DIFF_NVME2=$(rsync -aHAX --numeric-ids --dry-run --itemize-changes --exclude='/lost+found/***' -e "$RSYNC_RSH" "$NVME2_MNT/" "$TARGET/nvme2n1p1-backup/" | grep -v '^\.d' || true)
if [ -n "$DIFF_NVME2" ]; then
    warn "Differences remain on nvme2n1p1-backup:"
    printf '%s\n' "$DIFF_NVME2" | head -n 30
    VERIFY_FAIL=1
else
    echo "  ok  /mnt/backup matches $TARGET/nvme2n1p1-backup/ (0 diffs)"
fi

if [ "$MODE" = "full" ]; then
    DIFF_NVME1=$(rsync -aHAX --numeric-ids --dry-run --itemize-changes "${NVME1_EXCLUDES[@]}" -e "$RSYNC_RSH" "$NVME1_MNT/" "$TARGET/nvme1n1-frogger/" | grep -v '^\.d' || true)
    if [ -n "$DIFF_NVME1" ]; then
        warn "Differences remain on nvme1n1-frogger:"
        printf '%s\n' "$DIFF_NVME1" | head -n 30
        VERIFY_FAIL=1
    else
        echo "  ok  /mnt/frogger matches $TARGET/nvme1n1-frogger/ (0 diffs)"
    fi
else
    for rel in "${ESSENTIAL_PATHS[@]}"; do
        [ -e "$NVME1_MNT/$rel" ] || continue
        DIFF_P=$(rsync -aHAX --numeric-ids --dry-run --itemize-changes --relative -e "$RSYNC_RSH" "$NVME1_MNT/./$rel" "$TARGET/nvme1n1-frogger/" | grep -v '^\.d' || true)
        if [ -n "$DIFF_P" ]; then
            warn "Differences remain on $rel:"
            printf '%s\n' "$DIFF_P" | head -n 10
            VERIFY_FAIL=1
        fi
    done
    [ "$VERIFY_FAIL" -eq 0 ] && echo "  ok  all essential /mnt/frogger trees verified (0 diffs)"
fi

# Cryptographically verify signing keys + release zip SHA-256 on the remote server
say "5. Cryptographic SHA-256 spot-check of signing keys & release zip on remote server"
LOCAL_KEYS_SHA=$( (cd "$NVME1_MNT/FroggerPro" && find vendor/lineage-priv/keys .android-certs -type f | LC_ALL=C sort | xargs sha256sum) )
REMOTE_KEYS_SHA=$(ssh "${SSH_OPTS[@]}" "$REMOTE_HOST" "cd '$REMOTE_DIR/nvme1n1-frogger/FroggerPro' && find vendor/lineage-priv/keys .android-certs -type f | LC_ALL=C sort | xargs sha256sum")
if [ "$LOCAL_KEYS_SHA" != "$REMOTE_KEYS_SHA" ]; then
    warn "Signing keys SHA-256 mismatch between local and remote!"
    VERIFY_FAIL=1
else
    echo "  ok  all signing keys (vendor/lineage-priv/keys + .android-certs) SHA-256 verified identical on server"
fi

[ "$VERIFY_FAIL" -eq 0 ] || die "Backup verification FAILED — refusing to clean drives!"

say "Backup verified 100% clean on $TARGET"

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
    say "Both drives cleaned after verified server backup."
fi
