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
import fcntl
import hmac
import ipaddress
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import struct
import threading
import time
from typing import Callable
import unicodedata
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
MSG_COMMIT = 0x07

SAS_NONCE_SIZE = 16
MAX_HELLO_SIZE = 16 * 1024
HELLO_TIMEOUT = 10.0
DATA_TIMEOUT = 30.0
CONFIRM_TIMEOUT = 120.0  # two people compare the code
MAX_NAME_BYTES = 200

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
class Offer:
    """What a sender wants to deliver; `sas_code` must match the code on its screen."""
    sas_code: str
    name: str
    size: int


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


def commitment(sender_pub: bytes) -> bytes:
    """Fixes the sender's key before the receiver answers with a fresh nonce.

    Without both, someone in the middle could try keys until the two 6-digit codes match.
    """
    return hashlib.sha256(b"KDRP1-COMMIT" + sender_pub).digest()


def derive_session_keys(
    shared_secret: bytes, sender_pub: bytes, receiver_pub: bytes, sas_nonce: bytes = b""
) -> SessionKeys:
    """Derive AES-256-GCM key, 4-byte nonce prefix, and 6-digit SAS code."""
    if len(shared_secret) != 32 or len(sender_pub) != 32 or len(receiver_pub) != 32:
        raise DropError("Invalid key derivation input lengths")
    salt = hashlib.sha256(b"KDRP1-SALT" + sender_pub + receiver_pub).digest()
    enc_key = hkdf_sha256(salt, shared_secret, INFO_ENC_KEY, 32)
    nonce_prefix = hkdf_sha256(salt, shared_secret, INFO_NONCE_PFX, 4)
    sas_bytes = hkdf_sha256(salt, shared_secret, INFO_SAS + sas_nonce, 4)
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


_BIDI = "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
_LOCAL_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",
    "127.0.0.0/8", "::1/128", "fe80::/10", "fc00::/7",
))


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name.replace("\\", "/"))
    base = "".join(c for c in base if unicodedata.category(c) not in ("Cc", "Cs") and c not in _BIDI)
    base = base.strip().lstrip(".").strip()
    if not base:
        return "kaerudrop.bin"
    if len(base.encode("utf-8")) <= MAX_NAME_BYTES:
        return base
    # File systems count bytes, not characters. Keep the extension.
    stem, dot, ext = base.rpartition(".")
    tail = f".{ext}" if dot and stem and ext.isascii() and len(ext) <= 16 else ""
    stem = base.removesuffix(tail) if tail else base
    room = MAX_NAME_BYTES - len(tail)
    return stem.encode("utf-8")[:room].decode("utf-8", errors="ignore") + tail


def is_local_peer(ip: str) -> bool:
    """Private, link-local, loopback, IPv6 ULA and shared (100.64.0.0/10, overlay VPN) addresses."""
    addr = ipaddress.ip_address(ip.split("%")[0])
    addr = getattr(addr, "ipv4_mapped", None) or addr
    return any(addr.version == net.version and addr in net for net in _LOCAL_NETS)


def _resolve_local(host: str, port: int) -> tuple[str, int]:
    try:
        ip = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)[0][4][0]
    except OSError as exc:
        raise DropError(f"Unknown host: {host}") from exc
    if not is_local_peer(ip):
        raise DropError(f"{host} is not on your local network. Kaeru Drop never sends over the internet.")
    return ip, port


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
    name = (qs.get("name") or [""])[0]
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


def recv_frame(sock: socket.socket, limit: int = MAX_FRAME_SIZE) -> tuple[int, bytes]:
    header = _recv_exact(sock, 5)
    msg_type, length = struct.unpack(">BI", header)
    if length > limit:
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
    confirm_sas: Callable[[str], bool] | None = None,
    timeout: float = 15.0,
) -> TransferResult:
    """Connect to a KaeruDrop receiver and stream a file encrypted under KDRP1.

    Without `expected_receiver_pub` (no pairing link) nothing is sent until `confirm_sas` says the
    receiver shows the same code.
    """
    src = Path(file_path)
    if not src.is_file():
        raise DropError(f"File not found: {src}")
    t0 = time.monotonic()
    size = src.stat().st_size
    digest = sha256_file(src)
    peer = _resolve_local(host, port)
    sid = session_id or secrets.token_hex(6)
    s_priv, s_pub = generate_keypair()

    with socket.create_connection(peer, timeout=timeout) as sock:
        sock.settimeout(timeout)
        sid_b = sid.encode("utf-8")[:64]
        send_frame(sock, MSG_COMMIT, PROTOCOL_MAGIC + commitment(s_pub))

        mtype, payload = recv_frame(sock)
        if mtype == MSG_ERROR:
            raise DropError(payload.decode("utf-8", errors="replace"))
        if mtype != MSG_HELLO_RECEIVER or len(payload) != 5 + 32 + 1 + SAS_NONCE_SIZE:
            raise DropError("Invalid HELLO_RECEIVER frame")
        if payload[:5] != PROTOCOL_MAGIC:
            raise DropError("Protocol magic mismatch")
        r_pub = payload[5:37]
        accepted = payload[37] == 1
        if not accepted:
            raise DropError("Receiver rejected transfer")
        if expected_receiver_pub is not None and not hmac.compare_digest(r_pub, expected_receiver_pub):
            raise DropError("Receiver public key mismatch (possible MITM)")

        send_frame(sock, MSG_HELLO_SENDER, PROTOCOL_MAGIC + s_pub + bytes([len(sid_b)]) + sid_b)
        keys = derive_session_keys(x25519_shared(s_priv, r_pub), s_pub, r_pub, payload[38:])
        if on_sas:
            on_sas(keys.sas_code)
        if expected_receiver_pub is None and not (confirm_sas and confirm_sas(keys.sas_code)):
            raise DropError("Codes were not confirmed. Nothing was sent.")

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

        # The receiver may still be looking at the offer, and checks the file after the last chunk.
        sock.settimeout(max(timeout, CONFIRM_TIMEOUT))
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
    accept: Callable[[Offer], bool] | None = None,
    timeout: float = 120.0,
    stop_event: threading.Event | None = None,
) -> TransferResult:
    """Listen for a single KDRP1 transfer, verify per-chunk GCM + SHA-256, and save to `dest_dir`.

    `accept` is asked before anything is stored; refusing tells the sender and ends the session.
    """
    out_dir = Path(dest_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    r_priv, r_pub = keypair or generate_keypair()

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((bind_host, port))
    actual_port = srv.getsockname()[1]
    srv.listen(1)
    srv.settimeout(0.5)

    try:
        if on_listening:
            on_listening(bind_host, actual_port, r_pub)
        deadline = time.monotonic() + timeout
        while True:
            if stop_event and stop_event.is_set():
                raise DropError("Cancelled")
            if time.monotonic() > deadline:
                raise DropError("Timed out waiting for sender")
            try:
                conn, peer_addr = srv.accept()
            except socket.timeout:
                continue
            with conn:
                if not peer_addr or not is_local_peer(peer_addr[0]):
                    continue
                try:
                    keys, meta = _handshake(conn, r_priv, r_pub, on_sas)
                except Exception:  # a port scan or a broken client: keep waiting for the real sender
                    continue
                return _receive_file(conn, keys, meta, out_dir, on_progress, accept, stop_event)
    finally:
        srv.close()


def _handshake(conn, r_priv: bytes, r_pub: bytes, on_sas) -> tuple[SessionKeys, dict]:
    """Everything up to the encrypted file description, which only the session's sender can write."""
    conn.settimeout(HELLO_TIMEOUT)
    mtype, commit = recv_frame(conn, MAX_HELLO_SIZE)
    if mtype != MSG_COMMIT or len(commit) != 5 + 32 or commit[:5] != PROTOCOL_MAGIC:
        send_frame(conn, MSG_ERROR, b"Update KaeruDrop on the sending device")
        raise DropError("Invalid COMMIT frame")
    sas_nonce = secrets.token_bytes(SAS_NONCE_SIZE)
    send_frame(conn, MSG_HELLO_RECEIVER, PROTOCOL_MAGIC + r_pub + b"\x01" + sas_nonce)
    mtype, payload = recv_frame(conn, MAX_HELLO_SIZE)
    if mtype != MSG_HELLO_SENDER or len(payload) < 38 or payload[:5] != PROTOCOL_MAGIC:
        send_frame(conn, MSG_ERROR, b"Invalid HELLO_SENDER")
        raise DropError("Invalid HELLO_SENDER frame")
    s_pub = payload[5:37]
    if len(payload) != 38 + payload[37]:
        raise DropError("Malformed HELLO_SENDER session id")
    if not hmac.compare_digest(commitment(s_pub), commit[5:]):
        send_frame(conn, MSG_ERROR, b"Sender key changed during the handshake")
        raise DropError("Commitment mismatch")
    keys = derive_session_keys(x25519_shared(r_priv, s_pub), s_pub, r_pub, sas_nonce)
    if on_sas:
        on_sas(keys.sas_code)

    conn.settimeout(CONFIRM_TIMEOUT)  # the sender may be comparing the code
    mtype, meta_ct = recv_frame(conn, MAX_HELLO_SIZE)
    if mtype != MSG_FILE_META:
        raise DropError("Expected FILE_META")
    meta = json.loads(decrypt_chunk(keys, META_NONCE_INDEX, False, meta_ct).decode("utf-8"))
    return keys, {"name": sanitize_filename(str(meta["name"])), "size": int(meta["size"]),
                  "sha256": str(meta["sha256"]).lower()}


def _free_name(folder: Path, name: str) -> Path:
    """Never overwrites: "a.txt", then "a (2).txt", "a (3).txt"..."""
    path, count = folder / name, 2
    while path.exists():
        path = folder / f"{Path(name).stem} ({count}){Path(name).suffix}"
        count += 1
    return path


def _receive_file(conn, keys: SessionKeys, meta: dict, out_dir: Path, on_progress, accept, stop_event) -> TransferResult:
    t0 = time.monotonic()
    size = meta["size"]

    def refuse(reason: str):
        try:
            send_frame(conn, MSG_ERROR, reason.encode("utf-8"))
        except OSError:
            pass
        raise DropError(reason)

    if size < 0 or size > shutil.disk_usage(out_dir).free:
        refuse(f"Not enough free space for {size} bytes")
    if accept and not accept(Offer(keys.sas_code, meta["name"], size)):
        refuse("Receiver declined the file")

    conn.settimeout(DATA_TIMEOUT)
    tmp_path = out_dir / f".kaerudrop-{secrets.token_hex(8)}.part"
    hasher = hashlib.sha256()
    received = expected_idx = 0
    try:
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "wb") as fh:
            while True:
                if stop_event and stop_event.is_set():
                    refuse("Cancelled")
                mtype, frame = recv_frame(conn)
                if mtype == MSG_ERROR:
                    raise DropError(frame.decode("utf-8", errors="replace")[:200])
                if mtype != MSG_DATA_CHUNK or len(frame) < 9 + 16:
                    raise DropError("Invalid DATA_CHUNK")
                idx, final_byte = struct.unpack(">QB", frame[:9])
                if idx != expected_idx:
                    raise DropError(f"Out-of-order chunk: got {idx}, expected {expected_idx}")
                is_final = final_byte == 1
                block = decrypt_chunk(keys, idx, is_final, frame[9:])
                if not block and not is_final:
                    raise DropError("Empty chunk")
                received += len(block)
                if received > size:
                    refuse("More data than announced")
                fh.write(block)
                hasher.update(block)
                expected_idx += 1
                if on_progress:
                    on_progress(received, size)
                if is_final:
                    break
            fh.flush()
            os.fsync(fh.fileno())
        actual_sha = hasher.hexdigest()
        if received != size or actual_sha != meta["sha256"]:
            refuse("Integrity check failed")
        final_path = _free_name(out_dir, meta["name"])
        tmp_path.replace(final_path)
    finally:
        tmp_path.unlink(missing_ok=True)

    send_frame(conn, MSG_DONE_ACK, decrypt_or_encrypt_ack(keys, {"ok": True, "sha256": actual_sha, "bytes": received}))
    return TransferResult(final_path, final_path.name, received, actual_sha, keys.sas_code, time.monotonic() - t0)


def decrypt_or_encrypt_ack(keys: SessionKeys, ack: dict) -> bytes:
    return encrypt_chunk(keys, ACK_NONCE_INDEX, True, json.dumps(ack).encode("utf-8"))


def pick_lan_addresses(found: list[tuple[str, str]]) -> list[str]:
    """Wi-Fi, USB and cable first; loopback, mobile data and container bridges never."""
    never = ("lo", "rmnet", "wwan", "ccmni", "docker", "veth", "virbr", "br-", "waydroid", "lxc", "dummy")
    first = ("wl", "en", "eth", "usb", "rndis", "ncm")
    usable = [(name, ip) for name, ip in found if not name.startswith(never) and not ip.startswith("127.")]
    return [ip for _, ip in sorted(usable, key=lambda item: not item[0].startswith(first))]


def local_lan_addresses() -> list[str]:
    """This device's IPv4 addresses on local links, best first. Empty when there is no local network."""
    found: list[tuple[str, str]] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _, name in socket.if_nameindex():
            try:
                raw = fcntl.ioctl(sock.fileno(), 0x8915, struct.pack("256s", name.encode()[:15]))  # SIOCGIFADDR
            except OSError:
                continue
            found.append((name, socket.inet_ntoa(raw[20:24])))
    return pick_lan_addresses(found)


# ------------------------------------------------------------------ Air-Gap KQR1 QR Stream

def _qr_stream_mod():
    import kaeru_qr_stream as qr_stream
    return qr_stream


def encode_airgap_bytes(
    data: bytes,
    filename: str = "payload.bin",
    passphrase: str | None = None,
    chunk_bytes: int | None = None,
    transfer_id: str | None = None,
) -> list[str]:
    """Encode raw bytes into canonical KQR1 animated QR frame strings."""
    qs = _qr_stream_mod()
    try:
        return qs.encode_stream(
            data,
            filename=qs.sanitize_filename(filename),
            chunk_bytes=qs.DEFAULT_CHUNK_BYTES if chunk_bytes is None else chunk_bytes,
            transfer_id=transfer_id,
            passphrase=passphrase or None,
        )
    except qs.QrStreamError as exc:
        raise DropError(str(exc)) from exc


def _read_regular_file_bounded(src: Path, max_bytes: int) -> bytes:
    import stat as _stat

    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise DropError(f"Not a regular file: {src}") from exc
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not _stat.S_ISREG(st.st_mode):
            raise DropError(f"Not a regular file: {src}")
        if st.st_size > max_bytes:
            raise DropError(f"File exceeds {max_bytes // 1024} KiB air-gap QR limit")
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise DropError(f"File exceeds {max_bytes // 1024} KiB air-gap QR limit")
    return data


def encode_airgap_file(
    file_path: str | Path,
    passphrase: str | None = None,
    chunk_bytes: int | None = None,
    transfer_id: str | None = None,
) -> list[str]:
    """Read a small file (<= 256 KiB, non-symlink) and encode it as KQR1 QR frames."""
    qs = _qr_stream_mod()
    src = Path(file_path)
    data = _read_regular_file_bounded(src, qs.MAX_PAYLOAD_BYTES)
    return encode_airgap_bytes(
        data,
        filename=src.name,
        passphrase=passphrase,
        chunk_bytes=chunk_bytes,
        transfer_id=transfer_id,
    )


def decode_airgap_frames(
    frames: list[str] | tuple[str, ...],
    passphrase: str | None = None,
):
    """Reassemble and SHA-256 verify KQR1 QR frames into a `QrStreamPayload`."""
    qs = _qr_stream_mod()
    try:
        return qs.decode_stream(list(frames), passphrase=passphrase or None)
    except qs.QrStreamError as exc:
        raise DropError(str(exc)) from exc


def save_airgap_payload(payload, dest_dir: str | Path) -> Path:
    """Safely save a verified KQR1 payload to `dest_dir` (no traversal, symlink, or overwrite)."""
    qs = _qr_stream_mod()
    try:
        return qs.write_received_payload(payload, dest_dir)
    except qs.QrStreamError as exc:
        raise DropError(str(exc)) from exc


def encode_airgap_archive(
    file_paths: list[str | Path] | tuple[str | Path, ...],
    *,
    passphrase: str | None = None,
    chunk_bytes: int | None = None,
    transfer_id: str | None = None,
) -> list[str]:
    """Pack multiple regular non-symlink files into a KQA1 archive and encode as KQR1 frames."""
    qs = _qr_stream_mod()
    entries: list[tuple[str, bytes]] = []
    total = 0
    for fp in file_paths:
        src = Path(fp)
        remaining = qs.MAX_PAYLOAD_BYTES - total
        if remaining < 0:
            raise DropError(f"Archive exceeds {qs.MAX_PAYLOAD_BYTES // 1024} KiB air-gap limit")
        raw = _read_regular_file_bounded(src, remaining)
        total += len(raw)
        entries.append((qs.sanitize_filename(src.name), raw))
    try:
        return qs.encode_archive_stream(
            entries,
            chunk_bytes=qs.DEFAULT_CHUNK_BYTES if chunk_bytes is None else chunk_bytes,
            transfer_id=transfer_id,
            passphrase=passphrase or None,
        )
    except qs.QrStreamError as exc:
        raise DropError(str(exc)) from exc


def decode_airgap_archive(
    frames: list[str] | tuple[str, ...],
    passphrase: str | None = None,
):
    """Reassemble and verify a KQA1 multi-file archive from KQR1 frames."""
    qs = _qr_stream_mod()
    try:
        return qs.decode_archive_stream(list(frames), passphrase=passphrase or None)
    except qs.QrStreamError as exc:
        raise DropError(str(exc)) from exc


def save_airgap_archive(entries, dest_dir: str | Path) -> list[Path]:
    """Safely extract verified KQA1 archive entries into `dest_dir`."""
    qs = _qr_stream_mod()
    try:
        return qs.write_archive_entries(entries, dest_dir)
    except qs.QrStreamError as exc:
        raise DropError(str(exc)) from exc
