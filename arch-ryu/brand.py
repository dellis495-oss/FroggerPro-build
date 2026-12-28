"""Ryu Arch identity (Arch Linux ARM / Plasma Mobile). Keep ID=archarm intact."""
from pathlib import Path
import os
import shutil
import sys

ASSETS = {
    "kaeru-emblem-512.png": "usr/share/icons/hicolor/512x512/apps/ryukaeru.png",
    "icons/mipmap-xxxhdpi/ic_launcher.png": "usr/share/pixmaps/ryukaeru-heart.png",
    "kaeru-wallpaper-1260x2800.jpg": "usr/share/backgrounds/ryukaeru/mobile.jpg",
}
LAUNCHERS = {
    "ryucontrol": ("RyuHeart", "heart"),
    "kaeruosint": ("Kaeru OSINT", "search"),
    "bootandroid": ("Boot Android", "android"),
}


def release(original):
    # /etc/os-release is normally a symlink. Keep /usr/lib/os-release and ID=archarm intact.
    fields = {
        "PRETTY_NAME": '"Ryu Arch (Arch Linux ARM / Plasma Mobile)"',
        "NAME": '"Ryu Arch"',
        "ID": "archarm",
        "ID_LIKE": "arch",
        "LOGO": "ryukaeru",
        "VARIANT": '"Plasma Mobile"',
        "VARIANT_ID": "ryu-arch-plasma",
    }
    keep = [line for line in original.splitlines() if line.partition("=")[0] not in fields]
    return "\n".join(keep + [f"{k}={v}" for k, v in fields.items()]) + "\n"


def branded(text):
    return text.replace("Ryū KaeruOS", "Ryu Arch").replace("Ryu Linux", "Ryu Arch")


def application(name, text):
    text = branded(text)
    if name == "ryu-control":
        text = text.replace('title="RyuHeart"', 'title="Ryu Arch · RyuHeart"')
        text = text.replace('else "RyūHeart"', 'else "RyuHeart"')
        text = text.replace("Ryu Arch Android 17", "Ryū KaeruOS Android 17").replace("Switch to Ryu Arch Android", "Switch to Ryū KaeruOS Android")
        text = text.replace("RYU LINUX · FROGGERPRO", "Ryu Arch · FroggerPro")
    elif name == "kaeru-osint":
        text = text.replace('title="Kaeru OSINT"', 'title="Ryu Arch · Kaeru OSINT"')
        text = text.replace('title="KaeruOSINT"', 'title="Ryu Arch · Kaeru OSINT"')
    if name != "ryu-pair":
        compile(text, name, "exec")
    return text


def launcher(key, text):
    name, icon = LAUNCHERS[key]
    values = {"Name": name, "Icon": f"/usr/share/ryukaeru/icons/kaeru-{icon}.svg"}
    if key == "bootandroid":
        values["Exec"] = "/usr/bin/ryu-android-confirm"
    if key == "ryucontrol":
        values["Comment"] = "Terminal tabs, device health, roles and privacy"
        values["Categories"] = "System;Security;"
    return "\n".join(
        f"{k}={values[k]}" if (k := line.partition("=")[0]) in values else branded(line)
        for line in text.splitlines()
    ) + "\n"


KDE_GLOBALS = """[General]
ColorScheme=BreezeDark
Name=Ryu Obsidian
accentColorFromWallpaper=false
AccentColor=61,220,132

[Colors:Window]
BackgroundNormal=11,15,20
BackgroundAlternate=18,24,33
ForegroundNormal=230,237,243
ForegroundInactive=139,148,158

[Colors:View]
BackgroundNormal=15,20,27
BackgroundAlternate=22,29,39
ForegroundNormal=230,237,243
ForegroundLink=61,220,132

[Colors:Selection]
BackgroundNormal=61,220,132
ForegroundNormal=11,15,20

[Icons]
Theme=breeze-dark
"""

PLASMA_RC = """[Theme]
name=breeze-dark
"""


def staged_vendor(root):
    if root.resolve() == Path("/") or os.environ.get("ARCH_CUSTOMIZE_HOOK") != "1":
        raise SystemExit("Only available inside the Ryu Arch customization hook")
    vendor = root / "usr/lib/os-release"
    if not vendor.is_file() or "ID=archarm" not in vendor.read_text().splitlines():
        raise SystemExit("Expected staged Arch Linux ARM rootfs (ID=archarm)")
    return vendor


def install(root, assets):
    vendor = staged_vendor(root)
    etc = root / "etc"
    for source, dest in ASSETS.items():
        path = root / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(assets / source, path)
    files = {
        "os-release": release(vendor.read_text()),
        "hostname": "ryu-arch\n",
        "hosts": "127.0.0.1 localhost\n127.0.1.1 ryu-arch\n::1 localhost\n",
        "machine-info": 'PRETTY_HOSTNAME="Ryu Arch · FroggerPro"\nCHASSIS=handset\nICON_NAME=ryukaeru\n'
                        'HARDWARE_VENDOR=Nothing\nHARDWARE_MODEL="Phone (4a) Pro"\n',
        "issue": r"Ryu Arch (Arch Linux ARM / Plasma Mobile)  ·  FroggerPro  ·  \m" + "\n",
        "motd": "Ryu Arch  ·  Arch Linux ARM  ·  Plasma Mobile\n",
    }
    for name, data in files.items():
        dest = etc / name
        if dest.is_symlink():
            dest.unlink()
        dest.write_text(data)
    for name in ("ryu-control", "kaeru-osint", "ryu-pair"):
        target = root / "usr/bin" / name
        if target.is_file():
            target.write_text(application(name, target.read_text()))
    for key in LAUNCHERS:
        target = root / f"usr/share/applications/org.froggerpro.{key}.desktop"
        if target.is_file():
            target.write_text(launcher(key, target.read_text()))
    kde_dir = root / "etc/skel/.config"
    kde_dir.mkdir(parents=True, exist_ok=True)
    (kde_dir / "kdeglobals").write_text(KDE_GLOBALS)
    (kde_dir / "plasmarc").write_text(PLASMA_RC)


if __name__ == "__main__":
    assets = Path(os.environ["TOP"]) / "device/nothing/FroggerPro/branding"
    for source in ASSETS:
        if not (assets / source).is_file():
            raise SystemExit(f"Missing Ryu Arch artwork: {source}")
    if sys.argv[1:] != ["--check"]:
        install(Path(sys.argv[1]), assets)
