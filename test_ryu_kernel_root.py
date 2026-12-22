# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Run: python3 -m unittest test_ryu_kernel_root.py"""
import importlib.util
import shutil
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

    def test_refuses_driver_list_that_points_elsewhere(self):
        # 2026-12-22: the list named vendor_ramdisk copies, the initramfs held vendor_dlkm: stuck at the logo.
        (self.new / "modules.dep").write_text("vendor_ramdisk/a.ko:\n")
        with self.assertRaises(SystemExit):
            K.swap_initramfs(K.cpio_pack(self.entries), "OLD", "NEW", self.new)

    @unittest.skipUnless(shutil.which("depmod"), "needs depmod")
    def test_index_prefers_the_copies_the_initramfs_holds(self):
        modules = self.new / "root/usr/lib/modules/6.6.0-t"
        donor = next(Path("/usr/lib/modules").rglob("*.ko*"), None)
        if donor is None:
            self.skipTest("no driver on this computer")
        name = donor.name
        for folder in ("vendor_ramdisk", "vendor_dlkm"):
            (modules / folder).mkdir(parents=True)
            shutil.copyfile(donor, modules / folder / name)
        (self.new / "root/lib").symlink_to("usr/lib")
        K.index(self.new / "root", "6.6.0-t")
        self.assertEqual((modules / "modules.dep").read_text().split(":")[0], f"vendor_dlkm/{name}")


if __name__ == "__main__":
    unittest.main()
