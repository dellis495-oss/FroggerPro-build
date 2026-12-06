#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Read a ramdisk the way the kernel unpacks it: every concatenated newc segment in
order, the last copy of a path wins. Test helper, independent of the build's own parser
(device/nothing/FroggerPro/recovery/kaeru-recovery-props.py).

  cpio-cat.py <ramdisk.cpio> <path>            write the regular file <path> to stdout
                                               (exit 2 if it is absent or not a regular file)
  cpio-cat.py <ramdisk.cpio> --list <prefix>   list the regular files under <prefix>
"""
import sys

REGULAR = 0o100000
FMT = 0o170000


def entries(data):
    files, pos = {}, 0
    while True:
        pos = data.find(b"07070", pos)
        if pos < 0 or pos + 110 > len(data):
            return files
        head = data[pos:pos + 110]
        if head[5:6] not in (b"1", b"2"):
            pos += 5
            continue
        field = [int(head[6 + 8 * i:14 + 8 * i], 16) for i in range(13)]
        mode, size, namesize = field[1], field[6], field[11]
        name_at = pos + 110
        name = data[name_at:name_at + namesize - 1].decode("utf-8", "replace")
        data_at = (name_at + namesize + 3) & ~3
        end = data_at + size
        if name != "TRAILER!!!":
            files[name[2:] if name.startswith("./") else name] = (mode, data[data_at:end])
        pos = (end + 3) & ~3


def main(argv):
    with open(argv[1], "rb") as f:
        files = entries(f.read())
    if argv[2] == "--list":
        for name in sorted(files):
            if name.startswith(argv[3]) and files[name][0] & FMT == REGULAR:
                print(name)
        return 0
    entry = files.get(argv[2])
    if entry is None or entry[0] & FMT != REGULAR:
        return 2
    sys.stdout.buffer.write(entry[1])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
