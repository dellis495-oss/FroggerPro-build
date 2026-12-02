#!/bin/bash
# Run INSIDE the BlackArch chroot: find which members of the given BlackArch groups can
# actually be installed on aarch64 (many depend on x86-only packages, and pacman refuses a
# whole group if any member is unresolvable). Resolves only; installs nothing.
#
#   ba-resolve blackarch-wireless blackarch-scanner ...   (inside the chroot)
# Writes /root/ba-installable.txt and /root/ba-unresolvable.txt, prints a summary.

set -u
[ $# -gt 0 ] || { echo "usage: $0 <blackarch-group>..." >&2; exit 2; }

ok=/root/ba-installable.txt
bad=/root/ba-unresolvable.txt
: > "$ok"; : > "$bad"

pacman -Sgq "$@" | sort -u > /root/ba-candidates.txt
total=$(wc -l < /root/ba-candidates.txt)
echo "checking $total packages from: $*"

while read -r pkg; do
    if pacman -Qq "$pkg" >/dev/null 2>&1; then
        echo "$pkg" >> "$ok"; continue
    fi
    # "yes" answers provider questions with the default; -p only prints, never installs.
    if yes "" | pacman -Sp --needed --print-format '%n' "$pkg" >/dev/null 2>&1; then
        echo "$pkg" >> "$ok"
    else
        echo "$pkg" >> "$bad"
    fi
done < /root/ba-candidates.txt

echo "installable on aarch64: $(wc -l < "$ok") of $total"
echo "unresolvable (skipped): $(wc -l < "$bad")"
mapfile -t ok_pkgs < "$ok"
size=$(yes "" | pacman -Sp --needed --print-format '%s' "${ok_pkgs[@]}" 2>/dev/null \
    | grep -E '^[0-9]+$' | awk '{t+=$1} END {printf "%.2f", t/2^30}')
echo "combined download (tools + dependencies): ${size} GiB"
