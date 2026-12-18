"""RyuKaeru identity for the Debian candidate only. Keep upstream IDs stable."""
from pathlib import Path
import os
import shutil
import sys

ASSETS = {
    "kaeru-emblem-512.png": "usr/share/icons/hicolor/512x512/apps/ryukaeru.png",
    "icons/mipmap-xxxhdpi/ic_launcher.png": "usr/share/pixmaps/ryukaeru-heart.png",
    "kaeru-wallpaper-1260x2800.jpg": "usr/share/backgrounds/ryukaeru/mobile.jpg",
}
WALLPAPER = "file:///" + ASSETS["kaeru-wallpaper-1260x2800.jpg"]
LAUNCHERS = {
    "ryucontrol": ("RyuKaeru RyuHeart", "ryukaeru-heart"),
    "kaeruosint": ("RyuKaeru KaeruOSINT", "ryukaeru"),
    "bootandroid": ("RyuKaeru Android (Slot A)", "system-reboot"),
}


def release(original):
    # /etc/os-release is normally a symlink. Leave Debian's vendor file intact.
    fields = {"PRETTY_NAME": '"RyuKaeru Linux 13 (Debian Trixie)"',
              "NAME": '"RyuKaeru Linux"', "LOGO": "ryukaeru",
              "VARIANT": '"Phosh Mobile"', "VARIANT_ID": "phosh"}
    keep = [line for line in original.splitlines() if line.partition("=")[0] not in fields]
    return "\n".join(keep + [f"{k}={v}" for k, v in fields.items()]) + "\n"


def branded(text):
    return text.replace("Ryū KaeruOS", "RyuKaeru").replace("Ryu Linux", "RyuKaeru Linux")


def application(name, text):
    text = branded(text)
    if name == "ryu-control":
        text = text.replace('title="RyuHeart"', 'title="RyuKaeru · RyuHeart"')
        text = text.replace('else "RyūHeart"', 'else "RyuHeart"')
        text = text.replace("RYU LINUX · FROGGERPRO", "RyuKaeru · FroggerPro")
        text = text.replace("hero.append(self.hero_title)", """identity = Gtk.Box(spacing=10)
        icon = Path("/usr/share/ryukaeru/icons/kaeru-heart.svg")
        identity.append(Gtk.Image(file=str(icon), pixel_size=42) if icon.exists() else Gtk.Image(icon_name="ryukaeru", pixel_size=36))
        self.hero_title.set_wrap(True)
        identity.append(self.hero_title)
        hero.append(identity)""")
        if 'icon_name="ryukaeru"' not in text or "RyuKaeru · FroggerPro" not in text:
            raise ValueError("RyuHeart dashboard changed, review branding")
    elif name == "kaeru-osint":
        text = text.replace('title="KaeruOSINT"', 'title="RyuKaeru · KaeruOSINT"')
    if name != "ryu-pair":
        compile(text, name, "exec")
    return text


def launcher(key, text):
    name, icon = LAUNCHERS[key]
    values = {"Name": name, "Icon": icon}
    return "\n".join(f"{k}={values[k]}" if (k := line.partition("=")[0]) in values
                     else branded(line) for line in text.splitlines()) + "\n"


def install(root, assets):
    if root.resolve() == Path("/") or os.environ.get("MMDEBSTRAP_HOOK") != "customize":
        raise SystemExit("Only available inside the Debian customization hook")
    etc = root / "etc"
    if not (etc / "debian_version").read_text().startswith("13"):
        raise SystemExit("Expected staged Debian 13")
    for source, dest in ASSETS.items():
        path = root / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(assets / source, path)
    files = {
        "os-release": release((root / "usr/lib/os-release").read_text()),
        "hostname": "ryukaeru-mobile\n",
        "hosts": "127.0.0.1 localhost\n127.0.1.1 ryukaeru-mobile\n::1 localhost\n",
        "machine-info": 'PRETTY_HOSTNAME="RyuKaeru · FroggerPro"\nCHASSIS=handset\nICON_NAME=ryukaeru\n'
                        'HARDWARE_VENDOR=Nothing\nHARDWARE_MODEL=\"Phone (4a) Pro\"\n',
        "issue": r"RyuKaeru Linux 13  ·  FroggerPro  ·  \m" + "\n",
        "motd": "RyuKaeru Linux 13  ·  Debian ARM64  ·  Phosh\n",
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
show-battery-percentage=true
[org.gnome.Console]
font-scale=0.6
# Leave the power key to Phosh (blank/wake); see nethunter-ryu/brand.py.
[org.gnome.settings-daemon.plugins.media-keys:Phosh]
power-static=['']
[org.gnome.settings-daemon.plugins.power:Phosh]
power-button-action='nothing'
[org.gnome.desktop.background]
picture-uri='{WALLPAPER}'
picture-uri-dark='{WALLPAPER}'
picture-options='zoom'
[org.gnome.desktop.screensaver]
picture-uri='{WALLPAPER}'
picture-options='zoom'
[sm.puri.phosh]
favorites=['org.froggerpro.ryucontrol.desktop', 'org.froggerpro.ryukaeru.tools.desktop', 'org.gnome.Console.desktop', 'org.gnome.Nautilus.desktop', 'org.gnome.Settings.desktop']
""")


if __name__ == "__main__":
    assets = Path(os.environ["TOP"]) / "device/nothing/FroggerPro/branding"
    for source in ASSETS:
        if not (assets / source).is_file():
            raise SystemExit(f"Missing RyuKaeru artwork: {source}")
    if sys.argv[1:] != ["--check"]:
        install(Path(sys.argv[1]), assets)
