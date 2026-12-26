# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline tests for the Ryu Arch (Arch Linux ARM / Plasma Mobile) Slot B pipeline."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

FB = Path(__file__).resolve().parents[1]
ARCH = FB / "arch-ryu"
sys.path.insert(0, str(FB))
sys.path.insert(0, str(ARCH))
import brand as arch_brand  # noqa: E402
import dualboot_bundle as bundle  # noqa: E402


def stub(directory, name, body):
    path = Path(directory) / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


class RyuArchTests(unittest.TestCase):
    def test_shell_syntax(self):
        for rel in (
            "combined-build-only.sh",
            "arch-ryu/inputs.sh",
            "arch-ryu/customize.sh",
            "arch-ryu/bootstrap.sh",
            "arch-ryu/kwin-probe.sh",
            "arch-ryu/froggerpro-backlight-kick",
            "arch-ryu/ryu-usb-ncm",
            "arch-ryu/firstboot/ryu-firstboot",
            "arch-ryu/roles/ryu-role-install",
            "nethunter-ryu/stage-slotb-hw.sh",
            "nethunter-ryu/hw/rootfs/usr/libexec/ryu-bt-attach",
        ):
            subprocess.run(["bash", "-n", FB / rel], check=True)

    def test_brand_keeps_archarm_and_matches_bundle_identify(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("etc", "usr/lib", "usr/bin", "usr/share/applications"):
                (root / folder).mkdir(parents=True)
            vendor = root / "usr/lib/os-release"
            vendor.write_text('NAME="Arch Linux ARM"\nID=archarm\nID_LIKE=arch\n')
            (root / "etc/os-release").symlink_to("../usr/lib/os-release")
            assets = FB.parent / "device/nothing/FroggerPro/branding"
            with patch.dict(os.environ, ARCH_CUSTOMIZE_HOOK="1"):
                arch_brand.install(root, assets)
            os_rel = (root / "etc/os-release").read_text()
            self.assertIn("ID=archarm", os_rel)
            self.assertIn('NAME="Ryu Arch"', os_rel)
            self.assertEqual(bundle.distro_of("", "", os_rel), "arch")
            self.assertEqual((root / "etc/hostname").read_text(), "ryu-arch\n")
            self.assertTrue((root / "etc/skel/.config/kdeglobals").is_file())
            self.assertNotIn("athena", os_rel.lower())
            for dest in arch_brand.ASSETS.values():
                self.assertGreater((root / dest).stat().st_size, 0)

    def test_combined_build_only_arch_plan_and_guards(self):
        script = FB / "combined-build-only.sh"
        ok = subprocess.run(["bash", str(script), "--arch", "--plan"], capture_output=True, text=True)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn("Ryu Arch: Arch Linux ARM + Plasma Mobile", ok.stdout)
        self.assertIn("/arch/", ok.stdout)
        for bad in (
            ["--arch", "--layout=super", "--plan"],
            ["--arch", "--plain", "--plan"],
            ["--arch", "--nethunter", "--plan"],
        ):
            r = subprocess.run(["bash", str(script), *bad], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0, bad)
            self.assertIn("Stopped:", r.stderr)

    def test_plasma_display_wiring(self):
        service = (ARCH / "ryu-plasma.service").read_text()
        disp_conf = (ARCH / "95-ryu-arch-display.conf").read_text()
        self.assertIn("ExecStart=/bin/sh -c", service)
        self.assertIn("/usr/bin/startplasmamobile", service)
        self.assertNotIn("startplasma-mobile", service)
        self.assertNotIn("KWIN_COMPOSE=Q", service)
        self.assertNotIn("KWIN_COMPOSE=Q", disp_conf)
        for expected in (
            "KWIN_COMPOSE=O2ES",
            "KWIN_DRM_DEVICES=/dev/dri/card0",
            "KWIN_DRM_USE_MODIFIERS=0",
            "KWIN_FORCE_SW_CURSOR=1",
            "LIBGL_ALWAYS_SOFTWARE=1",
            "GALLIUM_DRIVER=llvmpipe",
            "MESA_LOADER_DRIVER_OVERRIDE=kms_swrast",
        ):
            self.assertIn(expected, service)
            self.assertIn(expected, disp_conf)
        self.assertIn("froggerpro-display-setup.service", service)
        firstboot = (ARCH / "firstboot/ryu-firstboot.service").read_text()
        self.assertNotIn("Before=multi-user.target", firstboot)
        self.assertIn("Type=simple", firstboot)
        inputs = (ARCH / "inputs.sh").read_text()
        self.assertNotIn("95-froggerpro-gpu.conf", inputs)
        self.assertNotIn("freedreno_icd.aarch64.json", inputs)
        for name in (
            "froggerpro-display-setup",
            "froggerpro-display-setup.service",
            "froggerpro-backlight-kick",
            "froggerpro-backlight-kick.service",
            "95-ryu-arch-display.conf",
        ):
            self.assertIn(name, inputs)
        customize = (ARCH / "customize.sh").read_text()
        self.assertIn("getty@tty1.service", customize)
        self.assertIn("froggerpro-display-setup.service", customize)
        self.assertIn("froggerpro-backlight-kick.service", customize)
        self.assertIn("SEATD_VTBOUND=0", customize)
        self.assertIn("/usr/bin/startplasmamobile", customize)
        self.assertIn('[[ -x "$r$exe" ]]', customize)
        subprocess.run([sys.executable, "-m", "py_compile", str(ARCH / "froggerpro-display-setup")], check=True)

    def test_wifi_and_usb_ssh_wiring(self):
        inputs = (ARCH / "inputs.sh").read_text()
        for name in ("ryu-usb-ncm", "ryu-usb-ncm.service", "ryu-usb.nmconnection"):
            self.assertIn(name, inputs)
        customize = (ARCH / "customize.sh").read_text()
        for expected in (
            "wpa_supplicant.service",
            "ryu-usb-ncm.service",
            "systemd-networkd.service",
            "49-ryu-network.rules",
            "49-ryu-power.rules",
            "etc/NetworkManager/system-connections/ryu-usb.nmconnection 600",
            "etc/ssh/sshd_config.d/20-ryu-arch.conf",
            "sshd.service",
        ):
            self.assertIn(expected, customize)

    def test_deep_audit_fixes(self):
        inputs = (ARCH / "inputs.sh").read_text()
        for expected in (
            "NH_MOBILE=$FB/nethunter-ryu/mobile",
            "ryu-android-confirm",
            "ryukaeru-gtk4.css",
            "icons/kaeru-android.svg",
            "icons/kaeru-heart.svg",
            "icons/kaeru-search.svg",
            "icons/kaeru-tools.svg",
        ):
            self.assertIn(expected, inputs)
        customize = (ARCH / "customize.sh").read_text()
        for expected in (
            'copy "$WORK/ryu-android-confirm" usr/bin/ryu-android-confirm 755',
            'copy "$WORK/ryukaeru-gtk4.css" usr/share/ryukaeru/ryukaeru-gtk4.css 644',
            "/usr/share/ryukaeru/icons/",
            "/usr/bin/ryu-android-confirm",
            "ryu-cpu-governor.service.d/ryu-arch.conf",
            "After=ryu-plasma.service",
            "platform-ae00000.qcom,mdss_mdp:backlight:panel0-backlight",
            "modem_deps_ok",
        ):
            self.assertIn(expected, customize)
        self.assertNotIn("for unit in rmtfs.service tqftpserv.service pd-mapper.service ryu-modem.service;", customize)
        ncm = (ARCH / "ryu-usb-ncm").read_text()
        self.assertIn("modprobe libcomposite", ncm)
        self.assertIn("modprobe dwc3-msm", ncm)
        self.assertIn("seq 1 10", ncm)
        pkgs = {
            line.strip()
            for line in (ARCH / "packages").read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")
        }
        for pkg in ("alsa-utils", "usbutils", "rsync"):
            self.assertIn(pkg, pkgs)
        bt_attach = (FB / "nethunter-ryu/hw/rootfs/usr/libexec/ryu-bt-attach").read_text()
        self.assertIn("command -v hciconfig", bt_attach)
        self.assertIn("btmgmt --index 0 info", bt_attach)

    def test_bootstrap_streams_with_bsdtar(self):
        boot = (ARCH / "bootstrap.sh").read_text()
        self.assertIn('bsdtar --numeric-owner -cf - -C "$stage" .', boot)
        self.assertNotIn("tar --create", boot)
        self.assertIn('[[ $OUT_TAR == - ]]', boot)
        combined = (FB / "combined-build-only.sh").read_text()
        self.assertIn('bash "$CFG/bootstrap.sh" "$WORK/inputs.tar" -', combined)

    def test_bootstrap_size_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "stage"
            d.mkdir()
            (d / "small").write_bytes(b"a" * 1024)
            ok = subprocess.run(["bash", str(ARCH / "bootstrap.sh"), "--check-size", str(d), "1048576"],
                                capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            big = subprocess.run(["bash", str(ARCH / "bootstrap.sh"), "--check-size", str(d), "100"],
                                 capture_output=True, text=True)
            self.assertNotEqual(big.returncode, 0)
            self.assertIn("exceeds size cap", big.stderr)

    def test_firstboot_runs_once_and_initializes_keyring(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            log = t / "calls.log"
            pk = stub(t, "pacman-key", f'echo "pacman-key $*" >> "{log}"\n')
            mid = t / "machine-id"
            mid.write_text("")
            state = t / "state"
            env = {
                **os.environ,
                "RYU_FIRSTBOOT_STATE": str(state),
                "RYU_MACHINE_ID": str(mid),
                "RYU_PACMAN_KEY": str(pk),
            }
            subprocess.run(["sh", str(ARCH / "firstboot/ryu-firstboot")], env=env, check=True)
            self.assertTrue((state / "done").is_file())
            self.assertEqual(log.read_text().splitlines(), [
                "pacman-key --init",
                "pacman-key --populate archlinuxarm",
            ])
            log.write_text("")
            subprocess.run(["sh", str(ARCH / "firstboot/ryu-firstboot")], env=env, check=True)
            self.assertEqual(log.read_text(), "")

    def test_role_installer_preflight_batches_and_resume(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            log = t / "pacman.log"
            pm = stub(t, "pacman", f'echo "pacman $*" >> "{log}"\nexit 0\n')
            sc = stub(t, "systemctl", f'echo "systemctl $*" >> "{log}"\nexit 0\n')
            state = t / "state"
            pwr = t / "power"
            bat = pwr / "BAT0"
            bat.mkdir(parents=True)
            (bat / "capacity").write_text("80\n")
            (bat / "status").write_text("Discharging\n")
            env = {
                **os.environ,
                "RYU_ROLES_DIR": str(ARCH / "roles"),
                "RYU_ROLES_STATE": str(state),
                "RYU_PACMAN": str(pm),
                "RYU_SYSTEMCTL": str(sc),
                "RYU_POWER_DIR": str(pwr),
                "RYU_SPACE_PATH": str(t),
                "RYU_MIN_FREE_KIB": "1",
                "RYU_CONNECTION_TYPE": "wifi",
            }
            listed = subprocess.run(["bash", str(ARCH / "roles/ryu-role-install"), "list"],
                                    env=env, capture_output=True, text=True, check=True)
            self.assertIn("reversing", listed.stdout)
            self.assertIn("wireless", listed.stdout)

            # Mobile data refused without --allow-mobile-data.
            mob = subprocess.run(["bash", str(ARCH / "roles/ryu-role-install"), "install", "reversing"],
                                 env={**env, "RYU_CONNECTION_TYPE": "gsm"}, capture_output=True, text=True)
            self.assertNotEqual(mob.returncode, 0)
            self.assertIn("mobile data", mob.stderr)

            # Low battery refused when not charging.
            (bat / "capacity").write_text("10\n")
            low = subprocess.run(["bash", str(ARCH / "roles/ryu-role-install"), "install", "reversing"],
                                 env=env, capture_output=True, text=True)
            self.assertNotEqual(low.returncode, 0)
            self.assertIn("battery at 10%", low.stderr)
            (bat / "capacity").write_text("80\n")

            # Installs in batches after -Syu, disables server units, and records state.
            subprocess.run(["bash", str(ARCH / "roles/ryu-role-install"), "install", "reversing", "--yes"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            lines = log.read_text().splitlines()
            self.assertEqual(lines[0], "pacman -Syu --noconfirm")
            self.assertTrue(any("ghidra radare2 gdb jadx" in l for l in lines))
            self.assertTrue(any(l == "systemctl disable sshd.service" for l in lines))
            self.assertIn("reversing:ghidra", (state / "state").read_text())

            # Resume skips already-completed packages.
            log.write_text("")
            (state / "current").write_text("reversing\n")
            subprocess.run(["bash", str(ARCH / "roles/ryu-role-install"), "resume"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            self.assertNotIn("ghidra", log.read_text())

    def test_stage_slotb_hw_calibration_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            cal_files = (
                "etc/acdbdata/QRD_kera_acdb_cal.acdb",
                "etc/acdbdata/QRD_kera_workspaceFileXml.qwsp",
                "usr/lib/firmware/qca/msbtfw12.tlv",
                "usr/lib/firmware/qca/msnv12.bin",
                "var/lib/droid-juicer/sensors/vendor/etc/sensors/sns_reg_config",
                "var/lib/droid-juicer/sensors/mnt/vendor/persist/sensors/registry/reg",
            )
            lines = []
            for rel in cal_files:
                p = t / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(rel)
                s = subprocess.check_output(["sha256sum", rel], cwd=t, text=True)
                lines.append(s)
            (t / "SHA256SUMS").write_text("".join(lines))
            env = {**os.environ, "SLOTB_HW": str(t)}
            # Full --check fails (no Debian ELFs); --check-calibration succeeds.
            full = subprocess.run(["bash", str(FB / "nethunter-ryu/stage-slotb-hw.sh"), "--check"],
                                  env=env, capture_output=True, text=True)
            self.assertNotEqual(full.returncode, 0)
            cal = subprocess.run(["bash", str(FB / "nethunter-ryu/stage-slotb-hw.sh"), "--check-calibration"],
                                 env=env, capture_output=True, text=True)
            self.assertEqual(cal.returncode, 0, cal.stderr)
            self.assertIn("calibration inputs OK", cal.stdout)


if __name__ == "__main__":
    unittest.main()
