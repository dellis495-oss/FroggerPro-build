# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Air-gapped chunked animated QR transfer protocol (`KQR1`).

Wire-compatible with Android `QrStreamCodec.kt` (`KaeruQR` / `KaeruDrop`).

Frame format (canonical, ASCII-safe for QR alphanumeric/byte mode):
    KQR1|<transfer_id>|<index>/<total>|<crc32_hex>|<sha256_prefix>|<b64url_chunk>

- `transfer_id`: lowercase hex, 8..32 chars (default 16 hex chars = 8 random bytes).
- `index`/`total`: 1-based chunk index and total count (1..MAX_CHUNKS).
- `crc32_hex`: 8 lowercase hex chars, IEEE 802.3 CRC-32 of raw chunk bytes.
- `sha256_prefix`: first 16 lowercase hex chars of SHA-256 of the full envelope.
- `b64url_chunk`: RFC 4648 base64url (no padding) of raw chunk bytes.

Envelope format (split into chunks):
- Plaintext (`KQE0`):
    b"KQE0" + u16be(name_len) + name_utf8 + u32be(payload_len) + sha256(payload) + payload
- Encrypted (`KQE1`, AES-256-GCM + PBKDF2-HMAC-SHA256):
    b"KQE1" + u32be(iterations) + salt(16) + nonce(12) + u32be(ct_len) + ciphertext_and_tag
  AAD = b"KQE1" + u32be(iterations) + salt + nonce
  Plaintext inside KQE1 is a full `KQE0` envelope (so filenames are also confidential).
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import struct
import subprocess
import unicodedata
import zlib

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

PROTOCOL_MAGIC = "KQR1"
ENVELOPE_PLAIN_MAGIC = b"KQE0"
ENVELOPE_ENC_MAGIC = b"KQE1"
ARCHIVE_MAGIC = b"KQA1"
MAX_ARCHIVE_FILES = 64

MAX_PAYLOAD_BYTES = 256 * 1024
MAX_NAME_BYTES = 200
MAX_CHUNKS = 2048
MIN_CHUNK_BYTES = 32
MAX_CHUNK_BYTES = 1024
DEFAULT_CHUNK_BYTES = 480

DEFAULT_KDF_ITERATIONS = 200_000
MIN_KDF_ITERATIONS = 10_000
MAX_KDF_ITERATIONS = 2_000_000
SALT_BYTES = 16
NONCE_BYTES = 12
TAG_BYTES = 16
KEY_BYTES = 32
SHA256_PREFIX_LEN = 16

# Worst-case overhead: KQE1 header (40) + KQE0 header (4+2+200+4+32=242) + GCM tag (16) = 298
MAX_ENVELOPE_BYTES = MAX_PAYLOAD_BYTES + 512

_TRANSFER_ID_RE = re.compile(r"^[0-9a-f]{8,32}$")
_INDEX_RE = re.compile(r"^[1-9][0-9]*$")
_CRC_RE = re.compile(r"^[0-9a-f]{8}$")
_SHA_PREFIX_RE = re.compile(r"^[0-9a-f]{16}$")
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+$")
_BIDI_CHARS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


class QrStreamError(Exception):
    """Fail-closed framing, integrity, crypto, or safety error in KQR1."""


@dataclass(frozen=True)
class QrStreamFrame:
    transfer_id: str
    index: int
    total: int
    crc32_hex: str
    sha256_prefix: str
    data: bytes
    raw: str


@dataclass(frozen=True)
class QrStreamPayload:
    transfer_id: str
    filename: str
    data: bytes
    payload_sha256: str
    envelope_sha256: str
    encrypted: bool
    total_chunks: int


@dataclass(frozen=True)
class AddFrameResult:
    status: str          # "ACCEPTED" | "DUPLICATE"
    received: int
    total: int
    complete: bool
    transfer_id: str


def is_qr_stream_frame(raw: str) -> bool:
    """Return True if text begins with the KQR1 stream frame marker (always no-history/sensitive)."""
    return raw.strip().startswith(f"{PROTOCOL_MAGIC}|")


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode_strict(text: str) -> bytes:
    if not text or not _B64URL_RE.match(text):
        raise QrStreamError("Invalid base64url characters in KQR1 frame")
    if len(text) % 4 == 1:
        raise QrStreamError("Invalid base64url length in KQR1 frame")
    pad = "=" * ((4 - len(text) % 4) % 4)
    try:
        decoded = base64.urlsafe_b64decode(text + pad)
    except Exception as exc:
        raise QrStreamError("Failed to decode base64url chunk") from exc
    if b64url_encode(decoded) != text:
        raise QrStreamError("Non-canonical base64url encoding in KQR1 frame")
    return decoded


def crc32_hex(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_filename(name: str) -> str:
    """Validate and return a safe basename for KQR1 transfer metadata.

    Rejects path traversal, separators, control/bidi characters, and leading dots.
    """
    if not isinstance(name, str):
        raise QrStreamError("Filename must be text")
    if "\x00" in name:
        raise QrStreamError("Filename contains NUL byte")
    if "/" in name or "\\" in name:
        raise QrStreamError("Filename must not contain path separators")
    if name in ("", ".", "..") or ".." in name:
        raise QrStreamError("Unsafe filename rejected")
    if name.startswith("."):
        raise QrStreamError("Hidden/dot-prefixed filename rejected")
    for ch in name:
        if unicodedata.category(ch) in ("Cc", "Cs") or ch in _BIDI_CHARS:
            raise QrStreamError("Filename contains control or bidi character")
    if name.strip() != name or not name.strip():
        raise QrStreamError("Filename must not be empty or have leading/trailing whitespace")
    if len(name.encode("utf-8")) > MAX_NAME_BYTES:
        raise QrStreamError(f"Filename exceeds {MAX_NAME_BYTES} UTF-8 bytes")
    return name


def sanitize_filename(name: str) -> str:
    """Sanitize a local file's basename into a safe KQR1 filename."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    base = "".join(c for c in base if unicodedata.category(c) not in ("Cc", "Cs") and c not in _BIDI_CHARS)
    base = base.replace("..", "_").strip().lstrip(".").strip()
    if not base:
        return "kaeru_airgap.bin"
    if len(base.encode("utf-8")) > MAX_NAME_BYTES:
        stem, dot, ext = base.rpartition(".")
        tail = f".{ext}" if dot and stem and ext.isascii() and len(ext) <= 16 else ""
        stem = base.removesuffix(tail) if tail else base
        room = MAX_NAME_BYTES - len(tail)
        base = stem.encode("utf-8")[:room].decode("utf-8", errors="ignore").strip() + tail
        if not base or base.startswith("."):
            return "kaeru_airgap.bin"
    return validate_filename(base)


def _derive_key(passphrase: str, salt: bytes, iterations: int) -> bytearray:
    if not passphrase:
        raise QrStreamError("Passphrase is required for encrypted KQR1 stream")
    return bytearray(hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_BYTES))


def _zeroize(buf: bytearray) -> None:
    for i in range(len(buf)):
        buf[i] = 0


def build_envelope(
    data: bytes,
    filename: str = "payload.bin",
    passphrase: str | None = None,
    *,
    salt: bytes | None = None,
    nonce: bytes | None = None,
    iterations: int = DEFAULT_KDF_ITERATIONS,
) -> bytes:
    """Build a canonical KQE0 (plaintext) or KQE1 (AES-256-GCM encrypted) envelope."""
    if not isinstance(data, (bytes, bytearray)):
        raise QrStreamError("Payload must be bytes")
    raw_data = bytes(data)
    if len(raw_data) > MAX_PAYLOAD_BYTES:
        raise QrStreamError(f"Payload exceeds maximum {MAX_PAYLOAD_BYTES} bytes")
    safe_name = validate_filename(filename)
    name_bytes = safe_name.encode("utf-8")
    digest = hashlib.sha256(raw_data).digest()
    inner = (
        ENVELOPE_PLAIN_MAGIC
        + struct.pack(">H", len(name_bytes))
        + name_bytes
        + struct.pack(">I", len(raw_data))
        + digest
        + raw_data
    )
    if passphrase is None or passphrase == "":
        return inner

    if not (MIN_KDF_ITERATIONS <= iterations <= MAX_KDF_ITERATIONS):
        raise QrStreamError("KDF iterations out of allowed bounds")
    use_salt = os.urandom(SALT_BYTES) if salt is None else bytes(salt)
    use_nonce = os.urandom(NONCE_BYTES) if nonce is None else bytes(nonce)
    if len(use_salt) != SALT_BYTES:
        raise QrStreamError(f"Salt must be {SALT_BYTES} bytes")
    if len(use_nonce) != NONCE_BYTES:
        raise QrStreamError(f"Nonce must be {NONCE_BYTES} bytes")

    header = ENVELOPE_ENC_MAGIC + struct.pack(">I", iterations) + use_salt + use_nonce
    key = _derive_key(passphrase, use_salt, iterations)
    try:
        ct = AESGCM(bytes(key)).encrypt(use_nonce, inner, header)
    finally:
        _zeroize(key)
    return header + struct.pack(">I", len(ct)) + ct


def open_envelope(envelope: bytes, passphrase: str | None = None) -> tuple[str, bytes, str, bool]:
    """Verify and unpack a KQE0 or KQE1 envelope.

    Returns `(filename, payload_bytes, payload_sha256_hex, encrypted)`.
    """
    if len(envelope) < 4 or len(envelope) > MAX_ENVELOPE_BYTES:
        raise QrStreamError("Envelope size out of bounds")
    magic = envelope[:4]
    encrypted = False
    inner = envelope
    if magic == ENVELOPE_ENC_MAGIC:
        encrypted = True
        min_len = 4 + 4 + SALT_BYTES + NONCE_BYTES + 4 + TAG_BYTES
        if len(envelope) < min_len:
            raise QrStreamError("Truncated KQE1 encrypted envelope")
        iterations = struct.unpack(">I", envelope[4:8])[0]
        if not (MIN_KDF_ITERATIONS <= iterations <= MAX_KDF_ITERATIONS):
            raise QrStreamError("KDF iterations out of allowed bounds")
        salt = envelope[8 : 8 + SALT_BYTES]
        nonce = envelope[8 + SALT_BYTES : 8 + SALT_BYTES + NONCE_BYTES]
        ct_len_off = 8 + SALT_BYTES + NONCE_BYTES
        ct_len = struct.unpack(">I", envelope[ct_len_off : ct_len_off + 4])[0]
        ct_start = ct_len_off + 4
        if ct_len < TAG_BYTES or ct_start + ct_len != len(envelope):
            raise QrStreamError("Malformed KQE1 ciphertext length")
        if not passphrase:
            raise QrStreamError("Passphrase required to decrypt KQR1 envelope")
        header = envelope[:ct_len_off]
        ct = envelope[ct_start:]
        key = _derive_key(passphrase, salt, iterations)
        try:
            inner = AESGCM(bytes(key)).decrypt(nonce, ct, header)
        except Exception as exc:
            raise QrStreamError("Decryption failed: wrong passphrase or tampered data") from exc
        finally:
            _zeroize(key)
    elif magic != ENVELOPE_PLAIN_MAGIC:
        raise QrStreamError("Unknown KQR1 envelope magic")

    if len(inner) < 4 + 2 + 4 + 32 or inner[:4] != ENVELOPE_PLAIN_MAGIC:
        raise QrStreamError("Malformed KQE0 inner envelope")
    name_len = struct.unpack(">H", inner[4:6])[0]
    if name_len > MAX_NAME_BYTES:
        raise QrStreamError("Envelope filename length exceeds limit")
    pos = 6 + name_len
    if pos + 4 + 32 > len(inner):
        raise QrStreamError("Truncated KQE0 envelope header")
    try:
        filename = inner[6:pos].decode("utf-8")
    except UnicodeDecodeError as exc:
        raise QrStreamError("Invalid UTF-8 filename in KQE0 envelope") from exc
    filename = validate_filename(filename)

    payload_len = struct.unpack(">I", inner[pos : pos + 4])[0]
    pos += 4
    if payload_len > MAX_PAYLOAD_BYTES:
        raise QrStreamError(f"Payload exceeds maximum {MAX_PAYLOAD_BYTES} bytes")
    expected_sha = inner[pos : pos + 32]
    pos += 32
    if pos + payload_len != len(inner):
        raise QrStreamError("KQE0 payload length mismatch")
    payload = inner[pos:]
    actual_sha = hashlib.sha256(payload).digest()
    if not hmac.compare_digest(actual_sha, expected_sha):
        raise QrStreamError("Full payload SHA-256 verification failed")
    return filename, payload, actual_sha.hex(), encrypted


def encode_stream(
    data: bytes,
    filename: str = "payload.bin",
    *,
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    transfer_id: str | None = None,
    passphrase: str | None = None,
    salt: bytes | None = None,
    nonce: bytes | None = None,
    iterations: int = DEFAULT_KDF_ITERATIONS,
) -> list[str]:
    """Encode payload bytes into canonical KQR1 QR frame strings."""
    if not (MIN_CHUNK_BYTES <= chunk_bytes <= MAX_CHUNK_BYTES):
        raise QrStreamError(f"chunk_bytes must be in {MIN_CHUNK_BYTES}..{MAX_CHUNK_BYTES}")
    tid = secrets.token_hex(8) if transfer_id is None else transfer_id
    if not _TRANSFER_ID_RE.match(tid):
        raise QrStreamError("transfer_id must be 8..32 lowercase hex chars")

    envelope = build_envelope(
        data,
        filename=filename,
        passphrase=passphrase,
        salt=salt,
        nonce=nonce,
        iterations=iterations,
    )
    sha_prefix = sha256_hex(envelope)[:SHA256_PREFIX_LEN]
    chunks = [envelope[i : i + chunk_bytes] for i in range(0, len(envelope), chunk_bytes)]
    total = len(chunks)
    if total < 1 or total > MAX_CHUNKS:
        raise QrStreamError(f"Chunk count {total} exceeds maximum {MAX_CHUNKS}")

    frames: list[str] = []
    for idx, chunk in enumerate(chunks, start=1):
        crc = crc32_hex(chunk)
        b64 = b64url_encode(chunk)
        frames.append(f"{PROTOCOL_MAGIC}|{tid}|{idx}/{total}|{crc}|{sha_prefix}|{b64}")
    return frames


def parse_frame(raw: str) -> QrStreamFrame:
    """Strictly parse and validate a single KQR1 QR frame string."""
    if not isinstance(raw, str):
        raise QrStreamError("Frame must be text")
    text = raw.strip()
    parts = text.split("|")
    if len(parts) != 6 or parts[0] != PROTOCOL_MAGIC:
        raise QrStreamError("Invalid KQR1 frame header or field count")
    _, tid, seq, crc, sha_prefix, b64 = parts
    if not _TRANSFER_ID_RE.match(tid):
        raise QrStreamError("Invalid transfer_id in KQR1 frame")
    if "/" not in seq:
        raise QrStreamError("Invalid index/total field in KQR1 frame")
    idx_s, tot_s = seq.split("/", 1)
    if not _INDEX_RE.match(idx_s) or not _INDEX_RE.match(tot_s):
        raise QrStreamError("Non-canonical index/total in KQR1 frame")
    idx = int(idx_s)
    total = int(tot_s)
    if total > MAX_CHUNKS:
        raise QrStreamError(f"Chunk count {total} exceeds maximum {MAX_CHUNKS}")
    if idx < 1 or idx > total:
        raise QrStreamError(f"Chunk index {idx} out of range 1..{total}")
    if not _CRC_RE.match(crc):
        raise QrStreamError("Invalid CRC-32 hex field in KQR1 frame")
    if not _SHA_PREFIX_RE.match(sha_prefix):
        raise QrStreamError("Invalid SHA-256 prefix in KQR1 frame")

    data = b64url_decode_strict(b64)
    if not data:
        raise QrStreamError("Empty chunk payload in KQR1 frame")
    if len(data) > MAX_CHUNK_BYTES:
        raise QrStreamError(f"Chunk size {len(data)} exceeds maximum {MAX_CHUNK_BYTES}")
    actual_crc = crc32_hex(data)
    if not hmac.compare_digest(actual_crc, crc):
        raise QrStreamError(f"CRC-32 mismatch on chunk {idx}/{total}")
    return QrStreamFrame(
        transfer_id=tid,
        index=idx,
        total=total,
        crc32_hex=crc,
        sha256_prefix=sha_prefix,
        data=data,
        raw=text,
    )


class StreamReassembler:
    """Out-of-order, duplicate-tolerant, fail-closed KQR1 stream reassembler."""

    def __init__(self) -> None:
        self.transfer_id: str | None = None
        self.total: int | None = None
        self.sha256_prefix: str | None = None
        self._chunks: dict[int, bytes] = {}
        self._total_bytes: int = 0

    @property
    def received_count(self) -> int:
        return len(self._chunks)

    @property
    def is_complete(self) -> bool:
        return self.total is not None and len(self._chunks) == self.total

    @property
    def missing_indices(self) -> list[int]:
        if self.total is None:
            return []
        return [i for i in range(1, self.total + 1) if i not in self._chunks]

    def reset(self) -> None:
        self.transfer_id = None
        self.total = None
        self.sha256_prefix = None
        self._chunks.clear()
        self._total_bytes = 0

    def add_frame(self, raw_or_frame: str | QrStreamFrame) -> AddFrameResult:
        frame = parse_frame(raw_or_frame) if isinstance(raw_or_frame, str) else raw_or_frame
        if self.transfer_id is None:
            self.transfer_id = frame.transfer_id
            self.total = frame.total
            self.sha256_prefix = frame.sha256_prefix
        else:
            if frame.transfer_id != self.transfer_id:
                raise QrStreamError("Conflicting transfer_id in KQR1 stream")
            if frame.total != self.total:
                raise QrStreamError("Conflicting chunk total in KQR1 stream")
            if frame.sha256_prefix != self.sha256_prefix:
                raise QrStreamError("Conflicting envelope SHA-256 prefix in KQR1 stream")

        existing = self._chunks.get(frame.index)
        if existing is not None:
            if existing != frame.data:
                raise QrStreamError(f"Conflicting data for duplicate chunk {frame.index}/{frame.total}")
            return AddFrameResult(
                status="DUPLICATE",
                received=len(self._chunks),
                total=self.total,
                complete=len(self._chunks) == self.total,
                transfer_id=self.transfer_id,
            )

        if self._total_bytes + len(frame.data) > MAX_ENVELOPE_BYTES:
            raise QrStreamError("Reassembled stream exceeds maximum allowed envelope size")

        self._chunks[frame.index] = frame.data
        self._total_bytes += len(frame.data)
        return AddFrameResult(
            status="ACCEPTED",
            received=len(self._chunks),
            total=self.total,
            complete=len(self._chunks) == self.total,
            transfer_id=self.transfer_id,
        )

    def assemble(self, passphrase: str | None = None) -> QrStreamPayload:
        if not self.is_complete or self.total is None or self.transfer_id is None or self.sha256_prefix is None:
            missing = self.missing_indices
            raise QrStreamError(f"Incomplete KQR1 stream: missing {len(missing)} chunk(s)")
        envelope = b"".join(self._chunks[i] for i in range(1, self.total + 1))
        env_sha = sha256_hex(envelope)
        if not hmac.compare_digest(env_sha[:SHA256_PREFIX_LEN], self.sha256_prefix):
            raise QrStreamError("Envelope SHA-256 prefix verification failed")
        filename, payload, payload_sha, encrypted = open_envelope(envelope, passphrase=passphrase)
        return QrStreamPayload(
            transfer_id=self.transfer_id,
            filename=filename,
            data=payload,
            payload_sha256=payload_sha,
            envelope_sha256=env_sha,
            encrypted=encrypted,
            total_chunks=self.total,
        )

    def to_session_dict(self) -> dict:
        """Export current partial KQR1 receiver state as a canonical re-verifiable dict."""
        if self.transfer_id is None or self.total is None or self.sha256_prefix is None or not self._chunks:
            raise QrStreamError("Cannot save an empty KQR1 receiver session")
        frames = [
            f"{PROTOCOL_MAGIC}|{self.transfer_id}|{idx}/{self.total}|"
            f"{crc32_hex(self._chunks[idx])}|{self.sha256_prefix}|{b64url_encode(self._chunks[idx])}"
            for idx in sorted(self._chunks)
        ]
        return {
            "version": 1,
            "transfer_id": self.transfer_id,
            "total": self.total,
            "sha256_prefix": self.sha256_prefix,
            "frames": frames,
        }


MAX_SESSION_BYTES = 2 * 1024 * 1024


def save_session(reassembler: StreamReassembler, path: str | Path) -> Path:
    """Atomically save a partial KQR1 receiver session (mode 0600, symlink-refused)."""
    dest = Path(path)
    if dest.is_symlink():
        raise QrStreamError("Session path must not be a symlink")
    if dest.parent.is_symlink():
        raise QrStreamError("Session parent directory must not be a symlink")
    payload = json.dumps(reassembler.to_session_dict(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_SESSION_BYTES:
        raise QrStreamError("Session state exceeds maximum size")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".kqr-session-{secrets.token_hex(6)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, dest)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dest


def load_session_json(json_text: str) -> StreamReassembler:
    """Load and strictly re-validate every chunk of a saved KQR1 session JSON."""
    if not isinstance(json_text, str) or len(json_text.encode("utf-8")) > MAX_SESSION_BYTES:
        raise QrStreamError("Session JSON size out of bounds")
    try:
        doc = json.loads(json_text)
    except json.JSONDecodeError as exc:
        raise QrStreamError("Malformed KQR1 session JSON") from exc
    if not isinstance(doc, dict) or doc.get("version") != 1:
        raise QrStreamError("Unsupported KQR1 session version")
    tid = doc.get("transfer_id")
    total = doc.get("total")
    sha_pfx = doc.get("sha256_prefix")
    frames = doc.get("frames")
    if not isinstance(tid, str) or not _TRANSFER_ID_RE.match(tid):
        raise QrStreamError("Invalid transfer_id in KQR1 session")
    if not isinstance(total, int) or isinstance(total, bool) or not (1 <= total <= MAX_CHUNKS):
        raise QrStreamError("Invalid total chunk count in KQR1 session")
    if not isinstance(sha_pfx, str) or not _SHA_PREFIX_RE.match(sha_pfx):
        raise QrStreamError("Invalid sha256_prefix in KQR1 session")
    if not isinstance(frames, list) or not frames or len(frames) > total:
        raise QrStreamError("Invalid frames list in KQR1 session")

    asm = StreamReassembler()
    for raw in frames:
        if not isinstance(raw, str):
            raise QrStreamError("Non-string frame entry in KQR1 session")
        asm.add_frame(raw)
    if asm.transfer_id != tid or asm.total != total or asm.sha256_prefix != sha_pfx:
        raise QrStreamError("KQR1 session header metadata mismatch")
    return asm


def load_session(path: str | Path) -> StreamReassembler:
    """Safely read (O_RDONLY | O_NOFOLLOW) and re-validate a saved KQR1 session file."""
    src = Path(path)
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise QrStreamError(f"Cannot safely open session file: {src.name}") from exc
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise QrStreamError("Session path is not a regular file")
        if st.st_size > MAX_SESSION_BYTES:
            raise QrStreamError("Session file exceeds maximum size")
        raw = fh.read(MAX_SESSION_BYTES + 1)
    if len(raw) > MAX_SESSION_BYTES:
        raise QrStreamError("Session file exceeds maximum size")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise QrStreamError("Session file is not valid UTF-8") from exc
    return load_session_json(text)


def decode_stream(frames: list[str] | tuple[str, ...], passphrase: str | None = None) -> QrStreamPayload:
    """Convenience helper to reassemble and verify a complete list of KQR1 frame strings."""
    if not frames:
        raise QrStreamError("No KQR1 frames provided")
    asm = StreamReassembler()
    for f in frames:
        asm.add_frame(f)
    return asm.assemble(passphrase=passphrase)


def write_received_payload(payload: QrStreamPayload, dest_dir: str | Path) -> Path:
    """Safely write a verified KQR1 payload to `dest_dir` without traversal, symlink, or overwrite."""
    out_dir = Path(dest_dir)
    if out_dir.is_symlink():
        raise QrStreamError("Destination directory must not be a symlink")
    out_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = out_dir.resolve()
    safe_name = validate_filename(payload.filename)

    candidate = out_dir / safe_name
    counter = 2
    stem, dot, ext = safe_name.rpartition(".")
    while candidate.exists() or candidate.is_symlink():
        next_name = f"{stem} ({counter}).{ext}" if dot and stem else f"{safe_name} ({counter})"
        candidate = out_dir / next_name
        counter += 1
    if candidate.parent.resolve() != resolved_dir:
        raise QrStreamError("Path escape detected")

    fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(payload.data)
        fh.flush()
        os.fsync(fh.fileno())
    return candidate


def render_frame_svg(frame: str, module_px: int = 4) -> str:
    """Render a KQR1 frame as an offline SVG string using `qrencode` (no network, no temp secret files)."""
    if not shutil.which("qrencode"):
        raise QrStreamError("qrencode is not installed")
    done = subprocess.run(
        ["qrencode", "-t", "SVG", "-l", "M", "-m", "2", "-s", str(max(2, int(module_px))), "-o", "-"],
        input=frame.encode("utf-8"),
        capture_output=True,
        check=False,
        timeout=5.0,
    )
    if done.returncode != 0 or not done.stdout:
        raise QrStreamError("qrencode failed to render frame")
    return done.stdout.decode("utf-8", errors="replace")


def render_frame_png_bytes(frame: str, module_px: int = 6) -> bytes:
    """Render a KQR1 frame as PNG bytes in memory using `qrencode`."""
    if not shutil.which("qrencode"):
        raise QrStreamError("qrencode is not installed")
    done = subprocess.run(
        ["qrencode", "-t", "PNG", "-l", "M", "-m", "2", "-s", str(max(2, int(module_px))), "-o", "-"],
        input=frame.encode("utf-8"),
        capture_output=True,
        check=False,
        timeout=5.0,
    )
    if done.returncode != 0 or not done.stdout:
        raise QrStreamError("qrencode failed to render frame")
    return done.stdout


# ------------------------------------------------------------------ Multi-file Archive (KQA1)

@dataclass(frozen=True)
class ArchiveEntry:
    name: str
    data: bytes
    sha256: str


def is_archive_payload(data: bytes) -> bool:
    """Return True if raw payload starts with the KQA1 multi-file archive magic."""
    return isinstance(data, (bytes, bytearray)) and len(data) >= 6 and bytes(data[:4]) == ARCHIVE_MAGIC


def pack_archive(files: list[tuple[str, bytes]] | tuple[tuple[str, bytes], ...]) -> bytes:
    """Pack multiple `(filename, bytes)` entries into a canonical KQA1 manifest archive.

    Format:
        b"KQA1" + u16be(file_count) + repeated(u16be(name_len) + name_utf8 + u32be(data_len) + sha256(data) + data)
    """
    if not files:
        raise QrStreamError("Archive must contain at least one file")
    if len(files) > MAX_ARCHIVE_FILES:
        raise QrStreamError(f"Archive exceeds maximum {MAX_ARCHIVE_FILES} files")
    seen: set[str] = set()
    parts = [ARCHIVE_MAGIC, struct.pack(">H", len(files))]
    total_size = 6
    for name, raw in files:
        safe_name = validate_filename(name)
        norm_key = safe_name.lower()
        if norm_key in seen:
            raise QrStreamError(f"Duplicate filename in KQA1 archive: {safe_name}")
        seen.add(norm_key)
        if not isinstance(raw, (bytes, bytearray)):
            raise QrStreamError("Archive entry data must be bytes")
        data = bytes(raw)
        name_b = safe_name.encode("utf-8")
        entry_len = 2 + len(name_b) + 4 + 32 + len(data)
        if total_size + entry_len > MAX_PAYLOAD_BYTES:
            raise QrStreamError(f"KQA1 archive exceeds maximum {MAX_PAYLOAD_BYTES} bytes")
        parts.append(struct.pack(">H", len(name_b)))
        parts.append(name_b)
        parts.append(struct.pack(">I", len(data)))
        parts.append(hashlib.sha256(data).digest())
        parts.append(data)
        total_size += entry_len
    return b"".join(parts)


def unpack_archive(blob: bytes) -> list[ArchiveEntry]:
    """Unpack and strictly verify a canonical KQA1 multi-file archive."""
    if not isinstance(blob, (bytes, bytearray)):
        raise QrStreamError("Archive blob must be bytes")
    data = bytes(blob)
    if len(data) < 6 or len(data) > MAX_PAYLOAD_BYTES:
        raise QrStreamError("KQA1 archive size out of bounds")
    if data[:4] != ARCHIVE_MAGIC:
        raise QrStreamError("Invalid KQA1 archive magic")
    count = struct.unpack(">H", data[4:6])[0]
    if count < 1 or count > MAX_ARCHIVE_FILES:
        raise QrStreamError(f"KQA1 file count {count} out of bounds (1..{MAX_ARCHIVE_FILES})")
    pos = 6
    seen: set[str] = set()
    entries: list[ArchiveEntry] = []
    for _ in range(count):
        if pos + 2 > len(data):
            raise QrStreamError("Truncated KQA1 entry name length")
        name_len = struct.unpack(">H", data[pos : pos + 2])[0]
        pos += 2
        if name_len < 1 or name_len > MAX_NAME_BYTES or pos + name_len + 4 + 32 > len(data):
            raise QrStreamError("Truncated or invalid KQA1 entry header")
        try:
            name = data[pos : pos + name_len].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise QrStreamError("Invalid UTF-8 filename in KQA1 archive") from exc
        safe_name = validate_filename(name)
        norm_key = safe_name.lower()
        if norm_key in seen:
            raise QrStreamError(f"Duplicate filename in KQA1 archive: {safe_name}")
        seen.add(norm_key)
        pos += name_len

        entry_len = struct.unpack(">I", data[pos : pos + 4])[0]
        pos += 4
        expected_sha = data[pos : pos + 32]
        pos += 32
        if entry_len > MAX_PAYLOAD_BYTES or pos + entry_len > len(data):
            raise QrStreamError("Truncated KQA1 entry payload")
        entry_data = data[pos : pos + entry_len]
        pos += entry_len
        actual_sha = hashlib.sha256(entry_data).digest()
        if not hmac.compare_digest(actual_sha, expected_sha):
            raise QrStreamError(f"SHA-256 mismatch for archive entry '{safe_name}'")
        entries.append(ArchiveEntry(name=safe_name, data=entry_data, sha256=actual_sha.hex()))
    if pos != len(data):
        raise QrStreamError("Trailing bytes detected in KQA1 archive")
    return entries


def encode_archive_stream(
    files: list[tuple[str, bytes]] | tuple[tuple[str, bytes], ...],
    *,
    archive_name: str = "bundle.kqa1",
    chunk_bytes: int = DEFAULT_CHUNK_BYTES,
    transfer_id: str | None = None,
    passphrase: str | None = None,
    salt: bytes | None = None,
    nonce: bytes | None = None,
    iterations: int = DEFAULT_KDF_ITERATIONS,
) -> list[str]:
    """Pack multiple files into a KQA1 archive and encode it into KQR1 QR frames."""
    blob = pack_archive(files)
    return encode_stream(
        blob,
        filename=validate_filename(archive_name),
        chunk_bytes=chunk_bytes,
        transfer_id=transfer_id,
        passphrase=passphrase,
        salt=salt,
        nonce=nonce,
        iterations=iterations,
    )


def decode_archive_stream(
    frames: list[str] | tuple[str, ...],
    passphrase: str | None = None,
) -> list[ArchiveEntry]:
    """Reassemble KQR1 frames, verify envelope/passphrase, and unpack verified KQA1 entries."""
    payload = decode_stream(frames, passphrase=passphrase)
    return unpack_archive(payload.data)


def write_archive_entries(entries: list[ArchiveEntry], dest_dir: str | Path) -> list[Path]:
    """Safely extract verified KQA1 entries into `dest_dir` (no traversal, symlink, or overwrite)."""
    out_dir = Path(dest_dir)
    if out_dir.is_symlink():
        raise QrStreamError("Destination directory must not be a symlink")
    out_dir.mkdir(parents=True, exist_ok=True)
    resolved_dir = out_dir.resolve()
    written: list[Path] = []
    for entry in entries:
        safe_name = validate_filename(entry.name)
        candidate = out_dir / safe_name
        counter = 2
        stem, dot, ext = safe_name.rpartition(".")
        while candidate.exists() or candidate.is_symlink():
            next_name = f"{stem} ({counter}).{ext}" if dot and stem else f"{safe_name} ({counter})"
            candidate = out_dir / next_name
            counter += 1
        if candidate.parent.resolve() != resolved_dir:
            raise QrStreamError("Path escape detected")
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(entry.data)
            fh.flush()
            os.fsync(fh.fileno())
        written.append(candidate)
    return written
