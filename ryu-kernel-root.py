#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Put a new Ryu Linux kernel into the slot B hardware root, without pmbootstrap.

  ryu-kernel-root.py OLD_HW PRODUCT_OUT KERNELS_DIR            check and print the plan
  ryu-kernel-root.py OLD_HW PRODUCT_OUT KERNELS_DIR --build    write KERNELS_DIR/<kernel release>

OLD_HW is a working hardware root (read-only). PRODUCT_OUT is the output of
ryu-linux/build-ryu-kernel.sh. Kernel, initramfs drivers, root drivers, vendor_boot and dtbo all
come from that one build; firmware, tools and the initramfs programs come from OLD_HW.
"""
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

SETS = ("vendor_ramdisk", "vendor_dlkm", "system_dlkm")
PAGE = 4096


def require(ok, message):
    if not ok:
        raise SystemExit(f"STOPPED: {message}")


def pad(data, size):
    return data + b"\0" * (-len(data) % size)


def release_of(root):
    found = [p.name for p in (root / "usr/lib/modules").iterdir() if p.is_dir()]
    require(len(found) == 1, f"expected one kernel in {root}, found {found}")
    return found[0]


def read_boot(path):
    """Android boot image v0 written by boot-deploy: header page, kernel, ramdisk."""
    raw = path.read_bytes()
    require(raw[:8] == b"ANDROID!", f"{path} is not a boot image")
    ksize, _, rsize, _, second, _, _, page, version, _ = struct.unpack_from("<10I", raw, 8)
    require((version, page, second) == (0, PAGE, 0), "unexpected boot image layout")
    start = PAGE + ksize + (-ksize % PAGE)
    return bytearray(raw[:PAGE]), raw[PAGE:PAGE + ksize], raw[start:start + rsize]


def cpio_entries(data):
    pos = 0
    while True:
        require(data[pos:pos + 6] == b"070701", f"bad cpio header at {pos}")
        fields = [int(data[pos + 6 + i * 8:pos + 14 + i * 8], 16) for i in range(13)]
        name = data[pos + 110:pos + 110 + fields[11] - 1].decode()
        body = (pos + 110 + fields[11] + 3) & ~3
        if name == "TRAILER!!!":
            return
        yield name, fields, data[body:body + fields[6]]
        pos = (body + fields[6] + 3) & ~3


def cpio_pack(entries):
    out = bytearray()
    for name, fields, body in [*entries, ("TRAILER!!!", [0] * 4 + [1] + [0] * 8, b"")]:
        fields = list(fields)
        fields[6], fields[11] = len(body), len(name.encode()) + 1
        out += pad(b"070701" + b"".join(b"%08x" % f for f in fields) + name.encode() + b"\0", 4)
        out += pad(body, 4)
    return bytes(pad(out, 512))


def index(root, release, *extra):
    """Write the driver lists. Android ships 318 drivers in both vendor_ramdisk and vendor_dlkm; the
    initramfs holds the vendor_dlkm copies, so the lists must name those. Without an order depmod picks
    whichever folder it read last."""
    with tempfile.TemporaryDirectory() as config:
        (Path(config) / "ryu.conf").write_text("search vendor_dlkm system_dlkm vendor_ramdisk\n")
        return subprocess.run(["depmod", "-C", config, *extra, "-b", root, release], capture_output=True, text=True)


def swap_initramfs(data, old, new, modules):
    """Same programs and settings, every driver and index replaced by the new kernel's."""
    prefix, out, names = f"usr/lib/modules/{old}", [], []
    for name, fields, body in cpio_entries(data):
        if name == prefix or name.startswith(prefix + "/"):
            rel = name[len(prefix) + 1:]
            source = modules / rel if rel else modules
            require(source.exists(), f"new kernel has no {rel}, which the initramfs needs")
            if source.is_file():
                body = source.read_bytes()
                names.append(rel)
            name = f"usr/lib/modules/{new}" + (f"/{rel}" if rel else "")
        out.append((name, fields, body))
    drivers = {n for n in names if n.endswith(".ko")}
    require(drivers, "the initramfs has no drivers")
    lines = (modules / "modules.dep").read_text().splitlines()
    unlisted = drivers - {line.partition(":")[0] for line in lines}
    require(not unlisted, f"{len(unlisted)} initramfs drivers are not in modules.dep: {sorted(unlisted)[:3]}")
    for line in lines:
        ko, _, deps = line.partition(":")
        missing = set(deps.split()) - drivers if ko in drivers else ()
        require(not missing, f"initramfs driver {ko} now also needs {sorted(missing)}")
    return cpio_pack(out), len(drivers)


def vermagic(ko):
    return subprocess.run(["modinfo", "-F", "vermagic", ko], capture_output=True, text=True,
                          check=True).stdout.split()[0]


def main(argv):
    build = argv[3:] == ["--build"]
    require(len(argv) == 3 or build, __doc__)
    hw, product, kernels = (Path(a).resolve() for a in argv[:3])
    kobj = product / "obj/KERNEL_OBJ"
    old, new = release_of(hw), (kobj / "include/config/kernel.release").read_text().strip()
    require("-ryu-g" in new and not new.endswith("-dirty"), f"{new} is not a clean Ryu Linux kernel")
    require(old != new, f"{hw} already has {new}")
    # The kernel config must be the one that is known to work, apart from compiler probes.
    def config(path):
        return {line for line in path.read_text().splitlines() if re.match(r"(# )?CONFIG_", line)}
    changed = sorted(config(hw / "boot/config-nothing-froggerpro") ^ config(kobj / ".config"))
    print(f"{old}\n  -> {new}\nconfig lines that differ: {len(changed)}")
    print("".join(f"  {line}\n" for line in changed), end="")
    out = kernels / new
    require(not out.exists(), f"{out} exists")
    if not build:
        print("Check only. Pass --build.")
        return
    part = out.with_name(new + ".partial")
    require(not part.exists(), f"{part} exists")
    root = part / "hw"
    (root / "boot").mkdir(parents=True)
    for rel in ("usr/bin/qbootctl", "usr/lib/ld-musl-aarch64.so.1", "etc/fstab", "boot/initramfs-extra",
                *(f"usr/sbin/{n}.sh" for n in ("msm-firmware-loader", "msm-firmware-loader-unpack")),
                *(f"usr/lib/systemd/system/{n}.service" for n in ("msm-firmware-loader", "msm-firmware-loader-unpack"))):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(hw / rel, root / rel)
    (root / "lib").symlink_to("usr/lib")
    shutil.copytree(hw / "usr/lib/firmware", root / "usr/lib/firmware", symlinks=True)

    modules = root / "usr/lib/modules" / new
    for name in SETS:
        (modules / name).mkdir(parents=True)
        for ko in (product / name / "lib/modules").rglob("*.ko"):
            shutil.copyfile(ko, modules / name / ko.name)
    for name in ("modules.order", "modules.builtin", "modules.builtin.modinfo"):
        shutil.copyfile(kobj / name, modules / name)
    files = sorted(modules.rglob("*.ko"))
    bad = [ko.name for ko in files if vermagic(ko) != new]
    require(not bad, f"{len(bad)} drivers are from another build: {bad[:5]}")
    before = {p.relative_to(hw / "usr/lib/modules" / old) for p in (hw / "usr/lib/modules" / old).rglob("*.ko")}
    now = {p.relative_to(modules) for p in files}
    print(f"drivers: {len(now)}, gone: {sorted(map(str, before - now))}, added: {sorted(map(str, now - before))}")
    require(not before - now, "drivers disappeared")
    report = index(root, new, "-e", "-F", kobj / "System.map")
    unresolved = [line for line in report.stderr.splitlines() if "unknown symbol" in line]
    require(report.returncode == 0 and not unresolved, f"depmod: {report.stderr[-1500:]}")

    header, _, ramdisk = read_boot(hw / "boot/boot.img")
    plain = subprocess.run(["zstd", "-dc"], input=ramdisk, capture_output=True, check=True).stdout
    require(list(cpio_entries(plain)) == list(cpio_entries(cpio_pack(cpio_entries(plain)))), "cpio round trip")
    cpio, count = swap_initramfs(plain, old, new, modules)
    ramdisk = subprocess.run(["zstd", "-19", "-T0", "-c"], input=cpio, capture_output=True, check=True).stdout
    kernel = (kobj / "arch/arm64/boot/Image").read_bytes()
    require(new.encode() in kernel, "kernel Image has another release")
    struct.pack_into("<I", header, 8, len(kernel))
    struct.pack_into("<I", header, 16, len(ramdisk))
    header[576:608] = b"\0" * 32             # id hash of the old contents; nothing reads it
    (root / "boot/boot.img").write_bytes(bytes(header) + pad(kernel, PAGE) + pad(ramdisk, PAGE))
    shutil.copyfile(kobj / ".config", root / "boot/config-nothing-froggerpro")
    print(f"initramfs: {count} drivers replaced, {len(ramdisk)} bytes")
    for name in ("vendor_boot", "dtbo"):
        shutil.copyfile(product / f"{name}.img", part / f"{name}.img")
    names = ("hw/boot/boot.img", "hw/boot/initramfs-extra", "vendor_boot.img", "dtbo.img",
             f"hw/usr/lib/modules/{new}/modules.dep")
    sums = subprocess.run(["sha256sum", *names], cwd=part, check=True, capture_output=True, text=True).stdout
    (part / "SHA256SUMS").write_text(sums)
    part.rename(out)
    print(f"Kernel root: {out}\n{sums}", end="")


if __name__ == "__main__":
    main(sys.argv[1:])
