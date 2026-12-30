# SPDX-License-Identifier: GPL-3.0-only
"""Offline unit tests for kaeru_dolphy_core.py."""
from pathlib import Path
import os
import select
import unittest.mock
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_dolphy_core as core  # noqa: E402

SUB_SAMPLE = """Filetype: Flipper SubGhz RAW File
Version: 1
Frequency: 433920000
Preset: FuriHalSubGhzPresetOok650Async
Protocol: RAW
RAW_Data: 500 -500 1000 -500
"""

IR_SAMPLE = """Filetype: Flipper IR signals file
Version: 1
#
name: Power
type: parsed
protocol: NEC
address: 04 00 00 00
command: 08 00 00 00
#
name: Custom
type: raw
frequency: 38000
duty_cycle: 0.33
data: 9000 4500 560 560
"""

NFC_SAMPLE = """Filetype: Flipper NFC device
Version: 2
Device type: NTAG215
UID: 04 A1 B2 C3 D4 E5 F6
Block 0: 04 A1 B2 C3
Block 1: D4 E5 F6 48
"""

DUCKY_SAMPLE = """REM Open terminal demo
DEFAULT_DELAY 100
DELAY 500
STRINGLN echo hello
ENTER
"""


class DolphyCoreTests(unittest.TestCase):
    def test_discover_serial_ports(self):
        with tempfile.TemporaryDirectory() as d:
            dev = Path(d) / "dev"
            dev.mkdir()
            (dev / "ttyACM0").write_text("")
            (dev / "ttyUSB1").write_text("")
            (dev / "ttyS0").write_text("")
            ports = core.discover_serial_ports(dev_root=dev, sys_usb_root=Path(d) / "sys")
            self.assertEqual([p.name for p in ports], ["ttyACM0", "ttyUSB1"])

    def test_frame_and_strip_cli(self):
        self.assertEqual(core.frame_cli_command("device_info"), b"device_info\r\n")
        for bad in ("", "   ", "cmd\nreboot", "x\x00y", "a" * 300):
            with self.assertRaises(ValueError):
                core.frame_cli_command(bad)
        raw = "\x1b[32mdevice_info\r\nhardware_model: Flipper Zero\r\n>: "
        self.assertEqual(core.strip_cli_echo(raw, "device_info"), "hardware_model: Flipper Zero")

    def test_parse_sub(self):
        ok = core.detect_and_parse("gate.sub", SUB_SAMPLE)
        self.assertTrue(ok.valid)
        self.assertEqual(ok.kind, "sub")
        self.assertIn("433.92 MHz", ok.summary)
        bad = core.parse_sub_file("Filetype: Flipper SubGhz RAW File\nVersion: 1\nFrequency: 433920000\nProtocol: RAW\n")
        self.assertFalse(bad.valid)

    def test_parse_ir(self):
        ok = core.detect_and_parse("tv.ir", IR_SAMPLE)
        self.assertTrue(ok.valid)
        self.assertIn("2 signals", ok.summary)
        bad = core.parse_ir_file("Filetype: Flipper IR signals file\nVersion: 1\n#\nname: Broken\ntype: parsed\n")
        self.assertFalse(bad.valid)

    def test_parse_nfc(self):
        ok = core.detect_and_parse("card.nfc", NFC_SAMPLE)
        self.assertTrue(ok.valid)
        self.assertIn("2 block/page", ok.summary)
        bad = core.parse_nfc_file("Filetype: Flipper NFC device\nVersion: 2\nUID: ZZZZ\n")
        self.assertFalse(bad.valid)

    def test_parse_ducky(self):
        ok = core.detect_and_parse("demo.txt", DUCKY_SAMPLE)
        self.assertTrue(ok.valid)
        self.assertEqual(ok.fields["Commands"], "4")
        self.assertEqual(ok.fields["Total delay (ms)"], "600")
        bad = core.parse_ducky_script("DELAY fast\nBOGUS_OP 1\n")
        self.assertFalse(bad.valid)
        self.assertEqual(len(bad.errors), 2)

    def test_send_serial_rejects_unsafe_path(self):
        with self.assertRaises(ValueError):
            core.send_serial_command("/tmp/fake", "device_info")


class FlipperOverSerial(unittest.TestCase):
    """A terminal pair instead of the USB port; the other end behaves like a Flipper."""

    def flipper(self, greet=True):
        import pty, threading, tty
        ours, theirs = pty.openpty()
        tty.setraw(theirs)
        self.heard = []

        def run():
            if greet:
                os.write(ours, b"\r\n  _.-- Welcome to Flipper Zero Command Line Interface!\r\n\r\n>: ")
            line = b""
            while True:
                try:
                    data = os.read(ours, 1)
                except OSError:
                    return
                if data == b"\x03":
                    self.heard.append("^C")
                    os.write(ours, b"\r\n>: ")
                elif data == b"\r":
                    self.heard.append(line.decode())
                    if line == b"subghz rx 433920000":
                        os.write(ours, line + b"\r\nListening at 433920000\r\n")
                    else:
                        os.write(ours, line + b"\r\nhardware_model: Flipper Zero\r\n\r\n>: ")
                    line = b""
                elif data != b"\n":
                    line += data
        threading.Thread(target=run, daemon=True).start()
        self.addCleanup(os.close, theirs)

        def read(seconds):
            return os.read(theirs, 4096) if select.select([theirs], [], [], seconds)[0] else b""
        return read, lambda data: os.write(theirs, data)

    def test_the_greeting_is_not_the_answer(self):
        for greet in (True, False):
            read, write = self.flipper(greet)
            out = core._talk(read, write, core.frame_cli_command("device_info"), "device_info", 2.0)
            self.assertEqual(out, "hardware_model: Flipper Zero")

    def test_listening_is_ended(self):
        read, write = self.flipper()
        cmd = "subghz rx 433920000"
        with unittest.mock.patch.object(core, "LISTENING", core.re.compile("never")):
            out = core._talk(read, write, core.frame_cli_command(cmd), cmd, 0.5)
        self.assertEqual(out, "Listening at 433920000")
        self.assertEqual(self.heard, ["^C", cmd, "^C"])

    def test_pasted_text_is_judged_by_its_content(self):
        nfc = "Filetype: Flipper NFC device\nVersion: 4\nDevice type: NTAG215\nUID: 04 AA\nPage 0: 00"
        self.assertEqual(core.detect_and_parse("old.sub", nfc).kind, "nfc")
        self.assertEqual(core.detect_and_parse("", "REM hi\nALTSTRING x\nID 1234:5678").valid, True)

    def test_ducky_tab_separator(self):
        parsed = core.parse_ducky_script("DELAY\t250\nSTRING\thello\n")
        self.assertTrue(parsed.valid)
        self.assertEqual(parsed.fields["Total delay (ms)"], "250")


if __name__ == "__main__":
    unittest.main()
