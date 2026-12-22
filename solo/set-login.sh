#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Choose the Linux password for your own copy of a public image: set-login.sh BUNDLE
# Works on this computer only. Do not share the copy afterwards.
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
fail() { echo "STOPPED: $*" >&2; exit 1; }
[[ $# == 1 && -f $1/PUBLIC.txt ]] || fail "usage: set-login.sh BUNDLE (a public image)"
[[ $(python3 "$HERE/login_slot.py" --status "$1") == empty ]] || fail "this copy already has a password"
echo "Choose the password for the Linux user ryu (digits work best on the lock screen)."
read -r -s -p "Password: " one; echo
read -r -s -p "Again:    " two; echo
[[ ${#one} -ge 6 ]] || fail "use at least 6 characters"
[[ $one == "$two" ]] || fail "the two passwords differ"
hash=$(openssl passwd -6 -stdin <<< "$one")
echo "Writing it and updating the checksums (about a minute)..."
python3 "$HERE/login_slot.py" "$1" <<< "$hash"
