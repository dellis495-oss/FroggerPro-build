#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Compare every data block of a flashed ryu_linux image with the phone. Read-only, from Android slot a.

  verify-ryu-data.py BUNDLE [--serial SERIAL]

fastboot writes only the data parts of ryu_linux.simg and leaves the gaps alone, so gaps keep
whatever was on the flash before. The filesystem never reads them. verify-ryu-linux.sh hashes whole
64 MiB chunks, gaps included, and reports those leftovers as damage; this reads only the data.
Needs adb and root for Shell (KernelSU). Exit 1 lists the damaged ranges.
"""
import argparse
import hashlib
import mmap
import struct
import subprocess
from pathlib import Path

BLOCK = 4096
DEVICE = "/dev/block/by-name/ryu_linux"


def data_ranges(simg):
    """[(first block, blocks, sha256)] of every RAW chunk."""
    with open(simg, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
        magic, _, _, head, chead, block, _, count, _ = struct.unpack_from("<I4H4I", data)
        if magic != 0xED26FF3A or block != BLOCK:
            raise SystemExit("STOPPED: not a sparse image")
        pos, at, found = head, 0, []
        for _ in range(count):
            kind, _, blocks, total = struct.unpack_from("<2H2I", data, pos)
            if kind == 0xCAC1:
                found.append((at, blocks, hashlib.sha256(memoryview(data)[pos + chead:pos + total]).hexdigest()))
            elif kind != 0xCAC3:
                raise SystemExit("STOPPED: unexpected sparse chunk")
            pos, at = pos + total, at + blocks
    return found, at


def phone_script(ranges):
    lines = "".join(f"h {at} {blocks}\n" for at, blocks, _ in ranges)
    return ("h() { printf '%s ' $1; dd if=" + DEVICE + " bs=4096 skip=$1 count=$2 2>/dev/null | sha256sum | cut -d' ' -f1; }\n"
            f"echo size $(blockdev --getsize64 {DEVICE})\n"
            f"grep -q \"$(readlink -f {DEVICE}) \" /proc/mounts && echo mounted\n" + lines + "echo end\n")


def compare(ranges, blocks, output):
    lines = [line.split() for line in output.replace("\r", "").splitlines() if line.strip()]
    if ["end"] not in lines:
        raise SystemExit("STOPPED: the phone did not finish (root for Shell allowed?)")
    if ["mounted"] in lines or ["size", str(blocks * BLOCK)] not in lines:
        raise SystemExit("STOPPED: ryu_linux is mounted or has the wrong size")
    got = dict(line for line in lines if len(line) == 2 and line[0].isdigit())
    return [(at, n) for at, n, want in ranges if got.get(str(at)) != want]


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("bundle", type=Path)
    args.add_argument("--serial")
    args = args.parse_args()
    ranges, blocks = data_ranges(args.bundle / "ryu_linux.simg")
    adb = ["adb"] + (["-s", args.serial] if args.serial else [])
    run = subprocess.run([*adb, "shell", "su"], input=phone_script(ranges), capture_output=True, text=True)
    bad = compare(ranges, blocks, run.stdout)
    total = sum(n for _, n, _ in ranges) * BLOCK >> 20
    if bad:
        print("\n".join(f"  blocks {at}-{at + n - 1}" for at, n in bad))
        raise SystemExit(f"{len(bad)} of {len(ranges)} data ranges differ from the image.")
    print(f"All {len(ranges)} data ranges ({total} MiB) on the phone match the image.")


if __name__ == "__main__":
    main()
