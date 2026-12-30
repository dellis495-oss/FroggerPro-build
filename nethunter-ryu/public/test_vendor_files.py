# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Run: python3 -m unittest test_vendor_files.py"""
import tempfile
import unittest
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from unittest import mock

loader = SourceFileLoader("vendor_files", str(Path(__file__).with_name("ryu-vendor-files")))
V = module_from_spec(spec_from_loader("vendor_files", loader))
loader.exec_module(V)


class Vendor(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp, self.calls = Path(tmp.name), []
        for name, value in (("BLOCK", self.tmp / "block"), ("WORK", self.tmp / "work"),
                            ("LOG", self.tmp / "state/log"), ("run", lambda *c, **k: self.calls.append(c)),
                            ("partition", lambda label: "/dev/sdx1"),
                            ("tables", lambda path: {"vendor_a": "0 8 linear /dev/sdx1 0"})):
            patch = mock.patch.object(V, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        V.BLOCK.mkdir()

    def device(self, number, name, size=8):
        folder = V.BLOCK / f"dm-{number}"
        (folder / "dm").mkdir(parents=True)
        (folder / "dm/name").write_text(name + "\n")
        (folder / "size").write_text(f"{size}\n")

    def test_uses_the_mapping_the_initramfs_made(self):
        self.device(6, "vendor_a")
        with V.vendor("_a"):
            pass
        self.assertFalse([c for c in self.calls if c[0] == "dmsetup"])
        self.assertIn("/dev/dm-6", self.calls[0])

    def test_maps_it_when_nobody_did(self):
        # 2026-12-22: before udev there is no /dev/mapper/NAME, only the kernel's /dev/dm-N.
        self.device(7, "vendor_a", size=0)          # Android's empty mapping is not usable
        self.device(8, "ryu-vendor_a")
        with V.vendor("_a"):
            pass
        self.assertIn("/dev/dm-8", next(c for c in self.calls if c[0] == "mount"))
        self.assertEqual([c[:2] for c in self.calls if c[0] == "dmsetup"], [("dmsetup", "create"), ("dmsetup", "remove")])

    def test_messages_are_kept(self):
        V.say("vendor_a: went wrong")
        self.assertIn("vendor_a: went wrong", V.LOG.read_text())

    def test_malformed_slot_table_bounds_rejected(self):
        import hashlib, struct
        raw = bytearray(256)
        struct.pack_into("<IHHI", raw, 0, V.HEADER_MAGIC, 0, 0, 128)
        struct.pack_into("<I", raw, 44, 64)
        body = bytes(64)
        raw[48:80] = hashlib.sha256(body).digest()
        # partition count=1, size=100 (> len(body)=64)
        struct.pack_into("<III", raw, 80, 0, 1, 100)
        struct.pack_into("<III", raw, 92, 0, 0, 24)
        raw[12:44] = hashlib.sha256(bytes(raw[:12]) + bytes(32) + bytes(raw[44:128])).digest()
        raw[128:192] = body
        self.assertEqual(V.read_slot(bytes(raw), "/dev/null"), {})


if __name__ == "__main__":
    unittest.main()
