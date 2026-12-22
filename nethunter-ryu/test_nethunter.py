"""Offline unit tests for the RyuKaeru NetHunter Pro build configuration."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import brand

TOP = Path(__file__).resolve().parents[2]
FB = Path(__file__).resolve().parents[1]
LINUX = Path(os.environ.get("RYU_ROOT", TOP.parents[1] / "ryu-linux"))
BASE = LINUX / "ryu-linux-base"
DEVICE = LINUX / "pmaports/device/downstream/device-nothing-froggerpro"


class NetHunterTests(unittest.TestCase):
    def test_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("etc", "usr/lib", "usr/bin", "usr/share/applications", "usr/share/glib-2.0/schemas"):
                (root / folder).mkdir(parents=True)
            original = 'PRETTY_NAME="Kali GNU/Linux Rolling"\nID=kali\nID_LIKE=debian\nVERSION_ID="2026.4"\n'
            vendor = root / "usr/lib/os-release"
            vendor.write_text(original)
            (root / "etc/os-release").symlink_to("../usr/lib/os-release")
            for source, name in (("apps/ryu-control.py", "ryu-control"),
                                 ("apps/kaeru-osint-linux.py", "kaeru-osint"),
                                 ("bin/ryu-pair", "ryu-pair")):
                shutil.copyfile(BASE / source, root / "usr/bin" / name)
            desktop = root / "usr/share/applications"
            installer = (BASE / "install.sh").read_text()
            for key in brand.LAUNCHERS:
                filename = f"org.froggerpro.{key}.desktop"
                if key == "bootandroid":
                    shutil.copyfile(DEVICE / filename, desktop / filename)
                else:
                    data = installer.split(filename + '"', 1)[1].split("\n", 1)[1].split("\nEOF", 1)[0]
                    (desktop / filename).write_text(data + "\n")
            with patch.dict(os.environ, MMDEBSTRAP_HOOK="customize"):
                brand.install(root, TOP / "device/nothing/FroggerPro/branding")
            self.assertEqual(vendor.read_text(), original)
            identity = (root / "etc/os-release").read_text()
            self.assertIn("ID=kali", identity)
            self.assertIn("RyuKaeru NetHunter Pro", identity)
            for dest in brand.ASSETS.values():
                self.assertGreater((root / dest).stat().st_size, 0)
            schema = (root / "usr/share/glib-2.0/schemas/99_ryukaeru.gschema.override").read_text()
            self.assertIn("nethunter.desktop", schema)
            self.assertIn("org.gnome.Nautilus.desktop", schema)
            self.assertIn("[mobi.phosh.shell]", schema)
            self.assertIn("[org.gnome.desktop.session:Phosh]\nidle-delay=0", schema)
            for source in ("ac", "battery"):
                self.assertIn(f"sleep-inactive-{source}-type='nothing'", schema)
            self.assertNotIn("lock-enabled=false", schema)
            for path in desktop.glob("*.desktop"):
                self.assertIn("Icon=/usr/share/ryukaeru/icons/kaeru-", path.read_text())
                if shutil.which("desktop-file-validate"):
                    subprocess.run(["desktop-file-validate", path], check=True)
            for name in ("ryu-control", "kaeru-osint", "ryu-pair"):
                self.assertIn("RyuKaeru", (root / "usr/bin" / name).read_text())

    def test_phosh_session(self):
        cfg = FB / "nethunter-ryu"
        dropin = (cfg / "logind-session.conf").read_text()
        self.assertIn("Environment=XDG_VTNR=1", dropin)
        self.assertIn("TimeoutStopSec=8", dropin)
        self.assertIn("logind-session.conf", (cfg / "inputs.sh").read_text())
        hook = (cfg / "customize.sh").read_text()
        self.assertLess(hook.index('$WORK/logind-session.conf'),
                        hook.index('rm -rf -- "$r/tmp/ryukaeru-input"'))
        self.assertIn('var/lib/systemd/linger/ryu', hook)
        self.assertIn('disable lightdm.service', hook)

    def test_slotb_live_fixes(self):
        hook = (FB / "nethunter-ryu/customize.sh").read_text()
        self.assertIn("mask lightdm.service plymouth-start.service plymouth-quit.service", hook)
        self.assertIn("SystemMaxUse=512M", hook)
        self.assertIn("pstore.conf.d/70-ryukaeru.conf", hook)
        self.assertIn('ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"', hook)
        self.assertIn('pidns = "host"', hook)
        self.assertIn('mount_program = "/usr/bin/fuse-overlayfs"', hook)
        packages = (FB / "nethunter-ryu/packages").read_text().split()
        for name in ("podman", "crun", "fuse-overlayfs", "netavark"):
            self.assertIn(name, packages)
        self.assertIn("bin/ryu-box", (BASE / "install.sh").read_text())
        box = (BASE / "bin/ryu-box").read_text()
        self.assertIn("DisableSandboxFilesystem", box)
        self.assertNotIn("DisableSandbox\n", box)
        self.assertIn("VALIDSIG $ALARM_KEY", box)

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

    def test_hardware_kits(self):
        cfg = FB / "nethunter-ryu"
        rootfs = cfg / "hw/rootfs"
        for rel in ("etc/systemd/system/ryu-agm.service", "etc/systemd/system/ryu-audiopd.service",
                    "etc/systemd/system/ryu-bt.service", "etc/systemd/system/ryu-modem.service",
                    "etc/systemd/system/rmtfs.service.d/froggerpro.conf",
                    "etc/systemd/system/tqftpserv.service.d/froggerpro.conf",
                    "etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf",
                    "etc/udev/rules.d/59-froggerpro-ssc.rules", "etc/card-defs.xml", "etc/backend_conf.xml",
                    "usr/libexec/ryu-bt-attach", "usr/local/sbin/ryu-mobile-data",
                    "usr/local/libexec/ryu-call-audio"):
            self.assertTrue((rootfs / rel).exists(), rel)
        # Tracked overlay: config and scripts only. Bring-up sudo, Wi-Fi/APN profiles and
        # binaries or Qualcomm data stay out of git (stage-slotb-hw.sh handles those).
        for path in rootfs.rglob("*"):
            rel = path.relative_to(rootfs).as_posix()
            self.assertFalse(rel.startswith(("etc/sudoers", "etc/NetworkManager", "etc/acdbdata",
                                             "usr/lib/firmware", "var/")), rel)
            if path.is_file() and not path.is_symlink():
                self.assertNotEqual(path.read_bytes()[:4], b"\x7fELF", rel)
        self.assertIn("<name>PCM106</name>", (rootfs / "etc/card-defs.xml").read_text())
        inputs = (cfg / "inputs.sh").read_text()
        self.assertIn("logind-session.conf mobile hw", inputs)
        self.assertIn("stage-slotb-hw.sh\" --check", inputs)
        hook = (cfg / "customize.sh").read_text()
        self.assertIn('copy_tree "$WORK/hw/rootfs" "$r"', hook)
        self.assertIn('copy_tree "$WORK/slotb-hw" "$r"', hook)
        for unit in ("rmtfs.service", "tqftpserv.service", "ModemManager.service", "ryu-bt.service",
                     "ryu-audiopd.service", "ryu-agm.service", "ryu-mark-boot-successful.service"):
            self.assertIn(unit, hook.split("# Hardware kits.", 1)[1])
        self.assertNotIn("enable ryu-mobile-data", hook)
        # Unproven fix: shipped, but off until a crash log shows an ADSP crash.
        self.assertTrue((rootfs / "etc/systemd/system/ryu-adsp-recovery.service").exists())
        self.assertNotIn("ryu-adsp-recovery", hook)
        self.assertIn("plugdev,audio ryu", hook)
        packages = (cfg / "packages").read_text().split()
        for name in ("rmtfs", "tqftpserv", "modemmanager", "hexagonrpcd", "libssc2", "iio-sensor-proxy",
                     "libtinyalsa2", "android-libcutils", "python3-dbus", "wireplumber"):
            self.assertIn(name, packages)

    def test_stage_check_refuses_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([FB / "nethunter-ryu/stage-slotb-hw.sh"], capture_output=True, text=True,
                                    env={**os.environ, "SLOTB_HW": f"{tmp}/none"})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("--pull", result.stderr)

    def test_plan_and_guards(self):
        script = FB / "combined-build-only.sh"
        result = subprocess.run([script, "--nethunter"], capture_output=True, text=True, check=True)
        self.assertIn("NetHunter Pro", result.stdout)
        self.assertIn("/nethunter/", result.stdout)
        conflict = subprocess.run([script, "--debian", "--nethunter"], capture_output=True, text=True)
        self.assertNotEqual(conflict.returncode, 0)
        self.assertIn("Stopped:", conflict.stderr)

    def test_packages_list(self):
        pkgs = (Path(__file__).with_name("packages")).read_text().split()
        for required in ("kali-archive-keyring", "kali-linux-core", "nethunter", "hijacker",
                         "kalitorify", "network-scanner", "gir1.2-gtk-3.0", "gir1.2-adw-1",
                         "phosh", "squeekboard", "gnome-session-bin", "gnome-session-common",
                         "systemd-timesyncd", "protection-domain-mapper",
                         "nmap", "aircrack-ng"):
            self.assertIn(required, pkgs)
        self.assertNotIn("debian-archive-keyring", pkgs)


if __name__ == "__main__":
    unittest.main()
