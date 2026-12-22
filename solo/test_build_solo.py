# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""build-solo.py on a tiny filesystem. Run: python3 -m unittest solo/test_build_solo.py"""
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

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

    def test_product_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "run" / "nethunter"
            src.mkdir(parents=True)
            (src / "PRODUCT.txt").write_text("Kali NetHunter Pro · FroggerPro\nKernel x\n")
            self.assertEqual(solo.product(src).splitlines()[0], "Kali NetHunter Pro SOLO (no Android) - FroggerPro")


if __name__ == "__main__":
    unittest.main()
