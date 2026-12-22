#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Write a login into a public image, on the owner's own computer.

  login_slot.py BUNDLE    read one SHA-512 crypt hash from stdin and put it in the image
  login_slot.py --status BUNDLE   print "empty" or "set"
  login_slot.py --empty   print an empty slot (used when the image is built)

A public image has no password. It holds one 512-byte slot, found by a marker, in place of a
default login. The slot sits inside one file block, so replacing its bytes changes no filesystem
structure. The checksums for the image and for the affected 64 MiB chunk are updated.
"""
import hashlib
import mmap
import re
import struct
import sys
from pathlib import Path

SLOT = 512
BLOCK = 4096
CHUNK = 64 * 2**20
RAW, DONT_CARE = 0xCAC1, 0xCAC3


def marker():
    # Built from parts so that no copy of this script contains the marker itself.
    return ("RYU-LOGIN-" + "SLOT-" + hashlib.sha256(b"froggerpro login slot v1").hexdigest()).encode()


def empty_slot():
    return marker().ljust(SLOT - 1, b"#") + b"\n"


def filled_slot(password_hash):
    if not re.fullmatch(r"\$6\$[./a-zA-Z0-9]{1,16}\$[./a-zA-Z0-9]{86}", password_hash):
        raise SystemExit("STOPPED: expected one SHA-512 crypt hash")
    return (password_hash.encode() + b"\n").ljust(SLOT - 1, b"#") + b"\n"


def find(data):
    """Offset of the only empty slot, or None."""
    at = data.find(empty_slot())
    if at >= 0 and data.find(marker(), at + 1) >= 0:
        raise SystemExit("STOPPED: more than one login slot")
    return at if at >= 0 else None


def sparse_chunks(data):
    """(output offset, file offset or None, length) of every chunk of an Android sparse image."""
    magic, major, _, head, chead, block, _, count, _ = struct.unpack_from("<I4H4I", data, 0)
    if (magic, major, block) != (0xED26FF3A, 1, BLOCK):
        raise SystemExit("STOPPED: not a sparse image")
    pos, out = head, 0
    for _ in range(count):
        kind, _, blocks, total = struct.unpack_from("<2H2I", data, pos)
        if kind not in (RAW, DONT_CARE):
            raise SystemExit("STOPPED: unexpected sparse chunk")
        yield out, pos + chead if kind == RAW else None, blocks * BLOCK
        pos, out = pos + total, out + blocks * BLOCK


def output_range(data, start, length):
    result = bytearray(length)
    for out, at, size in sparse_chunks(data):
        lo, hi = max(out, start), min(out + size, start + length)
        if at is not None and lo < hi:
            result[lo - start:hi - start] = data[at + lo - out:at + hi - out]
    return bytes(result)


def file_hash(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fill(bundle, password_hash):
    image, chunks, sums = bundle / "userdata.simg", bundle / "userdata.img.chunks", bundle / "SHA256SUMS"
    new = filled_slot(password_hash)
    with image.open("r+b") as f, mmap.mmap(f.fileno(), 0) as data:
        at = find(data)
        if at is None:
            raise SystemExit("STOPPED: this image has no empty login slot (already set?)")
        target = next((out + at - pos for out, pos, size in sparse_chunks(data)
                       if pos is not None and pos <= at < pos + size), None)
        if target is None or target % BLOCK:
            raise SystemExit("STOPPED: the login slot is not at the start of a file block")
        number = target // CHUNK
        lines = chunks.read_text().splitlines()
        row = next(i for i, line in enumerate(lines) if line.split()[0] == str(number))
        total = sum(size for _, _, size in sparse_chunks(data))
        start, length = number * CHUNK, min(CHUNK, total - number * CHUNK)
        if hashlib.sha256(output_range(data, start, length)).hexdigest() != lines[row].split()[1]:
            raise SystemExit("STOPPED: image and chunk checksums disagree")
        data[at:at + SLOT] = new
        data.flush()
        lines[row] = f"{number} {hashlib.sha256(output_range(data, start, length)).hexdigest()}"
    chunks.write_text("\n".join(lines) + "\n")
    raw = bundle / "userdata.img"
    if raw.is_file():
        with raw.open("r+b") as f:
            f.seek(target)
            if f.read(SLOT) != empty_slot():
                raise SystemExit("STOPPED: userdata.img differs from userdata.simg")
            f.seek(target)
            f.write(new)
    listed = []
    for line in sums.read_text().splitlines():
        name = line.split(maxsplit=1)[1].lstrip("*")
        listed.append(f"{file_hash(bundle / name)}  {name}" if name in (image.name, chunks.name) else line)
    sums.write_text("\n".join(listed) + "\n")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--status":
        with (Path(sys.argv[2]) / "userdata.simg").open("rb") as f, \
                mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            print("set" if find(data) is None else "empty")
        raise SystemExit
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    if sys.argv[1] == "--empty":
        sys.stdout.buffer.write(empty_slot())
        raise SystemExit
    fill(Path(sys.argv[1]), sys.stdin.readline().strip())
    print("Login written to the image.")
