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

    def test_backup_helpers_validation_and_parsers(self):
        with self.assertRaises(ctrl.ControlError):
            ctrl.validate_backup_app("not-allowed")
        with self.assertRaises(ctrl.ControlError):
            ctrl.validate_backup_id("../escape")
        with self.assertRaises(ctrl.ControlError):
            ctrl.validate_backup_keep(0)
        with self.assertRaises(ctrl.ControlError):
            ctrl.validate_backup_keep(1001)
        with self.assertRaises(ctrl.ControlError):
            ctrl.backup_list(which=lambda _: None)
        with self.assertRaises(ctrl.ControlError):
            ctrl.backup_verify(which=lambda _: None)
        with self.assertRaises(ctrl.ControlError):
            ctrl.backup_prune("kaeru-pass", 3, which=lambda _: None)

        raw_list = (
            '{"app":"kaeru-pass","id":"snap1","bytes":128,"origin":"linux"}\n'
            '{"app":"kaeru-notes","id":"snap2","bytes":256,"origin":"android"}\n'
        )
        items = ctrl.backup_list(
            runner=lambda a, timeout=15.0: (0, raw_list, ""),
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertEqual([i["id"] for i in items], ["snap1", "snap2"])

        with self.assertRaises(ctrl.ControlError):
            ctrl.parse_backup_list("{broken-json")

        v_ok = ctrl.backup_verify(
            runner=lambda a, timeout=30.0: (0, "OK app=kaeru-pass id=snap1 bytes=128\nchecked=1 ok=1 failed=0\n", ""),
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertEqual(v_ok["status"], "ok")
        self.assertEqual(v_ok["ok"], 1)

        v_fail = ctrl.backup_verify(
            runner=lambda a, timeout=30.0: (1, "FAIL app=kaeru-pass id=snap1 reason=hmac_mismatch\nchecked=1 ok=0 failed=1\n", ""),
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertEqual(v_fail["status"], "fail")
        self.assertEqual(v_fail["failed"], 1)

        v_empty = ctrl.parse_backup_verify("checked=0 ok=0 failed=0\n", returncode=0)
        self.assertEqual(v_empty["status"], "empty")

        pr = ctrl.backup_prune(
            "kaeru-pass",
            2,
            runner=lambda a, timeout=20.0: (0, "pruned=3 kept=2 app=kaeru-pass\n", ""),
            which=lambda c: "/usr/sbin/ryu-shared.sh" if "ryu-shared" in c else None,
        )
        self.assertEqual(pr["pruned"], 3)
        self.assertEqual(pr["kept"], 2)

    def test_posture_summary_and_no_baseline(self):
        import kaeru_privacy_core as priv

        base_snap = priv.capture_linux_posture_snapshot(
            timestamp_utc="2026-12-30T20:00:00Z",
            ss_output="",
            sshd_config_text="PermitRootLogin no\nPasswordAuthentication no\n",
            suid_binaries=["/usr/bin/sudo"],
            firewall_active=True,
            sysctls={
                "kptr_restrict": 2,
                "dmesg_restrict": 1,
                "yama.ptrace_scope": 1,
                "unprivileged_bpf_disabled": 1,
                "randomize_va_space": 2,
            },
        )
        drifted_snap = priv.capture_linux_posture_snapshot(
            timestamp_utc="2026-12-30T21:00:00Z",
            ss_output="tcp LISTEN 0 128 0.0.0.0:2222 0.0.0.0:*\n",
            sshd_config_text="PermitRootLogin yes\nPasswordAuthentication no\n",
            suid_binaries=["/usr/bin/sudo"],
            firewall_active=False,
            sysctls={
                "kptr_restrict": 0,
                "dmesg_restrict": 1,
                "yama.ptrace_scope": 1,
                "unprivileged_bpf_disabled": 1,
                "randomize_va_space": 2,
            },
        )
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            no_base = ctrl.get_posture_summary(baseline_path=missing, snapshot=base_snap)
            self.assertEqual(no_base["status"], "no_baseline")
            self.assertFalse(no_base["has_baseline"])
            self.assertIn("No baseline", no_base["summary"])

            bfile = Path(tmp) / "baseline.kpa1.json"
            priv.save_posture_baseline(bfile, base_snap)
            clean = ctrl.get_posture_summary(baseline_path=bfile, snapshot=base_snap)
            self.assertEqual(clean["status"], "ok")
            self.assertEqual(clean["drift_count"], 0)

            drift = ctrl.get_posture_summary(baseline_path=bfile, snapshot=drifted_snap)
            self.assertEqual(drift["status"], "drift")
            self.assertGreater(drift["drift_count"], 0)

            link = Path(tmp) / "link.json"
            link.symlink_to(bfile)
            err = ctrl.get_posture_summary(baseline_path=link, snapshot=base_snap)
            self.assertEqual(err["status"], "error")

    def test_usb_field_kit_discover_and_verify(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Empty scan root -> honest empty list
            self.assertEqual(ctrl.discover_usb_field_kits(roots=[root]), [])

            kit = root / "usb1" / "KaeruOS" / "field-kit-test"
            (kit / "linux").mkdir(parents=True)
            boot = kit / "linux" / "boot.img"
            payload = b"ANDROID!bootdata"
            boot.write_bytes(payload)
            manifest = {
                "format": "ryu-field-kit-v1",
                "kit_id": "20261231-nh",
                "created_utc": "2026-12-31T10:00:00Z",
                "linux": {
                    "distro": "nethunter",
                    "layout": "ryu_linux",
                    "images": [{
                        "partition": "boot",
                        "file": "linux/boot.img",
                        "bytes": len(payload),
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    }],
                },
            }
            (kit / "manifest.json").write_text(json.dumps(manifest))

            # Symlinked kit directory must be ignored
            sym_kit = root / "usb1" / "KaeruOS" / "field-kit-link"
            sym_kit.symlink_to(kit)

            found = ctrl.discover_usb_field_kits(roots=[root])
            self.assertEqual(len(found), 1)
            self.assertEqual(found[0]["kit_id"], "20261231-nh")

            ok = ctrl.verify_usb_field_kit(kit)
            self.assertEqual(ok["status"], "ok")
            self.assertEqual(ok["ok"], 1)

            # Tamper 1 byte -> fail-closed
            boot.write_bytes(b"ANDROID!bootdatX")
            bad = ctrl.verify_usb_field_kit(kit)
            self.assertEqual(bad["status"], "fail")
            self.assertEqual(bad["failed"], 1)

            # Traversal path in manifest -> fail-closed
            manifest["linux"]["images"][0]["file"] = "../escape.img"
            (kit / "manifest.json").write_text(json.dumps(manifest))
            trav = ctrl.verify_usb_field_kit(kit)
            self.assertEqual(trav["status"], "fail")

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
