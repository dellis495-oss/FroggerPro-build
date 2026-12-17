from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

MOBILE = Path(__file__).resolve().parent / "mobile"


class MobileTests(unittest.TestCase):
    def test_categories(self):
        layout = runpy.run_path(str(MOBILE / "ryu-layout"))
        count = sum(len(names.split()) for names in layout["GROUPS"].values())
        self.assertEqual(len(layout["INDEX"]), count)
        classify = layout["classify"]
        self.assertEqual(classify("org.gnome.Nautilus.desktop", ["System"]), "Files")
        self.assertEqual(classify("new.desktop", ["AudioVideo"]), "Media")
        self.assertEqual(classify("unknown.desktop", []), "Other")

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
                self.assertTrue(ET.parse(path).getroot().tag.endswith("svg"))
            for command in ("ryu-layout", "ryu-app-store", "ryu-android-confirm"):
                self.assertTrue((root / "usr/bin" / command).stat().st_mode & 0o111)
            repo = (root / "etc/flatpak/remotes.d/flathub.flatpakrepo").read_text()
            self.assertIn("Url=https://dl.flathub.org/repo/", repo)
            self.assertIn("GPGKey=", repo)
