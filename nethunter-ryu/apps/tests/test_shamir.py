# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
import itertools
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_shamir as shamir  # noqa: E402


def test_gf256_field_laws():
    assert shamir._gf_mul(0x57, 0x83) == 0xC1  # Classic AES FIPS-197 example
    assert shamir._gf_mul(0x57, 0x13) == 0xFE
    for a in range(1, 256):
        inv = shamir._gf_inv(a)
        assert shamir._gf_mul(a, inv) == 1
    assert shamir._gf_mul(0, 0xFF) == 0
    with pytest.raises(shamir.ShamirError):
        shamir._gf_inv(0)


def test_deterministic_cross_os_vector_3_of_5():
    secret = b"RyuKaeru-recovery-key-\x00\x80\xff"
    coeffs = bytes([(i * 37 + 13) & 0xFF for i in range(len(secret) * 2)])
    shares = shamir.split_deterministic(secret, 3, 5, "a1b2c3d4", coeffs)
    assert len(shares) == 5
    for s in shares:
        assert s.startswith("KSS1|a1b2c3d4|3-5|")
        assert "=" not in s
    # Every 3-of-5 combination reconstructs exact bytes
    for combo in itertools.combinations(shares, 3):
        assert shamir.combine(combo) == secret
    # All 5 shares also reconstruct
    assert shamir.combine(shares) == secret
    # Any 2 shares fail closed
    for combo in itertools.combinations(shares, 2):
        with pytest.raises(shamir.ShamirError, match="at least 3"):
            shamir.combine(combo)


def test_random_split_combine_bounds():
    for t, n in ((2, 2), (2, 5), (3, 5), (5, 16), (16, 16)):
        secret = b"field-secret-payload"
        shares = shamir.split(secret, t, n)
        assert len(shares) == n
        assert shamir.combine(shares[:t]) == secret
        assert shamir.combine(shares[-t:]) == secret

    # UTF-8 text roundtrip
    txt = "kaeru-日本語-🔐-passphrase"
    sh = shamir.split(txt, 2, 3)
    assert shamir.combine_text([sh[0], sh[2]]) == txt

    # Max length 4096 bytes & min length 1 byte
    big = bytes([i & 0xFF for i in range(4096)])
    assert shamir.combine(shamir.split(big, 2, 3)[:2]) == big
    assert shamir.combine(shamir.split(b"\x42", 2, 2)) == b"\x42"


def test_rejects_invalid_params_and_lengths():
    for bad_t, bad_n in ((1, 3), (0, 3), (4, 3), (2, 17), (17, 17)):
        with pytest.raises(shamir.ShamirError):
            shamir.split(b"abc", bad_t, bad_n)
    with pytest.raises(shamir.ShamirError):
        shamir.split(b"", 2, 3)
    with pytest.raises(shamir.ShamirError):
        shamir.split(b"x" * 4097, 2, 3)


def test_rejects_tamper_duplicates_mixed_and_padding():
    sh_a = shamir.split(b"secret-alpha-123", 2, 3)
    sh_b = shamir.split(b"secret-bravo-456", 2, 3)

    # Duplicate share
    with pytest.raises(shamir.ShamirError, match="Duplicate"):
        shamir.combine([sh_a[0], sh_a[0]])

    # Mixed sets
    with pytest.raises(shamir.ShamirError, match="set_ids"):
        shamir.combine([sh_a[0], sh_b[1]])

    # Tampered payload byte -> SHA-256 prefix check fails closed
    p = shamir.parse_share(sh_a[1])
    bad_data = bytes([p.data[0] ^ 0x01]) + p.data[1:]
    tampered = shamir.ShamirShare(p.set_id, p.threshold, p.total, p.index, p.sha256_prefix, bad_data).encode()
    with pytest.raises(shamir.ShamirError, match="SHA-256"):
        shamir.combine([sh_a[0], tampered])

    # Tampered extra share -> polynomial consistency check fails closed
    with pytest.raises(shamir.ShamirError, match="Inconsistent extra share"):
        shamir.combine([sh_a[0], sh_a[2], tampered])

    # Padding rejected
    with pytest.raises(shamir.ShamirError, match="base64url"):
        shamir.parse_share(sh_a[0] + "=")

    # Leading-zero index rejected
    parts = sh_a[0].split("|")
    parts[3] = "01"
    with pytest.raises(shamir.ShamirError):
        shamir.parse_share("|".join(parts))

    # Wrong magic rejected
    with pytest.raises(shamir.ShamirError):
        shamir.parse_share(sh_a[0].replace("KSS1|", "KSS2|", 1))
