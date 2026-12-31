# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Ryu Recovery: the hooks in bootable/recovery, and that the saved patch matches them."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

TOP = Path(__file__).resolve().parents[2]
REC = TOP / "bootable/recovery"
RYU = TOP / "device/nothing/FroggerPro/recovery/ryu"
PATCH = TOP / "patches/0036-recovery-ryu-hooks.patch"
PATCHED = ["Android.bp", "fastboot/fastboot.cpp", "fuse_sideload/fuse_sideload.cpp", "install/install.cpp", "recovery.cpp", "recovery_main.cpp",
           "recovery_ui/include/recovery_ui/device.h",
           "recovery_ui/screen_ui.cpp", "recovery_ui/include/recovery_ui/screen_ui.h"]


def function(path, start):
    """The body of the function whose definition starts with this text."""
    text = (REC / path).read_text()
    at = text.index(start)
    return text[at:text.index("\n}\n", at)]


@pytest.mark.parametrize("hook, default", [
    ("bool AllowAbUpdate(std::string* /* reason */)", "return true;"),
    ("bool AutoStartAdb()", "return true;"),
    ("std::optional<bool> ConfirmUnverified()", "return std::nullopt;"),
    ("std::optional<bool> ConfirmWipeData()", "return std::nullopt;"),
])
def test_hooks_change_nothing_by_default(hook, default):
    text = (REC / "recovery_ui/include/recovery_ui/device.h").read_text()
    assert re.search(r"virtual " + re.escape(hook) + r" \{\s*" + re.escape(default) + r"\s*\}", text)


def test_every_ab_install_asks_first():
    """TryUpdateBinary is the one road for storage, USB and --update_package installs."""
    body = function("install/install.cpp", "static InstallResult TryUpdateBinary(")
    ask = body.index("package_is_ab && !device->AllowAbUpdate(&")
    assert body.index("const bool package_is_ab") < ask
    for later in ("IsCancelUpdateSafe", "WipeAbDevice", "ViolatesSPLDowngrade", "CreateSnapshotPartitions", "fork()"):
        assert ask < body.index(later), later
    refusal = body[ask:body.index("IsCancelUpdateSafe")]
    # NONE, not ERROR: nothing was written, so no "previous installation has failed" warning later.
    assert "return INSTALL_NONE;" in refusal and "ui->Print(" in refusal
    assert (REC / "install/install.cpp").read_text().count("update_engine_sideload") == 1


def test_wipe_and_unsigned_questions_use_the_hooks():
    wipe = function("recovery.cpp", "static bool ask_to_wipe_data(")
    assert wipe.index("device->ConfirmWipeData()") < wipe.index("ShowMenu(")
    unsigned = function("recovery.cpp", "bool ask_to_continue_unverified(")
    assert unsigned.index("device->ConfirmUnverified()") < unsigned.index("get_build_type()")


def test_usb_debugging_and_its_keys_wait_for_the_device():
    main = function("recovery_main.cpp", "int main(")
    assert re.search(r'fastboot \? "fastboot"\s*: device->AutoStartAdb\(\) && '
                     r'\(IsRoDebuggable\(\) \|\| IsDeviceUnlocked\(\)\) \? "adb"\s*: "none"', main)
    copy = main.index("copy_userdata_files()")
    assert "device->AutoStartAdb()" in main[main.rindex("if (", 0, copy):copy]
    assert main.count("copy_userdata_files()") == 1


def git_rec(*args):
    return subprocess.run(["git", "-C", REC, *args], capture_output=True, check=True).stdout


def test_patch_file_is_the_working_tree(tmp_path):
    """Without the patch, each file is the last version from before it. The patch may be committed or not."""
    patched = re.findall(r"^diff --git a/bootable/recovery/(\S+) ", PATCH.read_text(), re.M)
    assert sorted(patched) == sorted(PATCHED)
    for name in PATCHED:
        f = tmp_path / "bootable/recovery" / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes((REC / name).read_bytes())
    subprocess.run(["patch", "-p1", "--reverse", "--force", "-i", PATCH], cwd=tmp_path, check=True, capture_output=True)
    for name in PATCHED:
        plain = (tmp_path / "bootable/recovery" / name).read_bytes()
        before = [git_rec("show", f"{c}:{name}") for c in git_rec("log", "-3", "--format=%H", "--", name).decode().split()]
        assert plain in before, f"{name}: changes that are not in {PATCH.name}"
    subprocess.run(["patch", "-p1", "--forward", "-i", PATCH], cwd=tmp_path, check=True, capture_output=True)
    for name in PATCHED:
        assert (tmp_path / "bootable/recovery" / name).read_bytes() == (REC / name).read_bytes(), name


def test_every_change_in_recovery_is_in_a_patch():
    """What is only in this folder is gone after the next repo sync."""
    changed = git_rec("diff", "--name-only", "HEAD").decode().split()
    assert set(changed) <= set(PATCHED)


def test_device_never_mounts_data_or_starts_keymint():
    for f in [*RYU.glob("*.cpp"), *RYU.glob("*.h"), *RYU.glob("*.sh")]:
        text = f.read_text().lower()
        for word in ("keymint", "keymaster", "gatekeeper", '"/data"', "ensure_path_mounted"):
            assert word not in text, f"{f.name}: {word}"


CLANG = sorted((TOP / "prebuilts/clang/host/linux-x86").glob("clang-r*/bin/clang++"))


@pytest.mark.skipif(not CLANG, reason="needs the tree's clang")
@pytest.mark.parametrize("name", [f.name for f in sorted(RYU.glob("*.cpp"))])
def test_compiles_for_the_phone(name, tmp_path):
    """Types and overrides against the phone's own headers. Soong does the real build and link."""
    generated = tmp_path / "aidl/android/hardware/boot/MergeStatus.h"  # made from AIDL during a build
    generated.parent.mkdir(parents=True)
    generated.write_text("#pragma once\nnamespace aidl::android::hardware::boot { enum class MergeStatus : int; }\n")
    home = CLANG[-1].parents[1]
    libc = TOP / "bionic/libc"
    inc = [home / "android_libc++/platform/aarch64/include/c++/v1", home / "include/c++/v1",
           *home.glob("lib/clang/*/include"), libc / "include", libc / "kernel/uapi/asm-arm64", libc / "kernel/uapi",
           libc / "kernel/android/uapi", RYU / "third_party/lvgl", REC / "recovery_ui/include", REC / "minui/include",
           TOP / "system/libbase/include", TOP / "system/logging/liblog/include", TOP / "external/libpng",
           TOP / "external/avb", TOP / "external/boringssl/include",
           TOP / "hardware/interfaces/boot/aidl/client/include", TOP / "external/fmtlib/include", tmp_path]
    r = subprocess.run([CLANG[-1], "--target=aarch64-linux-android10000", "-std=gnu++20", "-fsyntax-only", "-fno-exceptions",
                        "-fno-rtti", "-nostdinc", "-D_GNU_SOURCE", "-DLV_CONF_INCLUDE_SIMPLE", "-D__ANDROID_RECOVERY__",
                        "-Wall", "-Wextra", "-Werror", "-Wthread-safety", f"-I{RYU}",
                        *[a for i in inc for a in ("-isystem", i)], RYU / name], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]


def test_failed_update_warning_survives_a_visit_to_install():
    """Failed update, then Install and Back (or a refused package): the restart warning must stay."""
    code = (REC / "recovery.cpp").read_text()
    menu = code.split("case Device::ENTER_RESCUE: {", 1)[1].split("ui->Print(\"\\nInstall completed", 1)[0]
    assert "const bool unfinished_before = update_in_progress;" in menu.split("update_in_progress = true;", 1)[0]
    assert "if (status == INSTALL_NONE) {\n          update_in_progress = unfinished_before;" in menu
