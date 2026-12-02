#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Add stock blobs to vendor/nothing/FroggerPro the way extract-utils would.

Usage: python3 -I frogger-build/add-stock-blobs.py <file-list> <section-title>

For every path in the list (relative to a partition root, e.g. system_ext/lib64/foo.so):
  * copy stock-dump-261021/<path> to vendor/nothing/FroggerPro/proprietary/<path>
  * append <path> to device/nothing/FroggerPro/proprietary-files.txt
  * .so / bin            -> cc_prebuilt_library_shared / cc_prebuilt_binary (shared_libs = NEEDED)
  * .apk                 -> android_app_import (platform cert, like the existing imports)
  * .jar                 -> dex_import
  * etc/vintf/manifest/* -> prebuilt_etc_xml
  * everything else      -> PRODUCT_COPY_FILES
Modules are appended to vendor/nothing/FroggerPro/Android.bp and listed in a new
PRODUCT_PACKAGES block in FroggerPro-vendor.mk. Idempotent: paths already listed are skipped.
"""
import json, os, re, shutil, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STOCK = os.path.join(ROOT, "stock-dump-261021")
VDIR = os.path.join(ROOT, "vendor/nothing/FroggerPro")
BP = os.path.join(VDIR, "Android.bp")
MK = os.path.join(VDIR, "FroggerPro-vendor.mk")
PFT = os.path.join(ROOT, "device/nothing/FroggerPro/proprietary-files.txt")
MODINFO = os.path.join(ROOT, "out/target/product/FroggerPro/module-info.json")
READELF = sorted(
    p for p in (os.path.join(ROOT, "prebuilts/clang/host/linux-x86", d, "bin/llvm-readelf")
                for d in os.listdir(os.path.join(ROOT, "prebuilts/clang/host/linux-x86"))
                if d.startswith("clang-"))
    if os.path.exists(p))[-1]

PART_FLAG = {"vendor": "soc_specific", "odm": "device_specific",
             "system_ext": "system_ext_specific", "product": "product_specific", "system": None}
COPY_VAR = {"vendor": "$(TARGET_COPY_OUT_VENDOR)", "odm": "$(TARGET_COPY_OUT_ODM)",
            "system_ext": "$(TARGET_COPY_OUT_SYSTEM_EXT)", "product": "$(TARGET_COPY_OUT_PRODUCT)",
            "system": "$(TARGET_COPY_OUT_SYSTEM)"}


def side(part):
    return "vendor" if part in ("vendor", "odm") else "system"


def is_elf(p):
    with open(p, "rb") as f:
        return f.read(4) == b"\x7fELF"


def needed(p):
    out = subprocess.run([READELF, "-d", p], capture_output=True, text=True).stdout
    return re.findall(r"\(NEEDED\).*\[(.*)\]", out)


def parse_existing_bp(text):
    """Map (filename, side) -> module name for existing prebuilt libs, and collect all names."""
    names, libmap = set(), {}
    for m in re.finditer(r"^(\w+) \{\n(.*?)^\}", text, re.S | re.M):
        body = m.group(2)
        nm = re.search(r'^\s+name: "([^"]+)"', body, re.M)
        if not nm:
            continue
        names.add(nm.group(1))
        if m.group(1) != "cc_prebuilt_library_shared":
            continue
        src = re.search(r'"proprietary/([^"]+\.so)"', body)
        if not src:
            continue
        part = src.group(1).split("/")[0]
        fname = os.path.basename(src.group(1))
        sides = {side(part)}
        if "vendor_available: true" in body:
            sides |= {"vendor", "system"}
        for s in sides:
            libmap.setdefault((fname, s), nm.group(1))
    return names, libmap


def main():
    lst, title = sys.argv[1], sys.argv[2]
    paths = [l.strip() for l in open(lst) if l.strip() and not l.startswith("#")]
    bp_text = open(BP).read()
    existing_names, libmap = parse_existing_bp(bp_text)
    exported = set(json.load(open(MODINFO)).keys())
    pft_lines = set(l.strip() for l in open(PFT))
    paths = [p for p in paths if p not in pft_lines]
    if not paths:
        print("nothing to add")
        return

    # Pick module names for the new prebuilts first, so NEEDED can resolve to them.
    newname, taken = {}, set(existing_names) | exported
    base_count = {}
    for p in paths:
        b = os.path.basename(p)
        base_count[b] = base_count.get(b, 0) + 1
    for p in paths:
        part, b = p.split("/")[0], os.path.basename(p)
        stem = re.sub(r"\.(so|apk|jar)$", "", b)
        if "/etc/vintf/manifest/" in p:
            stem = b
        name = stem
        if name in taken or base_count[b] > 1 and part != "vendor":
            name = f"{stem}_{part}"
        taken.add(name)
        newname[p] = (name, stem)
        if b.endswith(".so"):
            libmap[(b, side(part))] = name

    modules, copies, packages = [], [], []
    for p in paths:
        part, b = p.split("/")[0], os.path.basename(p)
        src = os.path.join(STOCK, p)
        dst = os.path.join(VDIR, "proprietary", p)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy2(src, dst)
        name, stem = newname[p]
        flag = PART_FLAG[part]
        flag_line = f"    {flag}: true,\n" if flag else ""
        stem_line = f'    stem: "{stem}",\n' if name != stem else ""
        rel = "proprietary/" + p
        if (b.endswith(".so") or "/bin/" in p) and is_elf(src):
            libs = []
            for n in needed(src):
                libs.append(libmap.get((n, side(part)), n[:-3] if n.endswith(".so") else n))
            libs_txt = "".join(f'                "{l}",\n' for l in libs)
            if b.endswith(".so"):
                modules.append(
                    f'cc_prebuilt_library_shared {{\n    name: "{name}",\n{stem_line}    owner: "nothing",\n'
                    f'    strip: {{\n        none: true,\n    }},\n    target: {{\n        android_arm64: {{\n'
                    f'            srcs: [\n                "{rel}",\n            ],\n'
                    f'            shared_libs: [\n{libs_txt}            ],\n        }},\n    }},\n'
                    f'    compile_multilib: "64",\n    prefer: true,\n{flag_line}}}\n')
            else:
                hw = '    relative_install_path: "hw",\n' if "/bin/hw/" in p else ""
                modules.append(
                    f'cc_prebuilt_binary {{\n    name: "{name}",\n{stem_line}    owner: "nothing",\n'
                    f'    target: {{\n        android_arm64: {{\n            srcs: [\n                "{rel}",\n'
                    f'            ],\n            shared_libs: [\n{libs_txt}            ],\n        }},\n    }},\n'
                    f'    compile_multilib: "64",\n    strip: {{\n        none: true,\n    }},\n'
                    f'    prefer: true,\n{hw}{flag_line}}}\n')
            packages.append(name)
        elif b.endswith(".apk"):
            priv = "    privileged: true,\n" if "/priv-app/" in p else ""
            modules.append(
                f'android_app_import {{\n    name: "{name}",\n    owner: "nothing",\n    apk: "{rel}",\n'
                f'    certificate: "platform",\n    dex_preopt: {{\n        enabled: false,\n    }},\n'
                f'{priv}{flag_line}}}\n')
            packages.append(name)
        elif b.endswith(".jar"):
            modules.append(
                f'dex_import {{\n    name: "{name}",\n    owner: "nothing",\n    jars: [\n        "{rel}",\n'
                f'    ],\n{flag_line}}}\n')
            packages.append(name)
        elif "/etc/vintf/manifest/" in p:
            modules.append(
                f'prebuilt_etc_xml {{\n    name: "{name}",\n    owner: "nothing",\n    src: "{rel}",\n'
                f'    filename_from_src: true,\n    sub_dir: "vintf/manifest",\n{flag_line}}}\n')
            packages.append(name)
        else:
            dest = COPY_VAR[part] + "/" + p.split("/", 1)[1]
            copies.append(f"vendor/nothing/FroggerPro/proprietary/{p}:{dest}")

    with open(BP, "a") as f:
        f.write(f"\n// {title}\n")
        for m in modules:
            f.write("\n" + m)
    with open(MK, "a") as f:
        f.write(f"\n# {title}\n")
        if copies:
            f.write("PRODUCT_COPY_FILES += \\\n" + " \\\n".join("    " + c for c in copies) + "\n")
        if packages:
            f.write("\nPRODUCT_PACKAGES += \\\n" + " \\\n".join("    " + n for n in packages) + "\n")
    with open(PFT, "a") as f:
        f.write(f"\n# {title}\n" + "\n".join(paths) + "\n")
    print(f"added {len(paths)} files: {len(modules)} modules, {len(copies)} copy rules")
    renamed = [(p, n) for p, (n, s) in newname.items() if n != s]
    for p, n in renamed:
        print(f"  renamed {p} -> module {n}")


if __name__ == "__main__":
    main()
