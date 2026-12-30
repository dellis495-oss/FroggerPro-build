# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Host tests for kaeru_sdr_core (DSP PSD, peaks, presets, IQ/CSV/rtl_tcp, waterfall, bookmarks)."""
import socket
import threading
import time
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_sdr_core as core  # noqa: E402


def test_presets_cover_tactical_bands():
    names = {p.name for p in core.PRESETS}
    for required in ("ISM 433.92", "ISM 868", "ISM 915", "FM Broadcast", "Airband", "NOAA APT", "ADS-B 1090"):
        assert required in names


def test_synthetic_iq_psd_and_peak_detection():
    iq = core.generate_synthetic_iq(1024, 433_920_000.0, 2_048_000.0, frame_index=0, seed=42)
    assert iq.shape == (1024,)
    psd = core.compute_psd_db(iq, 1024)
    assert psd.shape == (1024,)
    assert np.all((psd >= -120.0) & (psd <= 0.0))

    peaks = core.detect_peaks(psd, 433_920_000.0, 2_048_000.0, threshold_above_floor_db=12.0)
    assert len(peaks) >= 3
    # Strongest carrier sits at DC (center_hz = 433.92 MHz)
    assert abs(peaks[0].freq_hz - 433_920_000.0) < 20_000.0
    assert peaks[0].snr_db > 15.0


def test_u8_iq_and_rtl_tcp_protocol():
    iq = core.parse_u8_iq(bytes([255, 128, 0, 255, 127]))
    assert len(iq) == 2  # trailing odd byte safely dropped
    assert iq[0].real > 0.99
    assert iq[1].real < -0.99

    cmd = core.build_rtl_tcp_cmd(0x01, 433_920_000)
    assert len(cmd) == 5
    assert struct.unpack(">BI", cmd) == (0x01, 433_920_000)

    hdr = struct.pack(">4sII", b"RTL0", 5, 29)
    assert core.parse_rtl_tcp_header(hdr) == ("RTL0", 5, 29)
    with pytest.raises(ValueError):
        core.parse_rtl_tcp_header(b"BAD!" + bytes(8))


def test_rtl_power_waterfall_csv_and_bookmarks(tmp_path):
    csv_in = "2026-12-29, 12:00:00, 433000000, 434000000, 250000, 100, -70.1, -68.5, -40.2, -69.0\n"
    frames = core.parse_rtl_power_csv(csv_in)
    assert len(frames) == 1
    assert frames[0].center_hz == 433_500_000.0
    assert len(frames[0].bins_db) == 4

    wf = core.WaterfallBuffer(width=16, rows=4)
    for i in range(6):
        wf.push(np.full(8, -70.0 + i, dtype=np.float32))
    mat = wf.matrix()
    assert len(mat) == 4
    assert mat[0].shape == (16,)
    assert abs(float(mat[0][0]) - (-65.0)) < 0.01

    out_csv = core.export_spectrum_csv([-70.0, -50.0], 433_920_000.0, 2_000_000.0)
    assert "freq_hz,power_dbfs" in out_csv
    assert "-50.00" in out_csv

    bm_path = tmp_path / "bookmarks.json"
    bms = [core.Bookmark("Local Repeater", 433_920_000, "NFM", "Test")]
    core.save_bookmarks(bm_path, bms)
    loaded = core.load_bookmarks(bm_path)
    assert loaded == bms


def test_bookmarks_survive_damage(tmp_path):
    path = tmp_path / "new/bookmarks.json"
    core.save_bookmarks(path, [core.Bookmark("A", 1)])
    assert core.load_bookmarks(path) == [core.Bookmark("A", 1)]
    path.write_text('[{"label":"B","freq_hz":2,"later":true}, {"label":"no frequency"}, 7]')
    assert core.load_bookmarks(path) == [core.Bookmark("B", 2)]
    path.write_text("[{")
    assert core.load_bookmarks(path) == []


def test_address():
    assert core.parse_address("127.0.0.1") == ("127.0.0.1", 1234)
    assert core.parse_address("radio.lan:99") == ("radio.lan", 99)
    for bad in ("", ":1", "a:0", "a:70000", "a:b"):
        with pytest.raises(ValueError):
            core.parse_address(bad)


def fake_rtl_tcp(rate_hz, tone_hz, magic=b"RTL0"):
    """Speaks rtl_tcp: header, then a tone; it notes the commands it was given."""
    server, commands = socket.create_server(("127.0.0.1", 0)), []
    t = np.arange(32768) / rate_hz
    wave = np.exp(2j * np.pi * round(tone_hz * 32768 / rate_hz) * rate_hz / 32768 * t) * 0.5
    raw = np.empty(65536, np.uint8)
    raw[0::2], raw[1::2] = np.round(wave.real * 127.5 + 127.5), np.round(wave.imag * 127.5 + 127.5)

    def serve():
        with server, server.accept()[0] as client:
            client.sendall(struct.pack(">4sII", magic, 5, 29))
            client.settimeout(0.01)
            for _ in range(200):
                try:
                    got = client.recv(4096)
                    commands.extend(struct.iter_unpack(">BI", got))
                except TimeoutError:
                    pass
                except OSError:
                    return
                try:
                    client.sendall(raw.tobytes()[50001:] if _ % 2 else raw.tobytes()[:50001])   # odd pieces
                except OSError:
                    return
    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], commands


def newest(source):
    end = time.monotonic() + 5
    while time.monotonic() < end:
        if (iq := source.latest()) is not None:
            return iq
        time.sleep(0.01)
    raise AssertionError("no samples: " + source.error)


def test_real_receiver_over_rtl_tcp():
    port, commands = fake_rtl_tcp(2_048_000, 400_000)
    source = core.RtlTcpSource("127.0.0.1", port, 433_920_000, 2_048_000)
    peak = core.detect_peaks(core.average_psd_db(newest(source), 512), 433_920_000, 2_048_000)[0]
    assert abs(peak.freq_hz - 434_320_000) <= 4000 and -8 < peak.power_db < -4
    source.tune(98_100_000, 2_048_000)
    newest(source)
    time.sleep(0.1)
    assert commands == [(3, 0), (2, 2_048_000), (1, 433_920_000), (2, 2_048_000), (1, 98_100_000)]
    source.close()


def test_receiver_that_is_not_a_radio():
    port, _ = fake_rtl_tcp(2_048_000, 0, magic=b"HTTP")
    with pytest.raises(ValueError, match="magic"):
        core.RtlTcpSource("127.0.0.1", port, 1, 2_048_000)


def test_radio_that_goes_away():
    with socket.create_server(("127.0.0.1", 0)) as server:
        source = []
        maker = threading.Thread(target=lambda: source.append(core.RtlTcpSource("127.0.0.1", server.getsockname()[1], 1, 2_048_000)))
        maker.start()
        client = server.accept()[0]
        client.sendall(struct.pack(">4sII", b"RTL0", 5, 29))
        maker.join()
        client.close()
    end = time.monotonic() + 5
    while not source[0].error and time.monotonic() < end:
        time.sleep(0.01)
    assert source[0].error


def test_scanner_profiles_cover_required_domains():
    ids = {p.id for p in core.SCANNER_PROFILES}
    assert {"ism", "subghz", "aviation", "emergency"}.issubset(ids)
    emerg = core.profile_presets("emergency")
    assert any("121.5" in p.name for p in emerg)
    assert any("Marine" in p.name for p in emerg)
    sub = core.profile_presets("subghz")
    assert len(sub) >= 3
    with pytest.raises(ValueError):
        core.profile_presets("nonexistent")


def test_rf_burst_detector_detects_spike_and_floor_jump():
    det = core.RfBurstDetector(spike_threshold_db=16.0, floor_jump_db=8.0, min_history=3, cooldown_frames=1)
    quiet = np.full(64, -80.0, dtype=np.float32)
    for i in range(3):
        assert det.analyze(quiet, 433_920_000.0, 2_048_000.0, band="ISM 433.92", timestamp_utc=f"2026-12-30T00:00:0{i}Z") == []

    spike = quiet.copy()
    spike[32] = -52.0  # +28 dB spike
    events = det.analyze(spike, 433_920_000.0, 2_048_000.0, band="ISM 433.92", timestamp_utc="2026-12-30T00:00:05Z")
    assert len(events) == 1
    assert events[0].kind == "burst_spike"
    assert events[0].delta_db >= 25.0

    # Immediate next frame suppressed by cooldown_frames=1
    assert det.analyze(spike, 433_920_000.0, 2_048_000.0, band="ISM 433.92") == []

    # Noise floor jump (+12 dB wideband jammer/interference)
    loud = np.full(64, -68.0, dtype=np.float32)
    jump_events = det.analyze(loud, 433_920_000.0, 2_048_000.0, band="ISM 433.92", timestamp_utc="2026-12-30T00:00:08Z")
    assert any(e.kind == "floor_jump" for e in jump_events)
    summary = det.summary()
    assert summary["event_count"] >= 2
    assert summary["frames_analyzed"] == 6
    tl_events = det.to_timeline_events()
    assert len(tl_events) == summary["event_count"]
    assert all("timestamp_utc" in e and "delta_db" in e for e in tl_events)


def test_export_capture_kcase_roundtrip_and_tamper(tmp_path):
    import kaeru_casebook as cb

    payload = {
        "preset": "ism433",
        "band": "ISM 433.92",
        "center_hz": 433_920_000,
        "anomalies": {"event_count": 1},
    }
    csv_text = core.export_spectrum_csv([-80.0, -50.0, -82.0], 433_920_000.0, 2_048_000.0)
    out = tmp_path / "rf.kcase"
    core.export_capture_kcase(out, payload, "rf-passphrase", csv_text=csv_text, iterations=1000)
    assert (out.stat().st_mode & 0o777) == 0o600
    manifest, files = cb.unpack_casebook_bytes(out.read_bytes(), "rf-passphrase", iterations=1000)
    assert {it["kind"] for it in manifest["items"]} == {"sdr_capture"}
    assert "sdr/capture.json" in files
    assert "sdr/spectrum.csv" in files

    with pytest.raises(cb.CasebookError):
        cb.unpack_casebook_bytes(out.read_bytes(), "bad-pass", iterations=1000)

    tampered = bytearray(out.read_bytes())
    tampered[-1] ^= 0x55
    with pytest.raises(cb.CasebookError):
        cb.unpack_casebook_bytes(bytes(tampered), "rf-passphrase", iterations=1000)


def test_spectrum_replay_csv_json_and_safety(tmp_path):
    csv_data = "\n".join([
        "2026-12-30, 16:00:00, 433000000, 434000000, 250000, 100, -80.0, -79.0, -80.0, -81.0",
        "2026-12-30, 16:00:01, 433000000, 434000000, 250000, 100, -80.0, -50.0, -80.0, -81.0",
        "2026-12-30, 16:00:02, 433000000, 434000000, 250000, 100, -80.0, -52.0, -80.0, -81.0",
        "2026-12-30, 16:00:03, 433000000, 434000000, 250000, 100, -80.0, -79.0, -80.0, -81.0",
    ])
    f_csv = tmp_path / "sweep.csv"
    f_csv.write_text(csv_data, encoding="utf-8")
    summary = core.replay_spectrum_frames(core.load_replay_file(f_csv), occupancy_above_floor_db=10.0, spike_threshold_db=15.0)
    assert summary["frame_count"] == 4
    assert summary["bin_count"] == 4
    assert summary["busiest_bin_index"] == 1
    assert summary["max_peak_db"] == -50.0
    assert summary["max_occupancy_pct"] == 50.0
    assert summary["anomaly_count"] >= 1

    # JSON replay round-trip
    import json
    js = json.dumps({
        "frames": [
            {"timestamp_utc": "2026-12-30T16:00:00Z", "center_hz": 433920000, "sample_rate_hz": 2048000, "bins_db": [-82.0, -81.0, -82.0, -80.0]},
            {"timestamp_utc": "2026-12-30T16:00:01Z", "center_hz": 433920000, "sample_rate_hz": 2048000, "bins_db": [-82.0, -45.0, -82.0, -80.0]},
        ]
    })
    sum_js = core.replay_spectrum_frames(js, spike_threshold_db=15.0)
    assert sum_js["frame_count"] == 2
    assert sum_js["max_peak_db"] == -45.0
    assert sum_js["busiest_bin_index"] == 1

    # Symlink refusal & oversized cap
    sym = tmp_path / "sym.csv"
    sym.symlink_to(f_csv)
    with pytest.raises(OSError):
        core.load_replay_file(sym)
    with pytest.raises(ValueError):
        core.load_replay_file(f_csv, max_bytes=16)
    with pytest.raises(ValueError):
        core.parse_replay_frames("not valid replay data")
