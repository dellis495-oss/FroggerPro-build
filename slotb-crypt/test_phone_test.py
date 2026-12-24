# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""phone-test.sh runs as root on the owner's phone: it must match first start and touch only its own file."""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "phone-test.sh"


def flags(text):
    """The options that decide the format, from the --encrypt command."""
    command = re.search(r"--encrypt (.*?)\"\$", text.replace("\\\n", " "), re.S)[1]
    return command.split()


class PhoneTest(unittest.TestCase):
    def test_same_format_as_first_start(self):
        lib = (HERE / "lib.sh").read_text()
        pbkdf = re.search(r'^PBKDF="(.*)"$', lib, re.M)[1]
        self.assertEqual(flags(SCRIPT.read_text()), flags(lib.replace("$PBKDF", pbkdf)))

    def test_only_its_own_file(self):
        text = SCRIPT.read_text()
        self.assertNotRegex(text, r"sda|ryu_linux|ryu-root|by-name|by-partlabel|fastboot|reboot")
        self.assertEqual(set(re.findall(r"/dev/[\w/$]+", text)),
                         {"/dev/null", "/dev/urandom", "/dev/zero", "/dev/mapper/$MAP"})
        self.assertEqual(re.findall(r"rm -rf.*", text), ['rm -rf -- "$work"'])

    def test_does_nothing_by_default(self):
        with tempfile.TemporaryDirectory() as home:
            for args, code in (([], 0), (["--check"], 0), (["--run", "x"], 1), (["/dev/x"], 1)):
                result = subprocess.run(["bash", SCRIPT, *args], env={"PATH": "/usr/bin:/bin", "HOME": home},
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, code, result.stderr)
            self.assertEqual(list(Path(home).iterdir()), [])

    def screen(self, home, mode, boot, log):
        """Run one half of the screen check against a fake kernel log."""
        tools = Path(home) / "bin"
        tools.mkdir(exist_ok=True)
        (tools / "journalctl").write_text("#!/bin/sh\ncat <<'LOG'\n" + log + "\nLOG\n")
        (tools / "journalctl").chmod(0o755)
        (tools / "boot").write_text(boot + "\n")
        return subprocess.run(["bash", SCRIPT, mode], capture_output=True, text=True, timeout=5,
                              env={"PATH": f"{tools}:/usr/bin:/bin", "HOME": home, "BOOT_ID": str(tools / "boot")})

    def test_screen_check(self):
        old = "usb fine\n[drm:sde_cesta_resource_disable:878] [sde error]mode2 entry failed ret:-16"
        new = old + "\n[drm:sde_encoder_phys_vid] [sde error]ctl reset timeout"
        for boot, log, code, said in (("A", old, 0, "PASSED"), ("A", new, 1, "ctl reset timeout"),
                                      ("B", old, 1, "restarted"), ("A", "", 1, "sudo")):
            with tempfile.TemporaryDirectory() as home:
                early = self.screen(home, "--screen-end", "A", old)
                self.assertEqual(early.returncode, 1)
                self.assertIn("--screen-start first", early.stderr)
                start = self.screen(home, "--screen-start", "A", old)
                self.assertEqual(start.returncode, 0, start.stderr)
                for step in ("2 minutes", "5 times on battery", "5 times on the charger"):
                    self.assertIn(step, start.stdout)
                end = self.screen(home, "--screen-end", boot, log)
                self.assertEqual(end.returncode, code, end.stdout + end.stderr)
                self.assertIn(said, end.stdout + end.stderr)


if __name__ == "__main__":
    unittest.main()
