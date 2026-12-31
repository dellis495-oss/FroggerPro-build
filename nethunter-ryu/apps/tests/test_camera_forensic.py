# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for Kaeru Camera Forensic Chain-of-Custody Mode."""
import hashlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_camera_core as cam  # noqa: E402
import kaeru_casebook as cb  # noqa: E402


def _make_jpeg(*, with_exif: bool = False, with_iptc: bool = False, with_com: bool = False) -> bytes:
    """Build a minimal syntactically valid JPEG with optional metadata segments."""
    parts = [b"\xff\xd8"]
    # APP0 JFIF header (allowed)
    jfif = b"JFIF\x00\x01\x02\x00\x00\x01\x00\x01\x00\x00"
    parts.append(b"\xff\xe0" + (len(jfif) + 2).to_bytes(2, "big") + jfif)
    if with_exif:
        exif = b"Exif\x00\x00GPS_SECRET_DATA"
        parts.append(b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif)
    if with_iptc:
        iptc = b"Photoshop 3.0\x00IPTC"
        parts.append(b"\xff\xed" + (len(iptc) + 2).to_bytes(2, "big") + iptc)
    if with_com:
        comment = b"CameraSerial=12345"
        parts.append(b"\xff\xfe" + (len(comment) + 2).to_bytes(2, "big") + comment)
    # Minimal SOS segment + entropy data + EOI
    sos = b"\x01\x01\x00\x00\x3f\x00"
    parts.append(b"\xff\xda" + (len(sos) + 2).to_bytes(2, "big") + sos + b"\x00\x11\x22\xff\xd9")
    return b"".join(parts)


def test_jpeg_metadata_inspect_and_strip():
    dirty = _make_jpeg(with_exif=True, with_iptc=True, with_com=True)
    meta_dirty = cam.inspect_jpeg_metadata(dirty)
    assert meta_dirty["valid_jpeg"] is True
    assert meta_dirty["exif_scrubbed"] is False
    assert len(meta_dirty["found_markers"]) == 3

    clean = cam.strip_jpeg_metadata(dirty)
    assert b"GPS_SECRET_DATA" not in clean
    assert b"CameraSerial" not in clean
    meta_clean = cam.inspect_jpeg_metadata(clean)
    assert meta_clean["valid_jpeg"] is True
    assert meta_clean["exif_scrubbed"] is True
    assert meta_clean["found_markers"] == []

    # Fail-closed on non-JPEG or truncated bytes
    assert cam.inspect_jpeg_metadata(b"not a jpeg")["exif_scrubbed"] is False
    assert cam.inspect_jpeg_metadata(b"\xff\xd8\xff\xe1\x00\x50")["exif_scrubbed"] is False


def test_custody_receipt_canonical_and_hmac_verify():
    clean = _make_jpeg()
    receipt = cam.build_custody_receipt(
        clean,
        media_type="image/jpeg",
        timestamp_utc="2026-12-30T16:00:00Z",
        lens="wide",
        note="scene-1",
        hmac_key="seal-secret-key",
    )
    assert receipt["capture_sha256"] == hashlib.sha256(clean).hexdigest()
    assert receipt["exif_scrubbed"] is True
    assert receipt["byte_length"] == len(clean)
    assert "hmac_sha256" in receipt
    assert "gps" not in receipt

    ok, errs = cam.verify_custody_receipt(receipt, clean, hmac_key="seal-secret-key", require_hmac=True)
    assert ok is True and errs == []

    # Wrong HMAC key fails closed
    ok_bad_key, errs_bad_key = cam.verify_custody_receipt(receipt, clean, hmac_key="wrong-key")
    assert ok_bad_key is False and errs_bad_key

    # Tampered photo fails closed
    ok_bad_photo, _ = cam.verify_custody_receipt(receipt, clean + b"\x00", hmac_key="seal-secret-key")
    assert ok_bad_photo is False

    # Missing key when receipt is sealed fails closed
    ok_no_key, _ = cam.verify_custody_receipt(receipt, clean)
    assert ok_no_key is False

    # Claiming exif_scrubbed=True on dirty JPEG fails closed
    dirty = _make_jpeg(with_exif=True)
    forged = cam.build_custody_receipt(dirty, media_type="image/jpeg", exif_scrubbed=True)
    ok_forged, errs_forged = cam.verify_custody_receipt(forged, dirty)
    assert ok_forged is False and any("EXIF" in e for e in errs_forged)


def test_pack_and_verify_forensic_kcase(tmp_path):
    clean = cam.strip_jpeg_metadata(_make_jpeg(with_exif=True))
    out = tmp_path / "evidence.kcase"
    path, receipt = cam.pack_forensic_kcase(
        out,
        clean,
        "casebook-pw",
        lens="tele",
        hmac_key=b"my-hmac-key",
        timestamp_utc="2026-12-30T16:15:00Z",
        iterations=1000,
    )
    assert path == out
    assert (out.stat().st_mode & 0o777) == 0o600
    assert receipt["exif_scrubbed"] is True

    res = cam.verify_forensic_kcase(out, "casebook-pw", hmac_key=b"my-hmac-key", require_hmac=True, iterations=1000)
    assert res["valid"] is True and res["errors"] == []

    # Wrong HMAC key fails receipt verification
    res_bad = cam.verify_forensic_kcase(out, "casebook-pw", hmac_key=b"other", require_hmac=True, iterations=1000)
    assert res_bad["valid"] is False

    # Wrong passphrase raises CasebookError
    with pytest.raises(cb.CasebookError):
        cam.verify_forensic_kcase(out, "wrong-pw", iterations=1000)

    # Symlink destination refused
    link = tmp_path / "sym.kcase"
    link.symlink_to(out)
    with pytest.raises(cb.CasebookError):
        cam.pack_forensic_kcase(link, clean, "casebook-pw", iterations=1000)


def _make_jpeg_with_gps_and_sof() -> bytes:
    """Build JPEG with SOF0 dimensions (64x48), APP1 Exif containing TIFF GPS tag 0x8825, XMP, ICC, and COM."""
    parts = [b"\xff\xd8"]
    jfif = b"JFIF\x00\x01\x02\x00\x00\x01\x00\x01\x00\x00"
    parts.append(b"\xff\xe0" + (len(jfif) + 2).to_bytes(2, "big") + jfif)
    # Little-endian TIFF header + IFD0 with 1 entry: tag 0x8825 (GPSInfoIFDPointer)
    tiff = b"II" + (42).to_bytes(2, "little") + (8).to_bytes(4, "little")
    ifd0 = (1).to_bytes(2, "little") + (0x8825).to_bytes(2, "little") + (4).to_bytes(2, "little") + (1).to_bytes(4, "little") + (26).to_bytes(4, "little") + b"\x00\x00\x00\x00"
    exif = b"Exif\x00\x00" + tiff + ifd0 + b"SECRET_LAT_LON"
    parts.append(b"\xff\xe1" + (len(exif) + 2).to_bytes(2, "big") + exif)
    xmp = b"http://ns.adobe.com/xap/1.0/\x00<xmp/>"
    parts.append(b"\xff\xe1" + (len(xmp) + 2).to_bytes(2, "big") + xmp)
    icc = b"ICC_PROFILE\x00\x01\x01dummy"
    parts.append(b"\xff\xe2" + (len(icc) + 2).to_bytes(2, "big") + icc)
    com = b"Serial=ABC"
    parts.append(b"\xff\xfe" + (len(com) + 2).to_bytes(2, "big") + com)
    # SOF0: precision=8, height=48, width=64, 3 components
    sof0 = b"\x08" + (48).to_bytes(2, "big") + (64).to_bytes(2, "big") + b"\x03\x01\x11\x00\x02\x11\x01\x03\x11\x01"
    parts.append(b"\xff\xc0" + (len(sof0) + 2).to_bytes(2, "big") + sof0)
    sos = b"\x01\x01\x00\x00\x3f\x00"
    parts.append(b"\xff\xda" + (len(sos) + 2).to_bytes(2, "big") + sos + b"\x00\x11\x22\xff\xd9")
    return b"".join(parts)


def test_privacy_audit_and_scrub_diff():
    before = _make_jpeg_with_gps_and_sof()
    audit_before = cam.audit_jpeg_privacy(before)
    assert audit_before["valid_jpeg"] is True
    assert audit_before["dimensions"] == {"width": 64, "height": 48}
    assert audit_before["has_exif"] is True
    assert audit_before["has_xmp"] is True
    assert audit_before["has_gps_tag"] is True
    assert audit_before["has_icc"] is True
    assert audit_before["has_comment"] is True
    assert audit_before["privacy_clean"] is False
    # Never leak raw GPS bytes into audit dict
    assert "SECRET_LAT_LON" not in str(audit_before)

    after = cam.strip_jpeg_metadata(before)
    diff = cam.privacy_scrub_diff(before, after)
    assert diff["verdict"] == "CLEAN"
    assert diff["gps_tag_removed"] is True
    assert diff["dimensions_preserved"] is True
    assert diff["remaining_sensitive"] == []
    assert diff["bytes_removed"] > 0
    assert diff["after"]["has_icc"] is True  # ICC preserved

    dirty_diff = cam.privacy_scrub_diff(before, before)
    assert dirty_diff["verdict"] == "SENSITIVE_REMAINING"
    assert cam.privacy_scrub_diff(b"bad", after)["verdict"] == "INVALID_INPUT"


def test_redaction_chain_of_custody_linking():
    orig = _make_jpeg()
    redacted = _make_jpeg()  # clean payload representing redacted photo
    orig_sha = hashlib.sha256(orig).hexdigest()
    regions = [{"x": 120, "y": 40, "w": 80, "h": 60}, {"x": 10, "y": 10, "w": 30, "h": 20}]
    receipt = cam.build_custody_receipt(
        redacted,
        media_type="image/jpeg",
        timestamp_utc="2026-12-31T15:00:00Z",
        hmac_key="link-key",
        source_sha256=orig_sha,
        redacted_regions=regions,
    )
    assert receipt["source_sha256"] == orig_sha
    assert receipt["redacted_regions"] == [{"h": 20, "w": 30, "x": 10, "y": 10}, {"h": 60, "w": 80, "x": 120, "y": 40}]
    ok, errs = cam.verify_custody_receipt(receipt, redacted, hmac_key="link-key", require_hmac=True, expected_source_sha256=orig_sha)
    assert ok is True and errs == []
    ok_bad_src, _ = cam.verify_custody_receipt(receipt, redacted, hmac_key="link-key", expected_source_sha256="0" * 64)
    assert ok_bad_src is False
    # Backwards-compat: receipt without optional fields still omits them
    plain = cam.build_custody_receipt(orig, media_type="image/jpeg", timestamp_utc="2026-12-31T15:00:00Z")
    assert "source_sha256" not in plain and "redacted_regions" not in plain
    with pytest.raises(ValueError):
        cam.build_custody_receipt(redacted, source_sha256="not-a-sha")
    with pytest.raises(ValueError):
        cam.build_custody_receipt(redacted, redacted_regions=[{"x": -1, "y": 0, "w": 10, "h": 10}])
