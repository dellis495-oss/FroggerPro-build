#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline checks for the Ryu Arch Step-6 modem QMI daemon PKGBUILDs and helpers."""

import ast
from pathlib import Path
import hashlib
import re
import subprocess
import unittest

FB = Path(__file__).resolve().parent.parent
PKGS_DIR = FB / "arch-ryu" / "pkgs"
NH_ROOTFS = FB / "nethunter-ryu" / "hw" / "rootfs"
SYSTEMD_DIR = NH_ROOTFS / "etc" / "systemd" / "system"

MODEM_PKGS = {
    "qrtr": {
        "url": "https://github.com/linux-msm/qrtr",
        "depends": {"glibc"},
        "provides": {"libqrtr"},
    },
    "rmtfs": {
        "url": "https://github.com/linux-msm/rmtfs",
        "depends": {"glibc", "qrtr", "systemd-libs"},
        "unit": "rmtfs.service",
        "bin": "/usr/bin/rmtfs",
    },
    "tqftpserv": {
        "url": "https://github.com/linux-msm/tqftpserv",
        "depends": {"glibc", "qrtr", "zstd"},
        "unit": "tqftpserv.service",
        "bin": "/usr/bin/tqftpserv",
    },
    "pd-mapper": {
        "url": "https://github.com/linux-msm/pd-mapper",
        "depends": {"glibc", "qrtr", "xz"},
        "unit": "pd-mapper.service",
        "bin": "/usr/bin/pd-mapper",
    },
}


def parse_array(text: str, name: str) -> list[str]:
    match = re.search(rf"^{re.escape(name)}=\((.*?)\)", text, re.MULTILINE | re.DOTALL)
    assert match is not None, f"missing array {name}="
    return re.findall(r"'([^']*)'|\"([^\"]*)\"|(\S+)", match.group(1)) and [
        a or b or c for a, b, c in re.findall(r"'([^']*)'|\"([^\"]*)\"|(\S+)", match.group(1))
    ]


def parse_scalar(text: str, name: str) -> str:
    match = re.search(rf"^{re.escape(name)}=(?:['\"]([^'\"]*)['\"]|(\S+))", text, re.MULTILINE)
    assert match is not None, f"missing scalar {name}="
    return match.group(1) if match.group(1) is not None else match.group(2)


class TestArchModemPkgbuilds(unittest.TestCase):
    def _pkgbuild(self, name: str) -> Path:
        return PKGS_DIR / name / "PKGBUILD"

    def test_all_pkgbuilds_exist_and_pass_bash_n(self):
        for name in MODEM_PKGS:
            pb = self._pkgbuild(name)
            self.assertTrue(pb.is_file(), f"missing {pb}")
            res = subprocess.run(["bash", "-n", str(pb)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"bash -n failed for {pb}: {res.stderr}")

    def test_metadata_arch_urls_and_pinning(self):
        for name, spec in MODEM_PKGS.items():
            text = self._pkgbuild(name).read_text(encoding="utf-8")
            self.assertEqual(parse_scalar(text, "pkgname"), name)
            pkgver = parse_scalar(text, "pkgver")
            self.assertRegex(pkgver, r"^\d+\.\d+(?:\.\d+)?$", f"{name} pkgver must be pinned release")
            self.assertEqual(parse_array(text, "arch"), ["aarch64"])
            self.assertEqual(parse_scalar(text, "url"), spec["url"])
            self.assertIn("BSD-3-Clause", parse_array(text, "license"))

            depends = set(parse_array(text, "depends"))
            self.assertTrue(
                spec["depends"].issubset(depends),
                f"{name} depends {depends} missing {spec['depends'] - depends}",
            )
            if "provides" in spec:
                self.assertTrue(spec["provides"].issubset(set(parse_array(text, "provides"))))

            sources = parse_array(text, "source")
            self.assertTrue(sources, f"{name} missing source")
            for src in sources:
                if src.endswith(".patch"):
                    digest = hashlib.sha256((PKGS_DIR / name / src).read_bytes()).hexdigest()
                    self.assertIn(digest, text, f"{name}: {src} changed without its checksum")
                    continue
                self.assertIn("/archive/refs/tags/v${pkgver}.tar.gz", src)
                self.assertNotIn("git+", src, f"{name} should pin a release tag tarball")

            checksums = parse_array(text, "sha256sums")
            self.assertEqual(len(checksums), len(sources), f"{name} sha256sums count mismatch")
            for csum in checksums:
                if csum != "SKIP":
                    self.assertRegex(csum, r"^[0-9a-f]{64}$", f"{name} invalid sha256")

            # Never pull Debian-built ELFs or Debian android/multiarch lib paths.
            self.assertNotIn("local-builds/slotb-hw", text)
            self.assertNotIn("aarch64-linux-gnu", text)

    def test_pd_mapper_answers_when_files_are_loaded_twice(self):
        self.assertIn("answer-once.patch", self._pkgbuild("pd-mapper").read_text(encoding="utf-8"))
        patch = (PKGS_DIR / "pd-mapper/answer-once.patch").read_text(encoding="utf-8")
        self.assertIn("+	DEFINE_QRTR_PACKET(resp_buf, 4096);", patch)

    def test_qrtr_builds_libqrtr_qrtr_ns_and_systemd_unit(self):
        text = self._pkgbuild("qrtr").read_text(encoding="utf-8")
        self.assertIn("-Dqrtr-ns=enabled", text)
        self.assertIn("-Dsystemd-service=enabled", text)
        self.assertIn("--sbindir=bin", text)
        self.assertIn("/usr/lib/systemd/system", text)

    def test_daemon_pkgbuilds_install_expected_bins_and_units(self):
        for name in ("rmtfs", "tqftpserv", "pd-mapper"):
            spec = MODEM_PKGS[name]
            text = self._pkgbuild(name).read_text(encoding="utf-8")
            self.assertIn(spec["bin"], text, f"{name} should verify {spec['bin']}")
            self.assertIn(
                f"/usr/lib/systemd/system/{spec['unit']}",
                text,
                f"{name} should install /usr/lib/systemd/system/{spec['unit']}",
            )
            # Merged-/usr guard: move any /lib/systemd/system files under /usr/lib/systemd/system.
            self.assertIn("${pkgdir}/lib/systemd/system", text)

        tqftp = self._pkgbuild("tqftpserv").read_text(encoding="utf-8")
        self.assertIn("-Dsystemd-unit-prefix=/usr/lib/systemd/system", tqftp)
        self.assertIn("--sbindir=bin", tqftp)

        rmtfs = self._pkgbuild("rmtfs").read_text(encoding="utf-8")
        self.assertIn("bindir=/usr/bin", rmtfs)
        self.assertIn("servicedir=/usr/lib/systemd/system", rmtfs)

        pd_mapper = self._pkgbuild("pd-mapper").read_text(encoding="utf-8")
        self.assertIn("bindir=/usr/bin", pd_mapper)
        self.assertIn("servicedir=/usr/lib/systemd/system", pd_mapper)
        # /etc/ryu-pd-path is owned by arch-ryu/customize.sh (must not conflict).
        self.assertNotIn('install -Dm644 ryu-pd-path', pd_mapper)
        self.assertNotIn('> "${pkgdir}/etc/ryu-pd-path"', pd_mapper)

    def test_froggerpro_dropin_compatibility(self):
        rmtfs_fg = (SYSTEMD_DIR / "rmtfs.service.d" / "froggerpro.conf").read_text(encoding="utf-8")
        rmtfs_mr = (SYSTEMD_DIR / "rmtfs.service.d" / "zz-ryu-modem-ready.conf").read_text(encoding="utf-8")
        tqftp_fg = (SYSTEMD_DIR / "tqftpserv.service.d" / "froggerpro.conf").read_text(encoding="utf-8")
        pd_mr = (SYSTEMD_DIR / "pd-mapper.service.d" / "zz-ryu-modem-ready.conf").read_text(encoding="utf-8")
        ryu_modem_mr = (SYSTEMD_DIR / "ryu-modem.service.d" / "zz-ryu-modem-ready.conf").read_text(encoding="utf-8")
        customize = (FB / "arch-ryu" / "customize.sh").read_text(encoding="utf-8")

        # rmtfs drop-ins override ConditionPathExists= and ExecStart=/usr/bin/rmtfs -r -P.
        self.assertIn("ConditionPathExists=", rmtfs_fg)
        self.assertIn("ExecStart=/usr/bin/rmtfs -r -P", rmtfs_fg)
        self.assertIn("Requires=ryu-modem-ready.service", rmtfs_mr)

        # tqftpserv drop-in links modem_pr and qca6750 under /run/msm-firmware-loader/target.
        self.assertIn("modem_pr", tqftp_fg)
        self.assertIn("qca6750", tqftp_fg)
        self.assertIn("/run/msm-firmware-loader/target", tqftp_fg)

        # pd-mapper drop-ins require /etc/ryu-pd-path (from customize.sh) and wait for ryu-modem-ready.
        self.assertIn("BindReadOnlyPaths=/etc/ryu-pd-path:/sys/module/firmware_class/parameters/path", customize)
        self.assertIn("Wants=ryu-modem-ready.service", pd_mr)
        self.assertIn("RestartSec=1", pd_mr)

        # ryu-modem guard checks all three daemons are active before booting MSS.
        for unit in ("rmtfs.service", "tqftpserv.service", "pd-mapper.service"):
            self.assertIn(f"is-active --quiet {unit}", ryu_modem_mr)

    def test_modem_helper_scripts_valid_and_no_debian_paths(self):
        ryu_modem = NH_ROOTFS / "usr" / "libexec" / "ryu-modem"
        ryu_mobile_data = NH_ROOTFS / "usr" / "local" / "sbin" / "ryu-mobile-data"
        ryu_watch = NH_ROOTFS / "usr" / "local" / "libexec" / "ryu-mobile-data-watch"
        ryu_ims = NH_ROOTFS / "usr" / "local" / "libexec" / "ryu-ims-data"

        for sh_script in (ryu_modem, ryu_mobile_data):
            res = subprocess.run(["sh", "-n", str(sh_script)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"sh -n failed for {sh_script}: {res.stderr}")

        for py_script in (ryu_watch, ryu_ims):
            ast.parse(py_script.read_text(encoding="utf-8"), filename=str(py_script))

        for script in (ryu_modem, ryu_mobile_data, ryu_watch, ryu_ims):
            body = script.read_text(encoding="utf-8")
            self.assertNotIn("aarch64-linux-gnu", body, f"Debian multiarch path in {script}")
            self.assertNotIn("/etc/network/interfaces", body, f"Debian ifupdown path in {script}")
            self.assertNotIn("apt-get", body, f"Debian apt reference in {script}")
            self.assertNotIn("dpkg", body, f"Debian dpkg reference in {script}")


if __name__ == "__main__":
    unittest.main()
