#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Runs slot b's early boot scripts for real, on scratch disks. Needs root; never a phone.

  sudo python3 live_test.py [-k NAME]

The shipped lib.sh runs under the shipped arm64 busybox and cryptsetup (qemu user mode), in a
chroot of the ramdisk's own files. Each test makes a disk image with a `ryu_linux` partition,
the nested GPT and a small root. Only the passphrase screen, the power switch and the key
derivation cost are replaced. AF_ALG sockets are blocked, because the phone's kernel has none.
Only loop devices and mappings made here are removed.
"""
import ctypes
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import ramdisk  # noqa: E402
import ryu_linux_layout as layout  # noqa: E402

APKS = Path(os.environ.get("SLOTB_CRYPT_APKS", HERE.parents[1] / "slotb-crypt-apks"))
MIB = 2**20
ROOT_MIB = int(os.environ.get("ROOT_MIB", "640"))
GOOD = "correct horse battery"
MARK = b"PLAINTEXT-MARKER-RYU-"

FAKE_UI = """#!/bin/ash
# Stands in for the passphrase screen: answers come from a file, one line per question.
ask=
while [ $# -gt 0 ]; do case $1 in -n) ask=1 ;; -m) shift; text=$1 ;; esac; shift; done
echo "${ask:+? }$text" >> $T/ui
[ -n "$ask" ] || case $text in *"to restart"*) exit 0 ;; *) while :; do sleep 1; done ;; esac
line=$(head -n 1 $T/answers)
sed -i 1d $T/answers
case $line in "") echo "no answer left" >> $T/ui; exit 1 ;; IDLE) while :; do sleep 1; done ;; EMPTY) exit 0 ;; esac
printf %s "$line"
"""

SETUP = """
set -uo pipefail
. /ryu/lib.sh
export T={t}
RUN=$T/run MAP={map} INPUTS=$T/touch
PBKDF="--pbkdf argon2id --pbkdf-memory 65536 --pbkdf-parallel 4 --pbkdf-force-iterations 4"
SUPPLIES=$T/supplies BOOTCONFIG=$T/bootconfig BACKLIGHT=$T/backlight BL_POWER=$T/bl_power
DRM_CLASS=$T/drm
log() {{ echo "$*" >> $T/log; }}
power_off() {{ echo POWEROFF >> $T/ui; exit 42; }}
restart() {{ echo RESTART >> $T/ui; exit 43; }}
sleep() {{ echo "$1" >> $T/sleeps; busybox sleep 0.1; }}
mkdir -p $RUN
start_inputs
"""


class SockFilter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_ushort), ("jt", ctypes.c_ubyte), ("jf", ctypes.c_ubyte), ("k", ctypes.c_uint)]


class SockProg(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(SockFilter))]


def no_af_alg():
    """seccomp: socket(AF_ALG) fails with EAFNOSUPPORT, like on the phone (x86-64 host)."""
    os.setsid()
    code = [(0x20, 0, 0, 0), (0x15, 0, 3, 41), (0x20, 0, 0, 16), (0x15, 0, 1, 38), (0x06, 0, 0, 0x00050000 | 97),
            (0x06, 0, 0, 0x7FFF0000)]
    filters = (SockFilter * len(code))(*code)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.byref(SockProg(len(code), filters))):
        os._exit(99)


def run(*cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, capture_output=True, text=True, **kw).stdout.strip()


def real_root():
    """Uid 0 of the machine, not of a user namespace: loop and dm-crypt devices need it."""
    return os.geteuid() == 0 and Path("/proc/self/uid_map").read_text().split()[:2] == ["0", "0"]


@unittest.skipUnless(real_root(), "real encryption test: needs root (sudo python3 live_test.py)")
@unittest.skipUnless(APKS.is_dir(), f"real encryption test: no pinned packages in {APKS} (set SLOTB_CRYPT_APKS)")
class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="slotb-crypt-live-", dir="/var/tmp"))
        cls.tree = cls.tmp / "tree"
        cls.tree.mkdir()
        run(sys.executable, HERE / "ramdisk.py", "--packages", APKS, "--tree", cls.tree)
        (cls.tree / "usr/bin/unl0kr").write_text(FAKE_UI)
        os.unshare(os.CLONE_NEWNS)
        run("mount", "--make-rprivate", "/")
        run("mount", "--rbind", "/dev", cls.tree / "dev")
        run("mount", "-t", "proc", "proc", cls.tree / "proc")
        run("mount", "--rbind", "/sys", cls.tree / "sys")
        run("mount", "-t", "tmpfs", "run", cls.tree / "run")
        cls.source = cls.tmp / "root.ext4"
        files = cls.tmp / "files"
        for d in ("usr/lib", "sbin", "data"):
            (files / d).mkdir(parents=True)
        (files / "usr/lib/os-release").write_text("ID=kali\n")
        (files / "sbin/init").write_text("#!/bin/sh\n")
        (files / "sbin/init").chmod(0o755)
        (files / "data/random").write_bytes(os.urandom(64 * MIB))
        (files / "data/marked").write_bytes((MARK * 4096)[:65536] * 1024)
        cls.sums = {n: hashlib.sha256((files / "data" / n).read_bytes()).hexdigest() for n in ("random", "marked")}
        run("mkfs.ext4", "-q", "-b", 4096, "-L", "pmOS_root", "-U", layout.ROOT_ID, "-d", files, cls.source,
            (ROOT_MIB - 32) * 256)

    @classmethod
    def tearDownClass(cls):
        for name in ("sys", "dev", "proc", "run"):
            subprocess.run(["umount", "-R", "-l", cls.tree / name], capture_output=True)
        if not subprocess.run(["findmnt", "-R", "-n", cls.tree / "dev"], capture_output=True).stdout:
            shutil.rmtree(cls.tmp)

    def setUp(self):
        self.name = f"ryu-test-{os.getpid()}-{self._testMethodName[5:25]}"
        self.t = self.tree / "run" / self.name
        self.t.mkdir()
        (self.t / "supplies").mkdir()
        (self.t / "bootconfig").write_text('androidboot.mode = "normal"\n')
        for name in ("backlight", "bl_power"):
            (self.t / name).write_text("")
        (self.t / "drm/card0-DSI-1").mkdir(parents=True)
        (self.t / "drm/card0-DSI-1/enabled").write_text("enabled\n")
        os.mkfifo(self.t / "touch")
        self.disk = self.tmp / f"{self.name}.img"
        self.make_disk()
        self.loops = []
        self.outer = self.attach()

    def tearDown(self):
        self.release()
        self.disk.unlink()

    # --- the scratch disk ---

    def make_disk(self):
        """A disk whose only partition is named ryu_linux and holds the real nested table, but smaller."""
        saved = layout.DISK_BLOCKS, layout.ROOT
        blocks = 124928 + ROOT_MIB * 256 + 5
        layout.DISK_BLOCKS, layout.ROOT = blocks, (124928, blocks - 6)
        try:
            start, end = layout.gpt_tables(layout.DISK_GUID)
        finally:
            layout.DISK_BLOCKS, layout.ROOT = saved
        self.inner_at = 1 * MIB
        self.p2_at, self.p2_size = self.inner_at + 124928 * 4096, ROOT_MIB * MIB
        with self.disk.open("wb+") as f, self.source.open("rb") as r:
            f.truncate(self.inner_at + blocks * 4096 + MIB)
            f.seek(self.inner_at)
            f.write(start)
            f.seek(self.inner_at + (blocks - 5) * 4096)
            f.write(end)
            layout.copy_sparse(r, f, self.p2_at)
        run("sfdisk", "--sector-size", 4096, "-q", self.disk,
            input=f"label: gpt\nstart=256, size={blocks}, name=ryu_linux\n")

    def attach(self):
        loop = run("losetup", "--show", "-f", "-P", "--sector-size", 4096, self.disk)
        self.loops.append(loop)
        self.assertTrue(self.is_ours(loop), f"{loop} is not our scratch disk")
        return loop

    def is_ours(self, loop):
        """True only while this loop device still shows the disk image made by this test."""
        have = subprocess.run(["losetup", "-n", "-O", "BACK-INO", loop], capture_output=True, text=True).stdout.strip()
        return self.disk.is_relative_to(self.tmp) and have == str(self.disk.stat().st_ino)

    def release(self):
        subprocess.run(["umount", self.tree / "sysroot"], capture_output=True)
        if Path("/dev/mapper", self.name).exists():         # the name holds our process number
            subprocess.run(["cryptsetup", "close", self.name], capture_output=True)
        for dm in run("dmsetup", "ls", "-o", "devname").splitlines():    # left by a killed cryptsetup
            name = dm.split("\t")[0].split(" ")[0]
            if name.startswith("temporary-cryptsetup-") and self.on_ours(name):
                subprocess.run(["dmsetup", "remove", name], capture_output=True)
        for name in self.inner_loops():
            subprocess.run(["losetup", "-d", name], capture_output=True)
        for loop in filter(self.is_ours, self.loops):
            subprocess.run(["losetup", "-d", loop], capture_output=True)
        self.loops = []

    def inner_loops(self):
        """Loop devices on our disks. The kernel may leave out /dev in the name of what is behind one."""
        ours = {Path(o).name + "p1" for o in self.loops if self.is_ours(o)}
        lines = [line.split(maxsplit=1) for line in run("losetup", "-l", "-n", "-O", "NAME,BACK-FILE").splitlines()]
        return [name for name, back in lines if Path(back).name in ours]

    def on_ours(self, name):
        inner = self.inner_loops()
        numbers = {Path(f"/sys/class/block/{Path(i).name}p2/dev").read_text().strip() for i in inner
                   if Path(f"/sys/class/block/{Path(i).name}p2/dev").exists()}
        return any(n in run("dmsetup", "table", name) for n in numbers)

    def replug(self):
        """Everything the kernel remembers about the disk goes away, as after a power cut."""
        self.release()
        self.outer = self.attach()

    def p2(self):
        with self.disk.open("rb") as f:
            f.seek(self.p2_at)
            return f.read(self.p2_size)

    def header(self):
        with self.disk.open("rb") as f:
            return os.pread(f.fileno(), 32768, self.p2_at)

    def damage(self, offset, data):
        with self.disk.open("rb+") as f:
            f.seek(self.p2_at + offset)
            f.write(data)

    # --- the scripts ---

    def start(self, body, answers=(), touch=True):
        (self.t / "answers").write_text("".join(f"{a}\n" for a in answers))
        script = SETUP.format(t=f"/run/{self.name}", map=self.name)
        # The harness has several disks with one name in parallel runs, so name the outer disk.
        script += f'disk_only={Path(self.outer).name}\n' \
                  'block_device_all() { block_device "$1" "${2:-/sys/class/block/${disk_only}p*}"; }\n' \
                  'wait_for_device() { block_device_all "$@"; }\n'
        self.touching = open(self.t / "touch", "rb+", buffering=0)
        # A file, not a pipe: the input readers outlive the script and would keep a pipe open.
        self.output = open(self.t / "output", "w+")
        return subprocess.Popen([shutil.which("chroot"), self.tree, "/bin/ash", "-c", script + body], env={"PATH": "/usr/bin"},
                                stdin=subprocess.DEVNULL, stdout=self.output, stderr=subprocess.STDOUT, text=True,
                                preexec_fn=no_af_alg)

    def finish(self, p, timeout=240):
        try:
            p.wait(timeout)
        except subprocess.TimeoutExpired:
            self.output.write("TIMEOUT\n")
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        p.wait()
        self.touching.close()
        self.output.close()
        return p.returncode, self.text("output")

    def script(self, body, answers=(), **kw):
        code, out = self.finish(self.start(body, answers), **kw)
        self.note = f"exit {code}\n{out}\nui:\n{self.text('ui')}\nlog:\n{self.text('log')}"
        return code

    def text(self, name):
        path = self.t / name
        return path.read_text() if path.exists() else ""

    BOOT = 'find_root || exit 10; open_root "$P2" || exit 11; P=; check_root || exit 12; mount_root || exit 13; exit 0\n'

    def assert_files(self):
        for name, want in self.sums.items():
            self.assertEqual(hashlib.sha256((self.tree / "sysroot/data" / name).read_bytes()).hexdigest(), want, name)

    def state(self):
        self.assertEqual(self.script('find_root || exit 10; root_state "$P2" > $T/state'), 0, self.note)
        return self.text("state").strip()

    # --- tests ---

    def test_first_start_then_unlock(self):
        self.assertEqual(self.state(), "plain")
        self.replug()
        seen = []
        stop = threading.Event()

        def watch():
            # Every process of the chroot, all the time: the passphrase must not show up.
            while not stop.is_set():
                for pid in filter(str.isdigit, os.listdir("/proc")):
                    try:
                        if os.readlink(f"/proc/{pid}/root") != str(self.tree):
                            continue
                        for what in ("cmdline", "environ"):
                            if GOOD.encode() in Path(f"/proc/{pid}/{what}").read_bytes():
                                seen.append((what, Path(f"/proc/{pid}/cmdline").read_bytes()))
                    except OSError:
                        pass
        watcher = threading.Thread(target=watch)
        watcher.start()
        try:
            code = self.script(self.BOOT, ["short", GOOD, "something else!", GOOD, GOOD])
        finally:
            stop.set()
            watcher.join()
        self.assertEqual(code, 0, self.note)
        self.assertEqual(seen, [])
        self.assert_files()
        asked = [line for line in self.text("ui").splitlines() if line.startswith("? ")]
        self.assertIn("NEW passphrase", asked[0])
        self.assertIn("Too short", asked[1])
        self.assertIn("again", asked[2])
        self.assertIn("did not match", asked[3])
        # The filesystem took up the space that was left over.
        self.assertGreater(os.statvfs(self.tree / "sysroot").f_blocks, 0)
        size = int(run("blockdev", "--getsize64", f"/dev/mapper/{self.name}"))
        self.assertEqual(int(run("dumpe2fs", "-h", f"/dev/mapper/{self.name}").split("Block count:")[1].split()[0]) * 4096, size)
        dump = run("cryptsetup", "luksDump", self.inner_p2())
        for want in ("aes-xts-plain64", "sector: 4096", "argon2id", "512 bits"):
            self.assertIn(want, dump)
        for f in self.t.rglob("*"):
            if f.is_file() and f.name != "answers":
                self.assertNotIn(GOOD, f.read_text(errors="replace"), f)
        self.replug()
        raw = self.p2()
        self.assertEqual(raw[:6], b"LUKS\xba\xbe")
        self.assertNotIn(MARK, raw)
        self.assertNotIn(uuid.UUID(layout.ROOT_ID).bytes, raw)
        self.assertNotIn(GOOD.encode(), raw)

        # Later starts: two wrong tries, then in.
        (self.t / "ui").unlink()
        (self.t / "sleeps").unlink()
        self.assertEqual(self.script(self.BOOT, ["wrong wrong wrong", "also wrong!!", GOOD]), 0, self.note)
        self.assert_files()
        ui = self.text("ui")
        self.assertNotIn("NEW", ui)
        self.assertIn("Wait 2 seconds", ui)
        self.assertIn("Wait 5 seconds", ui)
        self.assertEqual([s for s in self.text("sleeps").split() if s in ("2", "5")], ["2", "5"])

    def inner_p2(self):
        loop, = self.inner_loops()
        return loop + "p2"

    def test_killed_during_encryption_resumes(self):
        answers = [GOOD, GOOD]
        for kill in range(1, 4):
            p = self.start(self.BOOT, answers)
            # cryptsetup writes a new header for each stretch it has done: kill it between two.
            headers = {self.header()}
            while len(headers) < 5 and p.poll() is None:
                if b"online-reencrypt" in self.header():
                    headers.add(self.header())
            self.assertIsNone(p.poll(), f"finished before kill {kill}\nui:\n{self.text('ui')}\nlog:\n{self.text('log')}\nprogress:\n{self.text('run/progress')}")
            os.killpg(p.pid, signal.SIGKILL)
            self.finish(p)
            answers = ["not the passphrase", GOOD]
            self.replug()
            self.assertEqual(self.state(), "encrypting", f"after kill {kill}")
            self.replug()
        (self.t / "ui").unlink()
        self.assertEqual(self.script(self.BOOT, answers), 0, self.note)
        self.assertIn("interrupted", self.text("ui"))
        self.assertNotIn("NEW", self.text("ui"))
        self.assert_files()
        self.replug()
        self.assertEqual(self.state(), "luks")
        self.replug()
        self.assertNotIn(MARK, self.p2())

    def test_killed_before_the_header_starts_over_safely(self):
        before = None
        for delay in (0.0, 0.05, 0.15, 0.3):
            p = self.start(self.BOOT, [GOOD, GOOD])
            while "NEW passphrase again" not in self.text("ui") and p.poll() is None:
                time.sleep(0.01)
            time.sleep(delay)
            os.killpg(p.pid, signal.SIGKILL)
            self.finish(p)
            (self.t / "ui").unlink()
            self.replug()
            before = self.state()
            self.assertIn(before, ("plain", "encrypting"))
            self.replug()
            if before == "encrypting":
                break
        answers = [GOOD] if before == "encrypting" else [GOOD, GOOD]
        self.assertEqual(self.script(self.BOOT, answers), 0, self.note)
        self.assert_files()

    def test_filesystem_with_errors_is_left_alone(self):
        self.damage(4096, os.urandom(4096))                 # group descriptors
        before = hashlib.sha256(self.p2()).hexdigest()
        self.assertEqual(self.script(self.BOOT, [GOOD, GOOD]), 43, self.note)
        self.assertIn("Nothing was changed", self.text("ui"))
        self.assertNotIn("NEW passphrase", self.text("ui"))
        self.replug()
        self.assertEqual(hashlib.sha256(self.p2()).hexdigest(), before)

    def test_filesystem_without_room_is_left_alone(self):
        full = self.tmp / f"{self.name}.ext4"               # as large as the partition, like older images
        run("mkfs.ext4", "-q", "-b", 4096, "-U", layout.ROOT_ID, full, ROOT_MIB * 256)
        with full.open("rb") as r, self.disk.open("rb+") as f:
            layout.copy_sparse(r, f, self.p2_at)
        full.unlink()
        self.replug()
        self.assertEqual(self.script(self.BOOT, [GOOD, GOOD]), 11, self.note)
        self.assertIn("no room", self.text("log"))

    def test_other_contents_are_never_used(self):
        for name, offset, data, want in (("empty", 1024, bytes(1024), "unknown"),
                                         ("other uuid", 1024 + 104, bytes(range(16)), "unknown"),
                                         ("luks1", 0, b"LUKS\xba\xbe\0\1", "damaged"),
                                         ("second header", 16384, b"SKUL\xba\xbe\0\2", "damaged")):
            with self.subTest(name):
                self.damage(offset, data)
                self.replug()
                (self.t / "ui").write_text("")
                self.assertEqual(self.script(self.BOOT, [GOOD, GOOD]), 11, self.note)
                self.assertIn(f"root is {want}", self.text("log"))
                self.assertNotIn("? ", self.text("ui"))
                self.release()
                self.make_disk()
                self.outer = self.attach()
                (self.t / "log").unlink()

    def test_damaged_header_does_not_lead_to_setup(self):
        self.assertEqual(self.script(self.BOOT, [GOOD, GOOD]), 0, self.note)
        self.replug()
        self.damage(0, bytes(4096))                         # first copy only: the second one is used
        self.replug()
        self.assertEqual(self.script(self.BOOT, [GOOD]), 0, self.note)
        self.assert_files()
        self.replug()
        self.damage(0, bytes(16384))
        self.damage(16384 + 4096, os.urandom(8192))
        self.replug()
        (self.t / "ui").unlink()
        self.assertEqual(self.script(self.BOOT, [GOOD, GOOD]), 11, self.note)
        self.assertNotIn("NEW", self.text("ui"))

    def test_idle_goes_dark_then_powers_off(self):
        body = 'IDLE=1 DARK=10; any_event() { timeout 1 dd bs=4096 count=1 <&7 > /dev/null 2>&1; }; ask "Hello"; exit 5\n'
        self.assertEqual(self.script(body, ["IDLE", GOOD]), 42, self.note)
        self.assertEqual(self.text("ui"), "? Hello\nPOWEROFF\n")
        self.assertEqual(self.text("backlight"), "0\n")

    def test_touch_wakes_the_screen_and_asks_again(self):
        body = 'IDLE=1; ask "Hello"; [ "$P" = "$(printf %s "' + GOOD + '")" ] && exit 5; exit 6\n'
        p = self.start(body, ["IDLE", GOOD])
        while self.text("backlight") != "0\n" and p.poll() is None:
            time.sleep(0.05)
        self.touching.write(b"x" * 24)
        code, out = self.finish(p, 30)
        self.assertEqual(code, 5, out + self.text("ui"))
        self.assertEqual(self.text("ui"), "? Hello\n? Hello\n")
        self.assertEqual(self.text("backlight"), "4000\n")

    def test_charger_keeps_the_phone_on(self):
        (self.t / "supplies/usb").mkdir()
        (self.t / "supplies/usb/type").write_text("USB\n")
        (self.t / "supplies/usb/online").write_text("1\n")
        body = 'n=0; any_event() { n=$((n + 1)); [ $n -gt 60 ]; }; dark; echo $n; exit 5\n'
        self.assertEqual(self.script(body), 5, self.note)
        self.assertNotIn("POWEROFF", self.text("ui"))
        (self.t / "supplies/usb/online").write_text("0\n")
        self.assertEqual(self.script(body), 42, self.note)

    def test_broken_screen_powers_off(self):
        self.assertEqual(self.script('ask "Hello"; exit 5\n', []), 42, self.note)

    def test_fail_screen_offers_restart_only(self):
        self.assertEqual(self.script('fail_screen "Stopped."\n'), 43, self.note)
        self.assertIn("restart", self.text("ui"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
