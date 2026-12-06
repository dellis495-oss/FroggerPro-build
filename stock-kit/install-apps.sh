#!/usr/bin/env bash
# Install the Kaeru apps over adb. --extras also installs the third-party apps from extras/.
set -euo pipefail
cd "$(dirname "$0")"
ADB="${ADB:-adb}"
"$ADB" get-state >/dev/null || { echo "no adb device" >&2; exit 1; }
dirs=(apps); [ "${1:-}" = --extras ] && dirs+=(extras)
fail=0
for d in "${dirs[@]}"; do
    for apk in "$d"/*.apk; do
        [ -e "$apk" ] || continue
        printf '%-28s ' "$(basename "$apk")"
        "$ADB" install -r "$apk" || fail=1
    done
done
[ "$fail" -eq 0 ] || { echo "some installs failed" >&2; exit 1; }
