#!/bin/bash
# Run INSIDE the BlackArch chroot: install every package listed (one per line) in batches,
# so one conflicting or broken package can't abort the whole run. A failed batch is retried
# package by package; anything that still fails is listed in /root/ba-install-failed.txt.
# pacman's package cache is cleared after each batch to keep the image small.
#
#   ba-install [list]   (default /root/ba-installable.txt, from ba-resolve.sh)

set -u
list=${1:-/root/ba-installable.txt}
failed=/root/ba-install-failed.txt
batch_size=100
: > "$failed"

mapfile -t pkgs < <(grep -v '^\s*$' "$list")
total=${#pkgs[@]}
echo "== $(date '+%F %T') installing $total packages from $list in batches of $batch_size"

install() { yes "" | pacman -S --needed --noconfirm "$@"; }

for ((i = 0; i < total; i += batch_size)); do
    batch=("${pkgs[@]:i:batch_size}")
    echo "== $(date '+%T') batch $((i / batch_size + 1)): packages $((i + 1))-$((i + ${#batch[@]})) of $total"
    if ! install "${batch[@]}"; then
        echo "-- batch failed; retrying its packages one at a time"
        for p in "${batch[@]}"; do
            install "$p" || { echo "!! failed: $p"; echo "$p" >> "$failed"; }
        done
    fi
    yes | pacman -Scc >/dev/null 2>&1
    df -h / | tail -1
done

echo "== $(date '+%F %T') done: $(pacman -Qq | wc -l) packages installed in total; $(wc -l < "$failed") failed (see $failed)"
