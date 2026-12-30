"""The early boot ramdisk. Needs the pinned packages (SLOTB_CRYPT_APKS) and the kernel files (RYU_ROOT)."""
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ramdisk  # noqa: E402

HOME = Path("/home/reaps/ryu")
APKS = Path(os.environ.get("SLOTB_CRYPT_APKS", HOME / "slotb-crypt-apks"))
HW = next(iter(sorted((Path(os.environ.get("RYU_ROOT", HOME / "ryu-root")) / "kernels").glob("*ns-ryu*/hw"))), Path("/none"))
FILE = stat.S_IFREG | 0o644


class Format(unittest.TestCase):
    def test_archive_round_trips(self):
        tree = {"a/b": (FILE, b"12345"), "l": (stat.S_IFLNK | 0o777, "a/b")}
        back = ramdisk.read_cpio(ramdisk.cpio(tree))
        self.assertEqual(back, {"a": (stat.S_IFDIR | 0o755, b""), "a/b": (FILE, b"12345"), "l": (stat.S_IFLNK | 0o777, b"a/b")})
        listed = subprocess.run(["cpio", "-it", "--quiet"], input=ramdisk.cpio(tree), capture_output=True, check=True)
        self.assertEqual(listed.stdout.decode().split(), ["a", "a/b", "l"])

    def test_a_file_behind_the_lib_link_is_refused(self):
        # A real /lib next to the link is what made the old kernel panic on a missing loader.
        with self.assertRaises(SystemExit):
            ramdisk.cpio({"lib": (stat.S_IFLNK | 0o777, "usr/lib"), "lib/x": (FILE, b"")})

    def test_noncanonical_and_truncated_archives_are_refused(self):
        archive = ramdisk.cpio({"one": (FILE, b"abc")})
        for raw in (archive.replace(b"one\0", b"./x\0"), archive[:-1]):
            with self.assertRaises(SystemExit):
                ramdisk.read_cpio(raw)

    def test_merged_paths(self):
        for old, new in (("lib/a", "usr/lib/a"), ("./sbin/a", "usr/bin/a"), ("usr/sbin/a", "usr/bin/a"), ("usr/lib/a", "usr/lib/a")):
            self.assertEqual(ramdisk.merged(old), new)

    def test_check_origin_rejects_traversal_signature_name(self):
        import gzip
        import hashlib
        import io
        import tarfile

        def gz(data):
            buf = io.BytesIO()
            with gzip.GzipFile(fileobj=buf, mode="wb") as f:
                f.write(data)
            return buf.getvalue()

        sig_buf = io.BytesIO()
        with tarfile.open(fileobj=sig_buf, mode="w") as tf:
            for member_name in (".SIGN.RSA.../../evil", ".SIGN.BAD", ".SIGN.RSA."):
                info = tarfile.TarInfo(member_name)
                info.size = 4
                tf.addfile(info, io.BytesIO(b"sig!"))
        ctrl_buf = io.BytesIO()
        with tarfile.open(fileobj=ctrl_buf, mode="w") as tf:
            body = b"datahash = " + hashlib.sha256(gz(b"")).hexdigest().encode() + b"\n"
            info = tarfile.TarInfo(".PKGINFO")
            info.size = len(body)
            tf.addfile(info, io.BytesIO(body))
        apk = gz(sig_buf.getvalue()) + gz(ctrl_buf.getvalue()) + gz(b"")
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            pkg = next(iter(ramdisk.pins()))
            (t / pkg).write_bytes(apk)
            (t / "keys").mkdir()
            (t / "evil").write_bytes(b"not-a-key")
            old_pins = ramdisk.pins
            ramdisk.pins = lambda: {pkg: hashlib.sha256(apk).hexdigest()}
            try:
                with self.assertRaisesRegex(SystemExit, "no trusted signature"):
                    ramdisk.check_origin(t, t / "keys", [])
            finally:
                ramdisk.pins = old_pins


@unittest.skipUnless(APKS.is_dir(), "no pinned packages here")
class Packages(unittest.TestCase):
    def test_a_changed_package_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            for f in APKS.iterdir():
                shutil.copy(f, tmp)
            victim = Path(tmp) / next(n for n in ramdisk.pins() if n.startswith("unl0kr"))
            victim.write_bytes(victim.read_bytes()[:-1] + b"x")
            with self.assertRaisesRegex(SystemExit, "unl0kr.*not the pinned file"):
                ramdisk.package_files(Path(tmp))

    def test_every_command_the_scripts_use_is_there(self):
        tree = ramdisk.programs(APKS)
        text = "\n".join((HERE / n).read_text() for n in ("early", "lib.sh"))
        text = re.sub(r"^\s*#.*$", "", text, flags=re.M)
        self.assertNotIn("usr/bin/sh", tree)
        for name in ramdisk.APPLETS + list(ramdisk.PROGRAMS):
            if name not in ("ash", "busybox", "dmsetup"):       # dmsetup is for the udev rules
                self.assertRegex(text, rf"\b{re.escape(name)}\b", f"{name} is not used")


@unittest.skipUnless(HW.is_dir(), "no kernel files here")
class Modules(unittest.TestCase):
    def test_real_module_dependencies_and_files(self):
        modules, order = ramdisk.module_paths(HW)
        self.assertGreater(len(order), 0)
        self.assertEqual(len(order), len(set(Path(n).name for n in order)))
        deps = dict(line.split(":", 1) for line in (modules / "modules.dep").read_text().splitlines())
        seen = set()
        for path in order:
            self.assertGreater((modules / path).stat().st_size, 0)
            self.assertTrue(set(deps[path].split()) <= seen, path)
            seen.add(path)


@unittest.skipUnless(APKS.is_dir() and HW.is_dir(), "no pinned packages or kernel files here")
class Build(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.vendor, cls.init = Path(cls.dir.name) / "vendor", Path(cls.dir.name) / "init"
        v, i = ramdisk.build(APKS, HW)
        cls.vendor.write_bytes(v)
        cls.init.write_bytes(i)
        cls.tree = ramdisk.read_cpio(subprocess.run(["lz4", "-dc", cls.vendor], capture_output=True, check=True).stdout)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def rebuilt(self, change):
        tree = dict(self.tree)
        change(tree)
        out = Path(self.dir.name) / "changed"
        out.write_bytes(ramdisk.lz4(ramdisk.cpio(tree)))
        return out

    def test_a_good_build_passes(self):
        ramdisk.check(self.vendor, self.init)

    def test_android_recovery_can_load_the_drivers(self):
        """Recovery started from slot b reads /lib/modules (the link) with Android's own loader."""
        base = "usr/lib/modules/"
        listed = [Path(n).name for n in self.tree["ryu/modules"][1].decode().split()]
        load = self.tree[base + "modules.load.recovery"][1].decode().split()
        # Touch is loaded later by recovery itself; everything else in the order that Linux uses.
        self.assertEqual(load, [n for n in listed if n not in ("qts.ko", "focaltech_fts.ko")])
        deps = dict(line.split(":", 1) for line in self.tree[base + "modules.dep"][1].decode().splitlines())
        self.assertEqual(set(deps), {f"/lib/modules/{n}" for n in listed})
        for name, rest in deps.items():
            for d in rest.split():
                self.assertIn(d, deps, name)
                self.assertLess(listed.index(Path(d).name), listed.index(Path(name).name))
        for touch in ("qts.ko", "focaltech_fts.ko"):    # recovery uses insmod, which loads nothing else
            self.assertTrue({Path(d).name for d in deps[f"/lib/modules/{touch}"].split()} <= set(load), touch)

    def test_recovery_lists_must_match_but_older_images_pass(self):
        lists = ("usr/lib/modules/modules.load.recovery", "usr/lib/modules/modules.dep")
        ramdisk.check(self.rebuilt(lambda t: [t.pop(n) for n in lists]), self.init)
        with self.assertRaisesRegex(SystemExit, "recovery driver lists"):
            ramdisk.check(self.rebuilt(lambda t: t.update({lists[0]: (FILE, b"gone.ko\n")})), self.init)

    def test_sizes_leave_room(self):
        self.assertLess(self.vendor.stat().st_size, 60 * 2**20)
        self.assertLess(self.init.stat().st_size, 65536)

    def test_modules_come_after_what_they_need(self):
        modules, order = ramdisk.module_paths(HW)
        key = lambda n: Path(n).name.replace("-", "_")     # noqa: E731
        at = {key(p): n for n, p in enumerate(order)}
        for line in (modules / "modules.dep").read_text().splitlines():
            path, _, rest = line.partition(":")
            if key(path) in at:
                for d in rest.split():
                    self.assertLess(at[key(d)], at[key(path)], f"{path} before {d}")

    def test_the_list_is_complete_and_in_order(self):
        # Every module that gets loaded is written down, and nothing had to be moved.
        key = lambda n: Path(n).name.removesuffix(".ko").replace("-", "_")     # noqa: E731
        written = [key(n) for line in (HERE / "modules.list").read_text().splitlines()
                   if not line.startswith("#") for n in line.split()]
        self.assertEqual([key(p) for p in ramdisk.module_paths(HW)[1]], written)

    def test_bad_ramdisks_are_refused(self):
        cases = {
            "telnetd": lambda t: t.update({"usr/bin/telnetd": (FILE, b"")}),
            "no usr/bin/cryptsetup": lambda t: t.pop("usr/bin/cryptsetup"),
            "module list": lambda t: t.pop("usr/lib/modules/msm_drm.ko"),
            "differs from the source": lambda t: t.update({"ryu/early": (t["ryu/early"][0], b"#!/bin/ash\nash\n")}),
            "/lib must link": lambda t: t.update({"lib": (stat.S_IFDIR | 0o755, b"")}),
            "must not have an /init": lambda t: t.update({"init": (FILE, b"")}),
        }
        for message, change in cases.items():
            with self.subTest(message), self.assertRaisesRegex(SystemExit, message):
                ramdisk.check(self.rebuilt(change), self.init)
        with self.assertRaisesRegex(SystemExit, "only slotb-crypt/init"):
            ramdisk.check(self.vendor, self.vendor)


if __name__ == "__main__":
    unittest.main()
