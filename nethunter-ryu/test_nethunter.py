"""Offline unit tests for the RyuKaeru NetHunter Pro build configuration."""
import hashlib
import types
import runpy
import ctypes
import sys
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import brand

TOP = Path(os.environ.get("ANDROID_ROOT", Path(__file__).resolve().parents[2]))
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
            self.assertIn("[org.gnome.desktop.session:Phosh]\nidle-delay=120", schema)
            self.assertIn("[org.gnome.desktop.screensaver:Phosh]\nlock-enabled=true\nlock-delay=0", schema)
            self.assertIn("\nambient-enabled=false\n", schema)  # the light sensor reads 0 lux
            for source in ("ac", "battery"):
                self.assertIn(f"sleep-inactive-{source}-type='nothing'", schema)
            self.assertNotIn("lock-enabled=false", schema)
            self.assertIn("show-battery-percentage=true", schema)
            # Phosh scale 3 leaves Console ~42 columns; 0.6 fits Kali's 80-column help and TUIs.
            self.assertIn("[org.gnome.Console]\nfont-scale=0.6", schema)
            # The power key did nothing until gsd stopped grabbing/acting on it.
            self.assertIn("[org.gnome.settings-daemon.plugins.media-keys:Phosh]\npower-static=['']", schema)
            self.assertIn("power-button-action='nothing'", schema)
            packages = (FB / "nethunter-ryu/packages").read_text().split()
            for name in ("fonts-noto-core", "fonts-noto-cjk"):  # U+2B7E (keyboard), U+327F (Kali prompt)
                self.assertIn(name, packages)
            # GNOME Settings' About page reads these through systemd-hostnamed.
            info = (root / "etc/machine-info").read_text()
            self.assertIn("HARDWARE_VENDOR=Nothing\n", info)
            self.assertIn('HARDWARE_MODEL="Phone (4a) Pro"\n', info)
            hook = (FB / "nethunter-ryu/customize.sh").read_text()
            self.assertIn("update-locale LANG=en_US.UTF-8", hook)
            for path in desktop.glob("*.desktop"):
                self.assertIn("Icon=/usr/share/ryukaeru/icons/kaeru-", path.read_text())
                if shutil.which("desktop-file-validate"):
                    subprocess.run(["desktop-file-validate", path], check=True)
            for name in ("ryu-control", "kaeru-osint", "ryu-pair"):
                self.assertIn("RyuKaeru", (root / "usr/bin" / name).read_text())

    def test_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("etc", "usr/lib", "usr/share/glib-2.0/schemas"):
                (root / folder).mkdir(parents=True)
            (root / "usr/lib/os-release").write_text('PRETTY_NAME="Kali GNU/Linux Rolling"\nID=kali\n')
            (root / "etc/os-release").symlink_to("../usr/lib/os-release")
            with patch.dict(os.environ, MMDEBSTRAP_HOOK="customize"):
                brand.install_plain(root)
            self.assertEqual((root / "etc/hostname").read_text(), "kali\n")
            self.assertTrue((root / "etc/os-release").is_symlink())
            for path in root.rglob("*"):
                if path.is_file():
                    self.assertNotRegex(path.read_text().lower(), r"kaeru|ryu", str(path))
            schema = (root / "usr/share/glib-2.0/schemas/99_froggerpro.gschema.override").read_text()
            for need in ("idle-delay=120", "[org.gnome.desktop.screensaver:Phosh]\nlock-enabled=true\nlock-delay=0", "ambient-enabled=false", "power-button-action='nothing'", "power-static=['']"):
                self.assertIn(need, schema)
        script = FB / "combined-build-only.sh"
        plan = subprocess.run(["bash", script, "--nethunter", "--plain"], text=True, capture_output=True)
        self.assertIn("plain Kali NetHunter Pro (user kali", plan.stdout)
        bad = subprocess.run(["bash", script, "--debian", "--plain"], text=True, capture_output=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_phosh_session(self):
        cfg = FB / "nethunter-ryu"
        dropin = (cfg / "logind-session.conf").read_text()
        self.assertIn("Environment=XDG_VTNR=1", dropin)
        self.assertIn("TimeoutStopSec=8", dropin)
        self.assertIn("logind-session.conf", (cfg / "inputs.sh").read_text())
        hook = (cfg / "customize.sh").read_text()
        self.assertLess(hook.index('$WORK/logind-session.conf'),
                        hook.index('rm -rf -- "$r/tmp/ryukaeru-input"'))
        self.assertIn('var/lib/systemd/linger/$LINUX_USER', hook)
        self.assertIn('disable lightdm.service', hook)

    def test_slotb_live_fixes(self):
        hook = (FB / "nethunter-ryu/customize.sh").read_text()
        self.assertIn("mask lightdm.service plymouth-start.service plymouth-quit.service", hook)
        self.assertIn("SystemMaxUse=512M", hook)
        # The clock starts weeks behind, so an age limit deletes the log of the start itself.
        self.assertIn("\nMaxRetentionSec=0\n", hook)
        self.assertIn('touch "$r/usr/lib/clock-epoch"', hook)
        self.assertIn("pstore.conf.d/70-$TAG.conf", hook)
        self.assertIn('ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"', hook)
        self.assertIn('pidns = "host"', hook)
        self.assertIn('mount_program = "/usr/bin/fuse-overlayfs"', hook)
        self.assertNotIn("\ngraphroot =", hook)
        self.assertIn("flatpak remote-add --system --if-not-exists flathub", hook)
        packages = (FB / "nethunter-ryu/packages").read_text().split()
        for name in ("podman", "crun", "fuse-overlayfs", "netavark", "uidmap", "passt"):
            self.assertIn(name, packages)
        # Recommends are off, and iputils-ping only Recommends the sysctl that lets
        # the ryu user ping (net.ipv4.ping_group_range); without it ping needs root.
        for cfg in ("nethunter-ryu", "debian-ryu"):
            self.assertIn("linux-sysctl-defaults", (FB / cfg / "packages").read_text().split())
        self.assertIn("bin/ryu-box", (BASE / "install.sh").read_text())
        box = (BASE / "bin/ryu-box").read_text()
        self.assertIn("DisableSandboxFilesystem", box)
        self.assertNotIn("DisableSandbox\n", box)
        self.assertIn("VALIDSIG $ALARM_KEY", box)

    def test_mobile_data_needs_an_apn(self):
        tool = FB / "nethunter-ryu/hw/rootfs/usr/local/sbin/ryu-mobile-data"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            conf, log = tmp / "conf", tmp / "log"
            for name in ("ip", "qmicli", "python3", "sleep"):
                (tmp / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
                (tmp / name).chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "RYU_STATE": str(tmp / "state"),
                   "RYU_CONF": str(conf)}
            env.pop("RYU_APN", None)
            for text in (None, "", "RYU_APN=\n", "RYU_APN=a b,c\n"):
                if text is not None:
                    conf.write_text(text)
                r = subprocess.run(["sh", str(tool), "up"], env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 1, text)
                self.assertIn("Set your carrier's APN first", r.stderr)
                calls = log.read_text().splitlines() if log.exists() else []
                self.assertTrue(all("--wds-get-profile-list" in c for c in calls),
                                "without an APN only the read-only profile query may reach the modem")
                log.unlink(missing_ok=True)
            conf.write_text('RYU_APN="example.apn"\n')
            for extra, want in (({}, "example.apn"), ({"RYU_APN": "other"}, "other")):
                log.unlink(missing_ok=True)
                r = subprocess.run(["sh", str(tool), "call"], env={**env, **extra}, capture_output=True,
                                   text=True, timeout=30)
                self.assertIn(f"using APN: {want}\n", r.stdout)
            conf.write_text("RYU_APN_FALLBACK=last.resort\n")
            r = subprocess.run(["sh", str(tool), "call"], env=env, capture_output=True, text=True, timeout=30)
            self.assertIn("using APN: last.resort\n", r.stdout)
            (tmp / "qmicli").write_text("#!/bin/sh\necho \"  APN: 'sim.apn'\"\necho \"  APN type: 'default'\"\n")
            r = subprocess.run(["sh", str(tool), "call"], env=env, capture_output=True, text=True, timeout=30)
            self.assertIn("using APN: sim.apn\n", r.stdout)

    def test_mobile_data_sets_dns(self):
        tool = FB / "nethunter-ryu/hw/rootfs/usr/local/sbin/ryu-mobile-data"
        settings = ("        IPv4 address: 10.1.2.3\n    IPv4 subnet mask: 255.255.255.248\n"
                    "    IPv4 primary DNS: 10.177.0.34\n  IPv4 secondary DNS: 10.177.0.210\n"
                    "                 MTU: 1436\n")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "log"
            for name in ("ip", "resolvectl", "python3"):
                (tmp / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
                (tmp / name).chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "RYU_STATE": str(tmp)}
            for text, servers in ((settings, True), (settings.replace("DNS", "XXX"), False)):
                log.write_text("")
                (tmp / "settings").write_text(text)
                r = subprocess.run(["sh", str(tool), "addr"], env=env, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("ip addr replace 10.1.2.3/30 dev rmnet_data0", log.read_text())
                self.assertEqual("resolvectl dns rmnet_data0 10.177.0.34 10.177.0.210" in log.read_text(), servers)
                self.assertEqual("no DNS" in r.stderr, not servers)
            # On Wi-Fi neither IPv6 nor name lookups may use mobile data.
            for link, route, dns in (("wifi", "replace", "no"), ("cell", "del", "yes")):
                log.write_text("")
                text = tool.read_text().replace("/sys/class/net/rmnet_data0", str(tmp))
                (tmp / "tool").write_text(text)
                subprocess.run(["sh", str(tmp / "tool"), "prefer", link], env=env, check=True)
                self.assertEqual(log.read_text().splitlines(), [f"ip -6 route {route} unreachable default metric 650",
                                                                f"resolvectl default-route rmnet_data0 {dns}"])
            self.assertNotEqual(subprocess.run(["sh", str(tool), "prefer"], env=env, capture_output=True).returncode, 0)

    def test_hardware_kits(self):
        cfg = FB / "nethunter-ryu"
        rootfs = cfg / "hw/rootfs"
        for rel in ("etc/systemd/system/ryu-agm.service", "etc/systemd/system/ryu-audiopd.service",
                    "etc/systemd/system/ryu-bt.service", "etc/systemd/system/ryu-modem.service",
                    "etc/systemd/system/rmtfs.service.d/froggerpro.conf",
                    "etc/systemd/system/ryu-modem-ready.service",
                    "etc/systemd/system/rmtfs.service.d/zz-ryu-modem-ready.conf",
                    "etc/systemd/system/tqftpserv.service.d/froggerpro.conf",
                    "etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf",
                    "etc/udev/rules.d/59-froggerpro-ssc.rules", "etc/udev/rules.d/70-froggerpro-kgsl.rules",
                    "etc/card-defs.xml", "etc/backend_conf.xml",
                    "etc/dbus-1/system.d/90-ryu-modemmanager.conf",
                    "etc/systemd/system/ryu-mobile-data-watch.service",
                    "etc/systemd/system/phosh.service.d/zz-turnip-gpu.conf",
                    "etc/environment.d/95-froggerpro-gpu.conf",
                    "usr/local/share/vulkan/icd.d/freedreno_icd.aarch64.json",
                    "usr/libexec/ryu-bt-attach", "usr/local/sbin/ryu-mobile-data",
                    "usr/local/libexec/ryu-mobile-data-watch",
                    "usr/local/libexec/ryu-call-audio",
                    "usr/local/sbin/ryu-slotctl",
                    "usr/libexec/froggerpro-switch-android",
                    "usr/libexec/ryu-start-recovery",
                    "usr/bin/qbootctl"):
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
        # Keep Phoc on synchronous pixman scanout (gles2+zink leaks unlocked apps on lockscreen).
        for gpu_conf in ("etc/systemd/system/phosh.service.d/zz-turnip-gpu.conf", "etc/environment.d/95-froggerpro-gpu.conf"):
            self.assertIn("MESA_VK_WSI_DEBUG=sw", (rootfs / gpu_conf).read_text())
        self.assertIn("Environment=WLR_RENDERER=pixman",
                      (rootfs / "etc/systemd/system/phosh.service.d/zz-turnip-gpu.conf").read_text())
        self.assertIn("Environment=GSK_RENDERER=cairo",
                      (rootfs / "etc/systemd/system/phosh.service.d/zz-turnip-gpu.conf").read_text())
        self.assertIn("WLR_RENDERER=pixman",
                      (rootfs / "etc/environment.d/95-froggerpro-gpu.conf").read_text())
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
        # A posture chosen in RyuHeart (ryu-mode set) must come back after a reboot.
        self.assertIn("ryu-posture.service", hook.split("systemctl --root=\"$r\" enable phosh.service", 1)[1].split("\n# ", 1)[0])
        self.assertIn('plugdev,audio "$LINUX_USER"', hook)
        packages = (cfg / "packages").read_text().split()
        for name in ("rmtfs", "tqftpserv", "modemmanager", "hexagonrpcd", "libssc2", "iio-sensor-proxy",
                     "libtinyalsa2", "android-libcutils", "python3-dbus", "wireplumber"):
            self.assertIn(name, packages)

    def test_inputs_leave_out_python_caches(self):
        self.assertIn("--exclude=__pycache__", (FB / "nethunter-ryu/inputs.sh").read_text())

    def test_cpu_governor(self):
        cfg = FB / "nethunter-ryu"
        self.assertIn("ryu-cpu-governor.service", (cfg / "customize.sh").read_text())
        tool = cfg / "hw/rootfs/usr/libexec/ryu-cpu-governor"
        everything = "walt conservative powersave performance schedutil"
        cases = ((everything, True, None, "walt", 0), (everything, False, None, "schedutil", 0),
                 ("performance schedutil", True, None, "schedutil", 0),
                 (everything, True, "GOVERNOR=performance\n", "performance", 0),
                 (everything, True, "GOVERNOR=nonsense\n", "performance", 1))
        for available, walt, conf, want, code in cases:
            with self.subTest(available=available, walt=walt, conf=conf), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                policies = [root / f"cpufreq/policy{n}" for n in (0, 3, 7)]
                for policy in policies:
                    policy.mkdir(parents=True)
                    (policy / "scaling_available_governors").write_text(available + "\n")
                    (policy / "scaling_governor").write_text("performance\n")
                (root / "proc/walt" if walt else root / "proc").mkdir(parents=True)
                if conf:
                    (root / "conf").write_text(conf)
                env = {**os.environ, "RYU_CPUFREQ": str(root / "cpufreq"), "RYU_PROC_SYS": str(root / "proc"),
                       "RYU_CONF": str(root / "conf")}
                subprocess.run(["sh", str(tool)], env=env, check=True, stdout=subprocess.DEVNULL)
                self.assertEqual((policies[0] / "scaling_governor").read_text(), "performance\n")
                result = subprocess.run(["sh", str(tool), "apply"], env=env, capture_output=True)
                self.assertEqual(result.returncode, code)
                for policy in policies:
                    self.assertEqual((policy / "scaling_governor").read_text(), want + "\n")

    def test_haptics(self):
        """feedbackd needs a force-feedback device; the RT6010 driver has none."""
        cfg = Path(__file__).parent
        path = cfg / "hw/rootfs/usr/libexec/ryu-haptics"
        self.assertTrue(path.stat().st_mode & 0o111)
        haptics = types.SimpleNamespace(**runpy.run_path(str(path)))
        rule = (cfg / "hw/rootfs/etc/udev/rules.d/72-ryu-haptics.rules").read_text()
        self.assertIn(f'ATTRS{{name}}=="{haptics.NAME.decode()}"', rule)
        self.assertIn('ENV{FEEDBACKD_TYPE}="vibra"', rule)
        self.assertIn("ryu-haptics.service", (cfg / "customize.sh").read_text())
        # Sizes from linux/uinput.h on 64-bit; a wrong one makes every upload fail.
        self.assertEqual((ctypes.sizeof(haptics.Effect), ctypes.sizeof(haptics.Upload), ctypes.sizeof(haptics.Erase)),
                         (48, 104, 12))

        effect = haptics.Effect(type=haptics.FF_RUMBLE)
        effect.u[0] = 0x8000
        self.assertAlmostEqual(effect.strength(), 0.5, places=3)
        effect = haptics.Effect(type=haptics.FF_PERIODIC)
        effect.u[0] = 0x4000 << 32
        self.assertAlmostEqual(effect.strength(), 0.5, places=3)

        now, sent = [0.0], []
        motor = types.SimpleNamespace(frequency=170.0, play=lambda b: sent.append(len(b)), stop=lambda: sent.append("stop"))
        player = haptics.Player(motor, clock=lambda: now[0])
        self.assertIsNone(player.tick())
        player.start(500, 1.0)
        while (wait := player.tick()) is not None:
            now[0] += wait
        self.assertEqual(sent, [1020, 1020, 960, "stop"])
        self.assertAlmostEqual(now[0], 0.5)
        sent.clear()
        player.start(0, 1.0)  # "forever" is capped
        while (wait := player.tick()) is not None:
            now[0] += wait
        self.assertEqual(sum(sent[:-1]), haptics.MAX_MS * haptics.RATE // 1000)
        sent.clear()
        player.start(1000, 1.0)
        player.tick()
        player.stop()
        self.assertEqual(sent, [1020, "stop"])
        self.assertIsNone(player.tick())
        samples = [b - 256 if b > 127 else b for b in haptics.tone(1020, 170.0, 0.5)]
        self.assertTrue(62 <= max(samples) <= 64)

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
                         "phosh", "phosh-osk-stevia", "libgtk-layer-shell0",
                         "gnome-session-bin", "gnome-session-common",
                         "systemd-timesyncd", "protection-domain-mapper",
                         "nmap", "aircrack-ng", "xwayland"):
            self.assertIn(required, pkgs)
        self.assertNotIn("squeekboard", pkgs)
        self.assertNotIn("debian-archive-keyring", pkgs)

    def test_slim_image_with_full_toolset_on_phone(self):
        cfg = Path(__file__).parent
        shipped = (cfg / "packages").read_text().split()
        later = (cfg / "tools/packages").read_text().split()
        self.assertEqual(later, ["kali-linux-nethunter", "kali-linux-everything"])
        for meta in later:
            self.assertNotIn(meta, shipped)
        script = cfg / "tools/kali-full-tools"
        subprocess.run(["bash", "-n", script], check=True)
        hook = (cfg / "customize.sh").read_text()
        for name in (p.name for p in (cfg / "tools").iterdir()):
            self.assertIn(f"$WORK/tools/{name}\"", hook)
        self.assertIn("ryu-adsp.service kali-full-tools.service", hook)
        self.assertIn("share/kali-full-tools/server-units", hook)
        self.assertIn("mobile hw tools", (cfg / "inputs.sh").read_text())
        unit = (cfg / "tools/kali-full-tools.service").read_text()
        self.assertFalse(list((cfg / "tools").glob("*welcome*")))
        app = (BASE / "apps/ryu-control.py").read_text()
        self.assertIn('["kali-full-tools", action]', app)
        self.assertIn('"Install everything"', app)
        # Never installs until the owner said yes, and never delays the phone's start.
        self.assertIn("ConditionPathExists=/var/lib/kali-full-tools/requested", unit)
        self.assertIn("Type=exec", unit)

    def test_full_kali_servers_stay_off(self):
        # Kali installs these; nothing may listen until the owner starts it.
        text = Path(__file__).with_name("customize.sh").read_text()
        block = text.split("SERVER_UNITS=(", 1)[1].split(")", 1)[0].split()
        for unit in ("ssh.service", "ssh.socket", "apache2.service", "nginx.service", "smbd.service",
                     "nmbd.service", "mariadb.service", "postgresql.service", "docker.service",
                     "docker.socket", "xrdp.service", "avahi-daemon.service", "cups.service",
                     "rpcbind.service", "redis-server.service", "snmpd.service"):
            self.assertIn(unit, block)
        self.assertIn('systemctl --root="$r" disable "$unit"', text)
        self.assertIn("ryu-enabled-units.txt", text)
        self.assertNotIn("systemctl --root=\"$r\" disable ssh.service", text)

    def test_bootstrap_scratch_on_disk(self):
        # The root plus the .deb cache may not fit in a tmpfs /tmp.
        text = (FB / "combined-build-only.sh").read_text()
        self.assertIn("BOOTSTRAP_TMP=${RYU_BOOTSTRAP_TMP:-/var/tmp}", text)
        self.assertIn('export TMPDIR="$BOOTSTRAP_TMP"', text)
        self.assertIn("Need 16 GiB free in $BOOTSTRAP_TMP", text)

    def test_slotctl_boot_lun_request_and_rollback(self):
        """A failed boot LUN switch must leave the GPT as it was, or XBL ends up in EDL."""
        import ctypes
        import errno
        import importlib.machinery
        import importlib.util
        import struct
        from unittest import mock

        tool = FB / "nethunter-ryu/hw/rootfs/usr/local/sbin/ryu-slotctl"
        loader = importlib.machinery.SourceFileLoader("ryu_slotctl_lun", str(tool))
        mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("ryu_slotctl_lun", loader))
        loader.exec_module(mod)
        state = {"lun": 2, "writes": [], "fail": None}

        def kernel(fd, op, sg, mutate=True):
            # bsg_transport_check_proto() in block/bsg-lib.c; values from linux/bsg.h.
            guard, proto, sub = struct.unpack_from("<iII", sg, 0)
            if (guard, proto, sub) != (ord("Q"), 0, 2):
                raise OSError(errno.EINVAL, "Invalid argument")
            size, req = struct.unpack_from("<IQ", sg, 12)
            rlen, rsp = struct.unpack_from("<IQ", sg, 44)
            self.assertEqual((size, rlen), (36, 40))
            raw = ctypes.string_at(req, size)
            self.assertEqual(raw[17:20], bytes(3))
            if raw[16] == 4:
                self.assertEqual(raw[9], 0x81)
                value = struct.unpack_from(">I", raw, 24)[0]
                if value == state["fail"]:
                    raise OSError(errno.EIO, "I/O error")
                state["lun"] = value
                state["writes"].append(value)
            else:
                self.assertEqual((raw[16], raw[9]), (3, 0x01))
            ctypes.memmove(rsp + 28, struct.pack(">I", state["lun"]), 4)
            return 0

        def disk(path):
            entries = bytearray(128 * 128)
            for i, name in enumerate(("boot_a", "boot_b", "uefi_a", "uefi_b")):
                off = i * 128
                entries[off:off + 16] = bytes([i % 2 + 1]) * 16
                entries[off + 54] = 0x7F if name.endswith("_b") else 0x7B
                entries[off + 56:off + 56 + 2 * len(name)] = name.encode("utf-16-le")
            img = bytearray(64 * 4096)
            for lba, other, arr in ((1, 63, 2), (63, 1, 59)):
                hdr = bytearray(92)
                hdr[:8] = b"EFI PART"
                struct.pack_into("<I", hdr, 12, 92)
                struct.pack_into("<QQ", hdr, 24, lba, other)
                struct.pack_into("<QIII", hdr, 72, arr, 128, 128, mod.crc32_u32(entries))
                struct.pack_into("<I", hdr, 16, mod.crc32_u32(hdr))
                img[lba * 4096:lba * 4096 + 92] = hdr
                img[arr * 4096:arr * 4096 + len(entries)] = entries
            path.write_bytes(img)

        with tempfile.TemporaryDirectory() as td, mock.patch.object(mod.fcntl, "ioctl", kernel):
            img = Path(td) / "sde.img"
            disk(img)
            before = img.read_bytes()
            self.assertEqual(mod.ufs_query_boot_lun(os.devnull), 2)
            mod.set_active_slot([str(img)], 0, bsg_path=os.devnull, dry_run=True)
            self.assertEqual((img.read_bytes(), state["writes"]), (before, []))
            for refused in (2, 1):  # the no-op trial write, then the real one
                state["fail"] = refused
                with self.assertRaises(Exception):
                    mod.set_active_slot([str(img)], 0, bsg_path=os.devnull)
                self.assertEqual(img.read_bytes(), before, f"boot LUN {refused} refused")
                self.assertEqual(state["lun"], 2)
            state["fail"] = None
            mod.set_active_slot([str(img)], 0, bsg_path=os.devnull)
            self.assertEqual(state["lun"], 1)
            after = mod.GptDisk(str(img))
            self.assertEqual((after.get_ab_flags("uefi_a"), after.get_ab_flags("uefi_b")), (0x3F, 0x7B))
            self.assertEqual(bytes(after.get_entry("uefi_a")[:16]), b"\x02" * 16)

    def test_slotctl_sm7750_gpt_roundtrip(self):
        import importlib.machinery
        import importlib.util
        import struct

        tool = FB / "nethunter-ryu/hw/rootfs/usr/local/sbin/ryu-slotctl"
        bak_dir = Path(os.environ.get("RYU_GPT_FIXTURE", FB / "dualboot-45g/backup-gpt-slotb-20261217"))
        if not (bak_dir / "sde_gpt_primary.bin").exists():
            self.skipTest("GPT backup fixture not present")
        loader = importlib.machinery.SourceFileLoader("ryu_slotctl", str(tool))
        spec = importlib.util.spec_from_loader("ryu_slotctl", loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as td:
            imgs = []
            for lun in ("sda", "sde"):
                pri = (bak_dir / f"{lun}_gpt_primary.bin").read_bytes()
                bak = (bak_dir / f"{lun}_gpt_backup_last5.bin").read_bytes()
                bak_lba = struct.unpack_from("<Q", pri, 4096 + 32)[0]
                img = Path(td) / f"{lun}.img"
                with open(img, "wb") as f:
                    f.write(pri)
                    f.seek((bak_lba - 4) * 4096)
                    f.write(bak)
                imgs.append(str(img))

            before_sde = mod.GptDisk(imgs[1], readonly=True)
            orig_guids = {
                base: (bytes(before_sde.get_entry(f"{base}_a")[:16]),
                       bytes(before_sde.get_entry(f"{base}_b")[:16]))
                for base in ("uefi", "shrm", "aop_config", "cpucp", "cpucp_dtb",
                             "uefisecapp", "vendor_boot", "imagefv", "boot", "abl")
            }

            before_sda = mod.GptDisk(imgs[0], readonly=True)
            sda_guids = {n: bytes(before_sda.get_entry(n)[:16]) for n in before_sda.entries_by_name}

            # Switch A -> B: all 33 pairs (31 sde + 2 sda) must swap TypeGUIDs cleanly
            res_b = mod.set_active_slot(imgs, 1, dry_run=False, skip_ufs=True)
            self.assertEqual(res_b["total_pairs"], 33)
            after_b = mod.GptDisk(imgs[1], readonly=True)
            for base, (ga, gb) in orig_guids.items():
                self.assertEqual(bytes(after_b.get_entry(f"{base}_a")[:16]), gb, base)
                self.assertEqual(bytes(after_b.get_entry(f"{base}_b")[:16]), ga, base)
                self.assertEqual(bytes(after_b.get_entry(f"{base}_b", backup=True)[:16]), ga, base)
            # sda: only the active flag moves, as the bootloader does it
            sda_b = mod.GptDisk(imgs[0], readonly=True)
            for base in ("vbmeta_system", "vbmeta_vendor"):
                for slot in ("_a", "_b"):
                    self.assertEqual(bytes(sda_b.get_entry(base + slot)[:16]), sda_guids[base + slot])
                self.assertEqual(sda_b.get_ab_flags(f"{base}_a") & 4, 0)
                self.assertEqual(sda_b.get_ab_flags(f"{base}_b") & 4, 4)
            # Preserve byte 55 (0x10) on uefi and bit 0 (0x01) on imagefv
            self.assertEqual(after_b.get_entry("uefi_b")[55], 0x10)
            self.assertEqual(after_b.get_entry("imagefv_b")[48] & 1, 1)

            # Mark slot B successful without needing /proc/cmdline slot_suffix
            self.assertEqual(mod.main(["--skip-ufs", "--disk", imgs[0], "--disk", imgs[1], "-m"]), 0)
            after_m = mod.GptDisk(imgs[1], readonly=True)
            self.assertTrue(after_m.get_ab_flags("uefi_b") & mod.AB_PARTITION_ATTR_BOOT_SUCCESSFUL)

            # Switch B -> A: every TypeGUID must round-trip identically
            res_a = mod.set_active_slot(imgs, 0, dry_run=False, skip_ufs=True)
            self.assertEqual(res_a["total_pairs"], 33)
            after_a = mod.GptDisk(imgs[1], readonly=True)
            for base, (ga, gb) in orig_guids.items():
                self.assertEqual(bytes(after_a.get_entry(f"{base}_a")[:16]), ga, base)
                self.assertEqual(bytes(after_a.get_entry(f"{base}_b")[:16]), gb, base)

    def test_mobile_data_watch_stops_networkmanager_dialling(self):
        import importlib.util
        from importlib.machinery import SourceFileLoader
        import types
        gi, repo = types.ModuleType("gi"), types.ModuleType("gi.repository")

        class Variant:
            def __init__(self, _sig, value): self.value = value
            def unpack(self): return self.value

        repo.GLib = types.SimpleNamespace(Variant=Variant, VariantType=lambda sig: sig)
        repo.Gio = types.SimpleNamespace(DBusCallFlags=types.SimpleNamespace(NONE=0))
        devices = {"/wifi": {"DeviceType": 2, "Autoconnect": True, "Interface": "wlan0"},
                   "/modem": {"DeviceType": 8, "Autoconnect": True, "Interface": "qrtr0"}}
        writes = []

        class Bus:
            def call_sync(self, _bus, path, _iface, method, args, *_rest):
                if method == "GetDevices":
                    return Variant("", (list(devices),))
                if method == "GetAll":
                    return Variant("", (devices[path],))
                _iface, key, value = args.unpack()
                writes.append((path, key, value.unpack()))
                devices[path][key] = value.unpack()

        source = Path(__file__).parent / "hw/rootfs/usr/local/libexec/ryu-mobile-data-watch"
        with patch.dict(sys.modules, {"gi": gi, "gi.repository": repo}), \
                patch.object(sys, "dont_write_bytecode", True):
            loader = SourceFileLoader("ryu_mobile_data_watch", str(source))
            module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(module)
            bridge = module.MobileDataBridge.__new__(module.MobileDataBridge)
            bridge.bus = Bus()
            bridge._stop_nm_autoconnect()
            bridge._stop_nm_autoconnect()
            # Wi-Fi comes and goes: one switch each way, no repeats.
            kind, calls = ["802-11-wireless"], []
            bridge.bus.call_sync = lambda *a: Variant("", (kind[0],))
            bridge.preferred = None
            bridge._run_helper = lambda *a: calls.append(a) or types.SimpleNamespace(returncode=0)
            for kind[0] in ("802-11-wireless", "802-11-wireless", "", "gsm", "802-3-ethernet"):
                bridge._prefer()
            self.assertEqual(calls, [("prefer", "wifi"), ("prefer", "cell"), ("prefer", "wifi")])
        # Only the modem, only the device flag, and only once.
        self.assertEqual(writes, [("/modem", "Autoconnect", False)])

    def test_calls_connection(self):
        """ryu-ims-data answers the modem and opens the connection it asks for."""
        import importlib.util
        from importlib.machinery import SourceFileLoader
        source = Path(__file__).parent / "hw/rootfs/usr/local/libexec/ryu-ims-data"
        with patch.object(sys, "dont_write_bytecode", True):
            loader = SourceFileLoader("ryu_ims_data", str(source))
            ims = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(ims)
        sent, ran = [], []

        class Link:
            def send(self, data, node, port):
                sent.append((data, node, port))

        def helper(action, call):
            ran.append((action, call["apn"], call["family"], call["profile"]))
            return answers.pop(0) if action == "up" else None

        service = ims.Service(Link(), helper)
        # Start request as this phone's modem sent it on 2026-12-23.
        start = bytes.fromhex("0007002000330001140003696d730000000002000000010000000100ffff"
                              "10040065000000110400000000001204000100000013040001000000")
        answers = ["2001:db8::5"]
        service.handle(start, (0, 9))
        reply, *peer = sent.pop()
        self.assertEqual(peer, [0, 9])
        self.assertEqual(reply[:5], bytes.fromhex("0207002000"))
        fields = ims.tlvs(reply[7:])
        self.assertEqual((fields[2], fields[0x10], fields[0x11], fields[0x12]),
                         (bytes(4), b"\x01", b"\x65\0\0\0", b"\x01\0\0\0"))
        self.assertEqual(ran, [])       # answered before the slow part
        service.work(service.jobs.get_nowait())
        self.assertEqual(ran, [("up", "ims", 6, 1)])
        up = ims.tlvs(sent.pop()[0][7:])
        self.assertEqual(up[2], bytes(4))
        self.assertEqual(up[0x11], b"\x01\0\0\0\x0b2001:db8::5")
        # Closing it, then an unknown request, which is only acknowledged.
        service.handle(ims.packet(0, 8, 0x21, ims.tlv(1, b"\x01") + ims.tlv(0x10, b"\x01\0\0\0")), (0, 9))
        service.work(service.jobs.get_nowait())
        self.assertEqual(ran[-1][0], "down")
        sent.clear()
        service.handle(ims.packet(0, 9, 0x23, ims.tlv(1, b"x")), (0, 9))
        self.assertEqual(sent.pop()[0], ims.packet(2, 9, 0x23, ims.result()))
        # A refused connection is reported as down; a damaged request gets an error, not a crash.
        answers = [None]
        service.handle(start, (0, 9))
        service.work(service.jobs.get_nowait())
        down = ims.tlvs(sent.pop()[0][7:])
        self.assertEqual(down[2], b"\x00\0\x0d\0")
        self.assertNotIn(0x11, down)
        self.assertEqual(service.calls, {})
        service.handle(start[:30], (0, 9))
        self.assertEqual(ims.tlvs(sent.pop()[0][7:])[2][:2], b"\x01\0")
        hook = (FB / "nethunter-ryu/customize.sh").read_text()
        self.assertNotIn("ryu-ims-data", hook)      # off until a call has worked

    def test_calls_link_is_separate_from_data(self):
        tool = FB / "nethunter-ryu/hw/rootfs/usr/local/sbin/ryu-mobile-data"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log, state = tmp / "log", tmp / "state"
            (state / "ims").mkdir(parents=True)
            for name in ("ip", "python3", "sysctl", "resolvectl", "modprobe", "qmicli"):
                (tmp / name).write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n')
                (tmp / name).chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}", "RYU_STATE": str(state)}
            ims = {**env, "RYU_LINK": "ims", "RYU_IP_TYPE": "6"}

            def run(stage, env):
                log.write_text("")
                r = subprocess.run(["sh", str(tool), stage], env=env, capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                return log.read_text()

            # An older ipa_ok marker must not skip registering mux 2 (rmnet_data1) or mux 1 (rmnet_data0).
            (state / "ipa_ok").write_text("")
            out = run("ipa", ims)
            self.assertIn('python3 - 5 1 2 rmnet_data1', out)
            self.assertNotIn("python3 - 6 ", out)
            self.assertNotIn("python3 - 7 ", out)
            self.assertTrue((state / "ipa_mux_2").exists())
            self.assertEqual(run("ipa", ims), "")
            out = run("ipa", env)
            self.assertIn('python3 - 5 1 1 rmnet_data0', out)
            self.assertTrue((state / "ipa_mux_1").exists())
            self.assertEqual(run("ipa", env), "")
            for marker in ("ipa_ok", "ipa_mux_1", "ipa_mux_2"):
                (state / marker).unlink()
            out = run("ipa", ims)
            self.assertIn("python3 - 6 1", out)
            self.assertIn("python3 - 7 1", out)
            self.assertIn('python3 - 5 1 2 rmnet_data1', out)
            self.assertTrue((state / "ipa_ok").exists())

            (state / "ims/settings6").write_text("IPv6 address: 2001:db8::5/64\n MTU: 1428\n")
            out = run("addr", ims)
            self.assertIn("ip link set rmnet_data1 mtu 1428 up", out)
            self.assertNotIn("route", out)
            self.assertNotIn("2001:db8", out)
            self.assertNotIn("resolvectl", out)
            # Turning Mobile Data off keeps the IPA clock while the calls link is up, and vice versa.
            for name in ("ims/handle6", "ims/cid6"):
                (state / name).write_text("7\n")
            self.assertNotIn("python3 - 20", run("down", env))
            self.assertTrue((state / "ims/handle6").exists())
            out = run("down", ims)
            self.assertIn("ip link del rmnet_data1", out)
            self.assertIn("python3 - 20", out)
            self.assertFalse((state / "ims/handle6").exists())


    def test_kaeru_keyboard(self):
        cfg = FB / "nethunter-ryu"
        hook = (cfg / "customize.sh").read_text()
        inputs = (cfg / "inputs.sh").read_text()
        build = (FB / "combined-build-only.sh").read_text()
        for text in (hook, inputs, build):
            self.assertNotIn("squeekboard/keyboards/terminal/us.yaml", text)
            self.assertIn("overlays/kali-motd/disable-minimal-warning", text)
        self.assertIn("KAERU_KEYBOARD=${KAERU_KEYBOARD:-", build)
        self.assertIn("KAERU_KEYBOARD", build.split("export TOP", 1)[1].splitlines()[0])
        self.assertIn('copy_tree "$WORK/kaeru-keyboard" "$r"', hook)
        self.assertIn("/usr/bin/kaeru-keyboard /usr/bin/kaeru-keyboard-session", hook)
        self.assertIn(
            "update-alternatives --install /usr/share/applications/sm.puri.OSK0.desktop Phosh-OSK",
            hook,
        )
        self.assertIn("/usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.desktop 50", hook)
        self.assertIn(
            "--slave /usr/lib/systemd/user/mobi.phosh.OSK.service Phosh-OSK.service",
            hook,
        )
        self.assertIn("/usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.service", hook)
        self.assertIn("test -f /usr/share/applications/sm.puri.OSK0.desktop", hook)
        self.assertIn("test -f /usr/lib/systemd/user/mobi.phosh.OSK.service", hook)
        self.assertIn("--transform='s|^|kaeru-keyboard/|'", inputs)
        # Exercise inputs.sh's KaeruKeyboard validation directly (missing, bad checksum, plain skip).
        base_env = {
            **os.environ,
            "KALI_NH_PRO": "/nonexistent",
            "TOP": "/nonexistent",
            "LINUX": "/nonexistent",
            "HW": "/nonexistent",
            "KVER": "0",
            "DEVICE": "/nonexistent",
            "OVERLAY": "/nonexistent",
            "SLOTB_HW": "/nonexistent",
            "RYU_PLAIN": "0",
        }
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            missing = subprocess.run(
                ["bash", str(cfg / "inputs.sh"), str(cfg), "--check"],
                env={**base_env, "KAERU_KEYBOARD": str(tmp / "absent")},
                capture_output=True, text=True,
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("Missing KaeruKeyboard stage", missing.stderr)

            kb = tmp / "stage-arm64"
            files = (
                "usr/bin/kaeru-keyboard",
                "usr/bin/kaeru-keyboard-session",
                "usr/share/kaeru-keyboard/kaeru-keyboard.svg",
                "usr/share/kaeru-keyboard/words.tsv",
                "usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.desktop",
                "usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.service",
            )
            for rel in files:
                p = kb / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(rel + "\n")
            (kb / "SHA256SUMS").write_text("0" * 64 + "  usr/bin/kaeru-keyboard\n")
            bad_sum = subprocess.run(
                ["bash", str(cfg / "inputs.sh"), str(cfg), "--check"],
                env={**base_env, "KAERU_KEYBOARD": str(kb)},
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_sum.returncode, 0)
            self.assertIn("SHA256SUMS mismatch", bad_sum.stderr)

            import hashlib
            (kb / "SHA256SUMS").write_text("".join(
                f"{hashlib.sha256((kb / rel).read_bytes()).hexdigest()}  {rel}\n" for rel in files
            ))
            good_kb = subprocess.run(
                ["bash", str(cfg / "inputs.sh"), str(cfg), "--check"],
                env={**base_env, "KAERU_KEYBOARD": str(kb)},
                capture_output=True, text=True,
            )
            self.assertNotIn("KaeruKeyboard", good_kb.stderr)
            self.assertNotIn("SHA256SUMS", good_kb.stderr)

            plain = subprocess.run(
                ["bash", str(cfg / "inputs.sh"), str(cfg), "--check"],
                env={**base_env, "RYU_PLAIN": "1", "KAERU_KEYBOARD": str(tmp / "absent")},
                capture_output=True, text=True,
            )
            self.assertNotEqual(plain.returncode, 0)
            self.assertNotIn("KaeruKeyboard", plain.stderr)

    def test_ryu_gestures(self):
        cfg = FB / "nethunter-ryu"
        hook = (cfg / "customize.sh").read_text()
        inputs = (cfg / "inputs.sh").read_text()
        build = (FB / "combined-build-only.sh").read_text()
        self.assertIn("RYU_GESTURES", build.split("export TOP", 1)[1].splitlines()[0])
        self.assertIn('(( plain )) || req_files+=("$KAERU_KEYBOARD/SHA256SUMS" "$RYU_GESTURES/SHA256SUMS")', build)
        self.assertIn('copy_tree "$WORK/ryu-gestures" "$r"', hook)
        self.assertIn(" /usr/bin/ryu-gestures ", hook)
        self.assertIn('(( PLAIN )) || systemctl --root="$r" --global enable ryu-gestures.service', hook)
        self.assertIn("--transform='s|^|ryu-gestures/|'", inputs)
        self.assertEqual(inputs.count("        check_ryu_gestures\n"), 2)  # --check and --transfer
        # The switch lives in RyuHeart, which reloads the running service.
        app = (BASE / "apps/ryu-control.py").read_text()
        self.assertIn('title="Navigation gestures"', app)
        self.assertIn('"ryu-gestures.service"', app)

        # Run the real check function: missing stage, wrong checksum, good stage, plain build.
        function = inputs[inputs.index("RYU_GESTURES_FILES=("):inputs.index("# Optional verified v3 ryu-voice")]

        def check(stage, plain="0"):
            return subprocess.run(["bash", "-euo", "pipefail", "-c", function + "\ncheck_ryu_gestures"],
                                  env={**os.environ, "RYU_GESTURES": str(stage), "RYU_PLAIN": plain},
                                  capture_output=True, text=True)

        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "stage"
            self.assertIn("Missing ryu-gestures stage", check(stage).stderr)
            self.assertEqual(check(stage, "1").returncode, 0)
            files = ("usr/bin/ryu-gestures", "usr/lib/systemd/user/ryu-gestures.service")
            for name in files:
                (stage / name).parent.mkdir(parents=True, exist_ok=True)
                (stage / name).write_bytes(b"x")
            (stage / "SHA256SUMS").write_text("0" * 64 + "  usr/bin/ryu-gestures\n")
            self.assertIn("SHA256SUMS mismatch", check(stage).stderr)
            digest = hashlib.sha256(b"x").hexdigest()
            (stage / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name in files))
            good = check(stage)
            self.assertEqual(good.returncode, 0, good.stderr)


    def test_call_audio_and_voice_fixes(self):
        """ryu-call-audio disconnects/restores PCM100+PCM101; ryu-voice.c configures VCPM+MFC."""
        import importlib.util
        from importlib.machinery import SourceFileLoader

        nh_call = FB / "nethunter-ryu/hw/rootfs/usr/local/libexec/ryu-call-audio"
        sb_call = FB / "dualboot-45g/slotb-audio/usr/local/libexec/ryu-call-audio"
        self.assertEqual(nh_call.read_text(), sb_call.read_text())

        voice_c = (FB / "dualboot-45g/slotb-audio/ryu-voice.c").read_text()
        for token in (
            "VCPM_PID_CAL_KEYS   0x0800116B",
            "VCPM_CKV_VOLUME     0x08001166",
            "VCPM_CKV_BWE        0x08001167",
            "VCPM_CKV_VOL_BOOST  0x080011B6",
            "VCPM_PID_TX_CH_INFO 0x08001310",
            "TAG_DEV_PP_MFC      0xC0000011",
            "TAG_PSPD_MFC        0xC0000019",
            'env_u32("RYU_VSID", VOICEMMODE1)',
            'env_u32("RYU_TX_CH", 2)',
            'env_u32("RYU_VOICE_VOL", 0)',
            'speaker ? env_u32("RYU_SPEAKER_DKV", HANDSET) : HANDSET',
            'set_agm_stream_metadata_type(mixer, dev, "ZERO", STREAM_PCM)',
            "set_vsid(mixer, PCM_RX, vsid)",
            "set_vsid(mixer, PCM_TX, vsid)",
            "set_tx_channel_info(mixer, vsid, tx_ch)",
            "set_voice_cal_keys(mixer, vsid, vol_idx)",
            "agm_mixer_get_miid(mixer, PCM_RX, (char *)INTF_RX, STREAM_PCM,",
            "configure_mfc(mixer, PCM_RX, STREAM_PCM,",
            "/usr/local/bin/ryu-audio-output speaker",
            "-D 100 -C -d 101 -i CODEC_DMA-LPAIF_RXTX-TX-3",
            "while (!want_quit && want_mode >= 0)",
            "mixer_close(mixer);",
            "usleep(200000);",
            "mixer = mixer_open(CARD);",
            "for (int attempt = 0; attempt < 3 && !want_quit; attempt++)",
            "if (mixer) {",
        ):
            self.assertIn(token, voice_c)
        # RX MFC must run after Steps A-C (set_voice_cal_keys) and before pcm_start.
        self.assertLess(voice_c.index("set_voice_cal_keys(mixer, vsid, vol_idx)"),
                        voice_c.index("agm_mixer_get_miid(mixer, PCM_RX"))
        self.assertLess(voice_c.index("configure_mfc(mixer, PCM_RX"),
                        voice_c.index("pcm_start(c->rx)"))
        bsa = (FB / "dualboot-45g/slotb-audio/build-slotb-audio.sh").read_text()
        self.assertIn("$SCRIPT_DIR/ryu-voice.c", bsa)

        # Exercise ryu-call-audio _start_voice / _stop_voice (normal and abnormal exit).
        dbus_mod = types.ModuleType("dbus")
        dbus_svc = types.ModuleType("dbus.service")
        dbus_svc.Object = type("Object", (), {"__init__": lambda self, *_a, **_kw: None})
        dbus_svc.method = lambda *_a, **_kw: (lambda fn: fn)
        dbus_svc.signal = lambda *_a, **_kw: (lambda fn: fn)
        dbus_mod.service = dbus_svc
        dbus_mod.PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
        dbus_mod.UInt32 = int
        dbus_ml = types.ModuleType("dbus.mainloop")
        dbus_ml_glib = types.ModuleType("dbus.mainloop.glib")
        dbus_ml_glib.DBusGMainLoop = lambda **_kw: None
        gi_mod, repo_mod = types.ModuleType("gi"), types.ModuleType("gi.repository")
        repo_mod.GLib = types.SimpleNamespace(timeout_add_seconds=lambda *_a: 0)

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "log"
            for name, body in (
                ("fake-route", f'#!/bin/sh\necho "route $*" >> "{log}"\n'),
                ("fake-out", f'#!/bin/sh\necho "out $*" >> "{log}"\n'),
                ("fake-voice", f'#!/bin/sh\necho "voice $*" >> "{log}"\n: > "{tmp}/ready"\ntrap "exit 0" TERM\nsleep 30\n'),
                ("crash-voice", f'#!/bin/sh\necho "crash $*" >> "{log}"\nexit 1\n'),
            ):
                script = tmp / name
                script.write_text(body)
                script.chmod(0o755)
            fake_mods = {
                "dbus": dbus_mod,
                "dbus.service": dbus_svc,
                "dbus.mainloop": dbus_ml,
                "dbus.mainloop.glib": dbus_ml_glib,
                "gi": gi_mod,
                "gi.repository": repo_mod,
            }
            env = {
                "RYU_VOICE_BIN": str(tmp / "fake-voice"),
                "RYU_AGM_ROUTE_BIN": str(tmp / "fake-route"),
                "RYU_AUDIO_OUTPUT_BIN": str(tmp / "fake-out"),
            }
            with patch.dict(sys.modules, fake_mods), patch.dict(os.environ, env),                     patch.object(sys, "dont_write_bytecode", True):
                loader = SourceFileLoader("ryu_call_audio_test", str(nh_call))
                mod = importlib.util.module_from_spec(
                    importlib.util.spec_from_loader(loader.name, loader))
                loader.exec_module(mod)
                self.assertEqual(mod.VOICE, str(tmp / "fake-voice"))
                sleeps = []
                svc = mod.CallAudio(None, None)
                with patch.object(mod.time, "sleep", side_effect=sleeps.append):
                    svc._start_voice()
                self.assertEqual(sleeps, [0.15])
                for _ in range(200):
                    if (tmp / "ready").exists():
                        break
                    mod.time.sleep(0.01)
                svc._stop_voice()
                lines = log.read_text().splitlines()
                self.assertEqual(lines[0], "route -D 100 -d 100 -i MI2S-LPAIF-RX-PRIMARY -x")
                self.assertEqual(lines[1], "route -D 100 -C -d 101 -i CODEC_DMA-LPAIF_RXTX-TX-3 -x")
                self.assertTrue(any(l.startswith("voice") for l in lines))
                self.assertEqual(lines[-2], "out speaker")
                self.assertEqual(
                    lines[-1],
                    "route -D 100 -C -d 101 -i CODEC_DMA-LPAIF_RXTX-TX-3 -dkv 0xA3000004 -skv 0xB1000001 -c 2 -r 48000 -b 16",
                )
                # Abnormal exit must still restore PCM100 + PCM101 when _stop_voice runs.
                log.write_text("")
                mod.VOICE = str(tmp / "crash-voice")
                with patch.object(mod.time, "sleep"):
                    svc._start_voice()
                svc.proc.wait(timeout=5)
                svc._stop_voice()
                lines = log.read_text().splitlines()
                self.assertEqual(lines[-2], "out speaker")
                self.assertIn("-d 101 -i CODEC_DMA-LPAIF_RXTX-TX-3 -dkv 0xA3000004", lines[-1])


    def test_debian_leaves_boot_unmounted(self):
        """--debian --layout=ryu_linux is accepted and packs the encrypting startup too."""
        self.assertIn("/boot ext2 ro,nodev,nosuid,noexec,noauto,nofail 0 0",
                      (FB / "debian-ryu/customize.sh").read_text())

    def test_ro_boot_allows_kali_themes(self):
        """/boot/grub is a folder on the root: a mount below /boot would make systemd mount /boot too."""
        hook = (FB / "nethunter-ryu/customize.sh").read_text()
        # Unsigned and not needed to start: only mounted by hand.
        self.assertIn("UUID=%s /boot ext2 ro,nodev,nosuid,noexec,noauto,nofail 0 0", hook)
        self.assertIn('install -d "$r/boot/grub"', hook)
        self.assertNotIn("tmpfs /boot/grub", hook)
        self.assertIn("$r/etc/initramfs-tools/update-initramfs.conf", hook)
        self.assertIn("update_initramfs=no", hook)
        kft = (FB / "nethunter-ryu/tools/kali-full-tools").read_text()
        subprocess.run(["bash", "-n", FB / "nethunter-ryu/tools/kali-full-tools"], check=True)
        self.assertIn("prepare_ro_boot", kft)
        prepare = kft[kft.index("prepare_ro_boot() {"):kft.index("\n}\n", kft.index("prepare_ro_boot() {")) + 3]
        with tempfile.TemporaryDirectory() as tmp:
            moved = prepare.replace("/boot", f"{tmp}/boot").replace("/etc/", f"{tmp}/etc/")
            fstab = Path(tmp) / "etc/fstab"
            fstab.parent.mkdir()
            fstab.write_text("root\n")
            subprocess.run(["bash", "-euc", 'mount() { echo "mount $*"; exit 9; }\nmountpoint() { return 1; }\n'
                            + moved + "prepare_ro_boot"], check=True)
            self.assertTrue((Path(tmp) / "boot/grub").is_dir())
            self.assertEqual(fstab.read_text(), "root\n")
        self.assertIn("mount -o remount,rw /boot", kft)
        self.assertIn("mount -o remount,ro /boot", kft)
        self.assertIn("mount -t tmpfs -o mode=0755,size=16M,nodev,nosuid,noexec tmpfs /boot/grub", kft)
        self.assertIn("update_initramfs=no", kft)
        # ensure_boot_grub_dir creates /grub cleanly on an ext2 filesystem and stays idempotent.
        sys.path.insert(0, str(FB))
        import ryu_linux_layout as layout
        if shutil.which("mkfs.ext2") and shutil.which("debugfs") and shutil.which("e2fsck"):
            with tempfile.TemporaryDirectory() as tmp:
                bootfs = Path(tmp) / "boot.ext2"
                bootfs.write_bytes(bytes(4 * 2**20))
                subprocess.run(["mkfs.ext2", "-q", "-F", str(bootfs)], check=True)
                layout.ensure_boot_grub_dir(bootfs)
                layout.ensure_boot_grub_dir(bootfs)  # idempotent
                stat = subprocess.run(["debugfs", "-R", "stat grub", str(bootfs)],
                                      capture_output=True, text=True, check=True)
                self.assertIn("Type: directory", stat.stdout)
                subprocess.run(["e2fsck", "-fn", str(bootfs)], check=True, stdout=subprocess.DEVNULL)


    def test_portals_emoji_and_desktop_hygiene(self):
        """Color emoji, GTK portal routing, hidden desktop clutter, and OSK guard."""
        cfg = FB / "nethunter-ryu"
        pkgs = (cfg / "packages").read_text().split()
        for name in ("fonts-noto-color-emoji", "xdg-desktop-portal", "xdg-desktop-portal-gtk"):
            self.assertIn(name, pkgs)
        hook = (cfg / "customize.sh").read_text()
        self.assertIn("$r/usr/share/xdg-desktop-portal/phosh-portals.conf", hook)
        self.assertIn("[preferred]\ndefault=gtk\n", hook)
        self.assertIn('copy "$WORK/tools/hidden-desktops" usr/share/kali-full-tools/hidden-desktops', hook)
        self.assertIn('$r/usr/local/share/applications/$desktop', hook)
        hidden = [
            line.strip() for line in (cfg / "tools/hidden-desktops").read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        for entry in (
            "onboard.desktop", "onboard-settings.desktop",
            "mate-calc.desktop", "thunar.desktop", "thunar-settings.desktop",
            "thunar-bulk-rename.desktop", "org.xfce.mousepad.desktop", "atril.desktop",
            "org.xfce.ristretto.desktop", "org.xfce.Parole.desktop", "engrampa.desktop",
            "qterminal.desktop", "qterminal-drop.desktop", "xfce4-appfinder.desktop",
            "xfce4-screenshooter.desktop", "xfce4-taskmanager.desktop",
            "xsser.desktop", "kali-webscarab.desktop", "kali-javasnoop.desktop",
        ):
            self.assertIn(entry, hidden)
        kft = (cfg / "tools/kali-full-tools").read_text()
        subprocess.run(["bash", "-n", cfg / "tools/kali-full-tools"], check=True)
        self.assertIn("hide_clutter_desktops", kft)
        self.assertIn("verify_phosh_osk", kft)
        self.assertIn("/usr/lib/systemd/user/mobi.phosh.OSK.service", kft)
        self.assertIn("/usr/share/kaeru-keyboard/org.froggerpro.kaerukeyboard.desktop 50", kft)


    def test_runtime_daemon_and_staging_hardening(self):
        """Safe ipa_ext, threaded mobile-data-watch, call-audio D-Bus/SIGUSR guards, staging & unit hygiene."""
        import importlib.util
        from importlib.machinery import SourceFileLoader

        md_text = (FB / "nethunter-ryu/hw/rootfs/usr/local/sbin/ryu-mobile-data").read_text()
        self.assertNotIn("eval(", md_text)

        # Unit hygiene
        hex_conf = (FB / "nethunter-ryu/hw/rootfs/etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf").read_text()
        self.assertEqual(hex_conf.count("[Unit]"), 1)
        self.assertEqual(hex_conf.count("[Service]"), 1)
        self.assertIn("ryu-agm.service", (FB / "nethunter-ryu/hw/rootfs/etc/alsa/conf.d/60-ryu-agm.conf").read_text())
        self.assertIn("RyuKaeru NetHunter Pro",
                      (FB / "nethunter-ryu/hw/rootfs/etc/systemd/system/ryu-mark-boot-successful.service").read_text())

        # LINUX_USER substitution on 90-ryu-modemmanager.conf + RYU_VOICE_STAGE wiring
        hook = (FB / "nethunter-ryu/customize.sh").read_text()
        self.assertIn("90-ryu-modemmanager.conf", hook)
        self.assertIn("ryu-voice-stage/usr/local/bin/ryu-voice", hook)
        inputs = (FB / "nethunter-ryu/inputs.sh").read_text()
        self.assertIn("RYU_VOICE_STAGE", inputs)
        self.assertIn("check_ryu_voice_stage", inputs)
        build = (FB / "combined-build-only.sh").read_text()
        self.assertIn("RYU_VOICE_STAGE", build)

        # ryu-mobile-data-watch: threaded worker, timeout=120, and >15s unregistered teardown
        mdw_src = FB / "nethunter-ryu/hw/rootfs/usr/local/libexec/ryu-mobile-data-watch"
        gi_m, repo_m = types.ModuleType("gi"), types.ModuleType("gi.repository")
        scheduled = []
        repo_m.GLib = types.SimpleNamespace(
            timeout_add=lambda ms, fn: (scheduled.append(ms), len(scheduled))[1],
            source_remove=lambda _id: True,
            idle_add=lambda fn, *a: fn(*a),
            Variant=lambda *a: a,
            VariantType=lambda s: s,
        )
        repo_m.Gio = types.SimpleNamespace(DBusCallFlags=types.SimpleNamespace(NONE=0))
        with patch.dict(sys.modules, {"gi": gi_m, "gi.repository": repo_m}),                 patch.object(sys, "dont_write_bytecode", True):
            loader = SourceFileLoader("ryu_mdw_hardening", str(mdw_src))
            mdw = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(mdw)
        self.assertEqual(mdw.HELPER_TIMEOUT, 120)
        self.assertEqual(mdw.UNREGISTERED_TEARDOWN_SEC, 15.0)
        bridge = object.__new__(mdw.MobileDataBridge)
        bridge.pending_id = 0
        bridge.active_apn = "vzwinternet"
        bridge.last_failed_key = None
        bridge.unregistered_since = None
        bridge._lock = __import__("threading").Lock()
        bridge._worker_busy = False
        bridge._reconcile_again = False
        bridge._stop_nm_autoconnect = lambda: None
        bridge._desired_gsm_apn = lambda: (True, "vzwinternet")
        bridge._modem_registered = lambda: (False, "")
        bridge._link_up = lambda: True
        actions = []
        bridge._run_helper = lambda action, env=None: actions.append(action)
        bridge._start_worker = lambda fn: fn()
        bridge.reconcile()
        self.assertEqual(actions, [])
        self.assertIsNotNone(bridge.unregistered_since)
        bridge.unregistered_since -= 16.0
        bridge.reconcile()
        self.assertEqual(actions, ["down"])
        self.assertIsNone(bridge.active_apn)

        # ryu-call-audio: Get() raises DBusException InvalidArgs; early EnableSpeaker defers SIGUSR
        ca_src = FB / "nethunter-ryu/hw/rootfs/usr/local/libexec/ryu-call-audio"
        class FakeDBusError(Exception):
            def __init__(self, msg, name=None):
                super().__init__(msg)
                self.name = name
        dbus_m = types.ModuleType("dbus")
        dbus_svc = types.ModuleType("dbus.service")
        dbus_exc = types.ModuleType("dbus.exceptions")
        dbus_exc.DBusException = FakeDBusError
        dbus_svc.Object = type("Object", (), {"__init__": lambda self, *_a, **_kw: None})
        dbus_svc.method = lambda *_a, **_kw: (lambda fn: fn)
        dbus_svc.signal = lambda *_a, **_kw: (lambda fn: fn)
        dbus_m.service = dbus_svc
        dbus_m.exceptions = dbus_exc
        dbus_m.PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
        dbus_m.UInt32 = int
        dbus_ml = types.ModuleType("dbus.mainloop")
        dbus_ml_glib = types.ModuleType("dbus.mainloop.glib")
        dbus_ml_glib.DBusGMainLoop = lambda **_kw: None
        timers = []
        repo_ca = types.ModuleType("gi.repository")
        repo_ca.GLib = types.SimpleNamespace(
            timeout_add_seconds=lambda *_a: 0,
            timeout_add=lambda ms, fn: (timers.append((ms, fn)), len(timers))[1],
            source_remove=lambda _id: True,
        )
        with patch.dict(sys.modules, {
            "dbus": dbus_m, "dbus.service": dbus_svc, "dbus.exceptions": dbus_exc,
            "dbus.mainloop": dbus_ml, "dbus.mainloop.glib": dbus_ml_glib,
            "gi": gi_m, "gi.repository": repo_ca,
        }), patch.object(sys, "dont_write_bytecode", True):
            loader = SourceFileLoader("ryu_ca_hardening", str(ca_src))
            ca = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(ca)
        svc = ca.CallAudio(None, None)
        svc.PropertiesChanged = lambda *_a: None
        with self.assertRaises(FakeDBusError) as ctx:
            svc.Get(ca.IFACE, "NoSuchProp")
        self.assertEqual(ctx.exception.name, "org.freedesktop.DBus.Error.InvalidArgs")
        sent_sigs = []
        svc.proc = types.SimpleNamespace(poll=lambda: None, send_signal=sent_sigs.append)
        svc.voice_started_at = ca.time.monotonic()
        svc.EnableSpeaker(True)
        self.assertEqual(sent_sigs, [])
        self.assertEqual(len(timers), 1)
        timers[0][1]()
        self.assertEqual(sent_sigs, [__import__("signal").SIGUSR2])


    def test_obsidian_emerald_branding_and_gtk_scoping(self):
        """Unified Obsidian+Emerald accent, scoped Console VTE padding, and Kaeru OSINT naming."""
        cfg = FB / "nethunter-ryu"
        bp = (cfg / "brand.py").read_text()
        self.assertIn("accent-color='green'", bp)
        self.assertIn('title="RyuKaeru · Kaeru OSINT"', bp)
        gtk_css = (cfg / "hw/rootfs/etc/skel/.config/gtk-4.0/gtk.css").read_text()
        self.assertIn("kgx-terminal vte-terminal", gtk_css)
        self.assertNotIn("\nvte-terminal {", gtk_css)
        charger = (cfg / "hw/rootfs/usr/libexec/ryu-charger").read_text()
        self.assertIn("#16B870", charger)
        self.assertNotIn("#9fe8b4", charger)

    def test_froggerpro_wifi_init_and_service(self):
        """QCA6750 Wi-Fi init finds modem_b/persist links and waits for udev."""
        wifi_init = DEVICE / "froggerpro-wifi-init"
        wifi_svc = (DEVICE / "froggerpro-wifi.service").read_text()
        subprocess.run(["sh", "-n", wifi_init], check=True)
        self.assertNotIn("DefaultDependencies=no", wifi_svc)
        self.assertIn("systemd-udevd.service", wifi_svc)
        self.assertIn("msm-firmware-loader-unpack.service", wifi_svc)
        tqftp = (FB / "nethunter-ryu/hw/rootfs/etc/systemd/system/tqftpserv.service.d/froggerpro.conf").read_text()
        self.assertIn("qca6750", tqftp)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            fw = t / "fw"
            msm = t / "msm"
            net = t / "net"
            icnss = t / "icnss"
            mnt = t / "mnt"
            for d in (
                msm / "mnt/modem_b/image/qca6750",
                msm / "mnt/persist/qca6750",
                msm / "target",
                fw / "wlan/qca_cld/qca6750",
                net / "wlan0",
                icnss,
                mnt,
            ):
                d.mkdir(parents=True)
            (msm / "mnt/modem_b/image/qca6750/wpss.mdt").write_bytes(b"wpss")
            (msm / "mnt/persist/qca6750/wlan_mac.bin").write_bytes(b"mac")
            (fw / "wlan/qca_cld/qca6750/WCNSS_qcom_cfg.ini").write_text("cfg=1\n")
            (icnss / "wpss_boot").write_text("0\n")
            (icnss / "wlan_en_delay").write_text("0\n")
            bin_dir = t / "bin"
            bin_dir.mkdir()
            mp = bin_dir / "modprobe"
            mp.write_text("#!/bin/sh\nexit 0\n")
            mp.chmod(0o755)
            env = {
                **os.environ,
                "PATH": f"{bin_dir}:/usr/bin:/bin",
                "FW_ROOT": str(fw),
                "MSM_RUN": str(msm),
                "SYS_NET": str(net),
                "ICNSS_SYS": str(icnss),
                "MNT_ROOT": str(mnt),
            }
            r = subprocess.run(["sh", str(wifi_init)], env=env, capture_output=True, text=True, check=True)
            self.assertEqual((fw / "qca6750").resolve(), (msm / "mnt/modem_b/image/qca6750").resolve())
            self.assertEqual((msm / "target/qca6750").resolve(), (msm / "mnt/modem_b/image/qca6750").resolve())
            self.assertEqual((msm / "target/wlan/qca_cld/qca6750/wlan_mac.bin").resolve(),
                             (msm / "mnt/persist/qca6750/wlan_mac.bin").resolve())
            self.assertEqual((msm / "target/wlan/qca_cld/qca6750/WCNSS_qcom_cfg.ini").resolve(),
                             (fw / "wlan/qca_cld/qca6750/WCNSS_qcom_cfg.ini").resolve())
            self.assertEqual((icnss / "wpss_boot").read_text().strip(), "1")
            self.assertEqual((icnss / "wlan_en_delay").read_text().strip(), "1000")
            self.assertIn("wlan0 ready", r.stdout)


if __name__ == "__main__":
    unittest.main()
