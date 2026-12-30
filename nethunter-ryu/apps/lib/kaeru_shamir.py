# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Cross-OS GF(256) Shamir Secret Sharing (M-of-N recovery split, KSS1).

Field: standard Rijndael / AES GF(2^8) with irreducible polynomial 0x11B.
Wire format (100% byte-for-byte compatible with Android KaeruPass `ShamirSplit.kt`):
  ``KSS1|<set_id_8hex>|<threshold>-<total>|<share_idx>|<sha256_prefix_8hex>|<b64url_share_bytes>``

Rules:
  - ``2 <= threshold <= total <= 16``
  - ``1 <= share_idx <= total``
  - ``1 <= len(secret) <= 4096`` bytes
  - Canonical unpadded RFC 4648 base64url (no ``=``, no whitespace, canonical trailing bits)
  - ``sha256_prefix_8hex`` is the first 8 lowercase hex chars of ``SHA-256(secret)``
  - Combine fails closed on mismatched metadata, duplicates, insufficient shares,
    inconsistent extra shares, or SHA-256 prefix mismatch.
  - Production ``split()`` uses ``os.urandom``; ``split_deterministic()`` accepts
    explicit coefficients strictly for cross-OS test vectors.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import os
import re
from typing import Sequence

MAGIC = "KSS1"
MIN_THRESHOLD = 2
MAX_TOTAL = 16
MIN_SECRET_LEN = 1
MAX_SECRET_LEN = 4096
FIELD_POLY = 0x1B  # Lower 8 bits of 0x11B

_HEX8_RE = re.compile(r"^[0-9a-f]{8}$")
_POS_INT_RE = re.compile(r"^[1-9][0-9]{0,2}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class ShamirError(ValueError):
    """Raised when Shamir splitting, parsing, or combining fails validation."""


@dataclass(frozen=True)
class ShamirShare:
    set_id: str
    threshold: int
    total: int
    index: int
    sha256_prefix: str
    data: bytes

    def encode(self) -> str:
        _validate_params(self.threshold, self.total)
        if not (1 <= self.index <= self.total):
            raise ShamirError(f"Share index out of range: {self.index}")
        if not _HEX8_RE.fullmatch(self.set_id):
            raise ShamirError("set_id must be 8 lowercase hex chars")
        if not _HEX8_RE.fullmatch(self.sha256_prefix):
            raise ShamirError("sha256_prefix must be 8 lowercase hex chars")
        if not (MIN_SECRET_LEN <= len(self.data) <= MAX_SECRET_LEN):
            raise ShamirError(f"Share byte length out of range: {len(self.data)}")
        b64 = base64.urlsafe_b64encode(self.data).decode("ascii").rstrip("=")
        return f"{MAGIC}|{self.set_id}|{self.threshold}-{self.total}|{self.index}|{self.sha256_prefix}|{b64}"


def _zeroize(buf: bytearray | None) -> None:
    if buf is None:
        return
    for i in range(len(buf)):
        buf[i] = 0


def _gf_mul(a: int, b: int) -> int:
    """Multiply two bytes in GF(2^8) mod 0x11B without data-dependent branches."""
    res = 0
    x = a & 0xFF
    y = b & 0xFF
    for _ in range(8):
        res ^= x * (y & 1)
        x = ((x << 1) & 0xFF) ^ (FIELD_POLY * ((x >> 7) & 1))
        y >>= 1
    return res & 0xFF


def _gf_pow(base: int, exp: int) -> int:
    res = 1
    b = base & 0xFF
    e = exp
    while e > 0:
        if e & 1:
            res = _gf_mul(res, b)
        b = _gf_mul(b, b)
        e >>= 1
    return res


def _gf_inv(a: int) -> int:
    x = a & 0xFF
    if x == 0:
        raise ShamirError("Division by zero in GF(256)")
    # Fermat's Little Theorem in GF(2^8): a^(255-1) = a^254 = a^-1
    return _gf_pow(x, 254)


def _validate_params(threshold: int, total: int) -> None:
    if not isinstance(threshold, int) or isinstance(threshold, bool):
        raise ShamirError("Threshold must be an integer")
    if not isinstance(total, int) or isinstance(total, bool):
        raise ShamirError("Total must be an integer")
    if threshold < MIN_THRESHOLD:
        raise ShamirError(f"Threshold must be >= {MIN_THRESHOLD}")
    if total > MAX_TOTAL:
        raise ShamirError(f"Total shares must be <= {MAX_TOTAL}")
    if threshold > total:
        raise ShamirError("Threshold must be <= total shares")


def _sha256_prefix(secret: bytes) -> str:
    return hashlib.sha256(secret).hexdigest()[:8]


def _eval_poly(coeffs: Sequence[int], x: int) -> int:
    """Evaluate c[0] + c[1]*x + ... + c[k-1]*x^(k-1) in GF(256) using Horner's method."""
    acc = 0
    for c in reversed(coeffs):
        acc = _gf_mul(acc, x) ^ (c & 0xFF)
    return acc


def _lagrange_eval(points: Sequence[tuple[int, int]], x_target: int) -> int:
    """Interpolate Lagrange polynomial through ``points`` and evaluate at ``x_target``."""
    acc = 0
    n = len(points)
    for i in range(n):
        xi, yi = points[i]
        num = 1
        den = 1
        for j in range(n):
            if i == j:
                continue
            xj = points[j][0]
            num = _gf_mul(num, x_target ^ xj)
            den = _gf_mul(den, xi ^ xj)
        if den == 0:
            raise ShamirError("Duplicate share index encountered during interpolation")
        basis = _gf_mul(num, _gf_inv(den))
        acc ^= _gf_mul(yi, basis)
    return acc


def split_deterministic(
    secret: bytes,
    threshold: int,
    total: int,
    set_id_hex: str,
    coeffs: bytes,
) -> list[str]:
    """Deterministically split ``secret`` into ``KSS1`` share strings using explicit coefficients.

    ``coeffs`` must have exact length ``len(secret) * (threshold - 1)``, laid out row-major
    per secret byte: ``[c1, c2, ..., c_{t-1}]`` for byte 0, then byte 1, etc.
    Intended strictly for cross-OS test vectors. Use ``split()`` in production.
    """
    _validate_params(threshold, total)
    if not isinstance(secret, (bytes, bytearray)) or not (MIN_SECRET_LEN <= len(secret) <= MAX_SECRET_LEN):
        raise ShamirError(f"Secret length must be {MIN_SECRET_LEN}..{MAX_SECRET_LEN} bytes")
    sid = set_id_hex.lower() if isinstance(set_id_hex, str) else ""
    if not _HEX8_RE.fullmatch(sid):
        raise ShamirError("set_id_hex must be 8 lowercase hex characters")
    need = len(secret) * (threshold - 1)
    if not isinstance(coeffs, (bytes, bytearray)) or len(coeffs) != need:
        raise ShamirError(f"coeffs must be exactly {need} bytes")

    sec_bytes = bytes(secret)
    prefix = _sha256_prefix(sec_bytes)
    degree_minus_0 = threshold - 1
    share_bufs = [bytearray(len(sec_bytes)) for _ in range(total)]
    try:
        for b_idx, s_byte in enumerate(sec_bytes):
            base = b_idx * degree_minus_0
            poly = [s_byte]
            for c_idx in range(degree_minus_0):
                poly.append(coeffs[base + c_idx])
            for s_idx in range(1, total + 1):
                share_bufs[s_idx - 1][b_idx] = _eval_poly(poly, s_idx)
        return [
            ShamirShare(
                set_id=sid,
                threshold=threshold,
                total=total,
                index=s_idx,
                sha256_prefix=prefix,
                data=bytes(share_bufs[s_idx - 1]),
            ).encode()
            for s_idx in range(1, total + 1)
        ]
    finally:
        for buf in share_bufs:
            _zeroize(buf)


def split(secret: bytes | str, threshold: int, total: int) -> list[str]:
    """Split ``secret`` (bytes or UTF-8 string) into ``total`` shares with M-of-N ``threshold``."""
    _validate_params(threshold, total)
    sec_buf = bytearray(secret.encode("utf-8") if isinstance(secret, str) else secret)
    coeffs_buf = bytearray()
    try:
        if not (MIN_SECRET_LEN <= len(sec_buf) <= MAX_SECRET_LEN):
            raise ShamirError(f"Secret length must be {MIN_SECRET_LEN}..{MAX_SECRET_LEN} bytes")
        set_id = os.urandom(4).hex()
        coeffs_buf.extend(os.urandom(len(sec_buf) * (threshold - 1)))
        return split_deterministic(bytes(sec_buf), threshold, total, set_id, bytes(coeffs_buf))
    finally:
        _zeroize(sec_buf)
        _zeroize(coeffs_buf)


def parse_share(share_str: str) -> ShamirShare:
    """Strictly parse and validate a single ``KSS1`` share string."""
    if not isinstance(share_str, str):
        raise ShamirError("Share must be a string")
    raw = share_str.strip()
    parts = raw.split("|")
    if len(parts) != 6 or parts[0] != MAGIC:
        raise ShamirError("Malformed KSS1 share format")
    set_id, tt_str, idx_str, sha_prefix, b64 = parts[1], parts[2], parts[3], parts[4], parts[5]
    if not _HEX8_RE.fullmatch(set_id):
        raise ShamirError("Invalid KSS1 set_id")
    if not _HEX8_RE.fullmatch(sha_prefix):
        raise ShamirError("Invalid KSS1 sha256 prefix")
    if "-" not in tt_str:
        raise ShamirError("Invalid KSS1 threshold-total field")
    t_str, n_str = tt_str.split("-", 1)
    if not _POS_INT_RE.fullmatch(t_str) or not _POS_INT_RE.fullmatch(n_str):
        raise ShamirError("Invalid KSS1 threshold or total integer")
    if not _POS_INT_RE.fullmatch(idx_str):
        raise ShamirError("Invalid KSS1 share index")
    threshold = int(t_str)
    total = int(n_str)
    index = int(idx_str)
    _validate_params(threshold, total)
    if not (1 <= index <= total):
        raise ShamirError(f"Share index out of bounds: {index}")
    if not _B64URL_RE.fullmatch(b64):
        raise ShamirError("Share payload is not valid unpadded base64url")
    if (len(b64) % 4) == 1:
        raise ShamirError("Invalid unpadded base64url length")
    pad = "=" * ((4 - (len(b64) % 4)) % 4)
    try:
        data = base64.urlsafe_b64decode(b64 + pad)
    except Exception as exc:
        raise ShamirError("Failed to decode share base64url payload") from exc
    # Enforce canonical encoding (reject non-zero unused trailing bits).
    reencoded = base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")
    if reencoded != b64:
        raise ShamirError("Non-canonical base64url share encoding")
    if not (MIN_SECRET_LEN <= len(data) <= MAX_SECRET_LEN):
        raise ShamirError(f"Share payload length out of bounds: {len(data)}")
    return ShamirShare(
        set_id=set_id,
        threshold=threshold,
        total=total,
        index=index,
        sha256_prefix=sha_prefix,
        data=data,
    )


def combine(shares: Sequence[str]) -> bytes:
    """Reconstruct secret bytes from ``>= threshold`` valid ``KSS1`` share strings."""
    if not shares:
        raise ShamirError("No shares provided")
    parsed = [parse_share(s) for s in shares]
    ref = parsed[0]
    seen_indices: set[int] = set()
    for sh in parsed:
        if sh.set_id != ref.set_id:
            raise ShamirError("Shares belong to different set_ids")
        if sh.threshold != ref.threshold or sh.total != ref.total:
            raise ShamirError("Mismatched threshold/total across shares")
        if sh.sha256_prefix != ref.sha256_prefix:
            raise ShamirError("Mismatched sha256 prefix across shares")
        if len(sh.data) != len(ref.data):
            raise ShamirError("Mismatched share payload lengths")
        if sh.index in seen_indices:
            raise ShamirError(f"Duplicate share index: {sh.index}")
        seen_indices.add(sh.index)

    if len(parsed) < ref.threshold:
        raise ShamirError(f"Need at least {ref.threshold} shares, got {len(parsed)}")

    selected = parsed[: ref.threshold]
    extras = parsed[ref.threshold :]
    secret_len = len(ref.data)
    out = bytearray(secret_len)
    try:
        for b_idx in range(secret_len):
            pts = [(sh.index, sh.data[b_idx]) for sh in selected]
            out[b_idx] = _lagrange_eval(pts, 0)
            # Fail closed if any additional supplied share disagrees with the polynomial.
            for ex in extras:
                if _lagrange_eval(pts, ex.index) != ex.data[b_idx]:
                    raise ShamirError("Inconsistent extra share detected")
        result = bytes(out)
        if _sha256_prefix(result) != ref.sha256_prefix:
            raise ShamirError("Reconstructed secret failed SHA-256 prefix verification")
        return result
    finally:
        _zeroize(out)


def combine_text(shares: Sequence[str]) -> str:
    """Reconstruct a UTF-8 secret string from ``>= threshold`` valid ``KSS1`` shares."""
    raw = bytearray(combine(shares))
    try:
        return bytes(raw).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ShamirError("Reconstructed secret is not valid UTF-8") from exc
    finally:
        _zeroize(raw)
