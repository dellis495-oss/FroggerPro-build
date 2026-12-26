# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual early shell, sparse transport and repair gates without devices."""
import errno
import hashlib
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

FB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FB))
import ryu_linux_layout as layout
import dualboot_bundle as bundle


class Sparse(unittest.TestCase):
    def test_transport_and_raw_must_agree(self):
        size = 8 << 20
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
                layout, DISK_BYTES=size, DISK_BLOCKS=size // 4096, ROOT=(256, 2042)):
            base = Path(tmp)
            (base / "LAYOUT.txt").write_text("ryu_linux")
            for name in bundle.BASE_IMAGES:
                (base / (name + ".img")).write_bytes(b"test")
            raw, sparse = base / "ryu_linux.img", base / "ryu_linux.simg"
            with raw.open("wb") as f:
                f.write(b"GPT")
                f.seek((1 << 20) + 1024)
                f.write(b"ext4")
                f.truncate(size)
            layout.write_simg(raw, sparse)
            def manifest():
                (base / "SHA256SUMS").write_text("".join(
                    f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n"
                    for path in base.glob("*.*img") if path.suffix in (".img", ".simg")))
            manifest()
            bundle.verify_hashes(base)
            # Rehash a different sparse payload. Separate checksums alone would pass.
            with sparse.open("r+b") as f:
                f.seek(40)
                f.write(b"BAD")
            manifest()
            with self.assertRaisesRegex(ValueError, "differs from raw"):
                bundle.verify_hashes(base)

    def test_no_holes_over_enrollment_metadata(self):
        with tempfile.TemporaryDirectory() as tmp, patch.multiple(
                layout, DISK_BYTES=8 << 20, DISK_BLOCKS=2048, ROOT=(256, 2042)):
            path = Path(tmp) / "transport"
            header = struct.pack("<IHHHHIIII", layout.SPARSE_MAGIC, 1, 0, 28, 12, 4096, 2048, 1, 0)
            for kind, message in ((layout.CHUNK_DONT_CARE, "retain"), (0xCAC2, "unexpected")):
                path.write_bytes(header + struct.pack("<HHII", kind, 0, 2048, 12))
                with self.assertRaisesRegex(SystemExit, message):
                    layout.sparse_hashes(path)

    def test_io_errors_are_not_holes(self):
        with tempfile.TemporaryFile() as f, patch.object(layout.os, "lseek", side_effect=OSError(errno.EIO, "I/O")):
            f.write(b"data")
            f.flush()
            with self.assertRaises(OSError):
                list(layout.data_ranges(f.fileno()))


class Early(unittest.TestCase):
    def run_shell(self, body, *args):
        # Only shell functions are invoked. Never start PID 1 or access a mapper.
        shell = ["busybox", "ash"] if shutil.which("busybox") else ["bash"]
        return subprocess.run(shell + ["-c", 'set -euo pipefail; . "$1"; shift; ' + body, "test",
                                       FB / "slotb-crypt/lib.sh", *args],
                              capture_output=True, text=True, timeout=5)

    def test_fsck_and_resize_fail_closed(self):
        body = """
initial=$1; forced=$2; grow=$3; final=$4
e2fsck() { case "$1" in -p) return "$initial";; -fp) return "$forced";; *) return 8;; esac; }
filesystem_bytes() { if [ "$resized" = 1 ]; then echo "$final"; else echo 4096; fi; }
blockdev() { echo 8192; }
resize2fs() { resized=1; return "$grow"; }
ui_stop() { :; }
ask() { exit 98; }
resized=0
check_root
"""
        for initial, forced, grow, final, allowed in (
                (0, 0, 0, 8192, True), (1, 1, 0, 8192, True), (2, 0, 0, 8192, False),
                (8, 0, 0, 8192, False), (0, 4, 0, 8192, False), (0, 0, 1, 8192, False),
                (0, 0, 0, 4096, False)):
            result = self.run_shell(body, *map(str, (initial, forced, grow, final)))
            self.assertEqual(result.returncode, 0 if allowed else 1, (initial, forced, grow, final, result.stderr))

    def test_resume_never_falls_back_to_plaintext(self):
        body = """
root_state() { echo encrypting; }
log() { :; }
ui_show() { :; }
ask_passphrase() { return 0; }
first_start() { exit 99; }
recover() { echo recover; }
reencrypt() { echo "$1"; return 7; }
unlock() { exit 98; }
open_root fixture
"""
        result = self.run_shell(body)
        self.assertEqual((result.returncode, result.stdout), (1, "recover\n--resume-only\n"))

    def test_failed_recovery_stops_before_resuming(self):
        result = self.run_shell("""
root_state() { echo encrypting; }
log() { :; }
ui_show() { :; }
ask_passphrase() { return 0; }
first_start() { exit 99; }
recover() { return 1; }
reencrypt() { exit 97; }
unlock() { exit 98; }
open_root fixture
""")
        self.assertEqual(result.returncode, 1)

    def test_wrong_passphrase_retries_without_reenrollment(self):
        result = self.run_shell("""
root_state() { echo luks; }
ui_show() { :; }
ask() { P=mock; }
log() { :; }
sleep() { echo "delay=$1"; }
try_passphrase() { if [ "$WRONG" = 0 ]; then return 2; fi; }
unlock() { echo unlocked; }
first_start() { exit 99; }
open_root fixture
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ["delay=2", "unlocked"])

    def test_worker_failure_is_observed(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_shell("""
RUN=$1
cryptsetup() { return 17; }
log() { :; }
ui_show() { :; }
sleep() { :; }
reencrypt --resume-only fixture
""", tmp)
            self.assertEqual(result.returncode, 17, result.stderr)


    def test_load_modules_forwards_cmdline_params_and_virtual_connectors_toggle(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cmdline = t / "cmdline"
            cmdline.write_text(
                "console=ttynull msm_drm.dsi_display0=qcom,mdss_dsi_rm69260_120hz_fhd_plus_dsc_vid_boe: "
                "ufs_qcom.test=1 quiet\n"
            )
            mlist = t / "modules"
            mlist.write_text("/usr/lib/modules/ufs-qcom.ko\n/usr/lib/modules/msm_drm.ko\n/usr/lib/modules/other.ko\n")
            vdir = t / "drm/card0-Virtual-1"
            vdir.mkdir(parents=True)
            vstatus = vdir / "status"
            vstatus.write_text("connected\n")
            body = """
CMDLINE=$1
DRM_CLASS=$2
log() { :; }
insmod() { printf 'INSMOD:%s\n' "$*"; }
load_modules "$3"
set_virtual_connectors off
printf 'AFTER_OFF:%s\n' "$(cat "$DRM_CLASS/card0-Virtual-1/status")"
set_virtual_connectors detect
printf 'AFTER_DETECT:%s\n' "$(cat "$DRM_CLASS/card0-Virtual-1/status")"
"""
            r = self.run_shell(body, str(cmdline), str(t / "drm"), str(mlist))
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = r.stdout.splitlines()
            self.assertIn("INSMOD:/usr/lib/modules/ufs-qcom.ko test=1", lines)
            self.assertIn(
                "INSMOD:/usr/lib/modules/msm_drm.ko dsi_display0=qcom,mdss_dsi_rm69260_120hz_fhd_plus_dsc_vid_boe:",
                lines,
            )
            self.assertIn("INSMOD:/usr/lib/modules/other.ko", lines)
            self.assertIn("AFTER_OFF:off", lines)
            self.assertIn("AFTER_DETECT:detect", lines)


    def test_backlight_unblanks_bl_power_after_panel_disable(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            bl = t / "brightness"
            bp = t / "bl_power"
            bl.write_text("4000\n")
            bp.write_text("4\n")
            body = """
BACKLIGHT=$1
BL_POWER=$2
backlight "$BRIGHTNESS"
printf 'ON:%s:%s\n' "$(cat "$BL_POWER")" "$(cat "$BACKLIGHT")"
backlight 0
printf 'OFF:%s:%s\n' "$(cat "$BL_POWER")" "$(cat "$BACKLIGHT")"
"""
            r = self.run_shell(body, str(bl), str(bp))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.splitlines(), ["ON:0:4000", "OFF:4:0"])


class Repair(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "LAYOUT.txt").write_text("ryu_linux")
        self.sums = self.root / "ryu_linux.img.chunks"
        self.sums.write_text("".join(f"{i} {'a'*64}\n" for i in range(880)))
        self.image = self.root / "ryu_linux.img"
        with self.image.open("wb") as f:
            f.write(layout.gpt_tables(layout.DISK_GUID)[0])
            f.seek(layout.ROOT[0]*4096 + 1024)
            sb = bytearray(340)
            struct.pack_into("<I", sb, 4, layout.ROOT_FS_BLOCKS)
            struct.pack_into("<I", sb, 24, 2)
            sb[56:58] = b"\x53\xef"
            sb[104:120] = layout.uuid.UUID(layout.ROOT_ID).bytes
            sb[120:129] = b"pmOS_root"
            f.write(sb)
            f.truncate(layout.DISK_BYTES)
        for at, blocks, digest in layout.repair_probes(self.image):
            (self.root / str(at)).write_text(digest + "  -\n")
        adb = self.root / "adb"
        adb.write_text("""#!/bin/bash
set -euo pipefail
cd "$FAKE"
echo "$*" >> calls
case "$*" in get-state) echo device; exit;; get-serialno) echo MOCK; exit;; esac
[[ $1 == -s && $2 == MOCK && $3 == shell ]] || exit 90
shift 3
case "$*" in
  *ro.product.device*) echo FroggerPro ;;
  *ro.boot.slot_suffix*) echo _a ;;
  *"id -u"*) echo 0 ;;
  *readlink*) echo /dev/block/sda14 ;;
  *blockdev*) echo 59055800320 ;;
  *losetup*) echo "rootfs / rootfs rw"; if [[ $FAULT == busy ]]; then echo /dev/block/sda14; fi ;;
  *"skip=0 count=6 "*) cat 0 ;;
  *"skip=124928 count=1025 "*)
    if [[ $FAULT == changed && -f hashed ]]; then echo damaged; else cat 124928; fi ;;
  *"for n in "*)
    touch hashed
    case "$FAULT" in
      duplicate) sed '2s/^1 /0 /' ryu_linux.img.chunks ;;
      changed|badsource) sed '1s/a/b/' ryu_linux.img.chunks ;;
      *) cat ryu_linux.img.chunks ;;
    esac ;;
  *) exit 91 ;;
esac
""")
        adb.chmod(0o755)

    def verify(self, fault):
        # The subprocess can only select our adb stub, even with a host adb on PATH.
        env = dict(PATH=f"{self.root}:/usr/bin:/bin", FAKE=str(self.root), FAULT=fault)
        result = subprocess.run(["bash", FB / "verify-ryu-linux.sh", self.root, "--repair"],
                                env=env, input="REPAIR\n", capture_output=True, text=True, timeout=8)
        log = (self.root / "calls").read_text()
        self.assertNotIn("push ", log)
        self.assertNotIn("of=/dev/", log)
        return result

    def test_clean_fixture(self):
        result = self.verify("none")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("all 880 chunks", result.stdout)

    def test_refusals(self):
        for fault, reason in (("duplicate", "phone chunk list"), ("busy", "busy"),
                              ("changed", "root prefix differs"), ("badsource", "does not match its checksum")):
            with self.subTest(fault=fault):
                (self.root / "hashed").unlink(missing_ok=True)
                result = self.verify(fault)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)


class SparseRepair(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "LAYOUT.txt").write_text("ryu_linux")
        self.sums = self.root / "ryu_linux.img.chunks"
        self.sums.write_text("".join(f"{i} {'a'*64}\n" for i in range(880)))
        self.image = self.root / "ryu_linux.img"
        self.badsource_off = (layout.ROOT[0] + 2048) * 4096  # past the 4 MiB + 4 KiB repair probe
        with self.image.open("wb") as f:
            f.write(layout.gpt_tables(layout.DISK_GUID)[0])
            f.seek(layout.ROOT[0] * 4096 + 1024)
            sb = bytearray(340)
            struct.pack_into("<I", sb, 4, layout.ROOT_FS_BLOCKS)
            struct.pack_into("<I", sb, 24, 2)
            sb[56:58] = b"\x53\xef"
            sb[104:120] = layout.uuid.UUID(layout.ROOT_ID).bytes
            sb[120:129] = b"pmOS_root"
            f.write(sb)
            f.seek(self.badsource_off)
            f.write(b"\x99" * 4096)
            f.truncate(layout.DISK_BYTES)
        self.simg = self.root / "ryu_linux.simg"
        layout.write_simg(self.image, self.simg)
        self.extents = list(layout.simg_extents(self.simg))
        self.extents_file = self.root / "extents.txt"
        self.extents_file.write_text("".join(f"{i} {d}\n" for i, _, _, d in self.extents))
        for at, blocks, digest in layout.repair_probes(self.image):
            (self.root / str(at)).write_text(digest + "  -\n")
        # Keep the real image untouched unless a test corrupts it for badsource.
        adb = self.root / "adb"
        adb.write_text("""#!/bin/bash
set -euo pipefail
cd "$FAKE"
echo "$*" >> calls
case "$*" in get-state) echo device; exit;; get-serialno) echo MOCK; exit;; esac
[[ $1 == -s && $2 == MOCK && $3 == shell ]] || exit 90
shift 3
case "$*" in
  *ro.product.device*) echo FroggerPro ;;
  *ro.boot.slot_suffix*) echo _a ;;
  *"id -u"*) echo 0 ;;
  *readlink*) echo /dev/block/sda14 ;;
  *blockdev*) echo 59055800320 ;;
  *losetup*) echo "rootfs / rootfs rw"; if [[ $FAULT == busy ]]; then echo /dev/block/sda14; fi ;;
  *"skip=0 count=6 "*) cat 0 ;;
  *"skip=124928 count=1025 "*)
    if [[ $FAULT == changed && -f hashed ]]; then echo damaged; else cat 124928; fi ;;
  *"for s in "*)
    touch hashed
    case "$FAULT" in
      duplicate) sed '2s/^1 /0 /' extents.txt ;;
      changed|badsource) sed '4s/^3 .*/3 0000000000000000000000000000000000000000000000000000000000000000/' extents.txt ;;
      *) cat extents.txt ;;
    esac ;;
  *) exit 91 ;;
esac
""")
        adb.chmod(0o755)

    def verify(self, fault):
        env = dict(PATH=f"{self.root}:/usr/bin:/bin", FAKE=str(self.root), FAULT=fault)
        result = subprocess.run(["bash", FB / "verify-ryu-linux.sh", self.root, "--repair"],
                                env=env, input="REPAIR\n", capture_output=True, text=True, timeout=15)
        log = (self.root / "calls").read_text()
        self.assertNotIn("push ", log)
        self.assertNotIn("of=/dev/", log)
        return result

    def test_clean_sparse_fixture(self):
        result = self.verify("none")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"all {len(self.extents)} written extents", result.stdout)
        self.assertIn("skips DONT_CARE holes", result.stdout)

    def test_sparse_refusals(self):
        for fault, reason in (("duplicate", "phone extent list"), ("busy", "busy"),
                              ("changed", "root prefix differs"), ("badsource", "does not match its checksum")):
            with self.subTest(fault=fault):
                (self.root / "hashed").unlink(missing_ok=True)
                if fault == "badsource":
                    with self.image.open("r+b") as f:
                        f.seek(self.badsource_off)
                        f.write(b"\x88" * 4096)
                try:
                    result = self.verify(fault)
                finally:
                    if fault == "badsource":
                        with self.image.open("r+b") as f:
                            f.seek(self.badsource_off)
                            f.write(b"\x99" * 4096)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(reason, result.stderr)
