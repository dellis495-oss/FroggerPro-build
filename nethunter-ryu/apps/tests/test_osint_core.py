# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for kaeru_osint_core."""
import base64
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import kaeru_osint_core as osint


def _fake_jpeg_with_exif(make: str = "KaeruCam", include_gps: bool = True) -> bytes:
    make_b = (make + "\x00").encode("ascii")
    ifd_count = 2 if include_gps else 1
    entries_start = 8 + 2
    after_ifd = entries_start + ifd_count * 12 + 4
    tiff = bytearray(b"II" + struct.pack("<HI", 42, 8))
    tiff += struct.pack("<H", ifd_count)
    # Tag 0x010F Make (ASCII)
    tiff += struct.pack("<HHII", 0x010F, 2, len(make_b), after_ifd)
    if include_gps:
        # Tag 0x8825 GPSInfoIFDPointer (LONG)
        tiff += struct.pack("<HHII", 0x8825, 4, 1, after_ifd + len(make_b))
    tiff += struct.pack("<I", 0)
    tiff += make_b
    payload = b"Exif\x00\x00" + bytes(tiff)
    return b"\xff\xd8\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload + b"\xff\xd9"


class OsintCoreTests(unittest.TestCase):
    def test_dork_render_and_compose(self):
        q, url = osint.render_dork('site:{t} intitle:"index of"', "example[.]com", "duckduckgo")
        self.assertIn("site:example.com", q)
        self.assertTrue(url.startswith("https://duckduckgo.com/?q="))
        cq, curl = osint.compose_dork("example.com", filetype="pdf", inurl="admin", exclude="staging", engine="github")
        self.assertIn("filetype:pdf", cq)
        self.assertIn("-staging", cq)
        self.assertTrue(curl.startswith("https://github.com/search?type=code&q="))

    def test_ioc_extractor_and_defang(self):
        sample = (
            "Seen hxxps[://]evil[.]example[.]com/drop from 203[.]0[.]113[.]42 and "
            "admin[@]evil[.]example[.]com CVE-2025-12345 AS64512 "
            "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        )
        iocs = osint.extract_iocs(sample)
        self.assertIn("https://evil.example.com/drop", iocs.urls)
        self.assertIn("203.0.113.42", iocs.ipv4s)
        self.assertIn("admin@evil.example.com", iocs.emails)
        self.assertIn("CVE-2025-12345", iocs.cves)
        self.assertIn("AS64512", iocs.asns)
        self.assertTrue(any(algo == "SHA-256" for algo, _ in iocs.hashes))
        plain = iocs.to_plain_text(defanged=True)
        self.assertIn("[.]", plain)

    def test_hash_ip_domain_jwt(self):
        h = osint.analyze_hash("a" * 64)
        self.assertIn("SHA-256", h["candidates"])
        ip_info = osint.analyze_ip("10.0.0.1")
        self.assertEqual(ip_info["scope"], "private")
        cidr = osint.analyze_ip("192.168.1.5/24")
        self.assertEqual(cidr["network"], "192.168.1.0/24")
        dom = osint.analyze_domain("https://user@xn--pple-43d.zip/login")
        self.assertTrue(dom["punycode"])
        self.assertTrue(any("userinfo" in w for w in dom["warnings"]))
        unwrapped = osint.unwrap_redirect_url("https://safelinks.example.com/?url=https%3A%2F%2Ftarget.example.org%2Fx")
        self.assertEqual(unwrapped, "https://target.example.org/x")

        hdr = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode()).rstrip(b"=").decode()
        pay = base64.urlsafe_b64encode(json.dumps({"sub": "alice", "exp": 100}).encode()).rstrip(b"=").decode()
        jwt = osint.analyze_jwt(f"{hdr}.{pay}.", now_epoch=200)
        self.assertEqual(jwt["alg"], "none")
        self.assertTrue(any("none" in w for w in jwt["warnings"]))
        self.assertTrue(any("EXPIRED" in w for w in jwt["warnings"]))

    def test_exif_analyzer(self):
        info = osint.analyze_exif_bytes(_fake_jpeg_with_exif("TestCam", include_gps=True))
        self.assertTrue(info["has_exif"])
        self.assertTrue(info["has_gps"])
        self.assertEqual(info["fields"].get("Make"), "TestCam")
        self.assertTrue(any("GPS" in w for w in info["warnings"]))

    def test_casebook_crypto_and_kcase_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cb = Path(tmp) / "casebook.enc"
            osint.save_casebook_file(cb, "Investigating 203.0.113.9", "strong-passphrase", iterations=1000)
            self.assertEqual(os.stat(cb).st_mode & 0o777, 0o600)
            self.assertEqual(osint.load_casebook_file(cb, "strong-passphrase"), "Investigating 203.0.113.9")
            with self.assertRaises(osint.OsintError):
                osint.load_casebook_file(cb, "wrong-passphrase")

            # Tamper refusal
            raw = bytearray(cb.read_bytes())
            raw[-1] ^= 0xFF
            cb.write_bytes(bytes(raw))
            with self.assertRaises(osint.OsintError):
                osint.load_casebook_file(cb, "strong-passphrase")

            # Symlink refusal
            link = Path(tmp) / "link.enc"
            link.symlink_to(cb)
            with self.assertRaises(osint.OsintError):
                osint.save_casebook_file(link, "x", "strong-passphrase", iterations=1000)

            # .kcase export/import via read-only kaeru_casebook
            bundle = Path(tmp) / "op1.kcase"
            osint.export_osint_kcase(bundle, "op-1", "Observed 198.51.100.7 CVE-2026-0001", "bundle-pw", iterations=1000)
            manifest, md = osint.import_osint_kcase(bundle, "bundle-pw", iterations=1000)
            self.assertEqual(manifest["case_id"], "op-1")
            self.assertIn("osint/casebook.md", md)
            self.assertIn("CVE-2026-0001", md)

    def test_cross_case_ioc_correlator_shared_vector(self):
        cases = {
            "case-a": (
                "Host 198.51.100.42 url https://c2.bad.example/api "
                "CVE-2025-12345 hash d41d8cd98f00b204e9800998ecf8427e "
                "mac aa-bb-cc-dd-ee-01"
            ),
            "case-b": (
                "Defanged hxxps[://]c2[.]bad[.]example/api and 198[.]51[.]100[.]42 "
                "seen with 203.0.113.9 and CVE-2025-12345"
            ),
            "case-c": "Unique only 192.0.2.5",
        }
        rep = osint.correlate_case_iocs(cases)
        self.assertEqual(rep["case_count"], 3)
        self.assertEqual(rep["overlap_count"], 4)
        self.assertEqual(osint.defang_ioc("url", "https://c2.bad.example/api"), "hxxps://c2[.]bad[.]example/api")
        self.assertEqual(osint.defang_ioc("ipv4", "198.51.100.42"), "198[.]51[.]100[.]42")
        md = osint.correlation_to_markdown(rep)
        self.assertIn("hxxps://c2[.]bad[.]example/api", md)
        self.assertIn("198[.]51[.]100[.]42", md)
        canon = osint.correlation_to_canonical_json(rep)
        self.assertTrue(canon.startswith('{"case_count":3,"overlap_count":4,"overlaps":['))


if __name__ == "__main__":
    unittest.main()
