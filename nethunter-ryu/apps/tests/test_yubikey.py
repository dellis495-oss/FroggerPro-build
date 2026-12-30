# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for kaeru_yubikey.py and KPV2/KNV2 YubiKey composite KDF vaults."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_notes_core as notes_core  # noqa: E402
import kaeru_pass_core as pass_core  # noqa: E402
import kaeru_yubikey as yk  # noqa: E402


class YubiKeyTests(unittest.TestCase):
    def test_header_validation(self):
        ch = yk.new_challenge_hex()
        hdr = yk.YubiKeyHeader(serial="12345678", slot=2, challenge_hex=ch, mode="hmac-sha1-composite")
        self.assertEqual(yk.YubiKeyHeader.from_dict(hdr.to_dict()), hdr)
        for bad in (
            dict(serial="bad;id", slot=2, challenge_hex=ch, mode="hmac-sha1-composite"),
            dict(serial="123", slot=3, challenge_hex=ch, mode="hmac-sha1-composite"),
            dict(serial="123", slot=1, challenge_hex="abcd", mode="hmac-sha1-composite"),
            dict(serial="123", slot=1, challenge_hex=ch, mode="unknown"),
        ):
            with self.assertRaises(yk.YubiKeyError):
                yk.YubiKeyHeader(**bad)

    def test_detect_yubikeys_mocked(self):
        def runner(argv, timeout=15.0):
            if argv[0] == "ykman":
                return 0, "12345678\n87654321\n", ""
            if argv[0] == "fido2-token":
                return 0, "/dev/hidraw3: vendor=0x1050\n", ""
            if argv[0] == "lsusb":
                return 0, "Bus 001 Device 004: ID 1050:0407 Yubico\n", ""
            return 1, "", ""

        res = yk.detect_yubikeys(runner=runner, which=lambda name: f"/usr/bin/{name}")
        self.assertTrue(res["present"])
        self.assertEqual(res["serials"], ["12345678", "87654321"])
        self.assertEqual(res["fido2_devices"], ["/dev/hidraw3"])
        self.assertEqual(res["usb_count"], 1)

        empty = yk.detect_yubikeys(runner=runner, which=lambda _name: None)
        self.assertFalse(empty["present"])

    def test_challenge_response_and_zeroize(self):
        ch = "00" * 32
        expected = bytes.fromhex("ab" * 20)
        seen = []

        def runner(argv, timeout=20.0):
            seen.append(argv)
            return 0, expected.hex() + "\n", ""

        buf = yk.challenge_response(2, ch, serial="999", runner=runner, which=lambda _n: "/usr/bin/ykchalresp")
        self.assertEqual(bytes(buf), expected)
        self.assertEqual(seen[0], ["ykchalresp", "-2", "-x", "-s", "999", ch])
        yk.zeroize(buf)
        self.assertEqual(bytes(buf), b"\x00" * 20)

        with self.assertRaises(yk.YubiKeyError):
            yk.challenge_response(2, ch, runner=lambda *a, **k: (0, "deadbeef\n", ""), which=lambda _n: "/usr/bin/ykchalresp")

    def test_parse_oath_output(self):
        out = "GitHub:alice   123456\nAWS:root 98765432\nnoise line\n"
        parsed = yk.parse_oath_output(out)
        self.assertEqual(parsed, [{"label": "GitHub:alice", "code": "123456"}, {"label": "AWS:root", "code": "98765432"}])

    def test_composite_kdf_modes_and_vault_roundtrip(self):
        salt = b"\x01" * 16
        nonce = b"\x02" * 12
        resp = b"\xaa" * 20
        wrong_resp = b"\xbb" * 20

        k_plain = yk.derive_composite_key("secret-pass", salt, 1000, None)
        k_comp = yk.derive_composite_key("secret-pass", salt, 1000, resp, "hmac-sha1-composite")
        k_only = yk.derive_composite_key("", salt, 1000, resp, "hmac-sha1-only")
        self.assertEqual(len({k_plain, k_comp, k_only}), 3)

        hdr = yk.YubiKeyHeader(serial="12345678", slot=2, challenge_hex="cc" * 32, mode="hmac-sha1-composite")

        # KaeruPass KPV2 + KPV1 backward compat
        pv = pass_core.PassVault(name="YK", entries=[pass_core.PassEntry(title="SSH", password="pw")])
        blob_v2 = pass_core.encrypt_vault_yubikey(pv, "master-passphrase", hdr, resp, iterations=1000, salt=salt, nonce=nonce)
        self.assertEqual(blob_v2[:4], b"KPV2")
        self.assertEqual(pass_core.peek_vault_yubikey_header(blob_v2), hdr.to_dict())
        dec = pass_core.decrypt_vault(blob_v2, "master-passphrase", hmac_response=resp)
        self.assertEqual(dec.entries[0].title, "SSH")
        with self.assertRaises(ValueError):
            pass_core.decrypt_vault(blob_v2, "master-passphrase", hmac_response=None)
        with self.assertRaises(ValueError):
            pass_core.decrypt_vault(blob_v2, "master-passphrase", hmac_response=wrong_resp)

        blob_v1 = pass_core.encrypt_vault(pv, "master-passphrase", iterations=1000)
        self.assertIsNone(pass_core.peek_vault_yubikey_header(blob_v1))
        self.assertEqual(pass_core.decrypt_vault(blob_v1, "master-passphrase").entries[0].title, "SSH")

        # KaeruNotes KNV2 + KNV1 backward compat
        nv = notes_core.NotesVault(name="YK", notes=[notes_core.NoteEntry(title="Ops", body="secret")])
        nblob_v2 = notes_core.encrypt_notes_yubikey(nv, "master-passphrase", hdr, resp, iterations=1000, salt=salt, nonce=nonce)
        self.assertEqual(nblob_v2[:4], b"KNV2")
        self.assertEqual(notes_core.peek_notes_yubikey_header(nblob_v2), hdr.to_dict())
        self.assertEqual(notes_core.decrypt_notes(nblob_v2, "master-passphrase", hmac_response=resp).notes[0].body, "secret")
        with self.assertRaises(ValueError):
            notes_core.decrypt_notes(nblob_v2, "master-passphrase", hmac_response=wrong_resp)


if __name__ == "__main__":
    unittest.main()
