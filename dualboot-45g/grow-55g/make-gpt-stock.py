#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Build the 55 GiB dual-boot sda GPT straight from the stock one (offline, writes no device).

  sda13 userdata   2515528-61390842 (224.59 GiB)  ->  2515528-46972671 (169.59 GiB)
  sda14 ryu_linux  (none)                         -> 46972672-61390591 (55 GiB)

  make-gpt-stock.py OLD_PRIMARY OLD_SECONDARY NEW_PRIMARY NEW_SECONDARY
OLD_* are a dump of the phone's own table: LBA 0-5 and the last 5 LBAs. Every other byte stays the
same; the CRCs are recomputed. Then, from recovery with root:
  sh repartition-55g.sh NEW_PRIMARY NEW_SECONDARY OLD_PRIMARY OLD_SECONDARY --yes
"""
import importlib.util
import struct
import sys
import uuid
from pathlib import Path

spec = importlib.util.spec_from_file_location("make_gpt", Path(__file__).with_name("make-gpt.py"))
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)
STOCK_USERDATA = ("userdata", 2515528, 61390842)
LINUX_TYPE = uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4")


def main(argv):
    if len(argv) != 4:
        G.die(__doc__)
    p, s = (Path(a).read_bytes() for a in argv[:2])
    if len(p) != 6 * G.B or len(s) != 5 * G.B:
        G.die("wrong dump size")
    hp, hs = G.header(p[G.B:]), G.header(s[4 * G.B:])
    G.check_header(hp, p[G.B:2 * G.B], 1, 2)
    G.check_header(hs, s[4 * G.B:], G.LBAS - 1, G.LBAS - 5)
    size = G.ENTRIES * 128
    entries = bytearray(p[2 * G.B:2 * G.B + size])
    if entries != s[:size] or G.zlib.crc32(entries) != hp["ecrc"] or hp["ecrc"] != hs["ecrc"]:
        G.die("primary and backup entries differ or their CRC is wrong")
    if G.entry(entries, 13) != STOCK_USERDATA:
        G.die(f"sda13 is {G.entry(entries, 13)}, not stock userdata")
    if any(entries[13 * 128:]):
        G.die("there is already a partition after userdata")
    G.set_range(entries, 13, *G.NEW[13][1:])
    name, first, last = G.NEW[14]
    unique = uuid.uuid5(uuid.UUID(bytes_le=hp["guid"]), "froggerpro:ryu_linux")
    entries[13 * 128:14 * 128] = struct.pack("<16s16sQQQ72s", LINUX_TYPE.bytes_le, unique.bytes_le, first, last,
                                             0, name.encode("utf-16le"))
    ecrc = G.zlib.crc32(entries)
    newp = p[:G.B] + G.reheader(p[G.B:2 * G.B], ecrc) + bytes(entries) + p[2 * G.B + size:]
    news = bytes(entries) + s[size:4 * G.B] + G.reheader(s[4 * G.B:], ecrc)
    Path(argv[2]).write_bytes(newp)
    Path(argv[3]).write_bytes(news)
    for n in (13, 14):
        print(n, *G.entry(entries, n))


if __name__ == "__main__":
    main(sys.argv[1:])
