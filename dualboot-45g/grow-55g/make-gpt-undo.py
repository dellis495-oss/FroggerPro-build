#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Build the stock sda GPT from the 55 GiB dual-boot one (offline, writes no device).

  sda13 userdata   2515528-46972671 (169.59 GiB)  ->  2515528-61390842 (224.59 GiB)
  sda14 ryu_linux  46972672-61390591 (55 GiB)     ->  removed

  make-gpt-undo.py OLD_PRIMARY OLD_SECONDARY NEW_PRIMARY NEW_SECONDARY
OLD_* are a dump of the phone's own table, as for make-gpt-stock.py. Refuses any other layout.
"""
import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("make_gpt", Path(__file__).with_name("make-gpt.py"))
G = importlib.util.module_from_spec(spec)
spec.loader.exec_module(G)
STOCK_USERDATA = (2515528, 61390842)


def main(argv):
    if len(argv) != 4:
        G.die(__doc__)
    p, s = (Path(a).read_bytes() for a in argv[:2])
    entries = bytearray(G.parse(p, s))           # sizes, both headers and every CRC
    for n, want in G.NEW.items():
        if G.entry(entries, n) != want:
            G.die(f"sda{n} is {G.entry(entries, n)}, not the 55 GiB dual-boot layout {want}")
    if any(entries[14 * 128:G.ENTRIES * 128]):
        G.die("there is another partition after ryu_linux")
    G.set_range(entries, 13, *STOCK_USERDATA)
    entries[13 * 128:14 * 128] = bytes(128)
    ecrc = G.zlib.crc32(entries[:G.ENTRIES * 128])
    newp = p[:G.B] + G.reheader(p[G.B:2 * G.B], ecrc) + bytes(entries)
    news = bytes(entries) + G.reheader(s[4 * G.B:], ecrc)
    G.parse(newp, news)
    Path(argv[2]).write_bytes(newp)
    Path(argv[3]).write_bytes(news)
    print(13, *G.entry(entries, 13))


if __name__ == "__main__":
    main(sys.argv[1:])
