# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Core logic for Ryu Control Center on Linux (NetHunter / Debian / Arch).

Provides pure, host-testable wrappers with strict allowlists, symlink/traversal refusal,
and zero plaintext secret logging for:
- Managed system services (status / start / stop)
- ryu-doctor boot integrity check & status parsing
- USB ConfigFS gadget profile control
- YubiKey detection (ryu-yubikey does the enrolling)
- ryu_shared handoff queue inspection & removal
- Switch to Android trigger (explicit confirmation required)
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
from typing import Any

import kaeru_yubikey as yk

DEFAULT_HANDOFF_DIR = Path("/mnt/ryu-shared/handoff")
DEFAULT_USB_SCAN_ROOTS: tuple[Path, ...] = (Path("/run/media"), Path("/media"), Path("/mnt"))
FIELD_KIT_FORMAT = "ryu-field-kit-v1"
MAX_MANIFEST_BYTES = 1024 * 1024
DOCTOR_BIN = "ryu-doctor"
GADGET_BIN = "ryu-usb-gadget"
# Only Android's version has the clip commands so far; Linux's ryu-shared does not.
DEFAULT_RYU_SHARED_BINS = ("ryu-shared.sh", "/usr/local/sbin/ryu-shared.sh")
SWITCH_ANDROID = "/usr/libexec/froggerpro-switch-android"
CLIP_MAX_BYTES = 65536
CLIP_MIN_TTL = 1
CLIP_MAX_TTL = 3600
_CLIP_SLOT_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_CLIP_LABEL_RE = re.compile(r"^[A-Za-z0-9 ._-]{0,48}$")
BACKUP_APPS: tuple[str, ...] = (
    "kaeru-pass",
    "kaeru-notes",
    "kaeru-osint",
    "kaeru-camera",
    "kaeru-recon",
    "kaeru-sdr",
    "vault",
)
ALLOWED_BACKUP_APPS = frozenset(BACKUP_APPS)
BACKUP_MIN_KEEP = 1
BACKUP_MAX_KEEP = 1000
_BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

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
    rc, out, err = runner(argv, timeout=180.0)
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
            found = obj["checks"] if isinstance(obj.get("checks"), dict) else obj
            for key, val in found.items():
                if key in ("status", "overall", "summary", "failed"):
                    continue
                if isinstance(val, dict):
                    st = str(val.get("status") or "unknown").lower()
                    detail = str(val.get("detail") or val.get("message") or "")
                    checks.append({"name": str(key), "status": st, "detail": detail})
                elif isinstance(val, (str, bool, int)):
                    checks.append({"name": str(key), "status": str(val), "detail": ""})
            if raw_status in ("fail", "tamper", "critical", "error") or returncode != 0:
                status = "fail"
            elif raw_status == "ok" and not any(c["status"] in ("warn", "fail") for c in checks):
                status = "ok"
            else:
                status = "warn"  # a check could not be made, or the report does not say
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
    overall = "fail" if saw_fail else ("warn" if saw_warn or not lines else "ok")
    summary = lines[0][:120] if lines else ("Boot integrity check failed" if saw_fail else "ryu-doctor gave no answer")
    return DoctorReport(status=overall, summary=summary, checks=tuple(checks_txt))


def run_doctor_check(runner=_default_runner, which=shutil.which) -> DoctorReport:
    exe = which(DOCTOR_BIN)
    if not exe:
        return DoctorReport(
            status="warn",
            summary="ryu-doctor is not installed on this system",
            checks=({"name": DOCTOR_BIN, "status": "warn", "detail": "Not found"},),
        )
    rc, out, err = runner([exe, "--json"], timeout=60.0)
    combined = out if out.strip() else err
    return parse_doctor_output(combined, returncode=rc)


# ---------------------------------------------------------------- USB gadget

def get_usb_gadget_status(runner=_default_runner, which=shutil.which) -> dict[str, str]:
    exe = which(GADGET_BIN)
    if not exe:
        return {"mode": "unavailable", "udc": "none"}
    rc, out, _ = runner([exe, "status"], timeout=10.0)
    if rc != 0:
        return {"mode": "error", "udc": "none"}
    info: dict[str, str] = {}
    for line in out.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            info[k.strip()] = v.strip()
    return info or {"mode": "unknown", "udc": "none"}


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
    exe = which(GADGET_BIN)
    if not exe:
        raise ControlError("ryu-usb-gadget is not installed on this system")
    cmd = [exe, "set", *argv]
    if which("pkexec") and os.geteuid() != 0:
        cmd = ["pkexec", *cmd]
    rc, out, err = runner(cmd, timeout=180.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"USB gadget switch failed: {detail}")
    return {"mode": mode, "status": "ok"}


# ---------------------------------------------------------------- YubiKey

def probe_yubikeys(runner=_default_runner, which=shutil.which) -> dict[str, Any]:
    return yk.detect_yubikeys(runner=runner, which=which)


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


# ---------------------------------------------------------------- ryu_shared encrypted vault backups

def validate_backup_app(app: str) -> str:
    clean = (app or "").strip()
    if clean not in ALLOWED_BACKUP_APPS:
        raise ControlError(f"Unsupported backup app: {clean}")
    return clean


def validate_backup_id(snap_id: str) -> str:
    clean = (snap_id or "").strip()
    if not _BACKUP_ID_RE.fullmatch(clean) or ".." in clean:
        raise ControlError("Invalid backup snapshot ID")
    return clean


def validate_backup_keep(keep: int) -> int:
    if not isinstance(keep, int) or isinstance(keep, bool) or not (BACKUP_MIN_KEEP <= keep <= BACKUP_MAX_KEEP):
        raise ControlError(f"Retention count must be between {BACKUP_MIN_KEEP} and {BACKUP_MAX_KEEP}")
    return keep


def parse_backup_list(text: str) -> list[dict[str, Any]]:
    """Parse one or more JSON manifest objects emitted by ``ryu-shared.sh backup-list``."""
    raw = (text or "").strip()
    if not raw:
        return []
    dec = json.JSONDecoder()
    items: list[dict[str, Any]] = []
    pos = 0
    n = len(raw)
    while pos < n:
        while pos < n and raw[pos].isspace():
            pos += 1
        if pos >= n:
            break
        try:
            obj, end = dec.raw_decode(raw, pos)
        except ValueError as exc:
            raise ControlError("Malformed JSON in backup-list output") from exc
        if isinstance(obj, dict):
            items.append(obj)
        pos = end
    return items


def parse_backup_verify(text: str, returncode: int = 0) -> dict[str, Any]:
    """Parse ``ryu-shared.sh backup-verify`` output into structured status."""
    items: list[dict[str, str]] = []
    checked = ok_count = failed = 0
    saw_summary = False
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith(("OK ", "FAIL ")):
            parts = s.split()
            kv = dict(p.split("=", 1) for p in parts[1:] if "=" in p)
            items.append({
                "status": "ok" if parts[0] == "OK" else "fail",
                "app": kv.get("app", ""),
                "id": kv.get("id", ""),
                "detail": kv.get("reason") or (f"{kv['bytes']} B" if "bytes" in kv else ""),
            })
        elif s.startswith("checked="):
            saw_summary = True
            kv = dict(p.split("=", 1) for p in s.split() if "=" in p)
            try:
                checked = int(kv.get("checked", "0"))
                ok_count = int(kv.get("ok", "0"))
                failed = int(kv.get("failed", "0"))
            except ValueError:
                failed = max(failed, 1)
    if not saw_summary:
        checked = len(items)
        ok_count = sum(1 for it in items if it["status"] == "ok")
        failed = sum(1 for it in items if it["status"] != "ok")
    if returncode != 0 or failed > 0:
        status = "fail"
    elif checked == 0:
        status = "empty"
    else:
        status = "ok"
    return {
        "status": status,
        "checked": checked,
        "ok": ok_count,
        "failed": failed,
        "items": items,
    }


def backup_list(app: str | None = None, runner=_default_runner, which=shutil.which) -> list[dict[str, Any]]:
    exe = find_ryu_shared_bin(which)
    if not exe:
        raise ControlError("ryu-shared.sh is not installed on this host")
    argv = [exe, "backup-list"]
    if app is not None and app != "" and app != "All":
        argv.extend(["--app", validate_backup_app(app)])
    rc, out, err = runner(argv, timeout=15.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"backup-list failed: {detail}")
    return parse_backup_list(out)


def backup_verify(
    app: str | None = None,
    snap_id: str | None = None,
    runner=_default_runner,
    which=shutil.which,
) -> dict[str, Any]:
    exe = find_ryu_shared_bin(which)
    if not exe:
        raise ControlError("ryu-shared.sh is not installed on this host")
    argv = [exe, "backup-verify"]
    if app is not None and app != "" and app != "All":
        argv.extend(["--app", validate_backup_app(app)])
    if snap_id is not None and snap_id != "":
        argv.extend(["--id", validate_backup_id(snap_id)])
    rc, out, err = runner(argv, timeout=30.0)
    combined = out if out.strip() else err
    return parse_backup_verify(combined, returncode=rc)


def backup_prune(app: str, keep: int, runner=_default_runner, which=shutil.which) -> dict[str, Any]:
    clean_app = validate_backup_app(app)
    clean_keep = validate_backup_keep(keep)
    exe = find_ryu_shared_bin(which)
    if not exe:
        raise ControlError("ryu-shared.sh is not installed on this host")
    rc, out, err = runner([exe, "backup-prune", "--app", clean_app, "--keep", str(clean_keep)], timeout=20.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"backup-prune failed: {detail}")
    kv = dict(p.split("=", 1) for p in out.strip().split() if "=" in p)
    return {
        "app": clean_app,
        "keep": clean_keep,
        "pruned": int(kv["pruned"]) if kv.get("pruned", "").isdigit() else 0,
        "kept": int(kv["kept"]) if kv.get("kept", "").isdigit() else 0,
    }


# ---------------------------------------------------------------- KPA1 posture summary (read-only)

def get_posture_summary(
    baseline_path: Path | str | None = None,
    snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute live Linux KPA1 hardening score & drift summary against saved baseline."""
    import kaeru_privacy_core as privacy

    cur = snapshot if snapshot is not None else privacy.capture_linux_posture_snapshot()
    score = int(cur.get("score") or 0)
    bpath = Path(baseline_path) if baseline_path is not None else privacy.DEFAULT_BASELINE_FILE
    if bpath.is_symlink():
        return {
            "score": score,
            "baseline_score": None,
            "has_baseline": False,
            "status": "error",
            "drift_count": 0,
            "alerts": [],
            "summary": f"Refusing symlink baseline: {bpath}",
        }
    if not bpath.exists():
        return {
            "score": score,
            "baseline_score": None,
            "has_baseline": False,
            "status": "no_baseline",
            "drift_count": 0,
            "alerts": [],
            "summary": "No baseline saved",
        }
    try:
        base = privacy.load_posture_baseline(bpath)
        diff = privacy.diff_linux_posture(base, cur)
    except Exception as exc:
        return {
            "score": score,
            "baseline_score": None,
            "has_baseline": False,
            "status": "error",
            "drift_count": 0,
            "alerts": [],
            "summary": f"Baseline error: {exc}",
        }
    raw_alerts = diff.get("alerts") if isinstance(diff, dict) else []
    alerts = [dict(a) if isinstance(a, dict) else {"kind": getattr(a, "kind", "DRIFT"), "severity": getattr(a, "severity", "MEDIUM"), "detail": getattr(a, "detail", str(a))} for a in (raw_alerts or ())]
    base_score = int(base.get("score") or 0)
    status = "drift" if alerts else "ok"
    summary = (
        f"{len(alerts)} drift alert(s) vs baseline ({base_score} -> {score})"
        if alerts
        else f"No drift vs baseline ({score}/100)"
    )
    return {
        "score": score,
        "baseline_score": base_score,
        "has_baseline": True,
        "status": status,
        "drift_count": len(alerts),
        "alerts": alerts,
        "summary": summary,
    }


# ---------------------------------------------------------------- USB Field Kit verifier

def _read_regular_nofollow(path: Path, max_bytes: int) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as fh:
        st = os.fstat(fh.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ControlError(f"Not a regular file: {path}")
        if st.st_size > max_bytes:
            raise ControlError(f"File exceeds {max_bytes} byte limit: {path}")
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ControlError(f"File exceeds {max_bytes} byte limit: {path}")
    return data


def _safe_kit_relpath(kit_root: Path, rel: str) -> Path:
    if not isinstance(rel, str) or not rel or "\x00" in rel or "\\" in rel or rel.startswith("/"):
        raise ControlError(f"Unsafe kit relative path: {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise ControlError(f"Traversal rejected in kit path: {rel!r}")
    cur = kit_root
    for part in parts:
        cur = cur / part
        if cur.is_symlink():
            raise ControlError(f"Refusing symlink inside kit: {rel}")
    resolved = cur.resolve()
    if not resolved.is_relative_to(kit_root.resolve()):
        raise ControlError(f"Kit path escaped root: {rel}")
    return cur


def _load_kit_manifest(kit_dir: Path) -> dict[str, Any]:
    if kit_dir.is_symlink() or not kit_dir.is_dir():
        raise ControlError(f"Invalid kit directory: {kit_dir}")
    manifest_path = kit_dir / "manifest.json"
    raw = _read_regular_nofollow(manifest_path, MAX_MANIFEST_BYTES)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ControlError("Malformed kit manifest.json") from exc
    if not isinstance(data, dict) or data.get("format") != FIELD_KIT_FORMAT:
        raise ControlError(f"Unsupported kit manifest format (expected {FIELD_KIT_FORMAT})")
    return data


def discover_usb_field_kits(roots: tuple[Path | str, ...] | list[Path | str] | None = None) -> list[dict[str, Any]]:
    """Scan removable mount roots for ``KaeruOS/field-kit*`` directories (symlink-safe)."""
    scan_roots = [Path(r) for r in (roots if roots is not None else DEFAULT_USB_SCAN_ROOTS)]
    found: list[dict[str, Any]] = []
    seen: set[Path] = set()

    def _check_base(base: Path) -> None:
        ko = base / "KaeruOS"
        if ko.is_symlink() or not ko.is_dir():
            return
        try:
            children = sorted(ko.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for cand in children:
            if not cand.name.startswith("field-kit"):
                continue
            if cand.is_symlink() or not cand.is_dir():
                continue
            real = cand.resolve()
            if real in seen:
                continue
            try:
                manifest = _load_kit_manifest(cand)
            except (ControlError, OSError):
                continue
            seen.add(real)
            linux = manifest.get("linux") if isinstance(manifest.get("linux"), dict) else {}
            android = manifest.get("android") if isinstance(manifest.get("android"), dict) else {}
            found.append({
                "kit_id": str(manifest.get("kit_id") or cand.name),
                "path": str(cand),
                "distro": str(linux.get("distro") or ""),
                "layout": str(linux.get("layout") or ""),
                "has_linux": bool(linux),
                "has_android": bool(android),
                "created_utc": str(manifest.get("created_utc") or ""),
            })

    for root in scan_roots:
        if root.is_symlink() or not root.is_dir():
            continue
        _check_base(root)
        try:
            lvl1 = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for p1 in lvl1:
            if p1.is_symlink() or not p1.is_dir():
                continue
            _check_base(p1)
            if p1.name == "KaeruOS":
                continue
            try:
                lvl2 = sorted(p1.iterdir(), key=lambda p: p.name)
            except OSError:
                continue
            for p2 in lvl2:
                if p2.is_symlink() or not p2.is_dir():
                    continue
                _check_base(p2)
    return found


def verify_usb_field_kit(kit_dir: Path | str) -> dict[str, Any]:
    """Verify every file listed in a ``ryu-field-kit-v1`` manifest (O_NOFOLLOW + SHA-256)."""
    root = Path(kit_dir)
    manifest = _load_kit_manifest(root)
    entries: list[dict[str, Any]] = []
    linux = manifest.get("linux")
    if isinstance(linux, dict):
        for group in ("images", "rootfs_parts"):
            arr = linux.get(group)
            if isinstance(arr, list):
                entries.extend(x for x in arr if isinstance(x, dict))
    android = manifest.get("android")
    if isinstance(android, dict):
        arr = android.get("images")
        if isinstance(arr, list):
            entries.extend(x for x in arr if isinstance(x, dict))
        ota = android.get("ota_zip")
        if isinstance(ota, dict):
            entries.append(ota)

    results: list[dict[str, str]] = []
    ok_count = 0
    failed = 0
    for ent in entries:
        rel = str(ent.get("file") or "")
        expected_sha = str(ent.get("sha256") or "").strip().lower()
        expected_bytes = ent.get("bytes")
        try:
            if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
                raise ControlError("invalid_manifest_sha256")
            if not isinstance(expected_bytes, int) or isinstance(expected_bytes, bool) or expected_bytes < 0:
                raise ControlError("invalid_manifest_bytes")
            fpath = _safe_kit_relpath(root, rel)
            fd = os.open(fpath, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
            hasher = hashlib.sha256()
            actual_bytes = 0
            with os.fdopen(fd, "rb") as fh:
                st = os.fstat(fh.fileno())
                if not stat.S_ISREG(st.st_mode):
                    raise ControlError("not_regular_file")
                while chunk := fh.read(65536):
                    hasher.update(chunk)
                    actual_bytes += len(chunk)
            if actual_bytes != expected_bytes:
                raise ControlError("size_mismatch")
            actual_sha = hasher.hexdigest()
            if not hmac.compare_digest(actual_sha, expected_sha):
                raise ControlError("sha256_mismatch")
            ok_count += 1
            results.append({"file": rel, "status": "ok", "detail": f"{actual_bytes} B"})
        except (ControlError, OSError) as exc:
            failed += 1
            results.append({"file": rel or "(missing)", "status": "fail", "detail": str(exc)})

    checked = len(results)
    status = "ok" if (checked > 0 and failed == 0) else "fail"
    return {
        "status": status,
        "kit_id": str(manifest.get("kit_id") or root.name),
        "path": str(root),
        "checked": checked,
        "ok": ok_count,
        "failed": failed,
        "items": results,
    }


# ---------------------------------------------------------------- Switch to Android

def find_switch_android_bin() -> str | None:
    return SWITCH_ANDROID if os.access(SWITCH_ANDROID, os.X_OK) else None


def trigger_switch_to_android(*, confirmed: bool, runner=_default_runner, which=shutil.which) -> dict[str, str]:
    if not confirmed:
        raise ControlError("Explicit confirmation is required before switching to Android")
    exe = find_switch_android_bin()
    if not exe:
        raise ControlError("Switch-to-Android helper is not installed on this system")
    cmd = [exe]
    if which("pkexec") and os.geteuid() != 0:
        cmd = ["pkexec", *cmd]
    # Long enough to type the password.
    rc, out, err = runner(cmd, timeout=180.0)
    if rc != 0:
        detail = (err or out or f"exit {rc}").strip().splitlines()[-1][:160]
        raise ControlError(f"Switch to Android failed: {detail}")
    return {"status": "switching", "command": exe}
