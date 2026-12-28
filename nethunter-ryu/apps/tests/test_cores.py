# SPDX-License-Identifier: GPL-3.0-only
"""The Android apps' own test cases (PrivacyToolsTest.kt, QrPayloadParserTest.kt), and the Linux parts."""
import ctypes as C
import datetime
import importlib.util
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
import unittest
import unittest.mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_privacy_core as priv  # noqa: E402
import kaeru_camera_core as cam  # noqa: E402
import kaeru_qr_core as qr  # noqa: E402


class Privacy(unittest.TestCase):
    def test_links(self):
        got = priv.clean_link("https://nam01.safelinks.protection.outlook.com/?url=https%3A%2F%2Fexample.org%2Farticle%3Fid%3D42%26"
                              "utm_source%3Dnewsletter%26fbclid%3Dabc123&data=05")
        self.assertEqual((got.clean, got.unwrapped, got.removed),
                         ("https://example.org/article?id=42", ["Microsoft SafeLinks"], ["utm_source", "fbclid"]))
        self.assertEqual(priv.clean_link("https://shop.example.org/item?id=7&ref=nav&tag=aff-20", "Strict").clean,
                         "https://shop.example.org/item?id=7")
        self.assertEqual(priv.clean_link("https://example.org/page?a=1&b=2", "Remove all").clean, "https://example.org/page")
        self.assertEqual(priv.clean_link("https://www.google.com/url?q=https%3A%2F%2Ffsf.org%2F%3Fgclid%3D999&sa=U").clean, "https://fsf.org/")
        self.assertFalse(priv.clean_link("https://notgoogle.com.evil.org/url?q=https%3A%2F%2Fa.b").unwrapped)
        puny = priv.clean_link("http://xn--pple-43d.com/login")
        self.assertTrue(puny.punycode and puny.lookalike and puny.unencrypted)
        self.assertEqual(priv.clean_link("https://a.org/x?q=1#top").clean, "https://a.org/x?q=1#top")
        for odd in ("", "hello there", "https://[bad", "https://xn--\u00e9.com"):
            priv.clean_link(odd)

    def test_secrets(self):
        made, bits = priv.password(24, symbols=False)
        self.assertEqual(len(made), 24)
        self.assertGreater(bits, 100)
        self.assertFalse(set(made) & set(priv.CONFUSING))
        self.assertEqual(len(priv.words()), 7776)
        phrase, bits = priv.passphrase(6, " ")
        self.assertEqual(len(phrase.split()), 6)
        self.assertGreater(bits, 77)
        self.assertEqual(len(priv.token("Hex")[0]), 64)
        self.assertRegex(priv.token("UUID")[0], r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")

    def test_password_check(self):
        weak = " ".join(priv.check_password("P@ssw0rd2024qwerty").warnings)
        for part in ("next to each other", "year", "common word"):
            self.assertIn(part, weak)
        strong = priv.check_password("k9#Vx!mP2$qL8@nR4%tZ7^wB")
        self.assertEqual((strong.warnings, strong.tier), ([], 4))
        self.assertEqual(priv.check_password("").tier, 0)

    def test_hidden_text(self):
        got = priv.inspect_text("p\u0430ypal.com\u202e\u200b" + "".join(chr(0xE0000 + ord(c)) for c in "SECRET"))
        self.assertEqual((got.direction, got.tags, got.message, got.invisible, got.lookalikes, got.mixed),
                         (1, 6, "SECRET", 1, 1, True))
        self.assertEqual((got.clean, got.plain), ("p\u0430ypal.com", "paypal.com"))
        self.assertEqual(len(priv.LOOKALIKE), 50)
        for seen, plain in priv.LOOKALIKE.items():
            self.assertFalse(seen.isascii(), seen)
            self.assertTrue(plain.isascii(), plain)

    def test_phone_checks(self):
        text = ('tcp LISTEN 0 128 0.0.0.0:22 0.0.0.0:* users:(("sshd",pid=1,fd=3))\ntcp LISTEN 0 9 127.0.0.1:631 0.0.0.0:*\n'
                'tcp LISTEN 0 9 [::1]:631 [::]:*\nudp UNCONN 0 0 127.0.0.53%lo:53 0.0.0.0:*\nudp UNCONN 0 0 *:5353 *:*\n')
        self.assertEqual(priv.listeners(text), {(22, "tcp"): "sshd", (5353, "udp"): ""})
        log = "[2026-12-01T10:00:00+0000] [PACMAN] starting full system upgrade\n[2026-12-20T10:00:00+0000] [PACMAN] Running 'pacman -S x'\n"
        self.assertEqual(priv.update_age(log, datetime.date(2026, 12, 27)), 26)
        self.assertIsNone(priv.update_age("", datetime.date(2026, 12, 27)))
        self.assertEqual(len(priv.posture()), len(priv.CHECKS))

    def test_phone_checks_on_kali(self):
        log = ("\nStart-Date: 2026-12-01  10:00:00\nCommandline: apt full-upgrade\nUpgrade: a:arm64 (1, 2)\nEnd-Date: 2026-12-01  10:05:00\n"
               "\nStart-Date: 2026-12-20  10:00:00\nCommandline: apt install upgrade-tool-x\nInstall: x\nEnd-Date: 2026-12-20  10:01:00\n"
               "\nStart-Date: 2026-12-22  10:00:00\nRequested-By: ryu (1000)\nCommandline: apt-get install vim\nEnd-Date: 2026-12-22  10:01:00\n")
        self.assertEqual(priv.apt_update_age(log, datetime.date(2026, 12, 28)), 27)
        self.assertIsNone(priv.apt_update_age("", datetime.date(2026, 12, 28)))
        for lock, idle, state in (("true", "uint32 120", priv.GOOD), ("true", "uint32 0", priv.FIX), ("false", "uint32 120", priv.FIX), (None, None, priv.NOTE)):
            with unittest.mock.patch.object(priv, "run", lambda *a: lock if a[-1] == "lock-enabled" else idle):
                self.assertEqual(priv.check_lock_phosh().state, state, (lock, idle))


class Codes(unittest.TestCase):
    def test_links(self):
        got = qr.parse("https://example.com/item?id=42&utm_source=x&fbclid=y&gclid=z#top")
        self.assertEqual((got.clean_url, got.risk), ("https://example.com/item?id=42#top", qr.SAFE))
        for text, risk, word in (("https://xn--pple-43d.com/login", qr.HIGH, "Punycode"), ("http://bit.ly/3xyz", qr.CAUTION, "shortener"),
                                 ("https://bank.com@evil.xyz/auth", qr.HIGH, "sign-in name"), ("https://192.168.1.1/", qr.HIGH, "IP address"),
                                 ("https://a.com:99999/", qr.HIGH, "broken")):
            got = qr.parse(text)
            self.assertEqual(got.risk, risk, text)
            self.assertIn(word, " ".join(got.warnings))

    def test_kinds(self):
        wifi = qr.parse(r"WIFI:T:WPA;S:Lab\:Net;P:S3cr\;et!;H:true;;")
        self.assertEqual(wifi.wifi, {"ssid": "Lab:Net", "password": "S3cr;et!", "security": "WPA", "hidden": True})
        self.assertIn(("Password", "S3cr;et!", True), wifi.fields)
        self.assertEqual(qr.parse("WIFI:T:nopass;S:FreeAirport;;").risk, qr.CAUTION)
        otp = qr.parse("otpauth://totp/Kaeru:alice@example.com?secret=JBSWY3DPEHPK3PXP&issuer=Kaeru&digits=6&period=30")
        self.assertEqual(otp.title, "Kaeru")
        self.assertIn(("Secret", "JBSWY3DPEHPK3PXP", True), otp.fields)
        self.assertEqual(qr.parse("BEGIN:VCARD\nVERSION:3.0\nFN:Ada Lovelace\nEMAIL:ada@example.org\nEND:VCARD").title, "Ada Lovelace")
        self.assertEqual(qr.parse("bitcoin:bc1qxy2kgdy?amount=0.01").risk, qr.CAUTION)
        self.assertEqual(qr.parse("4006381333931", "EAN-13").kind, "Product barcode")
        for text in ("", "WIFI:", "otpauth://", "MECARD:;", "geo:", "sms:", "mailto:", "\\"):
            qr.parse(text)

    def test_history_keeps_no_secrets(self):
        with tempfile.TemporaryDirectory() as top:
            log = qr.History(Path(top, "a/history.json"))
            self.assertFalse(log.add(qr.parse("WIFI:T:WPA;S:Home;P:hunter22;;")))
            self.assertTrue(log.add(qr.parse("hello")) and log.add(qr.parse("https://a.org")) and log.add(qr.parse("hello")))
            self.assertEqual([i["text"] for i in log.items()], ["hello", "https://a.org"])
            self.assertEqual(stat.S_IMODE(log.path.stat().st_mode), 0o600)
            log.path.write_text("[1, {")
            self.assertEqual(log.items(), [])

    @unittest.skipUnless(shutil.which("qrencode") and shutil.which("ZXingReader") and shutil.which("magick"), "needs the QR tools")
    def test_round_trip(self):
        self.round_trip()

    @unittest.skipUnless(shutil.which("qrencode") and importlib.util.find_spec("zxingcpp") and shutil.which("magick"), "needs python3-zxing-cpp")
    def test_round_trip_with_the_python_library(self):
        real = shutil.which
        with unittest.mock.patch.object(shutil, "which", lambda n, *a, **k: None if n == "ZXingReader" else real(n, *a, **k)):
            self.round_trip()

    def round_trip(self):
        for text in ("https://example.org/?a=1", qr.wifi_text('My "home"; net', "p:a;s,s\\w"), "Ry\u016b Arch \U0001F438\nline two", "x" * 900):
            side, data = qr.pixels(qr.encode(text), 6)
            with tempfile.TemporaryDirectory() as top:
                Path(top, "a.ppm").write_bytes(b"P6 %d %d 255\n" % (side, side) + data)
                subprocess.run(["magick", f"{top}/a.ppm", f"{top}/a.png"], check=True)
                self.assertEqual(qr.decode(f"{top}/a.png"), [(text, "QR Code")])
        with self.assertRaises(qr.QrError):
            qr.encode("x" * 5000)


class Camera(unittest.TestCase):
    """Without a camera: a made-up scene goes through the real picture library."""
    W, H = 256, 128

    @classmethod
    def setUpClass(cls):
        if not shutil.which("clang"):
            raise unittest.SkipTest("needs clang")
        cls.top = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.top.cleanup)
        lib = Path(cls.top.name, "lib.so")
        subprocess.run(["clang", "-O2", "-shared", "-fPIC", "-nostdlib", "-ffreestanding", "-fno-builtin", "-fno-stack-protector", "-Wall", "-Werror",
                        "-fsanitize=undefined,bounds", "-fsanitize-trap=undefined,bounds", "-o", str(lib),
                        str(Path(__file__).resolve().parents[2] / "camera/kaeru_pixels.c")], check=True)
        with unittest.mock.patch.object(cam, "find", lambda *_: str(lib)):
            cls.pixels = cam.Pixels()

    def raw(self, lens, colour):
        """Packed 10-bit frame of one colour (r, g, b above black), laid out like that lens's sensor."""
        _, rx, ry, _ = cam.LENSES[lens]
        r, g, b = (v + cam.BLACK for v in colour)
        out = bytearray()
        for y in range(self.H):
            row = [(r if x % 2 == rx else g) if y % 2 == ry else (g if x % 2 == rx else b) for x in range(4)]
            out += (bytes(v >> 2 for v in row) + bytes([sum((v & 3) << 2 * k for k, v in enumerate(row))])) * (self.W // 4)
        return out

    def test_colours_of_every_lens(self):
        stride = self.W * 5 // 4
        for lens in cam.LENSES:
            session = cam.Session(lens, {"turn": 90}, self.pixels, None, None)
            session.light.r = session.light.b = 1.0
            look = session.look(types.SimpleNamespace(w=self.W, h=self.H, stride=stride))
            for strong, colour in enumerate(((400, 80, 80), (80, 400, 80), (80, 80, 400))):
                raw = self.raw(lens, colour)
                view = (C.c_uint8 * (64 * 32 * 4))()
                m = self.pixels.preview(look, C.addressof(C.c_char.from_buffer(raw)), view, 64, 32, (self.W // 2, self.H // 2), 16)
                pixel = list(view[(16 * 64 + 32) * 4:(16 * 64 + 32) * 4 + 3])
                self.assertEqual(max(range(3), key=pixel.__getitem__), strong, (lens, colour, pixel))
                self.assertEqual(m.sharp, 0)

    def test_light_settles_and_stays_in_range(self):
        for scene in (2.0, 60.0, 4000.0, 3e6):                       # from nearly dark to sunlight
            light = cam.Light()

            def step():
                got = light.seconds * light.gain
                level = min(1023 - cam.BLACK, scene * got)
                m = cam.Measure()
                m.n, m.r, m.g, m.b = 1000, int(level * 1000), int(level * 1000), int(level * 1000)
                m.hist[min(63, int(level) >> 4)] = 1000
                light.step(m, got)
                self.assertLessEqual(light.seconds, cam.SLOW + 1e-9)
                self.assertTrue(1 <= light.gain <= light.most and 1 <= light.extra <= cam.MOST_EXTRA)
                return light.seconds * light.gain * light.extra
            seen = [step() for _ in range(200)][-20:]
            self.assertLess(max(seen) / min(seen), 1.15, scene)

    def test_focus_finds_the_peak(self):
        for peak in (0.0, 0.33, 0.42, 0.9, 1.0):
            focus = cam.Focus()
            where, frames = focus.begin(), 0
            while focus.busy:
                move = focus.step(100 / (1 + (12 * (where - peak)) ** 2))
                where, frames = (where if move is None else move), frames + 1
                self.assertLess(frames, 100)
            self.assertAlmostEqual(where, peak, delta=0.05)

    def test_photo_asked_for_while_closing_is_answered(self):
        session = cam.Session("wide", {}, self.pixels, None, lambda _: None)
        said = []
        session.ask_photo(lambda _: said.append("photo"), said.append)
        try:
            session.run()                                            # the empty table makes it fail at once
        except Exception:
            pass
        self.assertEqual(said, ["the camera was closed first"])

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
    def test_video_is_whole_whatever_the_microphone_does(self):
        noise = "import sys,time\nwhile 1: sys.stdout.buffer.write(b'\\1\\2'*4800); sys.stdout.flush(); time.sleep(.05)"
        for name, script, sound in (("good", noise, True), ("late", "import time; time.sleep(1)\n" + noise, True),
                                    ("backlog", "import sys,time; time.sleep(1); sys.stdout.buffer.write(bytes(192000*2))\n" + noise, True),
                                    ("dead", "import time; time.sleep(60)", False), ("gone", "", False)):
            with self.subTest(name), tempfile.TemporaryDirectory() as top:
                fake, film = Path(top, "parec"), Path(top, "v.mp4")
                fake.write_text(f"#!{sys.executable}\n{script}\n")
                fake.chmod(0o755)
                with unittest.mock.patch.dict(cam.os.environ, {"PATH": top + ":" + cam.os.environ["PATH"]}):
                    recorder, start = cam.Recorder(film, 64, 48, 90, False), time.monotonic()
                    while time.monotonic() - start < 2:
                        recorder.add(bytes(64 * 48 * 4))
                        time.sleep(1 / 30)
                    self.assertIsNone(recorder.finish())
                self.assertEqual(recorder.sound, sound)
                lengths = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=duration", "-of", "csv=p=0", str(film)],
                                         capture_output=True, text=True, check=True).stdout.split()
                self.assertEqual(len(lengths), 2)
                for length in lengths:
                    self.assertAlmostEqual(float(length), 2, delta=0.35)

    def test_names_never_overwrite(self):
        with tempfile.TemporaryDirectory() as top:
            names = {cam.name_for(top, "IMG", ".jpg") for _ in range(3)}
            self.assertEqual(len(names), 3)
            self.assertTrue(all(stat.S_IMODE(n.stat().st_mode) == 0o600 for n in names))


if __name__ == "__main__":
    unittest.main()
