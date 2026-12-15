#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 ReapinOnline <reaper@reapingonline.org>
# SPDX-License-Identifier: GPL-3.0-only
# Publish Ryū KaeruOS repositories to GitHub (dellis495-oss) with GPLv2/GPLv3 compliance:
#   - PUBLIC  (required for GPLv2/GPLv3 binary distribution):
#       RyuKaeruOS-FroggerPro                    (default: ryukaeru-0.1)
#       android_kernel_msm-6.6_nothing_sm7750    (default: ryukaeru-0.1)
#       KernelSU-Next                            (default: froggerpro)
#       rtl8812au                                (default: froggerpro)
#       FroggerPro-build                         (default: main)
#       FroggerPro-patches                       (default: main)
#   - PRIVATE (proprietary vendor/prebuilt binaries — NEVER made public):
#       FroggerPro-prebuilts                     (default: main)
#
# Usage:
#   sudo pacman -S github-cli && gh auth login && gh auth setup-git
#   frogger-build/publish-github-repos.sh              # dry run
#   frogger-build/publish-github-repos.sh --go         # apply visibility, push & set default branches
#   frogger-build/publish-github-repos.sh --go --force # also force-with-lease push scrubbed branches
#   frogger-build/publish-github-repos.sh --go --tag v0.1
set -euo pipefail

OWNER="dellis495-oss"
ROOT="${ROOT:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DT="$ROOT/device/nothing/FroggerPro"
K="$ROOT/device/nothing/FroggerPro-kernel/android_kernel_msm-6.6_nothing_sm7750"
GO=0
FORCE=0
TAG=""

while [ $# -gt 0 ]; do
    case "$1" in
        --go) GO=1 ;;
        --force) FORCE=1 ;;
        --tag) shift; TAG="${1:-}" ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "ERROR: unknown arg '$1'" >&2; exit 2 ;;
    esac
    shift
done

say() { printf '\n\033[1;32m== %s\033[0m\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }
run() { echo "+ $*"; if [ "$GO" -eq 1 ]; then "$@"; fi; }

command -v gh >/dev/null || die "install github-cli first: sudo pacman -S github-cli"
gh auth status >/dev/null 2>&1 || die "run: gh auth login && gh auth setup-git"
[ "$GO" -eq 1 ] || echo "(dry run; pass --go to apply)"

visibility() { gh repo view "$OWNER/$1" --json visibility -q .visibility 2>/dev/null || echo MISSING; }

ensure_repo() { # ensure_repo <name> <PUBLIC|PRIVATE> <description>
    local r=$1 want=$2 desc=$3 cur
    cur=$(visibility "$r")
    local flag="--public"
    [ "$want" = "PRIVATE" ] && flag="--private"
    case "$cur" in
        "$want") echo "  $OWNER/$r: $want (ok)" ;;
        MISSING) run gh repo create "$OWNER/$r" "$flag" --description "$desc" ;;
        *)       run gh repo edit "$OWNER/$r" --visibility "${want,,}" --accept-visibility-change-consequences ;;
    esac
}

push_repo() { # push_repo <dir> <repo> <branch>
    local d=$1 r=$2 b=$3 rem
    if git -C "$d" remote get-url mine >/dev/null 2>&1; then
        rem=mine
    elif git -C "$d" remote get-url origin >/dev/null 2>&1; then
        rem=origin
    else
        rem=origin
        run git -C "$d" remote add origin "https://github.com/$OWNER/$r.git"
    fi
    local pf=()
    [ "$FORCE" -eq 1 ] && pf+=(--force-with-lease)
    run git -C "$d" push -u "${pf[@]}" "$rem" "$b"
    if [ -n "$TAG" ]; then
        run git -C "$d" tag -f "$TAG" "$b"
        run git -C "$d" push -f "$rem" "refs/tags/$TAG"
    fi
    run gh repo edit "$OWNER/$r" --default-branch "$b"
}

say "1. Setting repository visibility (GPL sources PUBLIC, prebuilts PRIVATE)"
ensure_repo RyuKaeruOS-FroggerPro "PUBLIC" "Ryū KaeruOS device tree, Kaeru security suite & native apps for Nothing Phone (4a) Pro (FroggerPro)"
ensure_repo android_kernel_msm-6.6_nothing_sm7750 "PUBLIC" "Linux GKI 6.6 kernel for Nothing Phone (4a) Pro (FroggerPro / Ryū KaeruOS)"
ensure_repo KernelSU-Next "PUBLIC" "KernelSU-Next with Ryū KaeruOS / FroggerPro manager key"
ensure_repo rtl8812au "PUBLIC" "rtl8812au Wi-Fi driver for FroggerPro msm-6.6 kernel"
ensure_repo FroggerPro-build "PUBLIC" "Ryū KaeruOS build, flash, release, OTA & reapingonline.org site tooling"
ensure_repo FroggerPro-patches "PUBLIC" "Ryū KaeruOS out-of-tree AOSP/LineageOS/GrapheneOS hardening patches (0001-0028)"
ensure_repo FroggerPro-prebuilts "PRIVATE" "FroggerPro proprietary/prebuilt binaries (private)"

say "2. Pushing repositories & setting default branches (submodules first)"
push_repo "$DT/prebuilts" FroggerPro-prebuilts main
push_repo "$K/KernelSU-Next" KernelSU-Next froggerpro
push_repo "$K/drivers/net/wireless/rtl8812au" rtl8812au froggerpro
push_repo "$K" android_kernel_msm-6.6_nothing_sm7750 ryukaeru-0.1
push_repo "$DT" RyuKaeruOS-FroggerPro ryukaeru-0.1
push_repo "$ROOT/patches" FroggerPro-patches main
push_repo "$ROOT/frogger-build" FroggerPro-build main

say "Done"
echo "All GPLv2/GPLv3 source repos are public & synced; FroggerPro-prebuilts remains PRIVATE."
