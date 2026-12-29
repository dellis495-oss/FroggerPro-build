"""RyuKaeru NetHunter Pro identity (Kali Rolling). Keep ID=kali intact."""
from pathlib import Path
import os
import shutil
import sys

ASSETS = {
    "kaeru-emblem-512.png": "usr/share/icons/hicolor/512x512/apps/ryukaeru.png",
    "icons/mipmap-xxxhdpi/ic_launcher.png": "usr/share/pixmaps/ryukaeru-heart.png",
}
WALLPAPER_SRC = Path(__file__).resolve().parent / "mobile/ryu-nethunter-wall.jpg"
WALLPAPER_DEST = "usr/share/backgrounds/ryukaeru/mobile.jpg"
WALLPAPER = "file:///" + WALLPAPER_DEST
LAUNCHERS = {
    "ryucontrol": ("RyuHeart", "heart"),
    "kaeruosint": ("Kaeru OSINT", "search"),
    "bootandroid": ("Boot Android", "android"),
}


def release(original):
    # /etc/os-release is normally a symlink. Leave Kali's vendor file intact.
    fields = {
        "PRETTY_NAME": '"RyuKaeru NetHunter Pro (Kali Rolling)"',
        "NAME": '"RyuKaeru NetHunter Pro"',
        "LOGO": "ryukaeru",
        "VARIANT": '"NetHunter Pro Mobile"',
        "VARIANT_ID": "nethunter-phosh",
    }
    keep = [line for line in original.splitlines() if line.partition("=")[0] not in fields]
    return "\n".join(keep + [f"{k}={v}" for k, v in fields.items()]) + "\n"


def branded(text):
    return text.replace("Ryū KaeruOS", "RyuKaeru").replace("Ryu Linux", "RyuKaeru NetHunter Pro")


def application(name, text):
    text = branded(text)
    if name == "ryu-control":
        text = text.replace('title="RyuHeart"', 'title="RyuKaeru · RyuHeart"')
        text = text.replace('else "RyūHeart"', 'else "RyuHeart"')
        text = text.replace("RYU LINUX · FROGGERPRO", "RyuKaeru NetHunter Pro · FroggerPro")
        text = text.replace("hero.append(self.hero_title)", """identity = Gtk.Box(spacing=10)
        icon = Path("/usr/share/ryukaeru/icons/kaeru-heart.svg")
        identity.append(Gtk.Image(file=str(icon), pixel_size=42) if icon.exists() else Gtk.Image(icon_name="ryukaeru", pixel_size=36))
        self.hero_title.set_wrap(True)
        identity.append(self.hero_title)
        hero.append(identity)""")
        if 'icon_name="ryukaeru"' not in text or "RyuKaeru NetHunter Pro · FroggerPro" not in text:
            raise ValueError("RyuHeart dashboard changed, review branding")
    elif name == "kaeru-osint":
        text = text.replace('title="Kaeru OSINT"', 'title="RyuKaeru · Kaeru OSINT"')
        text = text.replace('title="KaeruOSINT"', 'title="RyuKaeru · Kaeru OSINT"')
    if name != "ryu-pair":
        compile(text, name, "exec")
    return text


def launcher(key, text):
    name, icon = LAUNCHERS[key]
    values = {"Name": name, "Icon": f"/usr/share/ryukaeru/icons/kaeru-{icon}.svg"}
    if key == "bootandroid":
        values["Exec"] = "/usr/bin/ryu-android-confirm"
    if key == "ryucontrol":
        values["Comment"] = "Terminal tabs, device health, backups and privacy"
        values["Categories"] = "System;Security;"
    result = "\n".join(f"{k}={values[k]}" if (k := line.partition("=")[0]) in values
                     else branded(line) for line in text.splitlines()) + "\n"
    if key == "ryucontrol":
        result += """Actions=console;health;backup;offline;

[Desktop Action console]
Name=Terminal tabs
Exec=/usr/bin/ryu-control console

[Desktop Action health]
Name=Device health
Exec=/usr/bin/ryu-control health

[Desktop Action backup]
Name=Backups
Exec=/usr/bin/ryu-control backup

[Desktop Action offline]
Name=Offline tools
Exec=/usr/bin/ryu-control offline
"""
    return result


PLAIN_SCHEMA = """# FroggerPro hardware settings only. Kali's own look is left alone.
[org.gnome.Console]
font-scale=0.6
# Phosh handles the power key, once gsd-media-keys stops grabbing it.
[org.gnome.settings-daemon.plugins.media-keys:Phosh]
power-static=['']
[org.gnome.desktop.session:Phosh]
idle-delay=120
[org.gnome.desktop.screensaver:Phosh]
lock-enabled=true
lock-delay=0
[org.gnome.settings-daemon.plugins.power:Phosh]
power-button-action='nothing'
idle-dim=false
ambient-enabled=false
sleep-inactive-ac-type='nothing'
sleep-inactive-battery-type='nothing'
"""


def staged_vendor(root):
    if root.resolve() == Path("/") or os.environ.get("MMDEBSTRAP_HOOK") != "customize":
        raise SystemExit("Only available inside the NetHunter Pro customization hook")
    vendor = root / "usr/lib/os-release"
    if not vendor.is_file() or "ID=kali" not in vendor.read_text().splitlines():
        raise SystemExit("Expected staged Kali Rolling rootfs (ID=kali)")
    return vendor


def install_plain(root):
    """Stock NetHunter Pro identity: upstream's hostname, Kali's os-release, issue and motd."""
    staged_vendor(root)
    (root / "etc/hostname").write_text("kali\n")
    (root / "etc/hosts").write_text("127.0.0.1 localhost\n127.0.1.1 kali\n::1 localhost\n")
    (root / "etc/machine-info").write_text(
        'CHASSIS=handset\nHARDWARE_VENDOR=Nothing\nHARDWARE_MODEL="Phone (4a) Pro"\n')
    (root / "usr/share/glib-2.0/schemas/99_froggerpro.gschema.override").write_text(PLAIN_SCHEMA)


def install(root, assets):
    vendor = staged_vendor(root)
    etc = root / "etc"
    for source, dest in ASSETS.items():
        path = root / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(assets / source, path)
    if WALLPAPER_SRC.is_file():
        wall_dest = root / WALLPAPER_DEST
        wall_dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(WALLPAPER_SRC, wall_dest)
    else:
        raise SystemExit(f"Missing NetHunter wallpaper: {WALLPAPER_SRC}")
    files = {
        "os-release": release(vendor.read_text()),
        "hostname": "ryukaeru-nethunter\n",
        "hosts": "127.0.0.1 localhost\n127.0.1.1 ryukaeru-nethunter\n::1 localhost\n",
        "machine-info": 'PRETTY_HOSTNAME="RyuKaeru NetHunter Pro · FroggerPro"\nCHASSIS=handset\nICON_NAME=ryukaeru\n'
                        'HARDWARE_VENDOR=Nothing\nHARDWARE_MODEL=\"Phone (4a) Pro\"\n',
        "issue": r"RyuKaeru NetHunter Pro (Kali Rolling)  ·  FroggerPro  ·  \m" + "\n",
        "motd": "RyuKaeru NetHunter Pro  ·  Kali Rolling ARM64  ·  Phosh\n",
    }
    for name, data in files.items():
        dest = etc / name
        if dest.is_symlink():
            dest.unlink()
        dest.write_text(data)
    for name in ("ryu-control", "kaeru-osint", "ryu-pair"):
        target = root / "usr/bin" / name
        target.write_text(application(name, target.read_text()))
    for key in LAUNCHERS:
        target = root / f"usr/share/applications/org.froggerpro.{key}.desktop"
        target.write_text(launcher(key, target.read_text()))
    schema = root / "usr/share/glib-2.0/schemas/99_ryukaeru.gschema.override"
    schema.write_text(f"""[org.gnome.desktop.interface]
color-scheme='prefer-dark'
accent-color='green'
show-battery-percentage=true
[org.gnome.Console]
font-scale=0.6
# Phosh blanks/wakes on the power key itself, and claims it only if gsd-media-keys
# has not grabbed XF86PowerOff first (2026-12-18: the key did nothing until both were set).
[org.gnome.settings-daemon.plugins.media-keys:Phosh]
power-static=['']
[org.gnome.desktop.background]
picture-uri='{WALLPAPER}'
picture-uri-dark='{WALLPAPER}'
picture-options='zoom'
[org.gnome.desktop.screensaver]
picture-uri='{WALLPAPER}'
picture-options='zoom'
[org.gnome.desktop.session:Phosh]
idle-delay=120
[org.gnome.desktop.screensaver:Phosh]
lock-enabled=true
lock-delay=0
[org.gnome.settings-daemon.plugins.power:Phosh]
power-button-action='nothing'
idle-dim=false
ambient-enabled=false
sleep-inactive-ac-type='nothing'
sleep-inactive-battery-type='nothing'
[mobi.phosh.shell.plugins]
quick-settings=['ryu-android']
[mobi.phosh.shell]
favorites=['org.froggerpro.ryukaeru.tools.desktop', 'org.gnome.Nautilus.desktop', 'org.gnome.Console.desktop', 'mobi.phosh.MobileSettings.desktop', 'org.froggerpro.ryucontrol.desktop', 'nethunter.desktop']
""")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--plain"]:
        install_plain(Path(sys.argv[2]))
        raise SystemExit
    assets = Path(os.environ["TOP"]) / "device/nothing/FroggerPro/branding"
    for source in ASSETS:
        if not (assets / source).is_file():
            raise SystemExit(f"Missing RyuKaeru artwork: {source}")
    if not WALLPAPER_SRC.is_file():
        raise SystemExit(f"Missing NetHunter wallpaper: {WALLPAPER_SRC}")
    if sys.argv[1:] != ["--check"]:
        install(Path(sys.argv[1]), assets)
