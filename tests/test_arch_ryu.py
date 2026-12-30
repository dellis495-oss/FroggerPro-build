# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline tests for the Ryu Arch (Arch Linux ARM / Plasma Mobile) Slot B pipeline."""
import importlib.util
import shutil
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

FB = Path(__file__).resolve().parents[1]
ARCH = FB / "arch-ryu"
sys.path.insert(0, str(FB))
_arch_brand_spec = importlib.util.spec_from_file_location("arch_ryu_brand", ARCH / "brand.py")
arch_brand = importlib.util.module_from_spec(_arch_brand_spec)
_arch_brand_spec.loader.exec_module(arch_brand)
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
            "arch-ryu/pkgs/build-ryu-pkgs.sh",
            "arch-ryu/kwin-probe.sh",
            "arch-ryu/froggerpro-backlight-kick",
            "arch-ryu/ryu-usb-ncm",
            "arch-ryu/ryu-wifi-diag",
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

    def test_look_is_applied_once_and_retried_until_plasma_is_up(self):
        look = FB / "arch-ryu/look"
        for name in ("ryu-home.png", "ryu-lock.png"):
            head = (look / name).read_bytes()[:24]
            self.assertEqual((int.from_bytes(head[16:20]), int.from_bytes(head[20:24])), (1260, 2800))
        self.assertIn("ColorScheme=RyuArch", (look / "RyuArch.colors").read_text())
        hook = (FB / "arch-ryu/customize.sh").read_text()
        self.assertIn("Theme=org.froggerpro.ryuarch", hook)
        for name in ("index.theme", "stereo/phone-incoming-call.oga", "stereo/message-new-instant.oga"):
            self.assertTrue((look / "sounds/ryu" / name).stat().st_size)
            self.assertIn(name, hook)
        self.assertIn("XDG_CURRENT_DESKTOP=KDE:GNOME /usr/lib/feedbackd", (look / "org.sigxcpu.Feedback.service").read_text())
        self.assertIn("usr/local/share/dbus-1/services/org.sigxcpu.Feedback.service", hook)
        self.assertTrue((look / "org.froggerpro.ryuarch/contents/splash/Splash.qml").is_file())
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            log = tmp / "log"
            for tool in ("kwriteconfig6", "gsettings", "plasma-apply-wallpaperimage", "plasma-apply-colorscheme"):
                fail = f'[ "$(grep -c ^{tool} {log})" -ge 3 ]' if tool == "plasma-apply-wallpaperimage" else "true"
                (tmp / tool).write_text(f'#!/bin/sh\necho "{tool} $*" >> {log}\n{fail}\n')
                (tmp / tool).chmod(0o755)
            env = {"PATH": f"{tmp}:/usr/bin:/bin", "HOME": str(tmp), "RYU_LOOK_WAIT": "0", "RYU_LOOK_ICONS": "true"}
            for _ in range(2):
                subprocess.run(["sh", str(look / "ryu-look")], env=env, check=True)
            calls = log.read_text().splitlines()
            self.assertEqual(sum(c.startswith("plasma-apply-wallpaperimage") for c in calls), 3)
            self.assertEqual(calls.count("plasma-apply-colorscheme RyuArch"), 1)
            self.assertEqual(sum("--key Theme ryu" in c for c in calls), 1)
        icons = look / "icons/ryu/scalable/apps"
        for name in ("org.gnome.Calls", "sm.puri.Chatty", "utilities-terminal", "kaeru-heart", "kaeru-search", "kaeru-android"):
            self.assertIn("<svg", (icons / f"{name}.svg").read_text())
        for svg in sorted(icons.glob("*.svg")):
            self.assertNotIn("<filter", svg.read_text().lower(), svg.name)
        colors_text = (look / "RyuArch.colors").read_text()
        self.assertIn("BackgroundNormal=8,8,11", colors_text)
        self.assertIn("DecorationFocus=46,232,180", colors_text)
        self.assertIn("barlow_medium.ttf", (FB / "arch-ryu/inputs.sh").read_text())
        self.assertIn("barlow_bold.ttf", (FB / "arch-ryu/inputs.sh").read_text())
        self.assertIn("usr/share/fonts/TTF/$font", hook)

    def test_kaeru_apps_are_staged(self):
        hook = (FB / "arch-ryu/customize.sh").read_text()
        part = hook[hook.index("# Kaeru apps: Files"):hook.index("# Loading screen. Set in")]
        packages = (FB / "arch-ryu/packages").read_text().split("\n")
        for name in ("plasma5support", "python-cryptography", "python-numpy", "qrencode", "zxing-cpp", "ffmpeg"):
            self.assertIn(name, packages)
        with tempfile.TemporaryDirectory() as tmp:
            work, root = Path(tmp, "work"), Path(tmp, "root")
            work.mkdir()
            (work / "kaeru-apps").symlink_to(FB / "nethunter-ryu/apps")
            (work / "look").symlink_to(FB / "arch-ryu/look")
            (work / "camera").mkdir()
            for made in ("cameras.json", "libkaeru-pixels.so"):          # inputs.sh makes these at build time
                (work / "camera" / made).write_text("x")
            launchers = root / "usr/share/applications"
            launchers.mkdir(parents=True)
            (launchers / "designer.desktop").write_text("[Desktop Entry]\nName=Designer\n[Desktop Action x]\nName=y\n")
            qml = root / "usr/lib/qt6/qml/org/kde"
            for module in ("kirigami", "plasma/components", "plasma/core", "plasma/plasmoid", "plasma/private/mobileshell/state",
                           "plasma/private/mobileshell/quicksettingsplugin"):
                (qml / module).mkdir(parents=True)
            script = 'set -euo pipefail\ncopy() { install -D -m "${3:-644}" "$1" "$r/$2"; }\n' + part
            env = {**os.environ, "WORK": str(work), "r": str(root)}
            missing = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn("need org.kde.plasma.plasma5support", missing.stderr)
            (qml / "plasma/plasma5support").mkdir()
            subprocess.run(["bash", "-c", script], env=env, check=True)
            for app in ("kaeru-files", "kaeru-assistant", "kaeru-privacy", "kaeru-qr", "kaeru-camera"):
                self.assertTrue(os.access(root / "usr/bin" / app, os.X_OK), app)
                launcher = (launchers / f"org.froggerpro.{app.replace('-', '')}.desktop").read_text()
                self.assertIn(f"Icon=org.froggerpro.{app.replace('-', '')}\n", launcher)
                self.assertTrue((FB / f"arch-ryu/look/icons/ryu/scalable/apps/org.froggerpro.{app.replace('-', '')}.svg").is_file())
            self.assertTrue((root / "usr/lib/ryukaeru/kaeru_wordlist.txt").is_file())
            self.assertTrue((root / "usr/share/ryukaeru/cameras.json").is_file())
            self.assertTrue((root / "usr/lib/ryukaeru/libkaeru-pixels.so").is_file())
            self.assertTrue(os.access(root / "usr/libexec/ryuheart-status", os.X_OK))
            for part in ("quicksettings/org.froggerpro.quicksetting.android", "quicksettings/org.froggerpro.quicksetting.health",
                         "plasmoids/org.froggerpro.ryuheart"):
                for name in ("metadata.json", "contents/ui/main.qml"):
                    self.assertTrue((root / "usr/share/plasma" / part / name).is_file(), part)
            hidden = (root / "usr/local/share/applications/designer.desktop").read_text()
            self.assertEqual(hidden, "[Desktop Entry]\nNoDisplay=true\nName=Designer\n[Desktop Action x]\nName=y\n")

    def test_plasma_parts_are_named_after_their_folder(self):
        """Plasma skips a package whose id and folder differ, without saying so."""
        import json
        parts = sorted((ARCH / "look/plasma").glob("*/*/metadata.json"))
        self.assertEqual(len(parts), 4)
        for part in parts:
            data = json.loads(part.read_text())
            self.assertEqual(data["KPlugin"]["Id"], part.parent.name)
            self.assertEqual(data["KPackageStructure"],
                             "Plasma/Applet" if part.parent.parent.name == "plasmoids" else "KPackage/GenericQML")

    def test_widget_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            mode, mounts = Path(tmp, "mode"), Path(tmp, "mounts")
            def status(text, mounted):
                mode.write_text(f"#!/bin/sh\nprintf '{text}'\n")
                mode.chmod(0o755)
                mounts.write_text("/dev/mapper/ryu-shared /mnt/ryu-shared ext4 rw 0 0\n" if mounted else "")
                return subprocess.run([ARCH / "look/plasma/ryuheart-status"], capture_output=True, text=True,
                                      env={**os.environ, "RYU_MODE": str(mode), "RYU_MOUNTS": str(mounts)})
            self.assertEqual(status("mode=dark\\nguard=x\\n", True).stdout, "mode=dark\nvault=open\n")
            self.assertEqual(status("mode=ops\\n", False).stdout, "mode=ops\n")
            self.assertNotEqual(status("", False).returncode, 0)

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

    def test_packages_reach_pacman_one_by_one(self):
        """The guest script is an expanded here-document: a quoted array became one package name."""
        customize = (ARCH / "customize.sh").read_text()
        line = next(l for l in customize.splitlines() if l.startswith("pacman -S ") and "PKGS" in l)
        script = f'PKGS=(kwin konsole tor)\nbash <<GUEST\npacman() {{ printf "%s\\\\n" "\\$@"; }}\n{line}\nGUEST\n'
        out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(out[-3:], ["kwin", "konsole", "tor"])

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
            "LIBGL_ALWAYS_SOFTWARE=0",
            "GALLIUM_DRIVER=zink",
            "MESA_LOADER_DRIVER_OVERRIDE=zink",
            "VK_DRIVER_FILES=/etc/vulkan/icd.d/ryu-turnip.json",
            "MESA_VK_WSI_DEBUG=sw",
        ):
            self.assertIn("Environment=" + expected + "\n", service)
            self.assertIn(expected + "\n", disp_conf)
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

    def test_graphics_chip_wiring(self):
        customize = (ARCH / "customize.sh").read_text()
        inputs = (ARCH / "inputs.sh").read_text()
        self.assertIn('-C "$TURNIP" libvulkan_freedreno.so', inputs)
        icd = json.loads((ARCH / "gpu/ryu-turnip.json").read_text())["ICD"]
        self.assertIn(f'copy "$WORK/libvulkan_freedreno.so" {icd["library_path"][1:]} 755', customize)
        self.assertIn("etc/vulkan/icd.d/ryu-turnip.json", customize)
        # An empty screen comes back if any kwin update keeps cap_sys_nice.
        self.assertGreater(customize.index('chroot "$r" /usr/libexec/ryu-kwin-cap'), customize.index("pacman -S --noconfirm"))
        hook = (ARCH / "gpu/90-ryu-kwin-cap.hook").read_text()
        for line in ("Operation = Upgrade", "Target = kwin", "When = PostTransaction", "Exec = /usr/libexec/ryu-kwin-cap"):
            self.assertIn(line + "\n", hook)

    def test_calls_connection_starts_by_itself(self):
        # Without it the modem never registers for calls over 4G/5G and dialling times out.
        customize = (ARCH / "customize.sh").read_text()
        start = customize.index("for unit in ryu-modem.service")
        self.assertIn("ryu-ims-data.service", customize[start:customize.index("; do", start)])
        self.assertIn("usr/local/libexec/ryu-ims-data", (ARCH / "inputs.sh").read_text())

    def test_call_sound_starts_while_ringing(self):
        # Answering before the voice graphs were up crashed the modem and rebooted the phone.
        customize = (ARCH / "customize.sh").read_text()
        self.assertIn("ryu-call-audio.service.d/ring.conf", customize)
        self.assertIn("Environment=RYU_VOICE_ON_RING=1\n", customize)
        service = (ARCH.parent / "nethunter-ryu/hw/rootfs/usr/local/libexec/ryu-call-audio").read_text()
        self.assertIn("def PrepareAnswer(self)", service)
        self.assertIn("LD_PRELOAD=/usr/local/lib/libryu-calls-answer.so",
                      (ARCH / "session/calls-daemon.service").read_text())
        recipe = (ARCH / "pkgs/ryu-audioreach/PKGBUILD").read_text()
        self.assertIn("lib/libryu-calls-answer.so", recipe)
        self.assertIn('"CallAdded"', service)

    def test_restart_is_not_held_up(self):
        customize = (ARCH / "customize.sh").read_text()
        self.assertIn("DefaultTimeoutStopSec=20s\n", customize)
        self.assertIn("iio-sensor-proxy.service.d/ryu-stop.conf", customize)
        units = ARCH.parent / "nethunter-ryu/hw/rootfs/etc/systemd/system"
        for unit in ("ryu-ims-data.service", "ryu-mobile-data-watch.service"):
            self.assertIn("\nTimeoutStopSec=5\n", (units / unit).read_text())

    def test_mobile_connection_is_present_and_off(self):
        customize = (ARCH / "customize.sh").read_text()
        profile = customize.split("mobile-data.nmconnection", 1)[1].split("\nMOBILE\n", 1)[0]
        self.assertIn("type=gsm\nautoconnect=false\n", profile)
        self.assertIn("apn=wholesale\n", profile)

    def test_kwin_cap_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            state = tmp / "caps"
            (tmp / "getcap").write_text(f'#!/bin/sh\ncat "{state}"\n')
            (tmp / "setcap").write_text(f'#!/bin/sh\n[ "$1" = -r ] || exit 9\n[ ! -e "{tmp}/broken" ] || exit 1\n: > "{state}"\n')
            for tool in ("getcap", "setcap"):
                (tmp / tool).chmod(0o755)
            env = dict(os.environ, PATH=f"{tmp}:{os.environ['PATH']}")
            run = lambda: subprocess.run(["sh", str(ARCH / "gpu/ryu-kwin-cap"), "/x"], env=env).returncode
            state.write_text("/x cap_sys_nice=ep\n")
            self.assertEqual(run(), 0)
            self.assertEqual(state.read_text(), "")
            self.assertEqual(run(), 0)
            state.write_text("/x cap_sys_nice=ep\n")
            (tmp / "broken").touch()
            self.assertNotEqual(run(), 0)

    def test_phone_apps_ring_outside_gnome(self):
        packages = (ARCH / "packages").read_text().split("\n")
        for name in ("gnome-calls", "chatty", "angelfish", "kclock", "kalk", "tor"):
            self.assertIn(name, packages)
        customize = (ARCH / "customize.sh").read_text()
        inputs = (ARCH / "inputs.sh").read_text()
        for unit, exe in (("calls-daemon.service", "gnome-calls"),
                          ("sm.puri.Chatty-daemon.service", "chatty")):
            text = (ARCH / "session" / unit).read_text()
            # The packaged units need gnome-session, which Plasma never starts.
            self.assertNotIn("gnome-session", "\n".join(
                line for line in text.split("\n") if not line.startswith("#")))
            self.assertIn("WantedBy=graphical-session.target", text)
            self.assertIn(f"ExecStart=/usr/bin/{exe} --gapplication-service", text)
            self.assertIn(unit, customize)
            self.assertIn(f"/usr/bin/{exe}", customize)
        self.assertIn("firstboot roles session", inputs)
        self.assertIn("--global enable calls-daemon.service sm.puri.Chatty-daemon.service", customize)

    def test_bluetooth_attach_rebinds_and_needs_an_address(self):
        attach = (FB / "nethunter-ryu/hw/rootfs/usr/libexec/ryu-bt-attach").read_text()
        self.assertIn('grep -q "addr " || return 1', attach)
        self.assertIn('btmgmt config 2>/dev/null | grep -q "^hci0:"', attach)
        self.assertLess(attach.index("drivers/hci_uart_qca/bind"), attach.index("if ! ready; then"))

    def test_bluetooth_power_has_one_owner(self):
        """Switch and /dev/btpower together free the reset pin twice; after a few rounds the kernel loses it."""
        hw = FB / "nethunter-ryu/hw/rootfs"
        attach, detach = ((hw / f"usr/libexec/ryu-bt-{n}").read_text() for n in ("attach", "detach"))
        self.assertNotIn("btpower off", detach)
        self.assertEqual(attach.count("/usr/libexec/ryu-btpower"), 1)          # only without a radio switch
        self.assertIn('if [ -z "$SW" ]; then /usr/libexec/ryu-btpower', attach)
        self.assertIn("ExecStopPost=/usr/libexec/ryu-bt-detach", (hw / "etc/systemd/system/ryu-bt.service").read_text())
        body = attach[attach.index("power() {"):attach.index("# A start that was cut")]
        with tempfile.TemporaryDirectory() as tmp:
            soft = Path(tmp, "soft")
            for before, verb, after in (("1", "on", "0"), ("0", "on", "0"), ("0", "off", "1"), ("1", "off", "1")):
                soft.write_text(before + "\n")
                stamp = soft.stat().st_mtime_ns
                subprocess.run(["sh", "-euc", f"SW={soft}\n{body}\npower {verb}"], check=True)
                self.assertEqual(soft.read_text().strip(), after)
                self.assertEqual(soft.stat().st_mtime_ns == stamp, before == after)     # no second switch

    def test_sim_activation(self):
        """A fake modem: stuck in shutting-down, already open, and without a SIM."""
        card = """Provisioning applications:
\tPrimary GW:   %s
Slot [1]:
\tApplication [1]:
\t\tApplication type:  'isim (5)'
\t\tApplication ID:
\t\t\tA0:00:00:00:87:10:04
\tApplication [2]:
\t\tApplication type:  'usim (2)'
\t\tApplication ID:
\t\t\tA0:00:00:00:87:10:02
"""
        closed, opened = card % "session doesn't exist", card % "slot '1', application '2'"
        for name, first, calls in (("stuck", closed, ["online", "slot=1,activate=yes,session-type=primary-gw-provisioning,aid=A0:00:00:00:87:10:02"]),
                                   ("open", opened, []), ("empty", "Slot [1]:\n", [])):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp)
                (d / "card").write_text(first)
                (d / "opened").write_text(opened)
                (d / "qmicli").write_text(f"""#!/bin/sh
case "$3" in
  --uim-get-card-status) cat {d}/card ;;
  --dms-get-operating-mode) echo "Mode: 'shutting-down'" ;;
  *) echo "${{3#*=}}" >> {d}/calls; case "$3" in *provisioning*) cp {d}/opened {d}/card ;; esac ;;
esac
""")
                (d / "qmicli").chmod(0o755)
                env = dict(os.environ, PATH=f"{d}:{os.environ['PATH']}", RYU_SIM_TRIES="3", RYU_SIM_WAIT="0")
                run = subprocess.run(["sh", str(ARCH / "ryu-sim-activate")], env=env, capture_output=True, text=True)
                self.assertEqual(run.returncode, 0, run.stderr)
                done = (d / "calls").read_text().split() if (d / "calls").exists() else []
                self.assertEqual(done, calls)
                self.assertIn("no SIM" if name == "empty" else "SIM is open", run.stdout)
        self.assertIn("Before=ModemManager.service", (ARCH / "ryu-sim-activate.service").read_text())
        self.assertIn("ryu-sim-activate.service", (ARCH / "inputs.sh").read_text())

    def test_first_phone_test_fixes(self):
        customize = (ARCH / "customize.sh").read_text()
        self.assertIn('KERNEL=="fastrpc-*", OWNER="fastrpc"', customize)
        for state, verb in (("0", "stop"), ("1", "start")):
            self.assertIn(f'ENV{{RFKILL_STATE}}=="{state}", TEST!="/run/ryu-bt-cycle", RUN+="/usr/bin/systemctl --no-block {verb} ryu-bt.service"',
                          customize)
        for app in ("org.gnome.Calls", "sm.puri.Chatty"):
            self.assertIn(f'/etc/systemd/user/app-{app}\\\\x2ddaemon@autostart.service"', customize)
        self.assertIn("LANG=C.UTF-8", customize)

    def test_wifi_keeps_kernel_name_and_address(self):
        customize = (ARCH / "customize.sh").read_text()
        self.assertIn('ln -sfn /dev/null "$r/etc/systemd/network/99-default.link"', customize)

    def test_wifi_and_usb_ssh_wiring(self):
        inputs = (ARCH / "inputs.sh").read_text()
        for name in ("ryu-usb-ncm", "ryu-usb-ncm.service", "ryu-usb.nmconnection", "ryu-wifi-diag"):
            self.assertIn(name, inputs)
        diag = ARCH / "ryu-wifi-diag"
        self.assertTrue(diag.is_file())
        self.assertTrue(os.access(diag, os.X_OK))
        subprocess.run(["sh", "-n", str(diag)], check=True)
        diag_text = diag.read_text()
        for expected in (
            "/sys/class/remoteproc/remoteproc*",
            "/sys/kernel/icnss",
            "/usr/lib/firmware/qca6750",
            "WCNSS_qcom_cfg.ini",
            "/run/msm-firmware-loader/target/qca6750",
            "msm-firmware-loader.service",
            "msm-firmware-loader-unpack.service",
            "rmtfs.service",
            "tqftpserv.service",
            "pd-mapper.service",
            "ryu-modem.service",
            "froggerpro-wifi.service",
            "wpa_supplicant.service",
            "NetworkManager.service",
            "rfkill list",
            "ip -br link",
            "nmcli device status",
            "qca6750|icnss|wpss|wlan0",
        ):
            self.assertIn(expected, diag_text)
        customize = (ARCH / "customize.sh").read_text()
        for expected in (
            "wpa_supplicant.service",
            "ryu-usb-ncm.service",
            "systemd-networkd.service",
            "49-ryu-network.rules",
            "49-ryu-power.rules",
            "etc/NetworkManager/system-connections/ryu-usb.nmconnection 600",
            "etc/NetworkManager/conf.d/10-ryu-wifi.conf",
            "wifi.backend=wpa_supplicant",
            "wifi.scan-rand-mac-address=no",
            "wifi.cloned-mac-address=preserve",
            'rm -f -- "$r/usr/lib/systemd/system/wpa_supplicant@.service"',
            "wpa_supplicant-wired@.service",
            "wpa_supplicant-nl80211@.service",
            "/etc/systemd/system/froggerpro-wifi.service.d/step6-modem-tftp.conf",
            "After=tqftpserv.service pd-mapper.service rmtfs.service ryu-modem.service",
            "Wants=tqftpserv.service pd-mapper.service rmtfs.service ryu-modem.service",
            "ExecStartPre=-/usr/bin/rfkill unblock wifi",
            "TimeoutStartSec=90",
            'copy "$WORK/ryu-wifi-diag" usr/local/bin/ryu-wifi-diag 755',
            "etc/ssh/sshd_config.d/20-ryu-arch.conf",
            "sshd.service",
        ):
            self.assertIn(expected, customize)

    @unittest.skipUnless(shutil.which("sshd") or os.path.exists("/usr/bin/sshd"), "needs sshd")
    def test_ssh_takes_passwords_only_over_the_cable(self):
        config = (ARCH / "customize.sh").read_text().split("20-ryu-arch.conf\" <<'SSH'\n", 1)[1].split("\nSSH\n", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            key, conf = Path(tmp) / "key", Path(tmp) / "conf"
            subprocess.run(["ssh-keygen", "-qt", "ed25519", "-N", "", "-f", key], check=True)
            # As on the phone: included first, with the system's own settings after it.
            (Path(tmp) / "20.conf").write_text(config + "\n")
            conf.write_text(f"Include {tmp}/20.conf\nHostKey {key}\nPasswordAuthentication yes\n")
            for addr, laddr, want in (("192.168.1.5", "192.168.1.9", "no"), ("172.16.42.2", "192.168.1.9", "no"),
                                      ("172.16.42.2", "172.16.42.1", "yes")):
                out = subprocess.run(["/usr/bin/sshd", "-T", "-f", conf, "-C", f"user=ryu,host=x,addr={addr},laddr={laddr},lport=22"],
                                     capture_output=True, text=True, check=True).stdout.lower()
                self.assertIn(f"\npasswordauthentication {want}\n", out, addr)
                self.assertIn("\nkbdinteractiveauthentication no\n", out)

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
        for pkg in ("alsa-utils", "usbutils", "rsync", "iproute2", "procps-ng"):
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
                "pacman-key --populate archlinuxarm blackarch",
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
            self.assertTrue(any("radare2 gdb jadx android-apktool" in l for l in lines))
            self.assertTrue(any(l == "systemctl disable sshd.service" for l in lines))
            self.assertIn("reversing:radare2", (state / "state").read_text())

            # Resume skips already-completed packages.
            log.write_text("")
            (state / "current").write_text("reversing\n")
            subprocess.run(["bash", str(ARCH / "roles/ryu-role-install"), "resume"],
                           env=env, check=True, stdout=subprocess.DEVNULL)
            self.assertNotIn("radare2", log.read_text())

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

    def test_build_ryu_pkgs_check_and_order(self):
        script = ARCH / "pkgs/build-ryu-pkgs.sh"
        self.assertTrue(os.access(script, os.X_OK))
        expected_pkgs = (
            "qrtr",
            "rmtfs",
            "tqftpserv",
            "pd-mapper",
            "ryu-hexagonrpcd",
            "ryu-audioreach",
            "libssc",
            "iio-sensor-proxy-ssc",
            "kaeru-keyboard",
            "ryu-llama",
        )
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            pkgs_dir = t / "pkgs"
            for pkg in expected_pkgs:
                d = pkgs_dir / pkg
                d.mkdir(parents=True)
                (d / "PKGBUILD").write_text(f"pkgname={pkg}\npkgver=1.0\npkgrel=1\narch=('aarch64')\n")
            kbd_src = t / "kaeru-keyboard-src"
            kbd_src.mkdir()
            (kbd_src / "meson.build").write_text("project('kaeru-keyboard', 'c')\n")
            repo_dir = t / "nonexistent-repo"
            env = {
                **os.environ,
                "RYU_PKGS_DIR": str(pkgs_dir),
                "RYU_ARCH_REPO": str(repo_dir),
                "RYU_KAERU_KBD_SRC": str(kbd_src),
            }
            r = subprocess.run(["bash", str(script), "--check"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            self.assertIn("Check passed (read-only)", r.stdout)
            # Dependency order appears in output.
            positions = [r.stdout.index(f"  - {p}") for p in expected_pkgs]
            self.assertEqual(positions, sorted(positions))
            # Strictly read-only: must not create RYU_ARCH_REPO.
            self.assertFalse(repo_dir.exists())
            # --only selects a single package and rejects unknown names.
            only = subprocess.run(["bash", str(script), "--check", "--only", "rmtfs"],
                                  env=env, capture_output=True, text=True)
            self.assertEqual(only.returncode, 0, only.stderr + only.stdout)
            self.assertIn("local dep: qrtr", only.stdout)
            only_kbd = subprocess.run(["bash", str(script), "--check", "--only", "kaeru-keyboard"],
                                      env=env, capture_output=True, text=True)
            self.assertEqual(only_kbd.returncode, 0, only_kbd.stderr + only_kbd.stdout)
            self.assertIn("source: OK", only_kbd.stdout)
            missing_kbd = subprocess.run(
                ["bash", str(script), "--check", "--only", "kaeru-keyboard"],
                env={**env, "RYU_KAERU_KBD_SRC": str(t / "missing-kbd")},
                capture_output=True, text=True,
            )
            self.assertNotEqual(missing_kbd.returncode, 0)
            self.assertIn("source: MISSING", missing_kbd.stdout)
            bad = subprocess.run(["bash", str(script), "--check", "--only", "nope"],
                                 env=env, capture_output=True, text=True)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("unknown package", bad.stderr)
            # --sign without RYU_GPG_KEY fails cleanly in --check.
            sign_env = {k: v for k, v in env.items() if k != "RYU_GPG_KEY"}
            no_key = subprocess.run(["bash", str(script), "--check", "--sign"],
                                    env=sign_env, capture_output=True, text=True)
            self.assertNotEqual(no_key.returncode, 0)
            self.assertIn("RYU_GPG_KEY", no_key.stdout)
        text = script.read_text()
        self.assertIn("PKGEXT=.pkg.tar.zst", text)
        self.assertIn("KAERU_KBD_SRC=", text)
        self.assertIn("tar --exclude=.git --exclude=build --exclude=stage-arm64", text)
        self.assertIn("kaeru_kbd_src=$9", text)
        self.assertIn("iio-sensor-proxy-ssc|kaeru-keyboard|ryu-llama)", text)
        self.assertNotIn("--syncdeps", text)
        self.assertNotIn("pacman-nosandbox", text)
        self.assertNotIn("sudoers.d/10-builder", text)

    def test_inputs_wait_agm_and_ryu_arch_repo(self):
        inputs_text = (ARCH / "inputs.sh").read_text()
        self.assertIn("etc/systemd/user/pipewire.service.d/60-ryu-wait-agm.conf", inputs_text)
        self.assertTrue((FB / "nethunter-ryu/hw/rootfs/etc/systemd/user/pipewire.service.d/60-ryu-wait-agm.conf").is_file())
        self.assertIn("RYU_ARCH_REPO=${RYU_ARCH_REPO:-$FB/local-builds/ryu-arch-repo}", inputs_text)
        self.assertIn("RYU_ARCH_REQUIRE_STEP6", inputs_text)

        # Build minimal stubs so inputs.sh --check executes end-to-end.
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            kver = "6.6.test"
            top, linux, hw, dev = t / "top", t / "linux", t / "hw", t / "dev"
            for rel in (
                "device/nothing/FroggerPro/branding/kaeru-emblem-512.png",
                "device/nothing/FroggerPro/branding/kaeru-wallpaper-1260x2800.jpg",
                "device/nothing/FroggerPro/branding/icons/mipmap-xxxhdpi/ic_launcher.png",
                "device/nothing/FroggerPro/apps/KaeruCommon/res/font/barlow_medium.ttf",
                "device/nothing/FroggerPro/apps/KaeruCommon/res/font/barlow_bold.ttf",
            ):
                p = top / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
            for rel in (
                "ryu-linux-base/install.sh",
                "ryu-linux-base/apps/ryu-control.py",
                "ryu-linux-base/apps/ryuheart_core.py",
                "ryu-linux-base/apps/kaeru-osint-linux.py",
                "ryu-linux-base/bin",
                "ryu-linux-base/etc",
                "ryu-linux-base/systemd",
                "ryu-linux-base/share",
            ):
                p = linux / rel
                if p.suffix:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text("x")
                else:
                    p.mkdir(parents=True, exist_ok=True)
            for rel in (
                f"usr/lib/modules/{kver}",
                "usr/lib/firmware",
            ):
                (hw / rel).mkdir(parents=True, exist_ok=True)
            for rel in (
                "usr/bin/qbootctl",
                "usr/lib/ld-musl-aarch64.so.1",
                "usr/sbin/msm-firmware-loader.sh",
                "usr/sbin/msm-firmware-loader-unpack.sh",
                "usr/lib/systemd/system/msm-firmware-loader.service",
                "usr/lib/systemd/system/msm-firmware-loader-unpack.service",
            ):
                p = hw / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")
            for rel in (
                "froggerpro-wifi-init",
                "ryu-adsp",
                "froggerpro-wifi.service",
                "ryu-adsp.service",
                "90-froggerpro-modules.conf",
                "99-ryu-mdp.rules",
                "org.froggerpro.bootandroid.desktop",
            ):
                p = dev / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")

            missing_repo = t / "missing-repo"
            base_env = {
                **os.environ,
                "TOP": str(top),
                "LINUX": str(linux),
                "HW": str(hw),
                "DEVICE": str(dev),
                "KVER": kver,
                "SLOTB_HW": str(t / "no-slotb-hw"),
                "RYU_ARCH_REPO": str(missing_repo),
                "RYU_ARCH_REQUIRE_CALIBRATION": "0",
            }
            # Missing repo is allowed with a note when RYU_ARCH_REQUIRE_STEP6=0.
            ok_missing = subprocess.run(
                ["bash", str(ARCH / "inputs.sh"), str(ARCH), "--check"],
                env={**base_env, "RYU_ARCH_REQUIRE_STEP6": "0"},
                capture_output=True, text=True,
            )
            self.assertEqual(ok_missing.returncode, 0, ok_missing.stderr)
            self.assertIn("without Step-6 packages", ok_missing.stderr)

            # Missing repo fails cleanly when RYU_ARCH_REQUIRE_STEP6=1.
            fail_missing = subprocess.run(
                ["bash", str(ARCH / "inputs.sh"), str(ARCH), "--check"],
                env={**base_env, "RYU_ARCH_REQUIRE_STEP6": "1"},
                capture_output=True, text=True,
            )
            self.assertNotEqual(fail_missing.returncode, 0)
            self.assertIn("Missing Step-6 local package repo", fail_missing.stderr)

            # Valid repo with SHA256SUMS passes; tampered repo fails.
            repo = t / "repo"
            repo.mkdir()
            (repo / "ryu.db.tar.gz").write_bytes(b"db")
            (repo / "qrtr-1.0-1-aarch64.pkg.tar.zst").write_bytes(b"pkg")
            sums = subprocess.check_output(
                ["sha256sum", "ryu.db.tar.gz", "qrtr-1.0-1-aarch64.pkg.tar.zst"],
                cwd=repo, text=True,
            )
            (repo / "SHA256SUMS").write_text(sums)
            ok_repo = subprocess.run(
                ["bash", str(ARCH / "inputs.sh"), str(ARCH), "--check"],
                env={**base_env, "RYU_ARCH_REPO": str(repo), "RYU_ARCH_REQUIRE_STEP6": "1"},
                capture_output=True, text=True,
            )
            self.assertEqual(ok_repo.returncode, 0, ok_repo.stderr)
            (repo / "qrtr-1.0-1-aarch64.pkg.tar.zst").write_bytes(b"tampered")
            bad_repo = subprocess.run(
                ["bash", str(ARCH / "inputs.sh"), str(ARCH), "--check"],
                env={**base_env, "RYU_ARCH_REPO": str(repo), "RYU_ARCH_REQUIRE_STEP6": "1"},
                capture_output=True, text=True,
            )
            self.assertNotEqual(bad_repo.returncode, 0)
            self.assertIn("SHA256SUMS verification failed", bad_repo.stderr)

    def test_public_image_holds_nothing_private(self):
        customize = (ARCH / "customize.sh").read_text()
        for branch in ("sed -i '/^apn=/d'", "usermod -p '!*' root", '"$r/etc/ryu-login-slot"', "ryu-sensor-calibration ryu-camera-table; do"):
            self.assertIn(branch, customize)
        plan = subprocess.run(["bash", str(FB / "combined-build-only.sh"), "--arch", "--public"], capture_output=True, text=True)
        self.assertEqual(plan.returncode, 0, plan.stderr)
        self.assertIn("Public image: no login", plan.stdout)
        # Without these links the sensor service finds nothing, and rotation and auto-brightness stay off.
        for link, target in (("persist", "mnt/vendor/persist"), ("sensors/config", "../vendor/etc/sensors/config"),
                             ("sensors/registry", "../mnt/vendor/persist/sensors/registry"),
                             ("sensors/sns_reg.conf", "../vendor/etc/sensors/sns_reg_config")):
            self.assertIn(f'ln -s {target} "$ssc/{link}"', customize)
        inputs = (ARCH / "inputs.sh").read_text()
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            hw, stage = tmp / "hw", tmp / "slotb-hw"
            for name in ("regulatory.db", "regulatory.db.p7s", "gen80000_zap.mbn", "wlan/qca_cld/x.ini"):
                (hw / "usr/lib/firmware" / name).parent.mkdir(parents=True, exist_ok=True)
                (hw / "usr/lib/firmware" / name).write_text("x")
            (tmp / "calibration").write_text("x")
            script = inputs[:inputs.index("check_calibration() {")].replace('FB=$(dirname "$CFG_DIR")', f'FB="{FB}"')
            script += '\nprintf "%s\\n" "${files[@]}"\n'
            env = {**os.environ, "HW": str(hw), "TOP": "/t", "LINUX": "/l", "DEVICE": "/d", "KVER": "k"}
            for public in ("0", "1"):
                out = subprocess.run(["bash", "-c", script, "x", str(ARCH)], env={**env, "RYU_PUBLIC": public},
                                     capture_output=True, text=True, check=True).stdout.splitlines()
                self.assertEqual("usr/lib/firmware" in out, public == "0")
                self.assertEqual("usr/lib/firmware/regulatory.db" in out, public == "1")
        names = (FB / "nethunter-ryu/public/vendor-files").read_text()
        export = (FB / "nethunter-ryu/camera/export-cameras.py").read_text()
        for sensor in re.findall(r"'(\w+_(?:wide|uw|tele|front))'", export):
            self.assertIn(f"var/lib/ryu-camera/com.qti.sensormodule.FroggerPro_{sensor}.bin\n", names)
        self.assertEqual(names.count("var/lib/ryu-camera/"), 4)

    def test_package_downloads_do_not_ship(self):
        # "pacman -Scc --noconfirm" answers No to clearing the cache; 801 MiB of downloads shipped that way.
        customize = (ARCH / "customize.sh").read_text()
        clear = "find /var/cache/pacman/pkg -mindepth 1 -delete\n"
        self.assertNotIn("pacman -Scc", customize)
        self.assertEqual(customize.count(clear), 1)
        self.assertGreater(customize.index(clear), customize.rindex("pacman -S --noconfirm"))

    def test_blackarch_repository(self):
        subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=ARCH / "blackarch", check=True)
        customize = (ARCH / "customize.sh").read_text()
        stanza = customize[customize.index("\n[blackarch]\n"):]
        # A fresh keyring rejects the keyring package unless its signing key is trusted first.
        self.assertLess(customize.index("pacman-key --lsign-key F9A6E68A711354D84A9B91637533BAFE69A25079"),
                        customize.index("pacman -U --noconfirm"))
        self.assertTrue(stanza.startswith("\n[blackarch]\nSigLevel = Required DatabaseOptional\nInclude = /etc/pacman.d/blackarch-mirrorlist\n"))
        # Keys first, then the repository, then the first sync; the phone makes its own keyring with both key sets.
        self.assertLess(customize.index("ryukaeru-input/blackarch/"), customize.index("\n[blackarch]\n"))
        self.assertLess(customize.index("\n[blackarch]\n"), customize.index("pacman -Syu --noconfirm"))
        self.assertIn("--populate archlinuxarm blackarch", (ARCH / "firstboot/ryu-firstboot").read_text())

    def test_customize_step6_wiring(self):
        customize = (ARCH / "customize.sh").read_text()
        for expected in (
            "[ryu]",
            'ln -sfn ryu.db.tar.gz "$WORK/ryu-repo/ryu.db"',
            "SigLevel = Optional TrustAll",
            "Server = file:///tmp/ryukaeru-input/ryu-repo",
            "pacman -Rdd --noconfirm iio-sensor-proxy",
            "ryu.db*",
            'mv -f "$RYU_PACMAN_CONF_BACKUP" "$r/etc/pacman.conf"',
            "etc/dbus-1/system.d/org.Qti.AgmService.conf",
            "etc/dbus-1/system.d/90-ryu-modemmanager.conf",
            'ln -sfn /run/msm-firmware-loader/mnt/modem_b/image/modem_pr "$r/usr/lib/firmware/modem_pr"',
            'ln -sfn /run/msm-firmware-loader/mnt/dsp_b "$r/var/lib/ryu-audio/dsproot/dsp"',
            'ln -sfn /etc/acdbdata "$r/var/lib/ryu-audio/dsproot/acdb"',
            "/etc/ryu-pd-path",
            "/etc/systemd/system/pd-mapper.service.d/froggerpro.conf",
            "BindReadOnlyPaths=/etc/ryu-pd-path:/sys/module/firmware_class/parameters/path",
            "iio-sensor-proxy.service.d/90-froggerpro.conf",
            "ryu-audiopd.service ryu-agm.service ryu-adsp-recovery.service",
            "systemctl --root=\"$r\" --global enable ryu-call-audio.service",
            "ryu-modem.service ryu-mobile-data-watch.service ryu-modem-ready.service",
            "systemctl --root=\"$r\" add-wants sysinit.target hexagonrpcd.service",
            "systemctl --root=\"$r\" enable iio-sensor-proxy.service",
            "61-froggerpro-accel-mount.rules",
            'SUBSYSTEM=="misc", KERNEL=="fastrpc-adsp-secure", ENV{ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"',
            "systemd-sysusers",
            "chown -R fastrpc:fastrpc /var/lib/droid-juicer/sensors",
            "qrtr-ns.service",
            "ryu/kaeru-keyboard",
            "step6_pkgs+=(kaeru-keyboard)",
            "$r/usr/bin/kaeru-keyboard",
            "$r/usr/share/applications/org.froggerpro.kaerukeyboard-kwin.desktop",
            "$r/etc/skel/.config/kwinrc",
            "$r/home/$LINUX_USER/.config/kwinrc",
            "InputMethod=/usr/share/applications/org.froggerpro.kaerukeyboard-kwin.desktop",
            "VirtualKeyboardEnabled=true",
        ):
            self.assertIn(expected, customize)
        self.assertNotIn("ryu-local", customize)

    def test_inputs_transfer_preserves_ryu_db_symlink(self):
        inputs = (ARCH / "inputs.sh").read_text()
        transform = "flags=r;s|^\\./|ryu-repo/|;s|^\\.$|ryu-repo|"
        self.assertIn(f"--transform='{transform}'", inputs)
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            repo.mkdir()
            (repo / "ryu.db.tar.gz").write_bytes(b"db")
            (repo / "ryu.db").symlink_to("ryu.db.tar.gz")
            archive = Path(td) / "out.tar"
            subprocess.run(
                ["tar", "--create", f"--transform={transform}", "-C", str(repo), "--file", str(archive), "."],
                check=True,
            )
            listing = subprocess.check_output(["tar", "-tvf", str(archive)], text=True)
            self.assertIn("ryu-repo/ryu.db -> ryu.db.tar.gz", listing)
            self.assertNotIn("ryu-repo/ryu.db -> ryu-repo/", listing)

    def test_role_install_rejects_flag_packages_and_counts_empty_list(self):
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            roles = t / "roles"
            roles.mkdir()
            (roles / "empty.list").write_text("# only comments\n\n")
            (roles / "bad.list").write_text("--overwrite=/etc/passwd\n")
            stub(t, "pacman", "exit 0\n")
            stub(t, "systemctl", "exit 0\n")
            env = {
                **os.environ,
                "PATH": f"{t}:/usr/bin:/bin",
                "RYU_ROLES_DIR": str(roles),
                "RYU_ROLES_STATE": str(t / "state"),
            }
            r = subprocess.run(["bash", ARCH / "roles/ryu-role-install", "list"],
                               env=env, capture_output=True, text=True, check=True)
            self.assertIn("empty        0 packages", r.stdout)
            self.assertNotIn("0\n0", r.stdout)
            r = subprocess.run(["bash", ARCH / "roles/ryu-role-install", "install", "bad"],
                               env=env, capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("invalid package name", r.stderr)


if __name__ == "__main__":
    unittest.main()
