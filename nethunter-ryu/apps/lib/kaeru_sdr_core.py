# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python + NumPy DSP core for KaeruSDR: PSD, waterfall, peak detector, band presets, IQ/CSV parsers."""
from __future__ import annotations

import collections
import csv
import dataclasses
import io
import json
import math
import os
import socket
import struct
import tempfile
import threading
from pathlib import Path
from typing import Optional

import numpy as np


@dataclasses.dataclass(frozen=True)
class BandPreset:
    id: str
    name: str
    center_hz: int
    sample_rate_hz: int
    span_hz: int
    modulation: str
    description: str


PRESETS: tuple[BandPreset, ...] = (
    BandPreset("ism433", "ISM 433.92", 433_920_000, 2_048_000, 2_048_000, "ASK/FSK", "Keyfobs, sensors, weather stations"),
    BandPreset("ism868", "ISM 868", 868_300_000, 2_048_000, 2_048_000, "FSK/LoRa", "EU LoRa, smart meters, alarms"),
    BandPreset("ism915", "ISM 915", 915_000_000, 2_400_000, 2_400_000, "FSK/LoRa", "US LoRa, Meshtastic, utility telemetry"),
    BandPreset("fm", "FM Broadcast", 98_100_000, 2_048_000, 2_048_000, "WFM", "Local FM broadcast reference band"),
    BandPreset("airband", "Airband", 127_500_000, 2_400_000, 19_000_000, "AM", "VHF aviation voice 118-137 MHz"),
    BandPreset("noaa", "NOAA APT", 137_500_000, 1_024_000, 1_024_000, "FM-APT", "Weather satellite downlink 137.1-137.9 MHz"),
    BandPreset("adsb", "ADS-B 1090", 1_090_000_000, 2_000_000, 2_000_000, "PPM", "Aircraft Mode-S transponders"),
)


@dataclasses.dataclass(frozen=True)
class Peak:
    freq_hz: float
    power_db: float
    snr_db: float
    bin_index: int


@dataclasses.dataclass(frozen=True)
class SpectrumFrame:
    center_hz: float
    low_hz: float
    high_hz: float
    bin_hz: float
    bins_db: list[float]


@dataclasses.dataclass
class Bookmark:
    label: str
    freq_hz: int
    modulation: str = "NFM"
    note: str = ""


def format_freq_mhz(freq_hz: float) -> str:
    if freq_hz >= 1e9:
        return f"{freq_hz / 1e6:,.3f} MHz"
    return f"{freq_hz / 1e6:.3f} MHz"


def parse_u8_iq(raw: bytes) -> np.ndarray:
    """Decode interleaved unsigned 8-bit IQ samples (rtl_sdr / rtl_tcp format) to complex64."""
    usable = len(raw) - (len(raw) % 2)
    if usable == 0:
        return np.zeros(0, dtype=np.complex64)
    arr = np.frombuffer(raw[:usable], dtype=np.uint8).astype(np.float32)
    norm = (arr - 127.5) / 127.5
    return (norm[0::2] + 1j * norm[1::2]).astype(np.complex64)


def build_rtl_tcp_cmd(cmd_byte: int, param_uint32: int) -> bytes:
    """Encode a 5-byte big-endian rtl_tcp control command (0x01=freq, 0x02=rate, 0x03=gain_mode, 0x04=gain)."""
    return struct.pack(">BI", cmd_byte & 0xFF, int(param_uint32) & 0xFFFFFFFF)


def parse_rtl_tcp_header(data: bytes) -> tuple[str, int, int]:
    """Parse 12-byte rtl_tcp dongle info header: (magic, tuner_type, gain_count)."""
    if len(data) < 12:
        raise ValueError("rtl_tcp header too short")
    magic, tuner_type, gain_count = struct.unpack(">4sII", data[:12])
    if magic != b"RTL0":
        raise ValueError(f"Unexpected rtl_tcp magic: {magic!r}")
    return magic.decode("ascii"), int(tuner_type), int(gain_count)


def generate_synthetic_iq(
    num_samples: int = 1024,
    center_hz: float = 433_920_000.0,
    sample_rate_hz: float = 2_048_000.0,
    frame_index: int = 0,
    seed: int = 42,
) -> np.ndarray:
    """Deterministic complex64 IQ generator with noise floor, carriers, and a drifting burst."""
    rng = np.random.default_rng(seed + frame_index)
    t = np.arange(num_samples, dtype=np.float32) / float(sample_rate_hz)
    # Noise floor around -72 dBFS
    iq = (rng.normal(0.0, 0.0025, num_samples) + 1j * rng.normal(0.0, 0.0025, num_samples)).astype(np.complex64)
    # Fixed tactical carriers (relative to center_hz)
    carriers = [
        (0.0, 0.14),
        (-0.24 * sample_rate_hz, 0.08),
        (0.18 * sample_rate_hz, 0.11 + 0.05 * math.sin(frame_index * 0.35)),
        (0.33 * sample_rate_hz, 0.04),
    ]
    for offset_hz, amp in carriers:
        phase = float(frame_index * 0.7)
        iq += (amp * np.exp(1j * (2.0 * np.pi * offset_hz * t + phase))).astype(np.complex64)
    # Intermittent narrow burst every 4 frames
    if frame_index % 4 in (1, 2):
        burst_off = -0.09 * sample_rate_hz + 0.02 * sample_rate_hz * math.sin(frame_index * 0.4)
        env = np.hanning(num_samples).astype(np.float32)
        iq += (0.09 * env * np.exp(1j * (2.0 * np.pi * burst_off * t))).astype(np.complex64)
    return iq


def compute_psd_db(iq: np.ndarray, fft_size: int = 1024) -> np.ndarray:
    """Compute Hann-windowed, fftshifted power spectral density in dBFS."""
    if fft_size <= 0 or (fft_size & (fft_size - 1)) != 0:
        raise ValueError("fft_size must be a power of 2")
    buf = np.zeros(fft_size, dtype=np.complex64)
    take = min(len(iq), fft_size)
    if take > 0:
        buf[:take] = iq[:take]
    window = np.hanning(fft_size).astype(np.float32)
    win_norm = float(np.sum(window)) or 1.0
    spec = np.fft.fftshift(np.fft.fft(buf * window))
    mag = np.abs(spec) / win_norm       # a full-scale carrier reads 0 dBFS
    psd = 20.0 * np.log10(np.maximum(mag, 1e-6))
    return np.clip(psd, -120.0, 0.0).astype(np.float32)


def detect_peaks(
    bins_db: np.ndarray | list[float],
    center_hz: float,
    sample_rate_hz: float,
    threshold_above_floor_db: float = 10.0,
    max_peaks: int = 8,
    min_sep_bins: int = 6,
) -> list[Peak]:
    arr = np.asarray(bins_db, dtype=np.float32)
    n = len(arr)
    if n < 3:
        return []
    floor_db = float(np.median(arr))
    cutoff = floor_db + threshold_above_floor_db
    candidates: list[Peak] = []
    bin_hz = float(sample_rate_hz) / float(n)
    low_hz = float(center_hz) - float(sample_rate_hz) / 2.0
    for i in range(1, n - 1):
        v = float(arr[i])
        if v >= cutoff and v >= float(arr[i - 1]) and v >= float(arr[i + 1]):
            freq = low_hz + i * bin_hz
            candidates.append(Peak(freq_hz=freq, power_db=round(v, 2), snr_db=round(v - floor_db, 2), bin_index=i))
    candidates.sort(key=lambda p: p.power_db, reverse=True)
    selected: list[Peak] = []
    for p in candidates:
        if all(abs(p.bin_index - s.bin_index) >= min_sep_bins for s in selected):
            selected.append(p)
            if len(selected) >= max_peaks:
                break
    return selected


def parse_rtl_power_csv(text: str) -> list[SpectrumFrame]:
    """Parse `rtl_power` CSV rows: date, time, hz_low, hz_high, hz_step, samples, dB..."""
    frames: list[SpectrumFrame] = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 7:
            continue
        try:
            low_hz = float(row[2].strip())
            high_hz = float(row[3].strip())
            step_hz = float(row[4].strip())
            bins = [float(x.strip()) for x in row[6:] if x.strip()]
        except ValueError:
            continue
        if bins:
            frames.append(SpectrumFrame((low_hz + high_hz) / 2.0, low_hz, high_hz, step_hz, bins))
    return frames


def parse_hackrf_sweep_csv(text: str) -> list[SpectrumFrame]:
    """Parse `hackrf_sweep` CSV rows: date, time, hz_low, hz_high, hz_bin_width, num_samples, dB..."""
    return parse_rtl_power_csv(text)


class WaterfallBuffer:
    def __init__(self, width: int, rows: int = 96):
        self.width = width
        self.rows = rows
        self._data: collections.deque[np.ndarray] = collections.deque(maxlen=rows)

    def push(self, bins_db: np.ndarray | list[float]) -> None:
        arr = np.asarray(bins_db, dtype=np.float32)
        if len(arr) != self.width:
            arr = np.interp(np.linspace(0, len(arr) - 1, self.width), np.arange(len(arr)), arr).astype(np.float32)
        self._data.appendleft(arr)

    def matrix(self) -> list[np.ndarray]:
        return list(self._data)


def export_spectrum_csv(bins_db: np.ndarray | list[float], center_hz: float, sample_rate_hz: float) -> str:
    arr = np.asarray(bins_db, dtype=np.float32)
    n = len(arr)
    low = float(center_hz) - float(sample_rate_hz) / 2.0
    step = float(sample_rate_hz) / max(1, n)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["freq_hz", "power_dbfs"])
    for i, val in enumerate(arr):
        writer.writerow([f"{low + i * step:.1f}", f"{float(val):.2f}"])
    return out.getvalue()


def save_bookmarks(path: str | Path, bookmarks: list[Bookmark]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump([dataclasses.asdict(b) for b in bookmarks], fh, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.replace(tmp, target)


def load_bookmarks(path: str | Path) -> list[Bookmark]:
    """Skips entries that are damaged, so one bad entry never keeps the app from starting."""
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    marks = []
    for item in raw if isinstance(raw, list) else []:
        try:
            marks.append(Bookmark(str(item["label"]), int(item["freq_hz"]), str(item.get("modulation", "NFM")), str(item.get("note", ""))))
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return marks


def average_psd_db(iq: np.ndarray, fft_size: int = 512) -> np.ndarray:
    """Average power of all whole blocks in iq. Steadier than one block, which is mostly random."""
    blocks = len(iq) // fft_size
    if blocks < 2:
        return compute_psd_db(iq, fft_size)
    window = np.hanning(fft_size).astype(np.float32)
    spec = np.fft.fft(iq[:blocks * fft_size].reshape(blocks, fft_size) * window, axis=1)
    power = np.mean(np.abs(spec) ** 2, axis=0) / float(np.sum(window)) ** 2
    return np.clip(10.0 * np.log10(np.maximum(np.fft.fftshift(power), 1e-12)), -120.0, 0.0).astype(np.float32)


def parse_address(text: str, default_port: int = 1234) -> tuple[str, int]:
    host, _, port = text.strip().partition(":")
    number = int(port) if port.isdecimal() else default_port if not port else 0
    if not host or not 0 < number < 65536:
        raise ValueError("Write the address like 127.0.0.1:1234")
    return host, number


class RtlTcpSource:
    """A real receiver behind `rtl_tcp`. A thread reads all samples and keeps only the newest block."""
    BLOCK = 512 * 16 * 2      # bytes: 16 spectra of 512 samples

    def __init__(self, host: str, port: int, center_hz: int, sample_rate_hz: int, timeout: float = 5.0):
        self._lock = threading.Lock()
        self._block = b""
        self.error = ""
        self._closed = False
        self._sock = socket.create_connection((host, port), timeout)
        try:
            header = b""
            while len(header) < 12:
                part = self._sock.recv(12 - len(header))
                if not part:
                    raise ConnectionError("The radio server closed the connection. Is another app using it?")
                header += part
            _, self.tuner, _ = parse_rtl_tcp_header(header)
            self._sock.sendall(build_rtl_tcp_cmd(0x03, 0))     # automatic gain
            self.tune(center_hz, sample_rate_hz)
        except BaseException:
            self._sock.close()
            raise
        threading.Thread(target=self._read, daemon=True).start()

    def tune(self, center_hz: int, sample_rate_hz: int) -> None:
        self._sock.sendall(build_rtl_tcp_cmd(0x02, sample_rate_hz) + build_rtl_tcp_cmd(0x01, center_hz))
        with self._lock:
            self._block = b""

    def _read(self) -> None:
        pending = bytearray()
        try:
            while not self._closed:
                part = self._sock.recv(65536)
                if not part:
                    raise ConnectionError("The radio stopped sending")
                pending += part
                whole = len(pending) // self.BLOCK * self.BLOCK
                if whole:
                    with self._lock:
                        self._block = bytes(pending[whole - self.BLOCK:whole])
                    del pending[:whole]
        except TimeoutError:
            self.error = "The radio stopped sending"
        except OSError as exc:
            self.error = str(exc) or "The radio connection was lost"
        finally:
            self._sock.close()

    def latest(self) -> Optional[np.ndarray]:
        """The newest samples, or None when nothing new has arrived since the last call."""
        with self._lock:
            block, self._block = self._block, b""
        return parse_u8_iq(block) if block else None

    def close(self) -> None:
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
