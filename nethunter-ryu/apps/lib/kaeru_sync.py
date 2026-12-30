# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Cross-slot vault sync engine matching Contract #27.

Layout: ``ryu_shared/sync/{pass,notes}/``
Each entry carries: ``id``, ``updatedAt`` (epoch ms), ``deleted`` (bool tombstone), ``deviceId``.
Deterministic LWW merge by ``(updatedAt, deviceId)``. Always writes an encrypted pre-merge
backup (``*.pre-sync-<ts>.bak``, mode ``0600``) before overwriting the target vault file.
"""
from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
from typing import Any, Callable

DEFAULT_SYNC_ROOT = Path("/mnt/ryu-shared/sync")
VALID_KINDS = ("pass", "notes")


class SyncError(Exception):
    """Raised when sync directory/file checks fail (e.g. symlink refusal)."""


def _entry_key(entry: dict[str, Any]) -> tuple[int, str]:
    updated = int(entry.get("updatedAt") or 0)
    device = str(entry.get("deviceId") or "")
    return (updated, device)


def _normalize_entry(entry: dict[str, Any], default_device: str = "") -> dict[str, Any]:
    out = dict(entry)
    eid = str(out.get("id") or "").strip()
    if not eid:
        raise SyncError("Sync entry is missing 'id'")
    out["id"] = eid
    out["updatedAt"] = int(out.get("updatedAt") or 0)
    out["deleted"] = bool(out.get("deleted", False))
    out["deviceId"] = str(out.get("deviceId") or default_device)
    return out


def merge_entries(
    local_entries: list[dict[str, Any]],
    remote_entries: list[dict[str, Any]],
    default_device: str = "linux",
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Deterministically merge local and remote entry dicts by ``(updatedAt, deviceId)``.

    Tombstones (``deleted=True``) participate identically in the LWW comparison so deletions
    propagate across Android and Linux without resurrecting deleted entries.
    Returns ``(merged_entries, stats)``.
    """
    merged: dict[str, dict[str, Any]] = {}
    stats = {"kept_local": 0, "took_remote": 0, "added_remote": 0, "tombstones": 0}

    for raw in local_entries:
        item = _normalize_entry(raw, default_device)
        eid = item["id"]
        if eid not in merged or _entry_key(item) > _entry_key(merged[eid]):
            merged[eid] = item

    for raw in remote_entries:
        item = _normalize_entry(raw, default_device)
        eid = item["id"]
        if eid not in merged:
            merged[eid] = item
            stats["added_remote"] += 1
        elif _entry_key(item) > _entry_key(merged[eid]):
            merged[eid] = item
            stats["took_remote"] += 1
        else:
            stats["kept_local"] += 1

    out = list(merged.values())
    out.sort(key=lambda e: (e["updatedAt"], e["deviceId"], e["id"]), reverse=True)
    stats["tombstones"] = sum(1 for e in out if e["deleted"])
    return out, stats


def refuse_symlink(path: Path) -> None:
    if path.is_symlink():
        raise SyncError(f"Refusing symlink path: {path}")


def write_encrypted_backup(vault_path: Path, timestamp: int | None = None) -> Path | None:
    """Copy existing encrypted vault bytes to ``<name>.pre-sync-<ts>.bak`` (mode ``0600``).

    Returns the backup path, or ``None`` if ``vault_path`` does not yet exist.
    """
    refuse_symlink(vault_path)
    if not vault_path.exists():
        return None
    if not vault_path.is_file():
        raise SyncError(f"Vault path is not a regular file: {vault_path}")
    ts = int(time.time() if timestamp is None else timestamp)
    data = vault_path.read_bytes()
    backup_path = vault_path.with_name(f"{vault_path.name}.pre-sync-{ts}.bak")
    if backup_path.exists() or backup_path.is_symlink():
        backup_path = vault_path.with_name(f"{vault_path.name}.pre-sync-{ts}-{time.time_ns() % 100000}.bak")
    refuse_symlink(backup_path)
    fd, tmp_name = tempfile.mkstemp(dir=vault_path.parent, prefix=f".{backup_path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, backup_path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return backup_path


def sync_dir_for(kind: str, sync_root: Path = DEFAULT_SYNC_ROOT) -> Path:
    if kind not in VALID_KINDS:
        raise SyncError(f"Unsupported sync kind: {kind}")
    refuse_symlink(sync_root)
    target = sync_root / kind
    refuse_symlink(target)
    return target


def sync_vault_file(
    local_path: Path,
    remote_path: Path,
    passphrase: str,
    *,
    kind: str,
    load_fn: Callable[[Path, str], Any],
    save_fn: Callable[[Path, Any, str], Any],
    entries_attr: str,
    entry_cls: Any,
    remote_passphrase: str | None = None,
    device_id: str = "linux",
    timestamp: int | None = None,
) -> dict[str, Any]:
    """Merge an encrypted local vault with a remote synced vault, writing a ``0600`` backup first."""
    if kind not in VALID_KINDS:
        raise SyncError(f"Unsupported sync kind: {kind}")
    refuse_symlink(local_path)
    refuse_symlink(remote_path)
    if not local_path.is_file():
        raise SyncError(f"Local vault not found: {local_path}")
    if not remote_path.is_file():
        raise SyncError(f"Remote vault not found: {remote_path}")

    local_vault = load_fn(local_path, passphrase)
    remote_vault = load_fn(remote_path, remote_passphrase if remote_passphrase is not None else passphrase)

    local_dicts = [e.to_dict() for e in getattr(local_vault, entries_attr)]
    remote_dicts = [e.to_dict() for e in getattr(remote_vault, entries_attr)]
    merged_dicts, stats = merge_entries(local_dicts, remote_dicts, default_device=device_id)

    backup_path = write_encrypted_backup(local_path, timestamp=timestamp)
    setattr(local_vault, entries_attr, [entry_cls.from_dict(d) for d in merged_dicts])
    save_fn(local_path, local_vault, passphrase)
    return {
        "backup_path": backup_path,
        "merged_count": len(merged_dicts),
        "active_count": sum(1 for d in merged_dicts if not d["deleted"]),
        "stats": stats,
    }


def sync_pass_vault(
    local_path: Path | str,
    remote_path: Path | str,
    passphrase: str,
    *,
    remote_passphrase: str | None = None,
    device_id: str = "linux",
    iterations: int | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    import kaeru_pass_core as pass_core

    def _save(p, v, pw):
        if iterations is not None:
            return pass_core.save_vault_file(p, v, pw, iterations=iterations)
        return pass_core.save_vault_file(p, v, pw)

    return sync_vault_file(
        Path(local_path),
        Path(remote_path),
        passphrase,
        kind="pass",
        load_fn=pass_core.load_vault_file,
        save_fn=_save,
        entries_attr="entries",
        entry_cls=pass_core.PassEntry,
        remote_passphrase=remote_passphrase,
        device_id=device_id,
        timestamp=timestamp,
    )


def sync_notes_vault(
    local_path: Path | str,
    remote_path: Path | str,
    passphrase: str,
    *,
    remote_passphrase: str | None = None,
    device_id: str = "linux",
    iterations: int | None = None,
    timestamp: int | None = None,
) -> dict[str, Any]:
    import kaeru_notes_core as notes_core

    def _save(p, v, pw):
        if iterations is not None:
            return notes_core.save_notes_file(p, v, pw, iterations=iterations)
        return notes_core.save_notes_file(p, v, pw)

    return sync_vault_file(
        Path(local_path),
        Path(remote_path),
        passphrase,
        kind="notes",
        load_fn=notes_core.load_notes_file,
        save_fn=_save,
        entries_attr="notes",
        entry_cls=notes_core.NoteEntry,
        remote_passphrase=remote_passphrase,
        device_id=device_id,
        timestamp=timestamp,
    )
