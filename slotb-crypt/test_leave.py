#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""leave() must end every early boot process and then let Linux start.

Runs the shipped lib.sh under the shipped arm64 busybox as PID 1 of a new PID namespace. leave()
kills everything it can see, so the script stops first unless it really is isolated.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
APKS = Path(os.environ.get("SLOTB_CRYPT_APKS", HERE.parents[1] / "slotb-crypt-apks"))
ISOLATE = ["unshare", "--user", "--map-root-user", "--mount", "--pid", "--fork", "--kill-child"]
MOUNTS = """set -e
mount -t proc proc "$1/proc"; mount -t tmpfs run "$1/run"; mount --rbind /dev "$1/dev"
exec chroot "$1" /bin/ash /probe "$2" "$3"
"""
PROBE = """
[ $$ = 1 ] && [ "$(busybox readlink /proc/self/ns/pid)" != "$1" ] || { echo "NOT ISOLATED"; exit 99; }
set -euo pipefail
. /ryu/lib.sh
udevadm() { :; }
set_virtual_connectors() { :; }
log() { echo "$*" >> $RUN/log; }
mkdir $RUN
log started
case $2 in
    readers) mkfifo /run/a /run/b; exec 8<>/run/a 9<>/run/b; INPUTS="/run/a /run/b"; start_inputs ;;
    daemon) busybox setsid busybox sleep 300 & ;;
    passphrase) P=secret; ( while :; do sleep 1; done ) & P= ;;
esac
sleep 1
result=0
leave || result=$?
echo "leave $result"
for p in /proc/[0-9]*; do
    [ $p = /proc/1 ] || [ -z "$(tr '\\0' ' ' < $p/cmdline)" ] || echo "alive: $(tr '\\0' ' ' < $p/cmdline)"
done
[ ! -e /proc/1/fd/7 ] || echo "events still open"
cat /run/ryu-early.log
"""

# All of early from a tmpfs, like the real ramdisk. Hardware and disk are stand-ins: this shows
# the hand-over to Linux, not the encryption (live_test.py does that).
EARLY = """set -e
mount -t tmpfs root "$1/new"; cp -ax "$1/tree/." "$1/new"; mount -t proc proc "$1/new/proc"
mount -t tmpfs run "$1/new/run"; mount --rbind /dev "$1/new/dev"; mount --rbind /sys "$1/new/sys"
cat "$1/stand-ins" >> "$1/new/ryu/lib.sh"; mkdir "$1/new/linux"; mount --bind "$1/linux" "$1/new/linux"
exec chroot "$1/new" /ryu/early
"""
STAND_INS = """
[ $$ = 1 ] && [ "$(busybox readlink /proc/self/ns/pid)" != "HOST" ] || { echo "NOT ISOLATED"; exit 99; }
start_system() { mkdir $RUN; mkfifo /run/a; exec 8<>/run/a; INPUTS=/run/a; log started; }
load_modules() { :; }
start_udev() { busybox setsid busybox sleep 300 & }
udevadm() { :; }
wait_for_display() { :; }
find_root() { P2=/none; }
open_root() { P=secret; ( while :; do sleep 1; done ) & }
check_root() { [ -z "$P" ]; }
mount_root() { mkdir -p /sysroot; mount --bind /linux /sysroot; }
map_android() { :; }
log() { echo "$*" >> $RUN/log; }
fail_screen() { trap - EXIT; echo "FAIL: $1"; exit 1; }
"""
INIT = """#!/usr/bin/busybox ash
echo "LINUX $$"
for p in /proc/[0-9]*; do
    [ $p = /proc/1 ] || [ -z "$(busybox tr '\\0' ' ' < $p/cmdline)" ] || echo "alive: $(busybox tr '\\0' ' ' < $p/cmdline)"
done
[ ! -e /proc/1/fd/7 ] || echo "events still open"
[ -c /dev/null ] && [ -d /sys/class ] && [ -e /run/ryu-early.log ] && [ ! -e /run/ryu-early ] && echo ready
"""


def isolation_works():
    return subprocess.run([*ISOLATE, "true"], capture_output=True).returncode == 0


@unittest.skipUnless(APKS.is_dir(), f"no pinned packages in {APKS} (set SLOTB_CRYPT_APKS)")
@unittest.skipUnless(isolation_works(), "cannot make a PID namespace here")
class Leave(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="slotb-leave-", dir="/var/tmp")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.tree = Path(cls.tmp.name) / "tree"
        cls.tree.mkdir()
        subprocess.run([sys.executable, HERE / "ramdisk.py", "--packages", APKS, "--tree", cls.tree],
                       check=True, capture_output=True)
        (cls.tree / "probe").write_text(PROBE)

    def leave(self, case):
        r = subprocess.run([*ISOLATE, "sh", "-c", MOUNTS, "sh", self.tree, os.readlink("/proc/self/ns/pid"), case],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r.stdout.splitlines()

    def test_nothing_left_to_kill(self):
        self.assertEqual(self.leave("nothing"), ["leave 0", "started"])

    def test_input_readers_do_not_reach_linux(self):
        self.assertEqual(self.leave("readers"), ["leave 0", "started"])

    def test_daemon_does_not_reach_linux(self):
        self.assertEqual(self.leave("daemon"), ["leave 0", "started"])

    def test_copies_of_the_passphrase_do_not_reach_linux(self):
        self.assertEqual(self.leave("passphrase"), ["leave 0", "started"])

    def test_early_hands_over_to_linux(self):
        base = Path(self.tmp.name)
        linux = base / "linux"
        for d in ("usr/lib", "usr/bin", "sbin", "dev", "proc", "sys", "run"):
            (linux / d).mkdir(parents=True)
        (linux / "lib").symlink_to("usr/lib")
        for f in ("usr/bin/busybox", "usr/lib/ld-musl-aarch64.so.1"):
            shutil.copy2(self.tree / f, linux / f)
        (linux / "sbin/init").write_text(INIT)
        (linux / "sbin/init").chmod(0o755)
        (base / "new").mkdir()
        (base / "stand-ins").write_text(STAND_INS.replace("HOST", os.readlink("/proc/self/ns/pid")))
        r = subprocess.run([*ISOLATE, "sh", "-c", EARLY, "sh", base], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.stdout.splitlines(), ["LINUX 1", "ready"], r.stderr)

    def test_probe_refuses_to_run_without_isolation(self):
        r = subprocess.run([*[a for a in ISOLATE if a not in ("--pid", "--kill-child")], "sh", "-c",
                            MOUNTS.replace("mount -t proc proc", "mount --rbind /proc"), "sh", self.tree, "x", "nothing"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (99, "NOT ISOLATED\n"), r.stderr)


if __name__ == "__main__":
    unittest.main()
