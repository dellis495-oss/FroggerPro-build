#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Build, align, sign, and verify ALL 25 standalone Kaeru Suite APKs for any ARM64 Android phone
# (each with its own `.standalone` package ID and dedicated standalone signing key — never the
# ROM releasekey and never the public AOSP testkey):
#
#   - RyuHeart          (org.froggerpro.ryuheart.standalone)
#   - KaeruFiles        (org.froggerpro.files.standalone)
#   - KaeruDolphy       (org.froggerpro.dolphy.standalone)
#   - KaeruOSINT        (org.froggerpro.osint.standalone)
#   - KaeruPrivacyAudit (org.froggerpro.privacyaudit.standalone)
#   - KaeruRecon        (org.froggerpro.recon.standalone)
#   - KaeruKeyboard     (org.froggerpro.keyboard.standalone)
#   - KaeruCamera       (org.froggerpro.camera.standalone)
#   - KaeruQR           (org.froggerpro.qr.standalone)
#   - KaeruLauncher     (org.froggerpro.launcher.standalone)
#   - KaeruPass         (org.froggerpro.pass.standalone)
#   - KaeruNotes        (org.froggerpro.notes.standalone)
#   - KaeruNet          (org.froggerpro.net.standalone)
#   - KaeruDrop         (org.froggerpro.drop.standalone)
#   - KaeruVoice        (org.froggerpro.voice.standalone)
#   - KaeruSDR          (org.froggerpro.sdr.standalone)
#   - Crybaby           (org.froggerpro.assistant.standalone, file name KaeruAssistant)
#   - KaeruBrowser      (org.froggerpro.browser.standalone)
#   - KaeruCalculator   (org.froggerpro.calculator.standalone)
#   - KaeruGallery      (org.froggerpro.gallery.standalone)
#   - KaeruVeil         (org.froggerpro.veil.standalone)
#   - KaeruMessages     (org.froggerpro.messages.standalone)
#   - KaeruOnion        (org.froggerpro.onion.standalone)
#   - KaeruEcho         (org.froggerpro.echo.standalone)
#   - KaeruContacts     (org.froggerpro.contacts.standalone)
#   - KaeruPhone        (org.froggerpro.phone.standalone)
#   - KaeruClock        (org.froggerpro.clock.standalone)
#
# Usage:
#   frogger-build/build-standalone-apps.sh [version] [--repack] [--variant user|userdebug] [--out-dir DIR]
#
# Output (kept outside AOSP out/ so ROM cleans never wipe standalone APKs, while reusing out/ Soong cache):
#   out-standalone/<App>-v<version>-arm64.apk (+ .sha256, SHA256SUMS, latest.json)

set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
VER="1.0"
REPACK=0
VARIANT=""
ONLY="" # test builds: comma separated app folders; writes no release index
APK_OUT_DIR="${STANDALONE_OUT_DIR:-$ROOT/out-standalone}"

while [ $# -gt 0 ]; do
    case "$1" in
        --repack) REPACK=1 ;;
        --only) ONLY="${2:?--only requires app names}"; shift ;;
        --only=*) ONLY="${1#*=}" ;;
        --variant) VARIANT="${2:?--variant requires user or userdebug}"; shift ;;
        --variant=*) VARIANT="${1#*=}" ;;
        --out-dir) APK_OUT_DIR="${2:?--out-dir requires a path}"; shift ;;
        --out-dir=*) APK_OUT_DIR="${1#*=}" ;;
        *) VER="$1" ;;
    esac
    shift
done

wanted() { [ -z "$ONLY" ] || [[ ",$ONLY," == *",$1,"* ]]; }
if [ -n "$ONLY" ]; then
    IFS=, read -ra only_list <<<"$ONLY"
    for app in "${only_list[@]}"; do
        [ -n "$app" ] && [ -f "$ROOT/device/nothing/FroggerPro/apps/$app/Android.bp" ] || { echo "ERROR: --only: no app '$app'" >&2; exit 1; }
    done
fi

mkdir -p "$APK_OUT_DIR"

# Preserve existing TARGET_BUILD_VARIANT so AOSP never triggers installclean
if [ -z "$VARIANT" ]; then
    PREV_CFG="$ROOT/out/target/product/FroggerPro/previous_build_config.mk"
    if [ -f "$PREV_CFG" ]; then
        VARIANT="$(sed -n 's/^PREVIOUS_BUILD_CONFIG[[:space:]]*:=[[:space:]]*ryukaeruos_FroggerPro-\([a-z]*\).*/\1/p' "$PREV_CFG" | head -n1)"
    fi
    VARIANT="${VARIANT:-user}"
fi

if [ "$REPACK" -eq 0 ]; then
    # Verify RyuHeart bundled chroot/security symlinks are intact
    for f in "$ROOT/device/nothing/FroggerPro/apps/RyuHeart/assets/scripts/"*; do
        [ -r "$f" ] || { echo "Broken asset link: $f" >&2; exit 1; }
    done

    echo "== Building ${ONLY:-all 25} standalone Kaeru Suite APKs (variant: $VARIANT, out: $APK_OUT_DIR)"
    (
        cd "$ROOT"
        unset -f grep || true
        if [ -x /usr/bin/ccache ]; then
            export USE_CCACHE="${USE_CCACHE:-1}"
            export CCACHE_EXEC="${CCACHE_EXEC:-/usr/bin/ccache}"
        fi
        export RELEASE_TYPE="${RELEASE_TYPE:-RELEASE}"
        export FROGGER_RECOVERY=ryu
        export FROGGER_GAPPS="${FROGGER_GAPPS:-sandboxed}"
        set +u
        # shellcheck disable=SC1091
        source build/envsetup.sh
        lunch ryukaeruos_FroggerPro-cp2a-"$VARIANT"
        set -u
        build_cmd=(m
            RyuHeartStandalone
            KaeruFilesStandalone
            KaeruDolphyStandalone
            KaeruOSINTStandalone
            KaeruPrivacyAuditStandalone
            KaeruReconStandalone
            KaeruKeyboardStandalone
            KaeruCameraStandalone
            KaeruQRStandalone
            KaeruLauncherStandalone
            KaeruPassStandalone
            KaeruNotesStandalone
            KaeruNetStandalone
            KaeruDropStandalone
            KaeruVoiceStandalone
            KaeruSDRStandalone
            KaeruAssistantStandalone
            KaeruBrowserStandalone
            KaeruCalculatorStandalone
            KaeruGalleryStandalone
            KaeruMessagesStandalone
            KaeruContactsStandalone
            KaeruPhoneStandalone
            KaeruClockStandalone
            KaeruVeilStandalone
            KaeruOnionStandalone
            KaeruEchoStandalone
        )
        if [ -n "$ONLY" ]; then
            build_cmd=(m)
            for app in "${only_list[@]}"; do build_cmd+=("${app}Standalone"); done
        fi
        if [ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ] && systemd-run --user --scope --quiet --collect true 2>/dev/null; then
            ./frogger-build/mem-limit.sh "${build_cmd[@]}"
        else
            "${build_cmd[@]}"
        fi
    )
fi

TOTAL_APPS=27

# 1. Pack & sign RyuHeart (includes JNI libtermux + PRoot/XZ .so injection)
echo
echo "== [1/${TOTAL_APPS}] Packing & signing RyuHeart v${VER}"
! wanted RyuHeart || "$ROOT/frogger-build/build-standalone-ryuheart.sh" "$VER" --repack --variant "$VARIANT" --out-dir "$APK_OUT_DIR"

ZIPALIGN="$(command -v zipalign || echo "$ROOT/out/host/linux-x86/bin/zipalign")"
APKSIGNER="$(command -v apksigner || echo "$ROOT/out/host/linux-x86/bin/apksigner")"
AAPT2="$(command -v aapt2 || echo "$ROOT/out/host/linux-x86/bin/aapt2")"
KEY_PK8="${RYUHEART_KEY_PK8:-$ROOT/.android-certs/ryuheart-standalone.pk8}"
KEY_PEM="${RYUHEART_KEY_PEM:-$ROOT/.android-certs/ryuheart-standalone.x509.pem}"
[ -f "$KEY_PK8" ] && [ -f "$KEY_PEM" ] || { echo "ERROR: standalone signing key missing ($KEY_PK8)" >&2; exit 1; }

AOSP_TESTKEY="a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc"
ROM_KEY="$ROOT/vendor/lineage-priv/keys/releasekey.x509.pem"
ROM_FP=""
if [ -f "$ROM_KEY" ]; then
    ROM_FP=$(openssl x509 -in "$ROM_KEY" -noout -fingerprint -sha256 2>/dev/null | cut -d= -f2 | tr -d : | tr 'A-F' 'a-f' || true)
fi

pack_pure_app() {
    local idx="$1"
    local mod="$2"
    local label="$3"
    wanted "$label" || return 0
    local base_pkg="$4"
    local req_so="${5:-}"
    local add_libs="${6:-}" # a folder of .so files to put into the APK
    local expected_pkg="${base_pkg}.standalone"
    # Staged by `m` in system_ext/app; parked under $APK_OUT_DIR/built after packing so the next ROM
    # image (built from the whole staging dir) does not ship it. --repack uses the parked copy.
    local staged_dir="$ROOT/out/target/product/FroggerPro/system_ext/app/${mod}"
    local parked_dir="$APK_OUT_DIR/built/${mod}"
    local built="$staged_dir/${mod}.apk"
    [ -f "$built" ] || built="$parked_dir/${mod}.apk"
    local out_apk="$APK_OUT_DIR/${label}-v${VER}-arm64.apk"

    echo
    echo "== [${idx}/${TOTAL_APPS}] Packing & signing ${label} v${VER} (${expected_pkg})"
    [ -f "$built" ] || { echo "ERROR: built APK not found at $built" >&2; exit 1; }

    local stage
    stage="$(mktemp -d)"
    cp -f "$built" "$stage/unsigned.apk"
    # Strip ONLY JAR signature files — preserve META-INF/services/* for kotlinx.coroutines
    # and keep stored uncompressed entries (.dict, embedded lib/arm64-v8a/*.so) intact.
    zip -q -d "$stage/unsigned.apk" "META-INF/*.SF" "META-INF/*.RSA" "META-INF/*.DSA" "META-INF/*.EC" "META-INF/MANIFEST.MF" >/dev/null 2>&1 || true

    if [ -n "$add_libs" ]; then
        mkdir -p "$stage/lib/arm64-v8a"
        cp "$add_libs"/*.so "$stage/lib/arm64-v8a/"
        (cd "$stage" && zip -q unsigned.apk lib/arm64-v8a/*.so)
    fi

    "$ZIPALIGN" -f -p 4 "$stage/unsigned.apk" "$stage/aligned.apk"
    "$APKSIGNER" sign --key "$KEY_PK8" --cert "$KEY_PEM" --out "$out_apk" "$stage/aligned.apk"
    rm -f "${out_apk}.idsig"
    rm -rf "$stage"

    local pkg cert tree
    pkg=$("$AAPT2" dump badging "$out_apk" 2>/dev/null | sed -n "s/^package: name='\([^']*\)'.*/\1/p")
    [ "$pkg" = "$expected_pkg" ] || { echo "ERROR: package is '$pkg', expected '$expected_pkg'" >&2; exit 1; }

    cert=$("$APKSIGNER" verify --print-certs "$out_apk" | sed -n 's/.*certificate SHA-256 digest: //p' | head -1 | tr 'A-F' 'a-f')
    [ -n "$cert" ] && [ "$cert" != "$AOSP_TESTKEY" ] || { echo "ERROR: invalid or AOSP testkey signature on $out_apk" >&2; exit 1; }
    if [ -n "$ROM_FP" ] && [ "$cert" = "$ROM_FP" ]; then
        echo "ERROR: $out_apk is signed with the ROM releasekey" >&2
        exit 1
    fi

    tree=$("$AAPT2" dump xmltree "$out_apk" --file AndroidManifest.xml 2>/dev/null)
    if printf '%s\n' "$tree" | grep >/dev/null -F -e "${base_pkg}.DYNAMIC_RECEIVER" -e "${base_pkg}.androidx-startup" -e "${base_pkg}.provider" -e "${base_pkg}.shizuku" -e "${base_pkg}.dictionarypack\""; then
        echo "ERROR: $out_apk still carries system-app ${base_pkg}.* manifest authority/permission" >&2
        exit 1
    fi

    if [ -n "$req_so" ]; then
        if ! unzip -Z1 "$out_apk" "lib/arm64-v8a/${req_so}" >/dev/null 2>&1; then
            echo "ERROR: $out_apk is missing embedded lib/arm64-v8a/${req_so}" >&2
            exit 1
        fi
    fi

    (cd "$APK_OUT_DIR" && sha256sum "$(basename "$out_apk")" > "$(basename "$out_apk").sha256")
    echo "   OK: $pkg -> $(basename "$out_apk") ($(du -h "$out_apk" | cut -f1))"
    if [ -d "$staged_dir" ]; then
        rm -rf "$parked_dir" && mkdir -p "${parked_dir%/*}" && mv "$staged_dir" "$parked_dir"
    fi
}

pack_pure_app 2  KaeruFilesStandalone        KaeruFiles        org.froggerpro.files
pack_pure_app 3  KaeruDolphyStandalone       KaeruDolphy       org.froggerpro.dolphy
pack_pure_app 4  KaeruOSINTStandalone        KaeruOSINT        org.froggerpro.osint
pack_pure_app 5  KaeruPrivacyAuditStandalone KaeruPrivacyAudit org.froggerpro.privacyaudit
pack_pure_app 6  KaeruReconStandalone        KaeruRecon        org.froggerpro.recon
pack_pure_app 7  KaeruKeyboardStandalone     KaeruKeyboard     org.froggerpro.keyboard libjni_latinime.so
pack_pure_app 8  KaeruCameraStandalone       KaeruCamera       org.froggerpro.camera
pack_pure_app 9  KaeruQRStandalone           KaeruQR           org.froggerpro.qr       libzxingcpp_android.so
pack_pure_app 10 KaeruLauncherStandalone     KaeruLauncher     org.froggerpro.launcher libtermux.so
pack_pure_app 11 KaeruPassStandalone         KaeruPass         org.froggerpro.pass
pack_pure_app 12 KaeruNotesStandalone        KaeruNotes        org.froggerpro.notes
pack_pure_app 13 KaeruNetStandalone          KaeruNet          org.froggerpro.net
pack_pure_app 14 KaeruDropStandalone         KaeruDrop         org.froggerpro.drop
pack_pure_app 15 KaeruVoiceStandalone        KaeruVoice        org.froggerpro.voice
pack_pure_app 16 KaeruSDRStandalone          KaeruSDR          org.froggerpro.sdr

# Crybaby carries the llama.cpp engine the ROM has in /system_ext, without its debug data.
AI="$ROOT/device/nothing/FroggerPro/prebuilts/kaeru-ai"
(cd "$AI" && grep -E ' (bin|lib)/' SHA256SUMS | sha256sum -c --quiet) || { echo "ERROR: llama.cpp prebuilts changed" >&2; exit 1; }
STRIP="$(find "$ROOT"/prebuilts/clang/host/linux-x86 -path '*/bin/llvm-strip' | sort | tail -1)"
[ -n "$STRIP" ] || { echo "ERROR: llvm-strip not found" >&2; exit 1; }
AI_LIBS="$(mktemp -d)"
trap 'rm -rf "$AI_LIBS"' EXIT
for f in "$AI"/lib/*.so; do "$STRIP" -o "$AI_LIBS/$(basename "$f")" "$f"; done
"$STRIP" -o "$AI_LIBS/libkaeru_llama.so" "$AI/bin/llama-completion"
pack_pure_app 17 KaeruAssistantStandalone    KaeruAssistant    org.froggerpro.assistant libkaeru_llama.so "$AI_LIBS"
pack_pure_app 18 KaeruBrowserStandalone      KaeruBrowser      org.froggerpro.browser
pack_pure_app 19 KaeruCalculatorStandalone   KaeruCalculator   org.froggerpro.calculator
pack_pure_app 20 KaeruGalleryStandalone      KaeruGallery      org.froggerpro.gallery

# KaeruVeil packs its arm64 Go engine and Tor daemon as libveil.so / libtor.so for standalone installs.
VEIL_PREBUILT="$ROOT/device/nothing/FroggerPro/apps/KaeruVeil/prebuilt"
[ -f "$VEIL_PREBUILT/veil" ] && [ -f "$VEIL_PREBUILT/tor" ] || { echo "ERROR: KaeruVeil prebuilts missing in $VEIL_PREBUILT" >&2; exit 1; }
VEIL_LIBS="$(mktemp -d)"
trap 'rm -rf "$AI_LIBS" "$VEIL_LIBS"' EXIT
cp -f "$VEIL_PREBUILT/veil" "$VEIL_LIBS/libveil.so"
cp -f "$VEIL_PREBUILT/tor"  "$VEIL_LIBS/libtor.so"
pack_pure_app 21 KaeruVeilStandalone         KaeruVeil         org.froggerpro.veil libveil.so "$VEIL_LIBS"
! wanted KaeruVeil || unzip -Z1 "$APK_OUT_DIR/KaeruVeil-v${VER}-arm64.apk" "lib/arm64-v8a/libtor.so" >/dev/null 2>&1 || { echo "ERROR: KaeruVeil standalone APK missing lib/arm64-v8a/libtor.so" >&2; exit 1; }

pack_pure_app 22 KaeruMessagesStandalone     KaeruMessages     org.froggerpro.messages
pack_pure_app 23 KaeruContactsStandalone     KaeruContacts     org.froggerpro.contacts
pack_pure_app 24 KaeruPhoneStandalone        KaeruPhone        org.froggerpro.phone
pack_pure_app 25 KaeruClockStandalone        KaeruClock        org.froggerpro.clock

# Kaeru Onion and Kaeru Echo run their own Tor, which Android only starts from the app's unpacked libraries.
lib_of() { # library, module: where the build left an app's own library
    local f
    for f in "$ROOT/out/target/product/FroggerPro/system_ext/app/$2/lib/arm64/$1" "$ROOT/out/target/product/FroggerPro/system_ext/lib64/$1"; do
        [ -f "$f" ] && { echo "$f"; return; }
    done
    echo "ERROR: $1 for $2 not found" >&2; return 1
}
ONION_LIBS="$(mktemp -d)"; ECHO_LIBS="$(mktemp -d)"
trap 'rm -rf "$AI_LIBS" "$VEIL_LIBS" "$ONION_LIBS" "$ECHO_LIBS"' EXIT
if wanted KaeruOnion; then
    cp -f "$VEIL_PREBUILT/tor" "$ONION_LIBS/libtor.so"
    cp -f "$VEIL_PREBUILT/obfs4" "$ONION_LIBS/libobfs4.so"
    cp -fL "$(lib_of libkaeru_onlytcp.so KaeruOnionStandalone)" "$ONION_LIBS/"
fi
pack_pure_app 26 KaeruOnionStandalone        KaeruOnion        org.froggerpro.onion libtor.so "$ONION_LIBS"
if wanted KaeruEcho; then
    cp -f "$VEIL_PREBUILT/tor" "$ECHO_LIBS/libtor.so"
    # The QR reader comes as a library too. Exactly one version of it is in the source.
    unzip -q -j "$ROOT"/packages/apps/Aperture/app/libs/io/github/zxing-cpp/android/*/android-*.aar jni/arm64-v8a/libzxingcpp_android.so -d "$ECHO_LIBS"
fi
pack_pure_app 27 KaeruEchoStandalone         KaeruEcho         org.froggerpro.echo libtor.so "$ECHO_LIBS"

if [ -n "$ONLY" ]; then
    echo "== Test build of $ONLY in $APK_OUT_DIR (no release index written)"
    exit 0
fi

# Generate unified SHA256SUMS + Obtainium / F-Droid-R2 latest.json
python3 - "$APK_OUT_DIR" "$VER" <<'PY'
import datetime, hashlib, json, os, sys

out_dir, ver = sys.argv[1], sys.argv[2]
apps_spec = [
    ("RyuHeart",          "org.froggerpro.ryuheart.standalone",     "Linux chroots (Kali, BlackArch, Parrot, Alpine), Built-in GUI Viewer, NetHunter Arsenal, Root Takeover Mode & 23-signal IDS"),
    ("KaeruFiles",        "org.froggerpro.files.standalone",        "Zero-INTERNET hardened file manager: ZIP/TAR.GZ, AES-256-GCM .kaeru reports, EXIF scrubber, forensics & LUKS2 vaults"),
    ("KaeruDolphy",       "org.froggerpro.dolphy.standalone",       "Flipper Zero BLE/USB, UART, BLE, IR, NFC/HCE, HID & LAN field toolkit"),
    ("KaeruOSINT",        "org.froggerpro.osint.standalone",        "Passive OSINT workbench: 50 social & dev platforms, 23-network Social Pivots, DoH/RDAP/BGP/PGP & true SOCKS5h Tor DNS"),
    ("KaeruPrivacyAudit", "org.froggerpro.privacyaudit.standalone", "Zero-INTERNET tracker scanner, full App Control Engine (App Ops, component blocker, Freeze, APK export) & Diceware"),
    ("KaeruRecon",        "org.froggerpro.recon.standalone",        "Wi-Fi/BLE tracker radar, cellular 2G detector, GNSS & LAN recon suite"),
    ("KaeruKeyboard",     "org.froggerpro.keyboard.standalone",     "Zero-INTERNET Obsidian+Emerald keyboard with terminal key row, live RyuHeart target vars & Kaeru Suite drawer"),
    ("KaeruCamera",       "org.froggerpro.camera.standalone",       "Zero-INTERNET/LOCATION multi-lens CameraX privacy camera with lossless EXIF/GPS scrub, Night/HDR/Bokeh & 4K video"),
    ("KaeruQR",           "org.froggerpro.qr.standalone",           "Zero-INTERNET zxing-cpp QR/barcode scanner & offline generator with URL tracker stripping, phishing alerts & ephemeral mode"),
    ("KaeruLauncher",     "org.froggerpro.launcher.standalone",     "Privacy-first Compose Home Launcher with swipe-up T-UI terminal, Kaeru security/suite panel, Notes & Burn Cleanup"),
    ("KaeruPass",         "org.froggerpro.pass.standalone",         "Zero-INTERNET KPV1 encrypted password vault, RFC 6238 TOTP authenticator, SSH fingerprint inspector & 45s burn clipboard"),
    ("KaeruNotes",        "org.froggerpro.notes.standalone",        "Zero-INTERNET KNV1 encrypted Markdown field ops notebook with templates, tag filters & self-destructing Burn Notes"),
    ("KaeruNet",          "org.froggerpro.net.standalone",          "Zero-INTERNET connection list (live with root), firewall rule writer to copy, tracker hints & connection export"),
    ("KaeruDrop",         "org.froggerpro.drop.standalone",         "Offline P2P KDRP1 encrypted local file transfer (X25519 + AES-256-GCM + 6-digit SAS, zero cloud)"),
    ("KaeruVoice",        "org.froggerpro.voice.standalone",        "Zero-INTERNET encrypted .kvoc voice memos with typed transcripts"),
    ("KaeruSDR",          "org.froggerpro.sdr.standalone",          "Live RF spectrum & waterfall from an RTL-SDR stick (needs an rtl_tcp driver app or server), band presets & bookmarks; demo signal without a radio"),
    ("KaeruAssistant",    "org.froggerpro.assistant.standalone",    "Crybaby: private AI chat that runs on the phone after a one-time model download, or your own cloud provider; phone health & redacted reports"),
    ("KaeruBrowser",      "org.froggerpro.browser.standalone",      "Private WebView browser with no saved history or cookies, tracker blocking, HTTPS upgrade & optional Tor routing"),
    ("KaeruCalculator",   "org.froggerpro.calculator.standalone",   "Zero-INTERNET decimal calculator with optional hardware-backed hidden encrypted vault & decoy code"),
    ("KaeruGallery",      "org.froggerpro.gallery.standalone",      "Zero-INTERNET photo & video gallery that strips location, camera details & thumbnails when sharing"),
    ("KaeruVeil",         "org.froggerpro.veil.standalone",         "Fail-closed VPN to your own WireGuard server, Tor, or VPN + Tor with stream isolation"),
    ("KaeruMessages",     "org.froggerpro.messages.standalone",     "Zero-INTERNET text & picture messages in Android's own store; photos sent without location, links show their real address, one-time code button"),
    ("KaeruContacts",     "org.froggerpro.contacts.standalone",     "Zero-INTERNET address book in Android's own contact store; reads and writes vCards, SIM import, photos saved without location"),
    ("KaeruPhone",     "org.froggerpro.phone.standalone",     "Zero-INTERNET phone app: keypad search by name, call list, full call screen; the system's own phone app stays in charge of emergency calls"),
    ("KaeruClock",     "org.froggerpro.clock.standalone",     "Alarms, timers, stopwatch and world clock"),
    ("KaeruOnion",     "org.froggerpro.onion.standalone",     "Web browser that only ever connects through its own Tor: new identity button, three safety levels, bridges"),
    ("KaeruEcho",      "org.froggerpro.echo.standalone",      "Messages, photos and voice notes straight from phone to phone through Tor; no account, no phone number, no server"),
]

sha_lines = []
entries = []
for name, pkg, desc in apps_spec:
    fname = f"{name}-v{ver}-arm64.apk"
    fpath = os.path.join(out_dir, fname)
    if not os.path.isfile(fpath):
        continue
    h = hashlib.sha256()
    with open(fpath, "rb") as f:
        for chunk in iter(lambda: f.read(1048576), b""):
            h.update(chunk)
    digest = h.hexdigest()
    size = os.path.getsize(fpath)
    sha_lines.append(f"{digest}  {fname}")
    entries.append({
        "name": name,
        "packageName": pkg,
        "version": ver,
        "description": desc,
        "filename": fname,
        "url": f"https://fdroid.reapingonline.org/repo/{fname}",
        "otaUrl": f"https://ota.reapingonline.org/ryukaeruos/apps/{fname}",
        "sha256": digest,
        "size": size,
    })

with open(os.path.join(out_dir, "SHA256SUMS"), "w") as f:
    f.write("\n".join(sha_lines) + "\n")

with open(os.path.join(out_dir, "latest.json"), "w") as f:
    json.dump({
        "name": "Ryū KaeruOS Standalone App Suite",
        "url": "https://fdroid.reapingonline.org",
        "signingCert": "https://reapingonline.org/keys/ryuheart-standalone.x509.pem",
        "updated": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "apps": entries,
    }, f, indent=2)
    f.write("\n")
PY

echo
echo "== All ${TOTAL_APPS} standalone Kaeru Suite APKs ready in $APK_OUT_DIR:"
ls -lh "$APK_OUT_DIR"/*-v"${VER}"-arm64.apk "$APK_OUT_DIR/SHA256SUMS" "$APK_OUT_DIR/latest.json"
cat "$APK_OUT_DIR/SHA256SUMS"
