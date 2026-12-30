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


def test_wav_redaction_strict_bounds_and_shared_vector():
    import hashlib

    # Deterministic 160-sample mono 16 kHz ramp PCM16 WAV (exact shared vector with Kotlin VoiceForensicTest)
    samples = [i * 100 for i in range(160)]  # 10 ms @ 16 kHz
    wav = core.encode_wav_pcm16(samples, sample_rate=16000, channels=1)
    assert len(wav) == 44 + 320

    # Silence [2, 5) ms and beep [6, 9) ms
    redacted, applied = core.redact_wav_spans(
        wav,
        [core.RedactSpan(2, 5, "silence"), core.RedactSpan(6, 9, "beep")],
    )
    assert len(redacted) == len(wav)
    assert redacted[:44] == wav[:44]  # Header preserved verbatim
    assert len(applied) == 2

    # Unredacted leading samples intact; silence region strictly zeroed
    assert redacted[44:46] == b"\x00\x00"
    assert redacted[46:48] == (100).to_bytes(2, "little", signed=True)
    sil_start = 44 + 32 * 2
    sil_end = 44 + 80 * 2
    assert redacted[sil_start:sil_end] == bytes(sil_end - sil_start)

    # Beep region non-zero and deterministic 1 kHz integer triangle wave
    beep_start = 44 + 96 * 2
    beep_end = 44 + 144 * 2
    assert any(redacted[beep_start:beep_end])

    receipt = core.build_voice_receipt(
        redacted,
        redacted_spans=applied,
        timestamp_utc="2026-12-30T21:00:00Z",
        hmac_key=b"voice-hmac-key",
    )
    assert hashlib.sha256(redacted).hexdigest() == "2b64186ca9e0c31a483d5c0edf13a3cfb56e99789f4d7ebadc4a40dd2b26e664"
    expected_json = (
        '{"byte_length":364,'
        '"capture_sha256":"2b64186ca9e0c31a483d5c0edf13a3cfb56e99789f4d7ebadc4a40dd2b26e664",'
        '"channels":1,"duration_ms":10,'
        '"hmac_sha256":"c0ef8c57f6cc319b18c095b7310700893e39a800a716e1bb738474f230960825",'
        '"redacted_spans":[{"end_ms":5,"mode":"silence","start_ms":2},{"end_ms":9,"mode":"beep","start_ms":6}],'
        '"sample_rate":16000,"timestamp_utc":"2026-12-30T21:00:00Z"}'
    )
    assert core.canonical_json_bytes(receipt).decode() == expected_json
    ok, errs = core.verify_voice_receipt(receipt, redacted, hmac_key=b"voice-hmac-key", require_hmac=True)
    assert ok is True and errs == []

    # Fail-closed verification checks
    ok_bad_key, _ = core.verify_voice_receipt(receipt, redacted, hmac_key=b"wrong")
    assert ok_bad_key is False
    ok_no_key, _ = core.verify_voice_receipt(receipt, redacted)
    assert ok_no_key is False
    ok_tampered, _ = core.verify_voice_receipt(receipt, wav, hmac_key=b"voice-hmac-key")
    assert ok_tampered is False

    # Reject malformed/truncated/non-PCM16 WAVs
    with pytest.raises(ValueError):
        core.parse_wav_pcm16(b"NOT_A_WAV" * 10)
    with pytest.raises(ValueError):
        core.parse_wav_pcm16(wav[:30])
    bad_fmt = bytearray(wav)
    bad_fmt[20:22] = (3).to_bytes(2, "little")  # IEEE float instead of PCM
    with pytest.raises(ValueError):
        core.parse_wav_pcm16(bytes(bad_fmt))
    bad_bits = bytearray(wav)
    bad_bits[34:36] = (24).to_bytes(2, "little")
    with pytest.raises(ValueError):
        core.parse_wav_pcm16(bytes(bad_bits))
    with pytest.raises(ValueError):
        core.redact_wav_spans(wav, [core.RedactSpan(5, 2, "silence")])
    with pytest.raises(ValueError):
        core.redact_wav_spans(wav, [core.RedactSpan(0, 2, "laser")])


def test_voice_kcase_roundtrip_and_tamper(tmp_path):
    import kaeru_casebook as cb

    wav = core.make_test_tone_wav(0.2, 440.0)
    redacted, spans = core.redact_wav_spans(wav, [core.RedactSpan(50, 100, "beep")])
    out = tmp_path / "voice.kcase"
    path, receipt = core.pack_voice_kcase(
        out,
        redacted,
        "voice-passphrase",
        redacted_spans=spans,
        hmac_key="seal-key",
        timestamp_utc="2026-12-30T21:05:00Z",
        iterations=1000,
    )
    assert path == out and (out.stat().st_mode & 0o777) == 0o600
    res = core.verify_voice_kcase(out, "voice-passphrase", hmac_key="seal-key", require_hmac=True, iterations=1000)
    assert res["valid"] is True and res["errors"] == []
    assert res["receipt"]["capture_sha256"] == receipt["capture_sha256"]

    manifest, files = cb.unpack_casebook_bytes(out.read_bytes(), "voice-passphrase", iterations=1000)
    assert all(it["kind"] == "voice_note" for it in manifest["items"])
    assert "voice/audio.wav" in files and "voice/receipt.json" in files

    with pytest.raises(cb.CasebookError):
        core.verify_voice_kcase(out, "wrong-pw", iterations=1000)
    sym = tmp_path / "sym.kcase"
    sym.symlink_to(out)
    with pytest.raises(cb.CasebookError):
        core.pack_voice_kcase(sym, redacted, "voice-passphrase", iterations=1000)


def test_voice_index_lww_sync_and_symlink_refusal(tmp_path):
    local = tmp_path / "local/index.json"
    shared = tmp_path / "shared/index.json"
    a_old = core.VoiceIndexEntry("m1", "Old Title", "2026-12-30T10:00:00Z", "2026-12-30T10:00:00Z", 1000)
    a_new = core.VoiceIndexEntry("m1", "New Title", "2026-12-30T10:00:00Z", "2026-12-30T12:00:00Z", 1000)
    b = core.VoiceIndexEntry("m2", "Remote", "2026-12-30T11:00:00Z", "2026-12-30T11:00:00Z", 2000)
    local.parent.mkdir()
    shared.parent.mkdir()
    local.write_bytes(core.encode_voice_index([a_old]))
    shared.write_bytes(core.encode_voice_index([a_new, b]))

    merged, bak = core.sync_voice_index(local, shared)
    assert bak is not None and bak.is_file() and (bak.stat().st_mode & 0o777) == 0o600
    assert (local.stat().st_mode & 0o777) == 0o600
    assert (shared.stat().st_mode & 0o777) == 0o600
    assert [e.id for e in merged] == ["m1", "m2"]
    assert merged[0].title == "New Title"
    assert core.decode_voice_index(bak.read_bytes())[0].title == "Old Title"

    # Tie-breaker: deleted=True wins deterministically
    t_live = core.VoiceIndexEntry("m3", "Live", "2026-12-30T10:00:00Z", "2026-12-30T10:00:00Z", 500, deleted=False)
    t_del = core.VoiceIndexEntry("m3", "Live", "2026-12-30T10:00:00Z", "2026-12-30T10:00:00Z", 500, deleted=True)
    assert core.merge_voice_indexes([t_live], [t_del])[0].deleted is True
    assert core.merge_voice_indexes([t_del], [t_live])[0].deleted is True

    # Symlink refusal
    sym = tmp_path / "sym.json"
    sym.symlink_to(local)
    with pytest.raises(ValueError):
        core.sync_voice_index(sym, shared)
    with pytest.raises(ValueError):
        core.sync_voice_index(local, sym)


def test_transcript_pii_auto_redaction_shared_vector():
    segs = [
        core.TranscriptSegment(0, 2000, "Call 555-234-5678 or email alice@example.org"),
        core.TranscriptSegment(1500, 3500, "Meet at 37.7749, -122.4194 with Project Falcon"),
        core.TranscriptSegment(5000, 7000, "SSN 123-45-6789 card 4111-1111-1111-1111"),
        core.TranscriptSegment(8000, 9500, "Nothing sensitive here"),
    ]
    res = core.detect_pii_redaction_spans(segs, keywords=["project falcon"], mode="silence")
    assert res["spans"] == [
        core.RedactSpan(0, 3500, "silence"),
        core.RedactSpan(5000, 7000, "silence"),
    ]
    assert res["counts"] == {
        "credit_card": 1,
        "email": 1,
        "gps": 1,
        "keyword": 1,
        "phone": 1,
        "ssn": 1,
    }
    assert res["total_matches"] == 6
    # Privacy guarantee: NEVER leak matched raw PII strings
    as_text = str(res)
    for secret in ("555-234-5678", "alice@example.org", "37.7749", "123-45-6789", "4111-1111-1111-1111", "Falcon"):
        assert secret not in as_text
