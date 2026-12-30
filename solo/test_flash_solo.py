# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""flash-solo.sh against a simulated phone. Run: python3 -m unittest solo/test_flash_solo.py"""
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("flash-solo.sh")
CHUNK = 64 * 2**20
NAMES = "boot init_boot vendor_boot dtbo pvmfw recovery vbmeta vbmeta_system vbmeta_vendor".split()
CONFIRM = "ERASE ANDROID DATA\n"

FASTBOOT = r'''#!/bin/bash
[[ $1 == devices ]] && { printf 'X1\tfastboot\n'; exit; }
shift 2
if [[ $1 == getvar ]]; then
  case $2 in
    product) v=${T_PRODUCT-FroggerPro} ;; unlocked) v=${T_UNLOCKED-yes} ;;
    partition-size:userdata) v=${T_SIZE-0x3825AFB000} ;; partition-size:ryu_linux) v=${T_RYU-} ;;
    current-slot) v=a ;;
  esac
  [[ -n $v ]] && echo "$2: $v" >&2 || echo "getvar:$2 FAILED" >&2
  exit 0
fi
echo "$*" >> "$T_LOG"
'''
# adb whose /dev/block/by-name/userdata is a plain file on the PC.
ADB = r'''#!/bin/bash
[[ $1 == get-state ]] && { echo recovery; exit; }
op=$1; shift; c="$*"
case $c in
  "id -u") echo 0 ;; "readlink -f "*) echo /dev/block/sda13 ;;
  "blockdev "*) stat -c %s "$T_DISK" ;;
  "cat /proc/mounts") echo "${T_MOUNTS-tmpfs /tmp tmpfs rw 0 0}" ;;
  "echo 3 "*) ;;
  *) bash -c "${c//\/dev\/block\/sda13/$T_DISK}" ;;
esac
'''


class FlashSolo(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.t)
        for d in ("fb/solo", "out/host/linux-x86/bin", "bin", "b"):
            (self.t / d).mkdir(parents=True)
        shutil.copy(SCRIPT, self.t / "fb/solo")
        for path, text in (("bin/fastboot", FASTBOOT), ("bin/adb", ADB),
                           ("out/host/linux-x86/bin/avbtool", "#!/bin/sh\nexit 0\n")):
            (self.t / path).write_text(text)
            (self.t / path).chmod(0o755)
        b = self.b = self.t / "b"
        (b / "LAYOUT.txt").write_text("solo-userdata\n")
        for n in NAMES:
            (b / f"{n}.img").write_text(n)
        (b / "userdata.simg").write_text("sparse")
        data = [b"A" * CHUNK, bytes(CHUNK), b"C" * CHUNK]
        (b / "userdata.img").write_bytes(b"".join(data))
        (b / "userdata.img.chunks").write_text(
            "".join(f"{i} {hashlib.sha256(d).hexdigest()}\n" for i, d in enumerate(data)))
        self.sums = "".join(f"{hashlib.sha256((b / f).read_bytes()).hexdigest()}  {f}\n" for f in
                            [f"{n}.img" for n in NAMES] + ["userdata.simg", "userdata.img.chunks"])
        (b / "SHA256SUMS").write_text(self.sums)
        self.disk, self.log = self.t / "disk", self.t / "log"
        self.log.touch()

    def go(self, *args, stdin="", **env):
        return subprocess.run([self.t / "fb/solo/flash-solo.sh", self.b, *args], input=stdin, text=True,
                              capture_output=True, env={**os.environ, "PATH": f"{self.t}/bin:{os.environ['PATH']}",
                                                        "T_LOG": str(self.log), "T_DISK": str(self.disk), **env})

    def test_check(self):
        r = self.go()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_corrupt_or_unlisted_image(self):
        (self.b / "SHA256SUMS").write_text("".join(self.sums.splitlines(True)[1:]))
        self.assertNotEqual(self.go().returncode, 0)
        (self.b / "SHA256SUMS").write_text(self.sums)
        (self.b / "boot.img").write_text("broken")
        self.assertNotEqual(self.go().returncode, 0)

    def test_refusals_write_nothing(self):
        for env, answer in (({"T_PRODUCT": "other"}, CONFIRM), ({"T_PRODUCT": "notfroggerpro"}, CONFIRM), ({"T_UNLOCKED": "no"}, CONFIRM),
                            ({"T_SIZE": "0x100000"}, CONFIRM), ({"T_SIZE": ""}, CONFIRM),
                            ({"T_RYU": "0xDC0000000"}, CONFIRM), ({}, "yes\n"), ({}, "")):
            with self.subTest(env=env, answer=answer):
                self.assertNotEqual(self.go("--flash", stdin=answer, **env).returncode, 0)
                self.assertEqual(self.log.read_text(), "")

    def test_flash_only_slot_b_and_userdata(self):
        r = self.go("--flash", stdin=CONFIRM)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.log.read_text().splitlines()
        self.assertEqual({l.split()[1] for l in lines[:9]}, {f"{n}_b" for n in NAMES})
        self.assertEqual([" ".join(l.split()[:2]) for l in lines[9:]],
                         ["erase userdata", "flash userdata", "set_active b"])

    def test_verify_and_repair(self):
        # Garbage in the empty chunk is harmless and ignored; chunk 2 is really damaged.
        self.disk.write_bytes(b"A" * CHUNK + b"junk" * (CHUNK // 4) + bytes(CHUNK) + b"tail")
        r = self.go("--verify")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("1 chunks differ: 2", r.stdout)
        r = self.go("--repair", stdin="REPAIR\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.go("--verify").returncode, 0)
        self.assertEqual(self.disk.read_bytes()[-4:], b"tail")

    def make_public(self):
        """A published bundle: no raw image, an empty login slot, and its own copy of the tools."""
        sys.path[:0] = [str(SCRIPT.parent), str(SCRIPT.parent.parent)]
        import login_slot
        import ryu_linux_layout
        shutil.copy(SCRIPT.with_name("login_slot.py"), self.t / "fb/solo")
        raw = self.b / "userdata.img"
        with raw.open("r+b") as f:
            f.write(login_slot.empty_slot().ljust(4096, b"\0"))
        data = raw.read_bytes()
        ryu_linux_layout.write_simg(raw, self.b / "userdata.simg")
        raw.unlink()
        (self.b / "userdata.img.chunks").write_text("".join(
            f"{i} {hashlib.sha256(data[i * CHUNK:(i + 1) * CHUNK]).hexdigest()}\n" for i in range(3)))
        (self.b / "PUBLIC.txt").write_text("public\n")
        (self.b / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((self.b / f).read_bytes()).hexdigest()}  {f}\n" for f in
            [f"{n}.img" for n in NAMES] + ["userdata.simg", "userdata.img.chunks"]))

    def test_public_image_never_flashes_without_a_login(self):
        self.make_public()
        for answers in ("", "123\n123\n", "123456\n654321\n"):
            with self.subTest(answers=answers):
                self.assertNotEqual(self.go("--flash", stdin=CONFIRM + answers).returncode, 0)
                self.assertEqual(self.log.read_text(), "")
        r = self.go("--flash", stdin=CONFIRM + "123456\n123456\n")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("set_active b", self.log.read_text())
        image = (self.b / "userdata.simg").read_bytes()
        self.assertNotIn(b"123456", image)
        self.assertIn(b"$6$", image)
        self.assertEqual(self.go().returncode, 0)      # checksums follow the new login

    def test_dual_boot(self):
        for old in list(self.b.glob("userdata.*")):
            old.rename(self.b / old.name.replace("userdata", "ryu_linux"))
        (self.b / "LAYOUT.txt").write_text("ryu_linux\n")
        (self.b / "SHA256SUMS").write_text(self.sums.replace("userdata", "ryu_linux"))
        yes, size = "REPLACE LINUX\n", hex(3 * CHUNK)
        for env, answer in (({}, yes), ({"T_RYU": "0x1000"}, yes), ({"T_RYU": size}, CONFIRM)):
            with self.subTest(env=env, answer=answer):
                self.assertNotEqual(self.go("--flash", stdin=answer, **env).returncode, 0)
                self.assertEqual(self.log.read_text(), "")
        r = self.go("--flash", stdin=yes, T_RYU=size)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = self.log.read_text().splitlines()
        self.assertEqual({l.split()[1] for l in lines[:9]}, {f"{n}_b" for n in NAMES})
        self.assertEqual([" ".join(l.split()[:2]) for l in lines[9:]], ["flash ryu_linux", "set_active b"])
        # Android's /data may be mounted, and the shared volume (chunk 480 on) is left alone.
        with (self.b / "ryu_linux.img.chunks").open("a") as f:
            f.write(f"480 {'1' * 64}\n")
        name = "ryu_linux.img.chunks"
        fixed = hashlib.sha256((self.b / name).read_bytes()).hexdigest() + f"  {name}"
        (self.b / "SHA256SUMS").write_text("\n".join(
            fixed if l.endswith(name) else l for l in (self.b / "SHA256SUMS").read_text().splitlines()) + "\n")
        self.disk.write_bytes(b"A" * CHUNK + bytes(CHUNK) + b"C" * CHUNK)
        r = self.go("--verify", T_MOUNTS="/dev/block/dm-9 /data f2fs rw 0 0")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_mounted_userdata(self):
        self.disk.write_bytes(bytes(3 * CHUNK))
        self.assertIn("mounted", self.go("--verify", T_MOUNTS="/dev/block/sda13 /data f2fs rw 0 0").stderr)


if __name__ == "__main__":
    unittest.main()
