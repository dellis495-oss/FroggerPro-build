#!/bin/sh
# NOT RUN. Writes the pre-built 45 GiB GPT (userdata shrunk, new sda14 "ryu_linux")
# from backups/ryu-45g-20261217-003383663003343/work/{primary.new,secondary.new}.
#
# Run ON THE PHONE as root, from a context where userdata is NOT mounted
# (NetHunter Pro on slot b, or a recovery shell). Usage:
#   sh repartition.sh /path/to/primary.new /path/to/secondary.new /path/to/primary.gpt /path/to/secondary.gpt --yes
# primary.gpt/secondary.gpt are the backup of the CURRENT table; the script refuses to
# write unless the live disk matches them byte-for-byte.
set -eu
NEWP=$1 NEWS=$2 OLDP=$3 OLDS=$4
[ "${5:-}" = "--yes" ] || { echo "refusing: pass --yes"; exit 1; }
DISK=/dev/block/sda
[ -b "$DISK" ] || DISK=/dev/sda
B=4096
LBAS=61390848                     # sda size in 4K sectors (verified 2026-12-17)

# 1. userdata must not be mounted / mapped
if grep -qE '(sda13|/dev/block/dm-.* /data |userdata)' /proc/mounts; then
    echo "refusing: userdata is mounted"; exit 1; fi
[ "$(blockdev --getsz "$DISK")" -eq $((LBAS * 8)) ] || { echo "refusing: disk size differs"; exit 1; }

# 2. live table must equal the dumped backup exactly
T=$(mktemp -d)
dd if="$DISK" of="$T/p" bs=$B count=6 2>/dev/null
dd if="$DISK" of="$T/s" bs=$B skip=$((LBAS - 5)) count=5 2>/dev/null
cmp -s "$T/p" "$OLDP" || { echo "refusing: live primary GPT != backup"; exit 1; }
cmp -s "$T/s" "$OLDS" || { echo "refusing: live backup GPT != backup"; exit 1; }
[ "$(wc -c < "$NEWP")" -eq $((6 * B)) ] && [ "$(wc -c < "$NEWS")" -eq $((5 * B)) ] || { echo "refusing: new GPT sizes wrong"; exit 1; }

# 3. write: backup header first, then primary
dd if="$NEWS" of="$DISK" bs=$B seek=$((LBAS - 5)) conv=fsync 2>/dev/null
dd if="$NEWP" of="$DISK" bs=$B conv=fsync 2>/dev/null
sync
blockdev --rereadpt "$DISK" 2>/dev/null || echo "note: reboot needed to see sda14"

# 4. verify
if command -v sgdisk >/dev/null; then sgdisk -v "$DISK"; sgdisk -p "$DISK"; fi
echo "done. Expect sda13 userdata 2515528-49594111, sda14 ryu_linux 49594112-61390591"
