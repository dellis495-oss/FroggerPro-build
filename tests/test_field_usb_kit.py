# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for frogger-build/make-field-usb-kit.py (`ryu-field-kit-v1`)."""
import hashlib
import importlib.util
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

FB = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_field_usb_kit", FB / "make-field-usb-kit.py")
kit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(kit)


def _make_sparse(payload_bytes: int = 8192) -> bytes:
    # Minimal valid Android sparse v1.0 header + 1 RAW chunk
    blk_sz = 4096
    total_blks = max(1, (payload_bytes + blk_sz - 1) // blk_sz)
    body = b"\x42" * (total_blks * blk_sz)
    hdr = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, blk_sz, total_blks, 1, 0)
    chdr = struct.pack("<HHII", 0xCAC1, 0, total_blks, 12 + len(body))
    return hdr + chdr + body


def _make_linux_bundle(root: Path, *, public_text: str = "Distro: nethunter\nPassword: configured\n", sparse_blks: int = 2) -> Path:
    b = root / "linux-bundle"
    b.mkdir(parents=True)
    sums = []
    for name in ("boot.img", "init_boot.img", "vendor_boot.img", "dtbo.img", "vbmeta.img"):
        data = f"fake-{name}".encode() * 16
        (b / name).write_bytes(data)
        sums.append(f"{hashlib.sha256(data).hexdigest()}  {name}")
    simg = _make_sparse(sparse_blks * 4096)
    (b / "ryu_linux.simg").write_bytes(simg)
    sums.append(f"{hashlib.sha256(simg).hexdigest()}  ryu_linux.simg")
    (b / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    (b / "PUBLIC.txt").write_text(public_text)
    return b


def _make_android_dir(root: Path) -> tuple[Path, Path]:
    ad = root / "android-imgs"
    ad.mkdir()
    for name in ("boot.img", "init_boot.img", "recovery.img", "vbmeta.img"):
        (ad / name).write_bytes(f"android-{name}".encode() * 16)
    ota = root / "lineage-test.zip"
    ota.write_bytes(b"PK\x03\x04fake-ota-zip-data" * 32)
    return ad, ota


class FieldUsbKitTest(unittest.TestCase):
    def test_linux_kit_and_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t)
            out = t / "usb"
            kdir = kit.build_kit(out, linux_dir=lb, label="nethunter")
            self.assertEqual(kdir, out / "KaeruOS" / "field-kit-nethunter")
            man = kit.verify_kit(kdir)
            self.assertEqual(man["format"], "ryu-field-kit-v1")
            self.assertEqual(man["linux"]["distro"], "nethunter")
            self.assertEqual(man["linux"]["images"][-1]["partition"], "vbmeta")
            self.assertEqual(len(man["linux"]["rootfs_parts"]), 1)
            self.assertTrue((kdir / "SHA256SUMS").is_file())

    def test_fat32_split_kit(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            # Create sparse image larger than 1 MiB to force split with --split-mb 1
            lb = _make_linux_bundle(t, sparse_blks=400)  # ~1.6 MiB
            out = t / "usb"
            kdir = kit.build_kit(out, linux_dir=lb, split_mb=1)
            man = kit.verify_kit(kdir)
            parts = man["linux"]["rootfs_parts"]
            self.assertGreaterEqual(len(parts), 2)
            self.assertTrue(parts[0]["file"].endswith(".part00"))
            self.assertTrue(parts[1]["file"].endswith(".part01"))
            rejoined = b"".join((kdir / p["file"]).read_bytes() for p in parts)
            self.assertEqual(rejoined, (lb / "ryu_linux.simg").read_bytes())

    def test_dual_kit_android_order_and_ota(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t)
            ad, ota = _make_android_dir(t)
            out = t / "usb"
            kdir = kit.build_kit(out, linux_dir=lb, android_images_dir=ad, android_ota=ota, label="dual")
            man = kit.verify_kit(kdir)
            self.assertIn("linux", man)
            self.assertIn("android", man)
            parts = [i["partition"] for i in man["android"]["images"]]
            self.assertEqual(parts[-2:], ["recovery", "vbmeta"])
            self.assertEqual(man["android"]["ota_zip"]["file"], "android/ota.zip")

    def test_tamper_fails_verify(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t)
            kdir = kit.build_kit(t / "usb", linux_dir=lb)
            p = kdir / "linux" / "boot.img"
            p.write_bytes(b"X" + p.read_bytes()[1:])
            with self.assertRaises(kit.FieldKitError):
                kit.verify_kit(kdir)

    def test_unset_password_refused_unless_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t, public_text="Distro: arch\nLogin password: unset\n")
            with self.assertRaises(kit.FieldKitError):
                kit.build_kit(t / "usb1", linux_dir=lb)
            kdir = kit.build_kit(t / "usb2", linux_dir=lb, allow_unset_password=True)
            self.assertEqual(kit.verify_kit(kdir)["linux"]["distro"], "arch")

    def test_refuses_symlinks_traversal_and_forbidden_partitions(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t)
            # Forbidden partition
            (lb / "persist.img").write_bytes(b"nope")
            with self.assertRaises(kit.FieldKitError):
                kit.build_kit(t / "usb1", linux_dir=lb)
            (lb / "persist.img").unlink()

            # Symlink image
            (lb / "boot.img").unlink()
            (t / "real-boot").write_bytes(b"real")
            (lb / "boot.img").symlink_to(t / "real-boot")
            with self.assertRaises(kit.FieldKitError):
                kit.build_kit(t / "usb2", linux_dir=lb)

            # Traversal in manifest during verify
            lb2 = _make_linux_bundle(t / "b2")
            kdir = kit.build_kit(t / "usb3", linux_dir=lb2)
            man_path = kdir / "manifest.json"
            man = json.loads(man_path.read_text())
            man["linux"]["images"][0]["file"] = "../escape.img"
            man_path.write_text(json.dumps(man))
            with self.assertRaises(kit.FieldKitError):
                kit.verify_kit(kdir)

    def test_cli_verify_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t)
            r = subprocess.run(
                [sys.executable, str(FB / "make-field-usb-kit.py"), "--linux-dir", str(lb), "--out", str(t / "usb"), "--label", "cli"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("KIT_READY", r.stdout)
            kdir = t / "usb" / "KaeruOS" / "field-kit-cli"
            vr = subprocess.run(
                [sys.executable, str(FB / "make-field-usb-kit.py"), "--verify", str(kdir)],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("OK format=ryu-field-kit-v1", vr.stdout)


if __name__ == "__main__":
    unittest.main()
