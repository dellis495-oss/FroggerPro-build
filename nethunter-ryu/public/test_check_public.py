# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Run: python3 nethunter-ryu/public/test_check_public.py"""
import importlib.util
import io
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("check_public", HERE / "check-public.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)
SLOT = subprocess.run(["python3", HERE.parents[1] / "solo/login_slot.py", "--empty"],
                      capture_output=True, check=True).stdout
GOOD = {"etc/shadow": b"root:!*:1::::::\nryu:!:1::::::\ndaemon:*:1::::::\n", "etc/ryu-login-slot": SLOT,
        "etc/machine-id": b""}


def problems(files, words=(), vendor=None):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        for name, data in files.items():
            info = tarfile.TarInfo("./" + name)
            info.size, info.mode = len(data), 0o600
            t.addfile(info, io.BytesIO(data))
    raw.seek(0)
    with tarfile.open(fileobj=raw, mode="r|") as t:
        return check.problems(t, words, vendor)


class CheckPublic(unittest.TestCase):
    def test_clean(self):
        self.assertEqual(problems(GOOD), [])

    def test_every_private_item_is_refused(self):
        sensors = "var/lib/droid-juicer/sensors/mnt/vendor/persist/sensors/registry/registry/x.fac_cal.bias"
        for extra in ({"etc/shadow": b"ryu:$6$a$b:1::::::\n"}, {"etc/shadow": b"ryu::1::::::\n"},
                      {"etc/shadow-": b"ryu:$6$a$b:1::::::\n"},
                      {"etc/ssh/ssh_host_rsa_key": b"k"}, {"etc/ssl/private/a.key": b"k"}, {sensors: b"{}"},
                      {"etc/NetworkManager/system-connections/home.nmconnection": b"psk"},
                      {"etc/machine-id": b"0123\n"}, {"root/.ssh/authorized_keys": b"k"},
                      {"etc/ryu-login-slot": b"short"}, {"etc/notes": b"my-word"}):
            self.assertTrue(problems({**GOOD, **extra}, ["my-word"]), extra)

    def test_root_without_a_password_is_refused(self):
        rules = "etc/polkit-1/rules.d/50-ryu-control.rules"
        ours = HERE.parents[4] / "../ryu-linux/ryu-linux-base" / rules
        old = b'''polkit.addRule(function(action, subject) {
            if (action.id == "org.freedesktop.policykit.exec" && subject.isInGroup("wheel")) {
                var allowed = ["/usr/bin/ryu-mode", "/usr/bin/systemctl"];
                if (allowed.indexOf(action.lookup("program")) !== -1) return polkit.Result.YES; } });'''
        self.assertTrue(problems({**GOOD, rules: old}))
        self.assertTrue(problems({**GOOD, rules: old.replace(b'"program"', b'"command_line"')}))
        # Rules that pass arguments to dangerous root tools must also be refused.
        for bad_rule in (
            b'polkit.addRule(function(a, s) { if (a.id == "org.freedesktop.policykit.exec" && a.lookup("command_line") == "/usr/bin/systemctl start x") return polkit.Result.YES; });',
            b'polkit.addRule(function(a, s) { if (a.id == "org.freedesktop.policykit.exec" && a.lookup("command_line") == "/usr/bin/nft -f /tmp/x") return polkit.Result.YES; });',
            b'polkit.addRule(function(a, s) { if (a.id == "org.freedesktop.policykit.exec" && a.lookup("command_line") == "/bin/sh -c id") return polkit.Result.YES; });',
            b'polkit.addRule(function(a, s) { if (a.id == "org.freedesktop.policykit.exec" && a.lookup("command_line") == "/usr/bin/ryu-box run kali id") return polkit.Result.YES; });',
        ):
            self.assertTrue(problems({**GOOD, rules: bad_rule}), bad_rule)
        self.assertTrue(problems({**GOOD, "etc/sudoers.d/x": b"ryu ALL=(ALL) NOPASSWD: ALL\n"}))
        self.assertEqual(problems({**GOOD, "etc/sudoers.d/x": b"# NOPASSWD: ALL\n%wheel ALL=(ALL:ALL) ALL\n"}), [])
        if ours.exists():
            self.assertEqual(problems({**GOOD, rules: ours.read_bytes()}), [])

    def test_vendor_files_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "secret.bin").write_bytes(b"v" * 300)
            (Path(tmp) / "regulatory.db").write_bytes(b"r" * 300)
            vendor = check.digests([tmp])
        self.assertTrue(problems({**GOOD, "usr/share/renamed": b"v" * 300}, vendor=vendor))
        self.assertEqual(problems({**GOOD, "usr/lib/firmware/regulatory.db": b"r" * 300}, vendor=vendor), [])
        for line in (HERE / "vendor-files").read_text().splitlines()[1:]:
            dest = line.split()[2]
            dest += "/x" if dest.endswith("etc/sensors") else ""
            if not dest.endswith("wigig.ini"):
                self.assertTrue(problems({**GOOD, dest: b"x"}), dest)

    def test_dictionary_skips_word_scan_only(self):
        words_file = "usr/share/kaeru-keyboard/words.tsv"
        self.assertEqual(problems({**GOOD, words_file: b"Ollie\t10\nreaps\t5\n"}, ["Ollie", "reaps"]), [])
        self.assertTrue(problems({**GOOD, "etc/notes": b"Ollie\n"}, ["Ollie"]))
        with tempfile.TemporaryDirectory() as tmp:
            blob = b"v" * 300
            (Path(tmp) / "secret.bin").write_bytes(blob)
            vendor = check.digests([tmp])
        self.assertTrue(problems({**GOOD, words_file: blob}, vendor=vendor))

    def test_public_contact_address_is_not_a_login_name(self):
        header = b"# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>\n"
        self.assertEqual(problems({**GOOD, "usr/bin/tool": header}, ["reaper@"]), [])
        for private in (b"reaper@my-pc", b"reaper@reapingonline.org.lan", b"<reaper@gmail.com>"):
            self.assertTrue(problems({**GOOD, "usr/bin/tool": header + private}, ["reaper@"]), private)

    def test_login_name_inside_a_longer_name_is_someone_else(self):
        credit = b"2019 Laurence Parry <greenreaper@gmail.com>\n"      # protobuf's copyright file
        self.assertEqual(problems({**GOOD, "usr/share/doc/x/copyright": credit}, ["reaper@"]), [])
        self.assertTrue(problems({**GOOD, "etc/notes": b"key reaper@pc"}, ["reaper@"]))
        self.assertTrue(problems({**GOOD, "etc/notes": b"xmy-wordx"}, ["my-word"]))

    def test_no_slot(self):
        self.assertTrue(problems({k: v for k, v in GOOD.items() if "slot" not in k}))


if __name__ == "__main__":
    unittest.main()
