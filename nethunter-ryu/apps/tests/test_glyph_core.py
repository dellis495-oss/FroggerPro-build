# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Offline unit tests for kaeru-glyph core, presets, serialization, and safe emission."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

APPS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APPS / "lib"))
import kaeru_glyph_core as core  # noqa: E402


class KaeruGlyphCoreTests(unittest.TestCase):
    def test_mask_matches_aw20144_137_leds(self):
        self.assertEqual(sum(core.GRID_SIZE - 2 * t for t in core.ROW_TRIMS), 137)
        self.assertEqual(len(core.PHYSICAL_COORDS), 137)
        self.assertFalse(core.is_valid_cell(0, 0))
        self.assertFalse(core.is_valid_cell(0, 12))
        self.assertTrue(core.is_valid_cell(6, 6))
        self.assertTrue(core.is_valid_cell(0, 4))
        self.assertTrue(core.is_valid_cell(0, 8))
        full = [255] * core.GRID_CELLS
        phys = core.grid_to_physical(full)
        self.assertEqual(len(phys), 137)
        self.assertTrue(all(v == 255 for v in phys))
        roundtrip = core.physical_to_grid(phys)
        self.assertEqual(core.active_led_count(roundtrip), 137)
        self.assertEqual(roundtrip[0], 0)

    def test_transforms_and_stamps(self):
        for stamp in core.STAMPS:
            g = core.render_stamp(stamp, 220)
            self.assertGreater(core.active_led_count(g), 0, stamp)
        arrow = core.render_stamp("arrow", 255)
        r4 = arrow
        for _ in range(4):
            r4 = core.rotate_90_cw(r4)
        self.assertEqual(r4, arrow)
        self.assertEqual(core.flip_horizontal(core.flip_horizontal(arrow)), arrow)
        self.assertEqual(core.flip_vertical(core.flip_vertical(arrow)), arrow)
        self.assertNotEqual(core.flip_vertical(arrow), arrow)

    def test_posture_triggers_all_presets(self):
        for pid in ("dark", "hardened", "rf", "ids_alert", "voice_rec"):
            g0, r0 = core.render_posture_frame(pid, tick=0)
            self.assertEqual(len(g0), core.GRID_CELLS)
            self.assertGreater(core.active_led_count(g0), 0, pid)
            self.assertTrue(0 <= r0 <= 255)
        # dark breathes smoothly
        d0, _ = core.render_posture_frame("dark", tick=0)
        d6, _ = core.render_posture_frame("dark", tick=6)
        self.assertGreater(core.avg_brightness(d6), core.avg_brightness(d0))
        # rf is dimmer than hardened
        rf, _ = core.render_posture_frame("rf")
        hd, _ = core.render_posture_frame("hardened")
        self.assertLess(core.avg_brightness(rf), core.avg_brightness(hd))
        # ids_alert flashes Red LED on even half-cycles
        _, red_on = core.render_posture_frame("ids_alert", tick=0)
        _, red_off = core.render_posture_frame("ids_alert", tick=2)
        self.assertEqual(red_on, 255)
        self.assertEqual(red_off, 0)
        # voice_rec scales with VU level
        v_lo, _ = core.render_posture_frame("voice_rec", tick=0, vu_level=0.1)
        v_hi, _ = core.render_posture_frame("voice_rec", tick=0, vu_level=1.0)
        self.assertGreater(core.active_led_count(v_hi), core.active_led_count(v_lo))

    def test_ascii_and_json_roundtrip(self):
        f1 = core.render_stamp("ring", 255)
        f2 = core.render_stamp("crosshair", 160)
        ascii_doc = core.export_timeline_ascii([f1, f2], fps=8)
        self.assertIn("# KAERU_GLYPH FPS=8", ascii_doc)
        frames, fps = core.import_timeline_ascii(ascii_doc)
        self.assertEqual(fps, 8.0)
        self.assertEqual(len(frames), 2)
        self.assertEqual(core.active_led_count(frames[0]), core.active_led_count(f1))

        prof = core.GlyphProfile(name="Ops Beacon", fps=9, frames=[f1, f2])
        raw = core.export_profile_json(prof)
        data = json.loads(raw)
        self.assertEqual(data["version"], 1)
        self.assertEqual(data["grid_size"], 13)
        parsed = core.import_profile_json(raw)
        self.assertEqual(parsed.name, "Ops Beacon")
        self.assertEqual(parsed.fps, 9)
        self.assertEqual(parsed.frames, [f1, f2])
        with self.assertRaises(ValueError):
            core.import_profile_json('{"version": 2, "frames": []}')

    def test_safe_emitter_and_cli_validation(self):
        g = core.render_stamp("ring", 200)
        dry = core.emit_frame_sysfs(g, dry_run=True)
        self.assertFalse(dry["written"])
        self.assertGreater(dry["level"], 0)
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            (t / "operating_mode").write_text("0\n")
            (t / "all_white_brightness").write_text("0\n")
            (t / "chipid").write_text("0x34\n")
            state = t / "state"
            hw = core.probe_hardware(t, state)
            self.assertTrue(hw["present"])
            self.assertEqual(hw["chip"], "0x34")
            res = core.emit_frame_sysfs(g, sysfs_dir=t, state_file=state)
            self.assertTrue(res["written"])
            self.assertEqual((t / "operating_mode").read_text().strip(), "1")
            self.assertEqual(int((t / "all_white_brightness").read_text().strip()), res["level"])
            core.emit_frame_sysfs(core.empty_grid(), sysfs_dir=t, state_file=state)
            self.assertEqual((t / "operating_mode").read_text().strip(), "0")
            self.assertEqual((t / "all_white_brightness").read_text().strip(), "0")
        self.assertEqual(core.build_cli_command("on", 999), [core.DEFAULT_RYU_GLYPH, "on", "255"])
        self.assertEqual(core.build_cli_command("pulse", 4), [core.DEFAULT_RYU_GLYPH, "pulse", "4"])
        with self.assertRaises(ValueError):
            core.build_cli_command("rm -rf /")

    def test_svg_and_bin_hygiene(self):
        svg = (APPS / "icons/org.froggerpro.kaeruglyph.svg").read_text()
        self.assertIn("<svg", svg)
        self.assertNotIn("<filter", svg.lower())
        script = (APPS / "bin/kaeru-glyph").read_text()
        self.assertNotIn("-symbolic", script)


if __name__ == "__main__":
    unittest.main()
