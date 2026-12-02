#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Live color-coded viewer for unified security alerts (Suricata, Snort, Fail2Ban, USBGuard).
# Usage:
#   frogger-build/watch-alerts.sh        # show last 25 alerts and follow live
#   frogger-build/watch-alerts.sh --test # trigger a test alert (requires sudo)
set -euo pipefail

LOG="/var/log/netsec-alerts.log"

if [ "${1:-}" = "--test" ]; then
    sudo /usr/local/bin/netsec-alertd --test
    exit 0
fi

if [ ! -r "$LOG" ]; then
    echo "Cannot read ${LOG}. Run frogger-build/setup-alerts.sh first (or ensure you're in the wheel group)." >&2
    exit 1
fi

echo "Following ${LOG} (Ctrl+C to exit)..."
tail -n 25 -F "$LOG" | awk '
/\[CRIT\]/ { printf "\033[1;31m%s\033[0m\n", $0; fflush(); next }
/\[HIGH\]/ { printf "\033[1;33m%s\033[0m\n", $0; fflush(); next }
{ printf "\033[0;36m%s\033[0m\n", $0; fflush() }
'
