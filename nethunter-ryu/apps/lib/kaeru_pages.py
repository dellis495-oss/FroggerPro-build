# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
"""The window shared by Kaeru Privacy and Kaeru QR: a title, a few pages and the bar that switches them."""
import kaeru_ui as ui
from kaeru_ui import Adw, Gdk, GLib, Gtk


class Pages(Adw.ApplicationWindow):
    TITLE = ""
    PAGES = ()          # (key, label, icon)

    def __init__(self, app):
        super().__init__(application=app, title=self.TITLE)
        self.set_default_size(380, 760)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vexpand=True)
        nav = Gtk.Box(homogeneous=True)
        nav.add_css_class("kaeru-nav")
        self.tabs, self.bodies = {}, {}
        for key, name, icon in self.PAGES:
            body = ui.column(spacing=14, margin_top=8, margin_bottom=22, margin_start=12, margin_end=12)
            self.bodies[key] = body
            self.stack.add_named(Gtk.ScrolledWindow(child=Adw.Clamp(child=body, maximum_size=640),
                                                    hscrollbar_policy=Gtk.PolicyType.NEVER), key)
            pill = Gtk.Box(halign=Gtk.Align.CENTER)
            pill.add_css_class("pill")
            pill.append(ui.Icon(icon, 22))
            tab = Gtk.ToggleButton(child=ui.column(pill, Gtk.Label(label=name), spacing=2), group=next(iter(self.tabs.values()), None))
            tab.connect("toggled", lambda b, k=key: b.get_active() and self.stack.set_visible_child_name(k))
            self.tabs[key] = tab
            nav.append(tab)
        self.tabs[self.PAGES[0][0]].set_active(True)
        self.toasts = Adw.ToastOverlay(child=self.stack)
        self.header = Adw.HeaderBar(title_widget=ui.label(self.TITLE, "kaeru-title"))
        self.header.add_css_class("kaeru-header")
        view = Adw.ToolbarView(content=self.toasts)
        view.add_top_bar(self.header)
        view.add_bottom_bar(nav)
        self.set_content(view)

    def say(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, use_markup=False, timeout=3))

    def fail(self, exc):
        self.say(str(exc) or "That did not work")

    def copy(self, text, secret=False):
        board = self.get_clipboard()
        board.set(text)
        if not secret:
            return self.say("Copied")
        self.say("Copied. The clipboard is cleared in 45 seconds.")

        def wipe():
            if board.is_local():        # something copied since then stays
                board.set_content(None)
            return False
        GLib.timeout_add_seconds(45, wipe)


def refill(box, *children):
    while child := box.get_first_child():
        box.remove(child)
    for child in children:
        box.append(child)


def card(*children, spacing=10):
    box = ui.column(*children, spacing=spacing)
    box.add_css_class("kaeru-card")
    return box


def entry(hint, changed=None, secret=False):
    item = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text=hint, hexpand=True, height_request=46) if secret else \
        Gtk.Entry(placeholder_text=hint, hexpand=True, height_request=46)
    item.update_property([Gtk.AccessibleProperty.LABEL], [hint])
    if changed:
        item.connect("changed", lambda e: changed(e.get_text()))
    return item


def text_box(hint, changed):
    view = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, accepts_tab=False, top_margin=12, bottom_margin=12, left_margin=10, right_margin=10)
    view.update_property([Gtk.AccessibleProperty.LABEL], [hint])
    shade = ui.label(hint, "dim-label", can_target=False, valign=Gtk.Align.START, margin_top=12, margin_start=12)
    over = Gtk.Overlay(child=Gtk.ScrolledWindow(child=view, min_content_height=96, max_content_height=200, propagate_natural_height=True,
                                                hscrollbar_policy=Gtk.PolicyType.NEVER))
    over.add_overlay(shade)
    over.add_css_class("kaeru-entry")
    buffer = view.get_buffer()

    def edited(*_):
        text = buffer.get_text(*buffer.get_bounds(), True)
        shade.set_visible(not text)
        changed(text)
    buffer.connect("changed", edited)
    return over, buffer


def value_text(text):
    return ui.label(text, "monospace", wrap=True, wrap_mode=2, selectable=True)


def run_app(app_id, window):
    class App(Adw.Application):
        def __init__(self):
            super().__init__(application_id=app_id)

        def do_startup(self):
            Adw.Application.do_startup(self)
            ui.style()

        def do_activate(self):
            (self.get_active_window() or window(self)).present()
    return App().run(None)
