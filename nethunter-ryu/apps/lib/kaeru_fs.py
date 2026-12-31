# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Shared zero-dependency safe-I/O helpers for Linux Kaeru apps.

Centralizes symlink-safe regular-file reads, atomic 0600 writes, relative-path
validation, and best-effort mutable buffer zeroization.
"""
from __future__ import annotations

import os
from pathlib import Path
import secrets
import stat

_BIDI_CHARS = frozenset({
    "\u061c", "\u200e", "\u200f",
    "\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
    "\u2066", "\u2067", "\u2068", "\u2069",
})


class FsError(ValueError):
    """Raised when a safe-I/O check fails (symlink, non-regular, traversal, size cap)."""


def _refuse_symlink_parents(path: Path | str) -> None:
    """Reject any symlink component among existing ancestors of ``path``."""
    p = Path(path)
    cur = p.parent
    checked: set[str] = set()
    while True:
        key = str(cur)
        if key in checked:
            break
        checked.add(key)
        if cur.is_symlink():
            raise FsError(f"Refusing symlink parent directory: {cur}")
        if cur.parent == cur:
            break
        cur = cur.parent


def read_regular_bytes(path: Path | str, max_bytes: int) -> bytes:
    """Read a regular non-symlink file safely with ``O_NOFOLLOW`` and a strict byte cap.

    Refuses symlinks, directories, FIFOs, devices, sockets, and files larger than ``max_bytes``.
    """
    if not isinstance(max_bytes, int) or isinstance(max_bytes, bool) or max_bytes < 0:
        raise FsError("max_bytes must be a non-negative integer")
    p = Path(path)
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError as exc:
        raise FsError(f"Cannot safely open {p}: {exc.strerror or exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise FsError(f"Refusing non-regular file: {p}")
        if st.st_size > max_bytes:
            raise FsError(f"File exceeds {max_bytes} byte limit: {p}")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        data = fh.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise FsError(f"File exceeds {max_bytes} byte limit: {p}")
    return data


def _sync_dir(folder: Path) -> None:
    """Make a rename survive a power loss. Not every file system can sync a folder, and the file is there either way."""
    try:
        fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def atomic_write_0600(
    path: Path | str,
    data: bytes | bytearray | memoryview,
    *,
    refuse_symlink_parents: bool = True,
) -> Path:
    """Atomically write ``data`` to ``path`` with mode ``0600`` and ``O_EXCL|O_NOFOLLOW`` temp.

    Set ``refuse_symlink_parents=False`` only for paths under known symlinked system roots
    (e.g. macOS ``/var -> /private/var``).
    """
    dest = Path(path)
    if dest.is_symlink():
        raise FsError(f"Refusing symlink destination: {dest}")
    if refuse_symlink_parents:
        _refuse_symlink_parents(dest)
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if dest.parent.is_symlink():
        raise FsError(f"Refusing symlink parent directory: {dest.parent}")

    tmp = dest.parent / f".{dest.name}.{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(tmp, flags, 0o600)
    except OSError as exc:
        raise FsError(f"Cannot create temp file in {dest.parent}: {exc.strerror or exc}") from exc

    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, dest)
        _sync_dir(dest.parent)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return dest


def safe_rel_path(rel: str, *, max_len: int = 240) -> str:
    """Validate and return a safe relative POSIX path.

    Rejects NUL, leading ``/``, ``..``, backslashes, ASCII control chars, Unicode bidi
    controls, empty segments, and ``.`` segments.
    """
    if not isinstance(rel, str) or not rel:
        raise FsError("Relative path must be a non-empty string")
    if len(rel) > max_len:
        raise FsError(f"Relative path exceeds {max_len} characters")
    if "\x00" in rel or "\\" in rel or rel.startswith("/"):
        raise FsError(f"Unsafe relative path: {rel!r}")
    for ch in rel:
        code = ord(ch)
        if code < 0x20 or code == 0x7F or ch in _BIDI_CHARS:
            raise FsError(f"Control or bidi character rejected in path: {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise FsError(f"Path traversal or empty segment rejected: {rel!r}")
    return "/".join(parts)


def zeroize_bytes(buf: bytearray | memoryview | None) -> None:
    """Best-effort in-place zeroization for mutable byte buffers (no-op on ``None``)."""
    if buf is None:
        return
    if isinstance(buf, bytearray):
        for i in range(len(buf)):
            buf[i] = 0
        return
    if isinstance(buf, memoryview):
        if buf.readonly:
            raise TypeError("Cannot zeroize read-only memoryview")
        mv = buf.cast("B")
        for i in range(len(mv)):
            mv[i] = 0
        return
    raise TypeError(f"Expected bytearray, writable memoryview, or None; got {type(buf).__name__}")
