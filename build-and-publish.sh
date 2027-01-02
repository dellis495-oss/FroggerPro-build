#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Unified Build & Publish Pipeline for Ryū KaeruOS (Android 17) + Ryu Linux (Mobile Phosh + Arch PC):
#   0. Pre-flight check-kaeru-packaging.py (Blueprints, XMLs, dependencies)
#   1. Android ROM release (Slot A) -> upload-r2-release.sh (feed switched last)
#   2. All 25 standalone Kaeru Suite apps -> publish-fdroid-r2.sh
#   3. Optional Ryu Linux Mobile Phosh rebuild (--rebuild-linux) + Lock-Safe Dual-Boot Bundle
#      (Slot A Android + Slot B Ryu Linux + sparse super-dualboot.img + pkmd.bin + install-dualboot.sh)
#      -> uploaded to R2 alongside FroggerPro releases + dualboot-latest.json
#   4. Optional Arch-based RyuKaeruOS-PC Live/Installer ISO (--with-pc-iso)
#      -> uploaded to R2 under ryu-linux/pc/ + latest.json
#   5. reapingonline.org site (downloads.html, updates.json, sitemap.xml) -> wrangler pages deploy
# Nothing is published if any build or cryptographic lock-safety check fails.
#
# Usage:
#   frogger-build/build-and-publish.sh [-j N] [--apps x.y.z]                 # ROM + 25 apps + Dual-Boot bundle
#   frogger-build/build-and-publish.sh --rebuild-linux [-j N]                # also rebuild Ryu Linux Phosh first
#   frogger-build/build-and-publish.sh --rebuild-linux --with-pc-iso [-j N]  # full ecosystem (Android + Mobile Linux + PC ISO)
#   frogger-build/build-and-publish.sh --dualboot-only                       # pack & publish Dual-Boot bundle only
#   frogger-build/build-and-publish.sh --apps-only [-j N] [--apps x.y.z]     # rebuild & publish all 25 standalone apps only
#   frogger-build/build-and-publish.sh --no-dualboot                         # Android ROM + 25 apps only
#   SKIP_BUILD=1 frogger-build/build-and-publish.sh --apps 1.0.6             # publish already-built outputs only
#   PUBLISH=0    frogger-build/build-and-publish.sh                          # build + verify only, no upload

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FB="$ROOT/frogger-build"
RYU_ROOT="${RYU_ROOT:-/run/media/reaper/FroggerPro/ryu-linux}"
JOBS=12
APP_VER=""
SOURCE_VERSIONS=0
APPS_ONLY=0
DUALBOOT_ONLY=0
WITH_DUALBOOT=1
REBUILD_LINUX=0
WITH_PC_ISO=0
RYU_DIR=""

EXPECTED_STANDALONE_APPS=(
  RyuHeart
  KaeruFiles
  KaeruDolphy
  KaeruOSINT
  KaeruPrivacyAudit
  KaeruRecon
  KaeruKeyboard
  KaeruCamera
  KaeruQR
  KaeruLauncher
  KaeruPass
  KaeruNotes
  KaeruNet
  KaeruDrop
  KaeruVoice
  KaeruSDR
  KaeruAssistant
  KaeruBrowser
  KaeruCalculator
  KaeruGallery
  KaeruVeil
  KaeruMessages
  KaeruContacts
  KaeruPhone
  KaeruClock
  KaeruOnion
  KaeruEcho
)

while [[ $# -gt 0 ]]; do
  case "$1" in
    --build)          SKIP_BUILD=0 ;;
    --source-versions) SOURCE_VERSIONS=1 ;;
    --apps-only)      APPS_ONLY=1; WITH_DUALBOOT=0 ;;
    --dualboot-only)  DUALBOOT_ONLY=1; WITH_DUALBOOT=1 ;;
    --no-dualboot)    WITH_DUALBOOT=0 ;;
    --rebuild-linux)  REBUILD_LINUX=1; WITH_DUALBOOT=1 ;;
    --with-pc-iso)    WITH_PC_ISO=1 ;;
    --ryu-dir)        RYU_DIR="${2:?--ryu-dir needs a directory}"; shift ;;
    -j)               JOBS="${2:?-j needs a number}"; shift ;;
    --apps)           APP_VER="${2:?--apps needs a version}"; shift ;;
    -h|--help)        sed -n '5,25p' "$0"; exit 0 ;;
    *)                echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

bump() { awk -F. -v OFS=. '{ $NF = $NF + 1; print }' <<< "$1"; }
valid() { [[ "$1" =~ ^[0-9]+(\.[0-9]+)+$ ]]; }

LAST_APP=$(find "$FB/releases" -maxdepth 1 -type d -name 'standalone-*' -printf '%f\n' |
           sed 's/^standalone-//' | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V | tail -1 || true)
if [[ -z "$APP_VER" ]]; then
  if [[ "${SKIP_BUILD:-0}" == 1 || "$DUALBOOT_ONLY" == 1 ]]; then
    APP_VER="${LAST_APP:-1.0.0}"
  else
    APP_VER=$(bump "${LAST_APP:-1.0.0}")
  fi
fi
valid "$APP_VER" || { echo "bad apps version: $APP_VER" >&2; exit 2; }

ROM_MK="$ROOT/device/nothing/FroggerPro/ryukaeruos_FroggerPro.mk"
OLD_ROM_VER=$(awk '$1=="KAERU_VERSION" && $2==":=" {print $3}' "$ROM_MK")
valid "$OLD_ROM_VER" || { echo "cannot read KAERU_VERSION from $ROM_MK" >&2; exit 2; }
if [[ "${SKIP_BUILD:-0}" == 1 || "$APPS_ONLY" == 1 || "$DUALBOOT_ONLY" == 1 ]]; then
  ROM_VER="$OLD_ROM_VER"
else
  ROM_VER="${ROM_VERSION:-$(bump "$OLD_ROM_VER")}"
fi
valid "$ROM_VER" || { echo "bad ROM version: $ROM_VER" >&2; exit 2; }

APP_BP="$ROOT/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp"
read -r OLD_APP_CODE OLD_APP_NAME < <(sed -n -E \
  's/.*"--version-code", "([0-9]+)", "--version-name", "([^"]+)".*/\1 \2/p' "$APP_BP")
[[ "$OLD_APP_CODE" =~ ^[0-9]+$ ]] || { echo "cannot read app version from $APP_BP" >&2; exit 2; }
if [[ "${SKIP_BUILD:-0}" == 1 || "$DUALBOOT_ONLY" == 1 ]]; then
  APP_CODE="$OLD_APP_CODE"
else
  APP_CODE=$((OLD_APP_CODE + 1))
fi

if (( SOURCE_VERSIONS )); then
  [[ ${PUBLISH:-1} == 0 && $WITH_DUALBOOT == 0 && ${SKIP_BUILD:-0} == 0 ]] ||
    { echo "--source-versions requires build-only with PUBLISH=0 and --no-dualboot" >&2; exit 2; }
  ROM_VER=$OLD_ROM_VER
  APP_VER=$OLD_APP_NAME
  APP_CODE=$OLD_APP_CODE
  valid "$APP_VER" || exit 2
fi
APP_DIR="$FB/releases/standalone-$APP_VER"
LOG_DIR="$FB/logs/build-and-publish"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date -u +%Y%m%dT%H%M%SZ).log"
exec > >(tee -a "$LOG") 2>&1

say() { printf '\n== [%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { echo "STOP: $*" >&2; exit 1; }

# R2 helper for Dual-Boot & Ryu Linux PC ISO uploads (matches upload-r2-release.sh)
r2_cp() {
  local src="$1" key="$2" ctype="$3" cache="${4:-public, max-age=604800}"
  local account="${CLOUDFLARE_ACCOUNT_ID:-2fc505ec562f5ee29f24a9b720476391}"
  local bucket="${OTA_R2_BUCKET:-ryukaeruos-ota}"
  local profile="${AWS_PROFILE:-cf-r2}"
  AWS_DEFAULT_REGION="auto" \
  AWS_REQUEST_CHECKSUM_CALCULATION="when_required" \
  AWS_RESPONSE_CHECKSUM_VALIDATION="when_required" \
  aws --profile "$profile" --region auto \
    --endpoint-url "https://${account}.r2.cloudflarestorage.com" \
    s3 cp "$src" "s3://${bucket}/${key}" \
    --content-type "$ctype" --cache-control "$cache"
}

cd "$ROOT"
STAMP="$FB/.build-and-publish.stamp"
touch "$STAMP"

# --- Build Phase -------------------------------------------------------------------------
"$ROOT/frogger-build/security-check.sh" || die "the security check failed"
if [[ "${SKIP_BUILD:-0}" != 1 && "$DUALBOOT_ONLY" != 1 ]]; then
  say "Pre-flight packaging check (Blueprints, XMLs & dependencies)"
  python3 "$ROOT/device/nothing/FroggerPro/tools/check-kaeru-packaging.py"

  source "${RYUKAERU_MAIN:-$FB/ryukaeru.sh}"
  ryukaeru_build_environment
  [[ -e "$APP_DIR/latest.json" ]] && die "apps $APP_VER already built in $APP_DIR; pass --apps <newer>"

  if (( ! SOURCE_VERSIONS )); then
    VER_BAK="$(mktemp -d)"
    cp -p "$ROM_MK" "$VER_BAK/rom.mk"; cp -p "$APP_BP" "$VER_BAK/app.bp"
    trap 'rc=$?; if [[ $rc -ne 0 && -d "$VER_BAK" ]]; then cp -p "$VER_BAK/rom.mk" "$ROM_MK";
          cp -p "$VER_BAK/app.bp" "$APP_BP"; echo "Build failed: restored ROM $OLD_ROM_VER / apps code $OLD_APP_CODE" >&2; fi' EXIT

    if [[ "$APPS_ONLY" != 1 && "$ROM_VER" != "$OLD_ROM_VER" ]]; then
      say "ROM version $OLD_ROM_VER -> $ROM_VER"
      sed -i "s/^KAERU_VERSION := $OLD_ROM_VER\$/KAERU_VERSION := $ROM_VER/" "$ROM_MK"
      grep -qx "KAERU_VERSION := $ROM_VER" "$ROM_MK" || die "failed to set KAERU_VERSION"
    fi

    say "Apps version $OLD_APP_NAME ($OLD_APP_CODE) -> $APP_VER ($APP_CODE)"
    sed -i -E "s/(\"--version-code\", \")$OLD_APP_CODE(\", \"--version-name\", \")[^\"]+\"/\1$APP_CODE\2$APP_VER\"/" "$APP_BP"
    grep -qF "\"--version-code\", \"$APP_CODE\", \"--version-name\", \"$APP_VER\"" "$APP_BP" ||
      die "failed to stamp app version in $APP_BP"

  fi
  say "Apps version $APP_VER, versionCode $APP_CODE, build number $BUILD_NUMBER (apps-only=$APPS_ONLY, dualboot=$WITH_DUALBOOT)"
  if [[ "$APPS_ONLY" != 1 ]]; then
    say "Building ROM ($BUILD_NUMBER, -j $JOBS)"
    bash "$FB/release.sh" --build -j "$JOBS"
  else
    say "Apps-only mode: keeping existing ROM release $ROM_VER"
  fi

  say "Building all ${#EXPECTED_STANDALONE_APPS[@]} standalone apps $APP_VER"
  bash "$FB/build-standalone-apps.sh" "$APP_VER" --variant user --out-dir "$APP_DIR"
fi

# --- Optional Ryu Linux Mobile Phosh Rebuild --------------------------------------------
if [[ "$REBUILD_LINUX" == 1 && "${SKIP_BUILD:-0}" != 1 ]]; then
  [[ -x "$RYU_ROOT/pmb" && -x "$RYU_ROOT/pack-boot-images.sh" ]] ||
    die "Ryu Linux workspace missing at $RYU_ROOT"
  say "Rebuilding Ryu Linux Mobile Phosh packages, rootfs & signed Slot B boot images"
  (
    cd "$RYU_ROOT"
    ./pmb checksum firmware-nothing-froggerpro ryu-linux-base device-nothing-froggerpro
    ./pmb build --arch=aarch64 --force firmware-nothing-froggerpro ryu-linux-base device-nothing-froggerpro
    ./pmb install --no-fde
    ./pmb export
    ./pack-boot-images.sh
  )
  RYU_DIR="$(ls -dt "$RYU_ROOT"/images/ryu-linux-* 2>/dev/null | head -n1 || true)"
  [[ -d "$RYU_DIR" ]] || die "Ryu Linux rebuild did not produce an images directory"
  say "Ryu Linux Mobile staged at $RYU_DIR"
fi

# --- Pick & Verify Staged Android Release + Apps ----------------------------------------
if [[ "${SKIP_BUILD:-0}" == 1 || "$APPS_ONLY" == 1 || "$DUALBOOT_ONLY" == 1 ]]; then
  # Apps alone: the site must keep the ROM that is public, not a newer one that is only staged.
  only=""
  [[ "$APPS_ONLY" != 1 ]] || only="$FB/site/updates.json"
  REL_FEED=$(python3 -I - "$FB/releases" "$only" <<'PY'
import re, sys
from pathlib import Path
found = []
only = Path(sys.argv[2]).read_bytes() if sys.argv[2] else None
for feed in Path(sys.argv[1]).glob("RyuKaeruOS-*-FroggerPro/FroggerPro.json"):
    m = re.fullmatch(r"RyuKaeruOS-([0-9]+(?:\.[0-9]+)+)-([0-9]{8})-FroggerPro", feed.parent.name)
    if m and feed.is_file() and only in (None, feed.read_bytes()):
        ver, date = m.groups()
        found.append((tuple(int(p) for p in ver.split(".")), date, str(feed)))
if found:
    print(max(found)[2])
PY
)
  [[ -n "$REL_FEED" ]] || die "no matching ROM release found under $FB/releases"
  if [[ "${SKIP_BUILD:-0}" != 1 && "$DUALBOOT_ONLY" != 1 ]]; then
    [[ "$APP_DIR/latest.json" -nt "$STAMP" ]] || die "apps latest.json was not regenerated by this build"
    trap - EXIT
  fi
else
  REL_FEED=$(find "$FB/releases" -maxdepth 2 -path '*/RyuKaeruOS-*-FroggerPro/FroggerPro.json' \
             -newer "$STAMP" -printf '%T@ %p\n' | sort -rn | head -1 | cut -d' ' -f2-)
  [[ -n "$REL_FEED" ]] || die "no ROM release was staged by this build"
  [[ "$APP_DIR/latest.json" -nt "$STAMP" ]] || die "apps latest.json was not regenerated by this build"
  [[ "$(basename "$(dirname "$REL_FEED")")" == RyuKaeruOS-"$ROM_VER"-* ]] ||
    die "staged ROM $(dirname "$REL_FEED") is not version $ROM_VER"
  trap - EXIT
fi
REL_DIR="$(dirname "$REL_FEED")"

if [[ "$DUALBOOT_ONLY" != 1 ]]; then
  [[ "$APPS_ONLY" == 1 ]] || cmp -s "$REL_FEED" "$FB/ota/FroggerPro.json" ||
    die "$REL_FEED differs from ota/FroggerPro.json"
  (cd "$REL_DIR" && sha256sum -c --quiet SHA256SUMS) || die "ROM checksums failed in $REL_DIR"
  (cd "$APP_DIR" && sha256sum -c --quiet SHA256SUMS) || die "app checksums failed in $APP_DIR"
  if [[ "$APPS_ONLY" != 1 ]]; then
    grep -q "post-build-incremental=${BUILD_NUMBER:-kaeru.}" <(unzip -p "$REL_DIR"/RyuKaeruOS-*-FroggerPro.zip META-INF/com/android/metadata) ||
      die "staged ROM does not carry build number ${BUILD_NUMBER:-?}"
  fi
  if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
    for req_app in "${EXPECTED_STANDALONE_APPS[@]}"; do
      jq -e --arg n "$req_app" '.apps[] | select(.name == $n)' "$APP_DIR/latest.json" >/dev/null ||
        die "missing expected standalone app '$req_app' in $APP_DIR/latest.json"
    done
  fi
  AAPT2="$(command -v aapt2 || echo "$ROOT/out/host/linux-x86/bin/aapt2")"
  for apk in $(jq -r '.apps[].filename' "$APP_DIR/latest.json"); do
    got=$("$AAPT2" dump badging "$APP_DIR/$apk" | sed -n -E "s/^package: .*versionCode='([0-9]+)' versionName='([^']*)'.*/\1 \2/p")
    [[ "$got" == "$APP_CODE $APP_VER" ]] || die "$apk is stamped '$got', expected '$APP_CODE $APP_VER'"
  done
  say "All $(jq '.apps | length' "$APP_DIR/latest.json") standalone apps verified (versionCode $APP_CODE / versionName $APP_VER)"
fi

# --- Lock-Safe Dual-Boot Release Bundle (Slot A Android + Slot B Ryu Linux) -------------
DUALBOOT_ARCHIVE=""
if [[ "$WITH_DUALBOOT" == 1 ]]; then
  if [[ -z "$RYU_DIR" ]]; then
    RYU_DIR="$(ls -dt "$RYU_ROOT"/images/ryu-linux-* 2>/dev/null | head -n1 || true)"
  fi
  if [[ -n "$RYU_DIR" && -d "$RYU_DIR" && "${PUBLISH:-1}" == 1 && ! -f "$RYU_DIR/PUBLIC.txt" ]]; then
    [[ "$DUALBOOT_ONLY" != 1 ]] || die "$RYU_DIR is a private image with your login hash; it must not be uploaded"
    say "$RYU_DIR is a private image with your login hash; skipping the Dual-Boot bundle"
  elif [[ -n "$RYU_DIR" && -d "$RYU_DIR" ]]; then
    if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
      private=()
      [[ -f "$RYU_DIR/PUBLIC.txt" ]] || private=(--private)
      say "Packing Lock-Safe Dual-Boot Release Bundle (AVB Yellow State, Slot A + Slot B)"
      bash "$FB/package-dualboot-release.sh" "${private[@]}" --version "$ROM_VER" --ryu-dir "$RYU_DIR" --out-dir "$REL_DIR"
    fi
    DUALBOOT_ARCHIVE="$(ls -t "$REL_DIR"/RyuKaeruOS-DualBoot-*-FroggerPro-*.tar.zst 2>/dev/null | head -n1 || true)"
    [[ "${PUBLISH:-1}" != 1 || "$DUALBOOT_ARCHIVE" != *-PRIVATE.tar.zst ]] ||
      die "$DUALBOOT_ARCHIVE is private and must not be uploaded"
    [[ -n "$DUALBOOT_ARCHIVE" && -f "${DUALBOOT_ARCHIVE}.sha256" ]] ||
      die "expected Dual-Boot archive in $REL_DIR"
    (cd "$REL_DIR" && sha256sum -c --quiet "$(basename "$DUALBOOT_ARCHIVE").sha256") ||
      die "Dual-Boot archive checksum failed"
    say "Dual-Boot Bundle verified: $DUALBOOT_ARCHIVE ($(du -h "$DUALBOOT_ARCHIVE" | cut -f1))"
  else
    if [[ "$DUALBOOT_ONLY" == 1 ]]; then
      die "no Ryu Linux images found under $RYU_ROOT/images/ryu-linux-* (pass --rebuild-linux or --ryu-dir)"
    fi
    say "No Ryu Linux images found under $RYU_ROOT/images; skipping Dual-Boot bundle"
  fi
fi

# --- Optional Arch-Based RyuKaeruOS-PC ISO ----------------------------------------------
PC_ISO=""
if [[ "$WITH_PC_ISO" == 1 ]]; then
  [[ -x "$RYU_ROOT/pc-iso/build-ryu-pc-iso.sh" ]] || die "PC ISO builder missing at $RYU_ROOT/pc-iso/build-ryu-pc-iso.sh"
  if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
    say "Building Arch-based RyuKaeruOS-PC Live/Installer ISO (--bake-containers)"
    sudo "$RYU_ROOT/pc-iso/build-ryu-pc-iso.sh" --bake-containers
  fi
  PC_ISO="$(ls -t "$RYU_ROOT"/images/RyuKaeruOS-PC-*.iso 2>/dev/null | head -n1 || true)"
  [[ -n "$PC_ISO" && -f "${PC_ISO}.sha256" ]] || die "RyuKaeruOS-PC ISO missing under $RYU_ROOT/images"
  (cd "$(dirname "$PC_ISO")" && sha256sum -c --quiet "$(basename "$PC_ISO").sha256") ||
    die "RyuKaeruOS-PC ISO checksum failed"
  say "PC ISO verified: $PC_ISO ($(du -h "$PC_ISO" | cut -f1))"
fi

say "ROM:  $REL_DIR"
[[ "$DUALBOOT_ONLY" != 1 ]] && say "Apps: $APP_DIR ($(jq -r '[.apps[].filename] | join(", ")' "$APP_DIR/latest.json"))"
[[ -n "$DUALBOOT_ARCHIVE" ]] && say "Dual-Boot: $DUALBOOT_ARCHIVE"
[[ -n "$PC_ISO" ]]           && say "PC ISO:    $PC_ISO"

if [[ "${PUBLISH:-1}" != 1 ]]; then
  say "PUBLISH=0: built and verified, nothing uploaded."; exit 0
fi

# --- Publish Phase -----------------------------------------------------------------------
if [[ "$APPS_ONLY" != 1 && "$DUALBOOT_ONLY" != 1 ]]; then
  live=$(curl -fsS --max-time 30 "https://ota.reapingonline.org/ryukaeruos/FroggerPro.json?c=$(date +%s)" || true)
  if [[ -n "$live" ]] && cmp -s <(printf '%s\n' "$live" | jq -S .) <(jq -S . "$REL_FEED"); then
    say "ROM feed already live for this build; skipping ROM upload"
  else
    say "Uploading ROM release to R2"
    bash "$FB/upload-r2-release.sh" "$REL_DIR"
  fi
fi

if [[ "$DUALBOOT_ONLY" != 1 ]]; then
  say "Publishing standalone apps $APP_VER"
  bash "$FB/publish-fdroid-r2.sh" "$APP_DIR"
fi

if [[ -n "$DUALBOOT_ARCHIVE" ]]; then
  DB_NAME="$(basename "$DUALBOOT_ARCHIVE")"
  DB_SHA="$(awk '{print $1}' "${DUALBOOT_ARCHIVE}.sha256")"
  DB_SIZE="$(stat -c %s "$DUALBOOT_ARCHIVE")"
  say "Uploading Lock-Safe Dual-Boot Bundle ($DB_NAME) to R2"
  r2_cp "$DUALBOOT_ARCHIVE" "ryukaeruos/FroggerPro/$DB_NAME" "application/zstd"
  r2_cp "${DUALBOOT_ARCHIVE}.sha256" "ryukaeruos/FroggerPro/${DB_NAME}.sha256" "text/plain; charset=utf-8" "public, max-age=300"
  DB_JSON="$REL_DIR/dualboot-latest.json"
  python3 - "$DB_JSON" "$ROM_VER" "$DB_NAME" "$DB_SHA" "$DB_SIZE" <<'PY'
import datetime, json, sys
out, ver, name, sha, size = sys.argv[1:]
json.dump({
    "version": ver,
    "device": "FroggerPro",
    "filename": name,
    "sha256": sha,
    "size": int(size),
    "url": f"https://ota.reapingonline.org/ryukaeruos/FroggerPro/{name}",
    "sha256_url": f"https://ota.reapingonline.org/ryukaeruos/FroggerPro/{name}.sha256",
    "bootloader_lock_safe": True,
    "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}, open(out, "w"), indent=2)
PY
  r2_cp "$DB_JSON" "ryukaeruos/FroggerPro/dualboot-latest.json" "application/json; charset=utf-8" "public, max-age=60"
fi

if [[ -n "$PC_ISO" ]]; then
  ISO_NAME="$(basename "$PC_ISO")"
  ISO_SHA="$(awk '{print $1}' "${PC_ISO}.sha256")"
  ISO_SIZE="$(stat -c %s "$PC_ISO")"
  say "Uploading RyuKaeruOS-PC ISO ($ISO_NAME) to R2"
  r2_cp "$PC_ISO" "ryu-linux/pc/$ISO_NAME" "application/octet-stream"
  r2_cp "${PC_ISO}.sha256" "ryu-linux/pc/${ISO_NAME}.sha256" "text/plain; charset=utf-8" "public, max-age=300"
  ISO_JSON="$(dirname "$PC_ISO")/pc-latest.json"
  python3 - "$ISO_JSON" "$ISO_NAME" "$ISO_SHA" "$ISO_SIZE" <<'PY'
import datetime, json, sys
out, name, sha, size = sys.argv[1:]
json.dump({
    "filename": name,
    "sha256": sha,
    "size": int(size),
    "url": f"https://ota.reapingonline.org/ryu-linux/pc/{name}",
    "sha256_url": f"https://ota.reapingonline.org/ryu-linux/pc/{name}.sha256",
    "updated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
}, open(out, "w"), indent=2)
PY
  r2_cp "$ISO_JSON" "ryu-linux/pc/latest.json" "application/json; charset=utf-8" "public, max-age=60"
fi

if [[ "$DUALBOOT_ONLY" != 1 ]]; then
  say "Updating reapingonline.org site pages to this release"
  # The ROM is uploaded (or was already live), so the site may offer it from here on.
  cp -f "$REL_FEED" "$FB/site/updates.json"
  python3 -I "$FB/update-site-downloads.py" "$REL_DIR" "$APP_DIR"

  say "Deploying reapingonline.org"
  if command -v wrangler >/dev/null; then
    wrangler pages deploy "$FB/site" --project-name reapingonline --branch main --commit-dirty=true
  elif command -v npx >/dev/null; then
    npx --yes wrangler pages deploy "$FB/site" --project-name reapingonline --branch main --commit-dirty=true
  else
    echo "WARNING: wrangler/npx not installed; site NOT deployed. Install npm, then run:"
    echo "  npx wrangler pages deploy $FB/site --project-name reapingonline --branch main"
  fi
fi

say "Done. Log: $LOG"
