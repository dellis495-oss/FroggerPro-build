# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Packing and checking Ryu Recovery, with small stand-in images and a throwaway key."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess

import pytest

FB = Path(__file__).resolve().parents[1]
TOP = FB.parent
RYU = TOP / "device/nothing/FroggerPro/recovery/ryu"
BIN = TOP / "out/host/linux-x86/bin"
pytestmark = pytest.mark.skipif(not (BIN / "avbtool").exists(), reason="needs the tree's host tools")

spec = importlib.util.spec_from_file_location("check_ryu", FB / "check-ryu-recovery.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

PROPS = ("ro.build.version.release=17\nro.build.version.security_patch=2026-12-01\n"
         "ro.vendor.build.security_patch=2026-04-05\nro.debuggable=0\nro.adb.secure=1\n")
KREL = {"android": "6.6.143-android", "linux": "6.6.167-linux"}


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, **kw).stdout


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    d = tmp_path_factory.mktemp("keys")
    for n in ("a", "b"):
        run("openssl", "genrsa", "-out", d / f"{n}.pem", "2048")
    return d


@pytest.fixture
def phone(tmp_path, monkeypatch, keys):
    """A recovery root as the build leaves it, the ROM's props, and both slots' driver folders."""
    root = tmp_path / "root"
    for d in ("system/bin", "system/etc/init", "system/lib64", "lib/modules", "res/images"):
        (root / d).mkdir(parents=True)
    (root / "lib/modules/msm_drm.ko").write_bytes(b"old driver")
    (root / "prop.default").write_text(PROPS)
    (root / "default.prop").symlink_to("prop.default")
    (root / "sepolicy").write_bytes(b"policy")
    (root / "system/bin/ryu-slot").write_bytes(b"\x7fELF")
    (root / "system/lib64/librecovery_ui_ext.so").write_bytes(b"\x7fELF Ryu Recovery\0")
    run(BIN / "avbtool", "extract_public_key", "--key", keys / "a.pem", "--output", tmp_path / "key.bin")
    for part in ("system", "vendor"):
        (tmp_path / part).mkdir()
        (tmp_path / part / "build.prop").write_text(PROPS)
    monkeypatch.setattr(check, "vermagic", lambda f: Path(f).read_text().split()[1])
    monkeypatch.setattr(check, "policy_allows", lambda policy, *q: True)
    return tmp_path


def lz4(data):
    return subprocess.run([BIN / "lz4", "-l", "-c"], input=data, check=True, capture_output=True).stdout


def cpio(folder):
    return run(BIN / "mkbootfs", folder)


def vendor_boot(phone, name, touch=None, lists=("modules.load.recovery", "modules.dep")):
    root = phone / f"vr-{name}"
    shutil.rmtree(root, ignore_errors=True)
    if name == "linux":  # as slotb-crypt/ramdisk.py makes it
        (root / "usr/lib/modules").mkdir(parents=True)
        (root / "lib").symlink_to("usr/lib")
    else:
        (root / "lib/modules").mkdir(parents=True)
    for m in ("msm_drm", "qts", "focaltech_fts"):
        rel = touch if touch and m != "msm_drm" else KREL[name]
        (root / f"lib/modules/{m}.ko").write_text(f"driver {rel}")
    for n in lists:
        (root / "lib/modules" / n).write_text("msm_drm.ko\n")
    (phone / f"{name}.lz4").write_bytes(lz4(cpio(root)))
    out = phone / f"vendor_boot_{name}.img"
    run(BIN / "mkbootimg", "--header_version", 4, "--vendor_ramdisk", phone / f"{name}.lz4", "--vendor_boot", out)
    return out


def image(phone, name, ramdisk, key, rollback=5, version="17.0.0", spl="2026-12", size=16 << 20, extra=()):
    (phone / "rd.lz4").write_bytes(ramdisk)
    out = phone / f"{name}.img"
    run(BIN / "mkbootimg", "--header_version", 4, "--ramdisk", phone / "rd.lz4", "--os_version", version,
        "--os_patch_level", spl, "--output", out, *extra)
    run(BIN / "avbtool", "add_hash_footer", "--image", out, "--partition_size", size, "--partition_name", name,
        "--key", key, "--algorithm", "SHA256_RSA2048", "--rollback_index", rollback)
    return out


def stage(phone):
    run(RYU / "stage-ramdisk.sh", phone / "root", phone / "stage", phone / "key.bin")
    return phone / "stage"


def problems(phone, keys, key="a", linux_touch=None, **kw):
    size = kw.pop("size", 16 << 20)
    rec = image(phone, "recovery", lz4(cpio(phone / "stage")), keys / f"{key}.pem", size=size, **kw)
    boot = image(phone, "boot", lz4(b""), keys / "a.pem")
    return check.problems(rec, boot, phone, [vendor_boot(phone, "android"), vendor_boot(phone, "linux", linux_touch)])


def test_stage(phone):
    s = stage(phone)
    # Each slot's own vendor_boot brings the drivers. In the Linux one, lib is a link to usr/lib: the
    # kernel would delete it if this ramdisk had even an empty lib folder.
    assert not (s / "lib").exists() and not (s / "usr").exists()
    assert (phone / "root/lib/modules/msm_drm.ko").exists()  # the build's folder is left alone
    for n in ("kaeru-burn-wipe.sh", "kaeru-linux-wipe.sh", "kaeru-recovery-perf.sh"):
        src = next(p for p in (RYU / n, RYU.parent / n) if p.exists())
        assert (s / "system/bin" / n).read_bytes() == src.read_bytes()
        assert os.access(s / "system/bin" / n, os.X_OK)
    assert (s / "system/etc/init/init.recovery.kaeru-burn.rc").exists()
    rc = (s / "system/etc/init/init.recovery.ryu.rc").read_text()
    assert "insmod /lib/modules/qts.ko" in rc and "insmod /lib/modules/focaltech_fts.ko" in rc
    assert {p.name for p in (s / "res/ryu").iterdir()} == {"Barlow-Medium.ttf", "Barlow-Bold.ttf", "Barlow-OFL.txt", "RobotoMono-Medium.ttf",
                                                           "RobotoMono-OFL.txt", "home.png", "avb.bin"}
    assert (s / "prop.default").read_text().count("ro.adb.secure.recovery=0\n") == 1
    stage(phone)  # a second build starts clean
    assert (s / "prop.default").read_text().count("ro.adb.secure.recovery") == 1


def test_good_image(phone, keys):
    stage(phone)
    assert problems(phone, keys) == []


def edit(path, old, new):
    text = path.read_text()
    assert old in text
    path.write_text(text.replace(old, new))


BREAK = {
    "Burn script": lambda s: edit(s / "system/bin/kaeru-burn-wipe.sh", "discard", "discarx"),
    "Burn start file": lambda s: (s / "system/etc/init/init.recovery.kaeru-burn.rc").unlink(),
    "Linux wipe script": lambda s: edit(s / "system/bin/kaeru-linux-wipe.sh", "refuse", "refusx"),
    "leftover name": lambda s: (s / "res/readme").write_text("made with AERA"),
    "leftover path": lambda s: (s / "system/bin/twrp").write_bytes(b""),
    "KeyMint": lambda s: (s / "system/lib64/libkeymint.so").write_bytes(b""),
    "graphics driver": lambda s: (s / "system/lib64/libEGL_adreno.so").write_bytes(b""),
    "own drivers": lambda s: ((s / "lib/modules").mkdir(parents=True), (s / "lib/modules/x.ko").write_bytes(b"")),
    "screens": lambda s: (s / "system/lib64/librecovery_ui_ext.so").write_bytes(b"stock"),
    "font": lambda s: (s / "res/ryu/Barlow-Bold.ttf").unlink(),
    "checking key": lambda s: (s / "res/ryu/avb.bin").write_bytes(b"other"),
    "slot tool": lambda s: (s / "system/bin/ryu-slot").unlink(),
    "newer patch level": lambda s: edit(s / "prop.default", "2026-12-01", "2099-12-31"),
    "newer Android": lambda s: edit(s / "prop.default", "release=17", "release=99"),
    "debug build": lambda s: edit(s / "prop.default", "ro.debuggable=0", "ro.debuggable=1"),
}


@pytest.mark.parametrize("what", BREAK)
def test_broken_content(phone, keys, what):
    BREAK[what](stage(phone))
    assert len(problems(phone, keys)) == 1


@pytest.mark.parametrize("kw", [dict(key="b"), dict(rollback=6), dict(version="18.0.0"), dict(spl="2027-01"),
                                dict(linux_touch="6.6.143-android")], ids=str)
def test_broken_image(phone, keys, kw):
    stage(phone)
    assert len(problems(phone, keys, **kw)) == 1


def test_no_kernel_inside(phone, keys):
    stage(phone)
    (phone / "kernel").write_bytes(b"kernel" * 1000)
    assert len(problems(phone, keys, extra=("--kernel", phone / "kernel"))) == 1


def test_make_rule_adds_no_kernel():
    """Makefile puts --kernel into INTERNAL_RECOVERYIMAGE_ARGS as soon as a device has its own rule."""
    mk = (TOP / "device/nothing/FroggerPro/bootimg.mk").read_text()
    rule = mk.split("$(INSTALLED_RECOVERYIMAGE_TARGET):", 1)[1]
    assert "$(MKBOOTIMG) --ramdisk" in rule and "$(INTERNAL_RECOVERYIMAGE_ARGS)" not in rule and "--kernel" not in rule


def test_ryu_is_the_only_recovery():
    d = TOP / "device/nothing/FroggerPro"
    assert "FROGGER_RECOVERY := ryu\n" in (d / "BoardConfig.mk").read_text()
    for f in ("bootimg.mk", "BoardConfig.mk", "device.mk"):
        text = (d / f).read_text().lower()
        assert "aera" not in text and "recovery-orangefox" not in text and "prebuilts/recovery" not in text, f


def test_linux_image_without_driver_lists(phone, keys):
    """As built before Ryu Recovery: recovery could not start from the Linux slot."""
    stage(phone)
    rec = image(phone, "recovery", lz4(cpio(phone / "stage")), keys / "a.pem")
    boot = image(phone, "boot", lz4(b""), keys / "a.pem")
    found = check.problems(rec, boot, phone, [vendor_boot(phone, "android"), vendor_boot(phone, "linux", lists=())])
    assert len(found) == 1 and "vendor_boot_linux.img" in found[0]


def test_a_lib_folder_that_would_delete_the_link(phone, keys):
    (stage(phone) / "lib").mkdir()
    assert len(problems(phone, keys)) == 1


def test_too_big(phone, keys):
    (stage(phone) / "res/big").write_bytes(os.urandom(60 << 20).translate(bytes(i | 128 for i in range(256))))  # no letters
    assert len(problems(phone, keys, size=64 << 20)) == 1


def test_changed_after_signing(phone, keys):
    stage(phone)
    boot = image(phone, "boot", lz4(b""), keys / "a.pem")
    rec = image(phone, "recovery", lz4(cpio(phone / "stage")), keys / "a.pem")
    with open(rec, "r+b") as f:
        f.seek(4096 + 200)
        f.write(b"\0\1\2\3")
    assert check.problems(rec, boot, phone, [vendor_boot(phone, "android")])


def test_missing_inputs_report_clean_failures(tmp_path):
    rec = tmp_path / "recovery.img"
    boot = tmp_path / "boot.img"
    out = tmp_path / "out"
    rec.write_bytes(b"rec")
    found = check.problems(rec, boot, out, [])
    assert any("boot image missing" in p for p in found)
    assert any("system build.prop missing" in p for p in found)
    assert any("vendor build.prop missing" in p for p in found)


def test_policy_rights():
    """The real policy question, on a policy small enough to read."""
    cil = "(allow recovery sysfs (file (read open)))\n(typeattributeset disks (userdata misc))\n(allow recovery disks (blk_file (write)))\n"
    p = check.Policy(cil)
    assert p.allows("recovery", "sysfs", "file", "read")
    assert not p.allows("recovery", "sysfs", "file", "write")
    assert p.allows("recovery", "userdata", "blk_file", "write")
    assert not p.allows("recovery", "other", "blk_file", "write")


def test_names_only_count_as_text():
    assert not check.names_another_recovery(b"\xd9g\x03TwRP\xb6\x84")  # chance bytes in a program
    assert not check.names_another_recovery(b"the camera area")
    for text in (b"made with AERA\n", b"\0twrp\0", b"\xff/etc/orangefox.cfg\0"):
        assert check.names_another_recovery(text)


def test_image_may_have_any_file_name(phone, keys):
    stage(phone)
    rec = image(phone, "recovery", lz4(cpio(phone / "stage")), keys / "a.pem")
    boot = image(phone, "boot", lz4(b""), keys / "a.pem")
    other = rec.rename(phone / "ryu-test.img")
    assert check.problems(other, boot, phone, [vendor_boot(phone, "android")]) == []
