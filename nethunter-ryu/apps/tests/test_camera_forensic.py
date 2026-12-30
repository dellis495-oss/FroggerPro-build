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
