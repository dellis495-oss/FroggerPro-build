#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Official Ryū KaeruOS release builder, verifier, and OTA publisher helper.
#
# Usage:
#   frogger-build/release.sh [options] [path/to/RyuKaeruOS-*.zip]
#
# Options:
#   --build                Run `lunch ryukaeruos_FroggerPro-cp2a-user && RELEASE_TYPE=RELEASE m -j12 bacon` first
#   --base-url <https://>  Direct HTTPS directory URL for OTA zip downloads
#                          (default: https://ota.reapingonline.org/ryukaeruos/FroggerPro)
#   --gpg-sign [key-id]    Create detached ASCII-armored GPG signatures (.asc) for SHA256SUMS & FroggerPro.json
#   --allow-unofficial     Allow packaging a non-RELEASE zip (e.g. userdebug test release)
#   --check-only           Verify keys, licenses, and repo state without building or packaging
#   -j <N>                 Parallel build jobs when --build is used (default: 12)
#   -h, --help             Show this help
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DT="$ROOT/device/nothing/FroggerPro"
KERNEL="$ROOT/device/nothing/FroggerPro-kernel/android_kernel_msm-6.6_nothing_sm7750"
KEYS_DIR="$ROOT/vendor/lineage-priv/keys"
BASE_URL="https://ota.reapingonline.org/ryukaeruos/FroggerPro"
DO_BUILD=0
CHECK_ONLY=0
ALLOW_UNOFFICIAL=0
GPG_SIGN=0
GPG_KEY=""
JOBS="${JOBS:-12}"
ZIP_PATH=""

say()  { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

while [ $# -gt 0 ]; do
    case "$1" in
        --build) DO_BUILD=1 ;;
        --check-only) CHECK_ONLY=1 ;;
        --allow-unofficial) ALLOW_UNOFFICIAL=1 ;;
        --base-url)
            shift; [ $# -gt 0 ] || die "--base-url requires a URL"
            BASE_URL="${1%/}"
            ;;
        --gpg-sign)
            GPG_SIGN=1
            if [ $# -gt 1 ] && [[ "$2" != -* ]] && [[ "$2" != *.zip ]]; then
                shift; GPG_KEY="$1"
            fi
            ;;
        -j)
            shift; [ $# -gt 0 ] || die "-j requires a job count"
            JOBS="$1"
            ;;
        -h|--help)
            sed -n '4,18p' "$0"
            exit 0
            ;;
        *.zip)
            ZIP_PATH="$1"
            ;;
        *)
            die "Unknown argument: $1 (use --help)"
            ;;
    esac
    shift
done

say "1. Checking signing keys & license files"
for f in releasekey.x509.pem releasekey.pk8 platform.x509.pem platform.pk8 avb_rsa4096.pem; do
    [ -e "$KEYS_DIR/$f" ] || die "Missing signing key: $KEYS_DIR/$f"
done

CERT_SUBJECT=$(openssl x509 -in "$KEYS_DIR/releasekey.x509.pem" -noout -subject)
CERT_FP=$(openssl x509 -in "$KEYS_DIR/releasekey.x509.pem" -noout -fingerprint -sha256)
echo "  releasekey: $CERT_SUBJECT"
echo "  $CERT_FP"

for f in LICENSE TRADEMARK.md CREDITS.md LICENSES/Apache-2.0.txt LICENSES/GPL-3.0-only.txt; do
    [ -f "$DT/$f" ] || die "Missing legal/license file: $DT/$f"
done
[ -f "$ROOT/frogger-build/LICENSE" ] || die "Missing $ROOT/frogger-build/LICENSE"
echo "  Legal files: OK (LICENSE, TRADEMARK.md, CREDITS.md, LICENSES/{Apache-2.0,GPL-3.0-only}.txt)"

if [ "$CHECK_ONLY" -eq 1 ]; then
    say "Check-only complete"
    exit 0
fi

if [ "$DO_BUILD" -eq 1 ]; then
    say "2. Building official RELEASE user build (-j$JOBS)"
    if [ -f "$ROOT/out/.lock" ] && ! flock -n "$ROOT/out/.lock" true 2>/dev/null; then
        die "Another build is currently holding $ROOT/out/.lock"
    fi
    (
        cd "$ROOT"
        export RELEASE_TYPE=RELEASE
        export KAERU_RELEASE_HARDEN=true
        export BUILD_NUMBER="${BUILD_NUMBER:-kaeru.$(date -u +%Y%m%d%H%M)}"
        set +u
        # shellcheck disable=SC1091
        source build/envsetup.sh
        lunch ryukaeruos_FroggerPro-cp2a-user
        [ "${TARGET_PRODUCT:-}" = ryukaeruos_FroggerPro ] && [ "${TARGET_BUILD_VARIANT:-}" = user ] \
            || die "lunch selected an unexpected product or variant"
        set -u
        m "-j$JOBS" bacon
    )
fi

if [ -z "$ZIP_PATH" ]; then
    ZIP_PATH=$(bash "$ROOT/frogger-build/select-built-ota.sh" "$ROOT/out/target/product/FroggerPro")
fi
[ -f "$ZIP_PATH" ] || die "No RyuKaeruOS-*.zip found (pass path or run with --build)"

ZIP_NAME=$(basename "$ZIP_PATH")
say "3. Inspecting OTA package: $ZIP_NAME"

META=$(python3 -I - "$ZIP_PATH" <<'PY'
import sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as z:
    print(z.read("META-INF/com/android/metadata").decode("utf-8", "replace"))
PY
)

ROM_TYPE=$(printf '%s\n' "$META" | awk -F= '$1=="ro.lineage.releasetype"{print $2}' | tail -n 1)
SDK_LVL=$(printf '%s\n' "$META" | awk -F= '$1=="post-sdk-level"{print $2}' | tail -n 1)
PATCH_LVL=$(printf '%s\n' "$META" | awk -F= '$1=="post-security-patch-level"{print $2}' | tail -n 1)
POST_BUILD=$(printf '%s\n' "$META" | awk -F= '$1=="post-build"{print $2}' | tail -n 1)
POST_TIMESTAMP=$(printf '%s\n' "$META" | awk -F= '$1=="post-timestamp"{print $2}' | tail -n 1)

# AOSP/LOS 24 AB OTA metadata omits ro.lineage.releasetype; read it from the matching product build.prop.
PROD_PROP="$ROOT/out/target/product/FroggerPro/product/etc/build.prop"
SYS_PROP="$ROOT/out/target/product/FroggerPro/system/build.prop"
if [ -f "$SYS_PROP" ]; then
    LOCAL_TIMESTAMP=$(awk -F= '$1=="ro.build.date.utc"{print $2}' "$SYS_PROP" | tail -n 1)
    if [ -n "$LOCAL_TIMESTAMP" ] && [ "$POST_TIMESTAMP" != "$LOCAL_TIMESTAMP" ]; then
        die "OTA post-timestamp (${POST_TIMESTAMP:-missing}) differs from the local system build ($LOCAL_TIMESTAMP). Package the OTA from the same build as out/."
    fi
    LOCAL_FINGERPRINT=$(awk -F= '$1=="ro.build.fingerprint"{print $2}' "$SYS_PROP" | tail -n 1)
    if [ -n "$LOCAL_FINGERPRINT" ] && [ "$POST_BUILD" != "$LOCAL_FINGERPRINT" ]; then
        die "OTA fingerprint differs from the local system build. Package the OTA from the same build as out/."
    fi
fi
if [ -z "${ROM_TYPE:-}" ] && [ -f "$PROD_PROP" ]; then
    ROM_TYPE=$(awk -F= '$1=="ro.lineage.releasetype"{print $2}' "$PROD_PROP" | tail -n 1)
fi
if [ -z "${ROM_TYPE:-}" ] && [ -n "${KAERU_ROMTYPE:-}" ]; then
    ROM_TYPE="$KAERU_ROMTYPE"
fi
KAERU_VER=$([ -f "$SYS_PROP" ] && awk -F= '$1=="ro.kaeru.version"{print $2}' "$SYS_PROP" | tail -n 1 || true)
KAERU_HARDENED=$([ -f "$SYS_PROP" ] && awk -F= '$1=="ro.kaeru.release_hardened"{print $2}' "$SYS_PROP" | tail -n 1 || true)
LINEAGE_VER=$([ -f "$PROD_PROP" ] && awk -F= '$1=="ro.lineage.version"{print $2}' "$PROD_PROP" | tail -n 1 || true)

echo "  releasetype:    ${ROM_TYPE:-<unset>}"
echo "  kaeru version:  ${KAERU_VER:-?} (hardened=${KAERU_HARDENED:-?})"
echo "  lineage ver:    ${LINEAGE_VER:-?}"
echo "  sdk / patch:    ${SDK_LVL:-?} / ${PATCH_LVL:-?}"
echo "  fingerprint:    ${POST_BUILD:-?}"

if [ "${ROM_TYPE:-}" != "RELEASE" ] || [ "$KAERU_HARDENED" != "1" ] \
    || [[ "${POST_BUILD:-}" != *:user/release-keys ]] || [[ "${POST_BUILD:-}" == */eng.* ]]; then
    if [ "$ALLOW_UNOFFICIAL" -eq 1 ]; then
        warn "Packaging unofficial build (type=${ROM_TYPE:-unset}, hardened=${KAERU_HARDENED:-unset}, fingerprint=${POST_BUILD:-unset})"
    else
        die "Official packages require RELEASE, release_hardened=1, user/release-keys, and a non-eng build number. Rebuild with --build, or pass --allow-unofficial for a test package."
    fi
fi

REL_TAG="${ZIP_NAME%.zip}"
REL_DIR="$ROOT/frogger-build/releases/$REL_TAG"
mkdir -p "$REL_DIR"

say "4. Staging release artifacts in $REL_DIR"
# Copy, never hardlink: the OTA zip in out/ is rewritten in place by the next build, and a
# hardlink here would silently swap this release's contents (and break its SHA256SUMS/feed).
(
    set -e
    staged_ota=$(mktemp "$REL_DIR/.ota.XXXXXXXX")
    trap 'rm -f -- "$staged_ota"' EXIT
    cp --reflink=auto --preserve=mode -- "$ZIP_PATH" "$staged_ota"
    source_checksum=$(sha256sum < "$ZIP_PATH")
    staged_checksum=$(sha256sum < "$staged_ota")
    [ "$source_checksum" = "$staged_checksum" ] || die "Copied $ZIP_NAME does not match $ZIP_PATH"
    mv -fT -- "$staged_ota" "$REL_DIR/$ZIP_NAME"
)
cp -f "$KEYS_DIR/releasekey.x509.pem" "$REL_DIR/ryukaeruos-releasekey.x509.pem"
cp -f "$DT/LICENSE" "$REL_DIR/LICENSE"
cp -f "$DT/TRADEMARK.md" "$REL_DIR/TRADEMARK.md"
cp -f "$DT/CREDITS.md" "$REL_DIR/CREDITS.md"

# Fastboot images for people coming from stock: the stock kernel can't load the AERA recovery's
# modules, so they flash our boot chain first, then reboot to recovery and sideload the zip.
# Extracted from this zip's payload (out/*.img are unpadded and may be from a later build), and
# each image's SHA-256 is checked against the payload manifest.
KIT_PARTS=(boot recovery vendor_boot vbmeta init_boot dtbo)
KIT_NAME="$REL_TAG-fastboot-images.zip"
(
    set -e
    kit_stage=$(mktemp -d "$REL_DIR/.fastboot-kit.XXXXXXXX")
    trap 'rm -rf -- "$kit_stage"' EXIT
    KIT_TMP="$kit_stage/images"
    python3 "$ROOT/frogger-build/extract-payload-images.py" "$REL_DIR/$ZIP_NAME" "$KIT_TMP" "${KIT_PARTS[@]}" \
        || die "Could not extract fastboot images from $ZIP_NAME"
    cat > "$KIT_TMP/FLASH.txt" <<EOF
Ryū KaeruOS fastboot images for $ZIP_NAME
Only needed when coming from stock firmware. The bootloader must be unlocked.

  adb reboot bootloader
  fastboot flash boot boot.img
  fastboot flash recovery recovery.img
  fastboot flash vendor_boot vendor_boot.img
  fastboot flash vbmeta vbmeta.img
  fastboot flash init_boot init_boot.img
  fastboot flash dtbo dtbo.img
  fastboot reboot recovery

Then in Ryū AERA: Format data, start ADB Sideload, and run
  adb sideload $ZIP_NAME
EOF
    (
        cd "$KIT_TMP"
        sha256sum "${KIT_PARTS[@]/%/.img}" > SHA256SUMS
        zip -q -9 -X "../$KIT_NAME" FLASH.txt SHA256SUMS "${KIT_PARTS[@]/%/.img}"
    )
    mv -fT -- "$kit_stage/$KIT_NAME" "$REL_DIR/$KIT_NAME"
)

say "5. Generating LineageOS 24 Updater JSON feed"
KAERU_ROMTYPE="${ROM_TYPE:-RELEASE}" "$ROOT/frogger-build/generate-ota-feed.sh" "$BASE_URL" "$REL_DIR/$ZIP_NAME"
cp -f "$ROOT/frogger-build/ota/FroggerPro.json" "$REL_DIR/FroggerPro.json"
# Same-origin mirror for the site's "Check for Updates" widget (site/assets/ota-check.js reads this).
cp -f "$ROOT/frogger-build/ota/FroggerPro.json" "$ROOT/frogger-build/site/updates.json"

git_rev() { git -C "$1" rev-parse --short=12 HEAD 2>/dev/null || echo "unknown"; }
git_dirty() { git -C "$1" diff --quiet 2>/dev/null && echo "clean" || echo "dirty"; }

cat > "$REL_DIR/RELEASE_MANIFEST.txt" <<EOF
Ryū KaeruOS Official Release Manifest
Copyright (C) 2026 ReapinOnline <reaper@reapingonline.org> (https://reapingonline.org)

Package:        $ZIP_NAME
Kaeru Version:  ${KAERU_VER:-unknown}
Lineage Base:   ${LINEAGE_VER:-unknown}
Release Type:   ${ROM_TYPE:-RELEASE}
Release Harden: ${KAERU_HARDENED:-unknown}
Fingerprint:    ${POST_BUILD:-unknown}
Security Patch: ${PATCH_LVL:-unknown}
Generated UTC:  $(date -u +%Y-%m-%dT%H:%M:%SZ)

Signing Certificate:
  $CERT_SUBJECT
  $CERT_FP

Source Commits (GPLv2 / GPLv3 / Apache-2.0 reproducibility):
  device/nothing/FroggerPro: $(git_rev "$DT") ($(git_dirty "$DT"))
  kernel (msm-6.6):          $(git_rev "$KERNEL") ($(git_dirty "$KERNEL"))
  KernelSU-Next:             $(git_rev "$KERNEL/KernelSU-Next") ($(git_dirty "$KERNEL/KernelSU-Next"))
  rtl8812au:                 $(git_rev "$KERNEL/drivers/net/wireless/rtl8812au") ($(git_dirty "$KERNEL/drivers/net/wireless/rtl8812au"))
  frogger-build:             $(git_rev "$ROOT/frogger-build") ($(git_dirty "$ROOT/frogger-build"))

OTA Upload Targets (direct HTTPS, no 302 redirects):
  JSON feed: https://ota.reapingonline.org/ryukaeruos/FroggerPro.json
  ROM zip:   $BASE_URL/$ZIP_NAME
  Fastboot:  $BASE_URL/$KIT_NAME (from stock only: boot recovery vendor_boot vbmeta init_boot dtbo)
EOF

(
    cd "$REL_DIR"
    sha256sum "$ZIP_NAME" > "$ZIP_NAME.sha256"
    sha256sum "$KIT_NAME" > "$KIT_NAME.sha256"
    sha256sum "$ZIP_NAME" "$KIT_NAME" FroggerPro.json ryukaeruos-releasekey.x509.pem RELEASE_MANIFEST.txt > SHA256SUMS
)

if [ "$GPG_SIGN" -eq 1 ]; then
    say "6. Creating detached GPG signatures"
    command -v gpg >/dev/null || die "gpg not found in PATH"
    GPG_ARGS=(--armor --detach-sign --yes)
    [ -n "$GPG_KEY" ] && GPG_ARGS+=(--local-user "$GPG_KEY")
    gpg "${GPG_ARGS[@]}" "$REL_DIR/SHA256SUMS"
    gpg "${GPG_ARGS[@]}" "$REL_DIR/FroggerPro.json"
fi

say "Release staged successfully"
ls -lh "$REL_DIR"
echo
echo "Next steps to publish:"
echo "  1. Push tagged public GPL source commits (kernel, KernelSU-Next, rtl8812au, FroggerPro)."
echo "  2. Upload $REL_DIR/$ZIP_NAME and $KIT_NAME to $BASE_URL/"
echo "  3. Upload $REL_DIR/FroggerPro.json to https://ota.reapingonline.org/ryukaeruos/FroggerPro.json"
echo "  4. Publish SHA256SUMS (and .asc signatures) on https://reapingonline.org"
echo "  5. Re-run the Cloudflare hardening review: docs/CLOUDFLARE_HARDENING.md"
echo "     (verify DNSSEC/SSL/HSTS/CAA/Bot Fight Mode/WAF + R2 r2.dev-disabled still hold;"
echo "      rotate the cf-r2 R2 token and re-check its bucket scoping)."
