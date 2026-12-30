# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Unit tests for sandboxed read-only offline local tools in kaeru_assistant_core.py."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import kaeru_assistant_core as core  # noqa: E402


class OfflineToolsTests(unittest.TestCase):
    def test_unknown_tool_rejected(self):
        with self.assertRaises(core.AssistantError):
            core.run_local_tool("shell_exec", {"cmd": "id"})

    def test_ryu_health(self):
        res = core.run_local_tool("ryu_health")
        self.assertTrue(res["read_only"])
        self.assertIn("Kernel:", res["summary"])

    def test_recon_diff(self):
        baseline = {
            "version": 1,
            "site": "lab",
            "wifi": [{"bssid": "AA:BB:CC:DD:EE:01", "ssid": "Lab", "security": "WPA2"}],
            "ble": [],
        }
        aps = [{"bssid": "AA:BB:CC:DD:EE:01", "ssid": "Lab", "channel": 6, "freq_mhz": 2437, "rssi_dbm": -50, "security": "OPEN"}]
        res = core.run_local_tool("recon_diff", {"baseline": baseline, "aps": aps, "ble": []})
        self.assertTrue(res["read_only"])
        self.assertEqual(len(res["diff"]["downgrades"]), 1)
        self.assertIn("Downgrades: 1", res["summary"])

    def test_net_explain(self):
        flows = [
            {"proto": "tcp", "local_ip": "10.0.0.2", "local_port": 50000, "remote_ip": "127.0.0.1", "remote_port": 9050, "process": "tor"},
            {"proto": "tcp", "local_ip": "10.0.0.2", "local_port": 50001, "remote_ip": "127.0.0.1", "remote_port": 8080, "process": "app"},
        ]
        res = core.run_local_tool("net_explain", {"flows": flows})
        self.assertTrue(res["read_only"])
        self.assertEqual(res["counts"]["TOR"], 1)
        self.assertEqual(res["counts"]["LOCAL"], 1)

    def test_voice_to_notes_redacts_and_stays_read_only(self):
        res = core.run_local_tool("voice_to_notes", {
            "title": "Briefing",
            "transcript": "token sk-1234567890abcdefghijklmnop on site",
        })
        self.assertTrue(res["read_only"])
        self.assertNotIn("sk-1234567890abcdefghijklmnop", res["summary"])
        self.assertIn("<token>", res["summary"])

    def test_ir_runbooks_cover_all_incidents(self):
        for key in ("evil_twin", "ble_tracker", "duress_recovery", "usb_rogue", "killswitch_trip"):
            res = core.run_local_tool("ir_runbook", {"incident": key})
            self.assertTrue(res["read_only"])
            self.assertEqual(res["incident"], key)
            self.assertIn("### Contain", res["summary"])
            self.assertIn("### Preserve", res["summary"])
            self.assertIn("### Recover", res["summary"])
        with self.assertRaises(core.AssistantError):
            core.run_local_tool("ir_runbook", {"incident": "nonexistent"})


if __name__ == "__main__":
    unittest.main()
