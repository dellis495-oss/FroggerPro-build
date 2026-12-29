# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Pure-Python core for Nothing Phone (4a) Pro (AW20144) Glyph Matrix Studio.

13x13 circular grid (137 physical LEDs) matching Android KaeruGlyph's
GlyphHalClient.kt / GlyphMatrixTools.kt formats, posture triggers, JSON &
ASCII import/export, and safe sysfs / ryu-glyph emission. 100% offline.
"""
from dataclasses import dataclass, field
import json
import math
from pathlib import Path
import re
import subprocess
from typing import Iterable

GRID_SIZE = 13
GRID_CELLS = GRID_SIZE * GRID_SIZE  # 169
PHYSICAL_LEDS = 137
# Exact circular trim mask matching Android GlyphHalClient.ROW_TRIMS (sum = 137 LEDs).
ROW_TRIMS = (4, 2, 1, 1, 0, 0, 0, 0, 0, 1, 1, 2, 4)

DEFAULT_MATRIX_SYSFS = Path("/sys/class/leds/matrix-leds")
DEFAULT_STATE_FILE = Path("/run/ryu-glyph-level")
DEFAULT_RYU_GLYPH = "/usr/bin/ryu-glyph"
ALLOWED_CLI_CMDS = frozenset({"status", "on", "off", "torch", "pulse", "breathe", "alert", "flash", "haptic"})


def is_valid_cell(row: int, col: int) -> bool:
    if not (0 <= row < GRID_SIZE and 0 <= col < GRID_SIZE):
        return False
    trim = ROW_TRIMS[row]
    return trim <= col < (GRID_SIZE - trim)


PHYSICAL_COORDS = tuple(
    (r, c)
    for r in range(GRID_SIZE)
    for c in range(ROW_TRIMS[r], GRID_SIZE - ROW_TRIMS[r])
)
assert len(PHYSICAL_COORDS) == PHYSICAL_LEDS

POSTURE_INFO = {
    "dark": {
        "label": "Dark (Tor)",
        "subtitle": "Soft emerald breathing pulse",
        "accent": "emerald",
        "default_brightness": 140,
        "red_led": False,
        "period_ticks": 24,
    },
    "hardened": {
        "label": "Hardened",
        "subtitle": "Steady corner lock reticle",
        "accent": "cyan",
        "default_brightness": 160,
        "red_led": False,
        "period_ticks": 1,
    },
    "rf": {
        "label": "RF Silence",
        "subtitle": "Ultra-dim silent status dot",
        "accent": "muted",
        "default_brightness": 38,
        "red_led": False,
        "period_ticks": 1,
    },
    "ids_alert": {
        "label": "IDS / Rogue AP",
        "subtitle": "High-contrast crimson alert flash",
        "accent": "crimson",
        "default_brightness": 255,
        "red_led": True,
        "period_ticks": 8,
    },
    "voice_rec": {
        "label": "Voice Rec VU",
        "subtitle": "Live symmetrical audio level meter",
        "accent": "amber",
        "default_brightness": 210,
        "red_led": False,
        "period_ticks": 12,
    },
}

POSTURE_IDS = tuple(POSTURE_INFO.keys())
STAMPS = ("ring", "crosshair", "heart", "skull", "arrow", "checker")

_HEART_ASCII = (
    ".............",
    ".............",
    "...##...##...",
    "..####.####..",
    ".###########.",
    ".###########.",
    "..#########..",
    "...#######...",
    "....#####....",
    ".....###.....",
    "......#......",
    ".............",
    ".............",
)

_SKULL_ASCII = (
    ".............",
    "....#####....",
    "...#######...",
    "..#########..",
    "..##..#..##..",
    "..##..#..##..",
    "..#########..",
    "...###.###...",
    "...#######...",
    "....#.#.#....",
    "....#.#.#....",
    ".............",
    ".............",
)

_ARROW_ASCII = (
    "......#......",
    ".....###.....",
    "....#####....",
    "...#######...",
    "..##.###.##..",
    ".#...###...#.",
    ".....###.....",
    ".....###.....",
    ".....###.....",
    ".....###.....",
    ".....###.....",
    ".............",
    ".............",
)


def clamp_byte(value: int | float) -> int:
    try:
        iv = int(round(value))
    except (TypeError, ValueError):
        iv = 0
    return max(0, min(255, iv))


def empty_grid() -> list[int]:
    return [0] * GRID_CELLS


def normalize_grid(grid: Iterable[int]) -> list[int]:
    raw = list(grid)
    out = empty_grid()
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            idx = r * GRID_SIZE + c
            if is_valid_cell(r, c) and idx < len(raw):
                out[idx] = clamp_byte(raw[idx])
    return out


def grid_to_physical(grid: Iterable[int]) -> list[int]:
    g = normalize_grid(grid)
    return [g[r * GRID_SIZE + c] for r, c in PHYSICAL_COORDS]


def physical_to_grid(pixels: Iterable[int]) -> list[int]:
    vals = list(pixels)
    out = empty_grid()
    for i, (r, c) in enumerate(PHYSICAL_COORDS):
        if i < len(vals):
            out[r * GRID_SIZE + c] = clamp_byte(vals[i])
    return out


def avg_brightness(grid: Iterable[int]) -> int:
    phys = grid_to_physical(grid)
    return clamp_byte(sum(phys) / len(phys)) if phys else 0


def active_led_count(grid: Iterable[int], threshold: int = 1) -> int:
    return sum(1 for v in grid_to_physical(grid) if v >= threshold)


# -------------------------------------------------------------------------
# Transforms & Stamps (D4-symmetric on 13x13 circular mask)
# -------------------------------------------------------------------------

def rotate_90_cw(grid: Iterable[int]) -> list[int]:
    src = normalize_grid(grid)
    out = empty_grid()
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            nr, nc = c, GRID_SIZE - 1 - r
            if is_valid_cell(r, c) and is_valid_cell(nr, nc):
                out[nr * GRID_SIZE + nc] = src[r * GRID_SIZE + c]
    return out


def flip_horizontal(grid: Iterable[int]) -> list[int]:
    src = normalize_grid(grid)
    out = empty_grid()
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            nc = GRID_SIZE - 1 - c
            if is_valid_cell(r, c) and is_valid_cell(r, nc):
                out[r * GRID_SIZE + nc] = src[r * GRID_SIZE + c]
    return out


def flip_vertical(grid: Iterable[int]) -> list[int]:
    src = normalize_grid(grid)
    out = empty_grid()
    for r in range(GRID_SIZE):
        nr = GRID_SIZE - 1 - r
        for c in range(GRID_SIZE):
            if is_valid_cell(r, c) and is_valid_cell(nr, c):
                out[nr * GRID_SIZE + c] = src[r * GRID_SIZE + c]
    return out


def invert_grid(grid: Iterable[int]) -> list[int]:
    src = normalize_grid(grid)
    out = empty_grid()
    for r in range(GRID_SIZE):
        for c in range(GRID_SIZE):
            if is_valid_cell(r, c):
                idx = r * GRID_SIZE + c
                out[idx] = 255 - src[idx]
    return out


def render_stamp(stamp: str, level: int = 255) -> list[int]:
    lvl = max(1, clamp_byte(level))
    g = empty_grid()
    key = stamp.strip().lower()
    if key == "ring":
        for r in range(GRID_SIZE):
            for c in range(GRID_SIZE):
                if is_valid_cell(r, c) and 4.6 <= math.hypot(c - 6.0, r - 6.0) <= 6.3:
                    g[r * GRID_SIZE + c] = lvl
    elif key == "crosshair":
        for i in range(GRID_SIZE):
            if is_valid_cell(6, i):
                g[6 * GRID_SIZE + i] = lvl
            if is_valid_cell(i, 6):
                g[i * GRID_SIZE + 6] = lvl
        for r in range(GRID_SIZE):
            for c in range(GRID_SIZE):
                if is_valid_cell(r, c) and 2.6 <= math.hypot(c - 6.0, r - 6.0) <= 3.4:
                    g[r * GRID_SIZE + c] = max(1, int(round(lvl * 0.6)))
    elif key == "heart":
        return _from_ascii_lines(_HEART_ASCII, lvl)
    elif key == "skull":
        return _from_ascii_lines(_SKULL_ASCII, lvl)
    elif key == "arrow":
        return _from_ascii_lines(_ARROW_ASCII, lvl)
    elif key == "checker":
        for r in range(GRID_SIZE):
            for c in range(GRID_SIZE):
                if is_valid_cell(r, c) and (r + c) % 2 == 0:
                    g[r * GRID_SIZE + c] = lvl
    else:
        raise ValueError(f"Unknown stamp: {stamp}")
    return g


def _from_ascii_lines(lines: Iterable[str], level: int = 255) -> list[int]:
    g = empty_grid()
    for r, row in enumerate(list(lines)[:GRID_SIZE]):
        for c, ch in enumerate(row[:GRID_SIZE]):
            if not is_valid_cell(r, c):
                continue
            if ch in "#@Xx*":
                g[r * GRID_SIZE + c] = level
            elif ch in "oO+":
                g[r * GRID_SIZE + c] = int(round(level * (150 / 255)))
            elif ch in ":-~":
                g[r * GRID_SIZE + c] = int(round(level * (70 / 255)))
    return g


# -------------------------------------------------------------------------
# Posture Trigger Frame Generators (compatible with Android KaeruGlyph)
# -------------------------------------------------------------------------

def render_posture_frame(
    posture: str,
    tick: int = 0,
    brightness: int | None = None,
    vu_level: float = 0.65,
) -> tuple[list[int], int]:
    """Return (grid_169, red_led_0_255) for the requested security posture."""
    key = posture.strip().lower()
    if key not in POSTURE_INFO:
        raise ValueError(f"Unknown posture trigger: {posture}")
    info = POSTURE_INFO[key]
    scale = clamp_byte(info["default_brightness"] if brightness is None else brightness) / 255.0
    g = empty_grid()
    red = 0

    if key == "dark":
        # Smooth breathing emerald pulse: outer ring + inner beacon.
        phase = 0.5 + 0.5 * math.sin((tick % 24) * (2.0 * math.pi / 24.0))
        outer = clamp_byte((70 + 185 * phase) * scale)
        inner = clamp_byte((35 + 140 * phase) * scale)
        for r in range(GRID_SIZE):
            for c in range(GRID_SIZE):
                if not is_valid_cell(r, c):
                    continue
                d = math.hypot(c - 6.0, r - 6.0)
                if 4.7 <= d <= 6.3:
                    g[r * GRID_SIZE + c] = outer
                elif d <= 1.6:
                    g[r * GRID_SIZE + c] = inner

    elif key == "hardened":
        # Steady corner lock reticle + centered shield diamond.
        corners = (
            (1, 3), (1, 4), (2, 2), (3, 1), (4, 1),
            (1, 9), (1, 8), (2, 10), (3, 11), (4, 11),
            (11, 3), (11, 4), (10, 2), (9, 1), (8, 1),
            (11, 9), (11, 8), (10, 10), (9, 11), (8, 11),
        )
        lock_lvl = clamp_byte(235 * scale)
        for r, c in corners:
            if is_valid_cell(r, c):
                g[r * GRID_SIZE + c] = lock_lvl
        for r in range(4, 9):
            for c in range(4, 9):
                dist = abs(r - 6) + abs(c - 6)
                if dist == 2:
                    g[r * GRID_SIZE + c] = clamp_byte(175 * scale)
                elif dist == 0:
                    g[r * GRID_SIZE + c] = clamp_byte(255 * scale)

    elif key == "rf":
        # Silent minimal dim beacon (single subtle center cross).
        dim = max(8, clamp_byte(180 * scale)) if scale > 0 else 0
        sub = max(4, dim // 2) if dim else 0
        for r, c in ((6, 6),):
            g[r * GRID_SIZE + c] = dim
        for r, c in ((5, 6), (7, 6), (6, 5), (6, 7)):
            g[r * GRID_SIZE + c] = sub

    elif key == "ids_alert":
        # High-contrast alternating crimson flash (X + ring strobe + Red LED).
        on = (tick // 2) % 2 == 0
        lvl = clamp_byte(255 * scale) if on else clamp_byte(45 * scale)
        for r in range(GRID_SIZE):
            for c in range(GRID_SIZE):
                if not is_valid_cell(r, c):
                    continue
                d = math.hypot(c - 6.0, r - 6.0)
                if 4.9 <= d <= 6.3 or abs(r - c) <= 0 or abs(r + c - 12) <= 0:
                    if 4.9 <= d <= 6.3 or (2 <= r <= 10 and 2 <= c <= 10):
                        g[r * GRID_SIZE + c] = lvl
        red = clamp_byte(255 * scale) if on else 0

    elif key == "voice_rec":
        # Symmetrical 7-bar audio VU meter around center column 6.
        lv = max(0.05, min(1.0, float(vu_level)))
        wobble = 0.85 + 0.15 * math.sin(tick * 0.9)
        amp = max(0.08, min(1.0, lv * wobble))
        weights = (0.42, 0.72, 0.92, 1.0, 0.92, 0.72, 0.42)
        for i, w in enumerate(weights):
            col = 3 + i
            half_h = max(1, int(round(amp * w * 5.0)))
            for dr in range(-half_h, half_h + 1):
                r = 6 + dr
                if is_valid_cell(r, col):
                    fade = 1.0 - (abs(dr) / 6.0) * 0.35
                    g[r * GRID_SIZE + col] = clamp_byte(255 * scale * fade)

    return g, red


# -------------------------------------------------------------------------
# ASCII & JSON Import/Export (Android KaeruGlyph compatible)
# -------------------------------------------------------------------------

def export_frame_ascii(grid: Iterable[int]) -> str:
    g = normalize_grid(grid)
    lines = []
    for r in range(GRID_SIZE):
        row = []
        for c in range(GRID_SIZE):
            if not is_valid_cell(r, c):
                row.append(".")
            else:
                v = g[r * GRID_SIZE + c]
                row.append("#" if v >= 200 else "o" if v >= 110 else ":" if v >= 35 else ".")
        lines.append("".join(row))
    return "\n".join(lines)


def import_frame_ascii(text: str) -> list[int]:
    lines = [
        line.rstrip()
        for line in text.splitlines()
        if line.strip()
        and not line.strip().startswith("---")
        and not line.strip().startswith("//")
        and not line.strip().upper().startswith("# KAERU")
    ]
    return _from_ascii_lines(lines, 255)


def export_timeline_ascii(frames: Iterable[Iterable[int]], fps: float = 6.0) -> str:
    frame_list = [normalize_grid(f) for f in frames]
    if not frame_list:
        return export_frame_ascii(empty_grid())
    if len(frame_list) == 1:
        return export_frame_ascii(frame_list[0])
    clamped_fps = max(2, min(12, int(round(fps))))
    header = f"# KAERU_GLYPH FPS={clamped_fps}\n"
    return header + "\n---\n".join(export_frame_ascii(f) for f in frame_list)


def import_timeline_ascii(text: str) -> tuple[list[list[int]], float | None]:
    parsed_fps = None
    cleaned = []
    for raw in text.splitlines():
        trimmed = raw.strip()
        if trimmed.upper().startswith("# KAERU_GLYPH"):
            m = re.search(r"FPS\s*=\s*(\d+(?:\.\d+)?)", trimmed, flags=re.IGNORECASE)
            if m:
                parsed_fps = max(2.0, min(12.0, float(m.group(1))))
        else:
            cleaned.append(raw)
    chunks = [
        c.strip()
        for c in re.split(r"(?m)^\s*---.*$", "\n".join(cleaned))
        if c.strip()
    ][:8]
    frames = [import_frame_ascii(c) for c in chunks] if chunks else [empty_grid()]
    return frames, parsed_fps


@dataclass
class GlyphProfile:
    name: str = "Custom Pattern"
    fps: int = 6
    frames: list[list[int]] = field(default_factory=lambda: [render_stamp("ring", 220)])
    triggers: dict[str, dict] = field(default_factory=lambda: default_triggers())
    version: int = 1


def default_triggers() -> dict[str, dict]:
    return {
        pid: {
            "enabled": True,
            "brightness": int(info["default_brightness"]),
            "red_led": bool(info["red_led"]),
        }
        for pid, info in POSTURE_INFO.items()
    }


def export_profile_json(profile: GlyphProfile) -> str:
    payload = {
        "version": 1,
        "device": "FroggerPro-AW20144",
        "grid_size": GRID_SIZE,
        "physical_leds": PHYSICAL_LEDS,
        "name": str(profile.name).strip() or "Custom Pattern",
        "fps": max(2, min(12, int(profile.fps))),
        "frames": [normalize_grid(f) for f in (profile.frames or [empty_grid()])[:8]],
        "triggers": {
            pid: {
                "enabled": bool(profile.triggers.get(pid, {}).get("enabled", True)),
                "brightness": clamp_byte(
                    profile.triggers.get(pid, {}).get("brightness", POSTURE_INFO[pid]["default_brightness"])
                ),
                "red_led": bool(
                    profile.triggers.get(pid, {}).get("red_led", POSTURE_INFO[pid]["red_led"])
                ),
            }
            for pid in POSTURE_IDS
        },
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def import_profile_json(raw: str) -> GlyphProfile:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Glyph profile must be a JSON object")
    if data.get("version", 1) != 1:
        raise ValueError(f"Unsupported Glyph profile version: {data.get('version')}")
    if data.get("grid_size", GRID_SIZE) != GRID_SIZE:
        raise ValueError(f"Expected grid_size={GRID_SIZE}")
    raw_frames = data.get("frames")
    if not isinstance(raw_frames, list) or not raw_frames:
        raise ValueError("Profile must include at least one frame")
    frames = []
    for item in raw_frames[:8]:
        if not isinstance(item, list) or len(item) != GRID_CELLS:
            raise ValueError(f"Each frame must be a list of {GRID_CELLS} brightness values")
        frames.append(normalize_grid(item))
    triggers = default_triggers()
    raw_triggers = data.get("triggers")
    if isinstance(raw_triggers, dict):
        for pid in POSTURE_IDS:
            entry = raw_triggers.get(pid)
            if isinstance(entry, dict):
                triggers[pid] = {
                    "enabled": bool(entry.get("enabled", triggers[pid]["enabled"])),
                    "brightness": clamp_byte(entry.get("brightness", triggers[pid]["brightness"])),
                    "red_led": bool(entry.get("red_led", triggers[pid]["red_led"])),
                }
    return GlyphProfile(
        name=str(data.get("name", "Imported Pattern")).strip() or "Imported Pattern",
        fps=max(2, min(12, int(data.get("fps", 6)))),
        frames=frames,
        triggers=triggers,
        version=1,
    )


# -------------------------------------------------------------------------
# Safe Hardware / Daemon Emitter
# -------------------------------------------------------------------------

def probe_hardware(
    sysfs_dir: Path = DEFAULT_MATRIX_SYSFS,
    state_file: Path = DEFAULT_STATE_FILE,
) -> dict:
    present = Path(sysfs_dir).is_dir()
    chip = "absent"
    mode = 0
    level = 0
    if present:
        try:
            chip = (Path(sysfs_dir) / "chipid").read_text().strip() or "aw20144"
        except OSError:
            chip = "aw20144"
        try:
            mode = int((Path(sysfs_dir) / "operating_mode").read_text().strip() or 0)
        except (OSError, ValueError):
            mode = 0
    try:
        level = clamp_byte(int(Path(state_file).read_text().strip() or 0))
    except (OSError, ValueError):
        level = 0
    return {
        "present": present,
        "chip": chip,
        "mode": mode,
        "level": level,
        "sysfs": str(sysfs_dir),
    }


def emit_frame_sysfs(
    grid: Iterable[int],
    sysfs_dir: Path = DEFAULT_MATRIX_SYSFS,
    state_file: Path | None = DEFAULT_STATE_FILE,
    dry_run: bool = False,
) -> dict:
    """Safely emit a frame's effective brightness to AW20144 sysfs (no shell)."""
    phys = grid_to_physical(grid)
    level = avg_brightness(phys)
    active = sum(1 for v in phys if v > 0)
    result = {
        "level": level,
        "active_leds": active,
        "dry_run": dry_run,
        "written": False,
    }
    if dry_run:
        return result
    base = Path(sysfs_dir)
    if not base.is_dir():
        raise FileNotFoundError(f"Glyph matrix sysfs missing: {base}")
    op_file = base / "operating_mode"
    br_file = base / "all_white_brightness"
    if level > 0:
        op_file.write_text("1\n")
        br_file.write_text(f"{level}\n")
    else:
        br_file.write_text("0\n")
        op_file.write_text("0\n")
    if state_file is not None:
        try:
            Path(state_file).write_text(f"{level}\n")
        except OSError:
            pass
    result["written"] = True
    return result


def build_cli_command(action: str, value: int | None = None, binary: str = DEFAULT_RYU_GLYPH) -> list[str]:
    """Validate and construct an arg-list command for /usr/bin/ryu-glyph."""
    cmd = action.strip().lower()
    if cmd not in ALLOWED_CLI_CMDS:
        raise ValueError(f"Unsupported ryu-glyph action: {action}")
    argv = [binary, cmd]
    if cmd == "on" and value is not None:
        argv.append(str(clamp_byte(value)))
    elif cmd == "pulse" and value is not None:
        argv.append(str(max(1, min(10, int(value)))))
    return argv


def run_cli_action(
    action: str,
    value: int | None = None,
    binary: str = DEFAULT_RYU_GLYPH,
    runner=subprocess.run,
) -> tuple[bool, str]:
    argv = build_cli_command(action, value=value, binary=binary)
    try:
        proc = runner(argv, capture_output=True, text=True, timeout=6, check=False)
    except OSError as exc:
        return False, str(exc)
    out = (proc.stdout or proc.stderr or "").strip()
    return proc.returncode == 0, out or ("OK" if proc.returncode == 0 else f"exit {proc.returncode}")
