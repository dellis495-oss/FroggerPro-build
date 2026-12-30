# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Cross-OS encrypted password, TOTP, and SSH key core for KaeruPass (KPV1).

Container format is 100% wire-compatible with Android Kotlin `PassVault.kt`:
  magic(4)="KPV1" | version(1)=1 | iterations(4, BE uint32) | salt(16) | nonce(12) | aes_256_gcm_ct_and_tag
AAD = exact 37-byte header.
"""
from __future__ import annotations

import base64
import csv
from dataclasses import dataclass, field
import datetime
import hashlib
import hmac
import io
import json
import math
import os
from pathlib import Path
import secrets
import struct
import tempfile
import time
from urllib.parse import parse_qs, quote, unquote, urlparse
import uuid
import xml.etree.ElementTree as ET

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"KPV1"
VERSION = 1
DEFAULT_ITERATIONS = 600_000
MIN_ITERATIONS = 1_000
SALT_LEN = 16
NONCE_LEN = 12
HEADER_LEN = 4 + 1 + 4 + SALT_LEN + NONCE_LEN  # 37 bytes
KEY_LEN = 32
DEFAULT_VAULT_DIR = Path("/mnt/ryu-shared/vaults")
DEFAULT_VAULT_FILE = DEFAULT_VAULT_DIR / "kaerupass.kpv"
FALLBACK_VAULT_DIR = Path.home() / ".local/share/ryukaeru/vaults"
CLIPBOARD_CLEAR_SECONDS = 45

FALLBACK_WORDS = (
    "anchor", "arrow", "ashen", "atlas", "badge", "basin", "blade", "bloom",
    "bravo", "briar", "brook", "cairn", "cedar", "chain", "chalk", "cinder",
    "cipher", "cliff", "clock", "cloud", "cobalt", "comet", "coral", "crane",
    "crest", "crow", "crypt", "dawn", "delta", "drift", "dune", "ember",
    "epoch", "fable", "falcon", "ferry", "field", "flint", "forge", "frost",
    "ghost", "glade", "glass", "grain", "grove", "guard", "harbor", "haven",
    "hawk", "heath", "helm", "heron", "hollow", "index", "iron", "ivory",
    "jade", "juniper", "kaeru", "katana", "keel", "kernel", "lantern", "latch",
    "ledge", "linen", "lotus", "lunar", "maple", "marsh", "meadow", "merit",
    "mesa", "metal", "mist", "moss", "nexus", "night", "north", "nova",
    "obsidian", "ochre", "olive", "onyx", "orbit", "otter", "oxide", "panel",
    "path", "pebble", "phase", "pilot", "pine", "pivot", "plume", "prism",
    "pulse", "quartz", "quiet", "quiver", "radar", "raven", "reed", "relay",
    "ridge", "river", "ronin", "rowan", "sable", "sage", "scale", "scout",
    "shard", "shell", "shield", "shore", "signal", "slate", "smoke", "solar",
    "spark", "spire", "spruce", "steel", "stone", "storm", "stream", "summit",
    "swift", "talon", "tempo", "thistle", "thorn", "tidal", "timber", "token",
    "torch", "tower", "trace", "trail", "umber", "unity", "vale", "vapor",
    "vault", "vector", "verge", "vigor", "viper", "visor", "watch", "wave",
    "willow", "winter", "wren", "zenith", "zephyr", "zinc", "zone", "amber",
)

AMBIGUOUS = set("0O1lI|`'\"")
SYMBOLS = "!@#$%^&*()-_=+[]{};:,.?/"
LOWER = "abcdefghijklmnopqrstuvwxyz"
UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id() -> str:
    return uuid.uuid4().hex


def default_vault_path() -> Path:
    """A file that is already there wins, so mounting the shared vault never hides existing passwords."""
    own = FALLBACK_VAULT_DIR / "kaerupass.kpv"
    if DEFAULT_VAULT_FILE.is_file():
        return DEFAULT_VAULT_FILE
    if not own.is_file() and any(os.access(d, os.W_OK) for d in (DEFAULT_VAULT_DIR, DEFAULT_VAULT_DIR.parent)):
        return DEFAULT_VAULT_FILE
    return own


@dataclass
class PassEntry:
    title: str
    username: str = ""
    password: str = ""
    url: str = ""
    totp_uri: str = ""
    ssh_key: str = ""
    notes: str = ""
    group: str = "General"
    tags: list[str] = field(default_factory=list)
    id: str = field(default_factory=_new_id)
    created_utc: str = field(default_factory=_utc_now)
    updated_utc: str = field(default_factory=_utc_now)
    updated_at: int = field(default_factory=lambda: int(time.time() * 1000))
    deleted: bool = False
    device_id: str = "linux"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "username": self.username,
            "password": self.password,
            "url": self.url,
            "totp_uri": self.totp_uri,
            "ssh_key": self.ssh_key,
            "notes": self.notes,
            "group": self.group or "General",
            "tags": [str(t).strip() for t in self.tags if str(t).strip()],
            "created_utc": self.created_utc,
            "updated_utc": self.updated_utc,
            "updatedAt": int(self.updated_at),
            "deleted": bool(self.deleted),
            "deviceId": str(self.device_id or "linux"),
        }

    @classmethod
    def from_dict(cls, data: dict) -> PassEntry:
        tags = data.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        return cls(
            id=str(data.get("id") or _new_id()),
            title=str(data.get("title") or "Untitled"),
            username=str(data.get("username") or ""),
            password=str(data.get("password") or ""),
            url=str(data.get("url") or ""),
            totp_uri=str(data.get("totp_uri") or ""),
            ssh_key=str(data.get("ssh_key") or ""),
            notes=str(data.get("notes") or ""),
            group=str(data.get("group") or "General"),
            tags=[str(t).strip() for t in tags if str(t).strip()],
            created_utc=str(data.get("created_utc") or _utc_now()),
            updated_utc=str(data.get("updated_utc") or _utc_now()),
            updated_at=int(data.get("updatedAt") or 0),
            deleted=bool(data.get("deleted", False)),
            device_id=str(data.get("deviceId") or "linux"),
        )


@dataclass
class PassVault:
    name: str = "Field Vault"
    entries: list[PassEntry] = field(default_factory=list)
    version: int = VERSION
    updated_utc: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "name": self.name,
            "updated_utc": self.updated_utc,
            "entries": [e.to_dict() for e in self.entries],
        }

    @classmethod
    def from_dict(cls, data: dict) -> PassVault:
        raw_entries = data.get("entries") or []
        return cls(
            version=int(data.get("version") or VERSION),
            name=str(data.get("name") or "Field Vault"),
            updated_utc=str(data.get("updated_utc") or _utc_now()),
            entries=[PassEntry.from_dict(e) for e in raw_entries if isinstance(e, dict)],
        )

    def add_or_update(self, entry: PassEntry) -> None:
        entry.updated_utc = _utc_now()
        self.updated_utc = entry.updated_utc
        for idx, existing in enumerate(self.entries):
            if existing.id == entry.id:
                self.entries[idx] = entry
                return
        self.entries.append(entry)

    def delete(self, entry_id: str) -> bool:
        before = len(self.entries)
        self.entries = [e for e in self.entries if e.id != entry_id]
        if len(self.entries) != before:
            self.updated_utc = _utc_now()
            return True
        return False

    def search(self, query: str = "", group: str = "") -> list[PassEntry]:
        q = query.strip().lower()
        g = group.strip().lower()
        out = []
        for e in self.entries:
            if g and g != "all" and e.group.lower() != g:
                continue
            if not q:
                out.append(e)
                continue
            hay = " ".join([e.title, e.username, e.url, e.group, e.notes, " ".join(e.tags)]).lower()
            if q in hay:
                out.append(e)
        return out

    def groups(self) -> list[str]:
        return sorted({e.group or "General" for e in self.entries})


# ---------------------------------------------------------------- crypto container (KPV1)

def derive_key(passphrase: str, salt: bytes, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase must not be empty")
    if iterations < MIN_ITERATIONS:
        raise ValueError(f"PBKDF2 iterations must be >= {MIN_ITERATIONS}")
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_LEN)


def encrypt_vault(
    vault: PassVault,
    passphrase: str,
    iterations: int = DEFAULT_ITERATIONS,
    salt: bytes | None = None,
    nonce: bytes | None = None,
) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase must not be empty")
    if iterations < MIN_ITERATIONS:
        raise ValueError(f"PBKDF2 iterations must be >= {MIN_ITERATIONS}")
    use_salt = salt if salt is not None else os.urandom(SALT_LEN)
    use_nonce = nonce if nonce is not None else os.urandom(NONCE_LEN)
    if len(use_salt) != SALT_LEN or len(use_nonce) != NONCE_LEN:
        raise ValueError("Invalid salt or nonce length")
    header = MAGIC + struct.pack(">BI", VERSION, iterations) + use_salt + use_nonce
    key = derive_key(passphrase, use_salt, iterations)
    plaintext = json.dumps(vault.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(key).encrypt(use_nonce, plaintext, header)
    return header + ct


def decrypt_vault(blob: bytes, passphrase: str, hmac_response: bytes | bytearray | None = None) -> PassVault:
    if len(blob) < 4:
        raise ValueError("Vault file is too short or truncated")
    if blob[:4] == b"KPV2":
        return decrypt_vault_v2(blob, passphrase, hmac_response=hmac_response)
    if len(blob) < HEADER_LEN + 16:
        raise ValueError("Vault file is too short or truncated")
    magic = blob[:4]
    if magic != MAGIC:
        raise ValueError("Not a KPV1 KaeruPass vault")
    version, iterations = struct.unpack(">BI", blob[4:9])
    if version != VERSION:
        raise ValueError(f"Unsupported KPV1 version: {version}")
    if iterations < MIN_ITERATIONS or iterations > 10_000_000:
        raise ValueError(f"Unsafe PBKDF2 iteration count: {iterations}")
    header = blob[:HEADER_LEN]
    salt = blob[9:9 + SALT_LEN]
    nonce = blob[9 + SALT_LEN:HEADER_LEN]
    ct = blob[HEADER_LEN:]
    key = bytearray(derive_key(passphrase, salt, iterations))
    try:
        plaintext = AESGCM(bytes(key)).decrypt(nonce, ct, header)
    except InvalidTag as exc:
        raise ValueError("Wrong passphrase or tampered vault") from exc
    finally:
        for i in range(len(key)):
            key[i] = 0
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Malformed vault payload")
    return PassVault.from_dict(data)


MAGIC_V2 = b"KPV2"


def peek_vault_yubikey_header(blob: bytes) -> dict | None:
    """Return the optional ``yubikey`` header block from a KPV2 vault (single or dual-slot), or None for KPV1."""
    if len(blob) < 8 or blob[:4] != MAGIC_V2:
        return None
    (hdr_len,) = struct.unpack(">I", blob[4:8])
    if hdr_len > 65536 or 8 + hdr_len > len(blob):
        raise ValueError("Corrupted KPV2 header length")
    meta = json.loads(blob[8 : 8 + hdr_len].decode("utf-8"))
    yk = meta.get("yubikey") if isinstance(meta, dict) else None
    return yk if isinstance(yk, dict) else None


def has_dual_slots(blob: bytes) -> bool:
    """Return True if ``blob`` uses the dual-slot KPV2 envelope."""
    import kaeru_duress as duress

    return duress.is_dual_slot_envelope(blob, MAGIC_V2)


def encrypt_vault_with_duress(
    vault: PassVault,
    passphrase: str,
    decoy_vault: PassVault,
    decoy_passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    yubikey_header=None,
    hmac_response: bytes | bytearray | None = None,
    swap: bool | None = None,
    salt0: bytes | None = None,
    nonce0: bytes | None = None,
    salt1: bytes | None = None,
    nonce1: bytes | None = None,
) -> bytes:
    """Encrypt real and decoy vaults into an indistinguishable dual-slot KPV2 envelope."""
    import kaeru_duress as duress

    primary_bytes = json.dumps(vault.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    decoy_bytes = json.dumps(decoy_vault.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return duress.seal_dual_slot(
        MAGIC_V2,
        primary_bytes,
        passphrase,
        decoy_bytes,
        decoy_passphrase,
        iterations=iterations,
        yubikey_header=yubikey_header,
        hmac_response=hmac_response,
        swap=swap,
        salt0=salt0,
        nonce0=nonce0,
        salt1=salt1,
        nonce1=nonce1,
    )


def encrypt_vault_with_chaff(
    vault: PassVault,
    passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    yubikey_header=None,
    hmac_response: bytes | bytearray | None = None,
    swap: bool | None = None,
    salt0: bytes | None = None,
    nonce0: bytes | None = None,
    salt1: bytes | None = None,
    nonce1: bytes | None = None,
    chaff_bytes: bytes | None = None,
) -> bytes:
    """Encrypt a real vault in a dual-slot KPV2 envelope with random chaff in the sibling slot."""
    import kaeru_duress as duress

    primary_bytes = json.dumps(vault.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return duress.seal_chaff_slot(
        MAGIC_V2,
        primary_bytes,
        passphrase,
        iterations=iterations,
        yubikey_header=yubikey_header,
        hmac_response=hmac_response,
        swap=swap,
        salt0=salt0,
        nonce0=nonce0,
        salt1=salt1,
        nonce1=nonce1,
        chaff_bytes=chaff_bytes,
    )


def decrypt_vault_open(blob: bytes, passphrase: str, hmac_response: bytes | bytearray | None = None):
    """Open KPV1, single-slot KPV2, or dual-slot KPV2 vault and return ``VaultOpenResult``.

    Inspect ``result.is_duress`` internally to trigger silent panic actions without
    exposing any visible duress indicator.
    """
    import kaeru_duress as duress

    if len(blob) < 4:
        raise ValueError("Vault file is too short or truncated")
    if blob[:4] == MAGIC_V2 and duress.is_dual_slot_envelope(blob, MAGIC_V2):
        res = duress.open_dual_slot(blob, MAGIC_V2, passphrase, hmac_response=hmac_response)
        data = json.loads(res.payload.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Malformed vault payload")
        return duress.VaultOpenResult(
            vault=PassVault.from_dict(data),
            is_duress=res.is_duress,
            has_dual_slots=True,
            format="KPV2",
            slot_index=res.slot_index,
        )
    if blob[:4] == MAGIC_V2:
        vault = decrypt_vault_v2(blob, passphrase, hmac_response=hmac_response)
        return duress.VaultOpenResult(vault=vault, is_duress=False, has_dual_slots=False, format="KPV2")
    vault = decrypt_vault(blob, passphrase, hmac_response=hmac_response)
    return duress.VaultOpenResult(vault=vault, is_duress=False, has_dual_slots=False, format="KPV1")


def update_dual_slot_vault(
    blob: bytes,
    open_result,
    updated_vault: PassVault,
    passphrase: str,
    *,
    hmac_response: bytes | bytearray | None = None,
    new_nonce: bytes | None = None,
) -> bytes:
    """Update only the unlocked slot in a dual-slot KPV2 blob, preserving the sibling slot untouched."""
    import kaeru_duress as duress

    if not getattr(open_result, "has_dual_slots", False) or open_result.slot_index is None:
        raise ValueError("Vault is not a dual-slot KPV2 envelope")
    role = duress.ROLE_DECOY if open_result.is_duress else duress.ROLE_PRIMARY
    payload = json.dumps(updated_vault.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return duress.update_dual_slot(
        blob,
        MAGIC_V2,
        open_result.slot_index,
        role,
        payload,
        passphrase,
        hmac_response=hmac_response,
        new_nonce=new_nonce,
    )


def save_vault_with_duress(
    path: Path | str,
    vault: PassVault,
    passphrase: str,
    decoy_vault: PassVault,
    decoy_passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    yubikey_header=None,
    hmac_response: bytes | bytearray | None = None,
) -> Path:
    dest = Path(path)
    if dest.is_symlink():
        raise ValueError(f"Refusing symlink vault path: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    blob = encrypt_vault_with_duress(
        vault,
        passphrase,
        decoy_vault,
        decoy_passphrase,
        iterations=iterations,
        yubikey_header=yubikey_header,
        hmac_response=hmac_response,
    )
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, dest)
    return dest


def load_vault_open(path: Path | str, passphrase: str, hmac_response: bytes | bytearray | None = None):
    p = Path(path)
    if p.is_symlink():
        raise ValueError(f"Refusing symlink vault path: {p}")
    return decrypt_vault_open(p.read_bytes(), passphrase, hmac_response=hmac_response)


def encrypt_vault_yubikey(
    vault: PassVault,
    passphrase: str,
    yubikey_header,
    hmac_response: bytes | bytearray,
    iterations: int = DEFAULT_ITERATIONS,
    salt: bytes | None = None,
    nonce: bytes | None = None,
) -> bytes:
    """Encrypt a vault using Contract #27 YubiKey composite KDF inside a KPV2 envelope."""
    import kaeru_yubikey as yk

    yk_dict = yubikey_header.to_dict() if hasattr(yubikey_header, "to_dict") else dict(yubikey_header)
    hdr = yk.YubiKeyHeader.from_dict(yk_dict)
    use_salt = salt if salt is not None else os.urandom(SALT_LEN)
    use_nonce = nonce if nonce is not None else os.urandom(NONCE_LEN)
    if len(use_salt) != SALT_LEN or len(use_nonce) != NONCE_LEN:
        raise ValueError("Invalid salt or nonce length")
    meta = {
        "version": 2,
        "iterations": int(iterations),
        "salt": base64.b64encode(use_salt).decode("ascii"),
        "nonce": base64.b64encode(use_nonce).decode("ascii"),
        "yubikey": hdr.to_dict(),
    }
    meta_bytes = json.dumps(meta, separators=(",", ":"), sort_keys=True).encode("utf-8")
    aad = MAGIC_V2 + struct.pack(">I", len(meta_bytes)) + meta_bytes
    key_buf = bytearray(yk.derive_composite_key(passphrase, use_salt, iterations, hmac_response=hmac_response, mode=hdr.mode))
    try:
        plaintext = json.dumps(vault.to_dict(), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ct = AESGCM(bytes(key_buf)).encrypt(use_nonce, plaintext, aad)
    finally:
        yk.zeroize(key_buf)
    return aad + ct


def decrypt_vault_v2(blob: bytes, passphrase: str, hmac_response: bytes | bytearray | None = None) -> PassVault:
    import kaeru_duress as duress
    import kaeru_yubikey as yk

    if duress.is_dual_slot_envelope(blob, MAGIC_V2):
        res = duress.open_dual_slot(blob, MAGIC_V2, passphrase, hmac_response=hmac_response)
        data = json.loads(res.payload.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Malformed vault payload")
        return PassVault.from_dict(data)

    if len(blob) < 8 + 16 or blob[:4] != MAGIC_V2:
        raise ValueError("Invalid KPV2 KaeruPass vault")
    (hdr_len,) = struct.unpack(">I", blob[4:8])
    if hdr_len > 65536 or 8 + hdr_len + 16 > len(blob):
        raise ValueError("Truncated KPV2 vault header")
    aad = blob[: 8 + hdr_len]
    ct = blob[8 + hdr_len :]
    meta = json.loads(blob[8 : 8 + hdr_len].decode("utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("Malformed KPV2 header")
    iterations = int(meta.get("iterations") or 0)
    if iterations < MIN_ITERATIONS or iterations > 10_000_000:
        raise ValueError(f"Unsafe PBKDF2 iteration count: {iterations}")
    salt = base64.b64decode(meta["salt"])
    nonce = base64.b64decode(meta["nonce"])
    yk_raw = meta.get("yubikey")
    if yk_raw is not None:
        hdr = yk.YubiKeyHeader.from_dict(yk_raw)
        if hmac_response is None:
            raise ValueError("YubiKey response required to unlock this vault")
        mode = hdr.mode
    else:
        mode = "hmac-sha1-composite"
    key_buf = bytearray(yk.derive_composite_key(passphrase, salt, iterations, hmac_response=hmac_response, mode=mode))
    try:
        plaintext = AESGCM(bytes(key_buf)).decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise ValueError("Wrong passphrase, wrong YubiKey, or tampered vault") from exc
    finally:
        yk.zeroize(key_buf)
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Malformed vault payload")
    return PassVault.from_dict(data)


def save_vault_file(path: Path | str, vault: PassVault, passphrase: str, iterations: int = DEFAULT_ITERATIONS) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    blob = encrypt_vault(vault, passphrase, iterations=iterations)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, dest)
    return dest


def load_vault_file(path: Path | str, passphrase: str) -> PassVault:
    return decrypt_vault(Path(path).read_bytes(), passphrase)


# ---------------------------------------------------------------- CSV / KeePass XML import & export

CSV_COLUMNS = ("group", "title", "username", "password", "url", "totp_uri", "ssh_key", "notes", "tags")


def export_csv(vault: PassVault) -> str:
    buf = io.StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_COLUMNS)
    for e in vault.entries:
        writer.writerow([
            e.group,
            e.title,
            e.username,
            e.password,
            e.url,
            e.totp_uri,
            e.ssh_key,
            e.notes,
            ",".join(e.tags),
        ])
    return buf.getvalue()


def import_csv(text: str) -> list[PassEntry]:
    reader = csv.DictReader(io.StringIO(text, newline=""))
    entries: list[PassEntry] = []
    for row in reader:
        norm = {(k or "").strip().lower(): (v or "") for k, v in row.items()}
        title = norm.get("title") or norm.get("name") or ""
        if not title and not norm.get("username") and not norm.get("password"):
            continue
        tags_raw = norm.get("tags") or ""
        entries.append(PassEntry(
            title=title or "Untitled",
            username=norm.get("username") or norm.get("user") or "",
            password=norm.get("password") or norm.get("pass") or "",
            url=norm.get("url") or norm.get("website") or "",
            totp_uri=norm.get("totp_uri") or norm.get("otpauth") or norm.get("totp") or "",
            ssh_key=norm.get("ssh_key") or "",
            notes=norm.get("notes") or "",
            group=norm.get("group") or "General",
            tags=[t.strip() for t in tags_raw.split(",") if t.strip()],
        ))
    return entries


def _kp_string(parent: ET.Element, key: str, value: str, protected: bool = False) -> None:
    s = ET.SubElement(parent, "String")
    k = ET.SubElement(s, "Key")
    k.text = key
    v = ET.SubElement(s, "Value")
    if protected:
        v.set("ProtectInMemory", "True")
    v.text = value


def export_keepass_xml(vault: PassVault) -> str:
    root = ET.Element("KeePassFile")
    meta = ET.SubElement(root, "Meta")
    gen = ET.SubElement(meta, "Generator")
    gen.text = "KaeruPass"
    db_name = ET.SubElement(meta, "DatabaseName")
    db_name.text = vault.name
    kp_root = ET.SubElement(root, "Root")
    top_group = ET.SubElement(kp_root, "Group")
    ET.SubElement(top_group, "Name").text = vault.name

    grouped: dict[str, list[PassEntry]] = {}
    for entry in vault.entries:
        grouped.setdefault(entry.group or "General", []).append(entry)

    for gname in sorted(grouped):
        g_el = ET.SubElement(top_group, "Group")
        ET.SubElement(g_el, "Name").text = gname
        for e in grouped[gname]:
            el = ET.SubElement(g_el, "Entry")
            ET.SubElement(el, "Tags").text = ";".join(e.tags)
            _kp_string(el, "Title", e.title)
            _kp_string(el, "UserName", e.username)
            _kp_string(el, "Password", e.password, protected=True)
            _kp_string(el, "URL", e.url)
            _kp_string(el, "Notes", e.notes)
            if e.totp_uri:
                _kp_string(el, "otp", e.totp_uri, protected=True)
            if e.ssh_key:
                _kp_string(el, "SSHKey", e.ssh_key)

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode")


def import_keepass_xml(xml_text: str) -> list[PassEntry]:
    upper = xml_text.upper()
    if "<!DOCTYPE" in upper or "<!ENTITY" in upper:
        raise ValueError("Refusing XML with DTD or entity declarations")
    root = ET.fromstring(xml_text)
    entries: list[PassEntry] = []

    def walk_group(g_el: ET.Element, parent_name: str = "") -> None:
        name_el = g_el.find("Name")
        gname = (name_el.text or "").strip() if name_el is not None else parent_name
        for child_entry in g_el.findall("Entry"):
            fields: dict[str, str] = {}
            for s in child_entry.findall("String"):
                k_el = s.find("Key")
                v_el = s.find("Value")
                if k_el is not None and k_el.text:
                    fields[k_el.text] = (v_el.text or "") if v_el is not None else ""
            tags_el = child_entry.find("Tags")
            tags_raw = (tags_el.text or "") if tags_el is not None else ""
            tags = [t.strip() for t in tags_raw.replace(",", ";").split(";") if t.strip()]
            entries.append(PassEntry(
                title=fields.get("Title") or "Untitled",
                username=fields.get("UserName") or fields.get("Username") or "",
                password=fields.get("Password") or "",
                url=fields.get("URL") or "",
                totp_uri=fields.get("otp") or fields.get("TOTP") or "",
                ssh_key=fields.get("SSHKey") or "",
                notes=fields.get("Notes") or "",
                group=gname or "General",
                tags=tags,
            ))
        for sub in g_el.findall("Group"):
            walk_group(sub, gname)

    kp_root = root.find("Root")
    if kp_root is not None:
        for top in kp_root.findall("Group"):
            # Avoid naming entries after the database wrapper if they sit in subgroups.
            top_name = (top.findtext("Name") or "").strip()
            for child_entry in top.findall("Entry"):
                fields = {
                    s.findtext("Key") or "": s.findtext("Value") or ""
                    for s in child_entry.findall("String")
                }
                tags_raw = child_entry.findtext("Tags") or ""
                entries.append(PassEntry(
                    title=fields.get("Title") or "Untitled",
                    username=fields.get("UserName") or "",
                    password=fields.get("Password") or "",
                    url=fields.get("URL") or "",
                    totp_uri=fields.get("otp") or fields.get("TOTP") or "",
                    ssh_key=fields.get("SSHKey") or "",
                    notes=fields.get("Notes") or "",
                    group=top_name or "General",
                    tags=[t.strip() for t in tags_raw.replace(",", ";").split(";") if t.strip()],
                ))
            for sub in top.findall("Group"):
                walk_group(sub, "General")
    return entries


# ---------------------------------------------------------------- RFC 6238 TOTP

@dataclass
class TotpSpec:
    secret: str
    issuer: str = ""
    account: str = ""
    algorithm: str = "SHA1"
    digits: int = 6
    period: int = 30

    def to_uri(self) -> str:
        label = f"{self.issuer}:{self.account}" if self.issuer and self.account else (self.account or self.issuer or "Account")
        params = [f"secret={self.secret.upper().replace(' ', '').rstrip('=')}"]
        if self.issuer:
            params.append(f"issuer={quote(self.issuer, safe='')}")
        if self.algorithm.upper() != "SHA1":
            params.append(f"algorithm={self.algorithm.upper()}")
        if self.digits != 6:
            params.append(f"digits={self.digits}")
        if self.period != 30:
            params.append(f"period={self.period}")
        return f"otpauth://totp/{quote(label, safe=':')}?{'&'.join(params)}"


def parse_otpauth(uri: str) -> TotpSpec:
    raw = uri.strip()
    parsed = urlparse(raw)
    if parsed.scheme.lower() != "otpauth" or parsed.netloc.lower() != "totp":
        raise ValueError("Expected otpauth://totp/... URI")
    qs = {k.lower(): v[0] for k, v in parse_qs(parsed.query).items() if v}
    secret = qs.get("secret", "").replace(" ", "").upper()
    if not secret:
        raise ValueError("Missing TOTP secret")
    label = unquote(parsed.path.lstrip("/"))
    if ":" in label:
        label_issuer, account = label.split(":", 1)
        issuer = qs.get("issuer") or label_issuer.strip()
        account = account.strip()
    else:
        issuer = qs.get("issuer", "").strip()
        account = label.strip()
    algo = qs.get("algorithm", "SHA1").upper()
    if algo not in ("SHA1", "SHA256", "SHA512"):
        raise ValueError(f"Unsupported TOTP algorithm: {algo}")
    digits = int(qs.get("digits", "6"))
    if digits not in (6, 7, 8):
        raise ValueError(f"Unsupported TOTP digits: {digits}")
    period = int(qs.get("period", "30"))
    if period <= 0 or period > 300:
        raise ValueError(f"Invalid TOTP period: {period}")
    # Validate Base32 early.
    _b32_decode(secret)
    return TotpSpec(secret=secret, issuer=issuer, account=account, algorithm=algo, digits=digits, period=period)


def _b32_decode(secret: str) -> bytes:
    cleaned = "".join(ch for ch in secret.upper() if ch not in " \t\r\n-")
    if not cleaned:
        raise ValueError("Empty Base32 secret")
    pad = (-len(cleaned)) % 8
    try:
        return base64.b32decode(cleaned + ("=" * pad), casefold=True)
    except Exception as exc:
        raise ValueError("Invalid Base32 TOTP secret") from exc


def totp_code(
    secret: str,
    timestamp: float | None = None,
    period: int = 30,
    digits: int = 6,
    algorithm: str = "SHA1",
) -> tuple[str, int]:
    """Return (code, seconds_remaining) per RFC 6238."""
    key = _b32_decode(secret)
    now = int(time.time() if timestamp is None else timestamp)
    counter = now // period
    remaining = period - (now % period)
    msg = struct.pack(">Q", counter)
    digest_fn = {"SHA1": hashlib.sha1, "SHA256": hashlib.sha256, "SHA512": hashlib.sha512}.get(algorithm.upper())
    if digest_fn is None:
        raise ValueError(f"Unsupported TOTP algorithm: {algorithm}")
    h = hmac.new(key, msg, digest_fn).digest()
    offset = h[-1] & 0x0F
    binary = struct.unpack(">I", h[offset:offset + 4])[0] & 0x7FFFFFFF
    code = str(binary % (10 ** digits)).zfill(digits)
    return code, remaining


# ---------------------------------------------------------------- SSH key inspector

@dataclass
class SshKeyInfo:
    key_type: str
    bits: int
    fingerprint_sha256: str
    comment: str = ""
    is_private: bool = False
    warning: str = ""


def _read_ssh_string(buf: bytes, offset: int) -> tuple[bytes, int]:
    if offset + 4 > len(buf):
        raise ValueError("Truncated SSH key blob")
    length = struct.unpack(">I", buf[offset:offset + 4])[0]
    start = offset + 4
    end = start + length
    if end > len(buf):
        raise ValueError("Truncated SSH key field")
    return buf[start:end], end


def _mpint_bits(data: bytes) -> int:
    val = int.from_bytes(data, "big", signed=False)
    return val.bit_length()


def inspect_ssh_key(text: str) -> SshKeyInfo:
    raw = text.strip()
    if not raw:
        raise ValueError("Paste an OpenSSH public key")
    if "PRIVATE KEY-----" in raw:
        return SshKeyInfo(
            key_type="private-key",
            bits=0,
            fingerprint_sha256="redacted",
            comment="",
            is_private=True,
            warning="Private key detected. Store only if encrypted; never share.",
        )
    first_line = next((ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
    parts = first_line.split(None, 2)
    if len(parts) < 2:
        raise ValueError("Invalid OpenSSH public key line")
    key_type, b64_blob = parts[0], parts[1]
    comment = parts[2].strip() if len(parts) == 3 else ""
    try:
        blob = base64.b64decode(b64_blob, validate=True)
    except Exception as exc:
        raise ValueError("Invalid base64 key blob") from exc
    fp_b64 = base64.b64encode(hashlib.sha256(blob).digest()).decode("ascii").rstrip("=")
    wire_type, pos = _read_ssh_string(blob, 0)
    wire_name = wire_type.decode("ascii", errors="replace")
    bits = 0
    if wire_name in ("ssh-ed25519", "sk-ssh-ed25519@openssh.com"):
        bits = 256
    elif wire_name == "ssh-rsa":
        _e, pos = _read_ssh_string(blob, pos)
        n, _pos = _read_ssh_string(blob, pos)
        bits = _mpint_bits(n)
    elif "nistp256" in wire_name:
        bits = 256
    elif "nistp384" in wire_name:
        bits = 384
    elif "nistp521" in wire_name:
        bits = 521
    elif wire_name == "ssh-dss":
        p, _pos = _read_ssh_string(blob, pos)
        bits = _mpint_bits(p)
    warning = ""
    if wire_name == "ssh-dss":
        warning = "DSA keys are deprecated and weak."
    elif wire_name == "ssh-rsa" and bits < 2048:
        warning = f"RSA key is only {bits} bits; use >= 3072 bits or ed25519."
    return SshKeyInfo(
        key_type=wire_name or key_type,
        bits=bits,
        fingerprint_sha256=f"SHA256:{fp_b64}",
        comment=comment,
        warning=warning,
    )


# ---------------------------------------------------------------- Password & Diceware generator

def _load_wordlist() -> tuple[str, ...]:
    wl = Path(__file__).with_name("kaeru_wordlist.txt")
    if wl.is_file():
        words = []
        for line in wl.read_text(encoding="utf-8", errors="ignore").splitlines():
            parts = line.strip().split()
            word = parts[-1] if parts else ""
            if word and word.isalpha():
                words.append(word.lower())
        if len(words) >= 1024:
            return tuple(words)
    return FALLBACK_WORDS


_WORDLIST_CACHE: tuple[str, ...] | None = None


def wordlist() -> tuple[str, ...]:
    global _WORDLIST_CACHE
    if _WORDLIST_CACHE is None:
        _WORDLIST_CACHE = _load_wordlist()
    return _WORDLIST_CACHE


def generate_password(length: int = 20, symbols: bool = True, avoid_ambiguous: bool = True) -> tuple[str, float]:
    length = max(8, min(128, length))
    pool = LOWER + UPPER + DIGITS + (SYMBOLS if symbols else "")
    if avoid_ambiguous:
        pool = "".join(c for c in pool if c not in AMBIGUOUS)
    pw = "".join(secrets.choice(pool) for _ in range(length))
    bits = length * math.log2(len(pool))
    return pw, bits


def generate_diceware(words: int = 8, separator: str = "-") -> tuple[str, float]:
    words = max(3, min(12, words))
    wl = wordlist()
    phrase = separator.join(secrets.choice(wl) for _ in range(words))
    bits = words * math.log2(len(wl))
    return phrase, bits


def tier(bits: float) -> str:
    for limit, name in ((28, "Weak"), (45, "Fair"), (64, "Good"), (84, "Strong")):
        if bits < limit:
            return name
    return "Very Strong"


def estimate_entropy(password: str) -> tuple[float, str]:
    """A guess for text a person made up. A generated secret has its exact bits: use `tier` with those."""
    if not password:
        return 0.0, "Empty"
    pool = 0
    if any(c.islower() for c in password):
        pool += 26
    if any(c.isupper() for c in password):
        pool += 26
    if any(c.isdigit() for c in password):
        pool += 10
    if any(not c.isalnum() for c in password):
        pool += 32
    pool = max(pool, 10)
    unique_factor = min(1.0, len(set(password)) / max(1, min(len(password), 16)) + 0.25)
    bits = len(password) * math.log2(pool) * unique_factor
    # Penalize repeated single characters heavily.
    if len(set(password)) <= 2:
        bits = min(bits, 12.0)
    return round(bits, 1), tier(bits)
