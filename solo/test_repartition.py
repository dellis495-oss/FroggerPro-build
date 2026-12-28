# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""repartition.sh against a simulated phone whose disk is a sparse file. The real on-phone script runs."""
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
import zlib
from pathlib import Path

FB = Path(__file__).resolve().parents[1]
LBAS = 61390848
FASTBOOT = r'''#!/bin/bash
mode=$(<"$T/mode")
if [[ $1 == devices ]]; then [[ $mode != fastboot ]] || echo "X1 fastboot"; exit 0; fi
shift 2
[[ $mode == fastboot ]] || exit 1
[[ $1 == getvar ]] || echo "$*" >> "$T/log"
size() { od -An -tu8 -j$((8192 + ($1 - 1) * 128 + 32)) -N16 "$T/disk" | {
    read -r a b; ((b)) && printf '0x%X\n' $(((b - a + 1) * 4096)); }; }
case "$*" in
  "getvar product") v=${T_PRODUCT-FroggerPro} ;; "getvar unlocked") v=${T_UNLOCKED-yes} ;;
  "getvar battery-soc-ok") v=yes ;; "getvar current-slot") v=$(<"$T/slot") ;;
  "getvar snapshot-update-status") v=${T_SNAP-none} ;;
  "getvar partition-size:userdata") v=$(size 13) ;; "getvar partition-size:ryu_linux") v=$(size 14) ;;
  "set_active a") echo a > "$T/slot" ;; "reboot recovery") echo recovery > "$T/mode" ;;
esac
[[ $1 != getvar ]] || { [[ -n $v ]] && echo "$2: $v" >&2 || echo "getvar:$2 FAILED" >&2; }
'''
ADB = r'''#!/bin/bash
[[ $1 != -s ]] || shift 2
[[ $(<"$T/mode") == recovery ]] || exit 1
here() { local t=${1//\/tmp\/ryu-gpt/$T/gpt}; echo "${t//\/dev\/block\/sda/$T/disk}"; }
case "$1 ${2:-}" in
  get-state*) echo recovery ;; root*) ;; "reboot bootloader") echo fastboot > "$T/mode" ;;
  push*) cp "$2" "$(here "$3")" ;;
  "shell id") echo "${T_UID-0}" ;; "shell readlink") echo /dev/block/sda13 ;; "shell sync"*|"shell echo"*) ;;
  *) c=$(here "${*:2}")
     [[ $c != *repartition-55g* || -z ${T_CUT-} ]] || exit 1
     SDA_DISK=$T/disk SDA_MOUNTS=$T/mounts SDA_HOLDERS=$T/none sh -c "${c//TMPDIR=\/tmp/TMPDIR=$T}" ;;
esac
'''


class Repartition(unittest.TestCase):
    def setUp(self):
        t = self.t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t)
        (t / "bin").mkdir()
        shutil.copy(FB / "solo/repartition.sh", t)          # the folder people download
        shutil.copytree(FB / "dualboot-45g/grow-55g", t / "partition", ignore=shutil.ignore_patterns("tables", "__py*"))
        for name, text in (("fastboot", FASTBOOT), ("adb", ADB), ("sleep", "#!/bin/sh\n"), ("sgdisk", "#!/bin/sh\n"),
                           ("blockdev", f"#!/bin/sh\n[ $1 = --getsz ] && echo {LBAS * 8}\n")):
            (t / "bin" / name).write_text(text)
            (t / "bin" / name).chmod(0o755)
        for name, text in (("mode", "fastboot"), ("slot", "a"), ("mounts", "none / rootfs\n"), ("log", "")):
            (t / name).write_text(text)
        self.write_table(61390842)

    def write_table(self, end):
        entries = bytearray(4 * 4096)
        for n in range(1, 14):
            first, last, name = (2515528, end, "userdata") if n == 13 else (n * 8, n * 8 + 7, f"p{n}")
            struct.pack_into("<16s16sQQQ72s", entries, (n - 1) * 128, b"T" * 16, bytes([n]) * 16, first, last,
                             n << 48, name.encode("utf-16le"))
        crc = zlib.crc32(entries[:4096])

        def header(cur, bak, table):
            h = bytearray(struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x10000, 92, 0, 0, cur, bak, 6, LBAS - 6,
                                      b"D" * 16, table, 32, 128, crc))
            struct.pack_into("<I", h, 16, zlib.crc32(h))
            return bytes(h).ljust(4096, b"\0")
        with (self.t / "disk").open("wb") as disk:
            disk.truncate(LBAS * 4096)
            disk.write(bytes(4096) + header(1, LBAS - 1, 2) + entries)
            disk.seek((LBAS - 5) * 4096)
            disk.write(bytes(entries) + header(LBAS - 1, 1, LBAS - 5))
        self.stock = self.table()

    def table(self):
        with (self.t / "disk").open("rb") as disk:
            start = disk.read(6 * 4096)
            disk.seek((LBAS - 5) * 4096)
            return start, disk.read()

    def go(self, *args, answer="", **env):
        r = subprocess.run([self.t / "repartition.sh", *args], input=answer + "\n", text=True, capture_output=True,
                           timeout=60, env={**os.environ, "PATH": f"{self.t}/bin:{os.environ['PATH']}", "T": str(self.t), **env})
        return r.returncode, r.stdout + r.stderr

    def log(self):
        return (self.t / "log").read_text().splitlines()

    def test_make_then_undo(self):
        code, out = self.go("--make", answer="ERASE MY PHONE")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.log(), ["reboot recovery", "erase userdata", "-w"])
        start, _ = self.table()
        self.assertEqual(struct.unpack_from("<QQ", start, 8192 + 13 * 128 + 32), (46972672, 61390591))
        self.assertIn("Nothing was changed", self.go("--make")[1])
        (self.t / "slot").write_text("b")                    # undo is usually started from Linux
        self.assertIn("not confirmed", self.go("--undo", answer="ERASE MY PHONE")[1])
        shutil.rmtree(next(self.t.glob("partition-backup-*")))
        code, out = self.go("--undo", answer="ERASE ANDROID AND LINUX")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.table(), self.stock)

    def test_refusals_change_nothing(self):
        yes = {"answer": "ERASE MY PHONE"}
        for env, text in (({"T_PRODUCT": "other"}, "not a Nothing Phone"), ({"T_UNLOCKED": "no"}, "locked"),
                          ({"T_SNAP": "merging"}, "update is not finished"), ({"T_UID": "2000"}, "no adb root"),
                          ({"T_CUT": "1"}, "table was not written")):
            with self.subTest(text):
                (self.t / "mode").write_text("fastboot")
                code, out = self.go("--make", **yes, **env)
                self.assertNotEqual(code, 0)
                self.assertIn(text, out)
        (self.t / "mode").write_text("fastboot")
        self.assertIn("not confirmed", self.go("--make", answer="yes")[1])
        (self.t / "slot").write_text("b")
        self.assertIn("slot A is not active", self.go("--make", **yes)[1])
        self.assertEqual(self.table(), self.stock)
        self.assertNotIn("-w", self.log())
        self.assertNotIn("erase userdata", self.log())

    def test_other_storage_size(self):
        self.write_table(61390000)
        self.assertIn("unknown partition sizes", self.go("--make", answer="ERASE MY PHONE")[1])
        self.assertEqual(self.table(), self.stock)
        self.assertEqual(self.log(), [])

    def test_plan_needs_no_phone(self):
        (self.t / "mode").write_text("off")
        self.assertEqual(self.go()[0], 0)


if __name__ == "__main__":
    unittest.main()
