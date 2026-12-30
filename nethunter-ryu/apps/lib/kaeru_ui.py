# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Look and small helpers shared by the Kaeru apps on Linux (Hybrid Ronin + Tactical Depth)."""
import math
from pathlib import Path
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk  # noqa: E402
from kaeru_icons import ICONS  # noqa: E402

# Shared Obsidian Canvas + Emerald Core tokens.
PALETTE = {
    "void": "#050507",
    "bg": "#08080B",
    "deep": "#0D0D11",
    "card": "#14141A",
    "sheen_top": "#191922",
    "sheen_bot": "#121218",
    "elevated": "#1C1C24",
    "highest": "#252630",
    "border": "#2A2B36",
    "specular": "rgba(255,255,255,0.08)",
    "text": "#F0F3F1",
    "secondary": "#A0A9A6",
    "muted": "#6E7774",
    "emerald": "#16B870",
    "on_primary": "#040E09",
    "container": "#0F3524",
    "glow": "#2CE896",
    "amber": "#F59E0B",
    "crimson": "#F0524F",
    "error_text": "#FF7A70",
}

OS_ACCENTS = {
    "arch": {
        "os": "arch",
        "label": "Ryu Arch",
        "hex": "#2EE8B4",
        "soft": "rgba(46,232,180,0.14)",
        "border": "rgba(46,232,180,0.40)",
        "container": "#0C352B",
        "glow": "rgba(46,232,180,0.28)",
    },
    "kali": {
        "os": "kali",
        "label": "NetHunter",
        "hex": "#F0524F",
        "soft": "rgba(240,82,79,0.14)",
        "border": "rgba(240,82,79,0.40)",
        "container": "#361517",
        "glow": "rgba(240,82,79,0.28)",
    },
    "default": {
        "os": "default",
        "label": "Ryu Linux",
        "hex": "#16B870",
        "soft": "rgba(22,184,112,0.14)",
        "border": "rgba(22,184,112,0.40)",
        "container": "#0F3524",
        "glow": "rgba(44,232,150,0.26)",
    },
}

BACKDROP_CANDIDATES = (
    Path("/usr/share/backgrounds/ryukaeru/ryu-home.png"),
    Path("/usr/share/backgrounds/ryukaeru/mobile.jpg"),
    Path("/usr/share/backgrounds/ryukaeru/ryu-lock.png"),
)

# The colour of each icon's tile. Anything else is grey.
TINTS = {tint: names.split() for tint, names in {
    "green": "folder folder-open folder-plus house check shield-check save message-circle smartphone cpu",
    "blue": "image download folder-down file-text file-plus cloud copy scan-search search",
    "violet": "film music sparkles wand-sparkles files code list-checks eye",
    "amber": "archive package pencil triangle-alert chart-pie terminal",
    "teal": "lock lock-open folder-lock shield activity eraser settings-2 hard-drive usb",
    "pink": "map-pin bug scissors paperclip circle-user",
    "red": "trash-2 x"}.items()}


def detect_os_accent(os_release_path="/etc/os-release"):
    """Detect per-OS secondary accent from /etc/os-release."""
    try:
        text = Path(os_release_path).read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return dict(OS_ACCENTS["default"])
    fields = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            fields[k.strip()] = v.strip().strip('"')
    ident = fields.get("id", "")
    variant = fields.get("variant_id", "")
    pretty = fields.get("pretty_name", "")
    if ident in ("kali",) or "nethunter" in variant or "nethunter" in pretty:
        return dict(OS_ACCENTS["kali"])
    if ident in ("arch", "archarm") or "ryu arch" in pretty or "arch" in fields.get("id_like", ""):
        return dict(OS_ACCENTS["arch"])
    return dict(OS_ACCENTS["default"])


def hero_backdrop_path(candidates=BACKDROP_CANDIDATES):
    """Return an existing Ronin/Kaeru banner backdrop path if installed."""
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def build_css(accent=None, backdrop=None):
    acc = accent or detect_os_accent()
    bg_art = backdrop if backdrop is not None else hero_backdrop_path()
    hero_art_rule = ""
    if bg_art:
        uri = bg_art.resolve().as_uri()
        hero_art_rule = (
            f".kaeru-hero-art {{ "
            f"background-image: linear-gradient(155deg, rgba(15,53,36,0.88) 0%, rgba(13,13,17,0.90) 52%, rgba(8,8,11,0.96) 100%), "
            f"url('{uri}'); background-size: cover; background-position: center 22%; }}"
        )
    return f"""
@define-color window_bg_color #08080B;
@define-color window_fg_color #F0F3F1;
@define-color view_bg_color #0D0D11;
@define-color view_fg_color #F0F3F1;
@define-color headerbar_bg_color #0D0D11;
@define-color headerbar_fg_color #F0F3F1;
@define-color headerbar_backdrop_color #08080B;
@define-color card_bg_color #14141A;
@define-color card_fg_color #F0F3F1;
@define-color dialog_bg_color #0D0D11;
@define-color dialog_fg_color #F0F3F1;
@define-color popover_bg_color #1C1C24;
@define-color popover_fg_color #F0F3F1;
@define-color accent_bg_color #16B870;
@define-color accent_fg_color #040E09;
@define-color accent_color #2CE896;
@define-color destructive_bg_color #F0524F;
@define-color destructive_fg_color #FFFFFF;
@define-color destructive_color #FF7A70;
@define-color error_color #FF7A70;
@define-color warning_color #F59E0B;
@define-color success_color #16B870;
@define-color os_accent_color {acc["hex"]};

window, window.background {{
  background-color: #08080B;
  color: #F0F3F1;
  font-family: "Barlow", "Cantarell", "Noto Sans", sans-serif;
}}
headerbar, headerbar.kaeru-header {{
  background-color: #0D0D11;
  color: #F0F3F1;
  border-bottom: 1px solid #2A2B36;
  box-shadow: inset 0 -1px 0 rgba(22,184,112,0.12);
}}
headerbar:backdrop {{ background-color: #08080B; }}
.monospace {{ font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace; }}

.kaeru-title {{ font-weight: 700; font-size: 19px; letter-spacing: 0.2px; color: #F0F3F1; }}
.kaeru-big {{ font-weight: 700; font-size: 26px; letter-spacing: 0.1px; color: #F0F3F1; }}
.kaeru-section {{ font-weight: 700; font-size: 15px; margin: 6px 4px 0 4px; color: #F0F3F1; }}
.kaeru-soft {{ color: #A0A9A6; font-size: 13px; font-weight: 500; }}
.kaeru-muted {{ color: #6E7774; font-size: 12px; font-weight: 500; }}
.kaeru-icon-button {{ border-radius: 14px; padding: 0; color: #A0A9A6; }}
.kaeru-icon-button:hover {{ background: #1C1C24; color: #F0F3F1; }}

/* Tiles: a tinted rounded square behind each icon with subtle specular rim. */
.tile {{ border-radius: 13px; border: 1px solid rgba(255,255,255,0.06);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08); }}
.tile.green {{ background: #0F3524; color: #2CE896; border-color: rgba(22,184,112,0.28); }}
.tile.blue {{ background: #11243C; color: #7DB4FF; border-color: rgba(125,180,255,0.24); }}
.tile.violet {{ background: #22193E; color: #B99BFF; border-color: rgba(185,155,255,0.24); }}
.tile.amber {{ background: #33240B; color: #F59E0B; border-color: rgba(245,158,11,0.28); }}
.tile.pink {{ background: #361525; color: #FF8BB5; border-color: rgba(255,139,181,0.24); }}
.tile.teal {{ background: {acc["container"]}; color: {acc["hex"]}; border-color: {acc["border"]}; }}
.tile.red {{ background: #361517; color: #FF7A70; border-color: rgba(240,82,79,0.28); }}
.tile.grey {{ background: #1C1C24; color: #A0A9A6; border-color: #2A2B36; }}
.kaeru-thumb {{ border-radius: 13px; border: 1px solid #2A2B36; }}

.kaeru-card {{
  background-color: #14141A;
  background-image: linear-gradient(180deg, #191922 0%, #121218 100%);
  border: 1px solid #2A2B36;
  border-radius: 22px;
  padding: 16px;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}
.kaeru-hero {{
  border: 1px solid rgba(22,184,112,0.34);
  border-top-color: rgba(44,232,150,0.48);
  border-radius: 26px;
  padding: 18px;
  background-color: #14141A;
  background-image: linear-gradient(150deg, #0F3524 0%, #141B19 46%, #0D0D11 100%);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.10), 0 8px 24px rgba(0,0,0,0.36);
}}
.kaeru-hero.blue {{
  border-color: {acc["border"]};
  border-top-color: {acc["hex"]};
  background-image: linear-gradient(150deg, {acc["container"]} 0%, #141620 48%, #0D0D11 100%);
}}
.kaeru-hero.violet {{
  border-color: rgba(124,98,214,0.38);
  border-top-color: rgba(185,155,255,0.45);
  background-image: linear-gradient(150deg, #241B40 0%, #151424 48%, #0D0D11 100%);
}}
{hero_art_rule}
.kaeru-hero .kaeru-soft {{ color: #B4C4BC; }}

.kaeru-press {{
  background-color: #14141A;
  background-image: linear-gradient(180deg, #191922 0%, #121218 100%);
  border: 1px solid #2A2B36;
  border-radius: 20px;
  padding: 12px;
  font-weight: 500;
  color: #F0F3F1;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}
.kaeru-press:hover {{
  background-image: linear-gradient(180deg, #1E1E28 0%, #16161F 100%);
  border-color: rgba(22,184,112,0.32);
}}
.kaeru-press:active {{
  background: #252630;
  border-color: #16B870;
}}
.kaeru-press.plain {{ background: transparent; background-image: none; border-color: transparent; box-shadow: none; padding: 10px 4px; }}

preferencesgroup list.boxed-list {{
  background-color: #14141A;
  background-image: linear-gradient(180deg, #191922 0%, #121218 100%);
  border: 1px solid #2A2B36;
  border-radius: 20px;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}
preferencesgroup list.boxed-list > row {{ border-color: #21222C; color: #F0F3F1; }}
preferencesgroup list.boxed-list > row:hover {{ background-color: #1C1C24; }}
preferencesgroup list.boxed-list > row:first-child {{ border-radius: 19px 19px 0 0; }}
preferencesgroup list.boxed-list > row:last-child {{ border-radius: 0 0 19px 19px; }}
preferencesgroup list.boxed-list > row:only-child {{ border-radius: 19px; }}

.kaeru-badge {{
  border-radius: 999px;
  padding: 3px 10px;
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.3px;
  background: #1C1C24;
  border: 1px solid #2A2B36;
  color: #A0A9A6;
}}
.kaeru-badge.good {{ background: #0F3524; border-color: rgba(22,184,112,0.45); color: #2CE896; }}
.kaeru-badge.warn {{ background: #33240B; border-color: rgba(245,158,11,0.45); color: #F59E0B; }}
.kaeru-badge.danger {{ background: #361517; border-color: rgba(240,82,79,0.45); color: #FF7A70; }}
.kaeru-badge.accent {{ background: {acc["container"]}; border-color: {acc["border"]}; color: {acc["hex"]}; }}

.kaeru-main {{
  border-radius: 16px;
  font-weight: 700;
  min-height: 50px;
  color: #040E09;
  border: 1px solid rgba(44,232,150,0.45);
  background-image: linear-gradient(180deg, #2CE896 0%, #16B870 100%);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.28), 0 4px 12px rgba(22,184,112,0.18);
}}
.kaeru-main:hover {{ background-image: linear-gradient(180deg, #3FF0A2 0%, #1AC97B 100%); }}
.kaeru-main.small {{ min-height: 40px; padding: 0 16px; border-radius: 14px; }}
.kaeru-main.red {{
  color: #FFFFFF;
  border-color: rgba(255,122,112,0.45);
  background-image: linear-gradient(180deg, #F0524F 0%, #C83230 100%);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.20), 0 4px 12px rgba(240,82,79,0.18);
}}
.kaeru-main:disabled {{ opacity: 0.4; box-shadow: none; }}

.kaeru-list {{ background: transparent; padding-bottom: 76px; }}
.kaeru-list > row, .kaeru-list > child {{ padding: 0; border-radius: 18px; margin: 1px 6px; }}
.kaeru-list > child {{ margin: 3px; }}
.kaeru-list > row:hover, .kaeru-list > child:hover {{ background: #14141A; }}
gridview check:not(:checked) {{ background: rgba(8,8,11,0.78); border-color: #6E7774; }}
.kaeru-picked {{ background: #0F3524; border-radius: 18px; border: 1px solid rgba(22,184,112,0.32); }}

.kaeru-chip {{
  border-radius: 999px;
  padding: 4px 14px;
  min-height: 30px;
  font-weight: 600;
  font-size: 13px;
  background: #14141A;
  border: 1px solid #2A2B36;
  color: #A0A9A6;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.06);
}}
.kaeru-chip:hover {{ background: #1C1C24; color: #F0F3F1; }}
.kaeru-chip:checked {{ background: #0F3524; border-color: rgba(44,232,150,0.52); color: #2CE896; }}
.kaeru-crumb {{ border-radius: 10px; padding: 0 8px; font-size: 13px; font-weight: 600; color: #6E7774; }}
.kaeru-crumb.here {{ color: #F0F3F1; }}

.kaeru-fab {{
  border-radius: 20px;
  min-width: 58px;
  min-height: 58px;
  padding: 0;
  color: #040E09;
  border: 1px solid rgba(44,232,150,0.50);
  background-image: linear-gradient(160deg, #2CE896 0%, #16B870 100%);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.30), 0 6px 18px rgba(0,0,0,0.52), 0 0 14px rgba(22,184,112,0.22);
}}

.kaeru-nav {{
  background: #0D0D11;
  border-top: 1px solid #2A2B36;
  box-shadow: inset 0 1px 0 rgba(22,184,112,0.16);
  padding: 6px 8px 8px 8px;
}}
.kaeru-nav button {{
  border-radius: 16px;
  padding: 4px 0;
  background: transparent;
  box-shadow: none;
  border: none;
  color: #6E7774;
  font-size: 12px;
  font-weight: 600;
}}
.kaeru-nav button .pill {{ border-radius: 999px; padding: 4px 18px; border: 1px solid transparent; }}
.kaeru-nav button:checked {{ color: #F0F3F1; }}
.kaeru-nav button:checked .pill {{
  background: #0F3524;
  border-color: rgba(44,232,150,0.42);
  color: #2CE896;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}

.kaeru-bar {{
  background-color: #14141A;
  background-image: linear-gradient(180deg, #191922 0%, #121218 100%);
  border: 1px solid #2A2B36;
  border-radius: 20px;
  padding: 6px;
  margin: 6px 10px;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}

.kaeru-mine {{
  color: #F0F3F1;
  border-radius: 20px 20px 6px 20px;
  padding: 11px 15px;
  border: 1px solid rgba(44,232,150,0.28);
  background-image: linear-gradient(160deg, #16593C 0%, #0F3524 100%);
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}
.kaeru-reply {{
  background-color: #14141A;
  background-image: linear-gradient(180deg, #191922 0%, #121218 100%);
  border: 1px solid #2A2B36;
  border-radius: 6px 20px 20px 20px;
  padding: 12px 14px 4px 14px;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.08);
}}
.kaeru-failed {{
  background: #2C1215;
  border: 1px solid rgba(240,82,79,0.45);
  color: #FFCAC6;
  border-radius: 6px 20px 20px 20px;
  padding: 12px 14px;
}}
.kaeru-code {{
  background: #050507;
  border: 1px solid #2A2B36;
  border-radius: 14px;
  padding: 2px 4px 10px 12px;
  font-family: "JetBrains Mono", "DejaVu Sans Mono", monospace;
}}
.kaeru-entry {{
  background: #14141A;
  border: 1px solid #2A2B36;
  border-radius: 26px;
  padding: 3px 5px;
  box-shadow: inset 0 1px 0 rgba(255,255,255,0.05);
}}
.kaeru-entry:focus-within {{ border-color: #16B870; box-shadow: 0 0 0 1px rgba(22,184,112,0.22); }}
.kaeru-entry textview, .kaeru-entry textview text {{ background: transparent; color: #F0F3F1; }}
.kaeru-send {{
  border-radius: 999px;
  padding: 0;
  color: #040E09;
  border: none;
  background-image: linear-gradient(160deg, #2CE896 0%, #16B870 100%);
}}
.kaeru-send:disabled {{ background: #1C1C24; color: #6E7774; }}
.kaeru-send.stop {{ background: #361517; color: #FF7A70; }}

@keyframes kaeru-blink {{ 0% {{ opacity: 0.25; }} 40% {{ opacity: 1; }} 80% {{ opacity: 0.25; }} }}
.kaeru-dot {{ background: #2CE896; border-radius: 999px; min-width: 8px; min-height: 8px;
  animation: kaeru-blink 1.2s infinite; }}
.kaeru-dot.second {{ animation-delay: 0.2s; }}
.kaeru-dot.third {{ animation-delay: 0.4s; }}
.kaeru-status {{ border-radius: 999px; min-width: 7px; min-height: 7px; background: #2CE896; }}
.kaeru-status.cloud {{ background: {acc["hex"]}; }}
"""


CSS = build_css()


def style():
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    provider = Gtk.CssProvider()
    provider.load_from_string(build_css())
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


class Icon(Gtk.Widget):
    """One outline icon in the current text colour, or on a tinted tile."""
    __gtype_name__ = "KaeruIcon"

    def __init__(self, name, size=22, tile=0, tint=None, **props):
        place = {"halign": Gtk.Align.CENTER, "valign": Gtk.Align.CENTER, **props}
        super().__init__(can_target=False, accessible_role=Gtk.AccessibleRole.PRESENTATION, **place)
        self.size, self.box = size, max(size, tile)
        self.stroke = Gsk.Stroke.new(1.9)
        self.stroke.set_line_cap(Gsk.LineCap.ROUND)
        self.stroke.set_line_join(Gsk.LineJoin.ROUND)
        self.tile = bool(tile)
        self.set(name, tint)

    def set(self, name, tint=None):
        self.path = Gsk.Path.parse(ICONS[name])
        if self.tile:
            tint = tint or next((t for t, names in TINTS.items() if name in names), "grey")
            self.set_css_classes(["tile", tint])
        self.queue_draw()

    def do_measure(self, _orientation, _for_size):
        return self.box, self.box, -1, -1

    def do_snapshot(self, snapshot):
        scale = self.size / 24
        snapshot.save()
        snapshot.translate(Graphene.Point().init((self.get_width() - self.size) / 2, (self.get_height() - self.size) / 2))
        snapshot.scale(scale, scale)
        snapshot.append_stroke(self.path, self.stroke, self.get_color())
        snapshot.restore()


class Ring(Gtk.Widget):
    """A high-DPI round gauge with outer glow halo, crisp obsidian track, and live endpoint dot."""
    __gtype_name__ = "KaeruRing"

    def __init__(self, share, size=76, accent=None):
        super().__init__(valign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.share, self.size = min(max(share, 0), 1), size
        self.accent = accent

    @staticmethod
    def _arc_path(middle, radius, share):
        angle = 2 * math.pi * min(max(share, 0.0), 0.9999)
        x = middle + radius * math.sin(angle)
        y = middle - radius * math.cos(angle)
        return Gsk.Path.parse(
            f"M{middle:.3f} {middle - radius:.3f}A{radius:.3f} {radius:.3f} 0 {int(share > 0.5)} 1 {x:.3f} {y:.3f}"
        ), x, y

    def do_measure(self, _orientation, _for_size):
        return self.size, self.size, -1, -1

    def do_snapshot(self, snapshot):
        width = max(5.5, self.size * 0.105)
        middle = self.size / 2
        radius = self.size / 2 - width * 0.85 - 2
        colour = Gdk.RGBA()

        # Subtle outer obsidian rim + crisp recessed track.
        rim_stroke = Gsk.Stroke.new(1.0)
        colour.parse("rgba(255,255,255,0.07)")
        rim_path, _, _ = self._arc_path(middle, radius + width * 0.62, 1.0)
        snapshot.append_stroke(rim_path, rim_stroke, colour)

        track_stroke = Gsk.Stroke.new(width)
        track_stroke.set_line_cap(Gsk.LineCap.ROUND)
        colour.parse("#252630")
        track_path, _, _ = self._arc_path(middle, radius, 1.0)
        snapshot.append_stroke(track_path, track_stroke, colour)

        if self.share <= 0:
            return

        if self.share > 0.9:
            fg_hex, glow_rgba, core_hex = "#F0524F", "rgba(240,82,79,0.28)", "#FF7A70"
        elif self.accent:
            fg_hex, glow_rgba, core_hex = self.accent, "rgba(44,232,150,0.24)", "#F0F3F1"
        else:
            fg_hex, glow_rgba, core_hex = "#16B870", "rgba(44,232,150,0.28)", "#2CE896"

        arc_path, ex, ey = self._arc_path(middle, radius, self.share)

        # Outer translucent glow arc.
        glow_stroke = Gsk.Stroke.new(width * 1.9)
        glow_stroke.set_line_cap(Gsk.LineCap.ROUND)
        colour.parse(glow_rgba)
        snapshot.append_stroke(arc_path, glow_stroke, colour)

        # Main crisp arc stroke.
        main_stroke = Gsk.Stroke.new(width)
        main_stroke.set_line_cap(Gsk.LineCap.ROUND)
        colour.parse(fg_hex)
        snapshot.append_stroke(arc_path, main_stroke, colour)

        # Inner luminous core stroke for depth.
        inner_stroke = Gsk.Stroke.new(max(1.8, width * 0.34))
        inner_stroke.set_line_cap(Gsk.LineCap.ROUND)
        colour.parse(core_hex)
        snapshot.append_stroke(arc_path, inner_stroke, colour)

        # Crisp endpoint specular bead.
        if self.share < 0.995:
            dot_stroke = Gsk.Stroke.new(max(2.6, width * 0.56))
            dot_stroke.set_line_cap(Gsk.LineCap.ROUND)
            colour.parse("#F0F3F1")
            snapshot.append_stroke(Gsk.Path.parse(f"M{ex:.3f} {ey:.3f}L{ex + 0.01:.3f} {ey:.3f}"), dot_stroke, colour)


def label(text, *css, **props):
    item = Gtk.Label(label=text, xalign=0, **props)
    for name in css:
        item.add_css_class(name)
    return item


def column(*children, spacing=0, **props):
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing, **props)
    for child in children:
        box.append(child)
    return box


def line(*children, spacing=12, **props):
    box = Gtk.Box(spacing=spacing, **props)
    for child in children:
        box.append(child)
    return box


def icon_button(icon, name, clicked=None, **props):
    """A 44 px touch target whose label is read out by a screen reader."""
    button = Gtk.Button(child=Icon(icon), tooltip_text=name, width_request=44, height_request=44, **props)
    button.add_css_class("flat")
    button.add_css_class("kaeru-icon-button")
    button.update_property([Gtk.AccessibleProperty.LABEL], [name])
    if clicked:
        button.connect("clicked", lambda *_: clicked())
    return button


def main_button(text, clicked, red=False):
    button = Gtk.Button(label=text)
    button.add_css_class("kaeru-main")
    if red:
        button.add_css_class("red")
    button.connect("clicked", lambda *_: clicked())
    return button


def press(child, clicked, *css):
    """A whole card that can be tapped."""
    button = Gtk.Button(child=child)
    button.add_css_class("kaeru-press")
    for name in css:
        button.add_css_class(name)
    button.connect("clicked", lambda *_: clicked())
    return button


def badge(text, kind=""):
    item = Gtk.Label(label=text, valign=Gtk.Align.CENTER)
    item.add_css_class("kaeru-badge")
    if kind:
        item.add_css_class(kind)
    return item


def hero(title, body, art, tint=""):
    """The layered obsidian-emerald hero card at the top of a page."""
    words = column(label(title, "kaeru-title", wrap=True), label(body, "kaeru-soft", wrap=True), spacing=4,
                   hexpand=True, valign=Gtk.Align.CENTER)
    box = line(words, art, spacing=14)
    box.add_css_class("kaeru-hero")
    if tint:
        box.add_css_class(tint)
    elif hero_backdrop_path() is not None:
        box.add_css_class("kaeru-hero-art")
    return box


def grid(items, columns=2, spacing=10):
    box = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, row_spacing=spacing, column_spacing=spacing)
    for at, item in enumerate(items):
        box.attach(item, at % columns, at // columns, 1, 1)
    return box


def row(title, subtitle="", icon=None, activated=None, suffix=None, red=False):
    # File names and model output are data, never Pango markup.
    item = Adw.ActionRow(use_markup=False)     # must be set before the texts
    item.set_title(title)
    item.set_subtitle(subtitle)
    if icon:
        item.add_prefix(Icon(icon, 20, tile=38, tint="red" if red else None, margin_top=6, margin_bottom=6))
    if suffix:
        item.add_suffix(suffix)
    if red:
        item.add_css_class("error")
    if activated:
        item.set_activatable(True)
        item.connect("activated", lambda *_: activated())
    return item


def group(title="", rows=(), description=""):
    box = Adw.PreferencesGroup(title=GLib.markup_escape_text(title),
                               description=GLib.markup_escape_text(description))
    for item in rows:
        box.add(item)
    return box


def sheet(title, *groups, footer=None):
    """A dialog that Phosh shows as a bottom sheet."""
    page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, margin_top=12, margin_bottom=18,
                   margin_start=12, margin_end=12)
    for item in groups:
        page.append(item)
    view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
        child=page, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
    view.add_top_bar(Adw.HeaderBar(title_widget=Adw.WindowTitle(title=title)))
    if not title:  # the first group is the heading and leaves room for the close button
        view.set_extend_content_to_top_edge(True)
    if footer:
        view.add_bottom_bar(footer)
    return Adw.Dialog(child=view, title=title, content_width=420)


def ask(parent, title, body, action, callback, red=False, extra=None):
    """Confirmation. callback runs only when the person picks action."""
    dialog = Adw.AlertDialog(heading=title, body=body, extra_child=extra, close_response="cancel")
    dialog.add_response("cancel", "Cancel")
    dialog.add_response("go", action)
    dialog.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE if red
                                   else Adw.ResponseAppearance.SUGGESTED)
    if not red:
        dialog.set_default_response("go")
    dialog.connect("response", lambda _, picked: callback() if picked == "go" else None)
    dialog.present(parent)
    return dialog


def chips(names, selected, picked):
    """A scrolling row of filter chips."""
    box = Gtk.Box(spacing=6, margin_start=10, margin_end=10, margin_top=4, margin_bottom=4)
    first = None
    for name in names:
        chip = Gtk.ToggleButton(label=name)
        chip.add_css_class("kaeru-chip")
        if first:
            chip.set_group(first)
        first = first or chip
        chip.set_active(name == selected)
        chip.connect("toggled", lambda b, n=name: picked(n) if b.get_active() else None)
        box.append(chip)
    return Gtk.ScrolledWindow(child=box, vscrollbar_policy=Gtk.PolicyType.NEVER,
                              hscrollbar_policy=Gtk.PolicyType.EXTERNAL)


def background(work, done, failed):
    """Run work() off the main thread and report back on it."""
    def run():
        try:
            result = work()
        except Exception as exc:  # shown to the person by failed
            def _fail(e=exc):
                failed(e)
                return False
            GLib.idle_add(_fail)
        else:
            def _done(r=result):
                done(r)
                return False
            GLib.idle_add(_done)
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def launch_uri(path, window, failed):
    launcher = Gtk.FileLauncher(file=Gio.File.new_for_path(str(path)))

    def finish(source, result):
        try:
            source.launch_finish(result)
        except GLib.Error as exc:
            if not exc.matches(Gtk.dialog_error_quark(), Gtk.DialogError.DISMISSED):
                failed("No app here can open this file")
    launcher.launch(window, None, finish)
