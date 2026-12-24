#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""leave() must end every early boot process and then let Linux start.

Runs the shipped lib.sh under the shipped arm64 busybox as PID 1 of a new PID namespace. leave()
kills everything it can see, so the script stops first unless it really is isolated.
"""
import os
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

    def test_probe_refuses_to_run_without_isolation(self):
        r = subprocess.run([*[a for a in ISOLATE if a not in ("--pid", "--kill-child")], "sh", "-c",
                            MOUNTS.replace("mount -t proc proc", "mount --rbind /proc"), "sh", self.tree, "x", "nothing"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((r.returncode, r.stdout), (99, "NOT ISOLATED\n"), r.stderr)


if __name__ == "__main__":
    unittest.main()
