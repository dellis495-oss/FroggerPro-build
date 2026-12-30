#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Turn a dual-boot ryu_linux bundle into a solo bundle: Linux alone, inside `userdata`.

  build-solo.py BUNDLE OUT            print the plan
  build-solo.py BUNDLE OUT --build    write OUT (must not exist). Never touches a phone.

On a phone without a `ryu_linux` partition, early boot (slotb-crypt/lib.sh) looks for the nested GPT
in `userdata` and encrypts the root there on the first start. So the phone's partition table stays as Nothing shipped it, the signed
boot images are reused unchanged, and `fastboot -w` gives userdata back to Android.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import ryu_linux_layout as L  # noqa: E402

USERDATA_BLOCKS = 61390842 - 2515528 + 1       # stock sda13, 4 KiB blocks (224.59 GiB)
CHUNK_BLOCKS = L.CHUNK // L.BLOCK
SOLO_BLOCKS = USERDATA_BLOCKS // CHUNK_BLOCKS * CHUNK_BLOCKS   # whole 64 MiB chunks
BOOT_IMAGES = ("boot", "init_boot", "vendor_boot", "dtbo", "pvmfw", "recovery",
               "vbmeta", "vbmeta_system", "vbmeta_vendor")
SOLO_STARTUP = b"\nSOLO_NAME=userdata "    # slotb-crypt/lib.sh
ANDROID_SWITCH = (                             # would boot an empty slot a
    "/usr/libexec/froggerpro-switch-android",
    "/usr/libexec/ryu-start-recovery",
    "/usr/bin/ryu-android-confirm",
    "/usr/share/applications/org.froggerpro.bootandroid.desktop",
    # The quick settings button: Phosh, then Plasma Mobile. Each system has one of them.
    "/usr/lib/aarch64-linux-gnu/phosh/plugins/ryu-android.plugin",
    "/usr/lib/aarch64-linux-gnu/phosh/plugins/libphosh-plugin-ryu-android.so",
    "/usr/share/plasma/quicksettings/org.froggerpro.quicksetting.android/metadata.json",
    "/usr/share/plasma/quicksettings/org.froggerpro.quicksetting.android/contents/ui/main.qml",
)


def run(*cmd, ok=(0,)):
    p = subprocess.run([str(c) for c in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    L.require(p.returncode in ok, f"{cmd[0]} failed ({p.returncode}):\n{p.stdout[-2000:]}")
    return p.stdout


def clone_range(src, dst, src_off, length, dst_off):
    """Copy data extents only; XFS shares the blocks instead of duplicating them."""
    sfd, dfd = src.fileno(), dst.fileno()
    pos, end = src_off, src_off + length
    while pos < end:
        try:
            data = os.lseek(sfd, pos, os.SEEK_DATA)
        except OSError:
            break
        if data >= end:
            break
        hole = min(os.lseek(sfd, data, os.SEEK_HOLE), end)
        while data < hole:
            n = os.copy_file_range(sfd, dfd, hole - data, data, dst_off + data - src_off)
            L.require(n > 0, "short copy")
            data += n
        pos = hole


def remove_android_switch(root):
    """No Android on a solo phone: drop the switch and the launcher that calls it."""
    for path in ANDROID_SWITCH:
        run("debugfs", "-w", "-R", f"rm {path}", root)
        L.require("not found" in run("debugfs", "-R", f"stat {path}", root), f"{path} still present")


def require_solo_startup(vendor_boot):
    """Early boot must know that Linux can live in userdata; older images only look for ryu_linux."""
    tool = Path(__file__).resolve().parents[2] / "out/host/linux-x86/bin/unpack_bootimg"
    with tempfile.TemporaryDirectory() as tmp:
        run(tool, "--boot_img", vendor_boot, "--out", tmp)
        packed = sorted(Path(tmp).glob("vendor_ramdisk[0-9]*"))
        L.require(len(packed) == 1, "expected one vendor ramdisk")
        data = subprocess.run(["lz4", "-dc", packed[0]], check=True, stdout=subprocess.PIPE).stdout
    L.require(SOLO_STARTUP in data, "the startup in this image does not support solo phones; build it again")


def product(src):
    """Name the solo bundle after what the source bundle says it is."""
    f = src / "PRODUCT.txt"
    name = f.read_text().splitlines()[0].split(" · ")[0] if f.is_file() else "Linux"
    return f"{name} SOLO (no Android) - FroggerPro\nSource: {src.parent.name}\n"


def set_geometry(blocks):
    L.DISK_BLOCKS, L.DISK_BYTES = blocks, blocks * L.BLOCK
    L.ROOT = (L.ROOT[0], blocks - 6)
    L.ROOT_BLOCKS = L.ROOT[1] - L.ROOT[0] + 1
    L.ROOT_FS_BLOCKS = L.ROOT_BLOCKS - L.LUKS_ROOM // L.BLOCK


def main(argv):
    build = argv[2:] == ["--build"]
    L.require(len(argv) == 2 or build, __doc__)
    src, out = Path(argv[0]).resolve(), Path(argv[1]).resolve()
    print(f"From: {src}\nTo:   {out}\nSize: {SOLO_BLOCKS * L.BLOCK / 2**30:.2f} GiB inside userdata")
    raw = src / "ryu_linux.img"
    for f in [raw, src / "cmdline.txt", *(src / f"{n}.img" for n in BOOT_IMAGES)]:
        L.require(f.is_file() and f.stat().st_size, f"missing {f}")
    words = (src / "cmdline.txt").read_text().split()
    L.require(f"pmos_boot_uuid={L.BOOT_ID}" in words and f"pmos_root_uuid={L.ROOT_ID}" in words,
              "boot command line does not point at these filesystems")
    if not build:
        print("Plan only. Pass --build.")
        return
    L.require(raw.stat().st_size == L.DISK_BYTES, "source image has the wrong size")
    require_solo_startup(src / "vendor_boot.img")
    old_root, old_len = L.ROOT[0] * L.BLOCK, L.ROOT_BLOCKS * L.BLOCK
    part = out.with_name(out.name + ".partial")
    L.require(not out.exists() and not part.exists(), f"{out} or its .partial exists")
    part.mkdir(parents=True)
    set_geometry(SOLO_BLOCKS)

    root = part / "root.ext4"
    with raw.open("rb") as s, root.open("wb") as d:
        d.truncate(old_len)
        clone_range(s, d, old_root, old_len, 0)
    remove_android_switch(root)
    run("e2fsck", "-fy", root, ok=(0, 1))
    os.truncate(root, L.ROOT_BLOCKS * L.BLOCK)
    run("resize2fs", root, L.ROOT_FS_BLOCKS)       # leaves room for the LUKS2 header
    run("e2fsck", "-fn", root)
    print("root filesystem resized and clean", flush=True)

    img = part / "userdata.img"
    start, end = L.gpt_tables(L.DISK_GUID)               # early boot finds p2 by this GUID
    with raw.open("rb") as s, root.open("rb") as r, img.open("wb") as d:
        d.truncate(L.DISK_BYTES)
        boot_off = L.BOOT[0] * L.BLOCK
        clone_range(s, d, boot_off, (L.BOOT[1] - L.BOOT[0] + 1) * L.BLOCK, boot_off)
        clone_range(r, d, 0, L.ROOT_BLOCKS * L.BLOCK, L.ROOT[0] * L.BLOCK)
        d.seek(0)
        d.write(start)
        d.seek((L.DISK_BLOCKS - 5) * L.BLOCK)
        d.write(end)
    with root.open("rb") as r, img.open("rb") as d:
        L.require(L.same_data(r, d, L.ROOT[0] * L.BLOCK), "root copy differs")
    root.unlink()
    Path(f"{img}.chunks").write_text(L.chunk_sums(img))
    L.verify(img)
    chunks = L.write_simg(img, part / "userdata.simg")
    print(f"userdata.simg: {len(chunks)} chunks", flush=True)
    for n in BOOT_IMAGES:
        shutil.copyfile(src / f"{n}.img", part / f"{n}.img")
    shutil.copyfile(src / "cmdline.txt", part / "cmdline.txt")
    (part / "LAYOUT.txt").write_text("solo-userdata\n")
    (part / "PRODUCT.txt").write_text(product(src))
    if (src / "PUBLIC.txt").is_file():
        shutil.copyfile(src / "PUBLIC.txt", part / "PUBLIC.txt")
    names = sorted([f"{n}.img" for n in BOOT_IMAGES] + ["userdata.simg", "userdata.img.chunks"])
    sums = subprocess.run(["sha256sum", *names], cwd=part, check=True, stdout=subprocess.PIPE, text=True)
    (part / "SHA256SUMS").write_text(sums.stdout)
    part.rename(out)
    print(f"Solo bundle complete: {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
