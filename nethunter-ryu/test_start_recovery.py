#!/usr/bin/env python3
"""ryu-start-recovery against files in a throwaway directory. Nothing real is touched."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

TOOL = Path(__file__).resolve().parent / "hw/rootfs/usr/libexec/ryu-start-recovery"
ANDROID = b"ANDROID!".ljust(4096, b"\0")
LINUX = (b"ANDROID!" + b"\0" * 36 + b"quiet pmos_root_uuid=x").ljust(4096, b"\0")
SLOTDATA = b"slot data that is not ours"


@unittest.skipIf(os.geteuid() == 0, "never as root")
class StartRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.parts = self.root / "dev/disk/by-partlabel"
        self.parts.mkdir(parents=True)
        self.part("boot_a", ANDROID)
        self.part("recovery_a", ANDROID)
        self.part("misc", bytes(2048) + SLOTDATA)
        self.stub("usr/local/sbin/ryu-slotctl")
        self.stub("usr/bin/systemctl")

    def part(self, name, data):
        (self.parts / name).write_bytes(data)

    def stub(self, path, code=0):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        # Notes what misc held when it was called.
        file.write_text(f'#!/bin/sh\necho "{file.name} $* $(head -c 13 {self.parts}/misc | tr -d "\\0")" >> {self.root}/log\n'
                        f'[ {code} = 0 ] || echo "stub failed" >&2\nexit {code}\n')
        file.chmod(0o755)

    def run_tool(self, *args):
        return subprocess.run([TOOL, *args], env={**os.environ, "RYU_RECOVERY_TEST_ROOT": str(self.root)},
                              capture_output=True, text=True)

    def log(self):
        file = self.root / "log"
        return file.read_text().splitlines() if file.exists() else []

    def misc(self):
        return (self.parts / "misc").read_bytes()

    def test_request_first_then_slot_then_restart(self):
        self.assertEqual(self.run_tool().returncode, 0)
        self.assertEqual(self.log(), ["ryu-slotctl -s a boot-recovery", "systemctl reboot boot-recovery"])
        message = self.misc()
        self.assertEqual(message[:32].rstrip(b"\0"), b"boot-recovery")
        self.assertEqual(message[64:832].rstrip(b"\0"), b"recovery\n")   # no arguments: only the menu
        self.assertEqual(message[2048:], SLOTDATA)

    def test_check_changes_nothing(self):
        before = self.misc()
        self.assertEqual(self.run_tool("--check").returncode, 0)
        self.assertEqual((self.misc(), self.log()), (before, []))

    def refused(self):
        before = self.misc() if (self.parts / "misc").exists() else None
        result = self.run_tool()
        self.assertEqual(result.returncode, 1)
        self.assertIn("Nothing was changed", result.stderr)
        self.assertEqual(self.log(), [])
        if before is not None:
            self.assertEqual(self.misc(), before)

    def test_refuses_without_android_in_slot_a(self):
        for data in (LINUX, bytes(4096), b"ANDROID!"):
            self.part("boot_a", data)
            self.refused()

    def test_refuses_without_a_recovery(self):
        self.part("recovery_a", bytes(4096))
        self.refused()

    def test_keeps_a_waiting_wipe(self):
        self.part("misc", b"boot-recovery".ljust(64, b"\0") + b"recovery\n--wipe_data\n".ljust(1984, b"\0") + SLOTDATA)
        self.refused()

    def test_refuses_without_misc(self):
        (self.parts / "misc").unlink()
        self.refused()

    def test_failed_slot_switch_takes_the_request_back(self):
        self.stub("usr/local/sbin/ryu-slotctl", 1)
        result = self.run_tool()
        self.assertEqual(result.returncode, 1)
        self.assertIn("stub failed", result.stderr)
        self.assertEqual(self.misc(), bytes(2048) + SLOTDATA)
        self.assertEqual(len(self.log()), 1)   # no restart

    def test_failed_restart_is_reported(self):
        self.stub("usr/bin/systemctl", 1)
        result = self.run_tool()
        self.assertEqual(result.returncode, 1)
        self.assertIn("next restart", result.stderr)

    def test_unknown_argument(self):
        self.assertEqual(self.run_tool("--now").returncode, 2)
        self.assertEqual(self.log(), [])


if __name__ == "__main__":
    unittest.main()
