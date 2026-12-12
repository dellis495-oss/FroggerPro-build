#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Extract partition images from a full A/B OTA zip's payload.bin and verify each one.

    extract-payload-images.py <ota.zip> <out_dir> <partition>...

Each image is written as <out_dir>/<partition>.img and its SHA-256 is checked against the hash
the payload manifest records for it, so the images are exactly what the OTA installs. Used by
release.sh for the fastboot images people flash when coming from stock.
"""
import bz2
import hashlib
import lzma
import os
import re
import sys
import tempfile
import zipfile

TREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TREE, "system", "update_engine", "scripts"))
import update_payload  # noqa: E402
from update_payload import common  # noqa: E402

OP = common.OpType


def decompress(op_type, blob, expected):
    if op_type == OP.REPLACE:
        data = blob
    elif op_type in (OP.REPLACE_XZ, OP.REPLACE_BZ):
        decoder = lzma.LZMADecompressor() if op_type == OP.REPLACE_XZ else bz2.BZ2Decompressor()
        data = decoder.decompress(blob, max_length=expected + 1)
        if not decoder.eof or decoder.unused_data:
            raise ValueError("invalid compressed operation stream")
    elif op_type == OP.REPLACE_ZSTD:
        import zstandard
        data = zstandard.ZstdDecompressor().decompress(blob, max_output_size=expected)
    else:
        raise ValueError(f"unsupported operation {common.OpType.NAMES.get(op_type, op_type)}")
    if len(data) != expected:
        raise ValueError(f"operation produced {len(data)} bytes, expected {expected}")
    return data


def extract_partition(payload, part, block_size, out):
    info = part.new_partition_info
    size, want = info.size, info.hash.hex()
    if size <= 0 or len(info.hash) != 32:
        raise ValueError(f"invalid image size or hash for {part.partition_name}")
    zeros = bytes(1 << 20)
    with open(out, "w+b") as img:
        img.truncate(size)
        for op in part.operations:
            extents = [(ext.start_block * block_size, ext.num_blocks * block_size)
                       for ext in op.dst_extents]
            if not extents or any(length == 0 or offset + length > size for offset, length in extents):
                raise ValueError(f"operation extent exceeds {part.partition_name} image")
            data = None
            if op.type not in (OP.ZERO, OP.DISCARD):
                length = sum(length for _, length in extents)
                data = memoryview(decompress(
                    op.type, payload.ReadDataBlob(op.data_offset, op.data_length), length
                ))
            pos = 0
            for offset, length in extents:
                img.seek(offset)
                if data is None:
                    while length:
                        chunk_size = min(length, len(zeros))
                        img.write(zeros[:chunk_size])
                        length -= chunk_size
                else:
                    img.write(data[pos:pos + length])
                    pos += length
        img.seek(0)
        digest = hashlib.sha256()
        for chunk in iter(lambda: img.read(1 << 20), b""):
            digest.update(chunk)
    if digest.hexdigest() != want:
        raise ValueError(f"{part.partition_name}.img hash {digest.hexdigest()} != payload {want}")


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    zip_path, out_dir, wanted = sys.argv[1], sys.argv[2], sys.argv[3:]
    if len(set(wanted)) != len(wanted) or any(not re.fullmatch(r"[A-Za-z0-9_]+", w) for w in wanted):
        raise SystemExit("Partition names must be distinct and contain only letters, digits, or underscores")
    try:
        with zipfile.ZipFile(zip_path) as z, z.open("payload.bin") as f:
            payload = update_payload.Payload(f)
            payload.Init()
            if not payload.IsFull():
                raise ValueError("payload is incremental; need a full OTA")
            block_size = payload.manifest.block_size
            if block_size <= 0:
                raise ValueError("invalid payload block size")
            parts = {p.partition_name: p for p in payload.manifest.partitions}
            missing = [w for w in wanted if w not in parts]
            if missing:
                raise ValueError(f"not in payload: {' '.join(missing)}")
            os.makedirs(out_dir, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".extract-", dir=out_dir) as staging:
                for name in wanted:
                    extract_partition(payload, parts[name], block_size, os.path.join(staging, f"{name}.img"))
                for name in wanted:
                    image = f"{name}.img"
                    os.replace(os.path.join(staging, image), os.path.join(out_dir, image))
                    info = parts[name].new_partition_info
                    print(f"  {image}  {info.size} bytes  sha256 {info.hash.hex()}  (matches payload)")
    except (OSError, ValueError, KeyError, EOFError, lzma.LZMAError, zipfile.BadZipFile) as exc:
        raise SystemExit(f"Cannot extract OTA images: {exc}") from exc


if __name__ == "__main__":
    main()
