#!/usr/bin/env python3
"""Validate FroggerPro staged kernel modules. --phone adds read-only ADB checks."""
import argparse
import hashlib
import re
import subprocess
from pathlib import Path

TREE = Path(__file__).resolve().parents[1]
BUILTINS = {
    "Android and terminal": "ANDROID_BINDER_IPC ANDROID_BINDERFS UNIX98_PTYS INPUT_EVDEV",
    "USB host and peripherals": "USB_OTG USB_XHCI_HCD USB_DWC3_DUAL_ROLE USB_HID USB_STORAGE USB_UAS",
    "Camera and audio": "VIDEO_DEV USB_VIDEO_CLASS SND SND_PCM SND_USB_AUDIO",
    "Storage and Linux environments": "EXT4_FS F2FS_FS EXFAT_FS VFAT_FS FUSE_FS BLK_DEV_LOOP BLK_DEV_DM DM_CRYPT OVERLAY_FS",
    "Networking and VPN": "INET IPV6 TUN WIREGUARD NETFILTER NETFILTER_XT_MATCH_OWNER",
}
MODULES = {
    "Display and GPU": "msm_drm msm_kgsl",
    "Camera and video": "camera msm_video",
    "Voice and audio": "q6_dlkm machine_dlkm",
    "Fingerprint, sensors, Glyph and battery": "goodix_fp qti_qmi_sensor_v2 leds-aw20144 qti_battery_charger",
    "Wi-Fi, Bluetooth and NFC": "qca_cld3_qca6750 cfg80211 bluetooth btpower stm_nfc_i2c",
    "OTG serial": "usbserial cdc-acm ftdi_sio cp210x ch341 pl2303",
    "USB network": "usbnet r8152 ax88179_178a cdc_ether cdc_ncm",
    "NTFS": "ntfs3",
    "Optional kernel DVB and tuners": "dvb-core dvb_usb_v2 dvb-usb-rtl28xxu rtl2832 rtl2832_sdr r820t e4000 fc0012 fc0013 fc2580",
}

def audit(out, phone=False):
    obj = out / "obj/KERNEL_OBJ"
    config = (obj / ".config").read_bytes()
    release = (obj / "include/config/kernel.release").read_text().strip()
    print("Kernel", release)
    errors = []
    flags = set(config.splitlines())
    for label, names in BUILTINS.items():
        missing = [n for n in names.split() if f"CONFIG_{n}=y".encode() not in flags]
        if missing:
            errors.append(f"{label}: missing built-ins {missing}")
    modules = {}
    deps = {}
    for part in ("system_dlkm", "vendor_dlkm", "vendor_ramdisk"):
        folder = out / part / "lib/modules"
        names = set()
        for module in folder.glob("*.ko"):
            path = "/" + str(module.relative_to(out / part if part == "vendor_ramdisk" else out))
            modules[path] = module.stem
            names.add(module.stem.replace("-", "_"))
            tag = re.search(rb"\x00vermagic=([^ ]+) ", module.read_bytes())
            if not tag or tag[1] != release.encode():
                errors.append(f"{path}: release mismatch")
        print(part, len(names), "module names")
        if not names:
            errors.append(f"{part}: empty module directory")
        for line in (folder / "modules.load").read_text().splitlines():
            name = line.partition("#")[0].strip().removesuffix(".ko").replace("-", "_")
            if name and name not in names:
                errors.append(f"{part}: missing startup module {name}")
        for line in (folder / "modules.dep").read_text().splitlines():
            name, _, required = line.partition(":")
            deps[name] = required.split()
    for name in set(modules) ^ set(deps):
        errors.append(f"module index mismatch: {name}")
    for name, required in deps.items():
        for dep in required:
            if dep not in modules:
                errors.append(f"{name}: missing dependency {dep}")
    installed = set(modules.values())
    for label, names in MODULES.items():
        missing = set(names.split()) - installed
        if missing:
            errors.append(f"{label}: missing {sorted(missing)}")
    if phone:
        def shell(command):
            return subprocess.check_output(["adb", "shell", command], text=True, timeout=20).strip()
        if shell("getprop ro.product.device") != "FroggerPro":
            raise SystemExit("Select the FroggerPro device with ANDROID_SERIAL")
        if shell("uname -r") != release:
            errors.append("running kernel release differs")
        if shell("zcat /proc/config.gz | sha256sum").split()[0] != hashlib.sha256(config).hexdigest():
            errors.append("running configuration differs")
        loaded = {line.split()[0] for line in shell("cat /proc/modules").splitlines() if line.strip()}
        absent = loaded - {name.replace("-", "_") for name in installed}
        print(len(loaded), "running modules compared with the build")
        if not loaded or absent:
            errors.append(f"loaded module inventory empty or unmatched: {sorted(absent)}")
        active = set(shell("ls /sys/module").split())
        for label, names in MODULES.items():
            off = [n for n in names.split() if n.replace("-", "_") not in active]
            if off:
                print(label, "inactive:", ", ".join(off))
                if label not in ("Optional kernel DVB and tuners", "OTG serial", "USB network", "NTFS"):
                    errors.append(f"{label}: inactive {off}")
        if "android.hardware.usb.host" not in shell("pm list features"):
            errors.append("USB host feature not advertised")
        if not shell("pm path org.froggerpro.sdr").startswith("package:"):
            errors.append("KaeruSDR missing")
        handler = shell("cmd package resolve-activity --brief -a android.intent.action.VIEW -p marto.rtl_tcp_andro -d 'iqsrc://-a 127.0.0.1 -p 1234 -s 2048000'")
        if "marto.rtl_tcp_andro/" not in handler:
            errors.append("missing local RTL-SDR driver or iqsrc handler")
        else:
            print("SDR handler", handler.splitlines()[-1])
    for error in errors:
        print("FAIL", error)
    print(len(modules), "module files checked,", len(errors), "errors")
    return bool(errors)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=TREE/"out/target/product/FroggerPro")
    parser.add_argument("--phone", action="store_true")
    args = parser.parse_args()
    raise SystemExit(audit(args.out, args.phone))
