# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline tests for Ryu Arch Step-6 sensor PKGBUILDs (libssc, iio-sensor-proxy-ssc) and wiring."""
import hashlib
import json
import subprocess
import unittest
from pathlib import Path

FB = Path(__file__).resolve().parents[1]
PKGS = FB / "arch-ryu/pkgs"
LIBSSC_DIR = PKGS / "libssc"
ISP_DIR = PKGS / "iio-sensor-proxy-ssc"


def load_pkgbuild_vars(pkgbuild: Path) -> dict:
    script = r'''
set -euo pipefail
source "$1"
python3 - "$pkgname" "$pkgver" "$pkgrel" "$url" \
    -- "${arch[@]}" \
    -- "${depends[@]}" \
    -- "${makedepends[@]}" \
    -- "${provides[@]+"${provides[@]}"}" \
    -- "${conflicts[@]+"${conflicts[@]}"}" \
    -- "${source[@]}" \
    -- "${sha256sums[@]}" <<'PY'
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
    "url": meta[3],
    "arch": groups[0],
    "depends": groups[1],
    "makedepends": groups[2],
    "provides": groups[3],
    "conflicts": groups[4],
    "source": groups[5],
    "sha256sums": groups[6],
}))
PY
'''
    res = subprocess.run(["bash", "-c", script, "_", str(pkgbuild)], capture_output=True, text=True, check=True)
    return json.loads(res.stdout)


class ArchSensorPkgsTests(unittest.TestCase):
    def test_pkgbuild_shell_syntax(self):
        for pkgbuild in (LIBSSC_DIR / "PKGBUILD", ISP_DIR / "PKGBUILD"):
            self.assertTrue(pkgbuild.is_file(), f"missing {pkgbuild}")
            subprocess.run(["bash", "-n", str(pkgbuild)], check=True)

    def test_libssc_pkgbuild(self):
        pkgbuild = LIBSSC_DIR / "PKGBUILD"
        text = pkgbuild.read_text()
        data = load_pkgbuild_vars(pkgbuild)
        self.assertEqual(data["pkgname"], "libssc")
        self.assertEqual(data["arch"], ["aarch64"])
        for dep in ("glib2", "libqmi", "libqrtr-glib", "protobuf-c", "libgudev"):
            self.assertIn(dep, data["depends"])
        for mdep in ("git", "meson", "ninja", "pkgconf"):
            self.assertIn(mdep, data["makedepends"])
        self.assertIn("meson setup build", text)
        self.assertIn("meson compile -C build", text)
        self.assertIn("meson install -C build --destdir", text)
        self.assertIn("arch=('aarch64')", text)
        self.assertEqual(len(data["source"]), len(data["sha256sums"]))
        self.assertIn("codeberg.org/DylanVanAssche/libssc.git#tag=v", data["source"][0])

    def test_iio_sensor_proxy_ssc_pkgbuild(self):
        pkgbuild = ISP_DIR / "PKGBUILD"
        text = pkgbuild.read_text()
        data = load_pkgbuild_vars(pkgbuild)
        self.assertEqual(data["pkgname"], "iio-sensor-proxy-ssc")
        self.assertEqual(data["arch"], ["aarch64"])
        self.assertEqual(data["provides"], ["iio-sensor-proxy"])
        self.assertEqual(data["conflicts"], ["iio-sensor-proxy"])
        self.assertIn("provides=('iio-sensor-proxy')", text)
        self.assertIn("conflicts=('iio-sensor-proxy')", text)
        self.assertIn("arch=('aarch64')", text)
        for dep in ("glib2", "libgudev", "libssc", "polkit"):
            self.assertIn(dep, data["depends"])
        for mdep in ("git", "meson", "ninja", "pkgconf", "systemd"):
            self.assertIn(mdep, data["makedepends"])
        self.assertIn("-Dssc-support=enabled", text)
        self.assertIn("-Dsystemdsystemunitdir=/usr/lib/systemd/system", text)
        self.assertIn("-Dudevrulesdir=/usr/lib/udev/rules.d", text)
        self.assertIn("iio-sensor-proxy.service", text)
        self.assertIn("80-iio-sensor-proxy.rules", text)
        self.assertIn("meson setup build iio-sensor-proxy", text)
        self.assertEqual(len(data["source"]), len(data["sha256sums"]))
        self.assertIn("gitlab.freedesktop.org/hadess/iio-sensor-proxy.git#tag=", data["source"][0])

    def test_iio_sensor_proxy_ssc_dropin_and_checksum(self):
        pkgbuild = ISP_DIR / "PKGBUILD"
        dropin = ISP_DIR / "50-ssc.conf"
        data = load_pkgbuild_vars(pkgbuild)
        self.assertTrue(dropin.is_file())
        self.assertIn("50-ssc.conf", data["source"])
        idx = data["source"].index("50-ssc.conf")
        expected_sha = hashlib.sha256(dropin.read_bytes()).hexdigest()
        self.assertEqual(data["sha256sums"][idx], expected_sha)
        conf = dropin.read_text()
        self.assertIn("[Service]", conf)
        self.assertIn("AF_QIPCRTR", conf)
        self.assertIn("PrivateDevices=no", conf)

    def test_sensor_udev_and_hexagonrpcd_consistency(self):
        ssc_rules = (FB / "nethunter-ryu/hw/rootfs/etc/udev/rules.d/59-froggerpro-ssc.rules").read_text()
        self.assertIn('SUBSYSTEM=="misc"', ssc_rules)
        self.assertIn('KERNEL=="fastrpc-adsp-secure"', ssc_rules)
        self.assertIn("ssc-accel", ssc_rules)
        self.assertIn("ssc-proximity", ssc_rules)

        hex_conf = (FB / "nethunter-ryu/hw/rootfs/etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf").read_text()
        self.assertIn("ConditionKernelVersion=\n", hex_conf)
        self.assertIn("DefaultDependencies=no", hex_conf)
        self.assertIn("After=msm-firmware-loader.service local-fs.target", hex_conf)
        self.assertIn("Environment=hexagonrpcd_device=/dev/fastrpc-adsp-secure", hex_conf)
        self.assertIn("Environment=hexagonrpcd_dsp=adsp", hex_conf)

        accel_arch = (FB / "arch-ryu/99-ryu-accel.rules").read_text()
        accel_slotb = (FB / "dualboot-45g/slotb-sensors/61-froggerpro-accel-mount.rules").read_text()
        matrix = 'ENV{ACCEL_MOUNT_MATRIX}="-1, 0, 0; 0, -1, 0; 0, 0, 1"'
        self.assertIn(matrix, accel_arch)
        self.assertIn(matrix, accel_slotb)
        self.assertIn('KERNEL=="fastrpc-adsp-secure"', accel_slotb)

        inputs = (FB / "arch-ryu/inputs.sh").read_text()
        for expected in (
            "etc/udev/rules.d/59-froggerpro-ssc.rules",
            "etc/systemd/system/hexagonrpcd.service.d/froggerpro.conf",
            "99-ryu-accel.rules",
            "var/lib/droid-juicer/sensors",
        ):
            self.assertIn(expected, inputs)

        customize = (FB / "arch-ryu/customize.sh").read_text()
        self.assertIn("hexagonrpcd.service.d/ryu-files.conf", customize)
        self.assertIn("-d ${hexagonrpcd_dsp} -R /var/lib/droid-juicer/sensors/\n", customize)

        stage = (FB / "nethunter-ryu/stage-slotb-hw.sh").read_text()
        for expected in (
            "var/lib/droid-juicer/sensors/vendor/etc/sensors/sns_reg_config",
            "var/lib/droid-juicer/sensors/mnt/vendor/persist/sensors/registry",
        ):
            self.assertIn(expected, stage)


if __name__ == "__main__":
    unittest.main()
