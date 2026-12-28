# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline tests for the Ryu Arch AudioReach, hexagonrpcd, and call-audio packages."""
import ast
import hashlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

FB = Path(__file__).resolve().parents[1]
PKGS = FB / "arch-ryu/pkgs"
AR_PKG = PKGS / "ryu-audioreach"
HEX_PKG = PKGS / "ryu-hexagonrpcd"
DUALBOOT_AR = FB / "dualboot-45g/audioreach"
HW_ROOTFS = FB / "nethunter-ryu/hw/rootfs"


def _parse_pkgbuild_vars(pkgbuild: Path) -> dict[str, str]:
    """Parse top-level shell assignments from a PKGBUILD with bash."""
    script = (
        f"source {str(pkgbuild)!r}\n"
        "printf 'pkgname=%s\\n' \"$pkgname\"\n"
        "printf 'pkgver=%s\\n' \"$pkgver\"\n"
        "printf 'arch=%s\\n' \"${arch[*]}\"\n"
        "printf 'depends=%s\\n' \"${depends[*]}\"\n"
        "printf 'makedepends=%s\\n' \"${makedepends[*]}\"\n"
        "printf 'provides=%s\\n' \"${provides[*]-}\"\n"
        "printf 'conflicts=%s\\n' \"${conflicts[*]-}\"\n"
        "printf 'source_count=%s\\n' \"${#source[@]}\"\n"
        "printf 'sha_count=%s\\n' \"${#sha256sums[@]}\"\n"
        "for i in \"${!source[@]}\"; do\n"
        "  printf 'SRC:%s\\t%s\\n' \"${source[$i]}\" \"${sha256sums[$i]}\"\n"
        "done\n"
    )
    proc = subprocess.run(["bash", "-euo", "pipefail", "-c", script], capture_output=True, text=True, check=True)
    out = {}
    sources = []
    for line in proc.stdout.splitlines():
        if line.startswith("SRC:"):
            src, sha = line[4:].split("\t", 1)
            sources.append((src, sha))
        elif "=" in line:
            k, v = line.split("=", 1)
            out[k] = v
    out["sources"] = sources
    return out


class RyuArchAudioPkgTests(unittest.TestCase):
    def test_pkgbuild_bash_syntax_and_no_debian_paths(self):
        for pkg_dir in (AR_PKG, HEX_PKG):
            pb = pkg_dir / "PKGBUILD"
            self.assertTrue(pb.is_file(), f"missing {pb}")
            subprocess.run(["bash", "-n", str(pb)], check=True)
            code = "\n".join(ln for ln in pb.read_text().splitlines() if not ln.lstrip().startswith("#"))
            self.assertNotIn("/usr/lib/aarch64-linux-gnu/android", code)
            self.assertNotIn("/usr/include/android", code)
            self.assertNotIn("android-lib", code)
            self.assertNotIn("local-builds/slotb-hw", code)
            self.assertNotIn("/home/ryu/", code)
            # Check .install hooks syntax too.
            for inst in pkg_dir.glob("*.install"):
                subprocess.run(["bash", "-n", str(inst)], check=True)

    def test_ryu_audioreach_metadata_and_checksums(self):
        meta = _parse_pkgbuild_vars(AR_PKG / "PKGBUILD")
        self.assertEqual(meta["pkgname"], "ryu-audioreach")
        self.assertEqual(meta["arch"], "aarch64")
        self.assertEqual(meta["source_count"], meta["sha_count"])
        deps = meta["depends"].split()
        for req in ("glibc", "glib2", "dbus", "expat", "alsa-lib", "alsa-utils"):
            self.assertIn(req, deps)
        # tinyalsa is NOT in official Arch Linux ARM repos; must be built from source.
        self.assertNotIn("tinyalsa", deps)
        # Older than Kali's snapshot, pcm_start() does not prepare the stream and calls have no sound.
        self.assertTrue(any("tinyalsa.git#commit=e43025bbf702eb7dd8edd48c1eb50530c60f1de8" in s
                            for s, _ in meta["sources"]))
        for req_make in ("autoconf", "automake", "libtool", "pkgconf", "git", "python"):
            self.assertIn(req_make, meta["makedepends"].split())

        for src, sha in meta["sources"]:
            if src.startswith("git+") or "::git+" in src:
                self.assertEqual(sha, "SKIP")
            else:
                local = AR_PKG / src
                self.assertTrue(local.is_file(), f"missing source file {local}")
                digest = hashlib.sha256(local.read_bytes()).hexdigest()
                self.assertEqual(sha, digest, f"sha256 mismatch for {src}")

        pb_text = (AR_PKG / "PKGBUILD").read_text()
        self.assertIn("--with-cutils=no", pb_text)
        self.assertIn("--with-syslog", pb_text)
        self.assertIn("--with-ipc_dbus", pb_text)
        self.assertIn("--enable-alsalib", pb_text)
        self.assertIn("--with-use_default_acdb_path", pb_text)
        self.assertIn("--prefix=\"$_p\"", pb_text)
        self.assertIn("DTINYALSA_USES_PLUGINS", pb_text)
        self.assertIn('if [[ -d "$pkgdir$_p/share/man" ]]; then', pb_text)
        self.assertIn('cp -a "$pkgdir$_p/share/man/." "$pkgdir$_p/man/"', pb_text)
        self.assertIn('rm -rf "$pkgdir$_p/share/man"', pb_text)
        self.assertEqual((AR_PKG / "ryu-audioreach.conf").read_text().strip(), "/usr/local/lib")

    def test_ryu_audioreach_helper_sources_match_canonical(self):
        # ryu-voice.c must be the newer slotb-audio version (VCPM + MFC + retry fixes).
        self.assertEqual(
            (AR_PKG / "ryu-voice.c").read_bytes(),
            (FB / "dualboot-45g/slotb-audio/ryu-voice.c").read_bytes(),
        )
        self.assertEqual(
            (AR_PKG / "ryu-agm-route.c").read_bytes(),
            (DUALBOOT_AR / "ryu-agm-route.c").read_bytes(),
        )
        msm_hdr = (AR_PKG / "msm_audio.h").read_text()
        for sym in (
            "IOCTL_MAP_PHYS_ADDR",
            "IOCTL_UNMAP_PHYS_ADDR",
            "IOCTL_MAP_HYP_ASSIGN",
            "IOCTL_UNMAP_HYP_ASSIGN",
        ):
            self.assertIn(sym, msm_hdr)

    def test_ryu_hexagonrpcd_metadata_and_systemd_compat(self):
        meta = _parse_pkgbuild_vars(HEX_PKG / "PKGBUILD")
        self.assertEqual(meta["pkgname"], "ryu-hexagonrpcd")
        self.assertEqual(meta["arch"], "aarch64")
        self.assertEqual(meta["source_count"], meta["sha_count"])
        self.assertIn("hexagonrpc", meta["provides"].split())
        self.assertIn("hexagonrpcd", meta["provides"].split())
        self.assertIn("hexagonrpcd", meta["conflicts"].split())
        for req_make in ("meson", "ninja", "gcc", "git", "python"):
            self.assertIn(req_make, meta["makedepends"].split())

        for src, sha in meta["sources"]:
            if src.startswith("git+") or "::git+" in src:
                self.assertEqual(sha, "SKIP")
            else:
                local = HEX_PKG / src
                self.assertTrue(local.is_file(), f"missing source file {local}")
                digest = hashlib.sha256(local.read_bytes()).hexdigest()
                self.assertEqual(sha, digest, f"sha256 mismatch for {src}")

        pb_text = (HEX_PKG / "PKGBUILD").read_text()
        self.assertIn("--prefix=/usr/local", pb_text)
        self.assertIn("--mandir=man", pb_text)
        self.assertIn('if [[ -d "$pkgdir/usr/local/share/man" ]]; then', pb_text)
        self.assertIn('cp -a "$pkgdir/usr/local/share/man/." "$pkgdir/usr/local/man/"', pb_text)
        self.assertIn('rm -rf "$pkgdir/usr/local/share/man"', pb_text)
        self.assertIn("ln -sfn /usr/local/bin/hexagonrpcd \"$pkgdir/usr/bin/hexagonrpcd\"", pb_text)
        self.assertIn("/usr/lib/systemd/system/hexagonrpcd.service", pb_text)
        self.assertIn("/usr/lib/sysusers.d/hexagonrpcd.conf", pb_text)

        unit = (HEX_PKG / "hexagonrpcd.service").read_text()
        dropin = (HW_ROOTFS / "etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf").read_text()
        self.assertIn("hexagonrpcd_device", unit)
        self.assertIn("hexagonrpcd_dsp", unit)
        self.assertIn("ExecStart=/usr/bin/hexagonrpcd -s -f ${hexagonrpcd_device} -d ${hexagonrpcd_dsp}", unit)
        self.assertIn("Environment=hexagonrpcd_device=/dev/fastrpc-adsp-secure", dropin)
        self.assertIn("Environment=hexagonrpcd_dsp=adsp", dropin)
        self.assertIn("User=fastrpc", unit)
        self.assertIn("fastrpc", (HEX_PKG / "hexagonrpcd.sysusers").read_text())

        audiopd_unit = (HW_ROOTFS / "etc/systemd/system/ryu-audiopd.service").read_text()
        self.assertIn("/usr/local/bin/hexagonrpcd -a -f /dev/fastrpc-adsp-secure -d adsp", audiopd_unit)

    def test_audioreach_and_hexagonrpc_patches_apply_cleanly(self):
        gs_src = DUALBOOT_AR / "audioreach-graphservices"
        gm_src = DUALBOOT_AR / "audioreach-graphmgr"
        hrpc_src = DUALBOOT_AR / "hexagonrpc"
        if not (gs_src.is_dir() and gm_src.is_dir() and hrpc_src.is_dir()):
            self.skipTest("dualboot-45g/audioreach pristine sources not present")

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            # Copy only the files touched by the patches.
            ar_files = [
                "audioreach-graphservices/gsl/src/gsl_main.c",
                "audioreach-graphservices/acdb/Makefile.am",
                "audioreach-graphservices/acdb/ats/Makefile.am",
                "audioreach-graphmgr/plugins/tinyalsa/test/agmplay.c",
                "audioreach-graphmgr/service/src/session_obj.c",
                "audioreach-graphmgr/ipc/DBus/agm_server/src/agm_server_wrapper_dbus.cpp",
                "audioreach-graphmgr/plugins/alsalib/src/agm_io_plugin.c",
                "audioreach-graphmgr/service/src/agm.c",
                "audioreach-graphmgr/service/src/device.c",
                "audioreach-graphmgr/service/Makefile.am",
                "audioreach-graphmgr/ipc/DBus/agm_server/Makefile.am",
                "audioreach-graphmgr/plugins/alsalib/Makefile.am",
                "audioreach-graphmgr/plugins/tinyalsa/Makefile.am",
                "audioreach-graphmgr/plugins/tinyalsa/test/Makefile.am",
            ]
            for rel in ar_files:
                dst = work / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(DUALBOOT_AR / rel, dst)

            subprocess.run(["python3", str(AR_PKG / "patch-audioreach.py"), str(work)], check=True)
            self.assertIn("rc = AR_EOK;", (work / "audioreach-graphservices/gsl/src/gsl_main.c").read_text())
            self.assertIn("$(top_builddir)/ar_osal/libar-osal.la",
                          (work / "audioreach-graphservices/acdb/Makefile.am").read_text())
            self.assertIn("$(top_builddir)/acdb/libar-acdb.la",
                          (work / "audioreach-graphservices/acdb/ats/Makefile.am").read_text())
            self.assertIn("ryu-voice", (work / "audioreach-graphmgr/plugins/tinyalsa/test/Makefile.am").read_text())
            self.assertIn("AGM_ENABLE_ATS", (work / "audioreach-graphmgr/service/src/agm.c").read_text())
            self.assertIn("AGM_FORMAT_PCM_S32_LE", (work / "audioreach-graphmgr/plugins/alsalib/src/agm_io_plugin.c").read_text())
            self.assertIn("g_hash_table_remove", (work / "audioreach-graphmgr/ipc/DBus/agm_server/src/agm_server_wrapper_dbus.cpp").read_text())
            self.assertIn("aif_obj->state = AIF_OPEN;", (work / "audioreach-graphmgr/service/src/session_obj.c").read_text())
            self.assertNotIn("Ensure the filename is within /data directory",
                             (work / "audioreach-graphmgr/plugins/tinyalsa/test/agmplay.c").read_text())
            self.assertNotIn("mixer_get_ctl_by_name_and_device",
                             (work / "audioreach-graphmgr/service/src/device.c").read_text())
            self.assertIn("$(top_builddir)/snd_parser/libsndcardparser.la",
                          (work / "audioreach-graphmgr/service/Makefile.am").read_text())
            self.assertIn("$(top_builddir)/service/libagm.la",
                          (work / "audioreach-graphmgr/ipc/DBus/agm_server/Makefile.am").read_text())
            self.assertIn("$(top_builddir)/ipc/DBus/agm_client/libagmclient.la",
                          (work / "audioreach-graphmgr/plugins/alsalib/Makefile.am").read_text())
            self.assertIn("$(top_builddir)/ipc/DBus/agm_client/libagmclient.la",
                          (work / "audioreach-graphmgr/plugins/tinyalsa/Makefile.am").read_text())

            # Test hexagonrpc patches cleanly.
            hrpc_work = work / "hexagonrpc/hexagonrpcd"
            hrpc_work.mkdir(parents=True)
            shutil.copy2(hrpc_src / "hexagonrpcd/rpcd.c", hrpc_work / "rpcd.c")
            shutil.copy2(hrpc_src / "hexagonrpcd/listener.c", hrpc_work / "listener.c")
            subprocess.run(
                ["python3", str(HEX_PKG / "hexagonrpcd-audiopd-patch.py"), str(work / "hexagonrpc")],
                check=True,
            )
            subprocess.run(
                [
                    "patch", "-Np1", "--batch",
                    "-d", str(work / "hexagonrpc"),
                    "-i", str(HEX_PKG / "hexagonrpcd-listener-keep-serving.patch"),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            rpcd = (hrpc_work / "rpcd.c").read_text()
            self.assertIn("FASTRPC_IOCTL_INIT_CREATE_STATIC", rpcd)
            self.assertIn('"audiopd"', rpcd)
            listener = (hrpc_work / "listener.c").read_text()
            self.assertIn("Replying with error 0x%x and continuing", listener)

    def test_ryu_call_audio_dbus_interface_and_paths(self):
        ca_path = HW_ROOTFS / "usr/local/libexec/ryu-call-audio"
        ca_text = ca_path.read_text()
        tree = ast.parse(ca_text, filename=str(ca_path))

        self.assertIn('NAME = "org.mobian_project.CallAudio"', ca_text)
        self.assertIn('PATH = "/org/mobian_project/CallAudio"', ca_text)
        self.assertIn('"/usr/local/bin/ryu-voice"', ca_text)
        self.assertIn('"/usr/local/bin/ryu-agm-route"', ca_text)
        self.assertIn('"/usr/local/bin/ryu-audio-output"', ca_text)

        # Verify expected D-Bus methods/signals exist on CallAudio class.
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "CallAudio")
        methods = {n.name for n in cls.body if isinstance(n, ast.FunctionDef)}
        for name in ("SelectMode", "EnableSpeaker", "MuteMic", "Get", "GetAll", "Set", "PropertiesChanged"):
            self.assertIn(name, methods)

        # Verify systemd user unit and D-Bus activation file match.
        user_unit = (HW_ROOTFS / "usr/local/lib/systemd/user/ryu-call-audio.service").read_text()
        self.assertIn("BusName=org.mobian_project.CallAudio", user_unit)
        self.assertIn("ExecStart=/usr/local/libexec/ryu-call-audio", user_unit)

        dbus_svc = (HW_ROOTFS / "usr/local/share/dbus-1/services/org.mobian_project.CallAudio.service").read_text()
        self.assertIn("Name=org.mobian_project.CallAudio", dbus_svc)
        self.assertIn("Exec=/usr/local/libexec/ryu-call-audio", dbus_svc)
        self.assertIn("SystemdService=ryu-call-audio.service", dbus_svc)

    def test_systemd_and_alsa_wiring_matches_prefix(self):
        agm_unit = (HW_ROOTFS / "etc/systemd/system/ryu-agm.service").read_text()
        self.assertIn("ExecStart=/usr/local/bin/agm_server", agm_unit)
        self.assertIn("BusName=org.Qti.AgmService", agm_unit)
        alsa_conf = (HW_ROOTFS / "etc/alsa/conf.d/60-ryu-agm.conf").read_text()
        self.assertIn("/usr/local/lib/alsa-lib/libasound_module_pcm_agm.so", alsa_conf)
        self.assertIn("/usr/local/lib/alsa-lib/libasound_module_ctl_agm.so", alsa_conf)
        route_sh = (HW_ROOTFS / "usr/local/libexec/ryu-audio-route").read_text()
        self.assertIn("/usr/local/bin/ryu-agm-route", route_sh)
        # No accidental duplicate /usr/lib vs /usr/local/lib mismatch in PKGBUILD.
        pb_ar = (AR_PKG / "PKGBUILD").read_text()
        self.assertIsNone(re.search(r"--prefix=/usr(?![/a-zA-Z0-9_-])", pb_ar))


if __name__ == "__main__":
    unittest.main()
