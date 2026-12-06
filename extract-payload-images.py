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
import sys
import zipfile

TREE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(TREE, "system", "update_engine", "scripts"))
import update_payload  # noqa: E402
from update_payload import common  # noqa: E402

OP = common.OpType


def decompress(op_type, blob):
    if op_type == OP.REPLACE:
        return blob
    if op_type == OP.REPLACE_XZ:
        return lzma.decompress(blob)
    if op_type == OP.REPLACE_BZ:
        return bz2.decompress(blob)
    if op_type == OP.REPLACE_ZSTD:
        import zstandard  # only needed if a future payload uses zstd
        return zstandard.ZstdDecompressor().decompress(blob, max_output_size=1 << 31)
    raise SystemExit(f"unsupported operation {common.OpType.NAMES.get(op_type, op_type)}")


def main():
    if len(sys.argv) < 4:
        raise SystemExit(__doc__)
    zip_path, out_dir, wanted = sys.argv[1], sys.argv[2], sys.argv[3:]
    os.makedirs(out_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z, z.open("payload.bin") as f:
        payload = update_payload.Payload(f)
        payload.Init()
        if not payload.IsFull():
            raise SystemExit("payload is incremental; need a full OTA")
        bs = payload.manifest.block_size
        parts = {p.partition_name: p for p in payload.manifest.partitions}
        missing = [w for w in wanted if w not in parts]
        if missing:
            raise SystemExit(f"not in payload: {' '.join(missing)}")
        for name in wanted:
            part = parts[name]
            size = part.new_partition_info.size
            want = part.new_partition_info.hash.hex()
            out = os.path.join(out_dir, f"{name}.img")
            with open(out + ".tmp", "wb") as img:
                img.truncate(size)
                for op in part.operations:
                    if op.type in (OP.ZERO, OP.DISCARD):
                        data = None
                    else:
                        data = decompress(op.type, payload.ReadDataBlob(op.data_offset, op.data_length))
                    pos = 0
                    for ext in op.dst_extents:
                        n = ext.num_blocks * bs
                        img.seek(ext.start_block * bs)
                        img.write(b"\0" * n if data is None else data[pos:pos + n])
                        pos += n
            h = hashlib.sha256()
            with open(out + ".tmp", "rb") as img:
                for chunk in iter(lambda: img.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != want:
                os.remove(out + ".tmp")
                raise SystemExit(f"{name}.img hash {h.hexdigest()} != payload {want}")
            os.replace(out + ".tmp", out)
            print(f"  {name}.img  {size} bytes  sha256 {want}  (matches payload)")


if __name__ == "__main__":
    main()
