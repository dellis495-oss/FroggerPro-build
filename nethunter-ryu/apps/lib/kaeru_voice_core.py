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
import io
import json
import math
import os
import re
import shutil
import struct
import select
import subprocess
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
