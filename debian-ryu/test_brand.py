"""Exercise just branding in a disposable fixture, without creating an image."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

_brand_spec = importlib.util.spec_from_file_location("debian_ryu_brand", Path(__file__).with_name("brand.py"))
brand = importlib.util.module_from_spec(_brand_spec)
_brand_spec.loader.exec_module(brand)

TOP = Path(os.environ.get("ANDROID_ROOT", Path(__file__).resolve().parents[2]))
LINUX = Path(os.environ.get("RYU_ROOT", TOP.parents[1] / "ryu-linux"))
BASE = LINUX / "ryu-linux-base"
DEVICE = LINUX / "pmaports/device/downstream/device-nothing-froggerpro"


class Branding(unittest.TestCase):
    def test_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("etc", "usr/lib", "usr/bin", "usr/share/applications", "usr/share/glib-2.0/schemas"):
                (root / folder).mkdir(parents=True)
            (root / "etc/debian_version").write_text("13.0")
            original = 'PRETTY_NAME="Debian"\nID=debian\nVERSION_ID="13"\n'
            vendor = root / "usr/lib/os-release"
            vendor.write_text(original)
            (root / "etc/os-release").symlink_to("../usr/lib/os-release")
            for source, name in (("apps/ryu-control.py","ryu-control"), ("apps/kaeru-osint-linux.py","kaeru-osint"),
                                 ("bin/ryu-pair","ryu-pair")):
                shutil.copyfile(BASE / source, root / "usr/bin" / name)
            desktop = root / "usr/share/applications"
            installer = (BASE / "install.sh").read_text()
            for key in brand.LAUNCHERS:
                filename = f"org.froggerpro.{key}.desktop"
                if key == "bootandroid":
                    shutil.copyfile(DEVICE / filename, desktop / filename)
                else:
                    data = installer.split(filename + '"', 1)[1].split("\n",1)[1].split("\nEOF",1)[0]
                    (desktop / filename).write_text(data + "\n")
            with patch.dict(os.environ, MMDEBSTRAP_HOOK="customize"):
                brand.install(root, TOP / "device/nothing/FroggerPro/branding")
            self.assertEqual(vendor.read_text(), original)
            identity = (root / "etc/os-release").read_text()
            self.assertIn("ID=debian", identity)
            self.assertIn("RyuKaeru Linux", identity)
            for dest in brand.ASSETS.values():
                self.assertGreater((root / dest).stat().st_size, 0)
            info = (root / "etc/machine-info").read_text()
            self.assertIn('HARDWARE_MODEL="Phone (4a) Pro"\n', info)
            schema = (root / "usr/share/glib-2.0/schemas/99_ryukaeru.gschema.override").read_text()
            self.assertIn("show-battery-percentage=true", schema)
            self.assertIn("power-static=['']", schema)
            self.assertIn("power-button-action='nothing'", schema)
            self.assertIn("update-locale LANG=en_US.UTF-8", (Path(__file__).with_name("customize.sh")).read_text())
            for path in desktop.glob("*.desktop"):
                self.assertIn("Name=RyuKaeru", path.read_text())
                if shutil.which("desktop-file-validate"):
                    subprocess.run(["desktop-file-validate", path], check=True)
            for name in ("ryu-control","kaeru-osint","ryu-pair"):
                self.assertIn("RyuKaeru", (root / "usr/bin" / name).read_text())


if __name__ == "__main__":
    unittest.main()
