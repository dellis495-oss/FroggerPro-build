#!/usr/bin/env python3
"""Local, bounded post-boot report. Never store raw logs, identifiers or account data."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

def read(command):
    try:
        result = subprocess.run(["adb", "shell", command], text=True, capture_output=True, timeout=12)
        return result.stdout.strip() if result.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None

def report():
    data = {key: read("getprop " + prop) for key, prop in {
        "product":"ro.product.device", "version":"ro.kaeru.version", "slot":"ro.boot.slot_suffix",
        "boot_completed":"sys.boot_completed", "boot_reason":"ro.boot.bootreason"}.items()}
    data["battery_percent"] = read("cat /sys/class/power_supply/battery/capacity")
    data["free_kib"] = read("df -k /data | awk 'END {print $4}'")
    data["thermal"] = read("dumpsys thermalservice | grep -m1 'Thermal Status:'")
    data["persistent_log_files"] = read("ls /sys/fs/pstore && echo END")
    files = data["persistent_log_files"]
    data["persistent_log_files"] = len(files.splitlines()) - 1 if files and files.endswith("END") else None
    data["fatal_count"] = read("set -o pipefail; logcat -b crash -d | awk '/FATAL EXCEPTION/{n++} END {print n+0}'")
    data["frames"] = {}
    for pkg in ("com.android.systemui","org.froggerpro.launcher","org.froggerpro.ryuheart"):
        raw = read(f"dumpsys gfxinfo {pkg} | grep -E '^(Total frames rendered|Janky frames:|95th percentile:)'")
        data["frames"][pkg] = dict(re.findall(r"^(Total frames rendered|Janky frames|95th percentile): (\d+)",raw or "", re.M))
    return data

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path)
    args = parser.parse_args()
    data = report()
    if not data["product"]:
        sys.exit("ADB product unavailable. Check USB debugging and recovery state.")
    text = json.dumps(data, indent=2) + "\n"
    if args.output:
        args.output.write_text(text)
    print(text, end="")
