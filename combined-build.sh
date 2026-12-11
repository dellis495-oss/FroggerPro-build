#!/usr/bin/env bash
# One combined Ryū KaeruOS build: setup wizard credits logos copied in, stale staged files
# cleared (m installclean, so debloated/removed apps do not linger in the images), then a
# brunch with the project's env (CLAUDE.md).
#
# Usage: combined-build.sh [COMMIT]
#   With no COMMIT the device tree is built as it is checked out now. Give a commit or branch
#   only to switch the device tree first. SKIP_INSTALLCLEAN=1 keeps the staged out/ files.
set -u
TREE=/home/reaper/frogger/android/lineage-24.0
DEV=$TREE/device/nothing/FroggerPro
TARGET=${1:-}
LOG=$TREE/frogger-build/logs/combined-build-$(date +%Y%m%d-%H%M).log

if pgrep -f "soong_ui --build-mode" >/dev/null; then
  echo "ABORT: another build is running"; exit 2
fi
if [ -n "$TARGET" ] && [ -n "$(git -C "$DEV" status --porcelain)" ]; then
  echo "ABORT: $DEV has uncommitted changes; not switching commits."; exit 3
fi
if [ -n "$TARGET" ]; then
  git -C "$DEV" checkout -q --detach "$TARGET" || { echo "ABORT: checkout failed"; exit 4; }
fi
echo "[$(date)] device tree now at $(git -C "$DEV" log --oneline -1)"

if [ -d "$DEV/branding/setupwizard-credits/res" ]; then
  cp -R "$DEV/branding/setupwizard-credits/res/." "$TREE/packages/apps/SetupWizard/app/src/main/res/" \
    && echo "[$(date)] applied setup wizard credits logos"
fi

cd "$TREE" || exit 5
export USE_CCACHE=1 CCACHE_EXEC=/usr/bin/ccache RELEASE=RELEASE FROGGER_RECOVERY=aera FROGGER_GAPPS=sandboxed
ccache -M 50G >/dev/null
source build/envsetup.sh
croot
if [ "${SKIP_INSTALLCLEAN:-0}" != 1 ]; then
  echo "[$(date)] m installclean (drops apps removed from the product)"
  breakfast FroggerPro user >/dev/null && m installclean >/dev/null || { echo "ABORT: installclean failed"; exit 6; }
fi
echo "[$(date)] starting brunch FroggerPro user -> $LOG"
brunch FroggerPro user > "$LOG" 2>&1
rc=$?
echo "[$(date)] brunch exit code $rc"
tail -25 "$LOG"
ls -la out/target/product/FroggerPro/*.zip 2>/dev/null | tail -2
exit $rc
