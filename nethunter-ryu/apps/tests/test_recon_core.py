# SPDX-License-Identifier: GPL-3.0-only
"""Offline unit tests for kaeru_recon_core.py."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_recon_core as core  # noqa: E402

IW_SAMPLE = """BSS aa:bb:cc:dd:ee:01(on wlan0)
	freq: 2437
	signal: -48.00 dBm
	capability: ESS Privacy (0x0411)
	SSID: HomeNet
	DS Parameter set: channel 6
	RSN:	 * Version: 1
		 * Authentication suites: PSK SAE
BSS aa:bb:cc:dd:ee:02(on wlan0)
	freq: 5180
	signal: -72.00 dBm
	capability: ESS (0x0401)
	SSID: 
	DS Parameter set: channel 36
"""

NMCLI_SAMPLE = """AA\\:BB\\:CC\\:DD\\:EE\\:01:HomeNet:6:2437 MHz:90:WPA2 WPA3
AA\\:BB\\:CC\\:DD\\:EE\\:03:CafeFree:11:2462 MHz:50:--
"""

IW_DEV_SAMPLE = """phy#0
	Interface wlan0
		ifindex 3
		type managed
		channel 6 (2437 MHz), width: 20 MHz
phy#1
	Interface wlan1mon
		ifindex 5
		type monitor
		channel 36 (5180 MHz), width: 20 MHz
"""

BT_SAMPLE = """Device 11:22:33:44:55:66 AirTag-Test
	RSSI: -64
Device 77:88:99:AA:BB:CC
	Alias: Headset-Pro
	RSSI: 0xffffffb0 (-80)
"""


class ReconCoreTests(unittest.TestCase):
    def test_parse_iw_scan_and_security(self):
        aps = core.parse_iw_scan(IW_SAMPLE)
        self.assertEqual(len(aps), 2)
        self.assertEqual(aps[0].ssid, "HomeNet")
        self.assertEqual(aps[0].channel, 6)
        self.assertEqual(aps[0].security, "WPA2/WPA3")
        self.assertFalse(aps[0].hidden)
        self.assertTrue(aps[1].hidden)
        self.assertEqual(aps[1].security, "OPEN")
        self.assertEqual(aps[1].channel, 36)

    def test_parse_nmcli_wifi(self):
        aps = core.parse_nmcli_wifi(NMCLI_SAMPLE)
        self.assertEqual(len(aps), 2)
        self.assertEqual(aps[0].bssid, "AA:BB:CC:DD:EE:01")
        self.assertEqual(aps[0].security, "WPA2/WPA3")
        self.assertEqual(aps[1].security, "OPEN")
        self.assertEqual(aps[1].rssi_dbm, -75)

    def test_monitor_interface_detection(self):
        all_ifaces = core.parse_iw_dev(IW_DEV_SAMPLE)
        self.assertEqual(len(all_ifaces), 2)
        mons = core.monitor_interfaces(IW_DEV_SAMPLE)
        self.assertEqual(len(mons), 1)
        self.assertEqual(mons[0].name, "wlan1mon")
        self.assertEqual(mons[0].channel, 36)

    def test_bluetoothctl_parse(self):
        devs = core.parse_bluetoothctl_devices(BT_SAMPLE)
        self.assertEqual(len(devs), 2)
        self.assertEqual(devs[0].name, "AirTag-Test")
        self.assertEqual(devs[0].rssi_dbm, -64)
        self.assertEqual(devs[1].name, "Headset-Pro")
        self.assertEqual(devs[1].rssi_dbm, -80)

    def test_channel_congestion_scoring(self):
        aps = core.parse_iw_scan(IW_SAMPLE)
        aps.append(core.WifiAp("AA:BB:CC:DD:EE:04", "Neighbor", 7, 2442, -55, "WPA2"))
        loads = core.score_channels(aps)
        ch6 = next(l for l in loads if l.channel == 6)
        ch36 = next(l for l in loads if l.channel == 36)
        self.assertGreater(ch6.score, ch36.score)
        self.assertTrue(0 <= ch6.score <= 100)

    def test_baseline_roundtrip_and_diff(self):
        base_aps = [
            core.WifiAp("AA:BB:CC:DD:EE:01", "CorpNet", 6, 2437, -50, "WPA3"),
            core.WifiAp("AA:BB:CC:DD:EE:02", "Guest", 11, 2462, -62, "WPA2"),
        ]
        base_ble = [core.BleDevice("11:22:33:44:55:66", "TrackerA", -60)]
        baseline = core.build_baseline("office", base_aps, base_ble)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "office.json"
            core.save_baseline(p, baseline)
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)
            loaded = core.load_baseline(p)
            self.assertEqual(loaded["version"], 1)
            self.assertEqual(loaded["site"], "office")

        live_aps = [
            core.WifiAp("AA:BB:CC:DD:EE:01", "CorpNet", 6, 2437, -52, "WPA2"),       # downgrade
            core.WifiAp("FF:EE:DD:CC:BB:AA", "CorpNet", 6, 2437, -45, "OPEN"),       # evil twin + downgrade
            core.WifiAp("DE:AD:BE:EF:00:01", "", 1, 2412, -70, "WPA2", hidden=True), # hidden new
        ]
        live_ble = [
            core.BleDevice("11:22:33:44:55:66", "TrackerA", -58),                   # known
            core.BleDevice("AA:00:00:00:00:11", "Passerby", -85),
        ]
        diff = core.diff_baseline(loaded, live_aps, live_ble)
        self.assertEqual(len(diff.rogue_aps), 1)
        self.assertIn("evil twin", diff.rogue_aps[0]["reason"])
        self.assertEqual(len(diff.downgrades), 2)
        self.assertEqual(len(diff.hidden_new), 1)
        self.assertEqual(len(diff.missing_aps), 1)
        self.assertEqual(len(diff.known_ble), 1)
        self.assertEqual(len(diff.new_ble), 1)

    def test_baseline_from_android(self):
        """As SiteBaseline.toJson writes it on the phone."""
        phone = {"version": 1, "site": "x", "wifi": [], "ble": [
            {"address": "11:22:33:44:55:66", "name": "Watch", "rssi": -60, "seenCount": 4}]}
        diff = core.diff_baseline(phone, [core.WifiAp("AA:BB:CC:DD:EE:01", "Any", 6, 2437, -50, "WPA2")],
                                  [core.BleDevice("11:22:33:44:55:66", "Watch"), core.BleDevice("22:22:33:44:55:66", "New")])
        self.assertEqual((len(diff.known_ble), len(diff.new_ble)), (1, 1))
        self.assertEqual(diff.rogue_aps, [])     # Wi-Fi was never recorded in this baseline
        self.assertEqual(set(phone["ble"][0]) - set(core.build_baseline("x", [], [core.BleDevice("AA", "b")])["ble"][0]), set())
        with self.assertRaises(ValueError):
            core.validate_baseline({"version": 1, "wifi": [1], "ble": []})

    def test_freq_to_channel(self):
        self.assertEqual(core.freq_to_channel(2412), 1)
        self.assertEqual(core.freq_to_channel(2437), 6)
        self.assertEqual(core.freq_to_channel(2484), 14)
        self.assertEqual(core.freq_to_channel(5180), 36)
        self.assertEqual(core.freq_to_channel(5955), 1)

    def test_scan_wifi_rejects_flag_interface(self):
        with self.assertRaises(ValueError):
            core.scan_wifi("--help")
        with self.assertRaises(ValueError):
            core.scan_wifi("wlan0;id")

    def test_anomaly_watcher_evil_twin_hidden_and_ble_tracker(self):
        base = core.build_baseline(
            "hq",
            [core.WifiAp("AA:BB:CC:DD:EE:01", "HQ-Corp", 6, 2437, -50, "WPA3")],
            [core.BleDevice("11:11:11:11:11:11", "KnownWatch", -65)],
        )
        watcher = core.AnomalyWatcher(base, min_windows=3, min_window_gap_sec=60.0)
        aps = [
            core.WifiAp("FF:00:00:00:00:01", "HQ-Corp", 6, 2437, -45, "OPEN"),   # evil twin + downgrade
            core.WifiAp("FF:00:00:00:00:02", "", 11, 2462, -70, "WPA2", hidden=True),
            core.WifiAp("FF:00:00:00:00:03", "Cafe", 1, 2412, -80, "WPA2"),
        ]
        # Window 1 & 2: below threshold
        r1 = watcher.observe(aps, [
            core.BleDevice("11:11:11:11:11:11", "KnownWatch", -60),
            core.BleDevice("99:88:77:66:55:44", "TagX", -70, fingerprint="fp-tagx"),
        ], timestamp=1000.0, location="north")
        self.assertEqual(len(r1.evil_twins), 1)
        self.assertEqual(len(r1.hidden_aps), 1)
        self.assertEqual(len(r1.rogue_aps), 1)
        self.assertEqual(r1.persistent_trackers, [])

        # Same window repeated must NOT count twice
        r1_dup = watcher.observe(aps, [
            core.BleDevice("99:88:77:66:55:44", "TagX", -68, fingerprint="fp-tagx"),
        ], timestamp=1010.0, location="north")
        self.assertEqual(r1_dup.persistent_trackers, [])

        # Window 2 with rotated MAC but same fingerprint
        r2 = watcher.observe(aps, [
            core.BleDevice("AA:88:77:66:55:44", "TagX", -62, fingerprint="fp-tagx"),
        ], timestamp=1100.0, location="central")
        self.assertEqual(r2.persistent_trackers, [])

        # Window 3 triggers persistent tracker alert
        r3 = watcher.observe(aps, [
            core.BleDevice("BB:88:77:66:55:44", "TagX", -58, fingerprint="fp-tagx"),
        ], timestamp=1200.0, location="south")
        self.assertEqual(len(r3.persistent_trackers), 1)
        t = r3.persistent_trackers[0]
        self.assertEqual(t["window_count"], 3)
        self.assertEqual(len(t["locations"]), 3)
        self.assertEqual(len(t["macs"]), 3)

    def test_anomaly_watcher_no_baseline_mixed_security_evil_twin(self):
        watcher = core.AnomalyWatcher(baseline=None, min_windows=2)
        aps = [
            core.WifiAp("01:02:03:04:05:06", "Airport", 36, 5180, -52, "WPA3"),
            core.WifiAp("0A:0B:0C:0D:0E:0F", "Airport", 6, 2437, -44, "OPEN"),
            core.WifiAp("0A:0B:0C:0D:0E:11", "", 1, 2412, -75, "WPA2", hidden=True),
        ]
        rep = watcher.observe(aps, [], timestamp=100.0)
        self.assertEqual(len(rep.evil_twins), 1)
        self.assertEqual(rep.evil_twins[0]["bssid"], "0A:0B:0C:0D:0E:0F")
        self.assertEqual(len(rep.hidden_aps), 1)

    def test_export_anomalies_kcase_roundtrip_and_tamper(self):
        import kaeru_casebook as cb

        watcher = core.AnomalyWatcher(site="field-alpha", min_windows=2)
        rep = watcher.observe(
            [core.WifiAp("AA:BB:CC:DD:EE:01", "", 1, 2412, -70, "OPEN", hidden=True)],
            [],
            timestamp=500.0,
        )
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "anomalies.kcase"
            core.export_anomalies_kcase(out, rep, "correct-horse", iterations=1000)
            self.assertEqual(out.stat().st_mode & 0o777, 0o600)
            manifest, files = cb.unpack_casebook_bytes(out.read_bytes(), "correct-horse", iterations=1000)
            self.assertEqual(manifest["items"][0]["kind"], "recon_baseline")
            self.assertIn("recon/anomalies.json", files)
            # Wrong passphrase fails closed
            with self.assertRaises(cb.CasebookError):
                cb.unpack_casebook_bytes(out.read_bytes(), "wrong-pass", iterations=1000)
            # Symlink destination refused
            link = Path(d) / "link.kcase"
            link.symlink_to(out)
            with self.assertRaises(cb.CasebookError):
                core.export_anomalies_kcase(link, rep, "correct-horse", iterations=1000)

    def test_incident_timeline_correlation_and_kcase(self):
        import kaeru_casebook as cb

        rep = core.AnomalyReport(
            generated_utc="2026-12-30T16:00:00Z",
            site="alpha",
            evil_twins=[{"ssid": "Corp", "bssid": "FF:00:00:00:00:01", "reason": "Evil twin"}],
            downgrades=[],
            hidden_aps=[],
            rogue_aps=[],
            persistent_trackers=[{"key": "fp:t1", "names": ["Tag1"], "last_seen": "2026-12-30T16:00:45Z", "reason": "3 windows"}],
            window_count=3,
        )
        rf_events = [
            {"timestamp_utc": "2026-12-30T16:01:10Z", "kind": "burst_spike", "band": "ISM 433.92", "delta_db": 24.0, "freq_hz": 433920000, "power_db": -40.0},
            {"timestamp_utc": "2026-12-30T16:10:00Z", "kind": "floor_jump", "band": "ISM 915", "delta_db": 12.0, "freq_hz": 915000000, "power_db": -60.0},
        ]
        tl = core.correlate_incidents(rep, rf_events, window_sec=120.0)
        self.assertEqual(tl.total_events, 4)
        self.assertEqual(len(tl.clusters), 2)
        self.assertEqual(tl.multi_class_hits, 1)
        self.assertEqual(tl.composite_level, "CRITICAL")
        self.assertEqual(tl.recommended_glyph, "EVIL_TWIN")
        self.assertEqual(tl.clusters[0].signal_classes, ["ble", "rf", "wifi"])
        self.assertEqual(tl.clusters[1].recommended_glyph, "RF_ANOMALY")

        blob = core.export_timeline_kcase_bytes(tl, "tl-pass", iterations=1000)
        manifest, files = cb.unpack_casebook_bytes(blob, "tl-pass", iterations=1000)
        self.assertEqual(manifest["items"][0]["kind"], "recon_baseline")
        self.assertIn("recon/timeline.json", files)

    def test_oui_vendor_laa_and_channel_risk(self):
        pine = core.classify_mac_oui("00:13:37:AA:BB:CC")
        self.assertEqual(pine["vendor"], "Hak5 / Pineapple")
        self.assertTrue(pine["rogue_risk"])
        self.assertFalse(pine["locally_administered"])

        laa = core.classify_mac_oui("02:11:22:33:44:55")
        self.assertTrue(laa["locally_administered"])
        self.assertEqual(laa["vendor"], "Locally Administered (Randomized)")

        nothing = core.classify_mac_oui("2C:BE:EB:01:02:03")
        self.assertEqual(nothing["vendor"], "Nothing")
        self.assertFalse(nothing["rogue_risk"])

        aps = [
            core.WifiAp("00:13:37:00:00:01", "Crowded1", 6, 2437, -45, "WPA2"),
            core.WifiAp("00:13:37:00:00:02", "Crowded2", 6, 2437, -48, "WPA2"),
            core.WifiAp("00:13:37:00:00:03", "Crowded3", 7, 2442, -50, "WPA2"),
            core.WifiAp("04:18:D6:00:00:01", "Clean5G", 36, 5180, -60, "WPA3"),
        ]
        risk = core.analyze_channel_risk(aps)
        self.assertEqual(risk["best_24ghz_channel"], 1)
        self.assertEqual(risk["best_5ghz_channel"], 40)
        self.assertIn(risk["risk_level"], ("MODERATE", "HIGH"))


if __name__ == "__main__":
    unittest.main()
