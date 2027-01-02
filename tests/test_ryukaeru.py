# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""ryukaeru.sh against stand-in scripts, adb, fastboot and curl. No phone, build or network."""
import json
import os
import pty
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import uuid
import zlib
from pathlib import Path

FB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FB))
import ryu_linux_layout as layout

CHILDREN = ("combined-build.sh", "combined-build-only.sh", "build-and-publish.sh", "release.sh",
            "flash-dualboot-clean.sh", "flash-lineage.sh", "verify-ryu-linux.sh")
SLOT_B = ("boot", "init_boot", "dtbo", "vendor_boot", "pvmfw", "vbmeta", "recovery",
          "vbmeta_system", "vbmeta_vendor")
BYTES = 55 * 2**30

STUB = """#!/usr/bin/env bash
echo "$(basename "$0")${*:+ $*}${SKIP_BUILD:+ SKIP_BUILD=$SKIP_BUILD}${PUBLISH:+ PUBLISH=$PUBLISH}" >> "$FAKE/calls"
"""
FASTBOOT = """#!/usr/bin/env bash
[[ ${1:-} != devices ]] || { echo "SER1 fastboot"; exit 0; }
shift 2
echo "fastboot $*" >> "$FAKE/calls"
case "$1 ${2:-}" in
    "getvar product") echo "product: $(<"$FAKE/product")" >&2 ;;
    "getvar unlocked") echo "unlocked: yes" >&2 ;;
    "getvar current-slot") echo "current-slot: $(<"$FAKE/slot")" >&2 ;;
    "getvar partition-size:ryu_linux") echo "partition-size:ryu_linux: $(<"$FAKE/size")" >&2 ;;
    "set_active a")
        if [[ -s $FAKE/refuse ]]; then sed -i 1d "$FAKE/refuse"; exit 1; fi
        echo a > "$FAKE/slot" ;;
esac
[[ "$*" != *"$(cat "$FAKE/break" 2>/dev/null || echo NEVER)"* ]] || exit 1
"""
# Answers a read of the root with $FAKE/root, or $FAKE/root.2 the second time and so on.
ADB = """#!/usr/bin/env bash
case "$*" in
    get-state) echo device; exit ;;
    get-serialno) echo SER1; exit ;;
esac
echo "adb $*" >> "$FAKE/calls"
[[ "$1 $2 $3" == "-s SER1 exec-out" ]] || exit 1
file=$FAKE/root.$(grep -c '^adb' "$FAKE/calls")
[[ -f $file ]] || file=$FAKE/root
cat "$file"
"""


@unittest.skipIf(os.geteuid() == 0, "ryukaeru.sh refuses to run as root")
class Ryukaeru(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "tree"
        self.fake = Path(folder.name) / "fake"
        self.fb = self.root / "frogger-build"
        self.out = self.root / "out/target/product/FroggerPro"
        for path in (self.fb, self.fake / "bin", self.out, self.root / "out/host/linux-x86/bin"):
            path.mkdir(parents=True)
        for name in ("ryukaeru.sh", "dualboot_bundle.py", "ryu_linux_layout.py"):
            shutil.copy2(FB / name, self.fb / name)
        grow = "dualboot-45g/grow-55g"
        (self.fb / grow).mkdir(parents=True)
        for name in ("make-gpt.py", "make-gpt-stock.py", "repartition-55g.sh"):
            shutil.copy2(FB / grow / name, self.fb / grow / name)
        for name in CHILDREN:
            self.script(self.fb / name, STUB)
        self.script(self.fake / "bin/fastboot", FASTBOOT)
        self.script(self.fake / "bin/adb", "#!/bin/sh\nexit 1\n")
        self.script(self.fake / "bin/sleep", "#!/bin/sh\n")
        # Other jobs on the test machine must not decide the result.
        self.script(self.fake / "bin/pgrep", '#!/bin/sh\n[ -f "$FAKE/busy" ] || exit 1\ngrep -E -- "$2" "$FAKE/busy"\n')
        self.script(self.fake / "bin/curl", '#!/bin/sh\nfor a; do case $a in\n'
                    '*FroggerPro.json*) cat "$FAKE/rom.json";; *apps/latest.json*) cat "$FAKE/apps.json";;\n'
                    'esac; done\n')
        self.script(self.root / "out/host/linux-x86/bin/avbtool",
                    '#!/bin/sh\necho "Rollback Index:           $(cat "$3")"\n')
        (self.out / "vbmeta.img").write_text("7")
        (self.out / "system").mkdir()
        (self.out / "system/build.prop").write_text("ro.kaeru.version=1.0.6\n")
        self.state(product="FroggerPro", slot="a", size=hex(BYTES), **{"host.sh": "MIN_MEMORY_GIB=0 MIN_DISK_GIB=0\n"})

    def script(self, path, text):
        path.write_text(text)
        path.chmod(0o755)

    def state(self, **files):
        for name, value in files.items():
            (self.fake / name).write_text(value)

    def bundle(self, stamp, layout="ryu_linux", rollback="7", age=0, distro="nethunter"):
        path = self.fb / f"local-builds/RyuKaeru-FroggerPro-{stamp}/{distro}"
        path.mkdir(parents=True)
        (path / "SHA256SUMS").write_text("x")
        (path / "LAYOUT.txt").write_text(layout + "\n")
        (path / "vbmeta.img").write_text(rollback)
        for item in (path / "SHA256SUMS", path, path.parent):
            os.utime(item, (1e9 - age, 1e9 - age))
        return path

    def run_it(self, *args, answer=None):
        env = {"PATH": f"{self.fake}/bin:/usr/bin:/bin", "FAKE": str(self.fake), "RYUKAERU_HOST": str(self.fake / "host.sh")}
        command = ["bash", str(self.fb / "ryukaeru.sh"), *args]
        options = dict(env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        if answer is None:
            return subprocess.run(command, stdin=subprocess.DEVNULL, **options)
        ours, theirs = pty.openpty()
        try:
            os.write(ours, (answer + "\n").encode())
            return subprocess.run(command, stdin=theirs, **options)
        finally:
            os.close(ours)
            os.close(theirs)

    def calls(self):
        log = self.fake / "calls"
        return log.read_text().splitlines() if log.exists() else []

    def writes(self):
        return [c for c in self.calls() if c.startswith("fastboot") and " getvar " not in c]

    def release(self, version, sha, live_version, live_sha):
        rom = self.fb / f"releases/RyuKaeruOS-{version}-20261224-FroggerPro"
        apps = self.fb / "releases/standalone-1.0.9"
        rom.mkdir(parents=True)
        apps.mkdir()
        feed = lambda v, s: json.dumps([{"version": v, "files": [{"sha256": s}]}])
        suite = json.dumps({"apps": [{"filename": "KaeruQR-v1.0.9-arm64.apk", "sha256": "q"}]})
        (rom / "FroggerPro.json").write_text(feed(version, sha))
        (apps / "latest.json").write_text(suite)
        for folder, name in ((rom, "FroggerPro.json"), (apps, "latest.json")):
            sums = subprocess.run(["sha256sum", name], cwd=folder, capture_output=True, text=True).stdout
            (folder / "SHA256SUMS").write_text(sums)
        self.state(**{"rom.json": feed(live_version, live_sha), "apps.json": suite.replace("1.0.9", "1.0.8")})

    def test_release_uses_checkout_versions_without_stamping(self):
        # Run the actual release driver only against an isolated source fixture.
        # The first child is a sentinel, so no real build tool can run.
        script = self.fb / "build-and-publish.sh"
        shutil.copy2(FB / script.name, script)
        device = self.root / "device/nothing/FroggerPro"
        bp = device / "apps/KaeruCommon/Android.bp"
        bp.parent.mkdir(parents=True)
        mk = device / "ryukaeruos_FroggerPro.mk"
        mk.write_text("KAERU_VERSION := 1.0.7\n")
        bp.write_text('"--version-code", "46", "--version-name", "1.0.10"\n')
        before = (mk.read_bytes(), bp.read_bytes())
        (device / "tools").mkdir()
        (device / "tools/check-kaeru-packaging.py").write_text("pass\n")
        (self.fb / "releases/standalone-1.0.2").mkdir(parents=True)
        self.script(self.fb / "security-check.sh", "#!/bin/sh\nexit 0\n")
        self.script(self.fb / "release.sh", "#!/bin/sh\nexit 73\n")
        for publish in ("1", "0"):
            result = subprocess.run(["bash", script, "--build", "--source-versions", "--no-dualboot"],
                                    env={"PATH": "/usr/bin:/bin", "PUBLISH": publish},
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=5)
            self.assertEqual(result.returncode, 2 if publish == "1" else 73, result.stdout)
            self.assertEqual((mk.read_bytes(), bp.read_bytes()), before)
            if publish == "0":
                self.assertIn("Apps version 1.0.10, versionCode 46", result.stdout)

    def test_menu_preview_routes_and_never_executes(self):
        self.bundle("A")
        self.release("1.0.6", "new", "1.0.5", "old")
        (self.out / "RyuKaeruOS-1.0.6-20261224-FroggerPro.zip").write_bytes(b"zip")
        keys = ["bad", "1", "0", "6", "1", "1", "0"]
        for choice in range(1, 7):
            if choice in (1, 5):
                keys.extend(["1", str(choice), "1", "1", str(choice), "2"])
            else:
                keys.extend(["1", str(choice)])
        for choice in range(1, 7):
            keys.extend(["2", str(choice)])
            if choice in (2, 3, 5, 6):
                keys.append("1")
        keys.extend("3 1 3 2 3 3 3 4 2 4 1 4 2 4 3 5 2 1 5 3 1 0".split())
        result = self.run_it("menu", "--check", answer="\n".join(keys))
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("Check failed", result.stdout)
        self.assertNotIn("Continue? [y/N]", result.stdout)
        for route in ("build all --linux nethunter", "build all --linux arch",
                      "build all --clean --linux nethunter", "build all --clean --linux arch",
                      "build android", "build release", "image --check",
                      "flash A", "flash B", "flash both", "repartition --bundle", "clean staging", "clean out",
                      "clean partial", "clean images --keep 2", "publish rom", "publish apps",
                      "stage", "verify --repair"):
            self.assertIn("ryukaeru.sh " + route, result.stdout)
        self.assertEqual(self.writes(), [])
        self.assertTrue(all("--check" in call for call in self.calls()))

    def test_menu_full_build_selects_arch_and_nethunter(self):
        result = self.run_it(answer="1\n1\n2\ny\ny\n1\n1\n1\ny\ny\n0")
        self.assertEqual(result.returncode, 0, result.stdout)
        builds = [c for c in self.calls() if "--build" in c.split()]
        self.assertEqual(builds, [
            "combined-build-only.sh --arch --build",
            "combined-build-only.sh --nethunter --build",
        ])
        self.assertIn("Ryu Arch slot B image", result.stdout)
        self.assertIn("NetHunter Pro slot B image", result.stdout)

    def test_menu_default_cancel_and_no_approval_reuse(self):
        result = self.run_it(answer="1\n3\n\n1\n3\ny\nwrong\n1\n3\ny\ny\n1\n3\n\n0")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Not confirmed", result.stdout)
        self.assertEqual(result.stdout.count("Cancelled."), 2)
        self.assertEqual(len([c for c in self.calls() if "--build" in c.split()]), 1)
        self.assertIn("--check", self.calls()[0])

    def test_menu_failed_check_blocks_execution(self):
        self.script(self.fb / "combined-build-only.sh", '#!/bin/sh\necho "$*" >> "$FAKE/calls"\nexit 9\n')
        result = self.run_it(answer="1\n3\ny\n0")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Check failed", result.stdout)
        self.assertNotIn("Continue? [y/N]", result.stdout)
        self.assertEqual(self.calls(), ["--nethunter --layout=ryu_linux --check --reuse-android"])
        self.assertNotEqual(self.run_it("menu", "--go", answer="0").returncode, 0)

    def test_menu_pins_selected_bundle_and_requires_flash_phrase(self):
        first = self.bundle("A")
        self.bundle("B")
        result = self.run_it(answer="2\n2\n2\ny\nno\n0")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("Not confirmed", result.stdout)
        self.assertEqual(self.calls(), [f"flash-dualboot-clean.sh --nethunter --ryu-dir {first} --slot-b-only --check"] * 2)
        self.assertEqual(self.writes(), [])

    def test_shared_android_environment(self):
        script = """
source "$1"
ryukaeru_build_environment
initial=$BUILD_NUMBER
ryukaeru_build_environment
[[ $initial == "$BUILD_NUMBER" ]] || exit 9
bash -uc 'echo "$USE_CCACHE $CCACHE_EXEC $RELEASE $RELEASE_TYPE $KAERU_RELEASE_HARDEN $FROGGER_RECOVERY $FROGGER_GAPPS $BUILD_NUMBER"'
"""
        for supplied in ("", "kaeru.manual.123"):
            result = subprocess.check_output(["bash", "-c", script, "test", self.fb / "ryukaeru.sh"],
                                             env={"PATH": "/usr/bin:/bin", "BUILD_NUMBER": supplied}, text=True)
            prefix = "1 /usr/bin/ccache RELEASE RELEASE true ryu sandboxed "
            self.assertTrue(result.startswith(prefix), result)
            number = result[len(prefix):].strip()
            if supplied:
                self.assertEqual(number, supplied)
            else:
                self.assertRegex(number, r"^kaeru\.[0-9]{14}$")

    def test_windows_bat_launcher(self):
        raw = (FB / "ryukaeru.bat").read_bytes()
        self.assertIn(b"\r\n", raw)
        self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
        text = raw.decode("ascii")
        self.assertIn("SPDX-License-Identifier: GPL-3.0-only", text)
        self.assertIn("^<reaper@reapingonline.org^>", text)
        self.assertIn('"%SystemRoot%\\System32\\wsl.exe" -d kali-linux -u root -- /home/reaps/ryu/ryukaeru.sh %*', text)
        self.assertIn("exit /b %errorlevel%", text)

    def test_standalone_copy_delegates_or_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as td:
            alone = Path(td) / "ryukaeru.sh"
            shutil.copy2(FB / "ryukaeru.sh", alone)
            alone.chmod(0o755)
            target = Path(td) / "installed.sh"
            self.script(target, '#!/bin/sh\necho "DELEGATED:$*"\n')
            env = {"PATH": "/usr/bin:/bin", "RYUKAERU_INSTALLED": str(target)}
            ok = subprocess.run(["bash", alone, "status", "--check"], env=env, capture_output=True, text=True, timeout=5)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(ok.stdout.strip(), "DELEGATED:status --check")
            env["RYUKAERU_INSTALLED"] = str(Path(td) / "missing.sh")
            bad = subprocess.run(["bash", alone, "status"], env=env, capture_output=True, text=True, timeout=5)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("Missing frogger-build helpers", bad.stderr)

    def test_menu_bundle_orders_newest_first_with_label(self):
        older = self.bundle("20261223T010000Z-AAAAAA", age=500)
        newer = self.bundle("20261224T010000Z-BBBBBB", age=0)
        result = self.run_it("menu", "--check", answer="2\n2\n1\n0")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("RyuKaeru-FroggerPro-20261224T010000Z-BBBBBB", result.stdout)
        self.assertIn("[newest]", result.stdout)
        self.assertEqual(self.calls(), [f"flash-dualboot-clean.sh --nethunter --ryu-dir {newer} --slot-b-only --check"])
        self.assertNotIn(str(older), self.calls()[0])

    def test_status_reports_resources_partials_and_latest_log(self):
        partial = self.fb / "local-builds/RyuKaeru-FroggerPro-20261224T030000Z-00000P/nethunter.partial"
        partial.mkdir(parents=True)
        logs = self.fb / "logs"
        logs.mkdir()
        (logs / "combined-build-20261224-0100-abc123.log").write_text("[ok] build exit code 0\n")
        result = self.run_it("status")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("== Host and drive", result.stdout)
        self.assertIn("Resources", result.stdout)
        self.assertIn("1 partial run(s)", result.stdout)
        self.assertIn("combined-build-20261224-0100-abc123.log", result.stdout)
        self.assertIn("build exit code 0", result.stdout)

    def test_busy_jobs_pattern_covers_wsl_fastboot_exe(self):
        text = (FB / "ryukaeru.sh").read_text()
        self.assertIn(r"fastboot(\.exe)? .*flash ", text)

    def test_dry_runs_change_nothing(self):
        self.bundle("A")
        self.release("1.0.6", "new", "1.0.5", "old")
        for args in (["status"], ["build", "android"], ["build", "all"], ["build", "release"], ["image"],
                     ["flash", "android"], ["flash", "linux"], ["flash", "both"], ["flash", "both", "--wipe"],
                     ["repartition"],
                     ["clean", "staging"], ["clean", "out"], ["clean", "partial"], ["clean", "images"],
                     ["verify"], ["verify", "--repair"], ["publish", "rom"], ["publish", "apps"]):
            result = self.run_it(*args)
            self.assertEqual(result.returncode, 0, (args, result.stdout))
        self.assertEqual(self.writes(), [])
        allowed = {"--check", "--check-only", "--plan"}
        for call in self.calls():
            self.assertTrue(allowed & set(call.split()), call)

    def test_explicit_check_and_slot_aliases(self):
        self.bundle("A")
        for side in ("A", "B", "both"):
            result = self.run_it("flash", side, "--check")
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertTrue(self.calls()[-1].endswith("--check"))
        self.assertNotEqual(self.run_it("flash", "B", "--check", "--go").returncode, 0)
        self.assertEqual(self.writes(), [])

    def test_clean_preview_creates_no_lock(self):
        self.assertEqual(self.run_it("clean", "partial").returncode, 0)
        self.assertFalse((self.fb / "local-builds").exists())

    def test_refuse_wrong_or_missing_product(self):
        self.bundle("A")
        for product in ("unknown", "", "NotFroggerPro"):
            self.state(product=product)
            result = self.run_it("flash", "B", "--go", answer="y")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Expected FroggerPro", result.stdout)
        self.assertEqual(self.writes(), [])

    def test_go_needs_a_terminal_and_the_phrase(self):
        self.bundle("A")
        for args in (["build", "all"], ["image"], ["flash", "android"], ["flash", "linux"], ["flash", "both"],
                     ["clean", "out"], ["repartition"]):
            self.assertIn("needs a terminal", self.run_it(*args, "--go").stdout)
            self.assertIn("Not confirmed", self.run_it(*args, "--go", answer="yes").stdout)
        self.assertEqual(self.writes(), [])
        self.assertFalse([c for c in self.calls() if "--build" in c.split() or "--flash" in c.split()])
        self.assertNotIn("flash-lineage.sh", self.calls())

    def test_builds_call_the_right_script(self):
        for args, phrase, want in (
                (["image"], "y",
                 "combined-build-only.sh --nethunter --layout=ryu_linux --build --reuse-android"),
                (["build", "all", "--clean"], "y", "combined-build-only.sh --nethunter --build --clean"),
                (["build", "android"], "y", "combined-build.sh"),
                (["build", "release", "-j", "4"], "y",
                 "build-and-publish.sh --build --no-dualboot -j 4 PUBLISH=0")):
            result = self.run_it(*args, "--go", answer=phrase)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(self.calls()[-1], want)
        self.assertEqual(self.writes(), [])

    def test_flash_linux_writes_slot_b_only(self):
        self.state(slot="b", refuse="once\n")
        new, _ = self.bundle("NEW"), self.bundle("OLD", age=100)
        result = self.run_it("flash", "linux", "--go", answer="y")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(f"flash-dualboot-clean.sh --nethunter --ryu-dir {new} --slot-b-only --check", self.calls())
        self.assertEqual(self.writes(), ["fastboot set_active a"] * 2 +
                         [f"fastboot flash {p}_b {new}/{p}.img" for p in SLOT_B] +
                         [f"fastboot flash ryu_linux {new}/ryu_linux.simg"])

    def test_flash_linux_stops_before_writing(self):
        self.bundle("SUPER", layout="super")
        self.assertIn("inside super", self.run_it("flash", "linux", "--go", answer="y").stdout)
        self.bundle("PART", age=-100)
        self.state(size="0xB40000000")
        self.assertIn("no 55 GiB ryu_linux", self.run_it("flash", "linux", "--go", answer="y").stdout)
        self.state(size=hex(BYTES), refuse="1\n2\n3\n")
        self.assertIn("Nothing was written", self.run_it("flash", "linux", "--go", answer="y").stdout)
        self.assertFalse([c for c in self.writes() if " flash " in c])

    def test_interrupted_linux_flash_says_so(self):
        self.bundle("A")
        self.state(**{"break": "flash dtbo_b"})
        result = self.run_it("flash", "linux", "--go", answer="y")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Slot B is incomplete", result.stdout)
        self.assertNotIn("ryu_linux.simg", " ".join(self.writes()))

    def test_flash_android_protects_linux(self):
        self.bundle("A")
        self.state(slot="b")
        self.assertIn("overwrite Linux", self.run_it("flash", "android", "--go", answer="y").stdout)
        self.state(slot="a", size="")
        self.assertIn("--replace-linux", self.run_it("flash", "android", "--go", answer="y").stdout)
        self.assertNotIn("flash-lineage.sh", self.calls())
        self.state(size=hex(BYTES))
        result = self.run_it("flash", "android", "--wipe", "--go", answer="y")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.calls()[-1], "flash-lineage.sh --wipe")

    def test_flash_android_needs_matching_rollback(self):
        self.bundle("A", rollback="8")
        result = self.run_it("flash", "android", "--go", answer="y")
        self.assertIn("Rollback index differs", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_flash_both_pins_the_bundle(self):
        path = self.bundle("A")
        result = self.run_it("flash", "both", "--wipe", "--go", answer="y")
        self.assertEqual(result.returncode, 0, result.stdout)
        base = f"flash-dualboot-clean.sh --nethunter --ryu-dir {path}"
        self.assertEqual(self.calls(), [base + " --check", base + " --wipe --flash"])

    def test_arch_needs_an_explicit_choice(self):
        nethunter, arch = self.bundle("KALI", age=100), self.bundle("ARCH", distro="arch")
        for args, want in (([], ("--nethunter", nethunter)), (["--linux", "arch"], ("--arch", arch)),
                           (["--linux", "nethunter"], ("--nethunter", nethunter)),
                           (["--bundle", str(arch)], ("--arch", arch))):   # the folder says what it holds
            result = self.run_it("flash", "linux", *args)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(self.calls()[-1],
                             f"flash-dualboot-clean.sh {want[0]} --ryu-dir {want[1]} --slot-b-only --check")

    def test_arch_flash_writes_the_arch_image(self):
        self.bundle("KALI")
        arch = self.bundle("ARCH", distro="arch", age=100)
        result = self.run_it("flash", "linux", "--linux", "arch", "--go", answer="y")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.writes()[-1], f"fastboot flash ryu_linux {arch}/ryu_linux.simg")
        self.assertNotIn("KALI", " ".join(self.writes()))

    def test_arch_build_commands(self):
        for args, phrase, want in (
                (["image"], "y", "combined-build-only.sh --arch --layout=ryu_linux --build --reuse-android"),
                (["build", "all"], "y", "combined-build-only.sh --arch --build")):
            result = self.run_it(*args, "--linux", "arch", "--go", answer=phrase)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual(self.calls()[-1], want)

    def test_linux_option_mistakes_stop(self):
        nethunter = self.bundle("KALI")
        for args, want in ((["flash", "linux", "--linux", "gentoo"], "arch or nethunter"),
                           (["flash", "linux", "--linux"], "arch or nethunter"),
                           (["clean", "images", "--linux", "arch"], "does nothing"),
                           (["flash", "linux", "--linux", "arch", "--bundle", str(nethunter)], "holds nethunter"),
                           (["flash", "linux", "--linux", "arch"], "No finished")):
            result = self.run_it(*args)
            self.assertNotEqual(result.returncode, 0, args)
            self.assertIn(want, result.stdout)
        self.assertEqual(self.writes(), [])

    def test_menu_lists_arch_and_pins_it(self):
        self.bundle("20261223T010000Z-AAAAAA", age=500)
        arch = self.bundle("20261224T010000Z-BBBBBB", distro="arch")
        result = self.run_it("menu", "--check", answer="2\n2\n1\n0")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("20261224T010000Z-BBBBBB arch ", result.stdout)
        self.assertEqual(self.calls(), [f"flash-dualboot-clean.sh --arch --ryu-dir {arch} --slot-b-only --check"])

    def test_cleanup_and_status_count_arch_images(self):
        self.bundle("20261224T010000Z-BBBBBB", distro="arch")
        old = self.bundle("20261223T010000Z-AAAAAA", distro="arch")
        result = self.run_it("status")
        self.assertIn(str(old), result.stdout)
        self.assertNotIn("partial run(s)", result.stdout)
        result = self.run_it("clean", "images", "--keep", "1")
        self.assertIn("delete 1 slot B run(s)", result.stdout)
        self.assertIn("AAAAAA", result.stdout)

    def test_flash_b_and_verify_allowed_during_build_but_blocked_by_flash(self):
        path = self.bundle("A")
        self.state(busy="42 /mnt/data/out/soong_ui --build-mode\n43 bash /x/combined-build-only.sh --nethunter --build\n")
        # Slot B flash and verify read only finished bundles, so a running build must not block them.
        fb_res = self.run_it("flash", "B", "--go", answer="y")
        self.assertEqual(fb_res.returncode, 0, fb_res.stdout)
        self.assertIn(f"fastboot flash ryu_linux {path}/ryu_linux.simg", self.writes())
        self.flashed(path)
        v_res = self.run_it("verify", "--go")
        self.assertEqual(v_res.returncode, 0, v_res.stdout)
        self.assertIn(f"verify-ryu-linux.sh {path}", self.calls())
        # Slot A and both still refuse to read a mutating out/ during an Android build.
        fa_res = self.run_it("flash", "A", "--go", answer="y")
        self.assertNotEqual(fa_res.returncode, 0)
        self.assertIn("is running", fa_res.stdout)
        both_res = self.run_it("flash", "both", "--go", answer="y")
        self.assertNotEqual(both_res.returncode, 0)
        self.assertIn("is running", both_res.stdout)
        # Another phone flash MUST still block Slot B flash.
        self.state(busy="99 /init fastboot.exe -s SER1 flash super current.img\n")
        blocked = self.run_it("flash", "B", "--go", answer="y")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("using the phone", blocked.stdout)

    def test_flash_allowed_during_r2_upload(self):
        self.bundle("A")
        self.state(busy="44 bash /x/upload-r2-release.sh /rel\n45 bash /x/publish-fdroid-r2.sh /apps\n")
        for args in (("flash", "A", "--go"), ("flash", "B", "--go"), ("flash", "both", "--go")):
            res = self.run_it(*args, answer="y")
            self.assertEqual(res.returncode, 0, f"{args}: {res.stdout}")

    def flashed(self, bundle):
        """Give the bundle a real 55 GiB (sparse) image and put it on the stand-in phone."""
        start, _ = layout.gpt_tables(layout.DISK_GUID)
        block = bytearray(1024)
        struct.pack_into("<I", block, 4, layout.ROOT_FS_BLOCKS)
        struct.pack_into("<I", block, 24, 2)
        block[56:58] = b"\x53\xef"
        block[104:120] = uuid.UUID(layout.ROOT_ID).bytes
        block[120:129] = b"pmOS_root"
        with (bundle / "ryu_linux.img").open("wb") as f:
            f.truncate(BYTES)
            f.write(start)
            f.seek(layout.ROOT[0] * layout.BLOCK + 1024)
            f.write(block)
        self.script(self.fake / "bin/adb", ADB)
        root = bytearray(2**22 + 4096)
        root[1024:2048] = block
        (self.fake / "root").write_bytes(root)
        return root

    def verify_calls(self):
        return [c for c in self.calls() if c.startswith("verify-ryu-linux.sh")]

    def test_verify_runs_on_a_fresh_flash(self):
        path = self.bundle("20261224T010101Z-AAAAAA")
        root = self.flashed(path)
        # Blank is allowed: this bootloader has dropped whole regions of a flash.
        for content in (root, bytes(len(root))):
            (self.fake / "root").write_bytes(content)
            for args, answer, reads in ((("verify", "--go"), None, 1),
                                        (("verify", "--repair", "--go"), "y", 2)):
                (self.fake / "calls").unlink(missing_ok=True)
                result = self.run_it(*args, answer=answer)
                self.assertEqual(result.returncode, 0, result.stdout)
                want = f"verify-ryu-linux.sh {path}" + (" --repair" if "--repair" in args else "")
                self.assertEqual(self.verify_calls(), [want])
                asked = [c for c in self.calls() if c.startswith("adb")]
                self.assertEqual(len(asked), reads)
                for call in asked:
                    self.assertIn(f"dd if=/dev/block/by-name/ryu_linux bs=4096 skip={layout.ROOT[0]} count=1025", call)
                    self.assertNotIn("of=", call)

    def test_verify_refuses_once_linux_has_started(self):
        root = self.flashed(self.bundle("20261224T010101Z-AAAAAA"))

        def changed(*edits, base=root):
            data = bytearray(base)
            for at, value in edits:
                data[at:at + len(value)] = value
            return bytes(data)

        luks, second = b"LUKS\xba\xbe\0\2", b"SKUL\xba\xbe\0\2"
        blank = bytes(len(root))
        encrypted, started = "already encrypted", "Linux has already started, or another image"
        cases = {
            "encrypted": (changed((0, luks), (16384, second), (1024, os.urandom(8192))), encrypted),
            "encryption cut off, old filesystem still there": (changed((0, luks)), encrypted),
            "only the second header": (changed((16384, second)), encrypted),
            "only the second header, large": (changed((2**22, second), base=blank), encrypted),
            "mounted once": (changed((1024 + 48, b"\1\2\3\4")), started),
            "another filesystem": (changed((1024 + 104, os.urandom(16))), started),
            "blank filesystem block only": (changed((1024, bytes(1024)), (8192, b"x")), "Do not repair"),
            "same filesystem block, other data": (changed((8192, b"x")), "Do not repair"),
            "short": (bytes(root[:-1]), "could not be read"),
            "short and blank": (blank[:4096], "could not be read"),
            "too long": (bytes(root) + b"\0", "could not be read"),
            "empty": (b"", "could not be read"),
        }
        for name, (content, message) in cases.items():
            (self.fake / "root").write_bytes(content)
            for args, answer in ((("verify", "--go"), None), (("verify", "--repair", "--go"), "y")):
                with self.subTest(name, args=args):
                    result = self.run_it(*args, answer=answer)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stdout)
                    self.assertNotIn("Confirm REPAIR LINUX? [y/N]", result.stdout)
        self.assertEqual(self.verify_calls(), [])

    def test_verify_refuses_when_adb_fails(self):
        root = self.flashed(self.bundle("20261224T010101Z-AAAAAA"))
        identify = '[ "$1" != get-state ] || { echo device; exit; }\n[ "$1" != get-serialno ] || { echo SER1; exit; }\n'
        for text in ("#!/bin/sh\nexit 1\n", "#!/bin/sh\n" + identify + "exit 1\n",
                     "#!/bin/sh\n" + identify + 'cat "$FAKE/root"\nexit 1\n'):
            self.script(self.fake / "bin/adb", text)
            for args, answer in ((("verify", "--go"), None), (("verify", "--repair", "--go"), "y")):
                self.assertNotEqual(self.run_it(*args, answer=answer).returncode, 0)
        self.assertEqual(self.verify_calls(), [])

    def test_repair_checks_again_after_the_confirmation(self):
        root = self.flashed(self.bundle("20261224T010101Z-AAAAAA"))
        root[:6] = b"LUKS\xba\xbe"
        (self.fake / "root.2").write_bytes(root)
        result = self.run_it("verify", "--repair", "--go", answer="y")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already encrypted", result.stdout)
        self.assertEqual(len([c for c in self.calls() if c.startswith("adb")]), 2)
        self.assertEqual(self.verify_calls(), [])

    def test_repair_dry_run_leaves_the_phone_alone(self):
        self.flashed(self.bundle("20261224T010101Z-AAAAAA"))
        result = self.run_it("verify", "--repair")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.calls(), [])

    def test_busy_machine_stops_the_job(self):
        self.bundle("A")
        self.state(busy="42 bash /x/combined-build-only.sh\n")
        result = self.run_it("image", "--go", answer="y")
        self.assertIn("is running", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_legacy_layout_refused_for_both(self):
        self.bundle("OLD", layout="super")
        result = self.run_it("flash", "both", "--go", answer="y")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("inside super", result.stdout)
        self.assertEqual(self.calls(), [])

    def test_adb_wrong_device_never_reboots(self):
        self.bundle("A")
        self.script(self.fake / "bin/adb", """#!/bin/sh
case "$*" in
get-state) echo device ;;
get-serialno) echo SER1 ;;
"-s SER1 shell getprop ro.product.device") echo WrongPhone ;;
*) echo "unexpected adb $*" >> "$FAKE/calls"; exit 1 ;;
esac
""")
        result = self.run_it("flash", "B", "--go", answer="y")
        self.assertIn("Expected FroggerPro", result.stdout)
        self.assertNotIn("unexpected adb", " ".join(self.calls()))

    def test_public_placeholder_refused(self):
        path = self.bundle("PUBLIC")
        (path / "PUBLIC.txt").touch()
        (self.fb / "solo").mkdir()
        shutil.copy2(FB / "solo/login_slot.py", self.fb / "solo/login_slot.py")
        marker = subprocess.check_output(["python3", self.fb / "solo/login_slot.py", "--empty"])
        (path / "ryu_linux.simg").write_bytes(marker)
        for side in ("B", "both"):
            result = self.run_it("flash", side, "--go", answer="y")
            self.assertIn("needs login setup", result.stdout)
            self.assertEqual(self.calls(), [])

    def test_clean_images_keeps_the_newest(self):
        runs = [self.bundle("20261224T030000Z-00000" + name, age=age).parent for name, age in (("C", 0), ("B", 100), ("A", 200))]
        partial = self.fb / "local-builds/RyuKaeru-FroggerPro-20261224T030000Z-00000P/nethunter.partial"
        partial.mkdir(parents=True)
        decoy = partial.parent.parent / "RyuKaeru-FroggerPro-notes\nother"
        decoy.mkdir()
        self.assertNotEqual(self.run_it("clean", "images", "--keep", "18446744073709551616").returncode, 0)
        self.assertEqual(self.run_it("clean", "images", "--go", answer="y").returncode, 0)
        self.assertEqual([r.exists() for r in runs], [True, True, False])
        self.assertTrue(partial.exists())
        self.assertEqual(self.run_it("clean", "partial", "--go", answer="y").returncode, 0)
        self.assertFalse(partial.parent.exists())
        self.assertTrue(decoy.exists())
        self.assertEqual([r.exists() for r in runs], [True, True, False])

    def test_clean_images_goes_by_build_stamp_not_folder_date(self):
        # Moving the workspace gave old runs a new date; the newest build was then up for deletion.
        old, middle, new = [self.bundle(stamp + "-aaaaaa", age=age).parent for stamp, age in (
            ("20261218T032534Z", 0), ("20261224T065800Z", 200), ("20261224T082544Z", 300))]
        odd = [self.bundle(name, age=900).parent for name in ("20261341T250000Z-aaaaaa", "20260230T010101Z-aaaaaa", "copy")]
        result = self.run_it("clean", "images")
        self.assertIn("delete 1 slot B run(s)", result.stdout)
        self.assertIn(str(old), result.stdout)
        for path in (middle, new, *odd):
            self.assertNotIn(str(path), result.stdout)
        self.assertEqual(self.run_it("clean", "images", "--go", answer="y").returncode, 0)
        self.assertEqual([p.exists() for p in (old, middle, new, *odd)], [False] + [True] * 5)

    def test_clean_partial_keeps_what_someone_may_want(self):
        builds = self.fb / "local-builds"
        def run(letter, *files, stamp="20261218T010101Z"):
            path = builds / f"RyuKaeru-FroggerPro-{stamp}-{letter * 6}"
            for name in ("build.log", *files):
                (path / name).parent.mkdir(parents=True, exist_ok=True)
                (path / name).write_text("x")
            return path
        empty = run("a")
        cut = run("b", "nethunter.partial/boot.img")
        kept = {run("c", "RyuKaeruOS-1.0.5-FroggerPro.zip"): "holds an OTA or apps",
                run("d", "apps/latest.json"): "holds an OTA or apps",
                run("e", "nethunter/ryu-linux-rootfs.img"): "holds a root filesystem",
                run("f", "nethunter.partial/ryu_linux.img"): "holds a root filesystem",
                run("g", "nethunter.corrupt-root/boot.img"): "holds a root filesystem"}
        bad = run("h", stamp="20261399T010101Z")
        result = self.run_it("clean", "partial")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("delete 2 slot B run(s)", result.stdout)
        self.assertIn("Kept: 5", result.stdout)
        for path, why in kept.items():
            self.assertIn(f"{path}  kept: {why}", result.stdout)
        self.assertNotIn(str(bad), result.stdout)
        self.assertIn("2 partial run(s)", self.run_it("status").stdout)
        self.assertEqual(self.run_it("clean", "partial", "--go", answer="y").returncode, 0)
        self.assertEqual([p.exists() for p in (empty, cut, bad, *kept)], [False, False] + [True] * 6)
        result = self.run_it("clean", "partial")
        self.assertIn("Kept: 5", result.stdout)
        self.assertIn("Nothing to delete", result.stdout)

    def test_clean_out_names_the_tools_it_removes(self):
        result = self.run_it("clean", "out").stdout
        self.assertIn("avbtool and lpmake", result)
        self.assertIn("every flash stops", result)

    def test_menu_newest_label_matches_the_default_image(self):
        # Folder dates say OLD, the checksum files say NEW, as after a move.
        old, new = self.bundle("OLD", age=100), self.bundle("NEW", age=50)
        os.utime(old, (1e9, 1e9))
        os.utime(new, (1e9 - 500, 1e9 - 500))
        def labels():
            shown = self.run_it("menu", "--check", answer="2\n2\n0\n0").stdout
            return [line for line in shown.splitlines() if "RyuKaeru-FroggerPro-" in line]
        lines = labels()
        self.assertIn("-NEW ", lines[0])
        self.assertIn("[newest]", lines[0])
        self.assertNotIn("[newest]", lines[1])
        # The default pick is an old-layout image that this menu cannot offer: label nothing.
        self.bundle("SUPER", layout="super", age=0)
        self.assertNotIn("[newest]", "".join(labels()))

    def test_publish_uploads_only_what_is_built(self):
        self.release("1.0.6", "new", "1.0.5", "old")
        result = self.run_it("publish", "rom", "--go", answer="y")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.calls(), ["build-and-publish.sh --no-dualboot --apps 1.0.9 SKIP_BUILD=1 PUBLISH=1"])

    def test_publish_refuses_a_reused_or_older_version(self):
        self.release("1.0.6", "new", "1.0.6", "other")
        self.assertIn("already public with different files", self.run_it("publish", "rom").stdout)
        self.state(**{"rom.json": json.dumps([{"version": "1.0.10", "files": [{"sha256": "z"}]}])})
        self.assertIn("older than the public", self.run_it("publish", "rom").stdout)
        self.state(**{"rom.json": ""})
        self.assertNotEqual(self.run_it("publish", "rom").returncode, 0)

    def test_publish_repeats_public_files_only_when_asked(self):
        self.release("1.0.6", "same", "1.0.6", "same")
        apps = self.fb / "releases/standalone-1.0.9/latest.json"
        self.state(**{"apps.json": apps.read_text()})
        first = self.run_it("publish", "rom", "--go", answer="y")
        self.assertEqual(first.returncode, 0, first.stdout)
        self.assertIn("Nothing new to publish", first.stdout)
        self.assertEqual(self.calls(), [])
        again = self.run_it("publish", "rom", "--again", "--go", answer="y")
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertEqual(len(self.calls()), 1)
        self.assertNotEqual(self.run_it("image", "--again").returncode, 0)

    def test_publish_picks_highest_semantic_version_not_mtime(self):
        self.release("1.0.6", "old", "1.0.5", "pub")
        newer = self.fb / "releases/RyuKaeruOS-1.0.7-20261226-FroggerPro"
        newer.mkdir(parents=True)
        feed = json.dumps([{"version": "1.0.7", "files": [{"sha256": "new"}]}])
        (newer / "FroggerPro.json").write_text(feed)
        sums = subprocess.run(["sha256sum", "FroggerPro.json"], cwd=newer, capture_output=True, text=True).stdout
        (newer / "SHA256SUMS").write_text(sums)
        older = self.fb / "releases/RyuKaeruOS-1.0.6-20261224-FroggerPro/FroggerPro.json"
        os.utime(newer / "FroggerPro.json", (1e9, 1e9))
        os.utime(older, (2e9, 2e9))
        result = self.run_it("publish", "rom")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(str(newer), result.stdout)

    def test_publish_stops_when_newer_build_is_unstaged_and_stage_works(self):
        self.release("1.0.6", "old", "1.0.5", "pub")
        ota = self.out / "RyuKaeruOS-1.0.7-20261226-FroggerPro.zip"
        ota.write_bytes(b"zip")
        built_apps = self.fb / "local-builds/RyuKaeru-FroggerPro-20261226T033309Z-AAAAAA/apps"
        built_apps.mkdir(parents=True)
        suite = json.dumps({"apps": [{"filename": "KaeruQR-v1.0.10-arm64.apk", "sha256": "q"}]})
        (built_apps / "latest.json").write_text(suite)
        (built_apps / "KaeruQR-v1.0.10-arm64.apk").write_bytes(b"apk")
        sums = subprocess.run(
            ["sha256sum", "latest.json", "KaeruQR-v1.0.10-arm64.apk"],
            cwd=built_apps, capture_output=True, text=True, check=True,
        ).stdout
        (built_apps / "SHA256SUMS").write_text(sums)
        # Status highlights unstaged builds.
        st = self.run_it("status")
        self.assertIn("Unstaged", st.stdout)
        self.assertIn("ROM 1.0.7", st.stdout)
        self.assertIn("apps 1.0.10", st.stdout)
        # Publish refuses stale 1.0.6/1.0.9 for both rom and apps.
        for kind in ("rom", "apps"):
            r = self.run_it("publish", kind)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("stage --go", r.stdout)
        # Dry-run stage touches nothing.
        dry = self.run_it("stage", "--check")
        self.assertEqual(dry.returncode, 0, dry.stdout)
        self.assertIn(f"stage 1.0.7 from {ota}", dry.stdout)
        self.assertIn(f"stage 1.0.10 from {built_apps}", dry.stdout)
        self.assertFalse((self.fb / "releases/standalone-1.0.10").exists())
        # Stage --go runs release.sh on the OTA zip and stages verified apps.
        go = self.run_it("stage", "--go", answer="y")
        self.assertEqual(go.returncode, 0, go.stdout)
        self.assertIn(f"release.sh {ota}", self.calls())
        dst = self.fb / "releases/standalone-1.0.10"
        self.assertTrue((dst / "latest.json").is_file())
        self.assertTrue((dst / "KaeruQR-v1.0.10-arm64.apk").is_file())
        # Refuses to overwrite mismatched existing staged apps dir.
        (dst / "SHA256SUMS").write_text("deadbeef  latest.json\n")
        bad = self.run_it("stage", "--go", answer="y")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("refusing to overwrite", bad.stdout)

    def stock_phone(self):
        """A stand-in phone with a stock partition table on a sparse disk. The real scripts run on it."""
        lbas, size = 61390848, 32 * 128
        entries = bytearray(4 * 4096)
        for n in range(1, 14):
            first, last, name = (2515528, 61390842, "userdata") if n == 13 else (n * 8, n * 8 + 7, f"p{n}")
            struct.pack_into("<16s16sQQQ72s", entries, (n - 1) * 128, b"T" * 16, bytes([n]) * 16, first, last,
                             n << 48, name.encode("utf-16le"))
        crc = zlib.crc32(entries[:size])

        def header(cur, bak, table):
            h = bytearray(struct.pack("<8sIIIIQQQQ16sQIII", b"EFI PART", 0x10000, 92, 0, 0, cur, bak, 6, lbas - 6,
                                      b"D" * 16, table, 32, 128, crc))
            struct.pack_into("<I", h, 16, zlib.crc32(h))
            return bytes(h).ljust(4096, b"\0")
        self.old = (bytes(4096) + header(1, lbas - 1, 2) + entries, bytes(entries) + header(lbas - 1, 1, lbas - 5))
        with (self.fake / "disk").open("wb") as disk:
            disk.truncate(lbas * 4096)
            disk.write(self.old[0])
            disk.seek((lbas - 5) * 4096)
            disk.write(self.old[1])
        self.state(mode="fastboot", slot="b", mounts="none / rootfs\n")
        self.script(self.fake / "bin/fastboot", """#!/usr/bin/env bash
mode=$(<"$FAKE/mode")
if [[ $1 == devices ]]; then [[ $mode != fastboot ]] || echo "SER1 fastboot"; exit 0; fi
shift 2
echo "fastboot $*" >> "$FAKE/calls"
[[ $mode == fastboot ]] || exit 1
size() { python3 -I - "$FAKE/disk" "$1" <<'PY'
import struct, sys
with open(sys.argv[1], "rb") as f:
    f.seek(8192 + (int(sys.argv[2]) - 1) * 128 + 32)
    first, last = struct.unpack("<QQ", f.read(16))
print(hex((last - first + 1) * 4096) if last else "")
PY
}
case "$*" in
    "getvar product") echo "product: FroggerPro" >&2 ;;
    "getvar unlocked") echo "unlocked: yes" >&2 ;;
    "getvar battery-soc-ok") echo "battery-soc-ok: $(cat "$FAKE/battery" 2>/dev/null || echo yes)" >&2 ;;
    "getvar current-slot") echo "current-slot: $(<"$FAKE/slot")" >&2 ;;
    "getvar partition-size:userdata") echo "partition-size:userdata:  $(size 13)" >&2 ;;
    "getvar partition-size:ryu_linux") s=$(size 14)
        if [[ -n $s ]]; then echo "partition-size:ryu_linux:  $s" >&2
        else echo "getvar:partition-size:ryu_linux FAILED (remote: 'GetVar Variable Not found')" >&2; exit 1; fi ;;
    "set_active a") echo a > "$FAKE/slot" ;;
    "reboot recovery") echo recovery > "$FAKE/mode" ;;
esac
""")
        self.script(self.fake / "bin/blockdev", f"#!/bin/sh\n[ $1 = --getsz ] && echo {lbas * 8}\n")
        self.script(self.fake / "bin/sgdisk", "#!/bin/sh\n")
        self.script(self.fake / "bin/adb", """#!/usr/bin/env bash
mode=$(<"$FAKE/mode")
[[ $1 != -s ]] || shift 2
[[ $mode == recovery ]] || exit 1
case "$1" in
    get-state) echo recovery; exit ;;
    get-serialno) echo SER1; exit ;;
    root) exit ;;
    reboot) echo fastboot > "$FAKE/mode"; exit ;;
esac
echo "adb $*" >> "$FAKE/calls"
here() { local t=${1//\\/tmp\\/ryu-gpt/$FAKE/gpt}; echo "${t//\\/dev\\/block\\/sda/$FAKE/disk}"; }
case "$1 ${2:-}" in
    push*) cp "$2" "$(here "$3")" ;;
    "shell id") echo 0 ;;
    "shell readlink") echo /dev/block/sda13 ;;
    "shell getprop") echo FroggerPro ;;
    "shell sync"*|"shell echo"*) ;;
    *) command=$(here "${*:2}")
       [[ $command != *repartition-55g* || ! -f $FAKE/cut ]] || exit 1
       SDA_DISK=$FAKE/disk SDA_MOUNTS=$FAKE/mounts SDA_HOLDERS=$FAKE/none \
           sh -c "${command//TMPDIR=\\/tmp/TMPDIR=$FAKE}" ;;
esac
""")

    def table(self):
        with (self.fake / "disk").open("rb") as disk:
            primary = disk.read(6 * 4096)
            disk.seek((61390848 - 5) * 4096)
            return primary, disk.read()

    def test_repartition_writes_the_table_then_formats(self):
        path = self.bundle("A")
        self.stock_phone()
        result = self.run_it("repartition", "--go", answer="y")
        self.assertEqual(result.returncode, 0, result.stdout)
        primary, secondary = self.table()
        self.assertEqual(struct.unpack_from("<QQ", primary, 8192 + 12 * 128 + 32), (2515528, 46972671))
        self.assertEqual(struct.unpack_from("<QQ", primary, 8192 + 13 * 128 + 32), (46972672, 61390591))
        self.assertEqual(primary[8192:], secondary[:16384])
        self.assertEqual(primary[8192:8192 + 12 * 128], self.old[0][8192:8192 + 12 * 128])
        self.assertEqual(self.writes(), ["fastboot set_active a", "fastboot reboot recovery",
                                         "fastboot erase userdata", "fastboot -w"])
        self.assertIn(f"flash-dualboot-clean.sh --nethunter --ryu-dir {path} --check", self.calls())
        self.assertNotIn("--flash", " ".join(self.calls()))
        [saved] = (self.fb / "backups").glob("repartition-*")
        self.assertEqual((saved / "primary.old").read_bytes(), self.old[0])
        self.assertEqual((saved / "secondary.old").read_bytes(), self.old[1])
        self.assertEqual(saved.stat().st_mode & 0o777, 0o700)
        # A second run finds the partition and leaves the phone alone.
        (self.fake / "calls").unlink()
        again = self.run_it("repartition", "--go", answer="y")
        self.assertEqual(again.returncode, 0, again.stdout)
        self.assertIn("already has", again.stdout)
        self.assertEqual(self.writes(), [])

    def test_repartition_stops_without_erasing(self):
        self.bundle("A")
        self.stock_phone()
        for state, message in (({"cut": "x"}, "still has the old one"),
                               ({"mounts": "/dev/block/sda13 /data f2fs\n"}, "still has the old one"),
                               ({"battery": "no"}, "battery is too low")):
            with self.subTest(state):
                self.state(mode="fastboot", mounts="none / rootfs\n")
                (self.fake / "cut").unlink(missing_ok=True)
                self.state(**state)
                result = self.run_it("repartition", "--go", answer="y")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)
                self.assertEqual(self.table(), self.old)
                self.assertFalse({"fastboot erase userdata", "fastboot -w"} & set(self.writes()))
                shutil.rmtree(self.fb / "backups", ignore_errors=True)

    def test_repartition_refuses_unknown_table_and_failed_image_check(self):
        self.bundle("A")
        self.stock_phone()
        with (self.fake / "disk").open("r+b") as disk:   # userdata one block short
            disk.seek(8192 + 12 * 128 + 40)
            disk.write(struct.pack("<Q", 61390841))
        before = self.table()
        self.assertIn("not the stock size", self.run_it("repartition", "--go", answer="y").stdout)
        self.assertEqual(self.table(), before)
        self.assertEqual(self.writes(), [])
        self.script(self.fb / "flash-dualboot-clean.sh", "#!/bin/sh\nexit 1\n")
        (self.fake / "calls").unlink()
        self.assertNotEqual(self.run_it("repartition", "--go", answer="y").returncode, 0)
        self.assertEqual(self.calls(), [])

    def test_misplaced_options_stop(self):
        for args in (["flash"], ["flash", "linux", "--wipe"], ["publish", "rom", "--clean"], ["status", "--go"],
                     ["clean", "images", "--keep", "0"], ["build", "all", "extra"], ["nonsense"],
                     ["repartition", "--wipe"], ["repartition", "all"],
                     ["test", "--go"], ["clean", "out", "--recovery", "ryu"],
                     ["build", "android", "--recovery", "bogus"], ["flash", "A", "--recovery", "ryu"]):
            self.assertNotEqual(self.run_it(*args).returncode, 0, args)
        self.assertEqual(self.calls(), [])

    def test_build_apps_dry_run_and_go(self):
        self.script(self.fb / "build-standalone-apps.sh", STUB)
        bp = self.root / "device/nothing/FroggerPro/apps/KaeruCommon/Android.bp"
        bp.parent.mkdir(parents=True)
        bp.write_text('"--version-code", "50", "--version-name", "1.2.3"\n')
        dry = self.run_it("build", "apps", "--recovery", "ryu")
        self.assertEqual(dry.returncode, 0, dry.stdout)
        self.assertIn("25 standalone Kaeru Suite APKs", dry.stdout)
        self.assertIn("Recovery:    ryu", dry.stdout)
        self.assertEqual(self.calls(), [])
        go = self.run_it("build", "apps", "--recovery", "ryu", "--go", answer="y")
        self.assertEqual(go.returncode, 0, go.stdout)
        self.assertIn(f"build-standalone-apps.sh 1.2.3 --variant user --out-dir {self.root}/out-standalone", self.calls())
        self.assertIn("recovery=ryu", go.stdout)

    def test_flash_recovery_guards_and_writes_recovery_a(self):
        # Missing recovery.img stops before calling fastboot.
        self.assertNotEqual(self.run_it("flash", "recovery").returncode, 0)
        (self.out / "recovery.img").write_bytes(b"rec")
        # Rollback mismatch stops cleanly.
        self.bundle("R", rollback="9")
        bad_rb = self.run_it("flash", "recovery")
        self.assertNotEqual(bad_rb.returncode, 0)
        self.assertIn("Rollback index differs", bad_rb.stdout)
        # Matching rollback: Slot B active refused (protects Linux).
        ok_b = self.bundle("M", rollback="7", age=-10)
        self.state(slot="b")
        bad_slot = self.run_it("flash", "recovery", "--bundle", str(ok_b), "--go", answer="y")
        self.assertNotEqual(bad_slot.returncode, 0)
        self.assertIn("Slot B is active", bad_slot.stdout)
        self.assertEqual(self.writes(), [])
        # Slot A active: dry run writes nothing, --go flashes ONLY recovery_a.
        self.state(slot="a")
        dry = self.run_it("flash", "recovery", "--bundle", str(ok_b))
        self.assertEqual(dry.returncode, 0, dry.stdout)
        self.assertEqual(self.writes(), [])
        go = self.run_it("flash", "recovery", "--bundle", str(ok_b), "--go", answer="y")
        self.assertEqual(go.returncode, 0, go.stdout)
        self.assertEqual(self.writes(), [f"fastboot flash recovery_a {self.out}/recovery.img"])
        # Failing check-ryu-recovery.py stops before writing anything.
        checker = self.fb / "check-ryu-recovery.py"
        checker.write_text("import sys\nprint('FAIL fake check error')\nsys.exit(1)\n")
        bad_chk = self.run_it("flash", "recovery", "--bundle", str(ok_b), "--go", answer="y")
        self.assertNotEqual(bad_chk.returncode, 0)
        self.assertIn("Ryu Recovery check failed", bad_chk.stdout)
        self.assertEqual(self.writes(), [f"fastboot flash recovery_a {self.out}/recovery.img"])
        # Passing check-ryu-recovery.py allows flash recovery to proceed.
        checker.write_text("import sys\nprint('OK')\nsys.exit(0)\n")
        ok_chk = self.run_it("flash", "recovery", "--bundle", str(ok_b), "--go", answer="y")
        self.assertEqual(ok_chk.returncode, 0, ok_chk.stdout)
        self.assertEqual(len(self.writes()), 2)

    def test_publish_site_guards_and_wrangler(self):
        self.assertNotEqual(self.run_it("publish", "site").returncode, 0)
        site = self.fb / "site"
        site.mkdir()
        (site / "updates.json").write_text("[]")
        (site / "downloads.html").write_text("<html></html>")
        self.script(self.fb / "security-check.sh", "#!/bin/sh\nexit 1\n")
        self.assertIn("security-check.sh failed", self.run_it("publish", "site").stdout)
        self.script(self.fb / "security-check.sh", STUB)
        self.script(self.fake / "bin/wrangler", STUB)
        dry = self.run_it("publish", "site")
        self.assertEqual(dry.returncode, 0, dry.stdout)
        self.assertIn("wrangler pages deploy", dry.stdout)
        self.assertFalse([c for c in self.calls() if c.startswith("wrangler ")])
        go = self.run_it("publish", "site", "--go", answer="y")
        self.assertEqual(go.returncode, 0, go.stdout)
        self.assertIn(
            f"wrangler pages deploy {site} --project-name reapingonline --branch main --commit-dirty=true",
            self.calls(),
        )

    def test_test_command_refuses_go_and_summarizes(self):
        pkg = self.root / "device/nothing/FroggerPro/tools/check-kaeru-packaging.py"
        pkg.parent.mkdir(parents=True)
        pkg.write_text("print('pkg ok')\n")
        res = self.run_it("test")
        self.assertEqual(res.returncode, 0, res.stdout)
        self.assertIn("PASS  check-kaeru-packaging.py", res.stdout)
        self.assertIn("Verification summary", res.stdout)
        self.assertIn("1 passed, 0 failed", res.stdout)
        pkg.write_text("raise SystemExit(1)\n")
        bad = self.run_it("test")
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("FAIL  check-kaeru-packaging.py", bad.stdout)

    def test_status_four_repos_and_no_ansi_when_piped(self):
        for rel in ("frogger-build", "device/nothing/FroggerPro", "packages/apps/SetupWizard"):
            repo = self.root / rel
            repo.mkdir(parents=True, exist_ok=True)
            subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
            (repo / "README").write_text("x\n")
            subprocess.run(["git", "-C", str(repo), "add", "README"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)
        st = self.run_it("status")
        self.assertEqual(st.returncode, 0, st.stdout)
        self.assertNotIn("\x1b[", st.stdout)
        for label in ("frogger-build", "FroggerPro", "SetupWizard", "Recovery", "Standalone", "25 apps", "Phone"):
            self.assertIn(label, st.stdout)
        hp = self.run_it("--help")
        self.assertEqual(hp.returncode, 0, hp.stdout)
        self.assertNotIn("\x1b[", hp.stdout)
        self.assertIn("--recovery", hp.stdout)
        self.assertIn("build android|all|release|apps", hp.stdout)
        self.assertIn("flash A|B|both|recovery", hp.stdout)
        self.assertIn("publish rom|apps|site", hp.stdout)

    def test_field_usb_kit_delegates(self):
        shutil.copy2(FB / "make-field-usb-kit.py", self.fb / "make-field-usb-kit.py")
        r = self.run_it("field-usb-kit", "--help")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("ryu-field-kit-v1", r.stdout)


if __name__ == "__main__":
    unittest.main()
