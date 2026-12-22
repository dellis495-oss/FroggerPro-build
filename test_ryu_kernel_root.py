# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Run: python3 -m unittest test_ryu_kernel_root.py"""
import importlib.util
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("kernel_root", Path(__file__).with_name("ryu-kernel-root.py"))
K = importlib.util.module_from_spec(spec)
spec.loader.exec_module(K)


def entry(name, body=b"", mode=0o100644):
    return name, [1, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(name) + 1, 0], body


class KernelRoot(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.new = Path(tmp.name)
        (self.new / "vendor_dlkm").mkdir()
        (self.new / "vendor_dlkm/a.ko").write_bytes(b"new driver a")
        (self.new / "modules.dep").write_text("vendor_dlkm/a.ko:\nvendor_dlkm/b.ko: vendor_dlkm/a.ko\n")
        old = "usr/lib/modules/OLD"
        self.entries = [entry("init", b"#!/bin/sh\n", 0o100755), entry(old, mode=0o40755),
                        entry(f"{old}/vendor_dlkm", mode=0o40755), entry(f"{old}/vendor_dlkm/a.ko", b"old"),
                        entry(f"{old}/modules.dep", b"x")]

    def test_only_drivers_change(self):
        data, count = K.swap_initramfs(K.cpio_pack(self.entries), "OLD", "NEW", self.new)
        got = {name: body for name, _, body in K.cpio_entries(data)}
        self.assertEqual(count, 1)
        self.assertEqual(got["init"], b"#!/bin/sh\n")
        self.assertEqual(got["usr/lib/modules/NEW/vendor_dlkm/a.ko"], b"new driver a")
        self.assertFalse([n for n in got if "OLD" in n])

    def test_refuses_missing_driver_or_new_dependency(self):
        (self.new / "modules.dep").write_text("vendor_dlkm/a.ko: vendor_dlkm/b.ko\n")
        with self.assertRaises(SystemExit):
            K.swap_initramfs(K.cpio_pack(self.entries), "OLD", "NEW", self.new)
        (self.new / "vendor_dlkm/a.ko").unlink()
        with self.assertRaises(SystemExit):
            K.swap_initramfs(K.cpio_pack(self.entries), "OLD", "NEW", self.new)


if __name__ == "__main__":
    unittest.main()
