# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for frogger-build/make-field-usb-kit.py (`ryu-field-kit-v1`)."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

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

    def test_images_must_match_the_bundle_checksums(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t)
            # An image that SHA256SUMS does not list was copied without any check before.
            (lb / "pvmfw.img").write_bytes(b"unlisted")
            with self.assertRaisesRegex(kit.FieldKitError, "pvmfw.img is not listed"):
                kit.build_kit(t / "usb", linux_dir=lb)
            self.assertFalse((t / "usb/KaeruOS/field-kit").exists(), "a failed kit must not stay on the drive")
            (lb / "pvmfw.img").unlink()
            sums = (lb / "SHA256SUMS").read_text()
            (lb / "SHA256SUMS").write_text("".join(x + "\n" for x in sums.splitlines() if "simg" not in x))
            with self.assertRaisesRegex(kit.FieldKitError, "ryu_linux.simg is not listed"):
                kit.build_kit(t / "usb", linux_dir=lb)
            (lb / "SHA256SUMS").write_text(sums)

            # The file changes between the check and the copy: the copy itself must be compared.
            for name, split in (("boot.img", 3500), ("ryu_linux.simg", 3500)):
                good = (lb / name).read_bytes()
                real = kit._verify_linux_source_hashes

                def swap(folder, name=name, good=good):
                    hashes = real(folder)
                    (lb / name).write_bytes(good[:-1] + b"!")
                    return hashes
                with patch.object(kit, "_verify_linux_source_hashes", swap):
                    with self.assertRaisesRegex(kit.FieldKitError, "checksum mismatch"):
                        kit.build_kit(t / "usb", linux_dir=lb, split_mb=split)
                (lb / name).write_bytes(good)
            kit.build_kit(t / "usb", linux_dir=lb)

    def test_split_rootfs_is_compared_with_the_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            lb = _make_linux_bundle(t, sparse_blks=400)
            with self.assertRaisesRegex(kit.FieldKitError, "checksum mismatch"):
                kit._split_copy(lb / "ryu_linux.simg", t / "out", "ryu_linux.simg", 2**20, "0" * 64)
            with self.assertRaisesRegex(kit.FieldKitError, "more than 100 parts"):
                kit._split_copy(lb / "ryu_linux.simg", t / "out", "ryu_linux.simg", 8192, "0" * 64)

    def test_android_checksums_next_to_the_files_are_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            ad, ota = _make_android_dir(t)
            sidecar = ota.with_name(ota.name + ".sha256")
            sidecar.write_text(f"{'0' * 64}  {ota.name}\n")
            with self.assertRaisesRegex(kit.FieldKitError, "checksum mismatch"):
                kit.build_kit(t / "usb", android_ota=ota)
            sidecar.write_text(f"{hashlib.sha256(ota.read_bytes()).hexdigest()}  {ota.name}\n")
            kit.build_kit(t / "usb", android_ota=ota, label="ota")
            sums = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in sorted(ad.glob("*.img"))]
            (ad / "SHA256SUMS").write_text("".join(sums))
            kit.build_kit(t / "usb", android_images_dir=ad, label="imgs")
            (ad / "boot.img").write_bytes(b"other build")
            with self.assertRaisesRegex(kit.FieldKitError, "checksum mismatch"):
                kit.build_kit(t / "usb", android_images_dir=ad, label="bad")

    def test_fat32_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            ota = t / "big.zip"
            with ota.open("wb") as f:
                f.truncate(5 * 2**30)  # sparse; the real 1.0.10 OTA is 4.88 GiB
            with patch.object(kit, "_filesystem_of", return_value=("/media/usb", "vfat")):
                with self.assertRaisesRegex(kit.FieldKitError, "exFAT"):
                    kit.build_kit(t / "usb", android_ota=ota)
                kit.build_kit(t / "usb", linux_dir=_make_linux_bundle(t))
            with self.assertRaisesRegex(kit.FieldKitError, "4095"):
                kit.build_kit(t / "usb2", linux_dir=t / "linux-bundle", split_mb=4096)
            usage = shutil.disk_usage(t)._replace(free=1000)
            with patch.object(kit.shutil, "disk_usage", return_value=usage):
                with self.assertRaisesRegex(kit.FieldKitError, "not enough space"):
                    kit.build_kit(t / "usb2", linux_dir=t / "linux-bundle")

    def test_real_bundle_labels(self):
        """The files that combined-build-only.sh and solo/login_slot.py really write."""
        spec = importlib.util.spec_from_file_location("login_slot", FB / "solo/login_slot.py")
        slot = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(slot)
        for product, distro in (("Ryu Arch · FroggerPro\nArch Linux ARM\n", "arch"),
                                ("RyuKaeru NetHunter Pro · FroggerPro\nKali Rolling ARM64\n", "nethunter"),
                                ("Kali NetHunter Pro · FroggerPro\n", "nethunter"),
                                ("RyuKaeru Linux 13 · FroggerPro\nDebian ARM64\n", "debian")):
            with self.subTest(product=product), tempfile.TemporaryDirectory() as tmp:
                t = Path(tmp)
                lb = _make_linux_bundle(t, public_text="public\n")
                (lb / "PRODUCT.txt").write_text(product)
                simg = lb / "ryu_linux.simg"
                sums = (lb / "SHA256SUMS").read_text()
                old = simg.read_bytes()

                def fill(data):
                    new = old[:4096] + data + old[4096 + len(data):]
                    simg.write_bytes(new)
                    (lb / "SHA256SUMS").write_text(sums.replace(hashlib.sha256(old).hexdigest(),
                                                                hashlib.sha256(new).hexdigest()))
                fill(slot.empty_slot())
                with self.assertRaisesRegex(kit.FieldKitError, "unset login password"):
                    kit.build_kit(t / "usb", linux_dir=lb)
                fill(slot.filled_slot("$6$salt$" + "a" * 86))
                self.assertEqual(kit.verify_kit(kit.build_kit(t / "usb", linux_dir=lb))["linux"]["distro"], distro)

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
