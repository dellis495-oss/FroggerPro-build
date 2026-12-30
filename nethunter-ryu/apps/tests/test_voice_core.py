# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Host tests for kaeru_voice_core (WAV PCM16, AES-256-GCM .kvoc, Whisper parser, shared export)."""
import json
import threading
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_voice_core as core  # noqa: E402


def test_wav_encode_and_analyze():
    wav = core.make_test_tone_wav(duration_s=1.0, freq_hz=440.0, sample_rate=16000)
    stats = core.analyze_wav(wav, bars=32)
    assert stats.sample_rate == 16000
    assert stats.channels == 1
    assert stats.bits_per_sample == 16
    assert 980 <= stats.duration_ms <= 1020
    assert -30.0 < stats.rms_dbfs < -3.0
    assert stats.peak_dbfs > stats.rms_dbfs
    assert len(stats.peaks) == 32
    assert all(0.0 <= p <= 1.0 for p in stats.peaks)


def test_kvoc_roundtrip_and_tamper_rejection():
    wav = core.make_test_tone_wav(0.5, 880.0)
    meta = core.VoiceMetadata(
        id="memo-001",
        title="Secret Field Briefing",
        created_utc="2026-12-29T12:00:00Z",
        duration_ms=500,
        sample_rate=16000,
        channels=1,
        transcript="Meet at sector emerald.",
    )
    blob = core.encrypt_kvoc(wav, "correct horse battery staple", meta, iterations=2000)
    assert blob.startswith(b"KVOC\x01")
    # Title and transcript MUST NOT appear in plaintext
    assert b"Secret Field Briefing" not in blob
    assert b"sector emerald" not in blob

    peek = core.peek_kvoc_header(blob)
    assert peek.id == "memo-001"
    assert peek.title == "[encrypted]"

    out_meta, out_wav = core.decrypt_kvoc(blob, "correct horse battery staple")
    assert out_meta.title == "Secret Field Briefing"
    assert out_meta.transcript == "Meet at sector emerald."
    assert out_wav == wav

    with pytest.raises(ValueError):
        core.decrypt_kvoc(blob, "wrong passphrase")

    # Tamper ciphertext byte
    bad = bytearray(blob)
    bad[-1] ^= 0x01
    with pytest.raises(ValueError):
        core.decrypt_kvoc(bytes(bad), "correct horse battery staple")

    # Tamper authenticated header byte
    bad_hdr = bytearray(blob)
    bad_hdr[45] ^= 0x01
    with pytest.raises(ValueError):
        core.decrypt_kvoc(bytes(bad_hdr), "correct horse battery staple")


def test_whisper_parser_and_shared_export(tmp_path):
    raw = """
whisper_init_from_file: loading model
[00:00.000 --> 00:02.150]  Alpha check on channel four.
[00:02.150 --> 00:05.000]  Signal clear.
"""
    segs, text = core.parse_whisper_output(raw)
    assert len(segs) == 2
    assert segs[0].start_ms == 0
    assert segs[0].end_ms == 2150
    assert text == "Alpha check on channel four. Signal clear."

    meta = core.VoiceMetadata("abc-123", "Radio Check", "2026-12-29T12:00:00Z", 5000, transcript=text)
    assert "Alpha check on channel four." in core.export_transcript_markdown(meta, segs)
    assert core.export_name(meta) == "Radio Check 2026-12-29.md"
    assert core.export_name(core.VoiceMetadata("x", "../../etc/passwd", "2026-12-29T12:00:00Z", 1)) == "etcpasswd 2026-12-29.md"


def test_recording_from_the_microphone_command(tmp_path):
    """A stand-in for parec: half a second of loud samples, then it keeps quiet."""
    fake = [sys.executable, "-c", "import sys,time; sys.stdout.buffer.write(b'\\x00\\x40'*8000); sys.stdout.flush(); time.sleep(30)"]
    stop, levels = threading.Event(), []

    def heard(seconds, level):
        levels.append(level)
        if seconds >= 0.5:
            stop.set()
    stats = core.analyze_wav(core.record_wav(stop, heard, command=fake))
    assert stats.duration_ms == 500 and abs(max(levels) - 0.5) < 0.01
    with pytest.raises(RuntimeError, match="Nothing"):
        core.record_wav(threading.Event(), command=["true"])


def test_save_is_atomic_and_private(tmp_path):
    target = tmp_path / "vault/a.kvoc"
    core.save_kvoc(target, b"one")
    core.save_kvoc(target, b"two")
    assert target.read_bytes() == b"two" and target.stat().st_mode & 0o077 == 0
    assert [p.name for p in target.parent.iterdir()] == ["a.kvoc"]
