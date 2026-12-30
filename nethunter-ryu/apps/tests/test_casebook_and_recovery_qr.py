# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for kaeru_casebook.py (.kcase) and LUKS2 recovery QR in kaeru_qr_core.py."""
from pathlib import Path
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_casebook as cb  # noqa: E402
import kaeru_qr_core as qr  # noqa: E402


class CasebookTests(unittest.TestCase):
    def test_pack_verify_unpack_roundtrip(self):
        pw = "casebook-passphrase-123"
        items = [
            {"kind": "camera_receipt", "path": "receipts/img1.json", "data": b'{"sha":"abc"}', "lat": 37.7, "lon": -122.4},
            {"kind": "osint", "path": "osint/dns.txt", "data": b"A 1.2.3.4\n"},
        ]
        blob = cb.pack_casebook_bytes("CASE-001", items, pw, origin="linux", created_at=1700000000, iterations=1000)
        self.assertEqual(blob[:8], b"KCASE1\x00\x00")
        manifest, files = cb.unpack_casebook_bytes(blob, pw, iterations=1000)
        self.assertEqual(manifest["case_id"], "CASE-001")
        self.assertEqual(len(manifest["items"]), 2)
        self.assertEqual(files["osint/dns.txt"], b"A 1.2.3.4\n")

        with self.assertRaises(cb.CasebookError):
            cb.unpack_casebook_bytes(blob, "wrong-password", iterations=1000)

        tampered = bytearray(blob)
        tampered[-1] ^= 0xFF
        with self.assertRaises(cb.CasebookError):
            cb.unpack_casebook_bytes(bytes(tampered), pw, iterations=1000)

        with tempfile.TemporaryDirectory() as d:
            kpath = Path(d) / "field.kcase"
            out = Path(d) / "unpacked"
            cb.pack_casebook(kpath, "CASE-002", items, pw, iterations=1000)
            self.assertEqual(stat.S_IMODE(kpath.stat().st_mode), 0o600)
            info = cb.verify_casebook(kpath, pw, iterations=1000)
            self.assertTrue(info["valid"])
            self.assertEqual(info["item_count"], 2)
            cb.unpack_casebook(kpath, out, pw, iterations=1000)
            self.assertEqual((out / "receipts/img1.json").read_bytes(), b'{"sha":"abc"}')

    def test_rejects_bad_kind_and_path_traversal(self):
        with self.assertRaises(cb.CasebookError):
            cb.pack_casebook_bytes("C", [{"kind": "exe", "path": "a.bin", "data": b"x"}], "pw", iterations=1000)
        with self.assertRaises(cb.CasebookError):
            cb.pack_casebook_bytes("C", [{"kind": "osint", "path": "../escape.txt", "data": b"x"}], "pw", iterations=1000)


class RecoveryQrTests(unittest.TestCase):
    def test_recovery_qr_roundtrip_and_history_exclusion(self):
        key = b"\x42" * 32
        uri = qr.format_luks_recovery_uri("ryu-shared", 1, key)
        parsed = qr.parse_luks_recovery_uri(uri)
        self.assertEqual(parsed["target"], "ryu-shared")
        self.assertEqual(parsed["slot"], 1)
        self.assertEqual(parsed["key_bytes"], key)
        self.assertTrue(parsed["sensitive"])

        payload = qr.parse(uri)
        self.assertEqual(payload.kind, "LUKS2 recovery")
        self.assertEqual(payload.risk, qr.HIGH)
        self.assertTrue(any(secret for _, _, secret in payload.fields))

        with tempfile.TemporaryDirectory() as d:
            hist = qr.History(Path(d) / "history.json")
            self.assertFalse(hist.add(payload))
            self.assertEqual(hist.items(), [])

        # Tampered CRC rejected
        bad_uri = uri[:-1] + ("0" if uri[-1] != "0" else "1")
        with self.assertRaises(qr.QrError):
            qr.parse_luks_recovery_uri(bad_uri)

        bad_payload = qr.parse(bad_uri)
        self.assertEqual(bad_payload.risk, qr.HIGH)
        self.assertTrue(any(secret for _, _, secret in bad_payload.fields))


if __name__ == "__main__":
    unittest.main()
