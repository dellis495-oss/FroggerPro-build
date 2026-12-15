#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Read only event timings. Discard raw messages, coordinates, identifiers and app names.
set -euo pipefail
adb shell 'logcat -b all -d -v epoch | grep -E "EVENT_FINGER_DOWN|EVENT_FINGER_UP|Begin capture after finger down|Up too fast[.]|Time from finger down to success notification"' |
awk '
/EVENT_FINGER_DOWN/ {
    started=$1; capture="unreported"; next
}
!started { next }
/Begin capture after finger down/ {
    capture=sprintf("%.0f ms", ($1-started)*1000); next
}
/Time from finger down to success notification/ {
    printf "Success    capture %s    total %.0f ms\n", capture, ($1-started)*1000
    started=0; next
}
/Up too fast[.]|EVENT_FINGER_UP/ {
    printf "Released   capture %s    held %.0f ms\n", capture, ($1-started)*1000
    started=0
}' | tail -20
