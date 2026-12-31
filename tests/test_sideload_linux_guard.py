"""Offline tests: sideload-ota.sh runs against a fake adb and a fake tree. No phone needed."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

FB = Path(__file__).resolve().parents[1]
LINUX = b"quiet splash pmos_boot_uuid=1234 pmos_root_uuid=5678 pmos_rootfsopts=defaults"
METADATA = """ota-type=AB
pre-device=FroggerPro
post-build=ryu/new
post-timestamp=200
"""
# State lives in files, so the fake phone moves device -> recovery -> sideload like a real one.
ADB = r"""#!/usr/bin/env bash
cd "$FAKE_PHONE" || exit 1
echo "$*" >> calls
state=$(cat state)
case "$1" in
    get-state) echo "$state" ;;
    get-serialno) echo FAKE ;;
    reboot) [ "${2:-}" = sideload-auto-reboot ] && echo sideload > state || echo device > state ;;
    sideload)  # Ryu Recovery refuses by itself and restarts Android either way
        echo device > state; other=$(cat other-slot)
        grep -aq pmos_root_uuid "boot$other" && exit 1
        [ "$(head -c 8 "boot$other")" = 'ANDROID!' ] && [ "$(stat -c %s "boot$other")" -ge 4096 ] || exit 1
        [ -n "$(cat active-slot)" ] || exit 1
        echo "$other" > active-slot; touch installed ;;
    shell)
        shift
        case "$*" in
            "cat /sys/class/power_supply/battery/capacity") cat battery 2>/dev/null || echo 80 ;;
            "df -k /data") echo "disk 5000000 1000 $(cat free 2>/dev/null || echo 4000000) 1% /data" ;;
            "getprop ro.product.device") echo FroggerPro ;;
            "getprop ro.boot.slot_suffix") cat active-slot ;;
            "getprop ro.build.date.utc") [ -e installed ] && echo 200 || echo 100 ;;
            "getprop ro.build.fingerprint") [ -e installed ] && echo ryu/new || echo ryu/old ;;
            "getprop sys.boot_completed") echo 1 ;;
            *by-name/boot*)
                case "$*" in *su\ -c*) [ -e su-granted ] || exit 1 ;; esac
                slot=$(sed -n 's/.*by-name\/boot\(_[ab]\).*/\1/p' <<< "$*")
                [ -e "boot$slot" ] && head -c 4096 "boot$slot" | base64 ;;
        esac ;;
esac
"""
PYTHON = """#!/bin/sh
# The payload manifest check needs the Android tree; everything else is real Python.
[ "$2" = - ] && [ "$#" -eq 4 ] && exit 0
exec {python} "$@"
"""


def header(cmdline=b""):
    return (b"ANDROID!".ljust(44, b"\0") + cmdline).ljust(8192, b"\0")


class SideloadGuard(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.phone, self.tree, self.bin = root / "phone", root / "tree", root / "bin"
        for path in (self.phone, self.tree / "frogger-build", self.bin):
            path.mkdir(parents=True)
        for name in ("flash-lineage.sh", "finish-chroots.sh"):
            self.script(self.tree / "frogger-build" / name, "#!/bin/sh\nexit 0\n")
        (self.tree / "frogger-build/extract-payload-images.py").touch()
        self.script(self.bin / "adb", ADB)
        self.script(self.bin / "sleep", "#!/bin/sh\nexit 0\n")
        import sys
        self.script(self.bin / "python3", PYTHON.format(python=sys.executable))
        self.zip = root / "ota.zip"
        with zipfile.ZipFile(self.zip, "w") as archive:
            archive.writestr("META-INF/com/android/metadata", METADATA)
        self.start(active="_a", other=header(LINUX))

    def script(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def start(self, active, other, state="device"):
        target = {"_a": "_b", "_b": "_a"}.get(active, "_b")
        (self.phone / "state").write_text(state)
        (self.phone / "active-slot").write_text(active)
        (self.phone / "other-slot").write_text(target)
        (self.phone / f"boot{active}").write_bytes(header())
        if other is None:
            (self.phone / f"boot{target}").unlink(missing_ok=True)
        else:
            (self.phone / f"boot{target}").write_bytes(other)

    def sideload(self, *options):
        env = dict(os.environ, ROOT=str(self.tree), FAKE_PHONE=str(self.phone),
                   PATH=f"{self.bin}:{os.environ['PATH']}")
        result = subprocess.run(["bash", str(FB / "sideload-ota.sh"), *options, str(self.zip)],
                                env=env, capture_output=True, text=True, timeout=60)
        installed = (self.phone / "installed").exists()
        calls = self.phone / "calls"
        return result, installed, calls.read_text() if calls.exists() else ""

    def test_preflight_refuses_before_reboot(self):
        self.start("_a", header())
        for name, value in (("battery", "29"), ("free", "8000")):
            path = self.phone / name
            path.write_text(value)
            result, installed, calls = self.sideload()
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(installed)
            self.assertNotIn("reboot", calls)
            path.unlink()

    def test_android_target_installs(self):
        self.start("_a", header())
        result, installed, _ = self.sideload()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(installed)

    def test_linux_target_refused_in_recovery(self):
        result, installed, calls = self.sideload()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("booted a different build", result.stderr)
        self.assertFalse(installed)

    def test_linux_target_refused_from_recovery_shell(self):
        self.start("_a", header(LINUX), state="recovery")
        result, installed, calls = self.sideload()
        self.assertIn("slot b holds Linux", result.stderr)
        self.assertFalse(installed)
        self.assertNotIn("reboot", calls)

    def test_linux_target_refused_before_reboot_with_su(self):
        (self.phone / "su-granted").touch()
        result, installed, calls = self.sideload()
        self.assertIn("slot b holds Linux", result.stderr)
        self.assertFalse(installed)
        self.assertNotIn("reboot", calls)

    def test_only_the_target_slot_counts(self):
        # Android on b, running; Linux nowhere the OTA writes.
        self.start("_b", header())
        result, installed, _ = self.sideload()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(installed)
        (self.phone / "installed").unlink()
        self.start("_b", header(LINUX), state="recovery")
        result, installed, _ = self.sideload()
        self.assertIn("slot a holds Linux", result.stderr)
        self.assertFalse(installed)

    def test_unreadable_or_unknown_target_refused(self):
        for active, other in (("_a", None), ("_a", b"\0" * 8192), ("_a", b"ANDROID!"), ("", header())):
            with self.subTest(active=active, other=other and other[:8]):
                self.start(active, other, state="recovery")
                result, installed, _ = self.sideload()
                self.assertIn("could not tell", result.stderr)
                self.assertFalse(installed)

    def test_sideload_mode_refused(self):
        self.start("_a", header(), state="sideload")
        result, installed, _ = self.sideload()
        self.assertIn("already in sideload mode", result.stderr)
        self.assertFalse(installed)

    def test_check_only_never_touches_the_phone(self):
        result, installed, calls = self.sideload("--check-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(calls, "")

    def test_same_name_as_the_release_but_other_content(self):
        import hashlib
        folder = self.tree / "frogger-build/releases/ota"
        folder.mkdir(parents=True)
        listed = folder / "ota.zip.sha256"
        good = hashlib.sha256(self.zip.read_bytes()).hexdigest()
        picker = self.tree / "frogger-build/select-built-ota.sh"
        self.script(picker, f"#!/bin/sh\necho '{self.zip}'\n")
        (self.tree / "out/target/product/FroggerPro").mkdir(parents=True)
        (self.tree / "out/target/product/FroggerPro/system_ext.img").touch()
        os.utime(self.tree / "out/target/product/FroggerPro/system_ext.img", (1, 1))
        env = dict(os.environ, ROOT=str(self.tree), FAKE_PHONE=str(self.phone),
                   PATH=f"{self.bin}:{os.environ['PATH']}")

        def auto():
            return subprocess.run(["bash", str(FB / "sideload-ota.sh"), "--check-only"],
                                  env=env, capture_output=True, text=True, timeout=60)
        listed.write_text(f"{good}  ota.zip\n")
        result = auto()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("same file as the staged release", result.stdout)
        listed.write_text(f"{'0' * 64}  ota.zip\n")
        result = auto()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("different content", result.stderr)
        # Naming the file is a clear choice, so it goes on, with a warning.
        result, _, _ = self.sideload("--check-only")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("NOT the staged release", result.stdout)
        self.assertIn(good, result.stdout)

    def test_unknown_option(self):
        result, installed, _ = self.sideload("--force")
        self.assertIn("unknown option", result.stderr)
        self.assertFalse(installed)

    def test_target_slot_kind_rejects_invalid_suffix(self):
        guard = FB / "linux-slot-guard.sh"
        env = dict(os.environ, FAKE_PHONE=str(self.phone), PATH=f"{self.bin}:{os.environ['PATH']}")
        for bad in ("_c", "_a;id", "", "../boot_a"):
            with self.subTest(suffix=bad):
                res = subprocess.run(
                    ["bash", "-c", 'source "$1" && target_slot_kind "$2" recovery', "_", str(guard), bad],
                    env=env, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(res.returncode, 0)
                self.assertEqual(res.stdout.strip(), "unknown")
        self.assertFalse((self.phone / "calls").exists())


if __name__ == "__main__":
    unittest.main()
