# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Cross-OS encrypted Markdown field notebook & Burn Notes core for KaeruNotes (KNV1).

Container format is 100% wire-compatible with Android Kotlin `NotesVault.kt`:
  magic(4)="KNV1" | version(1)=1 | iterations(4, BE uint32) | salt(16) | nonce(12) | aes_256_gcm_ct_and_tag
AAD = exact 37-byte header.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass, field
import datetime
import hashlib
import json
import os
from pathlib import Path
import struct
import tempfile
import time
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"KNV1"
VERSION = 1
DEFAULT_ITERATIONS = 600_000
MIN_ITERATIONS = 1_000
SALT_LEN = 16
NONCE_LEN = 12
HEADER_LEN = 4 + 1 + 4 + SALT_LEN + NONCE_LEN  # 37 bytes
KEY_LEN = 32
DEFAULT_NOTES_DIR = Path("/mnt/ryu-shared/notes")
DEFAULT_NOTES_FILE = DEFAULT_NOTES_DIR / "kaerunotes.knv"
FALLBACK_NOTES_DIR = Path.home() / ".local/share/ryukaeru/notes"

TEMPLATES: dict[str, tuple[str, str, list[str]]] = {
    "pentest": (
        "Pentest Engagement",
        "# Pentest Engagement\n\n"
        "## Scope & Authorization\n- Client / Exercise:\n- Window (UTC):\n- In-scope targets:\n- Out-of-scope:\n\n"
        "## Enumeration\n- Open ports / services:\n- Credentials / tokens:\n\n"
        "## Findings\n### [Severity] Finding Title\n- Impact:\n- Evidence:\n- Remediation:\n",
        ["pentest", "ops"],
    ),
    "wifi": (
        "Wi-Fi Site Survey",
        "# Wi-Fi Site Survey\n\n"
        "## Site Metadata\n- Location:\n- Date (UTC):\n- Operator:\n\n"
        "## AP Observations\n| BSSID | SSID | Ch | Auth | RSSI | Notes |\n|---|---|---|---|---|---|\n| | | | | | |\n\n"
        "## Rogue AP / Downgrades\n- \n\n"
        "## BLE Trackers Observed\n- \n",
        ["wifi", "recon"],
    ),
    "incident": (
        "Incident Timeline",
        "# Incident Timeline\n\n"
        "## Summary\n- Severity:\n- Status:\n- Affected assets:\n\n"
        "## Timeline (UTC)\n- `00:00Z` Initial detection\n- `00:00Z` Containment step\n\n"
        "## Indicators of Compromise\n- IPs / Domains:\n- SHA-256 Hashes:\n\n"
        "## Next Actions\n- [ ] Preserve evidence\n- [ ] Rotate credentials\n",
        ["incident", "dfir"],
    ),
    "quick": (
        "Quick Field Note",
        "# Field Note\n\n- Context:\n- Key observation:\n\n## Details\n\n## Next Steps\n- [ ] \n",
        ["field"],
    ),
}

BURN_PRESETS: list[tuple[str, int]] = [
    ("Never", 0),
    ("15 min", 15 * 60),
    ("1 hour", 3600),
    ("24 hours", 24 * 3600),
    ("7 days", 7 * 24 * 3600),
]


def _utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_id() -> str:
    return uuid.uuid4().hex


def default_notes_path() -> Path:
    """A file that is already there wins, so mounting the shared vault never hides existing notes."""
    own = FALLBACK_NOTES_DIR / "kaerunotes.knv"
    if DEFAULT_NOTES_FILE.is_file():
        return DEFAULT_NOTES_FILE
    if not own.is_file() and any(os.access(d, os.W_OK) for d in (DEFAULT_NOTES_DIR, DEFAULT_NOTES_DIR.parent)):
        return DEFAULT_NOTES_FILE
    return own


@dataclass
class Attachment:
    name: str
    kind: str = "file"
    sha256: str = ""
    bytes: int = 0
    preview: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "kind": self.kind,
            "sha256": self.sha256,
            "bytes": self.bytes,
            "preview": self.preview,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Attachment:
        return cls(
            name=str(data.get("name") or "attachment"),
            kind=str(data.get("kind") or "file"),
            sha256=str(data.get("sha256") or ""),
            bytes=int(data.get("bytes") or 0),
            preview=str(data.get("preview") or ""),
        )


@dataclass
class NoteEntry:
    title: str
    body: str = ""
    template: str = "quick"
    tags: list[str] = field(default_factory=list)
    pinned: bool = False
    burn_at_epoch: int = 0
    attachments: list[Attachment] = field(default_factory=list)
    id: str = field(default_factory=_new_id)
    created_utc: str = field(default_factory=_utc_now)
    updated_utc: str = field(default_factory=_utc_now)
    updated_at: int = field(default_factory=lambda: int(time.time() * 1000))
    deleted: bool = False
    device_id: str = "linux"

    def is_expired(self, now_epoch: int | None = None) -> bool:
        if self.burn_at_epoch <= 0:
            return False
        now = int(time.time() if now_epoch is None else now_epoch)
        return now >= self.burn_at_epoch

    def remaining_seconds(self, now_epoch: int | None = None) -> int:
        if self.burn_at_epoch <= 0:
            return -1
        now = int(time.time() if now_epoch is None else now_epoch)
        return max(0, self.burn_at_epoch - now)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "body": self.body,
            "template": self.template or "quick",
            "tags": [str(t).strip() for t in self.tags if str(t).strip()],
            "pinned": bool(self.pinned),
            "burn_at_epoch": int(self.burn_at_epoch),
            "attachments": [a.to_dict() for a in self.attachments],
            "created_utc": self.created_utc,
            "updated_utc": self.updated_utc,
            "updatedAt": int(self.updated_at),
            "deleted": bool(self.deleted),
            "deviceId": str(self.device_id or "linux"),
        }

    @classmethod
    def from_dict(cls, data: dict) -> NoteEntry:
        tags = data.get("tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        raw_att = data.get("attachments") or []
        return cls(
            id=str(data.get("id") or _new_id()),
            title=str(data.get("title") or "Untitled Note"),
            body=str(data.get("body") or ""),
            template=str(data.get("template") or "quick"),
            tags=[str(t).strip() for t in tags if str(t).strip()],
            pinned=bool(data.get("pinned", False)),
            burn_at_epoch=int(data.get("burn_at_epoch") or 0),
            attachments=[Attachment.from_dict(a) for a in raw_att if isinstance(a, dict)],
            created_utc=str(data.get("created_utc") or _utc_now()),
            updated_utc=str(data.get("updated_utc") or _utc_now()),
            updated_at=int(data.get("updatedAt") or 0),
            deleted=bool(data.get("deleted", False)),
            device_id=str(data.get("deviceId") or "linux"),
        )


def new_from_template(template_key: str, title: str = "", burn_seconds: int = 0, now_epoch: int | None = None) -> NoteEntry:
    key = template_key if template_key in TEMPLATES else "quick"
    label, body, tags = TEMPLATES[key]
    now = int(time.time() if now_epoch is None else now_epoch)
    burn_at = (now + burn_seconds) if burn_seconds > 0 else 0
    return NoteEntry(
        title=title.strip() or label,
        body=body,
        template=key,
        tags=list(tags),
        burn_at_epoch=burn_at,
    )


def build_attachment_from_file(path: Path | str, kind: str = "attachment", preview_chars: int = 240) -> Attachment:
    p = Path(path)
    hasher = hashlib.sha256()
    size = 0
    head = bytearray()
    head_limit = max(0, preview_chars * 4)
    with p.open("rb") as fh:
        while chunk := fh.read(65536):
            hasher.update(chunk)
            size += len(chunk)
            if len(head) < head_limit:
                head.extend(chunk[: head_limit - len(head)])
    digest = hasher.hexdigest()
    preview = ""
    if kind in ("transcript", "markdown", "text") or p.suffix.lower() in (".txt", ".md", ".json", ".log", ".csv"):
        preview = head.decode("utf-8", errors="replace")[:preview_chars]
    return Attachment(name=p.name, kind=kind, sha256=digest, bytes=size, preview=preview)


def build_transcript_note(title: str, transcript: str, source: str = "KaeruVoice", burn_seconds: int = 0) -> NoteEntry:
    raw = transcript.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    att = Attachment(name=f"{source.lower()}-transcript.txt", kind="transcript", sha256=digest, bytes=len(raw), preview=transcript[:240])
    body = f"# {title}\n\n> Imported from {source} (`sha256:{digest[:12]}`)\n\n{transcript.strip()}\n"
    burn_at = (int(time.time()) + burn_seconds) if burn_seconds > 0 else 0
    return NoteEntry(title=title, body=body, template="quick", tags=["transcript", source.lower()], burn_at_epoch=burn_at, attachments=[att])


@dataclass
class NotesVault:
    name: str = "Field Notebook"
    notes: list[NoteEntry] = field(default_factory=list)
    version: int = VERSION
    updated_utc: str = field(default_factory=_utc_now)

    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "name": self.name,
            "updated_utc": self.updated_utc,
            "notes": [n.to_dict() for n in self.notes],
        }

    @classmethod
    def from_dict(cls, data: dict) -> NotesVault:
        raw_notes = data.get("notes") or []
        return cls(
            version=int(data.get("version") or VERSION),
            name=str(data.get("name") or "Field Notebook"),
            updated_utc=str(data.get("updated_utc") or _utc_now()),
            notes=[NoteEntry.from_dict(n) for n in raw_notes if isinstance(n, dict)],
        )

    def add_or_update(self, note: NoteEntry) -> None:
        note.updated_utc = _utc_now()
        self.updated_utc = note.updated_utc
        for idx, existing in enumerate(self.notes):
            if existing.id == note.id:
                self.notes[idx] = note
                return
        self.notes.append(note)

    def delete(self, note_id: str) -> bool:
        for idx, n in enumerate(self.notes):
            if n.id == note_id:
                # Overwrite in-memory text before dropping reference.
                n.body = "\x00" * len(n.body)
                n.title = ""
                del self.notes[idx]
                self.updated_utc = _utc_now()
                return True
        return False

    def prune_expired(self, now_epoch: int | None = None) -> list[str]:
        now = int(time.time() if now_epoch is None else now_epoch)
        burned: list[str] = []
        kept: list[NoteEntry] = []
        for n in self.notes:
            if n.is_expired(now):
                burned.append(n.id)
                n.body = "\x00" * len(n.body)
                n.title = ""
            else:
                kept.append(n)
        if burned:
            self.notes = kept
            self.updated_utc = _utc_now()
        return burned

    def tags(self) -> list[str]:
        found = set()
        for n in self.notes:
            for t in n.tags:
                if t.strip():
                    found.add(t.strip())
        return sorted(found, key=str.lower)

    def search(self, query: str = "", tag: str = "", include_expired: bool = False, now_epoch: int | None = None) -> list[NoteEntry]:
        q = query.strip().lower()
        t = tag.strip().lower()
        now = int(time.time() if now_epoch is None else now_epoch)
        out: list[NoteEntry] = []
        for n in self.notes:
            if not include_expired and n.is_expired(now):
                continue
            if t and t != "all" and t not in [x.lower() for x in n.tags]:
                continue
            if q:
                hay = " ".join([
                    n.title,
                    n.body,
                    n.template,
                    " ".join(n.tags),
                    " ".join(a.name for a in n.attachments),
                ]).lower()
                if q not in hay:
                    continue
            out.append(n)
        out.sort(key=lambda x: (x.pinned, x.updated_utc), reverse=True)  # pinned, then newest first
        return out


# ---------------------------------------------------------------- crypto container (KNV1)

def derive_key(passphrase: str, salt: bytes, iterations: int = DEFAULT_ITERATIONS) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase must not be empty")
    if iterations < MIN_ITERATIONS:
        raise ValueError(f"PBKDF2 iterations must be >= {MIN_ITERATIONS}")
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, dklen=KEY_LEN)


def encrypt_notes(
    vault: NotesVault,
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


def decrypt_notes(blob: bytes, passphrase: str, hmac_response: bytes | bytearray | None = None) -> NotesVault:
    if len(blob) < 4:
        raise ValueError("Notes vault is too short or truncated")
    if blob[:4] == b"KNV2":
        return decrypt_notes_v2(blob, passphrase, hmac_response=hmac_response)
    if len(blob) < HEADER_LEN + 16:
        raise ValueError("Notes vault is too short or truncated")
    if blob[:4] != MAGIC:
        raise ValueError("Not a KNV1 KaeruNotes vault")
    version, iterations = struct.unpack(">BI", blob[4:9])
    if version != VERSION:
        raise ValueError(f"Unsupported KNV1 version: {version}")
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
        raise ValueError("Wrong passphrase or tampered notes vault") from exc
    finally:
        for i in range(len(key)):
            key[i] = 0
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Malformed notes vault payload")
    return NotesVault.from_dict(data)


MAGIC_V2 = b"KNV2"


def peek_notes_yubikey_header(blob: bytes) -> dict | None:
    """Return the optional ``yubikey`` header block from a KNV2 vault (single or dual-slot), or None for KNV1."""
    if len(blob) < 8 or blob[:4] != MAGIC_V2:
        return None
    (hdr_len,) = struct.unpack(">I", blob[4:8])
    if hdr_len > 65536 or 8 + hdr_len > len(blob):
        raise ValueError("Corrupted KNV2 header length")
    meta = json.loads(blob[8 : 8 + hdr_len].decode("utf-8"))
    yk = meta.get("yubikey") if isinstance(meta, dict) else None
    return yk if isinstance(yk, dict) else None


def has_dual_slots(blob: bytes) -> bool:
    """Return True if ``blob`` uses the dual-slot KNV2 envelope."""
    import kaeru_duress as duress

    return duress.is_dual_slot_envelope(blob, MAGIC_V2)


def encrypt_notes_with_duress(
    vault: NotesVault,
    passphrase: str,
    decoy_vault: NotesVault,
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
    """Encrypt real and decoy notebooks into an indistinguishable dual-slot KNV2 envelope."""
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


def encrypt_notes_with_chaff(
    vault: NotesVault,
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
    """Encrypt a real notebook in a dual-slot KNV2 envelope with random chaff in the sibling slot."""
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


def decrypt_notes_open(blob: bytes, passphrase: str, hmac_response: bytes | bytearray | None = None):
    """Open KNV1, single-slot KNV2, or dual-slot KNV2 vault and return ``VaultOpenResult``.

    Inspect ``result.is_duress`` internally to trigger silent panic actions without
    exposing any visible duress indicator.
    """
    import kaeru_duress as duress

    if len(blob) < 4:
        raise ValueError("Notes vault is too short or truncated")
    if blob[:4] == MAGIC_V2 and duress.is_dual_slot_envelope(blob, MAGIC_V2):
        res = duress.open_dual_slot(blob, MAGIC_V2, passphrase, hmac_response=hmac_response)
        data = json.loads(res.payload.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Malformed notes vault payload")
        return duress.VaultOpenResult(
            vault=NotesVault.from_dict(data),
            is_duress=res.is_duress,
            has_dual_slots=True,
            format="KNV2",
            slot_index=res.slot_index,
        )
    if blob[:4] == MAGIC_V2:
        vault = decrypt_notes_v2(blob, passphrase, hmac_response=hmac_response)
        return duress.VaultOpenResult(vault=vault, is_duress=False, has_dual_slots=False, format="KNV2")
    vault = decrypt_notes(blob, passphrase, hmac_response=hmac_response)
    return duress.VaultOpenResult(vault=vault, is_duress=False, has_dual_slots=False, format="KNV1")


def update_dual_slot_notes(
    blob: bytes,
    open_result,
    updated_vault: NotesVault,
    passphrase: str,
    *,
    hmac_response: bytes | bytearray | None = None,
    new_nonce: bytes | None = None,
) -> bytes:
    """Update only the unlocked slot in a dual-slot KNV2 blob, preserving the sibling slot untouched."""
    import kaeru_duress as duress

    if not getattr(open_result, "has_dual_slots", False) or open_result.slot_index is None:
        raise ValueError("Notes vault is not a dual-slot KNV2 envelope")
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


def save_notes_with_duress(
    path: Path | str,
    vault: NotesVault,
    passphrase: str,
    decoy_vault: NotesVault,
    decoy_passphrase: str,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    yubikey_header=None,
    hmac_response: bytes | bytearray | None = None,
) -> Path:
    dest = Path(path)
    if dest.is_symlink():
        raise ValueError(f"Refusing symlink notes vault path: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    blob = encrypt_notes_with_duress(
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
        if tmp.exists():
            shred_file(tmp)
        raise
    os.replace(tmp, dest)
    return dest


def load_notes_open(path: Path | str, passphrase: str, hmac_response: bytes | bytearray | None = None):
    p = Path(path)
    if p.is_symlink():
        raise ValueError(f"Refusing symlink notes vault path: {p}")
    return decrypt_notes_open(p.read_bytes(), passphrase, hmac_response=hmac_response)


def encrypt_notes_yubikey(
    vault: NotesVault,
    passphrase: str,
    yubikey_header,
    hmac_response: bytes | bytearray,
    iterations: int = DEFAULT_ITERATIONS,
    salt: bytes | None = None,
    nonce: bytes | None = None,
) -> bytes:
    """Encrypt notes using Contract #27 YubiKey composite KDF inside a KNV2 envelope."""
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


def decrypt_notes_v2(blob: bytes, passphrase: str, hmac_response: bytes | bytearray | None = None) -> NotesVault:
    import kaeru_duress as duress
    import kaeru_yubikey as yk

    if duress.is_dual_slot_envelope(blob, MAGIC_V2):
        res = duress.open_dual_slot(blob, MAGIC_V2, passphrase, hmac_response=hmac_response)
        data = json.loads(res.payload.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("Malformed notes vault payload")
        return NotesVault.from_dict(data)

    if len(blob) < 8 + 16 or blob[:4] != MAGIC_V2:
        raise ValueError("Invalid KNV2 KaeruNotes vault")
    (hdr_len,) = struct.unpack(">I", blob[4:8])
    if hdr_len > 65536 or 8 + hdr_len + 16 > len(blob):
        raise ValueError("Truncated KNV2 notes header")
    aad = blob[: 8 + hdr_len]
    ct = blob[8 + hdr_len :]
    meta = json.loads(blob[8 : 8 + hdr_len].decode("utf-8"))
    if not isinstance(meta, dict):
        raise ValueError("Malformed KNV2 header")
    iterations = int(meta.get("iterations") or 0)
    if iterations < MIN_ITERATIONS or iterations > 10_000_000:
        raise ValueError(f"Unsafe PBKDF2 iteration count: {iterations}")
    salt = base64.b64decode(meta["salt"])
    nonce = base64.b64decode(meta["nonce"])
    yk_raw = meta.get("yubikey")
    if yk_raw is not None:
        hdr = yk.YubiKeyHeader.from_dict(yk_raw)
        if hmac_response is None:
            raise ValueError("YubiKey response required to unlock this notes vault")
        mode = hdr.mode
    else:
        mode = "hmac-sha1-composite"
    key_buf = bytearray(yk.derive_composite_key(passphrase, salt, iterations, hmac_response=hmac_response, mode=mode))
    try:
        plaintext = AESGCM(bytes(key_buf)).decrypt(nonce, ct, aad)
    except InvalidTag as exc:
        raise ValueError("Wrong passphrase, wrong YubiKey, or tampered notes vault") from exc
    finally:
        yk.zeroize(key_buf)
    data = json.loads(plaintext.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Malformed notes vault payload")
    return NotesVault.from_dict(data)


def shred_file(path: Path | str) -> bool:
    """Securely overwrite file with random bytes, then zeros, fsync, and unlink."""
    p = Path(path)
    if not p.is_file():
        return False
    size = p.stat().st_size
    if size > 0:
        with open(p, "r+b", buffering=0) as f:
            chunk = 65536
            remaining = size
            while remaining > 0:
                n = min(chunk, remaining)
                f.write(os.urandom(n))
                remaining -= n
            f.flush()
            os.fsync(f.fileno())
            f.seek(0)
            remaining = size
            zeros = b"\x00" * chunk
            while remaining > 0:
                n = min(chunk, remaining)
                f.write(zeros[:n])
                remaining -= n
            f.flush()
            os.fsync(f.fileno())
    p.unlink(missing_ok=True)
    return True


def save_notes_file(path: Path | str, vault: NotesVault, passphrase: str, iterations: int = DEFAULT_ITERATIONS) -> Path:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    blob = encrypt_notes(vault, passphrase, iterations=iterations)
    fd, tmp_name = tempfile.mkstemp(dir=dest.parent, prefix=f".{dest.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        if tmp.exists():
            shred_file(tmp)
        raise
    os.replace(tmp, dest)
    return dest


def load_notes_file(path: Path | str, passphrase: str) -> NotesVault:
    return decrypt_notes(Path(path).read_bytes(), passphrase)


def format_remaining(seconds: int) -> str:
    if seconds < 0:
        return "Persistent"
    if seconds == 0:
        return "Expired"
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


# ---------------------------------------------------------------- Deterministic Burn Sweep

def sweep_expired_burn_notes(vault: NotesVault, now_epoch: int | None = None) -> dict:
    """Purge all expired burn notes from ``vault`` in place without leaking titles or bodies.

    Returns a sanitized summary dict with ``swept_count``, ``burned_ids``,
    ``remaining_count``, and ``checked_epoch``.
    """
    now = int(time.time() if now_epoch is None else now_epoch)
    burned_ids = vault.prune_expired(now_epoch=now)
    return {
        "swept_count": len(burned_ids),
        "burned_ids": burned_ids,
        "remaining_count": len(vault.notes),
        "checked_epoch": now,
    }


def sweep_burn_notes_file(
    path: Path | str,
    passphrase: str,
    *,
    now_epoch: int | None = None,
    hmac_response: bytes | bytearray | None = None,
    iterations: int | None = None,
) -> dict:
    """Open a regular non-symlink notes vault, sweep expired burn notes, and persist if changed.

    Preserves dual-slot KNV2 sibling slots untouched. Never returns purged titles or bodies.
    """
    import stat

    p = Path(path)
    if p.is_symlink() or p.parent.is_symlink():
        raise ValueError(f"Refusing symlink notes vault path: {p}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(p, flags)
    except OSError as exc:
        raise ValueError(f"Refusing unsafe or unreadable notes vault path: {p}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Notes vault path is not a regular file: {p}")
        with os.fdopen(fd, "rb") as f:
            fd = -1
            raw = f.read()
    finally:
        if fd >= 0:
            os.close(fd)

    opened = decrypt_notes_open(raw, passphrase, hmac_response=hmac_response)
    summary = sweep_expired_burn_notes(opened.vault, now_epoch=now_epoch)
    summary["saved"] = False
    if summary["swept_count"] > 0:
        if opened.has_dual_slots:
            updated_blob = update_dual_slot_notes(
                raw,
                opened,
                opened.vault,
                passphrase,
                hmac_response=hmac_response,
            )
        elif opened.format == "KNV2":
            yk_hdr = peek_notes_yubikey_header(raw)
            if yk_hdr is None or hmac_response is None:
                raise ValueError("Cannot rewrite single-slot KNV2 vault without YubiKey header/response")
            (hdr_len,) = struct.unpack(">I", raw[4:8])
            meta = json.loads(raw[8 : 8 + hdr_len].decode("utf-8"))
            iters = int(iterations if iterations is not None else meta.get("iterations", DEFAULT_ITERATIONS))
            updated_blob = encrypt_notes_yubikey(
                opened.vault,
                passphrase,
                yk_hdr,
                hmac_response,
                iterations=iters,
            )
        else:
            version, orig_iters = struct.unpack(">BI", raw[4:9])
            _ = version
            iters = int(iterations if iterations is not None else orig_iters)
            updated_blob = encrypt_notes(opened.vault, passphrase, iterations=iters)

        tfd, tmp_name = tempfile.mkstemp(dir=p.parent, prefix=f".{p.name}.", suffix=".tmp")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(tfd, "wb") as f:
                f.write(updated_blob)
                f.flush()
                os.fsync(f.fileno())
            os.chmod(tmp, 0o600)
        except BaseException:
            if tmp.exists():
                shred_file(tmp)
            raise
        os.replace(tmp, p)
        summary["saved"] = True
    return summary
