#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Build, fetch, and install AERA Recovery plugins (official AERA-Plugins + custom Ryū KaeruOS).
#
#   frogger-build/aera-plugins.sh build              # compile + pack all 4 Ryū KaeruOS .aerap plugins,
#                                                    # then stage them as ROM prebuilts (see step_stage)
#   frogger-build/aera-plugins.sh stage              # re-stage the last build as ROM prebuilts only
#   frogger-build/aera-plugins.sh fetch [core|all|id...] # download & verify official AERA plugins
#   frogger-build/aera-plugins.sh install            # push fetched official + built Ryū plugins via ADB
#   frogger-build/aera-plugins.sh all                # build + fetch core + install (if phone connected)
#
# Official plugins preserve plugin.json.sig so AERA recognizes them as Official and checks updates.
# Custom Ryū KaeruOS plugins are static ARM64 Host API v2 binaries packed in AERAWEB1 runtime.xz.
set -euo pipefail

# Repo root = the directory above frogger-build/ (the old fixed /mnt/frogger/FroggerPro path is gone).
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PDIR="$ROOT/frogger-build/aera-plugins"
DIST="$PDIR/dist"
# Built plugins are copied here so the ROM ships them in /system_ext/etc/aera-plugins.
ROM_PREBUILT="$ROOT/device/nothing/FroggerPro/aera-plugins/prebuilt"
OFFICIAL="$PDIR/official"
CATALOG_URL="https://raw.githubusercontent.com/AERA-Plugins/registry/main/catalog.json"

CORE_OFFICIAL=(
    mirror
    sysinfo
    settings-backup
    appvault
    storage-benchmark
    gallery
    recorder
    browser
    telegram
    media
    font-jetbrains-mono
    font-space-grotesk
)

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
die() { echo "ERROR: $*" >&2; exit 1; }

find_clangxx() {
    local c
    for c in \
        "$HOME/Android/Sdk/ndk/30.0.16248370/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android34-clang++" \
        "$HOME/Android/Sdk/ndk/29.0.14206865/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android34-clang++" \
        /opt/android-sdk/ndk/*/toolchains/llvm/prebuilt/linux-x86_64/bin/aarch64-linux-android34-clang++; do
        [ -x "$c" ] && { echo "$c"; return 0; }
    done
    return 1
}

# Fallback when no NDK is installed: the Android tree's own clang plus its
# aarch64 musl sysroot. The plugins only use POSIX headers, so a static musl
# binary runs fine in recovery.
CXX_TARGET_FLAGS=()
find_tree_clang() {
    local tree="$ROOT" clang musl
    clang=$(ls -d "$tree"/prebuilts/clang/host/linux-x86/clang-r*/bin/clang++ 2>/dev/null | sort -V | tail -1)
    musl="$tree/prebuilts/build-tools/sysroots/aarch64-unknown-linux-musl"
    [ -x "$clang" ] && [ -f "$musl/lib/libc.a" ] || return 1
    CLANGXX="$clang"
    CXX_TARGET_FLAGS=(--target=aarch64-unknown-linux-musl --sysroot="$musl" -fuse-ld=lld
        --rtlib=compiler-rt -stdlib=libc++ -L"${clang%/bin/clang++}/lib/aarch64-unknown-linux-musl")
}

build_one() {
    local id="$1" name="$2" ver="$3" icon="$4" desc="$5"
    local src="$PDIR/$id/main.cpp"
    local out_dir="$DIST/$id"
    mkdir -p "$out_dir"
    local bin="$out_dir/aera-plugin"
    echo "  compiling $id ($src)"
    "$CLANGXX" "${CXX_TARGET_FLAGS[@]}" -std=c++20 -Os -static -fno-exceptions -fno-rtti -Wall -Wextra -Werror \
        -I"$PDIR/common" "$src" -o "$bin"
    "$STRIP" --strip-all "$bin"

    # Pack into AERA's AERAWEB1 binary container + xz (--check=crc32 for embedded xz_dec)
    # and generate plugin.json + .aerap zip bundle.
    python3 - "$id" "$name" "$ver" "$icon" "$desc" "$bin" "$out_dir" "$DIST/$id.aerap" <<'PY'
import hashlib, json, os, struct, subprocess, sys, zipfile

pid, name, ver, icon, desc, bin_path, out_dir, aerap_path = sys.argv[1:]
elf = open(bin_path, "rb").read()
member_name = b"usr/bin/aera-plugin"

# AERAWEB1 format (bootable/recovery/aeraui/features/browser/runtime.cpp):
#   8B magic "AERAWEB1" + 4B LE member_count
#   per member: 2B LE name_len + 2B LE mode (0755) + 8B LE data_size + name + 0..3B zero pad (4B aligned) + data
raw = bytearray(b"AERAWEB1" + struct.pack("<I", 1))
raw += struct.pack("<HHQ", len(member_name), 0o755, len(elf))
raw += member_name
pad = (4 - len(raw) % 4) % 4
raw += b"\x00" * pad
raw += elf

raw_bytes = bytes(raw)
expanded_size = len(raw_bytes)
expanded_sha256 = hashlib.sha256(raw_bytes).hexdigest()

xz_bytes = subprocess.check_output(["xz", "-9e", "--check=crc32", "-c"], input=raw_bytes)
payload_size = len(xz_bytes)
payload_sha256 = hashlib.sha256(xz_bytes).hexdigest()

payload_path = os.path.join(out_dir, "runtime.xz")
with open(payload_path, "wb") as f:
    f.write(xz_bytes)

manifest = {
    "schema": 1,
    "id": pid,
    "name": name,
    "version": ver,
    "description": desc,
    "type": "ui-runtime",
    "entry": "main",
    "min_host_api": 2,
    "protocol_version": 2,
    "executable": "usr/bin/aera-plugin",
    "icon": icon,
    "payload": "runtime.xz",
    "payload_size": payload_size,
    "payload_sha256": payload_sha256,
    "expanded_size": expanded_size,
    "expanded_sha256": expanded_sha256,
    "member_count": 1,
    "permissions": ["display", "touch-input"],
}
manifest_bytes = (json.dumps(manifest, indent=2) + "\n").encode("utf-8")
manifest_path = os.path.join(out_dir, "plugin.json")
with open(manifest_path, "wb") as f:
    f.write(manifest_bytes)

with zipfile.ZipFile(aerap_path, "w", zipfile.ZIP_STORED) as z:
    z.writestr("plugin.json", manifest_bytes)
    z.writestr("runtime.xz", xz_bytes)

os.remove(bin_path)
print(f"  packed {pid}: ELF {len(elf)//1024} KiB -> runtime.xz {payload_size//1024} KiB -> {os.path.basename(aerap_path)}")
PY
}

step_build() {
    say "Building Ryū KaeruOS AERA Host API 2 plugins"
    if ! CLANGXX=$(find_clangxx); then
        find_tree_clang || die "no NDK aarch64-linux-android34-clang++ and no in-tree clang + musl sysroot found"
        echo "  no NDK found; using in-tree $(basename "$(dirname "$(dirname "$CLANGXX")")") + musl sysroot"
    fi
    STRIP="$(dirname "$CLANGXX")/llvm-strip"
    [ -x "$STRIP" ] || STRIP=llvm-strip
    mkdir -p "$DIST"

    build_one \
        "kaeru-chroots" \
        "Ryū Chroots" \
        "1.0.0" \
        "storage" \
        "Offline ext4 e2fsck, permission repair, and backup/restore for Kali, BlackArch, Parrot & Alpine chroot images."

    build_one \
        "kaeru-rescue" \
        "Ryū Rescue" \
        "1.0.0" \
        "settings" \
        "Bootloop rescue, KernelSU-Next module Safe Mode toggle, and pstore/lastkmsg log export."

    build_one \
        "kaeru-hwcheck" \
        "Ryū Hardware" \
        "1.0.0" \
        "network" \
        "Inspect recovery Wi-Fi, USB peripherals, USB-serial bridges, gadget state, battery, and storage."

    build_one \
        "kaeru-security" \
        "Ryū Security" \
        "1.0.0" \
        "settings" \
        "Offline boot/vbmeta SHA-256 integrity verification, LUKS2 vault status, and recovery-side lockdown."

    step_stage
}

# Copy the built Ryū plugins into the device tree and regenerate their Android.bp. The ROM
# installs them in /system_ext/etc/aera-plugins, and kaeru-aera-plugins-sync copies them into
# /sdcard/AERA/plugins (where AERA loads plugins from) after a clean flash or an OTA.
step_stage() {
    say "Staging Ryū KaeruOS plugins as ROM prebuilts ($ROM_PREBUILT)"
    rm -rf "$ROM_PREBUILT"
    mkdir -p "$ROM_PREBUILT"
    # One prebuilt_etc per plugin: prebuilt_etc stages each source under its basename, so a
    # single module with several plugin.json files makes duplicate ninja outputs.
    local modules="" required="" id d
    for d in "$DIST"/kaeru-*/; do
        id=$(basename "$d")
        [ -f "$d/plugin.json" ] && [ -f "$d/runtime.xz" ] || die "$id is missing plugin.json or runtime.xz"
        mkdir -p "$ROM_PREBUILT/$id"
        cp "$d/plugin.json" "$d/runtime.xz" "$ROM_PREBUILT/$id/"
        modules+="
prebuilt_etc {
    name: \"kaeru_aera_plugin_${id#kaeru-}\",
    system_ext_specific: true,
    relative_install_path: \"aera-plugins/$id\",
    srcs: [
        \"$id/plugin.json\",
        \"$id/runtime.xz\",
    ],
}
"
        required+="        \"kaeru_aera_plugin_${id#kaeru-}\",
"
        echo "  staged $id"
    done
    printf '%s' "// Generated by frogger-build/aera-plugins.sh build; do not edit by hand.
// SPDX-License-Identifier: Apache-2.0
// Ryū KaeruOS AERA recovery plugins, installed to /system_ext/etc/aera-plugins/<id>/.

phony {
    name: \"kaeru_aera_plugins\",
    required: [
$required    ],
}
$modules" > "$ROM_PREBUILT/Android.bp"
}

step_fetch() {
    shift || true
    local wanted=("$@")
    if [ "${#wanted[@]}" -eq 0 ] || [ "${wanted[0]}" = "core" ]; then
        wanted=("${CORE_OFFICIAL[@]}")
    fi
    say "Fetching & verifying official AERA plugins (${wanted[*]})"
    mkdir -p "$OFFICIAL"
    python3 - "$CATALOG_URL" "$OFFICIAL" "${wanted[@]}" <<'PY'
import hashlib, json, os, sys, urllib.request

catalog_url, out_root = sys.argv[1], sys.argv[2]
wanted = sys.argv[3:]
catalog = json.loads(urllib.request.urlopen(catalog_url, timeout=20).read())
by_id = {p["id"]: p for p in catalog.get("plugins", [])}

if wanted == ["all"]:
    targets = list(by_id.keys())
else:
    targets = wanted

for pid in targets:
    entry = by_id.get(pid)
    if not entry:
        print(f"  WARNING: unknown official plugin '{pid}', skipping")
        continue
    pdir = os.path.join(out_root, pid)
    os.makedirs(pdir, exist_ok=True)
    m_bytes = urllib.request.urlopen(entry["manifest_url"], timeout=20).read()
    sig_bytes = urllib.request.urlopen(entry["signature_url"], timeout=20).read()
    m = json.loads(m_bytes)
    payload_name = m.get("payload", "payload.bin")
    payload_path = os.path.join(pdir, payload_name)
    want_sha = m["payload_sha256"].lower()
    want_sz = int(m["payload_size"])

    need_dl = True
    if os.path.isfile(payload_path) and os.path.getsize(payload_path) == want_sz:
        h = hashlib.sha256(open(payload_path, "rb").read()).hexdigest()
        if h == want_sha:
            need_dl = False
            print(f"  cached {pid} ({m['version']}, {want_sz/1024:.0f} KiB) [SHA-256 OK]")
    if need_dl:
        print(f"  downloading {pid} ({m['version']}, {want_sz/1024:.0f} KiB)...")
        data = urllib.request.urlopen(m["payload_url"], timeout=120).read()
        if len(data) != want_sz or hashlib.sha256(data).hexdigest() != want_sha:
            raise SystemExit(f"SHA-256/size mismatch for {pid}")
        with open(payload_path, "wb") as f:
            f.write(data)
    with open(os.path.join(pdir, "plugin.json"), "wb") as f:
        f.write(m_bytes)
    with open(os.path.join(pdir, "plugin.json.sig"), "wb") as f:
        f.write(sig_bytes)
PY
}

step_install() {
    say "Installing AERA plugins to phone (/sdcard/AERA/plugins)"
    local state
    state=$(adb get-state 2>/dev/null || true)
    [ "$state" = device ] || [ "$state" = recovery ] || die "phone not connected over adb (Android or AERA recovery)"
    adb shell 'mkdir -p /sdcard/AERA/plugins /sdcard/AERA/packages'

    local count=0
    if [ -d "$OFFICIAL" ]; then
        for d in "$OFFICIAL"/*; do
            [ -f "$d/plugin.json" ] || continue
            local id; id=$(basename "$d")
            echo "  pushing official: $id"
            adb shell "rm -rf /sdcard/AERA/plugins/$id && mkdir -p /sdcard/AERA/plugins/$id"
            adb push "$d/." "/sdcard/AERA/plugins/$id/" >/dev/null
            count=$((count + 1))
        done
    fi
    if [ -d "$DIST" ]; then
        for d in "$DIST"/kaeru-*; do
            [ -d "$d" ] && [ -f "$d/plugin.json" ] || continue
            local id; id=$(basename "$d")
            echo "  pushing Ryū KaeruOS: $id"
            adb shell "rm -rf /sdcard/AERA/plugins/$id && mkdir -p /sdcard/AERA/plugins/$id"
            adb push "$d/." "/sdcard/AERA/plugins/$id/" >/dev/null
            [ -f "$DIST/$id.aerap" ] && adb push "$DIST/$id.aerap" "/sdcard/AERA/packages/$id.aerap" >/dev/null
            count=$((count + 1))
        done
    fi
    echo "Installed $count plugins into /sdcard/AERA/plugins/ (and .aerap bundles in /sdcard/AERA/packages/)."
    echo "Reboot to AERA recovery to see them in the Plugin Manager / Home grid."
}

case "${1:-}" in
    build) step_build ;;
    stage) step_stage ;;
    fetch) step_fetch "$@" ;;
    install) step_install ;;
    all) step_build; step_fetch fetch core; step_install ;;
    *) sed -n '2,12p' "$0"; exit 2 ;;
esac
