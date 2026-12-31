# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Kaeru Camera without its window: light, colour, focus, zoom, photos and video for the Phone (4a) Pro's four cameras."""
from concurrent.futures import ThreadPoolExecutor
import ctypes as C
import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import queue
import re
import select
import shutil
import subprocess
import sys
import threading
import time

from kaeru_camera_device import Camera, CameraError

TABLES = ("/usr/share/ryukaeru/cameras.json", "~/.local/share/ryukaeru/cameras.json")
LIBRARIES = ("/usr/lib/ryukaeru/libkaeru-pixels.so", "~/.local/lib/ryukaeru/libkaeru-pixels.so")
# What each lens shows next to the main camera, its red pixel's place and how much its corners need lifting.
LENSES = {"ultrawide": (0.6, 0, 0, 700), "wide": (1.0, 0, 0, 500), "tele": (3.5, 1, 1, 300), "front": (1.0, 1, 0, 600)}
BLACK, WORKERS = 64, 6
FAST, SLOW, MOST_EXTRA = 1 / 30, 1 / 15, 4.0        # longest light in a normal and a dark place, and digital gain after that


class Look(C.Structure):
    _fields_ = [(n, C.c_int32) for n in "w h stride x0 y0 cw ch black red_x red_y wb_r wb_b shade".split()] + [("m", C.c_int32 * 9), ("curve", C.c_uint8 * 1024)]


class Measure(C.Structure):
    _fields_ = [(n, C.c_int64) for n in "r g b n clipped sharp sharp_n".split()] + [("hist", C.c_uint32 * 64)]


def curve():
    """Screen brightness for each light level: the sRGB curve with slightly deeper shadows and softer highlights."""
    out = []
    for i in range(1024):
        v = i / 959
        v = v if v < 0.8 else 0.8 + 0.2 * (1 - 2.718281828 ** (-(v - 0.8) / 0.2))          # shoulder
        v = min(v, 1.0)
        s = 12.92 * v if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
        s = s + 0.10 * (s * s * (3 - 2 * s) - s)
        out.append(round(255 * min(max(s, 0), 1)))
    return out


def matrix(saturation=1.0):
    """Sensor colours to screen colours. Each row adds up to 1, so greys stay grey."""
    base = ((1.62, -0.48, -0.14), (-0.24, 1.46, -0.22), (-0.02, -0.52, 1.54))
    grey = (0.25, 0.65, 0.10)
    return [round(1024 * (g + saturation * (v - g))) for row in base for v, g in zip(row, grey)]


def find(paths, what):
    for p in map(os.path.expanduser, paths):
        if os.path.exists(p):
            return p
    raise CameraError(f"{what} is missing. Reinstall Kaeru Camera.")


class Pixels:
    """The image library, run on several cores."""

    def __init__(self, path=None):
        self.lib = C.CDLL(path or find(LIBRARIES, "The image library"))
        self.pool = ThreadPoolExecutor(WORKERS)
        i, p = C.c_int32, C.c_void_p
        self.lib.kaeru_preview.argtypes = [p, p, p, i, i, i, i, i, i, i, p]
        self.lib.kaeru_merge.argtypes = [p, p, i, i, p, i, i]
        self.lib.kaeru_colour.argtypes = [p, p, p, p, i, i]
        self.lib.kaeru_blur.argtypes = [p, p, i, i, i, i, i, i]
        self.lib.kaeru_photo.argtypes = [p, p, p, p, p, i, i, i, i, i]
        for f in ("preview", "merge", "colour", "blur", "photo"):
            getattr(self.lib, "kaeru_" + f).restype = None

    def spread(self, total, work, parts=WORKERS):
        edges = [total * k // parts for k in range(parts + 1)]
        for job in [self.pool.submit(work, a, b) for a, b in zip(edges, edges[1:]) if b > a]:
            job.result()

    def preview(self, look, raw, out, ow, oh, spot, radius):
        parts = [Measure() for _ in range(4)]
        edges = [oh * k // 4 for k in range(5)]
        jobs = [self.pool.submit(self.lib.kaeru_preview, C.byref(look), raw, out, ow, oh, edges[k], edges[k + 1], spot[0], spot[1], radius, C.byref(parts[k]))
                for k in range(4)]
        for job in jobs:
            job.result()
        total = Measure()
        for m in parts:
            for n in "r g b n clipped sharp sharp_n".split():
                setattr(total, n, getattr(total, n) + getattr(m, n))
            for k in range(64):
                total.hist[k] += m.hist[k]
        return total

    def photo(self, look, raws, turn, mirror, gain):
        """RGB picture, upright, from one or more raw frames. Returns (bytes, width, height)."""
        w, h, hw, hh = look.w, look.h, look.w // 2, look.h // 2
        whole = (C.c_uint16 * (w * h))()
        frames = (C.c_void_p * len(raws))(*raws)
        noise = max(4, round(3 * gain ** 0.5))
        self.spread(h, lambda a, b: self.lib.kaeru_merge(C.byref(look), frames, len(raws), noise, whole, a, b))
        planes = [(C.c_int16 * (hw * hh))() for _ in range(2)]
        self.spread(hh, lambda a, b: self.lib.kaeru_colour(C.byref(look), whole, planes[0], planes[1], a, b))
        spare = (C.c_int16 * (hw * hh))()
        radius = 1 if gain < 3 else 2 if gain < 8 else 4
        for plane in planes:
            for _ in range(2):
                self.spread(hh, lambda a, b: self.lib.kaeru_blur(plane, spare, hw, hh, radius, 0, a, b))
                self.spread(hw, lambda a, b: self.lib.kaeru_blur(spare, plane, hw, hh, radius, 1, a, b))
        ow, oh = (look.ch, look.cw) if turn in (90, 270) else (look.cw, look.ch)
        out = bytearray(ow * oh * 3)
        view = (C.c_uint8 * len(out)).from_buffer(out)
        sharp = 700 if gain < 3 else 450 if gain < 8 else 250
        self.spread(look.ch, lambda a, b: self.lib.kaeru_photo(C.byref(look), whole, planes[0], planes[1], view, turn, mirror, sharp, a, b))
        del view
        return out, ow, oh


class Light:
    """Automatic brightness and white balance. One step per frame."""

    def __init__(self):
        self.seconds, self.gain, self.bias = 1 / 60, 2.0, 0.0
        self.r, self.b = 1.9, 1.7
        self.settled, self.extra, self.most = 0, 1.0, 16.0

    def step(self, m, got):
        """m: what the frame measured. got: light (seconds x gain) that frame was made with."""
        total = sum(m.hist) or 1
        mean = sum(m.hist[k] * (k + 0.5) for k in range(64)) / total / 60                 # 0 to 1 of the usable range
        seen, high = 0, 63
        for k in range(63, -1, -1):
            seen += m.hist[k]
            if seen > total * 0.02:
                high = k
                break
        want = 0.20 * 2 ** self.bias
        mean, high = mean * self.extra, min(63, high * self.extra)
        ratio = want / max(mean, 0.002)
        if m.clipped > total * 0.02 and ratio > 0.5:
            ratio = min(ratio, 0.8)                                                      # bright parts are lost: darken
        elif ratio > 1:
            ratio = min(ratio, max(1.0, 56 / (high + 1)) * 1.5)                          # leave room for bright parts
        ratio = min(max(ratio, 0.25), 4.0)
        self.settled = self.settled + 1 if abs(ratio - 1) < 0.12 else 0
        now = self.seconds * self.gain * self.extra
        light = got * self.extra * ratio if abs(ratio - 1) > 0.05 else now
        light = now + (light - now) * 0.45                                               # frames in flight still have the old light
        self.split(light)
        if m.n > total * 0.05:
            r = min(max(m.g / max(m.r, 1), 1.0), 3.4)
            b = min(max(m.g / max(m.b, 1), 1.0), 3.8)
            speed = 0.12
            self.r += (r - self.r) * speed
            self.b += (b - self.b) * speed

    def split(self, light):
        """Long exposure first, then gain. Whole mains-light periods stop banding in lamp light."""
        light = max(light, 1e-6)
        seconds = min(light, FAST)
        if light / FAST > self.most / 2:
            seconds = min(light / (self.most / 2), SLOW)
        flicker = 1 / 120
        if seconds > flicker:
            seconds = int(seconds / flicker + 1e-6) * flicker
        self.seconds, self.gain = seconds, min(max(light / seconds, 1.0), self.most)
        self.extra = min(max(light / seconds / self.gain, 1.0), MOST_EXTRA)


class Focus:
    """Finds the sharpest lens position: a coarse sweep, then a fine one around the best."""

    def __init__(self):
        self.plan = self.scores = None
        self.where, self.wait, self.fine = 0.5, 0, False

    @property
    def busy(self):
        return self.plan is not None

    def begin(self):
        self.plan = [k / 11 for k in range(12)]
        self.scores, self.fine, self.wait = [], False, 3
        self.where = self.plan[0]
        return self.where

    def step(self, score):
        """Feed one frame's sharpness. Returns a new lens position, or None to stay."""
        if not self.busy:
            return None
        if self.wait:
            self.wait -= 1
            return None
        self.scores.append((score, self.where))
        top, best = max(self.scores)
        past = not self.fine and len(self.scores) > 3 and all(s < top * 0.6 for s, _ in self.scores[-2:]) and top > 0.5
        if len(self.scores) < len(self.plan) and not past:           # past: the peak is clearly behind us
            self.where, self.wait = self.plan[len(self.scores)], 2
            return self.where
        if not self.fine:
            self.plan = [min(max(best + d / 60, 0), 1) for d in range(-5, 6, 2)]
            self.scores, self.fine, self.wait, self.where = [], True, 3, self.plan[0]
        else:
            self.plan, self.where = None, best
        return self.where


class Session(threading.Thread):
    """One open camera on its own thread. on_frame(rgba, width, height, info) and on_error(text) run on that thread."""

    def __init__(self, name, table, pixels, on_frame, on_error, zoom=1.0):
        super().__init__(daemon=True, name=f"camera-{name}")
        self.name_, self.table, self.pixels = name, table, pixels
        self.on_frame, self.on_error = on_frame, on_error
        self.light, self.focus = Light(), Focus()
        self.light.most = table.get("max_gain", 16.0)
        self.zoom, self.spot, self.requests = zoom, (0.5, 0.5), queue.Queue()
        self.stopping = threading.Event()
        self.recorder, self.tilt = None, 0           # tilt: extra turn when the phone is held sideways
        self.curve_, self.matrix_ = curve(), matrix()
        self.frames = 0

    # called from anywhere
    def stop(self): self.stopping.set()
    def ask_photo(self, done, failed): self.requests.put(("photo", done, failed, time.monotonic()))
    def look_at(self, x, y): self.requests.put(("spot", x, y))

    def look(self, cam):
        _, rx, ry, shade = LENSES[self.name_]
        z = max(1.0, self.zoom)
        cw, ch = int(cam.w / z) // 8 * 8, int(cam.h / z) // 8 * 8
        bright = [round(v * self.light.extra) for v in self.matrix_]
        return Look(cam.w, cam.h, cam.stride, (cam.w - cw) // 4 * 2, (cam.h - ch) // 4 * 2, cw, ch, BLACK, rx, ry,
                    round(1024 * self.light.r), round(1024 * self.light.b), shade, (C.c_int32 * 9)(*bright), (C.c_uint8 * 1024)(*self.curve_))

    def run(self):
        try:
            with Camera(self.table) as cam:
                cam.set_light(self.light.seconds, self.light.gain)
                has_focus = "focus" in self.table
                if has_focus:
                    cam.focus(0.4)
                cam.start()
                ow, oh = 1024 if cam.w == 4096 else 820, 768 if cam.w == 4096 else 616
                first = True
                while not self.stopping.is_set():
                    frame = cam.next()
                    look, sx, sy = self.look(cam), *self.spot
                    spot = (look.x0 + int(sx * look.cw), look.y0 + int(sy * look.ch))
                    out = bytearray(ow * oh * 4)
                    view = (C.c_uint8 * len(out)).from_buffer(out)
                    raw = C.addressof(C.c_char.from_buffer(frame.data))
                    m = self.pixels.preview(look, raw, view, ow, oh, spot, look.ch // 8)
                    del view
                    got = frame.lines * cam.line_time * frame.gain
                    cam.give_back(frame)
                    if not self.focus.busy:
                        self.light.step(m, got)
                        cam.set_light(self.light.seconds, self.light.gain)
                    self.frames += 1
                    if has_focus:
                        if first and (self.light.settled > 3 or self.frames > 45):
                            first = False
                            cam.focus(self.focus.begin())
                        else:
                            move = self.focus.step(m.sharp / max(m.sharp_n, 1))
                            if move is not None:
                                cam.focus(move)
                    self.on_frame(out, ow, oh, {"focusing": self.focus.busy, "seconds": self.light.seconds, "gain": self.light.gain})
                    if self.recorder:
                        self.recorder.add(out)
                    self._requests(cam, has_focus)
                if any(q[0] == "photo" for q in list(self.requests.queue)):
                    self.focus.plan = None                  # pressed just before leaving: still take it
                    self._requests(cam, has_focus)
        except CameraError as e:
            self.on_error(str(e))
        except Exception as e:  # shown to the person, not lost with the thread
            self.on_error(f"The camera stopped: {e}")
            raise
        finally:
            if self.recorder:
                self.recorder.finish()
            while not self.requests.empty():                # nobody waits forever for a photo
                kind, *more = self.requests.get_nowait()
                if kind == "photo":
                    more[1]("the camera was closed first")

    def _requests(self, cam, has_focus):
        try:
            kind, *more = self.requests.get_nowait()
        except queue.Empty:
            return
        if kind == "spot" and self.stopping.is_set():
            return
        if kind == "spot":
            self.spot = tuple(min(max(v, 0.05), 0.95) for v in more)
            if has_focus:
                cam.focus(self.focus.begin())
            return
        done, failed, asked = more
        if self.focus.busy and time.monotonic() - asked < 2:        # let it finish first, but never miss the moment
            return self.requests.put((kind, *more))
        try:
            many = 1 if self.light.gain < 1.5 else 3 if self.light.gain < 4 else 4
            frames = [cam.next() for _ in range(many)]
            raws = [C.addressof(C.c_char.from_buffer(f.data)) for f in frames]
            picture = self.pixels.photo(self.look(cam), raws, (self.table["turn"] + self.tilt) % 360, False, self.light.gain)
            for f in frames:
                cam.give_back(f)
        except CameraError as e:
            failed(e)
            raise
        done(picture)


def name_for(folder, kind, ending):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    base = time.strftime(f"{kind}_%Y%m%d_%H%M%S")
    for k in range(100):
        path = folder / (base + (f"_{k}" if k else "") + ending)
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            return path
        except FileExistsError:
            continue
    raise CameraError("Can't name the new file")


class Recorder:
    """Video from the preview pictures, made by ffmpeg on the CPU. Nothing about the place or phone is stored."""

    def __init__(self, path, w, h, turn, mirror, sound=True, rate=30):
        if not shutil.which("ffmpeg"):
            raise CameraError("Video needs ffmpeg")
        turns = {90: ["transpose=clock"], 270: ["transpose=cclock"], 0: []}[turn] + (["hflip"] if mirror else [])
        self.command = lambda ear: ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-use_wallclock_as_timestamps", "1", "-i", "pipe:0",
            *(["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", f"pipe:{ear}"] if ear is not None else []), "-vf", ",".join(turns + ["format=yuv420p"]), "-r", str(rate), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22",
            *(["-c:a", "aac", "-b:a", "128k"] if ear is not None else []), "-map_metadata", "-1", "-movflags", "+faststart", str(path)]
        self.path, self.error, self.started = path, None, time.monotonic()
        self.sound, self.process = sound, None         # sound: False once it is clear that the microphone gave nothing
        self.filled = 0.0                              # seconds of silence put in where the microphone was late
        self.line, self.dropped = queue.Queue(12), 0
        self.thread = threading.Thread(target=self._feed, daemon=True)
        self.thread.start()

    def add(self, picture):
        try:
            self.line.put_nowait(picture)
        except queue.Full:
            self.dropped += 1

    def dead(self):
        return self.process is not None and self.process.poll() is not None

    def _listen(self, out, done):
        """Pass the microphone on to ffmpeg, with silence wherever it is late, so that the picture never waits for it."""
        rate, late, sent, heard = 48000 * 4, 0.3, 0, False     # bytes a second; the microphone may need over a second to start
        start, microphone = time.monotonic(), None
        try:
            microphone = subprocess.Popen(["parec", "--format=s16le", "--rate=48000", "--channels=2", "--latency-msec=50"],
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        except OSError:
            pass
        try:
            with open(out, "wb", buffering=0) as pipe:
                open_ear = microphone is not None
                while True:
                    ending, data = done.is_set(), b""
                    if open_ear and select.select([microphone.stdout], [], [], 0 if ending else 0.05)[0]:
                        data = os.read(microphone.stdout.fileno(), 65536)
                        open_ear = bool(data)
                    elif not ending and not open_ear:
                        time.sleep(0.05)
                    due = int((time.monotonic() - start) * rate) - sent - len(data)
                    if due > late * rate or (ending and due > 0):
                        gap = due // 4 * 4
                        self.filled += gap / rate
                        sent += gap
                        pipe.write(bytes(gap))
                    if data:
                        heard = True
                        if due < -late * rate:            # sound that waited through a stall: silence already stands in its place
                            data = data[:max(0, len(data) + due) // 4 * 4]
                        sent += len(data)
                        pipe.write(data)
                    if ending:
                        break
        except OSError:
            pass                                          # ffmpeg is gone; finish() reports why
        finally:
            self.sound = heard
            if microphone:
                microphone.kill()
                microphone.wait()
                microphone.stdout.close()

    def _feed(self):
        ear = mouth = None
        if self.sound:
            ear, mouth = os.pipe()
        self.process = subprocess.Popen(self.command(ear), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        pass_fds=() if ear is None else (ear,))
        done = threading.Event()
        if ear is not None:
            os.close(ear)
            listener = threading.Thread(target=self._listen, args=(mouth, done), daemon=True)
            listener.start()
        while (picture := self.line.get()) is not None:
            try:
                if self.process.poll() is None:
                    self.process.stdin.write(picture)
            except OSError:
                pass                                      # finish() reports why; keep emptying the line
        done.set()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        if ear is not None:
            listener.join(10)

    def finish(self):
        """Close the file. Returns an error text, or None."""
        if self.error is not None or (self.process and self.process.returncode is not None):
            return self.error
        self.line.put(None)
        self.thread.join(20)
        if self.process is None:
            return "the video tool did not start"
        try:
            self.process.wait(30)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        text = self.process.stderr.read().decode(errors="replace").strip()
        self.process.stderr.close()
        if self.process.returncode:
            self.error = text.splitlines()[-1] if text else "ffmpeg stopped"
        return self.error


def table():
    with open(find(TABLES, "The camera table")) as f:
        return json.load(f)


# ------------------------------------------------------------ Forensic Mode

_METADATA_MARKERS = {
    0xE1: "APP1 (EXIF/XMP)",
    0xED: "APP13 (IPTC/Photoshop)",
    0xFE: "COM (Comment)",
}
_STANDALONE_MARKERS = frozenset({0x01, 0xD0, 0xD1, 0xD2, 0xD3, 0xD4, 0xD5, 0xD6, 0xD7, 0xD8, 0xD9})
_MEDIA_EXTS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "video/mp4": ".mp4",
}


def inspect_jpeg_metadata(data: bytes) -> dict:
    """Verify whether JPEG bytes are free of EXIF/XMP/IPTC/COM metadata segments (fail-closed)."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": [], "error": "Input is not bytes"}
    raw = bytes(data)
    n = len(raw)
    if n < 4 or raw[0] != 0xFF or raw[1] != 0xD8:
        return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": [], "error": "Missing JPEG SOI marker"}

    found: list[str] = []
    pos = 2
    saw_sos = False
    while pos < n:
        if raw[pos] != 0xFF:
            return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": f"Malformed marker prefix at {pos}"}
        while pos < n and raw[pos] == 0xFF:
            pos += 1
        if pos >= n:
            return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": "Truncated JPEG marker"}
        marker = raw[pos]
        pos += 1
        if marker == 0xD9:  # EOI
            break
        if marker == 0xDA:  # SOS: image scan data follows until EOI
            if pos + 2 > n:
                return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": "Truncated SOS segment"}
            seg_len = int.from_bytes(raw[pos : pos + 2], "big")
            if seg_len < 2 or pos + seg_len > n:
                return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": "Invalid SOS length"}
            saw_sos = True
            break
        if marker in _STANDALONE_MARKERS:
            continue
        if pos + 2 > n:
            return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": f"Truncated segment 0xFF{marker:02X}"}
        seg_len = int.from_bytes(raw[pos : pos + 2], "big")
        if seg_len < 2 or pos + seg_len > n:
            return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": f"Invalid length for 0xFF{marker:02X}"}
        if marker in _METADATA_MARKERS:
            found.append(_METADATA_MARKERS[marker])
        pos += seg_len

    if not saw_sos:
        return {"valid_jpeg": False, "exif_scrubbed": False, "found_markers": found, "error": "Missing JPEG SOS scan data"}
    return {"valid_jpeg": True, "exif_scrubbed": len(found) == 0, "found_markers": found, "error": None}


def _exif_has_gps_ifd(app1_payload: bytes) -> bool:
    """Detect whether an APP1 Exif payload contains TIFF tag 0x8825 (GPSInfoIFDPointer).

    Strictly returns a boolean — never extracts, decodes, or logs raw GPS coordinates.
    """
    if len(app1_payload) < 14 or app1_payload[:6] != b"Exif\x00\x00":
        return False
    tiff = app1_payload[6:]
    if tiff[:2] == b"II":
        endian = "little"
    elif tiff[:2] == b"MM":
        endian = "big"
    else:
        return False
    magic = int.from_bytes(tiff[2:4], endian)
    if magic != 42:
        return False
    ifd_off = int.from_bytes(tiff[4:8], endian)
    if ifd_off < 8 or ifd_off + 2 > len(tiff):
        return False
    count = int.from_bytes(tiff[ifd_off : ifd_off + 2], endian)
    max_entries = min(count, 256)
    pos = ifd_off + 2
    for _ in range(max_entries):
        if pos + 12 > len(tiff):
            return False
        tag = int.from_bytes(tiff[pos : pos + 2], endian)
        if tag == 0x8825:
            return True
        pos += 12
    return False


def audit_jpeg_privacy(data: bytes) -> dict:
    """Classify JPEG segments for privacy auditing (never extracts raw GPS coordinates)."""
    empty = {
        "valid_jpeg": False,
        "dimensions": None,
        "segments": [],
        "has_exif": False,
        "has_xmp": False,
        "has_gps_tag": False,
        "has_iptc": False,
        "has_comment": False,
        "has_icc": False,
        "exif_scrubbed": False,
        "privacy_clean": False,
        "error": "Invalid JPEG",
    }
    if not isinstance(data, (bytes, bytearray, memoryview)):
        return {**empty, "error": "Input is not bytes"}
    raw = bytes(data)
    n = len(raw)
    if n < 4 or raw[0] != 0xFF or raw[1] != 0xD8:
        return {**empty, "error": "Missing JPEG SOI marker"}

    segments: list[dict] = []
    dims: dict | None = None
    has_exif = has_xmp = has_gps_tag = has_iptc = has_comment = has_icc = False
    pos = 2
    saw_sos = False
    while pos < n:
        if raw[pos] != 0xFF:
            return {**empty, "segments": segments, "error": f"Malformed marker prefix at {pos}"}
        while pos < n and raw[pos] == 0xFF:
            pos += 1
        if pos >= n:
            return {**empty, "segments": segments, "error": "Truncated JPEG marker"}
        marker = raw[pos]
        pos += 1
        if marker == 0xD9:
            break
        if marker == 0xDA:
            if pos + 2 > n:
                return {**empty, "segments": segments, "error": "Truncated SOS segment"}
            seg_len = int.from_bytes(raw[pos : pos + 2], "big")
            if seg_len < 2 or pos + seg_len > n:
                return {**empty, "segments": segments, "error": "Invalid SOS length"}
            saw_sos = True
            break
        if marker in _STANDALONE_MARKERS:
            continue
        if pos + 2 > n:
            return {**empty, "segments": segments, "error": f"Truncated segment 0xFF{marker:02X}"}
        seg_len = int.from_bytes(raw[pos : pos + 2], "big")
        if seg_len < 2 or pos + seg_len > n:
            return {**empty, "segments": segments, "error": f"Invalid length for 0xFF{marker:02X}"}
        payload = raw[pos + 2 : pos + seg_len]
        if marker in (0xC0, 0xC1, 0xC2) and len(payload) >= 5:
            h = int.from_bytes(payload[1:3], "big")
            w = int.from_bytes(payload[3:5], "big")
            dims = {"width": w, "height": h}
        elif marker == 0xE0:
            segments.append({"marker": "0xFFE0", "name": "APP0", "kind": "jfif", "bytes": seg_len, "has_gps_tag": False})
        elif marker == 0xE1:
            if payload.startswith(b"Exif\x00\x00"):
                gps_flag = _exif_has_gps_ifd(payload)
                has_exif = True
                has_gps_tag = has_gps_tag or gps_flag
                segments.append({"marker": "0xFFE1", "name": "APP1", "kind": "exif", "bytes": seg_len, "has_gps_tag": gps_flag})
            elif payload.startswith(b"http://ns.adobe.com/xap/1.0/"):
                has_xmp = True
                segments.append({"marker": "0xFFE1", "name": "APP1", "kind": "xmp", "bytes": seg_len, "has_gps_tag": False})
            else:
                segments.append({"marker": "0xFFE1", "name": "APP1", "kind": "other", "bytes": seg_len, "has_gps_tag": False})
        elif marker == 0xE2:
            if payload.startswith(b"ICC_PROFILE\x00"):
                has_icc = True
                segments.append({"marker": "0xFFE2", "name": "APP2", "kind": "icc", "bytes": seg_len, "has_gps_tag": False})
            else:
                segments.append({"marker": "0xFFE2", "name": "APP2", "kind": "other", "bytes": seg_len, "has_gps_tag": False})
        elif marker == 0xED:
            has_iptc = True
            segments.append({"marker": "0xFFED", "name": "APP13", "kind": "iptc", "bytes": seg_len, "has_gps_tag": False})
        elif marker == 0xFE:
            has_comment = True
            segments.append({"marker": "0xFFFE", "name": "COM", "kind": "com", "bytes": seg_len, "has_gps_tag": False})
        pos += seg_len

    if not saw_sos:
        return {**empty, "segments": segments, "dimensions": dims, "error": "Missing JPEG SOS scan data"}
    sensitive_present = any(s["marker"] in ("0xFFE1", "0xFFED", "0xFFFE") for s in segments)
    return {
        "valid_jpeg": True,
        "dimensions": dims,
        "segments": segments,
        "has_exif": has_exif,
        "has_xmp": has_xmp,
        "has_gps_tag": has_gps_tag,
        "has_iptc": has_iptc,
        "has_comment": has_comment,
        "has_icc": has_icc,
        "exif_scrubbed": not sensitive_present,
        "privacy_clean": not sensitive_present,
        "error": None,
    }


def privacy_scrub_diff(before_bytes: bytes, after_bytes: bytes) -> dict:
    """Compute a lossless pre/post metadata scrub privacy diff without logging raw GPS data."""
    before = audit_jpeg_privacy(before_bytes)
    after = audit_jpeg_privacy(after_bytes)
    if not before["valid_jpeg"] or not after["valid_jpeg"]:
        return {
            "verdict": "INVALID_INPUT",
            "before": before,
            "after": after,
            "removed_segments": [],
            "remaining_sensitive": [],
            "bytes_removed": 0,
            "gps_tag_removed": False,
            "dimensions_preserved": False,
        }
    sensitive_markers = {"0xFFE1", "0xFFED", "0xFFFE"}
    after_keys = {(s["marker"], s["kind"]) for s in after["segments"]}
    removed = [
        {"marker": s["marker"], "name": s["name"], "kind": s["kind"], "bytes": s["bytes"]}
        for s in before["segments"]
        if (s["marker"], s["kind"]) not in after_keys or s["marker"] in sensitive_markers
    ]
    remaining = [
        {"marker": s["marker"], "name": s["name"], "kind": s["kind"], "bytes": s["bytes"]}
        for s in after["segments"]
        if s["marker"] in sensitive_markers
    ]
    verdict = "CLEAN" if not remaining else "SENSITIVE_REMAINING"
    return {
        "verdict": verdict,
        "before": before,
        "after": after,
        "removed_segments": removed,
        "remaining_sensitive": remaining,
        "bytes_removed": max(0, len(bytes(before_bytes)) - len(bytes(after_bytes))),
        "gps_tag_removed": bool(before["has_gps_tag"] and not after["has_gps_tag"]),
        "dimensions_preserved": before["dimensions"] == after["dimensions"],
    }


def strip_jpeg_metadata(data: bytes) -> bytes:
    """Remove APP1 (EXIF/XMP), APP13 (IPTC/Photoshop), and COM segments from JPEG bytes."""
    raw = bytes(data)
    n = len(raw)
    if n < 4 or raw[0] != 0xFF or raw[1] != 0xD8:
        raise ValueError("Invalid JPEG: missing SOI marker")
    out = bytearray(b"\xff\xd8")
    pos = 2
    while pos < n:
        if raw[pos] != 0xFF:
            raise ValueError(f"Malformed JPEG marker prefix at {pos}")
        start = pos
        while pos < n and raw[pos] == 0xFF:
            pos += 1
        if pos >= n:
            raise ValueError("Truncated JPEG marker")
        marker = raw[pos]
        pos += 1
        if marker == 0xD9:
            out.extend(b"\xff\xd9")
            break
        if marker == 0xDA:
            if pos + 2 > n:
                raise ValueError("Truncated SOS segment")
            seg_len = int.from_bytes(raw[pos : pos + 2], "big")
            if seg_len < 2 or pos + seg_len > n:
                raise ValueError("Invalid SOS length")
            out.extend(raw[start:])
            break
        if marker in _STANDALONE_MARKERS:
            out.extend((0xFF, marker))
            continue
        if pos + 2 > n:
            raise ValueError(f"Truncated segment 0xFF{marker:02X}")
        seg_len = int.from_bytes(raw[pos : pos + 2], "big")
        if seg_len < 2 or pos + seg_len > n:
            raise ValueError(f"Invalid length for 0xFF{marker:02X}")
        if marker not in _METADATA_MARKERS:
            out.extend((0xFF, marker))
            out.extend(raw[pos : pos + seg_len])
        pos += seg_len
    return bytes(out)


def canonical_json_bytes(obj: dict) -> bytes:
    """Deterministic compact UTF-8 JSON with sorted keys for hashing and HMAC sealing."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _zeroize(buf: bytearray) -> None:
    try:
        import kaeru_fs as _kfs  # type: ignore
        _kfs.zeroize_bytes(buf)
    except ImportError:
        for i in range(len(buf)):
            buf[i] = 0


def _compute_receipt_hmac(unsigned_receipt: dict, hmac_key: bytes | bytearray | str) -> str:
    if isinstance(hmac_key, str):
        key_buf = bytearray(hmac_key.encode("utf-8"))
    else:
        key_buf = bytearray(hmac_key)
    if not key_buf:
        raise ValueError("HMAC key must not be empty")
    try:
        return hmac.new(bytes(key_buf), canonical_json_bytes(unsigned_receipt), hashlib.sha256).hexdigest()
    finally:
        _zeroize(key_buf)


def _normalize_redacted_regions(regions: list[dict] | None) -> list[dict]:
    if not regions:
        return []
    out: list[dict] = []
    for reg in regions:
        if not isinstance(reg, dict):
            raise ValueError("Each redacted region must be an object")
        x = int(reg["x"])
        y = int(reg["y"])
        w = int(reg["w"])
        h = int(reg["h"])
        if x < 0 or y < 0 or w <= 0 or h <= 0:
            raise ValueError(f"Invalid redacted region bounds: {reg}")
        out.append({"h": h, "w": w, "x": x, "y": y})
    out.sort(key=lambda r: (r["y"], r["x"], r["h"], r["w"]))
    return out


def build_custody_receipt(
    photo_bytes: bytes,
    *,
    media_type: str = "image/jpeg",
    timestamp_utc: str | None = None,
    lens: str | None = None,
    note: str | None = None,
    exif_scrubbed: bool | None = None,
    hmac_key: bytes | bytearray | str | None = None,
    source_sha256: str | None = None,
    redacted_regions: list[dict] | None = None,
) -> dict:
    """Build a canonical chain-of-custody receipt JSON dict (no GPS, IMEI, or device IDs)."""
    if not photo_bytes:
        raise ValueError("Capture bytes must not be empty")
    if media_type not in _MEDIA_EXTS:
        raise ValueError(f"Unsupported media_type: {media_type}")
    ts = timestamp_utc or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if exif_scrubbed is None:
        if media_type == "image/jpeg":
            scrubbed_flag = bool(inspect_jpeg_metadata(photo_bytes)["exif_scrubbed"])
        else:
            scrubbed_flag = False
    else:
        scrubbed_flag = bool(exif_scrubbed)

    receipt: dict = {
        "byte_length": len(photo_bytes),
        "capture_sha256": hashlib.sha256(photo_bytes).hexdigest(),
        "exif_scrubbed": scrubbed_flag,
        "media_type": media_type,
        "timestamp_utc": ts,
        "version": 1,
    }
    if lens and str(lens).strip():
        receipt["lens"] = str(lens).strip()[:32]
    if note and str(note).strip():
        receipt["note"] = str(note).strip()[:240]
    if source_sha256 is not None and str(source_sha256).strip():
        src_hex = str(source_sha256).strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", src_hex):
            raise ValueError("source_sha256 must be a 64-character lowercase hex SHA-256")
        receipt["source_sha256"] = src_hex
    norm_regions = _normalize_redacted_regions(redacted_regions)
    if norm_regions:
        receipt["redacted_regions"] = norm_regions
    if hmac_key is not None:
        receipt["hmac_sha256"] = _compute_receipt_hmac(receipt, hmac_key)
    return receipt


def verify_custody_receipt(
    receipt: dict,
    photo_bytes: bytes,
    *,
    hmac_key: bytes | bytearray | str | None = None,
    require_hmac: bool = False,
    expected_source_sha256: str | None = None,
) -> tuple[bool, list[str]]:
    """Fail-closed verification of a custody receipt against capture bytes and optional HMAC key."""
    errors: list[str] = []
    if not isinstance(receipt, dict):
        return False, ["Receipt must be a JSON object"]
    required = ("timestamp_utc", "capture_sha256", "byte_length", "media_type", "exif_scrubbed")
    for key in required:
        if key not in receipt:
            errors.append(f"Missing required field: {key}")
    if receipt.get("version", 1) != 1:  # Android writes none
        errors.append("Unsupported receipt version")
    if errors:
        return False, errors

    actual_len = len(photo_bytes)
    if int(receipt["byte_length"]) != actual_len:
        errors.append("byte_length mismatch")

    expected_sha = str(receipt["capture_sha256"]).lower()
    actual_sha = hashlib.sha256(photo_bytes).hexdigest()
    if not hmac.compare_digest(actual_sha, expected_sha):
        errors.append("capture_sha256 mismatch")

    if "source_sha256" in receipt and receipt["source_sha256"] is not None:
        src_hex = str(receipt["source_sha256"]).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", src_hex):
            errors.append("Invalid source_sha256 format")
        elif expected_source_sha256 is not None:
            if not hmac.compare_digest(src_hex, expected_source_sha256.strip().lower()):
                errors.append("source_sha256 mismatch")
    elif expected_source_sha256 is not None:
        errors.append("Missing required source_sha256 provenance link")

    if "redacted_regions" in receipt and receipt["redacted_regions"] is not None:
        try:
            _normalize_redacted_regions(receipt["redacted_regions"])
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(f"Invalid redacted_regions: {exc}")

    if receipt["media_type"] == "image/jpeg" and receipt["exif_scrubbed"] is True:
        meta = inspect_jpeg_metadata(photo_bytes)
        if not meta["exif_scrubbed"]:
            errors.append("JPEG EXIF scrub check failed")

    has_seal = "hmac_sha256" in receipt and receipt["hmac_sha256"] is not None
    if require_hmac and not has_seal:
        errors.append("Missing required HMAC seal")
    if has_seal:
        if hmac_key is None:
            errors.append("HMAC seal present but no verification key supplied")
        else:
            unsigned = {k: v for k, v in receipt.items() if k != "hmac_sha256"}
            try:
                expected_mac = _compute_receipt_hmac(unsigned, hmac_key)
                if not hmac.compare_digest(str(receipt["hmac_sha256"]).lower(), expected_mac):
                    errors.append("hmac_sha256 mismatch")
            except ValueError as exc:
                errors.append(str(exc))

    return len(errors) == 0, errors


def _import_casebook():
    try:
        import kaeru_casebook  # type: ignore
        return kaeru_casebook
    except ImportError:
        lib_dir = str(Path(__file__).resolve().parent)
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import kaeru_casebook  # type: ignore
        return kaeru_casebook


def _default_cam_case_id(prefix: str = "cam") -> str:
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-forensic-{stamp}"


def pack_forensic_kcase_bytes(
    photo_bytes: bytes,
    passphrase: str,
    *,
    media_type: str = "image/jpeg",
    lens: str | None = None,
    note: str | None = None,
    hmac_key: bytes | bytearray | str | None = None,
    timestamp_utc: str | None = None,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
) -> tuple[bytes, dict]:
    """Build custody receipt and pack photo + canonical receipt into encrypted `.kcase` bytes."""
    if media_type not in _MEDIA_EXTS:
        raise ValueError(f"Unsupported media_type: {media_type}")
    receipt = build_custody_receipt(
        photo_bytes,
        media_type=media_type,
        timestamp_utc=timestamp_utc,
        lens=lens,
        note=note,
        hmac_key=hmac_key,
    )
    ext = _MEDIA_EXTS[media_type]
    cb = _import_casebook()
    cid = case_id or _default_cam_case_id()
    items = [
        {"kind": "camera_receipt", "path": f"camera/capture{ext}", "data": bytes(photo_bytes)},
        {"kind": "camera_receipt", "path": "camera/receipt.json", "data": canonical_json_bytes(receipt)},
    ]
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    blob = cb.pack_casebook_bytes(cid, items, passphrase, origin=origin, iterations=iters)
    return blob, receipt


def pack_forensic_kcase(
    dest_path: Path | str,
    photo_bytes: bytes,
    passphrase: str,
    *,
    media_type: str = "image/jpeg",
    lens: str | None = None,
    note: str | None = None,
    hmac_key: bytes | bytearray | str | None = None,
    timestamp_utc: str | None = None,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
) -> tuple[Path, dict]:
    """Write forensic photo + custody receipt into an encrypted `.kcase` archive (0600, atomic, no symlinks)."""
    if media_type not in _MEDIA_EXTS:
        raise ValueError(f"Unsupported media_type: {media_type}")
    receipt = build_custody_receipt(
        photo_bytes,
        media_type=media_type,
        timestamp_utc=timestamp_utc,
        lens=lens,
        note=note,
        hmac_key=hmac_key,
    )
    ext = _MEDIA_EXTS[media_type]
    cb = _import_casebook()
    cid = case_id or _default_cam_case_id()
    items = [
        {"kind": "camera_receipt", "path": f"camera/capture{ext}", "data": bytes(photo_bytes)},
        {"kind": "camera_receipt", "path": "camera/receipt.json", "data": canonical_json_bytes(receipt)},
    ]
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    out = cb.pack_casebook(dest_path, cid, items, passphrase, origin=origin, iterations=iters)
    return out, receipt


def verify_forensic_kcase(
    src_path: Path | str,
    passphrase: str,
    *,
    hmac_key: bytes | bytearray | str | None = None,
    require_hmac: bool = False,
    iterations: int | None = None,
) -> dict:
    """Decrypt and verify a forensic `.kcase` bundle, its manifest hashes, and its custody receipt."""
    cb = _import_casebook()
    src = Path(src_path)
    if src.is_symlink() or not src.is_file():
        raise ValueError(f"Casebook source must be a regular non-symlink file: {src}")
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    manifest, files = cb.unpack_casebook_bytes(src.read_bytes(), passphrase, iterations=iters)
    # Android names them camera/photo.jpg or camera/<id>.jpg and camera/<id>.receipt.json. The receipt holds the
    # hash of the photo, so the names prove nothing.
    receipts = [name for name in files if name.startswith("camera/") and name.endswith("receipt.json")]
    if len(receipts) != 1:
        raise ValueError("Forensic bundle is missing camera/receipt.json")
    receipt = json.loads(files[receipts[0]].decode("utf-8"))
    media_type = str(receipt.get("media_type") or "")
    ext = _MEDIA_EXTS.get(media_type)
    photos = [name for name in files if name.startswith("camera/") and name not in receipts]
    if not ext or len(photos) != 1:
        raise ValueError("Forensic bundle is missing matching capture payload")
    photo_bytes = files[photos[0]]
    ok, errors = verify_custody_receipt(receipt, photo_bytes, hmac_key=hmac_key, require_hmac=require_hmac)
    return {
        "valid": ok,
        "errors": errors,
        "case_id": manifest.get("case_id"),
        "receipt": receipt,
    }
