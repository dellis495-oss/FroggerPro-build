#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Builds only the given Kaeru modules (default: the ones changed most recently) with the ROM's
# build environment, so they can be checked without a full bacon. Log goes to frogger-build/logs/.
ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
cd "$ROOT" || exit 1
# shellcheck disable=SC2009  # pgrep -f would match itself
if ps -eo comm | grep -qx soong_ui; then echo "A build is already running; try again when it ends." >&2; exit 1; fi
MODULES=("$@")
[ ${#MODULES[@]} -gt 0 ] || MODULES=(KaeruFiles KaeruFilesTests KaeruTermux_apk KaeruTermuxAPI_apk KaeruGrapheneApps KaeruQRieux kaeru_preinstall_apps)
export USE_CCACHE=1 CCACHE_EXEC=/usr/bin/ccache RELEASE=RELEASE FROGGER_RECOVERY=aera FROGGER_GAPPS=sandboxed
# shellcheck disable=SC1091
source build/envsetup.sh >/dev/null
lunch ryukaeruos_FroggerPro-cp2a-user || { echo "lunch failed" >&2; exit 1; }
LOG="$ROOT/frogger-build/logs/kaeru-modules-$(date +%Y%m%d-%H%M%S).log"
m "${MODULES[@]}" 2>&1 | tee "$LOG"
rc=${PIPESTATUS[0]}
echo "EXIT=$rc  log: $LOG"
exit "$rc"
