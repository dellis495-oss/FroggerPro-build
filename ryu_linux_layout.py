#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Slot b on the 55 GiB `ryu_linux` partition (sda14), outside Android's super.

The partition holds a nested GPT. Signed early boot locates the second partition by GUID:
  p1  LBA 2048-124927       480 MiB  ext2 pmOS_boot   70478245-61e2-42e9-a745-635c89acd588
  p2  LBA 124928-7864319    29.5 GiB ext4 pmOS_root   2898a9c9-7ad5-4020-9e36-1e75bbb711aa
  p3  LBA 7864320-14417914  25.0 GiB ryu_shared       (uninitialized in images; LUKS2 on device)
The root filesystem ends 32 MiB before p2 does. The first start encrypts p2 in place
(slotb-crypt/) and cryptsetup needs that room for the LUKS2 header. Early boot finds p2 by
its partition GUID, which never changes. p3 is shared between Android (Slot A) and Linux
(Slot B) as a LUKS2 container for live chroot/podman .img files, wordlists, and loot.
An image never contains a LUKS header.
UUIDs match what slot b runs since 2026-12-17 (dualboot-45g/). The partition grew from
45 to 55 GiB (sda14 46972672-61390591, userdata shrunk 10 GiB; dualboot-45g/grow-55g/).

  ryu_linux_layout.py --geometry                       print BOOT_ID ROOT_ID root-filesystem-blocks
  ryu_linux_layout.py --shared-geometry                print SHARED_GUID first-lba block-count
  ryu_linux_layout.py --bytes                          print the partition size in bytes
  ryu_linux_layout.py --assemble DONOR ROOT NEW        write NEW (+ NEW.chunks) from the
        verified donor's boot filesystem and a root ext4 of p2 size minus 32 MiB
  ryu_linux_layout.py --verify IMG                     check GPT, filesystems, chunk sums
  ryu_linux_layout.py --simg IMG OUT                   sparse image without FILL chunks
  ryu_linux_layout.py --simg-extents SIMG              list RAW extents (idx first count sha256)
"""
import argparse
import errno
import hashlib
import heapq
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib
from pathlib import Path

BLOCK = 4096
DISK_BLOCKS = 55 * 2**30 // 4096       # sda14 ryu_linux, 55 GiB (14417920 blocks)
DISK_BYTES = DISK_BLOCKS * BLOCK
BOOT = (2048, 124927)
ROOT = (124928, 7864319)               # 29.52 GiB; p3 starts 1 MiB-aligned at exact 30 GiB
ROOT_BLOCKS = ROOT[1] - ROOT[0] + 1    # 7739392
SHARED = (7864320, DISK_BLOCKS - 6)    # 25.00 GiB; last usable LBA: backup entries take 4, header 1
SHARED_BLOCKS = SHARED[1] - SHARED[0] + 1  # 6553595
LUKS_ROOM = 32 * 2**20                 # cryptsetup reencrypt --reduce-device-size
ROOT_FS_BLOCKS = ROOT_BLOCKS - LUKS_ROOM // BLOCK
DISK_GUID = uuid.uuid5(uuid.NAMESPACE_URL, "froggerpro:ryu_linux")
ROOT_GUID = str(uuid.uuid5(DISK_GUID, "1"))    # PARTUUID of p2, used by slotb-crypt/lib.sh
SHARED_GUID = str(uuid.uuid5(DISK_GUID, "2"))  # PARTUUID of p3, shared LUKS2 volume (Slot A <-> B)
BOOT_ID = "70478245-61e2-42e9-a745-635c89acd588"
ROOT_ID = "2898a9c9-7ad5-4020-9e36-1e75bbb711aa"
DONOR_BOOT = (2048, 124927)            # pmOS_boot inside the 3.5 GB donor image
CHUNK = 64 * 2**20
# Same partition types as the image slot b boots from (dualboot-45g/build/proposed.img).
TYPES = (uuid.UUID("c12a7328-f81f-11d2-ba4b-00a0c93ec93b"),   # EFI System (pmOS_boot)
         uuid.UUID("b921b045-1df0-41c3-af44-4c6f280d3fae"),   # Linux root, ARM64
         uuid.UUID("0fc63daf-8483-4772-8e79-3d69d8477de4"))   # Linux filesystem data (ryu_shared)
ZERO_CHUNK = hashlib.sha256(bytes(CHUNK)).hexdigest()


def has_shared():
    """True when the active geometry includes p3 (ryu_shared) after p2.
    slotb-crypt/live_test.py and solo/build-solo.py adjust DISK_BLOCKS/ROOT to DISK_BLOCKS - 6,
    which suppresses p3 automatically."""
    return ROOT[1] < SHARED[0] and SHARED[1] <= DISK_BLOCKS - 6


def require(ok, message):
    if not ok:
        raise SystemExit(f"ryu_linux_layout: {message}")


def gpt_tables(disk_guid):
    """Protective MBR + primary header/entries, and backup entries/header (4 KiB sectors)."""
    entries = bytearray(4 * BLOCK)       # 128 entries x 128 bytes
    parts = [(BOOT, TYPES[0], "primary"), (ROOT, TYPES[1], "primary")]
    if has_shared():
        parts.append((SHARED, TYPES[2], "ryu_shared"))
    for n, ((first, last), ptype, name) in enumerate(parts):
        e = n * 128
        entries[e:e + 16] = ptype.bytes_le
        entries[e + 16:e + 32] = uuid.uuid5(disk_guid, str(n)).bytes_le
        struct.pack_into("<QQQ", entries, e + 32, first, last, 0)
        encoded = name.encode("utf-16le")
        entries[e + 56:e + 56 + len(encoded)] = encoded
    crc_entries = zlib.crc32(entries)

    def header(current, backup, table):
        h = bytearray(BLOCK)
        h[:8] = b"EFI PART"
        struct.pack_into("<IIII", h, 8, 0x00010000, 92, 0, 0)
        struct.pack_into("<QQQQ", h, 24, current, backup, 6, DISK_BLOCKS - 6)
        h[56:72] = disk_guid.bytes_le
        struct.pack_into("<QIII", h, 72, table, 128, 128, crc_entries)
        struct.pack_into("<I", h, 16, zlib.crc32(h[:92]))
        return bytes(h)

    mbr = bytearray(BLOCK)
    struct.pack_into("<8BII", mbr, 446, 0, 0, 2, 0, 0xEE, 0xFF, 0xFF, 0xFF, 1,
                     min(DISK_BLOCKS - 1, 0xFFFFFFFF))
    mbr[510:512] = b"\x55\xaa"
    start = bytes(mbr) + header(1, DISK_BLOCKS - 1, 2) + bytes(entries)
    end = bytes(entries) + header(DISK_BLOCKS - 1, 1, DISK_BLOCKS - 5)
    return start, end


def ext_info(f, offset):
    f.seek(offset + 1024)
    sb = f.read(0x154)
    require(sb[56:58] == b"\x53\xef", "no ext2/3/4 superblock")
    require(len(sb) == 0x154, "truncated filesystem superblock")
    count, = struct.unpack_from("<I", sb, 4)
    require(not any(sb[0x150:0x154]), "filesystem exceeds supported partition size")
    log, = struct.unpack_from("<I", sb, 24)
    require(log <= 6, "invalid filesystem block size")
    return sb[120:136].rstrip(b"\0"), str(uuid.UUID(bytes=sb[104:120])), count, 1024 << log


def has_luks_header(f, offset):
    """True if a LUKS1/2 header, or the second copy of a LUKS2 header, starts at offset."""
    for at in (0, *(1 << shift for shift in range(14, 23))):
        f.seek(offset + at)
        if f.read(6) in (b"LUKS\xba\xbe", b"SKUL\xba\xbe"):
            return True
    return False


def repair_probes(img):
    """Match the primary GPT and all possible LUKS header sites before chunk repair."""
    start, _ = gpt_tables(DISK_GUID)
    offset = ROOT[0] * BLOCK
    with img.open("rb") as f:
        require(f.read(len(start)) == start, "unexpected bundle GPT")
        require(not has_luks_header(f, offset), "encrypted bundle")
        label, fid, count, size = ext_info(f, offset)
        require((label, fid, count, size) == (b"pmOS_root", ROOT_ID, ROOT_FS_BLOCKS, BLOCK),
                "unexpected plaintext root geometry")
        f.seek(offset)
        prefix = f.read(2**22 + BLOCK)
        require(len(prefix) == 2**22 + BLOCK, "truncated root prefix")
    for first, data in ((0, start), (ROOT[0], prefix)):
        yield first, len(data) // BLOCK, hashlib.sha256(data).hexdigest()


def data_ranges(fd):
    """(start, end) of every data extent in fd (SEEK_DATA/SEEK_HOLE)."""
    size = os.fstat(fd).st_size
    pos = 0
    while pos < size:
        try:
            data = os.lseek(fd, pos, os.SEEK_DATA)
        except OSError as exc:
            if exc.errno != errno.ENXIO:
                raise
            break
        hole = os.lseek(fd, data, os.SEEK_HOLE)
        yield data, hole
        pos = hole


def copy_sparse(src, dst, offset):
    """Copy src into dst at offset, keeping holes.

    Raw pread/pwrite only: mixing os.lseek with Python's buffered file objects on the same
    descriptor lost data (2026-12-17: 16 MiB of a 1 GiB ext4, a corrupt slot b root).
    """
    sfd, dfd = src.fileno(), dst.fileno()
    dst.flush()
    for data, hole in data_ranges(sfd):
        while data < hole:
            chunk = os.pread(sfd, min(hole - data, 8 * 2**20), data)
            require(chunk, "short read")
            written = os.pwrite(dfd, chunk, offset + data)
            require(written == len(chunk), "short write")
            data += written


def same_data(src, dst, offset):
    """Every data byte of src equals dst at offset (dst holes elsewhere read as zero)."""
    sfd, dfd = src.fileno(), dst.fileno()
    for data, hole in data_ranges(sfd):
        while data < hole:
            n = min(hole - data, 8 * 2**20)
            if os.pread(sfd, n, data) != os.pread(dfd, n, offset + data):
                return False
            data += n
    return True


SPARSE_MAGIC = 0xED26FF3A
CHUNK_RAW, CHUNK_DONT_CARE = 0xCAC1, 0xCAC3


def write_simg(img, out, max_raw=64 * 2**20):
    """Android sparse image of img with RAW and DONT_CARE chunks only, never FILL.

    The FroggerPro bootloader writes FILL chunks wrongly (2026-12-17: img2simg's
    0xffffffff fills for ext4 block bitmaps arrived as zeros), so data is always RAW.
    The first 4 MiB plus one block of p2 must overwrite any old LUKS metadata.
    DONT_CARE need not clear old bytes on a device.
    """
    with open(img, "rb") as f, open(out, "wb") as o:
        fd = f.fileno()
        size = os.fstat(fd).st_size
        require(size % BLOCK == 0, "image size is not a whole number of blocks")
        require(max_raw > 0 and max_raw % BLOCK == 0, "invalid RAW chunk limit")
        chunks = []                      # (type, first_block, blocks)
        pos = 0
        forced = []
        if size == DISK_BYTES:
            start = ROOT[0] * BLOCK
            forced.append((start, start + 2**22 + BLOCK))
        for data, hole in heapq.merge(data_ranges(fd), forced):
            data, hole = data // BLOCK * BLOCK, min(-(-hole // BLOCK) * BLOCK, size)
            if data < pos:               # overlap after rounding to blocks
                data = pos
            if data > pos:
                chunks.append((CHUNK_DONT_CARE, pos // BLOCK, (data - pos) // BLOCK))
            while data < hole:
                n = min(hole - data, max_raw)
                chunks.append((CHUNK_RAW, data // BLOCK, n // BLOCK))
                data += n
            pos = max(pos, hole)
        if pos < size:
            chunks.append((CHUNK_DONT_CARE, pos // BLOCK, (size - pos) // BLOCK))
        o.write(struct.pack("<IHHHHIIII", SPARSE_MAGIC, 1, 0, 28, 12, BLOCK,
                            size // BLOCK, len(chunks), 0))
        for kind, first, blocks in chunks:
            if kind == CHUNK_RAW:
                o.write(struct.pack("<HHII", kind, 0, blocks, 12 + blocks * BLOCK))
                left, at = blocks * BLOCK, first * BLOCK
                while left:
                    piece = os.pread(fd, min(left, 8 * 2**20), at)
                    require(piece, "short read")
                    o.write(piece)
                    left -= len(piece)
                    at += len(piece)
            else:
                o.write(struct.pack("<HHII", kind, 0, blocks, 12))
    return chunks


def sparse_hashes(path):
    """Hash both transport bytes and expanded contents without writing an image."""
    packed, expanded = hashlib.sha256(), hashlib.sha256()
    zeros = bytes(1024 * 1024)
    prefix = ROOT[0] * BLOCK
    with path.open("rb") as f:
        def read(n):
            buf = f.read(n)
            require(len(buf) == n, "truncated sparse image")
            packed.update(buf)
            return buf

        header = struct.unpack("<IHHHHIIII", read(28))
        require(header[:7] == (SPARSE_MAGIC, 1, 0, 28, 12, BLOCK, DISK_BLOCKS)
                and 0 < header[7] <= DISK_BLOCKS and header[8] == 0, "unexpected sparse header")
        pos = 0
        for _ in range(header[7]):
            kind, reserved, count, total = struct.unpack("<HHII", read(12))
            size = count * BLOCK
            require(not reserved and size and pos + size <= DISK_BYTES, "invalid sparse range")
            if kind == CHUNK_RAW:
                require(total == 12 + size, "invalid RAW size")
            else:
                require(kind == CHUNK_DONT_CARE and total == 12, "unexpected sparse chunk")
                require(pos + size <= prefix or pos >= prefix + 2**22 + BLOCK,
                        "sparse hole could retain a LUKS header")
            pos += size
            while size:
                n = min(size, len(zeros))
                expanded.update(read(n) if kind == CHUNK_RAW else zeros[:n])
                size -= n
        require(pos == DISK_BYTES and not f.read(1), "sparse image length mismatch")
    return packed.hexdigest(), expanded.hexdigest()


def simg_extents(path):
    """Yield (idx, first_block, block_count, sha256) for every CHUNK_RAW extent in path."""
    prefix = ROOT[0] * BLOCK
    idx = 0
    with path.open("rb") as f:
        def read(n):
            buf = f.read(n)
            require(len(buf) == n, "truncated sparse image")
            return buf

        header = struct.unpack("<IHHHHIIII", read(28))
        require(header[:7] == (SPARSE_MAGIC, 1, 0, 28, 12, BLOCK, DISK_BLOCKS)
                and 0 < header[7] <= DISK_BLOCKS and header[8] == 0, "unexpected sparse header")
        pos = 0
        for _ in range(header[7]):
            kind, reserved, count, total = struct.unpack("<HHII", read(12))
            size = count * BLOCK
            require(not reserved and size and pos + size <= DISK_BYTES, "invalid sparse range")
            if kind == CHUNK_RAW:
                require(total == 12 + size, "invalid RAW size")
                h = hashlib.sha256()
                left = size
                while left:
                    n = min(left, 8 * 2**20)
                    h.update(read(n))
                    left -= n
                yield idx, pos // BLOCK, count, h.hexdigest()
                idx += 1
            else:
                require(kind == CHUNK_DONT_CARE and total == 12, "unexpected sparse chunk")
                require(pos + size <= prefix or pos >= prefix + 2**22 + BLOCK,
                        "sparse hole could retain a LUKS header")
            pos += size
        require(pos == DISK_BYTES and not f.read(1), "sparse image length mismatch")
    require(idx > 0, "sparse image has no RAW extents")


def chunk_sums(path):
    """sha256 per 64 MiB chunk; all-hole chunks are hashed as zeros without reading."""
    lines = []
    with path.open("rb") as f:
        fd = f.fileno()
        for n in range(DISK_BYTES // CHUNK):
            start = n * CHUNK
            try:
                data = os.lseek(fd, start, os.SEEK_DATA)
            except OSError as exc:
                if exc.errno != errno.ENXIO:
                    raise
                data = DISK_BYTES
            if data >= start + CHUNK:
                lines.append(f"{n} {ZERO_CHUNK}")
                continue
            chunk = os.pread(fd, CHUNK, start)
            require(len(chunk) == CHUNK, f"short read in chunk {n}")
            lines.append(f"{n} {hashlib.sha256(chunk).hexdigest()}")
    return "\n".join(lines) + "\n"


def ensure_boot_grub_dir(bootfs):
    """Ensure /grub exists in pmOS_boot so /etc/fstab can mount tmpfs on /boot/grub while /boot stays ro."""
    stat = subprocess.run(["debugfs", "-R", "stat grub", str(bootfs)],
                          capture_output=True, text=True, check=True)
    if "File not found" in stat.stderr or "File not found" in stat.stdout:
        subprocess.run(["debugfs", "-w", "-R", "mkdir grub", str(bootfs)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def assemble(donor, root, new):
    require(root.stat().st_size == ROOT_FS_BLOCKS * BLOCK, f"root must be {ROOT_FS_BLOCKS} blocks")
    with root.open("rb") as r:
        label, rid, count, bsize = ext_info(r, 0)
        require(label == b"pmOS_root" and rid == ROOT_ID and count == ROOT_FS_BLOCKS and bsize == BLOCK,
                "root filesystem label, UUID or size mismatch")
    donor_img = donor / "ryu-linux-rootfs.img"
    with tempfile.TemporaryDirectory(dir=new.parent) as tmp:
        bootfs = Path(tmp) / "boot.ext2"
        with donor_img.open("rb") as d, bootfs.open("wb") as b:
            d.seek(DONOR_BOOT[0] * BLOCK)
            left = (DONOR_BOOT[1] - DONOR_BOOT[0] + 1) * BLOCK
            while left:
                chunk = d.read(min(left, 2**20))
                require(chunk, "truncated donor")
                b.write(chunk)
                left -= len(chunk)
        with bootfs.open("rb") as b:
            label, _, _, _ = ext_info(b, 0)
            require(label == b"pmOS_boot", "donor p1 is not pmOS_boot")
        subprocess.run(["e2fsck", "-fn", str(bootfs)], check=True, stdout=subprocess.DEVNULL)
        subprocess.run(["tune2fs", "-U", BOOT_ID, str(bootfs)], check=True, stdout=subprocess.DEVNULL)
        ensure_boot_grub_dir(bootfs)
        subprocess.run(["e2fsck", "-fn", str(bootfs)], check=True, stdout=subprocess.DEVNULL)
        start, end = gpt_tables(DISK_GUID)
        with new.open("xb+") as out, bootfs.open("rb") as b, root.open("rb") as r:
            out.truncate(DISK_BYTES)
            out.write(start)
            out.seek(BOOT[0] * BLOCK)
            shutil.copyfileobj(b, out, 2**20)
            copy_sparse(r, out, ROOT[0] * BLOCK)
            out.seek((DISK_BLOCKS - 5) * BLOCK)
            out.write(end)
            out.flush()
            require(same_data(r, out, ROOT[0] * BLOCK), "root copy differs from the root filesystem")
    require(new.stat().st_size == DISK_BYTES, "image size changed")
    Path(f"{new}.chunks").write_text(chunk_sums(new))
    verify(new)


def verify(img):
    require(img.stat().st_size == DISK_BYTES, f"{img} is not {DISK_BYTES} bytes")
    with img.open("rb") as f:
        f.seek(BLOCK)
        h = bytearray(f.read(92))
        crc, = struct.unpack_from("<I", h, 16)
        struct.pack_into("<I", h, 16, 0)
        require(h[:8] == b"EFI PART" and zlib.crc32(h) == crc, "bad primary GPT header")
        f.seek(2 * BLOCK)
        entries = f.read(4 * BLOCK)
        require(zlib.crc32(entries) == struct.unpack_from("<I", h, 88)[0], "bad GPT entries")
        want_parts = [BOOT, ROOT, SHARED, (0, 0)] if has_shared() else [BOOT, ROOT, (0, 0)]
        parts = [struct.unpack_from("<QQ", entries, n * 128 + 32) for n in range(len(want_parts))]
        require(parts == want_parts, f"unexpected partitions {parts}")
        f.seek((DISK_BLOCKS - 1) * BLOCK)
        require(f.read(8) == b"EFI PART", "missing backup GPT header")
        require(not has_luks_header(f, ROOT[0] * BLOCK), "the root is encrypted; an image must never be")
        if has_shared():
            require(not has_luks_header(f, SHARED[0] * BLOCK), "ryu_shared is encrypted; an image must never be")
        for (first, _), want_label, want_id in ((BOOT, b"pmOS_boot", BOOT_ID), (ROOT, b"pmOS_root", ROOT_ID)):
            label, fid, count, bsize = ext_info(f, first * BLOCK)
            if first == ROOT[0]:
                require(count * bsize <= ROOT_FS_BLOCKS * BLOCK, "no room for a LUKS header after pmOS_root")
            require((label, fid) == (want_label, want_id), f"{want_label.decode()} label/UUID mismatch")
    sums = Path(f"{img}.chunks")
    if sums.exists():
        require(sums.read_text() == chunk_sums(img), "chunk checksums differ")
    # Both filesystems in place (e2fsck reads at the offset; -n never writes).
    for name, (first, _) in (("pmOS_boot", BOOT), ("pmOS_root", ROOT)):
        rc = subprocess.run(["e2fsck", "-fn", f"{img}?offset={first * BLOCK}"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
        require(rc == 0, f"{name} filesystem has errors (e2fsck -fn returned {rc})")
    print(f"ryu_linux image OK: {img}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--geometry", action="store_true")
    g.add_argument("--shared-geometry", action="store_true")
    g.add_argument("--bytes", action="store_true")
    g.add_argument("--assemble", nargs=3, type=Path, metavar=("DONOR", "ROOT", "NEW"))
    g.add_argument("--repair-probes", type=Path, metavar="IMG")
    g.add_argument("--verify", type=Path, metavar="IMG")
    g.add_argument("--simg", nargs=2, type=Path, metavar=("IMG", "OUT"),
                   help="sparse image with RAW/DONT_CARE chunks only (no FILL)")
    g.add_argument("--simg-extents", type=Path, metavar="SIMG",
                   help="list CHUNK_RAW extents as: idx first_block block_count sha256")
    a = p.parse_args()
    if a.geometry:
        print(BOOT_ID, ROOT_ID, ROOT_FS_BLOCKS)
    elif a.shared_geometry:
        print(SHARED_GUID, SHARED[0], SHARED_BLOCKS)
    elif a.bytes:
        print(DISK_BYTES)
    elif a.repair_probes:
        for probe in repair_probes(a.repair_probes):
            print(*probe)
    elif a.simg:
        chunks = write_simg(*a.simg)
        raw = sum(b for k, _, b in chunks if k == CHUNK_RAW) * BLOCK
        print(f"{a.simg[1]}: {len(chunks)} chunks, {raw >> 20} MiB raw, no FILL")
    elif a.simg_extents:
        for idx, first, count, digest in simg_extents(a.simg_extents):
            print(idx, first, count, digest)
    elif a.assemble:
        assemble(*a.assemble)
    else:
        verify(a.verify)


if __name__ == "__main__":
    sys.exit(main())
