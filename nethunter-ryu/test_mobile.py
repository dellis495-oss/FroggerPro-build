from pathlib import Path
from unittest import mock
import runpy
import subprocess
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET

MOBILE = Path(__file__).resolve().parent / "mobile"


def load_android_confirm():
    """Load ryu-android-confirm with stub GTK modules (no display needed)."""
    gi = types.ModuleType("gi")
    gi.require_version = lambda *_: None
    repo = types.ModuleType("gi.repository")
    repo.Adw = repo.Gtk = types.SimpleNamespace()
    repo.GLib = types.SimpleNamespace(idle_add=lambda fn, *args: fn(*args))
    gi.repository = repo
    with mock.patch.dict(sys.modules, {"gi": gi, "gi.repository": repo}):
        return runpy.run_path(str(MOBILE / "ryu-android-confirm"))


class FakeApp:
    def __init__(self):
        self.held = 0

    def hold(self):
        self.held += 1

    def release(self):
        self.held -= 1


class FakeWidget:
    def __init__(self):
        self.description = ""
        self.sensitive = True

    def set_description(self, text):
        self.description = text

    def set_sensitive(self, value):
        self.sensitive = value


class AndroidConfirmTests(unittest.TestCase):
    """pkexec gives up silently if the process that started it exits first.

    Seen on slot b: Popen(pkexec) followed by closing the only window made the
    Boot Android launcher do nothing, while the same pkexec from a waiting
    parent switched fine.
    """

    def setUp(self):
        self.start = load_android_confirm()["start_switch"]
        self.app, self.page, self.button = FakeApp(), FakeWidget(), FakeWidget()

    def run_switch(self, result):
        seen = {}
        def fake_run(cmd, **kwargs):
            seen["cmd"] = cmd
            seen["held_while_running"] = self.app.held
            seen["button_while_running"] = self.button.sensitive
            if isinstance(result, Exception):
                raise result
            return subprocess.CompletedProcess(cmd, *result)
        self.start(self.app, self.page, self.button, run=fake_run,
                   thread=lambda target: types.SimpleNamespace(start=target))
        return seen

    def test_recovery_uses_its_own_command_and_locks_every_button(self):
        seen, other = {}, FakeWidget()
        def fake_run(cmd, **kwargs):
            seen["cmd"], seen["other"] = cmd, other.sensitive
            return subprocess.CompletedProcess(cmd, 1, "", "Nothing was changed: slot A has no recovery.")
        self.start(self.app, self.page, self.button, run=fake_run, other=other, target="recovery",
                   command=["pkexec", "/usr/libexec/ryu-start-recovery"],
                   thread=lambda target: types.SimpleNamespace(start=target))
        self.assertEqual(seen, {"cmd": ["pkexec", "/usr/libexec/ryu-start-recovery"], "other": False})
        self.assertIn("slot A has no recovery", self.page.description)
        self.assertTrue(self.button.sensitive and other.sensitive)

    def test_app_stays_alive_until_pkexec_returns(self):
        seen = self.run_switch((0, "", ""))
        self.assertEqual(seen["cmd"], ["pkexec", "/usr/libexec/froggerpro-switch-android"])
        self.assertEqual(seen["held_while_running"], 1)
        self.assertFalse(seen["button_while_running"])
        self.assertEqual(self.app.held, 0)
        self.assertIn("Restarting", self.page.description)

    def test_refused_authorization_is_shown_and_retry_allowed(self):
        self.run_switch((126, "", "Error executing command as another user: Not authorized"))
        self.assertIn("Not authorized", self.page.description)
        self.assertTrue(self.button.sensitive)
        self.assertEqual(self.app.held, 0)

    def test_missing_pkexec_is_shown(self):
        self.run_switch(FileNotFoundError("No such file or directory: 'pkexec'"))
        self.assertIn("pkexec", self.page.description)
        self.assertTrue(self.button.sensitive)
        self.assertEqual(self.app.held, 0)


class MobileTests(unittest.TestCase):
    def test_categories(self):
        layout = runpy.run_path(str(MOBILE / "ryu-layout"))
        count = sum(len(names.split()) for names in layout["GROUPS"].values())
        self.assertEqual(len(layout["INDEX"]), count)
        classify = layout["classify"]
        self.assertEqual(classify("org.gnome.Nautilus.desktop", ["System"]), "Files")
        self.assertEqual(classify("new.desktop", ["AudioVideo"]), "Media")
        self.assertEqual(classify("unknown.desktop", []), "Other")

    def test_kali_sections_split_into_folders(self):
        """The full toolset's ~560 launchers used to land in one Kali folder."""
        layout = runpy.run_path(str(MOBILE / "ryu-layout"))
        classify = layout["classify"]
        self.assertLessEqual(set(layout["KALI"]), set(layout["GROUPS"]))
        sections = [name for names in layout["KALI"].values() for name in names.split()]
        self.assertEqual(len(sections), len(set(sections)))
        for app, categories, folder in (
                ("kali-nmap", ["kali-network-information"], "Recon"),
                ("kali-aircrack-ng", ["kali-wifi-credential-access"], "Wireless"),
                ("kali-hashcat", ["kali-password-cracking"], "Passwords"),
                ("dk.gqrx.gqrx", ["kali-radio-frequency"], "Wireless"),
                ("kali-ghidra", ["kali-reverse-engineering"], "Reversing"),
                ("kali-dvwa-start", ["kali-laboratories"], "Servers"),
                ("kali-dvwa-stop", ["kali-system-services"], "Servers"),
                ("kali-www", ["kali-kali-offsec-links"], "Recon"),
                ("kali-new", ["kali-not-known-yet"], "Kali")):
            self.assertEqual(classify(app + ".desktop", categories), folder, app)

    def test_incremental_sort(self):
        class Settings(dict):
            def get_strv(self, key):
                return list(self.get(key, []))
        config = {"ryukaeru-daily": Settings(apps=["gone.desktop"]),
                  "custom": Settings(apps=["moved.desktop"])}
        parent = Settings({"folder-children": list(config)})
        groups = {"Daily": ["moved.desktop", "loose.desktop"],
                  "Media": ["new.desktop"]}
        previous = {"gone.desktop", "moved.desktop", "loose.desktop"}
        update = runpy.run_path(str(MOBILE / "ryu-layout"))["update_folders"]
        update(groups, parent.get_strv("folder-children"),
               lambda key: config.setdefault(key, Settings()), parent, previous,
               lambda obj, key, value: obj.update({key: value}))
        self.assertEqual(parent["folder-children"], ["custom", "ryukaeru-media"])
        self.assertEqual(config["custom"]["apps"], ["moved.desktop"])
        self.assertEqual(config["ryukaeru-media"]["apps"], ["new.desktop"])
        self.assertEqual(config["ryukaeru-daily"]["apps"], [])

    def test_mobile_stage(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(["sh", MOBILE / "install.sh", tmp], check=True)
            root = Path(tmp)
            service = (root / "usr/lib/systemd/user/ryu-layout.service").read_text()
            self.assertIn("ExecStart=/usr/bin/ryu-layout watch", service)
            desktop = (root / "etc/xdg/autostart/ryukaeru-folders.desktop").read_text()
            self.assertIn("start ryu-layout.service", desktop)
            icons = list((root / "usr/share/ryukaeru/icons").glob("*.svg"))
            self.assertEqual(len({p.read_bytes() for p in icons}), 4)
            for path in icons:
                svg_text = path.read_text()
                self.assertTrue(ET.parse(path).getroot().tag.endswith("svg"))
                self.assertNotIn("<filter", svg_text.lower())
            for command in ("ryu-layout", "ryu-app-store", "ryu-android-confirm"):
                self.assertTrue((root / "usr/bin" / command).stat().st_mode & 0o111)
            repo = (root / "etc/flatpak/remotes.d/flathub.flatpakrepo").read_text()
            self.assertIn("Url=https://dl.flathub.org/repo/", repo)
            self.assertIn("GPGKey=", repo)
            wall = root / "usr/share/backgrounds/ryukaeru/mobile.jpg"
            self.assertTrue(wall.is_file())
            self.assertGreater(wall.stat().st_size, 0)
            css = (root / "usr/share/ryukaeru/ryukaeru-gtk4.css").read_text()
            for token in (
                "#08080B", "#0D0D11", "#14141A", "#1C1C24", "#2A2B36",
                "#16B870", "#2CE896", "#0F3524", "#F0524F", "#FF7A70",
                "#F0F3F1", "#A0A9A6", "#6E7774", "Barlow",
            ):
                self.assertIn(token, css)

    def test_layout_consolidation_order_and_restore(self):
        layout = runpy.run_path(str(MOBILE / "ryu-layout"))
        self.assertLessEqual(len(layout["GROUPS"]), 15)
        hidden = {
            line.strip() for line in (MOBILE.parent / "tools/hidden-desktops").read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        self.assertEqual(set(layout["INDEX"]).intersection(hidden), set())
        # Canonical GROUPS order + categories/excluded-apps cleared on new folders.
        class Settings(dict):
            def get_strv(self, key):
                return list(self.get(key, []))
        config = {"custom": Settings(apps=["x.desktop"]),
                  "ryukaeru-kali": Settings(apps=["kali-tweaks.desktop"])}
        parent = Settings({"folder-children": ["custom", "ryukaeru-kali"]})
        layout["update_folders"](
            {"Daily": ["org.gnome.Calls.desktop"], "Kali": ["kali-tweaks.desktop"]},
            parent.get_strv("folder-children"),
            lambda key: config.setdefault(key, Settings()),
            parent,
            {"kali-tweaks.desktop"},
            lambda obj, key, value: obj.update({key: value}),
        )
        self.assertEqual(parent["folder-children"], ["custom", "ryukaeru-daily", "ryukaeru-kali"])
        self.assertEqual(config["ryukaeru-daily"]["categories"], [])
        self.assertEqual(config["ryukaeru-daily"]["excluded-apps"], [])
        # restore_controls resets cleanly when before-folders.json is missing.
        reset_keys = []
        obj = types.SimpleNamespace(reset=reset_keys.append)
        with tempfile.TemporaryDirectory() as tmp:
            layout["restore_controls"]([(obj, "folder-children"), (obj, "scale-to-fit")],
                                       Path(tmp) / "missing.json", lambda *_: None)
        self.assertEqual(reset_keys, ["folder-children", "scale-to-fit"])

    def test_android_confirm_ux_and_closed_guard(self):
        mod = load_android_confirm()
        app, page, confirm, cancel = FakeApp(), FakeWidget(), FakeWidget(), FakeWidget()
        spinner = types.SimpleNamespace(
            visible=False, started=False,
            set_visible=lambda v: setattr(spinner, "visible", v),
            start=lambda: setattr(spinner, "started", True),
            stop=lambda: setattr(spinner, "started", False),
        )
        closed = [False]
        def fake_run(cmd, **kwargs):
            self.assertFalse(cancel.sensitive)
            self.assertTrue(spinner.started and spinner.visible)
            closed[0] = True
            return subprocess.CompletedProcess(cmd, 1, "", "cancelled")
        mod["start_switch"](app, page, confirm, cancel=cancel, spinner=spinner,
                            is_closed=lambda: closed[0], run=fake_run,
                            thread=lambda target: types.SimpleNamespace(start=target))
        # Window closed before finish(): app.release() still runs, widgets untouched.
        self.assertEqual(app.held, 0)
        self.assertFalse(confirm.sensitive)
        src = (MOBILE / "ryu-android-confirm").read_text()
        self.assertIn("app.get_active_window()", src)
        self.assertIn("kaeru-android.svg", src)
        self.assertIn("FORCE_DARK", src)
        self.assertIn("ryukaeru-gtk4.css", src)
        self.assertIn("Invalid package name.", (MOBILE / "ryu-app-store").read_text())
        self.assertIn("42 GB free needed", (MOBILE.parent / "tools/kali-full-tools").read_text())


class AndroidQuickSetting(unittest.TestCase):
    """The button runs inside Phosh, so what it asks of Phosh is checked here."""
    HERE = Path(__file__).parent / "quick-setting"

    def test_builds_for_the_phone(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp, "x.so")
            subprocess.run([self.HERE / "make.sh", out], check=True)
            data = out.read_bytes()
            self.assertEqual(data[:5] + data[18:20], b"\x7fELF\x02\xb7\x00")       # 64-bit Arm
            # GLib finds the module by this name, made from its file name.
            self.assertIn(b"g_io_phosh_plugin_ryu_android_query\0", data)

    def test_turned_on_and_removed_for_solo(self):
        plugin = (self.HERE / "ryu-android.plugin").read_text()
        self.assertIn("quick-settings=['ryu-android']", (Path(__file__).parent / "brand.py").read_text())
        self.assertIn('#define NAME "ryu-android"', (self.HERE / "ryu-android.c").read_text())
        path = next(line for line in plugin.splitlines() if line.startswith("Plugin=")).removeprefix("Plugin=")
        solo = (Path(__file__).parents[1] / "solo/build-solo.py").read_text()
        self.assertIn(f'"{path}"', solo)
        self.assertIn('/phosh/plugins/ryu-android.plugin"', solo)
