# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Host tests for kaeru_sdr_core (DSP PSD, peaks, presets, IQ/CSV/rtl_tcp, waterfall, bookmarks)."""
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
