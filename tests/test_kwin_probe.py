# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""kwin-probe.sh without a phone: what it decides, and that a dry run starts nothing."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

PROBE = Path(__file__).resolve().parents[1] / "arch-ryu/kwin-probe.sh"


class KwinProbe(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.log = self.dir / "calls"
        for name in ("kwin_wayland", "gdbus", "systemd-run", "systemctl", "sudo", "konsole"):
            tool = self.dir / name
            tool.write_text(f'#!/bin/sh\necho "{name} $*" >> "{self.log}"\n')
            tool.chmod(0o755)
        self.icd = self.dir / "icd.json"
        self.icd.touch()

    def probe(self, *args, text=""):
        env = {"PATH": f"{self.dir}:/usr/bin:/bin", "RYU_ICD": str(self.icd)}
        return subprocess.run(["bash", str(PROBE), *args], env=env, input=text, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)

    def test_judge(self):
        for text, want in (("OpenGL renderer string: zink Vulkan 1.3(Turnip Adreno (TM) 722 (MESA_TURNIP))", "turnip"),
                           ("OpenGL renderer string: llvmpipe (LLVM 21)", "software"),
                           ("zink Vulkan 1.4(llvmpipe (LLVM 21) (MESA_LLVMPIPE))", "software"),
                           ("Compositing Type: QPainter", "software"), ("", "unknown")):
            self.assertEqual(self.probe("judge", text=text).stdout.strip(), want, text)

    def test_dry_run_starts_nothing(self):
        for mode in ("gpu", "gpu-full", "cpu"):
            result = self.probe(mode)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("nothing changed", result.stdout)
            self.assertEqual("KWIN_USE_BUFFER_AGE=0" in result.stdout, mode == "gpu-full")
            self.assertEqual("GALLIUM_DRIVER=zink" in result.stdout, mode != "cpu")
        self.assertFalse(self.log.exists())

    def test_missing_turnip_and_bad_input_stop(self):
        self.icd.unlink()
        result = self.probe("gpu", "--go")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MISSING", result.stdout)
        for args in (("gpu", "--seconds", "5"), ("gpu", "--seconds", "x"), ("nope",), ("gpu", "--bad")):
            self.assertNotEqual(self.probe(*args).returncode, 0, args)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()
