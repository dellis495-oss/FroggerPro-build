#!/usr/bin/env bash
# One combined Ryū KaeruOS build: setup wizard credits logos copied in, stale staged files
# cleared with m installclean, then m bacon builds the official user OTA.
#
# Usage: combined-build.sh [COMMIT]   (FULL_CLEAN=1: m clean instead of m installclean)
#   With no COMMIT the device tree is built as it is checked out now. Give a commit or branch
#   only to switch the device tree first. SKIP_INSTALLCLEAN=1 keeps the staged out/ files.
set -u
TREE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)" || exit 5
DEV=$TREE/device/nothing/FroggerPro
TARGET=${1:-}
die() { echo "ABORT: $*" >&2; exit 1; }

mkdir -p "$TREE/frogger-build/logs" || die "cannot create the log directory"
exec 9>"$TREE/frogger-build/logs/.combined-build.lock" || die "cannot open the wrapper lock"
flock -n 9 || die "another combined build is running"

if pgrep -f "soong_ui --build-mode" >/dev/null; then
  echo "ABORT: another build is running"; exit 2
fi
if [ -n "$TARGET" ]; then
  status=$(git -C "$DEV" status --porcelain) || die "cannot inspect the device checkout"
  if [ -n "$status" ]; then
    echo "ABORT: $DEV has uncommitted changes; not switching commits."; exit 3
  fi
  git -C "$DEV" checkout -q --detach "$TARGET" || { echo "ABORT: checkout failed"; exit 4; }
fi
revision=$(git -C "$DEV" log --oneline -1) || die "cannot read the device checkout"
echo "[$(date)] device tree now at $revision"

if [ -d "$DEV/branding/setupwizard-credits/res" ]; then
  cp -R "$DEV/branding/setupwizard-credits/res/." "$TREE/packages/apps/SetupWizard/app/src/main/res/" \
    || die "setup wizard credits copy failed"
  echo "[$(date)] applied setup wizard credits logos"
fi

cd "$TREE" || exit 5
export USE_CCACHE=1 CCACHE_EXEC=/usr/bin/ccache RELEASE=RELEASE FROGGER_RECOVERY=aera FROGGER_GAPPS=sandboxed
export RELEASE_TYPE=RELEASE KAERU_RELEASE_HARDEN=true
export BUILD_NUMBER="${BUILD_NUMBER:-kaeru.$(date -u +%Y%m%d%H%M%S)}"
ccache -M 50G >/dev/null || die "ccache setup failed"
LOG=$(mktemp "$TREE/frogger-build/logs/combined-build-$(date +%Y%m%d-%H%M)-XXXXXX.log") || die "cannot open the build log"
echo "[$(date)] starting full user build -> $LOG"
(
  source build/envsetup.sh || exit 5
  lunch ryukaeruos_FroggerPro-cp2a-user || exit 5
  if [ "${TARGET_PRODUCT:-}" != ryukaeruos_FroggerPro ] || [ "${TARGET_BUILD_VARIANT:-}" != user ]; then
    echo "ABORT: lunch selected an unexpected product or variant" >&2
    exit 5
  fi
  if [ "${FULL_CLEAN:-0}" = 1 ]; then
    echo "[$(date)] m clean (full: deletes out/)"
    m clean || exit 6
  elif [ "${SKIP_INSTALLCLEAN:-0}" != 1 ]; then
    m installclean || exit 6
  fi
  m bacon || exit $?
  # Host tools the slot b build and dual-boot flash use; m bacon alone may not rebuild them.
  m avbtool mkbootimg unpack_bootimg img2simg lpmake fastboot adb || exit 8
  bash "$TREE/frogger-build/select-built-ota.sh" "$TREE/out/target/product/FroggerPro" || exit 7
) 9>&- > "$LOG" 2>&1
rc=$?
echo "[$(date)] build exit code $rc"
tail -25 "$LOG"
exit $rc
