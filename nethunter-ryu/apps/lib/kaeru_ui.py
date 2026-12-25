# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Look and small helpers shared by the Kaeru apps on Linux (KaeruTheme.kt colours)."""
import math
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Graphene, Gsk, Gtk  # noqa: E402
from kaeru_icons import ICONS  # noqa: E402

# The colour of each icon's tile. Anything else is grey.
TINTS = {tint: names.split() for tint, names in {
    "green": "folder folder-open folder-plus house check shield-check save message-circle smartphone cpu",
    "blue": "image download folder-down file-text file-plus cloud copy scan-search search",
    "violet": "film music sparkles wand-sparkles files code list-checks eye",
    "amber": "archive package pencil triangle-alert chart-pie terminal",
    "teal": "lock lock-open folder-lock shield activity eraser settings-2 hard-drive usb",
    "pink": "map-pin bug scissors paperclip circle-user",
    "red": "trash-2 x"}.items()}

CSS = """
@define-color window_bg_color #070b0f;
@define-color window_fg_color #eaeff4;
@define-color view_bg_color #0f151d;
@define-color view_fg_color #eaeff4;
@define-color headerbar_bg_color #0c1219;
@define-color headerbar_fg_color #eaeff4;
@define-color headerbar_backdrop_color #0c1219;
@define-color card_bg_color #161f2a;
@define-color card_fg_color #eaeff4;
@define-color dialog_bg_color #0f151d;
@define-color dialog_fg_color #eaeff4;
@define-color popover_bg_color #161f2a;
@define-color popover_fg_color #eaeff4;
@define-color accent_bg_color #3ddc84;
@define-color accent_fg_color #041d10;
@define-color accent_color #3ddc84;
@define-color destructive_bg_color #e83b30;
@define-color destructive_fg_color #ffffff;
@define-color destructive_color #ff8a80;
@define-color error_color #ff8a80;
@define-color warning_color #f59e0b;
@define-color success_color #3ddc84;
window.background { background: #070b0f; }
headerbar { background: transparent; box-shadow: none; }
.kaeru-title { font-weight: 800; font-size: 19px; }
.kaeru-big { font-weight: 800; font-size: 26px; }
.kaeru-section { font-weight: 700; font-size: 15px; margin: 6px 4px 0 4px; }
.kaeru-soft { color: #8c9bae; font-size: 13px; font-weight: normal; }
.kaeru-icon-button { border-radius: 14px; padding: 0; color: #c4d0dc; }

/* Tiles: a tinted rounded square behind each icon. The colour says what kind of thing it is. */
.tile { border-radius: 13px; }
.tile.green { background: #12331f; color: #4be892; }
.tile.blue { background: #142a47; color: #7db4ff; }
.tile.violet { background: #2a1e4a; color: #b99bff; }
.tile.amber { background: #3a2a0d; color: #ffc05c; }
.tile.pink { background: #41162b; color: #ff8bb5; }
.tile.teal { background: #0d3436; color: #4fe0d8; }
.tile.red { background: #3d1719; color: #ff8a80; }
.tile.grey { background: #1d2836; color: #a9b8c8; }
.kaeru-thumb { border-radius: 13px; }

.kaeru-card { background: #111923; border: 1px solid #1e2a37; border-radius: 22px; padding: 16px; }
.kaeru-hero { border: 1px solid #1f5a3b; border-radius: 26px; padding: 18px;
  background-image: linear-gradient(150deg, #17482f 0%, #0f2a22 48%, #0d1720 100%); }
.kaeru-hero.blue { border-color: #26497a;
  background-image: linear-gradient(150deg, #1a3b68 0%, #12233d 48%, #0d1720 100%); }
.kaeru-hero.violet { border-color: #46357a;
  background-image: linear-gradient(150deg, #35256a 0%, #1d1a3c 48%, #0d1720 100%); }
.kaeru-hero .kaeru-soft { color: #b4c8c0; }
.kaeru-press { background: #111923; border: 1px solid #1e2a37; border-radius: 20px; padding: 12px;
  font-weight: normal; box-shadow: none; }
.kaeru-press:hover { background: #16202c; }
.kaeru-press:active { background: #1d2a38; }
.kaeru-press.plain { background: transparent; border-color: transparent; padding: 10px 4px; }
preferencesgroup list.boxed-list { background: #111923; border: 1px solid #1e2a37; border-radius: 20px; box-shadow: none; }
preferencesgroup list.boxed-list > row { border-color: #1a2531; }
preferencesgroup list.boxed-list > row:first-child { border-radius: 19px 19px 0 0; }
preferencesgroup list.boxed-list > row:last-child { border-radius: 0 0 19px 19px; }
preferencesgroup list.boxed-list > row:only-child { border-radius: 19px; }
.kaeru-badge { border-radius: 999px; padding: 3px 10px; font-size: 12px; font-weight: 700;
  background: #1d2836; color: #a9b8c8; }
.kaeru-badge.good { background: #12331f; color: #4be892; }
.kaeru-badge.warn { background: #3a2a0d; color: #ffc05c; }
.kaeru-main { border-radius: 16px; font-weight: 700; min-height: 50px; color: #041d10; border: none;
  background-image: linear-gradient(180deg, #56eb9b, #2fca74); }
.kaeru-main.small { min-height: 40px; padding: 0 16px; border-radius: 14px; }
.kaeru-main.red { color: #ffffff; background-image: linear-gradient(180deg, #ee5a50, #cf2f26); }
.kaeru-main:disabled { opacity: 0.4; }

.kaeru-list { background: transparent; padding-bottom: 76px; }
.kaeru-list > row, .kaeru-list > child { padding: 0; border-radius: 18px; margin: 1px 6px; }
.kaeru-list > child { margin: 3px; }
.kaeru-list > row:hover, .kaeru-list > child:hover { background: #111923; }
gridview check:not(:checked) { background: rgba(11,17,24,0.75); border-color: #a9b8c8; }
.kaeru-picked { background: #12281c; border-radius: 18px; }
.kaeru-chip { border-radius: 999px; padding: 4px 14px; min-height: 30px; font-weight: 600; font-size: 13px;
  background: #111923; border: 1px solid #1e2a37; color: #a9b8c8; box-shadow: none; }
.kaeru-chip:checked { background: #143524; border-color: #2a7a4c; color: #a7f7c8; }
.kaeru-crumb { border-radius: 10px; padding: 0 8px; font-size: 13px; font-weight: 600; color: #8c9bae; }
.kaeru-crumb.here { color: #eaeff4; }
.kaeru-fab { border-radius: 20px; min-width: 58px; min-height: 58px; padding: 0; color: #041d10; border: none;
  background-image: linear-gradient(160deg, #5ff0a4, #27bf6b); box-shadow: 0 4px 10px rgba(0,0,0,0.45); }
.kaeru-nav { background: #0b1118; border-top: 1px solid #18222d; padding: 6px 8px 8px 8px; }
.kaeru-nav button { border-radius: 16px; padding: 4px 0; background: transparent; box-shadow: none; border: none;
  color: #8c9bae; font-size: 12px; font-weight: 600; }
.kaeru-nav button .pill { border-radius: 999px; padding: 4px 18px; }
.kaeru-nav button:checked { color: #a7f7c8; }
.kaeru-nav button:checked .pill { background: #174029; color: #4be892; }
.kaeru-bar { background: #111923; border: 1px solid #243242; border-radius: 20px; padding: 6px; margin: 6px 10px; }

.kaeru-mine { color: #f2fff7; border-radius: 20px 20px 6px 20px; padding: 11px 15px;
  background-image: linear-gradient(160deg, #1f6b43, #16482f); }
.kaeru-reply { background: #111923; border: 1px solid #1e2a37; border-radius: 6px 20px 20px 20px; padding: 12px 14px 4px 14px; }
.kaeru-failed { background: #2c1114; border: 1px solid #5c2226; color: #ffdad6; border-radius: 6px 20px 20px 20px;
  padding: 12px 14px; }
.kaeru-code { background: #05080b; border: 1px solid #1a2531; border-radius: 14px; padding: 2px 4px 10px 12px; }
.kaeru-entry { background: #111923; border: 1px solid #2a3a4b; border-radius: 26px; padding: 3px 5px; }
.kaeru-entry:focus-within { border-color: #2f8f58; }
.kaeru-entry textview, .kaeru-entry textview text { background: transparent; }
.kaeru-send { border-radius: 999px; padding: 0; color: #041d10; border: none;
  background-image: linear-gradient(160deg, #5ff0a4, #27bf6b); }
.kaeru-send:disabled { background: #1d2836; color: #5d6d7e; }
.kaeru-send.stop { background: #3d1719; color: #ff8a80; }
@keyframes kaeru-blink { 0% { opacity: 0.25; } 40% { opacity: 1; } 80% { opacity: 0.25; } }
.kaeru-dot { background: #4be892; border-radius: 999px; min-width: 8px; min-height: 8px;
  animation: kaeru-blink 1.2s infinite; }
.kaeru-dot.second { animation-delay: 0.2s; }
.kaeru-dot.third { animation-delay: 0.4s; }
.kaeru-status { border-radius: 999px; min-width: 7px; min-height: 7px; background: #4be892; }
.kaeru-status.cloud { background: #7db4ff; }
"""


def style():
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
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
    """A round gauge for the share of storage in use."""
    __gtype_name__ = "KaeruRing"

    def __init__(self, share, size=76):
        super().__init__(valign=Gtk.Align.CENTER, accessible_role=Gtk.AccessibleRole.PRESENTATION)
        self.share, self.size = min(max(share, 0), 1), size

    def do_measure(self, _orientation, _for_size):
        return self.size, self.size, -1, -1

    def do_snapshot(self, snapshot):
        stroke = Gsk.Stroke.new(9)
        stroke.set_line_cap(Gsk.LineCap.ROUND)
        middle, radius = self.size / 2, self.size / 2 - 6
        colour = Gdk.RGBA()
        for share, name in ((1, "rgba(255,255,255,0.12)"), (self.share, "#ff8a80" if self.share > 0.9 else "#4be892")):
            if share > 0:
                angle = 2 * math.pi * min(share, 0.9999)
                x, y = middle + radius * math.sin(angle), middle - radius * math.cos(angle)
                colour.parse(name)
                snapshot.append_stroke(Gsk.Path.parse(
                    f"M{middle} {middle - radius}A{radius} {radius} 0 {int(share > 0.5)} 1 {x:.3f} {y:.3f}"), stroke, colour)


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
    """The coloured card at the top of a page."""
    words = column(label(title, "kaeru-title", wrap=True), label(body, "kaeru-soft", wrap=True), spacing=4,
                   hexpand=True, valign=Gtk.Align.CENTER)
    box = line(words, art, spacing=14)
    box.add_css_class("kaeru-hero")
    if tint:
        box.add_css_class(tint)
    return box


def grid(items, columns=2, spacing=10):
    box = Gtk.Grid(column_homogeneous=True, row_homogeneous=True, row_spacing=spacing, column_spacing=spacing)
    for at, item in enumerate(items):
        box.attach(item, at % columns, at // columns, 1, 1)
    return box


def row(title, subtitle="", icon=None, activated=None, suffix=None, red=False):
    # File names and model output are data, never Pango markup.
    item = Adw.ActionRow(use_markup=False, title=title, subtitle=subtitle)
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
            GLib.idle_add(lambda exc=exc: failed(exc) and False)
        else:
            GLib.idle_add(lambda: done(result) and False)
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
