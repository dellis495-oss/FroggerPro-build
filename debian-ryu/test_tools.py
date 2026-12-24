import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

tools = runpy.run_path(str(Path(__file__).with_name("ryukaeru-tools.py")))


class Tools(unittest.TestCase):
    def test_staging(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools["install"](root)
            desktop = next((root / "usr/share/applications").glob("*.desktop"))
            self.assertIn("Exec=/usr/bin/ryukaeru-tools", desktop.read_text())
            self.assertTrue(os.access(root / "usr/bin/ryukaeru-tools", os.X_OK))
            if shutil.which("desktop-file-validate"):
                subprocess.run(["desktop-file-validate", desktop], check=True)

    def test_optional_apps(self):
        def lookup(key):
            if key == "missing.desktop":
                raise TypeError("constructor returned NULL")
            return key if key == "files.desktop" else None
        shortcuts = [("Calls", "missing"), ("Web", "absent"), ("Files", "files")]
        self.assertEqual(list(tools["installed_shortcuts"](shortcuts, lookup)),
                         [("Files", "files.desktop")])

    def test_missing_command(self):
        with patch.object(subprocess, "run", side_effect=FileNotFoundError("Missing")):
            for name in tools["PANELS"]:
                self.assertIn("Missing", tools["report"](name))

    def test_ui_polish_helpers(self):
        with tempfile.TemporaryDirectory() as tmp:
            present = Path(tmp) / "user"
            present.write_text("")
            self.assertEqual(tools["app_store_subtitle"](present), "Software and Flathub")
            self.assertEqual(tools["app_store_subtitle"](Path(tmp) / "absent"), "Install apps from Kali")
        ok = subprocess.CompletedProcess(["ryu-layout", "apply"], 0, "12 apps in 4 folders\n", "")
        self.assertEqual(tools["layout_result_message"](ok), "12 apps in 4 folders")
        fail = subprocess.CompletedProcess(["ryu-layout", "restore"], 1, "", "line1\ndetails here\n")
        self.assertEqual(tools["layout_result_message"](fail), "details here")
        empty_fail = subprocess.CompletedProcess(["ryu-layout", "restore"], 1, "", "")
        self.assertEqual(tools["layout_result_message"](empty_fail), "Could not update the grid")
        src = Path(__file__).with_name("ryukaeru-tools.py").read_text()
        self.assertIn("Report copied", src)
        self.assertIn("ryukaeru-gtk4.css", src)
        self.assertIn("FORCE_DARK", src)
