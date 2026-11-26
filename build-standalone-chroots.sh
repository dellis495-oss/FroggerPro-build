#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Build a standalone, self-contained RyuHeart APK (package org.froggerpro.ryuheart, own signing key) for ANY rooted arm64 Android phone
# (KernelSU / KernelSU-Next / Magisk / APatch — no Ryū KaeruOS ROM required).
#
# Usage:
#   frogger-build/build-standalone-chroots.sh [version] [--repack] [--variant user|userdebug]
#
# Output:
#   out/standalone/KaeruChroots-<version>-arm64.apk (+ .sha256)
set -euo pipefail

ROOT=/mnt/frogger/FroggerPro
APP_DIR=$ROOT/device/nothing/FroggerPro/apps/FroggerChroots
ASSETS_SCRIPTS=$APP_DIR/assets/scripts
VER="0.1"
REPACK=0
VARIANT=""

while [ $# -gt 0 ]; do
    case "$1" in
        --repack) REPACK=1 ;;
        --variant) VARIANT="${2:?--variant requires user or userdebug}"; shift ;;
        --variant=*) VARIANT="${1#*=}" ;;
        *) VER="$1" ;;
    esac
    shift
done

OUT_DIR=$ROOT/out/standalone
OUT_APK="$OUT_DIR/RyuHeart-v${VER}-arm64.apk"
LEGACY_APK="$OUT_DIR/KaeruChroots-v${VER}-arm64.apk"

# Never silently flip TARGET_BUILD_VARIANT (which triggers AOSP installclean and
# wipes an existing user or userdebug out/target/product/FroggerPro/).
if [ -z "$VARIANT" ]; then
    PREV_CFG="$ROOT/out/target/product/FroggerPro/previous_build_config.mk"
    if [ -f "$PREV_CFG" ]; then
        VARIANT="$(sed -n 's/^PREVIOUS_BUILD_CONFIG[[:space:]]*:=[[:space:]]*lineage_FroggerPro-\([a-z]*\).*/\1/p' "$PREV_CFG" | head -n1)"
    fi
    VARIANT="${VARIANT:-user}"
fi

mkdir -p "$OUT_DIR"

if [ "$REPACK" -eq 0 ]; then
    echo "== Syncing bundled chroot & security scripts into APK assets/scripts/"
    mkdir -p "$ASSETS_SCRIPTS"
    for f in ba-common.sh ba-mount.sh ba-enter.sh ba-umount.sh ba-create.sh alpine-create.sh kali-create.sh ba-expand.sh ba-resolve.sh ba-install.sh; do
        cp -f "$ROOT/device/nothing/FroggerPro/chroots/$f" "$ASSETS_SCRIPTS/$f"
    done
    cp -f "$ROOT/device/nothing/FroggerPro/security-modes/kaeru-mode.sh" "$ASSETS_SCRIPTS/kaeru-mode"
    cp -f "$ROOT/device/nothing/FroggerPro/security-modes/kaeru-vault.sh" "$ASSETS_SCRIPTS/kaeru-vault"
    cp -f "$ROOT/device/nothing/FroggerPro/security-modes/kaeru-compartment.sh" "$ASSETS_SCRIPTS/kaeru-compartment"
    cp -f "$ROOT/device/nothing/FroggerPro/security-modes/kaeru-exif-scrub.sh" "$ASSETS_SCRIPTS/kaeru-exif-scrub"
    chmod 0644 "$ASSETS_SCRIPTS"/*

    echo "== Building FroggerChroots APK (variant: $VARIANT)"
    cd "$ROOT"
    unset -f grep || true
    # shellcheck disable=SC1091
    source build/envsetup.sh
    breakfast FroggerPro "$VARIANT"
    ./frogger-build/mem-limit.sh m RyuHeartStandalone
fi

# Separate module (apps/FroggerChroots/Android.bp): package org.froggerpro.ryuheart, so it never
# shadows the ROM's org.froggerpro.chroots system app.
BUILT_DIR="$ROOT/out/target/product/FroggerPro/system_ext/app/RyuHeartStandalone"
BUILT="$BUILT_DIR/RyuHeartStandalone.apk"
[ -f "$BUILT" ] || { echo "ERROR: built APK not found at $BUILT" >&2; exit 1; }

# AOSP Soong strips JNI .so files out of system_ext APKs into lib/arm64/ alongside
# the APK. Re-inject them into lib/arm64-v8a/ inside the standalone APK so sideloading
# on any unrooted/rooted phone extracts libtermux + bundled PRoot/XZ cleanly.
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
cp -f "$BUILT" "$STAGE/unsigned.apk"
mkdir -p "$STAGE/lib/arm64-v8a"
for so_dir in "$BUILT_DIR/lib/arm64" "$APP_DIR/prebuilt-proot/arm64-v8a"; do
    if [ -d "$so_dir" ]; then
        for f in "$so_dir"/*.so; do
            [ -e "$f" ] || continue
            cp -Lf "$f" "$STAGE/lib/arm64-v8a/$(basename "$f")"
        done
    fi
done
# Always include SDK-linked libtermux.so (Soong installs shared jni_libs to system_ext/lib64/).
TERMUX_SO="$ROOT/out/soong/.intermediates/device/nothing/FroggerPro/apps/FroggerChroots/libtermux/android_arm64_armv8-a_sdk_shared/libtermux.so"
[ -f "$TERMUX_SO" ] || TERMUX_SO="$ROOT/out/target/product/FroggerPro/system_ext/lib64/libtermux.so"
[ -f "$TERMUX_SO" ] || { echo "ERROR: libtermux.so not found" >&2; exit 1; }
cp -Lf "$TERMUX_SO" "$STAGE/lib/arm64-v8a/libtermux.so"
chmod 0755 "$STAGE/lib/arm64-v8a/"*.so
for req in libtermux.so libkaeru_proot.so libkaeru_loader.so libktalloc.so libkshmem.so libkaeru_xz.so libklzma.so; do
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
[ "$pkg" = "org.froggerpro.ryuheart" ] || { echo "ERROR: standalone package is '$pkg', expected org.froggerpro.ryuheart" >&2; exit 1; }
cert=$("$APKSIGNER" verify --print-certs "$OUT_APK" | sed -n 's/.*certificate SHA-256 digest: //p' | head -1)
rom=$(openssl x509 -in "$ROOT/vendor/lineage-priv/keys/releasekey.x509.pem" -noout -fingerprint -sha256 2>/dev/null | cut -d= -f2 | tr -d : | tr 'A-F' 'a-f')
[ -n "$cert" ] && [ "$cert" != "$rom" ] || { echo "ERROR: standalone is signed with the ROM releasekey" >&2; exit 1; }
"$AAPT2" dump xmltree "$OUT_APK" --file AndroidManifest.xml | grep -q 'org.froggerpro.chroots.shizuku\|org.froggerpro.chroots.DYNAMIC_RECEIVER' \
    && { echo "ERROR: standalone manifest still carries org.froggerpro.chroots names" >&2; exit 1; }
echo "== $pkg signed by $cert"
cp -f "$OUT_APK" "$LEGACY_APK"

(cd "$OUT_DIR" && sha256sum "$(basename "$OUT_APK")" > "$(basename "$OUT_APK").sha256" && sha256sum "$(basename "$LEGACY_APK")" > "$(basename "$LEGACY_APK").sha256")
echo
echo "== Standalone APK ready (with bundled arm64-v8a JNI + PRoot/XZ):"
unzip -l "$OUT_APK" | grep 'lib/arm64-v8a/' || true
ls -lh "$OUT_APK" "$OUT_APK.sha256"
cat "$OUT_APK.sha256"
