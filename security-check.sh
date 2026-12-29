#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Security checks before a commit or a release. Reads only. Procedures: SECURITY.md
#   security-check.sh          source: secrets, root rules, firewall, vaults
#   security-check.sh --quick  secrets only (a second)
set -euo pipefail
FB=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOP=$(dirname "$FB")
LINUX=${RYU_ROOT:-$(dirname "$(dirname "$TOP")")/ryu-linux}
bad=0
note() { echo "  PROBLEM  $*"; bad=1; }

echo "Secrets in files that git would publish"
# Whole keys and tokens. Names, not values, are printed.
SECRET='-----BEGIN ([A-Z]+ )?PRIVATE KEY-----|gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60}|sk-(ant|proj)-[A-Za-z0-9_-]{24}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|\$6\$[./A-Za-z0-9]{8,16}\$[./A-Za-z0-9]{86}'
for repo in "$FB" "$TOP/device/nothing/FroggerPro" "$LINUX"; do
    [[ -d $repo/.git ]] || { note "no git repository at $repo"; continue; }
    while IFS= read -r file; do note "looks like a key or token: $repo/$file"; done < <(
        cd "$repo" && git ls-files -z --cached --others --exclude-standard |
            xargs -0 -r grep -IlE -e "$SECRET" -- 2>/dev/null | grep -vE '(^|/)tests?/|(^|/)test_[^/]*$' || true)
    while IFS= read -r file; do note "private file is not ignored: $repo/$file"; done < <(
        cd "$repo" && git ls-files --cached --others --exclude-standard |
            grep -E '(^|/)(cameras\.json|host\.local\.conf|private-words\.local|id_(rsa|ed25519)|[^/]+\.(pk8|jks|keystore|p12))$' || true)
done
(( ! bad )) && echo "  ok"
if [[ ${1:-} != --quick ]]; then
    echo "Root rules, firewall, vaults, SSH and the public image check"
    run() { local out; if out=$(python3 -m pytest -q "$@" 2>&1); then echo "  ok  $(tail -1 <<< "$out")"; else echo "$out" | tail -25; return 1; fi; }
    pids=()
    run "$LINUX/ryu-linux-base/tests/test_ryu_mode.py" "$LINUX/ryu-linux-base/tests/test_ryu_shared.py" & pids+=($!)
    run "$FB/nethunter-ryu/public" & pids+=($!)
    run "$FB/tests/test_arch_ryu.py" & pids+=($!)
    for pid in "${pids[@]}"; do wait "$pid" || bad=1; done
fi
(( ! bad )) || { echo "STOPPED: fix the problems above first" >&2; exit 1; }
echo "Security check passed."
