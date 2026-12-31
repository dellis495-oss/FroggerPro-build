# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Tests for slotb-crypt/recovery_qr.py and slotb-crypt/lib.sh YubiKey helpers."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import recovery_qr  # noqa: E402


class RecoveryQrTest(unittest.TestCase):
    def test_round_trip(self):
        key = bytes(range(32))
        uri = recovery_qr.encode_recovery_uri("ryu-root", 2, key)
        self.assertTrue(uri.startswith("ryu-luks-recovery://v1?"))
        self.assertNotIn("=", uri.split("key=", 1)[1].split("&", 1)[0])
        parsed = recovery_qr.parse_recovery_uri(uri)
        self.assertEqual(parsed["target"], "ryu-root")
        self.assertEqual(parsed["slot"], 2)
        self.assertEqual(parsed["key_bytes"], key)
        self.assertTrue(parsed["sensitive"])

    def test_rejects_bad_crc_and_params(self):
        key = b"\xab" * 24
        uri = recovery_qr.encode_recovery_uri("ryu-shared", 1, key)
        bad_crc = uri[:-1] + ("0" if uri[-1] != "0" else "1")
        with self.assertRaises(recovery_qr.RecoveryQrError):
            recovery_qr.parse_recovery_uri(bad_crc)
        for bad in (
            "",
            "https://example.com?target=ryu-root&slot=0&key=AAAA&crc=00000000",
            uri.replace("ryu-shared", "sda1"),
            uri.replace("slot=1", "slot=99"),
            uri + "&extra=1",
        ):
            with self.subTest(uri=bad), self.assertRaises(recovery_qr.RecoveryQrError):
                recovery_qr.parse_recovery_uri(bad)

    def test_rejects_short_key(self):
        with self.assertRaises(recovery_qr.RecoveryQrError):
            recovery_qr.encode_recovery_uri("ryu-root", 0, b"short")

    def test_cli_generate_and_verify(self):
        key = b"\x11\x22\x33\x44" * 8
        gen = subprocess.run(
            [sys.executable, str(HERE / "recovery_qr.py"), "generate", "--target", "ryu-root", "--slot", "3", "--hex-stdin"],
            input=key.hex(), text=True, capture_output=True, check=True,
        )
        ver = subprocess.run(
            [sys.executable, str(HERE / "recovery_qr.py"), "verify"],
            input=gen.stdout.strip(), text=True, capture_output=True, check=True,
        )
        self.assertIn("sensitive=true", ver.stdout)
        self.assertIn("target=ryu-root", ver.stdout)

    def test_errors_never_show_the_key(self):
        uri = recovery_qr.encode_recovery_uri("ryu-root", 1, bytes(range(32)))
        key = uri.split("key=")[1].split("&")[0]
        damaged = (uri.replace("key=", ""), uri.replace("key=", "key"), uri.replace("&key=", "&slot2="),
                   uri.replace("target=ryu-root", "target=" + key), uri.replace("slot=1", "slot=" + key),
                   uri.replace("slot=1", "slot=" + "9" * 5000), uri.replace("v1?", "[v1?"), f"&{key}&&" + uri)
        for bad in damaged:
            with self.subTest(bad=bad[:60]):
                for command in (["verify"], ["split", "--threshold", "2", "--total", "3"]):
                    out = subprocess.run([sys.executable, str(HERE / "recovery_qr.py"), *command],
                                         input=bad, text=True, capture_output=True)
                    self.assertEqual(out.returncode, 1)
                    self.assertNotIn(key, out.stdout + out.stderr)
                    self.assertNotIn("Traceback", out.stderr)
                with self.assertRaises(recovery_qr.RecoveryQrError):
                    recovery_qr.parse_recovery_uri(bad)

    def test_split_and_reconstruct_shamir(self):
        key = bytes(range(10, 42))
        uri = recovery_qr.encode_recovery_uri("ryu-shared", 4, key)
        shares = recovery_qr.split_recovery_uri(uri, threshold=3, total=5)
        self.assertEqual(len(shares), 5)
        self.assertTrue(all(s.startswith("KSS1|") for s in shares))

        # Reconstruct from any 3 shares
        info = recovery_qr.reconstruct_recovery_uri([shares[4], shares[1], shares[2]])
        self.assertEqual(info["uri"], uri)
        self.assertEqual(info["target"], "ryu-shared")
        self.assertEqual(info["slot"], 4)
        self.assertEqual(info["key_bytes"], key)
        self.assertTrue(info["sensitive"])

        # Less than threshold fails closed
        with self.assertRaises(recovery_qr.RecoveryQrError):
            recovery_qr.reconstruct_recovery_uri(shares[:2])

        # Tampered share fails closed
        bad = shares[0][:-1] + ("A" if shares[0][-1] != "A" else "B")
        with self.assertRaises(recovery_qr.RecoveryQrError):
            recovery_qr.reconstruct_recovery_uri([bad, shares[1], shares[2]])

        # CLI split / reconstruct
        sp = subprocess.run(
            [sys.executable, str(HERE / "recovery_qr.py"), "split", "--threshold", "2", "--total", "3"],
            input=uri, text=True, capture_output=True, check=True,
        )
        cli_shares = [ln for ln in sp.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(cli_shares), 3)
        rc = subprocess.run(
            [sys.executable, str(HERE / "recovery_qr.py"), "reconstruct"],
            input="\n".join([cli_shares[0], cli_shares[2]]) + "\n",
            text=True, capture_output=True, check=True,
        )
        self.assertIn("OK target=ryu-shared slot=4", rc.stdout)
        self.assertIn("sensitive=true", rc.stdout)


class SlotbYubiKeyHelperTest(unittest.TestCase):
    def test_yubikey_present_and_fail_closed_unlock(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            usb = t / "usb"
            usb.mkdir()
            conf = t / "yubikey.conf"
            chal = "a" * 64
            conf.write_text(f"SLOT=2\nCHALLENGE_HEX={chal}\nMODE=hmac-sha1-only\n")
            fake_yk = t / "ykchalresp"
            fake_yk.write_text("#!/bin/sh\necho " + "b" * 40 + "\n")
            fake_yk.chmod(0o755)

            env = dict(os.environ, SYS_USB=str(usb), YUBIKEY_CONF=str(conf), YKCHALRESP=str(fake_yk))
            # Absent -> returns 1
            r = subprocess.run(
                ["sh", "-c", f'. "{HERE / "lib.sh"}"; yubikey_present'],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(r.returncode, 0)

            # Present + matching fake try_passphrase -> returns 0
            (usb / "1-1").mkdir()
            (usb / "1-1/idVendor").write_text("1050\n")
            r = subprocess.run(
                ["sh", "-c", f'. "{HERE / "lib.sh"}"; ui_show() {{ :; }}; log() {{ :; }}; try_passphrase() {{ [ "${{#P}}" -eq 40 ]; }}; try_yubikey_unlock /dev/null'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)

            # Present + wrong passphrase -> fails closed and clears P
            r = subprocess.run(
                ["sh", "-c", f'. "{HERE / "lib.sh"}"; ui_show() {{ :; }}; log() {{ :; }}; try_passphrase() {{ return 2; }}; try_yubikey_unlock /dev/null; rc=$?; [ -z "$P" ] && exit $rc; exit 99'],
                env=env, capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 1)


if __name__ == "__main__":
    unittest.main()
