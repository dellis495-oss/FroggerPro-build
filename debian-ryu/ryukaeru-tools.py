#!/usr/bin/python3
"""Touch diagnostics for RyuKaeru Debian. No daemon, network or root GUI."""
import os
import platform
import shutil
import subprocess
import sys
import threading
from pathlib import Path

APP_ID = "org.froggerpro.ryukaeru.tools"
PANELS = {
    "Boot history": ("system-reboot-symbolic", (
        ("Recorded boots", "journalctl --list-boots -n 5 --no-pager"),
        ("Failed services", "systemctl --failed --no-pager"),
        ("Desktop restarts", "systemctl show phosh.service -p NRestarts,Result,ActiveState"),
    )),
    "Desktop": ("video-display-symbolic", (
        ("Phosh and seatd", "journalctl -b -u phosh -u seatd --no-pager -n 40"),
        ("Session warnings", "journalctl --user -b -p warning --no-pager -n 30"),
    )),
    "Previous boot": ("dialog-warning-symbolic", (
        ("System errors", "journalctl -b -1 -p err --no-pager -n 40"),
        ("Kernel warnings", "journalctl -b -1 -k -p warning --no-pager -n 40"),
        ("Phosh", "journalctl -b -1 -u phosh --no-pager -n 24"),
    )),
    "USB": ("drive-removable-media-symbolic", (
        ("Devices", "lsusb"), ("Ports", "lsusb -t"),
    )),
    "Radios": ("bluetooth-active-symbolic", (
        ("Switches", "rfkill list"), ("Bluetooth", "bluetoothctl show"),
    )),
    "Network": ("network-wired-symbolic", (
        ("Interfaces", "ip -br address"), ("Routes", "ip route"),
        ("NetworkManager", "nmcli device status"),
    )),
    "Services": ("system-run-symbolic", (
        ("Services", "systemctl list-units --type=service --state=running --no-pager --plain"),
    )),
    "Storage": ("drive-harddisk-symbolic", (
        ("Free space", "df -h / /home /boot"), ("Memory", "free -h"),
    )),
    "Power": ("battery-symbolic", (
        ("Power devices", "upower -d"), ("Sleep blockers", "systemd-inhibit --list --no-pager"),
    )),
    "Drivers": ("preferences-system-symbolic", (
        ("Loaded modules", "lsmod"), ("Battery", "upower -d"),
    )),
}


EVERYDAY = (
    ("Calls", "org.gnome.Calls"), ("Messages", "sm.puri.Chatty"),
    ("Files", "org.gnome.Nautilus"), ("Browser", "firefox-esr"),
    ("Notes", "org.gnome.TextEditor"), ("Terminal", "org.gnome.Console"),
)
WORKSPACE = (
    ("RyuHeart", "org.froggerpro.ryucontrol"), ("Mobile settings", "mobi.phosh.MobileSettings"),
)
DEVICE = (
    ("Settings", "org.gnome.Settings"), ("Mobile settings", "mobi.phosh.MobileSettings"),
    ("Sound", "gnome-sound-panel"), ("Bluetooth", "gnome-bluetooth-panel"),
    ("Wi-Fi", "gnome-wifi-panel"), ("Displays", "gnome-display-panel"),
)


def installed_shortcuts(entries, lookup):
    for name, key in entries:
        try:
            info = lookup(key + ".desktop")
        except TypeError:  # PyGObject raises for a NULL desktop file constructor.
            continue
        if info:
            yield name, info


def app_store_subtitle(user_ns_path=Path("/proc/self/ns/user")):
    return "Software and Flathub" if user_ns_path.exists() else "Install apps from Kali"


def layout_result_message(result):
    if result.returncode == 0:
        return result.stdout.strip() or "Grid updated"
    err = (result.stderr or result.stdout or "").strip().splitlines()
    return err[-1] if err else "Could not update the grid"


def battery_status():
    root = Path("/sys/class/power_supply/battery")
    try:
        capacity = int((root / "capacity").read_text())
        status = (root / "status").read_text().strip()
        return f"{capacity}%  ·  {status}"
    except (OSError, ValueError):
        return "Battery unavailable"


def uptime_label():
    try:
        minutes = int(float(Path("/proc/uptime").read_text().split()[0]) / 60)
        return f"Up {minutes // 60}h {minutes % 60}m"
    except (OSError, ValueError, IndexError):
        return "Uptime unavailable"


def desktop_entry(executable, icon="ryukaeru"):
    return f"""[Desktop Entry]
Type=Application
Name=RyuKaeru Tools
Comment=Phone shortcuts, display settings and diagnostics
Keywords=Phone;Battery;Display;Storage;Logs;
Exec={executable}
Icon={icon}
Terminal=false
Categories=System;Monitor;
X-Purism-FormFactor=Workstation;Mobile;
"""


def install(prefix=None):
    if prefix is None:
        if os.geteuid() == 0:
            raise SystemExit("Run --install as your desktop user without sudo")
        base = Path.home() / ".local"
        exe = base / "bin/ryukaeru-tools"
        if any(ch in str(exe) for ch in ' "%$' + chr(10)):
            raise SystemExit("Unsupported home path")
        command = str(exe)
    else:
        base = prefix / "usr"
        exe = base / "bin/ryukaeru-tools"
        command = "/usr/bin/ryukaeru-tools"
    launcher = base / "share/applications" / (APP_ID + ".desktop")
    exe.parent.mkdir(parents=True, exist_ok=True)
    launcher.parent.mkdir(parents=True, exist_ok=True)
    if Path(__file__).resolve() != exe.resolve():
        exe.write_bytes(Path(__file__).read_bytes())
    exe.chmod(0o755)
    icon = "/usr/share/ryukaeru/icons/kaeru-tools.svg"
    launcher.write_text(desktop_entry(command, icon if (base / "share/ryukaeru/icons/kaeru-tools.svg").is_file() else "ryukaeru"))
    print(f"Installed {launcher}")


def report(panel):
    sections = []
    for title, command in PANELS[panel][1]:
        try:
            p = subprocess.run(command.split(), capture_output=True, text=True,
                               errors="replace", timeout=8, stdin=subprocess.DEVNULL)
            output = "\n".join(s.strip() for s in (p.stdout, p.stderr) if s.strip())
            if not output:
                output = f"No output (exit {p.returncode})"
        except (OSError, subprocess.TimeoutExpired) as exc:
            output = str(exc)
        sections.append(f"{title}\n{output[:16000]}")
    if panel in ("Boot history", "Previous boot", "Desktop"):
        sections.append("Journal access may be limited. Use Full logs to authenticate in Terminal.")
    return "\n\n".join(sections)


def full_logs():
    # Keep privileged reads in the user's terminal. No password handling here.
    return ["kgx", "--", "bash", "-c", """
sudo journalctl --list-boots -n 5 --no-pager
sudo journalctl -b -1 -p err -n 30 --no-pager
sudo journalctl -b -1 -k -p warning -n 24 --no-pager
sudo journalctl -b -u phosh -u seatd -n 30 --no-pager
sudo ls -l /sys/fs/pstore /var/lib/systemd/pstore
read -r -p 'Press Enter to close'
"""]


def main():
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gtk, Adw, Gdk, GLib, Gio

    def activate(app):
        if app.get_active_window():
            app.get_active_window().present()
            return
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        css = Path("/usr/share/ryukaeru/ryukaeru-gtk4.css")
        display = Gdk.Display.get_default()
        if css.is_file() and display is not None:
            provider = Gtk.CssProvider()
            provider.load_from_path(str(css))
            Gtk.StyleContext.add_provider_for_display(
                display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        win = Adw.ApplicationWindow(application=app, title="RyuKaeru Tools")
        win.set_default_size(350, 720)
        layout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        layout.append(Adw.HeaderBar())
        stack = Adw.ViewStack(vexpand=True)
        layout.append(stack)
        layout.append(Adw.ViewSwitcherBar(stack=stack, reveal=True))
        home = Adw.PreferencesPage()
        stack.add_titled_with_icon(home, "home", "Home", "go-home-symbolic")
        page = Adw.PreferencesPage()
        stack.add_titled_with_icon(page, "reports", "Reports", "utilities-system-monitor-symbolic")
        settings = Adw.PreferencesPage()
        stack.add_titled_with_icon(settings, "settings", "Settings", "preferences-system-symbolic")
        toast = Adw.ToastOverlay(child=layout)
        win.set_content(toast)

        status = Adw.PreferencesGroup(title="This phone")
        home.add(status)
        summary = Adw.ActionRow()
        summary.add_prefix(Gtk.Image(icon_name="phone-symbolic"))
        status.add(summary)

        def refresh():
            used = shutil.disk_usage("/")
            summary.set_title(battery_status())
            summary.set_subtitle(f"{used.free / 2**30:.1f} GiB free  ·  {uptime_label()}")
            return True

        refresh()
        timer = GLib.timeout_add_seconds(30, refresh)
        win.connect("close-request", lambda *_: (GLib.source_remove(timer), False)[1])

        def open_app(info):
            try:
                info.launch([], win.get_display().get_app_launch_context())
            except GLib.Error as exc:
                toast.add_toast(Adw.Toast(title=exc.message, use_markup=False))

        def shortcuts(parent, title, entries):
            available = list(installed_shortcuts(entries, Gio.DesktopAppInfo.new))
            if not available:
                return
            section = Adw.PreferencesGroup(title=title)
            parent.add(section)
            grid = Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=8)
            section.add(grid)
            for i, (name, info) in enumerate(available):
                button = Gtk.Button(height_request=80)
                button.add_css_class("card")
                content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                                  valign=Gtk.Align.CENTER)
                icon = Gtk.Image.new_from_gicon(info.get_icon()) if info.get_icon() else Gtk.Image(icon_name="application-x-executable")
                icon.set_pixel_size(36)
                content.append(icon)
                content.append(Gtk.Label(label=name, wrap=True))
                button.set_child(content)
                button.connect("clicked", lambda _, app_info=info: open_app(app_info))
                grid.attach(button, i % 2, i // 2, 1, 1)

        if shutil.which("ryu-app-store"):
            store = Adw.ActionRow(title="App store", subtitle=app_store_subtitle(), activatable=True)
            store.add_prefix(Gtk.Image(icon_name="system-software-install-symbolic", pixel_size=26))
            store.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            store.connect("activated", lambda *_: launch(["ryu-app-store"]))
            status.add(store)
        shortcuts(home, "Everyday", EVERYDAY)
        shortcuts(home, "Workspace", WORKSPACE)
        power = Adw.PreferencesGroup(title="Screen and sleep",
            description="Manual locking stays available. Leaving the screen on uses more battery.")
        settings.add(power)
        session = Gio.Settings.new("org.gnome.desktop.session")
        energy = Gio.Settings.new("org.gnome.settings-daemon.plugins.power")
        delays = [0, 60, 120, 300, 600, 900]
        current = session.get_uint("idle-delay")
        if current not in delays:
            delays.append(current)
        labels = ["Never" if not n else f"{n // 60} min" if n % 60 == 0 else f"{n} sec" for n in delays]
        timeout = Adw.ComboRow(title="Screen timeout", model=Gtk.StringList.new(labels),
                               selected=delays.index(current))
        timeout.connect("notify::selected", lambda row, _: session.set_uint("idle-delay", delays[row.get_selected()]))
        power.add(timeout)
        dim = Adw.SwitchRow(title="Dim when idle")
        energy.bind("idle-dim", dim, "active", Gio.SettingsBindFlags.DEFAULT)
        power.add(dim)
        for source, label in (("battery", "On battery"), ("ac", "While charging")):
            key = f"sleep-inactive-{source}-type"
            values = ["nothing", "suspend"]
            names = ["Stay awake", "Suspend"]
            mode = energy.get_string(key)
            if mode not in values:
                values.append(mode)
                names.append(mode.title())
            row = Adw.ComboRow(title=label, model=Gtk.StringList.new(names), selected=values.index(mode))
            row.connect("notify::selected", lambda r, _, k=key, v=values: energy.set_string(k, v[r.get_selected()]))
            power.add(row)
        if shutil.which("ryu-layout"):
            grid_settings = Adw.PreferencesGroup(title="App grid")
            settings.add(grid_settings)
            def organize(row, action):
                row.set_sensitive(False)
                def done(message):
                    toast.add_toast(Adw.Toast(title=message, use_markup=False))
                    row.set_sensitive(True)
                def worker():
                    try:
                        result = subprocess.run(["ryu-layout", action], text=True,
                            capture_output=True, timeout=20)
                        message = layout_result_message(result)
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        message = str(exc)
                    GLib.idle_add(done, message)
                threading.Thread(target=worker, daemon=True).start()
            for label, detail, action in (
                ("Organize apps", "Rebuild all folders and resume automatic sorting", "apply"),
                ("Restore original grid", "Stop automatic sorting and restore the original layout", "restore"),
            ):
                row = Adw.ActionRow(title=label, subtitle=detail, activatable=True)
                row.add_suffix(Gtk.Image(icon_name="view-grid-symbolic" if action == "apply" else "edit-undo-symbolic"))
                row.connect("activated", organize, action)
                grid_settings.add(row)
        shortcuts(settings, "Device", DEVICE)
        used = shutil.disk_usage("/")
        group = Adw.PreferencesGroup(title="Device diagnostics",
            description=f"{platform.release()} · {used.free // 1048576} MiB free")
        page.add(group)
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=1, max_children_per_line=2)
        group.add(flow)
        result = Adw.PreferencesGroup()
        page.add(result)
        output = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        scroll = Gtk.ScrolledWindow(min_content_height=240, child=output)
        result.add(scroll)
        selected = [None]

        def select(panel):
            token = object()
            selected[0] = token
            result.set_title(panel)
            output.get_buffer().set_text("Reading device status…")
            def show(data):
                if token is selected[0]:
                    output.get_buffer().set_text(data)
                    scroll.get_vadjustment().set_value(0)
            def run():
                GLib.idle_add(show, report(panel))
            threading.Thread(target=run, daemon=True).start()

        for name, (icon, _) in PANELS.items():
            button = Gtk.Button(height_request=56)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.append(Gtk.Image(icon_name=icon))
            box.append(Gtk.Label(label=name, wrap=True))
            button.set_child(box)
            button.connect("clicked", lambda _, key=name: select(key))
            flow.append(button)

        def launch(argv):
            try:
                subprocess.Popen(argv)
            except OSError as exc:
                selected[0] = None
                output.get_buffer().set_text(str(exc))

        def copy():
            buf = output.get_buffer()
            win.get_clipboard().set(buf.get_text(*buf.get_bounds(), True))
            toast.add_toast(Adw.Toast(title="Report copied"))

        actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                              min_children_per_line=1, max_children_per_line=2)
        group.add(actions)
        for label, fn in (("Copy report", copy), ("Full logs", lambda: launch(full_logs())),
                          ("RyuHeart", lambda: launch(["ryu-control"])),
                          ("Terminal", lambda: launch(["kgx"]))):
            btn = Gtk.Button(label=label, height_request=48)
            btn.connect("clicked", lambda _, callback=fn: callback())
            actions.append(btn)
        win.present()
        def switched(*_):
            refresh()
            if stack.get_visible_child_name() == "reports" and selected[0] is None:
                select("Boot history")
        stack.connect("notify::visible-child-name", switched)

    app = Adw.Application(application_id=APP_ID)
    app.connect("activate", activate)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    if sys.argv[1:] == ["--install"]:
        install()
    elif sys.argv[1:] == ["--stage"] and os.environ.get("MMDEBSTRAP_HOOK") == "customize":
        root = Path(os.environ["RYU_STAGE"]).resolve()
        if root == Path("/") or not (root / "etc/debian_version").is_file():
            raise SystemExit("Expected Debian staging tree")
        install(root)
    else:
        sys.exit(main())
