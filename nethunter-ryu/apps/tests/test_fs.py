# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for shared safe-I/O helpers in kaeru_fs.py."""
import os
from pathlib import Path
import sys
import tempfile
import unittest

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import kaeru_fs as kfs


class KaeruFsTests(unittest.TestCase):
    def test_read_regular_bytes_happy_and_refusals(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "hello.bin"
            good.write_bytes(b"abc123")
            self.assertEqual(kfs.read_regular_bytes(good, 6), b"abc123")
            self.assertEqual(kfs.read_regular_bytes(good, 100), b"abc123")

            with self.assertRaises(kfs.FsError):
                kfs.read_regular_bytes(good, 5)
            with self.assertRaises(kfs.FsError):
                kfs.read_regular_bytes(good, -1)
            with self.assertRaises(kfs.FsError):
                kfs.read_regular_bytes(root, 1024)

            sym = root / "sym.bin"
            sym.symlink_to(good)
            with self.assertRaises(kfs.FsError):
                kfs.read_regular_bytes(sym, 1024)

            fifo = root / "pipe"
            os.mkfifo(fifo)
            with self.assertRaises(kfs.FsError):
                kfs.read_regular_bytes(fifo, 1024)

    def test_atomic_write_0600_and_symlink_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "sub" / "secret.bin"
            out = kfs.atomic_write_0600(target, b"classified")
            self.assertEqual(out, target)
            self.assertEqual(target.read_bytes(), b"classified")
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)

            # Overwrite succeeds atomically and preserves 0600
            kfs.atomic_write_0600(target, b"updated")
            self.assertEqual(target.read_bytes(), b"updated")
            self.assertEqual(os.stat(target).st_mode & 0o777, 0o600)

            # Symlink destination refused
            sym_dst = root / "sym_dst.bin"
            sym_dst.symlink_to(target)
            with self.assertRaises(kfs.FsError):
                kfs.atomic_write_0600(sym_dst, b"nope")

            # Symlink parent directory refused by default
            sym_dir = root / "sym_dir"
            sym_dir.symlink_to(root / "sub")
            with self.assertRaises(kfs.FsError):
                kfs.atomic_write_0600(sym_dir / "file.bin", b"nope")

            # No leftover .tmp files
            self.assertEqual([p.name for p in (root / "sub").glob("*.tmp")], [])

    def test_safe_rel_path(self):
        self.assertEqual(kfs.safe_rel_path("a/b/file.txt"), "a/b/file.txt")
        for bad in (
            "",
            "/etc/passwd",
            "../escape",
            "a/../b",
            "a/./b",
            "a//b",
            "a\\b",
            "a\x00b",
            "a\nb",
            "a\u202eb",
            "a\u2066b",
            "x" * 241,
        ):
            with self.assertRaises(kfs.FsError, msg=repr(bad)):
                kfs.safe_rel_path(bad)

    def test_zeroize_bytes(self):
        self.assertIsNone(kfs.zeroize_bytes(None))
        ba = bytearray(b"top-secret")
        kfs.zeroize_bytes(ba)
        self.assertEqual(bytes(ba), b"\x00" * 10)

        ba2 = bytearray(b"more-secret")
        mv = memoryview(ba2)
        kfs.zeroize_bytes(mv)
        self.assertEqual(bytes(ba2), b"\x00" * 11)

        with self.assertRaises(TypeError):
            kfs.zeroize_bytes(memoryview(b"immutable"))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
