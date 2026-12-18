#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Build the 55 GiB sda GPT from the 45 GiB one the phone has now (offline, writes no device).

Moves only the userdata/ryu_linux boundary 10 GiB down:
  sda13 userdata   2515528-49594111 (179.59 GiB)  ->  2515528-46972671 (169.59 GiB)
  sda14 ryu_linux 49594112-61390591 (45 GiB)      -> 46972672-61390591 (55 GiB)
Every other byte of both tables stays the same; the entry-array and header CRCs are recomputed.

  make-gpt.py OLD_PRIMARY OLD_SECONDARY NEW_PRIMARY NEW_SECONDARY
OLD_* are 6 and 5 blocks (LBA 0-5, last 5 LBAs), e.g. a dump taken from the phone.
"""
import struct
import sys
import zlib
from pathlib import Path

B = 4096
LBAS = 61390848
OLD = {13: ("userdata", 2515528, 49594111), 14: ("ryu_linux", 49594112, 61390591)}
NEW = {13: ("userdata", 2515528, 46972671), 14: ("ryu_linux", 46972672, 61390591)}
HDR = "<8sIIII QQQQ16sQIII"
ENTRIES = 32                  # this phone's sda GPT lists 32 entries; the CRC covers 32 x 128 bytes


def die(msg):
    raise SystemExit(f"make-gpt: {msg}")


def header(block):
    f = struct.unpack(HDR, block[:92])
    keys = "sig rev size crc res cur bak first last guid table n esz ecrc".split()
    return dict(zip(keys, f))


def check_header(h, block, cur, table):
    if h["sig"] != b"EFI PART" or h["size"] != 92 or h["n"] != ENTRIES or h["esz"] != 128:
        die(f"unexpected GPT header at LBA {cur}")
    raw = bytearray(block[:92]); struct.pack_into("<I", raw, 16, 0)
    if zlib.crc32(raw) != h["crc"]:
        die(f"header CRC wrong at LBA {cur}")
    if (h["cur"], h["table"], h["last"]) != (cur, table, LBAS - 6):
        die(f"header at LBA {cur} has unexpected locations")


def entry(entries, n):
    e = entries[(n - 1) * 128:n * 128]
    first, last = struct.unpack("<QQ", e[32:48])
    return e[56:128].decode("utf-16le").rstrip("\0"), first, last


def set_range(entries, n, first, last):
    struct.pack_into("<QQ", entries, (n - 1) * 128 + 32, first, last)


def reheader(block, ecrc):
    h = bytearray(block)
    struct.pack_into("<I", h, 88, ecrc)
    struct.pack_into("<I", h, 16, 0)
    struct.pack_into("<I", h, 16, zlib.crc32(h[:92]))
    return bytes(h)


def parse(primary, secondary):
    if len(primary) != 6 * B or len(secondary) != 5 * B:
        die("primary must be 6 blocks and secondary 5 blocks")
    ph, sh = header(primary[B:]), header(secondary[4 * B:])
    check_header(ph, primary[B:], 1, 2)
    check_header(sh, secondary[4 * B:], LBAS - 1, LBAS - 5)
    pe, se = primary[2 * B:6 * B], secondary[:4 * B]
    if pe != se:
        die("primary and backup entry arrays differ")
    if zlib.crc32(pe[:ENTRIES * 128]) != ph["ecrc"] or ph["ecrc"] != sh["ecrc"]:
        die("entry array CRC wrong")
    return pe


def table_ranges(entries):
    out = {}
    for n in range(1, ENTRIES + 1):
        name, first, last = entry(entries, n)
        if entries[(n - 1) * 128:(n - 1) * 128 + 16] != bytes(16):
            out[n] = (name, first, last)
    return out


def main(argv):
    if len(argv) != 4:
        die(__doc__)
    op, os_, np_, ns = map(Path, argv)
    primary, secondary = op.read_bytes(), os_.read_bytes()
    entries = bytearray(parse(primary, secondary))
    before = table_ranges(entries)
    for n, want in OLD.items():
        if before.get(n) != want:
            die(f"sda{n} is {before.get(n)}, expected the 45 GiB layout {want}")
    if max(before) != 14:
        die("expected sda14 to be the last partition")
    for n, (_, first, last) in NEW.items():
        set_range(entries, n, first, last)
    after = table_ranges(entries)
    # Only the two ranges changed; names, GUIDs, types and attributes did not.
    assert {n: v for n, v in after.items() if n not in NEW} == {n: v for n, v in before.items() if n not in NEW}
    assert {n: after[n] for n in NEW} == NEW
    spans = sorted((f, l) for _, f, l in after.values())
    for (f1, l1), (f2, l2) in zip(spans, spans[1:]):
        if f2 <= l1:
            die("partitions overlap")
    if NEW[14][1] % 256 or (NEW[14][2] - NEW[14][1] + 1) * B != 55 * 2**30:
        die("ryu_linux is not 1 MiB aligned and 55 GiB")
    ecrc = zlib.crc32(entries[:ENTRIES * 128])
    new_primary = primary[:B] + reheader(primary[B:2 * B], ecrc) + bytes(entries)
    new_secondary = bytes(entries) + reheader(secondary[4 * B:], ecrc)
    parse(new_primary, new_secondary)          # re-check everything we wrote
    np_.write_bytes(new_primary)
    ns.write_bytes(new_secondary)
    for n in NEW:
        name, f, l = after[n]
        print(f"sda{n} {name} {f}-{l} ({(l - f + 1) * B / 2**30:.2f} GiB)")


if __name__ == "__main__":
    main(sys.argv[1:])
