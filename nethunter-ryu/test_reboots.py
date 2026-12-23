"""Offline tests for the slot b reboot fixes: charging screen, ADSP recovery, log retention."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

FB = Path(__file__).resolve().parents[1]


class RebootTests(unittest.TestCase):
    def test_what_the_image_enables(self):
        rootfs = FB / "nethunter-ryu/hw/rootfs"
        hook = (FB / "nethunter-ryu/customize.sh").read_text()
        self.assertIn("enable ryu-reboot-marker.service", hook)
        self.assertIn("MaxRetentionSec=0", hook)
        self.assertIn("kernel.hung_task_warnings = -1", (rootfs / "etc/sysctl.d/90-ryu-hung-task.conf").read_text())
        # Unproven fix: shipped, but off until a crash log shows an ADSP crash.
        self.assertTrue((rootfs / "etc/systemd/system/ryu-adsp-recovery.service").exists())
        self.assertNotIn("ryu-adsp-recovery", hook)

    def test_adsp_recovery_leaves_modem_alone(self):
        tool = FB / "nethunter-ryu/hw/rootfs/usr/libexec/ryu-adsp-recovery"
        with tempfile.TemporaryDirectory() as tmp:
            for n, name in enumerate(("4080000.remoteproc-mss", "3000000.remoteproc-adsp")):
                r = Path(tmp) / f"remoteproc{n}"
                r.mkdir()
                for key, value in (("name", name), ("state", "running"), ("recovery", "disabled")):
                    (r / key).write_text(value + "\n")
            modem, adsp = (Path(tmp) / f"remoteproc{n}/recovery" for n in (0, 1))
            env = {**os.environ, "RYU_RPROC_SYSFS": tmp, "RYU_RPROC_WAIT": "0"}
            for args, want in (([], "disabled"), (["on"], "enabled"), (["off"], "disabled")):
                subprocess.run(["sh", str(tool), *args], env=env, check=True, stdout=subprocess.DEVNULL)
                self.assertEqual(adsp.read_text().strip(), want)
                self.assertEqual(modem.read_text().strip(), "disabled")
            (adsp.parent / "name").write_text("cdsp\n")
            self.assertNotEqual(subprocess.run(["sh", str(tool), "on"], env=env, stderr=subprocess.DEVNULL).returncode, 0)

    def test_charger_generator(self):
        gen = FB / "nethunter-ryu/hw/rootfs/usr/lib/systemd/system-generators/ryu-charger-generator"
        cases = (('androidboot.mode = "charger"\n', None, True), ("androidboot.mode=charger\n", None, True),
                 ('androidboot.mode = "normal"\n', None, False), ("", None, False),
                 ('androidboot.mode = "charger"\n', "etc/ryu-charger.disabled", False),
                 ('androidboot.mode = "charger"\n', "var/lib/ryu-charger/rebooting", False))
        for text, marker, want in cases:
            with self.subTest(text=text, marker=marker), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "bootconfig").write_text(text)
                if marker:
                    (root / marker).parent.mkdir(parents=True)
                    (root / marker).touch()
                early = root / "early"
                early.mkdir()
                subprocess.run(["sh", str(gen), str(root), str(early), str(root)], check=True,
                               env={**os.environ, "RYU_BOOTCONFIG": str(root / "bootconfig"), "RYU_ROOT": tmp})
                self.assertEqual((early / "default.target").is_symlink(), want)

    def test_charger_decisions(self):
        path = FB / "nethunter-ryu/hw/rootfs/usr/libexec/ryu-charger"
        module = {"__name__": "ryu_charger"}
        exec(compile(path.read_text(), str(path), "exec"), module)
        new = module["Charger"]
        c = new(0)                                    # plugged in: stay, screen goes dark
        self.assertIsNone(c.action(500, True))
        self.assertFalse(c.lit(500))
        c.key(501, 1); c.key(501.2, 0)                # short press only lights it
        self.assertTrue(c.lit(502))
        self.assertIsNone(c.action(503, True))
        c.key(510, 1)                                 # hold starts the desktop
        self.assertIsNone(c.action(511, True))
        self.assertEqual(c.action(511.5, True), "desktop")
        c = new(0)                                    # a blip is not an unplug
        c.action(20, True)
        self.assertIsNone(c.action(29, False))
        c.action(29.5, True)
        self.assertIsNone(c.action(39, False))
        self.assertEqual(c.action(39.5, False), "poweroff")
        c = new(0)                                    # readings lost: never power off
        c.action(20, True)
        self.assertIsNone(c.action(9999, None))
        c = new(0)                                    # no charger readings: do not strand the owner
        self.assertIsNone(c.action(59, None))
        self.assertEqual(c.action(60, None), "desktop")
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(module["plugged"](tmp))
            for name, kind, online in (("battery", "Battery", None), ("usb", "USB_PD", "0"), ("wireless", "Wireless", "0")):
                (Path(tmp) / name).mkdir()
                (Path(tmp) / name / "type").write_text(kind)
                if online:
                    (Path(tmp) / name / "online").write_text(online)
            self.assertIs(module["plugged"](tmp), False)
            (Path(tmp) / "usb/online").write_text("1")
            self.assertIs(module["plugged"](tmp), True)


if __name__ == "__main__":
    unittest.main()
