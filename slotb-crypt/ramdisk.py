#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Slot b's early boot ramdisks: everything up to the unlocked root, inside signed images.

  ramdisk.py --packages DIR --kernel HW --vendor OUT --init OUT   build both (legacy LZ4 cpio)
  ramdisk.py --packages DIR --tree OUT                            unpack the programs (tests)
  ramdisk.py --packages DIR --origin KEYS INDEX...                re-check who signed the packages
  ramdisk.py --check VENDOR INIT                                  check two built ramdisks

DIR holds the packages listed in packages.sha256. HW is kernels/<version>/hw.
The vendor_boot ramdisk is one usr-merged tree: lib, bin and sbin are links, never folders.
The kernel unpacks it first and init_boot second, so init_boot carries /init and nothing else.
Both use legacy LZ4: the kernel can't switch format after the first one.
"""
import argparse
import base64
import fnmatch
import hashlib
import io
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROGRAMS = ("busybox", "cryptsetup", "dmsetup", "losetup", "e2fsck", "resize2fs", "switch_root", "blkid",
            "udevadm", "make-dynpart-mappings", "unl0kr")
UDEVD = "usr/lib/systemd/systemd-udevd"
# The applets early and lib.sh use. No telnet, nc, getty, login or httpd.
APPLETS = ("ash blockdev cat cp dd grep head hexdump insmod kill killall mkdir mkfifo mount od poweroff reboot rm sed "
           "sleep sync tail timeout tr umount").split()
DATA = ("usr/lib/udev/rules.d/10-dm.rules", "usr/lib/udev/rules.d/13-dm-disk.rules", "usr/lib/udev/rules.d/95-dm-notify.rules",
        "usr/lib/udev/rules.d/50-udev-default.rules", "usr/lib/udev/rules.d/60-evdev.rules",
        "usr/lib/udev/rules.d/60-input-id.rules", "usr/lib/udev/rules.d/80-libinput-device-groups.rules",
        "usr/lib/udev/rules.d/90-libinput-fuzz-override.rules", "usr/lib/udev/libinput-*",
        "usr/share/unl0kr/unl0kr.conf", "usr/share/libinput/10-generic-*.quirks", "usr/share/X11/xkb/rules/evdev", "usr/share/X11/xkb/keycodes/*",
        "usr/share/X11/xkb/types/*", "usr/share/X11/xkb/compat/*",
        *(f"usr/share/X11/xkb/symbols/{n}" for n in ("us", "pc", "inet", "srvr_ctrl", "keypad", "altwin", "level3", "latin")))
LINKS = {"bin": "usr/bin", "sbin": "usr/bin", "lib": "usr/lib", "usr/sbin": "bin"}
MOUNTS = ("dev", "proc", "sys", "run", "sysroot", "etc", "tmp")
# Units an installed root may not have yet. early copies them to /run/systemd/system, where the
# same files in the root's /etc win. The source is the NetHunter overlay, so there is one copy.
UNITS_FROM = HERE.parent / "nethunter-ryu/hw/rootfs/etc/systemd/system"
UNITS = ("ryu-modem-ready.service", *(f"{unit}.service.d/zz-ryu-modem-ready.conf" for unit in ("rmtfs", "ryu-modem", "pd-mapper")))
TOUCH = ("qts.ko", "focaltech_fts.ko")
FORBIDDEN = ("telnetd", "busybox-extras", "unudhcpd", "dropbear", "sshd", "getty", "login", "debug-shell", "nc")
LZ4_LEGACY = b"\x02\x21\x4c\x18"


def require(ok, message):
    if not ok:
        raise SystemExit(f"slotb-crypt: {message}")


# --- packages -----------------------------------------------------------------------------

def pins():
    rows = [line.split() for line in (HERE / "packages.sha256").read_text().splitlines()
            if line and not line.startswith("#")]
    return {name: digest for digest, name in rows}


def segments(raw):
    """The gzip members of an apk or APKINDEX: signature, control, data."""
    out, at = [], 0
    while at < len(raw):
        d = zlib.decompressobj(31)
        text = d.decompress(raw[at:]) + d.flush()
        size = len(raw) - at - len(d.unused_data)
        out.append((raw[at:at + size], text))
        at += size
    return out


def merged(name):
    name = name.removeprefix("./").rstrip("/")
    for old, new in (("usr/sbin/", "usr/bin/"), ("sbin/", "usr/bin/"), ("bin/", "usr/bin/"), ("lib/", "usr/lib/")):
        if name.startswith(old):
            return new + name[len(old):]
    return name


def package_files(directory):
    """{path: (mode, bytes or link target)} from every pinned package, after its sha256 matched."""
    files = {}
    for name, digest in pins().items():
        path = directory / name
        require(path.is_file(), f"missing package {path}")
        raw = path.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, f"{name} is not the pinned file")
        parts = segments(raw)
        require(len(parts) >= 3, f"{name} is not a valid apk archive")
        data = b"".join(text for _, text in parts[2:])
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for m in tar:
                if m.isfile():
                    files[merged(m.name)] = (stat.S_IFREG | m.mode & 0o755, tar.extractfile(m).read())
                elif m.issym():
                    files[merged(m.name)] = (stat.S_IFLNK | 0o777, m.linkname)
    return files


def check_origin(directory, keys, indexes):
    """Every package is signed by a trusted key, or listed in an index signed by one."""
    def signed(signature, body):
        with tarfile.open(fileobj=io.BytesIO(signature + bytes(1024))) as tar, tempfile.TemporaryDirectory() as tmp:
            for m in tar:
                if not m.isfile():
                    continue
                name_parts = m.name.split(".", 3)
                if len(name_parts) < 4:
                    continue
                key_name = name_parts[3]
                if not key_name or "/" in key_name or key_name in (".", ".."):
                    continue
                algo, key = ("sha256" if ".RSA256." in m.name else "sha1"), keys / key_name
                if not key.is_file():
                    continue
                (Path(tmp) / "sig").write_bytes(tar.extractfile(m).read())
                if subprocess.run(["openssl", "dgst", "-" + algo, "-verify", key, "-signature", f"{tmp}/sig"],
                                  input=body, capture_output=True).returncode == 0:
                    return key.name
        return None
    listed = {}
    for index in indexes:
        parts = segments(index.read_bytes())
        key = signed(parts[0][1], b"".join(p[0] for p in parts[1:]))
        require(key, f"{index} is not signed by a trusted key")
        with tarfile.open(fileobj=io.BytesIO(b"".join(p[1] for p in parts[1:]))) as tar:
            for line in tar.extractfile("APKINDEX").read().decode().splitlines():
                if line.startswith("C:Q1"):
                    listed[line[4:]] = f"index signed by {key}"
    for name, digest in pins().items():
        raw = (directory / name).read_bytes()
        require(hashlib.sha256(raw).hexdigest() == digest, f"{name} is not the pinned file")
        parts = segments(raw)
        control = parts[1][0]
        with tarfile.open(fileobj=io.BytesIO(parts[1][1] + bytes(1024))) as tar:
            info = tar.extractfile(".PKGINFO").read().decode()
        data = hashlib.sha256(b"".join(p[0] for p in parts[2:])).hexdigest()
        require(f"datahash = {data}\n" in info, f"{name}: contents do not match its own checksum")
        origin = signed(parts[0][1], control) or listed.get(base64.b64encode(hashlib.sha1(control).digest()).decode())
        require(origin, f"{name}: no trusted signature")
        print(f"{name}: {origin}")


def needed(data):
    with tempfile.NamedTemporaryFile() as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["readelf", "-d", f.name], capture_output=True, text=True, check=True).stdout
    return re.findall(r"\(NEEDED\).*\[(.*)\]", out)


def programs(directory):
    """The chosen programs, the libraries they need, and their data files."""
    files, tree = package_files(directory), {}
    sonames = {Path(p).name: p for p in files if p.startswith("usr/lib/") and ".so" in p}

    def add(path):
        require(path in files, f"no pinned package has {path}")
        if path in tree:
            return
        mode, data = tree[path] = files[path]
        if stat.S_ISLNK(mode):
            target = merged(data.lstrip("/") if data.startswith("/") else str(Path(path).parent / data))
            add(str(Path("/", target).resolve().relative_to("/")))
        elif data[:4] == b"\x7fELF":
            for name in needed(data):
                require(name in sonames, f"no pinned package has {name}, needed by {path}")
                add(sonames[name])

    for path in [f"usr/bin/{name}" for name in PROGRAMS] + [UDEVD]:
        add(path)
    add("usr/lib/ld-musl-aarch64.so.1")
    for pattern in DATA:
        found = fnmatch.filter(files, pattern)
        require(found, f"no pinned package has {pattern}")
        for path in found:
            add(path)
    for name in APPLETS:
        require(f"usr/bin/{name}" not in tree, f"{name} is both an applet and a program")
        tree[f"usr/bin/{name}"] = (stat.S_IFLNK | 0o777, "busybox")
    for name in LINKS:
        tree[name] = (stat.S_IFLNK | 0o777, LINKS[name])
    for name in MOUNTS:
        tree[name] = (stat.S_IFDIR | 0o755, b"")
    for name, path, mode in (("early", "ryu/early", 0o755), ("lib.sh", "ryu/lib.sh", 0o644),
                             ("unl0kr.conf", "etc/unl0kr.conf", 0o644)):
        tree[path] = (stat.S_IFREG | mode, (HERE / name).read_bytes())
    for name in UNITS:
        tree[f"ryu/units/{name}"] = (stat.S_IFREG | 0o644, (UNITS_FROM / name).read_bytes())
    return tree


# --- kernel modules -----------------------------------------------------------------------

def module_paths(hw):
    """Module files in the order of modules.list, each after everything it needs."""
    key = lambda name: Path(name).name.removesuffix(".ko").replace("-", "_")     # noqa: E731
    modules = next((hw / "usr/lib/modules").glob("*/modules.dep")).parent
    depends = {}
    for line in (modules / "modules.dep").read_text().splitlines():
        path, _, rest = line.partition(":")
        depends[key(path)] = (path, [key(d) for d in rest.split()])
    names = [key(n) for line in (HERE / "modules.list").read_text().splitlines()
             if not line.startswith("#") for n in line.split()]
    order = []

    def add(name, chain=()):
        require(name in depends, f"no module {name}")
        require(name not in chain, f"module loop at {name}")
        if name in order:
            return
        # modules.dep lists the deepest dependency last.
        for d in reversed(depends[name][1]):
            add(d, (*chain, name))
        order.append(name)
    for name in names:
        add(name)
    return modules, [depends[n][0] for n in order]


def recovery_lists(modules, order):
    """What Android's loader (libmodprobe) needs when recovery is started from slot b, where its own
    ramdisk lies on top of this one. Linux itself reads ryu/modules. Recovery loads touch later."""
    key = lambda name: Path(name).name.removesuffix(".ko").replace("-", "_")     # noqa: E731
    names = {key(p): f"/lib/modules/{Path(p).name}" for p in order}
    depends = {}
    for line in (modules / "modules.dep").read_text().splitlines():
        path, _, rest = line.partition(":")
        depends[key(path)] = " ".join(names[key(d)] for d in rest.split()) if key(path) in names else ""
    load = [Path(p).name for p in order if Path(p).name not in TOUCH]
    return {"usr/lib/modules/modules.load.recovery": "".join(f"{n}\n" for n in load).encode(),
            "usr/lib/modules/modules.dep": "".join(f"{names[k]}: {depends[k]}\n" for k in names).encode()}


# --- images -------------------------------------------------------------------------------

def cpio(tree):
    out = bytearray()
    folders = {str(p) for path in tree for p in Path(path).parents if str(p) != "."}
    require(not any(f in tree and not stat.S_ISDIR(tree[f][0]) for f in folders), "a file lies behind a link")
    entries = {**{f: (stat.S_IFDIR | 0o755, b"") for f in folders}, **tree}

    def entry(name, mode, data, number):
        data = data.encode() if isinstance(data, str) else data
        head = (number, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name) + 1, 0)
        out.extend(b"070701" + b"".join(b"%08x" % n for n in head) + name.encode() + b"\0")
        out.extend(bytes(-len(out) % 4) + data)
        out.extend(bytes(-len(out) % 4))
    for number, name in enumerate(sorted(entries), 1):
        entry(name, *entries[name], number)
    entry("TRAILER!!!", 0, b"", 0)
    return bytes(out)


def read_cpio(raw):
    tree, at = {}, 0
    while True:
        require(raw[at:at + 6] == b"070701", "not a newc archive")
        field = [int(raw[at + 6 + 8 * n:at + 14 + 8 * n], 16) for n in range(13)]
        require(field[11] >= 2 and at + 110 + field[11] <= len(raw), "invalid cpio name size")
        require(raw[at + 109 + field[11]] == 0, "unterminated cpio name")
        name = raw[at + 110:at + 109 + field[11]].decode()
        require("\0" not in name and not set(name.split("/")) & {"", ".", ".."}, "noncanonical cpio path")
        start = at + 110 + field[11]
        start += -start % 4
        at = start + field[6]
        at += -at % 4
        require(at <= len(raw), "truncated cpio entry")
        if name == "TRAILER!!!":
            require(not raw[at:].strip(b"\0"), "more than one archive in the ramdisk")
            return tree
        require(name not in tree, f"{name} appears twice")
        tree[name] = (field[1], raw[start:start + field[6]])


def lz4(raw):
    return subprocess.run(["lz4", "-l", "-12", "-c"], input=raw, capture_output=True, check=True).stdout


def build(directory, hw):
    tree = programs(directory)
    modules, order = module_paths(hw)
    for path in order:
        tree[f"usr/lib/modules/{Path(path).name}"] = (stat.S_IFREG | 0o644, (modules / path).read_bytes())
    listing = "".join(f"/usr/lib/modules/{Path(p).name}\n" for p in order)
    require(len(set(listing.split())) == len(order), "two modules with one file name")
    tree["ryu/modules"] = (stat.S_IFREG | 0o644, listing.encode())
    for name, data in recovery_lists(modules, order).items():
        tree[name] = (stat.S_IFREG | 0o644, data)
    init = {"init": (stat.S_IFREG | 0o755, (HERE / "init").read_bytes())}
    return lz4(cpio(tree)), lz4(cpio(init))


def check(vendor, init):
    """What must and must not be in the ramdisks of a finished build."""
    trees = []
    for path in (vendor, init):
        raw = path.read_bytes()
        require(raw[:4] == LZ4_LEGACY, f"{path} is not legacy LZ4")
        trees.append(read_cpio(subprocess.run(["lz4", "-dc"], input=raw, capture_output=True, check=True).stdout))
    tree, stub = trees
    require(stub == {"init": (stat.S_IFREG | 0o755, (HERE / "init").read_bytes())}, "init_boot must hold only slotb-crypt/init")
    require("init" not in tree, "vendor_boot must not have an /init")
    for name, target in LINKS.items():
        require(tree.get(name) == (stat.S_IFLNK | 0o777, target.encode()), f"/{name} must link to {target}")
    names = {Path(n).name for n in tree}
    for name in (*(f"usr/bin/{p}" for p in PROGRAMS), UDEVD, "usr/lib/ld-musl-aarch64.so.1", "etc/unl0kr.conf"):
        require(name in tree, f"vendor_boot has no {name}")
    for name, path, mode in (("early", "ryu/early", 0o755), ("lib.sh", "ryu/lib.sh", 0o644),
                             ("unl0kr.conf", "etc/unl0kr.conf", 0o644)):
        require(tree.get(path) == (stat.S_IFREG | mode, (HERE / name).read_bytes()), f"{path} differs from the source")
    for name in UNITS:
        require(tree.get(f"ryu/units/{name}") == (stat.S_IFREG | 0o644, (UNITS_FROM / name).read_bytes()),
                f"ryu/units/{name} differs from the source")
    for name in FORBIDDEN:
        require(name not in names, f"vendor_boot contains {name}")
    listed = tree["ryu/modules"][1].decode().split()
    require({n for n in names if n.endswith(".ko")} == {Path(n).name for n in listed}, "module list and files differ")
    # Images built before Ryu Recovery have no lists; recovery then can't start from slot b.
    load, dep = (tree.get(f"usr/lib/modules/{n}", (0, None))[1] for n in ("modules.load.recovery", "modules.dep"))
    files = [Path(n).name for n in listed]
    require(load is dep is None or load is not None and dep is not None
            and load.decode().split() == [n for n in files if n not in TOUCH]
            and [Path(line.split(":")[0]).name for line in dep.decode().splitlines()] == files,
            "the recovery driver lists do not match the drivers")
    for name in ("msm_drm.ko", "qcom-amoled-regulator.ko", "focaltech_fts.ko", "spi-msm-geni.ko", "qti-fixed-regulator.ko", "ufs_qcom.ko"):
        require(name.replace("_", "-") in {n.replace("_", "-") for n in names}, f"vendor_boot has no {name}")
    print(f"Early boot OK: {len(tree)} files, {len(listed)} modules, no telnet, no login, no second stage")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--packages", type=Path)
    p.add_argument("--kernel", type=Path)
    p.add_argument("--vendor", type=Path)
    p.add_argument("--init", type=Path)
    p.add_argument("--tree", type=Path)
    p.add_argument("--origin", type=Path, nargs="+", metavar=("KEYS", "INDEX"))
    p.add_argument("--check", type=Path, nargs=2, metavar=("VENDOR", "INIT"))
    a = p.parse_args()
    if a.check:
        return check(*a.check)
    require(a.packages, "--packages is required")
    if a.origin:
        return check_origin(a.packages, a.origin[0], a.origin[1:])
    if a.tree:
        subprocess.run(["cpio", "-idm", "--quiet", "--no-absolute-filenames", "-D", a.tree],
                       input=cpio(programs(a.packages)), check=True)
        return None
    require(a.kernel and a.vendor and a.init, "--kernel, --vendor and --init are required")
    vendor, init = build(a.packages, a.kernel)
    a.vendor.write_bytes(vendor)
    a.init.write_bytes(init)
    return check(a.vendor, a.init)


if __name__ == "__main__":
    sys.exit(main())
