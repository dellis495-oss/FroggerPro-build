#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Checks a Ryu Recovery image before it may go on a phone. Reads files only.

Usage: check-ryu-recovery.py [recovery.img] [--boot boot.img] [--out <product out>] [--vendor-boot img]...
By default: the build's own images, and the vendor_boot of the newest Linux build in local-builds.
"""
import argparse
import hashlib
from pathlib import Path
import re
import subprocess
import sys
import tempfile

FB = Path(__file__).resolve().parent
TOP = FB.parent
BIN = TOP / "out/host/linux-x86/bin"
RECOVERY = TOP / "device/nothing/FroggerPro/recovery"
MAX_SIZE = 49 * 1024 * 1024  # what the partition held before

SAME_FILES = {
    "system/bin/kaeru-burn-wipe.sh": ("Burn script", RECOVERY / "kaeru-burn-wipe.sh"),
    "system/etc/init/init.recovery.kaeru-burn.rc": ("Burn start file", RECOVERY / "init.recovery.kaeru-burn.rc"),
    "system/bin/kaeru-linux-wipe.sh": ("Linux wipe script", RECOVERY / "ryu/kaeru-linux-wipe.sh"),
    "system/etc/init/init.recovery.ryu.rc": ("start file", RECOVERY / "ryu/init.recovery.ryu.rc"),
    **{f"res/ryu/{n}": (n, RECOVERY / "ryu/res" / n)
       for n in ("Barlow-Medium.ttf", "Barlow-Bold.ttf", "Barlow-OFL.txt", "RobotoMono-Medium.ttf", "RobotoMono-OFL.txt", "home.png")},
}
OTHER_NAMES = re.compile(rb"(?<![a-z])(aera|orangefox|twrp)(?![a-z])", re.I)
FORBIDDEN = re.compile(r"keymint|keymaster|gatekeeper|libEGL|libGLES|adreno|kgsl|vulkan", re.I)
# What the scripts and screens need from the security policy: type, class, right.
NEEDS = [("sysfs", "file", "read"), ("sysfs_block", "lnk_file", "read"), ("sysfs_block", "dir", "search"),
         ("userdata_block_device", "blk_file", "write"), ("metadata_block_device", "blk_file", "write"),
         ("misc_block_device", "blk_file", "write"), ("block_device", "blk_file", "write"),
         ("pstorefs", "file", "read"), ("pstorefs", "dir", "search"), ("input_device", "chr_file", "read"),
         ("graphics_device", "chr_file", "ioctl"), ("labeledfs", "filesystem", "mount"),
         ("vfat", "filesystem", "mount"), ("vfat", "file", "write"), ("vfat", "dir", "add_name"),
         ("exfat", "filesystem", "mount"), ("exfat", "file", "write"), ("exfat", "dir", "add_name")]


def names_another_recovery(data):
    """True if one of the names stands in readable text, not in chance bytes of a program."""
    for m in OTHER_NAMES.finditer(data):
        a, b = m.span()
        if data[a - 1:a] in (b"", b"\0") and data[b:b + 1] in (b"", b"\0"):
            return True
        run_of_text = re.search(rb"[\t -~]*\Z", data[max(0, a - 40):a])[0] + re.match(rb"[\t -~]*", data[b:b + 40])[0]
        if len(run_of_text) >= 4:
            return True
    return False


def run(*cmd):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True).stdout


def unpack(img, folder):
    text = run(BIN / "unpack_bootimg", "--boot_img", img, "--out", folder).decode()
    return dict(l.strip().partition(": ")[::2] for l in text.splitlines())


def ramdisk(path):
    """Every entry by name; like the kernel, the last copy wins."""
    data = subprocess.run([BIN / "lz4", "-dc", path], check=True, capture_output=True).stdout
    files, pos = {}, 0
    while (pos := data.find(b"070701", pos)) >= 0:
        h = data[pos:pos + 110]
        if len(h) < 110:
            break
        mode, size, namesize = int(h[14:22], 16), int(h[54:62], 16), int(h[94:102], 16)
        name = data[pos + 110:pos + 109 + namesize].decode(errors="replace").removeprefix("./")
        body = (pos + 110 + namesize + 3) & ~3
        if name != "TRAILER!!!":
            files[name] = (mode, data[body:body + size])
        pos = (body + size + 3) & ~3
    return files


def props(data):
    lines = (l.split("=", 1) for l in data.decode(errors="replace").splitlines() if "=" in l and l[0] != "#")
    out = {}
    for k, v in lines:
        out.setdefault(k.strip(), v.strip())  # ro.* keeps its first value
    return out


def avb(img):
    d = {}
    for line in run(BIN / "avbtool", "info_image", "--image", img).decode().splitlines():
        k, _, v = line.partition(":")
        d.setdefault(k.strip(), v.strip())
    return d


def version(s):
    return tuple(int(x) for x in re.findall(r"\d+", s or ""))


def vermagic(ko):
    return run("modinfo", "-F", "vermagic", ko).split()[0].decode()


class Policy:
    """Answers 'may this program do that' from a policy written out as CIL."""

    def __init__(self, cil):
        self.members, self.rules = {}, []
        for line in cil.splitlines():
            if m := re.match(r"\(allow (\S+) (\S+) \((\S+) \(([^)]*)\)\)\)", line):
                self.rules.append((m[1], m[2], m[3], m[4].split()))
            elif m := re.match(r"\(typeattributeset (\S+) \(([^()]*)\)\s*\)", line):
                self.members.setdefault(m[1], set()).update(m[2].split())

    def allows(self, who, what, cls, right):
        def fits(t, name):
            return t == name or name in self.members.get(t, ())
        return any(c == cls and right in r and fits(a, who) and fits(b, what) for a, b, c, r in self.rules)


def policy_allows(policy, *needs):
    with tempfile.TemporaryDirectory() as t:
        (Path(t) / "policy").write_bytes(policy)
        run(BIN / "checkpolicy", "-bM", Path(t) / "policy", "-C", "-o", Path(t) / "cil")
        p = Policy((Path(t) / "cil").read_text())
    return all(p.allows("recovery", *n) for n in needs)


def problems(rec, boot, out, vendor_boots):
    bad = []
    rec, boot, out = Path(rec), Path(boot), Path(out)
    for label, path in (
        ("recovery image", rec),
        ("boot image", boot),
        ("system build.prop", out / "system/build.prop"),
        ("vendor build.prop", out / "vendor/build.prop"),
    ):
        if not path.is_file():
            bad.append(f"{label} missing: {path}")
    if bad:
        return bad
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        # Signature, size and rollback index.
        a, b = avb(rec), avb(boot)
        (t / "recovery.img").symlink_to(Path(rec).resolve())  # avbtool goes by the partition's name
        if subprocess.run([BIN / "avbtool", "verify_image", "--image", t / "recovery.img"], capture_output=True).returncode:
            bad.append("the image does not match its own signature")
        if a.get("Public key (sha1)") != b.get("Public key (sha1)"):
            bad.append("signed with another key than boot.img")
        if (a.get("Rollback Index"), a.get("Flags")) != (b.get("Rollback Index"), "0"):
            bad.append(f"rollback index {a.get('Rollback Index')} / flags {a.get('Flags')}, boot.img has {b.get('Rollback Index')}")
        size = int(a.get("Original image size", "0").split()[0])
        if not 0 < size < MAX_SIZE:
            bad.append(f"{size} bytes, the limit is {MAX_SIZE}")

        # Versions: KeyMint must never see a newer one than the ROM's (/data could not be opened again).
        head, boot_head = unpack(rec, t / "rec"), unpack(boot, t / "boot")
        for k in ("os version", "os patch level"):
            if not version(head.get(k)) or version(head[k]) > version(boot_head.get(k)):
                bad.append(f"{k} {head.get(k)}, boot.img has {boot_head.get(k)}")
        if head.get("kernel_size", head.get("kernel size")) != "0":
            bad.append("there is a kernel inside; recovery must use the one in boot")
        files = ramdisk(t / "rec/ramdisk")
        p = props(files.get("prop.default", (0, b""))[1])
        for k, part in (("ro.build.version.release", "system"), ("ro.build.version.security_patch", "system"),
                        ("ro.vendor.build.security_patch", "vendor")):
            rom = props((Path(out) / part / "build.prop").read_bytes()).get(k)
            if not version(p.get(k)) or not version(rom) or version(p[k]) > version(rom):
                bad.append(f"{k} is {p.get(k)}, the ROM has {rom}")
        for k, v in (("ro.debuggable", "0"), ("ro.adb.secure.recovery", "0")):
            if p.get(k) != v:
                bad.append(f"{k} is {p.get(k)}, not {v}")

        # Content.
        for name, (what, source) in SAME_FILES.items():
            mode, data = files.get(name, (0, None))
            if data != source.read_bytes():
                bad.append(f"{what} ({name}) is missing or differs from the source")
            elif name.endswith(".sh") and not mode & 0o100:
                bad.append(f"{name} is not executable")
        for name, (mode, data) in files.items():
            same = name in SAME_FILES  # compared above
            if names_another_recovery(name.encode()) or (not same and names_another_recovery(data)):
                bad.append(f"{name} names another recovery")
            if FORBIDDEN.search(name):
                bad.append(f"{name} must not be in this recovery")
        if any(n.split("/")[0] in ("lib", "usr") for n in files):
            bad.append("a lib or usr folder would hide the drivers of vendor_boot")
        key = files.get("res/ryu/avb.bin", (0, b""))[1]
        if hashlib.sha1(key).hexdigest() != b.get("Public key (sha1)"):
            bad.append("the key inside, for checking boot partitions, is not the one that signed boot.img")
        if "system/bin/ryu-slot" not in files:
            bad.append("ryu-slot is missing")
        if b"Ryu Recovery" not in files.get("system/lib64/librecovery_ui_ext.so", (0, b""))[1]:
            bad.append("librecovery_ui_ext.so does not hold our screens (TARGET_RECOVERY_UI_LIB?)")
        if "sepolicy" not in files or not policy_allows(files["sepolicy"][1], *NEEDS):
            bad.append("the security policy lacks a right that Burn, the Linux wipe, Rescue or Tools needs")

        # Drivers: from the vendor_boot of whichever slot started recovery.
        for i, vb in enumerate(vendor_boots):
            if not Path(vb).exists():
                bad.append(f"{vb} does not exist; name the image of each slot with --vendor-boot")
                continue
            unpack(vb, t / f"vb{i}")
            mods = {}
            for part in sorted((t / f"vb{i}").glob("vendor_ramdisk[0-9]*")) or [t / f"vb{i}/vendor_ramdisk"]:
                tree = ramdisk(part)
                lib = "usr/lib" if tree.get("lib", (0, b""))[1] == b"usr/lib" else "lib"
                mods |= {Path(n).name: d for n, (_, d) in tree.items() if n.startswith(f"{lib}/modules/")}
            seen = {}
            for m in ("msm_drm.ko", "qts.ko", "focaltech_fts.ko"):
                if m in mods:
                    (t / m).write_bytes(mods[m])
                    seen[m] = vermagic(t / m)
            if len(seen) != 3 or len(set(seen.values())) != 1 or not {"modules.load.recovery", "modules.dep"} <= mods.keys():
                lists = sorted(n for n in mods if n.startswith("modules."))
                bad.append(f"recovery can't load drivers from {vb}: drivers {seen}, lists {lists}")
    return bad


def newest_linux():
    """The packed image that slot B gets, not the kernel build's own: its layout is different."""
    images = [p for p in FB.glob("local-builds/*/*/vendor_boot.img") if not p.parent.name.endswith(".partial")
              and (p.parent / "ryu_linux.simg").exists()]
    return max(images, key=lambda p: p.stat().st_mtime, default=Path("(no Linux build in local-builds)"))


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("image", nargs="?", type=Path)
    a.add_argument("--boot", type=Path)
    a.add_argument("--out", type=Path, default=TOP / "out/target/product/FroggerPro")
    a.add_argument("--vendor-boot", type=Path, action="append")
    o = a.parse_args()
    image = o.image or o.out / "recovery.img"
    bad = problems(image, o.boot or o.out / "boot.img", o.out, o.vendor_boot or [o.out / "vendor_boot.img", newest_linux()])
    for b in bad:
        print(f"FAIL {b}")
    if not bad:
        print(f"OK {image}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
