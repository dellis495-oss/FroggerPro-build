#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# ELF dependency closure for stock blobs we want to add.
# Usage: dep-closure.sh <candidates.txt> <out-dir>
# For every ELF in the list, every NEEDED library must exist either in our build output
# (any partition) or in the list. Missing ones are looked up in the stock dump on the same
# side of the Treble split (vendor/odm vs system/system_ext/product) and appended, repeatedly.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
IN="$1"; OUTD="$2"; mkdir -p "$OUTD"
STOCK="$ROOT/stock-dump-261021"
OURS="$ROOT/out/target/product/FroggerPro"
RE="$(ls -d "$ROOT"/prebuilts/clang/host/linux-x86/clang-*/bin/llvm-readelf | tail -1)"

side() { case "$1" in vendor/*|odm/*) echo vendor ;; *) echo system ;; esac; }

# Libraries our build already has, per side (lib64 dirs, including apex-provided bootstrap libs).
find "$OURS"/vendor "$OURS"/odm -path '*/lib64/*' -name '*.so' -printf '%f\n' 2>/dev/null | sort -u > "$OUTD/ours-vendor-libs.txt"
find "$OURS"/system "$OURS"/system_ext "$OURS"/product -path '*/lib64/*' -name '*.so' -printf '%f\n' 2>/dev/null | sort -u > "$OUTD/ours-system-libs.txt"
# Libraries every process can load (LLNDK / bionic / apex-provided), present on both sides.
ALWAYS='^(libc|libm|libdl|liblog|libc\+\+|libz|libandroid_net|libbinder_ndk|libvndksupport|libsync|libnativewindow|libmediandk|libvulkan|libEGL|libGLESv1_CM|libGLESv2|libGLESv3|libft2|libselinux|libcgrouprc|libclang_rt\.[a-z0-9_.-]+|libapexsupport|libcom\.android\.tethering\.connectivity_native)\.so$'

grep -vE '^\s*(#|$)' "$IN" | sort -u > "$OUTD/list.txt"
: > "$OUTD/unresolved.txt"
: > "$OUTD/added.txt"
changed=1
while [ "$changed" -eq 1 ]; do
    changed=0
    while read -r f; do
        p="$STOCK/$f"
        [ -f "$p" ] || continue
        head -c4 "$p" | grep >/dev/null $'\x7fELF' || continue
        s=$(side "$f")
        "$RE" -d "$p" 2>/dev/null | sed -nE 's/.*\(NEEDED\).*\[(.*)\]/\1/p' | while read -r lib; do
            echo "$lib" | grep >/dev/null -E "$ALWAYS" && continue
            grep -qxF "$lib" "$OUTD/ours-$s-libs.txt" && continue
            grep -qE "/lib64/$lib\$" "$OUTD/list.txt" && continue
            if [ "$s" = vendor ]; then
                cand=$(cd "$STOCK" && ls vendor/lib64/"$lib" odm/lib64/"$lib" 2>/dev/null | head -1 || true)
            else
                cand=$(cd "$STOCK" && ls system_ext/lib64/"$lib" system/lib64/"$lib" product/lib64/"$lib" 2>/dev/null | head -1 || true)
            fi
            if [ -n "$cand" ]; then
                echo "$cand" >> "$OUTD/added.txt"
                echo "$cand"
            else
                echo "$lib <- $f" >> "$OUTD/unresolved.txt"
            fi
        done > "$OUTD/new.txt"
        if [ -s "$OUTD/new.txt" ]; then
            sort -u "$OUTD/list.txt" "$OUTD/new.txt" -o "$OUTD/list.txt"
            changed=1
        fi
    done < <(cat "$OUTD/list.txt")
done
sort -u "$OUTD/unresolved.txt" -o "$OUTD/unresolved.txt"
[ -f "$OUTD/added.txt" ] && sort -u "$OUTD/added.txt" -o "$OUTD/added.txt" || : > "$OUTD/added.txt"
echo "final list: $(wc -l < "$OUTD/list.txt") files; added by closure: $(wc -l < "$OUTD/added.txt"); unresolved: $(wc -l < "$OUTD/unresolved.txt")"
