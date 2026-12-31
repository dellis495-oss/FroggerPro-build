"""Offline tests only. No device or filesystem image creation required."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

FB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FB))
import dualboot_bundle as bundle


class Dualboot(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_separate_selection(self):
        alpine = self.root / "images/ryu-linux-test"
        old = self.root / "a/debian"
        new = self.root / "b/debian"
        partial = self.root / "c/debian.partial"
        nh = self.root / "d/nethunter"
        nh_partial = self.root / "e/nethunter.partial"
        for index, folder in enumerate((alpine, partial, old, new, nh_partial, nh)):
            folder.mkdir(parents=True)
            manifest = folder / "SHA256SUMS"
            manifest.touch()
            os.utime(manifest, (index, index))
            if folder == partial:
                with self.assertRaises(ValueError):
                    bundle.select("debian", self.root, self.root)
            if folder == nh_partial:
                with self.assertRaises(ValueError):
                    bundle.select("nethunter", self.root, self.root)
        self.assertEqual(bundle.select("debian", self.root, self.root), new)
        self.assertEqual(bundle.select("nethunter", self.root, self.root), nh)
        self.assertEqual(bundle.select("alpine", self.root, self.root), alpine)

    def test_corruption(self):
        manifest = self.root / "SHA256SUMS"
        lines = []
        for name in bundle.IMAGES:
            file = self.root / (name + ".img")
            file.write_bytes(b"fixture")
            lines.append(hashlib.sha256(b"fixture").hexdigest() + "  " + file.name)
        manifest.write_text("\n".join(lines))
        bundle.verify_hashes(self.root)
        (self.root / "ryu-linux-rootfs.img").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
            bundle.verify_hashes(self.root)
        manifest.write_text("\n".join(lines[1:]))
        with self.assertRaisesRegex(ValueError, "Missing checksums"):
            bundle.verify_hashes(self.root)

    def test_mismatch(self):
        with patch.object(bundle, "verify_hashes"), patch.object(bundle, "identify", return_value="alpine"), \
                patch.object(sys, "argv", ["bundle", "debian", ".", ".", "--directory", str(self.root)]):
            with self.assertRaisesRegex(ValueError, "Requested debian"):
                bundle.main()

    def test_arch_is_its_own_choice(self):
        for index, name in enumerate(("a/arch", "b/arch.partial", "c/nethunter")):
            folder = self.root / name
            folder.mkdir(parents=True)
            (folder / "SHA256SUMS").touch()
            os.utime(folder / "SHA256SUMS", (index, index))
        self.assertEqual(bundle.select("arch", self.root, self.root), self.root / "a/arch")
        self.assertEqual(bundle.select("nethunter", self.root, self.root), self.root / "c/nethunter")

    def test_identity_comes_from_os_release(self):
        kali = "ID=kali\nID_LIKE=debian"
        self.assertEqual(bundle.distro_of("", "", 'NAME="Ryu Arch"\nID=archarm\nID_LIKE=arch'), "arch")
        self.assertEqual(bundle.distro_of("kali-rolling", "", kali), "nethunter")
        self.assertEqual(bundle.distro_of("13.2", "", "ID=debian"), "debian")
        self.assertEqual(bundle.distro_of("", "3.21.3", "ID=postmarketos"), "alpine")
        # x86 Arch, or an Arch name over another system's files, is not our image.
        for args in (("", "", "ID=arch"), ("13.2", "", "ID=archarm"), ("", "", "")):
            with self.assertRaisesRegex(ValueError, "Could not verify"):
                bundle.distro_of(*args)
        self.assertNotEqual(bundle.distro_of("", "3.21.3", "ID=archarm"), "arch")

    def mock_ramdisks(self, fb, tools):
        unpack = tools / "unpack_bootimg"
        unpack.write_text("""#!/bin/sh
set -eu
mkdir -p "$4"
case "$2" in
    */vendor_boot.img) echo vendor > "$4/vendor_ramdisk00" ;;
    */init_boot.img) echo init > "$4/ramdisk" ;;
    *) exit 1 ;;
esac
""")
        unpack.chmod(0o755)
        checker = fb / "slotb-crypt/ramdisk.py"
        checker.parent.mkdir(exist_ok=True)
        checker.write_text("""import sys
from pathlib import Path
assert sys.argv[1] == '--check'
assert Path(sys.argv[2]).read_text().strip() == 'vendor'
assert Path(sys.argv[3]).read_text().strip() == 'init'
if Path(__file__).with_name('reject').exists():
    sys.exit('legacy boot refused')
""")

    def test_default_stops_before_devices(self):
        fb = self.root / "frogger-build"
        fb.mkdir()
        script = fb / "flash-dualboot-clean.sh"
        script.write_bytes((FB / script.name).read_bytes())
        # The flash script reads the sda14 size from the layout tool next to it.
        (fb / "ryu_linux_layout.py").write_bytes((FB / "ryu_linux_layout.py").read_bytes())
        # Point the mocked selection at our private fixture.
        (fb / "dualboot_bundle.py").write_text(f'import sys; print(sys.argv[1]); print({str(fb)!r})')
        tools = self.root / "out/host/linux-x86/bin"
        tools.mkdir(parents=True)
        out = self.root / "out/target/product/FroggerPro"
        out.mkdir(parents=True)
        for name in "system system_ext product vendor odm system_dlkm vendor_dlkm".split():
            (out / (name + ".img")).write_bytes(bytes(32))
        (fb / "ryu-linux-rootfs.img").write_bytes(bytes(32))
        def stub(path, text):
            path.write_text("#!/bin/sh\n" + text + "\n")
            path.chmod(0o755)
        stub(fb / "flash-lineage.sh", 'test "$1" = --check')
        stub(tools / "avbtool", 'echo "Rollback Index: 42"; for i in boot recovery vbmeta_system vbmeta_vendor dtbo init_boot pvmfw vendor_boot; do echo "Partition Name: $i"; done')
        for tool in ("adb", "fastboot", "lpmake"):
            stub(tools / tool, 'touch "$MARKER"; exit 1')
        self.mock_ramdisks(fb, tools)
        marker = self.root / "device-operation"
        env = dict(os.environ, PATH=f"{tools}:/usr/bin:/bin", MARKER=str(marker))
        for distro in ("--debian", "--nethunter", "--alpine"):
            result = subprocess.run(["bash", script, distro], env=env, capture_output=True, text=True, timeout=4)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("Preflight PASSED", result.stdout)
            self.assertIn("ryu_rootfs inside super", result.stdout)
            self.assertFalse(marker.exists())
        # Separate 55 GiB partition: Linux stays out of super and --check names every target.
        (fb / "ryu-linux-rootfs.img").unlink()
        (fb / "LAYOUT.txt").write_text("ryu_linux\n")
        (fb / "ryu_linux.simg").write_bytes(bytes(32))
        for size, code in ((45 * 2**30, 1), (55 * 2**30, 0)):
            with (fb / "ryu_linux.img").open("wb") as image:
                image.truncate(size)
            result = subprocess.run(["bash", script, "--nethunter", "--check", "--boot-linux"], env=env,
                                    capture_output=True, text=True, timeout=4)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertFalse(marker.exists())
        self.assertIn(f"Slot B: RyuKaeru NetHunter Pro (Kali Rolling / Phosh) from {fb}", result.stdout)
        self.assertIn("ryu_linux partition (59055800320 bytes, 55 GiB)", result.stdout)
        self.assertIn("super: Android slot A only", result.stdout)
        self.assertIn("Active slot afterwards: b (Linux)", result.stdout)
        self.assertNotIn("ryu_rootfs", result.stdout)

        (fb / "slotb-crypt/reject").touch()
        refused = subprocess.run(["bash", script, "--nethunter", "--check"], env=env,
                                 capture_output=True, text=True, timeout=4)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("legacy boot refused", refused.stderr)
        self.assertFalse(marker.exists())

    def flash_with_partition(self, size, answer, extra=()):
        """Run --flash against fake device tools; return (result, fastboot log)."""
        fb = self.root / "frogger-build"
        tools = self.root / "out/host/linux-x86/bin"
        out = self.root / "out/target/product/FroggerPro"
        for folder in (fb, tools, out):
            folder.mkdir(parents=True, exist_ok=True)
        for name in ("flash-dualboot-clean.sh", "ryu_linux_layout.py"):
            (fb / name).write_bytes((FB / name).read_bytes())
        (fb / "dualboot_bundle.py").write_text(f'import sys; print(sys.argv[1]); print({str(fb)!r})')
        for name in "system system_ext product vendor odm system_dlkm vendor_dlkm".split():
            (out / (name + ".img")).write_bytes(bytes(32))
        (fb / "LAYOUT.txt").write_text("ryu_linux\n")
        (fb / "ryu_linux.simg").write_bytes(bytes(32))
        with (fb / "ryu_linux.img").open("wb") as image:
            image.truncate(55 * 2**30)
        self.mock_ramdisks(fb, tools)
        log = self.root / "fastboot.log"
        log.write_text("")
        scripts = {
            fb / "flash-lineage.sh": "exit 0",
            tools / "adb": "exit 1",
            tools / "sleep": "exit 0",
            tools / "lpmake": 'echo "lpmake $*" >> "$LOG"',
            tools / "avbtool": 'echo "Rollback Index: 42"; for i in boot recovery vbmeta_system vbmeta_vendor '
                               'dtbo init_boot pvmfw vendor_boot; do echo "Partition Name: $i"; done',
            tools / "fastboot": 'if [ "$1" = devices ]; then echo "TEST fastboot"; exit; fi\n'
                                'shift 2\ncase "$*" in\n"getvar unlocked") echo "unlocked: yes" >&2 ;;\n'
                                '"getvar product") echo "product: FroggerPro" >&2 ;;\n'
                                f'"getvar partition-size:ryu_linux") echo "{size}" >&2 ;;\n'
                                '*) echo "$*" >> "$LOG" ;;\nesac',
        }
        for path, text in scripts.items():
            path.write_text("#!/bin/sh\n" + text + "\n")
            path.chmod(0o755)
        env = dict(os.environ, PATH=f"{tools}:/usr/bin:/bin", LOG=str(log))
        env.pop("ANDROID_SERIAL", None)
        result = subprocess.run(["bash", fb / "flash-dualboot-clean.sh", "--nethunter", "--flash", *extra], env=env,
                                input=answer, capture_output=True, text=True, timeout=10)
        return result, log.read_text()

    def test_flash_refuses_wrong_partition(self):
        for size in ("getvar:partition-size:ryu_linux FAILED (remote: 'Variable Not found')",
                     "partition-size:ryu_linux: 0xB40000000"):  # missing, then 45 GiB
            result, log = self.flash_with_partition(size, "y\n")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no 55 GiB ryu_linux partition", result.stderr)
            self.assertEqual(log, "")

    def test_flash_writes_separate_partition(self):
        size = "partition-size:ryu_linux: 0xDC0000000"
        result, log = self.flash_with_partition(size, "no\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log, "")
        result, log = self.flash_with_partition(size, "y\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("flash ryu_linux ", log)
        self.assertIn("flash super ", log)
        self.assertNotIn("ryu_rootfs", log)
        self.assertTrue(log.endswith("set_active a\n"))
        # Verify order: wipe -> physical partitions -> reboot bootloader -> erase super -> flash super -> ryu_linux
        res_w, log_w = self.flash_with_partition(size, "y\n", extra=("--wipe",))
        self.assertEqual(res_w.returncode, 0, res_w.stderr)
        steps = [
            log_w.index("-w\n"),
            log_w.index("erase metadata\n"),
            log_w.index("flash boot_a "),
            log_w.index("flash vendor_boot_b "),
            log_w.index("reboot bootloader\n"),
            log_w.index("erase super\n"),
            log_w.index("flash super "),
            log_w.index("flash ryu_linux "),
        ]
        self.assertEqual(steps, sorted(steps), log_w)

    def test_release_refuses_an_unreadable_linux_root(self):
        """An encrypted root is somebody's own disk, and identify() only accepts a plain ext4 one."""
        fb = self.root / "frogger-build"
        tools = self.root / "out/host/linux-x86/bin"
        ryu = self.root / "ryu"
        for folder in (fb, tools, ryu, self.root / "out/target/product/FroggerPro"):
            folder.mkdir(parents=True)
        script = fb / "package-dualboot-release.sh"
        script.write_bytes((FB / script.name).read_bytes())
        key = self.root / "key"
        key.write_text("not a key")
        for path, text in {
            fb / "flash-lineage.sh": "exit 0",
            tools / "lpmake": "exit 1",
            tools / "avbtool": 'case $1 in extract_public_key) echo key > "$5"; sha1sum "$5" | cut -c1-40 > "$SUM" ;;\n'
                               # One write: the script stops reading at the line it wants.
                               'info_image) printf "Rollback Index: 42\\nFlags: 0\\nPublic key (sha1): %s\\n" '
                               '"$(cat "$SUM")" ;; esac',
        }.items():
            path.write_text("#!/bin/sh\n" + text + "\n")
            path.chmod(0o755)
        for name in bundle.IMAGES:
            (ryu / f"{name}.img").write_bytes(bytes(32))
        (fb / "dualboot_bundle.py").write_text(
            "import sys\nassert sys.argv[-2] == '--directory' and sys.argv[1] == 'auto'\n"
            "sys.exit('Slot B preflight failed: Invalid root filesystem')")
        env = dict(os.environ, AVB_KEY=str(key), SUM=str(self.root / "sum"), TMPDIR=str(self.root))
        command = ["bash", script, "--check", "--version", "1", "--ryu-dir", ryu]
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not a public image", result.stderr)  # it can hold a login hash
        result = subprocess.run([*command, "--private"], env=env, capture_output=True, text=True, timeout=10)
        self.assertIn("Invalid root filesystem", result.stderr)
        (ryu / "PUBLIC.txt").write_text("public\n")
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid root filesystem", result.stderr)
        self.assertIn("LOCK-GATE FAIL: ", result.stderr)

    def test_release_installer_refuses_another_phone(self):
        text = (FB / "package-dualboot-release.sh").read_text()
        installer = self.root / "install-dualboot.sh"
        installer.write_text(text.split("<<'INSTALLER'\n")[1].split("\nINSTALLER\n")[0] + "\n")
        (self.root / "SHA256SUMS").write_text(
            hashlib.sha256(installer.read_bytes()).hexdigest() + "  install-dualboot.sh\n")
        tools = self.root / "bin"
        tools.mkdir()
        fake = tools / "fastboot"
        fake.write_text("""#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
    devices) printf "$DEVICES" ;;
    "getvar product") echo "product: $PRODUCT" >&2 ;;
    "getvar unlocked") echo "unlocked: yes" >&2 ;;
esac
""")
        fake.chmod(0o755)
        one = "A fastboot\\n"
        for devices, product, error in ((one, "Pacman", "not a Nothing Phone"), (one, "", "not a Nothing Phone"),
                                        ("", "froggerpro", "exactly one"), (one + "B fastboot\\n", "froggerpro", "exactly one"),
                                        (one, "FroggerPro", "")):
            for mode, word in (("--flash", "DUALBOOT"), ("--lock", "LOCK")):
                with self.subTest(devices=devices, product=product, mode=mode):
                    log = self.root / "log"
                    log.unlink(missing_ok=True)
                    env = dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}", LOG=str(log),
                               DEVICES=devices, PRODUCT=product)
                    result = subprocess.run(["bash", installer, mode], env=env, input="no\n" if not error else word + "\n",
                                            capture_output=True, text=True, timeout=10)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(error or "Aborted", result.stderr if error else result.stdout)
                    calls = log.read_text().splitlines()
                    self.assertFalse([c for c in calls if c != "devices" and not c.startswith("getvar")], calls)

    def test_argument_guards(self):
        # No actual Android tree or device tools in this fixture.
        fb = self.root / "frogger-build"
        fb.mkdir()
        script = fb / "flash-dualboot-clean.sh"
        script.write_bytes((FB / script.name).read_bytes())
        # The flash script reads the sda14 size from the layout tool next to it.
        (fb / "ryu_linux_layout.py").write_bytes((FB / "ryu_linux_layout.py").read_bytes())
        for args in ([], ["--wipe"], ["--debian", "--wipe"], ["--debian", "--alpine"],
                     ["--debian", "--nethunter"], ["--nethunter", "--alpine"],
                     ["--check", "--flash", "--alpine"], ["--ryu-dir"],
                     ["--debian", "--boot-linux", "--with-chroots"],
                     ["--nethunter", "--boot-linux", "--with-chroots"]):
            result = subprocess.run(["bash", script, *args], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("PREFLIGHT FAIL", result.stderr)


if __name__ == "__main__":
    unittest.main()
