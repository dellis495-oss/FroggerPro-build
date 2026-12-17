#!/usr/bin/env python3
"""Read the pinned 4 KiB GPT. Only create new files, never modify the donor."""
import argparse
import hashlib
import shutil
import struct
import uuid
import zlib
from pathlib import Path

BLOCK = 4096
ALIGN = 4 * 1024**2
GROUP_MAX = 9659482112
LOGICAL = "system system_ext product vendor odm system_dlkm vendor_dlkm".split()
# Paired with the 20261216-174430 boot export, not the Kali userdata prototype.
DONOR_SHA = "e78b091be23899d93d6c567c3d1c5f3cb27afd341e7c5981a8a54be72110a142"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def expanded(path):
    with path.open("rb") as f:
        header = f.read(28)
    require(len(header) == 28, f"short image: {path}")
    magic, major, _, head, chunk, block, count, chunks, _ = struct.unpack("<I4H4I", header)
    if magic == 0xED26FF3A:
        require(major == 1 and head >= 28 and chunk >= 12 and block and count and chunks,
                f"invalid sparse header: {path}")
        return block * count
    return path.stat().st_size


def check_size(android, size):
    used = sum(expanded(android / (name + ".img")) for name in LOGICAL)
    left = (GROUP_MAX - used) // ALIGN * ALIGN
    aligned = (size + ALIGN - 1) // ALIGN * ALIGN
    print(f"Linux budget {left // 2**20} MiB, aligned candidate {aligned // 2**20} MiB, "
          f"remaining {(left - aligned) // 2**20} MiB")
    require(0 < aligned <= left, "Android + Linux exceed the FroggerPro super group")


def gpt(f):
    f.seek(BLOCK)
    header = bytearray(f.read(BLOCK))
    require(header[:8] == b"EFI PART", "expected 4096-byte GPT")
    length, crc = struct.unpack_from("<II", header, 12)
    struct.pack_into("<I", header, 16, 0)
    require(92 <= length <= BLOCK and zlib.crc32(header[:length]) == crc, "bad GPT header")
    offset, count, width, crc = struct.unpack_from("<QIII", header, 72)
    require(offset == 2 and 2 <= count <= 256 and width == 128, "unexpected GPT table")
    f.seek(offset * BLOCK)
    entries = f.read(count * width)
    require(zlib.crc32(entries) == crc and not any(entries[2*width:]), "unexpected GPT entries")
    boot, root = [struct.unpack_from("<QQ", entries, n*width + 32) for n in range(2)]
    require(boot == (2048, 124927) and root == (124928, 859391), "wrong donor geometry")
    return root[0] * BLOCK, (root[1] - root[0] + 1) * BLOCK


def filesystem(f, offset, label):
    f.seek(offset + 1024)
    sb = f.read(256)
    require(sb[56:58] == b"\x53\xef" and sb[120:136].rstrip(b"\0") == label,
            "unexpected filesystem type or label")
    return str(uuid.UUID(bytes=sb[104:120]))


def assemble(donor, source, destination, offset, length, root_id):
    require(source.is_file() and source.stat().st_size == length, "wrong Debian partition size")
    with source.open("rb") as root, donor.open("rb") as old:
        require(filesystem(root, 0, b"pmOS_root") == root_id, "Debian UUID mismatch")
        root.seek(0)
        with destination.open("xb") as new:
            remaining = offset
            while remaining:
                chunk = old.read(min(remaining, 2**20))
                require(chunk, "truncated donor")
                new.write(chunk)
                remaining -= len(chunk)
            shutil.copyfileobj(root, new, 2**20)
            # Skip every byte of the old userspace, including deleted files.
            old.seek(offset + length)
            shutil.copyfileobj(old, new, 2**20)
    require(destination.stat().st_size == donor.stat().st_size, "candidate length changed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("donor", type=Path)
    parser.add_argument("--android", type=Path)
    parser.add_argument("--assemble", nargs=2, type=Path, metavar=("ROOT", "NEW"))
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    donor = args.donor / "ryu-linux-rootfs.img"
    require(donor.is_file() and donor.stat().st_size == 3521118208, "wrong donor image")
    with donor.open("rb") as f:
        if args.verify or args.assemble:
            require(hashlib.file_digest(f, "sha256").hexdigest() == DONOR_SHA, "donor checksum mismatch")
        offset, length = gpt(f)
        boot_id = filesystem(f, 2048 * BLOCK, b"pmOS_boot")
        root_id = filesystem(f, offset, b"pmOS_root")
    for cmd in [args.donor / "cmdline.txt"] + ([args.assemble[1].parent / "cmdline.txt"] if args.assemble else []):
        words = cmd.read_text().split()
        for name, value in (("boot", boot_id), ("root", root_id)):
            require(f"pmos_{name}_uuid={value}" in words, f"{name} UUID mismatch in {cmd}")
    if args.android:
        check_size(args.android, donor.stat().st_size)
    if args.assemble:
        assemble(donor, *args.assemble, offset, length, root_id)
    print(boot_id, root_id, length // BLOCK)


if __name__ == "__main__":
    main()
