#!/bin/sh
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# NOT RUN. Grows sda14 ryu_linux from 45 to 55 GiB by shrinking sda13 userdata 10 GiB.
# Writes the tables make-gpt.py built (primary.55g, secondary.55g).
#
# DESTROYS: all of userdata (Android data on slot a; fastboot -w afterwards) and the
# current Linux on ryu_linux (its start moves; reflash slot b afterwards).
#
# Run ON THE PHONE as root from a recovery shell, where neither userdata nor ryu_linux
# is mounted. NOT from slot b: its root filesystem lives on ryu_linux. Usage:
#   sh repartition-55g.sh primary.55g secondary.55g primary.45g secondary.45g --yes
# primary.45g/secondary.45g are a dump of the CURRENT table; the script refuses to
# write unless the live disk matches them byte-for-byte.
set -eu
NEWP=$1 NEWS=$2 OLDP=$3 OLDS=$4
[ "${5:-}" = "--yes" ] || { echo "refusing: pass --yes"; exit 1; }
DISK=${SDA_DISK:-/dev/block/sda}   # SDA_DISK: offline tests only
[ -n "${SDA_DISK:-}" ] || [ -b "$DISK" ] || DISK=/dev/sda
B=4096
LBAS=61390848                     # sda size in 4K sectors (verified 2026-12-17)

# 1. neither userdata nor ryu_linux may be in use
if grep -qE '(sda13|sda14|/dev/block/dm-.* /data |userdata|ryu_linux)' "${SDA_MOUNTS:-/proc/mounts}"; then
    echo "refusing: userdata or ryu_linux is mounted"; exit 1; fi
H=${SDA_HOLDERS:-/sys/block/sda/sda14/holders}   # SDA_MOUNTS/SDA_HOLDERS: offline tests only
if [ -d "$H" ] && [ -n "$(ls "$H")" ]; then
    echo "refusing: ryu_linux is in use (loop or dm device)"; exit 1; fi
[ "$(blockdev --getsz "$DISK")" -eq $((LBAS * 8)) ] || { echo "refusing: disk size differs"; exit 1; }

# 2. live table must equal the 45 GiB dump exactly; new tables must be the right size
T=$(mktemp -d)
dd if="$DISK" of="$T/p" bs=$B count=6 2>/dev/null
dd if="$DISK" of="$T/s" bs=$B skip=$((LBAS - 5)) count=5 2>/dev/null
cmp -s "$T/p" "$OLDP" || { echo "refusing: live primary GPT != 45 GiB dump"; exit 1; }
cmp -s "$T/s" "$OLDS" || { echo "refusing: live backup GPT != 45 GiB dump"; exit 1; }
[ "$(wc -c < "$NEWP")" -eq $((6 * B)) ] && [ "$(wc -c < "$NEWS")" -eq $((5 * B)) ] || { echo "refusing: new GPT sizes wrong"; exit 1; }
# Only the protective MBR block and nothing else may be shared unchanged; check it is.
cmp -s -n $B "$NEWP" "$OLDP" || { echo "refusing: new protective MBR differs"; exit 1; }

# 3. write: backup header first, then primary
dd if="$NEWS" of="$DISK" bs=$B seek=$((LBAS - 5)) conv=notrunc,fsync 2>/dev/null
dd if="$NEWP" of="$DISK" bs=$B conv=notrunc,fsync 2>/dev/null
sync

# 4. read back
dd if="$DISK" of="$T/p2" bs=$B count=6 2>/dev/null
dd if="$DISK" of="$T/s2" bs=$B skip=$((LBAS - 5)) count=5 2>/dev/null
cmp -s "$T/p2" "$NEWP" && cmp -s "$T/s2" "$NEWS" || { echo "WRITE MISMATCH: restore with this script, swapping new and old"; exit 1; }
blockdev --rereadpt "$DISK" 2>/dev/null || echo "note: reboot needed to see the new sizes"
if command -v sgdisk >/dev/null; then sgdisk -v "$DISK"; fi
echo "done. Expect sda13 userdata 2515528-46972671, sda14 ryu_linux 46972672-61390591"
echo "next: reboot bootloader, fastboot -w, then flash-dualboot-clean.sh --nethunter (55 GiB bundle)"
