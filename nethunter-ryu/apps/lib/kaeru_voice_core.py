# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for KaeruVoice: WAV PCM16 analysis, AES-256-GCM .kvoc vault, and Whisper CLI wrapper.

Cross-compatible byte-for-byte with Android KaeruVoice (`VoiceVault.kt` / `WhisperRunner.kt`).
`.kvoc` v1 binary layout:
  [0..4)   magic b"KVOC"
  [4]      version 0x01
  [5..21)  salt (16 bytes)
  [21..25) iterations (uint32 big-endian, >= 1000)
  [25..37) GCM nonce (12 bytes)
  [37..41) header_len (uint32 big-endian)
  [41..H)  header JSON UTF-8 (version, id, created_utc, duration_ms, sample_rate, channels)
  [H..]    AES-256-GCM ciphertext + 16-byte tag over:
             uint32_be(inner_len) || inner_json(title, transcript) || audio_bytes
  AAD = entire byte range [0..H) (magic through header JSON).
"""
from __future__ import annotations

import dataclasses
import datetime as _dt
import hashlib
import hmac
import io
import json
import math
import os
import re
import shutil
import struct
import select
import subprocess
import sys
import tempfile
import uuid
import wave
from pathlib import Path
from typing import Optional

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

KVOC_MAGIC = b"KVOC"
KVOC_VERSION = 1
SALT_LEN = 16
NONCE_LEN = 12
TAG_LEN = 16
DEFAULT_ITERATIONS = 600_000
MIN_ITERATIONS = 1_000
MAX_ITERATIONS = 10_000_000
MIN_MODEL_BYTES = 1_048_576
WHISPER_CANDIDATES = ("ryu-voice", "whisper-cli", "whisper-cpp")
_HEADER_PREFIX_FMT = ">4sB16sI12sI"
_HEADER_PREFIX_LEN = struct.calcsize(_HEADER_PREFIX_FMT)  # 41 bytes
_SEGMENT_RE = re.compile(
    r"^\s*\[(?:(\d{2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{2}):)?(\d{2}):(\d{2})[.,](\d{3})\]\s*(.*)$"
)


@dataclasses.dataclass
class WavStats:
    sample_rate: int
    channels: int
    bits_per_sample: int
    num_samples: int
    duration_ms: int
    rms_dbfs: float
    peak_dbfs: float
    peaks: list[float]


@dataclasses.dataclass
class VoiceMetadata:
    id: str
    title: str
    created_utc: str
    duration_ms: int
    sample_rate: int = 16000
    channels: int = 1
    transcript: str = ""
    version: int = KVOC_VERSION


@dataclasses.dataclass
class TranscriptSegment:
    start_ms: int
    end_ms: int
    text: str


def utc_now_iso() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def encode_wav_pcm16(samples: list[int], sample_rate: int = 16000, channels: int = 1) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        clamped = [max(-32768, min(32767, int(s))) for s in samples]
        wf.writeframes(struct.pack(f"<{len(clamped)}h", *clamped))
    return buf.getvalue()


def make_test_tone_wav(duration_s: float = 1.5, freq_hz: float = 440.0, sample_rate: int = 16000) -> bytes:
    n = max(1, int(sample_rate * duration_s))
    samples = []
    for i in range(n):
        t = i / sample_rate
        env = min(1.0, i / 400.0, (n - 1 - i) / 400.0)
        mod = 0.55 + 0.45 * math.sin(2.0 * math.pi * 3.0 * t)
        val = math.sin(2.0 * math.pi * freq_hz * t) * env * mod * 22000.0
        samples.append(int(val))
    return encode_wav_pcm16(samples, sample_rate=sample_rate, channels=1)


def _dbfs(linear: float) -> float:
    if linear <= 1e-6:
        return -96.0
    return max(-96.0, round(20.0 * math.log10(linear), 2))


def analyze_wav(data: bytes, bars: int = 64) -> WavStats:
    if len(data) < 44:
        raise ValueError("WAV data too short")
    with wave.open(io.BytesIO(data), "rb") as wf:
        channels = wf.getnchannels()
        sample_width = wf.getsampwidth()
        sample_rate = wf.getframerate()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)
    if sample_width != 2:
        raise ValueError(f"Only 16-bit PCM WAV supported, got {sample_width * 8}-bit")
    total_vals = len(raw) // 2
    if total_vals == 0:
        return WavStats(sample_rate, channels, 16, 0, 0, -96.0, -96.0, [0.0] * bars)
    samples = struct.unpack(f"<{total_vals}h", raw[: total_vals * 2])
    sum_sq = 0.0
    max_abs = 0
    for s in samples:
        a = abs(s)
        if a > max_abs:
            max_abs = a
        nf = s / 32768.0
        sum_sq += nf * nf
    rms = math.sqrt(sum_sq / total_vals)
    peak = max_abs / 32768.0
    peaks: list[float] = []
    if bars > 0:
        step = max(1, total_vals // bars)
        for b in range(bars):
            start = b * step
            end = min(total_vals, start + step) if b < bars - 1 else total_vals
            if start >= end:
                peaks.append(0.0)
                continue
            chunk_max = max(abs(x) for x in samples[start:end])
            peaks.append(round(min(1.0, chunk_max / 32768.0), 4))
    duration_ms = int(round((n_frames / sample_rate) * 1000.0)) if sample_rate > 0 else 0
    return WavStats(
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=16,
        num_samples=n_frames,
        duration_ms=duration_ms,
        rms_dbfs=_dbfs(rms),
        peak_dbfs=_dbfs(peak),
        peaks=peaks,
    )


def _derive_key(passphrase: str, salt: bytes, iterations: int) -> bytes:
    if not passphrase:
        raise ValueError("Passphrase must not be empty")
    if iterations < MIN_ITERATIONS:
        raise ValueError(f"Iterations must be >= {MIN_ITERATIONS}")
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=salt,
        iterations=iterations,
    )
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_kvoc(
    audio_bytes: bytes,
    passphrase: str,
    metadata: VoiceMetadata,
    *,
    iterations: int = DEFAULT_ITERATIONS,
    salt: Optional[bytes] = None,
    nonce: Optional[bytes] = None,
) -> bytes:
    if salt is None:
        salt = os.urandom(SALT_LEN)
    if nonce is None:
        nonce = os.urandom(NONCE_LEN)
    if len(salt) != SALT_LEN or len(nonce) != NONCE_LEN:
        raise ValueError("Invalid salt or nonce length")
    header_obj = {
        "version": KVOC_VERSION,
        "id": metadata.id or uuid.uuid4().hex[:16],
        "created_utc": metadata.created_utc or utc_now_iso(),
        "duration_ms": int(metadata.duration_ms),
        "sample_rate": int(metadata.sample_rate),
        "channels": int(metadata.channels),
    }
    header_bytes = json.dumps(header_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
    inner_obj = {
        "title": metadata.title,
        "transcript": metadata.transcript,
    }
    inner_bytes = json.dumps(inner_obj, separators=(",", ":"), sort_keys=True).encode("utf-8")
    plaintext = struct.pack(">I", len(inner_bytes)) + inner_bytes + audio_bytes
    prefix = struct.pack(
        _HEADER_PREFIX_FMT,
        KVOC_MAGIC,
        KVOC_VERSION,
        salt,
        iterations,
        nonce,
        len(header_bytes),
    )
    aad = prefix + header_bytes
    key = _derive_key(passphrase, salt, iterations)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, aad)
    return aad + ciphertext


def peek_kvoc_header(blob: bytes) -> VoiceMetadata:
    if len(blob) < _HEADER_PREFIX_LEN + TAG_LEN:
        raise ValueError("KVOC container too short")
    magic, version, _salt, iterations, _nonce, header_len = struct.unpack(
        _HEADER_PREFIX_FMT, blob[:_HEADER_PREFIX_LEN]
    )
    if magic != KVOC_MAGIC:
        raise ValueError("Invalid KVOC magic")
    if version != KVOC_VERSION:
        raise ValueError(f"Unsupported KVOC version {version}")
    if not MIN_ITERATIONS <= iterations <= MAX_ITERATIONS:
        raise ValueError("Unsafe KVOC iteration count")
    header_end = _HEADER_PREFIX_LEN + header_len
    if header_end + TAG_LEN > len(blob):
        raise ValueError("Truncated KVOC header")
    header_obj = json.loads(blob[_HEADER_PREFIX_LEN:header_end].decode("utf-8"))
    return VoiceMetadata(
        id=str(header_obj.get("id", "")),
        title="[encrypted]",
        created_utc=str(header_obj.get("created_utc", "")),
        duration_ms=int(header_obj.get("duration_ms", 0)),
        sample_rate=int(header_obj.get("sample_rate", 16000)),
        channels=int(header_obj.get("channels", 1)),
        transcript="",
        version=int(header_obj.get("version", version)),
    )


def decrypt_kvoc(blob: bytes, passphrase: str) -> tuple[VoiceMetadata, bytes]:
    if len(blob) < _HEADER_PREFIX_LEN + TAG_LEN:
        raise ValueError("KVOC container too short")
    magic, version, salt, iterations, nonce, header_len = struct.unpack(
        _HEADER_PREFIX_FMT, blob[:_HEADER_PREFIX_LEN]
    )
    if magic != KVOC_MAGIC:
        raise ValueError("Invalid KVOC magic")
    if version != KVOC_VERSION:
        raise ValueError(f"Unsupported KVOC version {version}")
    if not MIN_ITERATIONS <= iterations <= MAX_ITERATIONS:
        raise ValueError("Unsafe KVOC iteration count")
    header_end = _HEADER_PREFIX_LEN + header_len
    if header_end + TAG_LEN > len(blob):
        raise ValueError("Truncated KVOC container")
    aad = blob[:header_end]
    ciphertext = blob[header_end:]
    header_obj = json.loads(blob[_HEADER_PREFIX_LEN:header_end].decode("utf-8"))
    key = _derive_key(passphrase, salt, iterations)
    try:
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, aad)
    except Exception as exc:
        raise ValueError("Wrong passphrase or tampered KVOC container") from exc
    if len(plaintext) < 4:
        raise ValueError("Malformed KVOC payload")
    (inner_len,) = struct.unpack(">I", plaintext[:4])
    if 4 + inner_len > len(plaintext):
        raise ValueError("Truncated KVOC inner metadata")
    inner_obj = json.loads(plaintext[4 : 4 + inner_len].decode("utf-8"))
    audio = plaintext[4 + inner_len :]
    meta = VoiceMetadata(
        id=str(header_obj.get("id", "")),
        title=str(inner_obj.get("title", "")),
        created_utc=str(header_obj.get("created_utc", "")),
        duration_ms=int(header_obj.get("duration_ms", 0)),
        sample_rate=int(header_obj.get("sample_rate", 16000)),
        channels=int(header_obj.get("channels", 1)),
        transcript=str(inner_obj.get("transcript", "")),
        version=int(header_obj.get("version", version)),
    )
    return meta, audio


def detect_whisper_binary(extra_dirs: tuple[str, ...] = ()) -> Optional[str]:
    search_path = os.pathsep.join([*extra_dirs, os.environ.get("PATH", "")])
    for name in WHISPER_CANDIDATES:
        found = shutil.which(name, path=search_path)
        if found:
            return found
    return None


def validate_model_path(path: str | Path) -> tuple[bool, str]:
    p = Path(path)
    if not str(path).strip():
        return False, "No model path provided"
    if not p.exists():
        return False, f"Model not found: {p}"
    if not p.is_file():
        return False, f"Not a regular file: {p}"
    if p.suffix.lower() not in {".bin", ".gguf", ".pt"}:
        return False, f"Unexpected model extension: {p.suffix or '(none)'}"
    if p.stat().st_size < MIN_MODEL_BYTES:
        return False, "Model file is unexpectedly small (< 1 MiB)"
    return True, "Model ready"


def _ts_to_ms(h: Optional[str], m: str, s: str, ms: str) -> int:
    return ((int(h or 0) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def parse_whisper_output(text: str) -> tuple[list[TranscriptSegment], str]:
    segments: list[TranscriptSegment] = []
    plain_lines: list[str] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = _SEGMENT_RE.match(line)
        if match:
            start_ms = _ts_to_ms(*match.group(1, 2, 3, 4))
            end_ms = _ts_to_ms(*match.group(5, 6, 7, 8))
            body = match.group(9).strip()
            if body:
                segments.append(TranscriptSegment(start_ms, end_ms, body))
                plain_lines.append(body)
        elif not line.startswith("whisper_") and not line.startswith("main:"):
            plain_lines.append(line)
    return segments, " ".join(plain_lines).strip()


def run_whisper(wav_path: str | Path, model_path: str | Path, binary: Optional[str] = None, timeout_s: int = 120) -> tuple[list[TranscriptSegment], str]:
    exe = binary or detect_whisper_binary()
    if not exe:
        raise FileNotFoundError("No local Whisper binary found (ryu-voice / whisper-cli / whisper-cpp)")
    ok, reason = validate_model_path(model_path)
    if not ok:
        raise ValueError(reason)
    cmd = [exe, "-m", str(model_path), "-f", str(wav_path), "--no-prints"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=True)
    return parse_whisper_output(proc.stdout)


def format_ms(ms: int) -> str:
    s = max(0, int(ms)) // 1000
    return f"{s // 60:02d}:{s % 60:02d}"


def export_transcript_markdown(meta: VoiceMetadata, segments: list[TranscriptSegment]) -> str:
    lines = [
        f"# {meta.title or 'Voice Memo'}",
        "",
        f"- **ID**: `{meta.id}`",
        f"- **Created**: {meta.created_utc}",
        f"- **Duration**: {format_ms(meta.duration_ms)}",
        f"- **Audio**: {meta.sample_rate} Hz, {meta.channels}ch PCM16",
        "",
        "## Transcript",
        "",
    ]
    if segments:
        for seg in segments:
            lines.append(f"- `[{format_ms(seg.start_ms)}]` {seg.text}")
    else:
        lines.append(meta.transcript.strip() or "_No transcript yet._")
    lines.append("")
    return "\n".join(lines)


def export_name(meta: VoiceMetadata) -> str:
    """A plain file name for the transcript, readable on both systems."""
    title = re.sub(r"[^\w .-]", "", meta.title).strip(" .")[:60] or "Voice memo"
    return f"{title} {meta.created_utc[:10]}.md"


def save_kvoc(path: str | Path, blob: bytes) -> None:
    """Replaces the file only when the new one is complete on the disk."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(blob)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)


def loudest(pcm: bytes) -> float:
    """The loudest sample (0..1) of 16-bit little-endian audio."""
    count = len(pcm) // 2
    return min(1.0, max(map(abs, struct.unpack(f"<{count}h", pcm[:count * 2])), default=0) / 32768.0)


def wav_from_pcm(pcm: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm[:len(pcm) // 2 * 2])
    return buf.getvalue()


RECORD_COMMAND = ("parec", "--format=s16le", "--rate=16000", "--channels=1", "--latency-msec=50")
MAX_RECORD_SECONDS = 600


def record_wav(stop, on_level=None, command=RECORD_COMMAND, max_seconds=MAX_RECORD_SECONDS) -> bytes:
    """Records the microphone until the event `stop` is set. The audio stays in memory. Blocks."""
    try:
        mic = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    except OSError as exc:
        raise RuntimeError("Could not start the recorder (parec)") from exc
    pcm = bytearray()
    limit = max_seconds * 32000
    try:
        while not stop.is_set() and len(pcm) < limit:
            if not select.select([mic.stdout], [], [], 0.1)[0]:
                continue
            block = os.read(mic.stdout.fileno(), 3200)
            if not block:
                break
            pcm += block
            if on_level:
                on_level(len(pcm) / 32000, loudest(block))
    finally:
        mic.kill()
        mic.wait()
        mic.stdout.close()
    if not pcm:
        raise RuntimeError("Nothing was recorded. Is a microphone available?")
    return wav_from_pcm(bytes(pcm[:limit]))


def play_wav(data: bytes, stop, command=("pacat", "--playback")) -> None:
    """Plays a PCM16 WAV file until it ends or the event `stop` is set. Blocks."""
    with wave.open(io.BytesIO(data), "rb") as wf:
        args = [*command, "--format=s16le", f"--rate={wf.getframerate()}", f"--channels={wf.getnchannels()}"]
        pcm = wf.readframes(wf.getnframes())
    with tempfile.TemporaryFile() as audio:
        audio.write(pcm)
        audio.seek(0)
        try:
            player = subprocess.Popen(args, stdin=audio, stderr=subprocess.DEVNULL)
        except OSError as exc:
            raise RuntimeError("Could not start playback (pacat)") from exc
        while player.poll() is None:
            if stop.wait(0.05):
                try:
                    player.kill()
                except ProcessLookupError:
                    pass
                break
        player.wait()
    if player.returncode and not stop.is_set():
        raise RuntimeError("Playback failed")


# ------------------------------------------------------------ Forensic WAV Redaction, Custody & Sync

MAX_WAV_BYTES = 64 * 1024 * 1024
BEEP_FREQ_HZ = 1000
BEEP_AMPLITUDE = 12000
VOICE_INDEX_FORMAT = "kaeru-voice-index-v1"
_SAFE_SPAN_MODES = frozenset({"silence", "beep"})


@dataclasses.dataclass(frozen=True)
class WavLayout:
    sample_rate: int
    channels: int
    bits_per_sample: int
    block_align: int
    data_offset: int
    data_size: int
    frame_count: int
    duration_ms: int


@dataclasses.dataclass(frozen=True)
class RedactSpan:
    start_ms: int
    end_ms: int
    mode: str = "silence"

    def to_dict(self) -> dict:
        return {"end_ms": int(self.end_ms), "mode": str(self.mode), "start_ms": int(self.start_ms)}


@dataclasses.dataclass(frozen=True)
class VoiceIndexEntry:
    id: str
    title: str
    created_utc: str
    updated_utc: str
    duration_ms: int
    sample_rate: int = 16000
    channels: int = 1
    deleted: bool = False
    sha256: str = ""

    def to_dict(self) -> dict:
        return {
            "channels": int(self.channels),
            "created_utc": str(self.created_utc),
            "deleted": bool(self.deleted),
            "duration_ms": int(self.duration_ms),
            "id": str(self.id),
            "sample_rate": int(self.sample_rate),
            "sha256": str(self.sha256).lower(),
            "title": str(self.title),
            "updated_utc": str(self.updated_utc),
        }


def parse_wav_pcm16(data: bytes) -> WavLayout:
    """Strictly parse a 16-bit PCM RIFF/WAVE buffer (64 MiB cap, fail-closed on malformed chunks)."""
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise ValueError("WAV input must be bytes")
    n = len(data)
    if n < 44:
        raise ValueError("WAV data too short")
    if n > MAX_WAV_BYTES:
        raise ValueError("WAV data exceeds 64 MiB limit")
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("Invalid RIFF/WAVE header")
    (riff_size,) = struct.unpack_from("<I", data, 4)
    riff_end = 8 + riff_size
    if riff_size < 4 or riff_end > n:
        raise ValueError("Truncated or invalid RIFF size")

    pos = 12
    fmt: tuple[int, int, int, int] | None = None
    data_chunk: tuple[int, int] | None = None
    while pos + 8 <= riff_end:
        cid = bytes(data[pos : pos + 4])
        (csize,) = struct.unpack_from("<I", data, pos + 4)
        body_start = pos + 8
        body_end = body_start + csize
        if body_end > riff_end:
            raise ValueError(f"Truncated WAV chunk: {cid!r}")
        if cid == b"fmt ":
            if fmt is not None:
                raise ValueError("Duplicate WAV fmt chunk")
            if csize < 16:
                raise ValueError("WAV fmt chunk too short")
            audio_fmt, channels, sample_rate, byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", data, body_start)
            if audio_fmt != 1:
                raise ValueError(f"Only uncompressed PCM WAV supported (got format {audio_fmt})")
            if bits != 16:
                raise ValueError(f"Only 16-bit PCM WAV supported (got {bits}-bit)")
            if not (1 <= channels <= 8):
                raise ValueError(f"Unsupported channel count: {channels}")
            if not (1 <= sample_rate <= 384_000):
                raise ValueError(f"Unsupported sample rate: {sample_rate}")
            expected_align = channels * 2
            if block_align != expected_align or byte_rate != sample_rate * expected_align:
                raise ValueError("Inconsistent WAV block_align / byte_rate")
            fmt = (sample_rate, channels, bits, block_align)
        elif cid == b"data":
            if data_chunk is not None:
                raise ValueError("Duplicate WAV data chunk")
            data_chunk = (body_start, csize)
        pos = body_end + (csize & 1)

    if fmt is None:
        raise ValueError("Missing WAV fmt chunk")
    if data_chunk is None:
        raise ValueError("Missing WAV data chunk")
    sample_rate, channels, bits, block_align = fmt
    data_offset, data_size = data_chunk
    if data_size % block_align != 0:
        raise ValueError("WAV data size is not aligned to sample frame size")
    frame_count = data_size // block_align
    duration_ms = (frame_count * 1000) // sample_rate
    return WavLayout(
        sample_rate=sample_rate,
        channels=channels,
        bits_per_sample=bits,
        block_align=block_align,
        data_offset=data_offset,
        data_size=data_size,
        frame_count=frame_count,
        duration_ms=duration_ms,
    )


def _deterministic_beep_sample(frame_offset: int, sample_rate: int) -> int:
    """Exact integer 1 kHz triangle wave in [-12000, +12000], identical across Python & Kotlin."""
    p = (frame_offset * BEEP_FREQ_HZ) % sample_rate
    q = (p * 4) // sample_rate
    rem = (p * 4) % sample_rate
    step = (BEEP_AMPLITUDE * rem) // sample_rate
    if q == 0:
        return step
    if q == 1:
        return BEEP_AMPLITUDE - step
    if q == 2:
        return -step
    return -BEEP_AMPLITUDE + step


def redact_wav_spans(
    wav_bytes: bytes,
    spans: list[RedactSpan | dict | tuple],
) -> tuple[bytes, list[RedactSpan]]:
    """Losslessly redact [start_ms, end_ms] spans in-place with silence or deterministic 1 kHz beep."""
    layout = parse_wav_pcm16(wav_bytes)
    normalized: list[RedactSpan] = []
    for sp in spans:
        if isinstance(sp, RedactSpan):
            s_ms, e_ms, mode = sp.start_ms, sp.end_ms, sp.mode
        elif isinstance(sp, dict):
            s_ms = int(sp["start_ms"])
            e_ms = int(sp["end_ms"])
            mode = str(sp.get("mode") or "silence")
        else:
            s_ms, e_ms = int(sp[0]), int(sp[1])
            mode = str(sp[2]) if len(sp) > 2 else "silence"
        mode = mode.strip().lower()
        if mode not in _SAFE_SPAN_MODES:
            raise ValueError(f"Unsupported redaction mode: {mode}")
        if s_ms < 0 or e_ms <= s_ms:
            raise ValueError(f"Invalid redaction span [{s_ms}, {e_ms})")
        normalized.append(RedactSpan(s_ms, e_ms, mode))

    normalized.sort(key=lambda r: (r.start_ms, r.end_ms, r.mode))
    out = bytearray(wav_bytes)
    applied: list[RedactSpan] = []
    for sp in normalized:
        start_frame = min(layout.frame_count, (sp.start_ms * layout.sample_rate) // 1000)
        # The length in ms is rounded down: a span up to it must also cover the last samples.
        end_frame = layout.frame_count if sp.end_ms >= layout.duration_ms else (sp.end_ms * layout.sample_rate) // 1000
        if end_frame <= start_frame:
            continue
        if sp.mode == "silence":
            b_start = layout.data_offset + start_frame * layout.block_align
            b_end = layout.data_offset + end_frame * layout.block_align
            out[b_start:b_end] = bytes(b_end - b_start)
        else:
            # The tone repeats, so build one period and copy it: a loop over every frame froze the window.
            period = layout.sample_rate // math.gcd(layout.sample_rate, BEEP_FREQ_HZ)
            tone = b"".join(struct.pack("<h", _deterministic_beep_sample(f, layout.sample_rate)) * layout.channels
                            for f in range(min(period, end_frame - start_frame)))
            b_start = layout.data_offset + start_frame * layout.block_align
            size = (end_frame - start_frame) * layout.block_align
            out[b_start:b_start + size] = (tone * (size // len(tone) + 1))[:size]
        # The receipt states what was overwritten, not what was asked for.
        applied.append(dataclasses.replace(sp, end_ms=min(sp.end_ms, max(layout.duration_ms, sp.start_ms + 1))))
    return bytes(out), applied


def canonical_json_bytes(obj: dict) -> bytes:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _zeroize(buf: bytearray) -> None:
    try:
        import kaeru_fs as _kfs  # type: ignore
        _kfs.zeroize_bytes(buf)
    except ImportError:
        for i in range(len(buf)):
            buf[i] = 0


def _compute_hmac_hex(unsigned_obj: dict, hmac_key: bytes | bytearray | str) -> str:
    key_buf = bytearray(hmac_key.encode("utf-8")) if isinstance(hmac_key, str) else bytearray(hmac_key)
    if not key_buf:
        raise ValueError("HMAC key must not be empty")
    try:
        return hmac.new(bytes(key_buf), canonical_json_bytes(unsigned_obj), hashlib.sha256).hexdigest()
    finally:
        _zeroize(key_buf)


def build_voice_receipt(
    wav_bytes: bytes,
    *,
    redacted_spans: list[RedactSpan | dict] | None = None,
    timestamp_utc: str | None = None,
    hmac_key: bytes | bytearray | str | None = None,
) -> dict:
    """Build canonical acoustic chain-of-custody receipt JSON (no raw audio or device IDs)."""
    layout = parse_wav_pcm16(wav_bytes)
    spans_list: list[dict] = []
    for sp in redacted_spans or []:
        if isinstance(sp, RedactSpan):
            spans_list.append(sp.to_dict())
        else:
            spans_list.append(RedactSpan(int(sp["start_ms"]), int(sp["end_ms"]), str(sp.get("mode") or "silence")).to_dict())
    spans_list.sort(key=lambda d: (d["start_ms"], d["end_ms"], d["mode"]))

    receipt: dict = {
        "byte_length": len(wav_bytes),
        "capture_sha256": hashlib.sha256(wav_bytes).hexdigest(),
        "channels": layout.channels,
        "duration_ms": layout.duration_ms,
        "redacted_spans": spans_list,
        "sample_rate": layout.sample_rate,
        "timestamp_utc": timestamp_utc or utc_now_iso(),
    }
    if hmac_key is not None:
        receipt["hmac_sha256"] = _compute_hmac_hex(receipt, hmac_key)
    return receipt


def verify_voice_receipt(
    receipt: dict,
    wav_bytes: bytes,
    *,
    hmac_key: bytes | bytearray | str | None = None,
    require_hmac: bool = False,
) -> tuple[bool, list[str]]:
    """Fail-closed verification of acoustic custody receipt against WAV bytes and optional HMAC key."""
    errors: list[str] = []
    if not isinstance(receipt, dict):
        return False, ["Receipt must be a JSON object"]
    required = ("byte_length", "capture_sha256", "channels", "duration_ms", "redacted_spans", "sample_rate", "timestamp_utc")
    for key in required:
        if key not in receipt:
            errors.append(f"Missing required field: {key}")
    if errors:
        return False, errors
    try:
        layout = parse_wav_pcm16(wav_bytes)
    except ValueError as exc:
        return False, [str(exc)]
    if int(receipt["byte_length"]) != len(wav_bytes):
        errors.append("byte_length mismatch")
    actual_sha = hashlib.sha256(wav_bytes).hexdigest()
    if not hmac.compare_digest(actual_sha, str(receipt["capture_sha256"]).lower()):
        errors.append("capture_sha256 mismatch")
    if int(receipt["sample_rate"]) != layout.sample_rate:
        errors.append("sample_rate mismatch")
    if int(receipt["channels"]) != layout.channels:
        errors.append("channels mismatch")
    if int(receipt["duration_ms"]) != layout.duration_ms:
        errors.append("duration_ms mismatch")
    if not isinstance(receipt["redacted_spans"], list):
        errors.append("redacted_spans must be a list")

    has_seal = "hmac_sha256" in receipt and receipt["hmac_sha256"] is not None
    if require_hmac and not has_seal:
        errors.append("Missing required HMAC seal")
    if has_seal:
        if hmac_key is None:
            errors.append("HMAC seal present but no verification key supplied")
        else:
            unsigned = {k: v for k, v in receipt.items() if k != "hmac_sha256"}
            try:
                expected_mac = _compute_hmac_hex(unsigned, hmac_key)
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


def pack_voice_kcase_bytes(
    wav_bytes: bytes,
    passphrase: str,
    *,
    redacted_spans: list[RedactSpan | dict] | None = None,
    hmac_key: bytes | bytearray | str | None = None,
    timestamp_utc: str | None = None,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
) -> tuple[bytes, dict]:
    """Pack WAV audio + canonical custody receipt into encrypted `.kcase` bytes (`kind='voice_note'`)."""
    receipt = build_voice_receipt(
        wav_bytes,
        redacted_spans=redacted_spans,
        timestamp_utc=timestamp_utc,
        hmac_key=hmac_key,
    )
    cb = _import_casebook()
    cid = case_id or f"voice-{_dt.datetime.now(_dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    items = [
        {"kind": "voice_note", "path": "voice/audio.wav", "data": bytes(wav_bytes)},
        {"kind": "voice_note", "path": "voice/receipt.json", "data": canonical_json_bytes(receipt)},
    ]
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    blob = cb.pack_casebook_bytes(cid, items, passphrase, origin=origin, iterations=iters)
    return blob, receipt


def pack_voice_kcase(
    dest_path: str | Path,
    wav_bytes: bytes,
    passphrase: str,
    *,
    redacted_spans: list[RedactSpan | dict] | None = None,
    hmac_key: bytes | bytearray | str | None = None,
    timestamp_utc: str | None = None,
    case_id: str | None = None,
    origin: str = "linux",
    iterations: int | None = None,
) -> tuple[Path, dict]:
    """Write encrypted voice `.kcase` bundle atomically with 0600 permissions (refuses symlinks)."""
    receipt = build_voice_receipt(
        wav_bytes,
        redacted_spans=redacted_spans,
        timestamp_utc=timestamp_utc,
        hmac_key=hmac_key,
    )
    cb = _import_casebook()
    cid = case_id or f"voice-{_dt.datetime.now(_dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    items = [
        {"kind": "voice_note", "path": "voice/audio.wav", "data": bytes(wav_bytes)},
        {"kind": "voice_note", "path": "voice/receipt.json", "data": canonical_json_bytes(receipt)},
    ]
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    out = cb.pack_casebook(dest_path, cid, items, passphrase, origin=origin, iterations=iters)
    return out, receipt


def verify_voice_kcase(
    src_path: str | Path,
    passphrase: str,
    *,
    hmac_key: bytes | bytearray | str | None = None,
    require_hmac: bool = False,
    iterations: int | None = None,
) -> dict:
    cb = _import_casebook()
    src = Path(src_path)
    if src.is_symlink() or not src.is_file():
        raise ValueError(f"Casebook source must be a regular non-symlink file: {src}")
    iters = cb.DEFAULT_ITERATIONS if iterations is None else int(iterations)
    manifest, files = cb.unpack_casebook_bytes(src.read_bytes(), passphrase, iterations=iters)
    if "voice/audio.wav" not in files or "voice/receipt.json" not in files:
        raise ValueError("Voice .kcase bundle is missing voice/audio.wav or voice/receipt.json")
    receipt = json.loads(files["voice/receipt.json"].decode("utf-8"))
    ok, errors = verify_voice_receipt(receipt, files["voice/audio.wav"], hmac_key=hmac_key, require_hmac=require_hmac)
    return {"valid": ok, "errors": errors, "case_id": manifest.get("case_id"), "receipt": receipt}


# ------------------------------------------------------------ Cross-OS Voice Index LWW Sync

def _entry_rank(e: VoiceIndexEntry) -> tuple[str, int, str, str]:
    ts = e.updated_utc or e.created_utc
    return (ts, 1 if e.deleted else 0, e.title, e.sha256.lower())


def merge_voice_indexes(
    local_entries: list[VoiceIndexEntry],
    remote_entries: list[VoiceIndexEntry],
) -> list[VoiceIndexEntry]:
    """Deterministic commutative LWW merge for cross-OS voice memo indexes."""
    merged: dict[str, VoiceIndexEntry] = {}
    for entry in (*local_entries, *remote_entries):
        if not entry.id or not entry.id.strip():
            continue
        cur = merged.get(entry.id)
        if cur is None or _entry_rank(entry) > _entry_rank(cur):
            merged[entry.id] = entry
    return sorted(merged.values(), key=lambda e: e.id)


def encode_voice_index(entries: list[VoiceIndexEntry]) -> bytes:
    ordered = sorted(entries, key=lambda e: e.id)
    obj = {"entries": [e.to_dict() for e in ordered], "format": VOICE_INDEX_FORMAT}
    return canonical_json_bytes(obj)


def decode_voice_index(raw: bytes | str) -> list[VoiceIndexEntry]:
    text = raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else str(raw)
    obj = json.loads(text)
    if not isinstance(obj, dict) or obj.get("format") != VOICE_INDEX_FORMAT:
        raise ValueError(f"Unsupported voice index format (expected {VOICE_INDEX_FORMAT})")
    raw_entries = obj.get("entries")
    if not isinstance(raw_entries, list):
        raise ValueError("Voice index entries must be a list")
    out: list[VoiceIndexEntry] = []
    for item in raw_entries:
        if not isinstance(item, dict) or not str(item.get("id") or "").strip():
            raise ValueError("Malformed voice index entry")
        out.append(VoiceIndexEntry(
            id=str(item["id"]).strip(),
            title=str(item.get("title") or ""),
            created_utc=str(item.get("created_utc") or ""),
            updated_utc=str(item.get("updated_utc") or item.get("created_utc") or ""),
            duration_ms=int(item.get("duration_ms") or 0),
            sample_rate=int(item.get("sample_rate") or 16000),
            channels=int(item.get("channels") or 1),
            deleted=bool(item.get("deleted", False)),
            sha256=str(item.get("sha256") or "").lower(),
        ))
    return out


def _atomic_write_private(path: Path, data: bytes) -> None:
    import kaeru_fs as _kfs  # type: ignore

    try:
        _kfs.atomic_write_0600(path, data)
    except _kfs.FsError as exc:
        raise ValueError(str(exc)) from exc


def sync_voice_index(local_path: str | Path, shared_path: str | Path) -> tuple[list[VoiceIndexEntry], Path | None]:
    """LWW-merge local and ryu_shared voice indexes with 0600 pre-merge backup (refuses symlinks)."""
    local = Path(local_path)
    shared = Path(shared_path)
    if local.is_symlink():
        raise ValueError(f"Refusing symlink local index: {local}")
    if shared.is_symlink():
        raise ValueError(f"Refusing symlink shared index: {shared}")

    backup_path: Path | None = None
    local_bytes = b""
    local_entries: list[VoiceIndexEntry] = []
    if local.exists():
        if not local.is_file():
            raise ValueError(f"Local index is not a regular file: {local}")
        local_bytes = local.read_bytes()
        local_entries = decode_voice_index(local_bytes)
        backup_path = local.with_name(f"{local.name}.bak")
        _atomic_write_private(backup_path, local_bytes)

    remote_entries: list[VoiceIndexEntry] = []
    if shared.exists():
        if not shared.is_file():
            raise ValueError(f"Shared index is not a regular file: {shared}")
        remote_entries = decode_voice_index(shared.read_bytes())

    merged = merge_voice_indexes(local_entries, remote_entries)
    payload = encode_voice_index(merged)
    _atomic_write_private(local, payload)
    _atomic_write_private(shared, payload)
    return merged, backup_path


# ------------------------------------------------------------ Transcript PII / Keyword Auto-Redaction Mapper

_PII_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("ssn", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")),
    ("phone", re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]\d{3}[\s.-]\d{4}(?!\w)")),
    ("gps", re.compile(r"(?<![\w.])-?(?:90(?:\.0+)?|[1-8]?\d\.\d{4,})\s*,\s*-?(?:180(?:\.0+)?|(?:1[0-7]\d|[1-9]?\d)\.\d{4,})(?![\w.])")),
    ("credit_card", re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")),
)


def _merge_spans(spans: list[RedactSpan]) -> list[RedactSpan]:
    if not spans:
        return []
    ordered = sorted(spans, key=lambda s: (s.start_ms, s.end_ms, s.mode))
    merged: list[RedactSpan] = [ordered[0]]
    for cur in ordered[1:]:
        prev = merged[-1]
        if cur.mode == prev.mode and cur.start_ms <= prev.end_ms:
            merged[-1] = RedactSpan(prev.start_ms, max(prev.end_ms, cur.end_ms), prev.mode)
        else:
            merged.append(cur)
    return merged


def detect_pii_redaction_spans(
    segments: list[TranscriptSegment | dict],
    *,
    keywords: list[str] | tuple[str, ...] = (),
    mode: str = "silence",
) -> dict:
    """Scan timestamped transcript segments for PII/keywords; returns merged spans + category-only counts.

    Privacy guarantee: NEVER returns, retains, or logs matched raw PII strings.
    """
    norm_mode = str(mode or "silence").strip().lower()
    if norm_mode not in _SAFE_SPAN_MODES:
        raise ValueError(f"Unsupported redaction mode: {mode}")

    kw_patterns: list[re.Pattern[str]] = []
    for kw in keywords or ():
        clean = str(kw or "").strip()
        if clean:
            kw_patterns.append(re.compile(rf"(?<!\w){re.escape(clean)}(?!\w)", re.IGNORECASE))

    counts: dict[str, int] = {}
    raw_spans: list[RedactSpan] = []

    for seg in segments or ():
        if isinstance(seg, TranscriptSegment):
            s_ms, e_ms, text = int(seg.start_ms), int(seg.end_ms), seg.text
        elif isinstance(seg, dict):
            s_ms = int(seg.get("start_ms") or 0)
            e_ms = int(seg.get("end_ms") or 0)
            text = str(seg.get("text") or "")
        else:
            continue
        if s_ms < 0 or e_ms <= s_ms or not text:
            continue

        matched_any = False
        for category, pat in _PII_PATTERNS:
            hits = 0
            for m in pat.finditer(text):
                if category == "credit_card":
                    digits_len = sum(1 for ch in m.group(0) if ch.isdigit())
                    if not (13 <= digits_len <= 19):
                        continue
                hits += 1
            if hits:
                counts[category] = counts.get(category, 0) + hits
                matched_any = True

        kw_hits = 0
        for pat in kw_patterns:
            kw_hits += sum(1 for _ in pat.finditer(text))
        if kw_hits:
            counts["keyword"] = counts.get("keyword", 0) + kw_hits
            matched_any = True

        if matched_any:
            raw_spans.append(RedactSpan(s_ms, e_ms, norm_mode))

    merged = _merge_spans(raw_spans)
    sorted_counts = dict(sorted(counts.items()))
    return {
        "spans": merged,
        "counts": sorted_counts,
        "total_matches": sum(sorted_counts.values()),
    }
