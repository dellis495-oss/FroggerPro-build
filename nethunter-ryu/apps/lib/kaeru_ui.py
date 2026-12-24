# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""Look and small helpers shared by the Kaeru apps on Linux (KaeruTheme.kt colours)."""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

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
.kaeru-list { background: transparent; }
.kaeru-list > row { padding: 0; border-radius: 14px; margin: 0 6px; }
.kaeru-chip { border-radius: 999px; padding: 4px 14px; min-height: 32px; }
.kaeru-chip:checked { background: #143524; color: #a7f7c8; }
.kaeru-mine { background: #143524; color: #eaeff4; border-radius: 18px 18px 4px 18px; padding: 10px 14px; }
.kaeru-reply { background: #161f2a; border-radius: 18px 18px 18px 4px; padding: 10px 14px; }
.kaeru-failed { background: #3a1416; color: #ffdad6; border-radius: 18px; padding: 10px 14px; }
.kaeru-code { background: #05080b; border-radius: 10px; padding: 8px 10px; }
.kaeru-entry { background: #161f2a; border-radius: 22px; padding: 4px 8px; }
.kaeru-entry textview, .kaeru-entry textview text { background: transparent; }
.kaeru-bar { background: #0c1219; border-top: 1px solid #243242; padding: 6px; }
"""


def style():
    Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def icon_button(icon, label, clicked=None, **props):
    """A 44 px touch target whose label is read out by a screen reader."""
    button = Gtk.Button(icon_name=icon, tooltip_text=label, width_request=44, height_request=44, **props)
    button.add_css_class("flat")
    button.update_property([Gtk.AccessibleProperty.LABEL], [label])
    if clicked:
        button.connect("clicked", lambda *_: clicked())
    return button


def row(title, subtitle="", icon=None, activated=None, suffix=None, red=False):
    # File names and model output are data, never Pango markup.
    item = Adw.ActionRow(use_markup=False, title=title, subtitle=subtitle)
    if icon:
        item.add_prefix(Gtk.Image(icon_name=icon))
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
