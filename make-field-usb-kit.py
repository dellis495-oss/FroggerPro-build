#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Build and verify FAT32-safe offline USB Field Kits (`ryu-field-kit-v1`).

Produces `<out>/KaeruOS/field-kit[-<label>]/` containing:
  - `manifest.json` (canonical sorted-key JSON matching Ryu Recovery `usb_install`)
  - `SHA256SUMS` (sorted `<sha256>  <relpath>` entries)
  - `linux/` (allowlisted boot images with `vbmeta` last + `ryu_linux.simg` or `.partXX`)
  - `android/` (allowlisted repair images with `recovery`/`vbmeta` last and/or OTA `.zip`)

Only writes files in a new folder under --out; it never opens a disk device.
Strictly refuses symlinks, path traversal, hard-refused critical partitions, images
that are missing from or differ from the bundle's SHA256SUMS, files too big for a FAT32
drive, and public Linux images that have no login yet (unless `--allow-unset-password`).
The finished kit is read back and verified; a kit that fails is removed.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile

FB_DIR = Path(__file__).resolve().parent
if str(FB_DIR) not in sys.path:
    sys.path.insert(0, str(FB_DIR))

FORMAT = "ryu-field-kit-v1"

LINUX_BOOT_ALLOWLIST = (
    "boot",
    "init_boot",
    "vendor_boot",
    "dtbo",
    "pvmfw",
    "vbmeta_system",
    "vbmeta_vendor",
    "vbmeta",
)
ANDROID_REPAIR_ALLOWLIST = (
    "boot",
    "init_boot",
    "vendor_boot",
    "dtbo",
    "vbmeta_system",
    "vbmeta_vendor",
    "recovery",
    "vbmeta",
)
HARD_REFUSED_PARTITIONS = frozenset((
    "persist",
    "modem",
    "fsg",
    "efs",
    "xbl",
    "abl",
    "userdata",
    "metadata",
    "super",
))

_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CHUNK_BYTES = 1024 * 1024
_FAT32_MAX_FILE = 2**32 - 1
_MAX_PARTS = 100  # the phone side only accepts .part00 to .part99
_SPARSE_MAGIC = b"\x3a\xff\x26\xed"  # 0xed26ff3a little-endian
_UNSET_PW_RE = re.compile(
    r"(?i)(password\s*[:=]\s*\(?unset\)?|login\s*password\s*[:=]\s*(none|unset|empty|<unset>)|unset\s+login\s+password)"
)


class FieldKitError(ValueError):
    """Raised on invalid input, policy violation, or verification failure."""


def _validate_relpath(rel: str) -> str:
    if not isinstance(rel, str) or not rel or rel.startswith("/") or "\\" in rel or "\x00" in rel:
        raise FieldKitError(f"unsafe relative path: {rel!r}")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise FieldKitError(f"path traversal in relative path: {rel!r}")
    return rel


def _refuse_symlinks_under(base: Path, target: Path) -> None:
    if base.is_symlink():
        raise FieldKitError(f"refusing symlink directory: {base}")
    cur = target
    while True:
        if cur.is_symlink():
            raise FieldKitError(f"refusing symlink: {cur}")
        if cur == base:
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent


def _open_regular_ro(path: Path) -> int:
    if path.is_symlink():
        raise FieldKitError(f"refusing symlink: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise FieldKitError(f"cannot open {path}: {exc}") from exc
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode):
        os.close(fd)
        raise FieldKitError(f"not a regular file: {path}")
    return fd


def _sha256_file(path: Path) -> tuple[str, int]:
    h = hashlib.sha256()
    total = 0
    fd = _open_regular_ro(path)
    try:
        with os.fdopen(fd, "rb") as f:
            while True:
                buf = f.read(_CHUNK_BYTES)
                if not buf:
                    break
                h.update(buf)
                total += len(buf)
    except Exception:
        raise
    return h.hexdigest(), total


def _drop_cache(fd: int) -> None:
    """Forget cached pages, so that reading the file back really reads the drive."""
    if hasattr(os, "posix_fadvise"):
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)


def _copy_verified(src: Path, dst: Path, want_sha: str | None = None) -> tuple[str, int]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        raise FieldKitError(f"destination already exists: {dst}")
    h = hashlib.sha256()
    total = 0
    fd_in = _open_regular_ro(src)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".kit-", dir=dst.parent)
    try:
        with os.fdopen(fd_in, "rb") as fin, os.fdopen(tmp_fd, "wb") as fout:
            while True:
                buf = fin.read(_CHUNK_BYTES)
                if not buf:
                    break
                h.update(buf)
                fout.write(buf)
                total += len(buf)
            fout.flush()
            os.fsync(fout.fileno())
            _drop_cache(fout.fileno())
        if want_sha is not None and h.hexdigest() != want_sha:
            raise FieldKitError(f"checksum mismatch: {src} is not the file its checksum was made for")
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, dst)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return h.hexdigest(), total


def _write_text_atomic(path: Path, text: str) -> None:
    if path.is_symlink():
        raise FieldKitError(f"refusing symlink destination: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".kit-", dir=path.parent)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, path)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def _check_sparse_header(path: Path) -> int:
    """Validate Android sparse header magic and return expanded byte size."""
    import struct
    fd = _open_regular_ro(path)
    try:
        with os.fdopen(fd, "rb") as f:
            hdr = f.read(28)
    except Exception:
        raise
    if len(hdr) < 28 or hdr[:4] != _SPARSE_MAGIC:
        raise FieldKitError(f"not a valid Android sparse image: {path}")
    major, _minor, file_hdr_sz, chunk_hdr_sz, blk_sz, total_blks, _total_chunks, _crc = struct.unpack("<HHHHIIII", hdr[4:28])
    if major != 1 or file_hdr_sz < 28 or chunk_hdr_sz < 12 or blk_sz == 0 or (blk_sz % 4096) != 0:
        raise FieldKitError(f"invalid sparse image geometry in {path}")
    return blk_sz * total_blks


def _split_copy(src: Path, dst_dir: Path, base_name: str, split_bytes: int, want_sha: str) -> list[dict]:
    """Copy sparse image whole or split into FAT32-safe `.part00`, `.part01`, ... chunks."""
    if split_bytes <= 0:
        raise FieldKitError("split size must be positive")
    dst_dir.mkdir(parents=True, exist_ok=True)
    fd_in = _open_regular_ro(src)
    size = os.fstat(fd_in).st_size
    if size <= 0:
        os.close(fd_in)
        raise FieldKitError(f"empty sparse image: {src}")
    if size > split_bytes * _MAX_PARTS:
        os.close(fd_in)
        raise FieldKitError(f"--split-mb is too small: {src} would need more than {_MAX_PARTS} parts")
    if size <= split_bytes:
        os.close(fd_in)
        rel = f"linux/{base_name}"
        sha, nbytes = _copy_verified(src, dst_dir / base_name, want_sha)
        return [{"bytes": nbytes, "file": rel, "sha256": sha}]

    parts: list[dict] = []
    whole = hashlib.sha256()
    idx = 0
    with os.fdopen(fd_in, "rb") as fin:
        while True:
            remaining = split_bytes
            chunk_name = f"{base_name}.part{idx:02d}"
            chunk_path = dst_dir / chunk_name
            if chunk_path.exists() or chunk_path.is_symlink():
                raise FieldKitError(f"destination already exists: {chunk_path}")
            h = hashlib.sha256()
            written = 0
            tmp_fd, tmp_name = tempfile.mkstemp(prefix=".kit-", dir=dst_dir)
            try:
                with os.fdopen(tmp_fd, "wb") as fout:
                    while remaining > 0:
                        buf = fin.read(min(_CHUNK_BYTES, remaining))
                        if not buf:
                            break
                        h.update(buf)
                        whole.update(buf)
                        fout.write(buf)
                        written += len(buf)
                        remaining -= len(buf)
                    fout.flush()
                    os.fsync(fout.fileno())
                    _drop_cache(fout.fileno())
                if written == 0:
                    os.unlink(tmp_name)
                    break
                os.chmod(tmp_name, 0o644)
                os.replace(tmp_name, chunk_path)
            except Exception:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
                raise
            parts.append({"bytes": written, "file": f"linux/{chunk_name}", "sha256": h.hexdigest()})
            idx += 1
            if remaining > 0:
                break
    if whole.hexdigest() != want_sha:
        raise FieldKitError(f"checksum mismatch: {src} is not the file its checksum was made for")
    return parts


def _parse_sha256sums(path: Path) -> dict[str, str]:
    fd = _open_regular_ro(path)
    with os.fdopen(fd, "r", encoding="utf-8") as f:
        text = f.read()
    hashes: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"([0-9a-fA-F]{64}) [ *](?:\./)?(.+)", line)
        if not m:
            raise FieldKitError(f"malformed SHA256SUMS entry in {path}: {line!r}")
        digest, name = m.group(1).lower(), _validate_relpath(m.group(2))
        if name in hashes:
            raise FieldKitError(f"duplicate checksum entry for {name}")
        hashes[name] = digest
    return hashes


def _read_label(path: Path) -> str:
    if path.is_symlink():
        raise FieldKitError(f"refusing symlink: {path}")
    if not path.is_file():
        return ""
    with os.fdopen(_open_regular_ro(path), "r", encoding="utf-8", errors="replace") as f:
        return f.read(65536)


def _has_empty_login(simg: Path) -> bool:
    """True if a public image still holds the empty login slot written by solo/login_slot.py."""
    marker = ("RYU-LOGIN-" + "SLOT-" + hashlib.sha256(b"froggerpro login slot v1").hexdigest()).encode()
    with os.fdopen(_open_regular_ro(simg), "rb") as f:
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            return data.find(marker) >= 0


def _check_linux_identity(linux_dir: Path, simg: Path, allow_unset_password: bool) -> str:
    """Name the distro and refuse a public image whose owner has not chosen a login yet."""
    public = _read_label(linux_dir / "PUBLIC.txt")
    if public and not allow_unset_password and (_UNSET_PW_RE.search(public) or _has_empty_login(simg)):
        raise FieldKitError("this public Linux image has an unset login password; run solo/set-login.sh on it "
                            "first (or pass --allow-unset-password)")
    # combined-build-only.sh writes PRODUCT.txt. Its first line names the system.
    name = (_read_label(linux_dir / "PRODUCT.txt").splitlines() or [public])[0]
    for word, distro in (("nethunter", "nethunter"), ("arch", "arch"), ("alpine", "alpine"),
                         ("debian", "debian"), ("ryukaeru linux", "debian")):
        if re.search(rf"(?i)\b{word}\b", name):
            return distro
    return "linux"


def _check_for_refused_images(src_dir: Path) -> None:
    for entry in sorted(src_dir.iterdir()):
        stem = entry.name[:-4] if entry.name.endswith(".img") else entry.stem
        if stem.lower() in HARD_REFUSED_PARTITIONS:
            raise FieldKitError(f"hard-refused partition image present in {src_dir}: {entry.name}")


def _verify_linux_source_hashes(linux_dir: Path) -> dict[str, str]:
    sums_path = linux_dir / "SHA256SUMS"
    if not sums_path.is_file():
        raise FieldKitError(f"missing {sums_path}")
    hashes = _parse_sha256sums(sums_path)
    for rel, expected in sorted(hashes.items()):
        p = linux_dir / rel
        if p.is_symlink():
            raise FieldKitError(f"refusing symlink in Linux bundle: {p}")
        if not p.is_file():
            raise FieldKitError(f"missing file listed in SHA256SUMS: {p}")
        actual, _ = _sha256_file(p)
        if actual != expected:
            raise FieldKitError(f"checksum mismatch in Linux bundle: {rel}")
    return hashes


def _collect_boot_images(src_dir: Path, allowlist: tuple[str, ...], section: str, dest_dir: Path,
                         hashes: dict[str, str] | None) -> list[dict]:
    if src_dir.is_symlink() or not src_dir.is_dir():
        raise FieldKitError(f"invalid {section} images directory: {src_dir}")
    _check_for_refused_images(src_dir)
    images: list[dict] = []
    for part in allowlist:
        cand = src_dir / f"{part}.img"
        if cand.is_symlink():
            raise FieldKitError(f"refusing symlink: {cand}")
        if not cand.is_file():
            continue
        if hashes is not None and cand.name not in hashes:
            raise FieldKitError(f"{cand} is not listed in SHA256SUMS")
        sha, nbytes = _copy_verified(cand, dest_dir / cand.name, hashes[cand.name] if hashes is not None else None)
        if nbytes <= 0:
            raise FieldKitError(f"empty partition image: {cand}")
        images.append({
            "bytes": nbytes,
            "file": f"{section}/{part}.img",
            "partition": part,
            "sha256": sha,
        })
    return images


def _validate_partition_order(images: list[dict], allowlist: tuple[str, ...], last_parts: tuple[str, ...], label: str) -> None:
    seen: set[str] = set()
    seen_last = False
    for entry in images:
        part = entry.get("partition", "")
        if part in HARD_REFUSED_PARTITIONS:
            raise FieldKitError(f"hard-refused {label} partition: {part}")
        if part not in allowlist:
            raise FieldKitError(f"disallowed {label} partition: {part}")
        if part in seen:
            raise FieldKitError(f"duplicate {label} partition: {part}")
        seen.add(part)
        if part in last_parts:
            seen_last = True
        elif seen_last:
            raise FieldKitError(f"{label} partition {part!r} must not appear after {last_parts}")


def _filesystem_of(path: Path) -> tuple[str, str]:
    """(mount point, type) of the filesystem that holds path; empty strings if unknown."""
    path = path.absolute()
    while not path.exists():
        path = path.parent
    real, best = path.resolve(), ("", "")
    try:
        lines = Path("/proc/self/mounts").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return best
    for line in lines:
        fields = line.split()
        mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), fields[1])
        if real.is_relative_to(mount) and len(mount) >= len(best[0]):
            best = (mount, fields[2])
    return best


def _check_destination(out_dir: Path, sizes: list[int], split_bytes: int) -> None:
    """Stop before the copy starts when the drive cannot hold the kit."""
    if split_bytes > _FAT32_MAX_FILE:
        raise FieldKitError("--split-mb must be 4095 or less: FAT32 cannot hold a larger file")
    fstype = _filesystem_of(out_dir)[1]
    if fstype in ("vfat", "msdos") and any(size > _FAT32_MAX_FILE for size in sizes):
        raise FieldKitError("the Android OTA zip is larger than 4 GiB and does not fit on a FAT32 drive; "
                            "format the drive as exFAT")
    where = out_dir.absolute()
    while not where.exists():
        where = where.parent
    free, need = shutil.disk_usage(where).free, sum(sizes) + 16 * 1024 * 1024
    if free < need:
        raise FieldKitError(f"not enough space in {out_dir}: need {need >> 20} MiB, {free >> 20} MiB free")


def build_kit(
    out_dir: Path,
    *,
    linux_dir: Path | None = None,
    android_ota: Path | None = None,
    android_images_dir: Path | None = None,
    label: str | None = None,
    split_mb: int = 3500,
    allow_unset_password: bool = False,
) -> Path:
    if not linux_dir and not android_ota and not android_images_dir:
        raise FieldKitError("specify at least one of --linux-dir, --android-ota, or --android-images-dir")
    if label is not None and not _LABEL_RE.fullmatch(label):
        raise FieldKitError(f"invalid label {label!r}")
    if split_mb <= 0:
        raise FieldKitError("--split-mb must be >= 1")
    split_bytes = split_mb * 1024 * 1024
    sources = [linux_dir / f"{p}.img" for p in LINUX_BOOT_ALLOWLIST] + [linux_dir / "ryu_linux.simg"] if linux_dir else []
    if android_images_dir:
        sources += [android_images_dir / f"{p}.img" for p in ANDROID_REPAIR_ALLOWLIST]
    if android_ota:
        sources.append(android_ota)
    # ryu_linux.simg is split into parts; every other file is copied whole.
    sizes = []
    for path in sources:
        size = path.stat().st_size if path.is_file() else 0
        while path.name == "ryu_linux.simg" and size > split_bytes:
            sizes.append(split_bytes)
            size -= split_bytes
        sizes.append(size)

    if out_dir.is_symlink():
        raise FieldKitError(f"refusing symlink output directory: {out_dir}")
    dirname = f"field-kit-{label}" if label else "field-kit"
    kit_dir = out_dir / "KaeruOS" / dirname
    if kit_dir.exists() or kit_dir.is_symlink():
        raise FieldKitError(f"kit directory already exists: {kit_dir}")
    _check_destination(out_dir, sizes, split_bytes)
    kit_dir.mkdir(parents=True, exist_ok=False)
    try:
        _fill_kit(kit_dir, linux_dir, android_ota, android_images_dir, label, split_bytes, allow_unset_password)
        verify_kit(kit_dir)
    except BaseException:
        shutil.rmtree(kit_dir, ignore_errors=True)  # made above, so everything in it is ours
        raise
    return kit_dir


def _fill_kit(
    kit_dir: Path,
    linux_dir: Path | None,
    android_ota: Path | None,
    android_images_dir: Path | None,
    label: str | None,
    split_bytes: int,
    allow_unset_password: bool,
) -> None:
    created_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    date_tag = datetime.now(timezone.utc).strftime("%Y%m%d")
    kit_id = f"{date_tag}-{label}" if label else f"{date_tag}-field-kit"
    manifest: dict = {
        "created_utc": created_utc,
        "format": FORMAT,
        "kit_id": kit_id,
    }
    sum_entries: list[tuple[str, str]] = []

    if linux_dir is not None:
        if linux_dir.is_symlink() or not linux_dir.is_dir():
            raise FieldKitError(f"invalid --linux-dir: {linux_dir}")
        simg = linux_dir / "ryu_linux.simg"
        if simg.is_symlink() or not simg.is_file():
            raise FieldKitError(f"missing or invalid sparse rootfs: {simg}")
        expanded_bytes = _check_sparse_header(simg)
        distro = _check_linux_identity(linux_dir, simg, allow_unset_password)
        hashes = _verify_linux_source_hashes(linux_dir)
        if simg.name not in hashes:
            raise FieldKitError(f"{simg} is not listed in SHA256SUMS")

        linux_dst = kit_dir / "linux"
        boot_imgs = _collect_boot_images(linux_dir, LINUX_BOOT_ALLOWLIST, "linux", linux_dst, hashes)
        if not {"boot", "vbmeta"} <= {item["partition"] for item in boot_imgs}:
            raise FieldKitError(f"boot.img or vbmeta.img is missing in {linux_dir}; Linux would not start")
        _validate_partition_order(boot_imgs, LINUX_BOOT_ALLOWLIST, ("vbmeta",), "linux")

        rootfs_parts = _split_copy(simg, linux_dst, "ryu_linux.simg", split_bytes, hashes[simg.name])
        manifest["linux"] = {
            "distro": distro,
            "images": boot_imgs,
            "layout": "ryu_linux",
            "rootfs_expanded_bytes": expanded_bytes,
            "rootfs_parts": rootfs_parts,
            "rootfs_sparse": True,
        }
        for item in boot_imgs:
            sum_entries.append((item["sha256"], item["file"]))
        for item in rootfs_parts:
            sum_entries.append((item["sha256"], item["file"]))

    if android_ota is not None or android_images_dir is not None:
        android_dst = kit_dir / "android"
        android_sec: dict = {}
        if android_images_dir is not None:
            # The published fastboot images come with a SHA256SUMS; a build's out folder does not.
            listed = (android_images_dir / "SHA256SUMS").is_file()
            repair_imgs = _collect_boot_images(android_images_dir, ANDROID_REPAIR_ALLOWLIST, "android", android_dst,
                                               _parse_sha256sums(android_images_dir / "SHA256SUMS") if listed else None)
            _validate_partition_order(repair_imgs, ANDROID_REPAIR_ALLOWLIST, ("recovery", "vbmeta"), "android")
            if repair_imgs:
                android_sec["images"] = repair_imgs
                for item in repair_imgs:
                    sum_entries.append((item["sha256"], item["file"]))
        if android_ota is not None:
            if android_ota.is_symlink() or not android_ota.is_file():
                raise FieldKitError(f"invalid --android-ota: {android_ota}")
            if not android_ota.name.lower().endswith(".zip"):
                raise FieldKitError("--android-ota must be a .zip file")
            # Releases come with NAME.zip.sha256. Two builds can share one file name, so do check it.
            want = None
            sidecar = android_ota.with_name(android_ota.name + ".sha256")
            if sidecar.is_file():
                want = _parse_sha256sums(sidecar).get(android_ota.name)
                if want is None:
                    raise FieldKitError(f"{sidecar} does not list {android_ota.name}")
            sha, nbytes = _copy_verified(android_ota, android_dst / "ota.zip", want)
            if nbytes <= 0:
                raise FieldKitError("empty OTA zip")
            android_sec["ota_zip"] = {"bytes": nbytes, "file": "android/ota.zip", "sha256": sha}
            sum_entries.append((sha, "android/ota.zip"))
        if not android_sec:
            raise FieldKitError("no Android repair images or OTA zip provided")
        manifest["android"] = android_sec

    manifest_text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    _write_text_atomic(kit_dir / "manifest.json", manifest_text)
    sums_text = "".join(f"{sha}  {rel}\n" for sha, rel in sorted(sum_entries, key=lambda x: x[1]))
    _write_text_atomic(kit_dir / "SHA256SUMS", sums_text)


def verify_kit(kit_dir: Path) -> dict:
    """Strictly verify a `ryu-field-kit-v1` directory against manifest.json & SHA256SUMS."""
    if kit_dir.is_symlink() or not kit_dir.is_dir():
        raise FieldKitError(f"invalid kit directory: {kit_dir}")
    man_path = kit_dir / "manifest.json"
    sums_path = kit_dir / "SHA256SUMS"
    _refuse_symlinks_under(kit_dir, man_path)
    _refuse_symlinks_under(kit_dir, sums_path)
    if not man_path.is_file() or not sums_path.is_file():
        raise FieldKitError("missing manifest.json or SHA256SUMS")

    fd = _open_regular_ro(man_path)
    with os.fdopen(fd, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    if not isinstance(manifest, dict) or manifest.get("format") != FORMAT:
        raise FieldKitError(f"unsupported manifest format: {manifest.get('format')!r}")
    if "linux" not in manifest and "android" not in manifest:
        raise FieldKitError("manifest must contain at least one of 'linux' or 'android'")

    expected: dict[str, tuple[str, int]] = {}

    def add_expected(item: dict, desc: str) -> None:
        if not isinstance(item, dict):
            raise FieldKitError(f"malformed {desc} entry")
        rel = _validate_relpath(item.get("file", ""))
        sha = item.get("sha256", "")
        nbytes = item.get("bytes")
        if not isinstance(sha, str) or not _SHA256_RE.fullmatch(sha):
            raise FieldKitError(f"invalid sha256 for {rel}")
        if not isinstance(nbytes, int) or isinstance(nbytes, bool) or nbytes <= 0:
            raise FieldKitError(f"invalid byte count for {rel}")
        if rel in expected:
            raise FieldKitError(f"duplicate file entry in manifest: {rel}")
        expected[rel] = (sha, nbytes)

    if "linux" in manifest:
        lsec = manifest["linux"]
        if not isinstance(lsec, dict) or lsec.get("layout") != "ryu_linux" or not lsec.get("rootfs_sparse"):
            raise FieldKitError("invalid linux section in manifest")
        limgs = lsec.get("images")
        if not isinstance(limgs, list) or not limgs:
            raise FieldKitError("linux section missing boot images")
        _validate_partition_order(limgs, LINUX_BOOT_ALLOWLIST, ("vbmeta",), "linux")
        for item in limgs:
            add_expected(item, "linux image")
        parts = lsec.get("rootfs_parts")
        if not isinstance(parts, list) or not parts:
            raise FieldKitError("linux section missing rootfs_parts")
        for item in parts:
            add_expected(item, "rootfs part")

    if "android" in manifest:
        asec = manifest["android"]
        if not isinstance(asec, dict):
            raise FieldKitError("invalid android section in manifest")
        aimgs = asec.get("images", [])
        if aimgs:
            if not isinstance(aimgs, list):
                raise FieldKitError("android images must be a list")
            _validate_partition_order(aimgs, ANDROID_REPAIR_ALLOWLIST, ("recovery", "vbmeta"), "android")
            for item in aimgs:
                add_expected(item, "android image")
        if "ota_zip" in asec:
            add_expected(asec["ota_zip"], "android ota_zip")
        if not aimgs and "ota_zip" not in asec:
            raise FieldKitError("android section is empty")

    sums = _parse_sha256sums(sums_path)
    if set(sums.keys()) != set(expected.keys()):
        raise FieldKitError(
            f"SHA256SUMS file set mismatch (only_sums={sorted(set(sums) - set(expected))}, "
            f"only_manifest={sorted(set(expected) - set(sums))})"
        )

    for rel, (want_sha, want_bytes) in sorted(expected.items()):
        if sums[rel] != want_sha:
            raise FieldKitError(f"manifest vs SHA256SUMS mismatch for {rel}")
        fpath = kit_dir / rel
        _refuse_symlinks_under(kit_dir, fpath)
        if not fpath.is_file():
            raise FieldKitError(f"missing file in kit: {rel}")
        got_sha, got_bytes = _sha256_file(fpath)
        if got_bytes != want_bytes:
            raise FieldKitError(f"size mismatch for {rel}: expected {want_bytes}, got {got_bytes}")
        if got_sha != want_sha:
            raise FieldKitError(f"sha256 mismatch for {rel}")

    return manifest


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--linux-dir", type=Path, help="Completed ryu_linux bundle directory")
    parser.add_argument("--android-ota", type=Path, help="Android OTA .zip file")
    parser.add_argument("--android-images-dir", type=Path, help="Directory with Android repair .img files")
    parser.add_argument("--out", type=Path, help="USB mount / output root directory")
    parser.add_argument("--label", default=None, help="Optional kit directory suffix (e.g. nethunter)")
    parser.add_argument("--split-mb", type=int, default=3500, help="FAT32 split size in MiB (default: 3500, at most 4095)")
    parser.add_argument("--allow-unset-password", action="store_true", help="Allow a public Linux image that has no login yet")
    parser.add_argument("--verify", type=Path, metavar="KIT_DIR", help="Verify an existing field-kit directory")
    args = parser.parse_args(argv)

    try:
        if args.verify is not None:
            manifest = verify_kit(args.verify)
            sections = ",".join(k for k in ("linux", "android") if k in manifest)
            print(f"OK format={manifest['format']} kit_id={manifest.get('kit_id', '')} sections={sections}")
            return 0
        if args.out is None:
            parser.error("--out is required unless --verify is given")
        mount, fstype = _filesystem_of(args.out)
        print(f"Writing to {args.out} (on {mount or 'unknown'}, {fstype or 'unknown'})", file=sys.stderr)
        if fstype not in ("vfat", "exfat"):
            print("NOTE: this is not a FAT32 or exFAT drive, so the phone cannot read it. Is the USB drive mounted?",
                  file=sys.stderr)
        if args.linux_dir is not None and not (args.linux_dir / "PUBLIC.txt").is_file():
            print("NOTE: this is your own Linux image. It holds your login hash and this phone's calibration, "
                  "so keep the drive private.", file=sys.stderr)
        kit_dir = build_kit(
            args.out,
            linux_dir=args.linux_dir,
            android_ota=args.android_ota,
            android_images_dir=args.android_images_dir,
            label=args.label,
            split_mb=args.split_mb,
            allow_unset_password=args.allow_unset_password,
        )
        print(f"KIT_READY {kit_dir}")
        return 0
    except (FieldKitError, OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
