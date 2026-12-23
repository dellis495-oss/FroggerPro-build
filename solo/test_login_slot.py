# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Login slot in a small sparse image. Run: python3 -m unittest solo/test_login_slot.py"""
import hashlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import login_slot as S  # noqa: E402
import ryu_linux_layout as L  # noqa: E402

HASH = "$6$abcdefgh$" + "x" * 86


class LoginSlot(unittest.TestCase):
    def setUp(self):
        self.b = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.b)
        self.raw = self.b / "userdata.img"
        self.make([S.CHUNK + 5 * S.BLOCK])

    def make(self, slots):
        with self.raw.open("wb") as f:
            f.truncate(3 * S.CHUNK)
            f.write(b"A" * S.BLOCK)
            f.seek(S.CHUNK)
            f.write(b"B" * 9 * S.BLOCK)
            for at in slots:
                f.seek(at)
                f.write(S.empty_slot().ljust(S.BLOCK, b"\0"))
        L.write_simg(self.raw, self.b / "userdata.simg")
        self.sums()

    def sums(self):
        data = self.raw.read_bytes()
        (self.b / "userdata.img.chunks").write_text("".join(
            f"{n} {hashlib.sha256(data[n * S.CHUNK:(n + 1) * S.CHUNK]).hexdigest()}\n" for n in range(3)))
        names = ["userdata.simg", "userdata.img.chunks"]
        out = subprocess.run(["sha256sum", *names], cwd=self.b, capture_output=True, text=True, check=True).stdout
        (self.b / "SHA256SUMS").write_text(out)

    def test_fill_updates_image_and_checksums(self):
        before = self.raw.read_bytes()
        S.fill(self.b, HASH)
        after, at = self.raw.read_bytes(), S.CHUNK + 5 * S.BLOCK
        self.assertEqual(after[at:at + S.SLOT], S.filled_slot(HASH))
        self.assertEqual(after[:at] + after[at + S.SLOT:], before[:at] + before[at + S.SLOT:])
        got = (self.b / "userdata.img.chunks").read_text(), (self.b / "SHA256SUMS").read_text()
        L.write_simg(self.raw, self.b / "again")
        self.assertEqual((self.b / "again").read_bytes(), (self.b / "userdata.simg").read_bytes())
        self.sums()
        self.assertEqual(got, ((self.b / "userdata.img.chunks").read_text(), (self.b / "SHA256SUMS").read_text()))
        with self.assertRaises(SystemExit):
            S.fill(self.b, HASH)

    def test_works_without_the_raw_image(self):
        self.raw.unlink()
        S.fill(self.b, HASH)
        subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=self.b, check=True)

    def test_dual_boot_bundle(self):
        (self.b / "userdata.img.chunks").unlink()
        for ext in ("img", "simg"):
            (self.b / f"userdata.{ext}").rename(self.b / f"ryu_linux.{ext}")
        out = subprocess.run(["sha256sum", "ryu_linux.img", "ryu_linux.simg"], cwd=self.b,
                             capture_output=True, text=True, check=True).stdout
        (self.b / "SHA256SUMS").write_text(out)
        S.fill(self.b, HASH)
        subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=self.b, check=True)
        L.write_simg(self.b / "ryu_linux.img", self.b / "again")
        self.assertEqual((self.b / "again").read_bytes(), (self.b / "ryu_linux.simg").read_bytes())

    def test_refuses(self):
        with self.assertRaises(SystemExit):
            S.fill(self.b, "plain-text")
        for slots in ([], [S.BLOCK, S.CHUNK], [S.CHUNK + 100]):
            self.make(slots)
            before = (self.b / "userdata.simg").read_bytes()
            with self.assertRaises(SystemExit):
                S.fill(self.b, HASH)
            self.assertEqual((self.b / "userdata.simg").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
