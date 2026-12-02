#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# One-shot FroggerPro boot/subsystem diagnostics.
# Run with: sudo bash frogger-build/pull-boot-logs.sh
# Stops usbguard only for the capture, then restarts it.
set -u
ADB=/home/tek/Downloads/flash_20261117_182800/platform-tools/adb
OUT=/mnt/frogger/FroggerPro/frogger-build/boot-diag-$(date +%Y%m%d-%H%M%S)
mkdir -p "$OUT"

echo "### stopping usbguard for capture ###"
systemctl stop usbguard

echo "### waiting for adb (tap 'Allow USB debugging' on the phone if prompted) ###"
"$ADB" kill-server 2>/dev/null; "$ADB" start-server 2>/dev/null
for i in $(seq 1 18); do
  sleep 5
  st=$("$ADB" get-state 2>/dev/null)
  [ "$st" = "device" ] && { echo "adb up"; break; }
  [ "$st" = "unauthorized" ] && echo "  -> phone shows 'Allow USB debugging?' dialog: tap Allow"
  echo "  ...$((i*5))s state=${st:-none}"
done

echo "### capturing ###"
"$ADB" shell getprop sys.boot_completed            > "$OUT/boot_completed.txt" 2>&1
"$ADB" shell getprop                                > "$OUT/getprop.txt"        2>&1
"$ADB" logcat -b all -d                             > "$OUT/logcat.txt"         2>&1
"$ADB" shell su -c dmesg 2>/dev/null                > "$OUT/dmesg.txt"
[ -s "$OUT/dmesg.txt" ] || "$ADB" shell dmesg       > "$OUT/dmesg.txt"          2>&1
# subsystem quick-state
"$ADB" shell dumpsys wifi            > "$OUT/wifi.txt"        2>&1
"$ADB" shell dumpsys bluetooth_manager > "$OUT/bluetooth.txt" 2>&1
"$ADB" shell dumpsys telephony.registry > "$OUT/telephony.txt" 2>&1
"$ADB" shell dumpsys fingerprint     > "$OUT/fingerprint.txt" 2>&1
"$ADB" shell dumpsys face            > "$OUT/face.txt"        2>&1
"$ADB" shell ls -l /vendor/firmware  > "$OUT/vendor_firmware_ls.txt" 2>&1
"$ADB" shell 'ls -l /vendor/firmware_mnt/image 2>/dev/null; ls -l /vendor/dsp 2>/dev/null; ls -l /vendor/bt_firmware 2>/dev/null' > "$OUT/fw_partitions_ls.txt" 2>&1

echo "### restarting usbguard ###"
systemctl start usbguard

echo "### DONE. Logs saved under: $OUT"
ls -la "$OUT"
