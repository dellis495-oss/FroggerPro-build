#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""The modem starts only after its storage devices exist and rmtfs runs (slot b crash of 2026-12-24)."""
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ramdisk  # noqa: E402

UNITS = ramdisk.UNITS_FROM


class Units(unittest.TestCase):
    def wait_script(self, dev, tries=300):
        line = re.search(r"^ExecStart=/bin/sh -c '(.*)'$", (UNITS / "ryu-modem-ready.service").read_text(), re.M)[1]
        return line.replace("/dev/", f"{dev}/").replace("-le 300", f"-le {tries}")

    def test_waits_for_devices_that_appear_late(self):
        with tempfile.TemporaryDirectory() as tmp:
            dev = Path(tmp)
            (dev / "disk/by-partlabel").mkdir(parents=True)
            names = ["disk/by-partlabel/modemst1", "disk/by-partlabel/modemst2", "disk/by-partlabel/fsg",
                     "disk/by-partlabel/fsc", "qcom_rmtfs_uio1"]

            def appear():
                for name in names:
                    time.sleep(0.2)
                    (dev / name).touch()
            t = threading.Thread(target=appear)
            t.start()
            r = subprocess.run(["sh", "-c", self.wait_script(dev)], capture_output=True, text=True, timeout=20)
            seen = (dev / names[-1]).exists()
            t.join()
            self.assertEqual((r.returncode, seen), (0, True), r.stderr)

    def test_gives_up_when_a_device_never_appears(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = subprocess.run(["sh", "-c", self.wait_script(tmp, 3)], capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 1)
            self.assertIn("the modem stays off", r.stderr)

    def test_no_one_shot_condition_and_the_modem_needs_rmtfs(self):
        for conf in (UNITS / "rmtfs.service.d").glob("*.conf"):
            self.assertNotRegex(conf.read_text(), r"(?m)^ConditionPathExists=.")
        # The reset must sort after the installed root's froggerpro.conf, which still has the condition.
        reset = UNITS / "rmtfs.service.d/zz-ryu-modem-ready.conf"
        self.assertRegex(reset.read_text(), r"(?m)^ConditionPathExists=$")
        self.assertGreater(reset.name, "froggerpro.conf")
        for unit in ("rmtfs", "ryu-modem"):
            self.assertIn("\nRequires=ryu-modem-ready.service\n", (UNITS / f"{unit}.service.d/zz-ryu-modem-ready.conf").read_text())
        self.assertIn("\nRestart=on-failure\n", reset.read_text())
        modem_conf = (UNITS / "ryu-modem.service.d/zz-ryu-modem-ready.conf").read_text()
        for daemon in ("rmtfs.service", "tqftpserv.service", "pd-mapper.service"):
            self.assertIn(f"is-active --quiet {daemon}", modem_conf)

    def test_early_boot_stages_every_unit(self):
        early = (HERE / "early").read_text()
        self.assertLess(early.index("mount_root"), early.index("stage_units"))
        self.assertLess(early.index("stage_units"), early.index("leave ||"))
        with tempfile.TemporaryDirectory() as tmp:
            source, out = Path(tmp) / "units", Path(tmp) / "run/systemd/system"
            for name in ramdisk.UNITS:
                (source / name).parent.mkdir(parents=True, exist_ok=True)
                (source / name).write_bytes((UNITS / name).read_bytes())
            r = subprocess.run(["bash", "-c", '. "$1"; log() { echo "$*"; }; stage_units "$2" "$3"', "bash",
                                str(HERE / "lib.sh"), str(out), str(source)], capture_output=True, text=True)
            self.assertEqual((r.returncode, r.stdout), (0, ""), r.stderr)
            for name in ramdisk.UNITS:
                self.assertEqual((out / name).read_bytes(), (UNITS / name).read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
