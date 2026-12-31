# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""KaeruFiles for Linux: file, crypto and metadata operations. No GTK in here.

Ported from apps/KaeruFiles (CryptoOps.kt, FileOps.kt, FileForensics.kt). The .kaeru format is
byte-compatible with Android, so files move between the two slots.
"""
import collections
import configparser
import datetime
import hashlib
import heapq
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import struct
import tarfile
import urllib.parse
import zipfile
import zlib

import kaeru_fs as kfs

MIN_PASSPHRASE = 8
PBKDF2_ITERS = 600_000
MAX_ITERS = 10_000_000
CHUNK = 64 * 1024
MAX_EXTRACT = 8 * 2**30
MAX_ENTRIES = 100_000
MAGIC = b"KAERUENC"


class Cancelled(Exception):
    pass


class FilesError(Exception):
    """A failure whose text is meant for the person using the app."""


def _nothing(_done=0, _total=0):
    """Default progress callback. A callback may raise Cancelled to stop the work."""


# ---------------------------------------------------------------- names and listing

GROUPS = {
    "All": None,
    "Folders": set(),
    "Images": set("jpg jpeg webp png gif avif heic bmp svg".split()),
    "Documents": set("txt md pdf doc docx odt csv xls xlsx ppt pptx".split()),
    "Audio & video": set("mp3 m4a ogg flac wav opus mp4 mkv mov webm".split()),
    "Archives": set("zip tar gz tgz xz bz2 rar 7z zst".split()),
    "Packages": set("deb apk apks xapk flatpakref".split()),
}

Entry = collections.namedtuple("Entry", "path name is_dir is_link size mtime")


def extension(name):
    return name.lower().rpartition(".")[2] if "." in name.lstrip(".") else ""


def valid_name(name):
    return (bool(name.strip()) and name not in (".", "..") and "/" not in name
            and "\0" not in name and "\n" not in name and len(os.fsencode(name)) <= 255)


def check_name(name):
    if not valid_name(name):
        raise FilesError("That name can't be used")


def unique(path):
    """path, or "base (n).ext" next to it, whichever does not exist yet."""
    path = Path(path)
    if not os.path.lexists(path):
        return path
    suffix = ".tar.gz" if path.name.lower().endswith(".tar.gz") else path.suffix
    base = path.name[:len(path.name) - len(suffix)] if suffix else path.name
    n = 1
    while True:
        candidate = path.with_name(f"{base} ({n}){suffix}")
        if not os.path.lexists(candidate):
            return candidate
        n += 1


def size_text(count):
    if count < 1024:
        return f"{count} B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        count /= 1024
        if count < 1024 or unit == "TiB":
            return f"{count:.1f} {unit}"


def _entry(item):
    try:
        info = item.stat()
    except OSError:  # dangling link or a file that is already gone
        try:
            info = item.stat(follow_symlinks=False)
        except OSError:
            return None
    return Entry(item.path, item.name, stat.S_ISDIR(info.st_mode), item.is_symlink(),
                 info.st_size, info.st_mtime)


def _printable(name):
    """Undecodable bytes in a name reach us as surrogates, which GTK refuses to draw."""
    return name.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


display_name = _printable


def list_dir(folder, hidden=False, sort="Name", descending=False, group="All"):
    with os.scandir(folder) as items:
        rows = [row for row in map(_entry, items) if row]
    if not hidden:
        rows = [row for row in rows if not row.name.startswith(".")]
    if group == "Folders":
        rows = [row for row in rows if row.is_dir]
    elif GROUPS.get(group):
        rows = [row for row in rows if not row.is_dir and extension(row.name) in GROUPS[group]]
    keys = {"Name": lambda r: _natural(r.name), "Size": lambda r: r.size, "Date": lambda r: r.mtime}
    rows.sort(key=lambda r: _natural(r.name))
    rows.sort(key=keys[sort], reverse=descending)
    rows.sort(key=lambda r: not r.is_dir)
    return rows


def _natural(name):
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part)
            for part in re.split(r"(\d+)", name.casefold()) if part]


def search(root, query, hidden=False, contents=False, limit=500, tick=_nothing):
    """Yield entries whose name (or text, up to 1 MiB) contains query. Never follows links."""
    needle = query.casefold()
    found = 0
    for folder, dirs, files in os.walk(root):
        tick()
        if not hidden:
            dirs[:] = [d for d in dirs if not d.startswith(".")]
        dirs.sort()
        for name in sorted(dirs) + sorted(files):
            if not hidden and name.startswith("."):
                continue
            path = os.path.join(folder, name)
            hit = needle in name.casefold()
            if not hit and contents and name in files:
                tick()
                hit = _text_contains(path, needle)
            if hit:
                try:
                    info = os.lstat(path)
                except OSError:
                    continue
                yield Entry(path, name, name in dirs, stat.S_ISLNK(info.st_mode), info.st_size, info.st_mtime)
                found += 1
                if found >= limit:
                    return


def everything(root, tick=_nothing, limit=MAX_ENTRIES):
    """Every visible regular file under root. Never follows links, and stays on root's drive."""
    drive, seen = _device(root), 0
    for folder, dirs, files in os.walk(root):
        tick()
        dirs[:] = [d for d in dirs if not d.startswith(".") and _device(os.path.join(folder, d)) == drive]
        for name in files:
            if name.startswith("."):
                continue
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                yield Entry(path, name, False, False, info.st_size, info.st_mtime)
                seen += 1
                if seen >= limit:
                    return


def of_kind(root, group, tick=_nothing, limit=1000):
    """The newest files of one group, wherever they are under root."""
    wanted = GROUPS[group]
    return heapq.nlargest(limit, (e for e in everything(root, tick) if extension(e.name) in wanted),
                          key=lambda e: e.mtime)


def overview(root, tick=_nothing, recent=10):
    """How many files each group has, and the newest files."""
    kinds = {ext: name for name, group in GROUPS.items() if group for ext in group}
    counts, newest = dict.fromkeys(GROUPS, 0), []
    for entry in everything(root, tick):
        kind = kinds.get(extension(entry.name))
        if kind:
            counts[kind] += 1
        if kind or extension(entry.name) == "kaeru":
            newest.append((entry.mtime, entry.path, entry))
            if len(newest) > 4000:
                newest = heapq.nlargest(recent, newest)
    return counts, [entry for _, _, entry in heapq.nlargest(recent, newest)]


def _text_contains(path, needle):
    try:
        with open_regular(path) as handle:
            data = handle.read(2**20)
    except (OSError, FilesError):
        return False
    return b"\0" not in data[:4096] and needle in data.decode("utf-8", "replace").casefold()


# ---------------------------------------------------------------- basic operations

def open_regular(path):
    """Open for reading, refusing devices and FIFOs that could block forever."""
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise FilesError("That isn't a regular file")
    return os.fdopen(fd, "rb")


def _fsync(handle):
    handle.flush()
    os.fsync(handle.fileno())


def _temporary(folder):
    path = Path(folder) / f".kaeru-{secrets.token_hex(8)}.tmp"
    return path, os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600), "w+b")


def _publish(tmp, wanted):
    """Move tmp to wanted, or to a free variant. link() fails on an existing name, rename() would not."""
    while True:
        target = unique(wanted)
        try:
            os.link(tmp, target)
        except FileExistsError:
            continue
        except OSError:  # vfat and exfat cards have no hard links
            os.rename(tmp, target)
            return target
        os.unlink(tmp)
        return target


def make_folder(parent, name):
    check_name(name)
    path = Path(parent) / name
    try:
        path.mkdir()
    except FileExistsError:
        raise FilesError(f"{name} already exists") from None
    return path


def make_file(parent, name):
    check_name(name)
    path = Path(parent) / name
    try:
        path.touch(exist_ok=False)
    except FileExistsError:
        raise FilesError(f"{name} already exists") from None
    return path


def rename(path, name):
    check_name(name)
    path = Path(path)
    target = path.with_name(name)
    if target == path:
        return path
    if os.path.lexists(target) and not (name.casefold() == path.name.casefold() and os.path.samefile(path, target)):
        raise FilesError(f"{name} already exists")
    os.rename(path, target)
    return target


def tree_size(paths, tick=_nothing):
    total = 0
    for top in paths:
        if os.path.isdir(top) and not os.path.islink(top):
            for folder, _, files in os.walk(top):
                tick()
                for name in files:
                    try:
                        total += os.lstat(os.path.join(folder, name)).st_size
                    except OSError:
                        pass
        else:
            total += os.lstat(top).st_size
    return total


def transfer(paths, folder, move=False, progress=_nothing):
    """Copy or move paths into folder. Never overwrites. Returns the new paths."""
    folder = Path(folder)
    real = os.path.realpath(folder)
    for source in paths:
        if os.path.isdir(source) and not os.path.islink(source):
            inside = os.path.realpath(source)
            if real == inside or real.startswith(inside.rstrip("/") + "/"):
                raise FilesError(f"Can't put {_printable(Path(source).name)} inside itself")
    total = tree_size(paths, lambda: progress(0, 0))
    done = 0
    made = []

    def add(count):
        nonlocal done
        done += count
        progress(done, total)

    for source in map(Path, paths):
        if move and source.parent.resolve() == Path(real):
            made.append(source)
            continue
        target = unique(folder / source.name)
        if move:
            try:
                os.rename(source, target)
                made.append(target)
                continue
            except OSError as exc:
                if exc.errno != 18:  # EXDEV: another drive, copy then delete
                    raise
        try:
            _copy(source, target, add)
        except BaseException:
            _remove(target)
            raise
        if move:
            _remove(source)
        made.append(target)
    return made


# ---------------------------------------------------------------- the other system (dual boot)

SHARED = Path("/mnt/ryu-shared")             # encrypted, opened by ryu-shared on Linux and RyuHeart on Android
ANDROID_SWITCH = Path("/usr/libexec/froggerpro-switch-android")   # solo images don't have it


def has_android():
    return ANDROID_SWITCH.exists()


def shared_open():
    return os.path.ismount(SHARED)


def from_android():
    """The folder with files Android sent, or None while the vault is locked."""
    folder = SHARED / "inbox/linux"
    return folder if shared_open() and folder.is_dir() else None


def send_to_android(paths, progress=_nothing):
    """Copy files into the vault's inbox for Android. Nothing is written while the vault is locked."""
    if not shared_open():
        raise FilesError("Open the shared vault first")
    folder = SHARED / "inbox/android"
    if not folder.is_dir():
        raise FilesError("Lock the shared vault and open it again first")
    for path in paths:
        name = Path(path).name
        if os.path.islink(path) or not os.path.isfile(path):
            raise FilesError(f"Only files can be sent. Compress {_printable(name)} first")
        # Android lists plain names only, so these would arrive but never show up there.
        if name.startswith(".") or "\n" in name:
            raise FilesError(f"Rename {_printable(name)} first. Android can't show that name")
    size, free = tree_size(paths), shutil.disk_usage(folder).free
    if size > free:
        raise FilesError(f"The shared vault has only {size_text(free)} free")
    return transfer(paths, folder, progress=progress)


def _copy(source, target, add):
    info = os.lstat(source)
    if stat.S_ISLNK(info.st_mode):
        os.symlink(os.readlink(source), target)
        return
    if stat.S_ISDIR(info.st_mode):
        os.mkdir(target, 0o700)
        for name in os.listdir(source):
            _copy(source / name, target / name, add)
    elif stat.S_ISREG(info.st_mode):
        with open_regular(source) as reader, open(target, "xb") as writer:
            while block := reader.read(2**20):
                writer.write(block)
                add(len(block))
            _fsync(writer)
    else:
        raise FilesError(f"{_printable(source.name)} is a device or socket and can't be copied")
    try:
        shutil.copystat(source, target, follow_symlinks=False)
    except OSError:  # vfat can't hold every mode or attribute
        pass


def _remove(path):
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    elif os.path.lexists(path):
        os.unlink(path)


def protected(path):
    """The filesystem root, the home folder and everything above it."""
    real, home = os.path.realpath(path), os.path.realpath(Path.home())
    return real == "/" or home == real or home.startswith(real + "/")


def delete(paths, tick=_nothing):
    if any(protected(path) and not os.path.islink(path) for path in paths):
        raise FilesError("That folder is protected")
    for path in paths:
        tick()
        _remove(path)


# ---------------------------------------------------------------- trash (freedesktop.org, home only)

def trash_dir():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "Trash"


def list_trash():
    """[(info file, original path, deletion date)] for the home trash, newest first."""
    rows = []
    for info in (trash_dir() / "info").glob("*.trashinfo"):
        parser = configparser.RawConfigParser()
        try:
            parser.read(info, encoding="utf-8")
            original = urllib.parse.unquote(parser["Trash Info"]["Path"], errors="surrogateescape")
            when = parser["Trash Info"].get("DeletionDate", "")
        except (configparser.Error, KeyError, OSError, UnicodeDecodeError):
            continue
        if original.startswith("/") and os.path.lexists(_trashed(info)):
            rows.append((info, original, when))
    return sorted(rows, key=lambda row: row[2], reverse=True)


def _trashed(info):
    return trash_dir() / "files" / info.name[:-len(".trashinfo")]


def restore(info, original):
    target = unique(original)
    target.parent.mkdir(parents=True, exist_ok=True)
    os.rename(_trashed(info), target)
    info.unlink()
    return target


def erase_trashed(info):
    _remove(_trashed(info))
    info.unlink()


# ---------------------------------------------------------------- archives

def is_archive(name):
    return name.lower().endswith((".zip", ".jar", ".apk", ".tar", ".tar.gz", ".tgz", ".tar.xz", ".txz", ".tar.bz2"))


def compress(paths, folder, name, progress=_nothing):
    """Pack paths as name (.zip or .tar.gz). Links are stored as links in tar, skipped in zip."""
    check_name(name)
    total = tree_size(paths)
    done = 0
    tmp, handle = _temporary(folder)
    try:
        with handle:
            if name.endswith(".zip"):
                with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False) as pack:
                    for path, inner in _members(paths):
                        progress(done, total)
                        if os.path.isdir(path):
                            pack.write(path, inner + "/")
                        else:
                            pack.write(path, inner)
                            done += os.lstat(path).st_size
            else:
                def note(member):
                    nonlocal done
                    done += member.size
                    progress(done, total)
                    member.uid = member.gid = 0
                    member.uname = member.gname = ""
                    return member if member.isfile() or member.isdir() or member.issym() or member.islnk() else None
                with tarfile.open(fileobj=handle, mode="w:gz") as pack:
                    for path in paths:
                        pack.add(path, os.path.basename(path), filter=note)
            _fsync(handle)
        return _publish(tmp, Path(folder) / name)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _members(paths):
    for top in map(str, paths):
        base = os.path.dirname(top)
        if os.path.islink(top):
            continue
        yield top, os.path.basename(top)
        if os.path.isdir(top):
            for folder, dirs, files in os.walk(top):
                for name in dirs + files:
                    path = os.path.join(folder, name)
                    mode = os.lstat(path).st_mode
                    if stat.S_ISREG(mode) or stat.S_ISDIR(mode):
                        yield path, os.path.relpath(path, base)


def extract(archive, progress=_nothing):
    """Unpack next to the archive into a new folder. Refuses paths that would escape it."""
    archive = Path(archive)
    name = re.sub(r"\.(tar\.(gz|xz|bz2)|tgz|txz|tar|zip|jar|apk)$", "", archive.name, flags=re.I) or "extracted"
    out = unique(archive.with_name(name))
    out.mkdir()
    done = 0

    def pour(reader, target):
        nonlocal done
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as writer:
            while block := reader.read(2**18):
                done += len(block)
                if done > MAX_EXTRACT:
                    raise FilesError("Stopped: the archive unpacks to more than 8 GiB")
                writer.write(block)
                progress(done, 0)

    def place(inner):
        parts = [part for part in inner.replace("\\", "/").split("/") if part not in ("", ".")]
        if ".." in parts or "\0" in inner:
            raise FilesError("Stopped: the archive tries to write outside its folder")
        return out.joinpath(*parts)

    try:
        if zipfile.is_zipfile(archive) and not archive.name.lower().endswith((".tar", "gz", "xz", "bz2")):
            with zipfile.ZipFile(archive) as pack:
                rows = pack.infolist()
                if len(rows) > MAX_ENTRIES:
                    raise FilesError("Stopped: the archive holds too many files")
                for row in rows:
                    target = place(row.filename)
                    if target == out:
                        continue
                    if row.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif not stat.S_ISLNK(row.external_attr >> 16):
                        if row.flag_bits & 1:
                            raise FilesError("This ZIP needs a password, which isn't supported")
                        with pack.open(row) as reader:
                            pour(reader, target)
        else:
            # Links and devices are skipped, so nothing can redirect a later write.
            with tarfile.open(archive) as pack:
                for index, row in enumerate(pack):
                    if index >= MAX_ENTRIES:
                        raise FilesError("Stopped: the archive holds too many files")
                    target = place(row.name)
                    if target == out:
                        continue
                    if row.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                    elif row.isfile():
                        pour(pack.extractfile(row), target)
                        if row.mode & 0o100:
                            target.chmod(0o755)
        return out
    except (tarfile.TarError, zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, FileExistsError) as exc:
        shutil.rmtree(out, ignore_errors=True)
        raise FilesError("The archive is damaged or uses an unsupported format") from exc
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise


# ---------------------------------------------------------------- .kaeru encryption

def _aes():
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise FilesError("Encryption needs the python3-cryptography package") from None
    return AESGCM


def _key(passphrase, salt, iterations):
    # Java's PBEKeySpec hashes the UTF-8 form, so the same passphrase works on Android.
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations, 32)


def _read_full(reader, size):
    data = b""
    while len(data) < size:
        part = reader.read(size - len(data))
        if not part:
            break
        data += part
    return data


def encrypt_stream(reader, writer, passphrase, iterations=PBKDF2_ITERS, progress=_nothing, total=0):
    """KAERUENC3: AES-256-GCM in 64 KiB chunks, nonce = prefix | index | last flag, header as AAD."""
    salt, prefix = secrets.token_bytes(16), secrets.token_bytes(7)
    header = MAGIC + b"3" + struct.pack(">II", iterations, CHUNK) + salt + prefix
    cipher = _aes()(_key(passphrase, salt, iterations))
    writer.write(header)
    current = _read_full(reader, CHUNK)
    index = done = 0
    while True:
        following = _read_full(reader, CHUNK) if len(current) == CHUNK else b""
        last = not following
        writer.write(cipher.encrypt(prefix + struct.pack(">IB", index, last), current, header))
        done += len(current)
        progress(done, total)
        if last:
            return
        index += 1
        current = following


def decrypt_stream(reader, writer, passphrase, progress=_nothing, total=0):
    """Reads KAERUENC1, 2 and 3. Raises FilesError on a wrong passphrase, tampering or truncation."""
    from cryptography.exceptions import InvalidTag
    aes = _aes()
    wrong = FilesError("Wrong passphrase, or the file is damaged")
    magic = _read_full(reader, 9)
    if magic[:8] != MAGIC or magic[8:] not in (b"1", b"2", b"3"):
        raise FilesError("This isn't a KaeruFiles encrypted file")
    version = magic[8] - 48
    rest = _read_full(reader, {1: 28, 2: 32, 3: 31}[version])
    if len(rest) != {1: 28, 2: 32, 3: 31}[version]:
        raise FilesError("The encrypted file is cut short")
    header = magic + rest
    iterations = 120_000 if version == 1 else struct.unpack(">I", rest[:4])[0]
    size = struct.unpack(">I", rest[4:8])[0] if version == 3 else 1
    if not 1 <= iterations <= MAX_ITERS or not 1 <= size <= 16 << 20:
        raise FilesError("The encrypted file has an invalid header")
    if version < 3:
        salt, nonce = rest[-28:-12], rest[-12:]
        body = reader.read(2**30 + 1)
        if len(body) > 2**30:
            raise FilesError("This older .kaeru format is limited to 1 GiB here")
        try:
            writer.write(aes(_key(passphrase, salt, iterations)).decrypt(nonce, body, header if version == 2 else None))
        except InvalidTag:
            raise wrong from None
        return
    salt, prefix = rest[8:24], rest[24:]
    cipher = aes(_key(passphrase, salt, iterations))
    block = size + 16
    current = _read_full(reader, block)
    index = done = 0
    while True:
        following = _read_full(reader, block) if len(current) == block else b""
        last = not following
        try:
            writer.write(cipher.decrypt(prefix + struct.pack(">IB", index, last), current, header))
        except (InvalidTag, ValueError):
            raise wrong from None
        done += len(current)
        progress(done, total)
        if last:
            return
        index += 1
        current = following


class _Digest(io.RawIOBase):
    def __init__(self):
        self.sha = hashlib.sha256()

    def write(self, data):
        self.sha.update(data)
        return len(data)


class _Tee:
    def __init__(self, reader):
        self.reader, self.sha = reader, hashlib.sha256()

    def read(self, size):
        data = self.reader.read(size)
        self.sha.update(data)
        return data


def encrypt_file(path, passphrase, shred_original=False, progress=_nothing):
    """Write path.kaeru, decrypt it once to prove it opens, and only then touch the original."""
    path = Path(path)
    if len(passphrase) < MIN_PASSPHRASE:
        raise FilesError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters")
    tmp, handle = _temporary(path.parent)
    try:
        with handle, open_regular(path) as raw:
            before = os.fstat(raw.fileno())
            total = before.st_size * 2
            tee = _Tee(raw)
            encrypt_stream(tee, handle, passphrase, progress=progress, total=total)
            _fsync(handle)
            handle.seek(0)
            check = _Digest()
            decrypt_stream(handle, check, passphrase, lambda n, t: progress(before.st_size + n, total))
            if check.sha.digest() != tee.sha.digest():
                raise FilesError("The encrypted copy did not verify. The original is untouched")
            after = os.stat(path)
            changed = (before.st_ino, before.st_size, before.st_mtime_ns) != (after.st_ino, after.st_size, after.st_mtime_ns)
        target = _publish(tmp, path.with_name(path.name + ".kaeru"))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if shred_original:
        if changed:
            raise FilesError(f"{_printable(path.name)} changed while it was being encrypted, so it was kept")
        shred(path)
    return target


def encrypt_folder(folder, passphrase, progress=_nothing):
    """folder.tar.gz.kaeru. The plain archive never gets a visible name and is overwritten afterwards."""
    folder = Path(folder)
    if len(passphrase) < MIN_PASSPHRASE:
        raise FilesError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters")
    plain = compress([str(folder)], folder.parent, f".kaeru-{secrets.token_hex(8)}.tar.gz", progress)
    sealed = None
    try:
        sealed = encrypt_file(plain, passphrase, progress=progress)
        return _publish(sealed, folder.with_name(folder.name + ".tar.gz.kaeru"))
    except BaseException:
        if sealed:
            sealed.unlink(missing_ok=True)
        raise
    finally:
        shred(plain)


def decrypt_file(path, passphrase, progress=_nothing):
    path = Path(path)
    name = path.name[:-6] if path.name.lower().endswith(".kaeru") and len(path.name) > 6 else path.name + ".dec"
    tmp, handle = _temporary(path.parent)
    try:
        with handle, open_regular(path) as reader:
            decrypt_stream(reader, handle, passphrase, progress, os.fstat(reader.fileno()).st_size)
            _fsync(handle)
        return _publish(tmp, path.with_name(name))
    except BaseException:
        if tmp.exists():
            shred(tmp)
        raise


# ---------------------------------------------------------------- secure delete

POLICIES = {"Random (1 pass)": (None,), "Random, then zeros (2 passes)": (None, b"\0"),
            "Zeros, ones, random (3 passes)": (b"\0", b"\xff", None)}


def shred(path, passes=(None, b"\0"), progress=_nothing):
    """Overwrite, sync, rename to a random name and unlink. Best effort on flash storage."""
    path = Path(path)
    fd = os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "wb", buffering=0) as handle:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise FilesError("Only regular files can be securely deleted")
        if info.st_nlink > 1:
            raise FilesError("This file has another name elsewhere (a hard link). Delete it normally instead")
        for number, fill in enumerate(passes):
            handle.seek(0)
            left = info.st_size
            while left:
                size = min(left, 2**20)
                view = memoryview(secrets.token_bytes(size) if fill is None else fill * size)
                while view:
                    view = view[handle.write(view):]
                left -= size
                progress(info.st_size * (number + 1) - left, info.st_size * len(passes))
            os.fsync(fd)
    hidden = path.with_name(f".kaeru-{secrets.token_hex(12)}")
    os.rename(path, hidden)
    os.unlink(hidden)


# ---------------------------------------------------------------- inspect

SIGNATURES = (
    (b"KAERUENC", 0, "Kaeru encrypted file", "kaeru"),
    (b"LUKS\xba\xbe", 0, "LUKS encrypted volume", "luks img vault bin raw"),
    (b"\x7fELF", 0, "ELF program or library", "elf so bin out o axf ko"),
    (b"dex\n", 0, "Android DEX code", "dex"),
    (b"%PDF-", 0, "PDF document", "pdf"),
    (b"\x89PNG\r\n\x1a\n", 0, "PNG image", "png"),
    (b"\xff\xd8\xff", 0, "JPEG image", "jpg jpeg jpe jfif"),
    (b"GIF87a", 0, "GIF image", "gif"), (b"GIF89a", 0, "GIF image", "gif"),
    (b"WEBP", 8, "WebP image", "webp"), (b"WAVE", 8, "WAV audio", "wav wave"),
    (b"AVI ", 8, "AVI video", "avi"),
    (b"ftyp", 4, "MP4, MOV or HEIC media", "mp4 m4a m4v mov 3gp 3g2 heic heif avif"),
    (b"OggS", 0, "Ogg or Opus media", "ogg oga ogv opus"), (b"fLaC", 0, "FLAC audio", "flac"),
    (b"ID3", 0, "MP3 audio", "mp3"), (b"\xff\xfb", 0, "MP3 audio", "mp3"),
    (b"\x1aE\xdf\xa3", 0, "Matroska or WebM video", "mkv webm mka"),
    (b"SQLite format 3\0", 0, "SQLite database", "db sqlite sqlite3 db3 s3db"),
    (b"!<arch>\ndebian", 0, "Debian package", "deb udeb"),
    (b"PK\x03\x04", 0, "ZIP, APK or Office file",
     "zip apk jar aar docx xlsx pptx odt ods odp epub xapk apks whl"),
    (b"\x1f\x8b", 0, "Gzip data", "gz tgz gzip"), (b"7z\xbc\xaf\x27\x1c", 0, "7-Zip archive", "7z"),
    (b"\xfd7zXZ\0", 0, "XZ data", "xz txz"), (b"\x28\xb5\x2f\xfd", 0, "Zstandard data", "zst"),
    (b"ustar", 257, "TAR archive", "tar"), (b"-----BEGIN PGP ", 0, "OpenPGP message or key", "pgp gpg asc sig"),
)
Kind = collections.namedtuple("Kind", "label mismatch")


def detect(head, name=""):
    """What the bytes say the file is, and whether its extension claims something else."""
    ext = extension(name)
    if not head:
        return Kind("Empty file", False)
    for magic, offset, label, expected in SIGNATURES:
        if head[offset:offset + len(magic)] == magic and (offset != 8 or head[:4] == b"RIFF"):
            return Kind(label, bool(ext) and ext not in expected.split())
    sample = head[:512]
    readable = sum(c in b"\t\n\r" or 0x20 <= c <= 0x7e or c >= 0xc2 for c in sample)
    if 0 not in sample and readable * 100 >= len(sample) * 85:
        binary = {e for _, _, _, names in SIGNATURES for e in names.split()} - {"asc", "sig", "out", "bin", "raw"}
        return Kind("Text", ext in binary)
    return Kind("Unknown binary data", False)


def entropy(data):
    if not data:
        return 0.0
    return max(0.0, -sum(n / len(data) * math.log2(n / len(data)) for n in collections.Counter(data).values()))


def entropy_label(bits):
    for limit, label in ((4.8, "plain text or sparse data"), (6.5, "structured data"),
                         (7.6, "compressed or media")):
        if bits < limit:
            return label
    return "encrypted or tightly compressed"


def strings(data, minimum=6, limit=400):
    out = []
    for match in re.finditer(rb"[\x20-\x7e]{%d,}" % minimum, data):
        out.append((match.start(), match.group()[:200].decode("ascii")))
        if len(out) >= limit:
            break
    return out


def hex_dump(data, base=0):
    rows = []
    for i in range(0, len(data), 8):
        row = data[i:i + 8]
        text = "".join(chr(c) if 0x20 <= c <= 0x7e else "." for c in row)
        rows.append(f"{base + i:06x}  {row.hex(' '):<23}  {text}")
    return "\n".join(rows)


def hashes(path, progress=_nothing, names=("sha256", "sha512", "md5")):
    sums = {name: hashlib.new(name, usedforsecurity=False) for name in names}
    with open_regular(path) as handle:
        total, done = os.fstat(handle.fileno()).st_size, 0
        while block := handle.read(2**20):
            for item in sums.values():
                item.update(block)
            done += len(block)
            progress(done, total)
    return {name: item.hexdigest() for name, item in sums.items()}


def matches_hash(expected, sums):
    """Name of the digest in sums that expected (a hash, or a sha256sum line) equals, or None."""
    words = expected.strip().lower().split()
    word = words[0].rpartition(":")[2] if words else ""
    return next((name for name, value in sums.items() if value == word), None)


# ---------------------------------------------------------------- storage analysis

def storage(root, tick=_nothing, top=30):
    """([(size, path, is_dir)] for the children of root, [(size, path)] of the largest files)."""
    import heapq
    device = os.lstat(root).st_dev
    children, biggest = [], []

    def note(path, size):
        entry = (size, path)
        heapq.heappush(biggest, entry) if len(biggest) < top else heapq.heappushpop(biggest, entry)

    for item in os.scandir(root):
        info = item.stat(follow_symlinks=False)
        if item.is_dir(follow_symlinks=False):
            total = 0
            for folder, dirs, files in os.walk(item.path):
                tick()
                dirs[:] = [d for d in dirs if _device(os.path.join(folder, d)) == device]
                for name in files:
                    path = os.path.join(folder, name)
                    try:
                        size = os.lstat(path).st_blocks * 512
                    except OSError:
                        continue
                    total += size
                    note(path, size)
            children.append((total, item.path, True))
        elif stat.S_ISREG(info.st_mode):
            children.append((info.st_blocks * 512, item.path, False))
            note(item.path, info.st_blocks * 512)
    return sorted(children, reverse=True), sorted(biggest, reverse=True)


def _device(path):
    try:
        return os.lstat(path).st_dev
    except OSError:
        return None


def duplicates(root, tick=_nothing, hidden=False):
    """[(size, [paths])] of identical files, most wasted space first. Hard links count once."""
    by_size = collections.defaultdict(list)
    seen = set()
    for folder, dirs, files in os.walk(root):
        tick()
        if not hidden:
            dirs[:] = [d for d in dirs if not d.startswith(".")]
        for name in files:
            if not hidden and name.startswith("."):
                continue
            path = os.path.join(folder, name)
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and info.st_size and (info.st_dev, info.st_ino) not in seen:
                seen.add((info.st_dev, info.st_ino))
                by_size[info.st_size].append(path)
    groups = []
    for size, paths in by_size.items():
        for bucket in _split(paths, lambda p: _head_hash(p)) if len(paths) > 1 else []:
            for same in _split(bucket, lambda p: hashes(p, lambda *_: tick(), ("sha256",))["sha256"]):
                groups.append((size, sorted(same)))
    return sorted(groups, key=lambda g: g[0] * (len(g[1]) - 1), reverse=True)


def _split(paths, key):
    buckets = collections.defaultdict(list)
    for path in paths:
        try:
            buckets[key(path)].append(path)
        except (OSError, FilesError):
            continue
    return [bucket for bucket in buckets.values() if len(bucket) > 1]


def _head_hash(path):
    with open_regular(path) as handle:
        return hashlib.sha256(handle.read(4096)).digest()


# ---------------------------------------------------------------- photo and document metadata

PNG_DROP = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}
EXIF_NAMES = {0x010e: "Description", 0x010f: "Camera maker", 0x0110: "Camera model", 0x0131: "Software",
              0x0132: "Date", 0x013b: "Artist", 0x8298: "Copyright", 0x9003: "Taken", 0x9286: "Comment",
              0xa430: "Owner", 0xa431: "Camera serial number", 0xa433: "Lens maker", 0xa434: "Lens model"}
IMAGES = {"jpg", "jpeg", "jpe", "jfif", "png", "webp"}


def parse_tiff(data):
    """(tags, gps text or None, orientation) from an EXIF TIFF block. Tolerates damaged input."""
    order = {b"II": "<", b"MM": ">"}.get(data[:2])
    tags, gps, orientation = {}, {}, 1
    if not order or len(data) < 8:
        return tags, None, orientation
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8}

    def directory(offset):
        if offset + 2 > len(data):
            return
        for i in range(min(struct.unpack_from(order + "H", data, offset)[0], 200)):
            at = offset + 2 + i * 12
            if at + 12 > len(data):
                return
            tag, kind, count = struct.unpack_from(order + "HHI", data, at)
            length = sizes.get(kind, 0) * count
            start = at + 8 if length <= 4 else struct.unpack_from(order + "I", data, at + 8)[0]
            if length and start + length <= len(data):
                yield tag, kind, count, data[start:start + length]

    def text(raw):
        return _printable(raw.split(b"\0")[0].decode("utf-8", "replace")).strip()

    def number(kind, raw):
        return struct.unpack(order + ("H" if kind == 3 else "I"), raw[:2 if kind == 3 else 4])[0]

    pending = [("main", struct.unpack_from(order + "I", data, 4)[0])]
    visited = set()
    while pending:
        where, offset = pending.pop()
        if offset in visited:
            continue
        visited.add(offset)
        for tag, kind, count, raw in directory(offset):
            if where == "gps":
                gps[tag] = (kind, count, raw)
            elif tag in (0x8769, 0x8825) and kind in (3, 4):
                pending.append(("gps" if tag == 0x8825 else "exif", number(kind, raw)))
            elif tag == 0x0112 and kind == 3:
                orientation = number(kind, raw)
            elif tag in EXIF_NAMES:
                value = text(raw[8:] if tag == 0x9286 else raw)
                if value:
                    tags[EXIF_NAMES[tag]] = value[:200]

    def degrees(tag, ref):
        kind, count, raw = gps.get(tag, (0, 0, b""))
        if kind != 5 or count < 3:
            return None
        parts = struct.unpack(order + "6I", raw[:24])
        if not all(parts[1::2]):
            return None
        value = parts[0] / parts[1] + parts[2] / parts[3] / 60 + parts[4] / parts[5] / 3600
        return -value if gps.get(ref, (0, 0, b""))[2][:1] in (b"S", b"W") else value

    lat, lon = degrees(2, 1), degrees(4, 3)
    place = f"{lat:.6f}, {lon:.6f}" if lat is not None and lon is not None else ("present" if gps else None)
    return tags, place, orientation if 1 <= orientation <= 8 else 1


def _jpeg_parts(data):
    """Yield (marker, segment body, scan data) for each segment, ending at EOI."""
    if data[:2] != b"\xff\xd8":
        raise FilesError("This isn't a JPEG photo")
    at = 2
    while True:
        while at + 1 < len(data) and data[at] == 0xff and data[at + 1] == 0xff:
            at += 1
        if at + 2 > len(data) or data[at] != 0xff:
            raise FilesError("The photo is damaged, so it was left alone")
        marker = data[at + 1]
        at += 2
        if marker == 0xd9:
            yield marker, None, b""
            return
        if marker == 1 or 0xd0 <= marker <= 0xd7:
            yield marker, None, b""
            continue
        size = struct.unpack_from(">H", data, at)[0] if at + 2 <= len(data) else 0
        if size < 2 or at + size > len(data):
            raise FilesError("The photo is damaged, so it was left alone")
        body, scan = data[at + 2:at + size], b""
        at += size
        if marker == 0xda:
            # Stuffed ff00 and restart markers belong to the scan; any other marker ends it.
            end = re.compile(rb"\xff+[^\x00\xd0-\xd7\xff]", re.S).search(data, at)
            stop = end.start() if end else len(data)
            scan, at = data[at:stop], stop
        yield marker, body, scan
        if at >= len(data):
            return


def _jpeg_keeps(marker, body):
    if 0xe0 <= marker <= 0xef:
        return marker in (0xe0, 0xee) or (marker == 0xe2 and body.startswith(b"ICC_PROFILE\0"))
    return marker != 0xfe


def strip_jpeg(data):
    """Drop EXIF, XMP, IPTC, comments and trailing data. Pixels, colour profile and rotation stay."""
    out, orientation = [], 1
    for marker, body, scan in _jpeg_parts(data):
        if marker == 0xe1 and body.startswith(b"Exif\0\0"):
            orientation = parse_tiff(body[6:])[2]
        if body is None:
            out.append(bytes((0xff, marker)))
        elif _jpeg_keeps(marker, body):
            out.append(bytes((0xff, marker)) + struct.pack(">H", len(body) + 2) + body + scan)
    if orientation != 1:
        tiff = b"Exif\0\0MM\0*\0\0\0\x08\0\x01\x01\x12\0\x03\0\0\0\x01" + struct.pack(">HHI", orientation, 0, 0)
        spot = 1 if out and out[0][1] == 0xe0 else 0
        out.insert(spot, b"\xff\xe1" + struct.pack(">H", len(tiff) + 2) + tiff)
    return b"\xff\xd8" + b"".join(out)


def _png_chunks(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise FilesError("This isn't a PNG image")
    at = 8
    while at + 12 <= len(data):
        size = struct.unpack_from(">I", data, at)[0]
        kind = data[at + 4:at + 8]
        if at + 12 + size > len(data):
            break
        yield kind, data[at + 8:at + 8 + size], data[at:at + 12 + size]
        at += 12 + size
        if kind == b"IEND":
            return
    raise FilesError("The image is damaged, so it was left alone")


def strip_png(data):
    return data[:8] + b"".join(raw for kind, _, raw in _png_chunks(data) if kind not in PNG_DROP)


def _webp_chunks(data):
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise FilesError("This isn't a WebP image")
    at, end = 12, min(len(data), struct.unpack_from("<I", data, 4)[0] + 8)
    while at + 8 <= end:
        size = struct.unpack_from("<I", data, at + 4)[0]
        if at + 8 + size > end:
            raise FilesError("The image is damaged, so it was left alone")
        yield data[at:at + 4], data[at + 8:at + 8 + size]
        at += 8 + size + (size & 1)


def strip_webp(data):
    out = b""
    for kind, body in _webp_chunks(data):
        if kind in (b"EXIF", b"XMP "):
            continue
        if kind == b"VP8X":
            body = bytes((body[0] & ~0x0c,)) + body[1:]
        out += kind + struct.pack("<I", len(body)) + body + b"\0" * (len(body) & 1)
    return b"RIFF" + struct.pack("<I", len(out) + 4) + b"WEBP" + out


Metadata = collections.namedtuple("Metadata", "gps tags removable")


def _read_image(path):
    with open_regular(path) as handle:
        data = handle.read(2**28 + 1)
    if len(data) > 2**28:
        raise FilesError("That image is too large")
    return data


def metadata(path):
    """What a photo or PDF gives away. removable says whether strip_metadata can clean it."""
    data = _read_image(path)
    tags, gps = {}, None
    if data[:2] == b"\xff\xd8":
        clean = strip_jpeg(data)
        for marker, body, _ in _jpeg_parts(data):
            if body is None or _jpeg_keeps(marker, body):
                continue
            if body.startswith(b"Exif\0\0"):
                found, place, _ = parse_tiff(body[6:])
                tags.update(found)
                gps = gps or place
            elif marker == 0xe1:
                tags["XMP"] = "present"
            elif marker == 0xed:
                tags["IPTC"] = "present"
            elif marker == 0xfe:
                tags["Comment"] = _printable(body.decode("utf-8", "replace"))[:200]
    elif data[:8] == b"\x89PNG\r\n\x1a\n":
        clean = strip_png(data)
        for kind, body, _ in _png_chunks(data):
            if kind == b"eXIf":
                found, gps, _ = parse_tiff(body)
                tags.update(found)
            elif kind in (b"tEXt", b"zTXt", b"iTXt"):
                key, _, value = body.partition(b"\0")
                tags[key.decode("latin-1")] = value[:200].decode("latin-1") if kind == b"tEXt" else "present"
    elif data[8:12] == b"WEBP":
        clean = strip_webp(data)
        for kind, body in _webp_chunks(data):
            if kind == b"EXIF":
                found, gps, _ = parse_tiff(body[6:] if body.startswith(b"Exif\0\0") else body)
                tags.update(found)
            elif kind == b"XMP ":
                tags["XMP"] = "present"
    elif data[:5] == b"%PDF-":
        for key in ("Title", "Author", "Subject", "Keywords", "Creator", "Producer", "CreationDate", "ModDate"):
            match = re.search(rb"/%s\s*\(((?:[^\\)]|\\.){1,400})\)" % key.encode(), data, re.S)
            if match:
                raw = re.sub(rb"\\(.)", rb"\1", match[1], flags=re.S)
                text = raw[2:].decode("utf-16-be", "replace") if raw[:2] == b"\xfe\xff" else raw.decode("latin-1")
                if text.strip():
                    tags[key] = text.strip()[:200]
        return Metadata(None, tags, False)
    else:
        raise FilesError("Only JPEG, PNG, WebP and PDF files can be checked")
    # Stripping is idempotent, so an already clean photo equals its stripped form.
    if clean != data and not tags and not gps:
        tags["Hidden data"] = "extra bytes or an unlabelled tag"
    return Metadata(gps, tags, clean != data)


def strip_metadata(path, in_place=False):
    """Lossless: the pixels are copied, never re-encoded."""
    path = Path(path)
    data = _read_image(path)
    if data[:2] == b"\xff\xd8":
        clean = strip_jpeg(data)
    elif data[:4] == b"\x89PNG":
        clean = strip_png(data)
    elif data[8:12] == b"WEBP":
        clean = strip_webp(data)
    else:
        raise FilesError("Only JPEG, PNG and WebP photos can be cleaned")
    tmp, handle = _temporary(path.parent)
    try:
        with handle:
            handle.write(clean)
            _fsync(handle)
        if in_place:
            if path.is_symlink():
                raise FilesError("This is a link. Clean the original file instead")
            os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
            os.replace(tmp, path)
            return path
        return _publish(tmp, path.with_name(f"{path.stem}_clean{path.suffix}"))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# ---------------------------------------------------------------- vaults (root helper output)

Vault = collections.namedtuple("Vault", "name size state mount")
VAULT_NAME = re.compile(r"[A-Za-z0-9_-]{1,32}\Z")


def parse_vaults(text):
    """Lines of `kaeru-vault list`: name, bytes, open|locked, mount point (tab separated)."""
    rows = []
    for line in text.splitlines():
        parts = line.split("\t")
        if len(parts) == 4 and VAULT_NAME.match(parts[0]) and parts[1].isdigit():
            rows.append(Vault(parts[0], int(parts[1]), parts[2], parts[3]))
    return rows


def when_text(mtime):
    then = datetime.datetime.fromtimestamp(mtime)
    now = datetime.datetime.now()
    if then.date() == now.date():
        return then.strftime("%H:%M")
    return then.strftime("%d %b" if then.year == now.year else "%d %b %Y")


# ---------------------------------------------------------------- binary triage, polyglot & wipe receipts

TRIAGE_MAX_BYTES = 16 * 1024 * 1024  # 16 MiB
ENTROPY_WINDOW_BYTES = 4096
WIPE_RECEIPT_FORMAT = "ryu-wipe-receipt-v1"

TRIAGE_SIGNATURES = (
    ("ELF", b"\x7fELF", 0, "ELF Executable / Library", ("elf", "so", "bin", "out", "o", "axf", "ko")),
    ("PE", b"MZ", 0, "PE / Windows Executable", ("exe", "dll", "sys", "scr", "ocx")),
    ("MACHO", b"\xfe\xed\xfa\xce", 0, "Mach-O 32-bit Binary", ("macho", "dylib", "o", "bin")),
    ("MACHO", b"\xce\xfa\xed\xfe", 0, "Mach-O 32-bit Binary (LE)", ("macho", "dylib", "o", "bin")),
    ("MACHO", b"\xfe\xed\xfa\xcf", 0, "Mach-O 64-bit Binary", ("macho", "dylib", "o", "bin")),
    ("MACHO", b"\xcf\xfa\xed\xfe", 0, "Mach-O 64-bit Binary (LE)", ("macho", "dylib", "o", "bin")),
    ("MACHO", b"\xca\xfe\xba\xbe", 0, "Mach-O Universal / Java Class", ("macho", "dylib", "class", "bin")),
    ("ZIP", b"PK\x03\x04", 0, "ZIP / APK / JAR Archive", ("zip", "apk", "jar", "aar", "docx", "xlsx", "pptx", "odt", "ods", "odp", "epub", "xapk", "apks", "whl")),
    ("ZIP", b"PK\x05\x06", 0, "ZIP / APK / JAR Archive", ("zip", "apk", "jar", "aar")),
    ("ZIP", b"PK\x07\x08", 0, "ZIP / APK / JAR Archive", ("zip", "apk", "jar", "aar")),
    ("PNG", b"\x89PNG\r\n\x1a\n", 0, "PNG Image", ("png",)),
    ("JPEG", b"\xff\xd8\xff", 0, "JPEG Image", ("jpg", "jpeg", "jpe", "jfif")),
    ("PDF", b"%PDF-", 0, "PDF Document", ("pdf",)),
    ("SQLITE", b"SQLite format 3\x00", 0, "SQLite 3 Database", ("db", "sqlite", "sqlite3", "db3", "s3db")),
    ("GZIP", b"\x1f\x8b", 0, "GZIP Compressed Stream", ("gz", "tgz", "gzip")),
    ("TAR", b"ustar", 257, "POSIX TAR Archive", ("tar",)),
    ("SCRIPT", b"#!", 0, "Script (Shebang)", ("sh", "bash", "zsh", "py", "pl", "rb", "lua", "awk", "js", "php")),
)

_SAFE_RECEIPT_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _triage_ext(filename: str) -> str:
    base = (filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in base.lstrip("."):
        return ""
    return base.rsplit(".", 1)[1].lower()


def triage_magic(data: bytes, filename: str = "") -> dict:
    """Identify binary type from magic bytes and flag extension mismatch."""
    ext = _triage_ext(filename)
    if not data:
        return {"id": "EMPTY", "label": "Empty File", "expected_exts": [], "extension_mismatch": False}
    for sig_id, magic, offset, label, expected in TRIAGE_SIGNATURES:
        if len(data) >= offset + len(magic) and data[offset : offset + len(magic)] == magic:
            mismatch = bool(ext and ext not in expected)
            return {
                "id": sig_id,
                "label": label,
                "expected_exts": list(expected),
                "extension_mismatch": mismatch,
            }
    return {"id": "UNKNOWN", "label": "Unknown / Raw Data", "expected_exts": [], "extension_mismatch": False}


def entropy_profile(data: bytes, window_bytes: int = ENTROPY_WINDOW_BYTES) -> dict:
    """Compute whole-file Shannon entropy and 4 KiB aligned window peak/min."""
    if not data:
        return {"whole": 0.0, "peak_window": 0.0, "min_window": 0.0, "window_count": 0, "window_bytes": window_bytes}
    if window_bytes <= 0:
        raise FilesError("Entropy window size must be positive")
    whole = entropy(data)
    windows = []
    for off in range(0, len(data), window_bytes):
        windows.append(entropy(data[off : off + window_bytes]))
    return {
        "whole": round(whole, 4),
        "peak_window": round(max(windows), 4),
        "min_window": round(min(windows), 4),
        "window_count": len(windows),
        "window_bytes": window_bytes,
    }


def _find_jpeg_end(data: bytes) -> int | None:
    """Return byte offset immediately after JPEG EOI (FF D9), or None if truncated."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    n = len(data)
    in_scan = False
    while i < n:
        if in_scan:
            if data[i] != 0xFF:
                i += 1
                continue
            while i < n and data[i] == 0xFF:
                i += 1
            if i >= n:
                return None
            marker = data[i]
            i += 1
            if marker == 0x00 or (0xD0 <= marker <= 0xD7):
                continue
            if marker == 0xD9:
                return i
            in_scan = False
            if i + 2 > n:
                return None
            seg_len = struct.unpack_from(">H", data, i)[0]
            if seg_len < 2 or i + seg_len > n:
                return None
            i += seg_len
            continue
        if data[i] != 0xFF:
            return None
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return None
        marker = data[i]
        i += 1
        if marker == 0xD9:
            return i
        if marker == 0x01 or (0xD0 <= marker <= 0xD7):
            continue
        if i + 2 > n:
            return None
        seg_len = struct.unpack_from(">H", data, i)[0]
        if seg_len < 2 or i + seg_len > n:
            return None
        i += seg_len
        if marker == 0xDA:
            in_scan = True
    return None


def _find_png_end(data: bytes) -> int | None:
    """Return byte offset immediately after PNG IEND chunk, or None if truncated."""
    if len(data) < 20 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    i = 8
    n = len(data)
    while i + 12 <= n:
        length = struct.unpack_from(">I", data, i)[0]
        ctype = data[i + 4 : i + 8]
        end = i + 12 + length
        if end > n:
            return None
        if ctype == b"IEND":
            return end
        i = end
    return None


def _find_pdf_end(data: bytes) -> int | None:
    """Return byte offset immediately after last PDF %%EOF (+ trailing CR/LF/space)."""
    if not data.startswith(b"%PDF-"):
        return None
    pos = data.rfind(b"%%EOF")
    if pos < 0:
        return None
    end = pos + 5
    while end < len(data) and data[end] in (0x0D, 0x0A, 0x20, 0x09):
        end += 1
    return end


def detect_trailing_payload(data: bytes) -> dict:
    """Detect appended trailing bytes (polyglot/stego) after JPEG EOI, PNG IEND, or PDF %%EOF."""
    if data.startswith(b"\xff\xd8"):
        ctype = "JPEG"
        end_off = _find_jpeg_end(data)
    elif data.startswith(b"\x89PNG\r\n\x1a\n"):
        ctype = "PNG"
        end_off = _find_png_end(data)
    elif data.startswith(b"%PDF-"):
        ctype = "PDF"
        end_off = _find_pdf_end(data)
    else:
        return {
            "container_type": "NONE",
            "marker_offset": None,
            "trailing_bytes": 0,
            "trailing_entropy": 0.0,
            "trailing_magic": None,
            "polyglot_warning": False,
            "truncated": False,
        }
    if end_off is None:
        return {
            "container_type": ctype,
            "marker_offset": None,
            "trailing_bytes": 0,
            "trailing_entropy": 0.0,
            "trailing_magic": None,
            "polyglot_warning": False,
            "truncated": True,
        }
    tail = data[end_off:]
    tail_len = len(tail)
    tail_ent = round(entropy(tail), 4) if tail_len else 0.0
    tail_magic = None
    if tail_len:
        m = triage_magic(tail)
        if m["id"] != "UNKNOWN":
            tail_magic = m["id"]
    return {
        "container_type": ctype,
        "marker_offset": end_off,
        "trailing_bytes": tail_len,
        "trailing_entropy": tail_ent,
        "trailing_magic": tail_magic,
        "polyglot_warning": tail_len > 0,
        "truncated": False,
    }


def inspect_elf_hardening(data: bytes) -> dict | None:
    """Pure-binary ELF32/ELF64 hardening inspector (PIE, NX stack, RELRO, stripped)."""
    if len(data) < 52 or data[:4] != b"\x7fELF":
        return None
    ei_class = data[4]
    ei_data = data[5]
    if ei_class not in (1, 2) or ei_data not in (1, 2):
        return {"valid": False, "error": "Unsupported ELF class or endianness"}
    endian = "<" if ei_data == 1 else ">"
    is_64 = ei_class == 2
    if is_64 and len(data) < 64:
        return {"valid": False, "error": "Truncated ELF64 header"}

    if is_64:
        e_type, _e_machine, _e_version, _e_entry, e_phoff, e_shoff, _e_flags, _e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from(
            endian + "HHIQQQIHHHHH", data, 16
        )
        min_ph = 56
        min_sh = 64
    else:
        e_type, _e_machine, _e_version, _e_entry, e_phoff, e_shoff, _e_flags, _e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum = struct.unpack_from(
            endian + "HHIIIIIHHHHH", data, 16
        )
        min_ph = 32
        min_sh = 40

    type_names = {1: "ET_REL", 2: "ET_EXEC", 3: "ET_DYN", 4: "ET_CORE"}
    elf_type = type_names.get(e_type, f"0x{e_type:04x}")
    is_pie = e_type == 3

    has_gnu_stack = False
    stack_exec = False
    has_relro = False
    if e_phnum > 0 and e_phentsize >= min_ph:
        if e_phoff + e_phnum * e_phentsize <= len(data) and e_phnum <= 1024:
            for idx in range(e_phnum):
                off = e_phoff + idx * e_phentsize
                if is_64:
                    p_type, p_flags = struct.unpack_from(endian + "II", data, off)
                else:
                    p_type = struct.unpack_from(endian + "I", data, off)[0]
                    p_flags = struct.unpack_from(endian + "I", data, off + 24)[0]
                if p_type == 0x6474E551:  # PT_GNU_STACK
                    has_gnu_stack = True
                    stack_exec = bool(p_flags & 0x1)
                elif p_type == 0x6474E552:  # PT_GNU_RELRO
                    has_relro = True

    nx_enabled = has_gnu_stack and not stack_exec
    has_symtab = False
    has_sections = False
    if e_shnum > 0 and e_shentsize >= min_sh:
        if e_shoff + e_shnum * e_shentsize <= len(data) and e_shnum <= 4096:
            has_sections = True
            for idx in range(e_shnum):
                off = e_shoff + idx * e_shentsize
                sh_type = struct.unpack_from(endian + "I", data, off + 4)[0]
                if sh_type == 2:  # SHT_SYMTAB
                    has_symtab = True
                    break

    return {
        "valid": True,
        "elf_class": 64 if is_64 else 32,
        "endian": "le" if ei_data == 1 else "be",
        "elf_type": elf_type,
        "is_pie": is_pie,
        "has_gnu_stack": has_gnu_stack,
        "nx_enabled": nx_enabled,
        "has_relro": has_relro,
        "has_sections": has_sections,
        "stripped": not has_symtab,
    }


def _hardening_applies(elf: dict | None) -> bool:
    """Object files, kernel modules and core dumps are never started, so they carry none of these protections."""
    return bool(elf and elf.get("valid") and elf["elf_type"] in ("ET_EXEC", "ET_DYN"))


def triage_bytes(data: bytes, filename: str = "") -> dict:
    """Run full offline binary triage on in-memory bytes (capped at TRIAGE_MAX_BYTES)."""
    if len(data) > TRIAGE_MAX_BYTES:
        raise FilesError(f"File exceeds {TRIAGE_MAX_BYTES // (1024 * 1024)} MiB triage limit")
    magic = triage_magic(data, filename)
    ent = entropy_profile(data)
    trailing = detect_trailing_payload(data)
    elf = inspect_elf_hardening(data)
    warnings = []
    if magic["extension_mismatch"]:
        warnings.append(f"Extension mismatch: contents look like {magic['id']} ({magic['label']})")
    if trailing["polyglot_warning"]:
        suffix = f" (trailing magic: {trailing['trailing_magic']})" if trailing["trailing_magic"] else ""
        warnings.append(
            f"Polyglot/trailing payload: {trailing['trailing_bytes']} bytes after {trailing['container_type']} end{suffix}"
        )
    if trailing["truncated"]:
        warnings.append(f"Truncated {trailing['container_type']} container (end marker missing)")
    if _hardening_applies(elf):
        if not elf["is_pie"]:
            warnings.append("ELF is not PIE (ET_DYN)")
        if not elf["nx_enabled"]:
            warnings.append("ELF stack is executable or missing PT_GNU_STACK")
        if not elf["has_relro"]:
            warnings.append("ELF is missing PT_GNU_RELRO")
    return {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "magic": magic,
        "entropy": ent,
        "trailing": trailing,
        "elf": elf,
        "warnings": warnings,
    }


def triage_file(path: Path | str) -> dict:
    """Safely open regular non-symlink file (O_RDONLY|O_NOFOLLOW) and run binary triage."""
    p = Path(path)
    try:
        data = kfs.read_regular_bytes(p, TRIAGE_MAX_BYTES)
    except kfs.FsError as exc:
        if isinstance(exc.__cause__, OSError):
            raise exc.__cause__
        raise FilesError(str(exc)) from exc
    report = triage_bytes(data, p.name)
    report["name"] = _printable(p.name)
    return report


def sanitize_receipt_name(name: str) -> str:
    base = (name or "unknown").replace("\\", "/").rsplit("/", 1)[-1].strip()
    cleaned = _SAFE_RECEIPT_NAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = "file"
    return cleaned[:128]


def build_wipe_receipt(
    filename: str,
    original_bytes: int,
    pre_wipe_sha256: str,
    passes: int,
    verified: bool,
    timestamp_utc: str | None = None,
) -> dict:
    """Build a verifiable, content-free canonical secure-wipe receipt."""
    if not isinstance(original_bytes, int) or original_bytes < 0:
        raise FilesError("original_bytes must be a non-negative integer")
    if not isinstance(passes, int) or passes < 1 or passes > 35:
        raise FilesError("passes must be between 1 and 35")
    digest = (pre_wipe_sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise FilesError("pre_wipe_sha256 must be 64 lowercase hex characters")
    ts = timestamp_utc or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    receipt = {
        "format": WIPE_RECEIPT_FORMAT,
        "original_bytes": original_bytes,
        "passes": passes,
        "pre_wipe_sha256": digest,
        "sanitized_name": sanitize_receipt_name(filename),
        "timestamp_utc": ts,
        "verified": bool(verified),
    }
    return receipt


def wipe_receipt_json(receipt: dict) -> str:
    """Serialize a wipe receipt to canonical sorted-key compact JSON."""
    return json.dumps(receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def shred_with_receipt(path: Path | str, passes=(None, b"\0"), progress=_nothing) -> tuple[dict, str]:
    """Hash a regular non-symlink file, shred it, verify removal, and return ``(receipt, json)``."""
    p = Path(path)
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    hasher = hashlib.sha256()
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise FilesError("Only regular files can be securely deleted")
        if info.st_nlink > 1:
            raise FilesError("This file has another name elsewhere (a hard link). Delete it normally instead")
        original_size = info.st_size
        while chunk := fh.read(CHUNK):
            hasher.update(chunk)
    digest = hasher.hexdigest()
    shred(p, passes=passes, progress=progress)
    verified = not os.path.lexists(p)
    receipt = build_wipe_receipt(p.name, original_size, digest, len(passes), verified)
    return receipt, wipe_receipt_json(receipt)


def triage_directory(path: Path | str, max_files: int = 200, progress=_nothing) -> dict:
    """Bulk offline binary triage scan across a directory (symlink-safe, bounded).

    Flags extension mismatches, polyglot/trailing payloads, truncated containers,
    high-entropy blobs (whole >= 7.6 or peak 4 KiB window >= 7.8), and unhardened ELFs.
    """
    if not isinstance(max_files, int) or isinstance(max_files, bool) or max_files < 1:
        raise FilesError("max_files must be a positive integer")
    root = Path(path)
    if root.is_symlink() or not root.is_dir():
        raise FilesError("Target must be a non-symlink directory")

    candidates = []
    skipped = 0
    limit_reached = False
    for cur, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(cur) / d).is_symlink())
        for fname in sorted(files):
            fp = Path(cur) / fname
            if fp.is_symlink():
                skipped += 1
                continue
            if len(candidates) >= max_files:
                limit_reached = True
                break
            candidates.append(fp)
        if limit_reached:
            break

    findings = []
    scanned = 0
    mismatches = 0
    polyglots = 0
    high_entropy = 0
    unhardened_elfs = 0
    truncated = 0

    total = max(1, len(candidates))
    for idx, fp in enumerate(candidates, start=1):
        try:
            rep = triage_file(fp)
        except (FilesError, OSError):
            skipped += 1
            continue
        scanned += 1
        rel = _printable(str(fp.relative_to(root)))
        flags = list(rep["warnings"])
        ent = rep["entropy"]
        is_hi = ent["whole"] >= 7.6 or ent["peak_window"] >= 7.8
        if rep["magic"]["extension_mismatch"]:
            mismatches += 1
        if rep["trailing"]["polyglot_warning"]:
            polyglots += 1
        if rep["trailing"]["truncated"]:
            truncated += 1
        if is_hi:
            high_entropy += 1
            flags.append(f"High entropy (whole {ent['whole']:.2f}, peak {ent['peak_window']:.2f})")
        elf = rep["elf"]
        if _hardening_applies(elf) and (not elf["is_pie"] or not elf["nx_enabled"] or not elf["has_relro"]):
            unhardened_elfs += 1
        if flags:
            findings.append({
                "path": rel,
                "size": rep["size"],
                "sha256": rep["sha256"],
                "magic": rep["magic"]["id"],
                "entropy_whole": ent["whole"],
                "entropy_peak": ent["peak_window"],
                "trailing_bytes": rep["trailing"]["trailing_bytes"],
                "flags": flags,
            })
        progress(idx, total)

    return {
        "root": _printable(str(root)),
        "scanned": scanned,
        "skipped": skipped,
        "flagged": len(findings),
        "limit_reached": limit_reached,
        "summary": {
            "extension_mismatches": mismatches,
            "polyglots": polyglots,
            "high_entropy": high_entropy,
            "unhardened_elfs": unhardened_elfs,
            "truncated": truncated,
        },
        "findings": findings,
    }


def export_triage_kcase(
    dest_path: Path | str,
    case_id: str,
    report: dict,
    passphrase: str,
    *,
    iterations: int | None = None,
) -> Path:
    """Export a bulk binary triage report to an encrypted ``.kcase`` bundle."""
    import kaeru_casebook as casebook

    payload = json.dumps(report, indent=2, sort_keys=True).encode("utf-8")
    kw = {"origin": "linux"}
    if iterations is not None:
        kw["iterations"] = iterations
    return casebook.pack_casebook(
        dest_path,
        case_id,
        [{"kind": "osint", "path": "files/triage_report.json", "data": payload}],
        passphrase,
        **kw,
    )
