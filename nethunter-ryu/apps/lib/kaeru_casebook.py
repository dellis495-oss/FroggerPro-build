# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unified Encrypted Field Casebook (``.kcase``) matching Contract #27.

Binary format:
  magic(8) = b"KCASE1\\x00\\x00"
  salt(16)
  nonce(12)
  AES-256-GCM ciphertext + 16-byte tag over a ZIP archive containing ``manifest.json`` and items.
  AAD = exact 36-byte header (magic + salt + nonce).
  KDF = PBKDF2-HMAC-SHA256, 210,000 iterations.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tempfile
import time
from typing import Any
import zipfile

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"KCASE1\x00\x00"
SALT_LEN = 16
NONCE_LEN = 12
HEADER_LEN = len(MAGIC) + SALT_LEN + NONCE_LEN  # 36 bytes
DEFAULT_ITERATIONS = 210_000
MAX_ITEMS = 10_000
MAX_UNPACK_BYTES = 512 * 1024 * 1024

ALLOWED_KINDS = frozenset({
    "camera_receipt",
    "recon_baseline",
    "sdr_capture",
    "osint",
    "voice_note",
    "mbtiles_ref",
})


class CasebookError(Exception):
    """Raised on invalid, tampered, or unsafe `.kcase` archives."""


def _zeroize(buf: bytearray) -> None:
    for i in range(len(buf)):
        buf[i] = 0


def _derive_key(passphrase: str, salt: bytes, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    if not passphrase:
        raise CasebookError("Passphrase must not be empty")
    if iterations < 1_000:
        raise CasebookError("PBKDF2 iterations must be >= 1000")
    pw = bytearray(passphrase.encode("utf-8"))
    try:
        return hashlib.pbkdf2_hmac("sha256", bytes(pw), salt, iterations, dklen=32)
    finally:
        _zeroize(pw)


def _safe_relpath(relpath: str) -> str:
    if not isinstance(relpath, str) or not relpath or "\x00" in relpath:
        raise CasebookError("Invalid item path in casebook manifest")
    norm = relpath.replace("\\", "/")
    if norm.startswith("/") or norm == "manifest.json":
        raise CasebookError(f"Unsafe item path: {relpath}")
    parts = norm.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise CasebookError(f"Path traversal rejected in casebook: {relpath}")
    return "/".join(parts)


def pack_casebook_bytes(
    case_id: str,
    items: list[dict[str, Any]],
    passphrase: str,
    *,
    origin: str = "linux",
    created_at: int | None = None,
    iterations: int = DEFAULT_ITERATIONS,
    salt: bytes | None = None,
    nonce: bytes | None = None,
) -> bytes:
    """Pack manifest + item payloads into an encrypted ``.kcase`` byte blob.

    Each item dict requires ``kind`` (allowlisted), ``path`` (relative archive path), and
    ``data`` (bytes) or ``source`` (filesystem Path). Optional ``lat``/``lon`` floats.
    """
    cid = str(case_id or "").strip()
    if not cid:
        raise CasebookError("case_id must not be empty")
    if len(items) > MAX_ITEMS:
        raise CasebookError("Too many items for one casebook")

    zip_buf = io.BytesIO()
    manifest_items: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED, strict_timestamps=False) as zf:
        for item in items:
            kind = str(item.get("kind") or "").strip()
            if kind not in ALLOWED_KINDS:
                raise CasebookError(f"Unsupported casebook item kind: {kind}")
            rel = _safe_relpath(str(item.get("path") or ""))
            if rel in seen_paths:
                raise CasebookError(f"Duplicate casebook item path: {rel}")
            seen_paths.add(rel)

            if "data" in item and item["data"] is not None:
                payload = bytes(item["data"])
            elif "source" in item and item["source"] is not None:
                src = Path(item["source"])
                if src.is_symlink() or not src.is_file():
                    raise CasebookError(f"Item source must be a regular non-symlink file: {src}")
                payload = src.read_bytes()
            else:
                raise CasebookError(f"Item {rel} is missing 'data' or 'source'")

            digest = hashlib.sha256(payload).hexdigest()
            zf.writestr(rel, payload)
            entry: dict[str, Any] = {"kind": kind, "path": rel, "sha256": digest}
            if "lat" in item and item["lat"] is not None:
                entry["lat"] = float(item["lat"])
            if "lon" in item and item["lon"] is not None:
                entry["lon"] = float(item["lon"])
            manifest_items.append(entry)

        manifest = {
            "case_id": cid,
            "created_at": int(time.time() if created_at is None else created_at),
            "origin": str(origin or "linux"),
            "items": manifest_items,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8"))

    use_salt = salt if salt is not None else os.urandom(SALT_LEN)
    use_nonce = nonce if nonce is not None else os.urandom(NONCE_LEN)
    if len(use_salt) != SALT_LEN or len(use_nonce) != NONCE_LEN:
        raise CasebookError("Invalid salt or nonce length")

    header = MAGIC + use_salt + use_nonce
    key_buf = bytearray(_derive_key(passphrase, use_salt, iterations=iterations))
    try:
        ct = AESGCM(bytes(key_buf)).encrypt(use_nonce, zip_buf.getvalue(), header)
    finally:
        _zeroize(key_buf)
    return header + ct


def unpack_casebook_bytes(
    blob: bytes,
    passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """Decrypt and verify a ``.kcase`` blob. Returns ``(manifest, {relpath: bytes})``."""
    if len(blob) < HEADER_LEN + 16:
        raise CasebookError("Casebook file is too short or truncated")
    if blob[:8] != MAGIC:
        raise CasebookError("Not a KCASE1 encrypted casebook")
    header = blob[:HEADER_LEN]
    salt = blob[8 : 8 + SALT_LEN]
    nonce = blob[8 + SALT_LEN : HEADER_LEN]
    ct = blob[HEADER_LEN:]

    key_buf = bytearray(_derive_key(passphrase, salt, iterations=iterations))
    try:
        zip_bytes = AESGCM(bytes(key_buf)).decrypt(nonce, ct, header)
    except InvalidTag as exc:
        raise CasebookError("Wrong passphrase or tampered casebook") from exc
    finally:
        _zeroize(key_buf)

    try:
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            infos = zf.infolist()
            if len(infos) > MAX_ITEMS + 1:
                raise CasebookError("Casebook contains too many archive members")
            total = 0
            raw_files: dict[str, bytes] = {}
            for info in infos:
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise CasebookError("Refusing symlink inside casebook archive")
                # Before reading: a small archive can unpack to more than the memory.
                if total + info.file_size > MAX_UNPACK_BYTES:
                    raise CasebookError("Casebook exceeds maximum unpacked size")
                if info.filename == "manifest.json":
                    data = zf.read(info)
                else:
                    rel = _safe_relpath(info.filename)
                    data = zf.read(info)
                    info_name = rel
                total += len(data)
                if total > MAX_UNPACK_BYTES:
                    raise CasebookError("Casebook exceeds maximum unpacked size")
                raw_files[info.filename if info.filename == "manifest.json" else info_name] = data
    except zipfile.BadZipFile as exc:
        raise CasebookError("Corrupted ZIP payload inside casebook") from exc

    if "manifest.json" not in raw_files:
        raise CasebookError("Casebook is missing manifest.json")
    try:
        manifest = json.loads(raw_files.pop("manifest.json").decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise CasebookError("Invalid manifest.json in casebook") from exc
    if not isinstance(manifest, dict) or not isinstance(manifest.get("items"), list):
        raise CasebookError("Malformed casebook manifest")

    verified_files: dict[str, bytes] = {}
    for entry in manifest["items"]:
        if not isinstance(entry, dict):
            raise CasebookError("Malformed manifest item entry")
        kind = str(entry.get("kind") or "")
        if kind not in ALLOWED_KINDS:
            raise CasebookError(f"Unsupported item kind in manifest: {kind}")
        rel = _safe_relpath(str(entry.get("path") or ""))
        expected_sha = str(entry.get("sha256") or "").lower()
        if rel not in raw_files:
            raise CasebookError(f"Manifest references missing item: {rel}")
        actual = raw_files[rel]
        actual_sha = hashlib.sha256(actual).hexdigest()
        if actual_sha != expected_sha:
            raise CasebookError(f"SHA-256 mismatch for casebook item: {rel}")
        verified_files[rel] = actual

    return manifest, verified_files


def pack_casebook(
    dest_path: Path | str,
    case_id: str,
    items: list[dict[str, Any]],
    passphrase: str,
    *,
    origin: str = "linux",
    created_at: int | None = None,
    iterations: int = DEFAULT_ITERATIONS,
) -> Path:
    dest = Path(dest_path)
    if dest.is_symlink():
        raise CasebookError(f"Refusing symlink destination: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    blob = pack_casebook_bytes(
        case_id, items, passphrase, origin=origin, created_at=created_at, iterations=iterations
    )
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(blob)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return dest


def unpack_casebook(
    src_path: Path | str,
    out_dir: Path | str,
    passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
) -> dict[str, Any]:
    src = Path(src_path)
    if src.is_symlink() or not src.is_file():
        raise CasebookError(f"Casebook source must be a regular non-symlink file: {src}")
    manifest, files = unpack_casebook_bytes(src.read_bytes(), passphrase, iterations=iterations)
    dest = Path(out_dir)
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    for rel, data in files.items():
        target = (dest / rel).resolve()
        if not target.is_relative_to(dest.resolve()):
            raise CasebookError(f"Refusing path escape: {rel}")
        target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
    return manifest


def verify_casebook(
    src_path: Path | str,
    passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
) -> dict[str, Any]:
    """Verify decryption, manifest validity, and SHA-256 of every item without writing to disk."""
    src = Path(src_path)
    if src.is_symlink() or not src.is_file():
        raise CasebookError(f"Casebook source must be a regular non-symlink file: {src}")
    manifest, files = unpack_casebook_bytes(src.read_bytes(), passphrase, iterations=iterations)
    return {
        "valid": True,
        "case_id": manifest["case_id"],
        "origin": manifest["origin"],
        "item_count": len(files),
    }
