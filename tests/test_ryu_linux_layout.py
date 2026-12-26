"""Offline tests for the 55 GiB ryu_linux slot b layout (no device, no donor image)."""
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

FB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FB))
import dualboot_bundle as bundle  # noqa: E402
import ryu_linux_layout as layout  # noqa: E402


class RyuLinuxLayout(unittest.TestCase):
    def test_geometry_matches_live_partition(self):
        # sda14 46972672-61390591 (4 KiB LBAs, 55 GiB) and the nested table slot b boots from.
        self.assertEqual(layout.DISK_BLOCKS, 61390591 - 46972672 + 1)
        self.assertEqual(layout.DISK_BYTES, 55 * 2**30)
        self.assertEqual(layout.BOOT, (2048, 124927))
        self.assertEqual(layout.ROOT, (124928, 7864319))
        self.assertEqual(layout.ROOT_BLOCKS, 7739392)
        self.assertEqual(layout.SHARED, (7864320, 14417914))
        self.assertEqual(layout.SHARED_BLOCKS, 6553595)
        self.assertEqual(layout.SHARED[0] * layout.BLOCK, 30 * 2**30)
        self.assertEqual(layout.SHARED_GUID, "db0e4ead-e2cc-5a47-92b5-17df8c645eb2")
        self.assertEqual(bundle.RYU_LINUX_BYTES, layout.DISK_BYTES)
        self.assertEqual(bundle.RYU_LINUX_PARTS,
                         [(layout.BOOT[0], layout.BOOT[1] - layout.BOOT[0] + 1),
                          (layout.ROOT[0], layout.ROOT_BLOCKS),
                          (layout.SHARED[0], layout.SHARED_BLOCKS)])
        out = subprocess.run([sys.executable, FB / "ryu_linux_layout.py", "--geometry"],
                             capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, [layout.BOOT_ID, layout.ROOT_ID, str(layout.ROOT_FS_BLOCKS)])
        out = subprocess.run([sys.executable, FB / "ryu_linux_layout.py", "--shared-geometry"],
                             capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, [layout.SHARED_GUID, str(layout.SHARED[0]), str(layout.SHARED_BLOCKS)])
        out = subprocess.run([sys.executable, FB / "ryu_linux_layout.py", "--bytes"],
                             capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual(out, [str(55 * 2**30)])

    def test_root_filesystem_leaves_room_for_the_luks_header(self):
        # cryptsetup reencrypt --encrypt --reduce-device-size 32M needs 32 MiB after the filesystem.
        self.assertEqual((layout.ROOT_BLOCKS - layout.ROOT_FS_BLOCKS) * layout.BLOCK, 32 * 2**20)

    def test_root_partition_guid_is_the_one_early_boot_looks_for(self):
        # /dev/loop0p2 on the phone has this PARTUUID.
        self.assertEqual(layout.ROOT_GUID, "dcc59e82-fc7e-5d53-99f0-b9864279c7aa")
        start, _ = layout.gpt_tables(layout.DISK_GUID)
        self.assertEqual(str(uuid.UUID(bytes_le=start[2 * 4096 + 128 + 16:2 * 4096 + 128 + 32])), layout.ROOT_GUID)

    def test_a_luks_header_is_recognised_in_either_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            for data, want in ((bytes(8192), False), (b"LUKS\xba\xbe\0\2" + bytes(8184), True),
                               (bytes(16384) + b"SKUL\xba\xbe\0\2" + bytes(100), True)):
                path = Path(tmp) / "p2"
                path.write_bytes(bytes(4096) + data)
                with path.open("rb") as f:
                    self.assertEqual(layout.has_luks_header(f, 4096), want)

    def test_repair_requires_a_known_plaintext_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "disk"
            offset = layout.ROOT[0] * layout.BLOCK
            with path.open("wb") as f:
                f.write(layout.gpt_tables(layout.DISK_GUID)[0])
                f.seek(offset + 1024)
                sb = bytearray(256)
                struct.pack_into("<I", sb, 4, layout.ROOT_FS_BLOCKS)
                struct.pack_into("<I", sb, 24, 2)
                sb[56:58] = b"\x53\xef"
                sb[104:120] = uuid.UUID(layout.ROOT_ID).bytes
                sb[120:129] = b"pmOS_root"
                f.write(sb)
                f.truncate(offset + 2**22 + layout.BLOCK)
            probes = list(layout.repair_probes(path))
            self.assertEqual([p[:2] for p in probes], [(0, 6), (layout.ROOT[0], 1025)])
            with path.open("r+b") as f:
                f.seek(offset + 2**22)
                f.write(b"SKUL\xba\xbe")
            with self.assertRaisesRegex(SystemExit, "encrypted bundle"):
                list(layout.repair_probes(path))

    def test_first_boot_rejects_invalid_ext4_geometry(self):
        lib = FB / "slotb-crypt/lib.sh"
        command = 'set -uo pipefail; . "$1"; blockdev() { echo "$capacity"; }; capacity=$3; has_room "$2"'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "metadata"
            for blocks, log, high, length, ok in (
                (1024, 2, 0, 1364, True), (1025, 2, 0, 1364, False),
                (0, 2, 0, 1364, False), (1024, 1, 0, 1364, False),
                (1024, 2, 1, 1364, False), (1024, 2, 0, 1363, False),
            ):
                data = bytearray(1364)
                for at, value in ((1028, blocks), (1048, log), (1360, high)):
                    struct.pack_into("<I", data, at, value)
                path.write_bytes(data[:length])
                result = subprocess.run(["bash", "-c", command, "test", lib, path, str(36 << 20)])
                self.assertEqual(result.returncode == 0, ok, (blocks, log, high, length))

    def test_header_read_errors_never_authorize_enrollment(self):
        lib = FB / "slotb-crypt/lib.sh"
        command = 'set -uo pipefail; . "$1"; cryptsetup() { return 1; }; root_state "$2"'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "truncated"
            for size in (0, 5, 16389, (1 << 22) + 5):
                with path.open("wb") as f:
                    f.truncate(size)
                state = subprocess.check_output(["bash", "-c", command, "test", lib, path], text=True)
                self.assertEqual(state.strip(), "damaged")

    def test_gpt_tables_are_valid(self):
        start, end = layout.gpt_tables(uuid.uuid5(uuid.NAMESPACE_URL, "test"))
        self.assertEqual(len(start), 6 * layout.BLOCK)
        self.assertEqual(len(end), 5 * layout.BLOCK)
        self.assertEqual(start[510:512], b"\x55\xaa")
        for header, table in ((start[4096:8192], start[8192:]), (end[16384:], end[:16384])):
            h = bytearray(header[:92])
            crc, = struct.unpack_from("<I", h, 16)
            struct.pack_into("<I", h, 16, 0)
            self.assertEqual(zlib.crc32(h), crc)
            self.assertEqual(struct.unpack_from("<I", header, 88)[0], zlib.crc32(table))
            parts = [struct.unpack_from("<QQ", table, n * 128 + 32) for n in range(4)]
            self.assertEqual(parts, [layout.BOOT, layout.ROOT, layout.SHARED, (0, 0)])
            self.assertEqual(table[:16], layout.TYPES[0].bytes_le)
            self.assertEqual(table[128:144], layout.TYPES[1].bytes_le)
            self.assertEqual(table[256:272], layout.TYPES[2].bytes_le)
            self.assertEqual(table[256 + 56:256 + 56 + 20], "ryu_shared".encode("utf-16le"))
        # Entry #2 on the real DISK_GUID carries SHARED_GUID.
        real_start, _ = layout.gpt_tables(layout.DISK_GUID)
        self.assertEqual(
            str(uuid.UUID(bytes_le=real_start[2 * 4096 + 2 * 128 + 16:2 * 4096 + 2 * 128 + 32])),
            layout.SHARED_GUID,
        )
        # Shrinking DISK_BLOCKS/ROOT (as slotb-crypt/live_test.py and build-solo.py do) omits p3.
        saved = layout.DISK_BLOCKS, layout.ROOT
        try:
            layout.DISK_BLOCKS = 200000
            layout.ROOT = (124928, layout.DISK_BLOCKS - 6)
            small_start, _ = layout.gpt_tables(layout.DISK_GUID)
            small_parts = [struct.unpack_from("<QQ", small_start[2 * 4096:], n * 128 + 32) for n in range(3)]
            self.assertEqual(small_parts, [layout.BOOT, layout.ROOT, (0, 0)])
        finally:
            layout.DISK_BLOCKS, layout.ROOT = saved

    def test_bundle_layout_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            self.assertEqual(bundle.layout(path), "super")
            self.assertEqual(bundle.root_image(path).name, "ryu-linux-rootfs.img")
            (path / "LAYOUT.txt").write_text("ryu_linux\n")
            self.assertEqual(bundle.root_image(path).name, "ryu_linux.img")
            (path / "LAYOUT.txt").write_text("other\n")
            with self.assertRaises(ValueError):
                bundle.layout(path)

    def test_build_and_flash_wiring(self):
        build = (FB / "combined-build-only.sh").read_text()
        self.assertIn('--layout=super|--layout=ryu_linux)', build)
        self.assertIn('ryu_linux_layout.py" --assemble', build)
        self.assertIn("VENDOR_DTB=$BT_DTB", build)
        self.assertIn("PMOS_ROOT_UUID=$ROOT_ID", build)
        flash = (FB / "flash-dualboot-clean.sh").read_text()
        self.assertLess(flash.index('slotb-crypt/ramdisk.py" --check'), flash.index('fb flash ryu_linux'))
        self.assertIn("partition-size:ryu_linux", flash)
        self.assertIn('fb flash ryu_linux "$RYU_DIR/ryu_linux.simg"', flash)
        self.assertIn("verify-ryu-linux.sh", flash)
        # In ryu_linux layout, super must not carry a ryu_rootfs.
        self.assertIn('if [[ $LAYOUT == super ]]; then\n    lp_args+=(', flash)
        verify = (FB / "verify-ryu-linux.sh").read_text()
        self.assertIn("Type REPAIR", verify)
        self.assertIn('packer=$FB/slotb-crypt/pack.sh', build)
        self.assertIn('bash "$packer" --build', build)
        pack = (FB / "slotb-crypt/pack.sh").read_text()
        self.assertIn('python3 "$ROOT/ramdisk.py"', pack)
        self.assertIn('--vendor_ramdisk "$work/vendor.lz4"', pack)
        self.assertIn('cmp "$RAMDISK" "$work/init-check/ramdisk"', pack)
        self.assertNotIn('empty_vendor_ramdisk', pack)
        for image in ("init_boot", "vendor_boot"):
            self.assertIn(f'--include_descriptors_from_image "$OUT/{image}.img"', pack)
        self.assertIn("PMOS_ROOT_UUID", pack)
        self.assertIn("VENDOR_DTB_SHA256", pack)

    def test_copy_sparse_keeps_every_data_byte(self):
        # Regression: buffered reads mixed with os.lseek lost data (corrupt root, 2026-12-17).
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "src", Path(tmp) / "dst"
            with src.open("wb") as f:
                f.truncate(64 * 2**20)
                # The real failure: 552960 bytes of data, a 4 KiB hole, then a long extent.
                f.write(os.urandom(552960))
                f.seek(557056)
                f.write(os.urandom(15 * 2**20))
                f.seek(40 * 2**20)
                f.write(os.urandom(2**20 + 777))
            with src.open("rb") as r, dst.open("wb+") as o:
                o.truncate(64 * 2**20 + 8192)
                layout.copy_sparse(r, o, 8192)
                o.flush()
                self.assertTrue(layout.same_data(r, o, 8192))
            a, b = src.read_bytes(), dst.read_bytes()
            self.assertEqual(a, b[8192:])
            self.assertEqual(b[:8192], bytes(8192))

    def test_simg_has_no_fill_chunks_and_round_trips(self):
        # Regression: the bootloader wrote img2simg FILL chunks (0xff bitmaps) as zeros.
        import os
        import struct
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            img, simg = Path(tmp) / "img", Path(tmp) / "img.simg"
            with img.open("wb") as f:
                f.truncate(16 * 2**20)
                f.write(os.urandom(8192))
                f.seek(2**20)
                f.write(b"\xff" * 65536)          # img2simg turns this into a FILL chunk
                f.seek(9 * 2**20 + 4096)
                f.write(os.urandom(3 * 2**20))
            layout.write_simg(img, simg, max_raw=2**20)
            raw = simg.read_bytes()
            magic, _, _, fh, ch, bs, blocks, count, _ = struct.unpack_from("<IHHHHIIII", raw)
            self.assertEqual((magic, fh, ch, bs, blocks), (layout.SPARSE_MAGIC, 28, 12, 4096, 4096))
            out, at, block = bytearray(16 * 2**20), 28, 0
            for _ in range(count):
                kind, _, n, total = struct.unpack_from("<HHII", raw, at)
                self.assertIn(kind, (layout.CHUNK_RAW, layout.CHUNK_DONT_CARE))
                if kind == layout.CHUNK_RAW:
                    out[block * 4096:(block + n) * 4096] = raw[at + 12:at + total]
                at += total
                block += n
            self.assertEqual((at, block), (len(raw), 4096))
            self.assertEqual(bytes(out), img.read_bytes())
            tool = Path(os.environ.get("ANDROID_ROOT", FB.parent)) / "out/host/linux-x86/bin/simg2img"
            if tool.exists():
                back = Path(tmp) / "back"
                subprocess.run([tool, simg, back], check=True)
                self.assertEqual(back.read_bytes(), img.read_bytes())


    def test_simg_extents_lists_raw_only_and_validates(self):
        import hashlib
        saved = layout.DISK_BLOCKS, layout.DISK_BYTES, layout.ROOT
        try:
            layout.DISK_BLOCKS = 4096
            layout.DISK_BYTES = 4096 * layout.BLOCK
            layout.ROOT = (512, 4090)
            with tempfile.TemporaryDirectory() as tmp:
                img, simg = Path(tmp) / "img", Path(tmp) / "img.simg"
                data1 = b"\x11" * (2 * layout.BLOCK)
                data2 = b"\x22" * (3 * layout.BLOCK)
                with img.open("wb") as f:
                    f.truncate(layout.DISK_BYTES)
                    f.write(data1)
                    f.seek(2048 * layout.BLOCK)
                    f.write(data2)
                layout.write_simg(img, simg, max_raw=2**20)
                extents = list(layout.simg_extents(simg))
                self.assertGreaterEqual(len(extents), 2)
                self.assertEqual(extents[0], (0, 0, 2, hashlib.sha256(data1).hexdigest()))
                for idx, first, count, digest in extents:
                    with img.open("rb") as f:
                        f.seek(first * layout.BLOCK)
                        self.assertEqual(hashlib.sha256(f.read(count * layout.BLOCK)).hexdigest(), digest)
                # Ensure a DONT_CARE hole sits between the first and last RAW extents.
                total_raw = sum(c for _, _, c, _ in extents)
                self.assertLess(total_raw, layout.DISK_BLOCKS)

                # Reject FILL chunk.
                bad_fill = Path(tmp) / "fill.simg"
                bad_fill.write_bytes(
                    struct.pack("<IHHHHIIII", layout.SPARSE_MAGIC, 1, 0, 28, 12,
                                layout.BLOCK, layout.DISK_BLOCKS, 1, 0)
                    + struct.pack("<HHIII", 0xCAC2, 0, layout.DISK_BLOCKS, 16, 0)
                )
                with self.assertRaisesRegex(SystemExit, "unexpected sparse chunk"):
                    list(layout.simg_extents(bad_fill))

                # Reject DONT_CARE overlapping p2's LUKS wipe prefix.
                bad_hole = Path(tmp) / "hole.simg"
                bad_hole.write_bytes(
                    struct.pack("<IHHHHIIII", layout.SPARSE_MAGIC, 1, 0, 28, 12,
                                layout.BLOCK, layout.DISK_BLOCKS, 1, 0)
                    + struct.pack("<HHII", layout.CHUNK_DONT_CARE, 0, layout.DISK_BLOCKS, 12)
                )
                with self.assertRaisesRegex(SystemExit, "LUKS header"):
                    list(layout.simg_extents(bad_hole))
        finally:
            layout.DISK_BLOCKS, layout.DISK_BYTES, layout.ROOT = saved


if __name__ == "__main__":
    unittest.main()
