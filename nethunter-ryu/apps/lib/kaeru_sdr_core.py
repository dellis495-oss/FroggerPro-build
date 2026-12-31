# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python + NumPy DSP core for KaeruSDR: PSD, waterfall, peak detector, band presets, IQ/CSV parsers."""
from __future__ import annotations

import collections
import csv
import dataclasses
import datetime
import io
import json
import math
import os
import re
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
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
    BandPreset("subghz315", "Sub-GHz 315", 315_000_000, 2_048_000, 2_048_000, "ASK/OOK", "NA keyfobs, TPMS, garage remotes"),
    BandPreset("fm", "FM Broadcast", 98_100_000, 2_048_000, 2_048_000, "WFM", "Local FM broadcast reference band"),
    BandPreset("airband", "Airband", 127_500_000, 2_400_000, 19_000_000, "AM", "VHF aviation voice 118-137 MHz"),
    BandPreset("emerg121", "Emergency 121.5", 121_500_000, 1_024_000, 1_024_000, "AM", "International aviation distress guard"),
    BandPreset("marine16", "Marine VHF Ch16", 156_800_000, 1_024_000, 1_024_000, "NFM", "Maritime distress and calling"),
    BandPreset("frs", "FRS/GMRS 462", 462_637_500, 2_048_000, 2_048_000, "NFM", "FRS/GMRS emergency and field comms"),
    BandPreset("noaa", "NOAA APT", 137_500_000, 1_024_000, 1_024_000, "FM-APT", "Weather satellite downlink 137.1-137.9 MHz"),
    BandPreset("adsb", "ADS-B 1090", 1_090_000_000, 2_000_000, 2_000_000, "PPM", "Aircraft Mode-S transponders"),
)


@dataclasses.dataclass(frozen=True)
class ScannerProfile:
    id: str
    name: str
    description: str
    preset_ids: tuple[str, ...]


SCANNER_PROFILES: tuple[ScannerProfile, ...] = (
    ScannerProfile("ism", "ISM Watch", "433 / 868 / 915 MHz license-free telemetry", ("ism433", "ism868", "ism915")),
    ScannerProfile("subghz", "Sub-GHz Sweep", "315 / 433 / 868 / 915 MHz keyfobs & LoRa", ("subghz315", "ism433", "ism868", "ism915")),
    ScannerProfile("aviation", "Aviation", "Airband voice, 121.5 guard & ADS-B 1090", ("airband", "emerg121", "adsb")),
    ScannerProfile("emergency", "Emergency", "121.5 guard, Marine Ch16, NOAA & FRS/GMRS", ("emerg121", "marine16", "noaa", "frs")),
)


def profile_presets(profile_id: str) -> list[BandPreset]:
    """Return ordered BandPreset objects for a named scanner profile."""
    by_id = {p.id: p for p in PRESETS}
    for prof in SCANNER_PROFILES:
        if prof.id == profile_id:
            return [by_id[pid] for pid in prof.preset_ids if pid in by_id]
    raise ValueError(f"Unknown scanner profile: {profile_id}")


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


@dataclasses.dataclass(frozen=True)
class RfAnomaly:
    timestamp_utc: str
    freq_hz: float
    power_db: float
    floor_db: float
    delta_db: float
    snr_db: float
    band: str
    kind: str


class RfBurstDetector:
    """Detects RF burst/power-spike anomalies relative to a rolling median noise floor."""

    def __init__(
        self,
        *,
        spike_threshold_db: float = 18.0,
        floor_jump_db: float = 8.0,
        history_len: int = 32,
        min_history: int = 3,
        cooldown_frames: int = 0,
        max_events: int = 200,
    ):
        if spike_threshold_db <= 0 or floor_jump_db <= 0:
            raise ValueError("Thresholds must be > 0 dB")
        if min_history < 1 or history_len < min_history:
            raise ValueError("Invalid history window settings")
        self.spike_threshold_db = float(spike_threshold_db)
        self.floor_jump_db = float(floor_jump_db)
        self.min_history = int(min_history)
        self.cooldown_frames = max(0, int(cooldown_frames))
        self._floor_hist: collections.deque[float] = collections.deque(maxlen=history_len)
        self._events: collections.deque[RfAnomaly] = collections.deque(maxlen=max_events)
        self._frame_count = 0
        self._last_trigger_frame = -10_000

    @property
    def events(self) -> list[RfAnomaly]:
        return list(self._events)

    def reset(self) -> None:
        self._floor_hist.clear()
        self._events.clear()
        self._frame_count = 0
        self._last_trigger_frame = -10_000

    def analyze(
        self,
        bins_db: np.ndarray | list[float],
        center_hz: float,
        sample_rate_hz: float,
        *,
        band: str = "",
        timestamp_utc: str | None = None,
    ) -> list[RfAnomaly]:
        arr = np.asarray(bins_db, dtype=np.float32)
        if arr.size < 3:
            return []
        self._frame_count += 1
        frame_floor = float(np.median(arr))
        ts = timestamp_utc or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        triggered: list[RfAnomaly] = []

        if len(self._floor_hist) >= self.min_history:
            baseline_floor = float(np.median(np.asarray(self._floor_hist, dtype=np.float32)))
            in_cooldown = (self._frame_count - self._last_trigger_frame) <= self.cooldown_frames
            floor_delta = frame_floor - baseline_floor
            if not in_cooldown and floor_delta >= self.floor_jump_db:
                peak_idx = int(np.argmax(arr))
                bin_hz = float(sample_rate_hz) / float(arr.size)
                freq = float(center_hz) - float(sample_rate_hz) / 2.0 + peak_idx * bin_hz
                peak_db = float(arr[peak_idx])
                ev = RfAnomaly(
                    timestamp_utc=ts,
                    freq_hz=round(freq, 1),
                    power_db=round(peak_db, 2),
                    floor_db=round(baseline_floor, 2),
                    delta_db=round(floor_delta, 2),
                    snr_db=round(peak_db - frame_floor, 2),
                    band=band or format_freq_mhz(center_hz),
                    kind="floor_jump",
                )
                triggered.append(ev)
                self._events.append(ev)

            if not in_cooldown:
                peaks = detect_peaks(
                    arr,
                    center_hz,
                    sample_rate_hz,
                    threshold_above_floor_db=self.spike_threshold_db,
                    max_peaks=3,
                )
                for pk in peaks:
                    delta_vs_base = pk.power_db - baseline_floor
                    if delta_vs_base >= self.spike_threshold_db:
                        ev = RfAnomaly(
                            timestamp_utc=ts,
                            freq_hz=round(pk.freq_hz, 1),
                            power_db=round(pk.power_db, 2),
                            floor_db=round(baseline_floor, 2),
                            delta_db=round(delta_vs_base, 2),
                            snr_db=round(pk.snr_db, 2),
                            band=band or format_freq_mhz(center_hz),
                            kind="burst_spike",
                        )
                        triggered.append(ev)
                        self._events.append(ev)

            if triggered:
                self._last_trigger_frame = self._frame_count

        self._floor_hist.append(frame_floor)
        return triggered

    def summary(self) -> dict:
        ev_list = list(self._events)
        return {
            "version": 1,
            "frames_analyzed": self._frame_count,
            "baseline_floor_db": round(float(np.median(np.asarray(self._floor_hist, dtype=np.float32))), 2)
            if self._floor_hist
            else None,
            "event_count": len(ev_list),
            "events": [dataclasses.asdict(e) for e in ev_list],
        }

    def to_timeline_events(self) -> list[dict]:
        """Return RF anomaly events ready for `kaeru_recon_core.correlate_incidents`."""
        return [dataclasses.asdict(e) for e in self._events]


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


def _build_capture_items(
    capture_payload: dict,
    csv_text: str | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> list[dict]:
    items: list[dict] = []
    json_bytes = json.dumps(capture_payload, indent=2, sort_keys=True).encode("utf-8")
    entry: dict = {"kind": "sdr_capture", "path": "sdr/capture.json", "data": json_bytes}
    if lat is not None:
        entry["lat"] = float(lat)
    if lon is not None:
        entry["lon"] = float(lon)
    items.append(entry)
    if csv_text:
        csv_entry: dict = {"kind": "sdr_capture", "path": "sdr/spectrum.csv", "data": csv_text.encode("utf-8")}
        if lat is not None:
            csv_entry["lat"] = float(lat)
        if lon is not None:
            csv_entry["lon"] = float(lon)
        items.append(csv_entry)
    return items


def _default_sdr_case_id(label: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9_-]+", "-", label or "rf").strip("-")[:24] or "rf"
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"sdr-{safe}-{stamp}"


def export_capture_kcase_bytes(
    capture_payload: dict,
    passphrase: str,
    *,
    csv_text: str | None = None,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> bytes:
    """Pack RF capture metadata, anomalies, and optional spectrum CSV into a `.kcase` blob."""
    cb = _import_casebook()
    cid = case_id or _default_sdr_case_id(str(capture_payload.get("preset") or capture_payload.get("band") or "rf"))
    items = _build_capture_items(capture_payload, csv_text=csv_text, lat=lat, lon=lon)
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    return cb.pack_casebook_bytes(cid, items, passphrase, origin=origin, iterations=iters)


def export_capture_kcase(
    dest_path: Path | str,
    capture_payload: dict,
    passphrase: str,
    *,
    csv_text: str | None = None,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
    lat: float | None = None,
    lon: float | None = None,
) -> Path:
    """Write RF capture evidence into an encrypted `.kcase` bundle (0600, atomic, no symlinks)."""
    cb = _import_casebook()
    cid = case_id or _default_sdr_case_id(str(capture_payload.get("preset") or capture_payload.get("band") or "rf"))
    items = _build_capture_items(capture_payload, csv_text=csv_text, lat=lat, lon=lon)
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    return cb.pack_casebook(dest_path, cid, items, passphrase, origin=origin, iterations=iters)


# ------------------------------------------------------------ Recorded Spectrum Replay & Peak-Hold Summary

MAX_REPLAY_BYTES = 8 * 1024 * 1024
MAX_REPLAY_BINS = 16_384
MAX_REPLAY_CELLS = 64_000_000
MAX_REPLAY_EVENTS = 200
NO_DATA_DB = -120.0


def _plausible_band(center_hz: float, width_hz: float) -> bool:
    return 0.0 < center_hz <= 1e12 and 1.0 <= width_hz <= 1e12


def load_replay_file(path: str | Path, *, max_bytes: int = MAX_REPLAY_BYTES) -> str:
    """Safely read a regular non-symlink spectrum replay file (O_NOFOLLOW, S_ISREG, 8 MiB cap)."""
    import kaeru_fs as _kfs  # type: ignore

    try:
        return _kfs.read_regular_bytes(path, max_bytes).decode("utf-8")
    except _kfs.FsError as exc:
        if isinstance(exc.__cause__, OSError):
            raise exc.__cause__ from exc
        raise ValueError(str(exc)) from exc


def parse_replay_frames(text: str) -> list[dict]:
    """Parse recorded spectrum sweep CSV (rtl_power/hackrf_sweep) or JSON frames (fail-closed)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Replay input is empty")
    if len(text.encode("utf-8")) > MAX_REPLAY_BYTES:
        raise ValueError("Replay input exceeds 8 MiB limit")
    stripped = text.strip()

    if stripped.startswith("{") or stripped.startswith("["):
        try:
            raw = json.loads(stripped)
        except (ValueError, RecursionError) as exc:
            raise ValueError(f"Malformed replay JSON: {exc}") from exc
        raw_frames = raw["frames"] if isinstance(raw, dict) and isinstance(raw.get("frames"), list) else (raw if isinstance(raw, list) else [raw])
        out: list[dict] = []
        for idx, item in enumerate(raw_frames):
            if not isinstance(item, dict):
                raise ValueError(f"Replay frame {idx} must be an object")
            bins_raw = item.get("bins_db") if "bins_db" in item else item.get("bins_dbfs")
            if not isinstance(bins_raw, list) or len(bins_raw) < 3:
                raise ValueError(f"Replay frame {idx} missing valid bins_db/bins_dbfs")
            try:
                bins = [float(x) for x in bins_raw]
                center_hz = float(item.get("center_hz") or 0.0)
                sample_rate_hz = float(item.get("sample_rate_hz") or 0.0)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError(f"Replay frame {idx} has a non-numeric value") from exc
            if any(not math.isfinite(x) for x in bins):
                raise ValueError(f"Replay frame {idx} contains non-finite value")
            if not _plausible_band(center_hz, sample_rate_hz):
                raise ValueError(f"Replay frame {idx} requires positive center_hz and sample_rate_hz")
            out.append({
                "timestamp_utc": str(item.get("timestamp_utc") or item.get("captured_at_utc") or ""),
                "center_hz": center_hz,
                "sample_rate_hz": sample_rate_hz,
                "bins_db": bins,
                "band": str(item.get("band") or item.get("band_name") or ""),
            })
        if not out:
            raise ValueError("Replay JSON contains no frames")
        return out

    # CSV fallback: rtl_power / hackrf_sweep format
    parsed = parse_rtl_power_csv(stripped)
    if not parsed:
        raise ValueError("No valid spectrum replay frames found in CSV input")
    out_csv: list[dict] = []
    for row in csv.reader(io.StringIO(stripped)):
        if len(row) < 7:
            continue
        try:
            date_s = row[0].strip()
            time_s = row[1].strip()
            low_hz = float(row[2].strip())
            high_hz = float(row[3].strip())
            bins = [float(x.strip()) for x in row[6:] if x.strip()]
        except ValueError:
            continue
        if len(bins) < 3 or not _plausible_band((low_hz + high_hz) / 2.0, high_hz - low_hz) or any(not math.isfinite(x) for x in bins):
            continue
        ts = f"{date_s}T{time_s}Z" if date_s and time_s else ""
        out_csv.append({
            "timestamp_utc": ts,
            "center_hz": (low_hz + high_hz) / 2.0,
            "sample_rate_hz": high_hz - low_hz,
            "bins_db": bins,
            "band": "",
        })
    if not out_csv:
        raise ValueError("No valid spectrum replay frames found in CSV input")
    return out_csv


def replay_spectrum_frames(
    frames_or_text: str | list[dict],
    *,
    occupancy_above_floor_db: float = 10.0,
    spike_threshold_db: float = 16.0,
    floor_jump_db: float = 8.0,
) -> dict:
    """Replay spectrum frames: per-bucket peak-hold, average, occupancy %, and burst anomalies."""
    frames = parse_replay_frames(frames_or_text) if isinstance(frames_or_text, str) else list(frames_or_text)
    if not frames:
        raise ValueError("No replay frames provided")

    # rtl_power and hackrf_sweep write one row per frequency segment. Every row goes to its own place
    # on one axis; a segment seen again starts the next sweep. Each segment has its own noise floor.
    rows = []
    detectors: dict[tuple[float, float], RfBurstDetector] = {}
    events: list[RfAnomaly] = []
    sweep, seen = 0, set()
    for fr in frames:
        arr = np.asarray(fr["bins_db"], dtype=np.float32)
        center, rate = float(fr["center_hz"]), float(fr["sample_rate_hz"])
        if arr.size < 3:
            raise ValueError("Replay frames must have at least 3 bins")
        if not _plausible_band(center, rate):
            raise ValueError("Replay frames require a plausible center_hz and sample_rate_hz")
        if center in seen:
            sweep += 1
            seen.clear()
        seen.add(center)
        rows.append((sweep, center - rate / 2.0, rate, arr))
        det = detectors.get((center, rate))
        if det is None:
            det = detectors[(center, rate)] = RfBurstDetector(
                spike_threshold_db=spike_threshold_db, floor_jump_db=floor_jump_db, min_history=1, max_events=1)
        events += det.analyze(arr, center, rate, band=str(fr.get("band") or ""),
                              timestamp_utc=str(fr.get("timestamp_utc") or "") or None)

    low_hz = min(low for _, low, _, _ in rows)
    sample_rate_hz = max(low + rate for _, low, rate, _ in rows) - low_hz
    center_hz = low_hz + sample_rate_hz / 2.0
    finest_hz = min(rate / arr.size for _, _, rate, arr in rows)
    bin_count = max(3, int(min(math.ceil(sample_rate_hz / finest_hz - 1e-6), MAX_REPLAY_BINS,
                               MAX_REPLAY_CELLS // (sweep + 1))))
    bin_hz = sample_rate_hz / bin_count

    every = np.concatenate([arr for _, _, _, arr in rows])
    floor_db = float(np.median(every))
    occ_cutoff = floor_db + float(occupancy_above_floor_db)
    peak_hold = np.full(bin_count, -np.inf)
    sums, hits, counts = np.zeros(bin_count), np.zeros(bin_count), np.zeros(bin_count)
    line = np.full(bin_count, -np.inf)
    for idx, (number, low, rate, arr) in enumerate(rows):
        edges = (low - low_hz + np.arange(arr.size + 1) * (rate / arr.size)) / bin_hz
        first = np.clip((edges[:-1] + 1e-6).astype(int), 0, bin_count - 1)
        last = np.clip(np.ceil(edges[1:] - 1e-6).astype(int), first + 1, bin_count)
        widths = last - first
        cells = np.repeat(first - np.concatenate(([0], np.cumsum(widths)[:-1])), widths) + np.arange(widths.sum())
        np.maximum.at(line, cells, np.repeat(arr, widths))
        if idx + 1 < len(rows) and rows[idx + 1][0] == number:
            continue
        got = np.isfinite(line)
        np.maximum(peak_hold, line, out=peak_hold)
        sums[got] += line[got]
        hits += line >= occ_cutoff
        counts += got
        line.fill(-np.inf)

    # A gap in the sweep has no data: it is drawn at the bottom and never counted.
    known = counts > 0
    avg_bins = np.where(known, sums / np.maximum(counts, 1), NO_DATA_DB)
    occ_pct = hits * 100.0 / np.maximum(counts, 1)
    busiest_idx = int(np.lexsort((-np.arange(bin_count), peak_hold, occ_pct))[-1])
    peak_hold = np.where(known, peak_hold, NO_DATA_DB)
    busiest_freq_hz = low_hz + busiest_idx * bin_hz

    ev_list = [dataclasses.asdict(e) for e in events[-MAX_REPLAY_EVENTS:]]
    return {
        "version": 1,
        "frame_count": len(frames),
        "bin_count": bin_count,
        "center_hz": center_hz,
        "sample_rate_hz": sample_rate_hz,
        "overall_floor_db": round(floor_db, 2),
        "occupancy_cutoff_db": round(occ_cutoff, 2),
        "max_peak_db": round(float(np.max(every)), 2),
        "busiest_bin_index": busiest_idx,
        "busiest_freq_hz": round(busiest_freq_hz, 1),
        "max_occupancy_pct": round(float(np.max(occ_pct)), 2),
        "peak_hold_db": [round(float(x), 2) for x in peak_hold],
        "avg_db": [round(float(x), 2) for x in avg_bins],
        "occupancy_pct": [round(float(x), 2) for x in occ_pct],
        "anomaly_count": len(events),
        "anomalies": ev_list,
    }
