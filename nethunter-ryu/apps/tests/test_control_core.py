# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for kaeru_control_core."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

LIB = Path(__file__).resolve().parents[1] / "lib"
sys.path.insert(0, str(LIB))

import kaeru_control_core as ctrl


class ControlCoreTests(unittest.TestCase):
    def test_services_allowlist_and_toggle(self):
        calls = []

        def runner(argv, timeout=15.0):
            calls.append(argv)
            if "is-active" in argv:
                return 0, "active\n", ""
            return 0, "", ""

        svcs = ctrl.list_services(runner=runner, which=lambda _: "/usr/bin/systemctl")
        self.assertTrue(any(s["name"] == "tor" and s["active"] for s in svcs))
        with self.assertRaises(ctrl.ControlError):
            ctrl.toggle_service("evil;rm -rf /", True, runner=runner, which=lambda _: "/usr/bin/systemctl")
        res = ctrl.toggle_service("tor", False, runner=runner, which=lambda _: "/usr/bin/systemctl")
        self.assertEqual(res["action"], "stop")

    def test_doctor_parser(self):
        payload = json.dumps({"status": "ok", "summary": "All digests match", "selinux": {"status": "ok", "detail": "enforcing"}})
        rep = ctrl.parse_doctor_output(payload, returncode=0)
        self.assertEqual(rep.status, "ok")
        self.assertEqual(len(rep.checks), 1)
        bad = ctrl.parse_doctor_output("TAMPER DETECTED on boot_a", returncode=1)
        self.assertEqual(bad.status, "fail")
        # What ryu-doctor really prints, and an empty answer, which is no proof that all is well.
        real = {"overall": "ok", "failed": [], "checks": {"boot_tripwire": {"status": "ok", "detail": "match"}}}
        rep = ctrl.parse_doctor_output(json.dumps(real))
        self.assertEqual((rep.status, [c["name"] for c in rep.checks]), ("ok", ["boot_tripwire"]))
        real["checks"]["ids"] = {"status": "warn", "detail": "active_alerts=unknown"}
        self.assertEqual(ctrl.parse_doctor_output(json.dumps(real)).status, "warn")
        self.assertEqual(ctrl.parse_doctor_output("").status, "warn")

    def test_usb_gadget_safety(self):
        with self.assertRaises(ctrl.ControlError):
            ctrl.set_usb_gadget_mode("invalid-mode")
        with self.assertRaises(ctrl.ControlError):
            ctrl.set_usb_gadget_mode("mass-storage-ro", iso_path=None)
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "not-iso.txt"
            bad.write_text("x")
            with self.assertRaises(ctrl.ControlError):
                ctrl.set_usb_gadget_mode("mass-storage-ro", iso_path=bad)
            iso = Path(tmp) / "live.iso"
            iso.write_bytes(b"iso")
            link = Path(tmp) / "link.iso"
            link.symlink_to(iso)
            with self.assertRaises(ctrl.ControlError):
                ctrl.set_usb_gadget_mode("mass-storage-ro", iso_path=link)
            seen = []

            def runner(argv, timeout=15.0):
                seen.append(argv)
                return 0, "", ""

            ctrl.set_usb_gadget_mode("mass-storage-ro", iso_path=iso, runner=runner, which=lambda c: "/usr/bin/ryu-usb-gadget" if "gadget" in c else None)
            self.assertEqual(seen[0][-1], str(iso))

    def test_helpers_exist_in_the_linux_image(self):
        build = LIB.parents[2]
        self.assertTrue((build / "nethunter-ryu/hw/rootfs" / ctrl.SWITCH_ANDROID.lstrip("/")).is_file())
        tools = build.parents[2] / "ryu-linux/ryu-linux-base/bin"
        if not tools.is_dir():
            self.skipTest("ryu-linux is not next to this repository")
        for name in (ctrl.DOCTOR_BIN, ctrl.GADGET_BIN):
            self.assertTrue((tools / name).is_file(), name)

    def test_handoff_queue_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "bundle.kcase"
            good.write_bytes(b"abc")
            target = root / "secret.txt"
            target.write_bytes(b"xyz")
            link = root / "link.kcase"
            link.symlink_to(target)
            items = ctrl.list_handoff_queue(root)
            names = [i["name"] for i in items]
            self.assertIn("bundle.kcase", names)
            self.assertNotIn("link.kcase", names)
            with self.assertRaises(ctrl.ControlError):
                ctrl.remove_handoff_item("../escape", root)
            with self.assertRaises(ctrl.ControlError):
                ctrl.remove_handoff_item("link.kcase", root)
            self.assertTrue(ctrl.remove_handoff_item("bundle.kcase", root))
            self.assertFalse(good.exists())

    def test_clip_bridge_stdin_and_validation(self):
        with self.assertRaises(ctrl.ControlError):
            ctrl.validate_clip_slot("../bad")
        with self.assertRaises(ctrl.ControlError):
            ctrl.validate_clip_slot(".hidden")
        with self.assertRaises(ctrl.ControlError):
            ctrl.clip_put("secret", ttl=0, which=lambda _: "/usr/sbin/ryu-shared.sh")
        with self.assertRaises(ctrl.ControlError):
            ctrl.clip_put("a" * (ctrl.CLIP_MAX_BYTES + 1), which=lambda _: "/usr/sbin/ryu-shared.sh")
        with self.assertRaises(ctrl.ControlError):
            ctrl.clip_put("secret", which=lambda _: None)

        seen_put = []

        def stdin_runner(argv, input_data, timeout=15.0):
            seen_put.append((argv, input_data))
            return 0, "ok\n", ""

        res = ctrl.clip_put(
            "top-secret-token",
            slot="ops-1",
            ttl=120,
            once=True,
            label="token",
            stdin_runner=stdin_runner,
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertEqual(res["slot"], "ops-1")
        self.assertEqual(res["once"], True)
        argv, stdin_data = seen_put[0]
        self.assertEqual(stdin_data, "top-secret-token")
        # Secret must NEVER appear in argv.
        self.assertFalse(any("top-secret-token" in arg for arg in argv))
        self.assertIn("--once", argv)

        got = ctrl.clip_get(
            "ops-1",
            once=True,
            runner=lambda a, timeout=15.0: (0, "top-secret-token\n", ""),
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertEqual(got["content"], "top-secret-token")
        self.assertTrue(got["sensitive"])

        cleared = ctrl.clip_clear(
            "ops-1",
            runner=lambda a, timeout=15.0: (0, "cleared\n", ""),
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertTrue(cleared["cleared"])

        with self.assertRaises(ctrl.ControlError):
            ctrl.clip_get("ops-1", which=lambda _: None)
        with self.assertRaises(ctrl.ControlError):
            ctrl.clip_clear("ops-1", which=lambda _: None)

    def test_switch_to_android_requires_confirm(self):
        with self.assertRaises(ctrl.ControlError):
            ctrl.trigger_switch_to_android(confirmed=False)
        calls = []
        with mock.patch.object(ctrl.os, "access", return_value=True), mock.patch.object(ctrl.os, "geteuid", return_value=1000):
            ctrl.trigger_switch_to_android(
                confirmed=True,
                runner=lambda argv, timeout=15.0: (calls.append(argv), (0, "", ""))[1],
                which=lambda c: "/usr/bin/pkexec" if c == "pkexec" else None,
            )
        self.assertEqual(calls, [["pkexec", ctrl.SWITCH_ANDROID]])


if __name__ == "__main__":
    unittest.main()
