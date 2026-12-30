# SPDX-License-Identifier: GPL-3.0-only
"""install.sh stages into a tree, and its per-user copy comes off cleanly."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

APPS = Path(__file__).resolve().parents[1]
IMAGE = APPS.parent


def tree(top):
    return {str(p.relative_to(top)) for p in Path(top).rglob("*") if p.is_file()}


class InstallTests(unittest.TestCase):
    def run_it(self, *args, **env):
        return subprocess.run(["sh", str(APPS / "install.sh"), *args], env={**os.environ, **env},
                              capture_output=True, text=True)

    def test_staging(self):
        with tempfile.TemporaryDirectory() as top:
            self.assertEqual(self.run_it(top).returncode, 0)
            files = tree(top)
            expected_apps = (
                "kaeru-files", "kaeru-assistant", "kaeru-camera", "kaeru-qr", "kaeru-privacy",
                "kaeru-pass", "kaeru-notes", "kaeru-net", "kaeru-drop",
                "kaeru-recon", "kaeru-dolphy", "kaeru-voice", "kaeru-sdr", "kaeru-glyph",
                "kaeru-osint", "kaeru-control",
            )
            for app in expected_apps:
                self.assertTrue(os.access(Path(top, "usr/bin", app), os.X_OK), app)
                app_id = app.replace("-", "")
                # A full path, because the image's icon theme cache is older than these files.
                icon = f"usr/share/ryukaeru/icons/org.froggerpro.{app_id}.svg"
                self.assertIn(icon, files)
                self.assertIn(f"Icon=/{icon}\n", Path(top, f"usr/share/applications/org.froggerpro.{app_id}.desktop").read_text())
                self.assertNotIn("<filter", Path(top, icon).read_text().lower(), app)
            self.assertTrue(os.access(Path(top, "usr/libexec/kaeru-vault"), os.X_OK))
            self.assertFalse([f for f in files if "test" in f or "__pycache__" in f or not f.startswith("usr/")])

    def test_plain_gets_the_camera_alone(self):
        with tempfile.TemporaryDirectory() as top:
            self.assertEqual(self.run_it("--camera", top).returncode, 0)
            files = tree(top)
            self.assertEqual({f for f in files if f.startswith("usr/bin/")}, {"usr/bin/kaeru-camera"})
            self.assertEqual({f for f in files if f.endswith(".desktop")}, {"usr/share/applications/org.froggerpro.kaerucamera.desktop"})
            # Everything the app imports at start is there.
            done = subprocess.run([sys.executable, "-B", "-c", "import kaeru_camera_core, kaeru_ui"], capture_output=True, text=True,
                                  cwd=top, env={**os.environ, "PYTHONPATH": f"{top}/usr/lib/ryukaeru"})
            self.assertEqual(done.returncode, 0, done.stderr)

    @unittest.skipIf(os.geteuid() == 0, "--user refuses root")
    def test_user_copy_comes_off(self):
        with tempfile.TemporaryDirectory() as home:
            self.assertEqual(self.run_it("--user", HOME=home).returncode, 0)
            launcher = Path(home, ".local/share/applications/org.froggerpro.kaerufiles.desktop").read_text()
            self.assertIn(f"Exec={home}/.local/bin/kaeru-files", launcher)
            self.assertTrue(Path(launcher.split("Icon=")[1].splitlines()[0]).is_file())
            self.assertEqual(self.run_it("--user", "--remove", HOME=home).returncode, 0)
            self.assertFalse([f for f in tree(home) if "kaeru" in f and "/mime/" not in f])

    def test_refuses_root_filesystem(self):
        self.assertNotEqual(self.run_it("/").returncode, 0)
        self.assertNotEqual(self.run_it().returncode, 0)

    def test_every_icon_exists(self):
        import re
        sys.path.insert(0, str(APPS / "lib"))
        from kaeru_icons import ICONS
        text = "".join(p.read_text() for p in [*(APPS / "bin").iterdir(), APPS / "lib/kaeru_ui.py"] if p.is_file())
        self.assertNotRegex(text, r'"[a-z-]+-symbolic"')
        self.assertFalse(set(re.findall(r'Icon\("([a-z0-9-]+)"', text)) - set(ICONS))
        self.assertFalse(set(re.findall(r'icon_button\("([a-z0-9-]+)"', text)) - set(ICONS))

    def test_image_hooks(self):
        self.assertIn(" apps\n", (IMAGE / "inputs.sh").read_text())
        hook = (IMAGE / "customize.sh").read_text()
        self.assertIn('sh "$WORK/apps/install.sh" "$r"', hook)
        self.assertIn('sh "$WORK/apps/install.sh" --camera "$r"', hook)
        # The camera table holds vendor settings: a public image must make its own on the phone.
        self.assertIn('(( PUBLIC )) || copy "$WORK/camera/cameras.json"', hook)
        self.assertTrue({"python3-cryptography", "llama.cpp-tools", "cryptsetup-bin", "pkexec",
                         "ffmpeg", "pulseaudio-utils", "qrencode", "python3-zxing-cpp", "python3-numpy"}
                        <= set((IMAGE / "packages").read_text().split()))


if __name__ == "__main__":
    unittest.main()
