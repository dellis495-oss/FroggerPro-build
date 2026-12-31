#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline LUKS2 Recovery QR URI encoder/parser/validator (Shared Contract #27.5).

Format:
  ryu-luks-recovery://v1?target=<ryu-root|ryu-shared>&slot=<n>&key=<base32-no-pad>&crc=<8-hex-sha256-prefix>

All parsed recovery URIs carry ``sensitive=True`` and must NEVER be written to
plaintext QR history or logs.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
from pathlib import Path
import re
import sys
from typing import Sequence
from urllib.parse import parse_qs, urlencode, urlsplit

_APPS_LIB = Path(__file__).resolve().parents[1] / "nethunter-ryu" / "apps" / "lib"
if str(_APPS_LIB) not in sys.path:
    sys.path.insert(0, str(_APPS_LIB))
import kaeru_shamir  # noqa: E402

SCHEME = "ryu-luks-recovery"
VERSION = "v1"
VALID_TARGETS = frozenset(("ryu-root", "ryu-shared"))
MAX_SLOT = 31
MIN_KEY_BYTES = 16
MAX_KEY_BYTES = 128
_B32_RE = re.compile(r"^[A-Z2-7]+$")
_CRC_RE = re.compile(r"^[0-9a-f]{8}$")


class RecoveryQrError(ValueError):
    """Raised when a LUKS2 recovery URI or its parameters are invalid."""


def compute_crc(target: str, slot: int, key_b32: str) -> str:
    """First 8 lowercase hex characters of SHA-256 over ``target:slot:key_b32``."""
    return hashlib.sha256(f"{target}:{slot}:{key_b32}".encode("ascii")).hexdigest()[:8]


def encode_recovery_uri(target: str, slot: int, key_bytes: bytes) -> str:
    """Build a validated ``ryu-luks-recovery://v1?...`` URI from raw recovery key bytes."""
    if target not in VALID_TARGETS:
        raise RecoveryQrError(f"invalid target {target!r} (expected one of {sorted(VALID_TARGETS)})")
    if not isinstance(slot, int) or isinstance(slot, bool) or not (0 <= slot <= MAX_SLOT):
        raise RecoveryQrError(f"invalid keyslot {slot!r} (expected 0..{MAX_SLOT})")
    if not isinstance(key_bytes, (bytes, bytearray)) or not (MIN_KEY_BYTES <= len(key_bytes) <= MAX_KEY_BYTES):
        raise RecoveryQrError(f"key length must be {MIN_KEY_BYTES}..{MAX_KEY_BYTES} bytes")
    key_b32 = base64.b32encode(bytes(key_bytes)).decode("ascii").rstrip("=")
    crc = compute_crc(target, slot, key_b32)
    query = urlencode({"target": target, "slot": str(slot), "key": key_b32, "crc": crc})
    return f"{SCHEME}://{VERSION}?{query}"


def parse_recovery_uri(uri: str) -> dict:
    """Parse and verify a recovery URI. Always returns ``sensitive=True``."""
    if not isinstance(uri, str) or not uri.strip():
        raise RecoveryQrError("empty recovery URI")
    # The errors of these two parsers quote their input, which here is the key.
    try:
        parts = urlsplit(uri.strip())
        params = parse_qs(parts.query, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise RecoveryQrError("malformed recovery URI") from None
    if parts.scheme != SCHEME or parts.netloc != VERSION or parts.path not in ("", "/") or parts.fragment:
        raise RecoveryQrError("invalid recovery URI scheme or version")
    for required in ("target", "slot", "key", "crc"):
        vals = params.get(required)
        if not vals or len(vals) != 1:
            raise RecoveryQrError(f"missing or duplicate parameter: {required}")
    extra = set(params) - {"target", "slot", "key", "crc"}
    if extra:
        raise RecoveryQrError("unexpected parameter(s)")

    target = params["target"][0]
    if target not in VALID_TARGETS:
        raise RecoveryQrError("invalid target")

    slot_str = params["slot"][0]
    if not re.fullmatch(r"[0-9]{1,2}", slot_str):
        raise RecoveryQrError("invalid slot")
    slot = int(slot_str)
    if not (0 <= slot <= MAX_SLOT):
        raise RecoveryQrError(f"slot out of range: {slot}")

    key_b32 = params["key"][0]
    if not _B32_RE.fullmatch(key_b32):
        raise RecoveryQrError("key must be unpadded uppercase base32")
    crc = params["crc"][0].lower()
    if not _CRC_RE.fullmatch(crc):
        raise RecoveryQrError("crc must be 8 hex characters")

    expected_crc = compute_crc(target, slot, key_b32)
    if crc != expected_crc:
        raise RecoveryQrError("recovery URI CRC mismatch")

    padded = key_b32 + "=" * (-len(key_b32) % 8)
    try:
        key_bytes = base64.b32decode(padded, casefold=False)
    except Exception as exc:
        raise RecoveryQrError("invalid base32 key") from exc
    if not (MIN_KEY_BYTES <= len(key_bytes) <= MAX_KEY_BYTES):
        raise RecoveryQrError("decoded key length out of bounds")

    return {
        "v": 1,
        "target": target,
        "slot": slot,
        "key_b32": key_b32,
        "key_bytes": key_bytes,
        "crc": crc,
        "sensitive": True,
    }


def split_recovery_uri(uri: str, threshold: int, total: int) -> list[str]:
    """Validate a recovery URI and split it into M-of-N `KSS1` Shamir shares."""
    parsed = parse_recovery_uri(uri)
    raw = bytearray(uri.strip().encode("utf-8"))
    try:
        shares = kaeru_shamir.split(bytes(raw), threshold, total)
        return [s.encode() if hasattr(s, "set_id") else s for s in shares]
    except kaeru_shamir.ShamirError as exc:
        raise RecoveryQrError(str(exc)) from exc
    finally:
        for i in range(len(raw)):
            raw[i] = 0
        parsed["key_bytes"] = b""


def reconstruct_recovery_uri(shares: Sequence[str]) -> dict:
    """Recombine `KSS1` Shamir shares and verify the resulting recovery URI fail-closed."""
    clean = [s.strip() for s in shares if isinstance(s, str) and s.strip()]
    if not clean:
        raise RecoveryQrError("no shares provided")
    raw_buf: bytearray | None = None
    try:
        raw = kaeru_shamir.combine(clean)
        raw_buf = bytearray(raw)
        uri = raw_buf.decode("utf-8")
        info = parse_recovery_uri(uri)
        info["uri"] = uri
        return info
    except (kaeru_shamir.ShamirError, UnicodeDecodeError) as exc:
        raise RecoveryQrError(f"cannot reconstruct recovery URI: {exc}") from exc
    finally:
        if raw_buf is not None:
            for i in range(len(raw_buf)):
                raw_buf[i] = 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    gen = sub.add_parser("generate", help="Read raw or hex key from stdin and print recovery URI")
    gen.add_argument("--target", required=True, choices=sorted(VALID_TARGETS))
    gen.add_argument("--slot", required=True, type=int)
    gen.add_argument("--hex-stdin", action="store_true", help="Interpret stdin as hex-encoded key bytes")
    sub.add_parser("verify", help="Read recovery URI from stdin and validate its CRC and structure")
    sp = sub.add_parser("split", help="Split recovery URI from stdin into M-of-N KSS1 Shamir shares")
    sp.add_argument("--threshold", required=True, type=int)
    sp.add_argument("--total", required=True, type=int)
    rc = sub.add_parser("reconstruct", help="Reconstruct & verify recovery URI from KSS1 shares on stdin")
    rc.add_argument("--print-uri", action="store_true", help="Print reconstructed URI to stdout (sensitive!)")
    args = parser.parse_args(argv)

    try:
        if args.cmd == "generate":
            raw = sys.stdin.buffer.read()
            if args.hex_stdin:
                raw = bytes.fromhex(raw.decode("ascii").strip())
            print(encode_recovery_uri(args.target, args.slot, raw))
            return 0
        if args.cmd == "split":
            uri = sys.stdin.read().strip()
            for s in split_recovery_uri(uri, args.threshold, args.total):
                print(s)
            return 0
        if args.cmd == "reconstruct":
            info = reconstruct_recovery_uri(sys.stdin.read().splitlines())
            if args.print_uri:
                print(info["uri"])
            else:
                print(f"OK target={info['target']} slot={info['slot']} key_bytes={len(info['key_bytes'])} crc={info['crc']} sensitive=true")
            return 0
        uri = sys.stdin.read().strip()
        info = parse_recovery_uri(uri)
        print(f"OK target={info['target']} slot={info['slot']} key_bytes={len(info['key_bytes'])} crc={info['crc']} sensitive=true")
        return 0
    except (RecoveryQrError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
