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
        gen = getattr(self, "_clip_gen", 0) + 1
        self._clip_gen = gen
        prev_timer = getattr(self, "_clip_timer", 0)
        if prev_timer:
            GLib.source_remove(prev_timer)
            self._clip_timer = 0
        if not secret:
            return self.say("Copied")
        self.say("Copied. The clipboard is cleared in 45 seconds.")
        provider = board.get_content()

        def wipe():
            self._clip_timer = 0
            if getattr(self, "_clip_gen", 0) == gen and board.is_local() and board.get_content() is provider:
                board.set_content(None)
            return False
        self._clip_timer = GLib.timeout_add_seconds(45, wipe)


    def auto_lock(self, lock, seconds=120):
        """Runs `lock` when this window has not been in use for a while, also behind the lock screen."""
        timer = {"id": 0}

        def cancel():
            if timer["id"]:
                GLib.source_remove(timer["id"])
                timer["id"] = 0

        def fire():
            timer["id"] = 0
            lock()
            return False

        def changed(*_):
            cancel()
            if not self.is_active():
                timer["id"] = GLib.timeout_add_seconds(seconds, fire)
        self.connect("notify::is-active", changed)
        self.connect("destroy", lambda *_: cancel())


MIN_PASSPHRASE = 12


def new_passphrase_problem(passphrase, repeat):
    """Why this passphrase cannot protect a new file, or None when it can."""
    if len(passphrase) < MIN_PASSPHRASE:
        return f"Use at least {MIN_PASSPHRASE} characters. Nobody can reset this passphrase."
    if passphrase != repeat:
        return "The two passphrases are not the same."
    return None


def passphrase_fields(hint, exists, submit):
    """Entries for an existing file, or for a new one with the passphrase asked twice."""
    typed = {"pass": "", "repeat": ""}

    def go():
        submit(typed["pass"], typed["repeat"])
    fields = [entry(hint, lambda t: typed.__setitem__("pass", t), secret=True)]
    if not exists:
        fields.append(entry("Repeat passphrase", lambda t: typed.__setitem__("repeat", t), secret=True))
        fields.append(ui.label(f"At least {MIN_PASSPHRASE} characters. If you forget it, nobody can open this file.",
                               "kaeru-soft", wrap=True))
    for field in fields[:1 if exists else 2]:
        field.connect("activate", lambda *_: go())
    return fields, go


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
