# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Core logic for Ryu Control Center on Linux (NetHunter / Debian / Arch).

Provides pure, host-testable wrappers with strict allowlists, symlink/traversal refusal,
and zero plaintext secret logging for:
- Managed system services (status / start / stop)
- kaeru-doctor boot integrity check & status parsing
- USB ConfigFS gadget profile control
- YubiKey enrollment metadata & Slot B LUKS2 recovery QR generation
- ryu_shared handoff queue inspection & removal
- Switch to Android trigger (explicit confirmation required)
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
from typing import Any

import kaeru_qr_core as qr_core
import kaeru_yubikey as yk

DEFAULT_HANDOFF_DIR = Path("/mnt/ryu-shared/handoff")
DEFAULT_DOCTOR_BIN = "kaeru-doctor.sh"
DEFAULT_GADGET_BIN = "kaeru-usb-gadget.sh"
DEFAULT_RYU_SHARED_BINS = ("ryu-shared.sh", "ryu-shared", "/usr/local/sbin/ryu-shared.sh", "/system_ext/bin/ryu-shared.sh")
DEFAULT_SWITCH_BINS = ("ryu-switch-android", "kaeru-switch-android", "switch-to-android")
CLIP_MAX_BYTES = 65536
CLIP_MIN_TTL = 1
CLIP_MAX_TTL = 3600
_CLIP_SLOT_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_CLIP_LABEL_RE = re.compile(r"^[A-Za-z0-9 ._-]{0,48}$")

MANAGED_SERVICES: tuple[tuple[str, str], ...] = (
    ("tor", "Tor anonymity daemon"),
    ("ssh", "OpenSSH server"),
    ("wg-quick@wg0", "WireGuard tunnel (wg0)"),
    ("bluetooth", "Bluetooth stack"),
    ("NetworkManager", "Network Manager"),
    ("kaeru-glyphd", "Glyph LED daemon"),
)
ALLOWED_SERVICE_NAMES = frozenset(name for name, _ in MANAGED_SERVICES)

USB_GADGET_MODES: tuple[tuple[str, str], ...] = (
    ("lockdown", "Lockdown (charge only / block data)"),
    ("ncm", "USB Ethernet (NCM)"),
    ("hid", "HID Keyboard/Mouse"),
    ("mass-storage-ro", "Read-only ISO / Image"),
    ("adb", "ADB (refused in Hardened/Dark)"),
)
ALLOWED_USB_MODES = frozenset(mode for mode, _ in USB_GADGET_MODES)

_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


class ControlError(Exception):
    """Raised when a control action is disallowed, invalid, or fails."""


@dataclass(frozen=True)
class DoctorReport:
    status: str  # "ok", "warn", "fail"
    summary: str
    checks: tuple[dict[str, str], ...] = ()


def _default_runner(argv: list[str], timeout: float = 15.0) -> tuple[int, str, str]:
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
        raise ControlError(f"Command not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ControlError(f"Timed out running {argv[0]}") from exc
    except OSError as exc:
        raise ControlError(f"Failed to run {argv[0]}: {exc}") from exc


# ---------------------------------------------------------------- services

def list_services(runner=_default_runner, which=shutil.which) -> list[dict[str, Any]]:
    has_systemctl = bool(which("systemctl"))
    out: list[dict[str, Any]] = []
    for name, desc in MANAGED_SERVICES:
        state = "unavailable"
        active = False
        if has_systemctl:
            try:
                rc, stdout, _ = runner(["systemctl", "is-active", name], timeout=5.0)
                raw = stdout.strip().splitlines()[0].strip() if stdout.strip() else ""
                state = raw or ("active" if rc == 0 else "inactive")
                active = state == "active"
            except ControlError:
                state = "error"
        out.append({"name": name, "description": desc, "state": state, "active": active})
    return out


def toggle_service(name: str, enable: bool, runner=_default_runner, which=shutil.which) -> dict[str, Any]:
    if name not in ALLOWED_SERVICE_NAMES:
        raise ControlError(f"Service is not in allowlist: {name}")
    if not which("systemctl"):
        raise ControlError("systemctl is not available on this host")
    action = "start" if enable else "stop"
    argv = ["pkexec", "systemctl", action, name] if which("pkexec") and os.geteuid() != 0 else ["systemctl", action, name]
    rc, out, err = runner(argv, timeout=15.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"Failed to {action} {name}: {detail}")
    return {"service": name, "action": action, "active": bool(enable)}


# ---------------------------------------------------------------- kaeru-doctor

def parse_doctor_output(text: str, returncode: int = 0) -> DoctorReport:
    raw = (text or "").strip()
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            obj = None
        if isinstance(obj, dict):
            raw_status = str(obj.get("status") or obj.get("overall") or "").lower()
            checks: list[dict[str, str]] = []
            for key, val in obj.items():
                if key in ("status", "overall", "summary"):
                    continue
                if isinstance(val, dict):
                    st = str(val.get("status") or "unknown").lower()
                    detail = str(val.get("detail") or val.get("message") or "")
                    checks.append({"name": str(key), "status": st, "detail": detail})
                elif isinstance(val, (str, bool, int)):
                    checks.append({"name": str(key), "status": str(val), "detail": ""})
            if raw_status in ("fail", "tamper", "critical", "error") or returncode != 0:
                status = "fail"
            elif raw_status in ("warn", "warning", "degraded"):
                status = "warn"
            else:
                status = "ok"
            summary = str(obj.get("summary") or f"Boot integrity: {status.upper()}")
            return DoctorReport(status=status, summary=summary, checks=tuple(checks))

    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    checks_txt: list[dict[str, str]] = []
    saw_warn = False
    saw_fail = returncode != 0
    for ln in lines[:40]:
        low = ln.lower()
        if any(tok in low for tok in ("tamper", "fail", "critical", "mismatch", "error")):
            st = "fail"
            saw_fail = True
        elif any(tok in low for tok in ("warn", "missing", "unreadable")):
            st = "warn"
            saw_warn = True
        else:
            st = "ok"
        checks_txt.append({"name": ln[:80], "status": st, "detail": ""})
    overall = "fail" if saw_fail else ("warn" if saw_warn else "ok")
    summary = lines[0][:120] if lines else ("Boot integrity check failed" if saw_fail else "No kaeru-doctor output")
    return DoctorReport(status=overall, summary=summary, checks=tuple(checks_txt))


def _find_doctor_bin(which=shutil.which) -> str | None:
    for cand in (DEFAULT_DOCTOR_BIN, "kaeru-doctor", "/usr/local/sbin/kaeru-doctor.sh", "/system_ext/bin/kaeru-doctor.sh"):
        if os.path.isabs(cand):
            if os.access(cand, os.X_OK):
                return cand
        else:
            found = which(cand)
            if found:
                return found
    return None


def run_doctor_check(runner=_default_runner, which=shutil.which) -> DoctorReport:
    exe = _find_doctor_bin(which)
    if not exe:
        return DoctorReport(
            status="warn",
            summary="kaeru-doctor is not installed on this system",
            checks=({"name": "kaeru-doctor", "status": "warn", "detail": "Binary not found in PATH"},),
        )
    rc, out, err = runner([exe, "json"], timeout=20.0)
    combined = out if out.strip() else err
    return parse_doctor_output(combined, returncode=rc)


# ---------------------------------------------------------------- USB gadget

def _find_gadget_bin(which=shutil.which) -> str | None:
    for cand in (DEFAULT_GADGET_BIN, "kaeru-usb-gadget", "/usr/local/sbin/kaeru-usb-gadget.sh", "/system_ext/bin/kaeru-usb-gadget.sh"):
        if os.path.isabs(cand):
            if os.access(cand, os.X_OK):
                return cand
        else:
            found = which(cand)
            if found:
                return found
    return None


def get_usb_gadget_status(runner=_default_runner, which=shutil.which) -> dict[str, str]:
    exe = _find_gadget_bin(which)
    if not exe:
        return {"gadget": "unavailable", "udc": "none", "funcs": "none"}
    rc, out, _ = runner([exe, "status"], timeout=10.0)
    if rc != 0:
        return {"gadget": "error", "udc": "none", "funcs": "none"}
    info: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()
    return info or {"gadget": "unknown", "udc": "none", "funcs": "none"}


def set_usb_gadget_mode(
    mode: str,
    *,
    iso_path: str | Path | None = None,
    runner=_default_runner,
    which=shutil.which,
) -> dict[str, str]:
    if mode not in ALLOWED_USB_MODES:
        raise ControlError(f"Unsupported USB gadget mode: {mode}")
    argv = [mode]
    if mode == "mass-storage-ro":
        if not iso_path:
            raise ControlError("mass-storage-ro requires an .iso or .img file path")
        p = Path(iso_path)
        if p.is_symlink():
            raise ControlError(f"Refusing symlink image path: {p}")
        if p.suffix.lower() not in (".iso", ".img"):
            raise ControlError("Image file must end in .iso or .img")
        if not p.is_file():
            raise ControlError(f"Image file not found: {p}")
        argv.append(str(p))
    exe = _find_gadget_bin(which)
    if not exe:
        raise ControlError("kaeru-usb-gadget is not installed on this host")
    cmd = [exe, "set", *argv]
    if which("pkexec") and os.geteuid() != 0:
        cmd = ["pkexec", *cmd]
    rc, out, err = runner(cmd, timeout=15.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"USB gadget switch failed: {detail}")
    return {"mode": mode, "status": "ok"}


# ---------------------------------------------------------------- YubiKey & Slot B recovery QR

def probe_yubikeys(runner=_default_runner, which=shutil.which) -> dict[str, Any]:
    return yk.detect_yubikeys(runner=runner, which=which)


def build_yubikey_enrollment(serial: str, slot: int, mode: str = "hmac-sha1-composite") -> dict[str, Any]:
    """Create validated public YubiKey enrollment metadata with a fresh 32-byte challenge."""
    challenge = yk.new_challenge_hex()
    hdr = yk.YubiKeyHeader(serial=str(serial or "").strip(), slot=int(slot), challenge_hex=challenge, mode=mode)
    return hdr.to_dict()


def build_slot_b_recovery_qr(target: str, slot: int, key_bytes: bytes | None = None) -> dict[str, Any]:
    """Generate a CRC-verified Slot B ``ryu-luks-recovery://v1`` URI (never persisted or logged)."""
    raw = key_bytes if key_bytes is not None else secrets.token_bytes(32)
    uri = qr_core.format_luks_recovery_uri(target, int(slot), raw)
    parsed = qr_core.parse_luks_recovery_uri(uri)
    return {
        "target": parsed["target"],
        "slot": parsed["slot"],
        "crc": parsed["crc"],
        "uri": uri,
        "sensitive": True,
    }


# ---------------------------------------------------------------- ryu_shared handoff queue

def _refuse_symlink(path: Path) -> None:
    if path.is_symlink():
        raise ControlError(f"Refusing symlink path: {path}")


def list_handoff_queue(handoff_dir: Path | str = DEFAULT_HANDOFF_DIR) -> list[dict[str, Any]]:
    root = Path(handoff_dir)
    _refuse_symlink(root)
    if not root.exists():
        return []
    if not root.is_dir():
        raise ControlError(f"Handoff path is not a directory: {root}")
    entries: list[dict[str, Any]] = []
    for item in sorted(root.iterdir(), key=lambda p: p.name):
        if item.is_symlink() or not item.is_file():
            continue
        if not _SAFE_NAME_RE.fullmatch(item.name):
            continue
        st = item.stat()
        entries.append({"name": item.name, "size": st.st_size, "mtime": int(st.st_mtime)})
    return entries


def remove_handoff_item(name: str, handoff_dir: Path | str = DEFAULT_HANDOFF_DIR) -> bool:
    if not _SAFE_NAME_RE.fullmatch(name or "") or name in (".", ".."):
        raise ControlError("Invalid handoff filename")
    root = Path(handoff_dir).resolve()
    raw_root = Path(handoff_dir)
    _refuse_symlink(raw_root)
    target = raw_root / name
    _refuse_symlink(target)
    if not target.resolve().is_relative_to(root):
        raise ControlError("Path traversal refused")
    if not target.is_file():
        return False
    target.unlink()
    return True


def _default_stdin_runner(argv: list[str], input_data: str, timeout: float = 15.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            argv,
            input=input_data,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except FileNotFoundError as exc:
        raise ControlError(f"Command not found: {argv[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise ControlError(f"Timed out running {argv[0]}") from exc
    except OSError as exc:
        raise ControlError(f"Failed to run {argv[0]}: {exc}") from exc


# ---------------------------------------------------------------- ephemeral clipboard bridge

def validate_clip_slot(slot: str) -> str:
    clean = (slot or "default").strip()
    if not _CLIP_SLOT_RE.fullmatch(clean):
        raise ControlError("Clipboard slot must be 1-32 chars [A-Za-z0-9_-]")
    return clean


def find_ryu_shared_bin(which=shutil.which) -> str | None:
    for cand in DEFAULT_RYU_SHARED_BINS:
        if os.path.isabs(cand):
            if os.access(cand, os.X_OK):
                return cand
        else:
            found = which(cand)
            if found:
                return found
    return None


def clip_put(
    content: str,
    *,
    slot: str = "default",
    ttl: int = 300,
    once: bool = False,
    origin: str = "linux",
    label: str = "",
    stdin_runner=_default_stdin_runner,
    which=shutil.which,
) -> dict[str, Any]:
    """Store an authenticated, TTL-bounded snippet via ``ryu-shared.sh clip-put`` (stdin only)."""
    clean_slot = validate_clip_slot(slot)
    if not isinstance(ttl, int) or isinstance(ttl, bool) or not (CLIP_MIN_TTL <= ttl <= CLIP_MAX_TTL):
        raise ControlError(f"Clipboard TTL must be between {CLIP_MIN_TTL} and {CLIP_MAX_TTL} seconds")
    if origin not in ("android", "linux"):
        raise ControlError("Origin must be android or linux")
    clean_label = (label or "").strip()
    if not _CLIP_LABEL_RE.fullmatch(clean_label):
        raise ControlError("Clipboard label contains unsupported characters")
    encoded = (content or "").encode("utf-8")
    if not encoded:
        raise ControlError("Clipboard content must not be empty")
    if len(encoded) > CLIP_MAX_BYTES:
        raise ControlError(f"Clipboard content exceeds {CLIP_MAX_BYTES} bytes")
    exe = find_ryu_shared_bin(which)
    if not exe:
        raise ControlError("ryu-shared.sh is not installed on this host")
    argv = [exe, "clip-put", "--slot", clean_slot, "--ttl", str(ttl), "--origin", origin]
    if once:
        argv.append("--once")
    if clean_label:
        argv.extend(["--label", clean_label])
    rc, out, err = stdin_runner(argv, content, timeout=15.0)
    if rc != 0:
        # Never include snippet content in error output.
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"clip-put failed: {detail}")
    return {"slot": clean_slot, "ttl": ttl, "once": bool(once), "bytes": len(encoded)}


def clip_get(
    slot: str = "default",
    *,
    once: bool = False,
    runner=_default_runner,
    which=shutil.which,
) -> dict[str, Any]:
    """Fetch and verify a snippet via ``ryu-shared.sh clip-get --raw`` (never logs content)."""
    clean_slot = validate_clip_slot(slot)
    exe = find_ryu_shared_bin(which)
    if not exe:
        raise ControlError("ryu-shared.sh is not installed on this host")
    argv = [exe, "clip-get", "--slot", clean_slot, "--raw"]
    if once:
        argv.append("--once")
    rc, out, err = runner(argv, timeout=15.0)
    if rc != 0:
        detail = (err or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"clip-get failed: {detail}")
    return {"slot": clean_slot, "content": out.removesuffix("\n"), "sensitive": True}


def clip_clear(
    slot: str = "default",
    *,
    runner=_default_runner,
    which=shutil.which,
) -> dict[str, Any]:
    """Clear an ephemeral clipboard slot via ``ryu-shared.sh clip-clear``."""
    clean_slot = validate_clip_slot(slot)
    exe = find_ryu_shared_bin(which)
    if not exe:
        raise ControlError("ryu-shared.sh is not installed on this host")
    rc, out, err = runner([exe, "clip-clear", "--slot", clean_slot], timeout=15.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"clip-clear failed: {detail}")
    return {"slot": clean_slot, "cleared": True}


# ---------------------------------------------------------------- Switch to Android

def find_switch_android_bin(which=shutil.which) -> str | None:
    for cand in DEFAULT_SWITCH_BINS:
        found = which(cand)
        if found:
            return found
    return None


def trigger_switch_to_android(*, confirmed: bool, runner=_default_runner, which=shutil.which) -> dict[str, str]:
    if not confirmed:
        raise ControlError("Explicit confirmation is required before switching to Android")
    exe = find_switch_android_bin(which)
    if not exe:
        raise ControlError("Switch-to-Android helper is not installed on this system")
    cmd = [exe]
    if which("pkexec") and os.geteuid() != 0:
        cmd = ["pkexec", *cmd]
    rc, out, err = runner(cmd, timeout=15.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"Switch to Android failed: {detail}")
    return {"status": "switching", "command": exe}
