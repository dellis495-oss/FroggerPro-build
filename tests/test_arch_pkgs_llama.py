# SPDX-License-Identifier: GPL-3.0-only
"""Kaeru Assistant's on-phone engine: the package builds only the program the app runs, for this phone's cores."""
from pathlib import Path
import re
import subprocess
import unittest

FB = Path(__file__).resolve().parents[1]
PKGBUILD = FB / "arch-ryu/pkgs/ryu-llama/PKGBUILD"


class RyuLlama(unittest.TestCase):
    def test_pkgbuild(self):
        text = PKGBUILD.read_text()
        subprocess.run(["bash", "-n", str(PKGBUILD)], check=True)
        self.assertRegex(text, r"sha256sums=\('[0-9a-f]{64}'\)")
        for flag in ("GGML_NATIVE=OFF", "LLAMA_OPENSSL=OFF", "LLAMA_BUILD_SERVER=OFF", "BUILD_SHARED_LIBS=OFF", "dotprod+i8mm"):
            self.assertIn(flag, text)
        # The phone's kernel does not offer SVE; a build that uses it would crash.
        self.assertIn("+nosve", text)

    def test_app_uses_this_program(self):
        core = (FB / "nethunter-ryu/apps/lib/kaeru_assistant_core.py").read_text()
        program = re.search(r'def local_program\(\):\n    return shutil.which\("([^"]+)"\)', core)[1]
        self.assertIn(f"${{pkgdir}}/usr/bin/{program}", PKGBUILD.read_text())
        self.assertIn("--needed ryu-llama", (FB / "nethunter-ryu/apps/bin/kaeru-assistant").read_text())

    def test_builder_knows_it(self):
        done = subprocess.run(["bash", str(FB / "arch-ryu/pkgs/build-ryu-pkgs.sh"), "--check", "--only", "ryu-llama"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
