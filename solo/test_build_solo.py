# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""build-solo.py on a tiny filesystem. Run: python3 -m unittest solo/test_build_solo.py"""
import importlib.util
import subprocess
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("build_solo", Path(__file__).with_name("build-solo.py"))
solo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(solo)


class BuildSolo(unittest.TestCase):
    def test_android_switch_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree, img = Path(tmp) / "tree", Path(tmp) / "root.ext4"
            keep = "/usr/share/applications/org.froggerpro.ryucontrol.desktop"
            for path in (*solo.ANDROID_SWITCH, keep):
                f = tree / path.lstrip("/")
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("x")
            subprocess.run(["mkfs.ext4", "-q", "-d", tree, img, "8M"], check=True)
            solo.remove_android_switch(img)
            solo.run("e2fsck", "-fy", img, ok=(0, 1))
            for path in solo.ANDROID_SWITCH:
                self.assertIn("not found", solo.run("debugfs", "-R", f"stat {path}", img))
            self.assertNotIn("not found", solo.run("debugfs", "-R", f"stat {keep}", img))
            solo.remove_android_switch(img)     # already gone: still fine

    def test_old_startup_is_refused(self):
        """Images from before early boot learned about userdata would stop on a solo phone."""
        def fake(*cmd, **_):
            out = Path(cmd[-1])
            subprocess.run(["lz4", "-lqf", "-", out / "vendor_ramdisk00"], input=payload, check=True)
        lib = Path(__file__).resolve().parents[1] / "slotb-crypt/lib.sh"
        for payload, ok in ((lib.read_bytes(), True), (b"\nPART_NAME=ryu_linux\n", False)):
            with mock.patch.object(solo, "run", fake):
                if ok:
                    solo.require_solo_startup("x")
                else:
                    with self.assertRaisesRegex(SystemExit, "does not support solo"):
                        solo.require_solo_startup("x")

    def test_geometry_leaves_room_for_the_luks_header(self):
        names = "DISK_BLOCKS", "DISK_BYTES", "ROOT", "ROOT_BLOCKS", "ROOT_FS_BLOCKS"
        saved = {n: getattr(solo.L, n) for n in names}
        try:
            solo.set_geometry(solo.SOLO_BLOCKS)
            self.assertFalse(solo.L.has_shared())
            self.assertEqual((solo.L.ROOT_BLOCKS - solo.L.ROOT_FS_BLOCKS) * solo.L.BLOCK, 32 * 2**20)
            start, _ = solo.L.gpt_tables(solo.L.DISK_GUID)
            self.assertIn(uuid.UUID(solo.L.ROOT_GUID).bytes_le, start)
        finally:
            for n, v in saved.items():
                setattr(solo.L, n, v)

    def test_product_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "run" / "nethunter"
            src.mkdir(parents=True)
            (src / "PRODUCT.txt").write_text("Kali NetHunter Pro · FroggerPro\nKernel x\n")
            self.assertEqual(solo.product(src).splitlines()[0], "Kali NetHunter Pro SOLO (no Android) - FroggerPro")


if __name__ == "__main__":
    unittest.main()
