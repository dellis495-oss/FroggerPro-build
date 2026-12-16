#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
#
# Build the signed ROM + ALL 10 standalone Kaeru Suite apps, then publish ONLY what this run produced:
#   0. Pre-flight check-kaeru-packaging.py (Blueprints, XMLs, dependencies)
#   1. ROM release dir created/updated by this build  -> upload-r2-release.sh (feed switched last)
#   2. All 10 standalone apps (RyuHeart, KaeruFiles, KaeruDolphy, KaeruOSINT, KaeruPrivacyAudit,
#      KaeruRecon, KaeruKeyboard, KaeruCamera, KaeruQR, KaeruLauncher) -> publish-fdroid-r2.sh
#   3. reapingonline.org site (downloads.html, updates.json, sitemap.xml) -> wrangler pages deploy
# Nothing is published if any build step fails. Old releases are never re-uploaded.
#
# Every build run gets a fresh BUILD_NUMBER (kaeru.<UTC timestamp>) and bumps versions:
#   ROM:  KAERU_VERSION in device/nothing/FroggerPro/ryukaeruos_FroggerPro.mk, patch +1
#         (restored if the build fails; skipped with --apps-only). Override with ROM_VERSION=x.y.z.
#   Apps: next patch after the highest releases/standalone-x.y.z. Override with --apps x.y.z.
#
# Usage:
#   frogger-build/build-and-publish.sh [-j N] [--apps x.y.z]           # full ROM + all 10 standalone apps
#   frogger-build/build-and-publish.sh --apps-only [-j N] [--apps x.y.z] # rebuild & publish all 10 standalone apps only
#   SKIP_BUILD=1 frogger-build/build-and-publish.sh --apps 1.0.6       # publish already-built outputs only
#   PUBLISH=0    frogger-build/build-and-publish.sh                    # build + bump only, no upload

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FB="$ROOT/frogger-build"
JOBS=12
APP_VER=""
APPS_ONLY=0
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
)
while [[ $# -gt 0 ]]; do
  case "$1" in
    --build) SKIP_BUILD=0 ;;
    --apps-only) APPS_ONLY=1 ;;
    -j) JOBS="${2:?-j needs a number}"; shift ;;
    --apps) APP_VER="${2:?--apps needs a version}"; shift ;;
    -h|--help) sed -n '5,23p' "$0"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
  shift
done

bump() { awk -F. -v OFS=. '{ $NF = $NF + 1; print }' <<< "$1"; }
valid() { [[ "$1" =~ ^[0-9]+(\.[0-9]+)+$ ]]; }

LAST_APP=$(find "$FB/releases" -maxdepth 1 -type d -name 'standalone-*' -printf '%f\n' |
           sed 's/^standalone-//' | grep -E '^[0-9]+(\.[0-9]+)+$' | sort -V | tail -1)
if [[ -z "$APP_VER" ]]; then
  if [[ "${SKIP_BUILD:-0}" == 1 ]]; then APP_VER="$LAST_APP"; else APP_VER=$(bump "${LAST_APP:-1.0.0}"); fi
fi
valid "$APP_VER" || { echo "bad apps version: $APP_VER" >&2; exit 2; }

ROM_MK="$ROOT/device/nothing/FroggerPro/ryukaeruos_FroggerPro.mk"
OLD_ROM_VER=$(awk '$1=="KAERU_VERSION" && $2==":=" {print $3}' "$ROM_MK")
valid "$OLD_ROM_VER" || { echo "cannot read KAERU_VERSION from $ROM_MK" >&2; exit 2; }
if [[ "${SKIP_BUILD:-0}" == 1 || "$APPS_ONLY" == 1 ]]; then
  ROM_VER="$OLD_ROM_VER"
else
  ROM_VER="${ROM_VERSION:-$(bump "$OLD_ROM_VER")}"
fi
valid "$ROM_VER" || { echo "bad ROM version: $ROM_VER" >&2; exit 2; }
# App versionCode/versionName are stamped into every standalone APK from this defaults block.
APP_BP="$ROOT/device/nothing/FroggerPro/apps/KaeruCommon/Android.bp"
read -r OLD_APP_CODE OLD_APP_NAME < <(sed -n -E \
  's/.*"--version-code", "([0-9]+)", "--version-name", "([^"]+)".*/\1 \2/p' "$APP_BP")
[[ "$OLD_APP_CODE" =~ ^[0-9]+$ ]] || { echo "cannot read app version from $APP_BP" >&2; exit 2; }
APP_CODE=$((OLD_APP_CODE + 1))
[[ "${SKIP_BUILD:-0}" == 1 ]] && APP_CODE="$OLD_APP_CODE"
APP_DIR="$FB/releases/standalone-$APP_VER"
LOG_DIR="$FB/logs/build-and-publish"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/$(date -u +%Y%m%dT%H%M%SZ).log"
exec > >(tee -a "$LOG") 2>&1

say() { printf '\n== [%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { echo "STOP: $*" >&2; exit 1; }

cd "$ROOT"
STAMP="$FB/.build-and-publish.stamp"
touch "$STAMP"

if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
  say "Pre-flight packaging check (Blueprints, XMLs & dependencies)"
  python3 "$ROOT/device/nothing/FroggerPro/tools/check-kaeru-packaging.py"

  export BUILD_NUMBER="kaeru.$(date -u +%Y%m%d%H%M%S)"
  [[ -e "$APP_DIR/latest.json" ]] && die "apps $APP_VER already built in $APP_DIR; pass --apps <newer>"
  # Back up the version files; restore them if anything before the successful build check fails.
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
  say "Apps version $APP_VER, build number $BUILD_NUMBER (apps-only=$APPS_ONLY)"
  export RELEASE_TYPE=RELEASE KAERU_RELEASE_HARDEN=true
  export FROGGER_RECOVERY=aera FROGGER_GAPPS=sandboxed
  export USE_CCACHE=1
  export CCACHE_EXEC=/usr/bin/ccache
  if [[ "$APPS_ONLY" != 1 ]]; then
    say "Building ROM ($BUILD_NUMBER, -j $JOBS)"
    bash "$FB/release.sh" --build -j "$JOBS"
  else
    say "Apps-only mode: keeping existing ROM release $ROM_VER"
  fi
  say "Building all ${#EXPECTED_STANDALONE_APPS[@]} standalone apps $APP_VER"
  bash "$FB/build-standalone-apps.sh" "$APP_VER" --variant user --out-dir "$APP_DIR"
fi

# --- Pick ONLY the release this run produced -------------------------------------------
if [[ "${SKIP_BUILD:-0}" == 1 || "$APPS_ONLY" == 1 ]]; then
  REL_FEED=$(ls -t "$FB"/releases/RyuKaeruOS-*-FroggerPro/FroggerPro.json | head -1)
  [[ -n "$REL_FEED" ]] || die "no existing ROM release found under $FB/releases"
  if [[ "${SKIP_BUILD:-0}" != 1 ]]; then
    [[ "$APP_DIR/latest.json" -nt "$STAMP" ]] || die "apps latest.json was not regenerated by this build"
    trap - EXIT   # build succeeded: keep the bumped app version
  fi
else
  REL_FEED=$(find "$FB/releases" -maxdepth 2 -path '*/RyuKaeruOS-*-FroggerPro/FroggerPro.json' \
             -newer "$STAMP" -printf '%T@ %p\n' | sort -rn | head -1 | cut -d' ' -f2-)
  [[ -n "$REL_FEED" ]] || die "no ROM release was staged by this build"
  [[ "$APP_DIR/latest.json" -nt "$STAMP" ]] || die "apps latest.json was not regenerated by this build"
  [[ "$(basename "$(dirname "$REL_FEED")")" == RyuKaeruOS-"$ROM_VER"-* ]] ||
    die "staged ROM $(dirname "$REL_FEED") is not version $ROM_VER"
  trap - EXIT   # build succeeded: keep the bumped KAERU_VERSION & app version
fi
REL_DIR="$(dirname "$REL_FEED")"
cmp -s "$REL_FEED" "$FB/ota/FroggerPro.json" || die "$REL_FEED differs from ota/FroggerPro.json"
cmp -s "$REL_FEED" "$FB/site/updates.json" || die "site/updates.json is not this release's feed"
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
say "ROM: $REL_DIR"
say "Apps: $APP_DIR ($(jq -r '[.apps[].filename] | join(", ")' "$APP_DIR/latest.json"))"

if [[ "${PUBLISH:-1}" != 1 ]]; then
  say "PUBLISH=0: built and verified, nothing uploaded."; exit 0
fi

# --- Publish -----------------------------------------------------------------------------
if [[ "$APPS_ONLY" != 1 ]]; then
  live=$(curl -fsS --max-time 30 "https://ota.reapingonline.org/ryukaeruos/FroggerPro.json?c=$(date +%s)" || true)
  if [[ -n "$live" ]] && cmp -s <(printf '%s\n' "$live" | jq -S .) <(jq -S . "$REL_FEED"); then
    say "ROM feed already live for this build; skipping ROM upload"
  else
    say "Uploading ROM release to R2"
    bash "$FB/upload-r2-release.sh" "$REL_DIR"
  fi
fi

say "Publishing standalone apps $APP_VER"
bash "$FB/publish-fdroid-r2.sh" "$APP_DIR"

say "Updating reapingonline.org site pages to this release"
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

say "Done. Log: $LOG"
