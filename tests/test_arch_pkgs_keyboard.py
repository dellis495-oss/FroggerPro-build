# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline tests for the Ryu Arch kaeru-keyboard PKGBUILD."""
import json
import re
import subprocess
import unittest
from pathlib import Path

FB = Path(__file__).resolve().parents[1]
PKGBUILD = FB / "arch-ryu/pkgs/kaeru-keyboard/PKGBUILD"
KAERU_KBD_DIR = Path("/home/reaper/Frogger/kaeru-keyboard")
MESON_BUILD = KAERU_KBD_DIR / "meson.build"


def load_pkgbuild_vars(pkgbuild: Path) -> dict:
    script = r'''
set -euo pipefail
source "$1"
python3 - "$pkgname" "$pkgver" "$pkgrel" "$pkgdesc" \
    -- "${arch[@]}" \
    -- "${license[@]}" \
    -- "${depends[@]}" \
    -- "${makedepends[@]}" \
    -- "${source[@]+"${source[@]}"}" \
    -- "${sha256sums[@]+"${sha256sums[@]}"}" <<'PY'
import json, sys
args = sys.argv[1:]
meta = args[:4]
groups, cur = [], []
for item in args[5:]:
    if item == "--":
        groups.append(cur)
        cur = []
    else:
        cur.append(item)
groups.append(cur)
print(json.dumps({
    "pkgname": meta[0],
    "pkgver": meta[1],
    "pkgrel": meta[2],
    "pkgdesc": meta[3],
    "arch": groups[0],
    "license": groups[1],
    "depends": groups[2],
    "makedepends": groups[3],
    "source": groups[4],
    "sha256sums": groups[5],
}))
PY
'''
    res = subprocess.run(["bash", "-c", script, "_", str(pkgbuild)], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


class ArchKeyboardPkgTests(unittest.TestCase):
    def test_pkgbuild_shell_syntax(self):
        self.assertTrue(PKGBUILD.is_file(), f"missing {PKGBUILD}")
        subprocess.run(["bash", "-n", str(PKGBUILD)], check=True)

    def test_pkgbuild_metadata_and_deps(self):
        text = PKGBUILD.read_text()
        data = load_pkgbuild_vars(PKGBUILD)
        self.assertEqual(data["pkgname"], "kaeru-keyboard")
        self.assertEqual(data["pkgver"], "0.1.0")
        self.assertEqual(data["pkgrel"], "1")
        self.assertEqual(data["arch"], ["aarch64"])
        self.assertEqual(data["license"], ["GPL-3.0-only"])
        self.assertIn("arch=('aarch64')", text)
        self.assertIn("pkgdesc='KaeruKeyboard on-screen keyboard with terminal row for Ryu Arch'", text)

        for dep in ("glib2", "gtk3", "gtk-layer-shell", "libxkbcommon", "wayland"):
            self.assertIn(dep, data["depends"])
        for mdep in ("meson", "ninja", "pkgconf", "wayland-protocols", "glib2-devel"):
            self.assertIn(mdep, data["makedepends"])

        # AUR-only libfeedback must not be a hard dependency.
        for dep in data["depends"] + data["makedepends"]:
            self.assertNotIn("libfeedback", dep)

        self.assertEqual(len(data["source"]), len(data["sha256sums"]))

    def test_pkgbuild_meson_build_and_install_checks(self):
        text = PKGBUILD.read_text()
        self.assertIn('meson setup build "$startdir/kaeru-keyboard-src"', text)
        self.assertIn("--prefix=/usr", text)
        self.assertIn("--buildtype=release", text)
        self.assertIn("ninja -C build", text)
        self.assertIn('DESTDIR="$pkgdir" ninja -C build install', text)

        for path in (
            "/usr/bin/kaeru-keyboard",
            "/usr/bin/kaeru-keyboard-session",
            "/usr/share/kaeru-keyboard/words.tsv",
            "/usr/share/applications/org.froggerpro.kaerukeyboard-kwin.desktop",
        ):
            self.assertIn(f'"$pkgdir{path}"', text)

    def test_consistency_with_upstream_meson_build(self):
        self.assertTrue(MESON_BUILD.is_file(), f"missing {MESON_BUILD}")
        meson_text = MESON_BUILD.read_text()
        data = load_pkgbuild_vars(PKGBUILD)

        project_match = re.search(
            r"project\(\s*'([^']+)'\s*,\s*'c'\s*,\s*version:\s*'([^']+)'\s*,\s*license:\s*'([^']+)'",
            meson_text,
        )
        self.assertIsNotNone(project_match, "could not parse project() in meson.build")
        self.assertEqual(project_match.group(1), data["pkgname"])
        self.assertEqual(project_match.group(2), data["pkgver"])
        self.assertEqual(project_match.group(3), data["license"][0])

        self.assertIn("executable('kaeru-keyboard'", meson_text)
        self.assertIn("output: 'kaeru-keyboard-session'", meson_text)
        self.assertIn("'data/words.tsv'", meson_text)
        self.assertTrue((KAERU_KBD_DIR / "data/words.tsv").is_file())


if __name__ == "__main__":
    unittest.main()
