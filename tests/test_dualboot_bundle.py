"""Offline tests only. No device or filesystem image creation required."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FB))
import dualboot_bundle as bundle


class Dualboot(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_separate_selection(self):
        alpine = self.root / "images/ryu-linux-test"
        old = self.root / "a/debian"
        new = self.root / "b/debian"
        partial = self.root / "c/debian.partial"
        nh = self.root / "d/nethunter"
        nh_partial = self.root / "e/nethunter.partial"
        for index, folder in enumerate((alpine, partial, old, new, nh_partial, nh)):
            folder.mkdir(parents=True)
            manifest = folder / "SHA256SUMS"
            manifest.touch()
            os.utime(manifest, (index, index))
            if folder == partial:
                with self.assertRaises(ValueError):
                    bundle.select("debian", self.root, self.root)
            if folder == nh_partial:
                with self.assertRaises(ValueError):
                    bundle.select("nethunter", self.root, self.root)
        self.assertEqual(bundle.select("debian", self.root, self.root), new)
        self.assertEqual(bundle.select("nethunter", self.root, self.root), nh)
        self.assertEqual(bundle.select("alpine", self.root, self.root), alpine)

    def test_corruption(self):
        manifest = self.root / "SHA256SUMS"
        lines = []
        for name in bundle.IMAGES:
            file = self.root / (name + ".img")
            file.write_bytes(b"fixture")
            lines.append(hashlib.sha256(b"fixture").hexdigest() + "  " + file.name)
        manifest.write_text("\n".join(lines))
        bundle.verify_hashes(self.root)
        (self.root / "ryu-linux-rootfs.img").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            bundle.verify_hashes(self.root)
        manifest.write_text("\n".join(lines[1:]))
        with self.assertRaisesRegex(ValueError, "Missing checksums"):
            bundle.verify_hashes(self.root)

    def test_mismatch(self):
        with patch.object(bundle, "verify_hashes"), patch.object(bundle, "identify", return_value="alpine"), \
                patch.object(sys, "argv", ["bundle", "debian", ".", ".", "--directory", str(self.root)]):
            with self.assertRaisesRegex(ValueError, "Requested debian"):
                bundle.main()

    def test_default_stops_before_devices(self):
        fb = self.root / "frogger-build"
        fb.mkdir()
        script = fb / "flash-dualboot-clean.sh"
        script.write_bytes((FB / script.name).read_bytes())
        # The flash script reads the sda14 size from the layout tool next to it.
        (fb / "ryu_linux_layout.py").write_bytes((FB / "ryu_linux_layout.py").read_bytes())
        # Point the mocked selection at our private fixture.
        (fb / "dualboot_bundle.py").write_text(f'import sys; print(sys.argv[1]); print({str(fb)!r})')
        tools = self.root / "out/host/linux-x86/bin"
        tools.mkdir(parents=True)
        out = self.root / "out/target/product/FroggerPro"
        out.mkdir(parents=True)
        for name in "system system_ext product vendor odm system_dlkm vendor_dlkm".split():
            (out / (name + ".img")).write_bytes(bytes(32))
        (fb / "ryu-linux-rootfs.img").write_bytes(bytes(32))
        def stub(path, text):
            path.write_text("#!/bin/sh\n" + text + "\n")
            path.chmod(0o755)
        stub(fb / "flash-lineage.sh", 'test "$1" = --check')
        stub(tools / "avbtool", 'echo "Rollback Index: 42"; for i in boot recovery vbmeta_system vbmeta_vendor dtbo init_boot pvmfw vendor_boot; do echo "Partition Name: $i"; done')
        for tool in ("adb", "fastboot", "lpmake"):
            stub(tools / tool, 'touch "$MARKER"; exit 1')
        marker = self.root / "device-operation"
        env = dict(os.environ, PATH=f"{tools}:/usr/bin:/bin", MARKER=str(marker))
        for distro in ("--debian", "--nethunter", "--alpine"):
            result = subprocess.run(["bash", script, distro], env=env, capture_output=True, text=True, timeout=4)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Preflight PASSED", result.stdout)
            self.assertFalse(marker.exists())

    def test_argument_guards(self):
        # No actual Android tree or device tools in this fixture.
        fb = self.root / "frogger-build"
        fb.mkdir()
        script = fb / "flash-dualboot-clean.sh"
        script.write_bytes((FB / script.name).read_bytes())
        # The flash script reads the sda14 size from the layout tool next to it.
        (fb / "ryu_linux_layout.py").write_bytes((FB / "ryu_linux_layout.py").read_bytes())
        for args in ([], ["--wipe"], ["--debian", "--wipe"], ["--debian", "--alpine"],
                     ["--debian", "--nethunter"], ["--nethunter", "--alpine"],
                     ["--check", "--flash", "--alpine"], ["--ryu-dir"],
                     ["--debian", "--boot-linux", "--with-chroots"],
                     ["--nethunter", "--boot-linux", "--with-chroots"]):
            result = subprocess.run(["bash", script, *args], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PREFLIGHT FAIL", result.stderr)


if __name__ == "__main__":
    unittest.main()
