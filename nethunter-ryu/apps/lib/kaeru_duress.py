# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Cross-OS dual-slot Duress / Decoy Vault envelope (KPV2 / KNV2).

Wire format is 100% byte-for-byte compatible with Android Kotlin:
  - KaeruPass: ``PassVaultCodec`` (magic ``b"KPV2"``)
  - KaeruNotes: ``NotesYubiKey`` / ``NotesVaultCodec`` (magic ``b"KNV2"``)

Envelope layout:
  ``magic(4) | header_len(4, BE uint32) | header_json(header_len) | slot0 | slot1``

Where ``header_json`` is compact, key-sorted UTF-8 JSON with ZERO plaintext indication
of duress or decoy configuration:
  ``{"iterations":N,"slots":[{"len":L0,"salt":"<b64 16B>"},{"len":L1,"salt":"<b64 16B>"}],"version":2}``
(plus optional ``"yubikey":{challenge_hex,mode,serial,slot}`` matching Contract #27).

Each slot on disk is:
  ``nonce(12) | aes_256_gcm_ct_and_tag(padded_inner_len + 16)``
so ``L = 12 + padded_inner_len + 16``.

Each slot is encrypted with AES-256-GCM using:
  - key = PBKDF2-HMAC-SHA256(ikm, slot_salt, iterations, dklen=32)
    (or Contract #27 composite key when ``yubikey`` header is present; same KDF for both slots)
  - nonce = slot_nonce (12 fresh random bytes per write; stored at the front of the slot)
  - AAD = ``header_bytes | uint8(slot_index) | slot_nonce(12)``
    (binds immutable header, slot position, and nonce; allows rotating a single slot's
    nonce in place without invalidating the sibling slot's authentication tag!)

Each slot's inner plaintext is padded to an identical block-aligned length:
  ``role(1) | payload_len(4, BE uint32) | payload(payload_len) | 0x00 * pad``
  - ``role == 0x01``: primary (real) vault (``is_duress = False``)
  - ``role == 0x02``: decoy (duress) vault (``is_duress = True``)

Security invariants:
  - Slot placement (0 vs 1) is randomized on seal unless explicitly specified for test vectors.
  - Both slots share identical KDF parameters and equal padded ciphertext lengths.
  - Unlock always attempts authentication on ALL slots (no early return timing leak) and
    raises a single uniform ValueError on failure.
  - Chaff mode fills the second slot with cryptographically random bytes of identical length
    so a non-duress dual-slot file is indistinguishable on disk from a duress-enabled file.
  - Single-slot updates rotate a fresh 12-byte GCM nonce while leaving the sibling slot
    and immutable header byte-for-byte identical.
  - Secret key/plaintext buffers are zeroized in ``finally`` blocks.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import os
import secrets
import struct
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import kaeru_yubikey as yk

VERSION_DUAL = 2
ROLE_PRIMARY = 0x01
ROLE_DECOY = 0x02
SALT_LEN = 16
NONCE_LEN = 12
TAG_LEN = 16
INNER_HEADER_LEN = 5  # role(1) + payload_len(4)
SLOT_BLOCK_SIZE = 512
MIN_SLOT_PLAINTEXT = 65_536
MAX_HEADER_BYTES = 65_536
MAX_SLOT_BYTES = 64 * 1024 * 1024
DEFAULT_ITERATIONS = 600_000
MIN_ITERATIONS = 1_000
MAX_ITERATIONS = 10_000_000
KEY_LEN = 32
SLOT_COUNT = 2


@dataclass(frozen=True)
class OpenResult:
    """Internal result from opening a dual-slot envelope."""

    payload: bytes
    is_duress: bool
    slot_index: int
    role: int
    iterations: int
    yubikey: dict[str, Any] | None = None
    dual_slot: bool = True


@dataclass(frozen=True)
class VaultOpenResult:
    """Structured result returned by ``decrypt_*_open`` / ``load_*_open``.

    Callers inspect ``is_duress`` internally to trigger silent panic actions without
    exposing any visible duress indicator in the UI.
    """

    vault: Any
    is_duress: bool
    has_dual_slots: bool
    format: str
    slot_index: int | None = None


def _uniform_auth_error(has_yubikey: bool = False) -> ValueError:
    if has_yubikey:
        return ValueError("Wrong passphrase, wrong YubiKey, or tampered vault")
    return ValueError("Wrong passphrase or tampered vault")


def _validate_magic(magic: bytes) -> None:
    if not isinstance(magic, (bytes, bytearray)) or len(magic) != 4:
        raise ValueError("Envelope magic must be 4 bytes")


def _validate_iterations(iterations: int) -> None:
    if not isinstance(iterations, int) or isinstance(iterations, bool):
        raise ValueError("Invalid PBKDF2 iteration count")
    if iterations < MIN_ITERATIONS or iterations > MAX_ITERATIONS:
        raise ValueError(f"Unsafe PBKDF2 iteration count: {iterations}")


def _validate_salt(salt: bytes) -> None:
    if len(salt) != SALT_LEN:
        raise ValueError("Invalid salt length")


def _validate_nonce(nonce: bytes) -> None:
    if len(nonce) != NONCE_LEN:
        raise ValueError("Invalid nonce length")


def _padded_inner_len(len_a: int, len_b: int = 0) -> int:
    raw = max(len_a, len_b) + INNER_HEADER_LEN
    # A slot cannot grow later without the other passphrase, so leave room for twice the content.
    target = max(raw, min(raw * 2, MAX_SLOT_BYTES), MIN_SLOT_PLAINTEXT)
    rem = target % SLOT_BLOCK_SIZE
    return target if rem == 0 else target + (SLOT_BLOCK_SIZE - rem)


def _frame_inner(role: int, payload: bytes, padded_len: int) -> bytearray:
    if role not in (ROLE_PRIMARY, ROLE_DECOY):
        raise ValueError("Invalid slot role")
    if len(payload) + INNER_HEADER_LEN > padded_len:
        raise ValueError("Payload exceeds padded slot length")
    if padded_len > MAX_SLOT_BYTES:
        raise ValueError("Slot payload exceeds maximum allowed size")
    buf = bytearray(padded_len)
    buf[0] = role
    struct.pack_into(">I", buf, 1, len(payload))
    buf[INNER_HEADER_LEN : INNER_HEADER_LEN + len(payload)] = payload
    return buf


def _unframe_inner(plaintext: bytes) -> tuple[int, bytes] | None:
    if len(plaintext) < INNER_HEADER_LEN:
        return None
    role = plaintext[0]
    if role not in (ROLE_PRIMARY, ROLE_DECOY):
        return None
    (payload_len,) = struct.unpack_from(">I", plaintext, 1)
    end = INNER_HEADER_LEN + payload_len
    if end > len(plaintext):
        return None
    for b in plaintext[end:]:
        if b != 0:
            return None
    return role, bytes(plaintext[INNER_HEADER_LEN:end])


def _derive_slot_key(
    passphrase: str,
    salt: bytes,
    iterations: int,
    hmac_response: bytes | bytearray | None,
    yk_hdr: yk.YubiKeyHeader | None,
) -> bytearray:
    if yk_hdr is not None:
        return bytearray(
            yk.derive_composite_key(
                passphrase,
                salt,
                iterations,
                hmac_response=hmac_response,
                mode=yk_hdr.mode,
            )
        )
    if not passphrase:
        raise ValueError("Passphrase must not be empty")
    return bytearray(hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_LEN))


def _normalize_yk_header(yubikey_header: Any | None) -> yk.YubiKeyHeader | None:
    if yubikey_header is None:
        return None
    raw = yubikey_header.to_dict() if hasattr(yubikey_header, "to_dict") else dict(yubikey_header)
    return yk.YubiKeyHeader.from_dict(raw)


def _encode_header(
    magic: bytes,
    iterations: int,
    slots_meta: list[dict[str, Any]],
    yk_hdr: yk.YubiKeyHeader | None = None,
) -> bytes:
    meta: dict[str, Any] = {
        "iterations": int(iterations),
        "slots": slots_meta,
        "version": VERSION_DUAL,
    }
    if yk_hdr is not None:
        meta["yubikey"] = yk_hdr.to_dict()
    meta_bytes = json.dumps(meta, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(meta_bytes) > MAX_HEADER_BYTES:
        raise ValueError("Envelope header metadata exceeds maximum size")
    return magic + struct.pack(">I", len(meta_bytes)) + meta_bytes


def _parse_header(blob: bytes, magic: bytes) -> tuple[bytes, dict[str, Any], int]:
    _validate_magic(magic)
    if len(blob) < 8 or blob[:4] != magic:
        raise ValueError("Invalid dual-slot vault envelope")
    (hdr_len,) = struct.unpack_from(">I", blob, 4)
    if hdr_len < 2 or hdr_len > MAX_HEADER_BYTES or 8 + hdr_len > len(blob):
        raise ValueError("Corrupted dual-slot vault header length")
    header_bytes = blob[: 8 + hdr_len]
    try:
        meta = json.loads(blob[8 : 8 + hdr_len].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Malformed dual-slot vault header") from exc
    if not isinstance(meta, dict):
        raise ValueError("Malformed dual-slot vault header")
    return header_bytes, meta, 8 + hdr_len


def _parse_slots(meta: dict[str, Any], blob: bytes, payload_offset: int) -> list[tuple[bytes, int, int]]:
    """Return list of ``(salt, start_offset, end_offset)`` for each slot blob (nonce+ct+tag)."""
    raw_slots = meta.get("slots")
    if not isinstance(raw_slots, list) or len(raw_slots) != SLOT_COUNT:
        raise ValueError("Dual-slot envelope must contain exactly 2 slots")
    parsed: list[tuple[bytes, int, int]] = []
    offset = payload_offset
    min_slot_len = NONCE_LEN + INNER_HEADER_LEN + TAG_LEN
    for entry in raw_slots:
        if not isinstance(entry, dict):
            raise ValueError("Malformed slot descriptor")
        try:
            salt = base64.b64decode(entry["salt"], validate=True)
            slot_len = int(entry["len"])
        except Exception as exc:
            raise ValueError("Invalid slot descriptor fields") from exc
        _validate_salt(salt)
        if slot_len < min_slot_len or slot_len > MAX_SLOT_BYTES:
            raise ValueError("Invalid slot length")
        end = offset + slot_len
        if end > len(blob):
            raise ValueError("Truncated dual-slot vault ciphertext")
        parsed.append((salt, offset, end))
        offset = end
    if offset != len(blob):
        raise ValueError("Unexpected trailing data in dual-slot vault")
    return parsed


def is_dual_slot_envelope(blob: bytes, magic: bytes) -> bool:
    """Return True if ``blob`` has a dual-slot KPV2/KNV2 header."""
    if len(blob) < 8 or len(magic) != 4 or blob[:4] != magic:
        return False
    try:
        _, meta, _ = _parse_header(blob, magic)
    except ValueError:
        return False
    slots = meta.get("slots")
    return isinstance(slots, list) and len(slots) == SLOT_COUNT


def peek_envelope_yubikey(blob: bytes, magic: bytes) -> dict[str, Any] | None:
    """Return the optional ``yubikey`` header dict from either single-slot or dual-slot KPV2/KNV2."""
    if len(blob) < 8 or len(magic) != 4 or blob[:4] != magic:
        return None
    _, meta, _ = _parse_header(blob, magic)
    yk_raw = meta.get("yubikey")
    return yk_raw if isinstance(yk_raw, dict) else None


def seal_dual_slot(
    magic: bytes,
    primary_payload: bytes,
    primary_passphrase: str,
    decoy_payload: bytes,
    decoy_passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    yubikey_header: Any | None = None,
    hmac_response: bytes | bytearray | None = None,
    swap: bool | None = None,
    salt0: bytes | None = None,
    nonce0: bytes | None = None,
    salt1: bytes | None = None,
    nonce1: bytes | None = None,
) -> bytes:
    """Seal primary and decoy payloads into an indistinguishable 2-slot envelope."""
    _validate_magic(magic)
    _validate_iterations(iterations)
    if not primary_passphrase or not decoy_passphrase:
        raise ValueError("Both real and decoy passphrases must be non-empty")
    if primary_passphrase == decoy_passphrase:
        raise ValueError("Decoy passphrase must differ from primary passphrase")
    yk_hdr = _normalize_yk_header(yubikey_header)
    if yk_hdr is not None and hmac_response is None:
        raise ValueError("YubiKey response required when sealing a YubiKey-bound vault")

    s0 = salt0 if salt0 is not None else os.urandom(SALT_LEN)
    n0 = nonce0 if nonce0 is not None else os.urandom(NONCE_LEN)
    s1 = salt1 if salt1 is not None else os.urandom(SALT_LEN)
    n1 = nonce1 if nonce1 is not None else os.urandom(NONCE_LEN)
    _validate_salt(s0)
    _validate_nonce(n0)
    _validate_salt(s1)
    _validate_nonce(n1)

    padded_len = _padded_inner_len(len(primary_payload), len(decoy_payload))
    slot_len = NONCE_LEN + padded_len + TAG_LEN

    do_swap = bool(secrets.randbits(1)) if swap is None else bool(swap)
    if do_swap:
        specs = (
            (ROLE_DECOY, decoy_payload, decoy_passphrase, s0, n0),
            (ROLE_PRIMARY, primary_payload, primary_passphrase, s1, n1),
        )
    else:
        specs = (
            (ROLE_PRIMARY, primary_payload, primary_passphrase, s0, n0),
            (ROLE_DECOY, decoy_payload, decoy_passphrase, s1, n1),
        )

    slots_meta = [
        {"len": slot_len, "salt": base64.b64encode(spec[3]).decode("ascii")}
        for spec in specs
    ]
    header_bytes = _encode_header(magic, iterations, slots_meta, yk_hdr)

    slot_blobs: list[bytes] = []
    for idx, (role, payload, pw, salt, nonce) in enumerate(specs):
        key_buf = _derive_slot_key(pw, salt, iterations, hmac_response, yk_hdr)
        inner_buf = _frame_inner(role, payload, padded_len)
        aad = header_bytes + struct.pack(">B", idx) + nonce
        try:
            ct = AESGCM(bytes(key_buf)).encrypt(nonce, bytes(inner_buf), aad)
            slot_blobs.append(nonce + ct)
        finally:
            yk.zeroize(key_buf)
            yk.zeroize(inner_buf)

    return header_bytes + slot_blobs[0] + slot_blobs[1]


def seal_chaff_slot(
    magic: bytes,
    primary_payload: bytes,
    primary_passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    yubikey_header: Any | None = None,
    hmac_response: bytes | bytearray | None = None,
    swap: bool | None = None,
    salt0: bytes | None = None,
    nonce0: bytes | None = None,
    salt1: bytes | None = None,
    nonce1: bytes | None = None,
    chaff_bytes: bytes | None = None,
) -> bytes:
    """Seal a primary vault alongside an indistinguishable random chaff slot."""
    _validate_magic(magic)
    _validate_iterations(iterations)
    if not primary_passphrase:
        raise ValueError("Passphrase must not be empty")
    yk_hdr = _normalize_yk_header(yubikey_header)
    if yk_hdr is not None and hmac_response is None:
        raise ValueError("YubiKey response required when sealing a YubiKey-bound vault")

    s0 = salt0 if salt0 is not None else os.urandom(SALT_LEN)
    n0 = nonce0 if nonce0 is not None else os.urandom(NONCE_LEN)
    s1 = salt1 if salt1 is not None else os.urandom(SALT_LEN)
    n1 = nonce1 if nonce1 is not None else os.urandom(NONCE_LEN)
    _validate_salt(s0)
    _validate_nonce(n0)
    _validate_salt(s1)
    _validate_nonce(n1)

    padded_len = _padded_inner_len(len(primary_payload), 0)
    slot_len = NONCE_LEN + padded_len + TAG_LEN
    chaff = chaff_bytes if chaff_bytes is not None else os.urandom(slot_len)
    if len(chaff) != slot_len:
        raise ValueError("Invalid chaff length")

    do_swap = bool(secrets.randbits(1)) if swap is None else bool(swap)
    primary_idx = 1 if do_swap else 0
    salts = (s0, s1)
    nonces = (n0, n1)

    slots_meta = [
        {"len": slot_len, "salt": base64.b64encode(salts[i]).decode("ascii")}
        for i in range(SLOT_COUNT)
    ]
    header_bytes = _encode_header(magic, iterations, slots_meta, yk_hdr)

    key_buf = _derive_slot_key(primary_passphrase, salts[primary_idx], iterations, hmac_response, yk_hdr)
    inner_buf = _frame_inner(ROLE_PRIMARY, primary_payload, padded_len)
    aad = header_bytes + struct.pack(">B", primary_idx) + nonces[primary_idx]
    try:
        ct = AESGCM(bytes(key_buf)).encrypt(nonces[primary_idx], bytes(inner_buf), aad)
        primary_blob = nonces[primary_idx] + ct
    finally:
        yk.zeroize(key_buf)
        yk.zeroize(inner_buf)

    slot_blobs = [chaff, chaff]
    slot_blobs[primary_idx] = primary_blob
    return header_bytes + slot_blobs[0] + slot_blobs[1]


def open_dual_slot(
    blob: bytes,
    magic: bytes,
    passphrase: str,
    hmac_response: bytes | bytearray | None = None,
) -> OpenResult:
    """Authenticate ``passphrase`` against all slots in constant flow (no early exit).

    Raises a uniform ValueError if neither slot (or more than one slot) authenticates.
    """
    header_bytes, meta, payload_offset = _parse_header(blob, magic)
    version = int(meta.get("version") or 0)
    if version != VERSION_DUAL:
        raise ValueError(f"Unsupported dual-slot vault version: {version}")
    iterations = int(meta.get("iterations") or 0)
    _validate_iterations(iterations)
    yk_raw = meta.get("yubikey")
    yk_hdr = _normalize_yk_header(yk_raw) if yk_raw is not None else None
    has_yk = yk_hdr is not None
    if has_yk and hmac_response is None:
        raise _uniform_auth_error(has_yubikey=True)
    if not has_yk and not passphrase:
        raise _uniform_auth_error(has_yubikey=False)

    slots = _parse_slots(meta, blob, payload_offset)

    # Always attempt ALL slots to avoid leaking slot index or decoy presence via timing.
    matches: list[OpenResult] = []
    for idx, (salt, start, end) in enumerate(slots):
        nonce = blob[start : start + NONCE_LEN]
        ct = blob[start + NONCE_LEN : end]
        key_buf = None
        pt_buf = None
        try:
            key_buf = _derive_slot_key(passphrase, salt, iterations, hmac_response, yk_hdr)
            aad = header_bytes + struct.pack(">B", idx) + nonce
            pt_bytes = AESGCM(bytes(key_buf)).decrypt(nonce, ct, aad)
            pt_buf = bytearray(pt_bytes)
            unframed = _unframe_inner(pt_bytes)
            if unframed is not None:
                role, payload = unframed
                matches.append(
                    OpenResult(
                        payload=payload,
                        is_duress=(role == ROLE_DECOY),
                        slot_index=idx,
                        role=role,
                        iterations=iterations,
                        yubikey=yk_hdr.to_dict() if yk_hdr is not None else None,
                        dual_slot=True,
                    )
                )
        except (InvalidTag, ValueError, yk.YubiKeyError):
            pass
        finally:
            yk.zeroize(key_buf)
            yk.zeroize(pt_buf)

    if len(matches) != 1:
        raise _uniform_auth_error(has_yubikey=has_yk)
    return matches[0]


def update_dual_slot(
    blob: bytes,
    magic: bytes,
    slot_index: int,
    role: int,
    new_payload: bytes,
    passphrase: str,
    *,
    hmac_response: bytes | bytearray | None = None,
    new_nonce: bytes | None = None,
) -> bytes:
    """Re-encrypt ONLY ``slot_index`` with a fresh nonce while leaving the sibling slot intact.

    The header JSON and sibling slot bytes remain byte-for-byte identical. Fails closed
    with ValueError if ``new_payload`` exceeds the existing slot capacity.
    """
    if slot_index not in (0, 1):
        raise ValueError("slot_index must be 0 or 1")
    if role not in (ROLE_PRIMARY, ROLE_DECOY):
        raise ValueError("Invalid slot role")

    header_bytes, meta, payload_offset = _parse_header(blob, magic)
    version = int(meta.get("version") or 0)
    if version != VERSION_DUAL:
        raise ValueError(f"Unsupported dual-slot vault version: {version}")
    iterations = int(meta.get("iterations") or 0)
    _validate_iterations(iterations)
    yk_raw = meta.get("yubikey")
    yk_hdr = _normalize_yk_header(yk_raw) if yk_raw is not None else None
    if yk_hdr is not None and hmac_response is None:
        raise ValueError("YubiKey response required to update YubiKey-bound vault")

    slots = _parse_slots(meta, blob, payload_offset)
    salt, start, end = slots[slot_index]
    old_nonce = blob[start : start + NONCE_LEN]
    padded_len = (end - start) - NONCE_LEN - TAG_LEN
    if len(new_payload) + INNER_HEADER_LEN > padded_len:
        raise ValueError("Updated vault exceeds current dual-slot capacity; re-seal with both passphrases")

    nonce = new_nonce if new_nonce is not None else os.urandom(NONCE_LEN)
    _validate_nonce(nonce)
    if nonce == old_nonce:
        raise ValueError("Refusing to reuse GCM nonce when updating slot")

    key_buf = _derive_slot_key(passphrase, salt, iterations, hmac_response, yk_hdr)
    inner_buf = _frame_inner(role, new_payload, padded_len)
    aad = header_bytes + struct.pack(">B", slot_index) + nonce
    try:
        ct = AESGCM(bytes(key_buf)).encrypt(nonce, bytes(inner_buf), aad)
        new_slot = nonce + ct
    finally:
        yk.zeroize(key_buf)
        yk.zeroize(inner_buf)

    out = bytearray(blob)
    out[start:end] = new_slot
    return bytes(out)
