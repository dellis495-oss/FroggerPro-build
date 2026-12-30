# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Linux YubiKey client and composite vault KDF helper (Contract #27).

Supports:
- YubiKey presence/serial detection via ``ykman``, ``fido2-token``, or ``lsusb`` (1050:*).
- HMAC-SHA1 challenge-response (slot 1 or 2) via ``ykchalresp``.
- Hardware OATH TOTP listing via ``ykman oath accounts code``.
- Composite PBKDF2-HMAC-SHA256 KDF matching Android ``KaeruCommon``:
    * ``hmac-sha1-composite``: ``utf8(passphrase) + b"\\x00" + hmac_20bytes``
    * ``hmac-sha1-only``:      ``hmac_20bytes``
All key/response buffers are zeroized in ``finally`` blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
import re
import shutil
import subprocess
from typing import Any

YUBIKEY_VID = "1050"
VALID_SLOTS = (1, 2)
VALID_MODES = ("hmac-sha1-composite", "hmac-sha1-only")
CHALLENGE_BYTES = 32
HMAC_RESPONSE_BYTES = 20
DEFAULT_ITERATIONS = 600_000
MIN_ITERATIONS = 1_000
MAX_ITERATIONS = 10_000_000
KEY_LEN = 32

_HEX_32_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_HEX_20_RE = re.compile(r"^[0-9a-fA-F]{40}$")
_SERIAL_RE = re.compile(r"^[0-9]{1,16}$")


class YubiKeyError(Exception):
    """Raised when YubiKey detection, challenge-response, or header validation fails."""


@dataclass(frozen=True)
class YubiKeyHeader:
    """Public metadata stored alongside a YubiKey-bound vault header (Contract #27)."""

    serial: str
    slot: int
    challenge_hex: str
    mode: str = "hmac-sha1-composite"

    def __post_init__(self) -> None:
        validate_header_fields(self.serial, self.slot, self.challenge_hex, self.mode)

    def to_dict(self) -> dict[str, Any]:
        return {
            "serial": self.serial,
            "slot": self.slot,
            "challenge_hex": self.challenge_hex.lower(),
            "mode": self.mode,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> YubiKeyHeader:
        if not isinstance(data, dict):
            raise YubiKeyError("YubiKey header must be a mapping")
        return cls(
            serial=str(data.get("serial") or "").strip(),
            slot=int(data.get("slot") or 0),
            challenge_hex=str(data.get("challenge_hex") or "").strip().lower(),
            mode=str(data.get("mode") or "hmac-sha1-composite").strip(),
        )


def validate_header_fields(serial: str, slot: int, challenge_hex: str, mode: str) -> None:
    if serial and not _SERIAL_RE.fullmatch(serial):
        raise YubiKeyError("Invalid YubiKey serial number")
    if slot not in VALID_SLOTS:
        raise YubiKeyError(f"YubiKey slot must be 1 or 2, got {slot}")
    if not _HEX_32_RE.fullmatch(challenge_hex or ""):
        raise YubiKeyError("challenge_hex must be exactly 64 hex characters (32 bytes)")
    if mode not in VALID_MODES:
        raise YubiKeyError(f"Unsupported YubiKey mode: {mode}")


def new_challenge_hex() -> str:
    """Return a fresh random 32-byte challenge encoded as 64 lowercase hex characters."""
    return os.urandom(CHALLENGE_BYTES).hex()


def zeroize(buf: bytearray | None) -> None:
    """Best-effort in-place zeroization for mutable secret buffers."""
    if buf is None:
        return
    for i in range(len(buf)):
        buf[i] = 0


def _run_tool(argv: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as exc:
        raise YubiKeyError(f"Required tool not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise YubiKeyError(f"Timed out waiting for YubiKey ({argv[0]})") from exc
    except OSError as exc:
        raise YubiKeyError(f"Failed to invoke {argv[0]}: {exc}") from exc


def detect_yubikeys(runner=_run_tool, which=shutil.which) -> dict[str, Any]:
    """Detect connected YubiKeys using ``ykman``, ``fido2-token``, or ``lsusb``.

    Returns ``{"present": bool, "serials": list[str], "fido2_devices": list[str], "usb_count": int, "backends": list[str]}``.
    """
    serials: list[str] = []
    fido2_devices: list[str] = []
    usb_count = 0
    backends: list[str] = []

    if which("ykman"):
        backends.append("ykman")
        try:
            rc, out, _ = runner(["ykman", "list", "--serials"], timeout=8.0)
            if rc == 0:
                for line in out.splitlines():
                    s = line.strip()
                    if _SERIAL_RE.fullmatch(s) and s not in serials:
                        serials.append(s)
        except YubiKeyError:
            pass

    if which("fido2-token"):
        backends.append("fido2-token")
        try:
            rc, out, _ = runner(["fido2-token", "-L"], timeout=8.0)
            if rc == 0:
                for line in out.splitlines():
                    s = line.strip()
                    if s:
                        fido2_devices.append(s.split(":", 1)[0].strip())
        except YubiKeyError:
            pass

    if which("lsusb"):
        backends.append("lsusb")
        try:
            rc, out, _ = runner(["lsusb", "-d", f"{YUBIKEY_VID}:"], timeout=8.0)
            if rc == 0:
                usb_count = sum(1 for line in out.splitlines() if line.strip())
        except YubiKeyError:
            pass

    present = bool(serials or fido2_devices or usb_count > 0)
    return {
        "present": present,
        "serials": serials,
        "fido2_devices": fido2_devices,
        "usb_count": usb_count,
        "backends": backends,
    }


def challenge_response(
    slot: int,
    challenge: bytes | str,
    serial: str | None = None,
    timeout: float = 20.0,
    runner=_run_tool,
    which=shutil.which,
) -> bytearray:
    """Compute a 20-byte HMAC-SHA1 challenge response using ``ykchalresp``.

    Returns a mutable ``bytearray`` so callers can zeroize it immediately in ``finally``.
    """
    if slot not in VALID_SLOTS:
        raise YubiKeyError(f"Slot must be 1 or 2, got {slot}")
    if serial is not None and serial != "" and not _SERIAL_RE.fullmatch(serial):
        raise YubiKeyError("Invalid YubiKey serial number")
    if isinstance(challenge, str):
        if not _HEX_32_RE.fullmatch(challenge.strip()):
            raise YubiKeyError("Challenge hex must be 64 hex chars (32 bytes)")
        challenge_hex = challenge.strip().lower()
    else:
        if len(challenge) != CHALLENGE_BYTES:
            raise YubiKeyError(f"Challenge must be {CHALLENGE_BYTES} bytes")
        challenge_hex = challenge.hex()

    if not which("ykchalresp"):
        raise YubiKeyError("ykchalresp is not installed (install yubikey-personalization)")

    argv = ["ykchalresp", f"-{slot}", "-x"]
    if serial:
        argv.extend(["-s", serial])
    argv.append(challenge_hex)

    rc, out, err = runner(argv, timeout=timeout)
    if rc != 0:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise YubiKeyError(f"YubiKey challenge-response failed: {msg}")
    resp_hex = out.strip().splitlines()[-1].strip() if out.strip() else ""
    if not _HEX_20_RE.fullmatch(resp_hex):
        raise YubiKeyError("Unexpected HMAC-SHA1 response length from ykchalresp")
    return bytearray.fromhex(resp_hex)


def parse_oath_output(text: str) -> list[dict[str, str]]:
    """Parse output lines from ``ykman oath accounts code`` into ``[{label, code}]``."""
    entries: list[dict[str, str]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = re.match(r"^(.*?)\s+(\d{6,8})$", line)
        if m:
            entries.append({"label": m.group(1).strip(), "code": m.group(2)})
    return entries


def list_oath_codes(
    serial: str | None = None,
    timeout: float = 15.0,
    runner=_run_tool,
    which=shutil.which,
) -> list[dict[str, str]]:
    """List hardware OATH TOTP codes via ``ykman oath accounts code``."""
    if serial is not None and serial != "" and not _SERIAL_RE.fullmatch(serial):
        raise YubiKeyError("Invalid YubiKey serial number")
    if not which("ykman"):
        raise YubiKeyError("ykman is not installed (install yubikey-manager)")
    argv = ["ykman"]
    if serial:
        argv.extend(["--device", serial])
    argv.extend(["oath", "accounts", "code"])
    rc, out, err = runner(argv, timeout=timeout)
    if rc != 0:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise YubiKeyError(f"Failed to read YubiKey OATH codes: {msg}")
    return parse_oath_output(out)


def derive_composite_key(
    passphrase: str,
    salt: bytes,
    iterations: int = DEFAULT_ITERATIONS,
    hmac_response: bytes | bytearray | None = None,
    mode: str = "hmac-sha1-composite",
) -> bytes:
    """Derive a 32-byte key using Contract #27 composite PBKDF2-HMAC-SHA256.

    - If ``hmac_response`` is None: plain PBKDF2-HMAC-SHA256(utf8(passphrase)).
    - ``hmac-sha1-composite``: PBKDF2-HMAC-SHA256(utf8(passphrase) + b"\\x00" + hmac_20bytes).
    - ``hmac-sha1-only``:      PBKDF2-HMAC-SHA256(hmac_20bytes).
    """
    if iterations < MIN_ITERATIONS or iterations > MAX_ITERATIONS:
        raise ValueError(f"PBKDF2 iterations must be in [{MIN_ITERATIONS}, {MAX_ITERATIONS}]")
    if mode not in VALID_MODES:
        raise YubiKeyError(f"Unsupported YubiKey mode: {mode}")

    pw_buf = bytearray(passphrase.encode("utf-8")) if passphrase else bytearray()
    hmac_buf = bytearray(hmac_response) if hmac_response is not None else None
    ikm_buf = bytearray()
    try:
        if hmac_buf is None:
            if not pw_buf:
                raise ValueError("Passphrase must not be empty")
            ikm_buf.extend(pw_buf)
        else:
            if len(hmac_buf) != HMAC_RESPONSE_BYTES:
                raise YubiKeyError(f"HMAC response must be {HMAC_RESPONSE_BYTES} bytes")
            if mode == "hmac-sha1-only":
                ikm_buf.extend(hmac_buf)
            else:
                if not pw_buf:
                    raise ValueError("Passphrase must not be empty")
                ikm_buf.extend(pw_buf)
                ikm_buf.append(0x00)
                ikm_buf.extend(hmac_buf)
        return hashlib.pbkdf2_hmac("sha256", bytes(ikm_buf), salt, iterations, dklen=KEY_LEN)
    finally:
        zeroize(pw_buf)
        zeroize(ikm_buf)
        zeroize(hmac_buf)
