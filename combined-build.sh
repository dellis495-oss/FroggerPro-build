#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# One combined Ryū KaeruOS build: setup wizard credits logos copied in, stale staged files
# cleared with m installclean, then m bacon builds the official user OTA.
#
# Usage: combined-build.sh [COMMIT]   (FULL_CLEAN=1: m clean instead of m installclean)
#   With no COMMIT the device tree is built as it is checked out now. Give a commit or branch
#   only to switch the device tree first. SKIP_INSTALLCLEAN=1 keeps the staged out/ files.
set -euo pipefail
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
source "${RYUKAERU_MAIN:-$TREE/frogger-build/ryukaeru.sh}"
ryukaeru_build_environment
ccache -M 50G >/dev/null || die "ccache setup failed"
LOG=$(mktemp "$TREE/frogger-build/logs/combined-build-$(date +%Y%m%d-%H%M)-XXXXXX.log") || die "cannot open the build log"
display=$LOG
# Use the durable checkout path when running inside the private WSL overlay.
local_log=$HOME/ryu/android/lineage-24.0/frogger-build/logs/${LOG##*/}
if [[ $local_log -ef $LOG ]]; then display=$local_log; fi
echo "[$(date)] Live Android build log: $display"
# Capture both pipeline statuses before errexit can stop the wrapper.
set +e
(
  set +o pipefail  # Android shell helpers expect the default pipeline behavior.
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
  reports="${LOG%.log}-audits"
  mkdir -p "$reports" || exit 9
  failed=0
  for audit in java-runtime vendor-runtime privapp-permissions; do
    if ! python3 "$DEV/tools/audit-$audit.py" "$TREE/out/target/product/FroggerPro" --output "$reports/$audit.json"; then
      echo "FAILED: $audit. See $reports"
      failed=1
    fi
  done
  (( failed == 0 )) || exit 9
  # Host tools the slot b build and dual-boot flash use; m bacon alone may not rebuild them.
  m avbtool mkbootimg unpack_bootimg img2simg lpmake fastboot adb || exit 8
  bash "$TREE/frogger-build/select-built-ota.sh" "$TREE/out/target/product/FroggerPro" || exit 7
) 9>&- 2>&1 | tee -a -- "$LOG" 9>&-
result=("${PIPESTATUS[@]}")
set -e
rc=${result[0]}
echo "[$(date)] build exit code $rc"
if (( result[1] != 0 )); then
  echo "WARNING: live log output failed. The log may be incomplete: $LOG" >&2
  if (( rc == 0 )); then rc=${result[1]}; fi
fi
exit $rc
