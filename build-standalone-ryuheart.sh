#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Build a standalone, self-contained RyuHeart APK (package org.froggerpro.ryuheart.standalone, own signing key) for ANY rooted arm64 Android phone
# (KernelSU / KernelSU-Next / Magisk / APatch — no Ryū KaeruOS ROM required).
#
# Usage:
#   frogger-build/build-standalone-ryuheart.sh [version] [--repack] [--variant user|userdebug] [--out-dir DIR]
#
# Output:
#   out-standalone/RyuHeart-v<version>-arm64.apk (+ .sha256)
set -euo pipefail

ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
APP_DIR=$ROOT/device/nothing/FroggerPro/apps/RyuHeart
ASSETS_SCRIPTS=$APP_DIR/assets/scripts
VER="1.0"
REPACK=0
VARIANT=""
APK_OUT_DIR="${STANDALONE_OUT_DIR:-$ROOT/out-standalone}"

while [ $# -gt 0 ]; do
    case "$1" in
        --repack) REPACK=1 ;;
        --variant) VARIANT="${2:?--variant requires user or userdebug}"; shift ;;
        --variant=*) VARIANT="${1#*=}" ;;
        --out-dir) APK_OUT_DIR="${2:?--out-dir requires a path}"; shift ;;
        --out-dir=*) APK_OUT_DIR="${1#*=}" ;;
        *) VER="$1" ;;
    esac
    shift
done

OUT_APK="$APK_OUT_DIR/RyuHeart-v${VER}-arm64.apk"
LEGACY_APK="$APK_OUT_DIR/KaeruChroots-v${VER}-arm64.apk"

# Never silently flip TARGET_BUILD_VARIANT (which triggers AOSP installclean and
# wipes an existing user or userdebug out/target/product/FroggerPro/).
if [ -z "$VARIANT" ]; then
    PREV_CFG="$ROOT/out/target/product/FroggerPro/previous_build_config.mk"
    if [ -f "$PREV_CFG" ]; then
        VARIANT="$(sed -n 's/^PREVIOUS_BUILD_CONFIG[[:space:]]*:=[[:space:]]*ryukaeruos_FroggerPro-\([a-z]*\).*/\1/p' "$PREV_CFG" | head -n1)"
    fi
    VARIANT="${VARIANT:-user}"
fi

mkdir -p "$APK_OUT_DIR"

if [ "$REPACK" -eq 0 ]; then
    # assets/scripts/ holds relative symlinks to chroots/ and security-modes/ (one source of
    # truth for the ROM and standalone builds). Only check that none is broken.
    echo "== Checking bundled chroot & security script links in APK assets/scripts/"
    for f in "$ASSETS_SCRIPTS"/*; do
        [ -r "$f" ] || { echo "Broken asset link: $f" >&2; exit 1; }
    done

    echo "== Building RyuHeart standalone APK (variant: $VARIANT)"
    cd "$ROOT"
    unset -f grep || true
    # shellcheck disable=SC1091
    source build/envsetup.sh
    lunch ryukaeruos_FroggerPro-cp2a-"$VARIANT"
    ./frogger-build/mem-limit.sh m RyuHeartStandalone
fi

# Separate module (apps/RyuHeart/Android.bp): package org.froggerpro.ryuheart.standalone, so it
# never shadows the ROM's org.froggerpro.ryuheart system app.
BUILT_DIR="$ROOT/out/target/product/FroggerPro/system_ext/app/RyuHeartStandalone"
# `m RyuHeartStandalone` stages it in system_ext/app, and the next ROM build packs the whole
# staging dir into system_ext.img (the 20261206 ROM shipped it that way). So after packing it is
# parked under out-standalone/built/; --repack falls back to the parked copy.
PARKED_DIR="$APK_OUT_DIR/built/RyuHeartStandalone"
[ -f "$BUILT_DIR/RyuHeartStandalone.apk" ] || BUILT_DIR="$PARKED_DIR"
BUILT="$BUILT_DIR/RyuHeartStandalone.apk"
[ -f "$BUILT" ] || { echo "ERROR: built APK not found at $BUILT" >&2; exit 1; }

# AOSP Soong strips JNI .so files out of system_ext APKs into lib/arm64/ alongside
# the APK. Re-inject them into lib/arm64-v8a/ inside the standalone APK so sideloading
# on any unrooted/rooted phone extracts libtermux + bundled PRoot/XZ cleanly.
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -f "$BUILT" "$STAGE/unsigned.apk"
mkdir -p "$STAGE/lib/arm64-v8a"
for so_dir in "$BUILT_DIR/lib/arm64" "$APP_DIR/prebuilt-proot/arm64-v8a" "$APP_DIR/prebuilt-adb/arm64-v8a"; do
    if [ -d "$so_dir" ]; then
        for f in "$so_dir"/*.so; do
            [ -e "$f" ] || continue
            cp -Lf "$f" "$STAGE/lib/arm64-v8a/$(basename "$f")"
        done
    fi
done
# Always include SDK-linked libtermux.so (Soong installs shared jni_libs to system_ext/lib64/).
TERMUX_SO="$ROOT/out/soong/.intermediates/device/nothing/FroggerPro/apps/RyuHeart/libtermux/android_arm64_armv8-a_sdk_shared/libtermux.so"
[ -f "$TERMUX_SO" ] || TERMUX_SO="$ROOT/out/target/product/FroggerPro/system_ext/lib64/libtermux.so"
[ -f "$TERMUX_SO" ] || { echo "ERROR: libtermux.so not found" >&2; exit 1; }
cp -Lf "$TERMUX_SO" "$STAGE/lib/arm64-v8a/libtermux.so"
chmod 0755 "$STAGE/lib/arm64-v8a/"*.so
for req in libtermux.so libkaeru_proot.so libkaeru_loader.so libktalloc.so libkshmem.so libkaeru_xz.so libklzma.so libryuadb.so libryupty.so; do
    [ -f "$STAGE/lib/arm64-v8a/$req" ] || { echo "ERROR: missing required $req in APK" >&2; exit 1; }
done

# Store .so libs inside the APK (compressed is fine since extractNativeLibs=true,
# store -0 also works for embedded loading). Strip ONLY JAR signature files — NEVER
# delete META-INF/services/* (which kotlinx.coroutines MainDispatcherFactory needs!).
zip -q -d "$STAGE/unsigned.apk" "META-INF/*.SF" "META-INF/*.RSA" "META-INF/*.DSA" "META-INF/*.EC" "META-INF/MANIFEST.MF" "lib/*" >/dev/null 2>&1 || true
(cd "$STAGE" && zip -q -0 -r "$STAGE/unsigned.apk" lib/)

ZIPALIGN="$(command -v zipalign || echo "$ROOT/out/host/linux-x86/bin/zipalign")"
APKSIGNER="$(command -v apksigner || echo "$ROOT/out/host/linux-x86/bin/apksigner")"
# Own key, never the ROM releasekey (which also signs the OTA) and never a public AOSP test key
# (anyone could then ship an "update" to every standalone install).
KEY_PK8="${RYUHEART_KEY_PK8:-$ROOT/.android-certs/ryuheart-standalone.pk8}"
KEY_PEM="${RYUHEART_KEY_PEM:-$ROOT/.android-certs/ryuheart-standalone.x509.pem}"
[ -f "$KEY_PK8" ] && [ -f "$KEY_PEM" ] || { echo "ERROR: standalone signing key missing ($KEY_PK8)" >&2; exit 1; }

"$ZIPALIGN" -f -p 4 "$STAGE/unsigned.apk" "$STAGE/aligned.apk"
"$APKSIGNER" sign --key "$KEY_PK8" --cert "$KEY_PEM" --out "$OUT_APK" "$STAGE/aligned.apk"
rm -f "${OUT_APK}.idsig"

# Identity checks: the standalone must never look like the ROM app.
AAPT2="$(command -v aapt2 || echo "$ROOT/out/host/linux-x86/bin/aapt2")"
pkg=$("$AAPT2" dump badging "$OUT_APK" 2>/dev/null | sed -n "s/^package: name='\([^']*\)'.*/\1/p")
[ "$pkg" = "org.froggerpro.ryuheart.standalone" ] || { echo "ERROR: standalone package is '$pkg', expected org.froggerpro.ryuheart.standalone" >&2; exit 1; }
cert=$("$APKSIGNER" verify --print-certs "$OUT_APK" | sed -n 's/.*certificate SHA-256 digest: //p' | head -1 | tr 'A-F' 'a-f')
[ -n "$cert" ] || { echo "ERROR: could not read signer cert digest from $OUT_APK" >&2; exit 1; }
AOSP_TESTKEY="a40da80a59d170caa950cf15c18c454d47a39b26989d8b640ecd745ba71bf5dc"
[ "$cert" != "$AOSP_TESTKEY" ] || { echo "ERROR: standalone is signed with the public AOSP testkey ($AOSP_TESTKEY)" >&2; exit 1; }
ROM_KEY="$ROOT/vendor/lineage-priv/keys/releasekey.x509.pem"
rom=""
if [ -f "$ROM_KEY" ]; then
    rom=$(openssl x509 -in "$ROM_KEY" -noout -fingerprint -sha256 2>/dev/null | cut -d= -f2 | tr -d : | tr 'A-F' 'a-f' || true)
fi
if [ -n "$rom" ] && [ "$cert" = "$rom" ]; then
    echo "ERROR: standalone is signed with the ROM releasekey" >&2
    exit 1
fi
MANIFEST_TREE=$("$AAPT2" dump xmltree "$OUT_APK" --file AndroidManifest.xml 2>/dev/null)
if printf '%s\n' "$MANIFEST_TREE" | grep >/dev/null -F -e 'org.froggerpro.ryuheart.shizuku' -e 'org.froggerpro.ryuheart.DYNAMIC_RECEIVER' -e 'org.froggerpro.ryuheart.androidx-startup'; then
    echo "ERROR: standalone manifest still carries the system app's org.froggerpro.ryuheart names" >&2
    exit 1
fi
echo "== $pkg signed by $cert"
cp -f "$OUT_APK" "$LEGACY_APK"

(cd "$APK_OUT_DIR" && sha256sum "$(basename "$OUT_APK")" > "$(basename "$OUT_APK").sha256" && sha256sum "$(basename "$LEGACY_APK")" > "$(basename "$LEGACY_APK").sha256")
if [ "$BUILT_DIR" != "$PARKED_DIR" ]; then
    rm -rf "$PARKED_DIR" && mkdir -p "${PARKED_DIR%/*}" && mv "$BUILT_DIR" "$PARKED_DIR"
fi
echo
echo "== Standalone APK ready (with bundled arm64-v8a JNI + PRoot/XZ):"
unzip -l "$OUT_APK" | grep 'lib/arm64-v8a/' || true
ls -lh "$OUT_APK" "$OUT_APK.sha256"
cat "$OUT_APK.sha256"
