#!/bin/bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Fetch the EFF large diceware wordlist (7,776 words, ~12.9 bits/word, CC BY 3.0 US) into
# KaeruPrivacyAudit's assets. Without it the passphrase generator falls back to a built-in
# 96-word list and simply uses more words to reach the same strength.
#
# Usage: fetch-eff-wordlist.sh [expected-sha256]
# Pass the SHA-256 you trust (e.g. from a previous verified download) to pin it; the hash of
# what was fetched is always printed so it can be recorded.
set -euo pipefail
URL="https://www.eff.org/files/2016/07/18/eff_large_wordlist.txt"
DEST="$(cd "$(dirname "$0")/.." && pwd)/device/nothing/FroggerPro/apps/KaeruPrivacyAudit/assets/wordlist.txt"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
curl -fsSL --proto '=https' --tlsv1.2 "$URL" -o "$tmp"
sum="$(sha256sum "$tmp" | cut -d' ' -f1)"
echo "sha256: $sum"
if [ -n "${1:-}" ] && [ "$1" != "$sum" ]; then
    echo "SHA-256 mismatch (expected $1); not installing" >&2
    exit 1
fi
lines="$(wc -l < "$tmp")"
[ "$lines" -eq 7776 ] || { echo "Unexpected line count $lines (want 7776); not installing" >&2; exit 1; }
grep -qvE '^[1-6]{5}	[a-z-]+$' "$tmp" && { echo "Unexpected line format; not installing" >&2; exit 1; }
install -m 0644 "$tmp" "$DEST"
echo "Installed $DEST"
