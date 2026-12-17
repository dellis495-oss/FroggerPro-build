"""Pure metadata and argument checks. No build, device, mounts or images needed."""
import io
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import layout


class LayoutTests(unittest.TestCase):
    def test_sparse_and_raw(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "header"
            path.write_bytes(struct.pack("<I4H4I", 0xED26FF3A, 1, 0, 28, 12, 4096, 127, 1, 0))
            self.assertEqual(layout.expanded(path), 4096 * 127)
            path.write_bytes(b"x" * 28)
            self.assertEqual(layout.expanded(path), 28)
            path.write_bytes(b"short")
            with self.assertRaises(ValueError):
                layout.expanded(path)

    def test_round_up_and_reject_oversize(self):
        with patch.object(layout, "expanded", return_value=1):
            available = (layout.GROUP_MAX - len(layout.LOGICAL)) // layout.ALIGN * layout.ALIGN
            layout.check_size(Path("."), available)
            with self.assertRaises(ValueError):
                layout.check_size(Path("."), available + 1)

    def test_no_wrong_sector_size(self):
        with self.assertRaises(ValueError):
            layout.gpt(io.BytesIO(bytes(512) + b"EFI PART" + bytes(8192)))

    def test_safe_entrypoint(self):
        script = Path(__file__).resolve().parents[1] / "combined-build-only.sh"
        for args in ([], ["--plan"], ["--reuse-android"]):
            result = subprocess.run([script, *args], capture_output=True, text=True, check=True)
            self.assertIn("Debian 13", result.stdout)
        for arg in ("--wipe", "--publish", "--flash", "--boot-linux"):
            run = subprocess.run([script, arg], capture_output=True)
            self.assertNotEqual(run.returncode, 0)


if __name__ == "__main__":
    unittest.main()
