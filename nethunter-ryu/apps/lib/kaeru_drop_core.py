# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python wire-compatible core for KaeruDrop (`KDRP1` protocol).

Offline P2P encrypted file transfer over LAN or USB-NCM TCP:
- Ephemeral X25519 key exchange (RFC 7748)
- HKDF-SHA256 key derivation + 6-digit SAS verification code
- AES-256-GCM chunked streaming with per-chunk nonce, AAD & 16-byte tag
- Whole-file SHA-256 integrity verification
- `kaerudrop://` QR URI encoding/parsing (compatible with `KaeruQR`)
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import struct
import threading
import time
from typing import Callable
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

PROTOCOL_MAGIC = b"KDRP1"
DEFAULT_PORT = 47821
DEFAULT_CHUNK_SIZE = 65536
MAX_FRAME_SIZE = 16 * 1024 * 1024

MSG_HELLO_SENDER = 0x01
MSG_HELLO_RECEIVER = 0x02
MSG_FILE_META = 0x03
MSG_DATA_CHUNK = 0x04
MSG_DONE_ACK = 0x05
MSG_ERROR = 0x06

META_NONCE_INDEX = 0xFFFFFFFFFFFFFFFF
ACK_NONCE_INDEX = 0xFFFFFFFFFFFFFFFE

INFO_ENC_KEY = b"KDRP1-ENC-KEY"
INFO_NONCE_PFX = b"KDRP1-NONCE-PFX"
INFO_SAS = b"KDRP1-SAS"


class DropError(Exception):
    """Protocol, crypto, or framing error during a KaeruDrop transfer."""


@dataclass(frozen=True)
class DropUri:
    host: str
    port: int
    pub_raw: bytes
    session_id: str
    name: str = ""
    size: int = 0


@dataclass(frozen=True)
class SessionKeys:
    enc_key: bytes       # 32 bytes AES-256-GCM
    nonce_prefix: bytes  # 4 bytes
    sas_code: str        # 6 digits


@dataclass(frozen=True)
class TransferMeta:
    name: str
    size: int
    sha256: str
    chunk_size: int = DEFAULT_CHUNK_SIZE


@dataclass(frozen=True)
class TransferResult:
    path: Path
    name: str
    size: int
    sha256: str
    sas_code: str
    elapsed_s: float


def b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    pad = "=" * ((4 - len(text) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(text + pad)
    except Exception as exc:
        raise DropError("Invalid base64url field") from exc


def generate_keypair() -> tuple[bytes, bytes]:
    """Return `(private_raw_32, public_raw_32)` X25519 keypair."""
    priv = X25519PrivateKey.generate()
    priv_raw = priv.private_bytes_raw()
    pub_raw = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return priv_raw, pub_raw


def x25519_public_from_private(priv_raw: bytes) -> bytes:
    if len(priv_raw) != 32:
        raise DropError("X25519 private key must be 32 bytes")
    priv = X25519PrivateKey.from_private_bytes(priv_raw)
    return priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def x25519_shared(priv_raw: bytes, peer_pub_raw: bytes) -> bytes:
    if len(priv_raw) != 32 or len(peer_pub_raw) != 32:
        raise DropError("X25519 keys must be 32 bytes")
    priv = X25519PrivateKey.from_private_bytes(priv_raw)
    peer = X25519PublicKey.from_public_bytes(peer_pub_raw)
    secret = priv.exchange(peer)
    if secret == b"\x00" * 32:
        raise DropError("Rejected low-order X25519 peer public key")
    return secret


def hkdf_sha256(salt: bytes, ikm: bytes, info: bytes, length: int) -> bytes:
    """RFC 5869 HKDF-SHA256."""
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out = b""
    t = b""
    counter = 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([counter]), hashlib.sha256).digest()
        out += t
        counter += 1
    return out[:length]


def derive_session_keys(
    shared_secret: bytes, sender_pub: bytes, receiver_pub: bytes
) -> SessionKeys:
    """Derive AES-256-GCM key, 4-byte nonce prefix, and 6-digit SAS code."""
    if len(shared_secret) != 32 or len(sender_pub) != 32 or len(receiver_pub) != 32:
        raise DropError("Invalid key derivation input lengths")
    salt = hashlib.sha256(b"KDRP1-SALT" + sender_pub + receiver_pub).digest()
    enc_key = hkdf_sha256(salt, shared_secret, INFO_ENC_KEY, 32)
    nonce_prefix = hkdf_sha256(salt, shared_secret, INFO_NONCE_PFX, 4)
    sas_bytes = hkdf_sha256(salt, shared_secret, INFO_SAS, 4)
    sas_num = struct.unpack(">I", sas_bytes)[0] % 1_000_000
    return SessionKeys(enc_key=enc_key, nonce_prefix=nonce_prefix, sas_code=f"{sas_num:06d}")


def chunk_nonce(nonce_prefix: bytes, index: int) -> bytes:
    if len(nonce_prefix) != 4:
        raise DropError("nonce_prefix must be 4 bytes")
    return nonce_prefix + struct.pack(">Q", index)


def chunk_aad(index: int, is_final: bool) -> bytes:
    return PROTOCOL_MAGIC + struct.pack(">QB", index, 1 if is_final else 0)


def encrypt_chunk(keys: SessionKeys, index: int, is_final: bool, plaintext: bytes) -> bytes:
    nonce = chunk_nonce(keys.nonce_prefix, index)
    aad = chunk_aad(index, is_final)
    return AESGCM(keys.enc_key).encrypt(nonce, plaintext, aad)


def decrypt_chunk(keys: SessionKeys, index: int, is_final: bool, ciphertext: bytes) -> bytes:
    nonce = chunk_nonce(keys.nonce_prefix, index)
    aad = chunk_aad(index, is_final)
    try:
        return AESGCM(keys.enc_key).decrypt(nonce, ciphertext, aad)
    except Exception as exc:
        raise DropError(f"AES-GCM verification failed on chunk {index}") from exc


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name.replace("\\", "/")).strip()
    if not base or base in (".", ".."):
        return "kaerudrop.bin"
    return base[:200]


def format_drop_uri(
    host: str, port: int, pub_raw: bytes, session_id: str, name: str = "", size: int = 0
) -> str:
    if len(pub_raw) != 32:
        raise DropError("pub_raw must be 32 bytes")
    params = {
        "host": host,
        "port": str(port),
        "pub": b64url_encode(pub_raw),
        "id": session_id,
    }
    if name:
        params["name"] = name
    if size > 0:
        params["size"] = str(size)
    return f"kaerudrop://v1?{urlencode(params, quote_via=quote)}"


def parse_drop_uri(uri: str) -> DropUri:
    parsed = urlparse(uri.strip())
    if parsed.scheme.lower() != "kaerudrop" or parsed.netloc.lower() != "v1":
        raise DropError("Expected kaerudrop://v1?... URI")
    qs = parse_qs(parsed.query)
    host = (qs.get("host") or [""])[0].strip()
    port_s = (qs.get("port") or [""])[0].strip()
    pub_s = (qs.get("pub") or [""])[0].strip()
    sid = (qs.get("id") or [""])[0].strip()
    if not host or not port_s or not pub_s or not sid:
        raise DropError("Missing required fields in kaerudrop:// URI")
    try:
        port = int(port_s)
    except ValueError as exc:
        raise DropError("Invalid port in kaerudrop:// URI") from exc
    if not (1 <= port <= 65535):
        raise DropError("Port out of range")
    pub_raw = b64url_decode(pub_s)
    if len(pub_raw) != 32:
        raise DropError("Public key must be 32 bytes")
    name = unquote((qs.get("name") or [""])[0])
    size_s = (qs.get("size") or ["0"])[0]
    try:
        size = max(0, int(size_s))
    except ValueError:
        size = 0
    return DropUri(host=host, port=port, pub_raw=pub_raw, session_id=sid, name=name, size=size)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while block := fh.read(131072):
            h.update(block)
    return h.hexdigest()


# ------------------------------------------------------------------ TCP framing

def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise DropError("Connection closed unexpectedly")
        buf.extend(chunk)
    return bytes(buf)


def send_frame(sock: socket.socket, msg_type: int, payload: bytes) -> None:
    if len(payload) > MAX_FRAME_SIZE:
        raise DropError(f"Frame payload too large: {len(payload)}")
    sock.sendall(struct.pack(">BI", msg_type, len(payload)) + payload)


def recv_frame(sock: socket.socket) -> tuple[int, bytes]:
    header = _recv_exact(sock, 5)
    msg_type, length = struct.unpack(">BI", header)
    if length > MAX_FRAME_SIZE:
        raise DropError(f"Incoming frame too large: {length}")
    payload = _recv_exact(sock, length) if length else b""
    return msg_type, payload


def send_file(
    host: str,
    port: int,
    file_path: str | Path,
    expected_receiver_pub: bytes | None = None,
    session_id: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    on_progress: Callable[[int, int], None] | None = None,
    on_sas: Callable[[str], None] | None = None,
    timeout: float = 15.0,
) -> TransferResult:
    """Connect to a KaeruDrop receiver and stream a file encrypted under KDRP1."""
    src = Path(file_path)
    if not src.is_file():
        raise DropError(f"File not found: {src}")
    t0 = time.monotonic()
    size = src.stat().st_size
    digest = sha256_file(src)
    sid = session_id or secrets.token_hex(6)
    s_priv, s_pub = generate_keypair()

    with socket.create_connection((host, port), timeout=timeout) as sock:
        sock.settimeout(timeout)
        sid_b = sid.encode("utf-8")[:64]
        send_frame(sock, MSG_HELLO_SENDER, PROTOCOL_MAGIC + s_pub + bytes([len(sid_b)]) + sid_b)

        mtype, payload = recv_frame(sock)
        if mtype == MSG_ERROR:
            raise DropError(payload.decode("utf-8", errors="replace"))
        if mtype != MSG_HELLO_RECEIVER or len(payload) != 5 + 32 + 1:
            raise DropError("Invalid HELLO_RECEIVER frame")
        if payload[:5] != PROTOCOL_MAGIC:
            raise DropError("Protocol magic mismatch")
        r_pub = payload[5:37]
        accepted = payload[37] == 1
        if not accepted:
            raise DropError("Receiver rejected transfer")
        if expected_receiver_pub is not None and not hmac.compare_digest(r_pub, expected_receiver_pub):
            raise DropError("Receiver public key mismatch (possible MITM)")

        keys = derive_session_keys(x25519_shared(s_priv, r_pub), s_pub, r_pub)
        if on_sas:
            on_sas(keys.sas_code)

        meta = {
            "name": sanitize_filename(src.name),
            "size": size,
            "sha256": digest,
            "chunk_size": chunk_size,
        }
        meta_ct = encrypt_chunk(keys, META_NONCE_INDEX, False, json.dumps(meta).encode("utf-8"))
        send_frame(sock, MSG_FILE_META, meta_ct)

        sent = 0
        idx = 0
        with src.open("rb") as fh:
            if size == 0:
                ct = encrypt_chunk(keys, 0, True, b"")
                send_frame(sock, MSG_DATA_CHUNK, struct.pack(">QB", 0, 1) + ct)
            else:
                while sent < size:
                    block = fh.read(chunk_size)
                    if not block:
                        break
                    sent += len(block)
                    is_final = sent >= size
                    ct = encrypt_chunk(keys, idx, is_final, block)
                    send_frame(sock, MSG_DATA_CHUNK, struct.pack(">QB", idx, 1 if is_final else 0) + ct)
                    idx += 1
                    if on_progress:
                        on_progress(sent, size)

        mtype, ack_ct = recv_frame(sock)
        if mtype == MSG_ERROR:
            raise DropError(ack_ct.decode("utf-8", errors="replace"))
        if mtype != MSG_DONE_ACK:
            raise DropError("Expected DONE_ACK")
        ack = json.loads(decrypt_chunk(keys, ACK_NONCE_INDEX, True, ack_ct).decode("utf-8"))
        if not ack.get("ok") or ack.get("sha256") != digest:
            raise DropError("Receiver reported SHA-256 mismatch")
        return TransferResult(
            path=src,
            name=meta["name"],
            size=size,
            sha256=digest,
            sas_code=keys.sas_code,
            elapsed_s=time.monotonic() - t0,
        )


def receive_one(
    dest_dir: str | Path,
    bind_host: str = "0.0.0.0",
    port: int = DEFAULT_PORT,
    keypair: tuple[bytes, bytes] | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    on_sas: Callable[[str], None] | None = None,
    on_listening: Callable[[str, int, bytes], None] | None = None,
    timeout: float = 120.0,
    stop_event: threading.Event | None = None,
) -> TransferResult:
    """Listen for a single KDRP1 transfer, verify per-chunk GCM + SHA-256, and save to `dest_dir`."""
    out_dir = Path(dest_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    r_priv, r_pub = keypair or generate_keypair()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((bind_host, port))
    actual_port = srv.getsockname()[1]
    srv.listen(1)
    srv.settimeout(0.5 if stop_event else timeout)

    try:
        if on_listening:
            on_listening(bind_host, actual_port, r_pub)
        deadline = time.monotonic() + timeout
        conn = None
        while conn is None:
            if stop_event and stop_event.is_set():
                raise DropError("Cancelled")
            if time.monotonic() > deadline:
                raise DropError("Timed out waiting for sender")
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue

        with conn:
            t0 = time.monotonic()
            conn.settimeout(timeout)
            mtype, payload = recv_frame(conn)
            if mtype != MSG_HELLO_SENDER or len(payload) < 5 + 32 + 1:
                send_frame(conn, MSG_ERROR, b"Invalid HELLO_SENDER")
                raise DropError("Invalid HELLO_SENDER frame")
            if payload[:5] != PROTOCOL_MAGIC:
                send_frame(conn, MSG_ERROR, b"Protocol mismatch")
                raise DropError("Protocol magic mismatch")
            s_pub = payload[5:37]
            sid_len = payload[37]
            if len(payload) != 38 + sid_len:
                raise DropError("Malformed HELLO_SENDER session id")

            send_frame(conn, MSG_HELLO_RECEIVER, PROTOCOL_MAGIC + r_pub + b"\x01")
            keys = derive_session_keys(x25519_shared(r_priv, s_pub), s_pub, r_pub)
            if on_sas:
                on_sas(keys.sas_code)

            mtype, meta_ct = recv_frame(conn)
            if mtype != MSG_FILE_META:
                raise DropError("Expected FILE_META")
            meta_obj = json.loads(decrypt_chunk(keys, META_NONCE_INDEX, False, meta_ct).decode("utf-8"))
            name = sanitize_filename(str(meta_obj["name"]))
            expected_size = int(meta_obj["size"])
            expected_sha = str(meta_obj["sha256"]).lower()

            tmp_path = out_dir / f".{name}.{secrets.token_hex(4)}.part"
            hasher = hashlib.sha256()
            received = 0
            expected_idx = 0
            try:
                with tmp_path.open("wb") as fh:
                    while True:
                        mtype, frame = recv_frame(conn)
                        if mtype == MSG_ERROR:
                            raise DropError(frame.decode("utf-8", errors="replace"))
                        if mtype != MSG_DATA_CHUNK or len(frame) < 9 + 16:
                            raise DropError("Invalid DATA_CHUNK")
                        idx, is_final_b = struct.unpack(">QB", frame[:9])
                        if idx != expected_idx:
                            raise DropError(f"Out-of-order chunk: got {idx}, expected {expected_idx}")
                        is_final = is_final_b == 1
                        pt = decrypt_chunk(keys, idx, is_final, frame[9:])
                        fh.write(pt)
                        hasher.update(pt)
                        received += len(pt)
                        expected_idx += 1
                        if on_progress:
                            on_progress(received, expected_size)
                        if is_final:
                            break
                actual_sha = hasher.hexdigest()
                if received != expected_size or actual_sha != expected_sha:
                    send_frame(conn, MSG_ERROR, b"Integrity check failed")
                    raise DropError("SHA-256 or byte count mismatch")
                final_path = out_dir / name
                if final_path.exists():
                    stem, suffix = final_path.stem, final_path.suffix
                    final_path = out_dir / f"{stem}-{int(time.time())}{suffix}"
                tmp_path.replace(final_path)
            except Exception:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                raise

            ack = {"ok": True, "sha256": actual_sha, "bytes": received}
            send_frame(conn, MSG_DONE_ACK, decrypt_or_encrypt_ack(keys, ack))
            return TransferResult(
                path=final_path,
                name=final_path.name,
                size=received,
                sha256=actual_sha,
                sas_code=keys.sas_code,
                elapsed_s=time.monotonic() - t0,
            )
    finally:
        srv.close()


def decrypt_or_encrypt_ack(keys: SessionKeys, ack: dict) -> bytes:
    return encrypt_chunk(keys, ACK_NONCE_INDEX, True, json.dumps(ack).encode("utf-8"))


def local_lan_addresses() -> list[str]:
    """Return local LAN / USB-NCM IPv4 addresses without making network requests."""
    addrs: list[str] = []
    # Check common Linux interfaces via /proc/net/fib_trie isn't necessary; use getaddrinfo + loopback fallback.
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, family=socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and ip not in addrs:
                addrs.append(ip)
    except OSError:
        pass
    if not addrs:
        addrs.append("127.0.0.1")
    return addrs
