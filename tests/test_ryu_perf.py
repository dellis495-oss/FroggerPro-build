# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline unit tests for frogger-build/ryu-perf.py."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

FB = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ryu_perf", FB / "ryu-perf.py")
ryu_perf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ryu_perf)

SAMPLE_GFX = """
Total frames rendered: 3720
Janky frames: 671 (18.04%)
50th percentile: 9ms
90th percentile: 24ms
95th percentile: 40ms
99th percentile: 65ms
Number Missed Vsync: 120
Number Slow UI thread: 210
"""


class RyuPerfTest(unittest.TestCase):
    def test_parse_gfxinfo(self):
        m = ryu_perf.parse_gfxinfo(SAMPLE_GFX)
        self.assertEqual(m["total_frames"], 3720)
        self.assertEqual(m["janky_frames"], 671)
        self.assertAlmostEqual(m["janky_pct"], 18.04)
        self.assertEqual(m["p95_ms"], 40)
        self.assertEqual(m["p99_ms"], 65)
        self.assertEqual(m["missed_vsync"], 120)
        self.assertEqual(m["slow_ui_thread"], 210)

    def test_empty_or_missing_sample(self):
        base = {"launcher": {"total_frames": 500}}
        for current in ({}, {"launcher": {"total_frames": 0}}, {"other": {"total_frames": 4}}):
            with self.assertRaises(ValueError):
                ryu_perf.compare_baselines(current, base)

    def test_compare_baselines_detects_regressions(self):
        base = {"com.android.systemui": {"janky_pct": 10.0, "p95_ms": 20, "p99_ms": 30}}
        ok = {"com.android.systemui": {"janky_pct": 11.5, "p95_ms": 24, "p99_ms": 38}}
        bad = {"com.android.systemui": {"janky_pct": 15.0, "p95_ms": 32, "p99_ms": 48}}
        self.assertEqual(ryu_perf.compare_baselines(ok, base), [])
        regs = ryu_perf.compare_baselines(bad, base)
        self.assertEqual({r["metric"] for r in regs}, {"janky_pct", "p95_ms", "p99_ms"})

    def test_offline_cli_save_and_fail_on_regression(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "com.android.systemui.txt").write_text(SAMPLE_GFX)
            base_json = d / "base.json"
            save = subprocess.run(
                [sys.executable, str(FB / "ryu-perf.py"), "--offline-parse", str(d), "--save-baseline", str(base_json), "--json"],
                capture_output=True, text=True, check=True,
            )
            data = json.loads(save.stdout)
            self.assertEqual(data["packages"]["com.android.systemui"]["p95_ms"], 40)
            self.assertTrue(base_json.is_file())

            # Introduce regression
            (d / "com.android.systemui.txt").write_text(SAMPLE_GFX.replace("18.04%", "25.00%").replace("40ms", "55ms"))
            reg = subprocess.run(
                [sys.executable, str(FB / "ryu-perf.py"), "--offline-parse", str(d), "--baseline", str(base_json), "--fail-on-regression"],
                capture_output=True, text=True,
            )
            self.assertEqual(reg.returncode, 1)
            self.assertIn("REGRESSIONS:", reg.stdout)

    def test_compare_and_report_md(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            base = d / "base.json"
            ok_cur = d / "ok.json"
            bad_cur = d / "bad.json"
            md_out = d / "report.md"
            base.write_text(json.dumps({"packages": {"com.android.systemui": {"total_frames": 1000, "janky_frames": 50, "janky_pct": 5.0, "p50_ms": 8, "p95_ms": 18, "p99_ms": 28}}}))
            ok_cur.write_text(json.dumps({"packages": {"com.android.systemui": {"total_frames": 1000, "janky_frames": 55, "janky_pct": 5.5, "p50_ms": 8, "p95_ms": 19, "p99_ms": 30}}}))
            bad_cur.write_text(json.dumps({"packages": {"com.android.systemui": {"total_frames": 1000, "janky_frames": 120, "janky_pct": 12.0, "p50_ms": 12, "p95_ms": 30, "p99_ms": 50}}}))

            r_ok = subprocess.run(
                [sys.executable, str(FB / "ryu-perf.py"), "--compare", str(base), str(ok_cur), "--report-md"],
                capture_output=True, text=True, check=True,
            )
            self.assertIn("# Ryu Performance Report", r_ok.stdout)
            self.assertIn("**Verdict:** PASS", r_ok.stdout)

            r_bad = subprocess.run(
                [sys.executable, str(FB / "ryu-perf.py"), "--compare", str(base), str(bad_cur), "--report-md", str(md_out)],
                capture_output=True, text=True,
            )
            self.assertEqual(r_bad.returncode, 1)
            md_text = md_out.read_text()
            self.assertIn("## Regressions", md_text)
            self.assertIn("janky_pct", md_text)
            self.assertIn("p95_ms", md_text)
            self.assertIn("p99_ms", md_text)

    def test_compare_without_measurements_is_not_a_pass(self):
        good = {"total_frames": 1000, "janky_frames": 50, "janky_pct": 5.0, "p50_ms": 8, "p95_ms": 18, "p99_ms": 28}
        empty = {"total_frames": 0, "janky_frames": 0, "janky_pct": 0.0, "p50_ms": None, "p95_ms": None, "p99_ms": None}
        with tempfile.TemporaryDirectory() as tmp:
            base, cur = Path(tmp) / "base.json", Path(tmp) / "cur.json"
            base.write_text(json.dumps({"packages": {"com.android.systemui": good}}))
            for packages in ({"com.android.systemui": empty}, {}, {"other.app": good}):
                cur.write_text(json.dumps({"packages": packages}))
                for extra in ([], ["--report-md"], ["--json"]):
                    r = subprocess.run([sys.executable, str(FB / "ryu-perf.py"), "--compare", str(base), str(cur), *extra],
                                       capture_output=True, text=True)
                    self.assertNotEqual(r.returncode, 0, r.stdout + r.stderr)
                    self.assertNotIn("PASS", r.stdout)
                    self.assertNotIn("Traceback", r.stderr)
            base.write_text("{}")
            r = subprocess.run([sys.executable, str(FB / "ryu-perf.py"), "--compare", str(base), str(cur)],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
