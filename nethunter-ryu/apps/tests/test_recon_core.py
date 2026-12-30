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


if __name__ == "__main__":
    unittest.main()
