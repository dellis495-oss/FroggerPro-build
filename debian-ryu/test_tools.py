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
